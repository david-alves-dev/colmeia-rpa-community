"""First steps of a self sign-up account (cadastro.py): an example robot
works in the office until the client's first real robot event arrives.

- At sign-up the client gets a "Geral" sector and a "Robô de exemplo"
  (`Robo.origem="exemplo"`): it doesn't take a place in the plan
  (`planos.contar_robos`) and its simulated events never count as savings
  (`conta_economia=False`).
- It only works while someone has the client's office or dashboard open
  (`hub.conexoes`), so accounts nobody looks at cost nothing.
- The first real event (any robot but the example, counting as savings:
  `POST /api/eventos` or the AI connector; the admin's test button doesn't
  count) sets `Cliente.primeiro_evento_em` and removes the example robot
  (`servicos.registrar_evento`). Until then `/auth/me` says
  `primeiros_passos` and the admin opens the first-robot guide
  (admin.js `renderPrimeiroRobo`).
"""

import random
import threading
import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from db import Cliente, Robo, SessionLocal, Setor
from realtime import hub
from servicos import AGUARDANDO_PRIMEIRO_EVENTO, ORIGEM_EXEMPLO, registrar_evento

CODIGO_EXEMPLO = "robo-exemplo"
TAREFAS = [
    "Baixando notas fiscais do portal",
    "Conciliando o extrato bancário",
    "Lançando pedidos no ERP",
    "Conferindo boletos vencidos",
    "Atualizando a planilha de estoque",
]
ERROS = [
    "Portal da prefeitura fora do ar",
    "Senha do banco expirada",
]
relogio = time.monotonic

# example robot id -> (phase, when the next step happens)
_FASES: dict[int, tuple[str, float]] = {}
# one step at a time (it runs in a worker thread)
_TRAVA = threading.Lock()


def criar_exemplo(db: Session, cliente: Cliente) -> Robo:
    """The new account's first sector and its example robot. Caller commits."""
    setor = Setor(cliente_id=cliente.id, nome="Geral")
    db.add(setor)
    db.flush()
    robo = Robo(
        cliente_id=cliente.id,
        codigo=CODIGO_EXEMPLO,
        nome="Robô de exemplo",
        setor_id=setor.id,
        origem=ORIGEM_EXEMPLO,
        descricao="Mostra como um robô aparece no escritório. Sai sozinho quando o seu primeiro robô mandar um evento.",
    )
    db.add(robo)
    AGUARDANDO_PRIMEIRO_EVENTO.add(cliente.id)
    return robo


def carregar(db: Session) -> None:
    """At startup: the self sign-up clients still waiting for a first event."""
    consulta = select(Cliente.id).where(Cliente.origem == "cadastro", Cliente.primeiro_evento_em.is_(None))
    AGUARDANDO_PRIMEIRO_EVENTO.update(db.scalars(consulta))


def _proximo(robo: Robo, fase: str, agora: float) -> tuple[str, str | None, float]:
    """Status to send now, its message, and the next phase with its time."""
    if fase == "trabalhando":
        if random.random() < 0.1:
            return "error", random.choice(ERROS), agora + random.uniform(15, 25)
        return "success", None, agora + random.uniform(10, 20)
    return "working", random.choice(TAREFAS), agora + random.uniform(8, 15)


def passo() -> int:
    """Moves the example robots of the accounts someone is watching. Returns
    how many events it sent."""
    with _TRAVA:
        return _passo()


def _passo() -> int:
    agora = relogio()
    vistos = [c for c in list(AGUARDANDO_PRIMEIRO_EVENTO) if hub.conexoes.get(c)]
    if not vistos:
        return 0
    enviados = 0
    with SessionLocal() as db:
        consulta = select(Robo).where(Robo.cliente_id.in_(vistos), Robo.origem == ORIGEM_EXEMPLO)
        for robo in db.scalars(consulta).all():
            fase, quando = _FASES.get(robo.id, ("parado", 0.0))
            if agora < quando:
                continue
            status, mensagem, proximo = _proximo(robo, fase, agora)
            registrar_evento(db, robo, status, mensagem, conta_economia=False, alertar=False)
            _FASES[robo.id] = ("trabalhando" if status == "working" else "parado", proximo)
            enviados += 1
    # forget robots that left (first event, deleted)
    if len(_FASES) > 500:
        with SessionLocal() as db:
            vivos = set(db.scalars(select(Robo.id).where(Robo.origem == ORIGEM_EXEMPLO)))
        for robo_id in [r for r in _FASES if r not in vivos]:
            del _FASES[robo_id]
    return enviados
