"""Tests of the robots' Python helper (sdk/painel_robos.py): it must never
slow the robot down nor flood the monitor."""
import email.message
import io
import json
import logging
import os
import ssl
import sys
import time
import urllib.error

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "sdk"))
import painel_robos  # noqa: E402

URL = "https://teste.seudominio.com.br"


class _Resposta:
    status = 204

    def read(self):
        return b""

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


@pytest.fixture
def monitor(monkeypatch):
    """A fake monitor: records each request and answers with whatever the
    test puts in `respostas` (default 204)."""
    estado = {"pedidos": [], "respostas": [], "agora": 1000.0, "atraso": 0.0, "contextos": []}
    monkeypatch.setattr(painel_robos, "_contexto_ssl", None)
    monkeypatch.setattr(painel_robos, "_avisou_configuracao", False)
    monkeypatch.setattr(painel_robos, "_agora", lambda: estado["agora"])

    def dormir(segundos):  # the background thread's waits move the fake clock
        estado["agora"] += segundos

    monkeypatch.setattr(painel_robos, "_dormir", dormir)
    for d in (painel_robos._ultimo, painel_robos._silencio, painel_robos._falhas, painel_robos._pausa):
        d.clear()

    def urlopen(req, timeout, context=None):
        estado["contextos"].append(context)
        if estado["atraso"]:
            time.sleep(estado["atraso"])
        estado["pedidos"].append(req)
        resposta = estado["respostas"].pop(0) if estado["respostas"] else 204
        if resposta == "rede":
            raise urllib.error.URLError("conexão recusada")
        if resposta == "certificado":
            raise urllib.error.URLError(ssl.SSLCertVerificationError("unable to get local issuer certificate"))
        if resposta != 204:
            cab = email.message.Message()
            if isinstance(resposta, tuple):
                resposta, espera = resposta
                cab["Retry-After"] = str(espera)
            corpo = b"error code: 1010" if resposta == 403 else b"{}"
            raise urllib.error.HTTPError(req.full_url, resposta, "erro", cab, io.BytesIO(corpo))
        return _Resposta()

    monkeypatch.setattr(painel_robos.urllib.request, "urlopen", urlopen)
    yield estado
    # nothing left for the background thread before the fake monitor goes away
    assert painel_robos.esperar_envios(5)


def enviar(status, mensagem=None, robo="rpa_x"):
    return painel_robos.enviar_evento(robo, status, mensagem, url=URL, token="crpa_teste")


def test_working_repetido_nao_e_reenviado(monitor):
    assert enviar("working") and enviar("working") and enviar("working")
    assert len(monitor["pedidos"]) == 1
    # success always goes, and a working after it is a change
    assert enviar("success") and enviar("success") and enviar("working")
    assert len(monitor["pedidos"]) == 4
    # other message, other robot, or a second later: sent
    assert enviar("working", "outra") and enviar("working", robo="rpa_y")
    monitor["agora"] += 1.5
    assert enviar("working", "outra")
    assert len(monitor["pedidos"]) == 7


def test_limite_excedido_pausa_so_aquele_robo(monitor):
    monitor["respostas"] = [(429, 5)]
    assert enviar("success") is False
    # during the pause nothing is sent for that robot (not even success)...
    assert enviar("success") is False and enviar("error", "x") is False
    assert len(monitor["pedidos"]) == 1
    # ...but other robots go on
    assert enviar("success", robo="rpa_y") is True
    monitor["agora"] += 6
    assert enviar("success") is True
    assert len(monitor["pedidos"]) == 3


def test_monitor_fora_do_ar_pausa_os_envios(monitor):
    monitor["respostas"] = ["rede", "rede", 503]
    assert [enviar("success") for _ in range(3)] == [False, False, False]
    assert len(monitor["pedidos"]) == 3
    # after 3 failures in a row: no more waiting on the monitor for 30 s
    assert enviar("success") is False and enviar("success", robo="rpa_y") is False
    assert len(monitor["pedidos"]) == 3
    monitor["agora"] += 31
    assert enviar("success") is True
    assert len(monitor["pedidos"]) == 4


