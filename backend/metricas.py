"""Savings metrics: how many hours of manual work each robot replaced, and
what that is worth.

Counts live in ResumoDiario (one row per robot and day, Brasília time),
updated on every success/error event and never deleted with the events, so
results can go back months. Hours and money are computed when asked, from
the robot's *current* settings: changing a cost or a time recalculates past
months too, which is what the client asked for.

Rules:
- only successful runs count; errors never do;
- a run that reports quantidade 0 processed nothing and never counts;
- "execucao" robots: each counted run is worth `minutos`;
- "item" robots: each reported item is worth `minutos`; runs without a
  quantity don't count and are reported as a warning.
"""

from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from db import ConfigMetricas, EconomiaRobo, Evento, FuncaoCusto, ResumoDiario, Robo

FUSO = ZoneInfo("America/Sao_Paulo")
PERIODOS = ("mes_atual", "mes_anterior", "3m", "6m", "12m")
# message of the admin page's test events, which never count as savings
MENSAGEM_TESTE = "Teste enviado pelo painel"
MAX_DIAS_PERSONALIZADO = 3 * 366


def inicio_do_dia_utc(dia: date) -> datetime:
    """Midnight of a Brasília day, in UTC."""
    return datetime(dia.year, dia.month, dia.day, tzinfo=FUSO).astimezone(timezone.utc)


def dia_local(quando: datetime) -> date:
    if quando.tzinfo is None:  # SQLite hands datetimes back naive (stored as UTC)
        quando = quando.replace(tzinfo=timezone.utc)
    return quando.astimezone(FUSO).date()


def hoje() -> date:
    return datetime.now(FUSO).date()


# ---- keeping the daily counts -------------------------------------------------


def _somar(linha: ResumoDiario, status: str, quantidade: int | None) -> None:
    if status == "error":
        linha.erros += 1
        return
    linha.sucessos += 1
    if quantidade is None:
        linha.sucessos_sem_quantidade += 1
    elif quantidade == 0:
        linha.sucessos_quantidade_zero += 1
    else:
        linha.itens += quantidade


def somar_no_resumo(db: Session, robo: Robo, status: str, quantidade: int | None, quando: datetime) -> None:
    """Adds one finished run to the robot's day. Caller commits."""
    if status not in ("success", "error"):
        return
    chave = {"robo_id": robo.id, "dia": dia_local(quando)}
    linha = db.get(ResumoDiario, chave)
    if linha is None:
        linha = ResumoDiario(
            cliente_id=robo.cliente_id,
            sucessos=0,
            erros=0,
            itens=0,
            sucessos_sem_quantidade=0,
            sucessos_quantidade_zero=0,
            **chave,
        )
        db.add(linha)
        try:
            # two events of the same robot at the same moment may both try to
            # create the day's row; the loser adds to the winner's
            with db.begin_nested():
                db.flush()
        except IntegrityError:
            linha = db.get(ResumoDiario, chave, populate_existing=True)
    _somar(linha, status, quantidade)


def reconstruir_resumos(db: Session) -> int:
    """First start with metrics: builds the daily counts from the events
    still kept. Only runs while there are no counts at all."""
    if db.scalar(select(func.count()).select_from(ResumoDiario)):
        return 0
    linhas: dict[tuple[int, date], ResumoDiario] = {}
    consulta = select(Evento).where(Evento.status.in_(("success", "error"))).options(joinedload(Evento.robo))
    for ev in db.scalars(consulta):
        if (ev.mensagem or "").startswith(MENSAGEM_TESTE):
            continue
        chave = (ev.robo_id, dia_local(ev.timestamp))
        linha = linhas.get(chave)
        if linha is None:
            linha = linhas[chave] = ResumoDiario(
                robo_id=ev.robo_id,
                dia=chave[1],
                cliente_id=ev.cliente_id,
                sucessos=0,
                erros=0,
                itens=0,
                sucessos_sem_quantidade=0,
                sucessos_quantidade_zero=0,
            )
        _somar(linha, ev.status, ev.quantidade)
    db.add_all(linhas.values())
    db.commit()
    return len(linhas)


# ---- periods ------------------------------------------------------------------


def _meses_antes(d: date, meses: int) -> date:
    ano, mes = divmod(d.year * 12 + (d.month - 1) - meses, 12)
    mes += 1
    return date(ano, mes, min(d.day, calendar.monthrange(ano, mes)[1]))


