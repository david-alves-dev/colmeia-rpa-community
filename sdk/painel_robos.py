"""Integração dos robôs RPA com o Monitor de Robôs (Colmeia RPA).

Uso:

    from painel_robos import execucao

    with execucao("rpa_conciliacao"):
        roda_conciliacao()

Ao entrar no bloco o robô aparece "trabalhando" no escritório; ao sair,
"sucesso" ou, se houve exceção, "erro" com a mensagem da exceção. A exceção
continua sendo propagada normalmente.

Também funciona como decorator:

    @execucao("rpa_conciliacao")
    def main(): ...

Robôs que processam uma lista de tamanho variável (notas, lançamentos) podem
informar quantos itens processaram, para o cálculo de economia "por item":

    with execucao("rpa_faturamento") as ex:
        processar(notas)
        ex.quantidade = len(notas)

Robôs que verificam a cada poucos segundos se há trabalho devem avisar o
painel só quando houver o que processar:

    notas = buscar_notas_pendentes()
    if notas:
        with execucao("rpa_faturamento") as ex:
            ...

Configuração por variáveis de ambiente:

    PAINEL_ROBOS_URL    endereço do monitor, ex.: https://suaempresa.seudominio.com.br
    PAINEL_ROBOS_TOKEN  token de API (Administração > Integração > Tokens de API)

Se o monitor estiver fora do ar ou mal configurado, o robô segue normalmente:
as falhas de envio são ignoradas (e registradas no logger "painel_robos").

Dentro de `execucao`, o "working" do início vai por uma fila em segundo
plano: o robô começa a trabalhar sem esperar o monitor. O "success" ou
"error" do fim é enviado na hora (o robô espera no máximo 3 segundos,
normalmente alguns milissegundos); se não chegar (rede fora, monitor lento),
é reenviado em segundo plano por até ~2 minutos, para não perder a economia
daquela execução. O monitor ignora o reenvio de um evento que já recebeu. Ao
terminar, o programa espera no máximo 5 segundos (PAINEL_ROBOS_ESPERA_SAIDA)
pelos reenvios pendentes.

Para não atrasar o robô nem sobrecarregar o monitor:

- um "working" (ou "idle") igual ao anterior, em menos de 1 segundo, não é
  reenviado: nada mudou;
- se o monitor responder que o limite de eventos foi excedido (HTTP 429), os
  envios daquele robô param pelo tempo que o monitor pedir;
- depois de 3 falhas seguidas de conexão, os envios param por 30 segundos e
  então o monitor é testado de novo.

Para testar a configuração e ver o que corrigir, rode na máquina do robô:

    python painel_robos.py <id_do_robo>

Sem dependências: usa só a biblioteca padrão do Python 3.8+. Se o pacote
certifi estiver instalado, ele é usado quando a máquina não consegue validar
o certificado do painel (comum no Python do python.org no macOS).
"""

from __future__ import annotations

import atexit
import functools
import itertools
import json
import logging
import os
import platform
import queue
import ssl
import threading
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field

__all__ = ["execucao", "enviar_evento", "esperar_envios", "diagnosticar"]

VERSAO = "1.1"
# Python's default User-Agent ("Python-urllib/3.x") is blocked by Cloudflare
# in front of the panel (error code 1010): always send our own
USER_AGENT = f"painel-robos/{VERSAO} (Python {platform.python_version()}; {platform.system()})"

log = logging.getLogger("painel_robos")

TIMEOUT_S = 3.0  # waiting for the answer when sending right away
TIMEOUT_SEGUNDO_PLANO_S = 10.0  # in the background the robot doesn't wait
STATUS_VALIDOS = ("idle", "working", "success", "error")
REPETIDO_S = 1.0  # a working/idle equal to the last one within this is skipped
FALHAS_PARA_PAUSAR = 3  # connection failures in a row before pausing
PAUSA_FORA_DO_AR_S = 30.0
ESPERA_429_PADRAO_S = 10.0  # when the monitor's 429 has no usable Retry-After
ESPERA_429_MAX_S = 300.0
# a success/error that didn't arrive is tried again after these waits
ESPERAS_REENVIO_S = (2.0, 5.0, 15.0, 30.0, 60.0)
FILA_MAX = 1000  # background events waiting; beyond this new ones are dropped


