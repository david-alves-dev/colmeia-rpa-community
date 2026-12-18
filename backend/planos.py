"""Plans: every feature is in every plan, and a plan only caps how many robots
a client may register (plus robots contracted on top of it). A client with no
plan has no cap. The cap only blocks new robots: a client above it (moved to
a smaller plan) keeps every robot and its events, and just can't add more.

Routes: the Colmeia RPA team manages plans (`/api/admin/planos`) and gives
them to clients (api_admin.editar_cliente); a client sees its own usage
(`/api/plano`). Robots are created in api_escritorio.criar_robo and
conector_mcp.cadastrar_robo, both through `exigir_vaga_de_robo`."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from auth import Contexto, admin_geral, com_cliente
from db import Cliente, Plano, Robo, get_db, iso

router = APIRouter(prefix="/api")

# the plans on the landing page, created on a database without any
PLANOS_INICIAIS = [
    ("Essencial", 5, 5990, False),
    ("Equipe", 10, 10990, False),
    ("Profissional", 20, 19990, False),
    ("Empresa", 50, 44990, True),
]

ROBOS_ADICIONAIS_MAX = 10_000

# the plan of self sign-up clients (cadastro.py), created when missing
PLANO_GRATIS = ("Grátis", 2)


def plano_gratis(db: Session) -> Plano:
    nome, limite = PLANO_GRATIS
    plano = db.scalar(select(Plano).where(Plano.nome == nome))
    if plano is None:
        plano = Plano(nome=nome, limite_robos=limite, preco_centavos=0, ordem=0)
        db.add(plano)
        db.commit()
    return plano


def criar_planos_iniciais(db: Session) -> None:
    if db.scalar(select(func.count(Plano.id))):
        return
    for ordem, (nome, limite, preco, prioritario) in enumerate(PLANOS_INICIAIS, start=1):
        db.add(Plano(nome=nome, limite_robos=limite, preco_centavos=preco, atendimento_prioritario=prioritario, ordem=ordem))
    db.commit()


def contar_robos(db: Session, cliente_id: int) -> int:
    """The client's robots, without the example robot of a new account
    (primeiros_passos.py), which never takes a place in the plan."""
    consulta = select(func.count(Robo.id)).where(
        Robo.cliente_id == cliente_id, or_(Robo.origem.is_(None), Robo.origem != "exemplo")
    )
    return db.scalar(consulta) or 0


def limite_de_robos(db: Session, cliente: Cliente) -> tuple[Plano | None, int | None]:
    """The client's plan and how many robots it may have (None = no cap)."""
    plano = db.get(Plano, cliente.plano_id) if cliente.plano_id else None
    if plano is None:
        return None, None
    return plano, plano.limite_robos + (cliente.robos_adicionais or 0)


def uso_do_plano(db: Session, cliente: Cliente) -> dict:
    plano, limite = limite_de_robos(db, cliente)
    robos = contar_robos(db, cliente.id)
    return {
        "plano": plano.nome if plano else None,
        "atendimento_prioritario": bool(plano and plano.atendimento_prioritario),
        "robos_adicionais": cliente.robos_adicionais or 0,
        "limite_robos": limite,
        "robos": robos,
        "pode_cadastrar": limite is None or robos < limite,
    }


def mensagem_de_limite(plano: Plano, limite: int) -> str:
    return (
        f"Sua conta permite até {limite} {'robô' if limite == 1 else 'robôs'} (limite de uso justo) e esse limite já foi atingido. "
        "Exclua um robô que não usa mais ou fale com a Colmeia RPA para ampliar o limite."
    )


def vaga_de_robo(db: Session, cliente: Cliente) -> str | None:
    """None when one more robot fits; otherwise the message explaining why not."""
    plano, limite = limite_de_robos(db, cliente)
    if limite is None or contar_robos(db, cliente.id) < limite:
        return None
    return mensagem_de_limite(plano, limite)


