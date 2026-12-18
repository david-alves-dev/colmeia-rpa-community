"""Live updates to browsers, kept separate per client: a message published
for one client only reaches that client's open screens."""

import asyncio
from collections import Counter, defaultdict

from fastapi import WebSocket


class Hub:
    def __init__(self) -> None:
        self.conexoes: dict[int, set[WebSocket]] = defaultdict(set)
        # paired TVs (api_telas.py) with a screen open now: id -> connections
        self.telas: Counter[int] = Counter()
        self.loop: asyncio.AbstractEventLoop | None = None

    def vincular(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop

    def entrar(self, cliente_id: int, ws: WebSocket) -> None:
        self.conexoes[cliente_id].add(ws)

    def sair(self, cliente_id: int, ws: WebSocket) -> None:
        self.conexoes[cliente_id].discard(ws)

    def tela_entrou(self, tela_id: int) -> None:
        self.telas[tela_id] += 1

    def tela_saiu(self, tela_id: int) -> None:
        self.telas[tela_id] -= 1
        if self.telas[tela_id] <= 0:
            del self.telas[tela_id]

    def tela_ligada(self, tela_id: int) -> bool:
        return self.telas.get(tela_id, 0) > 0

    async def _enviar(self, cliente_id: int, mensagem: dict) -> None:
        for ws in list(self.conexoes.get(cliente_id, ())):
            try:
                await ws.send_json(mensagem)
            except Exception:
                self.sair(cliente_id, ws)

    async def _encerrar(self, cliente_id: int) -> None:
        for ws in list(self.conexoes.pop(cliente_id, ())):
            try:
                await ws.close(code=4404)
            except Exception:
                pass

    def encerrar(self, cliente_id: int) -> None:
        """Closes every open connection of a client (it was deleted)."""
        if self.loop is None or self.loop.is_closed():
            self.conexoes.pop(cliente_id, None)
            return
        asyncio.run_coroutine_threadsafe(self._encerrar(cliente_id), self.loop)

    def publicar(self, cliente_id: int, mensagem: dict) -> None:
        """Safe to call from sync routes (thread pool) and from the event loop."""
        if self.loop is None or self.loop.is_closed():
            return
        asyncio.run_coroutine_threadsafe(self._enviar(cliente_id, mensagem), self.loop)


hub = Hub()
