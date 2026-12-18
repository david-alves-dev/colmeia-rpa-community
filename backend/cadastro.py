"""Self sign-up (Freemium): anyone creates a client on the free plan and
becomes its first admin, without the Colmeia RPA team.

- Only while `CADASTRO_ABERTO` is on (stack variable; off = these routes and
  the landing's /cadastro answer 404) and e-mail works (`emails.ativo()`).
- The form lives on the landing (`landing/cadastro/`, public, with GTM,
  noindex). It posts here with the Cloudflare Turnstile answer, checked when
  `TURNSTILE_SECRET` is set, plus a per-IP limit.
- Creates the client (`origem="cadastro"`, plan "Grátis" from
  `planos.plano_gratis`, 60 events/min) and its admin, and sends the
  "confirme seu e-mail" link (verificar_email.py). People of these clients
  only log in after confirming (`api_auth.login`).
- Asks how the account will be used (`PERFIS_USO`, stored in
  `Cliente.perfil_uso`) and offers an unticked "quero conversar" box: the
  person's consent to commercial contact (LGPD), stored on that person
  (`Usuario.contato_comercial_em` + the text's version in `TEXTOS_CONTATO`).
  The box is about their own company, so it only counts for "empresa"
  accounts. Whoever ticks it may leave a WhatsApp (optional,
  `Usuario.whatsapp`), kept only while the consent is on. They can withdraw
  it, or give it later, and change the number in Minha conta
  (`PUT /api/auth/preferencias`, same accounts only).
- The Colmeia RPA team sees a priority level per sign-up in Clientes
  (`resumo_do_cadastro`, from the answers only): 1 wants to talk, 2
  company, 3 developer/consultant, 4 personal use or study; plus an "e-mail corporativo" tag that
  never changes the level. Never shown to the client's own people.
- Never tells whether an e-mail already has an account: it answers the same
  and e-mails that person a "você já tem uma conta" note instead. The address
  (slug) is public anyway, so a taken one gets a plain error.
"""

import json
import logging
import re
import urllib.parse
import urllib.request

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

import config
import emails
import senhas
from auth import PERFIL_ADMIN, endereco, hash_senha, ip_cliente, login_bloqueado, registrar_acesso, registrar_falha
from db import Cliente, Usuario, get_db, iso, utcnow
from planos import PLANO_GRATIS, plano_gratis
from primeiros_passos import criar_exemplo
from servicos import SLUG_RE
from verificar_email import enviar_confirmacao

log = logging.getLogger("colmeia.cadastro")
router = APIRouter(prefix="/api/publico/cadastro")

# sign-ups per IP in 15 minutes (an office may share one IP); only valid
# requests count, so typos don't lock a person out
MAX_CADASTROS_IP = 5
# address checks and resend requests per IP in 15 minutes
MAX_CONSULTAS_IP = 60
EVENTOS_POR_MINUTO = 60
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
TURNSTILE_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"

# "Você está usando como" on the form (landing/cadastro/)
PERFIS_USO = {
    "empresa": "Empresa",
    "dev": "Desenvolvedor ou consultor de automação",
    "pessoal": "Uso pessoal ou estudo",
}

# The exact text each person agreed to when giving consent to commercial
# contact, by version (kept in Usuario.contato_comercial_versao as proof).
# Never edit a published text: add a new version and point the form or
# Minha conta at it. The form's copy must match (tests check it).
TEXTOS_CONTATO = {
    "cadastro-2026-11": "Quero conversar sobre automações sob medida para minha empresa.",
    "minha-conta-2026-11": "Aceito ser contatado pela Colmeia RPA para conversar sobre automações sob medida para a minha empresa.",
}
VERSAO_CONTATO_CADASTRO = "cadastro-2026-11"
VERSAO_CONTATO_MINHA_CONTA = "minha-conta-2026-11"


def pode_contato_comercial(usuario: Usuario) -> bool:
    """Only people of self sign-up accounts that use it in their own company
    get the commercial contact choice (a developer or consultor is a possible
    partner, not a client of custom automations)."""
    cliente = usuario.cliente
    return cliente is not None and cliente.origem == "cadastro" and cliente.perfil_uso == "empresa"


