"""Operations shared by the API, the simulator and the startup seed."""

import json
import logging
import re
import secrets
import unicodedata
from datetime import timedelta, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

import alertas_erro
import config
from auth import PERFIL_COLMEIA, hash_senha
from db import AcessoLogin, Cliente, Evento, RedefinicaoSenha, Robo, Sessao, Setor, Usuario, VerificacaoEmail, iso, utcnow
from limites import limitador
from metricas import reconstruir_resumos, somar_no_resumo
from realtime import hub

log = logging.getLogger("colmeia.eventos")

STATUS_VALIDOS = ("idle", "working", "success", "error")
# only from AI runs (conector_mcp): waiting for the person to approve, and a
# run that ended without an answer (the person gave up). Neither counts as a
# success or an error anywhere.
STATUS_IA = ("waiting", "abandoned")
CODIGO_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,59}$")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,38}[a-z0-9]$")
MENSAGEM_MAX = 500


def slugify(texto: str, separador: str = "_") -> str:
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", separador, sem_acento.lower()).strip(separador)


def sugerir_codigo(db: Session, cliente_id: int, nome: str) -> str:
    """'Robô Conciliação' -> 'rpa_robo_conciliacao' (adds _2, _3... if taken)."""
    base = slugify(nome) or "robo"
    if not base.startswith("rpa_"):
        base = f"rpa_{base}"
    base = base[:56]
    codigo, n = base, 2
    while db.scalar(select(Robo.id).where(Robo.cliente_id == cliente_id, Robo.codigo == codigo)):
        codigo, n = f"{base}_{n}", n + 1
    return codigo


def achar_setor(db: Session, cliente_id: int, nome: str) -> Setor | None:
    """Case-insensitive lookup within one client."""
    return db.scalar(
        select(Setor).where(Setor.cliente_id == cliente_id, func.lower(Setor.nome) == nome.strip().lower())
    )


def evento_json(robo: Robo, ev: Evento) -> dict:
    return {
        "id": ev.id,
        "robo_id": robo.codigo,
        "setor": robo.setor.nome,
        "status": ev.status,
        "mensagem": ev.mensagem,
        "quantidade": ev.quantidade,
        "timestamp": iso(ev.timestamp),
    }


# Self sign-up clients still waiting for their first real event
# (primeiros_passos.py). Kept in memory so the event path only pays a set
# lookup; loaded at startup.
AGUARDANDO_PRIMEIRO_EVENTO: set[int] = set()
ORIGEM_EXEMPLO = "exemplo"


def _marcar_primeiro_evento(db: Session, cliente_id: int, agora) -> None:
    """The client's first real event: note when, and the example robot
    leaves the office (its events go with it). Caller commits."""
    cliente = db.get(Cliente, cliente_id)
    if cliente is not None and cliente.primeiro_evento_em is None:
        cliente.primeiro_evento_em = agora
    for exemplo in db.scalars(select(Robo).where(Robo.cliente_id == cliente_id, Robo.origem == ORIGEM_EXEMPLO)):
        db.delete(exemplo)


def registrar_evento(
    db: Session,
    robo: Robo,
    status: str,
    mensagem: str | None = None,
    quantidade: int | None = None,
    *,
    conta_economia: bool = True,
    alertar: bool = True,
) -> dict:
    """Stores the event, updates the robot's status and daily counts, and
    tells the client's open screens. Test events from the admin page pass
    conta_economia=False so they never show up as savings. An error notes an
    e-mail alert to the admins (alertas_erro.py) unless alertar=False (the
    test button, the example robot, the simulator)."""
    agora = utcnow()
    ev = Evento(
        cliente_id=robo.cliente_id,
        robo_id=robo.id,
        status=status,
        mensagem=(mensagem or None) and mensagem[:MENSAGEM_MAX],
        quantidade=quantidade,
        timestamp=agora,
    )
    robo.status = status
    robo.status_em = agora
    db.add(ev)
    if conta_economia:
        somar_no_resumo(db, robo, status, quantidade, agora)
    primeiro = (
        conta_economia and robo.cliente_id in AGUARDANDO_PRIMEIRO_EVENTO and robo.origem != ORIGEM_EXEMPLO
    )
    if primeiro:
        _marcar_primeiro_evento(db, robo.cliente_id, agora)
    db.commit()
    payload = evento_json(robo, ev)
    hub.publicar(robo.cliente_id, payload)
    if primeiro:
        AGUARDANDO_PRIMEIRO_EVENTO.discard(robo.cliente_id)
        avisar_cadastro(robo.cliente_id)
    if status == "error" and alertar and robo.origem != ORIGEM_EXEMPLO:
        alertas_erro.anotar(robo, ev.mensagem)
    return payload


# ---- event limits (limites.py) ---------------------------------------------

BARRADOS_EPISODIO = timedelta(hours=24)


def anotar_barrados(db: Session, cliente_id: int, codigo: str) -> None:
    """Counts a refused event and writes the count to the robot at most once
    a minute (the rest is written by gravar_barrados_pendentes)."""
    total = limitador.contar_barrado(cliente_id, codigo)
    if total:
        _somar_barrados(db, cliente_id, codigo, total)
        db.commit()


def gravar_barrados_pendentes(db: Session) -> int:
    """Writes the refused events still only counted in memory. Called every
    minute by main.py."""
    pendentes = limitador.pendentes()
    por_cliente: dict[int, dict[str, int]] = {}
    for cliente_id, codigo, total in pendentes:
        por_cliente.setdefault(cliente_id, {})[codigo] = total
    # one query per client, however many ids (made-up ones included) were refused
    for cliente_id, totais in por_cliente.items():
        for robo in db.scalars(select(Robo).where(Robo.cliente_id == cliente_id, Robo.codigo.in_(list(totais)))):
            _somar_no_robo(robo, totais[robo.codigo])
    if pendentes:
        db.commit()
    return len(pendentes)


