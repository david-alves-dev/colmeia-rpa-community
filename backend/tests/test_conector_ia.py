"""The AI connector (conector_oauth + conector_mcp): OAuth with PKCE, the MCP
endpoint and its tools, focused on isolation between clients.

Run from the backend folder:  python -m pytest -q
"""

import base64
import hashlib
import secrets
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.test_api import ADMIN, cliente_http, entrar  # noqa: F401 (sets up the test database)

import config  # noqa: E402
import conector_oauth  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402

RETORNO = "https://claude.ai/api/mcp/auth_callback"
SENHA = "abelha-zumbi-73"


def app_http() -> TestClient:
    return TestClient(main.app, base_url="http://app.localhost")


@pytest.fixture(autouse=True)
def conector_ligado():
    antes = config.CONECTOR_IA
    config.CONECTOR_IA = True
    # the tests register many apps from one address
    conector_oauth._registros_por_ip.clear()
    import conector_mcp

    espera = conector_mcp.RASCUNHO_ESPERA_S
    conector_mcp.RASCUNHO_ESPERA_S = 0  # the tests confirm right away; test_cadastro_em_duas_etapas checks the wait
    yield
    conector_mcp.RASCUNHO_ESPERA_S = espera
    config.CONECTOR_IA = antes


@pytest.fixture(scope="module")
def mundo():
    """Two clients (gama, delta), each with an admin, a viewer, a sector and a
    robot rpa_conc; gama's counts savings per item (3 min)."""
    config.CONECTOR_IA = True
    with TestClient(main.app) as dw:
        entrar(dw, **ADMIN)
        dados = {}
        for slug in ("gama", "delta"):
            c = dw.post("/api/admin/clientes", json={"slug": slug, "nome": slug.title(), "cor": "#123456"})
            assert c.status_code == 201, c.text
            dw.post("/api/auth/cliente-ativo", json={"cliente_id": c.json()["id"]})
            assert dw.post("/api/setores", json={"nome": "Fiscal"}).status_code == 201
            nome = "Robô Notas Gama" if slug == "gama" else "Robô Notas Delta"
            r = dw.post("/api/robos", json={"nome": nome, "setor": "Fiscal", "id": "rpa_conc"})
            assert r.status_code == 201, r.text
            ids = {}
            for perfil in ("admin", "visualizador"):
                u = dw.post(
                    "/api/usuarios",
                    json={"nome": f"{perfil} {slug}", "email": f"{perfil}@{slug}.com", "perfil": perfil, "senha": SENHA},
                )
                assert u.status_code == 201, u.text
                ids[perfil] = u.json()["id"]
            if slug == "gama":
                e = dw.put("/api/metricas/robos/rpa_conc", json={"modo": "item", "minutos": 3})
                assert e.status_code == 200, e.text
            dados[slug] = {"id": c.json()["id"], "usuarios": ids}
        yield dw, dados


def _desafio(verificador: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verificador.encode()).digest()).rstrip(b"=").decode()


def registrar(app: TestClient, **extra) -> str:
    corpo = {"client_name": "Claude", "redirect_uris": [RETORNO], "token_endpoint_auth_method": "none", **extra}
    r = app.post("/oauth/registrar", json=corpo)
    assert r.status_code == 201, r.text
    return r.json()["client_id"]


def pedir_codigo(slug: str, email: str, client_id: str, verificador: str) -> str:
    """The browser part: /oauth/autorizar, login at the client's address,
    "Permitir". Returns the code sent back to the app's callback."""
    with app_http() as app:
        r = app.get(
            "/oauth/autorizar",
            params={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": RETORNO,
                "code_challenge": _desafio(verificador),
                "code_challenge_method": "S256",
                "state": "xyz",
                "scope": "colmeia",
            },
            follow_redirects=False,
        )
        assert r.status_code == 302, r.text
        pedido = parse_qs(urlsplit(r.headers["location"]).query)["pedido"][0]
    with cliente_http(slug) as pessoa:
        entrar(pessoa, email, SENHA)
        info = pessoa.get(f"/api/conector/pedidos/{pedido}")
        assert info.status_code == 200, info.text
        assert info.json()["cliente"]["slug"] == slug
        assert info.json()["destino"] == "claude.ai"
        r = pessoa.post(f"/api/conector/pedidos/{pedido}", json={"permitir": True})
        assert r.status_code == 200, r.text
    url = urlsplit(r.json()["url"])
    assert f"{url.scheme}://{url.netloc}{url.path}" == RETORNO
    q = parse_qs(url.query)
    assert q["state"] == ["xyz"]
    return q["code"][0]


def conectar(slug: str, email: str) -> dict:
    """The whole flow; returns the token response plus the client_id."""
    with app_http() as app:
        client_id = registrar(app)
        verificador = secrets.token_urlsafe(48)
        codigo = pedir_codigo(slug, email, client_id, verificador)
        r = app.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": codigo,
                "redirect_uri": RETORNO,
                "client_id": client_id,
                "code_verifier": verificador,
            },
        )
        assert r.status_code == 200, r.text
        return {**r.json(), "client_id": client_id}


def mcp(token: str, metodo: str, params: dict | None = None, id_msg=1):
    with app_http() as app:
        corpo = {"jsonrpc": "2.0", "id": id_msg, "method": metodo}
        if params is not None:
            corpo["params"] = params
        return app.post("/mcp", json=corpo, headers={"Authorization": f"Bearer {token}"})


def ferramenta(token: str, ferramenta_: str, **args) -> dict:
    r = mcp(token, "tools/call", {"name": ferramenta_, "arguments": args})
    assert r.status_code == 200, r.text
    return r.json()["result"]


def cadastrar(token: str, **args) -> dict:
    """cadastrar_robo in its two steps: the summary, then the confirmation (when a summary came back)."""
    res = ferramenta(token, "cadastrar_robo", **args)
    codigo = (res.get("structuredContent") or {}).get("confirmacao")
    return ferramenta(token, "cadastrar_robo", **args, confirmacao=codigo) if codigo else res


# ---- switched off -------------------------------------------------------------


def test_cors_para_a_pagina_da_ia(mundo):
    # claude.ai checks the login setup from the browser: preflight, then reading WWW-Authenticate
    origem = {"Origin": "https://claude.ai"}
    with app_http() as app:
        r = app.options("/mcp", headers={**origem, "Access-Control-Request-Method": "POST",
                                         "Access-Control-Request-Headers": "authorization, content-type, mcp-protocol-version"})
        assert r.status_code == 204
        assert r.headers["access-control-allow-origin"] == "*"
        assert "mcp-protocol-version" in r.headers["access-control-allow-headers"].lower()
        assert "access-control-allow-credentials" not in r.headers  # bearer tokens only, never cookies
        r = app.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"}, headers=origem)
        assert r.status_code == 401 and r.headers["access-control-allow-origin"] == "*"
        assert "WWW-Authenticate" in r.headers["access-control-expose-headers"]
        for caminho in ("/.well-known/oauth-protected-resource/mcp", "/.well-known/oauth-authorization-server"):
            r = app.get(caminho, headers=origem)
            assert r.status_code == 200 and r.headers["access-control-allow-origin"] == "*"
        assert app.options("/oauth/token", headers=origem).status_code == 204
        # the rest of the system stays same-origin
        assert "access-control-allow-origin" not in app.get("/api/auth/me", headers=origem).headers
        assert "access-control-allow-origin" not in app.get("/oauth/autorizar", headers=origem).headers


def test_desligado_responde_404(mundo):
    config.CONECTOR_IA = False
    with app_http() as app:
        assert app.post("/mcp", json={}).status_code == 404
        assert app.get("/.well-known/oauth-authorization-server").status_code == 404
        assert app.post("/oauth/registrar", json={}).status_code == 404
        assert app.get("/oauth/autorizar").status_code == 404


# ---- discovery and registration ----------------------------------------------------


def test_descoberta(mundo):
    with app_http() as app:
        sem_token = app.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        assert sem_token.status_code == 401
        assert 'resource_metadata="http://app.localhost/.well-known/oauth-protected-resource"' in sem_token.headers[
            "www-authenticate"
        ]
        recurso = app.get("/.well-known/oauth-protected-resource").json()
        assert recurso["resource"] == "http://app.localhost/mcp"
        assert recurso["authorization_servers"] == ["http://app.localhost"]
        assert app.get("/.well-known/oauth-protected-resource/mcp").json() == recurso
        servidor = app.get("/.well-known/oauth-authorization-server").json()
        assert servidor["issuer"] == "http://app.localhost"
        assert servidor["code_challenge_methods_supported"] == ["S256"]
        assert servidor["token_endpoint"] == "http://app.localhost/oauth/token"
        assert servidor["authorization_response_iss_parameter_supported"] is True
        assert servidor["client_id_metadata_document_supported"] is True
        assert "none" in servidor["token_endpoint_auth_methods_supported"]


