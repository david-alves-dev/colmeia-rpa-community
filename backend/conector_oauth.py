"""OAuth 2.1 for the AI connector (docs/conector-mcp.md, section 4).

Colmeia RPA is both the authorization server (login, the "Permitir" page,
tokens) and the protected resource (/mcp). An AI app such as Claude:

1. finds this server through /.well-known/oauth-protected-resource and
   /.well-known/oauth-authorization-server;
2. identifies itself: by a Client ID Metadata Document (CIMD, the
   client_id is the address of the app's own JSON, fetched from its site,
   only for the addresses in CIMD_PERMITIDOS), or by registering (POST
   /oauth/registrar, Dynamic Client Registration, deprecated by MCP
   2026-07-28 but kept for other clients);
3. sends the person to GET /oauth/autorizar, which keeps the request
   (PedidoAutorizacao) and opens /autorizar.html. That page uses the normal
   login (client users log in at their own address, the request goes with
   them) and asks "Permitir?";
4. exchanges the code for tokens at POST /oauth/token (PKCE S256 required).

The client always comes from the logged-in person's context, never from the
request. Redirect addresses must be in an allowlist: registration is open, so
without it anyone could use this page to obtain access for their own site.
"""

import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
import urllib.error
import urllib.request
from collections import defaultdict, deque
from datetime import timedelta
from urllib.parse import parse_qs, urlencode, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse
from pydantic import BaseModel
from sqlalchemy import delete, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import config
from auth import (
    PERFIL_COLMEIA,
    Contexto,
    _com_fuso,
    com_cliente,
    contexto,
    dispositivo,
    endereco,
    ip_cliente,
    registrar_acesso,
    sha256,
)
from db import AppOAuth, Cliente, CodigoOAuth, ConexaoIA, PedidoAutorizacao, SessionLocal, Usuario, get_db, utcnow

router = APIRouter()

PEDIDO_DURACAO = timedelta(minutes=10)
CODIGO_DURACAO = timedelta(minutes=5)
ACCESS_DURACAO = timedelta(hours=1)
REFRESH_DURACAO = timedelta(days=90)
FOLGA_ROTACAO = timedelta(minutes=2)  # see ConexaoIA.access_anterior_hash
ESCOPO = "colmeia"

# Claude's OAuth callback (Anthropic warns it may move to claude.com) and ChatGPT's: the stable one,
# used because the authorization responses carry `iss` (RFC 9207)
RETORNOS_PERMITIDOS = {
    ("https", "claude.ai", "/api/mcp/auth_callback"),
    ("https", "claude.com", "/api/mcp/auth_callback"),
    ("https", "chatgpt.com", "/connector_platform_oauth_redirect"),
}
# ChatGPT's per-connection callback, https://chatgpt.com/connector/oauth/<callback_id>
RETORNO_CHATGPT_POR_CONEXAO = re.compile(r"/connector/oauth/[A-Za-z0-9_-]{1,100}")
# local clients (Claude Code, MCP Inspector) use a loopback address, any port
HOSTS_LOOPBACK = {"localhost", "127.0.0.1"}

# CIMD (Client ID Metadata Documents): the only client_id addresses fetched. A short list instead of
# any https address: the server never fetches what a stranger points it at (SSRF), and the name on
# the "Permitir" page is the app's own
CIMD_PERMITIDOS = {
    "https://claude.ai/oauth/mcp-oauth-client-metadata",
    "https://claude.ai/oauth/claude-code-client-metadata",
    "https://chatgpt.com/oauth/client.json",
}
# ChatGPT's per-connection document, used when a server doesn't send iss (we do; kept just in case)
CIMD_CHATGPT_POR_CONEXAO = re.compile(r"https://chatgpt\.com/oauth/[A-Za-z0-9_-]{1,100}/client\.json")
PREFIXO_CIMD = "cimd_"  # AppOAuth.client_id of a CIMD app: cimd_ + part of the SHA-256 of its address
CIMD_TEMPO_S = 5
CIMD_MAX_BYTES = 5 * 1024
CIMD_CACHE_MIN_S, CIMD_CACHE_MAX_S = 60, 24 * 3600
_cimd_valido_ate: dict[str, float] = {}  # address -> monotonic time its saved copy is fresh until
# after a failed fetch the address isn't fetched again for a while: requests naming it can't make
# this server hammer the app's site (which could then block us) and the last good copy is used
CIMD_ESPERA_APOS_FALHA_S = 30
_cimd_falhou_em: dict[str, float] = {}  # address -> monotonic time of its last failed fetch


