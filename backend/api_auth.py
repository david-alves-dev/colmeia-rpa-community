"""Login, logout, current user, client switching, and public branding."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

import cadastro
import config
import dois_fatores
import emails
import senhas
from auth import (
    _HASH_FALSO,
    COOKIE_NAME,
    PERFIL_ADMIN,
    PERFIL_COLMEIA,
    TELA_DURACAO,
    Contexto,
    checar_limites,
    conferir_senha_atual,
    devolver_tentativa,
    encerrar_acessos,
    reservar_tentativa,
    contexto,
    contexto_ou_tela,
    criar_sessao,
    definir_cookie,
    duracao_cookie_s,
    endereco,
    hash_senha,
    ip_cliente,
    limpar_falhas_login,
    login_bloqueado,
    registrar_acesso,
    registrar_falha,
    sha256,
    slug_do_host,
    verificar_senha,
)
from db import AcessoLogin, Cliente, Sessao, Usuario, get_db

router = APIRouter(prefix="/api")

MARCA_PADRAO = {"slug": None, "nome": "Colmeia RPA", "cor": "#e5a82e", "logo_url": None}


def marca(cliente: Cliente | None) -> dict:
    if cliente is None:
        return dict(MARCA_PADRAO)
    return {
        "slug": cliente.slug,
        "nome": cliente.nome,
        "cor": cliente.cor,
        "logo_url": f"/api/publico/clientes/{cliente.slug}/logo?v={cliente.logo_versao}" if cliente.logo else None,
    }


@router.get("/publico/marca")
def marca_publica(request: Request, db: Session = Depends(get_db)):
    """Branding for the login page, based on the address it was opened at."""
    slug = slug_do_host(request.headers.get("host"))
    cliente = db.scalar(select(Cliente).where(Cliente.slug == slug)) if slug else None
    # "Esqueci minha senha" only shows when e-mails can go out (emails.py);
    # the legal links and the cookie notice only when the site is there
    # (landing/ is optional: the Community copy has none)
    return marca(cliente) | {"recuperar_senha": emails.ativo(), "paginas_legais": paginas_legais()}


def paginas_legais() -> bool:
    return (config.LANDING_DIR / "termos.html").is_file()


@router.get("/publico/clientes/{slug}/logo")
def logo_publico(slug: str, db: Session = Depends(get_db)):
    cliente = db.scalar(select(Cliente).where(Cliente.slug == slug))
    if cliente is None or not cliente.logo:
        raise HTTPException(404, "Sem logo.")
    return Response(
        cliente.logo,
        media_type=cliente.logo_tipo or "image/png",
        headers={"Cache-Control": "public, max-age=86400", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/publico/sdk/painel_robos.py")
def baixar_sdk():
    """The Python helper robots use to report their runs."""
    arquivo = config.BACKEND_DIR.parent / "sdk" / "painel_robos.py"
    if not arquivo.exists():
        raise HTTPException(404, "Arquivo não encontrado.")
    return FileResponse(arquivo, media_type="text/x-python", filename="painel_robos.py")


@router.get("/publico/sdk/painel_robos.ps1")
def baixar_sdk_powershell():
    """The PowerShell script Power Automate Desktop and UiPath robots call."""
    arquivo = config.BACKEND_DIR.parent / "sdk" / "painel_robos.ps1"
    if not arquivo.exists():
        raise HTTPException(404, "Arquivo não encontrado.")
    return FileResponse(arquivo, media_type="text/plain; charset=utf-8", filename="painel_robos.ps1")


class Entrada(BaseModel):
    email: str = Field(min_length=3, max_length=200)


# lookups per address in 15 minutes (a whole office may share one IP)
MAX_ENTRADAS = 30


@router.post("/publico/entrar")
def entrar(dados: Entrada, request: Request, db: Session = Depends(get_db)):
    """First step of the login at app.<BASE_DOMAIN>: people from a client go
    on to that client's own address to type the password there; the Colmeia
    RPA team, and unknown e-mails, stay here (same answer for both)."""
    chave = f"entrar|{ip_cliente(request)}"
    if login_bloqueado(chave, MAX_ENTRADAS):
        raise HTTPException(429, "Muitas tentativas. Aguarde alguns minutos.")
    registrar_falha(chave)

    email = dados.email.strip().lower()
    usuario = db.scalar(select(Usuario).where(func.lower(Usuario.email) == email))
    if config.SINGLE_TENANT or usuario is None or usuario.perfil == PERFIL_COLMEIA or usuario.cliente is None:
        return {"destino": "aqui"}
    base = endereco(request.url.scheme, request.headers.get("host"), usuario.cliente.slug)
    return {"destino": "cliente", "url": f"{base}/login.html"}


EMAIL_NAO_CONFIRMADO = "Confirme seu e-mail para entrar: abra o link que enviamos para a sua caixa de entrada."


class Login(BaseModel):
    email: str = Field(min_length=3, max_length=200)
    senha: str = Field(min_length=1, max_length=200)


@router.post("/auth/login")
def login(dados: Login, request: Request, response: Response, db: Session = Depends(get_db)):
    email = dados.email.strip().lower()
    chave = checar_limites(request, email)
    # counted before the slow check: parallel attempts can't slip past the limits
    marca = reservar_tentativa(chave, email)

    usuario = db.scalar(select(Usuario).where(func.lower(Usuario.email) == email))
    senha_ok = verificar_senha(dados.senha, usuario.senha_hash if usuario else _HASH_FALSO)
    if usuario is None or not senha_ok:
        if usuario is not None:
            registrar_acesso(db, usuario.id, "senha_incorreta", request)
        raise HTTPException(401, "E-mail ou senha incorretos.")
    devolver_tentativa(chave, email, marca)

    slug = slug_do_host(request.headers.get("host"))
    cliente_host = db.scalar(select(Cliente).where(Cliente.slug == slug)) if slug else None
    if slug and cliente_host is None:
        raise HTTPException(404, "Cliente não encontrado.")
    if cliente_host and usuario.perfil != PERFIL_COLMEIA and usuario.cliente_id != cliente_host.id:
        registrar_falha(chave)
        raise HTTPException(403, "Seu usuário não tem acesso a este cliente.")

    # self sign-up accounts (cadastro.py) open only after the e-mail is confirmed
    if usuario.cliente and usuario.cliente.origem == "cadastro" and usuario.email_verificado_em is None:
        registrar_acesso(db, usuario.id, "email_nao_confirmado", request)
        raise HTTPException(403, EMAIL_NAO_CONFIRMADO)

    cliente_ativo_id = cliente_host.id if cliente_host else usuario.cliente_id
    _avaliar_senha(db, usuario, dados.senha)
    if usuario.perfil == PERFIL_COLMEIA:
        # password is right; the session only comes after the 6-digit code
        # (the failure counters are cleared only then)
        desafio = dois_fatores.criar_desafio(usuario.id, cliente_ativo_id, chave)
        etapa = "codigo" if usuario.totp_segredo else "configurar"
        return {"ok": False, "etapa": etapa, "desafio": desafio}

    limpar_falhas_login(chave, email)
    registrar_acesso(db, usuario.id, "sucesso", request)
    token = criar_sessao(db, usuario, cliente_ativo_id, request)
    definir_cookie(response, token, duracao_cookie_s(usuario))
    return {"ok": True}


def _avaliar_senha(db: Session, usuario: Usuario, senha: str) -> None:
    """Remembers whether the password still meets the current rules, so the
    admin page can ask for a new one (rules can get stricter over time)."""
    palavras = (usuario.cliente.nome, usuario.cliente.slug) if usuario.cliente else ()
    fraca = senhas.problema_da_senha(senha, usuario.perfil, usuario.email, palavras) is not None
    if usuario.senha_fraca != fraca:
        usuario.senha_fraca = fraca
        db.commit()


@router.post("/auth/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    token = request.cookies.get(COOKIE_NAME)
    if token:
        sessao = db.get(Sessao, sha256(token))
        if sessao:
            db.delete(sessao)
            db.commit()
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"ok": True}


@router.get("/auth/me")
def me(request: Request, response: Response, ctx: Contexto = Depends(contexto_ou_tela), db: Session = Depends(get_db)):
    if ctx.tela is not None:
        # a TV in use stays connected: its cookie moves forward with it
        definir_cookie(response, request.cookies.get(COOKIE_NAME), int(TELA_DURACAO.total_seconds()))
    clientes = []
    if ctx.pode_trocar_cliente:
        clientes = [{"id": c.id, "nome": c.nome} for c in db.scalars(select(Cliente).order_by(Cliente.nome))]
    return {
        "usuario": {
            "id": ctx.usuario.id,
            "nome": ctx.usuario.nome,
            "email": ctx.usuario.email,
            "perfil": ctx.usuario.perfil,
            "email_verificado": ctx.usuario.email_verificado_em is not None,
            # weekly savings e-mail (resumo_semanal.py); client admins only
            "resumo_semanal": getattr(ctx.usuario, "resumo_semanal", None) is not False,
            # new sign-up notice (aviso_cadastro.py); Colmeia RPA team only
            "aviso_cadastro": getattr(ctx.usuario, "aviso_cadastro", None) is not False,
            # robot error e-mail (alertas_erro.py); client admins only
            "alerta_erro": getattr(ctx.usuario, "alerta_erro", None) is not False,
            # consent to commercial contact (cadastro.py); null = not offered
            # (only people of self sign-up clients, never a TV)
            "contato_comercial": (
                {
                    "aceito": ctx.usuario.contato_comercial_em is not None,
                    "texto": cadastro.TEXTOS_CONTATO[cadastro.VERSAO_CONTATO_MINHA_CONTA],
                    "whatsapp": ctx.usuario.whatsapp,
                }
                if ctx.tela is None and cadastro.pode_contato_comercial(ctx.usuario)
                else None
            ),
        },
        # e-mail is on (Resend): "Reenviar e-mail" in Minha conta
        "emails": emails.ativo(),
        # the support button's WhatsApp (config.SUPORTE_WHATSAPP; "" = no button)
        "suporte_whatsapp": config.SUPORTE_WHATSAPP,
        # a self sign-up account before its first real robot event: the
        # admin opens the first-robot guide (primeiros_passos.py)
        "primeiros_passos": bool(
            ctx.cliente and ctx.cliente.origem == "cadastro" and ctx.cliente.primeiro_evento_em is None
        ),
        "senha_fraca": bool(ctx.usuario.senha_fraca),
        "senha_minimo": senhas.minimo_para(ctx.usuario.perfil),
        "cliente": marca(ctx.cliente) | {"id": ctx.cliente.id, "retencao_dias": ctx.cliente.retencao_dias} if ctx.cliente else None,
        "pode_editar": ctx.pode_editar,
        "pode_trocar_cliente": ctx.pode_trocar_cliente,
        "clientes": clientes,
        "tela": {"id": ctx.tela.id, "nome": ctx.tela.nome, "visualizacao": ctx.tela.visualizacao} if ctx.tela else None,
        # the AI connector is switched on (Administração > Claude e ChatGPT)
        "conector_ia": config.CONECTOR_IA,
    }


class TrocaCliente(BaseModel):
    cliente_id: int


@router.post("/auth/cliente-ativo")
def trocar_cliente(dados: TrocaCliente, ctx: Contexto = Depends(contexto), db: Session = Depends(get_db)):
    if not ctx.pode_trocar_cliente:
        raise HTTPException(403, "Troca de cliente não permitida aqui.")
    if db.get(Cliente, dados.cliente_id) is None:
        raise HTTPException(404, "Cliente não encontrado.")
    ctx.sessao.cliente_ativo_id = dados.cliente_id
    db.commit()
    return {"ok": True}


class TrocaSenha(BaseModel):
    senha_atual: str
    senha_nova: str = Field(min_length=8, max_length=200)


@router.post("/auth/senha")
def trocar_senha(
    dados: TrocaSenha, request: Request, ctx: Contexto = Depends(contexto), db: Session = Depends(get_db)
):
    if not conferir_senha_atual(request, ctx.usuario, dados.senha_atual):
        raise HTTPException(400, "Senha atual incorreta.")
    if dados.senha_nova == dados.senha_atual:
        raise HTTPException(400, "A nova senha precisa ser diferente da atual.")
    cliente = ctx.usuario.cliente
    palavras = (cliente.nome, cliente.slug) if cliente else ()
    aviso = senhas.exigir(dados.senha_nova, ctx.usuario.perfil, ctx.usuario.email, palavras)
    ctx.usuario.senha_hash = hash_senha(dados.senha_nova)
    ctx.usuario.senha_fraca = aviso is not None
    # sign out every other session of this user and disconnect their AI apps
    encerrar_acessos(db, ctx.usuario.id, manter_sessao=ctx.sessao.token_hash)
    db.commit()
    registrar_acesso(db, ctx.usuario.id, "senha_alterada", request)
    return {"ok": True, "aviso_senha": aviso}


# the strength meter under every password field (landing/senha-forca.js)
# asks here while the person types: public (sign-up, new password link),
# reads nothing from the database, never logs the password
MAX_AVALIACOES_IP = 300  # per 15 min (auth.JANELA_FALHAS_S)


class PedidoAvaliacao(BaseModel):
    senha: str = Field(max_length=200)
    email: str = Field(default="", max_length=200)
    palavras: list[str] = Field(default_factory=list, max_length=4)
    equipe: bool = False


@router.post("/publico/senha/avaliar")
def avaliar_senha(dados: PedidoAvaliacao, request: Request):
    chave = f"senha-avaliar|{ip_cliente(request)}"
    if login_bloqueado(chave, MAX_AVALIACOES_IP):
        raise HTTPException(429, "Muitas verificações seguidas. Aguarde alguns minutos.")
    registrar_falha(chave)
    perfil = PERFIL_COLMEIA if dados.equipe else PERFIL_ADMIN
    palavras = tuple(p[:120] for p in dados.palavras)
    resultado = senhas.avaliar(dados.senha, perfil, dados.email, palavras)
    return {"bloqueio": resultado.bloqueio, "aviso": resultado.aviso}


# ---- Minha conta: login history and active sessions ---------------------------

HISTORICO_MAX = 50
# public id of a session: a prefix of its hash (the cookie itself never leaves)
ID_SESSAO_TAMANHO = 16


def _iso(dt) -> str | None:
    if dt is None:
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).isoformat()


@router.get("/auth/acessos")
def meus_acessos(ctx: Contexto = Depends(contexto), db: Session = Depends(get_db)):
    """The user's own latest logins and security changes."""
    acessos = db.scalars(
        select(AcessoLogin)
        .where(AcessoLogin.usuario_id == ctx.usuario.id)
        .order_by(AcessoLogin.criado_em.desc(), AcessoLogin.id.desc())
        .limit(HISTORICO_MAX)
    )
    return [
        {"quando": _iso(a.criado_em), "resultado": a.resultado, "ip": a.ip, "navegador": a.navegador}
        for a in acessos
    ]


