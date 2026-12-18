"""Passwords, sessions, API tokens, and the per-request client context.

The client a request may see is always derived on the server, from the
session (browser) or the API token (robots), never from a request parameter.
"""

import base64
import hashlib
import hmac
import math
import secrets
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta

from fastapi import Depends, HTTPException, Request
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

import config
from db import AcessoLogin, Cliente, ConexaoIA, Sessao, Tela, TokenApi, Usuario, get_db, utcnow

COOKIE_NAME = "sessao"

PERFIL_COLMEIA = "colmeia"
PERFIL_ADMIN = "admin"
PERFIL_VISUALIZADOR = "visualizador"
PERFIS_CLIENTE = (PERFIL_ADMIN, PERFIL_VISUALIZADOR)

# ---- passwords (scrypt, stdlib) -------------------------------------------

_SCRYPT = {"n": 2**14, "r": 8, "p": 1}


def hash_senha(senha: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(senha.encode(), salt=salt, dklen=32, **_SCRYPT)
    b64 = lambda b: base64.b64encode(b).decode()  # noqa: E731
    return f"scrypt${_SCRYPT['n']}${_SCRYPT['r']}${_SCRYPT['p']}${b64(salt)}${b64(digest)}"


def verificar_senha(senha: str, armazenado: str) -> bool:
    try:
        _, n, r, p, salt, digest = armazenado.split("$")
        calc = hashlib.scrypt(
            senha.encode(), salt=base64.b64decode(salt), dklen=32, n=int(n), r=int(r), p=int(p)
        )
        return hmac.compare_digest(calc, base64.b64decode(digest))
    except (ValueError, TypeError):
        return False


# used when the e-mail doesn't exist, so a login attempt takes the same time
_HASH_FALSO = hash_senha(secrets.token_urlsafe(16))


def sha256(valor: str) -> str:
    return hashlib.sha256(valor.encode()).hexdigest()


# ---- visitor IP --------------------------------------------------------------

CABECALHO_SEGREDO = "x-colmeia-origem"


def ip_cliente(request: Request) -> str:
    """The visitor's IP. Behind Swarm's ingress every request arrives from
    the same internal address, so the real IP comes from Cloudflare's
    CF-Connecting-IP, trusted only when the request also carries the secret
    Cloudflare adds (a direct hit on the server could forge the IP header)."""
    ip_cf = (request.headers.get("cf-connecting-ip") or "").strip()
    if ip_cf and veio_da_cloudflare(request):
        return ip_cf
    return request.client.host if request.client else "?"


def veio_da_cloudflare(request: Request) -> bool:
    """True when the request carries the secret Cloudflare adds, so its
    CF-* headers (IP, visitor location) can be trusted."""
    segredo = config.CLOUDFLARE_SEGREDO
    recebido = request.headers.get(CABECALHO_SEGREDO)
    return bool(segredo and recebido and hmac.compare_digest(recebido.encode(), segredo.encode()))


# ---- login throttling -----------------------------------------------------

# Two counters, both over the last 15 minutes:
# - per IP + e-mail ("ip|email"): 10 failures lock that pair out;
# - per account ("conta|email"), from any IP: after 5 failures each new
#   attempt must wait longer (2s, 4s, 8s... up to 60s). A distributed attack
#   slows down, but the owner is never locked out for long.
_FALHAS: dict[str, list[float]] = defaultdict(list)
MAX_FALHAS = 10
JANELA_FALHAS_S = 15 * 60
ATRASO_A_PARTIR_DE = 5
ATRASO_MAX_S = 60
_PODAR_ACIMA_DE = 10_000
_PODAR_A_CADA_S = 30  # a flood of keys with recent failures would make every prune walk them all
_MAX_CHAVES_FALHAS = 100_000
_podado_em = 0.0


def _recentes(chave: str) -> list[float]:
    agora = time.monotonic()
    falhas = [t for t in _FALHAS.get(chave, ()) if agora - t < JANELA_FALHAS_S]
    if falhas:
        _FALHAS[chave] = falhas
    else:
        _FALHAS.pop(chave, None)
    return falhas


def _podar() -> None:
    """Keeps the counters from growing without bound under many keys: at most once every
    _PODAR_A_CADA_S, and past _MAX_CHAVES_FALHAS keys with a single failure (far from any lock)
    are dropped."""
    global _podado_em
    agora = time.monotonic()
    if len(_FALHAS) <= _PODAR_ACIMA_DE or agora - _podado_em < _PODAR_A_CADA_S:
        return
    _podado_em = agora
    for chave in list(_FALHAS):
        _recentes(chave)
    if len(_FALHAS) > _MAX_CHAVES_FALHAS:
        for chave in [c for c, falhas in _FALHAS.items() if len(falhas) <= 1]:
            del _FALHAS[chave]


def login_bloqueado(chave: str, maximo: int = MAX_FALHAS) -> bool:
    return len(_recentes(chave)) >= maximo


def registrar_falha(chave: str) -> None:
    _podar()
    _FALHAS[chave].append(time.monotonic())


def limpar_falhas(chave: str) -> None:
    _FALHAS.pop(chave, None)


def chave_conta(email: str) -> str:
    return f"conta|{email}"


def checar_limites(request: Request, email: str) -> str:
    """Raises 429 while this IP + e-mail is locked out or the account must
    still wait. Returns the IP + e-mail key for registrar_falha."""
    chave = f"{ip_cliente(request)}|{email}"
    if login_bloqueado(chave):
        raise HTTPException(429, "Muitas tentativas. Aguarde alguns minutos.")
    espera = espera_da_conta(email)
    if espera:
        raise HTTPException(
            429,
            f"Muitas tentativas nesta conta. Aguarde {espera} segundos e tente de novo.",
            headers={"Retry-After": str(espera)},
        )
    return chave


def registrar_falha_login(chave: str, email: str) -> None:
    registrar_falha(chave)
    registrar_falha(chave_conta(email))


def reservar_tentativa(chave: str, email: str) -> float:
    """Counts an attempt as a failure before the (slow) password check, so
    requests sent at the same moment can't all pass checar_limites while the
    first ones are still being checked. A right password gives it back
    (devolver_tentativa)."""
    marca = time.monotonic()
    _podar()
    _FALHAS[chave].append(marca)
    _FALHAS[chave_conta(email)].append(marca)
    return marca


def devolver_tentativa(chave: str, email: str, marca: float) -> None:
    for k in (chave, chave_conta(email)):
        falhas = _FALHAS.get(k)
        if falhas and marca in falhas:
            falhas.remove(marca)
            if not falhas:
                _FALHAS.pop(k, None)


def conferir_senha_atual(request: Request, usuario: Usuario, senha: str) -> bool:
    """The current password asked again by a signed-in person (Minha conta,
    2FA): same limits as the login, on the same counters (429 while locked)."""
    email = usuario.email.strip().lower()
    chave = checar_limites(request, email)
    marca = reservar_tentativa(chave, email)
    ok = verificar_senha(senha, usuario.senha_hash)
    if ok:
        devolver_tentativa(chave, email, marca)
    return ok


def limpar_falhas_login(chave: str, email: str) -> None:
    limpar_falhas(chave)
    limpar_falhas(chave_conta(email))


def espera_da_conta(email: str) -> int:
    """Seconds this account must still wait before the next attempt."""
    falhas = _recentes(chave_conta(email))
    if len(falhas) < ATRASO_A_PARTIR_DE:
        return 0
    atraso = min(2 ** (len(falhas) - ATRASO_A_PARTIR_DE + 1), ATRASO_MAX_S)
    return max(0, math.ceil(falhas[-1] + atraso - time.monotonic()))


# ---- sessions -------------------------------------------------------------


def encerrar_acessos(db: Session, usuario_id: int, manter_sessao: str | None = None) -> None:
    """After the password or the 2FA changes: ends the person's sessions
    (but `manter_sessao`, a token hash) and revokes the AI apps they
    connected, so nothing opened with the old password keeps working.
    The caller commits."""
    sessoes = delete(Sessao).where(Sessao.usuario_id == usuario_id)
    if manter_sessao:
        sessoes = sessoes.where(Sessao.token_hash != manter_sessao)
    db.execute(sessoes)
    db.execute(
        update(ConexaoIA)
        .where(ConexaoIA.usuario_id == usuario_id, ConexaoIA.revogada_em.is_(None))
        .values(revogada_em=utcnow())
    )


# A Colmeia RPA admin (who sees every client) has shorter sessions: they
# end after 12 hours without use, and 7 days after the login at most.
ADMIN_INATIVIDADE = timedelta(hours=12)
ADMIN_DURACAO_MAX = timedelta(days=7)
# don't write the session on every request: extend it at most every 5 min
_ADMIN_RENOVAR_APOS = timedelta(minutes=5)


def _com_fuso(dt):
    """SQLite gives back naive datetimes; they are UTC."""
    return dt if dt.tzinfo else dt.replace(tzinfo=utcnow().tzinfo)


def _expiracao_admin(criada_em, agora):
    return min(agora + ADMIN_INATIVIDADE, criada_em + ADMIN_DURACAO_MAX)


def duracao_cookie_s(usuario: Usuario) -> int:
    if usuario.perfil == PERFIL_COLMEIA:
        return int(ADMIN_DURACAO_MAX.total_seconds())
    return config.SESSION_DAYS * 86400


# ---- login history ------------------------------------------------------------

RESULTADOS_ACESSO = frozenset({
    "sucesso",                # password (and code, for Colmeia RPA admins)
    "sucesso_recuperacao",    # signed in with a recovery code
    "senha_incorreta",
    "codigo_incorreto",
    "senha_alterada",
    "redefinicao_pedida",     # asked for a "forgot my password" link (recuperar_senha)
    "senha_redefinida",       # set a new password through that link
    "email_confirmado",       # opened the "confirme seu e-mail" link (verificar_email)
    "conta_criada",           # created the account through the self sign-up (cadastro)
    "email_nao_confirmado",   # right password, but the self sign-up e-mail isn't confirmed yet
    "2fa_ativada",
    "2fa_redefinida",         # by the user (new phone) or another admin
    "codigos_gerados",        # new recovery codes
    "conector_ia",            # allowed an AI app (Claude...) to connect (conector_oauth)
})


def dispositivo(request: Request | None) -> tuple[str | None, str | None]:
    """The visitor's IP and browser (User-Agent, cut to fit the column)."""
    if request is None:
        return None, None
    navegador = (request.headers.get("user-agent") or "").strip()[:300] or None
    return ip_cliente(request), navegador


def registrar_acesso(db: Session, usuario_id: int, resultado: str, request: Request | None) -> None:
    assert resultado in RESULTADOS_ACESSO, resultado
    ip, navegador = dispositivo(request)
    db.add(AcessoLogin(usuario_id=usuario_id, resultado=resultado, ip=ip, navegador=navegador))
    db.commit()


# ---- sessions (cont.) ---------------------------------------------------------

# "last used" is written at most every 5 minutes per session
_USO_ATUALIZAR_APOS = timedelta(minutes=5)


def criar_sessao(
    db: Session, usuario: Usuario, cliente_ativo_id: int | None, request: Request | None = None
) -> str:
    token = secrets.token_urlsafe(32)
    ip, navegador = dispositivo(request)
    agora = utcnow()
    if usuario.perfil == PERFIL_COLMEIA:
        expira_em = _expiracao_admin(agora, agora)
    else:
        expira_em = agora + timedelta(days=config.SESSION_DAYS)
    db.add(
        Sessao(
            token_hash=sha256(token),
            usuario_id=usuario.id,
            cliente_ativo_id=cliente_ativo_id,
            expira_em=expira_em,
            criada_em=agora,
            ip=ip,
            navegador=navegador,
            usado_em=agora,
        )
    )
    db.commit()
    return token


def _renovar_sessao_admin(db: Session, sessao: Sessao) -> None:
    """Slides a Colmeia RPA admin's session forward on use, never past its
    maximum length. Sessions from before this rule start counting now."""
    agora = utcnow()
    if sessao.criada_em is None:
        sessao.criada_em = agora
    nova = _expiracao_admin(_com_fuso(sessao.criada_em), agora)
    atual = _com_fuso(sessao.expira_em)
    if atual > nova or nova - atual >= _ADMIN_RENOVAR_APOS:
        sessao.expira_em = nova
        db.commit()


def definir_cookie(response, token: str, max_age: int | None = None) -> None:
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=max_age or config.SESSION_DAYS * 86400,
        httponly=True,
        samesite="lax",
        secure=config.COOKIE_SECURE,
        path="/",
    )