def _espera_saida() -> float:
    try:
        return max(0.0, float(os.getenv("PAINEL_ROBOS_ESPERA_SAIDA", "5")))
    except ValueError:
        return 5.0


# state shared by every send in this process (robots may use threads)
_trava = threading.Lock()
_ultimo: dict = {}  # (url, robo_id) -> (status, mensagem, quando)
_silencio: dict = {}  # (url, robo_id) -> until when (after a 429)
_falhas: dict = {}  # url -> connection failures in a row
_pausa: dict = {}  # url -> until when (monitor unreachable)
_finais: dict = {}  # (url, robo_id) -> seq of the last success/error sent
_agora = time.monotonic
_dormir = time.sleep
_sequencia = itertools.count()
_contexto_ssl = None  # None = the system's certificates; certifi's after a verify failure
_avisou_configuracao = False

# background sending: one queue and one thread per process (recreated after
# a fork, whose child doesn't inherit the thread)
_fila = None
_trabalhador = None
_pid = None


@dataclass
class _Evento:
    url: str
    token: str
    robo_id: str
    status: str
    mensagem: str | None
    quantidade: int | None
    id_envio: str = field(default_factory=lambda: uuid.uuid4().hex)
    seq: int = field(default_factory=lambda: next(_sequencia))


def _espera_429(e: urllib.error.HTTPError) -> float:
    try:
        segundos = float(e.headers.get("Retry-After", ""))
    except (TypeError, ValueError):
        segundos = ESPERA_429_PADRAO_S
    return min(max(segundos, 1.0), ESPERA_429_MAX_S)


def _falha_de_conexao(url: str, agora: float, motivo: object) -> None:
    with _trava:
        _falhas[url] = _falhas.get(url, 0) + 1
        pausar = _falhas[url] >= FALHAS_PARA_PAUSAR
        if pausar:
            _falhas[url] = 0
            _pausa[url] = agora + PAUSA_FORA_DO_AR_S
    if pausar:
        log.warning(
            "monitor inacessível (%s); envios pausados por %.0f s para não atrasar o robô",
            motivo,
            PAUSA_FORA_DO_AR_S,
        )
    else:
        log.warning("não foi possível enviar o evento ao monitor: %s", motivo)


def _contexto_certifi():
    """An SSL context with certifi's certificates, or None without certifi."""
    try:
        import certifi
    except ImportError:
        return None
    return ssl.create_default_context(cafile=certifi.where())


def _erro_de_certificado(e: BaseException) -> bool:
    return isinstance(getattr(e, "reason", None), ssl.SSLCertVerificationError)


def _abrir(req: urllib.request.Request, timeout: float):
    """urlopen with our User-Agent. If the machine can't verify the panel's
    certificate and certifi is installed, tries again with certifi (the
    check stays on) and keeps using it."""
    global _contexto_ssl
    req.add_header("User-Agent", USER_AGENT)
    try:
        return urllib.request.urlopen(req, timeout=timeout, context=_contexto_ssl)
    except urllib.error.URLError as e:
        if _contexto_ssl is not None or not _erro_de_certificado(e):
            raise
        contexto = _contexto_certifi()
        if contexto is None:
            raise
        _contexto_ssl = contexto
        log.info("certificado não validado com os certificados do sistema; usando os do pacote certifi")
        return urllib.request.urlopen(req, timeout=timeout, context=contexto)


