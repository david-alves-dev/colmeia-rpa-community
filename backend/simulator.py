"""Fake robot activity for demos. Off by default; turn on with the SIMULADOR
environment variable ("all" or a comma-separated list of client slugs).

Real robots don't go through here: they call POST /api/eventos.
"""

import asyncio
import random

from sqlalchemy import select

import config
from db import Cliente, Robo, SessionLocal
from servicos import registrar_evento

STATUSES = ["idle", "working", "success", "error"]
STATUS_WEIGHTS = [1, 4, 3, 1]


def _um_evento() -> None:
    with SessionLocal() as db:
        consulta = select(Robo)
        if config.SIMULADOR != "all":
            slugs = [s.strip() for s in config.SIMULADOR.split(",") if s.strip()]
            consulta = consulta.join(Cliente, Cliente.id == Robo.cliente_id).where(Cliente.slug.in_(slugs))
        robos = db.scalars(consulta).all()
        if not robos:
            return
        robo = random.choice(robos)
        status = random.choices(STATUSES, weights=STATUS_WEIGHTS, k=1)[0]
        registrar_evento(db, robo, status, "Evento simulado" if status == "error" else None, alertar=False)


async def rodar_simulador(interval_seconds: float = 2.5) -> None:
    while True:
        await asyncio.sleep(interval_seconds * random.uniform(0.5, 1.5))
        try:
            await asyncio.to_thread(_um_evento)
        except Exception as e:  # keep the demo running whatever happens
            print(f"[simulador] erro: {e}")