def test_registro_limitado_por_ip(mundo):
    with app_http() as app:
        for _ in range(conector_oauth.REGISTROS_POR_IP_HORA):
            registrar(app)
        r = app.post("/oauth/registrar", json={"redirect_uris": [RETORNO]})
        assert r.status_code == 429


def test_registro_so_aceita_retornos_permitidos(mundo):
    with app_http() as app:
        for ruim in ("https://evil.example/callback", "https://claude.ai/outro", "http://claude.ai/api/mcp/auth_callback"):
            r = app.post("/oauth/registrar", json={"redirect_uris": [ruim]})
            assert r.status_code == 400, ruim
        # loopback (Claude Code, local clients) and claude.com are fine
        assert app.post("/oauth/registrar", json={"redirect_uris": ["http://localhost:33418/callback"]}).status_code == 201
        assert app.post(
            "/oauth/registrar", json={"redirect_uris": ["https://claude.com/api/mcp/auth_callback"]}
        ).status_code == 201
        # ChatGPT: the stable callback and the per-connection one, nothing else on chatgpt.com
        for bom in ("https://chatgpt.com/connector_platform_oauth_redirect", "https://chatgpt.com/connector/oauth/abc_123-X"):
            assert app.post("/oauth/registrar", json={"redirect_uris": [bom]}).status_code == 201, bom
        for ruim in ("https://chatgpt.com/outro", "https://chatgpt.com/connector/oauth/a/b", "https://evil.com/connector_platform_oauth_redirect"):
            assert app.post("/oauth/registrar", json={"redirect_uris": [ruim]}).status_code == 400, ruim


def test_autorizar_recusa_retorno_diferente_do_registrado(mundo):
    with app_http() as app:
        client_id = registrar(app)
        r = app.get(
            "/oauth/autorizar",
            params={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": "https://claude.com/api/mcp/auth_callback",
                "code_challenge": _desafio(secrets.token_urlsafe(48)),
                "code_challenge_method": "S256",
            },
            follow_redirects=False,
        )
        assert r.status_code == 400
        # without PKCE the error goes back to the app, never a code
        r = app.get(
            "/oauth/autorizar",
            params={"response_type": "code", "client_id": client_id, "redirect_uri": RETORNO, "state": "s"},
            follow_redirects=False,
        )
        assert r.status_code == 302
        assert "error=invalid_request" in r.headers["location"] and "code=" not in r.headers["location"]
        # RFC 9207: errors carry the issuer too (ChatGPT checks it)
        assert parse_qs(urlsplit(r.headers["location"]).query)["iss"] == ["http://app.localhost"]


def test_pagina_permitir_exige_login(mundo):
    with app_http() as app:
        client_id = registrar(app)
        r = app.get(
            "/oauth/autorizar",
            params={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": RETORNO,
                "code_challenge": _desafio(secrets.token_urlsafe(48)),
                "code_challenge_method": "S256",
            },
            follow_redirects=False,
        )
        pedido = parse_qs(urlsplit(r.headers["location"]).query)["pedido"][0]
        assert app.get(f"/api/conector/pedidos/{pedido}").status_code == 401
        assert app.post(f"/api/conector/pedidos/{pedido}", json={"permitir": True}).status_code == 401


# ---- CIMD (Client ID Metadata Documents) -------------------------------------------

CIMD_CLAUDE = "https://claude.ai/oauth/mcp-oauth-client-metadata"


def documento_claude(**mudar) -> dict:
    """Claude's real document (fetched 2026-11-13), with changes."""
    doc = {
        "client_id": CIMD_CLAUDE,
        "client_name": "Claude",
        "client_uri": "https://claude.ai",
        "redirect_uris": [RETORNO],
        "grant_types": ["authorization_code", "refresh_token", "urn:ietf:params:oauth:grant-type:jwt-bearer"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
    }
    doc.update(mudar)
    return {k: v for k, v in doc.items() if v is not None}


@pytest.fixture
def documentos(monkeypatch):
    """Fake app sites: address -> document (or an exception to raise). Counts the fetches."""
    sites, baixados = {}, []

    def baixar(url):
        baixados.append(url)
        resposta = sites.get(url, conector_oauth.DocumentoInvalido("HTTP 404"))
        if isinstance(resposta, Exception):
            raise resposta
        return resposta, 300

    monkeypatch.setattr(conector_oauth, "_baixar_documento", baixar)
    conector_oauth.esquecer_copias_cimd()
    yield sites, baixados
    conector_oauth.esquecer_copias_cimd()


def _autorizar(app: TestClient, client_id: str, retorno: str = RETORNO):
    return app.get(
        "/oauth/autorizar",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": retorno,
            "code_challenge": _desafio(secrets.token_urlsafe(48)),
            "code_challenge_method": "S256",
        },
        follow_redirects=False,
    )


def test_cimd_conexao_completa_sem_registro(mundo, documentos):
    sites, baixados = documentos
    sites[CIMD_CLAUDE] = documento_claude()
    with app_http() as app:
        verificador = secrets.token_urlsafe(48)
        codigo = pedir_codigo("gama", "admin@gama.com", CIMD_CLAUDE, verificador)
        base = {"grant_type": "authorization_code", "code": codigo, "redirect_uri": RETORNO, "client_id": CIMD_CLAUDE}
        r = app.post("/oauth/token", data={**base, "code_verifier": verificador})
        assert r.status_code == 200, r.text
        t = r.json()
        assert mcp(t["access_token"], "ping").status_code == 200
        # the saved copy is used while fresh (Cache-Control max-age): one fetch for the whole flow
        assert baixados == [CIMD_CLAUDE]
        # the connection shows the app's own name
        with cliente_http("gama") as pessoa:
            entrar(pessoa, "admin@gama.com", SENHA)
            nomes = [c["app"] for c in pessoa.get("/api/conector/conexoes").json()["conexoes"]]
            assert "Claude" in nomes
        # refresh works by the same address; a stale copy is fetched again
        conector_oauth.esquecer_copias_cimd()
        novo = app.post(
            "/oauth/token", data={"grant_type": "refresh_token", "refresh_token": t["refresh_token"], "client_id": CIMD_CLAUDE}
        )
        assert novo.status_code == 200, novo.text
        assert baixados == [CIMD_CLAUDE, CIMD_CLAUDE]
        # a public app that sends a secret is refused
        r = app.post(
            "/oauth/token",
            data={"grant_type": "refresh_token", "refresh_token": novo.json()["refresh_token"], "client_id": CIMD_CLAUDE, "client_secret": "x"},
        )
        assert r.status_code == 401 and r.json()["error"] == "invalid_client"


def test_cimd_so_enderecos_conhecidos(mundo, documentos):
    sites, baixados = documentos
    with app_http() as app:
        for estranho in (
            "https://evil.example/client.json",
            "https://claude.ai/oauth/outro",
            "https://127.0.0.1/oauth/mcp-oauth-client-metadata",
            "https://chatgpt.com/oauth/a/b/client.json",
        ):
            sites[estranho] = {"client_id": estranho, "redirect_uris": [RETORNO]}
            assert _autorizar(app, estranho).status_code == 400, estranho
        # never fetched: the server doesn't go where a stranger points it
        assert baixados == []
        # the internal id of a CIMD app can't be used in place of its address
        assert _autorizar(app, "cimd_" + "0" * 40).status_code == 400


def test_cimd_documento_errado_e_recusado(mundo, documentos):
    sites, _ = documentos
    with app_http() as app:
        casos = [
            documento_claude(client_id="https://claude.ai/outra-coisa"),
            documento_claude(redirect_uris=["https://evil.example/callback"]),
            documento_claude(token_endpoint_auth_method="client_secret_basic"),
            documento_claude(client_secret="segredo"),
            documento_claude(grant_types=["refresh_token"]),
            conector_oauth.DocumentoInvalido("HTTP 404"),
            ["não", "é", "objeto"],
        ]
        for caso in casos:
            sites[CIMD_CLAUDE] = caso
            conector_oauth.esquecer_copias_cimd()
            assert _autorizar(app, CIMD_CLAUDE).status_code == 400, caso
        # a redirect address not in the document
        sites[CIMD_CLAUDE] = documento_claude()
        conector_oauth.esquecer_copias_cimd()
        assert _autorizar(app, CIMD_CLAUDE, "https://claude.com/api/mcp/auth_callback").status_code == 400
        assert _autorizar(app, CIMD_CLAUDE).status_code == 302