# ---- API tokens -----------------------------------------------------------


def gerar_token_api() -> tuple[str, str, str]:
    """Returns (token shown once to the user, its hash, display prefix)."""
    token = "crpa_" + secrets.token_urlsafe(32)
    return token, sha256(token), token[:10]


def cliente_do_token(db: Session, token: str | None) -> TokenApi | None:
    if not token:
        return None
    registro = db.scalar(select(TokenApi).where(TokenApi.token_hash == sha256(token.strip())))
    if registro is None or registro.revogado_em is not None:
        return None
    return registro


# ---- which client a request belongs to ------------------------------------


def _subdominio(host: str | None) -> str | None:
    """'demo.seudominio.com.br:443' -> 'demo'; '' for the bare domain;
    None for any other host."""
    if not host:
        return None
    host = host.split(":")[0].strip().lower()
    if host == config.BASE_DOMAIN:
        return ""
    sufixo = "." + config.BASE_DOMAIN
    if host.endswith(sufixo):
        sub = host[: -len(sufixo)]
        if sub and "." not in sub:
            return sub
    return None


def slug_do_host(host: str | None) -> str | None:
    """'demo.seudominio.com.br:443' -> 'demo' (with BASE_DOMAIN
    'seudominio.com.br'). The bare domain and app.<BASE_DOMAIN> are the
    Colmeia RPA area (None). SINGLE_TENANT installs always return it."""
    if config.SINGLE_TENANT:
        return config.SINGLE_TENANT
    sub = _subdominio(host)
    if not sub or sub in (config.APP_SUBDOMAIN, "www"):
        return None
    return sub


