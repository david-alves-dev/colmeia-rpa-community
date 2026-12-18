"""Savings metrics: results for everyone in the client, and the settings
behind them (reference costs per role, minutes per robot) for its admins.

Viewers get hours; money only when the client's admin allows it, and the
hourly costs never leave this module for them (see metricas.calcular).
"""

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from auth import Contexto, admin_do_cliente, com_cliente
from db import ConfigMetricas, EconomiaRobo, FuncaoCusto, Robo, get_db
from metricas import calcular, config_do_cliente, periodo_anterior, resolver_periodo
from realtime import hub

router = APIRouter(prefix="/api/metricas")

CUSTO_HORA_MAX_CENTAVOS = 100_000_00  # R$ 100 mil/h: anything above is a typo
MINUTOS_MAX = 100_000


def avisar_metricas(cliente_id: int) -> None:
    """Open office screens refresh the savings they show."""
    hub.publicar(cliente_id, {"tipo": "metricas"})


# ---- results ------------------------------------------------------------------


@router.get("/resultados")
def resultados(
    periodo: str | None = None,
    de: date | None = None,
    ate: date | None = None,
    ctx: Contexto = Depends(com_cliente),
    db: Session = Depends(get_db),
):
    try:
        inicio, fim = resolver_periodo(periodo, de, ate)
    except ValueError as e:
        raise HTTPException(400, str(e))
    mostrar_valor = ctx.pode_editar or config_do_cliente(db, ctx.cliente.id).mostrar_valor_visualizador
    resultado = calcular(db, ctx.cliente.id, inicio, fim, mostrar_valor, com_serie=True)
    # totals of the equivalent previous period, for the "vs." comparison
    ant_de, ant_ate = periodo_anterior(inicio, fim, ano_passado=periodo == "ano")
    anterior = calcular(db, ctx.cliente.id, ant_de, ant_ate, mostrar_valor)
    resultado["anterior"] = {"periodo": anterior["periodo"], "total": anterior["total"]}
    return resultado


# ---- reference costs per role (admins) ------------------------------------------


class NovaFuncao(BaseModel):
    nome: str = Field(min_length=1, max_length=80)
    custo_hora_centavos: int = Field(gt=0, le=CUSTO_HORA_MAX_CENTAVOS)


def achar_funcao(db: Session, cliente_id: int, funcao_id: int) -> FuncaoCusto:
    funcao = db.get(FuncaoCusto, funcao_id)
    if funcao is None or funcao.cliente_id != cliente_id:
        raise HTTPException(404, "Função não encontrada.")
    return funcao


@router.get("/funcoes")
def listar_funcoes(ctx: Contexto = Depends(admin_do_cliente), db: Session = Depends(get_db)):
    uso = dict(
        db.execute(
            select(EconomiaRobo.funcao_id, func.count())
            .where(EconomiaRobo.cliente_id == ctx.cliente.id)
            .group_by(EconomiaRobo.funcao_id)
        ).all()
    )
    funcoes = db.scalars(
        select(FuncaoCusto).where(FuncaoCusto.cliente_id == ctx.cliente.id).order_by(func.lower(FuncaoCusto.nome))
    )
    return [
        {"id": f.id, "nome": f.nome, "custo_hora_centavos": f.custo_hora_centavos, "robos": uso.get(f.id, 0)}
        for f in funcoes
    ]


def _nome_livre(db: Session, cliente_id: int, nome: str, exceto: int | None = None) -> None:
    consulta = select(FuncaoCusto.id).where(
        FuncaoCusto.cliente_id == cliente_id, func.lower(FuncaoCusto.nome) == nome.lower()
    )
    existente = db.scalar(consulta)
    if existente and existente != exceto:
        raise HTTPException(400, "Já existe uma função com esse nome.")


@router.post("/funcoes", status_code=201)
def criar_funcao(dados: NovaFuncao, ctx: Contexto = Depends(admin_do_cliente), db: Session = Depends(get_db)):
    nome = dados.nome.strip()
    if not nome:
        raise HTTPException(400, "Informe o nome da função.")
    _nome_livre(db, ctx.cliente.id, nome)
    funcao = FuncaoCusto(cliente_id=ctx.cliente.id, nome=nome, custo_hora_centavos=dados.custo_hora_centavos)
    db.add(funcao)
    db.commit()
    avisar_metricas(ctx.cliente.id)
    return {"id": funcao.id, "nome": funcao.nome, "custo_hora_centavos": funcao.custo_hora_centavos, "robos": 0}


