"""The office: sectors, robots, event history, live updates, and the
endpoint real robots call (POST /api/eventos). Everything is scoped to the
client in the request context."""

import asyncio
import math
from datetime import date, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.orm import Session, joinedload

from auth import (
    COOKIE_NAME,
    AcessoNegado,
    Contexto,
    admin_do_cliente,
    cliente_do_token,
    com_cliente,
    ip_cliente,
    resolver_contexto,
    sha256,
)
from db import (
    Cliente,
    DecoracaoSetor,
    Evento,
    LayoutSetor,
    PisoSetor,
    ResumoDiario,
    Robo,
    SessionLocal,
    Setor,
    TokenApi,
    get_db,
    iso,
    utcnow,
)
from limites import LIMITE_PADRAO_MIN, InfoToken, limitador
from metricas import MENSAGEM_TESTE, dia_local, inicio_do_dia_utc
from planos import exigir_vaga_de_robo
from realtime import hub
from servicos import (
    CODIGO_RE,
    MENSAGEM_MAX,
    achar_setor,
    avisar_cadastro,
    evento_json,
    anotar_barrados,
    aviso_limite,
    registrar_evento,
    sugerir_codigo,
)

router = APIRouter(prefix="/api")

# an AI run's time limit can be set up to a week (minutes); 0 = never
TEMPO_LIMITE_MAX_MIN = 7 * 24 * 60


def robo_json(r: Robo) -> dict:
    return {
        "id": r.codigo,
        "nome": r.nome,
        "setor": r.setor.nome,
        "status": r.status,
        "status_em": iso(r.status_em),
        "aparencia": r.aparencia or "abelha",
        "criado_por": r.criado_por.nome if r.criado_por else None,
        "limite": aviso_limite(r),
        "descricao": r.descricao,
        "origem": r.origem,
        "tipo_ia": r.tipo_ia,
        "tempo_limite_min": r.tempo_limite_min,
    }


def achar_robo(db: Session, cliente_id: int, codigo: str) -> Robo:
    robo = db.scalar(select(Robo).where(Robo.cliente_id == cliente_id, Robo.codigo == codigo))
    if robo is None:
        raise HTTPException(404, "Robô não encontrado.")
    return robo


# ---- sectors --------------------------------------------------------------


@router.get("/setores")
def listar_setores(ctx: Contexto = Depends(com_cliente), db: Session = Depends(get_db)):
    return list(db.scalars(select(Setor.nome).where(Setor.cliente_id == ctx.cliente.id).order_by(Setor.id)))


class NovoSetor(BaseModel):
    nome: str = Field(min_length=1, max_length=80)


@router.post("/setores", status_code=201)
def criar_setor(dados: NovoSetor, ctx: Contexto = Depends(admin_do_cliente), db: Session = Depends(get_db)):
    nome = dados.nome.strip()
    if not nome:
        raise HTTPException(400, "Informe o nome do setor.")
    if achar_setor(db, ctx.cliente.id, nome):
        raise HTTPException(400, "Já existe um setor com esse nome.")
    db.add(Setor(cliente_id=ctx.cliente.id, nome=nome))
    db.commit()
    avisar_cadastro(ctx.cliente.id)
    return {"nome": nome}


@router.get("/setores/resumo")
def resumo_setores(ctx: Contexto = Depends(com_cliente), db: Session = Depends(get_db)):
    """Sectors with how many robots each has (the admin's Setores page)."""
    linhas = db.execute(
        select(Setor.nome, func.count(Robo.id))
        .outerjoin(Robo, Robo.setor_id == Setor.id)
        .where(Setor.cliente_id == ctx.cliente.id)
        .group_by(Setor.id, Setor.nome)
        .order_by(Setor.id)
    )
    return [{"nome": nome, "robos": robos} for nome, robos in linhas]