def definir_contato_comercial(usuario: Usuario, aceito: bool, versao: str) -> None:
    if aceito:
        usuario.contato_comercial_em = utcnow()
        usuario.contato_comercial_versao = versao
    else:
        # the number only exists for this contact: it goes with the consent
        usuario.contato_comercial_em = None
        usuario.contato_comercial_versao = None
        usuario.whatsapp = None


ERRO_WHATSAPP = "WhatsApp inválido: informe o DDD e o número, por exemplo (11) 91234-5678."


def normalizar_whatsapp(texto: str | None) -> str | None:
    """A Brazilian phone typed any way ("(11) 91234-5678", "+55 11 ...") as
    "+55" + DDD + number; None when empty. Raises ValueError when it isn't
    one: DDD 11-99, then 8 digits (landline, starting 2-5) or 9 (mobile,
    starting with 9)."""
    digitos = re.sub(r"\D", "", texto or "")
    if not digitos:
        return None
    if len(digitos) in (12, 13) and digitos.startswith("55"):
        digitos = digitos[2:]
    ddd, numero = digitos[:2], digitos[2:]
    valido = (
        len(digitos) in (10, 11)
        and ddd[0] != "0"
        and ddd[1] != "0"
        and ((len(numero) == 9 and numero[0] == "9") or (len(numero) == 8 and numero[0] in "2345"))
    )
    if not valido:
        raise ValueError(ERRO_WHATSAPP)
    return "+55" + digitos


# Priority of each sign-up for the Colmeia RPA team (Clientes), from the
# form's answers only
NIVEIS = {1: "Quer conversar", 2: "Empresa", 3: "Dev/consultor", 4: "Pessoal/estudo"}

# free e-mail providers: any other domain gets the "e-mail corporativo" tag,
# which is only a detail (many small companies use Gmail)
DOMINIOS_GRATUITOS = {
    "gmail.com", "googlemail.com", "hotmail.com", "hotmail.com.br", "outlook.com", "outlook.com.br",
    "live.com", "msn.com", "yahoo.com", "yahoo.com.br", "ymail.com", "icloud.com", "me.com", "mac.com",
    "uol.com.br", "bol.com.br", "terra.com.br", "ig.com.br", "globo.com", "globomail.com", "r7.com",
    "zipmail.com.br", "aol.com", "protonmail.com", "proton.me", "gmx.com", "mail.com", "zoho.com",
}


def formatar_whatsapp(numero: str) -> str:
    """"+5511912345678" as "(11) 91234-5678"."""
    d = numero.removeprefix("+55")
    return f"({d[:2]}) {d[2:-4]}-{d[-4:]}"


def email_corporativo(email: str) -> bool:
    return email.rsplit("@", 1)[-1].strip().lower() not in DOMINIOS_GRATUITOS


def nivel(cliente: Cliente, responsavel: Usuario | None) -> int | None:
    """1 = wants to talk (company + consent still on), 2 = company, 3 =
    developer/consultant, 4 = personal use or study; None for clients
    without a type (older ones and those created by the team)."""
    if cliente.perfil_uso == "empresa":
        return 1 if responsavel is not None and responsavel.contato_comercial_em is not None else 2
    if cliente.perfil_uso == "dev":
        return 3
    if cliente.perfil_uso == "pessoal":
        return 4
    return None


def responsavel(db: Session, cliente: Cliente) -> Usuario | None:
    """The person who signed up: the client's first admin."""
    return db.scalar(
        select(Usuario).where(Usuario.cliente_id == cliente.id, Usuario.perfil == PERFIL_ADMIN).order_by(Usuario.id).limit(1)
    )


def resumo_do_cadastro(db: Session, cliente: Cliente) -> dict | None:
    """What the Colmeia RPA team sees about a self sign-up in Clientes.
    Name, e-mail and WhatsApp only for level 1: only they agreed to be
    contacted."""
    if cliente.origem != "cadastro":
        return None
    pessoa = responsavel(db, cliente)
    n = nivel(cliente, pessoa)
    return {
        "nivel": n,
        "nivel_nome": NIVEIS.get(n),
        "cadastrado_em": iso(pessoa.criado_em) if pessoa else None,
        "email_corporativo": bool(pessoa and email_corporativo(pessoa.email)),
        "contato": (
            {
                "nome": pessoa.nome,
                "email": pessoa.email,
                "whatsapp": pessoa.whatsapp,
                "aceito_em": iso(pessoa.contato_comercial_em),
            }
            if n == 1
            else None
        ),
    }


