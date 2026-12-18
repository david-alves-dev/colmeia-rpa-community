"""The Colmeia RPA team's notice of a new self sign-up (cadastro.py).

- Sent when the account's first admin confirms their e-mail (the
  confirmation link, or a password reset link, which proves the address
  too), so only real accounts reach the team: a typo or a bot never confirms.
- Goes to every Colmeia RPA team member (perfil "colmeia") whose own e-mail
  is confirmed and who didn't switch it off in Minha conta
  (`Usuario.aviso_cadastro` False; `PUT /api/auth/preferencias`).
- Only the sign-up's data: company, address, person, e-mail, when, the
  priority level (cadastro.nivel) and the "e-mail corporativo" tag; the
  WhatsApp only for level 1 (the person agreed to be contacted). The subject
  follows the level, so "🔥 Quer conversar" stands out in the inbox. Never
  passwords, IPs or tokens.
"""

import logging

from fastapi import BackgroundTasks
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

import config
import emails
from auth import PERFIL_ADMIN, PERFIL_COLMEIA, endereco
from db import Usuario, utcnow
from metricas import FUSO

log = logging.getLogger("colmeia.aviso_cadastro")


def destinatarios(db: Session) -> list[Usuario]:
    return list(
        db.scalars(
            select(Usuario)
            .where(
                Usuario.perfil == PERFIL_COLMEIA,
                Usuario.email_verificado_em.is_not(None),
                or_(Usuario.aviso_cadastro.is_(None), Usuario.aviso_cadastro.is_(True)),
            )
            .order_by(Usuario.id)
        )
    )


def _quando(momento) -> str:
    return f"{momento.astimezone(FUSO):%d/%m/%Y às %H:%M}"


# per level (cadastro.NIVEIS): subject, opening line and what to do
POR_NIVEL = {
    1: (
        "🔥 Quer conversar · {empresa}",
        "Uma empresa criou uma conta no plano Grátis, confirmou o e-mail e quer conversar sobre automações sob medida.",
        "Combine o contato hoje.",
    ),
    2: (
        "Novo cadastro · Empresa · {empresa}",
        "Uma empresa criou uma conta no plano Grátis e confirmou o e-mail.",
        "Não pediu contato comercial: acompanhe o uso.",
    ),
    3: (
        "Novo cadastro · Dev/consultor · {empresa}",
        "Um desenvolvedor ou consultor de automação criou uma conta no plano Grátis e confirmou o e-mail.",
        "Possível parceiro, não cliente de serviço.",
    ),
    4: (
        "Novo cadastro · Pessoal/estudo · {empresa}",
        "Uma pessoa criou uma conta no plano Grátis para uso pessoal ou estudo e confirmou o e-mail.",
        "Não é cliente de serviço: só acompanhe se quiser.",
    ),
    None: ("Novo cadastro grátis · {empresa}", "Uma nova empresa criou uma conta no plano Grátis e confirmou o e-mail.", None),
}


def montar(cliente, pessoa: Usuario, para: str) -> emails.Email:
    # imported here: cadastro -> verificar_email -> this module
    import cadastro

    esquema = "https" if config.COOKIE_SECURE else "http"
    url_clientes = f"{endereco(esquema, None, 'app')}/admin.html#clientes"
    nivel = cadastro.nivel(cliente, pessoa)
    assunto, abertura, proximo = POR_NIVEL[nivel]
    titulo = "Novo cadastro na Colmeia RPA"
    selo = " (e-mail corporativo)" if cadastro.email_corporativo(pessoa.email) else ""
    paragrafos = [
        abertura,
        *([f"Nível: {nivel} · {cadastro.NIVEIS[nivel]}. {proximo}"] if nivel else []),
        *([f"Tipo: {cadastro.PERFIS_USO[cliente.perfil_uso]}"] if cliente.perfil_uso in cadastro.PERFIS_USO else []),
        f"Empresa: {cliente.nome}",
        f"Endereço: {cliente.slug}.{config.BASE_DOMAIN}",
        f"Pessoa: {pessoa.nome}",
        f"E-mail: {pessoa.email}{selo}",
    ]
    if nivel == 1 and pessoa.whatsapp:
        paragrafos.append(f"WhatsApp: {cadastro.formatar_whatsapp(pessoa.whatsapp)} · https://wa.me/{pessoa.whatsapp.removeprefix('+')}")
    paragrafos += [
        f"Cadastro: {_quando(cliente.criado_em)}",
        f"E-mail confirmado: {_quando(pessoa.email_verificado_em or utcnow())}",
    ]
    rodape = (
        "Você recebe este aviso por ser da Equipe Colmeia RPA. "
        "Para não receber mais, desligue em Minha conta."
    )
    return emails.Email(
        para=para,
        assunto=assunto.format(empresa=cliente.nome),
        texto="\n\n".join([titulo, *paragrafos, f"Ver em Clientes: {url_clientes}", rodape]),
        html=emails.montar_html(titulo, paragrafos, ("Ver em Clientes", url_clientes), rodape),
    )


def ao_confirmar(db: Session, tarefas: BackgroundTasks, pessoa: Usuario) -> int:
    """Call right after `pessoa`'s e-mail was confirmed for the first time.
    Queues the notice when they are the first admin of a self sign-up
    client. Returns how many e-mails were queued. Never raises."""
    try:
        return _avisar(db, tarefas, pessoa)
    except Exception:
        log.exception("aviso de novo cadastro falhou")
        return 0


def _avisar(db: Session, tarefas: BackgroundTasks, pessoa: Usuario) -> int:
    cliente = pessoa.cliente
    if cliente is None or cliente.origem != "cadastro" or pessoa.perfil != PERFIL_ADMIN:
        return 0
    primeiro = db.scalar(select(func.min(Usuario.id)).where(Usuario.cliente_id == cliente.id))
    if primeiro != pessoa.id or not emails.ativo():
        return 0
    equipe = destinatarios(db)
    for membro in equipe:
        tarefas.add_task(emails.enviar, montar(cliente, pessoa, membro.email))
    return len(equipe)
