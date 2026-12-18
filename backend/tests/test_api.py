"""API tests, focused on isolation between clients.

Run from the backend folder:  python -m pytest -q
"""

import os
import tempfile

# configure before the app is imported
_DB_DIR = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{os.path.join(_DB_DIR, 'test.db')}"
os.environ["ADMIN_PASSWORD"] = "admin-senha-123"
os.environ["SEED_DEMO"] = "0"
os.environ["SIMULADOR"] = ""
os.environ["BASE_DOMAIN"] = "localhost"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
import alertas_erro  # noqa: E402

# the tests run the alert rounds themselves (no background e-mails)
alertas_erro.INTERVALO_S = 10**6

ADMIN = {"email": "admin@colmeiarpa.local", "senha": "admin-senha-123"}

import dois_fatores  # noqa: E402

# The tests' TOTP clock: each code moves it one 30s step forward, so logging
# in again right away doesn't hit the "code already used" rule.
_RELOGIO = [dois_fatores.agora()]
dois_fatores.agora = lambda: _RELOGIO[0]
_SEGREDOS: dict[str, str] = {}

# The site (landing/) is optional: the Community copy has none, and its own
# tests are skipped there
precisa_do_site = pytest.mark.skipif(
    not (main.config.LANDING_DIR / "index.html").is_file(), reason="sem o site (landing/)"
)


def codigo_totp(email: str) -> str:
    _RELOGIO[0] += dois_fatores.PASSO_S
    return dois_fatores.codigo_atual(_SEGREDOS[email])


def concluir_2fa(client: TestClient, email: str, resposta: dict):
    """The code step of a Colmeia RPA admin's login (setting it up the first
    time). Returns the confirm/verify response."""
    desafio = resposta["desafio"]
    if resposta["etapa"] == "configurar":
        cfg = client.post("/api/auth/2fa/configurar", json={"desafio": desafio})
        assert cfg.status_code == 200, cfg.text
        _SEGREDOS[email] = cfg.json()["segredo"]
        return client.post("/api/auth/2fa/confirmar", json={"desafio": desafio, "codigo": codigo_totp(email)})
    return client.post("/api/auth/2fa/verificar", json={"desafio": desafio, "codigo": codigo_totp(email)})


def entrar(client: TestClient, email: str, senha: str) -> TestClient:
    r = client.post("/api/auth/login", json={"email": email, "senha": senha})
    assert r.status_code == 200, r.text
    if r.json().get("etapa"):
        r = concluir_2fa(client, email, r.json())
        assert r.status_code == 200, r.text
    return client


@pytest.fixture(scope="module")
def ambiente():
    """Two clients (alfa, beta), each with an admin, a viewer, a sector, a
    robot and an API token."""
    with TestClient(main.app) as dw:
        entrar(dw, **ADMIN)
        dados = {}
        for slug in ("alfa", "beta"):
            c = dw.post("/api/admin/clientes", json={"slug": slug, "nome": slug.title(), "cor": "#123456"})
            assert c.status_code == 201, c.text
            dw.post("/api/auth/cliente-ativo", json={"cliente_id": c.json()["id"]})
            assert dw.post("/api/setores", json={"nome": "Financeiro"}).status_code == 201
            r = dw.post("/api/robos", json={"nome": "Robô Conciliação", "setor": "Financeiro", "id": "rpa_conc"})
            assert r.status_code == 201, r.text
            for perfil in ("admin", "visualizador"):
                u = dw.post(
                    "/api/usuarios",
                    json={"nome": f"{perfil} {slug}", "email": f"{perfil}@{slug}.com", "perfil": perfil, "senha": "abelha-zumbi-73"},
                )
                assert u.status_code == 201, u.text
            token = dw.post("/api/tokens", json={"nome": "Robôs"}).json()["token"]
            dados[slug] = {"id": c.json()["id"], "token": token}
        yield dw, dados


def cliente_http(slug: str | None = None) -> TestClient:
    base = f"http://{slug}.localhost" if slug else "http://localhost"
    return TestClient(main.app, base_url=base)


def test_sem_login_nao_ve_nada(ambiente):
    with cliente_http() as c:
        assert c.get("/api/robos").status_code == 401
        assert c.get("/api/eventos").status_code == 401


def test_senha_errada(ambiente):
    with cliente_http() as c:
        r = c.post("/api/auth/login", json={"email": "admin@alfa.com", "senha": "errada"})
        assert r.status_code == 401


def test_usuario_ve_apenas_o_proprio_cliente(ambiente):
    _, dados = ambiente
    with cliente_http() as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        me = c.get("/api/auth/me").json()
        assert me["cliente"]["slug"] == "alfa"
        assert me["pode_trocar_cliente"] is False
        # cannot switch to another client
        r = c.post("/api/auth/cliente-ativo", json={"cliente_id": dados["beta"]["id"]})
        assert r.status_code == 403


def test_usuario_nao_entra_no_endereco_de_outro_cliente(ambiente):
    with cliente_http("beta") as c:
        r = c.post("/api/auth/login", json={"email": "admin@alfa.com", "senha": "abelha-zumbi-73"})
        assert r.status_code == 403
    # a session from the right address doesn't work on the wrong one either
    with cliente_http("alfa") as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        cookie = c.cookies.get("sessao")
    with cliente_http("beta") as c:
        c.cookies.set("sessao", cookie)
        assert c.get("/api/robos").status_code == 403


def test_token_de_um_cliente_nao_alcanca_robo_de_outro(ambiente):
    dw, dados = ambiente
    # both clients have a robot "rpa_conc"; alfa's token must only touch alfa's
    with cliente_http() as robo:
        r = robo.post(
            "/api/eventos",
            json={"robo_id": "rpa_conc", "status": "error", "mensagem": "falhou"},
            headers={"X-Token": dados["alfa"]["token"]},
        )
        assert r.status_code == 204
    with cliente_http() as c:
        entrar(c, "admin@beta.com", "abelha-zumbi-73")
        assert all(e["status"] != "error" for e in c.get("/api/eventos").json())
        assert c.get("/api/robos").json()[0]["status"] == "idle"
    with cliente_http() as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        eventos = c.get("/api/eventos").json()
        assert eventos[-1]["status"] == "error" and eventos[-1]["mensagem"] == "falhou"


def test_token_invalido_ou_revogado(ambiente):
    dw, dados = ambiente
    with cliente_http() as robo:
        corpo = {"robo_id": "rpa_conc", "status": "working"}
        assert robo.post("/api/eventos", json=corpo).status_code == 401
        assert robo.post("/api/eventos", json=corpo, headers={"X-Token": "crpa_falso"}).status_code == 401
        assert robo.post("/api/eventos", json={"robo_id": "rpa_conc", "status": "x"},
                         headers={"X-Token": dados["alfa"]["token"]}).status_code == 422
        assert robo.post("/api/eventos", json={"robo_id": "nao_existe", "status": "working"},
                         headers={"X-Token": dados["alfa"]["token"]}).status_code == 404

    with cliente_http() as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        novo = c.post("/api/tokens", json={"nome": "Temporário"}).json()
        assert c.delete(f"/api/tokens/{novo['id']}").status_code == 200
    with cliente_http() as robo:
        r = robo.post("/api/eventos", json={"robo_id": "rpa_conc", "status": "working"}, headers={"X-Token": novo["token"]})
        assert r.status_code == 401


def test_admin_nao_mexe_em_dados_de_outro_cliente(ambiente):
    dw, dados = ambiente
    with cliente_http() as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        # beta's users and tokens are invisible and untouchable
        ids_alfa = {u["id"] for u in c.get("/api/usuarios").json()}
        with cliente_http() as b:
            entrar(b, "admin@beta.com", "abelha-zumbi-73")
            usuarios_beta = b.get("/api/usuarios").json()
            tokens_beta = b.get("/api/tokens").json()
        assert not ids_alfa & {u["id"] for u in usuarios_beta}
        assert c.delete(f"/api/usuarios/{usuarios_beta[0]['id']}").status_code == 404
        assert c.delete(f"/api/tokens/{tokens_beta[0]['id']}").status_code == 404
        # and client administration is Colmeia RPA-only
        assert c.get("/api/admin/clientes").status_code == 403


def test_visualizador_nao_edita(ambiente):
    with cliente_http() as c:
        entrar(c, "visualizador@alfa.com", "abelha-zumbi-73")
        assert c.get("/api/robos").status_code == 200
        assert c.post("/api/setores", json={"nome": "RH"}).status_code == 403
        assert c.post("/api/robos", json={"nome": "X", "setor": "Financeiro"}).status_code == 403
        assert c.get("/api/tokens").status_code == 403
        assert c.get("/api/usuarios").status_code == 403


def test_websocket_entrega_so_eventos_do_proprio_cliente(ambiente):
    _, dados = ambiente
    with cliente_http() as c:
        entrar(c, "visualizador@beta.com", "abelha-zumbi-73")
        # the test client doesn't attach its cookie jar to websockets (browsers do)
        with c.websocket_connect("/api/ws", headers={"cookie": f"sessao={c.cookies.get('sessao')}"}) as ws:
            with cliente_http() as robo:
                # alfa first, then beta: the first message beta sees must be beta's
                robo.post("/api/eventos", json={"robo_id": "rpa_conc", "status": "working", "mensagem": "alfa"},
                          headers={"X-Token": dados["alfa"]["token"]})
                robo.post("/api/eventos", json={"robo_id": "rpa_conc", "status": "success", "mensagem": "beta"},
                          headers={"X-Token": dados["beta"]["token"]})
            msg = ws.receive_json()
            assert msg["mensagem"] == "beta"


def test_id_do_robo_unico_por_cliente(ambiente):
    with cliente_http() as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        r = c.post("/api/robos", json={"nome": "Outro", "setor": "Financeiro", "id": "rpa_conc"})
        assert r.status_code == 400
        r = c.post("/api/robos", json={"nome": "Robô Boletos", "setor": "Financeiro"})
        assert r.status_code == 201 and r.json()["id"] == "rpa_robo_boletos"
        assert c.post("/api/robos", json={"nome": "X", "setor": "Financeiro", "id": "ID Inválido!"}).status_code == 400


def test_aparencia_do_robo(ambiente):
    with cliente_http() as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        # robots start as bees unless another look is chosen
        assert c.get("/api/robos").json()[0]["aparencia"] == "abelha"
        r = c.post("/api/robos", json={"nome": "Clássico", "setor": "Financeiro", "aparencia": "classico"})
        assert r.status_code == 201 and r.json()["aparencia"] == "classico"
        assert c.put("/api/robos/rpa_classico", json={"aparencia": "cobra"}).json()["aparencia"] == "cobra"
        assert c.put("/api/robos/rpa_classico", json={"aparencia": "abelha"}).json()["aparencia"] == "abelha"
        assert c.put("/api/robos/rpa_classico", json={"aparencia": "dragao"}).status_code == 422
        assert c.post("/api/robos", json={"nome": "X", "setor": "Financeiro", "aparencia": "dragao"}).status_code == 422
        # another client can't change it
        with cliente_http() as b:
            entrar(b, "admin@beta.com", "abelha-zumbi-73")
            assert b.put("/api/robos/rpa_classico", json={"aparencia": "classico"}).status_code == 404
        assert c.delete("/api/robos/rpa_classico").status_code == 200


def test_admin_geral_troca_de_cliente(ambiente):
    dw, dados = ambiente
    for slug in ("alfa", "beta"):
        dw.post("/api/auth/cliente-ativo", json={"cliente_id": dados[slug]["id"]})
        assert dw.get("/api/auth/me").json()["cliente"]["slug"] == slug


def test_marca_publica_pelo_endereco(ambiente):
    with cliente_http("alfa") as c:
        assert c.get("/api/publico/marca").json()["nome"] == "Alfa"
    with cliente_http() as c:
        assert c.get("/api/publico/marca").json()["nome"] == "Colmeia RPA"


def test_decoracao_por_setor(ambiente):
    sofa = {"itens": [{"tipo": "coffee", "x": 0.25, "y": 0.6}, {"tipo": "plant", "x": 0.9, "y": 0.2}]}
    with cliente_http() as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        # nothing arranged yet: every sector uses the automatic decoration
        assert c.get("/api/decoracao").json() == {}
        r = c.put("/api/decoracao/Financeiro", json=sofa)
        assert r.status_code == 200, r.text
        assert c.get("/api/decoracao").json() == {"Financeiro": sofa["itens"]}
        # an emptied room stays empty (it doesn't fall back to automatic)
        assert c.put("/api/decoracao/Financeiro", json={"itens": []}).status_code == 200
        assert c.get("/api/decoracao").json() == {"Financeiro": []}
        # invalid pieces and positions are refused
        assert c.put("/api/decoracao/Financeiro", json={"itens": [{"tipo": "piano", "x": 0.5, "y": 0.5}]}).status_code == 400
        # the sofa and the safe left the catalog
        assert c.put("/api/decoracao/Financeiro", json={"itens": [{"tipo": "sofa", "x": 0.5, "y": 0.5}]}).status_code == 400
        assert c.put("/api/decoracao/Financeiro", json={"itens": [{"tipo": "safe", "x": 0.5, "y": 0.5}]}).status_code == 400
        assert c.put("/api/decoracao/Financeiro", json={"itens": [{"tipo": "coffee", "x": 1.5, "y": 0.5}]}).status_code == 422
        assert c.put("/api/decoracao/Inexistente", json=sofa).status_code == 404
        # back to automatic
        assert c.delete("/api/decoracao/Financeiro").status_code == 200
        assert c.get("/api/decoracao").json() == {}


def test_decoracao_antiga_troca_cofre_e_tira_sofa(ambiente):
    from db import Cliente, DecoracaoSetor, SessionLocal, Setor
    from sqlalchemy import select

    with cliente_http() as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        c.put("/api/decoracao/Financeiro", json={"itens": [{"tipo": "plant", "x": 0.5, "y": 0.5}]})
        # a decoration saved before the catalog changed
        with SessionLocal() as db:
            alfa = db.scalar(select(Cliente).where(Cliente.slug == "alfa"))
            setor = db.scalar(select(Setor).where(Setor.nome == "Financeiro", Setor.cliente_id == alfa.id))
            db.get(DecoracaoSetor, setor.id).itens = [
                {"tipo": "safe", "x": 0.2, "y": 0.4},
                {"tipo": "sofa", "x": 0.6, "y": 0.4},
                {"tipo": "plant", "x": 0.9, "y": 0.9},
            ]
            db.commit()
        assert c.get("/api/decoracao").json()["Financeiro"] == [
            {"tipo": "coffee", "x": 0.2, "y": 0.4},
            {"tipo": "plant", "x": 0.9, "y": 0.9},
        ]
        c.delete("/api/decoracao/Financeiro")


def test_decoracao_isolada_entre_clientes(ambiente):
    with cliente_http() as a:
        entrar(a, "admin@alfa.com", "abelha-zumbi-73")
        assert a.put("/api/decoracao/Financeiro", json={"itens": [{"tipo": "cabinet", "x": 0.1, "y": 0.5}]}).status_code == 200
        with cliente_http() as b:
            entrar(b, "admin@beta.com", "abelha-zumbi-73")
            assert b.get("/api/decoracao").json() == {}
        a.delete("/api/decoracao/Financeiro")


def test_visualizador_nao_muda_decoracao(ambiente):
    with cliente_http() as c:
        entrar(c, "visualizador@alfa.com", "abelha-zumbi-73")
        assert c.get("/api/decoracao").status_code == 200
        assert c.put("/api/decoracao/Financeiro", json={"itens": []}).status_code == 403
        assert c.delete("/api/decoracao/Financeiro").status_code == 403


def test_decoracao_sai_junto_com_o_setor(ambiente):
    with cliente_http() as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        assert c.post("/api/setores", json={"nome": "Jurídico"}).status_code == 201
        c.put("/api/decoracao/Jurídico", json={"itens": [{"tipo": "bookshelf", "x": 0.2, "y": 0.3}]})
        assert "Jurídico" in c.get("/api/decoracao").json()
        assert c.delete("/api/setores/Jurídico").status_code == 200
        assert "Jurídico" not in c.get("/api/decoracao").json()
        # a new sector with the same name starts with the automatic decoration
        assert c.post("/api/setores", json={"nome": "Jurídico"}).status_code == 201
        assert "Jurídico" not in c.get("/api/decoracao").json()
        c.delete("/api/setores/Jurídico")


def test_piso_por_setor(ambiente):
    with cliente_http() as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        # nothing picked yet: every room uses the automatic floor
        assert c.get("/api/pisos").json() == {}
        r = c.put("/api/pisos/Financeiro", json={"material": "concrete", "cor": 2})
        assert r.status_code == 200, r.text
        assert c.get("/api/pisos").json() == {"Financeiro": {"material": "concrete", "cor": 2}}
        # without a color the room keeps its automatic one
        assert c.put("/api/pisos/Financeiro", json={"material": "wood"}).status_code == 200
        assert c.get("/api/pisos").json() == {"Financeiro": {"material": "wood", "cor": None}}
        # unknown floors, colors outside the palette and unknown sectors are refused
        assert c.put("/api/pisos/Financeiro", json={"material": "marble"}).status_code == 400
        assert c.put("/api/pisos/Financeiro", json={"material": "tile", "cor": 5}).status_code == 422
        assert c.put("/api/pisos/Inexistente", json={"material": "tile"}).status_code == 404
        # back to automatic
        assert c.delete("/api/pisos/Financeiro").status_code == 200
        assert c.get("/api/pisos").json() == {}


def test_piso_isolado_entre_clientes(ambiente):
    with cliente_http() as a:
        entrar(a, "admin@alfa.com", "abelha-zumbi-73")
        assert a.put("/api/pisos/Financeiro", json={"material": "tile", "cor": 0}).status_code == 200
        with cliente_http() as b:
            entrar(b, "admin@beta.com", "abelha-zumbi-73")
            assert b.get("/api/pisos").json() == {}
            # the other client's sector name doesn't reach alfa's room
            b.put("/api/pisos/Financeiro", json={"material": "wood"})
            assert a.get("/api/pisos").json() == {"Financeiro": {"material": "tile", "cor": 0}}
            b.delete("/api/pisos/Financeiro")
        a.delete("/api/pisos/Financeiro")


def test_visualizador_nao_muda_piso(ambiente):
    with cliente_http() as c:
        entrar(c, "visualizador@alfa.com", "abelha-zumbi-73")
        assert c.get("/api/pisos").status_code == 200
        assert c.put("/api/pisos/Financeiro", json={"material": "wood"}).status_code == 403
        assert c.delete("/api/pisos/Financeiro").status_code == 403


def test_piso_sai_junto_com_o_setor(ambiente):
    with cliente_http() as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        assert c.post("/api/setores", json={"nome": "Jurídico"}).status_code == 201
        assert c.put("/api/pisos/Jurídico", json={"material": "concrete"}).status_code == 200
        assert c.delete("/api/setores/Jurídico").status_code == 200
        assert c.post("/api/setores", json={"nome": "Jurídico"}).status_code == 201
        assert "Jurídico" not in c.get("/api/pisos").json()
        c.delete("/api/setores/Jurídico")


def test_layout_das_salas(ambiente):
    sala = {"setor": "Financeiro", "x": 0, "y": 0, "largura": 320, "altura": 240}
    with cliente_http() as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        # nothing placed yet: the office uses the automatic layout
        assert c.get("/api/layout").json() == {}
        assert c.post("/api/setores", json={"nome": "Jurídico"}).status_code == 201
        outra = {"setor": "Jurídico", "x": 0, "y": 320, "largura": 200, "altura": 400}
        r = c.put("/api/layout", json={"salas": [sala, outra]})
        assert r.status_code == 200, r.text
        assert c.get("/api/layout").json() == {
            "Financeiro": {"x": 0, "y": 0, "largura": 320, "altura": 240},
            "Jurídico": {"x": 0, "y": 320, "largura": 200, "altura": 400},
        }
        # rooms on top of each other, unknown or repeated sectors, tiny rooms
        em_cima = {**outra, "y": 100}
        assert c.put("/api/layout", json={"salas": [sala, em_cima]}).status_code == 400
        assert c.put("/api/layout", json={"salas": [sala, sala]}).status_code == 400
        assert c.put("/api/layout", json={"salas": [{**sala, "setor": "Inexistente"}]}).status_code == 404
        assert c.put("/api/layout", json={"salas": [{**sala, "largura": 50}]}).status_code == 422
        assert c.put("/api/layout", json={"salas": [{**sala, "x": -40}]}).status_code == 422
        # a deleted sector takes its room along
        assert c.delete("/api/setores/Jurídico").status_code == 200
        assert list(c.get("/api/layout").json()) == ["Financeiro"]
        # back to automatic
        assert c.delete("/api/layout").status_code == 200
        assert c.get("/api/layout").json() == {}


def test_layout_isolado_entre_clientes(ambiente):
    sala = {"setor": "Financeiro", "x": 40, "y": 0, "largura": 200, "altura": 200}
    with cliente_http() as a:
        entrar(a, "admin@alfa.com", "abelha-zumbi-73")
        assert a.put("/api/layout", json={"salas": [sala]}).status_code == 200
        with cliente_http() as b:
            entrar(b, "admin@beta.com", "abelha-zumbi-73")
            assert b.get("/api/layout").json() == {}
            # saving or resetting its own layout never touches the other client's
            assert b.put("/api/layout", json={"salas": [{**sala, "x": 0}]}).status_code == 200
            assert b.delete("/api/layout").status_code == 200
        assert a.get("/api/layout").json() == {"Financeiro": {"x": 40, "y": 0, "largura": 200, "altura": 200}}
        a.delete("/api/layout")


def test_visualizador_nao_muda_layout(ambiente):
    with cliente_http() as c:
        entrar(c, "visualizador@alfa.com", "abelha-zumbi-73")
        assert c.get("/api/layout").status_code == 200
        assert c.put("/api/layout", json={"salas": []}).status_code == 403
        assert c.delete("/api/layout").status_code == 403


