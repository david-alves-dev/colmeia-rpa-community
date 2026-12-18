"""E-mail to a client's admins when one of its robots ends with an error.

- Who gets it: every admin of the client whose `Usuario.alerta_erro` isn't
  False (Minha conta checkbox, `PUT /api/auth/preferencias`); on the free
  plan only the first of them (e-mail costs), like the weekly summary.
  Viewers and the Colmeia RPA team never get it.
- Grouped per robot in a JANELA (60 min) window: the first error is e-mailed
  right away; later errors of that robot inside the window are only counted,
  and when the window ends with more errors a single summary goes out ("falhou
  mais N vezes") and a new window starts. A robot that stopped failing gets
  nothing more. At most MAX_ALERTAS_DIA alerts per client per day (Brasília),
  so a robot in a loop can't use up Resend's daily quota.
- `servicos.registrar_evento` only calls `anotar` (memory, a lock, no
  database): e-mails go out from `rodada`, run every few seconds by
  `main.alertas_periodicos`. The windows live in memory (one replica): a
  restart forgets them, at worst one extra e-mail.
- Not alerted: the admin's test button, the example robot and the simulator
  (they pass `alertar=False` to `registrar_evento`).
"""

import logging
import threading
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

import config
import emails
from auth import PERFIL_ADMIN, endereco
from db import Cliente, Plano, Robo, SessionLocal, Usuario, utcnow
from metricas import FUSO
from planos import PLANO_GRATIS

log = logging.getLogger("colmeia.alertas")

JANELA = timedelta(minutes=60)
# seconds between rounds (main.alertas_periodicos); the tests turn it off
INTERVALO_S = 15
MAX_ALERTAS_DIA = 20
MENSAGEM_MAX = 300


@dataclass
class Janela:
    cliente_id: int
    inicio: datetime
    # the first error, still to be e-mailed
    primeira: tuple[datetime, str | None] | None
    # errors after the first, inside the window
    mais: int = 0
    ultima_mensagem: str | None = None


@dataclass
class _Estado:
    janelas: dict[int, Janela] = field(default_factory=dict)  # robot id -> window
    # client id -> (day, alerts sent that day)
    por_dia: dict[int, tuple[date, int]] = field(default_factory=dict)


_ESTADO = _Estado()
_TRAVA = threading.Lock()
relogio = utcnow


def anotar(robo: Robo, mensagem: str | None) -> None:
    """A robot reported an error (hot path: memory only)."""
    agora = relogio()
    with _TRAVA:
        janela = _ESTADO.janelas.get(robo.id)
        if janela is None:
            _ESTADO.janelas[robo.id] = Janela(robo.cliente_id, agora, (agora, mensagem))
        else:
            janela.mais += 1
            janela.ultima_mensagem = mensagem


def limpar() -> None:
    """Tests: forget every window and daily count."""
    with _TRAVA:
        _ESTADO.janelas.clear()
        _ESTADO.por_dia.clear()


def destinatarios(db: Session, cliente: Cliente) -> list[Usuario]:
    pessoas = list(
        db.scalars(
            select(Usuario)
            .where(
                Usuario.cliente_id == cliente.id,
                Usuario.perfil == PERFIL_ADMIN,
                or_(Usuario.alerta_erro.is_(None), Usuario.alerta_erro.is_(True)),
            )
            .order_by(Usuario.id)
        )
    )
    plano = db.get(Plano, cliente.plano_id) if cliente.plano_id else None
    gratis = plano is not None and plano.nome == PLANO_GRATIS[0]
    return pessoas[:1] if gratis else pessoas


def _hora(momento: datetime) -> str:
    return f"{momento.astimezone(FUSO):%H:%M}"


def _endereco_do_cliente(cliente: Cliente) -> str:
    esquema = "https" if config.COOKIE_SECURE else "http"
    if config.SINGLE_TENANT:
        return f"{esquema}://{config.BASE_DOMAIN}"
    return endereco(esquema, None, cliente.slug)