@router.put("/setores/{nome}")
def renomear_setor(nome: str, dados: NovoSetor, ctx: Contexto = Depends(admin_do_cliente), db: Session = Depends(get_db)):
    """The room keeps its place and decoration (they point at the sector's
    id) and robots keep sending events by their own id."""
    setor = achar_setor(db, ctx.cliente.id, nome)
    if setor is None:
        raise HTTPException(404, "Setor não encontrado.")
    novo = dados.nome.strip()
    if not novo:
        raise HTTPException(400, "Informe o nome do setor.")
    outro = achar_setor(db, ctx.cliente.id, novo)
    if outro is not None and outro.id != setor.id:
        raise HTTPException(400, "Já existe um setor com esse nome.")
    setor.nome = novo
    db.commit()
    avisar_cadastro(ctx.cliente.id)
    return {"nome": novo}


@router.delete("/setores/{nome}")
def excluir_setor(nome: str, ctx: Contexto = Depends(admin_do_cliente), db: Session = Depends(get_db)):
    setor = achar_setor(db, ctx.cliente.id, nome)
    if setor is None:
        raise HTTPException(404, "Setor não encontrado.")
    # the sector's robots (and their history) go with it
    for robo in db.scalars(select(Robo).where(Robo.setor_id == setor.id)):
        db.delete(robo)
    db.delete(setor)
    db.commit()
    avisar_cadastro(ctx.cliente.id)
    return {"ok": True}


# ---- room decoration --------------------------------------------------------

# furniture sprites the office knows how to draw
TIPOS_DECORACAO = {"plant", "bookshelf", "cabinet", "coffee", "whiteboard", "watercooler"}
# pieces that left the catalog: the safe became the coffee machine (same
# spot), the sofa is gone
TIPOS_SUBSTITUIDOS = {"safe": "coffee", "sofa": None}


def _itens_atuais(itens: list) -> list:
    """A saved decoration with retired pieces swapped or dropped."""
    atuais = []
    for item in itens:
        tipo = TIPOS_SUBSTITUIDOS.get(item["tipo"], item["tipo"])
        if tipo in TIPOS_DECORACAO:
            atuais.append({**item, "tipo": tipo})
    return atuais
MAX_ITENS_DECORACAO = 40


class ItemDecoracao(BaseModel):
    tipo: str
    # center of the piece, as a fraction of the room's side
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)


class Decoracao(BaseModel):
    itens: list[ItemDecoracao] = Field(max_length=MAX_ITENS_DECORACAO)


def avisar_decoracao(cliente_id: int, tela: str | None) -> None:
    """Other open screens rebuild the office; `tela` lets the screen that
    made the change skip its own message."""
    hub.publicar(cliente_id, {"tipo": "decoracao", "tela": tela})


@router.get("/decoracao")
def listar_decoracao(ctx: Contexto = Depends(com_cliente), db: Session = Depends(get_db)):
    """Only sectors arranged by hand; the others use the automatic decoration."""
    linhas = db.scalars(
        select(DecoracaoSetor)
        .where(DecoracaoSetor.cliente_id == ctx.cliente.id)
        .options(joinedload(DecoracaoSetor.setor))
    )
    return {d.setor.nome: _itens_atuais(d.itens) for d in linhas}


@router.put("/decoracao/{setor_nome}")
def salvar_decoracao(
    setor_nome: str,
    dados: Decoracao,
    x_tela: str | None = Header(default=None),
    ctx: Contexto = Depends(admin_do_cliente),
    db: Session = Depends(get_db),
):
    setor = achar_setor(db, ctx.cliente.id, setor_nome)
    if setor is None:
        raise HTTPException(404, "Setor não encontrado.")
    for item in dados.itens:
        if item.tipo not in TIPOS_DECORACAO:
            raise HTTPException(400, f"Decoração desconhecida: {item.tipo}.")
    itens = [{"tipo": i.tipo, "x": round(i.x, 4), "y": round(i.y, 4)} for i in dados.itens]
    decoracao = db.get(DecoracaoSetor, setor.id)
    if decoracao is None:
        db.add(DecoracaoSetor(setor_id=setor.id, cliente_id=ctx.cliente.id, itens=itens))
    else:
        decoracao.itens = itens
    db.commit()
    avisar_decoracao(ctx.cliente.id, x_tela)
    return {"itens": itens}