def _aberto() -> None:
    if not (config.CADASTRO_ABERTO and emails.ativo()):
        raise HTTPException(404, "Cadastro indisponível.")


def _limitar(request: Request, tipo: str, maximo: int) -> None:
    chave = f"cadastro-{tipo}|{ip_cliente(request)}"
    if login_bloqueado(chave, maximo):
        raise HTTPException(429, "Muitas tentativas. Aguarde alguns minutos.")
    registrar_falha(chave)


def turnstile_ok(resposta: str | None, ip: str | None) -> bool:
    """Cloudflare's verdict on the form's Turnstile answer. Without a secret
    configured there is nothing to check."""
    if not config.TURNSTILE_SECRET:
        return True
    if not resposta:
        return False
    corpo = {"secret": config.TURNSTILE_SECRET, "response": resposta}
    if ip:
        corpo["remoteip"] = ip
    try:
        pedido = urllib.request.Request(
            TURNSTILE_URL,
            data=urllib.parse.urlencode(corpo).encode(),
            headers={"User-Agent": "colmeia-rpa"},
        )
        with urllib.request.urlopen(pedido, timeout=10) as r:
            return bool(json.load(r).get("success"))
    except Exception as e:  # Cloudflare unreachable: refuse, the person retries
        log.warning("turnstile indisponível: %s", e)
        return False


def problema_do_endereco(db: Session, slug: str) -> str | None:
    if not SLUG_RE.match(slug):
        return "Use de 3 a 40 letras minúsculas, números ou hífen, começando e terminando com letra ou número."
    if slug in config.SLUGS_RESERVADOS:
        return "Esse endereço é reservado. Escolha outro."
    if db.scalar(select(Cliente.id).where(Cliente.slug == slug)):
        return "Esse endereço já está em uso. Escolha outro."
    return None


@router.get("/config")
def configuracao():
    _aberto()
    nome, limite = PLANO_GRATIS
    return {
        "dominio": config.BASE_DOMAIN,
        "turnstile": config.TURNSTILE_SITE_KEY,
        "plano": {"nome": nome, "limite_robos": limite},
    }


@router.get("/endereco")
def consultar_endereco(slug: str, request: Request, db: Session = Depends(get_db)):
    _aberto()
    _limitar(request, "consulta", MAX_CONSULTAS_IP)
    problema = problema_do_endereco(db, slug.strip().lower()[:60])
    return {"disponivel": problema is None, "motivo": problema}


class NovoCadastro(BaseModel):
    empresa: str = Field(min_length=2, max_length=120)
    slug: str = Field(min_length=3, max_length=40)
    nome: str = Field(min_length=2, max_length=120)
    email: str = Field(min_length=3, max_length=200)
    senha: str = Field(min_length=1, max_length=200)
    aceite: bool
    # "Você está usando como" (PERFIS_USO); checked by hand for a pt-BR message
    perfil_uso: str | None = Field(default=None, max_length=20)
    # the unticked "quero conversar" box: consent to commercial contact
    contato_comercial: bool = False
    # optional, only asked (and kept) with that box ticked
    whatsapp: str | None = Field(default=None, max_length=30)
    turnstile: str | None = Field(default=None, max_length=4000)


def _email_ja_tem_conta(usuario: Usuario, url_login: str) -> emails.Email:
    titulo = "Você já tem uma conta"
    paragrafos = [
        f"Olá, {usuario.nome}.",
        f"Alguém tentou criar uma conta nova na Colmeia RPA com o e-mail {usuario.email}, que já tem uma conta.",
        "Para entrar, use o botão abaixo. Esqueceu a senha? Na tela de login, clique em \"Esqueci minha senha\".",
    ]
    rodape = "Se não foi você, ignore este e-mail: nada mudou na sua conta."
    return emails.Email(
        para=usuario.email,
        assunto="Você já tem uma conta · Colmeia RPA",
        texto="\n\n".join([*paragrafos, f"Entrar: {url_login}", rodape]),
        html=emails.montar_html(titulo, paragrafos, ("Entrar", url_login), rodape),
    )


