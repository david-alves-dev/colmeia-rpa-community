"""Administration: API tokens and users (per client), and clients
themselves (Colmeia RPA only)."""

import base64
import binascii
import re
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

import cadastro
import config
import senhas
from auth import (
    PERFIL_COLMEIA,
    Contexto,
    admin_do_cliente,
    admin_geral,
    encerrar_acessos,
    gerar_token_api,
    hash_senha,
)
from api_auth import marca
from db import Cliente, Evento, Plano, Robo, TokenApi, Usuario, get_db, iso, utcnow
from limites import LIMITE_MIN_MAXIMO, LIMITE_MIN_MINIMO, LIMITE_PADRAO_MIN, limitador
from planos import ROBOS_ADICIONAIS_MAX, uso_do_plano
from realtime import hub
from servicos import AGUARDANDO_PRIMEIRO_EVENTO, SLUG_RE, avisar_cadastro, aviso_limite
from verificar_email import enviar_confirmacao

router = APIRouter(prefix="/api")

# ---- API tokens (client admins and Colmeia RPA) ------------------------------


def token_json(t: TokenApi) -> dict:
    return {
        "id": t.id,
        "nome": t.nome,
        "prefixo": t.prefixo,
        "criado_em": iso(t.criado_em),
        "ultimo_uso_em": iso(t.ultimo_uso_em),
    }


@router.get("/tokens")
def listar_tokens(ctx: Contexto = Depends(admin_do_cliente), db: Session = Depends(get_db)):
    tokens = db.scalars(
        select(TokenApi)
        .where(TokenApi.cliente_id == ctx.cliente.id, TokenApi.revogado_em.is_(None))
        .order_by(TokenApi.id)
    )
    return [token_json(t) for t in tokens]


class NovoToken(BaseModel):
    nome: str = Field(min_length=1, max_length=80)


@router.post("/tokens", status_code=201)
def criar_token(dados: NovoToken, ctx: Contexto = Depends(admin_do_cliente), db: Session = Depends(get_db)):
    token, token_hash, prefixo = gerar_token_api()
    registro = TokenApi(cliente_id=ctx.cliente.id, nome=dados.nome.strip(), token_hash=token_hash, prefixo=prefixo)
    db.add(registro)
    db.commit()
    # the full token is only ever returned here
    return token_json(registro) | {"token": token}


@router.delete("/tokens/{token_id}")
def revogar_token(token_id: int, ctx: Contexto = Depends(admin_do_cliente), db: Session = Depends(get_db)):
    registro = db.get(TokenApi, token_id)
    if registro is None or registro.cliente_id != ctx.cliente.id or registro.revogado_em:
        raise HTTPException(404, "Token não encontrado.")
    registro.revogado_em = utcnow()
    db.commit()
    limitador.esquecer_token(registro.token_hash)  # robots using it stop at once
    return {"ok": True}


# ---- users of the current client ------------------------------------------


def usuario_json(u: Usuario) -> dict:
    return {
        "id": u.id,
        "nome": u.nome,
        "email": u.email,
        "perfil": u.perfil,
        "criado_em": iso(u.criado_em),
        "dois_fatores": bool(u.totp_segredo),
        "email_verificado": u.email_verificado_em is not None,
    }


@router.get("/usuarios")
def listar_usuarios(ctx: Contexto = Depends(admin_do_cliente), db: Session = Depends(get_db)):
    usuarios = db.scalars(select(Usuario).where(Usuario.cliente_id == ctx.cliente.id).order_by(Usuario.nome))
    return [usuario_json(u) for u in usuarios]


def exigir_senha_valida(senha: str, perfil: str, email: str, cliente: Cliente | None = None) -> str | None:
    """400 if the password is refused; else its warning (None when strong)."""
    palavras = (cliente.nome, cliente.slug) if cliente else ()
    return senhas.exigir(senha, perfil, email, palavras)


EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class NovoUsuario(BaseModel):
    nome: str = Field(min_length=1, max_length=120)
    email: str = Field(min_length=3, max_length=200)
    perfil: Literal["admin", "visualizador"]
    senha: str = Field(min_length=8, max_length=200)


@router.post("/usuarios", status_code=201)
def criar_usuario(
    dados: NovoUsuario,
    request: Request,
    tarefas: BackgroundTasks,
    ctx: Contexto = Depends(admin_do_cliente),
    db: Session = Depends(get_db),
):
    email = dados.email.strip().lower()
    if not EMAIL_RE.match(email):
        raise HTTPException(400, "E-mail inválido.")
    if db.scalar(select(Usuario.id).where(func.lower(Usuario.email) == email)):
        raise HTTPException(400, "Já existe um usuário com esse e-mail.")
    aviso = exigir_senha_valida(dados.senha, dados.perfil, email, ctx.cliente)
    u = Usuario(
        nome=dados.nome.strip(),
        email=email,
        perfil=dados.perfil,
        senha_hash=hash_senha(dados.senha),
        cliente_id=ctx.cliente.id,
        senha_fraca=aviso is not None,
    )
    db.add(u)
    db.commit()
    enviar_confirmacao(db, request, tarefas, u)
    return {**usuario_json(u), "aviso_senha": aviso}