@router.delete("/decoracao/{setor_nome}")
def restaurar_decoracao(
    setor_nome: str,
    x_tela: str | None = Header(default=None),
    ctx: Contexto = Depends(admin_do_cliente),
    db: Session = Depends(get_db),
):
    """Back to the automatic decoration."""
    setor = achar_setor(db, ctx.cliente.id, setor_nome)
    if setor is None:
        raise HTTPException(404, "Setor não encontrado.")
    decoracao = db.get(DecoracaoSetor, setor.id)
    if decoracao is not None:
        db.delete(decoracao)
        db.commit()
    avisar_decoracao(ctx.cliente.id, x_tela)
    return {"ok": True}


# ---- room floor ---------------------------------------------------------------

# floor textures the office draws (game.js generateFloorTextures)
MATERIAIS_PISO = {"carpet", "wood", "tile", "concrete"}
CORES_PISO = 5  # game.js FLOOR_TINTS


class Piso(BaseModel):
    material: str
    cor: int | None = Field(default=None, ge=0, lt=CORES_PISO)


@router.get("/pisos")
def listar_pisos(ctx: Contexto = Depends(com_cliente), db: Session = Depends(get_db)):
    """Only rooms whose floor was picked by hand; the others are automatic."""
    linhas = db.scalars(
        select(PisoSetor).where(PisoSetor.cliente_id == ctx.cliente.id).options(joinedload(PisoSetor.setor))
    )
    return {p.setor.nome: {"material": p.material, "cor": p.cor} for p in linhas}


@router.put("/pisos/{setor_nome}")
def salvar_piso(
    setor_nome: str,
    dados: Piso,
    x_tela: str | None = Header(default=None),
    ctx: Contexto = Depends(admin_do_cliente),
    db: Session = Depends(get_db),
):
    setor = achar_setor(db, ctx.cliente.id, setor_nome)
    if setor is None:
        raise HTTPException(404, "Setor não encontrado.")
    if dados.material not in MATERIAIS_PISO:
        raise HTTPException(400, f"Piso desconhecido: {dados.material}.")
    piso = db.get(PisoSetor, setor.id)
    if piso is None:
        db.add(PisoSetor(setor_id=setor.id, cliente_id=ctx.cliente.id, material=dados.material, cor=dados.cor))
    else:
        piso.material = dados.material
        piso.cor = dados.cor
    db.commit()
    avisar_decoracao(ctx.cliente.id, x_tela)
    return {"material": dados.material, "cor": dados.cor}


@router.delete("/pisos/{setor_nome}")
def restaurar_piso(
    setor_nome: str,
    x_tela: str | None = Header(default=None),
    ctx: Contexto = Depends(admin_do_cliente),
    db: Session = Depends(get_db),
):
    """Back to the automatic floor."""
    setor = achar_setor(db, ctx.cliente.id, setor_nome)
    if setor is None:
        raise HTTPException(404, "Setor não encontrado.")
    piso = db.get(PisoSetor, setor.id)
    if piso is not None:
        db.delete(piso)
        db.commit()
    avisar_decoracao(ctx.cliente.id, x_tela)
    return {"ok": True}


# ---- room layout -------------------------------------------------------------

# office pixels; the office snaps rooms to a 20px grid and keeps corridors
# between them, so the server only refuses nonsense and overlapping rooms
SALA_MIN = 200
SALA_MAX = 4000
POSICAO_MAX = 20000


class SalaLayout(BaseModel):
    setor: str
    x: int = Field(ge=0, le=POSICAO_MAX)
    y: int = Field(ge=0, le=POSICAO_MAX)
    largura: int = Field(ge=SALA_MIN, le=SALA_MAX)
    altura: int = Field(ge=SALA_MIN, le=SALA_MAX)


class Layout(BaseModel):
    salas: list[SalaLayout] = Field(max_length=500)


def _sobrepoe(a: SalaLayout, b: SalaLayout) -> bool:
    return a.x < b.x + b.largura and b.x < a.x + a.largura and a.y < b.y + b.altura and b.y < a.y + a.altura


@router.get("/layout")
def ler_layout(ctx: Contexto = Depends(com_cliente), db: Session = Depends(get_db)):
    """Rooms placed by hand, by sector name; empty means automatic layout."""
    linhas = db.scalars(
        select(LayoutSetor).where(LayoutSetor.cliente_id == ctx.cliente.id).options(joinedload(LayoutSetor.setor))
    )
    return {
        l.setor.nome: {"x": l.x, "y": l.y, "largura": l.largura, "altura": l.altura} for l in linhas
    }


