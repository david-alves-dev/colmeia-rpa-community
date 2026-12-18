"""The weekly savings e-mail: every Monday morning (Brasília), each client's
admins get last week's hours and R$ saved, the comparison with the week
before and the robot that saved the most.

- Same numbers as the dashboard (`metricas.calcular`, `ResumoDiario`).
- Only clients that had runs in the week; the week is marked on the client
  (`Cliente.resumo_semana`) whether it was sent or skipped, so a restart
  never sends it twice.
- Sent from Monday 8:00 to Wednesday, a few clients per round
  (`main.resumos_periodicos`, every 10 min) and at most MAX_CLIENTES_DIA a
  day, to stay inside Resend's daily limit; what is left goes the next day.
- Free plan ("Grátis"): only its first admin, with an upgrade line. Paid
  plans: every admin who didn't unsubscribe.
- Unsubscribe: Minha conta, or the e-mail's link (`descadastrar.html#t=`,
  the per-person `Usuario.token_descadastro`; it only switches the summary
  off), which also goes in the List-Unsubscribe header (one-click POST).
"""

import asyncio
import logging
import secrets
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

import cadastro
import config
import emails
from auth import PERFIL_ADMIN, PERFIL_COLMEIA, Contexto, contexto, endereco
from db import Cliente, Plano, SessionLocal, Usuario, get_db, utcnow
from metricas import FUSO, calcular
from planos import PLANO_GRATIS, contar_robos

log = logging.getLogger("colmeia.resumo")
router = APIRouter(prefix="/api")

HORA_ENVIO = 8
# Monday (0) to Wednesday (2): a summary later than that is stale
ULTIMO_DIA = 2
MAX_CLIENTES_RODADA = 10
MAX_CLIENTES_DIA = 60


def semana_passada(hoje: date) -> tuple[date, date]:
    """Monday and Sunday of the week before `hoje`'s."""
    segunda = hoje - timedelta(days=hoje.weekday() + 7)
    return segunda, segunda + timedelta(days=6)


def _horas(valor: float) -> str:
    texto = f"{valor:.1f}".replace(".", ",")
    return texto[:-2] if texto.endswith(",0") else texto


def _reais(centavos: int) -> str:
    inteiro = f"{round(centavos / 100):,}".replace(",", ".")
    return f"R$\u00a0{inteiro}"  # no line break between "R$" and the number


def _variacao(atual: float, anterior: float) -> str | None:
    if anterior <= 0:
        return None
    pct = round((atual - anterior) / anterior * 100)
    if pct == 0:
        return "igual à semana anterior"
    return f"{'+' if pct > 0 else ''}{pct}% em relação à semana anterior"


def destinatarios(db: Session, cliente: Cliente, gratis: bool) -> list[Usuario]:
    consulta = (
        select(Usuario)
        .where(
            Usuario.cliente_id == cliente.id,
            Usuario.perfil == PERFIL_ADMIN,
            or_(Usuario.resumo_semanal.is_(None), Usuario.resumo_semanal.is_(True)),
        )
        .order_by(Usuario.id)
    )
    pessoas = list(db.scalars(consulta))
    return pessoas[:1] if gratis else pessoas


def _token(db: Session, usuario: Usuario) -> str:
    if not usuario.token_descadastro:
        usuario.token_descadastro = secrets.token_urlsafe(32)
        db.commit()
    return usuario.token_descadastro