def test_evento_de_teste_pelo_painel(ambiente):
    with cliente_http() as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        r = c.post("/api/robos/rpa_conc/teste", json={"status": "working"})
        assert r.status_code == 204, r.text
        ultimo = c.get("/api/eventos", params={"robo_id": "rpa_conc"}).json()[-1]
        assert ultimo["status"] == "working" and "Teste enviado pelo painel" in ultimo["mensagem"]
        assert c.post("/api/robos/rpa_conc/teste", json={"status": "voando"}).status_code == 422
        assert c.post("/api/robos/nao_existe/teste", json={"status": "success"}).status_code == 404
        c.post("/api/robos/rpa_conc/teste", json={"status": "idle"})
    # viewers can't fire test events
    with cliente_http() as v:
        entrar(v, "visualizador@alfa.com", "abelha-zumbi-73")
        assert v.post("/api/robos/rpa_conc/teste", json={"status": "success"}).status_code == 403


def test_token_novo_usa_prefixo_colmeia(ambiente):
    with cliente_http() as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        t = c.post("/api/tokens", json={"nome": "Prefixo"}).json()
        assert t["token"].startswith("crpa_")
        c.delete(f"/api/tokens/{t['id']}")


# ---- deleting a client (Clientes) -------------------------------------------------


def test_excluir_cliente_apaga_tudo_e_corta_o_token_na_hora(ambiente):
    from sqlalchemy import func, select

    from db import Cliente, Evento, ResumoDiario, Robo, SessionLocal, Setor, TokenApi, Usuario

    dw, dados = ambiente
    c = dw.post("/api/admin/clientes", json={"slug": "omega", "nome": "Ômega Teste", "cor": "#123456"})
    assert c.status_code == 201, c.text
    omega = c.json()["id"]
    dw.post("/api/auth/cliente-ativo", json={"cliente_id": omega})
    assert dw.post("/api/setores", json={"nome": "Geral"}).status_code == 201
    assert dw.post("/api/robos", json={"nome": "Robô Ômega", "setor": "Geral", "id": "rpa_omega"}).status_code == 201
    u = dw.post("/api/usuarios", json={"nome": "Admin Ômega", "email": "admin@omega.com", "perfil": "admin", "senha": "abelha-zumbi-73"})
    assert u.status_code == 201, u.text
    token = dw.post("/api/tokens", json={"nome": "Robôs"}).json()["token"]
    with cliente_http() as robo:
        # the token is now trusted from memory (limites.py)
        evento = {"robo_id": "rpa_omega", "status": "success"}
        assert robo.post("/api/eventos", json=evento, headers={"X-Token": token}).status_code == 204
    pessoa = entrar(cliente_http("omega"), "admin@omega.com", "abelha-zumbi-73")
    assert pessoa.get("/api/auth/me").status_code == 200
    # what the confirmation modal shows (team only)
    resumo = dw.get(f"/api/admin/clientes/{omega}/exclusao").json()
    assert resumo == {"slug": "omega", "usuarios": 1, "robos": 1, "eventos": 1}
    assert pessoa.get(f"/api/admin/clientes/{omega}/exclusao").status_code == 403

    # only the Colmeia RPA team, and only with the address typed
    with cliente_http("alfa") as admin_alfa:
        entrar(admin_alfa, "admin@alfa.com", "abelha-zumbi-73")
        assert admin_alfa.request("DELETE", f"/api/admin/clientes/{omega}", json={"confirmacao": "omega"}).status_code == 403
    r = dw.request("DELETE", f"/api/admin/clientes/{omega}", json={"confirmacao": "Ômega Teste"})
    assert r.status_code == 400 and "omega" in r.json()["detail"]
    assert dw.request("DELETE", f"/api/admin/clientes/{omega}", json={}).status_code == 422

    r = dw.request("DELETE", f"/api/admin/clientes/{omega}", json={"confirmacao": " OMEGA "})
    assert r.status_code == 200, r.text
    with cliente_http() as robo:
        assert robo.post("/api/eventos", json=evento, headers={"X-Token": token}).status_code == 401
    assert pessoa.get("/api/auth/me").status_code == 401
    pessoa.close()
    with SessionLocal() as db:
        assert db.get(Cliente, omega) is None
        for tabela in (Usuario, Robo, Setor, Evento, TokenApi, ResumoDiario):
            assert db.scalar(select(func.count()).select_from(tabela).where(tabela.cliente_id == omega)) == 0, tabela
    # the others stay; the team's session that had it picked still works
    slugs = {cl["slug"] for cl in dw.get("/api/admin/clientes").json()}
    assert {"alfa", "beta"} <= slugs and "omega" not in slugs
    with cliente_http() as robo:
        assert robo.post("/api/eventos", json=evento | {"robo_id": "rpa_conc"}, headers={"X-Token": dados["alfa"]["token"]}).status_code == 204
    assert dw.request("DELETE", f"/api/admin/clientes/{omega}", json={"confirmacao": "omega"}).status_code == 404


# ---- savings metrics ------------------------------------------------------------


def _robo_novo(c, codigo: str) -> None:
    r = c.post("/api/robos", json={"nome": codigo, "setor": "Financeiro", "id": codigo})
    assert r.status_code == 201, r.text


def _evento(token: str, codigo: str, status: str, quantidade=None) -> None:
    corpo = {"robo_id": codigo, "status": status}
    if quantidade is not None:
        corpo["quantidade"] = quantidade
    with cliente_http() as robo:
        r = robo.post("/api/eventos", json=corpo, headers={"X-Token": token})
        assert r.status_code == 204, r.text


def _linha(resultado: dict, codigo: str) -> dict:
    return next(l for l in resultado["robos"] if l["id"] == codigo)


def _sem_valor(obj) -> bool:
    """No money figure, hourly cost or cost warning anywhere in the response."""
    texto = str(obj)
    return all(chave not in texto for chave in ("valor_centavos", "custo_hora", "sem_custo"))


def test_economia_por_execucao(ambiente):
    _, dados = ambiente
    token = dados["alfa"]["token"]
    with cliente_http() as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        _robo_novo(c, "rpa_eco_exec")
        f = c.post("/api/metricas/funcoes", json={"nome": "Analista financeiro", "custo_hora_centavos": 6000}).json()
        r = c.put("/api/metricas/robos/rpa_eco_exec", json={"modo": "execucao", "minutos": 30, "funcao_id": f["id"]})
        assert r.status_code == 200, r.text

        _evento(token, "rpa_eco_exec", "working")
        _evento(token, "rpa_eco_exec", "success")  # counts 30 min
        _evento(token, "rpa_eco_exec", "success", 5)  # counts 30 min (quantity doesn't matter here)
        _evento(token, "rpa_eco_exec", "success", 0)  # nothing processed: doesn't count
        _evento(token, "rpa_eco_exec", "error")  # errors never count

        linha = _linha(c.get("/api/metricas/resultados").json(), "rpa_eco_exec")
        assert linha["execucoes"] == 3 and linha["erros"] == 1
        assert linha["horas"] == 1.0
        assert linha["valor_centavos"] == 6000


def test_economia_por_item(ambiente):
    _, dados = ambiente
    token = dados["alfa"]["token"]
    with cliente_http() as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        _robo_novo(c, "rpa_eco_item")
        c.put("/api/metricas/robos/rpa_eco_item", json={"modo": "item", "minutos": 2})

        _evento(token, "rpa_eco_item", "success", 30)  # 60 min
        _evento(token, "rpa_eco_item", "success")  # no quantity: warned, not counted
        _evento(token, "rpa_eco_item", "success", 0)  # nothing to do

        res = c.get("/api/metricas/resultados").json()
        linha = _linha(res, "rpa_eco_item")
        assert linha["horas"] == 1.0 and linha["itens"] == 30
        assert linha["sem_quantidade"] == 1
        # no role picked: hours count, money is flagged as missing
        assert linha["valor_centavos"] is None and linha["sem_custo"] is True
        assert res["avisos"]["sem_quantidade"] >= 1

        # changing the minutes recalculates the past too
        c.put("/api/metricas/robos/rpa_eco_item", json={"modo": "item", "minutos": 4})
        assert _linha(c.get("/api/metricas/resultados").json(), "rpa_eco_item")["horas"] == 2.0


def test_visualizador_ve_horas_mas_nao_valor(ambiente):
    with cliente_http() as v:
        entrar(v, "visualizador@alfa.com", "abelha-zumbi-73")
        res = v.get("/api/metricas/resultados").json()
        assert res["mostra_valor"] is False and _sem_valor(res)
        assert _linha(res, "rpa_eco_exec")["horas"] == 1.0
        # the settings behind the numbers are admin-only
        assert v.get("/api/metricas/funcoes").status_code == 403
        assert v.get("/api/metricas/robos").status_code == 403
        assert v.get("/api/metricas/config").status_code == 403
        assert v.put("/api/metricas/config", json={"mostrar_valor_visualizador": True}).status_code == 403

        with cliente_http() as a:
            entrar(a, "admin@alfa.com", "abelha-zumbi-73")
            assert a.put("/api/metricas/config", json={"mostrar_valor_visualizador": True}).status_code == 200
            res = v.get("/api/metricas/resultados").json()
            assert res["mostra_valor"] is True
            assert _linha(res, "rpa_eco_exec")["valor_centavos"] == 6000
            # money, yes; the hourly cost itself, still never
            assert "custo_hora" not in str(res)
            a.put("/api/metricas/config", json={"mostrar_valor_visualizador": False})
        assert _sem_valor(v.get("/api/metricas/resultados").json())


def test_metricas_isoladas_entre_clientes(ambiente):
    with cliente_http() as a:
        entrar(a, "admin@alfa.com", "abelha-zumbi-73")
        funcao_alfa = a.get("/api/metricas/funcoes").json()[0]["id"]
    with cliente_http() as b:
        entrar(b, "admin@beta.com", "abelha-zumbi-73")
        assert b.get("/api/metricas/funcoes").json() == []
        assert all(not l["id"].startswith("rpa_eco") for l in b.get("/api/metricas/resultados").json()["robos"])
        # beta can't point its robot at alfa's role, nor edit or delete it
        r = b.put("/api/metricas/robos/rpa_conc", json={"modo": "execucao", "minutos": 10, "funcao_id": funcao_alfa})
        assert r.status_code == 404
        assert b.put(f"/api/metricas/funcoes/{funcao_alfa}", json={"nome": "x", "custo_hora_centavos": 1}).status_code == 404
        assert b.delete(f"/api/metricas/funcoes/{funcao_alfa}").status_code == 404
        assert b.put("/api/metricas/robos/rpa_eco_exec", json={"modo": "execucao", "minutos": 1}).status_code == 404


def test_evento_de_teste_nao_conta_economia(ambiente):
    with cliente_http() as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        antes = _linha(c.get("/api/metricas/resultados").json(), "rpa_eco_exec")
        c.post("/api/robos/rpa_eco_exec/teste", json={"status": "working"})
        c.post("/api/robos/rpa_eco_exec/teste", json={"status": "success"})
        depois = _linha(c.get("/api/metricas/resultados").json(), "rpa_eco_exec")
        assert depois["execucoes"] == antes["execucoes"] and depois["horas"] == antes["horas"]


def test_economia_sobrevive_a_limpeza_do_historico(ambiente):
    from sqlalchemy import delete, select

    from db import Evento, ResumoDiario, Robo, SessionLocal
    from metricas import reconstruir_resumos

    with cliente_http() as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        antes = _linha(c.get("/api/metricas/resultados").json(), "rpa_eco_exec")

        # rebuilding from the events gives the same counts (test events skipped)
        with SessionLocal() as db:
            db.execute(delete(ResumoDiario))
            db.commit()
            assert reconstruir_resumos(db) > 0
        assert _linha(c.get("/api/metricas/resultados").json(), "rpa_eco_exec") == antes

        # the events go away with the retention cleanup; the savings stay
        with SessionLocal() as db:
            robo_id = db.scalar(select(Robo.id).where(Robo.codigo == "rpa_eco_exec"))
            db.execute(delete(Evento).where(Evento.robo_id == robo_id))
            db.commit()
        assert _linha(c.get("/api/metricas/resultados").json(), "rpa_eco_exec") == antes


def test_periodos_e_validacao(ambiente):
    from datetime import date, datetime, timezone

    import metricas

    with cliente_http() as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        for p in ("mes_atual", "mes_anterior", "3m", "6m", "12m"):
            assert c.get("/api/metricas/resultados", params={"periodo": p}).status_code == 200
        r = c.get("/api/metricas/resultados", params={"periodo": "personalizado", "de": "2026-01-10", "ate": "2026-01-01"})
        assert r.status_code == 400
        r = c.get("/api/metricas/resultados", params={"periodo": "personalizado", "de": "2026-01-01", "ate": "2026-01-31"})
        assert r.json()["periodo"] == {"de": "2026-01-01", "ate": "2026-01-31"}
        # minutes must be positive; a mode needs minutes
        assert c.put("/api/metricas/robos/rpa_eco_exec", json={"modo": "execucao", "minutos": 0}).status_code == 422
        assert c.put("/api/metricas/robos/rpa_eco_exec", json={"modo": "item"}).status_code == 400

    # the day follows Brasília time: 01:30 UTC on Oct 1st is still Sep 30th there
    assert metricas.dia_local(datetime(2026, 10, 1, 1, 30, tzinfo=timezone.utc)) == date(2026, 9, 30)
    # "last 3 months" ends today and starts the day after the same date 3 months back
    assert metricas._meses_antes(date(2026, 5, 31), 3) == date(2026, 2, 28)


def test_skill_do_claude_por_robo(ambiente):
    import io
    import zipfile

    _, dados = ambiente
    with cliente_http("alfa") as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        r = c.get("/api/robos/rpa_eco_item/skill-claude.zip")
        assert r.status_code == 200, r.text
        assert "skill-colmeia-rpa-rpa_eco_item.zip" in r.headers["content-disposition"]
        z = zipfile.ZipFile(io.BytesIO(r.content))
        assert sorted(z.namelist()) == ["integrar-colmeia-rpa/SKILL.md", "integrar-colmeia-rpa/painel_robos.py"]
        skill = z.read("integrar-colmeia-rpa/SKILL.md").decode()
        assert skill.startswith("---\nname: integrar-colmeia-rpa\n")
        assert "`rpa_eco_item`" in skill and "por item (4 min" in skill
        assert "http://alfa.localhost" in skill
        assert "{{" not in skill  # every placeholder filled
        # never a token: neither this client's nor any value starting with the prefix
        assert dados["alfa"]["token"] not in skill and "crpa_" not in skill

        # an unconfigured robot gets the "choose a mode" version
        skill = zipfile.ZipFile(io.BytesIO(c.get("/api/robos/rpa_conc/skill-claude.zip").content)).read(
            "integrar-colmeia-rpa/SKILL.md"
        ).decode()
        assert "ainda não configurado" in skill

        assert c.get("/api/robos/nao_existe/skill-claude.zip").status_code == 404
    # viewers can't download it, and nobody gets another client's robot
    with cliente_http("alfa") as v:
        entrar(v, "visualizador@alfa.com", "abelha-zumbi-73")
        assert v.get("/api/robos/rpa_conc/skill-claude.zip").status_code == 403
    with cliente_http("beta") as b:
        entrar(b, "admin@beta.com", "abelha-zumbi-73")
        assert b.get("/api/robos/rpa_eco_item/skill-claude.zip").status_code == 404


def test_lista_de_robos_traz_execucoes_de_hoje_so_do_cliente(ambiente):
    dw, dados = ambiente

    def conc(c):
        return next(r for r in c.get("/api/robos").json() if r["id"] == "rpa_conc")

    with cliente_http() as c:
        entrar(c, "admin@beta.com", "abelha-zumbi-73")
        beta_antes = conc(c)["hoje"]
    with cliente_http() as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        alfa_antes = conc(c)["hoje"]
    with cliente_http() as robo:
        for status in ("success", "success", "error"):
            r = robo.post("/api/eventos", json={"robo_id": "rpa_conc", "status": status}, headers={"X-Token": dados["alfa"]["token"]})
            assert r.status_code == 204
    with cliente_http() as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        alfa = conc(c)
        assert alfa["hoje"] == {"sucessos": alfa_antes["sucessos"] + 2, "erros": alfa_antes["erros"] + 1}
        assert alfa["status"] == "error" and alfa["status_em"]
    with cliente_http() as c:
        entrar(c, "admin@beta.com", "abelha-zumbi-73")
        assert conc(c)["hoje"] == beta_antes


def test_periodos_do_painel(monkeypatch):
    from datetime import date

    import metricas

    monkeypatch.setattr(metricas, "hoje", lambda: date(2026, 10, 29))
    assert metricas.resolver_periodo("hoje", None, None) == (date(2026, 10, 29), date(2026, 10, 29))
    assert metricas.resolver_periodo("7d", None, None) == (date(2026, 10, 23), date(2026, 10, 29))
    assert metricas.resolver_periodo("ano", None, None) == (date(2026, 1, 1), date(2026, 10, 29))
    # compared with yesterday, the 7 days before and the same stretch of last year
    assert metricas.periodo_anterior(date(2026, 10, 29), date(2026, 10, 29)) == (date(2026, 10, 28), date(2026, 10, 28))
    assert metricas.periodo_anterior(date(2026, 10, 23), date(2026, 10, 29)) == (date(2026, 10, 16), date(2026, 10, 22))
    assert metricas.periodo_anterior(date(2026, 1, 1), date(2026, 10, 29), ano_passado=True) == (
        date(2025, 1, 1),
        date(2025, 10, 29),
    )


def test_periodo_anterior_para_comparacao():
    from datetime import date

    from metricas import periodo_anterior

    assert periodo_anterior(date(2026, 10, 1), date(2026, 10, 28)) == (date(2026, 9, 1), date(2026, 9, 28))
    assert periodo_anterior(date(2026, 9, 1), date(2026, 9, 30)) == (date(2026, 8, 1), date(2026, 8, 31))
    assert periodo_anterior(date(2026, 3, 1), date(2026, 3, 31)) == (date(2026, 2, 1), date(2026, 2, 28))
    assert periodo_anterior(date(2026, 1, 1), date(2026, 3, 31)) == (date(2025, 10, 1), date(2025, 12, 31))
    assert periodo_anterior(date(2026, 7, 29), date(2026, 10, 28)) == (date(2026, 4, 28), date(2026, 7, 28))


def test_serie_do_grafico_e_comparacao(ambiente):
    with cliente_http() as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        r = c.get("/api/metricas/resultados").json()
        serie = r["serie"]
        assert serie["granularidade"] == "dia"
        assert serie["pontos"][0]["inicio"] == r["periodo"]["de"]
        assert serie["pontos"][-1]["inicio"] == r["periodo"]["ate"]
        assert abs(sum(p["horas"] for p in serie["pontos"]) - r["total"]["horas"]) < 0.05
        assert abs(sum(p["valor_centavos"] for p in serie["pontos"]) - r["total"]["valor_centavos"]) <= len(serie["pontos"])
        assert set(r["anterior"]) == {"periodo", "total"}
        assert c.get("/api/metricas/resultados", params={"periodo": "3m"}).json()["serie"]["granularidade"] == "semana"
        assert c.get("/api/metricas/resultados", params={"periodo": "12m"}).json()["serie"]["granularidade"] == "mes"
    with cliente_http() as c:
        entrar(c, "visualizador@alfa.com", "abelha-zumbi-73")
        for p in ("mes_atual", "12m"):
            assert _sem_valor(c.get("/api/metricas/resultados", params={"periodo": p}).json())


def test_entrar_por_email_leva_ao_endereco_do_cliente(ambiente):
    with cliente_http("app") as c:
        r = c.post("/api/publico/entrar", json={"email": "Admin@Alfa.com"})
        assert r.json() == {"destino": "cliente", "url": "http://alfa.localhost/login.html"}
        r = c.post("/api/publico/entrar", json={"email": "visualizador@beta.com"})
        assert r.json()["url"] == "http://beta.localhost/login.html"
        # the Colmeia RPA team and unknown e-mails get the same answer
        assert c.post("/api/publico/entrar", json={"email": ADMIN["email"]}).json() == {"destino": "aqui"}
        assert c.post("/api/publico/entrar", json={"email": "ninguem@x.com"}).json() == {"destino": "aqui"}


def test_app_e_a_area_da_equipe_colmeia(ambiente):
    with cliente_http("app") as c:
        entrar(c, **ADMIN)
        me = c.get("/api/auth/me").json()
        assert me["pode_trocar_cliente"] is True
        assert len(me["clientes"]) >= 2
        assert c.get("/api/publico/marca").json()["slug"] is None


def test_endereco_reservado_nao_vira_cliente(ambiente):
    dw, _ = ambiente
    for slug in ("app", "www", "admin", "api"):
        r = dw.post("/api/admin/clientes", json={"slug": slug, "nome": "X", "cor": "#123456"})
        assert r.status_code == 400, slug


@precisa_do_site
def test_dominio_puro_mostra_a_landing(ambiente, monkeypatch):
    import agenda_artigos

    # every article counts as published here (the agenda has its own test)
    monkeypatch.setattr(agenda_artigos, "agenda", lambda: {})
    with TestClient(main.app, base_url="http://localhost", follow_redirects=False) as c:
        r = c.get("/")
        assert r.status_code == 200 and "Colmeia RPA" in r.text
        assert r.headers["cache-control"] == "no-cache"
        assert c.get("/assets/brand/logo-colmeia.png").status_code == 200
        # versioned files (?v=N) are cached for a year; the rest is not
        r = c.get("/img/escritorio-dia-700.webp?v=1")
        assert r.status_code == 200 and "immutable" in r.headers["cache-control"]
        assert r.headers["content-type"] == "image/webp"
        assert "cache-control" not in c.get("/robots.txt").headers
        # the system's pages move to app.<domain>
        r = c.get("/admin.html?aba=clientes")
        assert r.status_code == 302 and r.headers["location"] == "http://app.localhost/admin.html?aba=clientes"
        # nothing outside the landing folder leaks
        r = c.get("/../backend/config.py")
        assert r.status_code in (302, 404)
        assert "BASE_DOMAIN" not in r.text
        assert c.get("/api/publico/marca").status_code == 200
        # articles: folders with an index.html, so the address has no .html
        for caminho in ("/artigos/", "/artigos/rpa-automacao-de-processos", "/artigos/rpa-com-python", "/artigos/power-automate-desktop-monitorar-robos", "/artigos/ferramentas-de-rpa", "/artigos/o-que-e-mcp", "/artigos/indicadores-rpa", "/artigos/uipath-orchestrator-resultados", "/artigos/exemplos-de-automacao-rpa", "/artigos/monitoramento-de-robos-rpa", "/artigos/hiperautomacao"):
            r = c.get(caminho)
            assert r.status_code == 200 and "gtm.js" in r.text, caminho
    with TestClient(main.app, base_url="http://www.localhost", follow_redirects=False) as c:
        r = c.get("/precos?x=1")
        assert r.status_code == 301 and r.headers["location"] == "http://localhost/precos?x=1"
    # clients keep the system at their own address
    with TestClient(main.app, base_url="http://alfa.localhost", follow_redirects=False) as c:
        assert "login-form" in c.get("/login.html").text
    # the legal pages (linked from the login screen) open on every address
    for base in ("http://localhost", "http://app.localhost", "http://alfa.localhost"):
        with TestClient(main.app, base_url=base, follow_redirects=False) as c:
            assert "Política de Privacidade" in c.get("/privacidade.html").text
            assert "Termos de Uso" in c.get("/termos.html").text
            assert c.get("/aviso-cookies.js").status_code == 200
            # the system's own files the landing also uses (frontend/)
            assert c.get("/fonts/jersey-10.woff2?v=1").status_code == 200
            assert c.get("/senha-forca.js?v=1").status_code == 200
            assert c.get("/api/publico/marca").json()["paginas_legais"] is True