def esquecer_copias_cimd() -> None:
    """Forget every saved copy and failure (tests)."""
    _cimd_valido_ate.clear()
    _cimd_falhou_em.clear()

REGISTROS_POR_IP_HORA = 10
_registros_por_ip: dict[str, deque] = defaultdict(deque)


def conector_ligado() -> None:
    """Every connector route answers 404 while CONECTOR_IA is off."""
    if not config.CONECTOR_IA:
        raise HTTPException(404, "Not Found")


def endereco_base(request: Request) -> str:
    """https://app.<BASE_DOMAIN>: the issuer and the address of /mcp."""
    esquema = "https" if config.COOKIE_SECURE else request.url.scheme
    return endereco(esquema, request.headers.get("host"), config.APP_SUBDOMAIN)


def retorno_permitido(uri: str) -> bool:
    try:
        partes = urlsplit(uri)
    except ValueError:
        return False
    if partes.fragment or partes.username or partes.password:
        return False
    if partes.scheme == "http" and partes.hostname in HOSTS_LOOPBACK:
        return True
    if partes.scheme == "https" and partes.netloc == "chatgpt.com" and RETORNO_CHATGPT_POR_CONEXAO.fullmatch(partes.path):
        return True
    return (partes.scheme, partes.netloc, partes.path) in RETORNOS_PERMITIDOS


def retorno_do_app(app: AppOAuth, uri: str) -> bool:
    """The redirect address is one of the app's. Loopback addresses match on any port (RFC 8252):
    Claude Code's document lists http://localhost/callback and listens on a random port."""
    if uri in app.redirect_uris:
        return True
    partes = urlsplit(uri)
    if partes.scheme != "http" or partes.hostname not in HOSTS_LOOPBACK:
        return False
    for registrado in app.redirect_uris:
        r = urlsplit(registrado)
        if (r.scheme, r.hostname, r.path, r.query) == (partes.scheme, partes.hostname, partes.path, partes.query):
            return True
    return False


# ---- CIMD ---------------------------------------------------------------------------


class DocumentoInvalido(Exception):
    """The app's document answered, but wrong: the app is refused (and its connections ended)."""


class FalhaTemporaria(Exception):
    """The app's site didn't answer (network, timeout, 5xx): the last good copy is used."""