@router.put("/layout")
def salvar_layout(
    dados: Layout,
    x_tela: str | None = Header(default=None),
    ctx: Contexto = Depends(admin_do_cliente),
    db: Session = Depends(get_db),
):
    """Replaces the whole layout of the client's office."""
    setores = {
        s.nome: s for s in db.scalars(select(Setor).where(Setor.cliente_id == ctx.cliente.id))
    }
    vistos = set()
    for sala in dados.salas:
        if sala.setor not in setores:
            raise HTTPException(404, f"Setor não encontrado: {sala.setor}.")
        if sala.setor in vistos:
            raise HTTPException(400, f"Setor repetido: {sala.setor}.")
        vistos.add(sala.setor)
    for i, a in enumerate(dados.salas):
        for b in dados.salas[i + 1 :]:
            if _sobrepoe(a, b):
                raise HTTPException(400, f"As salas {a.setor} e {b.setor} estão uma em cima da outra.")

    db.query(LayoutSetor).filter(LayoutSetor.cliente_id == ctx.cliente.id).delete()
    for sala in dados.salas:
        db.add(
            LayoutSetor(
                setor_id=setores[sala.setor].id,
                cliente_id=ctx.cliente.id,
                x=sala.x,
                y=sala.y,
                largura=sala.largura,
                altura=sala.altura,
            )
        )
    db.commit()
    avisar_decoracao(ctx.cliente.id, x_tela)
    return {"ok": True}


@router.delete("/layout")
def restaurar_layout(
    x_tela: str | None = Header(default=None),
    ctx: Contexto = Depends(admin_do_cliente),
    db: Session = Depends(get_db),
):
    """Back to the automatic layout."""
    db.query(LayoutSetor).filter(LayoutSetor.cliente_id == ctx.cliente.id).delete()
    db.commit()
    avisar_decoracao(ctx.cliente.id, x_tela)
    return {"ok": True}


# ---- robots ---------------------------------------------------------------


@router.get("/robos")
def listar_robos(ctx: Contexto = Depends(com_cliente), db: Session = Depends(get_db)):
    robos = db.scalars(
        select(Robo)
        .where(Robo.cliente_id == ctx.cliente.id)
        .options(joinedload(Robo.setor), joinedload(Robo.criado_por))
        .order_by(Robo.setor_id, Robo.id)
    )
    # today's runs (Brasília day) from the daily summary; test events never
    # reach it, so these are real runs only
    hoje = {
        robo_id: (sucessos, erros)
        for robo_id, sucessos, erros in db.execute(
            select(ResumoDiario.robo_id, ResumoDiario.sucessos, ResumoDiario.erros).where(
                ResumoDiario.cliente_id == ctx.cliente.id, ResumoDiario.dia == dia_local(utcnow())
            )
        )
    }
    lista = []
    for r in robos:
        sucessos, erros = hoje.get(r.id, (0, 0))
        lista.append({**robo_json(r), "hoje": {"sucessos": sucessos, "erros": erros}})
    return lista


@router.get("/robos/sugerir-id")
def sugerir_id(nome: str, ctx: Contexto = Depends(com_cliente), db: Session = Depends(get_db)):
    return {"id": sugerir_codigo(db, ctx.cliente.id, nome)}


# robot sprites the office knows how to draw
Aparencia = Literal["abelha", "classico", "cobra"]


class NovoRobo(BaseModel):
    nome: str = Field(min_length=1, max_length=120)
    setor: str = Field(min_length=1, max_length=80)
    id: str | None = Field(default=None, max_length=60)
    aparencia: Aparencia = "abelha"
    # create the sector too when it doesn't exist yet ("+ Criar novo setor")
    criar_setor: bool = False
    descricao: str | None = Field(default=None, max_length=300)
    tipo_ia: Literal["autonoma", "assistida"] | None = None
    tempo_limite_min: int | None = Field(default=None, ge=0, le=TEMPO_LIMITE_MAX_MIN)


