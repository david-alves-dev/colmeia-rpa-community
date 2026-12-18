"""Settings, all read from environment variables (see .env.example)."""

import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent


def _bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "sim", "yes", "on")


# SQLite file for local development; PostgreSQL in the cloud, e.g.
# postgresql+psycopg://user:pass@host:5432/monitor
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{BACKEND_DIR / 'monitor.db'}")

# Clients are served at <slug>.<BASE_DOMAIN> (e.g. demo.seudominio.com.br).
# With "localhost", http://demo.localhost:8000 works in the browser.
BASE_DOMAIN = os.getenv("BASE_DOMAIN", "localhost").strip().lower()

# Address of the Colmeia RPA team area and everyone's entry point:
# app.<BASE_DOMAIN>. The bare domain serves the landing page and www
# redirects to it.
APP_SUBDOMAIN = "app"

# Subdomains no client may take (the system's own addresses and common ones)
SLUGS_RESERVADOS = frozenset({
    "www", "app", "admin", "api", "static", "cdn", "assets", "mail", "email",
    "smtp", "imap", "pop", "ftp", "ns1", "ns2", "status", "suporte", "ajuda",
    "blog", "docs", "login", "entrar", "painel",
})

# On-premises install for a single client: every request belongs to this slug.
SINGLE_TENANT = (os.getenv("SINGLE_TENANT") or "").strip().lower() or None
# Its name, used when the first start creates it (default: the slug, capitalized).
NOME_EMPRESA = (os.getenv("NOME_EMPRESA") or "").strip()[:120] or None

# Fake events for demos: "" (off), "all", or a comma-separated list of slugs.
SIMULADOR = (os.getenv("SIMULADOR") or "").strip().lower()

# First Colmeia RPA admin, created on the first start if there are no users yet.
# Without ADMIN_PASSWORD a random one is generated and printed to the log.
ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "admin@colmeiarpa.local").strip().lower()
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD") or None

# On the first start, create the "demo" client from seed.json.
SEED_DEMO = _bool("SEED_DEMO", True)

# Secret that Cloudflare adds to every request (Transform Rule setting the
# X-Colmeia-Origem header). Only when it matches is CF-Connecting-IP trusted
# as the visitor's IP; without it every request looks like the proxy's IP.
CLOUDFLARE_SEGREDO = os.getenv("CLOUDFLARE_SEGREDO") or None

# Session cookie. COOKIE_SECURE must be on when served over HTTPS.
COOKIE_SECURE = _bool("COOKIE_SECURE", False)
SESSION_DAYS = int(os.getenv("SESSION_DAYS", "14"))

# The AI connector (MCP server + OAuth at app.<BASE_DOMAIN>/mcp, see
# docs/conector-mcp.md). Off by default: its routes answer 404.
CONECTOR_IA = _bool("CONECTOR_IA", False)

# E-mail (emails.py): with RESEND_API_KEY the messages go out through Resend
# (resend.com), from EMAIL_REMETENTE, whose domain must be verified there.
# Without it nothing is sent and "Esqueci minha senha" stays hidden, unless
# EMAIL_SO_LOG is on (local development): then each message goes to the log.
RESEND_API_KEY = os.getenv("RESEND_API_KEY") or None
EMAIL_REMETENTE = os.getenv("EMAIL_REMETENTE", f"Colmeia RPA <nao-responda@{BASE_DOMAIN}>").strip()
EMAIL_SO_LOG = _bool("EMAIL_SO_LOG", False)

# Self sign-up (cadastro.py, the landing's /cadastro): anyone creates a client
# on the free plan. Off by default: the page and its routes answer 404. Needs
# e-mail on (the account only opens after the e-mail is confirmed).
CADASTRO_ABERTO = _bool("CADASTRO_ABERTO", False)
# Cloudflare Turnstile on the sign-up form (dashboard > Turnstile). Without
# them the form has only the per-IP limit.
TURNSTILE_SITE_KEY = os.getenv("TURNSTILE_SITE_KEY") or None
TURNSTILE_SECRET = os.getenv("TURNSTILE_SECRET") or None

# The support button (admin page, clients' people): a WhatsApp number with
# country and area code, digits only. Empty = no button.
SUPORTE_WHATSAPP = "".join(c for c in os.getenv("SUPORTE_WHATSAPP", "") if c.isdigit())

FRONTEND_DIR = Path(os.getenv("FRONTEND_DIR", BACKEND_DIR.parent / "frontend"))
LANDING_DIR = Path(os.getenv("LANDING_DIR", BACKEND_DIR.parent / "landing"))