def montar(db: Session, cliente: Cliente, usuario: Usuario, semana: tuple[date, date], base: str, gratis: bool) -> emails.Email:
    de, ate = semana
    atual = calcular(db, cliente.id, de, ate, True)
    anterior = calcular(db, cliente.id, de - timedelta(days=7), ate - timedelta(days=7), True)
    total, total_ant = atual["total"], anterior["total"]

    periodo = f"{de:%d/%m} a {ate:%d/%m}"
    titulo = "Sua semana na Colmeia RPA"
    destaques = [("execuções com sucesso", str(total["execucoes"]))]
    paragrafos = [f"Olá, {usuario.nome}. Este é o resumo dos robôs de {cliente.nome} de {periodo}."]
    if total["horas"] > 0:
        destaques.append(("horas economizadas", _horas(total["horas"])))
        if total.get("valor_centavos"):
            destaques.append(("economizados", _reais(total["valor_centavos"])))
        variacao = _variacao(total["horas"], total_ant["horas"])
        if variacao:
            paragrafos.append(f"Economia em horas: {variacao}.")
        melhor = max(atual["robos"], key=lambda r: r["horas"])
        if melhor["horas"] > 0:
            paragrafos.append(f"O robô que mais economizou foi {melhor['nome']}: {_horas(melhor['horas'])} horas.")
    else:
        paragrafos.append(
            "Para ver as horas e os reais economizados, diga quanto tempo uma pessoa levaria para fazer o "
            "trabalho de cada robô em Administração > Tempo por robô."
        )
    if total["erros"]:
        paragrafos.append(f"Execuções com erro na semana: {total['erros']}.")
    if gratis:
        nome, limite = PLANO_GRATIS
        usados = contar_robos(db, cliente.id)
        paragrafos.append(
            f"Você está usando {usados} de {limite} robôs do plano {nome}. Quer acompanhar mais automações? "
            f"Conheça os planos em {config.BASE_DOMAIN}/#planos."
        )

    url_descadastro = f"{base}/descadastrar.html#t={_token(db, usuario)}"
    url_um_clique = f"{base}/api/publico/resumo/descadastrar?t={usuario.token_descadastro}"
    rodape = "Você recebe este resumo como administrador. Não quer mais receber?"
    linhas = [f"{rotulo}: {valor}" for rotulo, valor in destaques]
    texto = "\n\n".join(
        [titulo, *paragrafos, "\n".join(linhas), f"Ver o painel: {base}/painel.html", f"{rodape} {url_descadastro}"]
    )
    return emails.Email(
        para=usuario.email,
        assunto=f"Resumo da semana ({periodo}) · {cliente.nome}",
        texto=texto,
        html=emails.montar_html(
            titulo,
            paragrafos,
            ("Ver o painel", f"{base}/painel.html"),
            rodape,
            destaques=destaques,
            link_rodape=("Descadastrar", url_descadastro),
        ),
        cabecalhos={
            "List-Unsubscribe": f"<{url_um_clique}>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
        },
    )


def _endereco_do_cliente(cliente: Cliente) -> str:
    esquema = "https" if config.COOKIE_SECURE else "http"
    if config.SINGLE_TENANT:
        return f"{esquema}://{config.BASE_DOMAIN}"
    return endereco(esquema, None, cliente.slug)


def rodada(db: Session, agora: datetime | None = None) -> int:
    """Sends the pending summaries of this round. Returns how many e-mails."""
    if not emails.ativo():
        return 0
    local = (agora or utcnow()).astimezone(FUSO)
    if local.weekday() > ULTIMO_DIA or (local.weekday() == 0 and local.hour < HORA_ENVIO):
        return 0
    semana = semana_passada(local.date())
    inicio_do_dia = local.replace(hour=0, minute=0, second=0, microsecond=0)
    enviados_hoje = db.scalar(select(func.count(Cliente.id)).where(Cliente.resumo_enviado_em >= inicio_do_dia)) or 0
    vaga = min(MAX_CLIENTES_RODADA, MAX_CLIENTES_DIA - enviados_hoje)
    if vaga <= 0:
        return 0

    pendentes = db.scalars(
        select(Cliente)
        .where(or_(Cliente.resumo_semana.is_(None), Cliente.resumo_semana < semana[0]))
        .order_by(Cliente.id)
    )
    enviados = 0
    for cliente in pendentes:
        de, ate = semana
        atual = calcular(db, cliente.id, de, ate, False)["total"]
        cliente.resumo_semana = de
        if atual["execucoes"] + atual["erros"] == 0:
            db.commit()
            continue
        plano = db.get(Plano, cliente.plano_id) if cliente.plano_id else None
        gratis = plano is not None and plano.nome == PLANO_GRATIS[0]
        base = _endereco_do_cliente(cliente)
        for usuario in destinatarios(db, cliente, gratis):
            if emails.enviar(montar(db, cliente, usuario, semana, base, gratis)):
                enviados += 1
        cliente.resumo_enviado_em = utcnow()
        db.commit()
        vaga -= 1
        if vaga <= 0:
            break
    if enviados:
        log.info("resumo semanal: %s e-mail(s) enviados", enviados)
    return enviados