DICA_CERTIFICADO = (
    "a máquina não conseguiu validar o certificado do painel (CERTIFICATE_VERIFY_FAILED). "
    "No macOS com o Python do python.org, rode 'Install Certificates.command' (na pasta "
    "/Applications/Python 3.x) ou instale o pacote certifi (pip install certifi). Em redes "
    "com proxy que inspeciona HTTPS, peça à TI o certificado da empresa."
)


def explicar_recusa(codigo: int, corpo: str, robo_id: str) -> str:
    """What an HTTP error from the panel means and what to do about it."""
    corpo = (corpo or "").strip()
    if codigo == 401:
        return (
            "token ausente, inválido ou revogado: confira PAINEL_ROBOS_TOKEN "
            "(crie outro em Administração > Integração > Tokens de API)"
        )
    if codigo == 403 and "1010" in corpo:
        return (
            "bloqueado pelo Cloudflare antes de chegar ao painel (error code 1010, User-Agent "
            "barrado). Não é problema de token: use a versão mais recente do painel_robos.py "
            "(Administração > Integração > Python)"
        )
    if codigo == 403:
        return f"acesso bloqueado antes de chegar ao painel (HTTP 403): {corpo[:200]}"
    if codigo == 404:
        return f"robô '{robo_id}' não cadastrado neste cliente: confira o ID em Administração > Robôs"
    if codigo == 422:
        return f"evento inválido (HTTP 422): {corpo[:200]}"
    return f"HTTP {codigo}: {corpo[:200]}"


def _requisicao(ev: _Evento) -> urllib.request.Request:
    corpo = {"robo_id": ev.robo_id, "status": ev.status, "id_envio": ev.id_envio}
    if ev.mensagem:
        corpo["mensagem"] = ev.mensagem
    if ev.quantidade is not None:
        corpo["quantidade"] = ev.quantidade
    return urllib.request.Request(
        f"{ev.url}/api/eventos",
        data=json.dumps(corpo).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-Token": ev.token},
        method="POST",
    )


def _enviar(ev: _Evento, timeout: float) -> str:
    """One attempt. Returns "ok", "falha" (network, timeout, 5xx: worth trying
    again), "limite" (429) or "recusado" (wrong token or robot id...)."""
    agora = _agora()
    req = _requisicao(ev)
    try:
        with _abrir(req, timeout) as resp:
            aceito = 200 <= resp.status < 300
        with _trava:
            _falhas[ev.url] = 0
            if aceito:
                _ultimo[(ev.url, ev.robo_id)] = (ev.status, ev.mensagem, agora)
        return "ok" if aceito else "recusado"
    except urllib.error.HTTPError as e:
        if e.code == 429:
            espera = _espera_429(e)
            with _trava:
                _silencio[(ev.url, ev.robo_id)] = agora + espera
            log.warning(
                "limite de eventos excedido para o robô %s; envios pausados por %.0f s. "
                "Confira se o robô não está enviando eventos em loop.",
                ev.robo_id,
                espera,
            )
            return "limite"
        if e.code in (502, 503, 504):
            _falha_de_conexao(ev.url, agora, f"HTTP {e.code}")
            return "falha"
        detalhe = e.read().decode("utf-8", "replace")[:300]
        log.warning("monitor recusou o evento: %s", explicar_recusa(e.code, detalhe, ev.robo_id))
        return "recusado"
    except Exception as e:  # rede fora, DNS, timeout...
        if _erro_de_certificado(e):
            # a setup problem on this machine: trying again won't help
            log.warning("não foi possível enviar o evento ao monitor: %s", DICA_CERTIFICADO)
            return "recusado"
        _falha_de_conexao(ev.url, agora, e)
        return "falha"