@router.get("/auth/sessoes")
def minhas_sessoes(ctx: Contexto = Depends(contexto), db: Session = Depends(get_db)):
    agora = datetime.now(timezone.utc)
    sessoes = db.scalars(select(Sessao).where(Sessao.usuario_id == ctx.usuario.id))
    ativas = [s for s in sessoes if (s.expira_em if s.expira_em.tzinfo else s.expira_em.replace(tzinfo=timezone.utc)) > agora]
    ativas.sort(key=lambda s: _iso(s.usado_em or s.criada_em) or "", reverse=True)
    return [
        {
            "id": s.token_hash[:ID_SESSAO_TAMANHO],
            "atual": s.token_hash == ctx.sessao.token_hash,
            "ip": s.ip,
            "navegador": s.navegador,
            "criada_em": _iso(s.criada_em),
            "usado_em": _iso(s.usado_em),
        }
        for s in ativas
    ]


@router.delete("/auth/sessoes/{sessao_id}")
def encerrar_sessao(sessao_id: str, ctx: Contexto = Depends(contexto), db: Session = Depends(get_db)):
    if len(sessao_id) != ID_SESSAO_TAMANHO or any(c not in "0123456789abcdef" for c in sessao_id):
        raise HTTPException(404, "Sessão não encontrada.")
    sessao = db.scalar(
        select(Sessao).where(Sessao.usuario_id == ctx.usuario.id, Sessao.token_hash.startswith(sessao_id))
    )
    if sessao is None:
        raise HTTPException(404, "Sessão não encontrada.")
    if sessao.token_hash == ctx.sessao.token_hash:
        raise HTTPException(400, "Esta é a sessão que você está usando. Para sair, use Sair.")
    db.delete(sessao)
    db.commit()
    return {"ok": True}


@router.post("/auth/sessoes/encerrar-outras")
def encerrar_outras(ctx: Contexto = Depends(contexto), db: Session = Depends(get_db)):
    res = db.execute(
        delete(Sessao).where(Sessao.usuario_id == ctx.usuario.id, Sessao.token_hash != ctx.sessao.token_hash)
    )
    db.commit()
    return {"encerradas": res.rowcount or 0}
