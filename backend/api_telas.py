"""TVs on the wall: pairing a TV with a QR code and a short code, and the
admin's list of paired TVs (rename, change what it shows, disconnect).

Flow:
1. The TV opens /tv (any address). It asks for a pairing: the server gives
   it a secret (kept by the TV) and a short code + QR (shown on screen).
2. A client admin scans the QR (or opens /ativar and types the code), signs
   in and confirms: that creates a Tela for the admin's client whose cookie
   value is the TV's secret.
3. The TV, polling with its secret, learns its client's address, goes there
   and trades the secret for the cookie (/api/publico/telas/entrar).

A TV only watches (auth.UsuarioDaTela is a viewer) and only its client. The
admin can change its view or disconnect it at any time: the TV hears it over
the WebSocket (message {"tipo": "tela"}).
"""

import secrets
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

import config
import dois_fatores
from auth import (
    TELA_DURACAO,
    Contexto,
    _com_fuso,
    admin_do_cliente,
    definir_cookie,
    dispositivo,
    endereco,
    login_bloqueado,
    registrar_falha,
    sha256,
    slug_do_host,
)
from db import PareamentoTela, Tela, get_db, iso, utcnow
from realtime import hub

router = APIRouter(prefix="/api")

PAREAMENTO_DURACAO = timedelta(minutes=10)
# no 0/O, 1/I/L: easy to read on a TV and type on a phone
ALFABETO_CODIGO = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
TAMANHO_CODIGO = 8
# pairings a single IP may start per 15 min (a TV makes a new one every 10)
MAX_PAREAMENTOS_IP = 30
# wrong codes an admin may type per 15 min
MAX_CODIGOS_ERRADOS = 10

Visualizacao = Literal["escritorio", "carrossel", "painel", "mix"]


def normalizar_codigo(codigo: str) -> str:
    """'k7m4-qx2p ' -> 'K7M4QX2P'."""
    return "".join(ch for ch in codigo.upper() if ch.isalnum())


def limpar_pareamentos(db: Session) -> None:
    """Expired pairings and TVs (servicos' periodic cleanup)."""
    agora = utcnow()
    db.execute(delete(PareamentoTela).where(PareamentoTela.expira_em < agora))
    db.execute(delete(Tela).where(Tela.expira_em < agora))
    db.commit()


# ---- the TV's side (no login) ----------------------------------------------


@router.post("/publico/telas/pareamento", status_code=201)
def iniciar_pareamento(request: Request, db: Session = Depends(get_db)):
    ip, navegador = dispositivo(request)
    chave = f"tela|{ip}"
    if login_bloqueado(chave, MAX_PAREAMENTOS_IP):
        raise HTTPException(429, "Muitos códigos gerados. Aguarde alguns minutos.")
    registrar_falha(chave)

    agora = utcnow()
    db.execute(delete(PareamentoTela).where(PareamentoTela.expira_em < agora))
    usados = set(db.scalars(select(PareamentoTela.codigo)))
    while True:
        codigo = "".join(secrets.choice(ALFABETO_CODIGO) for _ in range(TAMANHO_CODIGO))
        if codigo not in usados:
            break
    segredo = secrets.token_urlsafe(32)
    pareamento = PareamentoTela(
        segredo_hash=sha256(segredo),
        codigo=codigo,
        criado_em=agora,
        expira_em=agora + PAREAMENTO_DURACAO,
        ip=ip,
        navegador=navegador,
    )
    db.add(pareamento)
    db.commit()

    # always the Colmeia RPA entry (app.), where any client's admin signs in,
    # even when the TV went back to its client's address on its own
    host = request.headers.get("host")
    base = endereco(request.url.scheme, host, "" if config.SINGLE_TENANT else config.APP_SUBDOMAIN)
    url = f"{base}/ativar/?codigo={codigo}"
    return {
        "segredo": segredo,
        "codigo": f"{codigo[:4]}-{codigo[4:]}",
        "expira_em": iso(pareamento.expira_em),
        "segundos": int(PAREAMENTO_DURACAO.total_seconds()),
        "url_ativar": url,
        "endereco_ativar": f"{base.split('://', 1)[1]}/ativar",
        "qr": dois_fatores.qr_code(url),
    }


class SegredoTela(BaseModel):
    segredo: str = Field(min_length=20, max_length=100)


@router.post("/publico/telas/pareamento/situacao")
def situacao_pareamento(dados: SegredoTela, request: Request, db: Session = Depends(get_db)):
    """What the waiting TV polls. Once approved: its client's address."""
    pareamento = db.get(PareamentoTela, sha256(dados.segredo))
    if pareamento is None or _com_fuso(pareamento.expira_em) < utcnow():
        return {"situacao": "expirado"}
    if pareamento.tela_id is None:
        return {"situacao": "aguardando"}
    tela = db.get(Tela, pareamento.tela_id)
    if tela is None:
        return {"situacao": "expirado"}
    return {
        "situacao": "aprovado",
        "endereco": endereco(request.url.scheme, request.headers.get("host"), tela.cliente.slug)
        if slug_do_host(request.headers.get("host")) != tela.cliente.slug
        else f"{request.url.scheme}://{request.headers.get('host')}",
    }


