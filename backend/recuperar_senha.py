""""Esqueci minha senha": a single-use link, sent by e-mail, to set a new
password.

- `POST /api/publico/esqueci-senha` always answers the same, whether the
  e-mail exists or not, and the e-mail goes out in the background (the
  answer takes the same time either way). Limited per IP (429) and per
  account (silently: at most a few e-mails per 15 min, so nobody floods an
  inbox).
- The link points at the person's own address (its client's subdomain;
  app. for the Colmeia RPA team) and carries the token after the `#`, so it
  never reaches the server's or anyone's logs, nor a Referer. Only its
  SHA-256 is stored (`RedefinicaoSenha`), valid for an hour; asking again
  replaces the previous one.
- The page (`redefinir-senha.html`) first checks the link
  (`/redefinir-senha/verificar`) and only sets the password on a POST with
  it: opening the link never changes anything (mail scanners open links).
- Setting it follows the same rules as everywhere else (senhas.py), ends
  every session of the person, clears the login lockouts of the account and
  sends a "sua senha foi alterada" e-mail. Two-step verification is kept:
  a Colmeia RPA admin still needs the code to log in.
- The token only works at the address it was sent to: a client's user's
  link is refused at another client's address.
"""

import secrets
from datetime import timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

import aviso_cadastro
import config
import emails
import senhas
from auth import (
    PERFIL_COLMEIA,
    _com_fuso,
    chave_conta,
    endereco,
    encerrar_acessos,
    hash_senha,
    ip_cliente,
    limpar_falhas,
    login_bloqueado,
    registrar_acesso,
    registrar_falha,
    sha256,
    slug_do_host,
)
from db import Cliente, RedefinicaoSenha, Usuario, get_db, utcnow

router = APIRouter(prefix="/api/publico")

VALIDADE = timedelta(hours=1)
# requests per IP in 15 minutes (a whole office may share one IP)
MAX_PEDIDOS_IP = 10
# e-mails per account in 15 minutes
MAX_EMAILS_CONTA = 3
# wrong or expired links per IP in 15 minutes
MAX_LINKS_INVALIDOS = 20

LINK_INVALIDO = "Este link não é válido ou já expirou. Peça um novo na tela de login."


def _desativado() -> HTTPException:
    return HTTPException(404, "Recuperação de senha indisponível.")


# ---- asking for the link -----------------------------------------------------------


class Pedido(BaseModel):
    email: str = Field(min_length=3, max_length=200)


def endereco_da_pessoa(request: Request, usuario: Usuario) -> str:
    """Where the person logs in: their client's address, or app. for the
    Colmeia RPA team (BASE_DOMAIN on a single-client install: never the
    Host header as is, which the visitor sets)."""
    host = request.headers.get("host")
    if config.SINGLE_TENANT:
        return endereco(request.url.scheme, host, "")
    sub = usuario.cliente.slug if usuario.perfil != PERFIL_COLMEIA and usuario.cliente else config.APP_SUBDOMAIN
    return endereco(request.url.scheme, host, sub)