def test_cimd_chatgpt_e_claude_code(mundo, documentos):
    sites, _ = documentos
    chatgpt = "https://chatgpt.com/oauth/client.json"
    retorno_chatgpt = "https://chatgpt.com/connector_platform_oauth_redirect"
    # ChatGPT's real document prefers private_key_jwt but also lists none, which is what we use
    sites[chatgpt] = {
        "client_id": chatgpt,
        "client_name": "ChatGPT",
        "redirect_uris": [retorno_chatgpt],
        "token_endpoint_auth_method": "private_key_jwt",
        "token_endpoint_auth_methods_supported": ["none", "private_key_jwt"],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "jwks_uri": "https://chatgpt.com/oauth/jwks.json",
    }
    codigo_claude = "https://claude.ai/oauth/claude-code-client-metadata"
    sites[codigo_claude] = {
        "client_id": codigo_claude,
        "client_name": "Claude Code",
        "redirect_uris": ["http://localhost/callback", "http://127.0.0.1/callback"],
        "token_endpoint_auth_method": "none",
    }
    with app_http() as app:
        assert _autorizar(app, chatgpt, retorno_chatgpt).status_code == 302
        # Claude Code listens on a random port: loopback matches on any port, never another path
        assert _autorizar(app, codigo_claude, "http://localhost:51234/callback").status_code == 302
        assert _autorizar(app, codigo_claude, "http://127.0.0.1:8080/callback").status_code == 302
        assert _autorizar(app, codigo_claude, "http://localhost:51234/outro").status_code == 400


def test_cimd_site_fora_do_ar_usa_a_ultima_copia(mundo, documentos):
    sites, _ = documentos
    sites[CIMD_CLAUDE] = documento_claude()
    with app_http() as app:
        verificador = secrets.token_urlsafe(48)
        codigo = pedir_codigo("delta", "admin@delta.com", CIMD_CLAUDE, verificador)
        r = app.post(
            "/oauth/token",
            data={"grant_type": "authorization_code", "code": codigo, "redirect_uri": RETORNO, "client_id": CIMD_CLAUDE, "code_verifier": verificador},
        )
        assert r.status_code == 200, r.text
        t = r.json()
        # the app's site doesn't answer: the connection keeps working on the saved copy
        sites[CIMD_CLAUDE] = conector_oauth.FalhaTemporaria("timeout")
        conector_oauth.esquecer_copias_cimd()
        r = app.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": t["refresh_token"], "client_id": CIMD_CLAUDE})
        assert r.status_code == 200, r.text
        t = r.json()
        # the document now says something else: the app is refused and its connections end
        sites[CIMD_CLAUDE] = documento_claude(client_id="https://claude.ai/outra-coisa")
        conector_oauth.esquecer_copias_cimd()
        r = app.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": t["refresh_token"], "client_id": CIMD_CLAUDE})
        assert r.status_code == 401
        assert mcp(t["access_token"], "ping").status_code == 401


def test_cimd_bloqueio_do_site_nao_derruba_e_espera_para_buscar_de_novo(mundo, documentos, monkeypatch):
    sites, baixados = documentos
    sites[CIMD_CLAUDE] = documento_claude()
    with app_http() as app:
        verificador = secrets.token_urlsafe(48)
        codigo = pedir_codigo("delta", "admin@delta.com", CIMD_CLAUDE, verificador)
        r = app.post(
            "/oauth/token",
            data={"grant_type": "authorization_code", "code": codigo, "redirect_uri": RETORNO, "client_id": CIMD_CLAUDE, "code_verifier": verificador},
        )
        t = r.json()
        # the app's site blocks or rate-limits us: the saved copy goes on, nothing ends
        sites[CIMD_CLAUDE] = conector_oauth.FalhaTemporaria("HTTP 429")
        conector_oauth.esquecer_copias_cimd()
        antes = len(baixados)
        for _ in range(5):
            r = app.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": t["refresh_token"], "client_id": CIMD_CLAUDE})
            assert r.status_code == 200, r.text
            t = r.json()
        assert mcp(t["access_token"], "ping").status_code == 200
        # after a failure the site isn't asked again for a while, however many requests come
        assert len(baixados) == antes + 1


def test_cimd_so_404_recusa_o_app(monkeypatch):
    import io
    import urllib.error

    def resposta(codigo):
        def abrir(*_a, **_k):
            raise urllib.error.HTTPError(CIMD_CLAUDE, codigo, "x", {}, io.BytesIO(b""))
        return abrir

    for codigo in (301, 302, 401, 403, 429, 500, 503):
        monkeypatch.setattr(conector_oauth._abridor, "open", resposta(codigo))
        with pytest.raises(conector_oauth.FalhaTemporaria):
            conector_oauth._baixar_documento(CIMD_CLAUDE)
    for codigo in (404, 410):
        monkeypatch.setattr(conector_oauth._abridor, "open", resposta(codigo))
        with pytest.raises(conector_oauth.DocumentoInvalido):
            conector_oauth._baixar_documento(CIMD_CLAUDE)


# ---- tokens -----------------------------------------------------------------------


def test_pkce_errado_e_codigo_reusado(mundo):
    with app_http() as app:
        client_id = registrar(app)
        verificador = secrets.token_urlsafe(48)
        codigo = pedir_codigo("gama", "admin@gama.com", client_id, verificador)
        base = {"grant_type": "authorization_code", "code": codigo, "redirect_uri": RETORNO, "client_id": client_id}
        errado = app.post("/oauth/token", data={**base, "code_verifier": secrets.token_urlsafe(48)})
        assert errado.status_code == 400 and errado.json()["error"] == "invalid_grant"
        certo = app.post("/oauth/token", data={**base, "code_verifier": verificador})
        assert certo.status_code == 200, certo.text
        token = certo.json()["access_token"]
        assert mcp(token, "ping").status_code == 200
        # the same code again: refused, and the connection it gave is cut
        de_novo = app.post("/oauth/token", data={**base, "code_verifier": verificador})
        assert de_novo.status_code == 400
        assert mcp(token, "ping").status_code == 401


def _voltar_relogio_da_rotacao(minutos: int) -> None:
    """Pretend the last rotation happened some minutes ago (past the grace)."""
    from datetime import timedelta

    from db import ConexaoIA, SessionLocal

    with SessionLocal() as db:
        for c in db.query(ConexaoIA):
            if c.rotacionada_em is not None:
                c.rotacionada_em -= timedelta(minutes=minutos)
            if c.access_anterior_expira_em is not None:
                c.access_anterior_expira_em -= timedelta(minutes=minutos)
        db.commit()


def renovar(app, t: dict, refresh: str):
    return app.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": refresh, "client_id": t["client_id"]})


def test_refresh_rotaciona_e_reuso_derruba(mundo):
    t = conectar("gama", "admin@gama.com")
    with app_http() as app:
        r = renovar(app, t, t["refresh_token"])
        assert r.status_code == 200, r.text
        novo = r.json()
        assert novo["refresh_token"] != t["refresh_token"]
        assert mcp(novo["access_token"], "ping").status_code == 200
        # calls already on their way with the old access token still work for a moment
        assert mcp(t["access_token"], "ping").status_code == 200
        _voltar_relogio_da_rotacao(5)
        assert mcp(t["access_token"], "ping").status_code == 401  # replaced, past the grace
        # the old refresh token presented again past the grace: leaked, the connection ends
        assert renovar(app, t, t["refresh_token"]).status_code == 400
        assert mcp(novo["access_token"], "ping").status_code == 401


def test_refresh_repetido_logo_depois_nao_derruba(mundo):
    # the app renewed, the answer got lost, it retried with the same refresh token
    t = conectar("gama", "admin@gama.com")
    with app_http() as app:
        primeira = renovar(app, t, t["refresh_token"])
        assert primeira.status_code == 200
        segunda = renovar(app, t, t["refresh_token"])
        assert segunda.status_code == 200, segunda.text
        nova = segunda.json()
        assert mcp(nova["access_token"], "ping").status_code == 200
        # the connection goes on renewing normally
        terceira = renovar(app, t, nova["refresh_token"])
        assert terceira.status_code == 200
        assert mcp(terceira.json()["access_token"], "ping").status_code == 200
        # an unknown refresh token is refused without ending anything
        assert renovar(app, t, "cir_inventado").status_code == 400
        assert mcp(terceira.json()["access_token"], "ping").status_code == 200