def site_do_host(host: str | None) -> str | None:
    """'landing' for the bare domain, 'www' for www.<BASE_DOMAIN>, None for
    the system itself (app., clients, other hosts, SINGLE_TENANT)."""
    if config.SINGLE_TENANT:
        return None
    sub = _subdominio(host)
    if sub == "":
        return "landing"
    if sub == "www":
        return "www"
    return None


def endereco(request_scheme: str, host: str | None, sub: str) -> str:
    """Absolute address of <sub>.<BASE_DOMAIN>, keeping the scheme and the
    port of the current request (http://demo.localhost:8000 locally)."""
    porta = ""
    if host and ":" in host:
        # only a real port: the Host header comes from the visitor, and
        # anything else (":1@evil.example") would send e-mailed links away
        numero = host.rsplit(":", 1)[1]
        if numero.isascii() and numero.isdigit() and len(numero) <= 5:
            porta = ":" + numero
    nome = f"{sub}.{config.BASE_DOMAIN}" if sub else config.BASE_DOMAIN
    return f"{request_scheme}://{nome}{porta}"


@dataclass
class UsuarioDaTela:
    """Stands in for the user on a paired TV's requests: a viewer with no
    account (no password, no sessions, no id)."""

    nome: str
    cliente_id: int
    id: None = None
    email: str = ""
    perfil: str = PERFIL_VISUALIZADOR
    senha_fraca: bool = False
    email_verificado_em: None = None


