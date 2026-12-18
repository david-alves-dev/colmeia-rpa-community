"""Database models. Every client-owned table carries cliente_id, and every
query in the API filters by it (see auth.Contexto)."""

from datetime import date, datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    event,
    inspect,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

import config


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime | None) -> str | None:
    """ISO 8601 in UTC. SQLite hands datetimes back without tzinfo; they
    were stored as UTC, so naive values are treated as UTC."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


class Base(DeclarativeBase):
    pass


class Plano(Base):
    """A subscription plan (planos.py): every feature is in every plan, they
    differ only in how many robots the client may register. The price is
    shown to the Colmeia RPA team only; nothing is billed from it yet."""

    __tablename__ = "planos"

    id: Mapped[int] = mapped_column(primary_key=True)
    nome: Mapped[str] = mapped_column(String(60), unique=True)
    limite_robos: Mapped[int] = mapped_column(Integer)
    preco_centavos: Mapped[int] = mapped_column(Integer, default=0)
    atendimento_prioritario: Mapped[bool] = mapped_column(Boolean, default=False)
    # inactive plans can't be given to new clients; clients on them keep it
    ativo: Mapped[bool] = mapped_column(Boolean, default=True)
    ordem: Mapped[int] = mapped_column(Integer, default=0)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Cliente(Base):
    __tablename__ = "clientes"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(40), unique=True)
    nome: Mapped[str] = mapped_column(String(120))
    cor: Mapped[str] = mapped_column(String(7), default="#e5a82e")
    logo: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    logo_tipo: Mapped[str | None] = mapped_column(String(40), nullable=True)
    logo_versao: Mapped[int] = mapped_column(default=0)
    retencao_dias: Mapped[int] = mapped_column(default=30)
    # events per minute its robots may send (limites.py); NULL = the default
    limite_eventos_min: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # plan (planos.py): NULL = no robot limit (own clients, on-prem installs)
    plano_id: Mapped[int | None] = mapped_column(ForeignKey("planos.id", ondelete="SET NULL"), nullable=True)
    # robots contracted on top of the plan's limit
    robos_adicionais: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # "cadastro" = created by someone through the self sign-up (cadastro.py):
    # its people only log in after confirming their e-mail; null = by the team
    origem: Mapped[str | None] = mapped_column(String(10), nullable=True)
    # when its first real robot event arrived (primeiros_passos.py): until
    # then a self sign-up client sees the example robot and the first-robot
    # guide; also the activation metric (sign-up -> first event)
    primeiro_evento_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # weekly summary (resumo_semanal.py): the Monday of the last week already
    # handled (sent, or skipped for having no runs), so a restart never repeats it
    resumo_semana: Mapped[date | None] = mapped_column(Date, nullable=True)
    resumo_enviado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # self sign-up's "Você está usando como" (cadastro.PERFIS_USO): "empresa"
    # or "dev"; null = created by the team or before the question
    perfil_uso: Mapped[str | None] = mapped_column(String(10), nullable=True)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Usuario(Base):
    __tablename__ = "usuarios"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(200), unique=True)
    nome: Mapped[str] = mapped_column(String(120))
    senha_hash: Mapped[str] = mapped_column(String(300))
    # "colmeia" (no client, sees every client) | "admin" | "visualizador"
    perfil: Mapped[str] = mapped_column(String(20))
    cliente_id: Mapped[int | None] = mapped_column(
        ForeignKey("clientes.id", ondelete="CASCADE"), nullable=True, index=True
    )
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # two-step verification (dois_fatores.py): the authenticator secret, set
    # once the user confirms a first code, and the last 30s step accepted
    totp_segredo: Mapped[str | None] = mapped_column(String(64), nullable=True)
    totp_ultimo_passo: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # the password failed the current rules (senhas.py) at the last login:
    # the admin page asks the person to change it
    senha_fraca: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # when the person confirmed they own the e-mail (verificar_email.py, or a
    # password reset link); null = not confirmed yet
    email_verificado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # weekly savings e-mail (resumo_semanal.py): False = unsubscribed; the
    # token is the unsubscribe link's (it only switches this off)
    resumo_semanal: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    token_descadastro: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Colmeia RPA team: the new sign-up notice (aviso_cadastro.py); False = off
    aviso_cadastro: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # client admins: e-mail when a robot ends with an error (alertas_erro.py); False = off
    alerta_erro: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # consent to commercial contact (LGPD, cadastro.py; only "empresa"
    # sign-ups): when the person gave it and which text they agreed to (cadastro.TEXTOS_CONTATO); both null =
    # no consent. Unticking it in Minha conta clears both.
    contato_comercial_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    contato_comercial_versao: Mapped[str | None] = mapped_column(String(30), nullable=True)
    # optional WhatsApp for that contact, "+55" + DDD + number; only kept
    # while the consent is on (withdrawing clears it too)
    whatsapp: Mapped[str | None] = mapped_column(String(20), nullable=True)

    cliente: Mapped[Cliente | None] = relationship()


class AcessoLogin(Base):
    """A user's login history and security changes, kept for 90 days
    (servicos.limpar_acessos_antigos). Only for existing users: attempts with
    unknown e-mails are not stored."""

    __tablename__ = "acessos_login"

    id: Mapped[int] = mapped_column(primary_key=True)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id", ondelete="CASCADE"), index=True)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    # see auth.RESULTADOS_ACESSO
    resultado: Mapped[str] = mapped_column(String(40))
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    navegador: Mapped[str | None] = mapped_column(String(300), nullable=True)


class CodigoRecuperacao(Base):
    """Single-use codes for when the authenticator is lost (SHA-256 only)."""

    __tablename__ = "codigos_recuperacao"

    id: Mapped[int] = mapped_column(primary_key=True)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id", ondelete="CASCADE"), index=True)
    codigo_hash: Mapped[str] = mapped_column(String(64))
    usado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Sessao(Base):
    __tablename__ = "sessoes"

    # only the SHA-256 of the cookie value is stored
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id", ondelete="CASCADE"), index=True)
    # client a Colmeia RPA admin is currently looking at
    cliente_ativo_id: Mapped[int | None] = mapped_column(
        ForeignKey("clientes.id", ondelete="SET NULL"), nullable=True
    )
    expira_em: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # when the session started (also a Colmeia RPA admin's maximum length)
    criada_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # shown in Minha conta > Sessões ativas
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    navegador: Mapped[str | None] = mapped_column(String(300), nullable=True)
    usado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    usuario: Mapped[Usuario] = relationship()


class RedefinicaoSenha(Base):
    """A "forgot my password" link (recuperar_senha.py): single use, valid
    for an hour; only the SHA-256 of its token is stored."""

    __tablename__ = "redefinicoes_senha"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id", ondelete="CASCADE"), index=True)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expira_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)

    usuario: Mapped[Usuario] = relationship()


class VerificacaoEmail(Base):
    """A "confirme seu e-mail" link (verificar_email.py): single use, valid
    for 24 hours, only the latest works; only the SHA-256 is stored."""

    __tablename__ = "verificacoes_email"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id", ondelete="CASCADE"), index=True)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expira_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)

    usuario: Mapped[Usuario] = relationship()


class Tela(Base):
    """A TV paired through /tv (telas.py): it only watches its client's office
    or dashboard. Its cookie works like a session (only the SHA-256 is
    stored) but belongs to no user, so it can't reach account or admin
    routes."""

    __tablename__ = "telas"

    id: Mapped[int] = mapped_column(primary_key=True)
    cliente_id: Mapped[int] = mapped_column(ForeignKey("clientes.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    nome: Mapped[str] = mapped_column(String(60))
    # telas.VISUALIZACOES: escritorio | carrossel | painel | mix
    visualizacao: Mapped[str] = mapped_column(String(20))
    criada_por_id: Mapped[int | None] = mapped_column(
        ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True
    )
    criada_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # slides forward while the TV is in use (telas.DURACAO)
    expira_em: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    usado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    navegador: Mapped[str | None] = mapped_column(String(300), nullable=True)

    cliente: Mapped[Cliente] = relationship()
    criada_por: Mapped[Usuario | None] = relationship()


class PareamentoTela(Base):
    """A TV waiting on /tv: it holds the secret, a client admin types (or
    scans) the short code. Approving creates the Tela whose cookie is that
    same secret. Lives 10 minutes."""

    __tablename__ = "pareamentos_tela"

    segredo_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    codigo: Mapped[str] = mapped_column(String(8), unique=True)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expira_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    navegador: Mapped[str | None] = mapped_column(String(300), nullable=True)
    # set when an admin approves it
    tela_id: Mapped[int | None] = mapped_column(ForeignKey("telas.id", ondelete="CASCADE"), nullable=True)


class Setor(Base):
    __tablename__ = "setores"
    __table_args__ = (UniqueConstraint("cliente_id", "nome"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    cliente_id: Mapped[int] = mapped_column(ForeignKey("clientes.id", ondelete="CASCADE"), index=True)
    nome: Mapped[str] = mapped_column(String(80))


class Robo(Base):
    __tablename__ = "robos"
    __table_args__ = (UniqueConstraint("cliente_id", "codigo"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    cliente_id: Mapped[int] = mapped_column(ForeignKey("clientes.id", ondelete="CASCADE"), index=True)
    # the ID the robot uses in the API; unique within the client
    codigo: Mapped[str] = mapped_column(String(60))
    nome: Mapped[str] = mapped_column(String(120))
    setor_id: Mapped[int] = mapped_column(ForeignKey("setores.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(10), default="idle")
    # how it looks in the office: "abelha", "classico" or "cobra" (NULL = abelha)
    aparencia: Mapped[str | None] = mapped_column(String(20), nullable=True, default="abelha")
    status_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # events refused for going over the limit (limites.py): how many in the
    # current episode and when the last ones were written (admin warning)
    limite_barrados: Mapped[int | None] = mapped_column(Integer, nullable=True)
    limite_barrado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # what the robot does, in one sentence: an AI matches its tasks to robots by it
    descricao: Mapped[str | None] = mapped_column(String(300), nullable=True)
    # "ia" when an AI created it through the connector (conector_mcp)
    origem: Mapped[str | None] = mapped_column(String(10), nullable=True)
    # runs reported by an AI: "autonoma" (runs alone) or "assistida" (a person
    # follows and approves); decides what an unfinished run becomes
    tipo_ia: Mapped[str | None] = mapped_column(String(10), nullable=True)
    # minutes before an AI run without an end is closed; None = the type's
    # default, 0 = never
    tempo_limite_min: Mapped[int | None] = mapped_column(Integer, nullable=True)
    criado_por_id: Mapped[int | None] = mapped_column(
        ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True
    )
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    setor: Mapped[Setor] = relationship()
    criado_por: Mapped[Usuario | None] = relationship()


class DecoracaoSetor(Base):
    """A sector room's decoration, once someone has arranged it by hand.
    Sectors without a row keep the automatic decoration. `itens` is a list of
    {"tipo", "x", "y"}, with x/y as fractions (0-1) of the room's side so the
    furniture follows the room when it grows."""

    __tablename__ = "decoracoes_setor"

    setor_id: Mapped[int] = mapped_column(ForeignKey("setores.id", ondelete="CASCADE"), primary_key=True)
    cliente_id: Mapped[int] = mapped_column(ForeignKey("clientes.id", ondelete="CASCADE"), index=True)
    itens: Mapped[list] = mapped_column(JSON, default=list)
    atualizado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    setor: Mapped[Setor] = relationship()


class PisoSetor(Base):
    """A sector room's floor, once an admin picked one. Rooms without a row
    keep the automatic floor (by sector name or room order). `material` is
    one of api_escritorio.MATERIAIS_PISO; `cor` is an index into the office's
    pastel palette (game.js FLOOR_TINTS), or None for the automatic color."""

    __tablename__ = "pisos_setor"

    setor_id: Mapped[int] = mapped_column(ForeignKey("setores.id", ondelete="CASCADE"), primary_key=True)
    cliente_id: Mapped[int] = mapped_column(ForeignKey("clientes.id", ondelete="CASCADE"), index=True)
    material: Mapped[str] = mapped_column(String(20))
    cor: Mapped[int | None] = mapped_column(Integer, nullable=True)

    setor: Mapped[Setor] = relationship()


class LayoutSetor(Base):
    """Where a sector's room sits in the office and its size, once someone
    has arranged the rooms by hand. The layout is all or nothing per client:
    the first manual change saves every room, and sectors without a row
    (created later) go to the first free spot. x/y/largura/altura are office
    pixels, with the top-left room at (0, 0)."""

    __tablename__ = "layouts_setor"

    setor_id: Mapped[int] = mapped_column(ForeignKey("setores.id", ondelete="CASCADE"), primary_key=True)
    cliente_id: Mapped[int] = mapped_column(ForeignKey("clientes.id", ondelete="CASCADE"), index=True)
    x: Mapped[int] = mapped_column(Integer)
    y: Mapped[int] = mapped_column(Integer)
    largura: Mapped[int] = mapped_column(Integer)
    altura: Mapped[int] = mapped_column(Integer)

    setor: Mapped[Setor] = relationship()


class TokenApi(Base):
    __tablename__ = "tokens_api"

    id: Mapped[int] = mapped_column(primary_key=True)
    cliente_id: Mapped[int] = mapped_column(ForeignKey("clientes.id", ondelete="CASCADE"), index=True)
    nome: Mapped[str] = mapped_column(String(80))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    prefixo: Mapped[str] = mapped_column(String(16))  # shown in the UI to tell tokens apart
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    revogado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ultimo_uso_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Evento(Base):
    __tablename__ = "eventos"
    __table_args__ = (Index("ix_eventos_cliente_ts", "cliente_id", "timestamp"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    cliente_id: Mapped[int] = mapped_column(ForeignKey("clientes.id", ondelete="CASCADE"))
    robo_id: Mapped[int] = mapped_column(ForeignKey("robos.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(10))
    mensagem: Mapped[str | None] = mapped_column(Text, nullable=True)
    # items the run processed (optional; used by "per item" savings)
    quantidade: Mapped[int | None] = mapped_column(Integer, nullable=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    robo: Mapped[Robo] = relationship()


# ---- savings metrics --------------------------------------------------------


class FuncaoCusto(Base):
    """A reference cost per hour for a job role ("Analista financeiro"),
    which robots point to. An average for the role, never one person's pay."""

    __tablename__ = "funcoes_custo"
    __table_args__ = (UniqueConstraint("cliente_id", "nome"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    cliente_id: Mapped[int] = mapped_column(ForeignKey("clientes.id", ondelete="CASCADE"), index=True)
    nome: Mapped[str] = mapped_column(String(80))
    custo_hora_centavos: Mapped[int] = mapped_column(Integer)


class EconomiaRobo(Base):
    """How much manual work one of the robot's runs replaces: `minutos` per
    successful run (modo "execucao") or per item it reports (modo "item")."""

    __tablename__ = "economia_robos"

    robo_id: Mapped[int] = mapped_column(ForeignKey("robos.id", ondelete="CASCADE"), primary_key=True)
    cliente_id: Mapped[int] = mapped_column(ForeignKey("clientes.id", ondelete="CASCADE"), index=True)
    modo: Mapped[str] = mapped_column(String(10))  # "execucao" | "item"
    minutos: Mapped[float] = mapped_column(Float)
    funcao_id: Mapped[int | None] = mapped_column(
        ForeignKey("funcoes_custo.id", ondelete="SET NULL"), nullable=True
    )


class ResumoDiario(Base):
    """Per robot and day (Brasília time): run counts and items. Kept apart
    from the events, which are deleted after the client's retention period,
    so savings can be shown for months back."""

    __tablename__ = "resumos_diarios"
    __table_args__ = (Index("ix_resumos_cliente_dia", "cliente_id", "dia"),)

    robo_id: Mapped[int] = mapped_column(ForeignKey("robos.id", ondelete="CASCADE"), primary_key=True)
    dia: Mapped[date] = mapped_column(Date, primary_key=True)
    cliente_id: Mapped[int] = mapped_column(ForeignKey("clientes.id", ondelete="CASCADE"))
    sucessos: Mapped[int] = mapped_column(Integer, default=0)
    erros: Mapped[int] = mapped_column(Integer, default=0)
    itens: Mapped[int] = mapped_column(Integer, default=0)  # sum of reported quantities
    sucessos_sem_quantidade: Mapped[int] = mapped_column(Integer, default=0)
    sucessos_quantidade_zero: Mapped[int] = mapped_column(Integer, default=0)


class ConfigMetricas(Base):
    """Per-client options for the savings metrics."""

    __tablename__ = "config_metricas"

    cliente_id: Mapped[int] = mapped_column(ForeignKey("clientes.id", ondelete="CASCADE"), primary_key=True)
    # viewers see savings in R$ only when the client's admin allows it
    mostrar_valor_visualizador: Mapped[bool] = mapped_column(Boolean, default=False)


# ---- AI connector (MCP + OAuth, docs/conector-mcp.md) -----------------------


class AppOAuth(Base):
    """An AI app: registered through OAuth Dynamic Client Registration (RFC
    7591), or known by its Client ID Metadata Document (CIMD: client_id
    cimd_<sha256 of its address>, refreshed from it, e.g. Claude and
    ChatGPT). Registration is public, so the redirect addresses are checked
    against an allowlist (conector_oauth)."""

    __tablename__ = "apps_oauth"

    client_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    nome: Mapped[str] = mapped_column(String(80))
    redirect_uris: Mapped[list] = mapped_column(JSON, default=list)
    # "none" (public client, PKCE only), "client_secret_post" or "client_secret_basic"
    autenticacao: Mapped[str] = mapped_column(String(30), default="none")
    segredo_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    usado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PedidoAutorizacao(Base):
    """An authorization in progress: the app's request, kept while the person
    logs in and decides on the "Permitir" page (10 minutes)."""

    __tablename__ = "pedidos_autorizacao"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("apps_oauth.client_id", ondelete="CASCADE"))
    redirect_uri: Mapped[str] = mapped_column(String(500))
    state: Mapped[str | None] = mapped_column(String(500), nullable=True)
    code_challenge: Mapped[str] = mapped_column(String(128))
    expira_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)

    app: Mapped[AppOAuth] = relationship()