def rodar() -> int:
    with SessionLocal() as db:
        return rodada(db)


# ---- turning it off ----------------------------------------------------------------


def _desligar(token: str | None) -> None:
    if not token or not 20 <= len(token) <= 200:
        return
    with SessionLocal() as db:
        usuario = db.scalar(select(Usuario).where(Usuario.token_descadastro == token))
        if usuario is not None:
            usuario.resumo_semanal = False
            db.commit()


@router.post("/publico/resumo/descadastrar")
async def descadastrar(request: Request, t: str | None = None):
    """The e-mail's link (the page posts {"t": token}) and mail apps'
    one-click unsubscribe (token in the address, form body). Always the same
    answer."""
    token = t
    if not token:
        try:
            corpo = await request.json()
            token = corpo.get("t") if isinstance(corpo, dict) else None
        except Exception:
            token = None
    await asyncio.to_thread(_desligar, token if isinstance(token, str) else None)
    return {"ok": True}


class Preferencias(BaseModel):
    resumo_semanal: bool | None = None
    # the new sign-up notice (aviso_cadastro.py): Colmeia RPA team only
    aviso_cadastro: bool | None = None
    # robot error e-mail (alertas_erro.py): client admins only
    alerta_erro: bool | None = None
    # consent to commercial contact (cadastro.py): people of self sign-up clients only
    contato_comercial: bool | None = None
    # WhatsApp for that contact (cadastro.normalizar_whatsapp); "" removes it
    whatsapp: str | None = Field(default=None, max_length=30)


@router.put("/auth/preferencias")
def preferencias(dados: Preferencias, ctx: Contexto = Depends(contexto), db: Session = Depends(get_db)):
    if dados.aviso_cadastro is not None and ctx.usuario.perfil != PERFIL_COLMEIA:
        raise HTTPException(403, "Só a Equipe Colmeia RPA recebe o aviso de novos cadastros.")
    if dados.alerta_erro is not None and ctx.usuario.perfil != PERFIL_ADMIN:
        raise HTTPException(403, "Só administradores da empresa recebem o alerta de robô com erro.")
    if dados.contato_comercial is not None and not cadastro.pode_contato_comercial(ctx.usuario):
        raise HTTPException(403, "Essa opção é só para empresas que criaram a conta pelo cadastro do site.")
    whatsapp = None
    if dados.whatsapp is not None:
        if not cadastro.pode_contato_comercial(ctx.usuario):
            raise HTTPException(403, "Essa opção é só para empresas que criaram a conta pelo cadastro do site.")
        aceito = dados.contato_comercial if dados.contato_comercial is not None else ctx.usuario.contato_comercial_em is not None
        try:
            whatsapp = cadastro.normalizar_whatsapp(dados.whatsapp)
        except ValueError as e:
            raise HTTPException(400, str(e))
        if whatsapp and not aceito:
            raise HTTPException(400, "Para informar o WhatsApp, marque a opção de contato comercial.")
    if dados.resumo_semanal is not None:
        ctx.usuario.resumo_semanal = dados.resumo_semanal
    if dados.aviso_cadastro is not None:
        ctx.usuario.aviso_cadastro = dados.aviso_cadastro
    if dados.alerta_erro is not None:
        ctx.usuario.alerta_erro = dados.alerta_erro
    if dados.contato_comercial is not None and dados.contato_comercial != (ctx.usuario.contato_comercial_em is not None):
        cadastro.definir_contato_comercial(ctx.usuario, dados.contato_comercial, cadastro.VERSAO_CONTATO_MINHA_CONTA)
    if dados.whatsapp is not None:
        ctx.usuario.whatsapp = whatsapp
    db.commit()
    return {
        "resumo_semanal": ctx.usuario.resumo_semanal is not False,
        "aviso_cadastro": ctx.usuario.aviso_cadastro is not False,
        "alerta_erro": ctx.usuario.alerta_erro is not False,
        "contato_comercial": ctx.usuario.contato_comercial_em is not None,
        "whatsapp": ctx.usuario.whatsapp,
    }