def usuario_do_cliente(db: Session, ctx: Contexto, usuario_id: int) -> Usuario:
    u = db.get(Usuario, usuario_id)
    if u is None or u.cliente_id != ctx.cliente.id:
        raise HTTPException(404, "Usuário não encontrado.")
    return u


class EdicaoUsuario(BaseModel):
    perfil: Literal["admin", "visualizador"] | None = None
    senha: str | None = Field(default=None, min_length=8, max_length=200)


@router.put("/usuarios/{usuario_id}")
def editar_usuario(
    usuario_id: int, dados: EdicaoUsuario, ctx: Contexto = Depends(admin_do_cliente), db: Session = Depends(get_db)
):
    u = usuario_do_cliente(db, ctx, usuario_id)
    if dados.perfil:
        if u.id == ctx.usuario.id and dados.perfil != u.perfil:
            raise HTTPException(400, "Você não pode alterar o próprio perfil.")
        u.perfil = dados.perfil
    aviso = None
    if dados.senha:
        aviso = exigir_senha_valida(dados.senha, u.perfil, u.email, ctx.cliente)
        u.senha_hash = hash_senha(dados.senha)
        u.senha_fraca = aviso is not None
        encerrar_acessos(db, u.id)
    db.commit()
    return {**usuario_json(u), "aviso_senha": aviso}


@router.delete("/usuarios/{usuario_id}")
def excluir_usuario(usuario_id: int, ctx: Contexto = Depends(admin_do_cliente), db: Session = Depends(get_db)):
    u = usuario_do_cliente(db, ctx, usuario_id)
    if u.id == ctx.usuario.id:
        raise HTTPException(400, "Você não pode excluir o próprio usuário.")
    db.delete(u)
    db.commit()
    return {"ok": True}


# ---- clients (Colmeia RPA only) ----------------------------------------------

COR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
LOGO_MAX_BYTES = 512 * 1024
# SVG is left out on purpose: it can carry scripts
LOGO_TIPOS = {"image/png", "image/jpeg", "image/webp"}


def cliente_json(db: Session, c: Cliente) -> dict:
    robos = db.scalar(select(func.count(Robo.id)).where(Robo.cliente_id == c.id))
    usuarios = db.scalar(select(func.count(Usuario.id)).where(Usuario.cliente_id == c.id))
    # events refused for going over the limit, in the last day (limites.py)
    recusados = sum(
        aviso["recusados"]
        for r in db.scalars(select(Robo).where(Robo.cliente_id == c.id, Robo.limite_barrado_em.is_not(None)))
        if (aviso := aviso_limite(r))
    )
    return marca(c) | {
        "id": c.id,
        "retencao_dias": c.retencao_dias,
        "limite_eventos_min": c.limite_eventos_min,
        "limite_padrao_min": LIMITE_PADRAO_MIN,
        "eventos_recusados_24h": recusados,
        "robos": robos,
        "usuarios": usuarios,
        "plano_id": c.plano_id,
        "uso_plano": uso_do_plano(db, c),
        # host the client's people open (the page adds scheme and port)
        "endereco": f"{c.slug}.{config.BASE_DOMAIN}",
        # self sign-up: priority level, tag and contact (Colmeia RPA team only)
        "cadastro": cadastro.resumo_do_cadastro(db, c),
    }


@router.get("/admin/clientes")
def listar_clientes(_: Contexto = Depends(admin_geral), db: Session = Depends(get_db)):
    """Level 1 first, then 2 and 3 (newest sign-up first in each), then the
    clients without a level, by name."""
    clientes = [cliente_json(db, c) for c in db.scalars(select(Cliente).order_by(Cliente.nome))]
    nivel = lambda c: (c["cadastro"] or {}).get("nivel") or 9  # noqa: E731
    # two stable sorts: newest first (ISO dates sort as text), then by level
    clientes.sort(key=lambda c: (c["cadastro"] or {}).get("cadastrado_em") or "" if nivel(c) != 9 else "", reverse=True)
    clientes.sort(key=nivel)
    return clientes


class NovoCliente(BaseModel):
    slug: str = Field(min_length=3, max_length=40)
    nome: str = Field(min_length=1, max_length=120)
    cor: str = "#e5a82e"
    retencao_dias: int = Field(default=30, ge=1, le=3650)