def test_recusa_comum_nao_pausa(monitor):
    # a wrong robot id or token is the robot's problem, not an outage
    monitor["respostas"] = [404, 404, 404, 401]
    assert [enviar("success") for _ in range(4)] == [False] * 4
    assert enviar("success") is True
    assert len(monitor["pedidos"]) == 5


def test_nunca_levanta_excecao(monitor, monkeypatch):
    def quebra(*_a, **_k):
        raise RuntimeError("inesperado")

    monkeypatch.setattr(painel_robos.urllib.request, "urlopen", quebra)
    assert enviar("success") is False
    with painel_robos.execucao("rpa_x", url=URL, token="crpa_teste"):
        pass


def _corpo(req) -> dict:
    return json.loads(req.data)


def test_execucao_nao_espera_o_monitor_no_inicio(monitor):
    monitor["atraso"] = 0.3  # a slow monitor
    inicio = time.monotonic()
    with painel_robos.execucao("rpa_bg", url=URL, token="crpa_teste") as ex:
        # the robot starts working without waiting for the "working"
        assert time.monotonic() - inicio < 0.15
        time.sleep(0.05)  # the robot's work (a run that ends at once drops its stale "working")
        ex.quantidade = 7
    assert painel_robos.esperar_envios(5)
    corpos = {_corpo(r)["status"]: _corpo(r) for r in monitor["pedidos"]}
    assert set(corpos) == {"working", "success"}
    assert corpos["success"]["quantidade"] == 7
    assert corpos["working"]["id_envio"] != corpos["success"]["id_envio"]


def test_working_antigo_e_descartado_depois_do_resultado(monitor):
    monitor["atraso"] = 0.2
    assert enviar_bg("working", "a")  # the background thread starts sending it
    time.sleep(0.05)
    assert enviar_bg("working", "b")  # still queued...
    assert enviar_bg("success")  # ...when the run ends: "b" is stale now
    assert painel_robos.esperar_envios(5)
    assert [(_corpo(r)["status"], _corpo(r).get("mensagem")) for r in monitor["pedidos"]] == [
        ("working", "a"),
        ("success", None),
    ]


def test_success_e_reenviado_com_o_mesmo_id(monitor):
    monitor["respostas"] = ["rede", 503, 204]
    assert enviar_bg("success")
    assert painel_robos.esperar_envios(5)
    ids = [_corpo(r)["id_envio"] for r in monitor["pedidos"]]
    assert len(ids) == 3 and len(set(ids)) == 1


def test_success_espera_o_monitor_voltar(monitor):
    # 3 failures pause the sending; the success waits and goes afterwards
    monitor["respostas"] = ["rede", "rede", "rede", 204]
    assert enviar_bg("success")
    assert painel_robos.esperar_envios(5)
    assert len(monitor["pedidos"]) == 4
    assert len({_corpo(r)["id_envio"] for r in monitor["pedidos"]}) == 1


def test_working_que_falha_nao_e_reenviado(monitor):
    monitor["respostas"] = ["rede"]
    assert enviar_bg("working")
    assert painel_robos.esperar_envios(5)
    assert len(monitor["pedidos"]) == 1


def test_loop_em_segundo_plano_nao_enche_a_fila(monitor):
    for _ in range(500):
        assert enviar_bg("working")
    assert painel_robos.esperar_envios(5)
    assert len(monitor["pedidos"]) == 1


def test_limite_em_segundo_plano_descarta_o_robo(monitor):
    monitor["respostas"] = [(429, 30)]
    assert enviar_bg("working")
    assert painel_robos.esperar_envios(5)
    assert enviar_bg("success") is False  # silenced: not even queued
    assert enviar_bg("success", robo="rpa_y") is True
    assert painel_robos.esperar_envios(5)
    assert [_corpo(r)["robo_id"] for r in monitor["pedidos"]] == ["rpa_x", "rpa_y"]


