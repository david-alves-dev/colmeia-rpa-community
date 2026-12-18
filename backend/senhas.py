"""Password rules, checked whenever a password is set (and at login, to warn
about old ones). Two levels:

- Refused (`bloqueio`), the minimum for everyone:
  - Colmeia RPA admins (who see every client): at least 12 characters;
    everyone else: at least 8;
  - at least 4 different characters;
  - not an obvious sequence ("12345678", "abcdefgh", "qwertyui");
  - not one of the most used passwords (dados/senhas_mais_usadas.txt, in
    order of use: the 8+ character ones of SecLists' 10k most common, MIT,
    plus common Brazilian ones).
- Weak (`aviso`): accepted for client users, who see a warning (and
  `Usuario.senha_fraca`, the admin page's banner), refused for the Colmeia
  RPA team:
  - a common or leaked password, or one with digits and symbols around a
    common word ("Senha123!"). The list is local (dados/senhas_comuns.txt.gz):
    the NCSC's 100k most used passwords (from SecLists, MIT) plus common
    Portuguese ones;
  - built on the person's e-mail, on "colmeia" or on the client's name.

Character classes (upper case, digits, symbols) are never required: those
rules push people to "Senha@123" (NIST 800-63B). The page's meter
(landing/senha-forca.js) only suggests them. Nothing is sent anywhere.
"""

import gzip
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

DADOS = Path(__file__).resolve().parent / "dados"
ARQUIVO_LISTA = DADOS / "senhas_comuns.txt.gz"
ARQUIVO_MAIS_USADAS = DADOS / "senhas_mais_usadas.txt"

MINIMO_ADMIN_COLMEIA = 12
MINIMO_PADRAO = 8
MINIMO_CARACTERES_DIFERENTES = 4
# words below this size are too short to judge a password by
_PALAVRA_MINIMA = 4

PALAVRAS_DO_SISTEMA = ("colmeia", "colmeiarpa", "rpa")
# typed in a row: a password that is a piece of one of these (or of it
# backwards) is guessed right away
SEQUENCIAS = ("01234567890", "abcdefghijklmnopqrstuvwxyz", "qwertyuiop", "asdfghjkl", "zxcvbnm")

DICA_FRASE = "Tente outra, como uma frase curta."


@lru_cache(maxsize=1)
def _lista() -> frozenset[str]:
    with gzip.open(ARQUIVO_LISTA, "rt", encoding="utf-8") as f:
        return frozenset(linha.strip() for linha in f if linha.strip())


@lru_cache(maxsize=1)
def _mais_usadas() -> frozenset[str]:
    with open(ARQUIVO_MAIS_USADAS, encoding="utf-8") as f:
        return frozenset(linha.strip() for linha in f if linha.strip())


def carregar_lista() -> None:
    """Loads the lists ahead of time (at startup), so no login waits for them."""
    _lista()
    _mais_usadas()


def _so_letras(texto: str) -> str:
    """Lowercase letters only, accents removed: "Demonstração-2026" -> "demonstracao"."""
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z]", "", sem_acento.lower())


def _miolo(senha: str) -> str:
    """The password without digits and symbols at the ends: "@Senha123!" -> "senha"."""
    return re.sub(r"^[^a-zA-Z]+|[^a-zA-Z]+$", "", senha).lower()


def minimo_para(perfil: str) -> int:
    from auth import PERFIL_COLMEIA

    return MINIMO_ADMIN_COLMEIA if perfil == PERFIL_COLMEIA else MINIMO_PADRAO


def _sequencia(senha: str) -> bool:
    texto = senha.lower()
    return any(texto in seq or texto in seq[::-1] for seq in SEQUENCIAS)


def _bloqueio(senha: str, perfil: str) -> str | None:
    minimo = minimo_para(perfil)
    if len(senha) < minimo:
        return f"A senha precisa ter pelo menos {minimo} caracteres."
    if len(set(senha)) < MINIMO_CARACTERES_DIFERENTES:
        return "A senha repete caracteres demais. Use uma combinação mais variada."
    if _sequencia(senha):
        return f"Essa senha é uma sequência fácil de adivinhar. {DICA_FRASE}"
    if senha.lower() in _mais_usadas():
        return f"Essa senha é muito comum e fácil de adivinhar. {DICA_FRASE}"
    return None


def _fraqueza(senha: str, email: str, palavras: tuple[str, ...]) -> str | None:
    """"lista" or "palavra" (what makes an accepted password weak), or None."""
    lista = _lista()
    miolo = _miolo(senha)
    if senha.lower() in lista or (len(miolo) >= _PALAVRA_MINIMA and miolo in lista):
        return "lista"
    letras = _so_letras(senha)
    proibidas = [*PALAVRAS_DO_SISTEMA, *palavras, email.split("@")[0]]
    for palavra in proibidas:
        palavra = _so_letras(palavra)
        if len(palavra) >= _PALAVRA_MINIMA and letras == palavra:
            return "palavra"
    return None


# what makes it weak: (refusal for the team, warning for everyone else)
_TEXTOS_FRAQUEZA = {
    "lista": (
        "Essa senha é muito comum ou já apareceu em vazamentos. Escolha outra.",
        "Ela é comum ou já apareceu em vazamentos de senhas. Você pode continuar, mas recomendamos uma mais forte.",
    ),
    "palavra": (
        "A senha não pode ser baseada no seu e-mail, no nome da empresa ou em \"Colmeia\".",
        "Ela é parecida com o seu e-mail ou com o nome da empresa. Você pode continuar, mas recomendamos uma mais forte.",
    ),
}


@dataclass(frozen=True)
class Avaliacao:
    bloqueio: str | None  # refused: why, for the person
    aviso: str | None  # accepted but weak: the warning to show


def avaliar(senha: str, perfil: str, email: str = "", palavras: tuple[str, ...] = ()) -> Avaliacao:
    """`palavras`: extra words it should not be built on (the client's name...)."""
    from auth import PERFIL_COLMEIA

    bloqueio = _bloqueio(senha, perfil)
    if bloqueio:
        return Avaliacao(bloqueio, None)
    fraqueza = _fraqueza(senha, email, palavras)
    if fraqueza is None:
        return Avaliacao(None, None)
    recusa, aviso = _TEXTOS_FRAQUEZA[fraqueza]
    if perfil == PERFIL_COLMEIA:
        return Avaliacao(recusa, None)
    return Avaliacao(None, aviso)


def exigir(senha: str, perfil: str, email: str = "", palavras: tuple[str, ...] = ()) -> str | None:
    """For the routes that set a password: 400 if it is refused, else the
    warning (None when it is strong). Store `senha_fraca = aviso is not None`."""
    from fastapi import HTTPException

    resultado = avaliar(senha, perfil, email, palavras)
    if resultado.bloqueio:
        raise HTTPException(400, resultado.bloqueio)
    return resultado.aviso


def problema_da_senha(senha: str, perfil: str, email: str = "", palavras: tuple[str, ...] = ()) -> str | None:
    """Anything wrong with this password, refused or only weak (the team's
    wording), or None. The login uses it to keep `Usuario.senha_fraca`."""
    bloqueio = _bloqueio(senha, perfil)
    if bloqueio:
        return bloqueio
    fraqueza = _fraqueza(senha, email, palavras)
    return _TEXTOS_FRAQUEZA[fraqueza][0] if fraqueza else None