def test_sistema_funciona_sem_o_site(ambiente, monkeypatch, tmp_path):
    import config

    """The Community copy has no landing/: the bare domain goes to the login,
    the legal links and cookie notice stay out, and the system's own files
    (font, password meter) still load."""
    monkeypatch.setattr(config, "LANDING_DIR", tmp_path / "sem-site")
    with TestClient(main.app, base_url="http://localhost", follow_redirects=False) as c:
        r = c.get("/")
        assert r.status_code == 302 and r.headers["location"] == "http://app.localhost/"
        assert c.get("/termos.html").status_code == 302
    with TestClient(main.app, base_url="http://alfa.localhost", follow_redirects=False) as c:
        assert c.get("/api/publico/marca").json()["paginas_legais"] is False
        assert c.get("/termos.html").status_code == 404
        assert "login-form" in c.get("/login.html").text
        assert c.get("/fonts/jersey-10.woff2?v=1").status_code == 200
        assert c.get("/senha-forca.js?v=1").status_code == 200


def test_botao_de_suporte_vem_da_configuracao(ambiente, monkeypatch):
    import config

    with TestClient(main.app, base_url="http://alfa.localhost") as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        assert c.get("/api/auth/me").json()["suporte_whatsapp"] == ""
        monkeypatch.setattr(config, "SUPORTE_WHATSAPP", "5511999990000")
        assert c.get("/api/auth/me").json()["suporte_whatsapp"] == "5511999990000"



@precisa_do_site
def test_so_a_landing_aparece_nas_buscas(ambiente):
    """robots.txt and sitemap.xml on the bare domain; every other address
    (app., clients' own addresses) asks search engines not to index it."""
    with TestClient(main.app, base_url="http://localhost", follow_redirects=False) as c:
        r = c.get("/robots.txt")
        assert r.status_code == 200 and "Sitemap: https://colmeiarpa.com.br/sitemap.xml" in r.text
        r = c.get("/sitemap.xml")
        assert r.status_code == 200 and "<urlset" in r.text
        for caminho in ("/", "/privacidade.html", "/robots.txt"):
            assert "X-Robots-Tag" not in c.get(caminho).headers, caminho
    for base in ("http://app.localhost", "http://alfa.localhost"):
        with TestClient(main.app, base_url=base, follow_redirects=False) as c:
            for caminho in ("/login.html", "/privacidade.html", "/api/publico/marca"):
                assert c.get(caminho).headers["X-Robots-Tag"] == "noindex, nofollow", (base, caminho)

# ---- visitor IP behind Cloudflare -------------------------------------------

SEGREDO_CF = "segredo-de-teste"


def _falhar_login(client: TestClient, email: str, headers: dict) -> int:
    r = client.post("/api/auth/login", json={"email": email, "senha": "errada"}, headers=headers)
    return r.status_code


def test_ip_real_da_cloudflare_separa_os_bloqueios(monkeypatch):
    """With the right secret, CF-Connecting-IP is the visitor's IP: a locked
    out attacker doesn't lock out the account's owner on another IP."""
    import auth
    import config

    monkeypatch.setattr(config, "CLOUDFLARE_SEGREDO", SEGREDO_CF)
    relogio = [auth.time.monotonic()]
    monkeypatch.setattr(auth.time, "monotonic", lambda: relogio[0])
    email = "alvo-cf@exemplo.com"
    atacante = {"X-Colmeia-Origem": SEGREDO_CF, "CF-Connecting-IP": "203.0.113.10"}
    dono = {"X-Colmeia-Origem": SEGREDO_CF, "CF-Connecting-IP": "198.51.100.20"}
    with cliente_http() as c:
        # the attacker waits out the account's delay each time, until the
        # IP + e-mail lockout (10 failures) kicks in
        for _ in range(10):
            assert _falhar_login(c, email, atacante) == 401
            relogio[0] += auth.ATRASO_MAX_S
        assert _falhar_login(c, email, atacante) == 429
        assert _falhar_login(c, email, dono) == 401


def test_ip_da_cloudflare_sem_segredo_e_ignorado(monkeypatch):
    """A direct hit on the server (no secret, or a wrong one) can't dodge the
    lockout by forging CF-Connecting-IP."""
    import config

    monkeypatch.setattr(config, "CLOUDFLARE_SEGREDO", SEGREDO_CF)
    email = "alvo-forjado@exemplo.com"
    with cliente_http() as c:
        for i in range(10):
            forjado = {"X-Colmeia-Origem": "chute", "CF-Connecting-IP": f"203.0.113.{i}"}
            _falhar_login(c, email, forjado)
        assert _falhar_login(c, email, {"CF-Connecting-IP": "203.0.113.99"}) == 429


def test_sem_segredo_configurado_nao_confia_no_cabecalho(monkeypatch):
    import config

    monkeypatch.setattr(config, "CLOUDFLARE_SEGREDO", None)
    email = "alvo-sem-config@exemplo.com"
    with cliente_http() as c:
        for i in range(10):
            _falhar_login(c, email, {"X-Colmeia-Origem": "", "CF-Connecting-IP": f"203.0.113.{i}"})
        assert _falhar_login(c, email, {"CF-Connecting-IP": "203.0.113.99"}) == 429


# ---- per-account delay --------------------------------------------------------


def test_atraso_crescente_por_conta_sem_bloquear_o_dono(monkeypatch, ambiente):
    """Failures from many IPs slow the account down (2s, 4s...), and after
    the wait the owner still gets in with the right password."""
    import auth
    import config

    monkeypatch.setattr(config, "CLOUDFLARE_SEGREDO", SEGREDO_CF)
    relogio = [auth.time.monotonic()]
    monkeypatch.setattr(auth.time, "monotonic", lambda: relogio[0])
    email = "visualizador@beta.com"

    def tentar(c, senha, ip):
        h = {"X-Colmeia-Origem": SEGREDO_CF, "CF-Connecting-IP": ip}
        return c.post("/api/auth/login", json={"email": email, "senha": senha}, headers=h)

    with cliente_http() as c:
        for i in range(5):
            assert tentar(c, "errada", f"203.0.113.{i}").status_code == 401
        r = tentar(c, "abelha-zumbi-73", "198.51.100.1")
        assert r.status_code == 429
        assert r.headers["Retry-After"] == "2"
        relogio[0] += 2
        assert tentar(c, "abelha-zumbi-73", "198.51.100.1").status_code == 200
        # a success clears the account's counter
        assert auth.espera_da_conta(email) == 0


def test_atraso_da_conta_tem_teto():
    import auth

    email = "teto@exemplo.com"
    for _ in range(30):
        auth.registrar_falha(auth.chave_conta(email))
    assert auth.espera_da_conta(email) == auth.ATRASO_MAX_S
    auth.limpar_falhas(auth.chave_conta(email))


# ---- admin sessions -------------------------------------------------------------


def _sessao_de(client: TestClient):
    from auth import COOKIE_NAME, sha256
    from db import SessionLocal, Sessao

    db = SessionLocal()
    return db, db.get(Sessao, sha256(client.cookies[COOKIE_NAME]))


def test_sessao_do_admin_colmeia_expira_sem_uso(ambiente):
    from datetime import timedelta

    from db import utcnow

    with cliente_http("app") as c:
        entrar(c, **ADMIN)
        db, sessao = _sessao_de(c)
        restante = sessao.expira_em.replace(tzinfo=None) - utcnow().replace(tzinfo=None)
        assert timedelta(hours=11) < restante <= timedelta(hours=12)
        sessao.expira_em = utcnow() - timedelta(minutes=1)
        db.commit()
        db.close()
        assert c.get("/api/auth/me").status_code == 401


def test_sessao_do_admin_colmeia_tem_duracao_maxima(ambiente):
    from datetime import timedelta

    from db import utcnow

    with cliente_http("app") as c:
        entrar(c, **ADMIN)
        assert c.get("/api/auth/me").status_code == 200
        db, sessao = _sessao_de(c)
        # in use all along, but logged in more than 7 days ago
        sessao.criada_em = utcnow() - timedelta(days=7, minutes=1)
        db.commit()
        db.close()
        assert c.get("/api/auth/me").status_code == 401


def test_sessao_de_usuario_de_cliente_continua_longa(ambiente):
    from datetime import timedelta

    from db import utcnow

    with cliente_http("alfa") as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        db, sessao = _sessao_de(c)
        restante = sessao.expira_em.replace(tzinfo=None) - utcnow().replace(tzinfo=None)
        db.close()
        assert restante > timedelta(days=13)


# ---- security headers -------------------------------------------------------------


def test_cabecalhos_de_seguranca(monkeypatch):
    import config

    monkeypatch.setattr(config, "COOKIE_SECURE", True)
    for slug, caminho in ((None, "/"), ("app", "/login.html"), ("app", "/api/saude"), ("www", "/")):
        with cliente_http(slug) as c:
            r = c.get(caminho, follow_redirects=False)
            assert r.headers["X-Frame-Options"] == "SAMEORIGIN", (slug, caminho)
            assert r.headers["Content-Security-Policy"] == "frame-ancestors 'self'"
            assert r.headers["X-Content-Type-Options"] == "nosniff"
            assert r.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
            assert r.headers["Strict-Transport-Security"].startswith("max-age=31536000")


def test_sem_https_nao_manda_hsts(monkeypatch):
    import config

    monkeypatch.setattr(config, "COOKIE_SECURE", False)
    with cliente_http("app") as c:
        assert "Strict-Transport-Security" not in c.get("/api/saude").headers


# ---- two-step verification (Colmeia RPA admins) --------------------------------


def _novo_admin_colmeia(ambiente, email: str) -> dict:
    dw, _ = ambiente
    r = dw.post("/api/admin/equipe", json={"nome": "Outro Admin", "email": email, "senha": "senha-forte-123"})
    assert r.status_code == 201, r.text
    return {"id": r.json()["id"], "email": email, "senha": "senha-forte-123"}


def test_2fa_primeiro_login_configura_e_da_codigos(ambiente):
    adm = _novo_admin_colmeia(ambiente, "novo-2fa@colmeia.com")
    with cliente_http("app") as c:
        r = c.post("/api/auth/login", json={"email": adm["email"], "senha": adm["senha"]})
        assert r.json()["etapa"] == "configurar"
        # the password alone gives no session
        assert "sessao" not in c.cookies
        assert c.get("/api/auth/me").status_code == 401
        desafio = r.json()["desafio"]
        cfg = c.post("/api/auth/2fa/configurar", json={"desafio": desafio}).json()
        assert cfg["qr"].startswith("data:image/svg+xml")
        _SEGREDOS[adm["email"]] = cfg["segredo"]
        errado = c.post("/api/auth/2fa/confirmar", json={"desafio": desafio, "codigo": "000000"})
        assert errado.status_code == 401
        ok = c.post("/api/auth/2fa/confirmar", json={"desafio": desafio, "codigo": codigo_totp(adm["email"])})
        assert ok.status_code == 200, ok.text
        assert len(ok.json()["codigos_recuperacao"]) == 10
        assert c.get("/api/auth/me").status_code == 200
        assert c.get("/api/auth/2fa").json() == {"ativo": True, "obrigatorio": True, "codigos_restantes": 10}

    with cliente_http("app") as c:
        r = c.post("/api/auth/login", json={"email": adm["email"], "senha": adm["senha"]})
        assert r.json()["etapa"] == "codigo"


def test_2fa_codigo_nao_pode_ser_reusado(ambiente):
    with cliente_http("app") as c:
        entrar(c, **ADMIN)
    codigo = dois_fatores.codigo_atual(_SEGREDOS[ADMIN["email"]])  # the one just used
    with cliente_http("app") as c:
        r = c.post("/api/auth/login", json=ADMIN).json()
        reuso = c.post("/api/auth/2fa/verificar", json={"desafio": r["desafio"], "codigo": codigo})
        assert reuso.status_code == 401


def test_2fa_desafio_morre_depois_de_5_erros(ambiente):
    adm = _novo_admin_colmeia(ambiente, "erros-2fa@colmeia.com")
    with cliente_http("app") as c:
        entrar(c, adm["email"], adm["senha"])
    with cliente_http("app") as c:
        desafio = c.post("/api/auth/login", json={"email": adm["email"], "senha": adm["senha"]}).json()["desafio"]
        for _ in range(dois_fatores.DESAFIO_MAX_ERROS):
            r = c.post("/api/auth/2fa/verificar", json={"desafio": desafio, "codigo": "123456"})
            assert r.status_code in (401, 429)
        # even the right code no longer works on this challenge
        r = c.post("/api/auth/2fa/verificar", json={"desafio": desafio, "codigo": codigo_totp(adm["email"])})
        assert r.status_code in (401, 429)
        assert "sessao" not in c.cookies
    import auth

    auth.limpar_falhas_login("testclient|" + adm["email"], adm["email"])


def test_2fa_codigo_de_recuperacao_vale_uma_vez(ambiente):
    adm = _novo_admin_colmeia(ambiente, "recuperacao-2fa@colmeia.com")
    with cliente_http("app") as c:
        r = c.post("/api/auth/login", json={"email": adm["email"], "senha": adm["senha"]}).json()
        codigos = concluir_2fa(c, adm["email"], r).json()["codigos_recuperacao"]
    for esperado in (200, 401):
        with cliente_http("app") as c:
            r = c.post("/api/auth/login", json={"email": adm["email"], "senha": adm["senha"]}).json()
            v = c.post("/api/auth/2fa/verificar", json={"desafio": r["desafio"], "codigo": codigos[0].upper()})
            assert v.status_code == esperado, v.text
            if esperado == 200:
                assert v.json()["usou_recuperacao"] and v.json()["codigos_restantes"] == 9


def test_2fa_desafio_invalido(ambiente):
    with cliente_http("app") as c:
        for rota in ("/api/auth/2fa/configurar", "/api/auth/2fa/verificar", "/api/auth/2fa/confirmar"):
            r = c.post(rota, json={"desafio": "nao-existe-1234", "codigo": "123456"})
            assert r.status_code == 401, rota


def test_2fa_sessao_de_admin_sem_2fa_e_recusada(ambiente):
    """Sessions from before 2FA (or after a reset) end at the next request."""
    adm = _novo_admin_colmeia(ambiente, "sem-2fa@colmeia.com")
    with cliente_http("app") as c:
        entrar(c, adm["email"], adm["senha"])
        from db import SessionLocal, Usuario

        with SessionLocal() as db:
            db.get(Usuario, adm["id"]).totp_segredo = None
            db.commit()
        r = c.get("/api/auth/me")
        assert r.status_code == 401
        assert "duas etapas" in r.json()["detail"]


def test_2fa_trocar_celular_e_novos_codigos(ambiente):
    adm = _novo_admin_colmeia(ambiente, "celular-2fa@colmeia.com")
    with cliente_http("app") as c:
        r = c.post("/api/auth/login", json={"email": adm["email"], "senha": adm["senha"]}).json()
        antigos = concluir_2fa(c, adm["email"], r).json()["codigos_recuperacao"]
        assert c.post("/api/auth/2fa/codigos", json={"senha": "errada"}).status_code == 400
        novos = c.post("/api/auth/2fa/codigos", json={"senha": adm["senha"]}).json()["codigos_recuperacao"]
        assert set(novos).isdisjoint(antigos)

        assert c.post("/api/auth/2fa/trocar-celular", json={"senha": "errada"}).status_code == 400
        assert c.post("/api/auth/2fa/trocar-celular", json={"senha": adm["senha"]}).status_code == 200
        assert c.get("/api/auth/me").status_code == 401
    with cliente_http("app") as c:
        r = c.post("/api/auth/login", json={"email": adm["email"], "senha": adm["senha"]}).json()
        assert r["etapa"] == "configurar"
        # the old recovery codes are gone too
        assert c.post("/api/auth/2fa/verificar", json={"desafio": r["desafio"], "codigo": novos[0]}).status_code == 400


def test_2fa_redefinir_de_outro_admin(ambiente):
    dw, _ = ambiente
    adm = _novo_admin_colmeia(ambiente, "redefinir-2fa@colmeia.com")
    with cliente_http("app") as c:
        entrar(c, adm["email"], adm["senha"])
        me_id = dw.get("/api/auth/me").json()["usuario"]["id"]
        assert dw.post(f"/api/admin/equipe/{me_id}/2fa/redefinir").status_code == 400
        assert dw.post(f"/api/admin/equipe/{adm['id']}/2fa/redefinir").status_code == 200
        # their open session ended
        assert c.get("/api/auth/me").status_code == 401
    equipe = {u["email"]: u for u in dw.get("/api/admin/equipe").json()}
    assert equipe[adm["email"]]["dois_fatores"] is False


def test_2fa_isolamento_admin_de_cliente_nao_redefine(ambiente):
    adm = _novo_admin_colmeia(ambiente, "alvo-isolamento-2fa@colmeia.com")
    with cliente_http("alfa") as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        assert c.post(f"/api/admin/equipe/{adm['id']}/2fa/redefinir").status_code == 403
        # client users have no 2FA step and can't reach team actions
        assert c.get("/api/auth/2fa").json()["obrigatorio"] is False
        assert c.post("/api/auth/2fa/codigos", json={"senha": "abelha-zumbi-73"}).status_code == 400
    with cliente_http() as anonimo:
        assert anonimo.post(f"/api/admin/equipe/{adm['id']}/2fa/redefinir").status_code == 401
        assert anonimo.get("/api/auth/2fa").status_code == 401