def resolver_periodo(periodo: str | None, de: date | None, ate: date | None) -> tuple[date, date]:
    """A preset ("hoje", "7d", "mes_atual", "mes_anterior", "3m", "6m",
    "12m", "ano") or a custom de/ate range, both days included. "Últimos N
    meses" and "7d" end today; "ano" is 1 January to today."""
    d = hoje()
    if periodo == "hoje":
        return d, d
    if periodo == "7d":
        return d - timedelta(days=6), d
    if periodo == "ano":
        return d.replace(month=1, day=1), d
    if periodo in (None, "", "mes_atual"):
        if de is None and ate is None:
            return d.replace(day=1), d
    if periodo == "mes_anterior":
        fim = d.replace(day=1) - timedelta(days=1)
        return fim.replace(day=1), fim
    if periodo in ("3m", "6m", "12m"):
        return _meses_antes(d, int(periodo[:-1])) + timedelta(days=1), d
    if de is None or ate is None:
        raise ValueError("Informe o início e o fim do período.")
    if de > ate:
        raise ValueError("O início do período precisa ser antes do fim.")
    if (ate - de).days > MAX_DIAS_PERSONALIZADO:
        raise ValueError("Escolha um período de até 3 anos.")
    return de, ate


def periodo_anterior(de: date, ate: date, ano_passado: bool = False) -> tuple[date, date]:
    """The period to compare with. Ranges starting on the 1st move back whole
    months (1-28 Oct -> 1-28 Sep; all of Sep -> all of Aug); any other range
    moves back by its own length. `ano_passado` (the "year so far" preset)
    compares with the same stretch of last year instead."""
    if ano_passado:
        return _meses_antes(de, 12), _meses_antes(ate, 12)
    if de.day == 1:
        meses = (ate.year * 12 + ate.month) - (de.year * 12 + de.month) + 1
        ultimo_dia = ate.day == calendar.monthrange(ate.year, ate.month)[1]
        fim = _meses_antes(ate, meses)
        if ultimo_dia:
            fim = fim.replace(day=calendar.monthrange(fim.year, fim.month)[1])
        return _meses_antes(de, meses), fim
    dias = (ate - de).days + 1
    fim = de - timedelta(days=1)
    return fim - timedelta(days=dias - 1), fim


# ---- results --------------------------------------------------------------------


def _minutos(eco: EconomiaRobo | None, sucessos: int, quantidade_zero: int, itens: int) -> float:
    """Manual minutes a robot saved: per successful run that had work, or per
    item reported."""
    if eco is None:
        return 0.0
    if eco.modo == "execucao":
        return (sucessos - quantidade_zero) * eco.minutos
    if eco.modo == "item":
        return itens * eco.minutos
    return 0.0


def _inicio_do_grupo(d: date, granularidade: str) -> date:
    if granularidade == "semana":
        return d - timedelta(days=d.weekday())  # Monday
    if granularidade == "mes":
        return d.replace(day=1)
    return d


def _serie(db: Session, cliente_id: int, de: date, ate: date, economias: dict, custos: dict, mostrar_valor: bool) -> dict:
    """Hours (and R$) per day, week or month of the period, for the chart."""
    dias = (ate - de).days + 1
    granularidade = "dia" if dias <= 31 else "semana" if dias <= 120 else "mes"
    pontos: dict[date, dict] = {}
    d = _inicio_do_grupo(de, granularidade)
    while d <= ate:
        pontos[d] = {"inicio": d.isoformat(), "horas": 0.0, "valor_centavos": 0.0}
        if granularidade == "dia":
            d += timedelta(days=1)
        elif granularidade == "semana":
            d += timedelta(days=7)
        else:
            d = _meses_antes(d, -1)
    consulta = select(
        ResumoDiario.robo_id,
        ResumoDiario.dia,
        ResumoDiario.sucessos,
        ResumoDiario.sucessos_quantidade_zero,
        ResumoDiario.itens,
    ).where(ResumoDiario.cliente_id == cliente_id, ResumoDiario.dia >= de, ResumoDiario.dia <= ate)
    for robo_id, dia, sucessos, qtd_zero, itens in db.execute(consulta):
        eco = economias.get(robo_id)
        horas = _minutos(eco, sucessos or 0, qtd_zero or 0, itens or 0) / 60
        if not horas:
            continue
        ponto = pontos[_inicio_do_grupo(dia, granularidade)]
        ponto["horas"] += horas
        custo = custos.get(eco.funcao_id) if eco.funcao_id else None
        if custo is not None:
            ponto["valor_centavos"] += horas * custo
    lista = []
    for p in pontos.values():
        item = {"inicio": p["inicio"], "horas": round(p["horas"], 2)}
        if mostrar_valor:
            item["valor_centavos"] = round(p["valor_centavos"])
        lista.append(item)
    return {"granularidade": granularidade, "pontos": lista}