class CodigoOAuth(Base):
    """An authorization code: single use, 5 minutes, bound to the PKCE
    challenge, the app, the redirect address, the person and the client."""

    __tablename__ = "codigos_oauth"

    code_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("apps_oauth.client_id", ondelete="CASCADE"))
    redirect_uri: Mapped[str] = mapped_column(String(500))
    code_challenge: Mapped[str] = mapped_column(String(128))
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id", ondelete="CASCADE"))
    cliente_id: Mapped[int] = mapped_column(ForeignKey("clientes.id", ondelete="CASCADE"))
    expira_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    usado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # the connection made from it: a second use of the code revokes it
    conexao_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class ConexaoIA(Base):
    """An AI app connected to one client on behalf of one person. Only the
    SHA-256 of its tokens is stored. What it may do is read from the person
    on every call (a removed or demoted user loses it at once)."""

    __tablename__ = "conexoes_ia"

    id: Mapped[int] = mapped_column(primary_key=True)
    cliente_id: Mapped[int] = mapped_column(ForeignKey("clientes.id", ondelete="CASCADE"), index=True)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id", ondelete="CASCADE"), index=True)
    client_id: Mapped[str] = mapped_column(String(64))
    nome_app: Mapped[str] = mapped_column(String(80))
    access_hash: Mapped[str] = mapped_column(String(64), unique=True)
    access_expira_em: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    refresh_hash: Mapped[str] = mapped_column(String(64), unique=True)
    refresh_expira_em: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # the refresh token before the last rotation: presenting it again means
    # it leaked, and the whole connection is revoked
    refresh_anterior_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    # a short grace after each rotation: the access token it replaced keeps working for a moment
    # (calls already on their way), and the old refresh token presented again within it (a lost
    # answer, retried) gets new tokens once instead of ending the connection. rotacionada_em is
    # cleared when the new access token is first used or the retry happens, ending the grace
    access_anterior_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    access_anterior_expira_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rotacionada_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    criada_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    usado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    navegador: Mapped[str | None] = mapped_column(String(300), nullable=True)
    revogada_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    usuario: Mapped[Usuario] = relationship()
    cliente: Mapped[Cliente] = relationship()


