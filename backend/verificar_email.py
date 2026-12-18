"""E-mail verification: a single-use link proves the person owns the e-mail
of their account.

- Sent when a user is created (Usuários, Equipe Colmeia RPA) and again from
  Minha conta ("Reenviar e-mail", at most once a minute and 5 times a day
  per person, counted in memory). Nothing is sent while e-mail is off
  (`emails.ativo()`).
- Same shape as "Esqueci minha senha" (recuperar_senha.py): the link points
  at the person's own address, carries the token after the `#`, only its
  SHA-256 is stored (`VerificacaoEmail`, 24 h, only the latest works) and it
  is refused at another client's address. Opening it changes nothing: the
  page (`confirmar-email.html`) checks it and confirms on a button (mail
  scanners open links).
- Confirming sets `Usuario.email_verificado_em`; a password reset link sets
  it too. Only self sign-up clients' people need it to log in; the first
  confirmation of such a client's first admin notifies the Colmeia RPA team
  (aviso_cadastro.py).
"""

import secrets
import time
from collections import deque
from datetime import timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.orm import Session

import aviso_cadastro
import emails
from auth import Contexto, _com_fuso, contexto, ip_cliente, login_bloqueado, registrar_acesso, registrar_falha, sha256
from db import Usuario, VerificacaoEmail, get_db, utcnow
from recuperar_senha import endereco_da_pessoa, vale_neste_endereco

router = APIRouter(prefix="/api")

VALIDADE = timedelta(hours=24)
INTERVALO_REENVIO = 60  # seconds between two e-mails to the same person
MAX_ENVIOS_DIA = 5
# per client (all its people together): creating and deleting users in a
# loop would otherwise e-mail any address, one fresh person at a time
MAX_ENVIOS_CLIENTE_DIA = 50
# wrong or expired links per IP in 15 minutes
MAX_LINKS_INVALIDOS = 20

LINK_INVALIDO = "Este link não é válido ou já expirou. Peça um novo em Minha conta."

# user id -> when the last e-mails went out (memory: fine with one replica)
_ENVIOS: dict[int, deque] = {}
# client id (None = the Colmeia RPA team) -> the same, for the whole client
_ENVIOS_CLIENTE: dict[int | None, deque] = {}
relogio = time.monotonic


def _ultimo_dia(fila: deque, agora: float) -> deque:
    while fila and agora - fila[0] > 86400:
        fila.popleft()
    return fila


def _pode_enviar(usuario: Usuario) -> str | None:
    """Why another e-mail can't go out now, or None (and it is counted)."""
    agora = relogio()
    envios = _ultimo_dia(_ENVIOS.setdefault(usuario.id, deque()), agora)
    do_cliente = _ultimo_dia(_ENVIOS_CLIENTE.setdefault(usuario.cliente_id, deque()), agora)
    if envios and agora - envios[-1] < INTERVALO_REENVIO:
        return "Aguarde um minuto para pedir outro e-mail."
    if len(envios) >= MAX_ENVIOS_DIA or len(do_cliente) >= MAX_ENVIOS_CLIENTE_DIA:
        return "Limite de e-mails de hoje atingido. Tente amanhã."
    envios.append(agora)
    do_cliente.append(agora)
    return None


def _email_de_confirmacao(usuario: Usuario, url: str) -> emails.Email:
    titulo = "Confirme seu e-mail"
    paragrafos = [
        f"Olá, {usuario.nome}.",
        f"Para confirmar que {usuario.email} é o seu e-mail na Colmeia RPA, clique no botão abaixo.",
        "O link vale por 24 horas e só pode ser usado uma vez.",
    ]
    rodape = "Se você não conhece a Colmeia RPA, ignore este e-mail."
    return emails.Email(
        para=usuario.email,
        assunto="Confirme seu e-mail · Colmeia RPA",
        texto="\n\n".join([*paragrafos, f"Confirmar e-mail: {url}", rodape]),
        html=emails.montar_html(titulo, paragrafos, ("Confirmar e-mail", url), rodape),
    )


def enviar_confirmacao(db: Session, request: Request, tarefas: BackgroundTasks, usuario: Usuario) -> str | None:
    """Send (in the background) a new confirmation link to this person.
    Returns why it wasn't sent, or None. Never raises."""
    if not emails.ativo():
        return "O envio de e-mails está desligado."
    if usuario.email_verificado_em is not None:
        return "Este e-mail já foi confirmado."
    motivo = _pode_enviar(usuario)
    if motivo:
        return motivo
    token = secrets.token_urlsafe(32)
    # only the latest link works
    db.execute(delete(VerificacaoEmail).where(VerificacaoEmail.usuario_id == usuario.id))
    db.add(VerificacaoEmail(token_hash=sha256(token), usuario_id=usuario.id, expira_em=utcnow() + VALIDADE))
    db.commit()
    url = f"{endereco_da_pessoa(request, usuario)}/confirmar-email.html#t={token}"
    tarefas.add_task(emails.enviar, _email_de_confirmacao(usuario, url))
    return None


# ---- from Minha conta ----------------------------------------------------------------


@router.post("/auth/email/reenviar")
def reenviar(
    request: Request, tarefas: BackgroundTasks, ctx: Contexto = Depends(contexto), db: Session = Depends(get_db)
):
    if not emails.ativo():
        raise HTTPException(404, "Envio de e-mails indisponível.")
    if ctx.usuario.email_verificado_em is not None:
        raise HTTPException(400, "Este e-mail já foi confirmado.")
    motivo = enviar_confirmacao(db, request, tarefas, ctx.usuario)
    if motivo:
        raise HTTPException(429, motivo)
    return {"ok": True}


# ---- the link --------------------------------------------------------------------------


class Link(BaseModel):
    token: str = Field(min_length=10, max_length=200)


def _pedido_valido(db: Session, request: Request, token: str) -> VerificacaoEmail:
    chave_ip = f"confirmar-email|{ip_cliente(request)}"
    if login_bloqueado(chave_ip, MAX_LINKS_INVALIDOS):
        raise HTTPException(429, "Muitas tentativas. Aguarde alguns minutos.")
    pedido = db.get(VerificacaoEmail, sha256(token))
    valido = pedido is not None and _com_fuso(pedido.expira_em) > utcnow()
    if valido:
        valido = vale_neste_endereco(db, request, pedido.usuario)
    if not valido:
        registrar_falha(chave_ip)
        raise HTTPException(400, LINK_INVALIDO)
    return pedido


@router.post("/publico/confirmar-email/verificar")
def verificar_link(dados: Link, request: Request, db: Session = Depends(get_db)):
    usuario = _pedido_valido(db, request, dados.token).usuario
    return {"email": usuario.email}


@router.post("/publico/confirmar-email")
def confirmar(dados: Link, request: Request, tarefas: BackgroundTasks, db: Session = Depends(get_db)):
    usuario = _pedido_valido(db, request, dados.token).usuario
    primeira_vez = usuario.email_verificado_em is None
    usuario.email_verificado_em = utcnow()
    db.execute(delete(VerificacaoEmail).where(VerificacaoEmail.usuario_id == usuario.id))
    db.commit()
    registrar_acesso(db, usuario.id, "email_confirmado", request)
    if primeira_vez:
        aviso_cadastro.ao_confirmar(db, tarefas, usuario)
    return {"ok": True, "email": usuario.email}