def _email_do_link(usuario: Usuario, url: str) -> emails.Email:
    validade = int(VALIDADE.total_seconds() // 60)
    titulo = "Crie uma nova senha"
    paragrafos = [
        f"Olá, {usuario.nome}.",
        f"Recebemos um pedido para trocar a senha da sua conta na Colmeia RPA ({usuario.email}).",
        f"Clique no botão para criar uma nova senha. O link vale por {validade} minutos e só pode ser usado uma vez.",
    ]
    rodape = "Se não foi você, ignore este e-mail: sua senha continua a mesma."
    texto = "\n\n".join([*paragrafos, f"Criar nova senha: {url}", rodape])
    return emails.Email(
        para=usuario.email,
        assunto="Crie uma nova senha · Colmeia RPA",
        texto=texto,
        html=emails.montar_html(titulo, paragrafos, ("Criar nova senha", url), rodape),
    )


@router.post("/esqueci-senha")
def esqueci_senha(dados: Pedido, request: Request, tarefas: BackgroundTasks, db: Session = Depends(get_db)):
    if not emails.ativo():
        raise _desativado()
    chave_ip = f"esqueci|{ip_cliente(request)}"
    if login_bloqueado(chave_ip, MAX_PEDIDOS_IP):
        raise HTTPException(429, "Muitos pedidos. Aguarde alguns minutos.")
    registrar_falha(chave_ip)

    resposta = {"ok": True}
    email = dados.email.strip().lower()
    usuario = db.scalar(select(Usuario).where(func.lower(Usuario.email) == email))
    if usuario is None:
        return resposta
    chave = f"esqueci-conta|{email}"
    if login_bloqueado(chave, MAX_EMAILS_CONTA):
        return resposta
    registrar_falha(chave)

    token = secrets.token_urlsafe(32)
    # only the latest link works
    db.execute(delete(RedefinicaoSenha).where(RedefinicaoSenha.usuario_id == usuario.id))
    db.add(RedefinicaoSenha(token_hash=sha256(token), usuario_id=usuario.id, expira_em=utcnow() + VALIDADE))
    db.commit()
    registrar_acesso(db, usuario.id, "redefinicao_pedida", request)

    url = f"{endereco_da_pessoa(request, usuario)}/redefinir-senha.html#t={token}"
    tarefas.add_task(emails.enviar, _email_do_link(usuario, url))
    return resposta


# ---- using it ------------------------------------------------------------------------


class Link(BaseModel):
    token: str = Field(min_length=10, max_length=200)


class NovaSenha(Link):
    senha: str = Field(min_length=1, max_length=200)


def _pedido_valido(db: Session, request: Request, token: str) -> RedefinicaoSenha:
    """The reset this token belongs to, if it is still valid at this address."""
    chave_ip = f"redefinir|{ip_cliente(request)}"
    if login_bloqueado(chave_ip, MAX_LINKS_INVALIDOS):
        raise HTTPException(429, "Muitas tentativas. Aguarde alguns minutos.")
    pedido = db.get(RedefinicaoSenha, sha256(token))
    valido = pedido is not None and _com_fuso(pedido.expira_em) > utcnow()
    if valido:
        valido = vale_neste_endereco(db, request, pedido.usuario)
    if not valido:
        registrar_falha(chave_ip)
        raise HTTPException(400, LINK_INVALIDO)
    return pedido


def vale_neste_endereco(db: Session, request: Request, usuario: Usuario) -> bool:
    """An e-mailed link of this person works here: a client's user only at
    their own client's address (the Colmeia RPA team anywhere)."""
    if config.SINGLE_TENANT or usuario.perfil == PERFIL_COLMEIA:
        return True
    slug = slug_do_host(request.headers.get("host"))
    cliente = db.scalar(select(Cliente).where(Cliente.slug == slug)) if slug else None
    return cliente is not None and cliente.id == usuario.cliente_id


@router.post("/redefinir-senha/verificar")
def verificar_link(dados: Link, request: Request, db: Session = Depends(get_db)):
    if not emails.ativo():
        raise _desativado()
    usuario = _pedido_valido(db, request, dados.token).usuario
    cliente = usuario.cliente
    # for the page's strength meter (landing/senha-forca.js)
    return {
        "email": usuario.email,
        "senha_minimo": senhas.minimo_para(usuario.perfil),
        "equipe": usuario.perfil == PERFIL_COLMEIA,
        "palavras": [cliente.nome, cliente.slug] if cliente else [],
    }


def _email_de_aviso(usuario: Usuario) -> emails.Email:
    titulo = "Sua senha foi alterada"
    paragrafos = [
        f"Olá, {usuario.nome}.",
        f"A senha da sua conta na Colmeia RPA ({usuario.email}) acabou de ser trocada pelo link de recuperação, "
        "e todas as sessões abertas foram encerradas.",
    ]
    rodape = "Se não foi você, fale com a Colmeia RPA agora mesmo."
    return emails.Email(
        para=usuario.email,
        assunto="Sua senha foi alterada · Colmeia RPA",
        texto="\n\n".join([*paragrafos, rodape]),
        html=emails.montar_html(titulo, paragrafos, None, rodape),
    )


@router.post("/redefinir-senha")
def redefinir_senha(dados: NovaSenha, request: Request, tarefas: BackgroundTasks, db: Session = Depends(get_db)):
    if not emails.ativo():
        raise _desativado()
    pedido = _pedido_valido(db, request, dados.token)
    usuario = pedido.usuario
    cliente = usuario.cliente
    palavras = (cliente.nome, cliente.slug) if cliente else ()
    aviso = senhas.exigir(dados.senha, usuario.perfil, usuario.email, palavras)

    usuario.senha_hash = hash_senha(dados.senha)
    usuario.senha_fraca = aviso is not None
    # the link reached their inbox: that proves the address too
    primeira_confirmacao = usuario.email_verificado_em is None
    if primeira_confirmacao:
        usuario.email_verificado_em = utcnow()
    encerrar_acessos(db, usuario.id)
    db.execute(delete(RedefinicaoSenha).where(RedefinicaoSenha.usuario_id == usuario.id))
    db.commit()
    limpar_falhas(chave_conta(usuario.email.lower()))
    registrar_acesso(db, usuario.id, "senha_redefinida", request)
    tarefas.add_task(emails.enviar, _email_de_aviso(usuario))
    if primeira_confirmacao:
        aviso_cadastro.ao_confirmar(db, tarefas, usuario)
    return {"ok": True, "email": usuario.email, "aviso_senha": aviso}