@dataclass
class Contexto:
    usuario: Usuario | UsuarioDaTela
    sessao: Sessao | None
    cliente: Cliente | None
    # Colmeia RPA admins on the bare domain can switch between clients
    pode_trocar_cliente: bool
    # a paired TV (telas.py) instead of a person
    tela: Tela | None = None

    @property
    def pode_editar(self) -> bool:
        return self.usuario.perfil in (PERFIL_COLMEIA, PERFIL_ADMIN)

    @property
    def is_admin_geral(self) -> bool:
        return self.usuario.perfil == PERFIL_COLMEIA


class AcessoNegado(Exception):
    def __init__(self, status: int, detalhe: str):
        self.status = status
        self.detalhe = detalhe


def resolver_contexto(db: Session, token: str | None, host: str | None, renovar_admin: bool = True) -> Contexto:
    """Shared by HTTP routes and the WebSocket. Raises AcessoNegado. renovar_admin=False (the
    WebSocket's periodic re-check) doesn't slide a Colmeia RPA admin's session: an open tab
    alone mustn't keep it alive past 12 h unused."""
    if not token:
        raise AcessoNegado(401, "Faça login para continuar.")
    sessao = db.get(Sessao, sha256(token))
    if sessao is None:
        tela = db.scalar(select(Tela).where(Tela.token_hash == sha256(token)))
        if tela is not None:
            return _contexto_da_tela(db, tela, host)
        raise AcessoNegado(401, "Sessão expirada. Faça login novamente.")
    if _com_fuso(sessao.expira_em) < utcnow():
        db.delete(sessao)
        db.commit()
        raise AcessoNegado(401, "Sessão expirada. Faça login novamente.")

    usuario = sessao.usuario
    if usuario.perfil == PERFIL_COLMEIA:
        # two-step verification is mandatory here: a session from before it
        # was set up (or after a reset) ends, and the login asks to set it up
        if not usuario.totp_segredo:
            db.delete(sessao)
            db.commit()
            raise AcessoNegado(401, "Configure a verificação em duas etapas para continuar.")
        if renovar_admin:
            _renovar_sessao_admin(db, sessao)
        if _com_fuso(sessao.expira_em) <= utcnow():
            db.delete(sessao)
            db.commit()
            raise AcessoNegado(401, "Sessão expirada. Faça login novamente.")
    agora = utcnow()
    if sessao.usado_em is None or agora - _com_fuso(sessao.usado_em) >= _USO_ATUALIZAR_APOS:
        sessao.usado_em = agora
        db.commit()
    slug = slug_do_host(host)

    if slug:
        cliente = db.scalar(select(Cliente).where(Cliente.slug == slug))
        if cliente is None:
            raise AcessoNegado(404, "Cliente não encontrado.")
        if usuario.perfil != PERFIL_COLMEIA and usuario.cliente_id != cliente.id:
            raise AcessoNegado(403, "Seu usuário não tem acesso a este cliente.")
        return Contexto(usuario, sessao, cliente, pode_trocar_cliente=False)

    if usuario.perfil == PERFIL_COLMEIA:
        cliente = db.get(Cliente, sessao.cliente_ativo_id) if sessao.cliente_ativo_id else None
        if cliente is None:
            cliente = db.scalar(select(Cliente).order_by(Cliente.nome).limit(1))
            if cliente is not None:
                sessao.cliente_ativo_id = cliente.id
                db.commit()
        return Contexto(usuario, sessao, cliente, pode_trocar_cliente=True)

    return Contexto(usuario, sessao, usuario.cliente, pode_trocar_cliente=False)