@router.post("/publico/telas/entrar")
def entrar_tela(dados: SegredoTela, request: Request, response: Response, db: Session = Depends(get_db)):
    """On the client's address: trades the TV's secret for its cookie."""
    tela = db.scalar(select(Tela).where(Tela.token_hash == sha256(dados.segredo)))
    slug = slug_do_host(request.headers.get("host"))
    if tela is None or _com_fuso(tela.expira_em) < utcnow() or (slug and slug != tela.cliente.slug):
        raise HTTPException(404, "Esta TV não está conectada. Gere um novo código.")
    tela.ip, tela.navegador = dispositivo(request)
    tela.usado_em = utcnow()
    db.execute(delete(PareamentoTela).where(PareamentoTela.tela_id == tela.id))
    db.commit()
    definir_cookie(response, dados.segredo, int(TELA_DURACAO.total_seconds()))
    return {"visualizacao": tela.visualizacao}


# ---- the admin's side --------------------------------------------------------


def _dados_tela(tela: Tela) -> dict:
    return {
        "id": tela.id,
        "nome": tela.nome,
        "visualizacao": tela.visualizacao,
        "ligada": hub.tela_ligada(tela.id),
        "usado_em": iso(tela.usado_em),
        "criada_em": iso(tela.criada_em),
        "criada_por": tela.criada_por.nome if tela.criada_por else None,
        "navegador": tela.navegador,
    }


class NovaTela(BaseModel):
    codigo: str = Field(min_length=4, max_length=20)
    nome: str = Field(min_length=1, max_length=60)
    visualizacao: Visualizacao


@router.post("/telas", status_code=201)
def conectar_tela(dados: NovaTela, ctx: Contexto = Depends(admin_do_cliente), db: Session = Depends(get_db)):
    chave = f"tela-codigo|{ctx.usuario.id}"
    if login_bloqueado(chave, MAX_CODIGOS_ERRADOS):
        raise HTTPException(429, "Muitos códigos errados. Aguarde alguns minutos.")
    pareamento = db.scalar(select(PareamentoTela).where(PareamentoTela.codigo == normalizar_codigo(dados.codigo)))
    if pareamento is None or _com_fuso(pareamento.expira_em) < utcnow() or pareamento.tela_id is not None:
        registrar_falha(chave)
        raise HTTPException(404, "Código não encontrado ou expirado. Confira o código que aparece na TV.")
    agora = utcnow()
    tela = Tela(
        cliente_id=ctx.cliente.id,
        token_hash=pareamento.segredo_hash,
        nome=dados.nome.strip(),
        visualizacao=dados.visualizacao,
        criada_por_id=ctx.usuario.id,
        criada_em=agora,
        expira_em=agora + TELA_DURACAO,
        ip=pareamento.ip,
        navegador=pareamento.navegador,
    )
    db.add(tela)
    db.flush()
    pareamento.tela_id = tela.id
    db.commit()
    return _dados_tela(tela)


@router.get("/telas")
def listar_telas(ctx: Contexto = Depends(admin_do_cliente), db: Session = Depends(get_db)):
    telas = db.scalars(select(Tela).where(Tela.cliente_id == ctx.cliente.id).order_by(Tela.nome, Tela.id))
    return [_dados_tela(t) for t in telas]


def _tela_do_cliente(db: Session, ctx: Contexto, tela_id: int) -> Tela:
    tela = db.get(Tela, tela_id)
    if tela is None or tela.cliente_id != ctx.cliente.id:
        raise HTTPException(404, "TV não encontrada.")
    return tela


class EdicaoTela(BaseModel):
    nome: str | None = Field(default=None, min_length=1, max_length=60)
    visualizacao: Visualizacao | None = None


@router.put("/telas/{tela_id}")
def editar_tela(tela_id: int, dados: EdicaoTela, ctx: Contexto = Depends(admin_do_cliente), db: Session = Depends(get_db)):
    tela = _tela_do_cliente(db, ctx, tela_id)
    if dados.nome is not None:
        tela.nome = dados.nome.strip()
    mudou_vista = dados.visualizacao is not None and dados.visualizacao != tela.visualizacao
    if dados.visualizacao is not None:
        tela.visualizacao = dados.visualizacao
    db.commit()
    if mudou_vista:
        hub.publicar(ctx.cliente.id, {"tipo": "tela", "id": tela.id, "acao": "trocar", "visualizacao": tela.visualizacao})
    return _dados_tela(tela)


@router.delete("/telas/{tela_id}", status_code=204)
def desconectar_tela(tela_id: int, ctx: Contexto = Depends(admin_do_cliente), db: Session = Depends(get_db)):
    tela = _tela_do_cliente(db, ctx, tela_id)
    db.delete(tela)
    db.commit()
    hub.publicar(ctx.cliente.id, {"tipo": "tela", "id": tela_id, "acao": "desconectar"})
    return Response(status_code=204)