@router.post("/robos", status_code=201)
def criar_robo(dados: NovoRobo, ctx: Contexto = Depends(admin_do_cliente), db: Session = Depends(get_db)):
    nome = dados.nome.strip()
    setor = achar_setor(db, ctx.cliente.id, dados.setor)
    if not nome:
        raise HTTPException(400, "Informe o nome do robô.")
    exigir_vaga_de_robo(db, ctx.cliente)
    if setor is None and dados.criar_setor and dados.setor.strip():
        # same transaction as the robot: a failed robot leaves no empty sector
        setor = Setor(cliente_id=ctx.cliente.id, nome=dados.setor.strip())
        db.add(setor)
        db.flush()
    if setor is None:
        raise HTTPException(400, "Setor não cadastrado. Cadastre o setor primeiro.")

    codigo = (dados.id or "").strip().lower()
    if codigo:
        if not CODIGO_RE.match(codigo):
            raise HTTPException(
                400, "ID inválido: use de 2 a 60 caracteres entre letras minúsculas, números, _ e -."
            )
        if db.scalar(select(Robo.id).where(Robo.cliente_id == ctx.cliente.id, Robo.codigo == codigo)):
            raise HTTPException(400, "Já existe um robô com esse ID.")
    else:
        codigo = sugerir_codigo(db, ctx.cliente.id, nome)

    robo = Robo(
        cliente_id=ctx.cliente.id,
        codigo=codigo,
        nome=nome,
        setor_id=setor.id,
        aparencia=dados.aparencia,
        criado_por_id=ctx.usuario.id,
        descricao=(dados.descricao or "").strip() or None,
        tipo_ia=dados.tipo_ia,
        tempo_limite_min=dados.tempo_limite_min,
    )
    db.add(robo)
    db.commit()
    avisar_cadastro(ctx.cliente.id)
    return robo_json(robo)


class EdicaoRobo(BaseModel):
    nome: str | None = Field(default=None, min_length=1, max_length=120)
    setor: str | None = Field(default=None, min_length=1, max_length=80)
    aparencia: Aparencia | None = None
    # sent = changed (null clears: no description, the type's default limit)
    descricao: str | None = Field(default=None, max_length=300)
    tipo_ia: Literal["autonoma", "assistida"] | None = None
    tempo_limite_min: int | None = Field(default=None, ge=0, le=TEMPO_LIMITE_MAX_MIN)


@router.put("/robos/{codigo}")
def editar_robo(
    codigo: str, dados: EdicaoRobo, ctx: Contexto = Depends(admin_do_cliente), db: Session = Depends(get_db)
):
    robo = achar_robo(db, ctx.cliente.id, codigo)
    if dados.nome is not None:
        robo.nome = dados.nome.strip() or robo.nome
    if dados.setor is not None:
        setor = achar_setor(db, ctx.cliente.id, dados.setor)
        if setor is None:
            raise HTTPException(400, "Setor não cadastrado.")
        robo.setor_id = setor.id
    if dados.aparencia is not None:
        robo.aparencia = dados.aparencia
    enviados = dados.model_fields_set
    if "descricao" in enviados:
        robo.descricao = (dados.descricao or "").strip() or None
    if "tipo_ia" in enviados:
        robo.tipo_ia = dados.tipo_ia
    if "tempo_limite_min" in enviados:
        robo.tempo_limite_min = dados.tempo_limite_min
    db.commit()
    db.refresh(robo)
    avisar_cadastro(ctx.cliente.id)
    return robo_json(robo)


@router.delete("/robos/{codigo}")
def excluir_robo(codigo: str, ctx: Contexto = Depends(admin_do_cliente), db: Session = Depends(get_db)):
    db.delete(achar_robo(db, ctx.cliente.id, codigo))
    db.commit()
    avisar_cadastro(ctx.cliente.id)
    return {"ok": True}


class EventoTeste(BaseModel):
    status: Literal["idle", "working", "success", "error"]