def test_2fa_totp_conforme_rfc6238():
    """RFC 6238 test vector (SHA-1, 59s -> 94287082, last 6 digits)."""
    import base64

    segredo = base64.b32encode(b"12345678901234567890").decode()
    assert dois_fatores._codigo(segredo, 59 // 30) == "287082"


# ---- login history and active sessions -----------------------------------------


def test_historico_registra_sucesso_e_falha(ambiente):
    with cliente_http("beta") as c:
        assert c.post("/api/auth/login", json={"email": "admin@beta.com", "senha": "errada"}).status_code == 401
        entrar(c, "admin@beta.com", "abelha-zumbi-73")
        acessos = c.get("/api/auth/acessos").json()
        assert [a["resultado"] for a in acessos[:2]] == ["sucesso", "senha_incorreta"]
        assert acessos[0]["ip"] == "testclient"
        assert acessos[0]["navegador"]


def test_historico_ignora_email_desconhecido(ambiente):
    from sqlalchemy import func, select

    from db import AcessoLogin, SessionLocal

    with SessionLocal() as db:
        antes = db.scalar(select(func.count(AcessoLogin.id)))
    with cliente_http() as c:
        c.post("/api/auth/login", json={"email": "ninguem@exemplo.com", "senha": "x"})
    with SessionLocal() as db:
        assert db.scalar(select(func.count(AcessoLogin.id))) == antes


def test_historico_do_2fa(ambiente):
    adm = _novo_admin_colmeia(ambiente, "historico-2fa@colmeia.com")
    with cliente_http("app") as c:
        r = c.post("/api/auth/login", json={"email": adm["email"], "senha": adm["senha"]}).json()
        c.post("/api/auth/2fa/configurar", json={"desafio": r["desafio"]})
        c.post("/api/auth/2fa/confirmar", json={"desafio": r["desafio"], "codigo": "000000"})
        concluir_2fa(c, adm["email"], r)
        resultados = [a["resultado"] for a in c.get("/api/auth/acessos").json()]
        assert resultados[:3] == ["sucesso", "2fa_ativada", "codigo_incorreto"]


def test_sessoes_ativas_e_encerrar(ambiente):
    with cliente_http("alfa") as celular, cliente_http("alfa") as computador:
        entrar(celular, "visualizador@alfa.com", "abelha-zumbi-73")
        entrar(computador, "visualizador@alfa.com", "abelha-zumbi-73")
        sessoes = computador.get("/api/auth/sessoes").json()
        atual = [s for s in sessoes if s["atual"]]
        outras = [s for s in sessoes if not s["atual"]]
        assert len(atual) == 1 and outras
        # the current one is ended with "Sair", not from this list
        assert computador.delete(f"/api/auth/sessoes/{atual[0]['id']}").status_code == 400
        for s in outras:
            assert computador.delete(f"/api/auth/sessoes/{s['id']}").status_code == 200
        assert celular.get("/api/auth/me").status_code == 401
        assert computador.get("/api/auth/me").status_code == 200


def test_encerrar_todas_as_outras(ambiente):
    with cliente_http("alfa") as a, cliente_http("alfa") as b:
        entrar(a, "admin@alfa.com", "abelha-zumbi-73")
        entrar(b, "admin@alfa.com", "abelha-zumbi-73")
        assert b.post("/api/auth/sessoes/encerrar-outras").json()["encerradas"] >= 1
        assert a.get("/api/auth/me").status_code == 401
        assert [s["atual"] for s in b.get("/api/auth/sessoes").json()] == [True]


def test_isolamento_historico_e_sessoes(ambiente):
    """Each user sees and ends only their own sessions and history, even
    another user of the same client."""
    with cliente_http("beta") as dono, cliente_http("beta") as outro:
        entrar(dono, "visualizador@beta.com", "abelha-zumbi-73")
        entrar(outro, "admin@beta.com", "abelha-zumbi-73")
        id_do_dono = next(s["id"] for s in dono.get("/api/auth/sessoes").json() if s["atual"])
        assert outro.delete(f"/api/auth/sessoes/{id_do_dono}").status_code == 404
        assert dono.get("/api/auth/me").status_code == 200
        ids_do_outro = {s["id"] for s in outro.get("/api/auth/sessoes").json()}
        assert id_do_dono not in ids_do_outro
    with cliente_http() as anonimo:
        assert anonimo.get("/api/auth/acessos").status_code == 401
        assert anonimo.get("/api/auth/sessoes").status_code == 401
        assert anonimo.post("/api/auth/sessoes/encerrar-outras").status_code == 401


def test_limpeza_de_historico_e_sessoes_vencidas(ambiente):
    from datetime import timedelta

    from sqlalchemy import select

    import servicos
    from db import AcessoLogin, SessionLocal, Sessao, Usuario, utcnow

    with SessionLocal() as db:
        u = db.scalar(select(Usuario).where(Usuario.email == "admin@alfa.com"))
        velho = AcessoLogin(usuario_id=u.id, resultado="sucesso", criado_em=utcnow() - timedelta(days=91))
        novo = AcessoLogin(usuario_id=u.id, resultado="sucesso", criado_em=utcnow() - timedelta(days=89))
        vencida = Sessao(token_hash="f" * 64, usuario_id=u.id, expira_em=utcnow() - timedelta(minutes=1))
        db.add_all([velho, novo, vencida])
        db.commit()
        ids = (velho.id, novo.id)
        assert servicos.limpar_acessos_antigos(db) >= 1
        assert db.get(AcessoLogin, ids[0]) is None
        assert db.get(AcessoLogin, ids[1]) is not None
        assert db.get(Sessao, "f" * 64) is None


# ---- password rules -----------------------------------------------------------------


@pytest.mark.parametrize(
    "senha, perfil, motivo",
    [
        ("curta-11ch", "colmeia", "12 caracteres"),
        ("curta7!", "admin", "8 caracteres"),
        ("aaaaaaaaaaaaaa", "colmeia", "repete"),
        ("password123", "admin", "comum"),
        ("Senha@123456", "colmeia", "comum"),
        ("@Flamengo2026!", "admin", "comum"),
        ("Colmeia@2026!", "colmeia", "Colmeia"),
        ("Demonstração-2026#", "admin", "empresa"),
        ("Joao.Silva2026!", "admin", "e-mail"),
    ],
)
def test_regras_de_senha_recusam(senha, perfil, motivo):
    import senhas

    problema = senhas.problema_da_senha(senha, perfil, "joao.silva@empresa.com", ("Demonstração", "demo"))
    assert problema and motivo in problema, problema


@pytest.mark.parametrize(
    "senha, perfil",
    [("abelha-zumbi-73", "admin"), ("trovao azul do cerrado", "colmeia"), ("Ipe-amarelo-no-quintal", "visualizador")],
)
def test_regras_de_senha_aceitam(senha, perfil):
    import senhas

    assert senhas.problema_da_senha(senha, perfil, "joao.silva@empresa.com", ("Demonstração", "demo")) is None


def test_senha_fraca_recusada_ao_criar_e_redefinir(ambiente):
    dw, dados = ambiente
    dw.post("/api/auth/cliente-ativo", json={"cliente_id": dados["alfa"]["id"]})
    r = dw.post("/api/usuarios", json={"nome": "Fraco", "email": "fraco@alfa.com", "perfil": "visualizador", "senha": "senha12345"})
    assert r.status_code == 400 and "comum" in r.json()["detail"]
    r = dw.post("/api/usuarios", json={"nome": "Forte", "email": "forte@alfa.com", "perfil": "visualizador", "senha": "abelha-zumbi-73"})
    assert r.status_code == 201
    assert r.json()["aviso_senha"] is None
    # built on the client's name: weak, so accepted with a warning
    r = dw.put(f"/api/usuarios/{r.json()['id']}", json={"senha": "2026-A-l-f-a-2026"})
    assert r.status_code == 200 and "empresa" in r.json()["aviso_senha"]
    # Colmeia RPA team: 12 characters
    r = dw.post("/api/admin/equipe", json={"nome": "Curto", "email": "curto@colmeia.com", "senha": "zumbi-abe73"})
    assert r.status_code == 400 and "12" in r.json()["detail"]


def test_trocar_senha_aplica_as_regras(ambiente):
    with cliente_http("beta") as c:
        entrar(c, "visualizador@beta.com", "abelha-zumbi-73")
        r = c.post("/api/auth/senha", json={"senha_atual": "abelha-zumbi-73", "senha_nova": "qwerty123"})
        assert r.status_code == 400 and "comum" in r.json()["detail"]
        r = c.post("/api/auth/senha", json={"senha_atual": "abelha-zumbi-73", "senha_nova": "abelha-zumbi-73"})
        assert r.status_code == 400 and "diferente" in r.json()["detail"]


def test_senha_antiga_fraca_e_avisada_ate_trocar(ambiente):
    """A password set before the rules (or in the database directly) still
    works, but the admin page is told to ask for a new one."""
    from sqlalchemy import select

    from auth import hash_senha
    from db import SessionLocal, Usuario

    with SessionLocal() as db:
        u = db.scalar(select(Usuario).where(Usuario.email == "admin@beta.com"))
        u.senha_hash = hash_senha("beta12345")
        db.commit()
    with cliente_http("beta") as c:
        entrar(c, "admin@beta.com", "beta12345")
        assert c.get("/api/auth/me").json()["senha_fraca"] is True
        r = c.post("/api/auth/senha", json={"senha_atual": "beta12345", "senha_nova": "abelha-zumbi-73"})
        assert r.status_code == 200
        assert c.get("/api/auth/me").json()["senha_fraca"] is False


@pytest.mark.parametrize(
    "senha, bloqueio, aviso",
    [
        ("1234567", "8 caracteres", None),
        ("11111111", "repete", None),
        ("12345678", "sequência", None),
        ("password", "comum", None),           # among the most used
        ("87654321", "sequência", None),
        ("abcdefghij", "sequência", None),
        ("qwertyuiop", "sequência", None),
        ("senha123", "comum", None),           # Brazilian addition to the short list
        ("password123", None, "vazamentos"),   # only in the big list: a warning
        ("@Flamengo2026!", None, "vazamentos"),
        ("Demonstração-2026#", None, "empresa"),
        ("Joao.Silva2026!", None, "e-mail"),
        ("ipe amarelo 2026", None, None),
        ("abelha-zumbi-73", None, None),
    ],
)
def test_senha_minimo_barra_e_o_resto_so_avisa(senha, bloqueio, aviso):
    import senhas

    r = senhas.avaliar(senha, "admin", "joao.silva@empresa.com", ("Demonstração", "demo"))
    assert (r.bloqueio is None) == (bloqueio is None) and (bloqueio is None or bloqueio in r.bloqueio), r
    assert (r.aviso is None) == (aviso is None) and (aviso is None or aviso in r.aviso), r


def test_senha_da_equipe_continua_rigida():
    """A weak password is refused for the Colmeia RPA team, never only warned."""
    import senhas

    for senha in ("password1234", "Colmeia@2026!", "Senha@123456"):
        r = senhas.avaliar(senha, "colmeia", "joao@colmeia.com")
        assert r.bloqueio and r.aviso is None, senha
    assert senhas.avaliar("trovao azul do cerrado", "colmeia").bloqueio is None


def test_avaliar_senha_publico(ambiente):
    """The meter's route: no session needed, nothing about any client."""
    with TestClient(main.app, base_url="http://localhost") as c:
        r = c.post("/api/publico/senha/avaliar", json={"senha": "password"})
        assert r.status_code == 200 and "comum" in r.json()["bloqueio"] and r.json()["aviso"] is None
        r = c.post("/api/publico/senha/avaliar", json={"senha": "abelhas-unidas", "palavras": ["Abelhas Unidas"]})
        assert r.json()["bloqueio"] is None and "empresa" in r.json()["aviso"]
        r = c.post("/api/publico/senha/avaliar", json={"senha": "password1234", "equipe": True})
        assert r.json()["bloqueio"] and r.json()["aviso"] is None
        assert c.post("/api/publico/senha/avaliar", json={"senha": "girafa-voadora-58"}).json() == {"bloqueio": None, "aviso": None}
        assert c.post("/api/publico/senha/avaliar", json={"senha": "x", "palavras": ["a"] * 5}).status_code == 422


def test_senha_fraca_aceita_com_aviso_e_faixa(ambiente):
    """A weak (not refused) new password is saved, answered with the warning,
    and keeps the admin page's banner on until a strong one."""
    with cliente_http("beta") as c:
        entrar(c, "visualizador@beta.com", "abelha-zumbi-73")
        r = c.post("/api/auth/senha", json={"senha_atual": "abelha-zumbi-73", "senha_nova": "password123"})
        assert r.status_code == 200 and "vazamentos" in r.json()["aviso_senha"]
        assert c.get("/api/auth/me").json()["senha_fraca"] is True
        r = c.post("/api/auth/senha", json={"senha_atual": "password123", "senha_nova": "abelha-zumbi-73"})
        assert r.json()["aviso_senha"] is None and c.get("/api/auth/me").json()["senha_fraca"] is False


# ---- sectors in the admin page ---------------------------------------------------


def _admin_de(slug: str) -> TestClient:
    c = cliente_http(slug)
    return entrar(c, f"admin@{slug}.com", "abelha-zumbi-73")


def test_resumo_de_setores_conta_robos(ambiente):
    with _admin_de("alfa") as c:
        assert c.post("/api/setores", json={"nome": "Vazio Alfa"}).status_code == 201
        resumo = {s["nome"]: s["robos"] for s in c.get("/api/setores/resumo").json()}
        assert resumo["Financeiro"] >= 1
        assert resumo["Vazio Alfa"] == 0
        # the office's list keeps its shape (names only)
        assert "Vazio Alfa" in c.get("/api/setores").json()


def test_renomear_setor_mantem_robos_e_layout(ambiente):
    with _admin_de("alfa") as c:
        c.post("/api/setores", json={"nome": "Compras"})
        c.post("/api/robos", json={"nome": "Robô Pedidos", "setor": "Compras", "id": "rpa_pedidos"})
        sala = {"x": 0, "y": 0, "largura": 320, "altura": 240}
        assert c.put("/api/layout", json={"salas": [{"setor": "Compras", **sala}]}).status_code == 200
        assert c.put("/api/setores/compras", json={"nome": "Suprimentos"}).status_code == 200
        robo = next(r for r in c.get("/api/robos").json() if r["id"] == "rpa_pedidos")
        assert robo["setor"] == "Suprimentos"
        assert c.get("/api/layout").json() == {"Suprimentos": sala}
        assert "Compras" not in c.get("/api/setores").json()
        # only the case changes: allowed
        assert c.put("/api/setores/Suprimentos", json={"nome": "SUPRIMENTOS"}).status_code == 200
        # taken name, unknown sector, blank name
        assert c.put("/api/setores/SUPRIMENTOS", json={"nome": "financeiro"}).status_code == 400
        assert c.put("/api/setores/Nao Existe", json={"nome": "X"}).status_code == 404
        assert c.put("/api/setores/SUPRIMENTOS", json={"nome": "   "}).status_code == 400


def test_criar_robo_criando_o_setor(ambiente):
    with _admin_de("beta") as c:
        r = c.post("/api/robos", json={"nome": "Robô Notas", "setor": "Fiscal", "id": "rpa_notas"})
        assert r.status_code == 400  # without the flag, the sector must exist
        r = c.post("/api/robos", json={"nome": "Robô Notas", "setor": "Fiscal", "id": "rpa_notas", "criar_setor": True})
        assert r.status_code == 201, r.text
        assert "Fiscal" in c.get("/api/setores").json()
        # a failed robot (taken id) leaves no empty sector behind
        r = c.post("/api/robos", json={"nome": "Outro", "setor": "Jurídico", "id": "rpa_notas", "criar_setor": True})
        assert r.status_code == 400
        assert "Jurídico" not in c.get("/api/setores").json()


def test_isolamento_setores_no_admin(ambiente):
    """A client can't see, rename or reach another client's sectors, and a
    viewer can't rename or create."""
    with _admin_de("alfa") as alfa:
        alfa.post("/api/setores", json={"nome": "Só do Alfa"})
    with _admin_de("beta") as beta:
        nomes = [s["nome"] for s in beta.get("/api/setores/resumo").json()]
        assert "Só do Alfa" not in nomes
        assert beta.put("/api/setores/Só do Alfa", json={"nome": "Roubado"}).status_code == 404
        beta.post("/api/robos", json={"nome": "R", "setor": "Novo Beta", "criar_setor": True})
    with _admin_de("alfa") as alfa:
        assert "Só do Alfa" in alfa.get("/api/setores").json()
        assert "Novo Beta" not in alfa.get("/api/setores").json()
    with cliente_http("alfa") as viewer:
        entrar(viewer, "visualizador@alfa.com", "abelha-zumbi-73")
        assert viewer.put("/api/setores/Financeiro", json={"nome": "X"}).status_code == 403
        assert viewer.post("/api/robos", json={"nome": "R", "setor": "Y", "criar_setor": True}).status_code == 403
    with cliente_http("alfa") as anonimo:
        assert anonimo.get("/api/setores/resumo").status_code == 401


# ---- event limits (limites.py) -------------------------------------------------


@pytest.fixture
def relogio_limites(monkeypatch):
    """A clean limiter with a clock the test moves by hand."""
    import limites

    agora = [1000.0]
    monkeypatch.setattr(limites, "relogio", lambda: agora[0])
    limites.limitador.limpar()
    yield agora
    limites.limitador.limpar()


def _enviar_evento(robo: TestClient, token: str, robo_id: str, status: str, mensagem: str | None = None):
    corpo = {"robo_id": robo_id, "status": status}
    if mensagem:
        corpo["mensagem"] = mensagem
    return robo.post("/api/eventos", json=corpo, headers={"X-Token": token})


def _robo_extra(email: str, robo_id: str) -> None:
    with cliente_http() as c:
        entrar(c, email, "abelha-zumbi-73")
        if not any(r["id"] == robo_id for r in c.get("/api/robos").json()):
            r = c.post("/api/robos", json={"nome": f"Robô {robo_id}", "setor": "Financeiro", "id": robo_id})
            assert r.status_code == 201, r.text


def test_robo_em_loop_e_barrado_sem_afetar_outro_cliente(ambiente, relogio_limites):
    _, dados = ambiente
    _robo_extra("admin@alfa.com", "rpa_loop")
    with cliente_http() as robo:
        codigos = [
            _enviar_evento(robo, dados["alfa"]["token"], "rpa_loop", "success", f"item {i}").status_code for i in range(30)
        ]
        # a robot holds 10 seconds of its rate (2/s by default): 20 events
        assert codigos[:20] == [204] * 20
        assert set(codigos[20:]) == {429}
        r = _enviar_evento(robo, dados["alfa"]["token"], "rpa_loop", "success", "mais um")
        assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1
        # the other client's robot is not affected
        assert _enviar_evento(robo, dados["beta"]["token"], "rpa_conc", "working", "beta segue").status_code == 204
        # neither is another robot of the same client
        assert _enviar_evento(robo, dados["alfa"]["token"], "rpa_conc", "working", "alfa segue").status_code == 204
        # the bucket refills with time
        relogio_limites[0] += 5
        assert _enviar_evento(robo, dados["alfa"]["token"], "rpa_loop", "success", "depois").status_code == 204

    # the warning shows up for the client and for Colmeia RPA, never for the other client
    with cliente_http() as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        loop = next(r for r in c.get("/api/robos").json() if r["id"] == "rpa_loop")
        assert loop["limite"]["recusados"] >= 1
        # the periodic task writes the rest of the count: 11 refused in all
        import db as banco
        import servicos

        with banco.SessionLocal() as s:
            servicos.gravar_barrados_pendentes(s)
        loop = next(r for r in c.get("/api/robos").json() if r["id"] == "rpa_loop")
        assert loop["limite"]["recusados"] == 11
    with cliente_http() as c:
        entrar(c, "admin@beta.com", "abelha-zumbi-73")
        assert all(r["limite"] is None for r in c.get("/api/robos").json())
    with cliente_http() as c:
        entrar(c, **ADMIN)
        clientes = {x["slug"]: x for x in c.get("/api/admin/clientes").json()}
        assert clientes["alfa"]["eventos_recusados_24h"] >= 1
        assert clientes["beta"]["eventos_recusados_24h"] == 0


def test_eventos_repetidos_nao_sao_gravados(ambiente, relogio_limites):
    _, dados = ambiente
    _robo_extra("admin@alfa.com", "rpa_repete")
    with cliente_http() as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")

        def gravados():
            return sum(1 for e in c.get("/api/eventos?limite=2000").json() if e["robo_id"] == "rpa_repete")

        with cliente_http() as robo:
            antes = gravados()
            for _ in range(50):
                assert _enviar_evento(robo, dados["alfa"]["token"], "rpa_repete", "working").status_code == 204
            assert gravados() == antes + 1
            # a different message, a success, or the same event a second later are stored
            assert _enviar_evento(robo, dados["alfa"]["token"], "rpa_repete", "working", "outra").status_code == 204
            assert _enviar_evento(robo, dados["alfa"]["token"], "rpa_repete", "success").status_code == 204
            assert _enviar_evento(robo, dados["alfa"]["token"], "rpa_repete", "success").status_code == 204
            relogio_limites[0] += 2
            assert _enviar_evento(robo, dados["alfa"]["token"], "rpa_repete", "working", "outra").status_code == 204
            assert gravados() == antes + 5


def test_limite_ajustavel_por_cliente(ambiente, relogio_limites):
    dw, dados = ambiente
    import limites

    with cliente_http() as c:
        entrar(c, **ADMIN)
        alfa = dados["alfa"]["id"]
        assert c.put(f"/api/admin/clientes/{alfa}", json={"limite_eventos_min": 10}).status_code == 400
        r = c.put(f"/api/admin/clientes/{alfa}", json={"limite_eventos_min": 60})
        assert r.status_code == 200 and r.json()["limite_eventos_min"] == 60
        try:
            with cliente_http() as robo:
                # 60/min = 1/s: the client holds 10 events, whatever the robot
                codigos = [
                    _enviar_evento(robo, dados["alfa"]["token"], "rpa_conc", "success", f"x{i}").status_code
                    for i in range(12)
                ]
                assert codigos[:10] == [204] * 10 and codigos[10:] == [429, 429]
                # beta keeps the default
                assert _enviar_evento(robo, dados["beta"]["token"], "rpa_conc", "success", "b").status_code == 204
        finally:
            r = c.put(f"/api/admin/clientes/{alfa}", json={"limite_eventos_min": None})
            assert r.json()["limite_eventos_min"] is None
            assert r.json()["limite_padrao_min"] == limites.LIMITE_PADRAO_MIN
    # only Colmeia RPA changes a client's limit
    with cliente_http() as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        assert c.put(f"/api/admin/clientes/{dados['alfa']['id']}", json={"limite_eventos_min": 60000}).status_code == 403


def test_tokens_invalidos_em_excesso_bloqueiam_o_ip(ambiente, relogio_limites):
    _, dados = ambiente
    import limites

    with cliente_http() as robo:
        # a valid token used now keeps working from the same IP
        assert _enviar_evento(robo, dados["alfa"]["token"], "rpa_conc", "working", "antes").status_code == 204
        codigos = [_enviar_evento(robo, f"crpa_falso_{i}", "rpa_conc", "working").status_code for i in range(25)]
        assert codigos[: limites.FALHAS_IP_RAJADA] == [401] * limites.FALHAS_IP_RAJADA
        assert set(codigos[limites.FALHAS_IP_RAJADA :]) == {429}
        relogio_limites[0] += 120  # past the cached token: the IP check would apply
        assert _enviar_evento(robo, dados["alfa"]["token"], "rpa_conc", "working", "depois").status_code == 204


def test_token_revogado_para_mesmo_lembrado_em_memoria(ambiente, relogio_limites):
    _, dados = ambiente
    with cliente_http() as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        novo = c.post("/api/tokens", json={"nome": "Lembrado"}).json()
        with cliente_http() as robo:
            assert _enviar_evento(robo, novo["token"], "rpa_conc", "working", "1").status_code == 204
            assert c.delete(f"/api/tokens/{novo['id']}").status_code == 200
            assert _enviar_evento(robo, novo["token"], "rpa_conc", "working", "2").status_code == 401


def test_reenvio_com_mesmo_id_e_gravado_uma_vez(ambiente, relogio_limites):
    _, dados = ambiente
    _robo_extra("admin@alfa.com", "rpa_reenvio")
    with cliente_http() as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")

        def sucessos():
            return sum(
                1 for e in c.get("/api/eventos?limite=2000").json() if e["robo_id"] == "rpa_reenvio" and e["status"] == "success"
            )

        with cliente_http() as robo:
            corpo = {"robo_id": "rpa_reenvio", "status": "success", "quantidade": 3, "id_envio": "abc123"}
            for _ in range(3):
                r = robo.post("/api/eventos", json=corpo, headers={"X-Token": dados["alfa"]["token"]})
                assert r.status_code == 204
            assert sucessos() == 1
            # another id is another event; the same id from another client is that client's own
            corpo["id_envio"] = "def456"
            assert robo.post("/api/eventos", json=corpo, headers={"X-Token": dados["alfa"]["token"]}).status_code == 204
            assert sucessos() == 2
            _robo_extra("admin@beta.com", "rpa_reenvio")
            corpo["id_envio"] = "abc123"
            assert robo.post("/api/eventos", json=corpo, headers={"X-Token": dados["beta"]["token"]}).status_code == 204
    with cliente_http() as c:
        entrar(c, "admin@beta.com", "abelha-zumbi-73")
        assert any(e["robo_id"] == "rpa_reenvio" for e in c.get("/api/eventos").json())


def test_artigo_agendado_so_aparece_na_hora(ambiente, tmp_path, monkeypatch):
    """A scheduled article (landing/artigos/agenda.json) is invisible until
    its time: its address, its card, its sitemap and llms.txt lines."""
    import agenda_artigos

    (tmp_path / "artigos" / "novo").mkdir(parents=True)
    (tmp_path / "artigos" / "novo" / "index.html").write_text("<h1>Novo</h1>", encoding="utf-8")
    (tmp_path / "artigos" / "index.html").write_text(
        "<ul><!-- agenda:novo --><li>card novo</li><!-- /agenda:novo --><li>card antigo</li></ul>",
        encoding="utf-8",
    )
    (tmp_path / "sitemap.xml").write_text(
        "<urlset><!-- agenda:novo --><url>/artigos/novo</url><!-- /agenda:novo --></urlset>", encoding="utf-8"
    )
    (tmp_path / "llms.txt").write_text("- antigo\n<!-- agenda:novo -->- novo\n<!-- /agenda:novo -->", encoding="utf-8")
    monkeypatch.setattr(main.config, "LANDING_DIR", tmp_path)

    def agendar(quando: str) -> None:
        (tmp_path / "artigos" / "agenda.json").write_text(f'{{"novo": "{quando}"}}', encoding="utf-8")
        monkeypatch.setattr(agenda_artigos, "_lida", (-1.0, {}))

    with TestClient(main.app, base_url="http://localhost", follow_redirects=False) as c:
        agendar("2999-01-04T10:00")
        assert c.get("/artigos/novo").status_code == 302
        assert c.get("/artigos/novo/index.html").status_code == 302
        lista = c.get("/artigos/")
        assert "card novo" not in lista.text and "card antigo" in lista.text
        assert lista.headers["cache-control"] == "no-cache"
        assert "/artigos/novo" not in c.get("/sitemap.xml").text
        assert "novo" not in c.get("/llms.txt").text
        # the agenda itself would give the dates away
        assert c.get("/artigos/agenda.json").status_code == 302

        agendar("2020-01-06T10:00-03:00")
        r = c.get("/artigos/novo")
        assert r.status_code == 200 and "Novo" in r.text
        lista = c.get("/artigos/").text
        assert "card novo" in lista and "agenda:" not in lista
        sitemap = c.get("/sitemap.xml")
        assert "/artigos/novo" in sitemap.text and "agenda:" not in sitemap.text
        assert sitemap.headers["content-type"].startswith("application/xml")
        assert "- novo" in c.get("/llms.txt").text


# ---- TVs (api_telas.py) ----


def _parear_tv(admin: TestClient, nome: str = "TV da recepção", visualizacao: str = "painel"):
    """Pairs a TV the way the /tv page does; returns (tv client on its
    client's address, the TV's id, the secret)."""
    with cliente_http("app") as espera:
        p = espera.post("/api/publico/telas/pareamento")
        assert p.status_code == 201, p.text
        p = p.json()
        assert espera.post("/api/publico/telas/pareamento/situacao", json={"segredo": p["segredo"]}).json()["situacao"] == "aguardando"
        r = admin.post("/api/telas", json={"codigo": p["codigo"].lower(), "nome": nome, "visualizacao": visualizacao})
        assert r.status_code == 201, r.text
        s = espera.post("/api/publico/telas/pareamento/situacao", json={"segredo": p["segredo"]}).json()
    assert s["situacao"] == "aprovado"
    slug = s["endereco"].split("//")[1].split(".")[0]
    tv = cliente_http(slug)
    tv.__enter__()
    assert tv.post("/api/publico/telas/entrar", json={"segredo": p["segredo"]}).status_code == 200
    return tv, r.json()["id"], p["segredo"]


def test_tv_pareamento_por_codigo(ambiente):
    with cliente_http("app") as espera:
        p = espera.post("/api/publico/telas/pareamento").json()
    assert len(p["codigo"]) == 9 and p["codigo"][4] == "-"
    assert p["qr"].startswith("data:image/svg+xml")
    assert p["url_ativar"].endswith(f"/ativar/?codigo={p['codigo'].replace('-', '')}")
    # a TV that went back to its client's address still points people at app.
    with cliente_http("alfa") as tv_no_cliente:
        q = tv_no_cliente.post("/api/publico/telas/pareamento").json()
    assert q["endereco_ativar"] == p["endereco_ativar"]
    assert q["endereco_ativar"].startswith("app.") and q["url_ativar"].split("://")[1].startswith("app.")

    with cliente_http() as admin:
        entrar(admin, "admin@alfa.com", "abelha-zumbi-73")
        tv, tela_id, segredo = _parear_tv(admin)
        # the code works once
        with cliente_http("app") as espera:
            assert espera.post("/api/publico/telas/pareamento/situacao", json={"segredo": "x" * 30}).json()["situacao"] == "expirado"
        assert admin.post("/api/telas", json={"codigo": "ZZZZ-ZZZZ", "nome": "TV", "visualizacao": "painel"}).status_code == 404

        me = tv.get("/api/auth/me").json()
        assert me["tela"] == {"id": tela_id, "nome": "TV da recepção", "visualizacao": "painel"}
        assert me["cliente"]["slug"] == "alfa" and me["pode_editar"] is False
        assert "sessao" in tv.get("/api/auth/me").headers.get("set-cookie", "")
        # it watches...
        assert tv.get("/api/robos").status_code == 200
        assert tv.get("/api/setores").status_code == 200
        assert tv.get("/api/metricas/resultados").status_code == 200
        # ...and nothing else
        assert tv.post("/api/robos", json={"nome": "X", "setor": "Financeiro"}).status_code == 403
        assert tv.get("/api/telas").status_code == 403
        assert tv.get("/api/usuarios").status_code == 403
        assert tv.get("/api/auth/sessoes").status_code == 403
        assert tv.get("/api/auth/2fa").status_code == 403
        assert tv.post("/api/auth/senha", json={"senha_atual": "x", "senha_nova": "abelha-zumbi-74"}).status_code == 403
        assert tv.get("/api/admin/clientes").status_code == 403
        tv.__exit__(None, None, None)

        # the TV's cookie is no good on another client's address
        with cliente_http("beta") as outro:
            outro.cookies.set("sessao", segredo)
            assert outro.get("/api/robos").status_code == 403
            assert outro.post("/api/publico/telas/entrar", json={"segredo": segredo}).status_code == 404


def test_tv_isolada_entre_clientes(ambiente):
    with cliente_http() as admin:
        entrar(admin, "admin@alfa.com", "abelha-zumbi-73")
        tv, tela_id, _ = _parear_tv(admin, nome="TV alfa")
        tv.__exit__(None, None, None)
        assert any(t["id"] == tela_id for t in admin.get("/api/telas").json())
    with cliente_http() as outro:
        entrar(outro, "admin@beta.com", "abelha-zumbi-73")
        assert all(t["id"] != tela_id for t in outro.get("/api/telas").json())
        assert outro.put(f"/api/telas/{tela_id}", json={"visualizacao": "mix"}).status_code == 404
        assert outro.delete(f"/api/telas/{tela_id}").status_code == 404
    with cliente_http() as visualizador:
        entrar(visualizador, "visualizador@alfa.com", "abelha-zumbi-73")
        assert visualizador.get("/api/telas").status_code == 403
        assert visualizador.put(f"/api/telas/{tela_id}", json={"nome": "X"}).status_code == 403
        with cliente_http("app") as espera:
            codigo = espera.post("/api/publico/telas/pareamento").json()["codigo"]
        assert visualizador.post("/api/telas", json={"codigo": codigo, "nome": "TV", "visualizacao": "painel"}).status_code == 403


def test_tv_troca_de_visualizacao_e_desconexao(ambiente):
    with cliente_http() as admin:
        entrar(admin, "admin@alfa.com", "abelha-zumbi-73")
        tv, tela_id, segredo = _parear_tv(admin, visualizacao="escritorio")
        with tv.websocket_connect("/api/ws", headers={"cookie": f"sessao={segredo}"}) as ws:
            assert next(t for t in admin.get("/api/telas").json() if t["id"] == tela_id)["ligada"] is True
            r = admin.put(f"/api/telas/{tela_id}", json={"visualizacao": "mix", "nome": "TV do corredor"})
            assert r.status_code == 200 and r.json()["visualizacao"] == "mix"
            assert ws.receive_json() == {"tipo": "tela", "id": tela_id, "acao": "trocar", "visualizacao": "mix"}
            assert admin.put(f"/api/telas/{tela_id}", json={"visualizacao": "tv"}).status_code == 422
            assert tv.get("/api/auth/me").json()["tela"]["visualizacao"] == "mix"
            assert admin.delete(f"/api/telas/{tela_id}").status_code == 204
            assert ws.receive_json() == {"tipo": "tela", "id": tela_id, "acao": "desconectar"}
        assert next((t for t in admin.get("/api/telas").json() if t["id"] == tela_id), None) is None
        assert tv.get("/api/robos").status_code == 401
        tv.__exit__(None, None, None)


def test_sdk_para_download_sem_login(ambiente):
    """The robots' helpers (Python and PowerShell) download with no login,
    from any address; they carry no client data."""
    for endereco in ("alfa", "app"):
        with cliente_http(endereco) as c:
            py = c.get("/api/publico/sdk/painel_robos.py")
            assert py.status_code == 200 and "class execucao" in py.text
            ps1 = c.get("/api/publico/sdk/painel_robos.ps1")
            assert ps1.status_code == 200
            # Windows PowerShell 5.1 needs the BOM to read the accents right
            assert ps1.content.startswith(b"\xef\xbb\xbf")
            assert "$VERSAO" in ps1.text and "painel_robos.ps1" in ps1.headers["content-disposition"]


def test_conector_ia_isolado_por_cliente(ambiente):
    """The AI connector (docs/conector-mcp.md): a connection made by alfa's
    admin sees and moves only alfa's robots, though beta has a robot with the
    same id. Full coverage in tests/test_conector_ia.py."""
    import config

    from tests.test_conector_ia import conectar, ferramenta

    antes = config.CONECTOR_IA
    config.CONECTOR_IA = True
    try:
        t = conectar("alfa", "admin@alfa.com")
        dados = ferramenta(t["access_token"], "ver_colmeia")["structuredContent"]
        assert dados["cliente"]["nome"] == "Alfa"
        with cliente_http("alfa") as c:
            entrar(c, "admin@alfa.com", "abelha-zumbi-73")
            assert {r["id"] for r in dados["robos"]} == {r["id"] for r in c.get("/api/robos").json()}
        assert ferramenta(t["access_token"], "iniciar_execucao", robo_id="rpa_conc")["isError"] is False
        with cliente_http("beta") as c:
            entrar(c, "admin@beta.com", "abelha-zumbi-73")
            assert c.get("/api/robos").json()[0]["status"] != "working"
    finally:
        config.CONECTOR_IA = antes


# ---- plans (planos.py) ----------------------------------------------------------


def test_planos_iniciais_e_so_a_colmeia_gerencia(ambiente):
    dw, _ = ambiente
    planos = {p["nome"]: p for p in dw.get("/api/admin/planos").json()}
    assert {n: (p["limite_robos"], p["preco_centavos"]) for n, p in planos.items()} == {
        "Essencial": (5, 5990), "Equipe": (10, 10990), "Profissional": (20, 19990), "Empresa": (50, 44990)
    }
    assert planos["Empresa"]["atendimento_prioritario"] and not planos["Essencial"]["atendimento_prioritario"]
    with _admin_de("alfa") as alfa:
        assert alfa.get("/api/admin/planos").status_code == 403
        assert alfa.post("/api/admin/planos", json={"nome": "Grátis", "limite_robos": 999, "preco_centavos": 0}).status_code == 403
        assert alfa.put(f"/api/admin/planos/{planos['Essencial']['id']}",
                        json={"nome": "Essencial", "limite_robos": 999, "preco_centavos": 0}).status_code == 403
        # nor give itself a plan or extra robots
        assert alfa.put(f"/api/admin/clientes/{_['alfa']['id']}", json={"plano_id": None, "robos_adicionais": 99}).status_code == 403
        # a client without a plan has no limit
        assert alfa.get("/api/plano").json() | {"robos": 0} == {
            "plano": None, "atendimento_prioritario": False, "robos_adicionais": 0, "limite_robos": None, "robos": 0, "pode_cadastrar": True
        }


def test_limite_de_robos_do_plano(ambiente):
    _, dados = ambiente
    with cliente_http("app") as dw:
        entrar(dw, **ADMIN)
        p = dw.post("/api/admin/planos", json={"nome": "Mini Teste", "limite_robos": 2, "preco_centavos": 1000})
        assert p.status_code == 201, p.text
        plano = p.json()
        assert dw.post("/api/admin/planos", json={"nome": "mini teste", "limite_robos": 3, "preco_centavos": 0}).status_code == 400
        c = dw.put(f"/api/admin/clientes/{dados['beta']['id']}", json={"plano_id": plano["id"]})
        assert c.status_code == 200, c.text
        assert c.json()["uso_plano"]["plano"] == "Mini Teste"
        try:
            with _admin_de("beta") as beta:
                existentes = beta.get("/api/plano").json()["robos"]
                # make room for exactly one more robot
                dw.put(f"/api/admin/clientes/{dados['beta']['id']}", json={"robos_adicionais": existentes - 1})
                uso = beta.get("/api/plano").json()
                assert uso["limite_robos"] == existentes + 1 and uso["pode_cadastrar"] is True
                assert beta.post("/api/robos", json={"nome": "Cabe", "setor": "Financeiro"}).status_code == 201
                r = beta.post("/api/robos", json={"nome": "Não cabe", "setor": "Financeiro"})
                assert r.status_code == 403 and "limite de uso justo" in r.json()["detail"]
                assert beta.get("/api/plano").json()["pode_cadastrar"] is False
                # a plan below the robots it already has: nothing is removed and events still arrive
                dw.put(f"/api/admin/clientes/{dados['beta']['id']}", json={"robos_adicionais": 0})
                assert len(beta.get("/api/robos").json()) == existentes + 1
            with cliente_http() as robo:
                ev = robo.post("/api/eventos", json={"robo_id": "rpa_conc", "status": "success"},
                               headers={"X-Token": dados["beta"]["token"]})
                assert ev.status_code == 204, ev.text
            # the plan in use can't be deleted, nor given while inactive
            assert dw.delete(f"/api/admin/planos/{plano['id']}").status_code == 400
            dw.put(f"/api/admin/planos/{plano['id']}", json={"nome": "Mini Teste", "limite_robos": 2, "preco_centavos": 1000, "ativo": False})
            assert dw.put(f"/api/admin/clientes/{dados['alfa']['id']}", json={"plano_id": plano["id"]}).status_code == 400
            # alfa never saw beta's plan
            with _admin_de("alfa") as alfa:
                assert alfa.get("/api/plano").json()["plano"] is None
        finally:
            dw.put(f"/api/admin/clientes/{dados['beta']['id']}", json={"plano_id": None, "robos_adicionais": 0})
        assert dw.delete(f"/api/admin/planos/{plano['id']}").status_code == 200


# ---- "Esqueci minha senha" (recuperar_senha.py) --------------------------------

import auth  # noqa: E402
import config  # noqa: E402
import emails  # noqa: E402
import verificar_email  # noqa: E402


@pytest.fixture
def caixa_de_email(monkeypatch):
    """E-mails switched on (log mode) and captured instead of sent."""
    enviados: list[emails.Email] = []
    monkeypatch.setattr(config, "EMAIL_SO_LOG", True)
    monkeypatch.setattr(emails, "enviar", lambda email: enviados.append(email) or True)
    auth._FALHAS.clear()
    verificar_email._ENVIOS.clear()
    verificar_email._ENVIOS_CLIENTE.clear()
    yield enviados
    auth._FALHAS.clear()


def _usuario_para_recuperar(dw, dados, slug: str, email: str, caixa: list) -> None:
    dw.post("/api/auth/cliente-ativo", json={"cliente_id": dados[slug]["id"]})
    r = dw.post("/api/usuarios", json={"nome": "Pessoa Esquecida", "email": email, "perfil": "admin", "senha": "abelha-zumbi-73"})
    assert r.status_code == 201, r.text
    # the "confirme seu e-mail" sent on creation isn't what these tests read
    assert caixa and caixa[-1].assunto.startswith("Confirme seu e-mail")
    caixa.clear()


def _token_do_email(email: emails.Email, pagina: str = "redefinir-senha") -> tuple[str, str]:
    import re

    url = re.search(rf"(https?://\S+/{pagina}\.html)#t=(\S+)", email.texto)
    assert url, email.texto
    return url.group(1), url.group(2)


def test_recuperar_senha_desligado_sem_email(ambiente):
    auth._FALHAS.clear()
    with cliente_http("alfa") as c:
        assert c.get("/api/publico/marca").json()["recuperar_senha"] is False
        assert c.post("/api/publico/esqueci-senha", json={"email": "admin@alfa.com"}).status_code == 404
        assert c.post("/api/publico/redefinir-senha/verificar", json={"token": "x" * 40}).status_code == 404


def test_recuperar_senha_pelo_email(ambiente, caixa_de_email):
    dw, dados = ambiente
    _usuario_para_recuperar(dw, dados, "alfa", "esqueci@alfa.com", caixa_de_email)
    with cliente_http("alfa") as antiga:
        entrar(antiga, "esqueci@alfa.com", "abelha-zumbi-73")
        assert antiga.get("/api/auth/me").status_code == 200

        # asked at app.: the link points at the person's own address
        with cliente_http("app") as c:
            assert c.get("/api/publico/marca").json()["recuperar_senha"] is True
            r = c.post("/api/publico/esqueci-senha", json={"email": "Esqueci@Alfa.com "})
            assert r.status_code == 200 and r.json() == {"ok": True}
        assert len(caixa_de_email) == 1
        assert caixa_de_email[0].para == "esqueci@alfa.com"
        url, token = _token_do_email(caixa_de_email[0])
        assert url == "http://alfa.localhost/redefinir-senha.html"
        assert token in caixa_de_email[0].html

        # the link only works at its own client's address
        with cliente_http("beta") as c:
            assert c.post("/api/publico/redefinir-senha/verificar", json={"token": token}).status_code == 400
            r = c.post("/api/publico/redefinir-senha", json={"token": token, "senha": "girafa-voadora-58"})
            assert r.status_code == 400
        with cliente_http("alfa") as c:
            r = c.post("/api/publico/redefinir-senha/verificar", json={"token": token})
            assert r.status_code == 200 and r.json() == {"email": "esqueci@alfa.com", "senha_minimo": 8, "equipe": False, "palavras": ["Alfa", "alfa"]}
            # same rules as everywhere else
            r = c.post("/api/publico/redefinir-senha", json={"token": token, "senha": "senha123"})
            assert r.status_code == 400
            r = c.post("/api/publico/redefinir-senha", json={"token": token, "senha": "girafa-voadora-58"})
            assert r.status_code == 200, r.text
            # single use
            r = c.post("/api/publico/redefinir-senha", json={"token": token, "senha": "girafa-voadora-59"})
            assert r.status_code == 400

        # every session ended; the warning e-mail went out
        assert antiga.get("/api/auth/me").status_code == 401
        assert caixa_de_email[-1].assunto.startswith("Sua senha foi alterada")

    with cliente_http("alfa") as c:
        assert c.post("/api/auth/login", json={"email": "esqueci@alfa.com", "senha": "abelha-zumbi-73"}).status_code == 401
        entrar(c, "esqueci@alfa.com", "girafa-voadora-58")
        resultados = [a["resultado"] for a in c.get("/api/auth/acessos").json()]
        assert resultados[:4] == ["sucesso", "senha_incorreta", "senha_redefinida", "redefinicao_pedida"]


def test_recuperar_senha_nao_revela_email_nem_inunda_a_caixa(ambiente, caixa_de_email):
    dw, dados = ambiente
    _usuario_para_recuperar(dw, dados, "beta", "esqueci@beta.com", caixa_de_email)
    with cliente_http("beta") as c:
        r = c.post("/api/publico/esqueci-senha", json={"email": "ninguem@beta.com"})
        assert r.status_code == 200 and r.json() == {"ok": True}
        assert caixa_de_email == []
        for _ in range(5):
            assert c.post("/api/publico/esqueci-senha", json={"email": "esqueci@beta.com"}).json() == {"ok": True}
        assert len(caixa_de_email) == 3
        # only the latest link works
        antigos = [_token_do_email(e)[1] for e in caixa_de_email]
        assert c.post("/api/publico/redefinir-senha/verificar", json={"token": antigos[0]}).status_code == 400
        assert c.post("/api/publico/redefinir-senha/verificar", json={"token": antigos[-1]}).status_code == 200
        # too many requests from one IP
        for _ in range(10):
            c.post("/api/publico/esqueci-senha", json={"email": "ninguem@beta.com"})
        assert c.post("/api/publico/esqueci-senha", json={"email": "ninguem@beta.com"}).status_code == 429


def test_link_de_senha_vencido(ambiente, caixa_de_email):
    import db as banco
    from datetime import timedelta

    dw, dados = ambiente
    _usuario_para_recuperar(dw, dados, "alfa", "vencido@alfa.com", caixa_de_email)
    with cliente_http("alfa") as c:
        c.post("/api/publico/esqueci-senha", json={"email": "vencido@alfa.com"})
        _, token = _token_do_email(caixa_de_email[0])
        with banco.SessionLocal() as s:
            pedido = s.get(banco.RedefinicaoSenha, auth.sha256(token))
            pedido.expira_em = banco.utcnow() - timedelta(minutes=1)
            s.commit()
        assert c.post("/api/publico/redefinir-senha/verificar", json={"token": token}).status_code == 400


def test_recuperar_senha_da_equipe_colmeia(ambiente, caixa_de_email):
    with cliente_http("alfa") as c:
        assert c.post("/api/publico/esqueci-senha", json={"email": ADMIN["email"]}).status_code == 200
        url, token = _token_do_email(caixa_de_email[0])
        assert url == "http://app.localhost/redefinir-senha.html"
    with cliente_http("app") as c:
        r = c.post("/api/publico/redefinir-senha/verificar", json={"token": token})
        assert r.status_code == 200 and r.json()["senha_minimo"] == 12


# ---- e-mail confirmation (verificar_email.py) ----------------------------------


def test_confirmar_email_ao_criar_usuario(ambiente, caixa_de_email):
    dw, dados = ambiente
    dw.post("/api/auth/cliente-ativo", json={"cliente_id": dados["alfa"]["id"]})
    r = dw.post("/api/usuarios", json={"nome": "Nova Pessoa", "email": "Nova@Alfa.com", "perfil": "visualizador", "senha": "abelha-zumbi-73"})
    assert r.status_code == 201 and r.json()["email_verificado"] is False
    assert len(caixa_de_email) == 1 and caixa_de_email[0].para == "nova@alfa.com"
    url, token = _token_do_email(caixa_de_email[0], "confirmar-email")
    assert url == "http://alfa.localhost/confirmar-email.html"
    assert token in caixa_de_email[0].html

    with cliente_http("alfa") as c:
        entrar(c, "nova@alfa.com", "abelha-zumbi-73")
        me = c.get("/api/auth/me").json()
        assert me["usuario"]["email_verificado"] is False and me["emails"] is True
        # a new link right after the first one waits a minute
        assert c.post("/api/auth/email/reenviar").status_code == 429

        # refused at another client's address
        with cliente_http("beta") as outro:
            assert outro.post("/api/publico/confirmar-email/verificar", json={"token": token}).status_code == 400
            assert outro.post("/api/publico/confirmar-email", json={"token": token}).status_code == 400
        # checking it changes nothing
        r = c.post("/api/publico/confirmar-email/verificar", json={"token": token})
        assert r.status_code == 200 and r.json() == {"email": "nova@alfa.com"}
        assert c.get("/api/auth/me").json()["usuario"]["email_verificado"] is False
        r = c.post("/api/publico/confirmar-email", json={"token": token})
        assert r.status_code == 200 and r.json() == {"ok": True, "email": "nova@alfa.com"}
        # single use
        assert c.post("/api/publico/confirmar-email", json={"token": token}).status_code == 400
        assert c.get("/api/auth/me").json()["usuario"]["email_verificado"] is True
        assert c.post("/api/auth/email/reenviar").status_code == 400
        assert c.get("/api/auth/acessos").json()[0]["resultado"] == "email_confirmado"

    usuarios = {u["email"]: u for u in dw.get("/api/usuarios").json()}
    assert usuarios["nova@alfa.com"]["email_verificado"] is True


def test_reenviar_confirmacao_com_limite(ambiente, caixa_de_email, monkeypatch):
    agora = [5000.0]
    monkeypatch.setattr(verificar_email, "relogio", lambda: agora[0])
    verificar_email._ENVIOS.clear()
    verificar_email._ENVIOS_CLIENTE.clear()
    dw, dados = ambiente
    dw.post("/api/auth/cliente-ativo", json={"cliente_id": dados["beta"]["id"]})
    r = dw.post("/api/usuarios", json={"nome": "Reenvio", "email": "reenvio@beta.com", "perfil": "admin", "senha": "abelha-zumbi-73"})
    assert r.status_code == 201
    with cliente_http("beta") as c:
        entrar(c, "reenvio@beta.com", "abelha-zumbi-73")
        for _ in range(4):
            agora[0] += 61
            assert c.post("/api/auth/email/reenviar").status_code == 200
        assert len(caixa_de_email) == 5
        agora[0] += 61
        r = c.post("/api/auth/email/reenviar")
        assert r.status_code == 429 and "amanhã" in r.json()["detail"]
        # only the latest link works
        tokens = [_token_do_email(e, "confirmar-email")[1] for e in caixa_de_email]
        assert c.post("/api/publico/confirmar-email/verificar", json={"token": tokens[0]}).status_code == 400
        assert c.post("/api/publico/confirmar-email/verificar", json={"token": tokens[-1]}).status_code == 200
        # a day later it can send again
        agora[0] += 86400
        assert c.post("/api/auth/email/reenviar").status_code == 200
    # someone else's resend is theirs only: needs a session
    with cliente_http("beta") as anonimo:
        assert anonimo.post("/api/auth/email/reenviar").status_code == 401


def test_link_de_confirmacao_vencido(ambiente, caixa_de_email):
    import db as banco
    from datetime import timedelta

    dw, dados = ambiente
    dw.post("/api/auth/cliente-ativo", json={"cliente_id": dados["alfa"]["id"]})
    dw.post("/api/usuarios", json={"nome": "Vencida", "email": "vencida@alfa.com", "perfil": "admin", "senha": "abelha-zumbi-73"})
    _, token = _token_do_email(caixa_de_email[0], "confirmar-email")
    with banco.SessionLocal() as s:
        pedido = s.get(banco.VerificacaoEmail, auth.sha256(token))
        pedido.expira_em = banco.utcnow() - timedelta(minutes=1)
        s.commit()
    with cliente_http("alfa") as c:
        assert c.post("/api/publico/confirmar-email", json={"token": token}).status_code == 400


def test_redefinir_senha_tambem_confirma_o_email(ambiente, caixa_de_email):
    dw, dados = ambiente
    _usuario_para_recuperar(dw, dados, "beta", "confirma-pela-senha@beta.com", caixa_de_email)
    with cliente_http("beta") as c:
        c.post("/api/publico/esqueci-senha", json={"email": "confirma-pela-senha@beta.com"})
        _, token = _token_do_email(caixa_de_email[0])
        assert c.post("/api/publico/redefinir-senha", json={"token": token, "senha": "girafa-voadora-58"}).status_code == 200
        entrar(c, "confirma-pela-senha@beta.com", "girafa-voadora-58")
        assert c.get("/api/auth/me").json()["usuario"]["email_verificado"] is True


def test_confirmacao_sem_email_ligado(ambiente):
    dw, dados = ambiente
    dw.post("/api/auth/cliente-ativo", json={"cliente_id": dados["alfa"]["id"]})
    r = dw.post("/api/usuarios", json={"nome": "Sem Email", "email": "sem-email@alfa.com", "perfil": "admin", "senha": "abelha-zumbi-73"})
    assert r.status_code == 201
    with cliente_http("alfa") as c:
        entrar(c, "sem-email@alfa.com", "abelha-zumbi-73")
        assert c.get("/api/auth/me").json()["emails"] is False
        assert c.post("/api/auth/email/reenviar").status_code == 404


# ---- self sign-up (cadastro.py) ------------------------------------------------


@pytest.fixture
def cadastro_aberto(monkeypatch, caixa_de_email):
    monkeypatch.setattr(config, "CADASTRO_ABERTO", True)
    yield caixa_de_email


NOVA_CONTA = {
    "empresa": "Abelhas Unidas",
    "slug": "abelhas-unidas",
    "nome": "Rita Rainha",
    "email": "Rita@Abelhas.com",
    "senha": "girafa-voadora-58",
    "aceite": True,
    "perfil_uso": "empresa",
}


def test_cadastro_fechado(ambiente, caixa_de_email):
    with TestClient(main.app, base_url="http://localhost", follow_redirects=False) as c:
        assert c.get("/api/publico/cadastro/config").status_code == 404
        assert c.post("/api/publico/cadastro", json=NOVA_CONTA).status_code == 404
        # the page itself answers like an unknown one (goes to app., which has none)
        assert c.get("/cadastro/").status_code == 302


@precisa_do_site
def test_cadastro_sozinho_ate_entrar(ambiente, cadastro_aberto):
    caixa = cadastro_aberto
    dw, dados = ambiente
    with TestClient(main.app, base_url="http://localhost", follow_redirects=False) as c:
        r = c.get("/cadastro/")
        assert r.status_code == 200 and "gtm.js" in r.text and "noindex" in r.text
        cfg = c.get("/api/publico/cadastro/config").json()
        assert cfg["plano"] == {"nome": "Grátis", "limite_robos": 2} and cfg["turnstile"] is None
        assert c.get("/api/publico/cadastro/endereco", params={"slug": "abelhas-unidas"}).json()["disponivel"] is True
        assert c.get("/api/publico/cadastro/endereco", params={"slug": "alfa"}).json()["disponivel"] is False
        r = c.post("/api/publico/cadastro", json=NOVA_CONTA)
        assert r.status_code == 201 and r.json() == {"ok": True, "email": "rita@abelhas.com", "aviso_senha": None}
    assert len(caixa) == 1 and caixa[0].assunto.startswith("Confirme seu e-mail")
    url, token = _token_do_email(caixa[0], "confirmar-email")
    assert url == "http://abelhas-unidas.localhost/confirmar-email.html"

    # the Colmeia RPA team sees it on the free plan with the lower event limit
    clientes = {cl["slug"]: cl for cl in dw.get("/api/admin/clientes").json()}
    nova = clientes["abelhas-unidas"]
    assert nova["nome"] == "Abelhas Unidas" and nova["limite_eventos_min"] == 60

    with cliente_http("abelhas-unidas") as c:
        # no login before the e-mail is confirmed
        r = c.post("/api/auth/login", json={"email": "rita@abelhas.com", "senha": "girafa-voadora-58"})
        assert r.status_code == 403 and r.json()["detail"].startswith("Confirme seu e-mail")
        assert c.post("/api/publico/confirmar-email", json={"token": token}).status_code == 200
        entrar(c, "rita@abelhas.com", "girafa-voadora-58")
        me = c.get("/api/auth/me").json()
        assert me["usuario"]["perfil"] == "admin" and me["cliente"]["slug"] == "abelhas-unidas"
        plano = c.get("/api/plano").json()
        assert plano["plano"] == "Grátis" and plano["limite_robos"] == 2
        # an office of its own, with only the example robot (primeiros_passos.py)
        assert [r["id"] for r in c.get("/api/robos").json()] == ["robo-exemplo"]
        assert c.get("/api/setores").json() == ["Geral"]
        resultados = [a["resultado"] for a in c.get("/api/auth/acessos").json()]
        assert resultados[:4] == ["sucesso", "email_confirmado", "email_nao_confirmado", "conta_criada"]
    # its admin can't use it at another client's address
    with cliente_http("alfa") as c:
        assert c.post("/api/auth/login", json={"email": "rita@abelhas.com", "senha": "girafa-voadora-58"}).status_code == 403


def test_cadastro_recusa_dados_ruins(ambiente, cadastro_aberto):
    with TestClient(main.app, base_url="http://localhost") as c:
        ruins = [
            {"slug": "app"},                      # reserved
            {"slug": "alfa"},                     # taken
            {"slug": "Com Espaço"},               # invalid
            {"senha": "senha123"},                # one of the most used
            {"senha": "1234567"},                 # too short
            {"email": "sem-arroba"},
            {"aceite": False},
            {"perfil_uso": None},                 # the usage question is required
            {"perfil_uso": "hacker"},
            {"perfil_uso": "estudo"},            # option removed
        ]
        for mudanca in ruins:
            r = c.post("/api/publico/cadastro", json=NOVA_CONTA | {"slug": "conta-ruim"} | mudanca)
            assert r.status_code in (400, 422), mudanca
    assert cadastro_aberto == []


def test_cadastro_com_senha_fraca(ambiente, cadastro_aberto):
    """Built on the company's name: the account is created, with the warning
    in the answer and the banner on from the start."""
    from sqlalchemy import select

    from db import SessionLocal, Usuario

    with TestClient(main.app, base_url="http://localhost") as c:
        conta = NOVA_CONTA | {"slug": "fraca-unidas", "email": "fraca@abelhas.com", "senha": "abelhasunidas2026"}
        r = c.post("/api/publico/cadastro", json=conta)
        assert r.status_code == 201 and "empresa" in r.json()["aviso_senha"]
    with SessionLocal() as db:
        assert db.scalar(select(Usuario).where(Usuario.email == "fraca@abelhas.com")).senha_fraca is True


@precisa_do_site
def test_cadastro_perfil_de_uso_e_contato_comercial(ambiente, cadastro_aberto):
    """The usage type goes on the client; the consent to commercial contact
    (unticked by default) on the person, with when and which text, and they
    can withdraw it or give it later in Minha conta."""
    import cadastro
    import db as banco
    from sqlalchemy import select

    caixa = cadastro_aberto
    dw, _ = ambiente
    with TestClient(main.app, base_url="http://localhost") as c:
        pagina = c.get("/cadastro/").text
        # the form's box shows exactly the text kept as proof
        assert cadastro.TEXTOS_CONTATO[cadastro.VERSAO_CONTATO_CADASTRO] in pagina
        assert 'id="contato" type="checkbox" />' in pagina  # never pre-ticked
        assert '<label id="contato-linha" class="cad-aceite" hidden>' in pagina  # only after "Empresa"
        assert '<div id="whatsapp-linha" class="cad-whatsapp" hidden>' in pagina  # only with the box ticked
        # a bad number is refused only when it would be kept
        r = c.post("/api/publico/cadastro", json=NOVA_CONTA | {"slug": "quer-conversar", "email": "marina@silva.com", "contato_comercial": True, "whatsapp": "1234"})
        assert r.status_code == 400 and "WhatsApp" in r.json()["detail"]
        assert c.post("/api/publico/cadastro", json=NOVA_CONTA | {"slug": "quer-conversar", "email": "marina@silva.com", "contato_comercial": True, "whatsapp": "(11) 91234-5678"}).status_code == 201
        assert c.post("/api/publico/cadastro", json=NOVA_CONTA | {"slug": "so-dev", "email": "joao@gmail.com", "perfil_uso": "dev", "contato_comercial": True, "whatsapp": "11912345678"}).status_code == 201
        assert c.post("/api/publico/cadastro", json=NOVA_CONTA | {"slug": "sem-caixa", "email": "ana@oficina.com", "whatsapp": "11912345678"}).status_code == 201
    with banco.SessionLocal() as s:
        clientes = {cl.slug: cl for cl in s.scalars(select(banco.Cliente).where(banco.Cliente.slug.in_(["quer-conversar", "so-dev"])))}
        assert clientes["quer-conversar"].perfil_uso == "empresa" and clientes["so-dev"].perfil_uso == "dev"
        marina = s.scalar(select(banco.Usuario).where(banco.Usuario.email == "marina@silva.com"))
        joao = s.scalar(select(banco.Usuario).where(banco.Usuario.email == "joao@gmail.com"))
        assert marina.contato_comercial_em is not None and marina.contato_comercial_versao == "cadastro-2026-11"
        assert marina.whatsapp == "+5511912345678"
        # the box is about one's own company: a developer's tick records nothing
        assert joao.contato_comercial_em is None and joao.contato_comercial_versao is None and joao.whatsapp is None
        # no consent, no number
        assert s.scalar(select(banco.Usuario.whatsapp).where(banco.Usuario.email == "ana@oficina.com")) is None

    tokens = {e.para: _token_do_email(e, "confirmar-email")[1] for e in caixa}
    with cliente_http("quer-conversar") as c:
        assert c.post("/api/publico/confirmar-email", json={"token": tokens["marina@silva.com"]}).status_code == 200
        entrar(c, "marina@silva.com", NOVA_CONTA["senha"])
        contato = c.get("/api/auth/me").json()["usuario"]["contato_comercial"]
        assert contato == {"aceito": True, "texto": cadastro.TEXTOS_CONTATO[cadastro.VERSAO_CONTATO_MINHA_CONTA], "whatsapp": "+5511912345678"}
        # the number can be changed, refused when invalid, and removed with ""
        assert c.put("/api/auth/preferencias", json={"whatsapp": "+55 21 3456-7890"}).json()["whatsapp"] == "+552134567890"
        assert c.put("/api/auth/preferencias", json={"whatsapp": "(11) 1234"}).status_code == 400
        assert c.put("/api/auth/preferencias", json={"whatsapp": ""}).json()["whatsapp"] is None
        assert c.put("/api/auth/preferencias", json={"whatsapp": "11912345678"}).json()["whatsapp"] == "+5511912345678"
        # withdrawing clears the proof and the number; giving it again records the new text
        assert c.put("/api/auth/preferencias", json={"contato_comercial": False}).json()["contato_comercial"] is False
        with banco.SessionLocal() as s:
            u = s.scalar(select(banco.Usuario).where(banco.Usuario.email == "marina@silva.com"))
            assert u.contato_comercial_em is None and u.contato_comercial_versao is None and u.whatsapp is None
        # no number without the consent
        r = c.put("/api/auth/preferencias", json={"whatsapp": "11912345678"})
        assert r.status_code == 400 and "contato comercial" in r.json()["detail"]
        r = c.put("/api/auth/preferencias", json={"contato_comercial": True, "whatsapp": "11912345678"}).json()
        assert r["contato_comercial"] is True and r["whatsapp"] == "+5511912345678"
        with banco.SessionLocal() as s:
            u = s.scalar(select(banco.Usuario).where(banco.Usuario.email == "marina@silva.com"))
            assert u.contato_comercial_versao == "minha-conta-2026-11"
        # the usage type is never shown to the client's own people
        assert "perfil_uso" not in c.get("/api/auth/me").text

    # a developer account, people of clients created by the team, and the
    # team never get the choice
    with cliente_http("so-dev") as c:
        assert c.post("/api/publico/confirmar-email", json={"token": tokens["joao@gmail.com"]}).status_code == 200
        entrar(c, "joao@gmail.com", NOVA_CONTA["senha"])
        assert c.get("/api/auth/me").json()["usuario"]["contato_comercial"] is None
        assert c.put("/api/auth/preferencias", json={"contato_comercial": True}).status_code == 403
        assert c.put("/api/auth/preferencias", json={"whatsapp": "11912345678"}).status_code == 403
    with cliente_http("alfa") as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        assert c.get("/api/auth/me").json()["usuario"]["contato_comercial"] is None
        assert c.put("/api/auth/preferencias", json={"contato_comercial": True}).status_code == 403
    assert dw.get("/api/auth/me").json()["usuario"]["contato_comercial"] is None
    assert dw.put("/api/auth/preferencias", json={"contato_comercial": True}).status_code == 403
    assert dw.put("/api/auth/preferencias", json={"whatsapp": "11912345678"}).status_code == 403


def test_normalizar_whatsapp():
    import cadastro

    for texto, numero in [
        ("(11) 91234-5678", "+5511912345678"),
        ("11912345678", "+5511912345678"),
        ("+55 11 91234-5678", "+5511912345678"),
        ("5511912345678", "+5511912345678"),
        ("(21) 3456-7890", "+552134567890"),  # landline (WhatsApp Business)
        ("", None),
        (None, None),
        ("  ", None),
    ]:
        assert cadastro.normalizar_whatsapp(texto) == numero, texto
    for ruim in ["1234", "(11) 81234-5678", "(01) 91234-5678", "(11) 1234-5678", "+1 415 555 0100", "119123456789"]:
        with pytest.raises(ValueError):
            cadastro.normalizar_whatsapp(ruim)


def test_cadastro_nao_revela_email_existente(ambiente, cadastro_aberto):
    caixa = cadastro_aberto
    dw, dados = ambiente
    antes = len(dw.get("/api/admin/clientes").json())
    with TestClient(main.app, base_url="http://localhost") as c:
        r = c.post("/api/publico/cadastro", json=NOVA_CONTA | {"slug": "copia-alfa", "email": "admin@alfa.com"})
        assert r.status_code == 201 and r.json() == {"ok": True, "email": "admin@alfa.com", "aviso_senha": None}
    # no new client; the owner of the e-mail gets a note instead
    assert len(dw.get("/api/admin/clientes").json()) == antes
    assert len(caixa) == 1 and caixa[0].para == "admin@alfa.com"
    assert caixa[0].assunto.startswith("Você já tem uma conta")
    assert "http://alfa.localhost/login.html" in caixa[0].texto


def test_cadastro_turnstile_e_limite_por_ip(ambiente, cadastro_aberto, monkeypatch):
    import cadastro

    monkeypatch.setattr(config, "TURNSTILE_SECRET", "segredo")
    monkeypatch.setattr(config, "TURNSTILE_SITE_KEY", "chave-publica")
    respostas = []
    monkeypatch.setattr(cadastro, "turnstile_ok", lambda resposta, ip: respostas.append(resposta) or resposta == "humano")
    with TestClient(main.app, base_url="http://localhost") as c:
        assert c.get("/api/publico/cadastro/config").json()["turnstile"] == "chave-publica"
        r = c.post("/api/publico/cadastro", json=NOVA_CONTA | {"slug": "robo-malvado", "email": "robo@malvado.com"})
        assert r.status_code == 400
        r = c.post("/api/publico/cadastro", json=NOVA_CONTA | {"slug": "pessoa-real", "email": "pessoa@real.com", "turnstile": "humano"})
        assert r.status_code == 201
        assert respostas == [None, "humano"]
        # at most 5 valid sign-ups per IP in 15 minutes (the robot's one didn't count)
        for i in range(4):
            c.post("/api/publico/cadastro", json=NOVA_CONTA | {"slug": f"rajada-{i}", "email": f"r{i}@rajada.com", "turnstile": "humano"})
        r = c.post("/api/publico/cadastro", json=NOVA_CONTA | {"slug": "rajada-x", "email": "rx@rajada.com", "turnstile": "humano"})
        assert r.status_code == 429


def test_reenviar_confirmacao_pelo_login(ambiente, cadastro_aberto, monkeypatch):
    import verificar_email

    caixa = cadastro_aberto
    agora = [9000.0]
    monkeypatch.setattr(verificar_email, "relogio", lambda: agora[0])
    with TestClient(main.app, base_url="http://localhost") as c:
        c.post("/api/publico/cadastro", json=NOVA_CONTA | {"slug": "esquecida", "email": "esquecida@mel.com"})
        assert len(caixa) == 1
        agora[0] += 61
        assert c.post("/api/publico/cadastro/reenviar", json={"email": "esquecida@mel.com"}).json() == {"ok": True}
        assert len(caixa) == 2
        # same answer for unknown e-mails and for accounts made by the team
        agora[0] += 61
        assert c.post("/api/publico/cadastro/reenviar", json={"email": "ninguem@mel.com"}).json() == {"ok": True}
        assert c.post("/api/publico/cadastro/reenviar", json={"email": "admin@alfa.com"}).json() == {"ok": True}
        assert len(caixa) == 2
    # still works after the sign-up closes, so pending accounts can open
    monkeypatch.setattr(config, "CADASTRO_ABERTO", False)
    agora[0] += 61
    with TestClient(main.app, base_url="http://localhost") as c:
        assert c.post("/api/publico/cadastro/reenviar", json={"email": "esquecida@mel.com"}).status_code == 200
    assert len(caixa) == 3


# ---- first steps of a self sign-up account (primeiros_passos.py) ---------------


def _conta_nova(caixa, slug: str) -> TestClient:
    """A confirmed self sign-up account, logged in at its own address."""
    with TestClient(main.app, base_url="http://localhost") as c:
        r = c.post("/api/publico/cadastro", json=NOVA_CONTA | {"slug": slug, "email": f"admin@{slug}.com"})
        assert r.status_code == 201, r.text
    _, token = _token_do_email(caixa[-1], "confirmar-email")
    c = cliente_http(slug)
    assert c.post("/api/publico/confirmar-email", json={"token": token}).status_code == 200
    entrar(c, f"admin@{slug}.com", NOVA_CONTA["senha"])
    return c


def test_aviso_de_novo_cadastro_para_a_equipe(ambiente, cadastro_aberto):
    import db as banco
    from sqlalchemy import select

    caixa = cadastro_aberto
    dw, _ = ambiente
    # team members: the main admin (confirmed), one who switched it off and
    # one whose own e-mail isn't confirmed
    for email in ("desligou@colmeiarpa.local", "pendente@colmeiarpa.local"):
        r = dw.post("/api/admin/equipe", json={"nome": "Equipe", "email": email, "senha": "abelha-zumbi-73-equipe"})
        assert r.status_code == 201, r.text
    with banco.SessionLocal() as s:
        for u in s.scalars(select(banco.Usuario).where(banco.Usuario.perfil == "colmeia")):
            confirmado = u.email in ("admin@colmeiarpa.local", "desligou@colmeiarpa.local")
            u.email_verificado_em = banco.utcnow() if confirmado else None
            u.aviso_cadastro = False if u.email == "desligou@colmeiarpa.local" else None
        s.commit()
    try:
        assert dw.get("/api/auth/me").json()["usuario"]["aviso_cadastro"] is True
        caixa.clear()
        with TestClient(main.app, base_url="http://localhost") as c:
            r = c.post("/api/publico/cadastro", json=NOVA_CONTA | {"slug": "aviso-equipe", "email": "dona@aviso-equipe.com"})
            assert r.status_code == 201, r.text
        # nothing for the team until the e-mail is confirmed
        assert [e.para for e in caixa] == ["dona@aviso-equipe.com"]
        _, token = _token_do_email(caixa[0], "confirmar-email")
        with cliente_http("aviso-equipe") as c:
            assert c.post("/api/publico/confirmar-email", json={"token": token}).status_code == 200
            avisos = caixa[1:]
            assert [e.para for e in avisos] == ["admin@colmeiarpa.local"]
            aviso = avisos[0]
            assert aviso.assunto == "Novo cadastro · Empresa · Abelhas Unidas"
            for trecho in ("Rita Rainha", "dona@aviso-equipe.com (e-mail corporativo)", "aviso-equipe.localhost", "http://app.localhost/admin.html#clientes", "Nível: 2 · Empresa", "Tipo: Empresa"):
                assert trecho in aviso.texto
            assert "WhatsApp" not in aviso.texto
            assert "girafa-voadora-58" not in aviso.texto and token not in aviso.texto

            # a client admin can't switch the team's notice on
            entrar(c, "dona@aviso-equipe.com", NOVA_CONTA["senha"])
            assert c.put("/api/auth/preferencias", json={"aviso_cadastro": True}).status_code == 403
            # a second person of that client confirming doesn't notify again
            r = c.post("/api/usuarios", json={"nome": "Segunda", "email": "segunda@aviso-equipe.com", "perfil": "admin", "senha": "abelha-zumbi-73"})
            assert r.status_code == 201, r.text
            _, token2 = _token_do_email(caixa[-1], "confirmar-email")
            antes = len(caixa)
            assert c.post("/api/publico/confirmar-email", json={"token": token2}).status_code == 200
            assert len(caixa) == antes

        # the team switches it off in Minha conta
        r = dw.put("/api/auth/preferencias", json={"aviso_cadastro": False})
        assert r.status_code == 200 and r.json()["aviso_cadastro"] is False
        assert dw.get("/api/auth/me").json()["usuario"]["aviso_cadastro"] is False
        with banco.SessionLocal() as s:
            import aviso_cadastro

            assert aviso_cadastro.destinatarios(s) == []
    finally:
        with banco.SessionLocal() as s:
            for u in s.scalars(select(banco.Usuario).where(banco.Usuario.perfil == "colmeia")):
                u.email_verificado_em = None
                u.aviso_cadastro = None
            s.commit()


def test_alerta_de_robo_com_erro(ambiente, caixa_de_email, monkeypatch):
    import alertas_erro
    import db as banco
    from datetime import timedelta

    caixa = caixa_de_email
    dw, dados = ambiente
    agora = [banco.utcnow()]
    monkeypatch.setattr(alertas_erro, "relogio", lambda: agora[0])
    alertas_erro.limpar()
    caixa.clear()

    def rodada():
        with banco.SessionLocal() as s:
            return alertas_erro.rodada(s)

    def para_quem():
        return {e.para for e in caixa}

    # a success and the admin's test button never alert
    _evento(dados["alfa"]["token"], "rpa_conc", "success")
    dw.post("/api/auth/cliente-ativo", json={"cliente_id": dados["alfa"]["id"]})
    assert dw.post("/api/robos/rpa_conc/teste", json={"status": "error"}).status_code == 204
    assert rodada() == 0

    # first error: right away, to alfa's admins only (no viewer, no beta)
    _evento(dados["alfa"]["token"], "rpa_conc", "error")
    assert rodada() > 0
    assert "admin@alfa.com" in para_quem()
    assert all(e.endswith("@alfa.com") for e in para_quem()) and "visualizador@alfa.com" not in para_quem()
    primeiro = next(e for e in caixa if e.para == "admin@alfa.com")
    assert primeiro.assunto == "Robô com erro: Robô Conciliação · Alfa"
    assert "http://alfa.localhost/?robo=rpa_conc" in primeiro.texto

    # more errors inside the hour: only counted, one summary when it ends
    caixa.clear()
    for _ in range(3):
        _evento(dados["alfa"]["token"], "rpa_conc", "error")
    assert rodada() == 0
    agora[0] += timedelta(minutes=61)
    assert rodada() > 0
    resumo = next(e for e in caixa if e.para == "admin@alfa.com")
    assert resumo.assunto.startswith("Robô ainda com erro") and "falhou mais 3 vezes" in resumo.texto
    # stopped failing: nothing more
    caixa.clear()
    agora[0] += timedelta(minutes=61)
    assert rodada() == 0 and caixa == []

    # an admin who switched it off doesn't get it; a viewer can't switch it
    with cliente_http("alfa") as c:
        entrar(c, "visualizador@alfa.com", "abelha-zumbi-73")
        assert c.put("/api/auth/preferencias", json={"alerta_erro": True}).status_code == 403
    with cliente_http("alfa") as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        assert c.get("/api/auth/me").json()["usuario"]["alerta_erro"] is True
        assert c.put("/api/auth/preferencias", json={"alerta_erro": False}).json()["alerta_erro"] is False
        _evento(dados["alfa"]["token"], "rpa_conc", "error")
        rodada()
        assert "admin@alfa.com" not in para_quem()
        c.put("/api/auth/preferencias", json={"alerta_erro": True})

    # daily cap per client
    caixa.clear()
    alertas_erro.limpar()
    monkeypatch.setattr(alertas_erro, "MAX_ALERTAS_DIA", 0)
    _evento(dados["beta"]["token"], "rpa_conc", "error")
    assert rodada() == 0 and caixa == []
    alertas_erro.limpar()


def test_alerta_de_erro_no_plano_gratis_so_o_primeiro_admin(ambiente, cadastro_aberto, monkeypatch):
    import alertas_erro
    import db as banco
    from sqlalchemy import select

    caixa = cadastro_aberto
    alertas_erro.limpar()
    c = _conta_nova(caixa, "alerta-gratis")
    with c:
        r = c.post("/api/usuarios", json={"nome": "Outra", "email": "outra@alerta-gratis.com", "perfil": "admin", "senha": "abelha-zumbi-73"})
        assert r.status_code == 201, r.text
        assert c.post("/api/robos", json={"nome": "Robô Notas", "setor": "Geral", "id": "rpa_notas"}).status_code == 201
        token = c.post("/api/tokens", json={"nome": "Robôs"}).json()["token"]
    caixa.clear()
    _evento(token, "rpa_notas", "error")
    with banco.SessionLocal() as s:
        assert alertas_erro.rodada(s) == 1
    assert [e.para for e in caixa] == ["admin@alerta-gratis.com"]
    # the example robot never alerts
    with banco.SessionLocal() as s:
        exemplo = s.scalar(select(banco.Robo).where(banco.Robo.origem == "exemplo"))
        if exemplo is not None:
            import servicos

            servicos.registrar_evento(s, exemplo, "error", "x", conta_economia=False)
            assert exemplo.id not in alertas_erro._ESTADO.janelas
    alertas_erro.limpar()


def test_conta_nova_tem_robo_de_exemplo_ate_o_primeiro_evento(ambiente, cadastro_aberto):
    c = _conta_nova(cadastro_aberto, "primeiros-passos")
    with c:
        assert c.get("/api/auth/me").json()["primeiros_passos"] is True
        robos = c.get("/api/robos").json()
        assert [(r["id"], r["setor"], r["origem"]) for r in robos] == [("robo-exemplo", "Geral", "exemplo")]
        # the example doesn't take a place in the free plan (2 robots)
        assert c.get("/api/plano").json()["robos"] == 0
        for nome in ("Robô Um", "Robô Dois"):
            assert c.post("/api/robos", json={"nome": nome, "setor": "Geral"}).status_code == 201
        assert c.post("/api/robos", json={"nome": "Robô Três", "setor": "Geral"}).status_code == 403
        real = next(r["id"] for r in c.get("/api/robos").json() if r["nome"] == "Robô Um")

        # the admin's test button isn't the first event
        assert c.post(f"/api/robos/{real}/teste", json={"status": "success"}).status_code == 204
        assert c.get("/api/auth/me").json()["primeiros_passos"] is True

        token = c.post("/api/tokens", json={"nome": "Primeiro"}).json()["token"]
        with cliente_http() as robo:
            r = robo.post("/api/eventos", json={"robo_id": real, "status": "success"}, headers={"X-Token": token})
            assert r.status_code in (200, 201, 204), r.text
        # the example leaves; the guide is done
        assert "robo-exemplo" not in [r["id"] for r in c.get("/api/robos").json()]
        assert c.get("/api/auth/me").json()["primeiros_passos"] is False


def test_robo_de_exemplo_so_trabalha_com_alguem_olhando(ambiente, cadastro_aberto, monkeypatch):
    import primeiros_passos
    from realtime import hub

    c = _conta_nova(cadastro_aberto, "exemplo-olhando")
    agora = [100.0]
    monkeypatch.setattr(primeiros_passos, "relogio", lambda: agora[0])
    monkeypatch.setattr(primeiros_passos, "_FASES", {})
    with c:
        cliente_id = c.get("/api/auth/me").json()["cliente"]["id"]
        # nobody watching: nothing moves
        assert primeiros_passos.passo() == 0
        # (the app's own background task may take a step too: check the robot)
        class TelaAberta:
            async def send_json(self, mensagem):
                pass

        monkeypatch.setitem(hub.conexoes, cliente_id, {TelaAberta()})
        primeiros_passos.passo()
        assert c.get("/api/robos").json()[0]["status"] == "working"
        assert primeiros_passos.passo() == 0  # still working
        agora[0] += 16
        primeiros_passos.passo()
        assert c.get("/api/robos").json()[0]["status"] in ("success", "error")
        # simulated runs never count as savings
        resultados = c.get("/api/metricas/resultados").json()
        assert resultados["total"]["execucoes"] == 0
        # another client's open screens don't move it
        monkeypatch.setitem(hub.conexoes, cliente_id, set())
        agora[0] += 100
        assert primeiros_passos.passo() == 0


def test_contas_da_equipe_nao_tem_primeiros_passos(ambiente):
    dw, dados = ambiente
    with cliente_http("alfa") as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        assert c.get("/api/auth/me").json()["primeiros_passos"] is False
        assert all(r["origem"] != "exemplo" for r in c.get("/api/robos").json())


# ---- weekly summary (resumo_semanal.py) ----------------------------------------


def test_resumo_semanal(ambiente, cadastro_aberto):
    from datetime import date, datetime, timezone

    from sqlalchemy import select

    import db as banco
    import resumo_semanal

    caixa = cadastro_aberto
    dw, dados = ambiente

    # a free account with two admins and a robot that saves 30 min a run at R$ 60/h
    gratis = _conta_nova(caixa, "resumo-gratis")
    with gratis:
        assert gratis.post("/api/usuarios", json={"nome": "Segunda Admin", "email": "segunda@resumo-gratis.com", "perfil": "admin", "senha": "abelha-zumbi-73"}).status_code == 201
        robo = gratis.post("/api/robos", json={"nome": "Conciliador", "setor": "Geral"}).json()["id"]
        funcao = gratis.post("/api/metricas/funcoes", json={"nome": "Analista", "custo_hora_centavos": 6000}).json()["id"]
        r = gratis.put(f"/api/metricas/robos/{robo}", json={"modo": "execucao", "minutos": 30, "funcao_id": funcao})
        assert r.status_code == 200, r.text
        assert gratis.get("/api/auth/me").json()["usuario"]["resumo_semanal"] is True

    # a client of the team (no plan): every admin who didn't unsubscribe
    dw.post("/api/auth/cliente-ativo", json={"cliente_id": dados["alfa"]["id"]})
    dw.post("/api/usuarios", json={"nome": "Leitora", "email": "resumo@alfa.com", "perfil": "admin", "senha": "abelha-zumbi-73"})
    with cliente_http("alfa") as alfa:
        entrar(alfa, "admin@alfa.com", "abelha-zumbi-73")
        assert alfa.put("/api/auth/preferencias", json={"resumo_semanal": False}).json()["resumo_semanal"] is False

    with banco.SessionLocal() as s:
        cg = s.scalar(select(banco.Cliente).where(banco.Cliente.slug == "resumo-gratis"))
        rg = s.scalar(select(banco.Robo).where(banco.Robo.cliente_id == cg.id, banco.Robo.codigo == robo))
        ra = s.scalar(select(banco.Robo).where(banco.Robo.cliente_id == dados["alfa"]["id"], banco.Robo.codigo == "rpa_conc"))
        s.add_all([
            banco.ResumoDiario(robo_id=rg.id, cliente_id=cg.id, dia=date(2026, 11, 10), sucessos=4, erros=1),
            banco.ResumoDiario(robo_id=rg.id, cliente_id=cg.id, dia=date(2026, 11, 4), sucessos=2),
            banco.ResumoDiario(robo_id=ra.id, cliente_id=ra.cliente_id, dia=date(2026, 11, 12), sucessos=3),
        ])
        s.commit()
        segunda_9h = datetime(2026, 11, 16, 12, 0, tzinfo=timezone.utc)  # 9:00 in Brasília
        # too early, too late in the week
        assert resumo_semanal.rodada(s, datetime(2026, 11, 16, 10, 0, tzinfo=timezone.utc)) == 0
        assert resumo_semanal.rodada(s, datetime(2026, 11, 19, 12, 0, tzinfo=timezone.utc)) == 0
        caixa.clear()
        enviados = resumo_semanal.rodada(s, segunda_9h)
        # never twice for the same week, even after a restart
        assert resumo_semanal.rodada(s, segunda_9h) == 0

    por_pessoa = {e.para: e for e in caixa}
    assert enviados == len(caixa)
    # free plan: only its first admin, with the upgrade line and the dashboard's numbers
    e = por_pessoa["admin@resumo-gratis.com"]
    assert "segunda@resumo-gratis.com" not in por_pessoa
    assert e.assunto == "Resumo da semana (09/11 a 15/11) · Abelhas Unidas"
    assert "R$\u00a0120" in e.html and "horas economizadas" in e.html and "conta gratuita usa" in e.texto and "#planos" not in e.texto
    assert "+100% em relação à semana anterior" in e.texto
    assert "O robô que mais economizou foi Conciliador: 2 horas." in e.texto
    assert e.cabecalhos["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    assert "http://resumo-gratis.localhost/descadastrar.html#t=" in e.html
    # paid (no plan here): the admins who didn't turn it off, without the upgrade line
    assert "admin@alfa.com" not in por_pessoa
    alfa_emails = [p for p in por_pessoa if p.endswith("@alfa.com")]
    assert "resumo@alfa.com" in alfa_emails and all("plano Grátis" not in por_pessoa[p].texto for p in alfa_emails)
    # clients without runs got nothing
    assert not [p for p in por_pessoa if p.endswith("@beta.com")]

    # the one-click unsubscribe (mail apps post a form to the header's address)
    token = e.cabecalhos["List-Unsubscribe"].split("t=")[1].rstrip(">")
    with cliente_http("resumo-gratis") as c:
        r = c.post(f"/api/publico/resumo/descadastrar?t={token}", data={"List-Unsubscribe": "One-Click"})
        assert r.status_code == 200 and r.json() == {"ok": True}
        # an unknown token answers the same
        assert c.post("/api/publico/resumo/descadastrar", json={"t": "x" * 30}).json() == {"ok": True}
    with gratis:
        assert gratis.get("/api/auth/me").json()["usuario"]["resumo_semanal"] is False


def test_resumo_semanal_limite_por_dia(ambiente, caixa_de_email, monkeypatch):
    from datetime import datetime, timezone

    import db as banco
    import resumo_semanal

    monkeypatch.setattr(resumo_semanal, "MAX_CLIENTES_DIA", 0)
    with banco.SessionLocal() as s:
        assert resumo_semanal.rodada(s, datetime(2026, 11, 23, 12, 0, tzinfo=timezone.utc)) == 0
    assert caixa_de_email == []


def test_clientes_mostra_nivel_do_cadastro_so_para_a_equipe(ambiente, cadastro_aberto):
    """Clientes (Colmeia RPA team only) lists self sign-ups by priority:
    1 wants to talk, 2 company (newest first), 3 developer, 4 personal
    use or study, then clients
    without a level. Contact details only for level 1."""
    import db as banco
    from sqlalchemy import select

    dw, _ = ambiente
    with TestClient(main.app, base_url="http://localhost") as c:
        for dados in [
            {"slug": "empresa-antiga", "email": "ana@gmail.com"},
            {"slug": "so-dev-2", "email": "joao@consultoria.com", "perfil_uso": "dev"},
            {"slug": "estudo-pessoal", "email": "leo@gmail.com", "perfil_uso": "pessoal"},
            {"slug": "transportes-silva", "email": "marina@transportes-silva.com.br", "contato_comercial": True, "whatsapp": "(11) 91234-5678"},
            {"slug": "empresa-nova", "email": "bia@oficina.com.br"},
        ]:
            assert c.post("/api/publico/cadastro", json=NOVA_CONTA | dados).status_code == 201

    clientes = dw.get("/api/admin/clientes").json()
    # other tests' sign-ups share the database: check the relative order
    meus = ["transportes-silva", "empresa-nova", "empresa-antiga", "so-dev-2", "estudo-pessoal"]
    assert [cl["slug"] for cl in clientes if cl["slug"] in meus] == meus
    niveis = [(cl["cadastro"] or {}).get("nivel") or 9 for cl in clientes]
    assert niveis == sorted(niveis)  # level 1 on top, clients without a level last
    sem_nivel = [cl for cl in clientes if cl["cadastro"] is None]
    assert {"alfa", "beta"} <= {cl["slug"] for cl in sem_nivel}  # created by the team: no level
    assert [cl["nome"] for cl in sem_nivel] == sorted(cl["nome"] for cl in sem_nivel)
    por_slug = {cl["slug"]: cl["cadastro"] for cl in clientes}
    marina = por_slug["transportes-silva"]
    assert marina["nivel"] == 1 and marina["nivel_nome"] == "Quer conversar" and marina["email_corporativo"] is True
    assert marina["contato"]["email"] == "marina@transportes-silva.com.br"
    assert marina["contato"]["whatsapp"] == "+5511912345678" and marina["contato"]["aceito_em"]
    # Gmail is never "pessoal": just no tag; no consent, no contact details
    assert por_slug["empresa-antiga"] == por_slug["empresa-antiga"] | {"nivel": 2, "email_corporativo": False, "contato": None}
    assert por_slug["so-dev-2"]["nivel"] == 3 and por_slug["so-dev-2"]["contato"] is None

    # withdrawing the consent moves the account to level 2 right away
    with banco.SessionLocal() as s:
        u = s.scalar(select(banco.Usuario).where(banco.Usuario.email == "marina@transportes-silva.com.br"))
        u.contato_comercial_em = u.contato_comercial_versao = u.whatsapp = None
        s.commit()
    marina = next(cl["cadastro"] for cl in dw.get("/api/admin/clientes").json() if cl["slug"] == "transportes-silva")
    assert marina["nivel"] == 2 and marina["contato"] is None

    # the client's own people never see any of it
    with cliente_http("alfa") as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        assert c.get("/api/admin/clientes").status_code == 403
        assert "nivel" not in c.get("/api/auth/me").text


def test_email_corporativo():
    import cadastro

    assert cadastro.email_corporativo("marina@transportes-silva.com.br")
    assert cadastro.email_corporativo("joao@consultoria.com")
    for gratis in ["ana@gmail.com", "x@HOTMAIL.com", "y@outlook.com.br", "z@uol.com.br", "w@icloud.com"]:
        assert not cadastro.email_corporativo(gratis), gratis


def test_aviso_de_novo_cadastro_segue_o_nivel(ambiente, cadastro_aberto):
    """The team notice's subject and text follow the sign-up's level; the
    WhatsApp only goes for level 1."""
    import db as banco
    from sqlalchemy import select

    caixa = cadastro_aberto
    with banco.SessionLocal() as s:
        admin = s.scalar(select(banco.Usuario).where(banco.Usuario.email == "admin@colmeiarpa.local"))
        admin.email_verificado_em = banco.utcnow()
        s.commit()
    try:
        casos = [
            ({"slug": "aviso-quer", "email": "marina@aviso-quer.com.br", "contato_comercial": True, "whatsapp": "(11) 91234-5678"}, "🔥 Quer conversar · Abelhas Unidas"),
            ({"slug": "aviso-dev", "email": "joao.dev@gmail.com", "perfil_uso": "dev", "whatsapp": "(11) 91234-5678"}, "Novo cadastro · Dev/consultor · Abelhas Unidas"),
            # personal use: the box and the WhatsApp are ignored even if sent
            ({"slug": "aviso-pessoal", "email": "bia.estudo@gmail.com", "perfil_uso": "pessoal", "contato_comercial": True, "whatsapp": "(11) 91234-5678"}, "Novo cadastro · Pessoal/estudo · Abelhas Unidas"),
        ]
        for dados, assunto in casos:
            caixa.clear()
            with TestClient(main.app, base_url="http://localhost") as c:
                assert c.post("/api/publico/cadastro", json=NOVA_CONTA | dados).status_code == 201
            _, token = _token_do_email(caixa[0], "confirmar-email")
            with cliente_http(dados["slug"]) as c:
                assert c.post("/api/publico/confirmar-email", json={"token": token}).status_code == 200
            aviso = next(e for e in caixa if e.para == "admin@colmeiarpa.local")
            assert aviso.assunto == assunto
            if dados["slug"] == "aviso-quer":
                for trecho in ("Nível: 1 · Quer conversar. Combine o contato hoje.", "(e-mail corporativo)", "WhatsApp: (11) 91234-5678 · https://wa.me/5511912345678"):
                    assert trecho in aviso.texto
                assert "wa.me/5511912345678" in aviso.html
            elif dados["slug"] == "aviso-dev":
                assert "Nível: 3 · Dev/consultor" in aviso.texto and "Tipo: Desenvolvedor ou consultor de automação" in aviso.texto
                assert "WhatsApp" not in aviso.texto and "e-mail corporativo" not in aviso.texto
            else:
                assert "Nível: 4 · Pessoal/estudo" in aviso.texto and "Tipo: Uso pessoal ou estudo" in aviso.texto
                assert "WhatsApp" not in aviso.texto
                with banco.SessionLocal() as s:
                    pessoa = s.scalar(select(banco.Usuario).where(banco.Usuario.email == "bia.estudo@gmail.com"))
                    assert pessoa.cliente.perfil_uso == "pessoal"
                    assert pessoa.contato_comercial_em is None and pessoa.whatsapp is None
    finally:
        with banco.SessionLocal() as s:
            admin = s.scalar(select(banco.Usuario).where(banco.Usuario.email == "admin@colmeiarpa.local"))
            admin.email_verificado_em = None
            s.commit()


def test_historico_do_robo_filtra_por_status_periodo_e_carrega_mais(ambiente):
    from datetime import datetime, timedelta, timezone

    from db import Cliente, Evento, Robo, SessionLocal
    from sqlalchemy import select

    _robo_extra("admin@alfa.com", "rpa_hist")
    _robo_extra("admin@beta.com", "rpa_hist")
    # recent days (older events are dropped by retention); Brasília is UTC-3,
    # so 02:00 UTC of the day after d10 is still d10 there
    hoje = datetime.now(timezone.utc).date()
    d10 = hoje - timedelta(days=5)

    def em(dias: int, hora: int) -> datetime:
        d = d10 + timedelta(days=dias)
        return datetime(d.year, d.month, d.day, hora, tzinfo=timezone.utc)

    marcos = [
        ("alfa", "error", em(0, 12), "falha antiga"),
        ("alfa", "success", em(0, 13), None),
        ("alfa", "working", em(1, 2), None),
        ("alfa", "abandoned", em(2, 12), None),
        ("alfa", "error", em(3, 12), "falha nova"),
        ("beta", "error", em(0, 12), "falha da beta"),
    ]
    ids = {}
    with SessionLocal() as db:
        for slug, status, quando, msg in marcos:
            cli = db.scalar(select(Cliente).where(Cliente.slug == slug))
            robo = db.scalar(select(Robo).where(Robo.cliente_id == cli.id, Robo.codigo == "rpa_hist"))
            ev = Evento(cliente_id=cli.id, robo_id=robo.id, status=status, mensagem=msg, timestamp=quando)
            db.add(ev)
            db.flush()
            ids[(slug, msg or status)] = ev.id
        db.commit()

    base = f"/api/eventos?robo_id=rpa_hist&desde={d10 - timedelta(days=1)}&ate={d10 + timedelta(days=3)}"
    with cliente_http() as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        todos = c.get(base).json()
        assert [e["status"] for e in todos] == ["error", "success", "working", "abandoned", "error"]
        assert all(e["robo_id"] == "rpa_hist" for e in todos) and "falha da beta" not in str(todos)
        assert all(isinstance(e["id"], int) for e in todos)

        erros = c.get(base + "&status=error").json()
        assert [e["mensagem"] for e in erros] == ["falha antiga", "falha nova"]
        fins = c.get(base + "&status=success,error,abandoned").json()
        assert [e["status"] for e in fins] == ["error", "success", "abandoned", "error"]

        # the day is Brasília's: the 02:00 UTC event of the next day belongs to d10
        dia10 = c.get(f"/api/eventos?robo_id=rpa_hist&desde={d10}&ate={d10}").json()
        assert [e["status"] for e in dia10] == ["error", "success", "working"]

        # load more: only events older than the given one
        pagina = c.get(base + "&limite=2").json()
        assert [e["status"] for e in pagina] == ["abandoned", "error"]
        mais = c.get(base + f"&limite=2&antes_de={pagina[0]['id']}").json()
        assert [e["status"] for e in mais] == ["success", "working"]

        assert c.get(base + "&status=nada").status_code == 400
        assert c.get(base + "&desde=ontem").status_code == 422

        # another client's event id as the cursor finds nothing (no leak of its time)
        assert c.get(base + f"&antes_de={ids[('beta', 'falha da beta')]}").json() == []

    with cliente_http() as c:
        entrar(c, "visualizador@beta.com", "abelha-zumbi-73")
        beta = c.get(base + "&status=error").json()
        assert [e["mensagem"] for e in beta] == ["falha da beta"]


# ---- weather on the dashboard's TV bar -------------------------------------------


def _lugar_cf(segredo: str = SEGREDO_CF, lat: str = "-23.5505", lon: str = "-46.6333") -> dict:
    return {
        "X-Colmeia-Origem": segredo,
        "CF-IPLatitude": lat,
        "CF-IPLongitude": lon,
        "CF-IPCity": "São Paulo".encode("utf-8"),
    }


@pytest.fixture
def previsao_falsa(monkeypatch):
    """The Cloudflare secret on, a clean cache and MET Norway replaced."""
    import clima

    monkeypatch.setattr(config, "CLOUDFLARE_SEGREDO", SEGREDO_CF)
    monkeypatch.setattr(clima, "_cache", {})
    pedidos = []

    def falsa(lat, lon):
        pedidos.append((lat, lon))
        return {"temperatura": 27, "condicao": "Céu limpo", "icone": "☀️"}

    monkeypatch.setattr(clima, "buscar_previsao", falsa)
    return pedidos


def test_clima_exige_login(previsao_falsa):
    with cliente_http("alfa") as c:
        assert c.get("/api/clima", headers=_lugar_cf()).status_code == 401
    assert previsao_falsa == []


def test_clima_vem_da_localizacao_da_cloudflare(ambiente, previsao_falsa):
    with cliente_http("alfa") as c:
        entrar(c, "visualizador@alfa.com", "abelha-zumbi-73")
        r = c.get("/api/clima", headers=_lugar_cf())
        assert r.status_code == 200, r.text
        assert r.json()["clima"] == {"temperatura": 27, "condicao": "Céu limpo", "icone": "☀️", "cidade": "São Paulo"}
        # a nearby screen (same ~11 km area) reuses the forecast
        assert c.get("/api/clima", headers=_lugar_cf(lat="-23.5612", lon="-46.6401")).json()["clima"]
    assert previsao_falsa == [(-23.6, -46.6)]


def test_clima_ignora_localizacao_sem_o_segredo(ambiente, previsao_falsa):
    with cliente_http("beta") as c:
        entrar(c, "admin@beta.com", "abelha-zumbi-73")
        assert c.get("/api/clima", headers=_lugar_cf(segredo="chute")).json() == {"clima": None}
        assert c.get("/api/clima").json() == {"clima": None}
        assert c.get("/api/clima", headers=_lugar_cf(lat="999")).json() == {"clima": None}
    assert previsao_falsa == []


def test_clima_sem_previsao_responde_vazio(ambiente, previsao_falsa, monkeypatch):
    import clima

    monkeypatch.setattr(clima, "buscar_previsao", lambda lat, lon: None)
    with cliente_http("alfa") as c:
        entrar(c, "admin@alfa.com", "abelha-zumbi-73")
        assert c.get("/api/clima", headers=_lugar_cf()).json() == {"clima": None}


def test_condicao_do_met_norway():
    import clima

    assert clima.condicao("clearsky_night") == ("Céu limpo", "🌙")
    assert clima.condicao("partlycloudy_day") == ("Parcialmente nublado", "⛅")
    assert clima.condicao("heavyrainshowersandthunder_day") == ("Trovoadas", "⛈️")
    assert clima.condicao("lightrain") == ("Chuva fraca", "🌦️")
    assert clima.condicao("desconhecido") == ("", "")


# ---- security review, round 1 (login and e-mails) ------------------------------------------


def test_link_do_email_nao_aceita_porta_falsa(monkeypatch):
    """The Host header comes from the visitor: only a real port is kept, so
    an e-mailed link can't be sent to another site."""
    from types import SimpleNamespace

    import recuperar_senha

    assert auth.endereco("https", "alfa.localhost:8000", "alfa") == "https://alfa.localhost:8000"
    for host in ("alfa.localhost:1@evil.example", "alfa.localhost:80/evil", "alfa.localhost:²", "x:123456"):
        assert auth.endereco("https", host, "alfa") == "https://alfa.localhost"
    # a single-client install uses BASE_DOMAIN, never the Host as is
    monkeypatch.setattr(config, "SINGLE_TENANT", "alfa")
    pedido = SimpleNamespace(headers={"host": "evil.example"}, url=SimpleNamespace(scheme="https"))
    pessoa = SimpleNamespace(perfil="admin", cliente=None)
    assert recuperar_senha.endereco_da_pessoa(pedido, pessoa) == "https://localhost"


def test_login_em_paralelo_respeita_o_limite():
    """Attempts sent at the same moment are counted before the slow password
    check, so they can't all slip past the limits."""
    from concurrent.futures import ThreadPoolExecutor

    auth._FALHAS.clear()
    email = "alvo-paralelo@exemplo.com"

    def tentar(_):
        # no "with": the app is already up, and 20 startups at once would race
        return cliente_http().post("/api/auth/login", json={"email": email, "senha": "errada"}).status_code

    with cliente_http(), ThreadPoolExecutor(max_workers=20) as grupo:
        codigos = list(grupo.map(tentar, range(30)))
    assert codigos.count(401) <= auth.ATRASO_A_PARTIR_DE + 2, codigos
    assert codigos.count(429) >= 20
    auth._FALHAS.clear()


def test_senha_certa_nao_conta_como_falha(ambiente):
    auth._FALHAS.clear()
    with cliente_http("alfa") as c:
        for _ in range(auth.ATRASO_A_PARTIR_DE + 2):
            assert c.post("/api/auth/login", json={"email": "admin@alfa.com", "senha": "abelha-zumbi-73"}).status_code == 200
    assert not auth._FALHAS


def _conexao_ia(usuario_id: int, cliente_id: int):
    from datetime import timedelta

    from db import ConexaoIA, SessionLocal, utcnow

    with SessionLocal() as db:
        agora = utcnow()
        c = ConexaoIA(
            cliente_id=cliente_id,
            usuario_id=usuario_id,
            client_id="teste",
            nome_app="Claude",
            access_hash=auth.sha256(os.urandom(16).hex()),
            access_expira_em=agora + timedelta(hours=1),
            refresh_hash=auth.sha256(os.urandom(16).hex()),
            refresh_expira_em=agora + timedelta(days=90),
        )
        db.add(c)
        db.commit()
        return c.id


def _revogada(conexao_id: int) -> bool:
    from db import ConexaoIA, SessionLocal

    with SessionLocal() as db:
        return db.get(ConexaoIA, conexao_id).revogada_em is not None


def test_trocar_senha_desconecta_as_ias(ambiente):
    """Whoever got in and connected an AI app loses it when the owner changes
    the password (Minha conta, or an admin setting a new one)."""
    dw, dados = ambiente
    auth._FALHAS.clear()
    dw.post("/api/auth/cliente-ativo", json={"cliente_id": dados["alfa"]["id"]})
    u = dw.post("/api/usuarios", json={"nome": "Dona da IA", "email": "ia-senha@alfa.com", "perfil": "admin", "senha": "abelha-zumbi-73"})
    assert u.status_code == 201, u.text
    uid = u.json()["id"]
    primeira = _conexao_ia(uid, dados["alfa"]["id"])
    outra_app = _conexao_ia(uid, dados["alfa"]["id"])
    with cliente_http("alfa") as c:
        entrar(c, "ia-senha@alfa.com", "abelha-zumbi-73")
        r = c.post("/api/auth/senha", json={"senha_atual": "abelha-zumbi-73", "senha_nova": "colmeia-mel-dourado-91"})
        assert r.status_code == 200, r.text
        assert c.get("/api/auth/me").status_code == 200  # this session stays
    assert _revogada(primeira) and _revogada(outra_app)

    segunda = _conexao_ia(uid, dados["alfa"]["id"])
    r = dw.put(f"/api/usuarios/{uid}", json={"senha": "abelha-zumbi-73"})
    assert r.status_code == 200, r.text
    assert _revogada(segunda)


def test_senha_atual_tem_o_limite_do_login(ambiente):
    """Minha conta's current password can't be guessed without limit."""
    dw, dados = ambiente
    auth._FALHAS.clear()
    dw.post("/api/auth/cliente-ativo", json={"cliente_id": dados["beta"]["id"]})
    u = dw.post("/api/usuarios", json={"nome": "Alvo", "email": "senha-atual@beta.com", "perfil": "admin", "senha": "abelha-zumbi-73"})
    assert u.status_code == 201, u.text
    with cliente_http("beta") as c:
        entrar(c, "senha-atual@beta.com", "abelha-zumbi-73")
        codigos = [
            c.post("/api/auth/senha", json={"senha_atual": f"chute-{i}", "senha_nova": "colmeia-mel-dourado-91"}).status_code
            for i in range(auth.ATRASO_A_PARTIR_DE + 1)
        ]
    assert codigos[: auth.ATRASO_A_PARTIR_DE] == [400] * auth.ATRASO_A_PARTIR_DE
    assert codigos[-1] == 429
    auth._FALHAS.clear()


def test_confirmacao_de_email_limitada_por_empresa(ambiente, caixa_de_email, monkeypatch):
    """Creating and deleting people in a loop can't e-mail any address."""
    dw, dados = ambiente
    monkeypatch.setattr(verificar_email, "MAX_ENVIOS_CLIENTE_DIA", 3)
    # SQLite reuses a deleted person's id: keep the per-person limit out of the way
    monkeypatch.setattr(verificar_email, "INTERVALO_REENVIO", 0)
    monkeypatch.setattr(verificar_email, "MAX_ENVIOS_DIA", 100)
    dw.post("/api/auth/cliente-ativo", json={"cliente_id": dados["beta"]["id"]})
    for i in range(5):
        u = dw.post("/api/usuarios", json={"nome": "Spam", "email": f"spam{i}@exemplo.com", "perfil": "visualizador", "senha": "abelha-zumbi-73"})
        assert u.status_code == 201, u.text
        assert dw.delete(f"/api/usuarios/{u.json()['id']}").status_code in (200, 204)
    assert len(caixa_de_email) == 3


def test_imagem_nao_confia_em_qualquer_proxy():
    """X-Forwarded-For from anyone would fake the IP past the login limits:
    the image leaves the trusted proxies to FORWARDED_ALLOW_IPS."""
    dockerfile = config.BACKEND_DIR.parent / "Dockerfile"
    if not dockerfile.is_file():
        pytest.skip("sem Dockerfile")
    cmd = [linha for linha in dockerfile.read_text().splitlines() if linha.startswith("CMD")]
    assert cmd and "forwarded-allow-ips" not in cmd[0]


# ---- security review, round 3: limits and WebSocket ---------------------------------


def test_websocket_fecha_quando_o_acesso_acaba(ambiente, monkeypatch):
    import api_escritorio
    from starlette.websockets import WebSocketDisconnect

    monkeypatch.setattr(api_escritorio, "WS_CONFERIR_S", 0.2)
    with cliente_http() as c:
        entrar(c, "visualizador@beta.com", "abelha-zumbi-73")
        with c.websocket_connect("/api/ws", headers={"cookie": f"sessao={c.cookies.get('sessao')}"}) as ws:
            # the person logs out (or changes the password, or is removed): the open office closes
            assert c.post("/api/auth/logout").status_code in (200, 204)
            with pytest.raises(WebSocketDisconnect) as fim:
                ws.receive_json()
            assert fim.value.code == 4401


def test_websocket_segue_aberto_com_acesso_valido(ambiente, monkeypatch):
    import time as _time

    import api_escritorio

    _, dados = ambiente
    monkeypatch.setattr(api_escritorio, "WS_CONFERIR_S", 0.1)
    with cliente_http() as c:
        entrar(c, "visualizador@beta.com", "abelha-zumbi-73")
        with c.websocket_connect("/api/ws", headers={"cookie": f"sessao={c.cookies.get('sessao')}"}) as ws:
            _time.sleep(0.5)  # a few re-checks go by
            with cliente_http() as robo:
                robo.post("/api/eventos", json={"robo_id": "rpa_conc", "status": "success", "mensagem": "ainda aqui"},
                          headers={"X-Token": dados["beta"]["token"]})
            assert ws.receive_json()["mensagem"] == "ainda aqui"


def test_barrados_com_ids_inventados_nao_vao_ao_banco_nem_crescem_sem_fim(monkeypatch):
    import limites

    lim = limites.Limitador()
    monkeypatch.setattr(limites, "MAX_BARRADOS", 50)
    # a robot with accepted events gets its first refusal written right away (the admin's warning)
    lim.registrar_aceito(2, "rpa_real", "working", None)
    assert lim.contar_barrado(2, "rpa_real") == 1
    # an id never accepted is only counted: no database write, and the memory is capped
    assert all(lim.contar_barrado(1, f"inventado_{i}") == 0 for i in range(200))
    assert len(lim._barrados) == 50
    # the periodic write takes the counts
    pend = {(c, r): n for c, r, n in lim.pendentes()}
    assert (2, "rpa_real") not in pend and len(pend) == 49


def test_barrados_pendentes_uma_consulta_por_cliente(ambiente):
    from db import Robo, SessionLocal
    from limites import limitador
    from servicos import gravar_barrados_pendentes

    _, dados = ambiente
    cid = dados["alfa"]["id"]
    limitador.limpar()
    limitador.contar_barrado(cid, "rpa_conc")
    for i in range(30):
        limitador.contar_barrado(cid, f"inventado_{i}")
    with SessionLocal() as db:
        assert gravar_barrados_pendentes(db) == 31
        robo = db.query(Robo).filter(Robo.cliente_id == cid, Robo.codigo == "rpa_conc").one()
        assert robo.limite_barrados >= 1
    limitador.limpar()


def test_rascunhos_da_ia_tem_teto(monkeypatch):
    from types import SimpleNamespace

    import conector_mcp

    monkeypatch.setattr(conector_mcp, "_rascunhos", {})
    monkeypatch.setattr(conector_mcp, "MAX_RASCUNHOS", 30)
    a, b = SimpleNamespace(id=1), SimpleNamespace(id=2)
    codigos_a = [conector_mcp._novo_rascunho(a, f"a{i}") for i in range(100)]
    # one connection keeps only its latest summaries
    dela = [c for c, (dono, _s, _t) in conector_mcp._rascunhos.items() if dono == 1]
    assert len(dela) == conector_mcp.MAX_RASCUNHOS_CONEXAO
    assert codigos_a[-1] in conector_mcp._rascunhos and codigos_a[0] not in conector_mcp._rascunhos
    for i in range(40):
        conector_mcp._novo_rascunho(SimpleNamespace(id=100 + i), "x")
    conector_mcp._novo_rascunho(b, "b")
    assert len(conector_mcp._rascunhos) <= 30


def test_corpo_grande_demais_e_recusado(ambiente):
    with cliente_http() as c:
        grande = b"{" + b" " * (main.MAX_CORPO_BYTES + 10) + b"}"
        r = c.post("/api/auth/login", content=grande, headers={"Content-Type": "application/json"})
        assert r.status_code == 413
        # without a declared size (chunked) it is refused too
        def pedacos():
            for _ in range(main.MAX_CORPO_BYTES // 65536 + 2):
                yield b" " * 65536

        r = c.post("/api/auth/login", content=pedacos(), headers={"Content-Type": "application/json"})
        assert r.status_code in (400, 413)
        # a normal body still works
        assert c.post("/api/auth/login", json={"email": "x@y.com", "senha": "errada-123"}).status_code == 401


def test_poda_das_falhas_de_login_nao_roda_a_cada_falha(monkeypatch):
    monkeypatch.setattr(auth, "_PODAR_ACIMA_DE", 100)
    monkeypatch.setattr(auth, "_podado_em", 0.0)
    for i in range(150):
        auth._FALHAS[f"teste-poda|{i}"].append(__import__("time").monotonic())
    chamadas = []
    original = auth._recentes
    monkeypatch.setattr(auth, "_recentes", lambda chave: chamadas.append(chave) or original(chave))
    for i in range(20):
        auth.registrar_falha(f"teste-poda|extra{i}")
    # one walk over the keys, not one per failure
    assert len(chamadas) <= 200
    for chave in [k for k in auth._FALHAS if k.startswith("teste-poda|")]:
        del auth._FALHAS[chave]


def test_instalacao_propria_cria_a_empresa_do_single_tenant(ambiente, monkeypatch):
    from db import Cliente, SessionLocal
    from servicos import preparar_banco

    monkeypatch.setattr(config, "SINGLE_TENANT", "minha-empresa")
    monkeypatch.setattr(config, "NOME_EMPRESA", "Minha Empresa Ltda")
    with SessionLocal() as db:
        preparar_banco(db)
        preparar_banco(db)  # a restart doesn't create it twice
        clientes = db.query(Cliente).filter(Cliente.slug == "minha-empresa").all()
        assert [c.nome for c in clientes] == ["Minha Empresa Ltda"]
        db.delete(clientes[0])
        db.commit()
