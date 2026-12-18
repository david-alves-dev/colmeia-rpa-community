"""Event intake limits (POST /api/eventos), so one misconfigured robot can't
slow the system down for every client.

The server handles about 30 events per second in total (1 CPU, measured in
November 2026), and each event is a few database writes. So the excess is
refused here, in memory, before any database access:

- token bucket per client: the client's limit (default LIMITE_PADRAO_MIN
  per minute, adjustable per client in the admin), with a few seconds of
  burst;
- token bucket per robot: a fifth of the client's limit (at least 2/s), so
  one robot in a loop doesn't use up the whole client's share;
- repeated working/idle events (same robot, same status and message within
  REPETIDO_S) are answered "ok" without being stored;
- valid tokens are remembered (client, limit) while in use, so a known
  robot's event needs no token query; revoking a token forgets it at once
  (api_admin.revogar_token);
- failed token lookups per IP, so random tokens can't flood the database;
- events resent by the robot with the same id_envio (the Python helper
  retries a success/error whose answer didn't arrive) are stored once.
  Tokens that were valid in the last day skip this check, so an old robot
  looping with a revoked token doesn't block the other robots behind the
  same company IP.

State lives in this process's memory: the app runs as a single replica. With
more replicas this would have to move to a shared store (Redis).
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass

LIMITE_PADRAO_MIN = 600  # events per minute per client (10/s)
LIMITE_MIN_MINIMO = 60
LIMITE_MIN_MAXIMO = 60_000
RAJADA_S = 10  # a bucket holds this many seconds of its refill rate
ROBO_FRACAO = 5  # a robot gets 1/5 of its client's rate...
ROBO_MINIMO_S = 2.0  # ...but never less than 2 events per second
REPETIDO_S = 1.0
FALHAS_IP_RAJADA = 20  # failed token lookups an IP may make at once
FALHAS_IP_POR_S = 1.0
CACHE_TOKEN_S = 60.0  # how long an unused valid token stays remembered
USO_TOKEN_S = 60.0  # a token's "last used" is written at most this often
VALIDO_S = 86_400.0  # tokens valid in the last day skip the per-IP check
OCIOSO_S = 600.0  # buckets untouched this long are dropped
MAX_CHAVES = 20_000  # cap on remembered keys (random tokens can't grow memory)
GRAVAR_BARRADOS_S = 60.0  # refused events are written to the robot at most this often
MAX_BARRADOS = 5_000  # robots with refused events counted in memory (invented ids can't grow it)
ENVIO_S = 900.0  # a resent event (same id_envio) within this is not stored twice
MAX_ENVIOS = 200_000

# overridable in tests
relogio = time.monotonic


@dataclass
class _Balde:
    fichas: float
    em: float


@dataclass
class InfoToken:
    token_id: int
    cliente_id: int
    limite_min: int


class Limitador:
    def __init__(self) -> None:
        self._trava = threading.Lock()
        self._baldes: dict[tuple, _Balde] = {}
        self._tokens: dict[str, tuple[InfoToken, float]] = {}
        self._validos: dict[str, float] = {}
        self._uso: dict[int, float] = {}  # token id -> when "last used" was written
        self._envios: dict[tuple[int, str], float] = {}  # (client, id_envio) -> when stored
        self._ultimo: dict[tuple, tuple[str, str | None, float]] = {}
        # refused events not yet written to the robot: key -> (count, last write)
        self._barrados: dict[tuple[int, str], list] = {}
        self._limpo_em = 0.0

    def limpar(self) -> None:
        with self._trava:
            self._baldes.clear()
            self._tokens.clear()
            self._validos.clear()
            self._uso.clear()
            self._envios.clear()
            self._ultimo.clear()
            self._barrados.clear()

    # ---- buckets ----------------------------------------------------------

    def _gastar(self, chave: tuple, por_s: float, agora: float) -> float:
        """Takes one token from the bucket. Returns 0 if allowed, otherwise the
        seconds until one is back. Caller holds the lock."""
        capacidade = max(1.0, por_s * RAJADA_S)
        b = self._baldes.get(chave)
        if b is None:
            b = self._baldes[chave] = _Balde(capacidade, agora)
        else:
            b.fichas = min(capacidade, b.fichas + (agora - b.em) * por_s)
            b.em = agora
        if b.fichas >= 1:
            b.fichas -= 1
            return 0.0
        return (1 - b.fichas) / por_s

    def _faxina(self, agora: float) -> None:
        """Drops idle state now and then, and everything if it grew too much."""
        if agora - self._limpo_em < 60 and len(self._baldes) < MAX_CHAVES:
            return
        self._limpo_em = agora
        for k in [k for k, b in self._baldes.items() if agora - b.em > OCIOSO_S]:
            del self._baldes[k]
        for k in [k for k, (_, em) in self._tokens.items() if agora - em > CACHE_TOKEN_S]:
            del self._tokens[k]
        for k in [k for k, v in self._ultimo.items() if agora - v[2] > OCIOSO_S]:
            del self._ultimo[k]
        for k in [k for k, em in self._validos.items() if agora - em > VALIDO_S]:
            del self._validos[k]
        for k in [k for k, em in self._uso.items() if agora - em > USO_TOKEN_S]:
            del self._uso[k]
        for k in [k for k, em in self._envios.items() if agora - em > ENVIO_S]:
            del self._envios[k]
        if len(self._envios) >= MAX_ENVIOS:
            self._envios.clear()
        if len(self._baldes) >= MAX_CHAVES:
            self._baldes.clear()
        for k in [k for k, (total, em) in self._barrados.items() if not total and agora - em > OCIOSO_S]:
            del self._barrados[k]

    # ---- intake checks ----------------------------------------------------

    def ip_bloqueado(self, ip: str) -> float:
        """Seconds this IP must wait after too many failed token lookups."""
        with self._trava:
            b = self._baldes.get(("ip", ip))
            if b is None:
                return 0.0
            agora = relogio()
            fichas = min(FALHAS_IP_RAJADA, b.fichas + (agora - b.em) * FALHAS_IP_POR_S)
            return 0.0 if fichas >= 1 else (1 - fichas) / FALHAS_IP_POR_S

    def falha_de_token(self, ip: str) -> None:
        with self._trava:
            agora = relogio()
            self._faxina(agora)
            capacidade = FALHAS_IP_RAJADA
            b = self._baldes.get(("ip", ip))
            if b is None:
                b = self._baldes[("ip", ip)] = _Balde(capacidade, agora)
            else:
                b.fichas = min(capacidade, b.fichas + (agora - b.em) * FALHAS_IP_POR_S)
                b.em = agora
            b.fichas = max(0.0, b.fichas - 1)

    def token_conhecido(self, token_hash: str) -> InfoToken | None:
        with self._trava:
            item = self._tokens.get(token_hash)
            if item is None or relogio() - item[1] > CACHE_TOKEN_S:
                return None
            return item[0]

    def lembrar_token(self, token_hash: str, info: InfoToken) -> None:
        """After the token was found valid in the database (refreshes it)."""
        with self._trava:
            agora = relogio()
            self._tokens[token_hash] = (info, agora)
            self._validos[token_hash] = agora

    def valido_recente(self, token_hash: str) -> bool:
        with self._trava:
            em = self._validos.get(token_hash)
            return em is not None and relogio() - em <= VALIDO_S

    def marcar_envio(self, cliente_id: int, id_envio: str) -> bool:
        """Marks a robot's event id as stored. False if it already was: the
        robot resent an event whose answer it didn't get."""
        with self._trava:
            agora = relogio()
            chave = (cliente_id, id_envio)
            em = self._envios.get(chave)
            if em is not None and agora - em <= ENVIO_S:
                return False
            self._envios[chave] = agora
            return True

    def desmarcar_envio(self, cliente_id: int, id_envio: str) -> None:
        """Storing failed: let the robot's retry through."""
        with self._trava:
            self._envios.pop((cliente_id, id_envio), None)

    def gravar_uso(self, token_id: int) -> bool:
        """True when the token's "last used" should be written now (at most
        once every USO_TOKEN_S), saving a database write on most events."""
        with self._trava:
            agora = relogio()
            if agora - self._uso.get(token_id, -USO_TOKEN_S) < USO_TOKEN_S:
                return False
            self._uso[token_id] = agora
            return True

    def esquecer_token(self, token_hash: str) -> None:
        """The token is no longer valid (revoked)."""
        with self._trava:
            self._tokens.pop(token_hash, None)
            self._validos.pop(token_hash, None)

    def esquecer_cliente(self, cliente_id: int) -> None:
        """After the client's limit changes in the admin."""
        with self._trava:
            for k in [k for k, (info, _) in self._tokens.items() if info.cliente_id == cliente_id]:
                del self._tokens[k]
            for k in [k for k in self._baldes if k[0] in ("cliente", "robo") and k[1] == cliente_id]:
                del self._baldes[k]

    def repetido(self, cliente_id: int, robo: str, status: str, mensagem: str | None) -> bool:
        """True for a working/idle event equal to the robot's last one, sent
        within REPETIDO_S: it changes nothing, so it isn't stored."""
        if status not in ("working", "idle"):
            return False
        with self._trava:
            ultimo = self._ultimo.get((cliente_id, robo))
            return ultimo is not None and ultimo[:2] == (status, mensagem) and relogio() - ultimo[2] < REPETIDO_S

    def registrar_aceito(self, cliente_id: int, robo: str, status: str, mensagem: str | None) -> None:
        with self._trava:
            self._ultimo[(cliente_id, robo)] = (status, mensagem, relogio())

    def permitir(self, info: InfoToken, robo: str) -> float:
        """Takes one event from the client's and the robot's buckets. Returns
        0 if allowed, otherwise the seconds to wait (Retry-After)."""
        por_s = info.limite_min / 60
        with self._trava:
            agora = relogio()
            self._faxina(agora)
            espera = self._gastar(("cliente", info.cliente_id), por_s, agora)
            if espera:
                return espera
            espera = self._gastar(("robo", info.cliente_id, robo), max(ROBO_MINIMO_S, por_s / ROBO_FRACAO), agora)
            if espera:
                # the client's token wasn't used after all
                self._baldes[("cliente", info.cliente_id)].fichas += 1
            return espera

    def contar_barrado(self, cliente_id: int, robo: str) -> int:
        """Counts a refused event. Returns how many to write to the robot now
        (0 while the last write is recent), so the database sees at most one
        write per robot per GRAVAR_BARRADOS_S. An id with no accepted event
        lately (maybe made up) is only counted, for the periodic write: it costs
        no database query, and the memory it takes is capped."""
        with self._trava:
            agora = relogio()
            item = self._barrados.get((cliente_id, robo))
            if item is None:
                if len(self._barrados) >= MAX_BARRADOS:
                    return 0
                conhecido = (cliente_id, robo) in self._ultimo
                item = self._barrados[(cliente_id, robo)] = [0, -GRAVAR_BARRADOS_S if conhecido else agora]
            item[0] += 1
            if agora - item[1] < GRAVAR_BARRADOS_S:
                return 0
            total, item[0], item[1] = item[0], 0, agora
            return total

    def pendentes(self) -> list[tuple[int, str, int]]:
        """Refused events counted but not written yet (the periodic task in
        main.py writes them, so the count is right even after a loop stops)."""
        with self._trava:
            agora = relogio()
            saida = []
            for (cliente_id, robo), item in self._barrados.items():
                if item[0]:
                    saida.append((cliente_id, robo, item[0]))
                    item[0], item[1] = 0, agora
            return saida


limitador = Limitador()
