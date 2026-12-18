"""Monitor de Robôs RPA: multi-client backend.

Run locally:   uvicorn main:app --reload   (from the backend folder)
Then open:     http://localhost:8000 (landing page), http://app.localhost:8000
               (Colmeia RPA team) or http://demo.localhost:8000 (a client)
"""

import asyncio
import mimetypes
from contextlib import asynccontextmanager, suppress

from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import MutableHeaders

# the slim Python image doesn't know .webp (nor .woff2): without this, the
# site's pictures went out as application/octet-stream
mimetypes.add_type("image/webp", ".webp")
mimetypes.add_type("font/woff2", ".woff2")

import agenda_artigos
import config
import senhas
from auth import endereco, site_do_host
from api_admin import router as admin_router
from api_auth import router as auth_router
from api_dois_fatores import router as dois_fatores_router
from api_escritorio import router as escritorio_router
from api_metricas import router as metricas_router
from clima import router as clima_router
from api_skill import router as skill_router
from api_telas import limpar_pareamentos
from api_telas import router as telas_router
from conector_mcp import fechar_execucoes_vencidas
from conector_mcp import router as conector_mcp_router
from conector_oauth import limpar_conector
from conector_oauth import router as conector_oauth_router
from db import SessionLocal, criar_tabelas
from planos import criar_planos_iniciais, plano_gratis
import primeiros_passos
from planos import router as planos_router
from realtime import hub
from recuperar_senha import router as recuperar_senha_router
from verificar_email import router as verificar_email_router
from cadastro import router as cadastro_router
from resumo_semanal import router as resumo_router
import alertas_erro
import resumo_semanal
from servicos import gravar_barrados_pendentes, limpar_acessos_antigos, limpar_eventos_antigos, preparar_banco
from simulator import rodar_simulador

LIMPEZA_INTERVALO_S = 6 * 3600


async def limpeza_periodica() -> None:
    """Deletes events older than each client's retention period, login
    history older than 90 days, expired sessions, TVs and TV pairings."""
    while True:
        try:
            def limpar():
                with SessionLocal() as db:
                    limpar_acessos_antigos(db)
                    limpar_pareamentos(db)
                    limpar_conector(db)
                    return limpar_eventos_antigos(db)

            removidos = await asyncio.to_thread(limpar)
            if removidos:
                print(f"[monitor] {removidos} eventos antigos removidos.")
        except Exception as e:
            print(f"[monitor] erro na limpeza: {e}")
        await asyncio.sleep(LIMPEZA_INTERVALO_S)


async def exemplos_periodicos() -> None:
    """Every few seconds, moves the example robots of new accounts someone
    is watching (primeiros_passos.passo)."""
    while True:
        await asyncio.sleep(3)
        try:
            await asyncio.to_thread(primeiros_passos.passo)
        except Exception as e:
            print(f"[monitor] erro no robô de exemplo: {e}")


async def resumos_periodicos() -> None:
    """Every 10 minutes, sends a few of the pending weekly summaries
    (resumo_semanal.rodada: Monday 8:00 to Wednesday, a daily cap)."""
    while True:
        await asyncio.sleep(600)
        try:
            await asyncio.to_thread(resumo_semanal.rodar)
        except Exception as e:
            print(f"[monitor] erro no resumo semanal: {e}")


async def alertas_periodicos() -> None:
    """Every 15 seconds, e-mails the due robot error alerts
    (alertas_erro.rodada: the first error of a robot, then hourly summaries)."""
    while True:
        await asyncio.sleep(alertas_erro.INTERVALO_S)
        try:
            await asyncio.to_thread(alertas_erro.rodar)
        except Exception as e:
            print(f"[monitor] erro nos alertas de robô: {e}")