def test_refresh_antigo_depois_do_access_novo_derruba(mundo):
    # within the 2 minutes, but the app already used the new access token: the old refresh leaked
    t = conectar("gama", "admin@gama.com")
    with app_http() as app:
        novo = renovar(app, t, t["refresh_token"]).json()
        assert mcp(novo["access_token"], "ping").status_code == 200
        assert renovar(app, t, t["refresh_token"]).status_code == 400
        assert mcp(novo["access_token"], "ping").status_code == 401


def test_refresh_repetido_so_uma_vez_e_o_dono_derruba_o_ladrao(mundo):
    # a thief replays the old refresh right after the app renewed, before the app used its tokens
    t = conectar("gama", "admin@gama.com")
    with app_http() as app:
        do_dono = renovar(app, t, t["refresh_token"]).json()
        do_ladrao = renovar(app, t, t["refresh_token"])
        assert do_ladrao.status_code == 200
        do_ladrao = do_ladrao.json()
        # a second retry is never accepted
        assert renovar(app, t, t["refresh_token"]).status_code == 400
        # the real app renews with the refresh it got: the connection ends, the thief's tokens too
        assert renovar(app, t, do_dono["refresh_token"]).status_code == 400
        assert mcp(do_ladrao["access_token"], "ping").status_code == 401
        assert renovar(app, t, do_ladrao["refresh_token"]).status_code == 400


def test_codigo_reusado_sem_o_verificador_nao_derruba(mundo):
    with app_http() as app:
        client_id = registrar(app)
        verificador = secrets.token_urlsafe(48)
        codigo = pedir_codigo("gama", "admin@gama.com", client_id, verificador)
        base = {"grant_type": "authorization_code", "code": codigo, "redirect_uri": RETORNO, "client_id": client_id}
        token = app.post("/oauth/token", data={**base, "code_verifier": verificador}).json()["access_token"]
        # someone who only saw the code replays it: refused, and the connection stays
        r = app.post("/oauth/token", data={**base, "code_verifier": secrets.token_urlsafe(48)})
        assert r.status_code == 400 and r.json()["error"] == "invalid_grant"
        assert mcp(token, "ping").status_code == 200


def test_revogar(mundo):
    t = conectar("gama", "visualizador@gama.com")
    with app_http() as app:
        assert app.post("/oauth/revogar", data={"token": t["refresh_token"], "client_id": t["client_id"]}).status_code == 200
    assert mcp(t["access_token"], "ping").status_code == 401


def test_app_confidencial_precisa_do_segredo(mundo):
    with app_http() as app:
        r = app.post("/oauth/registrar", json={"redirect_uris": [RETORNO], "client_name": "Claude"})
        assert r.status_code == 201
        registro = r.json()
        assert registro["token_endpoint_auth_method"] == "client_secret_basic" and registro["client_secret"]
        verificador = secrets.token_urlsafe(48)
        codigo = pedir_codigo("gama", "admin@gama.com", registro["client_id"], verificador)
        form = {"grant_type": "authorization_code", "code": codigo, "redirect_uri": RETORNO, "code_verifier": verificador}
        sem = app.post("/oauth/token", data={**form, "client_id": registro["client_id"]})
        assert sem.status_code == 401
        com = app.post("/oauth/token", data=form, auth=(registro["client_id"], registro["client_secret"]))
        assert com.status_code == 200, com.text


# ---- MCP and tools --------------------------------------------------------------