def config_do_cliente(db: Session, cliente_id: int) -> ConfigMetricas:
    cfg = db.get(ConfigMetricas, cliente_id)
    return cfg or ConfigMetricas(cliente_id=cliente_id, mostrar_valor_visualizador=False)


def calcular(
    db: Session, cliente_id: int, de: date, ate: date, mostrar_valor: bool, *, com_serie: bool = False
) -> dict:
    """Results of one client for a period. Without `mostrar_valor` no money
    figure leaves the server, and the hourly costs never do."""
    contagens = {
        r.robo_id: r
        for r in db.execute(
            select(
                ResumoDiario.robo_id,
                func.sum(ResumoDiario.sucessos).label("sucessos"),
                func.sum(ResumoDiario.erros).label("erros"),
                func.sum(ResumoDiario.itens).label("itens"),
                func.sum(ResumoDiario.sucessos_sem_quantidade).label("sem_quantidade"),
                func.sum(ResumoDiario.sucessos_quantidade_zero).label("quantidade_zero"),
            )
            .where(ResumoDiario.cliente_id == cliente_id, ResumoDiario.dia >= de, ResumoDiario.dia <= ate)
            .group_by(ResumoDiario.robo_id)
        )
    }
    economias = {e.robo_id: e for e in db.scalars(select(EconomiaRobo).where(EconomiaRobo.cliente_id == cliente_id))}
    custos = {
        f.id: f.custo_hora_centavos
        for f in db.scalars(select(FuncaoCusto).where(FuncaoCusto.cliente_id == cliente_id))
    }
    robos = db.scalars(
        select(Robo).where(Robo.cliente_id == cliente_id).options(joinedload(Robo.setor)).order_by(Robo.setor_id, Robo.id)
    )

    linhas = []
    for robo in robos:
        c = contagens.get(robo.id)
        sucessos = int(c.sucessos or 0) if c else 0
        erros = int(c.erros or 0) if c else 0
        itens = int(c.itens or 0) if c else 0
        sem_qtd = int(c.sem_quantidade or 0) if c else 0
        qtd_zero = int(c.quantidade_zero or 0) if c else 0
        eco = economias.get(robo.id)

        horas = _minutos(eco, sucessos, qtd_zero, itens) / 60

        linha = {
            "id": robo.codigo,
            "nome": robo.nome,
            "setor": robo.setor.nome,
            "configurado": eco is not None,
            "modo": eco.modo if eco else None,
            "execucoes": sucessos,
            "erros": erros,
            "itens": itens,
            "horas": round(horas, 2),
            # "item" robots: runs that didn't say how many items they did
            "sem_quantidade": sem_qtd if eco and eco.modo == "item" else 0,
        }
        if mostrar_valor:
            custo = custos.get(eco.funcao_id) if eco and eco.funcao_id else None
            linha["valor_centavos"] = round(horas * custo) if custo is not None else None
            linha["sem_custo"] = eco is not None and custo is None
        linhas.append(linha)

    def somar(grupo: list[dict]) -> dict:
        total = {
            "execucoes": sum(l["execucoes"] for l in grupo),
            "erros": sum(l["erros"] for l in grupo),
            "horas": round(sum(l["horas"] for l in grupo), 2),
        }
        if mostrar_valor:
            total["valor_centavos"] = sum(l["valor_centavos"] or 0 for l in grupo)
        return total

    setores: dict[str, list[dict]] = {}
    for l in linhas:
        setores.setdefault(l["setor"], []).append(l)

    avisos = {
        "nao_configurados": sum(1 for l in linhas if not l["configurado"]),
        "sem_quantidade": sum(l["sem_quantidade"] for l in linhas),
    }
    if mostrar_valor:
        avisos["sem_custo"] = sum(1 for l in linhas if l.get("sem_custo"))
    resultado = {
        "periodo": {"de": de.isoformat(), "ate": ate.isoformat()},
        "mostra_valor": mostrar_valor,
        "total": somar(linhas),
        "robos": linhas,
        "setores": [{"nome": nome, **somar(grupo)} for nome, grupo in setores.items()],
        "avisos": avisos,
    }
    if com_serie:
        resultado["serie"] = _serie(db, cliente_id, de, ate, economias, custos, mostrar_valor)
    return resultado