class ExecucaoAberta(Base):
    """An AI run started through the connector and not finished yet. It
    belongs to the connection (the person) that started it: another person's
    new run never closes it. Closed by the end, by a newer run of the same
    person on the same robot, or by the time limit (conector_mcp)."""

    __tablename__ = "execucoes_abertas"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    cliente_id: Mapped[int] = mapped_column(ForeignKey("clientes.id", ondelete="CASCADE"), index=True)
    robo_id: Mapped[int] = mapped_column(ForeignKey("robos.id", ondelete="CASCADE"), index=True)
    conexao_id: Mapped[int | None] = mapped_column(ForeignKey("conexoes_ia.id", ondelete="SET NULL"), nullable=True, index=True)
    iniciada_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # waiting for the person to approve (assisted runs); None while working
    aguardando_desde: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    robo: Mapped[Robo] = relationship()


_sqlite = config.DATABASE_URL.startswith("sqlite")
engine = create_engine(
    config.DATABASE_URL,
    connect_args={"check_same_thread": False} if _sqlite else {},
    pool_pre_ping=not _sqlite,
)

if _sqlite:
    # SQLite ignores foreign keys (and ON DELETE CASCADE) unless asked
    @event.listens_for(engine, "connect")
    def _sqlite_fk(dbapi_conn, _record):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()