@router.post("/admin/clientes", status_code=201)
def criar_cliente(dados: NovoCliente, _: Contexto = Depends(admin_geral), db: Session = Depends(get_db)):
    slug = dados.slug.strip().lower()
    if not SLUG_RE.match(slug):
        raise HTTPException(400, "Endereço inválido: use letras minúsculas, números e hífen (3 a 40).")
    if slug in config.SLUGS_RESERVADOS:
        raise HTTPException(400, "Esse endereço é reservado pelo sistema. Escolha outro.")
    if not COR_RE.match(dados.cor):
        raise HTTPException(400, "Cor inválida (use o formato #RRGGBB).")
    if db.scalar(select(Cliente.id).where(Cliente.slug == slug)):
        raise HTTPException(400, "Já existe um cliente com esse endereço.")
    c = Cliente(slug=slug, nome=dados.nome.strip(), cor=dados.cor.lower(), retencao_dias=dados.retencao_dias)
    db.add(c)
    db.commit()
    return cliente_json(db, c)


class EdicaoCliente(BaseModel):
    nome: str | None = Field(default=None, min_length=1, max_length=120)
    cor: str | None = None
    retencao_dias: int | None = Field(default=None, ge=1, le=3650)
    # events per minute; null = back to the default
    limite_eventos_min: int | None = None
    # null = no plan (no robot limit)
    plano_id: int | None = None
    robos_adicionais: int | None = Field(default=None, ge=0, le=ROBOS_ADICIONAIS_MAX)


@router.put("/admin/clientes/{cliente_id}")
def editar_cliente(
    cliente_id: int, dados: EdicaoCliente, _: Contexto = Depends(admin_geral), db: Session = Depends(get_db)
):
    c = db.get(Cliente, cliente_id)
    if c is None:
        raise HTTPException(404, "Cliente não encontrado.")
    if dados.cor is not None:
        if not COR_RE.match(dados.cor):
            raise HTTPException(400, "Cor inválida (use o formato #RRGGBB).")
        c.cor = dados.cor.lower()
    if dados.nome is not None:
        c.nome = dados.nome.strip() or c.nome
    if dados.retencao_dias is not None:
        c.retencao_dias = dados.retencao_dias
    if "limite_eventos_min" in dados.model_fields_set:
        limite = dados.limite_eventos_min
        if limite is not None and not LIMITE_MIN_MINIMO <= limite <= LIMITE_MIN_MAXIMO:
            raise HTTPException(
                400, f"O limite de eventos deve ficar entre {LIMITE_MIN_MINIMO} e {LIMITE_MIN_MAXIMO:,} por minuto.".replace(",", ".")
            )
        c.limite_eventos_min = None if limite == LIMITE_PADRAO_MIN else limite
    if "plano_id" in dados.model_fields_set and dados.plano_id != c.plano_id:
        if dados.plano_id is not None:
            plano = db.get(Plano, dados.plano_id)
            if plano is None:
                raise HTTPException(400, "Plano não encontrado.")
            if not plano.ativo:
                raise HTTPException(400, "Esse plano está desativado. Ative-o em Planos antes de usá-lo.")
        c.plano_id = dados.plano_id
    if "robos_adicionais" in dados.model_fields_set:
        c.robos_adicionais = dados.robos_adicionais or None
    db.commit()
    limitador.esquecer_cliente(c.id)  # the new limit applies right away
    avisar_cadastro(c.id)  # open screens pick up the new name/color
    return cliente_json(db, c)


class Logo(BaseModel):
    # data URL as produced by FileReader.readAsDataURL
    data_url: str = Field(max_length=LOGO_MAX_BYTES * 2)