def exigir_vaga_de_robo(db: Session, cliente: Cliente) -> None:
    mensagem = vaga_de_robo(db, cliente)
    if mensagem:
        raise HTTPException(403, mensagem)


# ---- the client's own usage --------------------------------------------------


@router.get("/plano")
def meu_plano(ctx: Contexto = Depends(com_cliente), db: Session = Depends(get_db)):
    return uso_do_plano(db, ctx.cliente)


# ---- plans (Colmeia RPA only) ------------------------------------------------


def plano_json(db: Session, p: Plano) -> dict:
    clientes = db.scalar(select(func.count(Cliente.id)).where(Cliente.plano_id == p.id)) or 0
    return {
        "id": p.id,
        "nome": p.nome,
        "limite_robos": p.limite_robos,
        "preco_centavos": p.preco_centavos,
        "atendimento_prioritario": p.atendimento_prioritario,
        "ativo": p.ativo,
        "ordem": p.ordem,
        "clientes": clientes,
        "criado_em": iso(p.criado_em),
    }


class DadosPlano(BaseModel):
    nome: str = Field(min_length=1, max_length=60)
    limite_robos: int = Field(ge=1, le=100_000)
    preco_centavos: int = Field(ge=0, le=100_000_000)
    atendimento_prioritario: bool = False
    ativo: bool = True


def _nome_livre(db: Session, nome: str, plano_id: int | None = None) -> str:
    nome = nome.strip()
    if not nome:
        raise HTTPException(400, "Informe o nome do plano.")
    outro = db.scalar(select(Plano.id).where(func.lower(Plano.nome) == nome.lower()))
    if outro and outro != plano_id:
        raise HTTPException(400, "Já existe um plano com esse nome.")
    return nome


@router.get("/admin/planos")
def listar_planos(_: Contexto = Depends(admin_geral), db: Session = Depends(get_db)):
    return [plano_json(db, p) for p in db.scalars(select(Plano).order_by(Plano.ordem, Plano.limite_robos, Plano.id))]


@router.post("/admin/planos", status_code=201)
def criar_plano(dados: DadosPlano, _: Contexto = Depends(admin_geral), db: Session = Depends(get_db)):
    nome = _nome_livre(db, dados.nome)
    ordem = (db.scalar(select(func.max(Plano.ordem))) or 0) + 1
    p = Plano(
        nome=nome,
        limite_robos=dados.limite_robos,
        preco_centavos=dados.preco_centavos,
        atendimento_prioritario=dados.atendimento_prioritario,
        ativo=dados.ativo,
        ordem=ordem,
    )
    db.add(p)
    db.commit()
    return plano_json(db, p)


def _plano(db: Session, plano_id: int) -> Plano:
    p = db.get(Plano, plano_id)
    if p is None:
        raise HTTPException(404, "Plano não encontrado.")
    return p


@router.put("/admin/planos/{plano_id}")
def editar_plano(plano_id: int, dados: DadosPlano, _: Contexto = Depends(admin_geral), db: Session = Depends(get_db)):
    p = _plano(db, plano_id)
    p.nome = _nome_livre(db, dados.nome, p.id)
    p.limite_robos = dados.limite_robos
    p.preco_centavos = dados.preco_centavos
    p.atendimento_prioritario = dados.atendimento_prioritario
    p.ativo = dados.ativo
    db.commit()
    return plano_json(db, p)


@router.delete("/admin/planos/{plano_id}")
def excluir_plano(plano_id: int, _: Contexto = Depends(admin_geral), db: Session = Depends(get_db)):
    p = _plano(db, plano_id)
    if db.scalar(select(func.count(Cliente.id)).where(Cliente.plano_id == p.id)):
        raise HTTPException(400, "Há clientes neste plano. Troque o plano deles antes, ou desative o plano.")
    db.delete(p)
    db.commit()
    return {"ok": True}