@router.post("", status_code=201)
def cadastrar(dados: NovoCadastro, request: Request, tarefas: BackgroundTasks, db: Session = Depends(get_db)):
    _aberto()
    chave_ip = f"cadastro-novo|{ip_cliente(request)}"
    if login_bloqueado(chave_ip, MAX_CADASTROS_IP):
        raise HTTPException(429, "Muitos cadastros a partir desta rede. Aguarde alguns minutos.")
    if not dados.aceite:
        raise HTTPException(400, "Para criar a conta, aceite os Termos de Uso e a Política de Privacidade.")
    if dados.perfil_uso not in PERFIS_USO:
        raise HTTPException(400, "Escolha como você vai usar a Colmeia RPA.")
    # the box is about one's own company: anything but "empresa" records nothing
    quer_contato = dados.contato_comercial and dados.perfil_uso == "empresa"
    try:
        whatsapp = normalizar_whatsapp(dados.whatsapp) if quer_contato else None
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not turnstile_ok(dados.turnstile, ip_cliente(request)):
        raise HTTPException(400, "Não conseguimos confirmar que você não é um robô. Tente de novo.")

    empresa = dados.empresa.strip()
    nome = dados.nome.strip()
    slug = dados.slug.strip().lower()
    email = dados.email.strip().lower()
    if len(empresa) < 2 or len(nome) < 2:
        raise HTTPException(400, "Preencha o nome da empresa e o seu nome.")
    if not EMAIL_RE.match(email):
        raise HTTPException(400, "E-mail inválido.")
    problema = problema_do_endereco(db, slug)
    if problema:
        raise HTTPException(400, problema)
    aviso_senha = senhas.exigir(dados.senha, PERFIL_ADMIN, email, (empresa, slug))
    registrar_falha(chave_ip)

    # the same answer whether the e-mail has an account or not, in the same
    # time too: the slow hash runs either way
    resposta = {"ok": True, "email": email, "aviso_senha": aviso_senha}
    senha_hash = hash_senha(dados.senha)
    existente = db.scalar(select(Usuario).where(func.lower(Usuario.email) == email))
    if existente is not None:
        sub = existente.cliente.slug if existente.cliente else config.APP_SUBDOMAIN
        url = f"{endereco(request.url.scheme, request.headers.get('host'), sub)}/login.html"
        tarefas.add_task(emails.enviar, _email_ja_tem_conta(existente, url))
        return resposta

    cliente = Cliente(
        slug=slug,
        nome=empresa,
        plano_id=plano_gratis(db).id,
        limite_eventos_min=EVENTOS_POR_MINUTO,
        origem="cadastro",
        perfil_uso=dados.perfil_uso,
    )
    db.add(cliente)
    db.flush()
    usuario = Usuario(nome=nome, email=email, perfil=PERFIL_ADMIN, senha_hash=senha_hash, cliente_id=cliente.id)
    usuario.senha_fraca = aviso_senha is not None
    definir_contato_comercial(usuario, quer_contato, VERSAO_CONTATO_CADASTRO)
    usuario.whatsapp = whatsapp
    db.add(usuario)
    # the office starts with an example robot at work (primeiros_passos.py)
    criar_exemplo(db, cliente)
    db.commit()
    registrar_acesso(db, usuario.id, "conta_criada", request)
    enviar_confirmacao(db, request, tarefas, usuario)
    log.info("novo cadastro: cliente %s", slug)
    return resposta


class Reenvio(BaseModel):
    email: str = Field(min_length=3, max_length=200)


@router.post("/reenviar")
def reenviar(dados: Reenvio, request: Request, tarefas: BackgroundTasks, db: Session = Depends(get_db)):
    """The confirmation link again, for someone who can't log in yet (login
    screen, sign-up page). Same answer whether the e-mail exists or not.
    Works even after the sign-up closes, so pending accounts can still open."""
    if not emails.ativo():
        raise HTTPException(404, "Envio de e-mails indisponível.")
    _limitar(request, "consulta", MAX_CONSULTAS_IP)
    email = dados.email.strip().lower()
    usuario = db.scalar(select(Usuario).where(func.lower(Usuario.email) == email))
    if usuario is not None and usuario.cliente is not None and usuario.cliente.origem == "cadastro":
        enviar_confirmacao(db, request, tarefas, usuario)
    return {"ok": True}