@router.post("/robos/{codigo}/teste", status_code=204)
def evento_de_teste(
    codigo: str, dados: EventoTeste, ctx: Contexto = Depends(admin_do_cliente), db: Session = Depends(get_db)
):
    """The admin's "send a test event" button: same effect as a robot's
    POST /api/eventos, authenticated by the session instead of a token, and
    marked as a test in the robot's history."""
    robo = db.scalar(
        select(Robo)
        .where(Robo.cliente_id == ctx.cliente.id, Robo.codigo == codigo)
        .options(joinedload(Robo.setor))
    )
    if robo is None:
        raise HTTPException(404, "Robô não encontrado.")
    registrar_evento(
        db, robo, dados.status, f"{MENSAGEM_TESTE} por {ctx.usuario.nome}", conta_economia=False, alertar=False
    )
    return Response(status_code=204)


# ---- events ---------------------------------------------------------------


# statuses a stored event can have (the connector adds waiting/abandoned)
STATUS_HISTORICO = ("idle", "working", "waiting", "success", "error", "abandoned")


@router.get("/eventos")
def listar_eventos(
    robo_id: str | None = None,
    limite: int = 500,
    status: str | None = None,
    desde: date | None = None,
    ate: date | None = None,
    antes_de: int | None = None,
    ctx: Contexto = Depends(com_cliente),
    db: Session = Depends(get_db),
):
    """Most recent events of this client, oldest first.

    Filters for the robot's history: `status` (comma separated), `desde` and
    `ate` (days in Brasília time, both included) and `antes_de` (an event
    id: only older events, to load more)."""
    consulta = (
        select(Evento)
        .where(Evento.cliente_id == ctx.cliente.id)
        .options(joinedload(Evento.robo).joinedload(Robo.setor))
        .order_by(Evento.timestamp.desc(), Evento.id.desc())
        .limit(max(1, min(limite, 2000)))
    )
    if robo_id:
        consulta = consulta.join(Robo, Robo.id == Evento.robo_id).where(Robo.codigo == robo_id)
    if status:
        escolhidos = {x.strip() for x in status.split(",") if x.strip()}
        if not escolhidos or not escolhidos <= set(STATUS_HISTORICO):
            raise HTTPException(400, "Status inválido.")
        consulta = consulta.where(Evento.status.in_(escolhidos))
    if desde:
        consulta = consulta.where(Evento.timestamp >= inicio_do_dia_utc(desde))
    if ate:
        consulta = consulta.where(Evento.timestamp < inicio_do_dia_utc(ate + timedelta(days=1)))
    if antes_de is not None:
        # the cursor is read inside this client only: another client's id finds nothing
        ref = db.scalar(select(Evento).where(Evento.id == antes_de, Evento.cliente_id == ctx.cliente.id))
        if ref is None:
            return []
        consulta = consulta.where(
            or_(Evento.timestamp < ref.timestamp, and_(Evento.timestamp == ref.timestamp, Evento.id < ref.id))
        )
    eventos = list(db.scalars(consulta))
    eventos.reverse()
    return [evento_json(e.robo, e) for e in eventos]


class EventoRobo(BaseModel):
    robo_id: str = Field(min_length=1, max_length=60)
    status: Literal["idle", "working", "success", "error"]
    mensagem: str | None = Field(default=None, max_length=MENSAGEM_MAX * 4)
    # items processed in the run (for "per item" savings); 0 = nothing to do
    quantidade: int | None = Field(default=None, ge=0, le=10_000_000)
    # the robot's id for this event: a resend with the same id is stored once
    id_envio: str | None = Field(default=None, max_length=64)