SessionLocal = sessionmaker(engine, expire_on_commit=False)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def esperar_banco(tentativas: int = 30, intervalo_s: float = 2.0) -> None:
    """Waits for the database at startup instead of failing on the first try.
    A stack update in Portainer may restart Postgres (stop-first) while the
    new app starts; without this the app exited and Swarm rolled back."""
    import time

    for n in range(1, tentativas + 1):
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return
        except Exception as e:
            if n == tentativas:
                raise
            print(f"[monitor] banco indisponível ({type(e).__name__}), tentando de novo em {intervalo_s:.0f}s ({n}/{tentativas})")
            time.sleep(intervalo_s)


def criar_tabelas() -> None:
    esperar_banco()
    Base.metadata.create_all(engine)
    _acrescentar_colunas()


# Columns added to tables that already existed. create_all only creates
# missing tables, so these are added here (nullable, no data rewritten).
# Works on SQLite and PostgreSQL alike.
COLUNAS_NOVAS = [
    ("eventos", "quantidade", "INTEGER"),
    ("robos", "aparencia", "VARCHAR(20)"),
    ("sessoes", "criada_em", "TIMESTAMP WITH TIME ZONE"),
    ("usuarios", "totp_segredo", "VARCHAR(64)"),
    ("usuarios", "totp_ultimo_passo", "INTEGER"),
    ("sessoes", "ip", "VARCHAR(64)"),
    ("sessoes", "navegador", "VARCHAR(300)"),
    ("sessoes", "usado_em", "TIMESTAMP WITH TIME ZONE"),
    ("usuarios", "senha_fraca", "BOOLEAN"),
    ("clientes", "limite_eventos_min", "INTEGER"),
    ("robos", "limite_barrados", "INTEGER"),
    ("robos", "limite_barrado_em", "TIMESTAMP WITH TIME ZONE"),
    ("robos", "descricao", "VARCHAR(300)"),
    ("robos", "origem", "VARCHAR(10)"),
    ("robos", "tipo_ia", "VARCHAR(10)"),
    ("robos", "tempo_limite_min", "INTEGER"),
    ("conexoes_ia", "access_anterior_hash", "VARCHAR(64)"),
    ("conexoes_ia", "access_anterior_expira_em", "TIMESTAMP WITH TIME ZONE"),
    ("conexoes_ia", "rotacionada_em", "TIMESTAMP WITH TIME ZONE"),
    ("clientes", "plano_id", "INTEGER REFERENCES planos(id) ON DELETE SET NULL"),
    ("clientes", "robos_adicionais", "INTEGER"),
    ("usuarios", "email_verificado_em", "TIMESTAMP WITH TIME ZONE"),
    ("clientes", "origem", "VARCHAR(10)"),
    ("clientes", "primeiro_evento_em", "TIMESTAMP WITH TIME ZONE"),
    ("usuarios", "resumo_semanal", "BOOLEAN"),
    ("usuarios", "token_descadastro", "VARCHAR(64)"),
    ("usuarios", "aviso_cadastro", "BOOLEAN"),
    ("usuarios", "alerta_erro", "BOOLEAN"),
    ("clientes", "resumo_semana", "DATE"),
    ("clientes", "resumo_enviado_em", "TIMESTAMP WITH TIME ZONE"),
    ("clientes", "perfil_uso", "VARCHAR(10)"),
    ("usuarios", "contato_comercial_em", "TIMESTAMP WITH TIME ZONE"),
    ("usuarios", "contato_comercial_versao", "VARCHAR(30)"),
    ("usuarios", "whatsapp", "VARCHAR(20)"),
]


def _acrescentar_colunas() -> None:
    existentes = inspect(engine)
    with engine.begin() as conn:
        for tabela, coluna, tipo in COLUNAS_NOVAS:
            if coluna not in {c["name"] for c in existentes.get_columns(tabela)}:
                conn.execute(text(f"ALTER TABLE {tabela} ADD COLUMN {coluna} {tipo}"))