@router.put("/admin/clientes/{cliente_id}/logo")
def enviar_logo(cliente_id: int, dados: Logo, _: Contexto = Depends(admin_geral), db: Session = Depends(get_db)):
    c = db.get(Cliente, cliente_id)
    if c is None:
        raise HTTPException(404, "Cliente não encontrado.")
    m = re.match(r"^data:([\w/+.-]+);base64,(.+)$", dados.data_url, re.S)
    if not m or m.group(1) not in LOGO_TIPOS:
        raise HTTPException(400, "Envie uma imagem PNG, JPG ou WEBP.")
    try:
        conteudo = base64.b64decode(m.group(2), validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(400, "Imagem inválida.") from None
    if len(conteudo) > LOGO_MAX_BYTES:
        raise HTTPException(400, "A imagem deve ter no máximo 512 KB.")
    c.logo, c.logo_tipo, c.logo_versao = conteudo, m.group(1), c.logo_versao + 1
    db.commit()
    avisar_cadastro(c.id)
    return cliente_json(db, c)


@router.delete("/admin/clientes/{cliente_id}/logo")
def remover_logo(cliente_id: int, _: Contexto = Depends(admin_geral), db: Session = Depends(get_db)):
    c = db.get(Cliente, cliente_id)
    if c is None:
        raise HTTPException(404, "Cliente não encontrado.")
    c.logo, c.logo_tipo, c.logo_versao = None, None, c.logo_versao + 1
    db.commit()
    avisar_cadastro(c.id)
    return cliente_json(db, c)


@router.get("/admin/clientes/{cliente_id}/exclusao")
def resumo_exclusao(cliente_id: int, _: Contexto = Depends(admin_geral), db: Session = Depends(get_db)):
    """What deleting this company takes with it (the confirmation modal)."""
    c = db.get(Cliente, cliente_id)
    if c is None:
        raise HTTPException(404, "Cliente não encontrado.")
    return {
        "slug": c.slug,
        "usuarios": db.scalar(select(func.count(Usuario.id)).where(Usuario.cliente_id == c.id)),
        "robos": db.scalar(select(func.count(Robo.id)).where(Robo.cliente_id == c.id)),
        "eventos": db.scalar(select(func.count(Evento.id)).where(Evento.cliente_id == c.id)),
    }


class ExclusaoCliente(BaseModel):
    # the client's address, typed by hand: no slip of a click (or a stray
    # API call) deletes a company
    confirmacao: str = Field(max_length=60)


@router.delete("/admin/clientes/{cliente_id}")
def excluir_cliente(
    cliente_id: int, dados: ExclusaoCliente, ctx: Contexto = Depends(admin_geral), db: Session = Depends(get_db)
):
    """Deletes a company and everything it owns, for good (the database
    cascades to every client-owned table; the daily backup is the safety
    net). What the app keeps in memory about it goes too."""
    c = db.get(Cliente, cliente_id)
    if c is None:
        raise HTTPException(404, "Cliente não encontrado.")
    if dados.confirmacao.strip().lower() != c.slug:
        raise HTTPException(400, f"Para excluir, digite o endereço da empresa: {c.slug}.")
    # robots' tokens are trusted from memory for a few minutes: read them
    # before the rows go, so the old ones are refused right away
    hashes = list(db.scalars(select(TokenApi.token_hash).where(TokenApi.cliente_id == c.id)))
    nome, slug = c.nome, c.slug
    db.delete(c)
    db.commit()
    for h in hashes:
        limitador.esquecer_token(h)
    limitador.esquecer_cliente(cliente_id)
    AGUARDANDO_PRIMEIRO_EVENTO.discard(cliente_id)
    hub.encerrar(cliente_id)
    print(f"[admin] cliente excluído: {nome} ({slug}, id {cliente_id}) por {ctx.usuario.email}")
    return {"ok": True}


# ---- Colmeia RPA administrators ----------------------------------------------


@router.get("/admin/equipe")
def listar_equipe(_: Contexto = Depends(admin_geral), db: Session = Depends(get_db)):
    usuarios = db.scalars(select(Usuario).where(Usuario.perfil == PERFIL_COLMEIA).order_by(Usuario.nome))
    return [usuario_json(u) for u in usuarios]


class NovoAdminGeral(BaseModel):
    nome: str = Field(min_length=1, max_length=120)
    email: str = Field(min_length=3, max_length=200)
    senha: str = Field(min_length=8, max_length=200)


@router.post("/admin/equipe", status_code=201)
def criar_admin_geral(
    dados: NovoAdminGeral,
    request: Request,
    tarefas: BackgroundTasks,
    _: Contexto = Depends(admin_geral),
    db: Session = Depends(get_db),
):
    email = dados.email.strip().lower()
    if not EMAIL_RE.match(email):
        raise HTTPException(400, "E-mail inválido.")
    if db.scalar(select(Usuario.id).where(func.lower(Usuario.email) == email)):
        raise HTTPException(400, "Já existe um usuário com esse e-mail.")
    exigir_senha_valida(dados.senha, PERFIL_COLMEIA, email)
    u = Usuario(nome=dados.nome.strip(), email=email, perfil=PERFIL_COLMEIA, senha_hash=hash_senha(dados.senha))
    db.add(u)
    db.commit()
    enviar_confirmacao(db, request, tarefas, u)
    return usuario_json(u)


@router.delete("/admin/equipe/{usuario_id}")
def excluir_admin_geral(usuario_id: int, ctx: Contexto = Depends(admin_geral), db: Session = Depends(get_db)):
    u = db.get(Usuario, usuario_id)
    if u is None or u.perfil != PERFIL_COLMEIA:
        raise HTTPException(404, "Usuário não encontrado.")
    if u.id == ctx.usuario.id:
        raise HTTPException(400, "Você não pode excluir o próprio usuário.")
    db.delete(u)
    db.commit()
    return {"ok": True}
