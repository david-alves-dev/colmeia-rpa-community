"""Two-step verification (TOTP, RFC 6238) for Colmeia RPA admins.

The 6-digit codes come from any authenticator app (Google Authenticator,
Microsoft Authenticator, 1Password...). Recovery codes are single use and
only their SHA-256 is stored.

Between the password and the code, the login holds a short-lived challenge
in memory (one replica only, like the WebSocket hub): a restart just means
typing the password again.
"""

import base64
import hashlib
import hmac
import secrets
import struct
import time
from dataclasses import dataclass, field

import segno

EMISSOR = "Colmeia RPA"
PASSO_S = 30
DIGITOS = 6
# accept the previous and next 30s step too (phone clocks drift)
JANELA_PASSOS = 1

QTD_CODIGOS_RECUPERACAO = 10
_ALFABETO_RECUPERACAO = "abcdefghjkmnpqrstuvwxyz23456789"  # no 0/o, 1/l/i

DESAFIO_VALIDADE_S = 10 * 60
DESAFIO_MAX_ERROS = 5


def agora() -> float:
    """Current time; the tests replace it to step the clock."""
    return time.time()


# ---- TOTP ---------------------------------------------------------------------


def gerar_segredo() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode()


def _codigo(segredo: str, passo: int) -> str:
    chave = base64.b32decode(segredo)
    digest = hmac.new(chave, struct.pack(">Q", passo), hashlib.sha1).digest()
    inicio = digest[-1] & 0x0F
    numero = struct.unpack(">I", digest[inicio : inicio + 4])[0] & 0x7FFFFFFF
    return str(numero % 10**DIGITOS).zfill(DIGITOS)


def passo_atual() -> int:
    return int(agora() // PASSO_S)


def codigo_atual(segredo: str) -> str:
    return _codigo(segredo, passo_atual())


def verificar_totp(segredo: str, codigo: str, ultimo_passo: int | None) -> int | None:
    """The step the code belongs to, or None. A step at or before
    `ultimo_passo` was already used and is refused (no replay)."""
    codigo = "".join(c for c in codigo if c.isdigit())
    if len(codigo) != DIGITOS:
        return None
    atual = passo_atual()
    for passo in range(atual - JANELA_PASSOS, atual + JANELA_PASSOS + 1):
        if ultimo_passo is not None and passo <= ultimo_passo:
            continue
        if hmac.compare_digest(_codigo(segredo, passo), codigo):
            return passo
    return None


def uri_otpauth(segredo: str, email: str) -> str:
    from urllib.parse import quote

    rotulo = quote(f"{EMISSOR}:{email}")
    return f"otpauth://totp/{rotulo}?secret={segredo}&issuer={quote(EMISSOR)}&digits={DIGITOS}&period={PASSO_S}"


def qr_code(uri: str) -> str:
    """The URI as a QR code, as a data: URI (SVG) for an <img>."""
    return segno.make(uri, error="m").svg_data_uri(scale=5, border=2, dark="#0f172a", light="#ffffff")


# ---- recovery codes -------------------------------------------------------------


def normalizar_codigo_recuperacao(codigo: str) -> str:
    return "".join(c for c in codigo.lower() if c.isalnum())


def hash_codigo_recuperacao(codigo: str) -> str:
    return hashlib.sha256(normalizar_codigo_recuperacao(codigo).encode()).hexdigest()


def gerar_codigos_recuperacao() -> list[str]:
    codigos = []
    for _ in range(QTD_CODIGOS_RECUPERACAO):
        bruto = "".join(secrets.choice(_ALFABETO_RECUPERACAO) for _ in range(10))
        codigos.append(f"{bruto[:5]}-{bruto[5:]}")
    return codigos


# ---- pending logins (password checked, code still missing) ------------------


@dataclass
class Desafio:
    usuario_id: int
    cliente_ativo_id: int | None
    chave_ip: str
    expira: float
    erros: int = 0
    # secret being set up (first login, or after a reset), not saved yet
    segredo_novo: str | None = field(default=None, repr=False)


_DESAFIOS: dict[str, Desafio] = {}


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def criar_desafio(usuario_id: int, cliente_ativo_id: int | None, chave_ip: str) -> str:
    agora_ = time.monotonic()
    for k in [k for k, d in _DESAFIOS.items() if d.expira < agora_]:
        _DESAFIOS.pop(k, None)
    token = secrets.token_urlsafe(32)
    _DESAFIOS[_hash(token)] = Desafio(usuario_id, cliente_ativo_id, chave_ip, agora_ + DESAFIO_VALIDADE_S)
    return token


def obter_desafio(token: str) -> Desafio | None:
    d = _DESAFIOS.get(_hash(token or ""))
    if d is None or d.expira < time.monotonic() or d.erros >= DESAFIO_MAX_ERROS:
        return None
    return d


def registrar_erro(token: str) -> None:
    d = _DESAFIOS.get(_hash(token or ""))
    if d is not None:
        d.erros += 1


def encerrar_desafio(token: str) -> None:
    _DESAFIOS.pop(_hash(token or ""), None)


def encerrar_desafios_do_usuario(usuario_id: int) -> None:
    for k in [k for k, d in _DESAFIOS.items() if d.usuario_id == usuario_id]:
        _DESAFIOS.pop(k, None)
