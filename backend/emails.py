"""Sending e-mail (account links, security notices, the weekly summary)
through Resend's HTTP API.

Without RESEND_API_KEY nothing leaves the server: with EMAIL_SO_LOG the
message is written to the log instead (local development), otherwise the
features that need e-mail stay hidden (`ativo()`). Sending never raises:
a failure is logged, and the caller answers the same either way (so the
response never tells whether an e-mail exists)."""

import json
import logging
import urllib.error
import urllib.request
from dataclasses import dataclass, field

import config

log = logging.getLogger("colmeia.emails")

URL_RESEND = "https://api.resend.com/emails"
TEMPO_LIMITE_S = 10


@dataclass
class Email:
    para: str
    assunto: str
    texto: str
    html: str
    # extra headers (e.g. List-Unsubscribe on the weekly summary)
    cabecalhos: dict[str, str] = field(default_factory=dict)


def ativo() -> bool:
    """Whether e-mails can be sent (or, in development, logged)."""
    return bool(config.RESEND_API_KEY) or config.EMAIL_SO_LOG


def enviar(email: Email) -> bool:
    """Sends it (meant for a background task). True when it went out."""
    if not config.RESEND_API_KEY:
        if config.EMAIL_SO_LOG:
            log.warning("E-mail (só log) para %s: %s\n%s", email.para, email.assunto, email.texto)
            return True
        log.warning("E-mail não enviado (RESEND_API_KEY ausente): %s", email.assunto)
        return False
    dados = {
        "from": config.EMAIL_REMETENTE,
        "to": [email.para],
        "subject": email.assunto,
        "text": email.texto,
        "html": email.html,
    }
    if email.cabecalhos:
        dados["headers"] = email.cabecalhos
    corpo = json.dumps(dados).encode()
    pedido = urllib.request.Request(
        URL_RESEND,
        data=corpo,
        method="POST",
        headers={
            "Authorization": f"Bearer {config.RESEND_API_KEY}",
            "Content-Type": "application/json",
            "User-Agent": "colmeia-rpa",
        },
    )
    try:
        with urllib.request.urlopen(pedido, timeout=TEMPO_LIMITE_S) as resposta:
            return 200 <= resposta.status < 300
    except urllib.error.HTTPError as erro:
        detalhe = erro.read(500).decode("utf-8", "replace")
        log.error("Resend recusou o e-mail \"%s\": %s %s", email.assunto, erro.code, detalhe)
    except Exception as erro:  # network, timeout: never break the request
        log.error("Falha ao enviar o e-mail \"%s\": %s", email.assunto, erro)
    return False


# ---- layout ----------------------------------------------------------------------


def _escapar(texto: str) -> str:
    return (
        texto.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    )


def montar_html(
    titulo: str,
    paragrafos: list[str],
    botao: tuple[str, str] | None = None,
    rodape: str = "",
    *,
    destaques: list[tuple[str, str]] | None = None,
    link_rodape: tuple[str, str] | None = None,
) -> str:
    """A simple, table-based message that e-mail clients render alike.
    `destaques` are big numbers with a label (the weekly summary),
    `link_rodape` a small link after the footer text (unsubscribe). Every
    piece of text is escaped here."""
    corpo = ""
    if destaques:
        celulas = "".join(
            '<td style="padding:12px 8px;background:#f6f1e4;border-radius:8px;text-align:center;width:'
            f'{100 // len(destaques)}%">'
            f'<div style="font-size:20px;font-weight:bold;color:#1a2e49">{_escapar(valor)}</div>'
            f'<div style="margin-top:4px;font-size:12px;color:#65758b">{_escapar(rotulo)}</div></td>'
            for rotulo, valor in destaques
        )
        corpo += (
            '<table role="presentation" width="100%" cellpadding="0" cellspacing="6" '
            f'style="margin:0 0 16px;border-collapse:separate"><tr>{celulas}</tr></table>'
        )
    corpo += "".join(
        f'<p style="margin:0 0 16px;font-size:15px;line-height:1.55;color:#2b3a4f">{_escapar(p)}</p>'
        for p in paragrafos
    )
    if botao:
        rotulo, url = botao
        corpo += (
            '<table role="presentation" cellpadding="0" cellspacing="0" style="margin:8px 0 24px">'
            f'<tr><td style="border-radius:8px;background:#e5a82e">'
            f'<a href="{_escapar(url)}" style="display:inline-block;padding:12px 22px;font-size:15px;'
            f'font-weight:bold;color:#1a2e49;text-decoration:none;border-radius:8px">{_escapar(rotulo)}</a>'
            "</td></tr></table>"
            '<p style="margin:0 0 16px;font-size:13px;line-height:1.5;color:#65758b">'
            "Se o botão não funcionar, copie e cole este endereço no navegador:<br>"
            f'<span style="word-break:break-all;color:#2b3a4f">{_escapar(url)}</span></p>'
        )
    if rodape or link_rodape:
        link = ""
        if link_rodape:
            rotulo, url = link_rodape
            link = f' <a href="{_escapar(url)}" style="color:#65758b">{_escapar(rotulo)}</a>'
        corpo += f'<p style="margin:16px 0 0;font-size:13px;line-height:1.5;color:#65758b">{_escapar(rodape)}{link}</p>'
    return (
        '<!doctype html><html lang="pt-br"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{_escapar(titulo)}</title></head>"
        '<body style="margin:0;padding:0;background:#eef1f5;font-family:Arial,Helvetica,sans-serif">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#eef1f5">'
        '<tr><td align="center" style="padding:28px 12px">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:520px">'
        '<tr><td style="padding:18px 28px;background:#0b1422;border-radius:12px 12px 0 0;'
        'font-size:18px;font-weight:bold;color:#e5a82e">Colmeia RPA</td></tr>'
        '<tr><td style="padding:28px;background:#ffffff;border-radius:0 0 12px 12px">'
        f'<h1 style="margin:0 0 16px;font-size:20px;color:#1a2e49">{_escapar(titulo)}</h1>'
        f"{corpo}</td></tr>"
        '<tr><td style="padding:16px 8px;font-size:12px;color:#8a9ab0;text-align:center">'
        f"Colmeia RPA · {_escapar(config.BASE_DOMAIN)}<br>Este é um e-mail automático: não é preciso responder.</td></tr>"
        "</table></td></tr></table></body></html>"
    )