@router.post("/eventos", status_code=204)
def receber_evento(
    dados: EventoRobo,
    request: Request,
    x_token: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    """Called by the robots. The token identifies the client. Events over the
    client's or the robot's limit (limites.py) are refused with 429 before any
    database access, so a robot in a loop doesn't slow down other clients."""
    lim = limitador
    codigo = dados.robo_id.strip()
    token_hash = sha256(x_token.strip()) if x_token and x_token.strip() else ""
    # a token in use is remembered, so most events need no token query;
    # revoking it forgets it at once (api_admin.revogar_token)
    info = lim.token_conhecido(token_hash) if token_hash else None
    if info is None:
        ip = ip_cliente(request)
        if not lim.valido_recente(token_hash) and (espera := lim.ip_bloqueado(ip)):
            raise _muitos_eventos(espera, "Muitas tentativas com token inválido. Aguarde e confira o token.")
        token = cliente_do_token(db, x_token)
        if token is None:
            lim.esquecer_token(token_hash)
            lim.falha_de_token(ip)
            raise HTTPException(401, "Token ausente, inválido ou revogado.")
        limite = db.scalar(select(Cliente.limite_eventos_min).where(Cliente.id == token.cliente_id))
        info = InfoToken(token.id, token.cliente_id, limite or LIMITE_PADRAO_MIN)
        lim.lembrar_token(token_hash, info)

    if lim.repetido(info.cliente_id, codigo, dados.status, dados.mensagem):
        return Response(status_code=204)
    espera = lim.permitir(info, codigo)
    if espera:
        anotar_barrados(db, info.cliente_id, codigo)
        raise _muitos_eventos(
            espera, "Limite de eventos excedido. Confira se o robô não está enviando eventos em loop."
        )

    lim.lembrar_token(token_hash, info)  # keeps a token in use remembered
    robo = db.scalar(
        select(Robo)
        .where(Robo.cliente_id == info.cliente_id, Robo.codigo == codigo)
        .options(joinedload(Robo.setor))
    )
    if robo is None:
        raise HTTPException(404, f"Robô '{dados.robo_id}' não cadastrado para este cliente.")
    id_envio = (dados.id_envio or "").strip()
    if id_envio and not lim.marcar_envio(info.cliente_id, id_envio):
        return Response(status_code=204)  # a resend of an event already stored
    if lim.gravar_uso(info.token_id):
        db.execute(update(TokenApi).where(TokenApi.id == info.token_id).values(ultimo_uso_em=utcnow()))
    try:
        registrar_evento(db, robo, dados.status, dados.mensagem, dados.quantidade)
    except Exception:
        if id_envio:
            lim.desmarcar_envio(info.cliente_id, id_envio)
        raise
    lim.registrar_aceito(info.cliente_id, codigo, dados.status, dados.mensagem)
    return Response(status_code=204)


def _muitos_eventos(espera: float, mensagem: str) -> HTTPException:
    return HTTPException(429, mensagem, headers={"Retry-After": str(max(1, math.ceil(espera)))})


# ---- live updates ---------------------------------------------------------


WS_CONFERIR_S = 60  # an open office re-checks its session/TV this often (access cut = closed)


def _cliente_do_acesso(token: str | None, host: str | None) -> tuple[int, int | None] | None:
    """(client id, TV id) the cookie still gives at this address, or None."""
    with SessionLocal() as db:
        try:
            ctx = resolver_contexto(db, token, host, renovar_admin=False)
        except AcessoNegado:
            return None
        if ctx.cliente is None:
            return None
        return ctx.cliente.id, (ctx.tela.id if ctx.tela else None)


@router.websocket("/ws")
async def ws_escritorio(websocket: WebSocket):
    token, host = websocket.cookies.get(COOKIE_NAME), websocket.headers.get("host")
    with SessionLocal() as db:
        try:
            ctx = resolver_contexto(db, token, host)
        except AcessoNegado:
            await websocket.close(code=4401)
            return
        if ctx.cliente is None:
            await websocket.close(code=4409)
            return
        cliente_id = ctx.cliente.id
        tela_id = ctx.tela.id if ctx.tela else None

    await websocket.accept()
    hub.entrar(cliente_id, websocket)
    if tela_id:
        hub.tela_entrou(tela_id)

    async def conferir_acesso() -> None:
        # a logout, a password change, a deleted user or a disconnected TV ends the session in
        # the database; without this the open office would keep receiving events
        while True:
            await asyncio.sleep(WS_CONFERIR_S)
            if await run_in_threadpool(_cliente_do_acesso, token, host) != (cliente_id, tela_id):
                hub.sair(cliente_id, websocket)
                await websocket.close(code=4401)
                return

    vigia = asyncio.create_task(conferir_acesso())
    try:
        while True:
            await websocket.receive_text()
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        vigia.cancel()
        hub.sair(cliente_id, websocket)
        if tela_id:
            hub.tela_saiu(tela_id)
