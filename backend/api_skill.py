"""Download of the Claude skill that helps a developer integrate one robot:
a .zip with SKILL.md (sdk/skill_claude, filled with this robot's ID, how its
savings are counted and the panel's address) and the painel_robos.py helper.
Never contains a token."""

import io
import zipfile
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

import config
from auth import Contexto, admin_do_cliente
from db import EconomiaRobo, Robo, get_db
from metricas import FUSO

router = APIRouter(prefix="/api")

SDK_DIR = config.BACKEND_DIR.parent / "sdk"
MODELO_SKILL = SDK_DIR / "skill_claude" / "SKILL.md"
PASTA_SKILL = "integrar-colmeia-rpa"  # must match the skill's `name`


def _minutos(valor: float) -> str:
    texto = f"{valor:.1f}".rstrip("0").rstrip(".").replace(".", ",")
    return f"{texto} min"


def _modo(eco: EconomiaRobo | None) -> tuple[str, str]:
    """(short text for the table, paragraph telling Claude what it means)"""
    if eco is None:
        return (
            "ainda não configurado",
            "> **Modo ainda não configurado.** Ninguém escolheu como contar a economia "
            "deste robô. No passo 1, ajude a pessoa a escolher entre *por execução* e "
            "*por item* e lembre-a de cadastrar a escolha no painel.",
        )
    if eco.modo == "item":
        return (
            f"por item ({_minutos(eco.minutos)} de trabalho manual por item)",
            "> **Modo por item.** O robô precisa informar quantos itens processou em "
            "cada execução (passo 5). Sem a quantidade, a execução não conta economia.",
        )
    return (
        f"por execução ({_minutos(eco.minutos)} de trabalho manual por execução)",
        "> **Modo por execução.** O robô não precisa informar quantidade: pule o "
        "passo 5. Se ele roda em intervalos curtos, o passo 6 continua valendo.",
    )


@router.get("/robos/{codigo}/skill-claude.zip")
def baixar_skill(
    codigo: str, request: Request, ctx: Contexto = Depends(admin_do_cliente), db: Session = Depends(get_db)
):
    robo = db.scalar(
        select(Robo)
        .where(Robo.cliente_id == ctx.cliente.id, Robo.codigo == codigo)
        .options(joinedload(Robo.setor))
    )
    if robo is None:
        raise HTTPException(404, "Robô não encontrado.")
    modo_texto, modo_detalhe = _modo(db.get(EconomiaRobo, robo.id))

    # the address this admin is using is the client's own panel address
    url = str(request.base_url).rstrip("/")
    valores = {
        "{{ROBO_ID}}": robo.codigo,
        "{{ROBO_NOME}}": robo.nome,
        "{{SETOR}}": robo.setor.nome,
        "{{MODO_TEXTO}}": modo_texto,
        "{{MODO_DETALHE}}": modo_detalhe,
        "{{URL}}": url,
        "{{GERADO_EM}}": datetime.now(FUSO).strftime("%d/%m/%Y %H:%M (horário de Brasília)"),
    }
    skill = MODELO_SKILL.read_text(encoding="utf-8")
    for marcador, valor in valores.items():
        skill = skill.replace(marcador, valor)

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{PASTA_SKILL}/SKILL.md", skill)
        z.write(SDK_DIR / "painel_robos.py", f"{PASTA_SKILL}/painel_robos.py")
    nome = f"skill-colmeia-rpa-{robo.codigo}.zip"
    return Response(
        content=buffer.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{nome}"'},
    )
