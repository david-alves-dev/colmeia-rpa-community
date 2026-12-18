"""Two-step verification: the login's code step, the first setup, and the
account and team actions. Mandatory for Colmeia RPA admins."""

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

import dois_fatores
from auth import (
    COOKIE_NAME,
    PERFIL_COLMEIA,
    Contexto,
    admin_geral,
    checar_limites,
    contexto,
    conferir_senha_atual,
    encerrar_acessos,
    criar_sessao,
    definir_cookie,
    duracao_cookie_s,
    limpar_falhas_login,
    registrar_acesso,
    registrar_falha_login,
)
from db import CodigoRecuperacao, Usuario, get_db, utcnow

router = APIRouter(prefix="/api")

DESAFIO_INVALIDO = "O tempo para digitar o código acabou. Entre de novo com e-mail e senha."


def _salvar_codigos_recuperacao(db: Session, usuario: Usuario) -> list[str]:
    db.execute(delete(CodigoRecuperacao).where(CodigoRecuperacao.usuario_id == usuario.id))
    codigos = dois_fatores.gerar_codigos_recuperacao()
    for c in codigos:
        db.add(CodigoRecuperacao(usuario_id=usuario.id, codigo_hash=dois_fatores.hash_codigo_recuperacao(c)))
    return codigos


def _codigos_restantes(db: Session, usuario: Usuario) -> int:
    return db.scalar(
        select(func.count(CodigoRecuperacao.id)).where(
            CodigoRecuperacao.usuario_id == usuario.id, CodigoRecuperacao.usado_em.is_(None)
        )
    )


def _desligar(db: Session, usuario: Usuario) -> None:
    """Clears the user's 2FA and ends every session: the next login asks to
    set it up again."""
    usuario.totp_segredo = None
    usuario.totp_ultimo_passo = None
    db.execute(delete(CodigoRecuperacao).where(CodigoRecuperacao.usuario_id == usuario.id))
    encerrar_acessos(db, usuario.id)
    dois_fatores.encerrar_desafios_do_usuario(usuario.id)


def _desafio_e_usuario(db: Session, token: str) -> tuple[dois_fatores.Desafio, Usuario]:
    desafio = dois_fatores.obter_desafio(token)
    usuario = db.get(Usuario, desafio.usuario_id) if desafio else None
    if desafio is None or usuario is None:
        raise HTTPException(401, DESAFIO_INVALIDO)
    return desafio, usuario


def _abrir_sessao(
    db: Session, request: Request, response: Response, token: str, desafio, usuario: Usuario, resultado: str
) -> None:
    dois_fatores.encerrar_desafio(token)
    limpar_falhas_login(desafio.chave_ip, usuario.email.lower())
    registrar_acesso(db, usuario.id, resultado, request)
    sessao = criar_sessao(db, usuario, desafio.cliente_ativo_id, request)
    definir_cookie(response, sessao, duracao_cookie_s(usuario))


# ---- login: first setup -----------------------------------------------------------


class DesafioIn(BaseModel):
    desafio: str = Field(min_length=10, max_length=200)


@router.post("/auth/2fa/configurar")
def configurar(dados: DesafioIn, db: Session = Depends(get_db)):
    """First login (or after a reset): a new secret to scan. It is only
    saved once a code from the app confirms it."""
    desafio, usuario = _desafio_e_usuario(db, dados.desafio)
    if usuario.totp_segredo:
        raise HTTPException(400, "A verificação em duas etapas já está configurada.")
    if desafio.segredo_novo is None:
        desafio.segredo_novo = dois_fatores.gerar_segredo()
    uri = dois_fatores.uri_otpauth(desafio.segredo_novo, usuario.email)
    return {"segredo": desafio.segredo_novo, "qr": dois_fatores.qr_code(uri), "email": usuario.email}


class CodigoIn(BaseModel):
    desafio: str = Field(min_length=10, max_length=200)
    codigo: str = Field(min_length=1, max_length=40)


@router.post("/auth/2fa/confirmar")
def confirmar(dados: CodigoIn, request: Request, response: Response, db: Session = Depends(get_db)):
    desafio, usuario = _desafio_e_usuario(db, dados.desafio)
    email = usuario.email.lower()
    checar_limites(request, email)
    if usuario.totp_segredo or desafio.segredo_novo is None:
        raise HTTPException(400, "Leia o QR code antes de digitar o código.")
    passo = dois_fatores.verificar_totp(desafio.segredo_novo, dados.codigo, None)
    if passo is None:
        dois_fatores.registrar_erro(dados.desafio)
        registrar_falha_login(desafio.chave_ip, email)
        registrar_acesso(db, usuario.id, "codigo_incorreto", request)
        raise HTTPException(401, "Código incorreto. Confira o horário do celular e tente o código atual.")

    usuario.totp_segredo = desafio.segredo_novo
    usuario.totp_ultimo_passo = passo
    codigos = _salvar_codigos_recuperacao(db, usuario)
    db.commit()
    registrar_acesso(db, usuario.id, "2fa_ativada", request)
    _abrir_sessao(db, request, response, dados.desafio, desafio, usuario, "sucesso")
    return {"ok": True, "codigos_recuperacao": codigos}