def _preparar(robo_id, status, mensagem, quantidade, url, token) -> _Evento | None:
    global _avisou_configuracao
    if status not in STATUS_VALIDOS:
        log.warning("status inválido: %r", status)
        return None
    url = (url or os.getenv("PAINEL_ROBOS_URL") or "").rstrip("/")
    token = token or os.getenv("PAINEL_ROBOS_TOKEN") or ""
    if not url or not token:
        if not _avisou_configuracao:
            _avisou_configuracao = True
            log.warning(
                "PAINEL_ROBOS_URL e PAINEL_ROBOS_TOKEN precisam estar definidas; "
                "os eventos deste robô não serão enviados ao painel"
            )
        return None
    if quantidade is not None:
        try:
            quantidade = max(0, int(quantidade))
        except (TypeError, ValueError):
            log.warning("quantidade inválida: %r", quantidade)
            quantidade = None
    mensagem = str(mensagem)[:2000] if mensagem else None
    return _Evento(url, token, robo_id, status, mensagem, quantidade)


def _repetido(ev: _Evento, agora: float) -> bool:
    """A working/idle equal to the last one, within REPETIDO_S. Caller holds
    the lock."""
    if ev.status not in ("working", "idle"):
        return False
    ultimo = _ultimo.get((ev.url, ev.robo_id))
    return ultimo is not None and ultimo[:2] == (ev.status, ev.mensagem) and agora - ultimo[2] < REPETIDO_S


def enviar_evento(
    robo_id: str,
    status: str,
    mensagem: str | None = None,
    *,
    quantidade: int | None = None,
    url: str | None = None,
    token: str | None = None,
    em_segundo_plano: bool = False,
) -> bool:
    """Envia um evento ao monitor.

    `quantidade`: itens processados na execução (opcional). Usada no cálculo
    de economia dos robôs configurados "por item"; 0 significa que não havia
    nada para processar e não conta economia.

    Sem `em_segundo_plano`, espera a resposta (até 3 segundos) e retorna True
    se o monitor aceitou. Com `em_segundo_plano=True`, um working/idle entra
    na fila de envio e a função retorna na hora; um success/error é enviado
    na hora e, se não chegar, entra na fila para ser reenviado (retorna True
    se foi aceito ou ficou para reenvio).

    Nunca levanta exceção: o painel é só visualização e não pode atrapalhar
    a execução do robô. Um "working"/"idle" repetido em menos de 1 segundo não
    é reenviado (retorna True); durante uma pausa por limite excedido o
    evento é descartado (retorna False).
    """
    try:
        ev = _preparar(robo_id, status, mensagem, quantidade, url, token)
        if ev is None:
            return False
        agora = _agora()
        with _trava:
            if _repetido(ev, agora):
                return True
            if agora < _silencio.get((ev.url, ev.robo_id), 0.0):
                return False
            if em_segundo_plano:
                # loops are caught here, before they fill the queue
                if ev.status in ("working", "idle"):
                    _ultimo[(ev.url, ev.robo_id)] = (ev.status, ev.mensagem, agora)
            elif agora < _pausa.get(ev.url, 0.0):
                return False
        if em_segundo_plano:
            if ev.status in ("success", "error"):
                return _enviar_resultado(ev)
            return _enfileirar(ev)
        return _enviar(ev, TIMEOUT_S) == "ok"
    except Exception as e:  # never break the robot
        log.warning("erro inesperado ao enviar o evento: %s", e)
        return False


# ---- background sending -----------------------------------------------------


def _garantir_fila():
    global _fila, _trabalhador, _pid
    with _trava:
        if _fila is None or _pid != os.getpid() or not _trabalhador.is_alive():
            _fila = queue.Queue(maxsize=FILA_MAX)
            _pid = os.getpid()
            _trabalhador = threading.Thread(target=_trabalhar, args=(_fila,), name="painel_robos", daemon=True)
            _trabalhador.start()
        return _fila


def _enviar_resultado(ev: _Evento) -> bool:
    """A success/error goes right away, not behind the queue: the request
    reaches the monitor even if the process ends right after. If it doesn't
    arrive, the background thread tries again (same id_envio)."""
    with _trava:
        _finais[(ev.url, ev.robo_id)] = ev.seq  # older queued working/idle are stale now
        pausado = _agora() < _pausa.get(ev.url, 0.0)
    if not pausado:
        resultado = _enviar(ev, TIMEOUT_S)
        if resultado != "falha":
            return resultado == "ok"
    return _enfileirar(ev)