def _somar_barrados(db: Session, cliente_id: int, codigo: str, total: int) -> None:
    """Adds refused events to the robot, for the warning in the admin. Caller
    commits."""
    robo = db.scalar(select(Robo).where(Robo.cliente_id == cliente_id, Robo.codigo == codigo))
    if robo is not None:
        _somar_no_robo(robo, total)


def _somar_no_robo(robo: Robo, total: int) -> None:
    """A new episode starts when the last refusal is more than a day old."""
    cliente_id, codigo = robo.cliente_id, robo.codigo
    agora = utcnow()
    anterior = robo.limite_barrado_em
    if anterior is not None and anterior.tzinfo is None:
        anterior = anterior.replace(tzinfo=timezone.utc)
    recente = anterior is not None and agora - anterior < BARRADOS_EPISODIO
    robo.limite_barrados = (robo.limite_barrados or 0) + total if recente else total
    robo.limite_barrado_em = agora
    log.warning(
        "limite de eventos: cliente %s, robô %s, %s evento(s) recusado(s)", cliente_id, codigo, total
    )


def aviso_limite(r: Robo) -> dict | None:
    """Events refused for going over the limit in the last day, or None."""
    em = r.limite_barrado_em
    if em is None or not r.limite_barrados:
        return None
    if em.tzinfo is None:
        em = em.replace(tzinfo=timezone.utc)
    if utcnow() - em > BARRADOS_EPISODIO:
        return None
    return {"recusados": r.limite_barrados, "ultimo": iso(em)}


def avisar_cadastro(cliente_id: int) -> None:
    """Tells that client's open screens to rebuild the office."""
    hub.publicar(cliente_id, {"tipo": "cadastro"})


def limpar_eventos_antigos(db: Session) -> int:
    total = 0
    for cliente in db.scalars(select(Cliente)):
        limite = utcnow() - timedelta(days=max(1, cliente.retencao_dias))
        res = db.execute(delete(Evento).where(Evento.cliente_id == cliente.id, Evento.timestamp < limite))
        total += res.rowcount or 0
    db.commit()
    return total


ACESSOS_RETENCAO_DIAS = 90


def limpar_acessos_antigos(db: Session) -> int:
    """Login history older than 90 days, and sessions, password reset and
    e-mail confirmation links that already expired."""
    agora = utcnow()
    acessos = db.execute(delete(AcessoLogin).where(AcessoLogin.criado_em < agora - timedelta(days=ACESSOS_RETENCAO_DIAS)))
    db.execute(delete(Sessao).where(Sessao.expira_em < agora))
    db.execute(delete(RedefinicaoSenha).where(RedefinicaoSenha.expira_em < agora))
    db.execute(delete(VerificacaoEmail).where(VerificacaoEmail.expira_em < agora))
    db.commit()
    return acessos.rowcount or 0


def preparar_banco(db: Session) -> None:
    """First start: create the first Colmeia RPA admin and, optionally, the
    demo client from seed.json."""
    if db.scalar(select(func.count(Usuario.id))) == 0:
        senha = config.ADMIN_PASSWORD or secrets.token_urlsafe(12)
        db.add(
            Usuario(
                email=config.ADMIN_EMAIL,
                nome="Administrador Colmeia RPA",
                senha_hash=hash_senha(senha),
                perfil=PERFIL_COLMEIA,
            )
        )
        db.commit()
        if config.ADMIN_PASSWORD:
            print(f"[monitor] Admin Colmeia RPA criado: {config.ADMIN_EMAIL}")
        else:
            print(f"[monitor] Admin Colmeia RPA criado: {config.ADMIN_EMAIL} / senha: {senha}")
            print("[monitor] Troque essa senha em Administração > Minha conta.")

    if config.SINGLE_TENANT and db.scalar(select(Cliente.id).where(Cliente.slug == config.SINGLE_TENANT)) is None:
        # a single-company install: every address belongs to this client, so it must exist before
        # anyone can log in (there is no other address to create it from)
        nome = config.NOME_EMPRESA or config.SINGLE_TENANT.replace("-", " ").title()
        db.add(Cliente(slug=config.SINGLE_TENANT, nome=nome))
        db.commit()
        print(f"[monitor] Empresa '{nome}' criada para SINGLE_TENANT={config.SINGLE_TENANT}.")

    if config.SEED_DEMO and db.scalar(select(func.count(Cliente.id))) == 0:
        cliente = Cliente(slug="demo", nome="Empresa Demo", cor="#1f6feb")
        db.add(cliente)
        db.flush()
        seed = json.loads((config.BACKEND_DIR / "seed.json").read_text(encoding="utf-8"))
        setores: dict[str, Setor] = {}
        for r in seed:
            if r["setor"] not in setores:
                setores[r["setor"]] = Setor(cliente_id=cliente.id, nome=r["setor"])
                db.add(setores[r["setor"]])
                db.flush()
            db.add(Robo(cliente_id=cliente.id, codigo=r["id"], nome=r["nome"], setor_id=setores[r["setor"]].id))
        db.commit()
        print("[monitor] Cliente de demonstração 'demo' criado a partir de seed.json.")

    # savings metrics on a database that already had events
    dias = reconstruir_resumos(db)
    if dias:
        print(f"[monitor] Resumos diários montados a partir do histórico ({dias} dias de robô).")