class _SemRedirecionar(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # redirects are never followed (the CIMD draft)
        return None


_abridor = urllib.request.build_opener(_SemRedirecionar)


def cimd_permitido(client_id: str) -> bool:
    return client_id in CIMD_PERMITIDOS or bool(CIMD_CHATGPT_POR_CONEXAO.fullmatch(client_id))


def _baixar_documento(url: str) -> tuple[dict, int]:
    """The app's document and how many seconds it may be cached (its Cache-Control max-age)."""
    pedido = urllib.request.Request(
        url, headers={"Accept": "application/json", "User-Agent": f"ColmeiaRPA-OAuth/1.0 (+https://{config.BASE_DOMAIN})"}
    )
    try:
        with _abridor.open(pedido, timeout=CIMD_TEMPO_S) as resposta:
            corpo = resposta.read(CIMD_MAX_BYTES + 1)
            cache = resposta.headers.get("Cache-Control") or ""
    except urllib.error.HTTPError as e:
        # only "this document doesn't exist" refuses the app; a redirect, a block (403), a rate
        # limit (429) or a server error is the app's site misbehaving, not a different document
        if e.code in (404, 410):
            raise DocumentoInvalido(f"HTTP {e.code}") from None
        raise FalhaTemporaria(f"HTTP {e.code}") from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise FalhaTemporaria(type(e).__name__) from None
    if len(corpo) > CIMD_MAX_BYTES:
        raise DocumentoInvalido("documento grande demais")
    try:
        documento = json.loads(corpo)
    except ValueError:
        raise DocumentoInvalido("JSON inválido") from None
    idade = re.search(r"max-age=(\d+)", cache)
    segundos = int(idade.group(1)) if idade else CIMD_CACHE_MIN_S
    return documento, segundos


def _validar_documento(url: str, documento) -> tuple[str, list[str]]:
    """The app's name and its allowed redirect addresses, or DocumentoInvalido."""
    if not isinstance(documento, dict) or documento.get("client_id") != url:
        raise DocumentoInvalido("client_id do documento diferente do endereço")
    if "client_secret" in documento or "client_secret_expires_at" in documento:
        raise DocumentoInvalido("documento com segredo")
    metodos = documento.get("token_endpoint_auth_methods_supported")
    metodos = set(metodos) if isinstance(metodos, list) else set()
    if isinstance(documento.get("token_endpoint_auth_method"), str):
        metodos.add(documento["token_endpoint_auth_method"])
    if metodos and "none" not in metodos:  # without either field it is a public app ("none")
        raise DocumentoInvalido("sem token_endpoint_auth_method none")
    if "authorization_code" not in (documento.get("grant_types") or ["authorization_code"]):
        raise DocumentoInvalido("sem authorization_code")
    if "code" not in (documento.get("response_types") or ["code"]):
        raise DocumentoInvalido("sem response_type code")
    retornos = documento.get("redirect_uris")
    if not isinstance(retornos, list):
        raise DocumentoInvalido("sem redirect_uris")
    retornos = [u for u in retornos[:10] if isinstance(u, str) and len(u) <= 500 and retorno_permitido(u)]
    if not retornos:
        raise DocumentoInvalido("nenhum redirect_uri permitido")
    nome = documento.get("client_name")
    nome = nome.strip()[:80] if isinstance(nome, str) else ""
    return nome or urlsplit(url).hostname or "Aplicativo de IA", retornos


def _anotar_falha(url: str, quando: float) -> None:
    if len(_cimd_falhou_em) > 1000:
        _cimd_falhou_em.clear()
    _cimd_falhou_em[url] = quando


def _app_cimd(db: Session, url: str) -> AppOAuth | None:
    """The app behind a CIMD client_id, kept as an AppOAuth (so requests, codes and connections
    point at it like any other) and refreshed from its document when the copy is stale."""
    if not cimd_permitido(url):
        return None
    interno = PREFIXO_CIMD + sha256(url)[:40]
    app = db.get(AppOAuth, interno)
    agora = time.monotonic()
    if app is not None and _cimd_valido_ate.get(url, 0) > agora:
        return app
    if agora - _cimd_falhou_em.get(url, -CIMD_ESPERA_APOS_FALHA_S) < CIMD_ESPERA_APOS_FALHA_S:
        return app  # failed a moment ago: the last good copy (or nothing) until the wait is over
    try:
        documento, segundos = _baixar_documento(url)
        nome, retornos = _validar_documento(url, documento)
    except FalhaTemporaria as e:
        _anotar_falha(url, agora)
        logging.getLogger("uvicorn.error").warning("conector: documento CIMD indisponível (%s): %s", url, e)
        return app  # the last good copy, if there is one
    except DocumentoInvalido as e:
        _anotar_falha(url, agora)
        logging.getLogger("uvicorn.error").warning("conector: documento CIMD recusado (%s): %s", url, e)
        _cimd_valido_ate.pop(url, None)
        if app is not None:
            for conexao in db.scalars(select(ConexaoIA).where(ConexaoIA.client_id == interno, ConexaoIA.revogada_em.is_(None))):
                conexao.revogada_em = utcnow()
            db.delete(app)
            db.commit()
        return None
    if app is None:
        app = AppOAuth(client_id=interno, autenticacao="none", segredo_hash=None)
        db.add(app)
    app.nome, app.redirect_uris = nome, retornos
    try:
        db.commit()
    except IntegrityError:  # another request created it at the same moment
        db.rollback()
        app = db.get(AppOAuth, interno)
    _cimd_valido_ate[url] = time.monotonic() + min(max(segundos, CIMD_CACHE_MIN_S), CIMD_CACHE_MAX_S)
    if len(_cimd_valido_ate) > 1000:
        _cimd_valido_ate.clear()
    return app


def app_do_client_id(db: Session, client_id: str) -> AppOAuth | None:
    """The app a request names: a CIMD address, or a client_id issued by /oauth/registrar."""
    if client_id.startswith("https://"):
        return _app_cimd(db, client_id)
    if client_id.startswith(PREFIXO_CIMD):
        return None  # internal ids are never accepted from outside
    return db.get(AppOAuth, client_id)


def _com_parametros(uri: str, parametros: dict) -> str:
    valores = {k: v for k, v in parametros.items() if v is not None}
    return uri + ("&" if urlsplit(uri).query else "?") + urlencode(valores)


def _erro_oauth(erro: str, descricao: str, status: int = 400) -> JSONResponse:
    return JSONResponse(
        {"error": erro, "error_description": descricao},
        status_code=status,
        headers={"Cache-Control": "no-store"},
    )


def _desafio_pkce(verificador: str) -> str:
    resumo = hashlib.sha256(verificador.encode()).digest()
    return base64.urlsafe_b64encode(resumo).rstrip(b"=").decode()


def usuario_pode_usar(usuario: Usuario | None, cliente_id: int) -> bool:
    """The person still exists and still belongs to the connection's client."""
    if usuario is None:
        return False
    if usuario.perfil == PERFIL_COLMEIA:
        return bool(usuario.totp_segredo)
    return usuario.cliente_id == cliente_id


# ---- discovery ----------------------------------------------------------------


def _metadados_recurso(request: Request) -> dict:
    base = endereco_base(request)
    return {
        "resource": f"{base}/mcp",
        "authorization_servers": [base],
        "scopes_supported": [ESCOPO],
        "bearer_methods_supported": ["header"],
        "resource_name": "Colmeia RPA",
    }


@router.get("/.well-known/oauth-protected-resource", dependencies=[Depends(conector_ligado)])
def recurso_protegido(request: Request):
    return _metadados_recurso(request)


@router.get("/.well-known/oauth-protected-resource/mcp", dependencies=[Depends(conector_ligado)])
def recurso_protegido_mcp(request: Request):
    return _metadados_recurso(request)


@router.get("/.well-known/oauth-authorization-server", dependencies=[Depends(conector_ligado)])
def servidor_de_autorizacao(request: Request):
    base = endereco_base(request)
    return {
        "issuer": base,
        "authorization_endpoint": f"{base}/oauth/autorizar",
        "token_endpoint": f"{base}/oauth/token",
        "registration_endpoint": f"{base}/oauth/registrar",
        "revocation_endpoint": f"{base}/oauth/revogar",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        # every authorization response (code or error) carries iss = issuer
        "authorization_response_iss_parameter_supported": True,
        # Claude and ChatGPT then identify themselves by their own document instead of registering
        "client_id_metadata_document_supported": True,
        "token_endpoint_auth_methods_supported": ["none", "client_secret_post", "client_secret_basic"],
        "revocation_endpoint_auth_methods_supported": ["none", "client_secret_post", "client_secret_basic"],
        "scopes_supported": [ESCOPO],
        "service_documentation": f"{base}/admin.html#integracao",
    }


# ---- registration (RFC 7591) ----------------------------------------------------


def _registro_permitido(ip: str) -> bool:
    agora = time.monotonic()
    fila = _registros_por_ip[ip]
    while fila and agora - fila[0] > 3600:
        fila.popleft()
    if len(fila) >= REGISTROS_POR_IP_HORA:
        return False
    fila.append(agora)
    if len(_registros_por_ip) > 10_000:
        _registros_por_ip.clear()
    return True


@router.post("/oauth/registrar", status_code=201, dependencies=[Depends(conector_ligado)])
async def registrar_app(request: Request):
    try:
        dados = await request.json()
    except ValueError:
        return _erro_oauth("invalid_client_metadata", "Corpo JSON inválido.")
    if not isinstance(dados, dict):
        return _erro_oauth("invalid_client_metadata", "Corpo JSON inválido.")
    if not _registro_permitido(ip_cliente(request)):
        return _erro_oauth("invalid_client_metadata", "Muitos registros deste endereço. Tente mais tarde.", 429)

    retornos = dados.get("redirect_uris")
    if not isinstance(retornos, list) or not retornos or len(retornos) > 5:
        return _erro_oauth("invalid_redirect_uri", "Informe de 1 a 5 redirect_uris.")
    if not all(isinstance(u, str) and len(u) <= 500 and retorno_permitido(u) for u in retornos):
        return _erro_oauth("invalid_redirect_uri", "Endereço de retorno não permitido.")
    nome = str(dados.get("client_name") or "Aplicativo de IA").strip()[:80] or "Aplicativo de IA"
    autenticacao = dados.get("token_endpoint_auth_method") or "client_secret_basic"
    if autenticacao not in ("none", "client_secret_post", "client_secret_basic"):
        return _erro_oauth("invalid_client_metadata", "token_endpoint_auth_method não suportado.")

    client_id = "app_" + secrets.token_urlsafe(18)
    segredo = secrets.token_urlsafe(32) if autenticacao != "none" else None

    def gravar():
        with SessionLocal() as db:
            db.add(
                AppOAuth(
                    client_id=client_id,
                    nome=nome,
                    redirect_uris=retornos,
                    autenticacao=autenticacao,
                    segredo_hash=sha256(segredo) if segredo else None,
                )
            )
            db.commit()

    await run_in_threadpool(gravar)
    resposta = {
        "client_id": client_id,
        "client_id_issued_at": int(time.time()),
        "client_name": nome,
        "redirect_uris": retornos,
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": autenticacao,
        "scope": ESCOPO,
    }
    if segredo:
        resposta["client_secret"] = segredo
        resposta["client_secret_expires_at"] = 0
    return JSONResponse(resposta, status_code=201, headers={"Cache-Control": "no-store"})


# ---- authorization ----------------------------------------------------------------


@router.get("/oauth/autorizar", dependencies=[Depends(conector_ligado)])
def autorizar(request: Request, db: Session = Depends(get_db)):
    """Checks the app's request and opens the "Permitir" page. Until the
    redirect address is known to be the app's, errors are shown here and
    never sent anywhere."""
    q = request.query_params
    app = app_do_client_id(db, q.get("client_id") or "")
    if app is None:
        return PlainTextResponse("Aplicativo desconhecido. Volte ao aplicativo de IA e conecte de novo.", 400)
    retorno = q.get("redirect_uri") or (app.redirect_uris[0] if len(app.redirect_uris) == 1 else "")
    if not retorno_do_app(app, retorno) or not retorno_permitido(retorno):
        return PlainTextResponse("Endereço de retorno não permitido.", 400)

    state = q.get("state")

    def erro(codigo: str, descricao: str):
        return RedirectResponse(
            _com_parametros(
                retorno,
                {"error": codigo, "error_description": descricao, "state": state, "iss": endereco_base(request)},
            ),
            302,
        )

    if q.get("response_type") != "code":
        return erro("unsupported_response_type", "Use response_type=code.")
    desafio = q.get("code_challenge") or ""
    if q.get("code_challenge_method") != "S256" or not (43 <= len(desafio) <= 128):
        return erro("invalid_request", "PKCE com S256 é obrigatório.")
    if state is not None and len(state) > 500:
        return erro("invalid_request", "state longo demais.")

    pedido = PedidoAutorizacao(
        id=secrets.token_urlsafe(24),
        client_id=app.client_id,
        redirect_uri=retorno,
        state=state,
        code_challenge=desafio,
        expira_em=utcnow() + PEDIDO_DURACAO,
    )
    db.add(pedido)
    db.execute(delete(PedidoAutorizacao).where(PedidoAutorizacao.expira_em < utcnow()))
    db.commit()
    return RedirectResponse(f"/autorizar.html?pedido={pedido.id}", 302)


def _pedido_valido(db: Session, pedido_id: str) -> PedidoAutorizacao:
    pedido = db.get(PedidoAutorizacao, pedido_id)
    if pedido is None or _com_fuso(pedido.expira_em) < utcnow():
        raise HTTPException(404, "Este pedido de conexão expirou. Volte ao aplicativo de IA e conecte de novo.")
    return pedido


@router.get("/api/conector/pedidos/{pedido_id}", dependencies=[Depends(conector_ligado)])
def ver_pedido(pedido_id: str, ctx: Contexto = Depends(contexto), db: Session = Depends(get_db)):
    """What the "Permitir" page shows: which app, where it goes back to, and
    which client the connection will belong to."""
    pedido = _pedido_valido(db, pedido_id)
    if ctx.cliente is None:
        raise HTTPException(409, "Nenhum cliente cadastrado ainda.")
    clientes = None
    if ctx.is_admin_geral:
        clientes = [{"id": c.id, "nome": c.nome} for c in db.scalars(select(Cliente).order_by(Cliente.nome))]
    return {
        "app": pedido.app.nome,
        "destino": urlsplit(pedido.redirect_uri).netloc,
        "cliente": {"id": ctx.cliente.id, "nome": ctx.cliente.nome, "slug": ctx.cliente.slug},
        "clientes": clientes,
        "usuario": ctx.usuario.nome,
        "pode_cadastrar": ctx.pode_editar,
        "admin_geral": ctx.is_admin_geral,
    }


class Decisao(BaseModel):
    permitir: bool
    # Colmeia RPA admins choose which client the connection belongs to
    cliente_id: int | None = None


@router.post("/api/conector/pedidos/{pedido_id}", dependencies=[Depends(conector_ligado)])
def decidir_pedido(
    pedido_id: str,
    dados: Decisao,
    request: Request,
    ctx: Contexto = Depends(contexto),
    db: Session = Depends(get_db),
):
    """The person's answer. Returns the address to send the browser to (the
    app's callback, with the code or access_denied). The session cookie is
    SameSite=Lax, so another site can't post this on the person's behalf."""
    pedido = _pedido_valido(db, pedido_id)
    cliente = ctx.cliente
    if dados.cliente_id is not None and (cliente is None or dados.cliente_id != cliente.id):
        # only the Colmeia RPA team may pick another client; never a client user
        if not ctx.is_admin_geral:
            raise HTTPException(403, "Seu usuário só pode conectar a própria empresa.")
        cliente = db.get(Cliente, dados.cliente_id)
        if cliente is None:
            raise HTTPException(404, "Cliente não encontrado.")
    if cliente is None:
        raise HTTPException(409, "Nenhum cliente cadastrado ainda.")
    retorno, state, base = pedido.redirect_uri, pedido.state, endereco_base(request)
    if not dados.permitir:
        db.delete(pedido)
        db.commit()
        return {"url": _com_parametros(retorno, {"error": "access_denied", "state": state, "iss": base})}

    codigo = secrets.token_urlsafe(32)
    db.add(
        CodigoOAuth(
            code_hash=sha256(codigo),
            client_id=pedido.client_id,
            redirect_uri=retorno,
            code_challenge=pedido.code_challenge,
            usuario_id=ctx.usuario.id,
            cliente_id=cliente.id,
            expira_em=utcnow() + CODIGO_DURACAO,
        )
    )
    db.delete(pedido)
    db.execute(delete(CodigoOAuth).where(CodigoOAuth.expira_em < utcnow() - timedelta(days=1)))
    db.commit()
    registrar_acesso(db, ctx.usuario.id, "conector_ia", request)
    return {"url": _com_parametros(retorno, {"code": codigo, "state": state, "iss": base})}


# ---- tokens ---------------------------------------------------------------------


def _autenticar_app(db: Session, request: Request, form: dict) -> AppOAuth | None:
    """The app making a token request: public apps send only client_id,
    confidential ones also prove their secret (Basic header or form)."""
    client_id, segredo = form.get("client_id"), form.get("client_secret")
    cabecalho = request.headers.get("authorization") or ""
    if cabecalho.lower().startswith("basic "):
        try:
            par = base64.b64decode(cabecalho[6:].strip()).decode()
            from urllib.parse import unquote

            cid, _, sec = par.partition(":")
            client_id, segredo = unquote(cid), unquote(sec)
        except (ValueError, UnicodeDecodeError):
            return None
    app = app_do_client_id(db, client_id or "")
    if app is None:
        return None
    if app.client_id.startswith(PREFIXO_CIMD) and (segredo or cabecalho.lower().startswith("basic ")):
        return None  # a CIMD app is public: one that sends a secret is refused (invalid_client)
    if app.autenticacao != "none":
        if not segredo or not app.segredo_hash or not hmac.compare_digest(sha256(segredo), app.segredo_hash):
            return None
    return app


def _emitir(conexao: ConexaoIA) -> dict:
    """New access and refresh tokens for a connection (the refresh rotates)."""
    access, refresh = "cia_" + secrets.token_urlsafe(32), "cir_" + secrets.token_urlsafe(32)
    agora = utcnow()
    if conexao.access_hash and conexao.access_expira_em:
        conexao.access_anterior_hash = conexao.access_hash
        conexao.access_anterior_expira_em = min(_com_fuso(conexao.access_expira_em), agora + FOLGA_ROTACAO)
    conexao.access_hash = sha256(access)
    conexao.access_expira_em = agora + ACCESS_DURACAO
    conexao.refresh_hash = sha256(refresh)
    conexao.refresh_expira_em = agora + REFRESH_DURACAO
    return {
        "access_token": access,
        "token_type": "Bearer",
        "expires_in": int(ACCESS_DURACAO.total_seconds()),
        "refresh_token": refresh,
        "scope": ESCOPO,
    }


def _trocar_codigo(db: Session, request: Request, app: AppOAuth, form: dict):
    codigo = db.get(CodigoOAuth, sha256(form.get("code") or ""))
    if codigo is None or codigo.client_id != app.client_id:
        return _erro_oauth("invalid_grant", "Código inválido.")
    if (form.get("redirect_uri") or codigo.redirect_uri) != codigo.redirect_uri:
        return _erro_oauth("invalid_grant", "redirect_uri diferente do pedido.")
    # PKCE before anything else: someone who only saw the code (a log, a history) can neither use
    # it nor, by replaying it, end the connection it gave
    verificador = form.get("code_verifier") or ""
    if not (43 <= len(verificador) <= 128) or not hmac.compare_digest(
        _desafio_pkce(verificador), codigo.code_challenge
    ):
        return _erro_oauth("invalid_grant", "code_verifier inválido.")
    if codigo.usado_em is not None:
        # the code and its verifier used twice: someone else has both, so cut what it gave
        if codigo.conexao_id:
            conexao = db.get(ConexaoIA, codigo.conexao_id)
            if conexao is not None and conexao.revogada_em is None:
                conexao.revogada_em = utcnow()
                db.commit()
        return _erro_oauth("invalid_grant", "Código já usado.")
    if _com_fuso(codigo.expira_em) < utcnow():
        return _erro_oauth("invalid_grant", "Código expirado.")
    codigo.usado_em = utcnow()
    usuario = db.get(Usuario, codigo.usuario_id)
    if not usuario_pode_usar(usuario, codigo.cliente_id):
        db.commit()
        return _erro_oauth("invalid_grant", "Este usuário não tem mais acesso.")

    ip, navegador = dispositivo(request)
    conexao = ConexaoIA(
        cliente_id=codigo.cliente_id,
        usuario_id=codigo.usuario_id,
        client_id=app.client_id,
        nome_app=app.nome,
        ip=ip,
        navegador=navegador,
        usado_em=utcnow(),
        access_hash="",
        access_expira_em=utcnow(),
        refresh_hash="",
        refresh_expira_em=utcnow(),
    )
    resposta = _emitir(conexao)
    db.add(conexao)
    db.flush()
    codigo.conexao_id = conexao.id
    app.usado_em = utcnow()
    db.commit()
    return resposta


def _renovar(db: Session, app: AppOAuth, form: dict):
    hash_refresh = sha256(form.get("refresh_token") or "")
    conexao = db.scalar(select(ConexaoIA).where(ConexaoIA.refresh_hash == hash_refresh))
    repetido = False
    if conexao is None:
        antiga = db.scalar(select(ConexaoIA).where(ConexaoIA.refresh_anterior_hash == hash_refresh))
        if (
            antiga is not None
            and antiga.revogada_em is None
            and antiga.rotacionada_em is not None
            and utcnow() - _com_fuso(antiga.rotacionada_em) <= FOLGA_ROTACAO
        ):
            # the same refresh again right after rotating it, before the new access token was used:
            # the answer got lost and the app retried. Allowed once: the refresh the lost answer
            # carried becomes the "old" one, so whoever presents it later (the real app, if this
            # retry was a thief) ends the connection instead of being shut out without notice
            conexao, repetido = antiga, True
    if conexao is None:
        if antiga is not None and antiga.revogada_em is None:
            # an old refresh token presented again: it leaked; end the connection
            antiga.revogada_em = utcnow()
            db.commit()
        logging.getLogger("uvicorn.error").info(
            "conector: refresh recusado (%s)", "reuso de um refresh antigo, conexão encerrada" if antiga is not None else "desconhecido"
        )
        return _erro_oauth("invalid_grant", "Refresh token inválido.")
    if conexao.client_id != app.client_id or conexao.revogada_em is not None:
        return _erro_oauth("invalid_grant", "Conexão encerrada. Conecte de novo.")
    if _com_fuso(conexao.refresh_expira_em) < utcnow():
        return _erro_oauth("invalid_grant", "Conexão expirada. Conecte de novo.")
    if not usuario_pode_usar(db.get(Usuario, conexao.usuario_id), conexao.cliente_id):
        return _erro_oauth("invalid_grant", "Este usuário não tem mais acesso.")
    if repetido:
        conexao.refresh_anterior_hash = conexao.refresh_hash
        conexao.rotacionada_em = None  # no second retry
    else:
        conexao.refresh_anterior_hash = hash_refresh
        conexao.rotacionada_em = utcnow()
    resposta = _emitir(conexao)
    conexao.usado_em = utcnow()
    db.commit()
    return resposta


async def _formulario(request: Request) -> dict:
    corpo = (await request.body()).decode("utf-8", "replace")
    return {k: v[0] for k, v in parse_qs(corpo, keep_blank_values=True).items()}


@router.post("/oauth/token", dependencies=[Depends(conector_ligado)])
async def token(request: Request):
    form = await _formulario(request)

    def processar():
        with SessionLocal() as db:
            app = _autenticar_app(db, request, form)
            if app is None:
                return _erro_oauth("invalid_client", "Aplicativo não autenticado.", 401)
            tipo = form.get("grant_type")
            if tipo == "authorization_code":
                return _trocar_codigo(db, request, app, form)
            if tipo == "refresh_token":
                return _renovar(db, app, form)
            return _erro_oauth("unsupported_grant_type", "Use authorization_code ou refresh_token.")

    resultado = await run_in_threadpool(processar)
    if isinstance(resultado, JSONResponse):
        return resultado
    return JSONResponse(resultado, headers={"Cache-Control": "no-store", "Pragma": "no-cache"})


@router.post("/oauth/revogar", dependencies=[Depends(conector_ligado)])
async def revogar(request: Request):
    """RFC 7009: always 200, whether the token existed or not."""
    form = await _formulario(request)

    def processar():
        with SessionLocal() as db:
            app = _autenticar_app(db, request, form)
            hash_token = sha256(form.get("token") or "")
            conexao = db.scalar(
                select(ConexaoIA).where(or_(ConexaoIA.access_hash == hash_token, ConexaoIA.refresh_hash == hash_token))
            )
            if app is not None and conexao is not None and conexao.client_id == app.client_id:
                conexao.revogada_em = conexao.revogada_em or utcnow()
                db.commit()

    await run_in_threadpool(processar)
    return JSONResponse({}, headers={"Cache-Control": "no-store"})


# ---- connections (Administração > Claude e ChatGPT, Minha conta) ------------


def _conexao_json(c: ConexaoIA, ctx: Contexto) -> dict:
    from db import iso

    return {
        "id": c.id,
        "app": c.nome_app,
        "usuario": c.usuario.nome if c.usuario else None,
        "minha": c.usuario_id == ctx.usuario.id,
        "criada_em": iso(c.criada_em),
        "usado_em": iso(c.usado_em),
        "ip": c.ip,
        "navegador": c.navegador,
    }


def _conexoes_ativas(db: Session, cliente_id: int):
    agora = utcnow()
    return [
        c
        for c in db.scalars(
            select(ConexaoIA)
            .where(ConexaoIA.cliente_id == cliente_id, ConexaoIA.revogada_em.is_(None))
            .order_by(ConexaoIA.criada_em.desc())
        )
        if _com_fuso(c.refresh_expira_em) > agora
    ]


@router.get("/api/conector/conexoes", dependencies=[Depends(conector_ligado)])
def listar_conexoes(request: Request, ctx: Contexto = Depends(com_cliente), db: Session = Depends(get_db)):
    """Admins see every connection of their client; everyone else, their own.
    TVs are refused (they have no person behind them)."""
    if ctx.tela is not None:
        raise HTTPException(403, "Esta TV só exibe o escritório e o painel.")
    conexoes = _conexoes_ativas(db, ctx.cliente.id)
    if not ctx.pode_editar:
        conexoes = [c for c in conexoes if c.usuario_id == ctx.usuario.id]
    return {"endereco": f"{endereco_base(request)}/mcp", "conexoes": [_conexao_json(c, ctx) for c in conexoes]}


@router.delete("/api/conector/conexoes/{conexao_id}", dependencies=[Depends(conector_ligado)])
def desconectar(conexao_id: int, ctx: Contexto = Depends(com_cliente), db: Session = Depends(get_db)):
    """Ends a connection at once: its tokens stop working on the next call."""
    if ctx.tela is not None:
        raise HTTPException(403, "Esta TV só exibe o escritório e o painel.")
    conexao = db.get(ConexaoIA, conexao_id)
    if conexao is None or conexao.cliente_id != ctx.cliente.id or conexao.revogada_em is not None:
        raise HTTPException(404, "Conexão não encontrada.")
    if conexao.usuario_id != ctx.usuario.id and not ctx.pode_editar:
        raise HTTPException(403, "Só administradores desconectam a conexão de outra pessoa.")
    conexao.revogada_em = utcnow()
    db.commit()
    return {"ok": True}


def limpar_conector(db: Session) -> None:
    """Old OAuth leftovers: apps registered a day ago and never used, expired
    requests and codes, and connections ended (or expired) over 90 days ago."""
    agora = utcnow()
    db.execute(delete(PedidoAutorizacao).where(PedidoAutorizacao.expira_em < agora))
    db.execute(delete(CodigoOAuth).where(CodigoOAuth.expira_em < agora - timedelta(days=1)))
    db.execute(
        delete(AppOAuth).where(AppOAuth.usado_em.is_(None), AppOAuth.criado_em < agora - timedelta(days=1))
    )
    db.execute(
        delete(ConexaoIA).where(
            or_(
                ConexaoIA.revogada_em < agora - timedelta(days=90),
                ConexaoIA.refresh_expira_em < agora - timedelta(days=90),
            )
        )
    )
    db.commit()