def _enfileirar(ev: _Evento) -> bool:
    try:
        _garantir_fila().put_nowait(ev)
        return True
    except queue.Full:
        log.warning("fila de envio cheia (%s eventos); evento %s do robô %s descartado", FILA_MAX, ev.status, ev.robo_id)
        return False


def _trabalhar(fila) -> None:
    while True:
        ev = fila.get()
        try:
            _entregar(ev)
        except Exception as e:  # keep the thread alive whatever happens
            log.warning("erro inesperado ao enviar o evento: %s", e)
        finally:
            fila.task_done()


def _entregar(ev: _Evento) -> None:
    """Sends one queued event, in order. A success/error is tried again on
    network failures (the monitor stores a resend only once, by id_envio);
    a working/idle that can't go now is dropped, since it would be stale."""
    final = ev.status in ("success", "error")
    if not final:
        with _trava:
            if _finais.get((ev.url, ev.robo_id), -1) > ev.seq:
                return  # the run already ended: this "working" is stale
    esperas = ESPERAS_REENVIO_S if final else ()
    # a result handed over here already had its first try
    inicio = 1 if final else 0
    for tentativa in range(inicio, len(esperas) + 1):
        if tentativa:
            _dormir(esperas[tentativa - 1])
        with _trava:
            pausa = _pausa.get(ev.url, 0.0) - _agora()
            silencio = _silencio.get((ev.url, ev.robo_id), 0.0) - _agora()
        if silencio > 0:
            return  # over the limit: the monitor asked us to stop for a while
        if pausa > 0:
            if not final:
                return
            _dormir(pausa)
        if _enviar(ev, TIMEOUT_SEGUNDO_PLANO_S) != "falha":
            return
    log.warning("evento %s do robô %s não foi entregue depois de várias tentativas", ev.status, ev.robo_id)


def esperar_envios(timeout: float = 5.0) -> bool:
    """Espera os eventos em segundo plano serem enviados, por no máximo
    `timeout` segundos. Retorna True se não sobrou nada na fila. Chamada
    sozinha quando o programa termina."""
    fila = _fila
    if fila is None or _pid != os.getpid():
        return True
    fim = time.monotonic() + timeout
    with fila.all_tasks_done:
        while fila.unfinished_tasks:
            resta = fim - time.monotonic()
            if resta <= 0:
                return False
            fila.all_tasks_done.wait(resta)
    return True


def _ao_sair() -> None:
    try:
        if not esperar_envios(_espera_saida()):
            log.warning("o programa terminou com eventos ainda não enviados ao monitor")
    except Exception:
        pass


atexit.register(_ao_sair)