# ---- login: code step -------------------------------------------------------------


@router.post("/auth/2fa/verificar")
def verificar(dados: CodigoIn, request: Request, response: Response, db: Session = Depends(get_db)):
    """The 6-digit code from the app, or a single-use recovery code."""
    desafio, usuario = _desafio_e_usuario(db, dados.desafio)
    email = usuario.email.lower()
    checar_limites(request, email)
    if not usuario.totp_segredo:
        raise HTTPException(400, "Configure a verificação em duas etapas primeiro.")

    passo = dois_fatores.verificar_totp(usuario.totp_segredo, dados.codigo, usuario.totp_ultimo_passo)
    usou_recuperacao = False
    if passo is not None:
        usuario.totp_ultimo_passo = passo
    else:
        recuperacao = db.scalar(
            select(CodigoRecuperacao).where(
                CodigoRecuperacao.usuario_id == usuario.id,
                CodigoRecuperacao.codigo_hash == dois_fatores.hash_codigo_recuperacao(dados.codigo),
                CodigoRecuperacao.usado_em.is_(None),
            )
        )
        if recuperacao is None:
            dois_fatores.registrar_erro(dados.desafio)
            registrar_falha_login(desafio.chave_ip, email)
            registrar_acesso(db, usuario.id, "codigo_incorreto", request)
            raise HTTPException(401, "Código incorreto.")
        recuperacao.usado_em = utcnow()
        usou_recuperacao = True
    db.commit()
    resultado = "sucesso_recuperacao" if usou_recuperacao else "sucesso"
    _abrir_sessao(db, request, response, dados.desafio, desafio, usuario, resultado)
    return {"ok": True, "usou_recuperacao": usou_recuperacao, "codigos_restantes": _codigos_restantes(db, usuario)}


# ---- Minha conta --------------------------------------------------------------------


@router.get("/auth/2fa")
def situacao(ctx: Contexto = Depends(contexto), db: Session = Depends(get_db)):
    return {
        "ativo": bool(ctx.usuario.totp_segredo),
        "obrigatorio": ctx.usuario.perfil == PERFIL_COLMEIA,
        "codigos_restantes": _codigos_restantes(db, ctx.usuario),
    }


class SenhaIn(BaseModel):
    senha: str = Field(min_length=1, max_length=200)


def _conferir_senha(request: Request, ctx: Contexto, senha: str) -> None:
    if not conferir_senha_atual(request, ctx.usuario, senha):
        raise HTTPException(400, "Senha incorreta.")


@router.post("/auth/2fa/codigos")
def novos_codigos(dados: SenhaIn, request: Request, ctx: Contexto = Depends(contexto), db: Session = Depends(get_db)):
    """New recovery codes; the old ones stop working."""
    _conferir_senha(request, ctx, dados.senha)
    if not ctx.usuario.totp_segredo:
        raise HTTPException(400, "A verificação em duas etapas não está configurada.")
    codigos = _salvar_codigos_recuperacao(db, ctx.usuario)
    db.commit()
    registrar_acesso(db, ctx.usuario.id, "codigos_gerados", request)
    return {"codigos_recuperacao": codigos}


@router.post("/auth/2fa/trocar-celular")
def trocar_celular(
    dados: SenhaIn,
    request: Request,
    response: Response,
    ctx: Contexto = Depends(contexto),
    db: Session = Depends(get_db),
):
    """Clears the user's own 2FA and signs them out; the next login sets it
    up on the new phone."""
    _conferir_senha(request, ctx, dados.senha)
    _desligar(db, ctx.usuario)
    db.commit()
    registrar_acesso(db, ctx.usuario.id, "2fa_redefinida", request)
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"ok": True}


# ---- Colmeia RPA team -----------------------------------------------------------------


@router.post("/admin/equipe/{usuario_id}/2fa/redefinir")
def redefinir_de_outro(
    usuario_id: int, request: Request, ctx: Contexto = Depends(admin_geral), db: Session = Depends(get_db)
):
    """For a team member who lost the phone and the recovery codes."""
    u = db.get(Usuario, usuario_id)
    if u is None or u.perfil != PERFIL_COLMEIA:
        raise HTTPException(404, "Usuário não encontrado.")
    if u.id == ctx.usuario.id:
        raise HTTPException(400, "Para o seu usuário, use Minha conta > Trocar de celular.")
    _desligar(db, u)
    db.commit()
    # in the history of the person whose 2FA was reset, with the admin's IP
    registrar_acesso(db, u.id, "2fa_redefinida", request)
    return {"ok": True}