def test_initialize_e_lista_de_ferramentas(mundo):
    t = conectar("gama", "admin@gama.com")
    r = mcp(t["access_token"], "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}})
    assert r.status_code == 200, r.text
    res = r.json()["result"]
    assert res["protocolVersion"] == "2025-06-18"
    assert "tools" in res["capabilities"] and res["instructions"]
    r = mcp(t["access_token"], "initialize", {"protocolVersion": "1999-01-01"})
    assert r.json()["result"]["protocolVersion"] == "2025-11-25"
    with app_http() as app:
        nota = app.post(
            "/mcp",
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            headers={"Authorization": f"Bearer {t['access_token']}"},
        )
        assert nota.status_code == 202
        assert app.get("/mcp", headers={"Authorization": f"Bearer {t['access_token']}"}).status_code == 405
        # without a token, anything gets "log in" (401 + where), even GET or a malformed body
        for r in (app.get("/mcp"), app.post("/mcp", content=b"nada"), app.post("/mcp", json=[{"jsonrpc": "2.0"}])):
            assert r.status_code == 401 and "resource_metadata" in r.headers["www-authenticate"]
        assert app.post("/mcp", content=b"nada", headers={"Authorization": f"Bearer {t['access_token']}"}).status_code == 400
    nomes = {f["name"] for f in mcp(t["access_token"], "tools/list").json()["result"]["tools"]}
    assert nomes == {
        "ver_colmeia", "ver_resultados", "cadastrar_robo", "atualizar_robo", "atualizar_funcao",
        "iniciar_execucao", "aguardar_validacao", "finalizar_execucao", "testar_robo",
    }
    assert mcp(t["access_token"], "nao/existe").json()["error"]["code"] == -32601


def test_ver_colmeia_mostra_so_o_proprio_cliente(mundo):
    t = conectar("gama", "visualizador@gama.com")
    res = ferramenta(t["access_token"], "ver_colmeia")
    dados = res["structuredContent"]
    assert dados["cliente"]["nome"] == "Gama"
    assert [r["nome"] for r in dados["robos"]] == ["Robô Notas Gama"]
    assert dados["robos"][0]["economia"]["modo"] == "item"
    assert dados["voce"]["pode_cadastrar"] is False
    assert "Delta" not in res["content"][0]["text"]
    assert "ocioso" in res["content"][0]["text"] or "última execução" in res["content"][0]["text"]


def test_ver_colmeia_esconde_o_exemplo_e_traz_a_frase_de_aviso(mundo):
    """To connect a skill, the AI lists the person's robots (never the first
    steps' example robot) and gets each one's phrase to put in the skill."""
    from sqlalchemy import select

    from db import Robo, SessionLocal, Setor
    from servicos import ORIGEM_EXEMPLO

    _, dados = mundo
    with SessionLocal() as db:
        setor = db.scalar(select(Setor).where(Setor.cliente_id == dados["gama"]["id"]))
        db.add(Robo(cliente_id=dados["gama"]["id"], codigo="robo-exemplo", nome="Robô de exemplo", setor_id=setor.id, origem=ORIGEM_EXEMPLO))
        db.commit()
    try:
        t = conectar("gama", "admin@gama.com")
        res = ferramenta(t["access_token"], "ver_colmeia")
        robos = res["structuredContent"]["robos"]
        assert [r["id"] for r in robos] == ["rpa_conc"]
        frase = robos[0]["frase_de_aviso"]
        # per item: the phrase asks for the number of items
        assert "iniciar_execucao, robô rpa_conc" in frase and "finalizar_execucao" in frase and "itens" in frase
        texto = res["content"][0]["text"]
        assert "exemplo" not in texto.lower() and "frase de aviso" in texto and frase in texto
    finally:
        with SessionLocal() as db:
            for r in db.scalars(select(Robo).where(Robo.origem == ORIGEM_EXEMPLO)):
                db.delete(r)
            db.commit()


def test_instrucoes_explicam_conectar_skill_confirmacao_e_teste(mundo):
    t = conectar("gama", "admin@gama.com")
    instrucoes = mcp(t["access_token"], "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}}).json()["result"]["instructions"]
    # connecting a skill = the phrase inside it; ask which robot; read-only skill
    assert "Conectar uma skill" in instrucoes and "pergunte em qual robô conectar" in instrucoes
    assert "frase_de_aviso" in instrucoes and "não cadastre outro" in instrucoes
    assert "Não consigo alterar a sua skill por aqui" in instrucoes
    # the app's own confirmation is not the Colmeia's
    assert "Sempre permitir" in instrucoes and "Não diga que a Colmeia negou permissão" in instrucoes
    # the test is not a run
    assert "não substitui a primeira execução de verdade" in instrucoes


def test_execucao_alcanca_so_o_robo_do_proprio_cliente(mundo):
    dw, _ = mundo
    t = conectar("gama", "visualizador@gama.com")  # viewers may report runs too
    inicio = ferramenta(t["access_token"], "iniciar_execucao", robo_id="rpa_conc", descricao="Conferindo notas")
    assert inicio["isError"] is False
    execucao_id = inicio["structuredContent"]["execucao_id"]
    with cliente_http("gama") as c:
        entrar(c, "admin@gama.com", SENHA)
        assert c.get("/api/robos").json()[0]["status"] == "working"
    with cliente_http("delta") as c:
        entrar(c, "admin@delta.com", SENHA)
        assert c.get("/api/robos").json()[0]["status"] == "idle"

    fim = ferramenta(
        t["access_token"], "finalizar_execucao", robo_id="rpa_conc", resultado="sucesso", execucao_id=execucao_id, itens_processados=10
    )
    assert fim["isError"] is False
    assert fim["structuredContent"]["minutos_economizados"] == 30
    # the same end again (the AI retried): stored once
    de_novo = ferramenta(
        t["access_token"], "finalizar_execucao", robo_id="rpa_conc", resultado="sucesso", execucao_id=execucao_id, itens_processados=10
    )
    assert de_novo["structuredContent"] == {"repetido": True}
    with cliente_http("gama") as c:
        entrar(c, "admin@gama.com", SENHA)
        sucessos = [e for e in c.get("/api/eventos").json() if e["status"] == "success"]
        assert len(sucessos) == 1 and sucessos[0]["quantidade"] == 10
    with cliente_http("delta") as c:
        entrar(c, "admin@delta.com", SENHA)
        assert all(e["status"] != "success" for e in c.get("/api/eventos").json())


def test_robo_inexistente_e_argumentos_invalidos(mundo):
    t = conectar("delta", "admin@delta.com")
    res = ferramenta(t["access_token"], "iniciar_execucao", robo_id="nao_existe")
    assert res["isError"] is True and "ver_colmeia" in res["content"][0]["text"]
    res = ferramenta(t["access_token"], "finalizar_execucao", robo_id="rpa_conc", resultado="talvez")
    assert res["isError"] is True
    res = ferramenta(t["access_token"], "finalizar_execucao", robo_id="rpa_conc", resultado="erro", itens_processados=-1)
    assert res["isError"] is True
    r = mcp(t["access_token"], "tools/call", {"name": "apagar_tudo", "arguments": {}})
    assert r.json()["error"]["code"] == -32602


def test_usuario_removido_perde_a_conexao(mundo):
    dw, dados = mundo
    with TestClient(main.app) as dw2:
        entrar(dw2, **ADMIN)
        dw2.post("/api/auth/cliente-ativo", json={"cliente_id": dados["delta"]["id"]})
        u = dw2.post(
            "/api/usuarios",
            json={"nome": "Temporário", "email": "temp@delta.com", "perfil": "visualizador", "senha": SENHA},
        )
        assert u.status_code == 201, u.text
        t = conectar("delta", "temp@delta.com")
        assert mcp(t["access_token"], "ping").status_code == 200
        assert dw2.delete(f"/api/usuarios/{u.json()['id']}").status_code == 200
    assert mcp(t["access_token"], "ping").status_code == 401



# ---- stage 1: registering robots, assisted runs, time limit, connections -------------


def robos_de(slug: str, email: str = None) -> dict:
    with cliente_http(slug) as c:
        entrar(c, email or f"admin@{slug}.com", SENHA)
        return {r["id"]: r for r in c.get("/api/robos").json()}


def eventos_de(slug: str, robo_id: str) -> list:
    with cliente_http(slug) as c:
        entrar(c, f"admin@{slug}.com", SENHA)
        return c.get(f"/api/eventos?robo_id={robo_id}").json()


def test_visualizador_nao_cadastra(mundo):
    t = conectar("delta", "visualizador@delta.com")
    res = cadastrar(t["access_token"], nome="Robô X", setor="Fiscal", descricao="faz x", tipo="autonoma")
    assert res["isError"] is True and "só permite visualizar" in res["content"][0]["text"]
    assert "rpa_robo_x" not in robos_de("delta") and "rpa_x" not in robos_de("delta")
    assert ferramenta(t["access_token"], "testar_robo", robo_id="rpa_conc")["isError"] is True


def test_cadastro_completo_pela_conversa(mundo):
    t = conectar("delta", "admin@delta.com")
    res = cadastrar(
        t["access_token"],
        nome="Carrossel Instagram",
        setor="Marketing",
        descricao="Cria carrosséis para o Instagram a partir de um tema",
        tipo="assistida",
        modo_economia="execucao",
        minutos_manuais=40,
        funcao="Designer",
        custo_hora=60,
        aparencia="cobra",
    )
    assert res["isError"] is False, res
    dados = res["structuredContent"]
    assert dados["cadastrado"] is True and dados["falta"] == []
    assert "setor Marketing" in dados["criados"] and any("Designer" in c for c in dados["criados"])
    assert "R$ 400,00" in dados["exemplo"]  # 10 runs x 40 min = 400 min x R$ 60/h
    assert "aguardar_validacao" in dados["frase_de_aviso"]
    robo = robos_de("delta")[dados["robo_id"]]
    assert robo["origem"] == "ia" and robo["tipo_ia"] == "assistida" and robo["setor"] == "Marketing"
    assert robo["descricao"].startswith("Cria carrosséis")
    # the other client doesn't get it
    assert dados["robo_id"] not in robos_de("gama")
    # ver_colmeia now shows the function with its cost (admin) and the description
    ver = ferramenta(t["access_token"], "ver_colmeia")["structuredContent"]
    assert {"nome": "Designer", "custo_hora": 60.0} in ver["funcoes"]
    item = next(r for r in ver["robos"] if r["id"] == dados["robo_id"])
    assert item["tipo"] == "assistida" and item["economia"]["funcao"] == "Designer"


def test_cadastro_detecta_duplicado_e_reaproveita(mundo):
    t = conectar("delta", "admin@delta.com")
    # "Robô Notas Delta" exists: a near name creates nothing
    res = cadastrar(t["access_token"], nome="Notas Delta", setor="fiscal", descricao="x", tipo="autonoma")
    assert res["structuredContent"]["cadastrado"] is False
    assert res["structuredContent"]["parecidos"] == [{"id": "rpa_conc", "nome": "Robô Notas Delta"}]
    # confirmed: created, reusing "Fiscal" (case and accents ignored)
    res = cadastrar(
        t["access_token"], nome="Notas Delta", setor="fiscal", descricao="x", tipo="autonoma", confirmar_novo=True,
        economia_depois=True,
    )
    assert res["structuredContent"]["cadastrado"] is True
    assert "setor Fiscal" in res["structuredContent"]["reaproveitados"]
    falta = res["structuredContent"]["falta"]
    assert any("tempo manual" in f for f in falta)


def test_funcao_existente_nao_muda_de_custo(mundo):
    t = conectar("delta", "admin@delta.com")
    cadastrar(
        t["access_token"], nome="Relatório Mensal", setor="Fiscal", descricao="x", tipo="autonoma",
        modo_economia="execucao", minutos_manuais=30, funcao="Analista Fiscal", custo_hora=50,
    )
    res = cadastrar(
        t["access_token"], nome="Fechamento Contábil", setor="Fiscal", descricao="y", tipo="autonoma",
        modo_economia="execucao", minutos_manuais=30, funcao="analista fiscal", custo_hora=99,
    )
    assert res["isError"] is False
    texto = res["content"][0]["text"]
    assert "já existia com R$ 50,00/h" in texto
    funcoes = ferramenta(t["access_token"], "ver_colmeia")["structuredContent"]["funcoes"]
    assert [f for f in funcoes if f["nome"] == "Analista Fiscal"] == [{"nome": "Analista Fiscal", "custo_hora": 50.0}]
    # a new function without a cost isn't created: the robot counts hours, not R$
    res = cadastrar(
        t["access_token"], nome="Conciliação Bancária", setor="Fiscal", descricao="z", tipo="autonoma",
        modo_economia="item", minutos_manuais=2, funcao="Assistente",
    )
    # a new function without a cost: nothing is created, the AI is told to ask for it
    assert res["structuredContent"]["cadastrado"] is False
    assert "custo médio por hora da função Assistente" in res["content"][0]["text"]
    res = cadastrar(
        t["access_token"], nome="Conciliação Bancária", setor="Fiscal", descricao="z", tipo="autonoma",
        modo_economia="item", minutos_manuais=2, funcao="Assistente", economia_depois=True,
    )
    assert "falta o custo por hora" in res["content"][0]["text"]
    assert all(f["nome"] != "Assistente" for f in ferramenta(t["access_token"], "ver_colmeia")["structuredContent"]["funcoes"])


def test_cadastro_pede_tempo_e_custo_antes_de_gravar(mundo):
    t = conectar("delta", "admin@delta.com")
    base = {"nome": "Carrossel LinkedIn", "setor": "Marketing", "descricao": "cria carrosséis", "tipo": "assistida"}
    res = cadastrar(t["access_token"], **base)
    assert res["isError"] is False and res["structuredContent"]["cadastrado"] is False
    texto = res["content"][0]["text"]
    assert "Pergunte à pessoa" in texto and "à mão" in texto and "custo médio por hora" in texto
    assert len(res["structuredContent"]["perguntar"]) == 2
    assert "relatório de vendas do dia" in texto and "50 notas" in texto  # per-run vs per-item example
    # with the time but no function, it still asks for the function
    res = cadastrar(t["access_token"], **base, modo_economia="execucao", minutos_manuais=40)
    assert res["structuredContent"]["cadastrado"] is False and len(res["structuredContent"]["perguntar"]) == 1
    assert all("carrossel_linkedin" not in r for r in robos_de("delta"))
    # the person prefers to fill it in later
    res = cadastrar(t["access_token"], **base, economia_depois=True)
    assert res["structuredContent"]["cadastrado"] is True


def test_cadastro_em_duas_etapas(mundo):
    import conector_mcp

    t = conectar("delta", "admin@delta.com")
    dados = {"nome": "Etiquetas Envio", "setor": "Expedição", "descricao": "gera etiquetas", "tipo": "autonoma",
             "modo_economia": "item", "minutos_manuais": 3, "funcao": "Assistente", "custo_hora": 30}
    res = ferramenta(t["access_token"], "cadastrar_robo", **dados)
    resumo = res["structuredContent"]
    assert resumo["cadastrado"] is False and "Pare aqui" in res["content"][0]["text"]
    assert "Expedição (setor novo, será criado)" in "\n".join(resumo["resumo"]) and "Fiscal" in resumo["setores"]
    assert "R$ 150,00" in resumo["exemplo"]  # 100 items x 3 min = 5 h x R$ 30/h
    assert all("etiquetas" not in r for r in robos_de("delta"))
    # another connection or changed data can't use the code
    outro = conectar("delta", "admin@delta.com")
    assert ferramenta(outro["access_token"], "cadastrar_robo", **dados, confirmacao=resumo["confirmacao"])["structuredContent"]["cadastrado"] is False
    mudado = {**dados, "setor": "Fiscal"}
    assert ferramenta(t["access_token"], "cadastrar_robo", **mudado, confirmacao=resumo["confirmacao"])["structuredContent"]["cadastrado"] is False
    # confirmed too fast (the AI didn't wait for the person): nothing saved, the code still works afterwards
    conector_mcp.RASCUNHO_ESPERA_S = 60
    rapido = ferramenta(t["access_token"], "cadastrar_robo", **dados, confirmacao=resumo["confirmacao"])
    assert rapido["structuredContent"]["cadastrado"] is False and "rápido demais" in rapido["content"][0]["text"]
    conector_mcp.RASCUNHO_ESPERA_S = 0
    ok = ferramenta(t["access_token"], "cadastrar_robo", **dados, confirmacao=resumo["confirmacao"])
    assert ok["structuredContent"]["cadastrado"] is True
    # the code is used up
    again = ferramenta(t["access_token"], "cadastrar_robo", **dados, confirmacao=resumo["confirmacao"])
    assert again["structuredContent"]["cadastrado"] is False


def test_cadastro_valida_campos(mundo):
    t = conectar("delta", "admin@delta.com")
    base = {"nome": "Robô Validação", "setor": "Fiscal", "descricao": "x"}
    assert cadastrar(t["access_token"], **base, tipo="talvez")["isError"]
    assert cadastrar(t["access_token"], **base, tipo="autonoma", minutos_manuais=5)["isError"]
    assert cadastrar(t["access_token"], **base, tipo="autonoma", modo_economia="item")["isError"]
    assert cadastrar(t["access_token"], **base, tipo="autonoma", funcao="X", custo_hora=10, economia_depois=True)["isError"]
    assert cadastrar(t["access_token"], nome="", setor="Fiscal", descricao="x", tipo="autonoma")["isError"]


def test_execucao_assistida_com_ajustes_conta_uma_vez(mundo):
    t = conectar("delta", "admin@delta.com")
    robo = cadastrar(
        t["access_token"], nome="Post Blog", setor="Marketing", descricao="escreve posts", tipo="assistida",
        modo_economia="execucao", minutos_manuais=30, economia_depois=True,
    )["structuredContent"]["robo_id"]
    antes = robos_de("delta")[robo]["hoje"]["sucessos"]
    eid = ferramenta(t["access_token"], "iniciar_execucao", robo_id=robo)["structuredContent"]["execucao_id"]
    assert ferramenta(t["access_token"], "aguardar_validacao", robo_id=robo, execucao_id=eid)["isError"] is False
    assert robos_de("delta")[robo]["status"] == "waiting"
    retomada = ferramenta(t["access_token"], "iniciar_execucao", robo_id=robo, execucao_id=eid)
    assert retomada["structuredContent"]["retomada"] is True
    assert robos_de("delta")[robo]["status"] == "working"
    ferramenta(t["access_token"], "aguardar_validacao", robo_id=robo, execucao_id=eid)
    fim = ferramenta(t["access_token"], "finalizar_execucao", robo_id=robo, resultado="sucesso", execucao_id=eid)
    assert fim["structuredContent"]["minutos_economizados"] == 30
    assert robos_de("delta")[robo]["hoje"]["sucessos"] == antes + 1
    # the run is closed: resuming it now is an error that says to start a new one
    res = ferramenta(t["access_token"], "iniciar_execucao", robo_id=robo, execucao_id=eid)
    assert res["isError"] is True and "comece uma nova" in res["content"][0]["text"]


def test_nova_execucao_substitui_so_a_da_mesma_pessoa(mundo):
    ana = conectar("delta", "admin@delta.com")
    bia = conectar("delta", "visualizador@delta.com")
    robo = cadastrar(
        ana["access_token"], nome="Legendas Vídeo", setor="Marketing", descricao="legenda vídeos", tipo="assistida",
        economia_depois=True,
    )["structuredContent"]["robo_id"]
    primeira = ferramenta(ana["access_token"], "iniciar_execucao", robo_id=robo)["structuredContent"]["execucao_id"]
    ferramenta(bia["access_token"], "iniciar_execucao", robo_id=robo)  # another person: doesn't close Ana's
    assert all(e["status"] != "abandoned" for e in eventos_de("delta", robo))
    nova = ferramenta(ana["access_token"], "iniciar_execucao", robo_id=robo)
    assert nova["structuredContent"]["substituidas"] == 1
    abandonadas = [e for e in eventos_de("delta", robo) if e["status"] == "abandoned"]
    assert len(abandonadas) == 1 and "substituída" in abandonadas[0]["mensagem"]
    # Bia can't resume or close Ana's run
    res = ferramenta(bia["access_token"], "aguardar_validacao", robo_id=robo, execucao_id=nova["structuredContent"]["execucao_id"])
    assert res["isError"] is True
    assert ferramenta(ana["access_token"], "iniciar_execucao", robo_id=robo, execucao_id=primeira)["isError"] is True
    # Bia can't finish Ana's run either: nothing is recorded, and Ana's own finish still counts
    eid_ana = nova["structuredContent"]["execucao_id"]
    antes = len(eventos_de("delta", robo))
    res = ferramenta(bia["access_token"], "finalizar_execucao", robo_id=robo, resultado="nao_concluida", execucao_id=eid_ana)
    assert res["isError"] is True and "outra pessoa" in res["content"][0]["text"]
    assert len(eventos_de("delta", robo)) == antes
    fim = ferramenta(ana["access_token"], "finalizar_execucao", robo_id=robo, resultado="sucesso", execucao_id=eid_ana)
    assert fim["isError"] is False and not fim["structuredContent"].get("repetido")
    # a retry of the same finish is recognized, not an error
    de_novo = ferramenta(ana["access_token"], "finalizar_execucao", robo_id=robo, resultado="sucesso", execucao_id=eid_ana)
    assert de_novo["structuredContent"].get("repetido") is True


def test_nao_concluida_nao_soma_nem_conta_erro(mundo):
    t = conectar("delta", "admin@delta.com")
    robo = cadastrar(
        t["access_token"], nome="Proposta Comercial", setor="Marketing", descricao="monta propostas",
        tipo="assistida", modo_economia="execucao", minutos_manuais=20, economia_depois=True,
    )["structuredContent"]["robo_id"]
    eid = ferramenta(t["access_token"], "iniciar_execucao", robo_id=robo)["structuredContent"]["execucao_id"]
    res = ferramenta(t["access_token"], "finalizar_execucao", robo_id=robo, resultado="nao_concluida", execucao_id=eid)
    assert res["isError"] is False and res["structuredContent"]["status"] == "abandoned"
    r = robos_de("delta")[robo]
    assert r["status"] == "abandoned" and r["hoje"] == {"sucessos": 0, "erros": 0}


def test_tempo_limite_por_tipo(mundo):
    from datetime import timedelta

    from conector_mcp import fechar_execucoes_vencidas
    from db import ExecucaoAberta, SessionLocal, utcnow

    t = conectar("delta", "admin@delta.com")
    criar = lambda nome, tipo: cadastrar(  # noqa: E731
        t["access_token"], nome=nome, setor="Prazo", descricao=nome, tipo=tipo, economia_depois=True
    )["structuredContent"]["robo_id"]
    sozinho, acompanhado, sem_limite = criar("Backup Noturno", "autonoma"), criar("Revisão Contratos", "assistida"), criar("Inventário Anual", "autonoma")
    with cliente_http("delta") as c:
        entrar(c, "admin@delta.com", SENHA)
        assert c.put(f"/api/robos/{sem_limite}", json={"tempo_limite_min": 0}).status_code == 200
    for robo in (sozinho, acompanhado, sem_limite):
        ferramenta(t["access_token"], "iniciar_execucao", robo_id=robo)
    with SessionLocal() as db:
        # 3 hours ago: past autonomous (2 h), not past assisted (8 h)
        for aberta in db.query(ExecucaoAberta).all():
            aberta.iniciada_em = utcnow() - timedelta(hours=3)
        db.commit()
        assert fechar_execucoes_vencidas(db) >= 1
    robos = robos_de("delta")
    assert robos[sozinho]["status"] == "error"
    assert robos[acompanhado]["status"] == "working" and robos[sem_limite]["status"] == "working"
    assert robos[sozinho]["hoje"]["erros"] == 0  # a time-limit close never counts
    with SessionLocal() as db:
        for aberta in db.query(ExecucaoAberta).all():
            aberta.iniciada_em = utcnow() - timedelta(hours=9)
        db.commit()
        fechar_execucoes_vencidas(db)
    robos = robos_de("delta")
    assert robos[acompanhado]["status"] == "abandoned"
    assert robos[sem_limite]["status"] == "working"


def test_testar_robo_nao_conta_economia(mundo, monkeypatch):
    import time

    import conector_mcp

    monkeypatch.setattr(conector_mcp, "TESTE_SEGUNDOS", 0.2)
    t = conectar("gama", "admin@gama.com")
    antes = robos_de("gama")["rpa_conc"]["hoje"]
    res = ferramenta(t["access_token"], "testar_robo", robo_id="rpa_conc")
    assert res["isError"] is False
    for _ in range(50):
        if robos_de("gama")["rpa_conc"]["status"] == "success":
            break
        time.sleep(0.1)
    r = robos_de("gama")["rpa_conc"]
    assert r["status"] == "success" and r["hoje"] == antes


def test_lista_de_conexoes_e_desconectar(mundo):
    adm = conectar("gama", "admin@gama.com")
    vis = conectar("gama", "visualizador@gama.com")
    outro = conectar("delta", "admin@delta.com")
    with cliente_http("gama") as c:
        entrar(c, "admin@gama.com", SENHA)
        r = c.get("/api/conector/conexoes").json()
        assert r["endereco"] == "http://app.localhost/mcp"
        usuarios = {x["usuario"] for x in r["conexoes"]}
        assert {"admin gama", "visualizador gama"} <= usuarios and "admin delta" not in usuarios
    with cliente_http("gama") as c:
        entrar(c, "visualizador@gama.com", SENHA)
        minhas = c.get("/api/conector/conexoes").json()["conexoes"]
        assert minhas and all(x["minha"] for x in minhas)
        de_outro = next(x for x in r["conexoes"] if x["usuario"] == "admin gama")
        assert c.delete(f"/api/conector/conexoes/{de_outro['id']}").status_code == 403
    with cliente_http("delta") as c:
        entrar(c, "admin@delta.com", SENHA)
        de_gama = next(x for x in r["conexoes"] if x["usuario"] == "visualizador gama")
        assert c.delete(f"/api/conector/conexoes/{de_gama['id']}").status_code == 404
    with cliente_http("gama") as c:
        entrar(c, "admin@gama.com", SENHA)
        ids = [x["id"] for x in c.get("/api/conector/conexoes").json()["conexoes"] if x["usuario"] == "visualizador gama"]
        for i in ids:
            assert c.delete(f"/api/conector/conexoes/{i}").status_code == 200
    assert mcp(vis["access_token"], "ping").status_code == 401
    assert mcp(adm["access_token"], "ping").status_code == 200
    assert mcp(outro["access_token"], "ping").status_code == 200


def test_admin_colmeia_escolhe_o_cliente(mundo):
    _, dados = mundo
    with app_http() as app:
        client_id = registrar(app)
        verificador = secrets.token_urlsafe(48)
        r = app.get(
            "/oauth/autorizar",
            params={
                "response_type": "code", "client_id": client_id, "redirect_uri": RETORNO,
                "code_challenge": _desafio(verificador), "code_challenge_method": "S256",
            },
            follow_redirects=False,
        )
        pedido = parse_qs(urlsplit(r.headers["location"]).query)["pedido"][0]
        entrar(app, **ADMIN)
        info = app.get(f"/api/conector/pedidos/{pedido}").json()
        assert {"id": dados["delta"]["id"], "nome": "Delta"} in info["clientes"]
        r = app.post(f"/api/conector/pedidos/{pedido}", json={"permitir": True, "cliente_id": dados["delta"]["id"]})
        codigo = parse_qs(urlsplit(r.json()["url"]).query)["code"][0]
        tok = app.post(
            "/oauth/token",
            data={"grant_type": "authorization_code", "code": codigo, "redirect_uri": RETORNO, "client_id": client_id, "code_verifier": verificador},
        ).json()
    assert ferramenta(tok["access_token"], "ver_colmeia")["structuredContent"]["cliente"]["nome"] == "Delta"


def test_usuario_de_cliente_nao_escolhe_outro_cliente(mundo):
    _, dados = mundo
    with app_http() as app:
        client_id = registrar(app)
        r = app.get(
            "/oauth/autorizar",
            params={
                "response_type": "code", "client_id": client_id, "redirect_uri": RETORNO,
                "code_challenge": _desafio(secrets.token_urlsafe(48)), "code_challenge_method": "S256",
            },
            follow_redirects=False,
        )
        pedido = parse_qs(urlsplit(r.headers["location"]).query)["pedido"][0]
    with cliente_http("gama") as pessoa:
        entrar(pessoa, "admin@gama.com", SENHA)
        assert pessoa.get(f"/api/conector/pedidos/{pedido}").json()["clientes"] is None
        r = pessoa.post(f"/api/conector/pedidos/{pedido}", json={"permitir": True, "cliente_id": dados["delta"]["id"]})
        assert r.status_code == 403


def test_editar_campos_de_ia_do_robo(mundo):
    with cliente_http("gama") as c:
        entrar(c, "admin@gama.com", SENHA)
        r = c.put("/api/robos/rpa_conc", json={"descricao": "Confere notas fiscais", "tipo_ia": "assistida", "tempo_limite_min": 30})
        assert r.status_code == 200, r.text
        assert (r.json()["descricao"], r.json()["tipo_ia"], r.json()["tempo_limite_min"]) == ("Confere notas fiscais", "assistida", 30)
        # only what is sent changes; null clears
        r = c.put("/api/robos/rpa_conc", json={"tempo_limite_min": None})
        assert r.json()["tempo_limite_min"] is None and r.json()["tipo_ia"] == "assistida"
        assert c.put("/api/robos/rpa_conc", json={"tipo_ia": "outro"}).status_code == 422


# ---- stage 2: results and changes -------------------------------------------------


def confirmar(token: str, nome: str, **args) -> dict:
    """A two-step write tool: the summary, then the confirmation."""
    res = ferramenta(token, nome, **args)
    codigo = (res.get("structuredContent") or {}).get("confirmacao")
    return ferramenta(token, nome, **args, confirmacao=codigo) if codigo else res


def test_ver_resultados_so_do_proprio_cliente(mundo):
    t = conectar("gama", "admin@gama.com")
    inicio = ferramenta(t["access_token"], "iniciar_execucao", robo_id="rpa_conc")
    execucao = inicio["structuredContent"]["execucao_id"]
    fim = ferramenta(t["access_token"], "finalizar_execucao", robo_id="rpa_conc", resultado="sucesso",
                     execucao_id=execucao, itens_processados=10)
    assert fim["isError"] is False, fim
    res = ferramenta(t["access_token"], "ver_resultados", periodo="hoje")
    assert res["isError"] is False, res
    dados = res["structuredContent"]
    linha = next(l for l in dados["robos"] if l["id"] == "rpa_conc")
    assert linha["nome"] == "Robô Notas Gama" and linha["itens"] >= 10 and linha["horas"] >= 0.5
    assert dados["mostra_valor"] is True
    texto = res["content"][0]["text"]
    assert "Robô Notas Gama" in texto and "Delta" not in texto and "Período anterior" in texto
    # one robot only
    so = ferramenta(t["access_token"], "ver_resultados", periodo="hoje", robo_id="rpa_conc")["structuredContent"]
    assert so["total"]["id"] == "rpa_conc"
    # the other client sees only its own robots
    d = conectar("delta", "admin@delta.com")
    outro = ferramenta(d["access_token"], "ver_resultados", periodo="hoje")
    assert "Gama" not in outro["content"][0]["text"]
    assert all(l["nome"] != "Robô Notas Gama" for l in outro["structuredContent"]["robos"])
    # a viewer gets hours, never R$ (the client didn't allow it)
    v = conectar("gama", "visualizador@gama.com")
    visto = ferramenta(v["access_token"], "ver_resultados", periodo="hoje")["structuredContent"]
    assert visto["mostra_valor"] is False
    assert all("valor_centavos" not in l for l in visto["robos"]) and "valor_centavos" not in visto["total"]
    assert ferramenta(t["access_token"], "ver_resultados", periodo="seculo")["isError"] is True


def test_atualizar_robo_em_duas_etapas(mundo):
    t = conectar("delta", "admin@delta.com")
    novo = cadastrar(t["access_token"], nome="Baixa de Boletos", setor="Fiscal", descricao="baixa boletos pagos",
                     tipo="autonoma", economia_depois=True)
    robo_id = novo["structuredContent"]["robo_id"]
    args = {"robo_id": robo_id, "setor": "Financeiro", "modo_economia": "item", "minutos_manuais": 2,
            "funcao": "Assistente Financeiro", "custo_hora": 30}
    # a new function needs its cost: without it nothing is saved
    sem_custo = ferramenta(t["access_token"], "atualizar_robo", **{**args, "custo_hora": None})
    assert sem_custo["structuredContent"]["atualizado"] is False and "perguntar" in sem_custo["structuredContent"]
    resumo = ferramenta(t["access_token"], "atualizar_robo", **args)
    dados = resumo["structuredContent"]
    assert dados["atualizado"] is False and dados["confirmacao"]
    assert any("Financeiro (setor novo" in m for m in dados["mudancas"])
    assert robos_de("delta")[robo_id]["setor"] == "Fiscal"  # nothing saved yet
    # the code is bound to these exact arguments and to this tool
    outro = ferramenta(t["access_token"], "atualizar_robo", **{**args, "minutos_manuais": 5}, confirmacao=dados["confirmacao"])
    assert outro["structuredContent"]["atualizado"] is False
    feito = ferramenta(t["access_token"], "atualizar_robo", **args, confirmacao=dados["confirmacao"])
    assert feito["structuredContent"]["atualizado"] is True, feito
    assert feito["structuredContent"]["falta"] == [] and "itens" in feito["structuredContent"]["frase_de_aviso"]
    assert robos_de("delta")[robo_id]["setor"] == "Financeiro"
    item = next(r for r in ferramenta(t["access_token"], "ver_colmeia")["structuredContent"]["robos"] if r["id"] == robo_id)
    assert item["economia"] == {"modo": "item", "minutos": 2.0, "funcao": "Assistente Financeiro"}
    # nothing to change, limits and type
    igual = ferramenta(t["access_token"], "atualizar_robo", robo_id=robo_id, setor="financeiro")
    assert igual["isError"] is True and "Nada para mudar" in igual["content"][0]["text"]
    limite = confirmar(t["access_token"], "atualizar_robo", robo_id=robo_id, tempo_limite_min=0, tipo="assistida")
    assert limite["structuredContent"]["atualizado"] is True
    r = robos_de("delta")[robo_id]
    assert r["tempo_limite_min"] == 0 and r["tipo_ia"] == "assistida"
    # the cost of an existing function doesn't change here
    custo = ferramenta(t["access_token"], "atualizar_robo", robo_id=robo_id, custo_hora=99)
    assert custo["isError"] is True and "atualizar_funcao" in custo["content"][0]["text"]
    # other client and viewers can't
    g = conectar("gama", "admin@gama.com")
    assert ferramenta(g["access_token"], "atualizar_robo", robo_id=robo_id, nome="x")["isError"] is True
    v = conectar("delta", "visualizador@delta.com")
    assert ferramenta(v["access_token"], "atualizar_robo", robo_id=robo_id, nome="x")["isError"] is True
    assert robos_de("delta")[robo_id]["nome"] == "Baixa de Boletos"


def test_atualizar_funcao_avisa_os_robos_e_confirma(mundo):
    t = conectar("delta", "admin@delta.com")
    cadastrar(t["access_token"], nome="Folha de Ponto", setor="RH", descricao="confere o ponto", tipo="autonoma",
              modo_economia="execucao", minutos_manuais=20, funcao="Analista de RH", custo_hora=40)
    resumo = ferramenta(t["access_token"], "atualizar_funcao", funcao="analista de rh", custo_hora=45)
    dados = resumo["structuredContent"]
    assert dados["atualizado"] is False and dados["robos"] == ["Folha de Ponto"]
    texto = resumo["content"][0]["text"]
    assert "R$ 40,00/h → R$ 45,00/h" in texto and "períodos que já passaram" in texto
    funcoes = {f["nome"]: f["custo_hora"] for f in ferramenta(t["access_token"], "ver_colmeia")["structuredContent"]["funcoes"]}
    assert funcoes["Analista de RH"] == 40.0
    feito = ferramenta(t["access_token"], "atualizar_funcao", funcao="analista de rh", custo_hora=45, confirmacao=dados["confirmacao"])
    assert feito["structuredContent"]["atualizado"] is True
    funcoes = {f["nome"]: f["custo_hora"] for f in ferramenta(t["access_token"], "ver_colmeia")["structuredContent"]["funcoes"]}
    assert funcoes["Analista de RH"] == 45.0
    assert ferramenta(t["access_token"], "atualizar_funcao", funcao="analista de rh", custo_hora=45)["isError"] is True
    # another client doesn't find it; viewers can't
    g = conectar("gama", "admin@gama.com")
    assert "não encontrada" in ferramenta(g["access_token"], "atualizar_funcao", funcao="Analista de RH", custo_hora=1)["content"][0]["text"]
    v = conectar("delta", "visualizador@delta.com")
    assert ferramenta(v["access_token"], "atualizar_funcao", funcao="Analista de RH", custo_hora=1)["isError"] is True


def test_cadastro_respeita_o_limite_do_plano(mundo):
    _, dados = mundo
    t = conectar("gama", "admin@gama.com")
    with app_http() as app:
        entrar(app, **ADMIN)
        plano = app.post("/api/admin/planos", json={"nome": "Um Robô", "limite_robos": 1, "preco_centavos": 0}).json()
        assert app.put(f"/api/admin/clientes/{dados['gama']['id']}", json={"plano_id": plano["id"]}).status_code == 200
        try:
            # gama already has a robot: refused at the first call, before any question or summary
            res = ferramenta(t["access_token"], "cadastrar_robo", nome="Sem Vaga", setor="Fiscal", descricao="x", tipo="autonoma")
            assert res["isError"] and "até 1 robô (limite de uso justo)" in res["content"][0]["text"]
            assert all("sem_vaga" not in r for r in robos_de("gama"))
        finally:
            app.put(f"/api/admin/clientes/{dados['gama']['id']}", json={"plano_id": None})
            app.delete(f"/api/admin/planos/{plano['id']}")