def enviar_bg(status, mensagem=None, robo="rpa_x"):
    return painel_robos.enviar_evento(robo, status, mensagem, url=URL, token="crpa_teste", em_segundo_plano=True)


# ---- what made the first real integration fail (Cloudflare, macOS certificates)


def test_envia_user_agent_proprio(monitor):
    assert enviar("success")
    # Python's default "Python-urllib/3.x" is blocked by Cloudflare (error code 1010)
    assert monitor["pedidos"][0].get_header("User-agent").startswith("painel-robos/")


def test_bloqueio_do_cloudflare_e_explicado(monitor, caplog):
    monitor["respostas"] = [403]
    with caplog.at_level(logging.WARNING, logger="painel_robos"):
        assert enviar("success") is False
    assert "Cloudflare" in caplog.text and "token" in caplog.text


def test_certificado_usa_certifi_quando_disponivel(monitor, monkeypatch):
    certifi = object()
    monkeypatch.setattr(painel_robos, "_contexto_certifi", lambda: certifi)
    monitor["respostas"] = ["certificado", 204, 204]
    assert enviar("success") is True
    assert enviar("error", "x") is True
    # the first try uses the system's certificates; then certifi's, and it sticks
    assert monitor["contextos"] == [None, certifi, certifi]


def test_certificado_sem_certifi_explica_e_nao_pausa(monitor, monkeypatch, caplog):
    monkeypatch.setattr(painel_robos, "_contexto_certifi", lambda: None)
    monitor["respostas"] = ["certificado"] * 3
    with caplog.at_level(logging.WARNING, logger="painel_robos"):
        assert [enviar("success") for _ in range(3)] == [False] * 3
    assert "Install Certificates" in caplog.text
    assert not painel_robos._pausa  # a setup problem, not an outage


def test_sem_configuracao_avisa_uma_vez(monitor, monkeypatch, caplog):
    monkeypatch.delenv("PAINEL_ROBOS_URL", raising=False)
    monkeypatch.delenv("PAINEL_ROBOS_TOKEN", raising=False)
    with caplog.at_level(logging.WARNING, logger="painel_robos"):
        for _ in range(3):
            assert painel_robos.enviar_evento("rpa_x", "success") is False
    assert caplog.text.count("PAINEL_ROBOS_URL") == 1
    assert not monitor["pedidos"]


def test_diagnostico_ok(monitor, monkeypatch):
    monkeypatch.setattr(painel_robos.time, "sleep", lambda s: None)
    linhas = []
    assert painel_robos.diagnosticar("rpa_x", url=URL, token="crpa_teste", saida=linhas.append)
    assert [r.full_url for r in monitor["pedidos"]] == [URL + "/api/saude", URL + "/api/eventos", URL + "/api/eventos"]
    assert not any(l.startswith("[ERRO]") for l in linhas)


def test_diagnostico_aponta_o_problema(monitor, monkeypatch):
    monkeypatch.setattr(painel_robos, "_contexto_certifi", lambda: None)  # a machine without certifi
    for respostas, esperado in (
        ([403], "Cloudflare"),
        (["certificado"], "Install Certificates"),
        ([204, 401], "PAINEL_ROBOS_TOKEN"),
        ([204, 404], "Administração > Robôs"),
        (["rede"], "PAINEL_ROBOS_URL"),
    ):
        monitor["respostas"] = list(respostas)
        painel_robos._contexto_ssl = None
        linhas = []
        assert painel_robos.diagnosticar("rpa_x", url=URL, token="crpa_teste", saida=linhas.append) is False
        assert any(esperado in l for l in linhas), (respostas, linhas)
    linhas = []
    assert painel_robos.diagnosticar("rpa_x", url="", token="", saida=linhas.append) is False
    assert "PAINEL_ROBOS_URL" in linhas[-2]