@router.put("/funcoes/{funcao_id}")
def editar_funcao(
    funcao_id: int, dados: NovaFuncao, ctx: Contexto = Depends(admin_do_cliente), db: Session = Depends(get_db)
):
    funcao = achar_funcao(db, ctx.cliente.id, funcao_id)
    nome = dados.nome.strip()
    if not nome:
        raise HTTPException(400, "Informe o nome da função.")
    _nome_livre(db, ctx.cliente.id, nome, exceto=funcao.id)
    funcao.nome = nome
    funcao.custo_hora_centavos = dados.custo_hora_centavos
    db.commit()
    avisar_metricas(ctx.cliente.id)
    return {"ok": True}


@router.delete("/funcoes/{funcao_id}")
def excluir_funcao(funcao_id: int, ctx: Contexto = Depends(admin_do_cliente), db: Session = Depends(get_db)):
    # robots pointing to it keep their minutes and just lose the cost (SET NULL)
    db.delete(achar_funcao(db, ctx.cliente.id, funcao_id))
    db.commit()
    avisar_metricas(ctx.cliente.id)
    return {"ok": True}


# ---- minutes per robot (admins) ---------------------------------------------------


@router.get("/robos")
def listar_economia_robos(ctx: Contexto = Depends(admin_do_cliente), db: Session = Depends(get_db)):
    economias = {e.robo_id: e for e in db.scalars(select(EconomiaRobo).where(EconomiaRobo.cliente_id == ctx.cliente.id))}
    robos = db.scalars(
        select(Robo).where(Robo.cliente_id == ctx.cliente.id).options(joinedload(Robo.setor)).order_by(Robo.setor_id, Robo.id)
    )
    resposta = []
    for r in robos:
        e = economias.get(r.id)
        resposta.append(
            {
                "id": r.codigo,
                "nome": r.nome,
                "setor": r.setor.nome,
                "modo": e.modo if e else None,
                "minutos": e.minutos if e else None,
                "funcao_id": e.funcao_id if e else None,
            }
        )
    return resposta


class EconomiaDoRobo(BaseModel):
    # None = not configured (the robot shows no savings)
    modo: Literal["execucao", "item"] | None = None
    minutos: float | None = Field(default=None, gt=0, le=MINUTOS_MAX)
    funcao_id: int | None = None


@router.put("/robos/{codigo}")
def salvar_economia_robo(
    codigo: str, dados: EconomiaDoRobo, ctx: Contexto = Depends(admin_do_cliente), db: Session = Depends(get_db)
):
    robo = db.scalar(select(Robo).where(Robo.cliente_id == ctx.cliente.id, Robo.codigo == codigo))
    if robo is None:
        raise HTTPException(404, "Robô não encontrado.")
    atual = db.get(EconomiaRobo, robo.id)
    if dados.modo is None:
        if atual is not None:
            db.delete(atual)
            db.commit()
        avisar_metricas(ctx.cliente.id)
        return {"ok": True}
    if dados.minutos is None:
        raise HTTPException(400, "Informe quantos minutos uma pessoa levaria.")
    if dados.funcao_id is not None:
        achar_funcao(db, ctx.cliente.id, dados.funcao_id)
    if atual is None:
        atual = EconomiaRobo(robo_id=robo.id, cliente_id=ctx.cliente.id)
        db.add(atual)
    atual.modo = dados.modo
    atual.minutos = dados.minutos
    atual.funcao_id = dados.funcao_id
    db.commit()
    avisar_metricas(ctx.cliente.id)
    return {"ok": True}


# ---- client options (admins) ---------------------------------------------------


class OpcoesMetricas(BaseModel):
    mostrar_valor_visualizador: bool


@router.get("/config")
def ler_config(ctx: Contexto = Depends(admin_do_cliente), db: Session = Depends(get_db)):
    return {"mostrar_valor_visualizador": config_do_cliente(db, ctx.cliente.id).mostrar_valor_visualizador}


@router.put("/config")
def salvar_config(dados: OpcoesMetricas, ctx: Contexto = Depends(admin_do_cliente), db: Session = Depends(get_db)):
    cfg = db.get(ConfigMetricas, ctx.cliente.id)
    if cfg is None:
        cfg = ConfigMetricas(cliente_id=ctx.cliente.id)
        db.add(cfg)
    cfg.mostrar_valor_visualizador = dados.mostrar_valor_visualizador
    db.commit()
    avisar_metricas(ctx.cliente.id)
    return {"mostrar_valor_visualizador": cfg.mostrar_valor_visualizador}