def montar(cliente: Cliente, robo: Robo, para: str, *, desde: datetime, vezes: int, mensagem: str | None) -> emails.Email:
    """`vezes` = 0 for the first error, N for the window's summary."""
    setor = f" ({robo.setor.nome})" if robo.setor else ""
    if vezes == 0:
        assunto = f"Robô com erro: {robo.nome} · {cliente.nome}"
        titulo = f"O robô {robo.nome} falhou"
        paragrafos = [f"O robô {robo.nome}{setor} terminou com erro às {_hora(desde)} (horário de Brasília)."]
    else:
        assunto = f"Robô ainda com erro: {robo.nome} · {cliente.nome}"
        titulo = f"O robô {robo.nome} continua falhando"
        paragrafos = [
            f"O robô {robo.nome}{setor} falhou mais {vezes} {'vez' if vezes == 1 else 'vezes'} desde as "
            f"{_hora(desde)} (horário de Brasília)."
        ]
    if mensagem:
        paragrafos.append(f"Mensagem do robô: {mensagem[:MENSAGEM_MAX]}")
    paragrafos.append(
        "Enquanto o erro continuar, você recebe no máximo um resumo por hora sobre este robô."
    )
    url = f"{_endereco_do_cliente(cliente)}/?robo={robo.codigo}"
    rodape = "Você recebe este alerta como administrador. Para não receber mais, desligue em Minha conta."
    return emails.Email(
        para=para,
        assunto=assunto,
        texto="\n\n".join([titulo, *paragrafos, f"Ver o robô: {url}", rodape]),
        html=emails.montar_html(titulo, paragrafos, ("Ver o robô", url), rodape),
    )


def _cabe_hoje(cliente_id: int, agora: datetime) -> bool:
    """Counts one alert for the client today, if it still fits."""
    hoje = agora.astimezone(FUSO).date()
    dia, total = _ESTADO.por_dia.get(cliente_id, (hoje, 0))
    if dia != hoje:
        total = 0
    if total >= MAX_ALERTAS_DIA:
        return False
    _ESTADO.por_dia[cliente_id] = (hoje, total + 1)
    return True


def _a_enviar(agora: datetime) -> list[tuple[int, int, datetime, int, str | None]]:
    """Takes what is due out of the windows: (client, robot, since, times,
    message); times = 0 is a first error."""
    devidos = []
    with _TRAVA:
        for robo_id, janela in list(_ESTADO.janelas.items()):
            if janela.primeira is not None:
                desde, mensagem = janela.primeira
                janela.primeira = None
                devidos.append((janela.cliente_id, robo_id, desde, 0, mensagem))
            if agora - janela.inicio >= JANELA:
                if janela.mais:
                    devidos.append((janela.cliente_id, robo_id, janela.inicio, janela.mais, janela.ultima_mensagem))
                    # still failing: a new window for the next summary
                    _ESTADO.janelas[robo_id] = Janela(janela.cliente_id, agora, None)
                else:
                    del _ESTADO.janelas[robo_id]
        devidos = [d for d in devidos if _cabe_hoje(d[0], agora)]
    return devidos


def rodada(db: Session) -> int:
    """Sends the due alerts. Returns how many e-mails went out."""
    agora = relogio()
    if not emails.ativo():
        with _TRAVA:
            _ESTADO.janelas.clear()
        return 0
    enviados = 0
    for cliente_id, robo_id, desde, vezes, mensagem in _a_enviar(agora):
        robo = db.get(Robo, robo_id)
        cliente = db.get(Cliente, cliente_id)
        if robo is None or cliente is None or robo.cliente_id != cliente.id:
            continue
        for pessoa in destinatarios(db, cliente):
            if emails.enviar(montar(cliente, robo, pessoa.email, desde=desde, vezes=vezes, mensagem=mensagem)):
                enviados += 1
    if enviados:
        log.info("alertas de erro: %s e-mail(s) enviados", enviados)
    return enviados


def rodar() -> int:
    with SessionLocal() as db:
        return rodada(db)