async def execucoes_ia_periodicas() -> None:
    """Every minute, closes AI runs past their robot's time limit
    (conector_mcp.fechar_execucoes_vencidas)."""
    def fechar():
        with SessionLocal() as db:
            return fechar_execucoes_vencidas(db)

    while True:
        await asyncio.sleep(60)
        try:
            fechadas = await asyncio.to_thread(fechar)
            if fechadas:
                print(f"[monitor] {fechadas} execuções de IA encerradas pelo tempo limite.")
        except Exception as e:
            print(f"[monitor] erro ao encerrar execuções de IA: {e}")


async def barrados_periodicos() -> None:
    """Writes, every minute, the events refused for going over the limit
    (limites.py) that are still only counted in memory."""
    def gravar():
        with SessionLocal() as db:
            gravar_barrados_pendentes(db)

    while True:
        await asyncio.sleep(60)
        try:
            await asyncio.to_thread(gravar)
        except Exception as e:
            print(f"[monitor] erro ao gravar eventos recusados: {e}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    criar_tabelas()
    with SessionLocal() as db:
        preparar_banco(db)
        criar_planos_iniciais(db)
        if config.CADASTRO_ABERTO:
            plano_gratis(db)
        primeiros_passos.carregar(db)
    senhas.carregar_lista()
    hub.vincular(asyncio.get_running_loop())

    tarefas = [
        asyncio.create_task(limpeza_periodica()),
        asyncio.create_task(barrados_periodicos()),
        asyncio.create_task(execucoes_ia_periodicas()),
        asyncio.create_task(exemplos_periodicos()),
        asyncio.create_task(resumos_periodicos()),
        asyncio.create_task(alertas_periodicos()),
    ]
    if config.SIMULADOR:
        print(f"[monitor] Simulador ligado ({config.SIMULADOR}).")
        tarefas.append(asyncio.create_task(rodar_simulador()))
    yield
    for t in tarefas:
        t.cancel()
    for t in tarefas:
        with suppress(asyncio.CancelledError):
            await t


app = FastAPI(title="Monitor de Robôs RPA", lifespan=lifespan)

app.include_router(auth_router)
app.include_router(recuperar_senha_router)
app.include_router(verificar_email_router)
app.include_router(cadastro_router)
app.include_router(resumo_router)
app.include_router(dois_fatores_router)
app.include_router(escritorio_router)
app.include_router(admin_router)
app.include_router(metricas_router)
app.include_router(skill_router)
app.include_router(telas_router)
app.include_router(conector_oauth_router)
app.include_router(conector_mcp_router)
app.include_router(planos_router)
app.include_router(clima_router)


@app.get("/api/saude")
def saude():
    return {"ok": True}


def _arquivo_em(pasta: Path, caminho: str) -> Path | None:
    """The file a URL path points to inside `pasta`, never outside it."""
    alvo = (pasta / caminho.lstrip("/")).resolve()
    if alvo.is_dir():
        alvo = alvo / "index.html"
    raiz = pasta.resolve()
    if raiz not in alvo.parents or not alvo.is_file():
        return None
    return alvo


# Landing files every address serves: the legal pages (linked from the login
# screen) and what they and the cookie notice need. The site is optional
# (the Community copy has no landing/): missing files just 404, and the
# login hides the legal links (api_auth.marca "paginas_legais").
LANDING_EM_TODO_ENDERECO = {
    "/privacidade.html",
    "/termos.html",
    "/landing.css",
    "/aviso-cookies.js",
    "/gtm.js",
}

# System files (frontend/) the landing also uses: the office's images, the
# pixel font and the password meter (the sign-up form)
SISTEMA_NO_SITE = ("/fonts/jersey-10.woff2", "/senha-forca.js")


# landing text files that may carry scheduled articles' blocks
_TEXTO_DA_AGENDA = {".html": "text/html", ".xml": "application/xml", ".txt": "text/plain"}


def _resposta_arquivo(arquivo: Path, request) -> Response:
    tipo = _TEXTO_DA_AGENDA.get(arquivo.suffix)
    if tipo and arquivo.is_relative_to(config.LANDING_DIR.resolve()):
        texto = arquivo.read_text(encoding="utf-8")
        if "<!-- agenda:" in texto:
            # changes by itself when an article's time comes: never cached
            return Response(
                agenda_artigos.filtrar(texto),
                media_type=f"{tipo}; charset=utf-8",
                headers={"Cache-Control": "no-cache"},
            )
    resposta = FileResponse(arquivo)
    if arquivo.suffix == ".html":
        resposta.headers["Cache-Control"] = "no-cache"
    elif "v" in request.query_params:
        # versioned (?v=N, bumped on every change): browsers and Cloudflare
        # may keep it for a year
        resposta.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return resposta


def _resposta_do_site(request: Request, site: str | None) -> Response | None:
    """The bare domain is the landing page and www redirects to it. The
    system's pages opened there (login, office, admin) move to
    app.<BASE_DOMAIN>, the Colmeia RPA team's address. /api works on every
    address, so the landing can use the public endpoints. None = let the app
    answer."""
    caminho = request.url.path
    if caminho.startswith("/api/"):
        return None
    if site is None:
        if caminho in LANDING_EM_TODO_ENDERECO:
            arquivo = _arquivo_em(config.LANDING_DIR, caminho)
            if arquivo is not None:
                return _resposta_arquivo(arquivo, request)
        return None

    host = request.headers.get("host")
    destino_query = f"?{request.url.query}" if request.url.query else ""
    if site == "www":
        url = endereco(request.url.scheme, host, "") + caminho + destino_query
        return RedirectResponse(url, status_code=301)

    # a scheduled article doesn't exist until its time (agenda_artigos), and
    # the sign-up page only while it is open (cadastro.py)
    escondido = agenda_artigos.artigo_escondido(caminho) or (
        not config.CADASTRO_ABERTO and (caminho == "/cadastro" or caminho.startswith("/cadastro/"))
    )
    arquivo = None if escondido else _arquivo_em(config.LANDING_DIR, caminho)
    # the landing reuses the office's images (logo, robots), font and meter
    if arquivo is None and (caminho.startswith("/assets/") or caminho in SISTEMA_NO_SITE):
        arquivo = _arquivo_em(config.FRONTEND_DIR, caminho)
    if arquivo is not None:
        return _resposta_arquivo(arquivo, request)
    url = endereco(request.url.scheme, host, config.APP_SUBDOMAIN) + caminho + destino_query
    return RedirectResponse(url, status_code=302)


def _cabecalhos_de_seguranca(site: str | None) -> list[tuple[str, str]]:
    """Security headers on every response. Pages may only be framed by the
    same address (the dashboard's Mix view frames the office)."""
    cabecalhos = [
        ("X-Content-Type-Options", "nosniff"),
        ("X-Frame-Options", "SAMEORIGIN"),
        ("Content-Security-Policy", "frame-ancestors 'self'"),
        ("Referrer-Policy", "strict-origin-when-cross-origin"),
        ("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()"),
    ]
    if config.COOKIE_SECURE:
        # HTTPS only, on this domain and every subdomain, for a year
        cabecalhos.append(("Strict-Transport-Security", "max-age=31536000; includeSubDomains"))
    # only the landing (bare domain) belongs in search results: the login and
    # the clients' addresses (which carry the client's name) stay out
    if site != "landing":
        cabecalhos.append(("X-Robots-Tag", "noindex, nofollow"))
    return cabecalhos


# The AI connector's server-to-server routes are also called from the AI app's
# page in the browser (claude.ai checks the login setup there), which needs
# CORS. Bearer tokens only, never cookies, so any origin may call them.
CAMINHOS_CORS = ("/mcp", "/oauth/token", "/oauth/registrar", "/oauth/revogar")
CABECALHOS_CORS = [
    ("Access-Control-Allow-Origin", "*"),
    ("Access-Control-Expose-Headers", "WWW-Authenticate, Mcp-Session-Id, Mcp-Protocol-Version"),
]
CABECALHOS_PREFLIGHT = [
    ("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS"),
    ("Access-Control-Allow-Headers", "Authorization, Content-Type, Accept, Mcp-Protocol-Version, Mcp-Session-Id, Last-Event-ID"),
    ("Access-Control-Max-Age", "86400"),
]


def _com_cors(caminho: str) -> bool:
    return config.CONECTOR_IA and (caminho in CAMINHOS_CORS or caminho.startswith("/.well-known/oauth-"))


# the biggest legitimate body is a logo (512 KB as base64 in JSON, ~700 KB); anything past this
# is refused before a route reads it into memory
MAX_CORPO_BYTES = 2 * 1024 * 1024


class _CorpoGrande(Exception):
    pass


def _resposta_corpo_grande() -> Response:
    return JSONResponse({"detail": "Requisição grande demais."}, status_code=413)


class Borda:
    """What every HTTP request goes through before the routes: which site the
    address is (landing, www, system), the security headers, and no-cache on
    pages. A plain ASGI middleware: Starlette's @app.middleware("http") costs
    a few milliseconds of CPU per request, which mattered on POST /api/eventos
    (robots' events; the server has one CPU)."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        site = site_do_host(request.headers.get("host"))
        seguranca = _cabecalhos_de_seguranca(site)
        if _com_cors(scope["path"]):
            seguranca = seguranca + CABECALHOS_CORS
            if scope["method"] == "OPTIONS":
                # the browser's preflight: answered here, the routes don't take OPTIONS
                await Response(status_code=204, headers=dict(seguranca + CABECALHOS_PREFLIGHT))(scope, receive, send)
                return

        async def com_seguranca(mensagem) -> None:
            if mensagem["type"] == "http.response.start":
                cabecalhos = MutableHeaders(scope=mensagem)
                for nome, valor in seguranca:
                    cabecalhos.setdefault(nome, valor)
            await send(mensagem)

        resposta = _resposta_do_site(request, site)
        if resposta is not None:
            await resposta(scope, receive, com_seguranca)
            return

        if scope["method"] in ("POST", "PUT", "PATCH", "DELETE"):
            tamanho = request.headers.get("content-length")
            if tamanho is not None and (not tamanho.isdigit() or int(tamanho) > MAX_CORPO_BYTES):
                await _resposta_corpo_grande()(scope, receive, com_seguranca)
                return
            if tamanho is None:
                # no declared size (chunked): count while it arrives
                recebido = 0
                receber_original = receive

                async def receive():
                    nonlocal recebido
                    mensagem = await receber_original()
                    if mensagem["type"] == "http.request":
                        recebido += len(mensagem.get("body", b""))
                        if recebido > MAX_CORPO_BYTES:
                            raise _CorpoGrande()
                    return mensagem

        # Pages are revalidated on every visit, so after an update the browser
        # picks up the new ?v= of each script and stylesheet instead of running
        # a cached page that still points at the old ones. Scripts, styles and
        # images stay cacheable (their ?v= changes when they do).
        caminho = scope["path"]
        pagina = caminho.endswith(".html") or caminho.endswith("/")

        async def enviar(mensagem) -> None:
            if pagina and mensagem["type"] == "http.response.start":
                MutableHeaders(scope=mensagem)["Cache-Control"] = "no-cache"
            await com_seguranca(mensagem)

        respondeu = False

        async def enviar_marcando(mensagem) -> None:
            nonlocal respondeu
            if mensagem["type"] == "http.response.start":
                respondeu = True
            await enviar(mensagem)

        try:
            await self.app(scope, receive, enviar_marcando)
        except _CorpoGrande:
            if not respondeu:
                await _resposta_corpo_grande()(scope, receive, com_seguranca)


app.add_middleware(Borda)


# The office, login and admin pages. Mounted last so /api routes win.
app.mount("/", StaticFiles(directory=config.FRONTEND_DIR, html=True), name="frontend")
