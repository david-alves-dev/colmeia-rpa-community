"""Current weather for the dashboard's TV bar, from where the screen is.

The place comes from Cloudflare's visitor location headers (the zone's
Managed Transform "Add visitor location headers"), trusted only with the
Cloudflare secret, like the IP. Nothing about it is stored: the rounded
coordinates are only a cache key in memory. The forecast is MET Norway's
Locationforecast (free for commercial use, credit "MET Norway", asks for an
identifying User-Agent and for caching). Without the headers, or when MET
Norway fails, the route answers {"clima": null} and the bar shows only the
clock.
"""

import json
import logging
import threading
import time
import urllib.parse
import urllib.request

from fastapi import APIRouter, Depends, Request

import config
from auth import Contexto, com_cliente, veio_da_cloudflare

log = logging.getLogger("clima")

router = APIRouter(prefix="/api")

URL_MET = "https://api.met.no/weatherapi/locationforecast/2.0/compact"
# MET Norway asks for a User-Agent that identifies the site
USER_AGENT = f"ColmeiaRPA/1.0 (+https://{config.BASE_DOMAIN})"
TEMPO_LIMITE_S = 5
VALIDADE_S = 30 * 60  # a forecast is kept this long per place
VALIDADE_FALHA_S = 5 * 60  # after a failure, wait this long before asking again
MAX_LUGARES = 500

_cache: dict[tuple[float, float], tuple[float, dict | None]] = {}
_trava = threading.Lock()

# MET Norway symbol codes (without _day/_night/_polartwilight), most
# specific first: (part of the code, text, icon)
CONDICOES = [
    ("thunder", "Trovoadas", "⛈️"),
    ("sleet", "Chuva com neve", "🌨️"),
    ("snow", "Neve", "❄️"),
    ("heavyrain", "Chuva forte", "🌧️"),
    ("lightrain", "Chuva fraca", "🌦️"),
    ("rain", "Chuva", "🌧️"),
    ("fog", "Neblina", "🌫️"),
    ("partlycloudy", "Parcialmente nublado", "⛅"),
    ("cloudy", "Nublado", "☁️"),
    ("fair", "Poucas nuvens", "🌤️"),
    ("clearsky", "Céu limpo", "☀️"),
]


def condicao(simbolo: str) -> tuple[str, str]:
    noite = simbolo.endswith("_night")
    for parte, texto, icone in CONDICOES:
        if parte in simbolo:
            if noite and parte in ("clearsky", "fair"):
                icone = "🌙"
            return texto, icone
    return "", ""


def _texto_do_cabecalho(valor: str | None) -> str:
    """Cloudflare sends the city as UTF-8 bytes, which arrive read as latin-1."""
    if not valor:
        return ""
    try:
        return valor.encode("latin-1").decode("utf-8").strip()
    except (UnicodeEncodeError, UnicodeDecodeError):
        return valor.strip()


def lugar_da_requisicao(request: Request) -> tuple[float, float, str] | None:
    if not veio_da_cloudflare(request):
        return None
    try:
        lat = float(request.headers.get("cf-iplatitude", ""))
        lon = float(request.headers.get("cf-iplongitude", ""))
    except ValueError:
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return lat, lon, _texto_do_cabecalho(request.headers.get("cf-ipcity"))


def buscar_previsao(lat: float, lon: float) -> dict | None:
    """Temperature and condition right now, or None."""
    url = f"{URL_MET}?{urllib.parse.urlencode({'lat': lat, 'lon': lon})}"
    pedido = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(pedido, timeout=TEMPO_LIMITE_S) as r:
            dados = json.load(r)
        agora = dados["properties"]["timeseries"][0]["data"]
        temperatura = agora["instant"]["details"]["air_temperature"]
        proxima = agora.get("next_1_hours") or agora.get("next_6_hours") or {}
        simbolo = proxima.get("summary", {}).get("symbol_code", "")
    except Exception as e:  # network, HTTP status, unexpected JSON
        log.warning("clima: MET Norway falhou (%s)", e)
        return None
    texto, icone = condicao(simbolo)
    return {"temperatura": round(temperatura), "condicao": texto, "icone": icone}


def previsao(lat: float, lon: float) -> dict | None:
    # ~11 km: one forecast per area, and the exact spot never leaves memory
    chave = (round(lat, 1), round(lon, 1))
    agora = time.time()
    with _trava:
        guardado = _cache.get(chave)
        if guardado and guardado[0] > agora:
            return guardado[1]
    dados = buscar_previsao(*chave)
    with _trava:
        if len(_cache) >= MAX_LUGARES:
            _cache.clear()
        _cache[chave] = (agora + (VALIDADE_S if dados else VALIDADE_FALHA_S), dados)
    return dados


@router.get("/clima")
def clima(request: Request, ctx: Contexto = Depends(com_cliente)):
    lugar = lugar_da_requisicao(request)
    if lugar is None:
        return {"clima": None}
    lat, lon, cidade = lugar
    dados = previsao(lat, lon)
    if dados is None:
        return {"clima": None}
    return {"clima": {**dados, "cidade": cidade}}
