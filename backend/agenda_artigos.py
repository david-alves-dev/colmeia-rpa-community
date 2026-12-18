"""Scheduled articles: an approved article can go live on its own at a set
date and time, with no deploy at that moment.

`landing/artigos/agenda.json` maps an article's slug to when it goes live
(ISO 8601; without an offset it is Brasília time):

    {"rpa-com-python": "2026-11-16T10:00"}

Until then the article does not exist for the public: its address answers
like any unknown page, and every block of a landing file wrapped in

    <!-- agenda:<slug> --> ... <!-- /agenda:<slug> -->

(its card in the list, its hasPart entry, its sitemap and llms.txt lines,
links to it from other articles) is left out of the response. From then on
only the markers are dropped. A slug missing from the agenda counts as
published, so the agenda can be cleaned up whenever.
"""

import json
import re
from datetime import datetime
from zoneinfo import ZoneInfo

import config

FUSO = ZoneInfo("America/Sao_Paulo")
_BLOCO = re.compile(r"<!-- agenda:([a-z0-9-]+) -->(.*?)<!-- /agenda:\1 -->", re.S)
_ARTIGO = re.compile(r"^/artigos/([a-z0-9-]+)/?(?:index\.html)?$")

# the agenda is reread only when the file changes
_lida: tuple[float, dict[str, datetime]] = (-1.0, {})


def agenda() -> dict[str, datetime]:
    global _lida
    arquivo = config.LANDING_DIR / "artigos" / "agenda.json"
    try:
        mudou = arquivo.stat().st_mtime
    except FileNotFoundError:
        return {}
    if mudou != _lida[0]:
        datas = {}
        for slug, quando in json.loads(arquivo.read_text(encoding="utf-8")).items():
            data = datetime.fromisoformat(quando)
            datas[slug] = data if data.tzinfo else data.replace(tzinfo=FUSO)
        _lida = (mudou, datas)
    return _lida[1]


def publicado(slug: str, agora: datetime | None = None) -> bool:
    quando = agenda().get(slug)
    return quando is None or quando <= (agora or datetime.now(FUSO))


def artigo_escondido(caminho: str) -> bool:
    """True for the address of an article whose time hasn't come yet, and
    for the agenda itself (it would give the dates away)."""
    if caminho.rstrip("/").endswith("/artigos/agenda.json"):
        return True
    achado = _ARTIGO.match(caminho)
    return bool(achado) and not publicado(achado.group(1))


def filtrar(texto: str, agora: datetime | None = None) -> str:
    """The text without the blocks of articles not yet published, and
    without the markers of the published ones."""
    agora = agora or datetime.now(FUSO)
    return _BLOCO.sub(lambda m: m.group(2) if publicado(m.group(1), agora) else "", texto)