class execucao:
    """Context manager / decorator que reporta o início e o fim da execução.

    Dentro do bloco, `ex.quantidade = n` informa quantos itens a execução
    processou; o valor vai junto com o "success" no fim. O "working" vai em
    segundo plano (o robô não espera); o resultado do fim é enviado na hora
    (até 3 segundos) e reenviado em segundo plano se não chegar.
    `em_segundo_plano=False` faz cada envio esperar a resposta, sem reenvio.
    """

    def __init__(
        self,
        robo_id: str,
        *,
        url: str | None = None,
        token: str | None = None,
        em_segundo_plano: bool = True,
    ):
        self.robo_id = robo_id
        self.url = url
        self.token = token
        self.em_segundo_plano = em_segundo_plano
        self.quantidade: int | None = None

    def _enviar(self, status, mensagem=None, quantidade=None):
        enviar_evento(
            self.robo_id,
            status,
            mensagem,
            quantidade=quantidade,
            url=self.url,
            token=self.token,
            em_segundo_plano=self.em_segundo_plano,
        )

    def __enter__(self):
        self._enviar("working")
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self._enviar("success", quantidade=self.quantidade)
        else:
            mensagem = f"{exc_type.__name__}: {exc}" if str(exc) else exc_type.__name__
            self._enviar("error", mensagem)
        return False  # never swallow the robot's exception

    def __call__(self, func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            with execucao(
                self.robo_id, url=self.url, token=self.token, em_segundo_plano=self.em_segundo_plano
            ):
                return func(*args, **kwargs)

        return wrapper


# ---- configuration test ------------------------------------------------------


def diagnosticar(robo_id: str, *, url: str | None = None, token: str | None = None, saida=print) -> bool:
    """Testa a configuração passo a passo e diz o que corrigir. Envia um
    "working" e um "success" de teste (o robô aparece no escritório).
    Retorna True se tudo deu certo."""

    def ok(texto):
        saida(f"[ok]   {texto}")

    def erro(texto, dica=""):
        saida(f"[ERRO] {texto}")
        if dica:
            saida(f"       {dica}")
        return False

    saida(f"painel_robos {VERSAO} (Python {platform.python_version()}, {platform.system()})")
    url = (url or os.getenv("PAINEL_ROBOS_URL") or "").rstrip("/")
    token = (token or os.getenv("PAINEL_ROBOS_TOKEN") or "").strip()
    if not url:
        return erro(
            "PAINEL_ROBOS_URL não está definida",
            "defina o endereço do painel, ex.: https://suaempresa.seudominio.com.br",
        )
    if not token:
        return erro("PAINEL_ROBOS_TOKEN não está definida", "crie um token em Administração > Integração > Tokens de API")
    ok(f"variáveis definidas: {url} (token {token[:10]}...)")
    if not url.startswith(("https://", "http://localhost", "http://127.0.0.1")):
        return erro("o endereço deve começar com https://", f"use https://... no lugar de {url}")

    # 1. reaching the panel (DNS, proxy, certificate, Cloudflare)
    try:
        with _abrir(urllib.request.Request(f"{url}/api/saude"), 10) as resp:
            resp.read()
        extra = " (certificados do pacote certifi)" if _contexto_ssl is not None else ""
        ok(f"painel alcançado com HTTPS válido{extra}")
    except urllib.error.HTTPError as e:
        corpo = e.read().decode("utf-8", "replace")
        return erro("o painel respondeu com erro", explicar_recusa(e.code, corpo, robo_id))
    except Exception as e:
        if _erro_de_certificado(e):
            return erro("certificado do painel não validado", DICA_CERTIFICADO)
        return erro(
            f"não foi possível alcançar o painel: {getattr(e, 'reason', e)}",
            "confira o endereço em PAINEL_ROBOS_URL e se a rede permite acesso a ele (proxy, firewall)",
        )

    # 2. token and robot id, with a test run
    for status, mensagem in (("working", "Teste de integração"), ("success", "Teste de integração")):
        ev = _Evento(url, token, robo_id, status, mensagem, None)
        try:
            with _abrir(_requisicao(ev), 10) as resp:
                resp.read()
        except urllib.error.HTTPError as e:
            corpo = e.read().decode("utf-8", "replace")
            return erro(f"o painel recusou o evento {status}", explicar_recusa(e.code, corpo, robo_id))
        except Exception as e:
            return erro(f"falha ao enviar o evento {status}: {getattr(e, 'reason', e)}")
        if status == "working":
            time.sleep(1)  # time to see it working in the office
    ok(f"token e robô '{robo_id}' aceitos: o robô aparece no escritório com um sucesso de teste")
    return True


if __name__ == "__main__":
    # Teste da configuração, na máquina do robô:
    #   python painel_robos.py rpa_conciliacao
    import sys

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if len(sys.argv) != 2:
        print("uso: python painel_robos.py <id_do_robo>")
        sys.exit(2)
    sys.exit(0 if diagnosticar(sys.argv[1]) else 1)