# a paired TV stays connected while in use: each use pushes the end this far
TELA_DURACAO = timedelta(days=90)


def _contexto_da_tela(db: Session, tela: Tela, host: str | None) -> Contexto:
    """A paired TV sees only its own client, on that client's address."""
    agora = utcnow()
    if _com_fuso(tela.expira_em) < agora:
        db.delete(tela)
        db.commit()
        raise AcessoNegado(401, "Esta TV foi desconectada. Conecte-a de novo.")
    slug = slug_do_host(host)
    if slug and slug != tela.cliente.slug:
        raise AcessoNegado(403, "Esta TV não tem acesso a este cliente.")
    if tela.usado_em is None or agora - _com_fuso(tela.usado_em) >= _USO_ATUALIZAR_APOS:
        tela.usado_em = agora
        tela.expira_em = agora + TELA_DURACAO
        db.commit()
    return Contexto(
        UsuarioDaTela(nome=tela.nome, cliente_id=tela.cliente_id), None, tela.cliente, pode_trocar_cliente=False, tela=tela
    )


# ---- FastAPI dependencies -------------------------------------------------


def contexto_ou_tela(request: Request, db: Session = Depends(get_db)) -> Contexto:
    """A signed-in person or a paired TV (routes that only show the office
    and the dashboard)."""
    try:
        return resolver_contexto(db, request.cookies.get(COOKIE_NAME), request.headers.get("host"))
    except AcessoNegado as e:
        raise HTTPException(e.status, e.detalhe) from None


def contexto(ctx: Contexto = Depends(contexto_ou_tela)) -> Contexto:
    """A signed-in person: account and admin routes are closed to TVs."""
    if ctx.tela is not None:
        raise HTTPException(403, "Esta TV só exibe o escritório e o painel.")
    return ctx


def com_cliente(ctx: Contexto = Depends(contexto_ou_tela)) -> Contexto:
    if ctx.cliente is None:
        raise HTTPException(409, "Nenhum cliente cadastrado ainda.")
    return ctx


def admin_do_cliente(ctx: Contexto = Depends(com_cliente)) -> Contexto:
    if not ctx.pode_editar:
        raise HTTPException(403, "Seu perfil só permite visualizar.")
    return ctx


def admin_geral(ctx: Contexto = Depends(contexto)) -> Contexto:
    if not ctx.is_admin_geral:
        raise HTTPException(403, "Apenas administradores Colmeia RPA.")
    return ctx
