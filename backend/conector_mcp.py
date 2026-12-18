"""The AI connector's MCP server (docs/conector-mcp.md, sections 2, 3, 5 and 7).

Streamable HTTP without state: each POST /mcp carries one JSON-RPC message
and gets a plain JSON answer (no SSE, no session), which fits a one-CPU
server. Only what the connector needs: initialize, ping, tools/list and
tools/call. Every request needs a Bearer token from conector_oauth; the
client and the person come from that connection, never from the message.

Tools: ver_colmeia, ver_resultados, cadastrar_robo, atualizar_robo and
atualizar_funcao (client admins; the three writes go in two steps, summary
then confirmation code), iniciar_execucao (also resumes a run after the
person asked for changes), aguardar_validacao, finalizar_execucao and
testar_robo. Events go through the same path as the
robots' (limits, id_envio, WebSocket). Runs still open live in
ExecucaoAberta, per connection: a newer run of the same person on the same
robot closes the older one as "abandoned", and fechar_execucoes_vencidas
closes the ones past the robot's time limit.
"""

import json
import logging
import random
import threading
import time
import uuid
from collections import defaultdict, deque
from datetime import timedelta

from fastapi import APIRouter, Depends, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload

from api_escritorio import TEMPO_LIMITE_MAX_MIN
from api_metricas import CUSTO_HORA_MAX_CENTAVOS, MINUTOS_MAX, avisar_metricas
from auth import PERFIL_ADMIN, PERFIL_COLMEIA, _com_fuso, endereco, sha256
from conector_oauth import conector_ligado, endereco_base, usuario_pode_usar
from db import (
    Cliente,
    ConexaoIA,
    EconomiaRobo,
    ExecucaoAberta,
    FuncaoCusto,
    Robo,
    SessionLocal,
    Setor,
    utcnow,
)
from limites import LIMITE_PADRAO_MIN, InfoToken, limitador
from metricas import MENSAGEM_TESTE, calcular, config_do_cliente, periodo_anterior, resolver_periodo
from planos import vaga_de_robo
from servicos import MENSAGEM_MAX, ORIGEM_EXEMPLO, anotar_barrados, avisar_cadastro, registrar_evento, slugify, sugerir_codigo

router = APIRouter(dependencies=[Depends(conector_ligado)])

VERSOES = ("2025-11-25", "2025-06-18", "2025-03-26")
VERSAO_SERVIDOR = "1.0"
_USO_ATUALIZAR_APOS = timedelta(minutes=5)

# an AI run without an end is closed after this (minutes), unless the robot
# sets its own limit (Robo.tempo_limite_min; 0 = never)
TEMPO_LIMITE_PADRAO_MIN = {"autonoma": 120, "assistida": 8 * 60}
CADASTROS_POR_HORA = 30  # per client: an AI in a loop can't flood the office
_cadastros: dict[int, deque] = defaultdict(deque)
# drafts of the write tools (cadastrar_robo, atualizar_robo, atualizar_funcao): the first call only returns a
# summary and a code; the change is saved when the AI calls again with the code, after the person replied
# (code -> connection, tool + arguments, time)
_rascunhos: dict[str, tuple[int, str, float]] = {}
RASCUNHO_VALIDADE_S = 30 * 60
MAX_RASCUNHOS_CONEXAO = 20  # summaries waiting for an answer, per connection (the oldest go first)
MAX_RASCUNHOS = 5_000
RASCUNHO_ESPERA_S = 8  # a person reads the summary and answers; an AI chaining calls is faster than this
APARENCIAS = ("abelha", "classico", "cobra")
TESTE_SEGUNDOS = 4
# ver_resultados' periods (metricas.resolver_periodo presets)
PERIODOS_TEXTO = {
    "hoje": "hoje",
    "7d": "últimos 7 dias",
    "mes_atual": "este mês",
    "mes_anterior": "mês passado",
    "3m": "últimos 3 meses",
    "6m": "últimos 6 meses",
    "12m": "últimos 12 meses",
    "ano": "este ano",
}
ROBOS_NOS_RESULTADOS = 30

# how the AI explains "por execução" vs "por item" to the person (instructions and the missing-info answer)
EXEMPLO_MODO = (
    'Explique a diferença com um exemplo simples: "Por execução: o tempo da tarefa inteira, sempre do mesmo '
    "tamanho (ex.: gerar o relatório de vendas do dia leva 30 min à mão, toda vez). Por item: o tempo de cada "
    "coisa processada, quando cada execução processa uma quantidade diferente (ex.: lançar uma nota fiscal leva "
    "3 min à mão; se o robô lançar 50 notas numa execução, economizou 150 min; se lançar 10, economizou 30 min). "
    "Dica: se a pergunta 'quantos?' faz sentido (quantas notas, quantos leads, quantos e-mails), é por item.\" "
    "Quando der, use também um exemplo do próprio robô que está sendo cadastrado."
)

INSTRUCOES = """Colmeia RPA é o painel onde a empresa acompanha as automações num escritório virtual: cada automação é um robô que vai até a mesa quando uma execução começa, comemora quando dá certo e solta fumaça quando dá erro, e o painel soma quanto tempo de trabalho manual foi economizado.
Quando a pessoa falar da "Colmeia" ou da "Colmeia RPA" (robôs, automações, setores, economia), é deste conector: use estas ferramentas, sem pedir endereço do site, pasta do projeto ou acesso ao navegador.

Avisar execuções (todas as pessoas conectadas podem):
1. Quando você executar uma tarefa que corresponde a um robô cadastrado (use ver_colmeia: cada robô tem uma descrição do que faz), chame iniciar_execucao antes de começar e finalizar_execucao ao terminar, mesmo que dê erro. Guarde o execucao_id e passe-o nas chamadas seguintes.
2. Robôs "assistida" (a pessoa acompanha e valida): a cada entrega, chame aguardar_validacao. Se a pessoa pedir ajustes, chame iniciar_execucao com o mesmo execucao_id (é a mesma execução). Só finalize com sucesso depois que ela aprovar; quando parecer pronto, pergunte "Posso considerar concluído?". Se ela desistir, finalize com resultado nao_concluida.
3. Robôs "por item": informe em itens_processados quantos itens a execução processou de verdade. Nunca invente esse número.
4. Se o aplicativo pedir confirmação para usar uma ferramenta da Colmeia, ou bloquear um aviso, explique em uma linha que essa confirmação é do próprio aplicativo (Claude, ChatGPT), não da Colmeia, e sugira escolher "Sempre permitir" para iniciar_execucao e finalizar_execucao, para não perguntar a cada execução. Não diga que a Colmeia negou permissão.
5. testar_robo só confere a conexão (o robô vai até a mesa e comemora): não faz trabalho nenhum, não conta na economia e não substitui a primeira execução de verdade.

Conectar uma skill, tarefa ou instrução:
6. "Conectar uma skill (ou tarefa, tarefa agendada, GPT, instrução) na Colmeia" quer dizer colocar dentro dela a frase de aviso do robô, para que cada execução avise a Colmeia. A Colmeia não tem um campo de "skill vinculada": a ligação é essa frase.
7. Chame ver_colmeia e pergunte em qual robô conectar, listando os robôs existentes com o setor e a opção "criar um robô novo". Se não houver robôs, vá direto ao cadastro (regras abaixo). Nunca escolha o robô pela pessoa.
8. Robô já cadastrado: use a frase_de_aviso que ver_colmeia mostra para ele; não cadastre outro.
9. Coloque a frase dentro da skill. Se você não puder editar a skill (por exemplo, uma skill de um conjunto compartilhado, só leitura, ou um app que só deixa propor skills), crie uma versão com o mesmo conteúdo e a frase, mostre para a pessoa salvar e explique em uma linha: "Não consigo alterar a sua skill por aqui, então preparei uma versão já conectada à Colmeia: salve e use esta daqui em diante." Se nem isso for possível, entregue a frase para a pessoa colar.
10. Se a pessoa ainda não tem a skill, ajude a montá-la, cadastre o robô dela e já escreva a skill com a frase de aviso.
11. Depois de conectar, ofereça um teste com testar_robo e diga que a primeira execução de verdade da skill é a que começa a somar economia.

Cadastrar robôs (só administradores; ver_colmeia diz se a pessoa pode):
12. Quando for preciso um robô novo (para uma automação ou skill, ou porque a pessoa pediu), conduza o cadastro como uma conversa. Chame ver_colmeia antes e só pergunte o que falta, explicando cada informação em uma linha:
   - nome no painel (como o robô aparece no escritório);
   - setor (a sala do escritório; ofereça os existentes antes de criar outro);
   - o que a automação faz, em uma frase (é como você vai reconhecer a tarefa depois);
   - se roda sozinha (autonoma) ou se a pessoa acompanha e valida (assistida);
   - tempo manual: quanto uma pessoa levaria para fazer à mão, por execução ou por item (vira "horas economizadas"). {exemplo_modo};
   - quem faria esse trabalho: a função e o custo médio por hora dela (vira os "R$ economizados"). Peça a média da função, nunca o salário de uma pessoa, e diga que ela pode deixar em branco e preencher no painel.
   Se a empresa ainda não tiver setores (comecando_do_zero), explique antes, em duas frases, como a Colmeia calcula a economia.
13. Pergunte cada informação à pessoa; nunca escolha por ela o setor, o tipo, o tempo, a função ou o custo (ofereça os setores existentes ou um novo). Sempre pergunte o tempo manual e a função com o custo por hora antes de cadastrar: são eles que fazem a Colmeia mostrar a economia. Se faltarem, cadastrar_robo não grava nada e pede para você perguntar. Só se a pessoa disser que prefere informar depois, chame com economia_depois=true (o robô aparece no escritório, mas sem tempo não soma economia e sem função não soma R$). Nunca invente o tempo nem o custo.
   cadastrar_robo funciona em duas etapas: chamada sem confirmacao, ela não grava nada e devolve um resumo com a conta de exemplo e um código. Mostre o resumo, pergunte se está certo e espere a resposta da pessoa; só depois chame de novo com os mesmos dados e confirmacao=<código>.
14. Depois de cadastrar, coloque a frase de aviso que cadastrar_robo devolve na skill, tarefa ou instrução, como nas regras 9 a 11.

Mudar e consultar:
15. Para mudar um robô já cadastrado (nome, setor, o que faz, tipo, tempo manual, função, tempo limite) use atualizar_robo; para mudar o custo por hora de uma função, atualizar_funcao. As duas funcionam em duas etapas, como cadastrar_robo: mostre o resumo, espere o "sim" da pessoa e só então confirme. Nunca mude o que a pessoa não pediu.
16. Para perguntas sobre resultados ("quanto meus robôs economizaram este mês?", "qual robô deu mais erro?"), use ver_resultados com o período pedido.""".replace("{exemplo_modo}", EXEMPLO_MODO)

_PROPRIEDADES_ROBO = {"robo_id": {"type": "string", "description": "id do robô, como aparece em ver_colmeia"}}
_ESCRITA = {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}

FERRAMENTAS = [
    {
        "name": "ver_colmeia",
        "title": "Ver a Colmeia RPA",
        "description": (
            "Colmeia RPA (também chamada só de Colmeia: o escritório virtual de robôs e o painel de economia das automações da empresa). Mostra a empresa conectada, se a pessoa pode cadastrar robôs, os setores, as funções com o custo "
            "por hora (só para administradores) e os robôs: id (use-o nas outras ferramentas), descrição do que "
            "cada um faz, tipo (autonoma ou assistida), status e como a economia é contada, com o que falta "
            "configurar, e a frase de aviso que conecta uma skill ou tarefa a cada robô. Use para reconhecer qual "
            "robô corresponde a uma tarefa, antes de conectar uma skill e antes de cadastrar um robô. Use "
            "sempre que a pessoa falar da Colmeia, dos robôs, das automações ou da economia delas."
        ),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "ver_resultados",
        "title": "Ver resultados na Colmeia RPA",
        "description": (
            "Resultados das automações na Colmeia RPA (também chamada só de Colmeia): horas economizadas, R$ "
            "economizados (quando o perfil pode ver), execuções com sucesso e erros, no total e por robô, com a "
            "comparação com o período anterior. Use para perguntas como \"quanto meus robôs economizaram este mês?\" "
            "ou \"qual robô deu mais erro?\"."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "periodo": {
                    "type": "string",
                    "enum": list(PERIODOS_TEXTO),
                    "description": "hoje, 7d, mes_atual (padrão), mes_anterior, 3m, 6m, 12m ou ano (desde 1º de janeiro)",
                },
                "robo_id": {"type": "string", "description": "só os resultados deste robô (id de ver_colmeia)"},
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "cadastrar_robo",
        "title": "Cadastrar robô na Colmeia RPA",
        "description": (
            "Cadastra um robô novo na Colmeia RPA (também chamada só de Colmeia): uma automação, tarefa, skill ou "
            "tarefa agendada vira um robô no escritório virtual (só administradores), criando o setor "
            "e a função se ainda não existirem. Antes de chamar, pergunte à pessoa, uma coisa por vez: nome, setor, "
            "o que faz, se roda sozinha ou é acompanhada, quanto tempo uma pessoa levaria à mão (por execução ou por "
            "item) e quem faria esse trabalho (a função e o custo médio por hora dela). Nunca invente tempo nem custo. "
            "Sem o tempo e a função nada é gravado, a não ser que a pessoa diga que prefere informar depois "
            "(economia_depois=true). Nunca escolha por ela setor, tipo, tempo, função ou custo: ofereça os setores "
            "existentes ou um novo. Sem confirmacao, nada é gravado: a resposta traz um resumo e um código; mostre o "
            "resumo, espere a pessoa aprovar e chame de novo com os mesmos dados e confirmacao=<código>. Se "
            "houver robô com nome parecido, nada é criado e a resposta lista os parecidos: pergunte se é um deles "
            "e, se não for, chame de novo com confirmar_novo=true. Devolve a frase de aviso para pôr na tarefa."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "nome": {"type": "string", "description": "nome no painel, ex.: Conferência de notas"},
                "setor": {"type": "string", "description": "setor existente ou novo (a sala do escritório)"},
                "descricao": {"type": "string", "description": "o que a automação faz, em uma frase"},
                "tipo": {
                    "type": "string",
                    "enum": ["autonoma", "assistida"],
                    "description": "autonoma: roda sozinha; assistida: a pessoa acompanha e valida o resultado",
                },
                "modo_economia": {
                    "type": "string",
                    "enum": ["execucao", "item"],
                    "description": (
                        "execucao: o tempo da tarefa inteira, sempre do mesmo tamanho (ex.: relatório do dia, 30 min); "
                        "item: o tempo de cada coisa processada, quando a quantidade muda a cada execução (ex.: 3 min "
                        "por nota fiscal). Pergunte à pessoa com um exemplo; nunca escolha por ela"
                    ),
                },
                "minutos_manuais": {
                    "type": "number",
                    "exclusiveMinimum": 0,
                    "description": "quanto tempo uma pessoa levaria à mão, em minutos, por execução ou por item",
                },
                "funcao": {"type": "string", "description": "função de quem faria o trabalho à mão (existente ou nova)"},
                "custo_hora": {
                    "type": "number",
                    "exclusiveMinimum": 0,
                    "description": "custo médio por hora da função, em reais; obrigatório para uma função nova",
                },
                "economia_depois": {
                    "type": "boolean",
                    "description": "true só se a pessoa disse que prefere informar o tempo manual ou a função depois, no painel",
                },
                "aparencia": {"type": "string", "enum": list(APARENCIAS), "description": "visual do robô; sem ela, sorteia"},
                "confirmacao": {
                    "type": "string",
                    "description": "código do resumo, só depois que a pessoa aprovou o resumo em uma resposta dela",
                },
                "confirmar_novo": {"type": "boolean", "description": "true para criar mesmo havendo robô com nome parecido"},
            },
            "required": ["nome", "setor", "descricao", "tipo"],
            "additionalProperties": False,
        },
        "annotations": {**_ESCRITA, "idempotentHint": False},
    },
    {
        "name": "atualizar_robo",
        "title": "Mudar robô na Colmeia RPA",
        "description": (
            "Muda um robô já cadastrado na Colmeia RPA (só administradores): nome, setor (existente ou novo), o que "
            "faz, tipo, tempo manual, função ou tempo limite. Mande só o que a pessoa pediu para mudar; o resto fica "
            "como está (o id do robô nunca muda). Serve também para completar o tempo e a função que ficaram para "
            "depois no cadastro. Sem confirmacao, nada é gravado: a resposta traz o resumo das mudanças e um código; "
            "mostre o resumo, espere a pessoa aprovar e chame de novo com os mesmos dados e confirmacao=<código>. "
            "Para mudar o custo por hora de uma função que já existe, use atualizar_funcao."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                **_PROPRIEDADES_ROBO,
                "nome": {"type": "string", "description": "novo nome no painel"},
                "setor": {"type": "string", "description": "setor para onde o robô vai (existente ou novo)"},
                "descricao": {"type": "string", "description": "o que a automação faz, em uma frase"},
                "tipo": {"type": "string", "enum": ["autonoma", "assistida"]},
                "modo_economia": {
                    "type": "string",
                    "enum": ["execucao", "item"],
                    "description": "execucao: tempo da tarefa inteira; item: tempo de cada coisa processada",
                },
                "minutos_manuais": {"type": "number", "exclusiveMinimum": 0, "description": "minutos à mão, por execução ou por item"},
                "funcao": {"type": "string", "description": "função de quem faria o trabalho à mão (existente ou nova)"},
                "custo_hora": {"type": "number", "exclusiveMinimum": 0, "description": "custo médio por hora, só para uma função nova"},
                "tempo_limite_min": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "minutos até a Colmeia encerrar uma execução sem fim avisado; 0 = sem limite",
                },
                "confirmacao": {"type": "string", "description": "código do resumo, só depois que a pessoa aprovou"},
            },
            "required": ["robo_id"],
            "additionalProperties": False,
        },
        "annotations": {**_ESCRITA, "idempotentHint": True},
    },
    {
        "name": "atualizar_funcao",
        "title": "Mudar custo de função na Colmeia RPA",
        "description": (
            "Muda o custo médio por hora (ou o nome) de uma função na Colmeia RPA (só administradores). A economia "
            "em R$ de todos os robôs da função muda junto, inclusive a de períodos passados. Sem confirmacao, nada "
            "é gravado: a resposta diz quantos robôs usam a função e traz um código; mostre isso à pessoa, espere "
            "ela aprovar e chame de novo com os mesmos dados e confirmacao=<código>. Use a média da função, nunca "
            "o salário de uma pessoa."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "funcao": {"type": "string", "description": "nome da função, como aparece em ver_colmeia"},
                "custo_hora": {"type": "number", "exclusiveMinimum": 0, "description": "novo custo médio por hora, em reais"},
                "novo_nome": {"type": "string", "description": "novo nome da função, se a pessoa pediu"},
                "confirmacao": {"type": "string", "description": "código do resumo, só depois que a pessoa aprovou"},
            },
            "required": ["funcao"],
            "additionalProperties": False,
        },
        "annotations": {**_ESCRITA, "idempotentHint": True},
    },
    {
        "name": "iniciar_execucao",
        "title": "Colmeia RPA: avisar início de execução",
        "description": (
            "Avisa a Colmeia RPA que uma execução começou: o robô vai até a mesa. Chame antes de começar a tarefa. "
            "Sem execucao_id, começa uma execução nova (e encerra como não concluída uma execução sua ainda aberta "
            "neste robô). Com o execucao_id de uma execução que aguardava validação, retoma a mesma execução "
            "(a pessoa pediu ajustes)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                **_PROPRIEDADES_ROBO,
                "descricao": {"type": "string", "description": "o que esta execução vai fazer, em poucas palavras"},
                "execucao_id": {"type": "string", "description": "para retomar uma execução que aguardava validação"},
            },
            "required": ["robo_id"],
            "additionalProperties": False,
        },
        "annotations": {**_ESCRITA, "idempotentHint": False},
    },
    {
        "name": "aguardar_validacao",
        "title": "Colmeia RPA: avisar que espera validação",
        "description": (
            "Avisa a Colmeia RPA que você entregou e espera a pessoa validar. Para tarefas acompanhadas pela pessoa: você entregou um resultado e espera ela validar. O robô fica "
            "na mesa como \"aguardando você\". Se ela pedir ajustes, retome com iniciar_execucao e o mesmo "
            "execucao_id; se aprovar, finalize com sucesso."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                **_PROPRIEDADES_ROBO,
                "execucao_id": {"type": "string", "description": "o execucao_id devolvido por iniciar_execucao"},
                "mensagem": {"type": "string", "description": "o que foi entregue, ex.: Primeira versão do carrossel"},
            },
            "required": ["robo_id", "execucao_id"],
            "additionalProperties": False,
        },
        "annotations": {**_ESCRITA, "idempotentHint": True},
    },
    {
        "name": "finalizar_execucao",
        "title": "Colmeia RPA: avisar fim de execução",
        "description": (
            "Avisa a Colmeia RPA que a execução terminou: sucesso (o robô comemora e a economia soma), erro (solta "
            "fumaça) ou nao_concluida (a pessoa desistiu; sem economia e sem fumaça). Chame sempre ao terminar. Em "
            "tarefas acompanhadas, use sucesso só depois que a pessoa aprovar."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                **_PROPRIEDADES_ROBO,
                "resultado": {"type": "string", "enum": ["sucesso", "erro", "nao_concluida"]},
                "execucao_id": {"type": "string", "description": "o execucao_id devolvido por iniciar_execucao"},
                "itens_processados": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "quantos itens a execução processou de verdade (robôs por item); 0 = não havia nada a fazer",
                },
                "mensagem": {"type": "string", "description": "resumo do que aconteceu, ou o motivo do erro"},
            },
            "required": ["robo_id", "resultado"],
            "additionalProperties": False,
        },
        "annotations": {**_ESCRITA, "idempotentHint": True},
    },
    {
        "name": "testar_robo",
        "title": "Testar robô na Colmeia RPA",
        "description": (
            "Mostra no escritório da Colmeia RPA o robô funcionando (vai até a mesa e comemora alguns segundos depois), sem contar "
            "na economia. Use depois de cadastrar ou de conectar uma skill, quando a pessoa quiser ver. É só um "
            "teste da conexão: não substitui a primeira execução de verdade. Só administradores."
        ),
        "inputSchema": {"type": "object", "properties": dict(_PROPRIEDADES_ROBO), "required": ["robo_id"], "additionalProperties": False},
        "annotations": {**_ESCRITA, "idempotentHint": False},
    },
]

STATUS_TEXTO = {
    "idle": "ocioso",
    "working": "trabalhando agora",
    "waiting": "aguardando validação",
    "success": "última execução: sucesso",
    "error": "última execução: erro",
    "abandoned": "última execução: não concluída",
}
TIPO_TEXTO = {"autonoma": "roda sozinha", "assistida": "acompanhada pela pessoa"}


class ErroFerramenta(Exception):
    """A tool error the AI should read and repeat to the person."""


# ---- authentication ---------------------------------------------------------------


def _nao_autorizado(request: Request, descricao: str) -> JSONResponse:
    base = endereco_base(request)
    return JSONResponse(
        {"error": "invalid_token", "error_description": descricao},
        status_code=401,
        headers={
            # ASCII only: header values can't carry accents (the text is in the body)
            "WWW-Authenticate": f'Bearer resource_metadata="{base}/.well-known/oauth-protected-resource", error="invalid_token"'
        },
    )


_log = logging.getLogger("uvicorn.error")


def _recusa(motivo: str) -> None:
    # why a token was refused (never the token itself): the AI apps only show "couldn't connect"
    _log.info("conector: token recusado (%s)", motivo)


def _conexao(db: Session, request: Request) -> ConexaoIA | None:
    cabecalho = request.headers.get("authorization") or ""
    if not cabecalho.lower().startswith("bearer "):
        _recusa("sem cabeçalho Bearer")
        return None
    token = cabecalho[7:].strip()
    hash_token = sha256(token)
    conexao = db.scalar(
        select(ConexaoIA)
        .where(ConexaoIA.access_hash == hash_token)
        .options(joinedload(ConexaoIA.cliente), joinedload(ConexaoIA.usuario))
    )
    agora = utcnow()
    if conexao is None:
        # the access token just replaced by a refresh still works for a moment (calls already on their way)
        anterior = db.scalar(
            select(ConexaoIA)
            .where(ConexaoIA.access_anterior_hash == hash_token)
            .options(joinedload(ConexaoIA.cliente), joinedload(ConexaoIA.usuario))
        )
        if anterior is not None and anterior.access_anterior_expira_em and _com_fuso(anterior.access_anterior_expira_em) >= agora:
            conexao = anterior
        elif anterior is not None:
            _recusa(f"conexão {anterior.id}: access anterior à renovação, fora da folga")
            return None
    if conexao is None:
        tipo = "refresh" if token.startswith("cir_") else "access" if token.startswith("cia_") else "formato desconhecido"
        conhecido = db.scalar(select(ConexaoIA.id).where(ConexaoIA.refresh_hash == sha256(token)))
        _recusa(f"desconhecido, tipo {tipo}" + (", é o refresh token de uma conexão" if conhecido else ""))
        return None
    if conexao.revogada_em is not None:
        _recusa(f"conexão {conexao.id} revogada")
        return None
    if conexao.access_hash == hash_token and _com_fuso(conexao.access_expira_em) < agora:
        _recusa(f"conexão {conexao.id}: access vencido há {int((agora - _com_fuso(conexao.access_expira_em)).total_seconds())} s")
        return None
    if not usuario_pode_usar(conexao.usuario, conexao.cliente_id):
        _recusa(f"conexão {conexao.id}: usuário sem acesso")
        return None
    mudou = False
    if conexao.rotacionada_em is not None and conexao.access_hash == hash_token:
        # the new access token reached the app: the retry grace for the old refresh token ends,
        # and presenting that refresh again now means it leaked
        conexao.rotacionada_em = None
        mudou = True
    if conexao.usado_em is None or agora - _com_fuso(conexao.usado_em) >= _USO_ATUALIZAR_APOS:
        conexao.usado_em = agora
        mudou = True
    if mudou:
        db.commit()
    return conexao


def _pode_cadastrar(conexao: ConexaoIA) -> bool:
    return conexao.usuario.perfil in (PERFIL_ADMIN, PERFIL_COLMEIA)


def _exigir_admin(conexao: ConexaoIA, acao: str) -> None:
    if not _pode_cadastrar(conexao):
        raise ErroFerramenta(
            f"O perfil de {conexao.usuario.nome} só permite visualizar, então não dá para {acao}. "
            f"Peça a um administrador da {conexao.cliente.nome} (ou peça para ele conectar a conta dele)."
        )


# ---- helpers ------------------------------------------------------------------------

_PALAVRAS_VAZIAS = {"robo", "rpa", "de", "da", "do", "das", "dos", "e", "a", "o", "para", "com"}


def _normalizar(nome: str) -> str:
    """'Robô de Conferência das Notas' -> 'conferencia notas', to spot near duplicates."""
    palavras = [p for p in slugify(nome or "", " ").split() if p not in _PALAVRAS_VAZIAS]
    return " ".join(palavras)


def _parecido(a: str, b: str) -> bool:
    na, nb = _normalizar(a), _normalizar(b)
    if not na or not nb:
        return slugify(a) == slugify(b)
    return na == nb or na in nb or nb in na


def _mesmo_nome(a: str, b: str) -> bool:
    return slugify(a or "", " ") == slugify(b or "", " ")


def _texto(args: dict, chave: str, maximo: int, obrigatorio: str | None = None) -> str | None:
    valor = args.get(chave)
    valor = str(valor).strip() if valor is not None else ""
    if not valor:
        if obrigatorio:
            raise ErroFerramenta(obrigatorio)
        return None
    if len(valor) > maximo:
        raise ErroFerramenta(f"{chave} pode ter até {maximo} caracteres.")
    return valor


def _numero(args: dict, chave: str) -> float | None:
    valor = args.get(chave)
    if valor is None or valor == "":
        return None
    if isinstance(valor, bool):
        raise ErroFerramenta(f"{chave} deve ser um número.")
    try:
        return float(str(valor).replace(",", "."))
    except ValueError:
        raise ErroFerramenta(f"{chave} deve ser um número.") from None


def _robo(db: Session, conexao: ConexaoIA, codigo) -> Robo:
    codigo = str(codigo or "").strip()
    robo = db.scalar(
        select(Robo)
        .where(Robo.cliente_id == conexao.cliente_id, Robo.codigo == codigo)
        .options(joinedload(Robo.setor))
    )
    if robo is None:
        raise ErroFerramenta(
            f"Robô '{codigo}' não encontrado na Colmeia RPA da {conexao.cliente.nome}. "
            "Use ver_colmeia para ver os ids dos robôs cadastrados."
        )
    return robo


def _minutos(valor: float) -> str:
    if valor >= 120:
        horas = valor / 60
        return f"{horas:.1f}".rstrip("0").rstrip(".").replace(".", ",") + " h"
    texto = f"{valor:.1f}".rstrip("0").rstrip(".").replace(".", ",")
    return f"{texto} min"


def _reais(centavos: float) -> str:
    inteiro = f"{centavos / 100:,.2f}"
    return "R$ " + inteiro.replace(",", "X").replace(".", ",").replace("X", ".")


def _escritorio(request: Request, cliente: Cliente) -> str:
    esquema = endereco_base(request).split("://")[0]
    return endereco(esquema, request.headers.get("host"), cliente.slug)


def _permitir_evento(db: Session, conexao: ConexaoIA, codigo: str) -> None:
    """The same per-client and per-robot limits as POST /api/eventos."""
    limite = db.scalar(select(Cliente.limite_eventos_min).where(Cliente.id == conexao.cliente_id))
    info = InfoToken(0, conexao.cliente_id, limite or LIMITE_PADRAO_MIN)
    espera = limitador.permitir(info, codigo)
    if espera:
        anotar_barrados(db, conexao.cliente_id, codigo)
        raise ErroFerramenta(f"Muitos avisos seguidos para este robô. Aguarde {max(1, round(espera))} s e tente de novo.")


def _frase_de_aviso(robo: Robo, modo: str | None) -> str:
    frase = (
        f"Ao começar esta tarefa, avise a Colmeia RPA (iniciar_execucao, robô {robo.codigo}); "
        f"ao terminar, avise o fim (finalizar_execucao)"
    )
    if modo == "item":
        frase += ", informando quantos itens foram processados"
    frase += "."
    if robo.tipo_ia == "assistida":
        frase += (
            " Esta tarefa é acompanhada: a cada entrega, avise que aguarda validação (aguardar_validacao); "
            "só finalize com sucesso depois que eu aprovar e, se eu desistir, finalize como não concluída."
        )
    return frase


def _faltando(eco: EconomiaRobo | None) -> list[str]:
    if eco is None:
        return ["tempo manual (sem ele o robô não soma economia)", "função e custo por hora (sem eles não há R$)"]
    if eco.funcao_id is None:
        return ["função e custo por hora (sem eles não há R$)"]
    return []


# ---- tools ----------------------------------------------------------------------


def ver_colmeia(db: Session, conexao: ConexaoIA, request: Request, _args: dict):
    cliente = conexao.cliente
    admin = _pode_cadastrar(conexao)
    escritorio = _escritorio(request, cliente)
    # the first steps' example robot (primeiros_passos.py) is not the person's:
    # never offered to connect a skill to, never counted
    robos = list(
        db.scalars(
            select(Robo)
            .where(Robo.cliente_id == cliente.id, or_(Robo.origem.is_(None), Robo.origem != ORIGEM_EXEMPLO))
            .options(joinedload(Robo.setor))
            .order_by(Robo.nome)
        )
    )
    economias = {e.robo_id: e for e in db.scalars(select(EconomiaRobo).where(EconomiaRobo.cliente_id == cliente.id))}
    funcoes = list(db.scalars(select(FuncaoCusto).where(FuncaoCusto.cliente_id == cliente.id).order_by(FuncaoCusto.nome)))
    nomes_funcao = {f.id: f.nome for f in funcoes}
    setores = list(db.scalars(select(Setor.nome).where(Setor.cliente_id == cliente.id).order_by(Setor.nome)))

    lista, linhas = [], []
    for r in robos:
        eco = economias.get(r.id)
        economia = None
        if eco:
            economia = {"modo": eco.modo, "minutos": eco.minutos, "funcao": nomes_funcao.get(eco.funcao_id)}
        tipo = r.tipo_ia or "autonoma"
        frase = _frase_de_aviso(r, eco.modo if eco else None)
        item = {
            "id": r.codigo,
            "nome": r.nome,
            "setor": r.setor.nome,
            "descricao": r.descricao,
            "tipo": tipo,
            "status": r.status,
            "economia": economia,
            "falta": _faltando(eco),
            # what goes into the skill/task to connect it to this robot
            "frase_de_aviso": frase,
        }
        lista.append(item)
        if eco:
            conta = f"{_minutos(eco.minutos)} por {'item' if eco.modo == 'item' else 'execução'}"
            if eco.funcao_id:
                conta += f" ({nomes_funcao.get(eco.funcao_id)})"
        else:
            conta = "economia ainda não configurada"
        linha = f"- {r.nome} (id: {r.codigo}) · setor {r.setor.nome} · {TIPO_TEXTO[tipo]} · {conta} · {STATUS_TEXTO.get(r.status, r.status)}"
        if r.descricao:
            linha += f"\n  faz: {r.descricao}"
        linha += f"\n  frase de aviso (para conectar uma skill a este robô): {frase}"
        linhas.append(linha)

    texto = f"Colmeia RPA da {cliente.nome} ({escritorio}). "
    texto += "Você pode cadastrar robôs. " if admin else "Seu perfil só permite visualizar e avisar execuções (não cadastra robôs). "
    texto += f"Setores: {', '.join(setores)}. " if setores else "Ainda não há setores (empresa começando do zero). "
    if admin:
        if funcoes:
            texto += "Funções: " + ", ".join(f"{f.nome} ({_reais(f.custo_hora_centavos)}/h)" for f in funcoes) + ". "
        else:
            texto += "Ainda não há funções com custo por hora. "
    texto += f"\n{len(lista)} robô(s):\n" + "\n".join(linhas) if lista else "\nAinda não há robôs cadastrados."

    dados = {
        "cliente": {"nome": cliente.nome, "escritorio": escritorio},
        "voce": {"nome": conexao.usuario.nome, "pode_cadastrar": admin},
        "comecando_do_zero": not setores,
        "setores": setores,
        "robos": lista,
    }
    if admin:
        dados["funcoes"] = [{"nome": f.nome, "custo_hora": f.custo_hora_centavos / 100} for f in funcoes]
    return texto, dados


def _assinatura(ferramenta: str, args: dict) -> str:
    return json.dumps(
        {"ferramenta": ferramenta, **{k: v for k, v in args.items() if k != "confirmacao"}}, sort_keys=True, ensure_ascii=False
    )


def _podar_rascunhos(agora: float) -> None:
    for codigo_velho, (_c, _a, criado) in list(_rascunhos.items()):
        if agora - criado > RASCUNHO_VALIDADE_S:
            _rascunhos.pop(codigo_velho, None)


def _novo_rascunho(conexao: ConexaoIA, assinatura: str) -> str:
    agora = time.monotonic()
    _podar_rascunhos(agora)
    # dicts keep insertion order: the first ones are the oldest
    da_conexao = [c for c, (dono, _a, _t) in _rascunhos.items() if dono == conexao.id]
    for codigo_velho in da_conexao[: max(0, len(da_conexao) - MAX_RASCUNHOS_CONEXAO + 1)]:
        _rascunhos.pop(codigo_velho, None)
    while len(_rascunhos) >= MAX_RASCUNHOS:
        _rascunhos.pop(next(iter(_rascunhos)))
    codigo = uuid.uuid4().hex[:8]
    _rascunhos[codigo] = (conexao.id, assinatura, agora)
    return codigo


def _conferir_rascunho(conexao: ConexaoIA, args: dict, assinatura: str) -> str:
    """'resumo' (no valid code for exactly these arguments: show a new summary), 'rapido' (confirmed before the
    person could have answered) or 'ok' (the code is used up and the change can be saved)."""
    agora = time.monotonic()
    _podar_rascunhos(agora)
    codigo = str(args.get("confirmacao") or "")
    rascunho = _rascunhos.get(codigo)
    if rascunho is None or rascunho[0] != conexao.id or rascunho[1] != assinatura:
        return "resumo"
    if agora - rascunho[2] < RASCUNHO_ESPERA_S:
        return "rapido"
    _rascunhos.pop(codigo, None)
    return "ok"


_RAPIDO_DEMAIS = (
    "Nada foi gravado: a confirmação veio rápido demais. Mostre o resumo à pessoa e espere ela responder antes de confirmar."
)


def _limite_de_cadastros(cliente_id: int) -> None:
    agora = time.monotonic()
    fila = _cadastros[cliente_id]
    while fila and agora - fila[0] > 3600:
        fila.popleft()
    if len(fila) >= CADASTROS_POR_HORA:
        raise ErroFerramenta("Muitos robôs cadastrados na última hora. Aguarde um pouco ou cadastre pelo painel.")
    fila.append(agora)


def _resumo_do_cadastro(db, conexao, args, assinatura, nome, nome_setor, descricao, tipo, modo, minutos, nome_funcao, custo, existente):
    """First step of cadastrar_robo: a summary for the person to approve, and the code that confirms it."""
    setores = [s.nome for s in db.scalars(select(Setor).where(Setor.cliente_id == conexao.cliente_id).order_by(Setor.nome))]
    setor_existe = any(_mesmo_nome(s, nome_setor) for s in setores)
    linhas = [
        f"- nome: {nome}",
        f"- setor: {nome_setor}" + ("" if setor_existe else " (setor novo, será criado)"),
        f"- o que faz: {descricao}",
        "- tipo: " + ("acompanhada (a pessoa valida o resultado)" if tipo == "assistida" else "roda sozinha"),
    ]
    exemplo = None
    if minutos is not None:
        linhas.append(f"- tempo à mão: {_minutos(minutos)} por {'item' if modo == 'item' else 'execução'}")
        n = 100 if modo == "item" else 10
        exemplo = f"a cada {n} {'itens' if modo == 'item' else 'execuções'}: {_minutos(minutos * n)}"
        custo_c = existente.custo_hora_centavos if existente else (round(custo * 100) if custo else None)
        if custo_c:
            exemplo += f" e {_reais(minutos * n / 60 * custo_c)}"
        exemplo += " economizados"
    else:
        linhas.append("- tempo à mão: depois, no painel (até lá não soma economia)")
    if nome_funcao and (existente or custo):
        linhas.append(
            f"- função: {existente.nome} ({_reais(existente.custo_hora_centavos)}/h, já cadastrada)"
            if existente
            else f"- função: {nome_funcao} ({_reais(round(custo * 100))}/h, nova)"
        )
    else:
        linhas.append("- função e custo por hora: depois, no painel (até lá não soma R$)")
    codigo = _novo_rascunho(conexao, assinatura)
    texto = (
        "Nada foi gravado ainda. Mostre este resumo à pessoa e pergunte se está certo:\n"
        + "\n".join(linhas)
        + (f"\nConta de exemplo: {exemplo}." if exemplo else "")
        + f"\nSetores existentes: {', '.join(setores) if setores else 'nenhum ainda'}."
        " Se você escolheu algum valor sem que a pessoa tenha dito (setor, tipo, tempo, função ou custo), pergunte agora."
        " Pare aqui e espere a resposta dela. Quando ela aprovar, chame cadastrar_robo de novo com exatamente os "
        f"mesmos dados e confirmacao=\"{codigo}\". Se ela mudar algo, chame com os dados novos, sem confirmacao, "
        "para um novo resumo."
    )
    return texto, {"cadastrado": False, "resumo": linhas, "exemplo": exemplo, "setores": setores, "confirmacao": codigo}


def cadastrar_robo(db: Session, conexao: ConexaoIA, request: Request, args: dict):
    _exigir_admin(conexao, "cadastrar robôs")
    cliente = conexao.cliente
    # the plan's robot cap, checked before any question or summary
    if limite := vaga_de_robo(db, cliente):
        raise ErroFerramenta(f"Nada foi cadastrado: {limite} Os robôs já cadastrados continuam funcionando normalmente.")
    nome = _texto(args, "nome", 120, "Informe o nome do robô no painel.")
    nome_setor = _texto(args, "setor", 80, "Informe o setor (a sala do escritório).")
    descricao = _texto(args, "descricao", 300, "Informe o que a automação faz, em uma frase.")
    tipo = args.get("tipo")
    if tipo not in ("autonoma", "assistida"):
        raise ErroFerramenta("tipo deve ser 'autonoma' (roda sozinha) ou 'assistida' (a pessoa acompanha e valida).")
    modo = args.get("modo_economia")
    minutos = _numero(args, "minutos_manuais")
    if modo not in (None, "", "execucao", "item"):
        raise ErroFerramenta("modo_economia deve ser 'execucao' ou 'item'.")
    if minutos is not None and not (0 < minutos <= MINUTOS_MAX):
        raise ErroFerramenta("minutos_manuais deve ser maior que zero.")
    if minutos is not None and not modo:
        raise ErroFerramenta("Informe se o tempo manual vale por execução ou por item (modo_economia).")
    if modo and minutos is None:
        raise ErroFerramenta("Informe o tempo manual (minutos_manuais) junto com o modo_economia.")
    nome_funcao = _texto(args, "funcao", 80)
    custo = _numero(args, "custo_hora")
    if custo is not None and not (0 < custo * 100 <= CUSTO_HORA_MAX_CENTAVOS):
        raise ErroFerramenta("custo_hora deve ser maior que zero (em reais por hora).")
    if nome_funcao and minutos is None and args.get("economia_depois"):
        raise ErroFerramenta("A função só entra na conta junto com o tempo manual: informe minutos_manuais e modo_economia.")
    aparencia = args.get("aparencia") or random.choice(APARENCIAS)
    if aparencia not in APARENCIAS:
        raise ErroFerramenta("aparencia deve ser abelha, classico ou cobra.")

    robos = list(db.scalars(select(Robo).where(Robo.cliente_id == cliente.id)))
    parecidos = [r for r in robos if _parecido(r.nome, nome)]
    if parecidos and not args.get("confirmar_novo"):
        lista = [{"id": r.codigo, "nome": r.nome} for r in parecidos]
        texto = (
            "Nada foi cadastrado: já existe robô com nome parecido: "
            + ", ".join(f"{r.nome} (id: {r.codigo})" for r in parecidos)
            + ". Pergunte se a automação é um deles (então use esse id para avisar as execuções). "
            "Se for outro robô, chame cadastrar_robo de novo com confirmar_novo=true."
        )
        return texto, {"cadastrado": False, "parecidos": lista}

    funcoes = list(db.scalars(select(FuncaoCusto).where(FuncaoCusto.cliente_id == cliente.id).order_by(FuncaoCusto.nome)))
    existente = next((f for f in funcoes if nome_funcao and _mesmo_nome(f.nome, nome_funcao)), None)
    perguntas = []
    if minutos is None:
        perguntas.append(
            "quanto tempo uma pessoa levaria para fazer essa tarefa à mão, em minutos, e se esse tempo vale por "
            "execução ou por item processado (vira as horas economizadas). " + EXEMPLO_MODO
        )
    if not nome_funcao:
        texto_funcoes = (
            " As funções já cadastradas são: " + ", ".join(f"{f.nome} ({_reais(f.custo_hora_centavos)}/h)" for f in funcoes) + "."
            if funcoes
            else ""
        )
        perguntas.append(
            "quem faria esse trabalho à mão: a função e o custo médio por hora dela, em reais (vira os R$ economizados; "
            "é a média da função, não o salário de uma pessoa)." + texto_funcoes
        )
    elif existente is None and custo is None:
        perguntas.append(f"o custo médio por hora da função {nome_funcao}, em reais (vira os R$ economizados)")
    if perguntas and not args.get("economia_depois"):
        texto = (
            "Nada foi cadastrado ainda. Pergunte à pessoa: "
            + "; ".join(perguntas)
            + " Depois chame cadastrar_robo de novo com tudo. Se ela preferir informar isso depois, no painel, "
            "chame com economia_depois=true."
        )
        return texto, {"cadastrado": False, "perguntar": perguntas}

    assinatura = _assinatura("cadastrar_robo", args)
    situacao = _conferir_rascunho(conexao, args, assinatura)
    if situacao == "resumo":
        return _resumo_do_cadastro(db, conexao, args, assinatura, nome, nome_setor, descricao, tipo, modo, minutos, nome_funcao, custo, existente)
    if situacao == "rapido":
        return _RAPIDO_DEMAIS, {"cadastrado": False}
    _limite_de_cadastros(cliente.id)

    criados, reaproveitados, avisos = [], [], []
    setor = next((s for s in db.scalars(select(Setor).where(Setor.cliente_id == cliente.id)) if _mesmo_nome(s.nome, nome_setor)), None)
    if setor is None:
        setor = Setor(cliente_id=cliente.id, nome=nome_setor)
        db.add(setor)
        db.flush()
        criados.append(f"setor {setor.nome}")
    else:
        reaproveitados.append(f"setor {setor.nome}")

    funcao = None
    if nome_funcao:
        funcao = existente
        if funcao is not None:
            reaproveitados.append(f"função {funcao.nome} ({_reais(funcao.custo_hora_centavos)}/h)")
            if custo is not None and round(custo * 100) != funcao.custo_hora_centavos:
                avisos.append(
                    f"A função {funcao.nome} já existia com {_reais(funcao.custo_hora_centavos)}/h e o custo não foi "
                    "alterado (mudar o custo muda a economia de todos os robôs dela; isso se faz no painel, em Custos por função)."
                )
        elif custo is None:
            avisos.append(
                f"A função {nome_funcao} não foi criada porque falta o custo por hora: o robô soma horas, mas não R$. "
                "Dá para completar no painel (Custos por função e Tempo por robô)."
            )
        else:
            funcao = FuncaoCusto(cliente_id=cliente.id, nome=nome_funcao, custo_hora_centavos=round(custo * 100))
            db.add(funcao)
            db.flush()
            criados.append(f"função {funcao.nome} ({_reais(funcao.custo_hora_centavos)}/h)")

    robo = Robo(
        cliente_id=cliente.id,
        codigo=sugerir_codigo(db, cliente.id, nome),
        nome=nome,
        setor_id=setor.id,
        aparencia=aparencia,
        criado_por_id=conexao.usuario_id,
        descricao=descricao,
        origem="ia",
        tipo_ia=tipo,
    )
    db.add(robo)
    db.flush()
    eco = None
    if minutos is not None:
        eco = EconomiaRobo(robo_id=robo.id, cliente_id=cliente.id, modo=modo, minutos=minutos, funcao_id=funcao.id if funcao else None)
        db.add(eco)
    db.commit()
    avisar_cadastro(cliente.id)
    avisar_metricas(cliente.id)

    link = f"{_escritorio(request, cliente)}/?robo={robo.codigo}"
    frase = _frase_de_aviso(robo, modo)
    texto = f"Robô '{robo.nome}' cadastrado (id: {robo.codigo}) no setor {setor.nome}. Ver no escritório: {link}"
    if criados:
        texto += "\nCriado também: " + ", ".join(criados) + "."
    if reaproveitados:
        texto += "\nReaproveitado: " + ", ".join(reaproveitados) + "."
    exemplo = None
    if eco:
        n = 100 if modo == "item" else 10
        total_min = eco.minutos * n
        exemplo = f"A cada {n} {'itens' if modo == 'item' else 'execuções'}: {_minutos(total_min)}"
        if funcao:
            exemplo += f" e {_reais(total_min / 60 * funcao.custo_hora_centavos)}"
        exemplo += " economizados."
        texto += f"\nConta de exemplo: {exemplo}"
    falta = _faltando(eco)
    if falta:
        texto += "\nFicou faltando: " + "; ".join(falta) + ". Dá para completar no painel (Economia > Tempo por robô e Custos por função)."
    for aviso in avisos:
        texto += "\n" + aviso
    texto += f"\nFrase para pôr na instrução da tarefa, da tarefa agendada ou da skill:\n{frase}"
    dados = {
        "cadastrado": True,
        "robo_id": robo.codigo,
        "link": link,
        "criados": criados,
        "reaproveitados": reaproveitados,
        "falta": falta,
        "exemplo": exemplo,
        "frase_de_aviso": frase,
    }
    return texto, dados


# ---- results and changes (stage 2) ----------------------------------------------



def _data(iso: str) -> str:
    ano, mes, dia = iso.split("-")
    return f"{dia}/{mes}/{ano}"


def _horas(horas: float) -> str:
    return _minutos(horas * 60) if horas else "0 h"


def _total_texto(total: dict, mostrar_valor: bool) -> str:
    texto = f"{_horas(total['horas'])} economizadas"
    if mostrar_valor:
        texto += f" e {_reais(total.get('valor_centavos') or 0)}"
    return texto + f" · {total['execucoes']} execução(ões) com sucesso · {total['erros']} erro(s)"


def ver_resultados(db: Session, conexao: ConexaoIA, _request: Request, args: dict):
    periodo = args.get("periodo") or "mes_atual"
    if periodo not in PERIODOS_TEXTO:
        raise ErroFerramenta("periodo deve ser um destes: " + ", ".join(PERIODOS_TEXTO) + ".")
    cliente = conexao.cliente
    # the same rule as the dashboard: viewers get R$ only when the client allows it, hourly costs never
    mostrar_valor = _pode_cadastrar(conexao) or config_do_cliente(db, cliente.id).mostrar_valor_visualizador
    de, ate = resolver_periodo(periodo, None, None)
    resultado = calcular(db, cliente.id, de, ate, mostrar_valor)
    ant_de, ant_ate = periodo_anterior(de, ate, ano_passado=periodo == "ano")
    anterior = calcular(db, cliente.id, ant_de, ant_ate, mostrar_valor)

    robos = resultado["robos"]
    total = resultado["total"]
    if args.get("robo_id"):
        robo = _robo(db, conexao, args["robo_id"])
        robos = [l for l in robos if l["id"] == robo.codigo]
        total = robos[0] if robos else total
        anterior_total = next((l for l in anterior["robos"] if l["id"] == robo.codigo), anterior["total"])
    else:
        anterior_total = anterior["total"]

    chave = (lambda l: (l.get("valor_centavos") or 0, l["horas"], l["execucoes"])) if mostrar_valor else (lambda l: (l["horas"], l["execucoes"]))
    ativos = sorted((l for l in robos if l["execucoes"] or l["erros"]), key=chave, reverse=True)
    parados = len(robos) - len(ativos)

    titulo = f"{robos[0]['nome']} na " if args.get("robo_id") and robos else ""
    texto = (
        f"Resultados de {titulo}Colmeia RPA da {cliente.nome}, {PERIODOS_TEXTO[periodo]} "
        f"({_data(resultado['periodo']['de'])} a {_data(resultado['periodo']['ate'])}):\n"
        f"Total: {_total_texto(total, mostrar_valor)}.\n"
        f"Período anterior ({_data(anterior['periodo']['de'])} a {_data(anterior['periodo']['ate'])}): "
        f"{_total_texto(anterior_total, mostrar_valor)}."
    )
    if ativos and not args.get("robo_id"):
        texto += "\nPor robô (mais economia primeiro):"
        for l in ativos[:ROBOS_NOS_RESULTADOS]:
            linha = f"\n- {l['nome']} (id: {l['id']}) · setor {l['setor']} · {l['execucoes']} sucesso(s) · {l['erros']} erro(s) · {_horas(l['horas'])}"
            if mostrar_valor:
                linha += f" · {_reais(l['valor_centavos'])}" if l.get("valor_centavos") is not None else " · sem custo por hora"
            if not l["configurado"]:
                linha += " · sem tempo manual (não soma economia)"
            texto += linha
        if len(ativos) > ROBOS_NOS_RESULTADOS:
            texto += f"\n(e mais {len(ativos) - ROBOS_NOS_RESULTADOS} robô(s) com execuções)"
    if parados and not args.get("robo_id"):
        texto += f"\n{parados} robô(s) sem execuções no período."
    avisos = resultado["avisos"]
    notas = []
    if avisos["nao_configurados"]:
        notas.append(f"{avisos['nao_configurados']} robô(s) sem tempo manual configurado, que não somam economia")
    if avisos["sem_quantidade"]:
        notas.append(f"{avisos['sem_quantidade']} execução(ões) de robôs por item sem a quantidade de itens")
    if mostrar_valor and avisos.get("sem_custo"):
        notas.append(f"{avisos['sem_custo']} robô(s) sem função com custo por hora, que somam horas mas não R$")
    if notas and not args.get("robo_id"):
        texto += "\nAtenção: " + "; ".join(notas) + "."
    if not mostrar_valor:
        texto += "\nO perfil de quem conectou não mostra valores em R$ (só horas)."
    texto += "\nAs horas e os R$ usam o tempo manual e o custo por hora configurados hoje."
    dados = {
        "periodo": resultado["periodo"],
        "mostra_valor": mostrar_valor,
        "total": total,
        "anterior": {"periodo": anterior["periodo"], "total": anterior_total},
        "robos": ativos,
        "sem_execucoes": parados,
        "avisos": avisos,
    }
    return texto, dados


def _modo_texto(modo: str | None, minutos: float | None) -> str:
    if modo is None or minutos is None:
        return "não configurado (não soma economia)"
    return f"{_minutos(minutos)} por {'item' if modo == 'item' else 'execução'}"


def _limite_texto(robo_tipo: str | None, minutos: int | None) -> str:
    if minutos is None:
        padrao = TEMPO_LIMITE_PADRAO_MIN.get(robo_tipo or "autonoma", TEMPO_LIMITE_PADRAO_MIN["autonoma"])
        return f"padrão ({_minutos(padrao)})"
    return "sem limite" if minutos == 0 else _minutos(minutos)


def atualizar_robo(db: Session, conexao: ConexaoIA, request: Request, args: dict):
    _exigir_admin(conexao, "mudar robôs")
    cliente = conexao.cliente
    robo = _robo(db, conexao, args.get("robo_id"))
    eco = db.get(EconomiaRobo, robo.id)
    funcoes = list(db.scalars(select(FuncaoCusto).where(FuncaoCusto.cliente_id == cliente.id).order_by(FuncaoCusto.nome)))
    por_id = {f.id: f for f in funcoes}
    setores = list(db.scalars(select(Setor).where(Setor.cliente_id == cliente.id).order_by(Setor.nome)))
    mudancas, avisos = [], []

    nome = _texto(args, "nome", 120)
    if nome == robo.nome:
        nome = None
    if nome:
        mudancas.append(f"- nome: {robo.nome} → {nome}")

    nome_setor = _texto(args, "setor", 80)
    setor_destino = None
    if nome_setor and not _mesmo_nome(nome_setor, robo.setor.nome):
        setor_destino = next((s for s in setores if _mesmo_nome(s.nome, nome_setor)), None)
        mudancas.append(
            f"- setor: {robo.setor.nome} → {setor_destino.nome if setor_destino else nome_setor}"
            + ("" if setor_destino else " (setor novo, será criado)")
        )
    else:
        nome_setor = None

    descricao = _texto(args, "descricao", 300)
    if descricao == (robo.descricao or None):
        descricao = None
    if descricao:
        mudancas.append(f"- o que faz: {robo.descricao or '(sem descrição)'} → {descricao}")

    tipo = args.get("tipo") or None
    if tipo not in (None, "autonoma", "assistida"):
        raise ErroFerramenta("tipo deve ser 'autonoma' (roda sozinha) ou 'assistida' (a pessoa acompanha e valida).")
    tipo_atual = robo.tipo_ia or "autonoma"
    if tipo == tipo_atual and robo.tipo_ia is not None:
        tipo = None
    if tipo:
        mudancas.append(f"- tipo: {TIPO_TEXTO[tipo_atual]} → {TIPO_TEXTO[tipo]}")

    limite = None
    if args.get("tempo_limite_min") is not None:
        valor = _numero(args, "tempo_limite_min")
        if valor is None or valor != int(valor) or not (0 <= valor <= TEMPO_LIMITE_MAX_MIN):
            raise ErroFerramenta("tempo_limite_min deve ser um número inteiro de minutos, de 0 (sem limite) até 7 dias.")
        limite = int(valor)
        if limite == robo.tempo_limite_min:
            limite = None
        else:
            mudancas.append(
                f"- tempo limite: {_limite_texto(robo.tipo_ia, robo.tempo_limite_min)} → {_limite_texto(robo.tipo_ia, limite)}"
            )

    modo = args.get("modo_economia") or None
    if modo not in (None, "execucao", "item"):
        raise ErroFerramenta("modo_economia deve ser 'execucao' ou 'item'.")
    minutos = _numero(args, "minutos_manuais")
    if minutos is not None and not (0 < minutos <= MINUTOS_MAX):
        raise ErroFerramenta("minutos_manuais deve ser maior que zero.")
    novo_modo = modo or (eco.modo if eco else None)
    novos_minutos = minutos if minutos is not None else (eco.minutos if eco else None)
    if (modo or minutos is not None) and (novo_modo is None or novos_minutos is None):
        raise ErroFerramenta(
            "Este robô ainda não tem tempo manual: informe minutos_manuais e modo_economia juntos. " + EXEMPLO_MODO
        )
    muda_tempo = (modo or minutos is not None) and (eco is None or (novo_modo, novos_minutos) != (eco.modo, eco.minutos))
    if muda_tempo:
        mudancas.append(f"- tempo à mão: {_modo_texto(eco.modo if eco else None, eco.minutos if eco else None)} → {_modo_texto(novo_modo, novos_minutos)}")

    nome_funcao = _texto(args, "funcao", 80)
    custo = _numero(args, "custo_hora")
    if custo is not None and not (0 < custo * 100 <= CUSTO_HORA_MAX_CENTAVOS):
        raise ErroFerramenta("custo_hora deve ser maior que zero (em reais por hora).")
    if custo is not None and not nome_funcao:
        raise ErroFerramenta(
            "custo_hora só vale junto com uma função nova (funcao). Para mudar o custo de uma função que já existe, use atualizar_funcao."
        )
    existente = next((f for f in funcoes if nome_funcao and _mesmo_nome(f.nome, nome_funcao)), None)
    muda_funcao = False
    if nome_funcao:
        if novos_minutos is None:
            raise ErroFerramenta(
                "A função só entra na conta junto com o tempo manual: informe também minutos_manuais e modo_economia."
            )
        if existente is None and custo is None:
            pergunta = f"o custo médio por hora da função {nome_funcao}, em reais (vira os R$ economizados; é a média da função, não o salário de uma pessoa)"
            return (
                f"Nada foi gravado. A função {nome_funcao} ainda não existe: pergunte à pessoa {pergunta}. "
                "Depois chame atualizar_robo de novo com custo_hora.",
                {"atualizado": False, "perguntar": [pergunta]},
            )
        if existente is not None and custo is not None and round(custo * 100) != existente.custo_hora_centavos:
            avisos.append(
                f"A função {existente.nome} já existe com {_reais(existente.custo_hora_centavos)}/h e o custo dela não muda "
                "aqui. Para mudar, use atualizar_funcao (isso muda a economia de todos os robôs dela)."
            )
        atual = por_id.get(eco.funcao_id) if eco and eco.funcao_id else None
        if existente is None or atual is None or atual.id != existente.id:
            muda_funcao = True
            antes = f"{atual.nome} ({_reais(atual.custo_hora_centavos)}/h)" if atual else "nenhuma (não soma R$)"
            depois = (
                f"{existente.nome} ({_reais(existente.custo_hora_centavos)}/h, já cadastrada)"
                if existente
                else f"{nome_funcao} ({_reais(round(custo * 100))}/h, nova)"
            )
            mudancas.append(f"- função: {antes} → {depois}")

    if not mudancas:
        raise ErroFerramenta(
            f"Nada para mudar: os dados informados já são os do robô {robo.nome}. Pergunte à pessoa o que ela quer mudar."
        )

    assinatura = _assinatura("atualizar_robo", args)
    situacao = _conferir_rascunho(conexao, args, assinatura)
    if situacao == "resumo":
        codigo = _novo_rascunho(conexao, assinatura)
        texto = (
            f"Nada foi gravado ainda. Mostre à pessoa as mudanças no robô {robo.nome} (id: {robo.codigo}) e pergunte se está certo:\n"
            + "\n".join(mudancas)
            + "\nO resto do robô continua como está."
            + "".join("\n" + a for a in avisos)
            + f"\nSetores existentes: {', '.join(s.nome for s in setores) or 'nenhum'}."
            " Se você mudou algo que a pessoa não pediu, tire agora. Pare aqui e espere a resposta dela. Quando ela "
            f"aprovar, chame atualizar_robo de novo com exatamente os mesmos dados e confirmacao=\"{codigo}\"."
        )
        return texto, {"atualizado": False, "mudancas": mudancas, "confirmacao": codigo}
    if situacao == "rapido":
        return _RAPIDO_DEMAIS, {"atualizado": False}

    if nome:
        robo.nome = nome
    if nome_setor:
        if setor_destino is None:
            setor_destino = Setor(cliente_id=cliente.id, nome=nome_setor)
            db.add(setor_destino)
            db.flush()
        robo.setor_id = setor_destino.id
    if descricao:
        robo.descricao = descricao
    if tipo:
        robo.tipo_ia = tipo
    if limite is not None:
        robo.tempo_limite_min = limite
    if muda_tempo or muda_funcao:
        if eco is None:
            eco = EconomiaRobo(robo_id=robo.id, cliente_id=cliente.id, funcao_id=None)
            db.add(eco)
        eco.modo, eco.minutos = novo_modo, novos_minutos
        if muda_funcao:
            if existente is None:
                existente = FuncaoCusto(cliente_id=cliente.id, nome=nome_funcao, custo_hora_centavos=round(custo * 100))
                db.add(existente)
                db.flush()
            eco.funcao_id = existente.id
    db.commit()
    db.refresh(robo)
    avisar_cadastro(cliente.id)
    avisar_metricas(cliente.id)

    texto = f"Robô '{robo.nome}' (id: {robo.codigo}) atualizado:\n" + "\n".join(mudancas)
    falta = _faltando(eco)
    if falta:
        texto += "\nAinda falta: " + "; ".join(falta) + "."
    for aviso in avisos:
        texto += "\n" + aviso
    frase = None
    if tipo or (muda_tempo and modo):
        frase = _frase_de_aviso(robo, eco.modo if eco else None)
        texto += f"\nComo o tipo ou o modo mudou, atualize a frase na instrução da tarefa, da tarefa agendada ou da skill:\n{frase}"
    return texto, {"atualizado": True, "robo_id": robo.codigo, "mudancas": mudancas, "falta": falta, "frase_de_aviso": frase}


def atualizar_funcao(db: Session, conexao: ConexaoIA, _request: Request, args: dict):
    _exigir_admin(conexao, "mudar o custo das funções")
    cliente = conexao.cliente
    nome = _texto(args, "funcao", 80, "Informe a função, como aparece em ver_colmeia.")
    funcoes = list(db.scalars(select(FuncaoCusto).where(FuncaoCusto.cliente_id == cliente.id).order_by(FuncaoCusto.nome)))
    funcao = next((f for f in funcoes if _mesmo_nome(f.nome, nome)), None)
    if funcao is None:
        existentes = ", ".join(f"{f.nome} ({_reais(f.custo_hora_centavos)}/h)" for f in funcoes) or "nenhuma ainda"
        raise ErroFerramenta(f"Função '{nome}' não encontrada. Funções cadastradas: {existentes}.")
    custo = _numero(args, "custo_hora")
    if custo is not None and not (0 < custo * 100 <= CUSTO_HORA_MAX_CENTAVOS):
        raise ErroFerramenta("custo_hora deve ser maior que zero (em reais por hora).")
    novo_nome = _texto(args, "novo_nome", 80)
    if novo_nome and novo_nome == funcao.nome:
        novo_nome = None
    if novo_nome and any(f.id != funcao.id and _mesmo_nome(f.nome, novo_nome) for f in funcoes):
        raise ErroFerramenta(f"Já existe uma função chamada {novo_nome}.")
    novo_custo = round(custo * 100) if custo is not None else None
    if novo_custo == funcao.custo_hora_centavos:
        novo_custo = None
    mudancas = []
    if novo_custo is not None:
        mudancas.append(f"- custo por hora: {_reais(funcao.custo_hora_centavos)}/h → {_reais(novo_custo)}/h")
    if novo_nome:
        mudancas.append(f"- nome: {funcao.nome} → {novo_nome}")
    if not mudancas:
        raise ErroFerramenta(
            f"Nada para mudar: a função {funcao.nome} já está com {_reais(funcao.custo_hora_centavos)}/h. "
            "Informe o novo custo por hora (custo_hora) ou o novo nome (novo_nome)."
        )
    robos = list(
        db.scalars(
            select(Robo.nome)
            .join(EconomiaRobo, EconomiaRobo.robo_id == Robo.id)
            .where(EconomiaRobo.cliente_id == cliente.id, EconomiaRobo.funcao_id == funcao.id)
            .order_by(Robo.nome)
        )
    )
    if robos:
        impacto = (
            f"Usada por {len(robos)} robô(s): {', '.join(robos)}."
            + (
                " A economia em R$ de todos eles muda junto, inclusive a dos períodos que já passaram (a Colmeia "
                "calcula com o custo atual)."
                if novo_custo is not None
                else ""
            )
        )
    else:
        impacto = "Nenhum robô usa esta função ainda."

    assinatura = _assinatura("atualizar_funcao", args)
    situacao = _conferir_rascunho(conexao, args, assinatura)
    if situacao == "resumo":
        codigo = _novo_rascunho(conexao, assinatura)
        texto = (
            f"Nada foi gravado ainda. Mostre à pessoa a mudança na função {funcao.nome} e pergunte se está certo:\n"
            + "\n".join(mudancas)
            + f"\n{impacto}\nUse a média da função, nunca o salário de uma pessoa. Pare aqui e espere a resposta "
            f"dela. Quando ela aprovar, chame atualizar_funcao de novo com exatamente os mesmos dados e confirmacao=\"{codigo}\"."
        )
        return texto, {"atualizado": False, "mudancas": mudancas, "robos": robos, "confirmacao": codigo}
    if situacao == "rapido":
        return _RAPIDO_DEMAIS, {"atualizado": False}

    if novo_custo is not None:
        funcao.custo_hora_centavos = novo_custo
    if novo_nome:
        funcao.nome = novo_nome
    db.commit()
    avisar_metricas(cliente.id)
    texto = f"Função {funcao.nome} atualizada:\n" + "\n".join(mudancas) + f"\n{impacto}"
    return texto, {"atualizado": True, "mudancas": mudancas, "robos": robos}


def _abertas_da_conexao(db: Session, conexao: ConexaoIA, robo: Robo) -> list[ExecucaoAberta]:
    return list(
        db.scalars(
            select(ExecucaoAberta).where(
                ExecucaoAberta.cliente_id == conexao.cliente_id,
                ExecucaoAberta.robo_id == robo.id,
                ExecucaoAberta.conexao_id == conexao.id,
            )
        )
    )


def _aberta(db: Session, conexao: ConexaoIA, robo: Robo, execucao_id: str) -> ExecucaoAberta | None:
    aberta = db.get(ExecucaoAberta, execucao_id) if execucao_id else None
    if aberta is None or aberta.cliente_id != conexao.cliente_id or aberta.robo_id != robo.id or aberta.conexao_id != conexao.id:
        return None
    return aberta


def iniciar_execucao(db: Session, conexao: ConexaoIA, _request: Request, args: dict):
    robo = _robo(db, conexao, args.get("robo_id"))
    descricao = str(args.get("descricao") or "").strip()[: MENSAGEM_MAX * 4] or None
    execucao_id = str(args.get("execucao_id") or "").strip()[:40]
    _permitir_evento(db, conexao, robo.codigo)

    if execucao_id:
        aberta = _aberta(db, conexao, robo, execucao_id)
        if aberta is None:
            raise ErroFerramenta(
                "Esta execução já foi encerrada (ou não é sua). Se a pessoa quer continuar, comece uma nova "
                "chamando iniciar_execucao sem execucao_id."
            )
        aberta.aguardando_desde = None
        registrar_evento(db, robo, "working", descricao or "Ajustes pedidos: voltou a trabalhar")
        return f"Execução de '{robo.nome}' retomada: o robô voltou a trabalhar. execucao_id={aberta.id}", {
            "execucao_id": aberta.id,
            "robo_id": robo.codigo,
            "retomada": True,
        }

    substituidas = _abertas_da_conexao(db, conexao, robo)
    for antiga in substituidas:
        db.delete(antiga)
    if substituidas:
        registrar_evento(db, robo, "abandoned", "Não concluída (substituída por uma nova)", conta_economia=False)
    nova = ExecucaoAberta(id=uuid.uuid4().hex, cliente_id=conexao.cliente_id, robo_id=robo.id, conexao_id=conexao.id)
    db.add(nova)
    registrar_evento(db, robo, "working", descricao or f"Iniciado pelo {conexao.nome_app}")
    texto = (
        f"Execução de '{robo.nome}' iniciada na Colmeia RPA: o robô foi até a mesa. "
        f"Guarde execucao_id={nova.id} para as próximas chamadas."
    )
    if substituidas:
        texto += " A execução anterior sua neste robô, que estava aberta, foi encerrada como não concluída."
    if robo.tipo_ia == "assistida":
        texto += " Este robô é acompanhado: ao entregar, chame aguardar_validacao; só finalize com sucesso depois da aprovação."
    return texto, {"execucao_id": nova.id, "robo_id": robo.codigo, "substituidas": len(substituidas)}


def aguardar_validacao(db: Session, conexao: ConexaoIA, _request: Request, args: dict):
    robo = _robo(db, conexao, args.get("robo_id"))
    aberta = _aberta(db, conexao, robo, str(args.get("execucao_id") or "").strip()[:40])
    if aberta is None:
        raise ErroFerramenta("Execução não encontrada ou já encerrada. Comece uma nova com iniciar_execucao.")
    mensagem = str(args.get("mensagem") or "").strip()[: MENSAGEM_MAX * 4] or "Aguardando validação"
    _permitir_evento(db, conexao, robo.codigo)
    aberta.aguardando_desde = utcnow()
    # someone else is working on this robot right now: it keeps working on screen
    outra_trabalhando = db.scalar(
        select(ExecucaoAberta.id).where(
            ExecucaoAberta.robo_id == robo.id, ExecucaoAberta.id != aberta.id, ExecucaoAberta.aguardando_desde.is_(None)
        )
    )
    if outra_trabalhando:
        db.commit()
    else:
        registrar_evento(db, robo, "waiting", mensagem)
    return (
        f"'{robo.nome}' está aguardando a validação da pessoa. Se ela pedir ajustes, chame iniciar_execucao com "
        f"execucao_id={aberta.id}; se aprovar, finalize com sucesso; se desistir, finalize como nao_concluida.",
        {"execucao_id": aberta.id, "aguardando": True},
    )


def finalizar_execucao(db: Session, conexao: ConexaoIA, _request: Request, args: dict):
    robo = _robo(db, conexao, args.get("robo_id"))
    resultado = args.get("resultado")
    if resultado not in ("sucesso", "erro", "nao_concluida"):
        raise ErroFerramenta("resultado deve ser 'sucesso', 'erro' ou 'nao_concluida'.")
    itens = args.get("itens_processados")
    if itens is not None:
        if isinstance(itens, bool) or not isinstance(itens, int) or not 0 <= itens <= 10_000_000:
            raise ErroFerramenta("itens_processados deve ser um número inteiro de 0 a 10.000.000.")
    mensagem = str(args.get("mensagem") or "").strip()[: MENSAGEM_MAX * 4] or None
    execucao_id = str(args.get("execucao_id") or "").strip()[:40]
    id_envio = f"ia:{execucao_id}:fim" if execucao_id else ""
    status = {"sucesso": "success", "erro": "error", "nao_concluida": "abandoned"}[resultado]

    _permitir_evento(db, conexao, robo.codigo)
    # the run being finished (or, without its id, this person's open runs here)
    aberta = _aberta(db, conexao, robo, execucao_id)
    if id_envio and not limitador.marcar_envio(conexao.cliente_id, id_envio):
        return "Esta execução já tinha sido finalizada; nada foi registrado de novo.", {"repetido": True}
    if execucao_id and aberta is None:
        # another person's run, or one already closed (time limit): recording it would also burn the
        # owner's id_envio and swallow their real finish
        limitador.desmarcar_envio(conexao.cliente_id, id_envio)
        raise ErroFerramenta(
            "Execução não encontrada: ela é de outra pessoa ou já foi encerrada (por exemplo, pelo tempo limite). "
            "Nada foi registrado. Para registrar um resultado, comece uma nova com iniciar_execucao."
        )
    for fechar in [aberta] if aberta else ([] if execucao_id else _abertas_da_conexao(db, conexao, robo)):
        db.delete(fechar)
    try:
        if status == "abandoned":
            registrar_evento(db, robo, status, mensagem or "Não concluída: a pessoa desistiu", conta_economia=False)
        else:
            registrar_evento(db, robo, status, mensagem, itens)
    except Exception:
        if id_envio:
            limitador.desmarcar_envio(conexao.cliente_id, id_envio)
        raise

    if status == "abandoned":
        return f"'{robo.nome}' encerrada como não concluída (sem economia).", {"status": status}
    if status == "error":
        return f"Erro registrado em '{robo.nome}': o robô soltou fumaça no escritório.", {"status": status}
    texto = f"Sucesso registrado em '{robo.nome}': o robô comemorou no escritório."
    dados = {"status": status}
    eco = db.get(EconomiaRobo, robo.id)
    if eco is None:
        texto += " A economia deste robô ainda não foi configurada no painel."
    elif eco.modo == "item":
        if itens is None:
            texto += " Este robô conta economia por item, mas itens_processados não foi informado: esta execução não soma economia."
        elif itens > 0:
            dados["minutos_economizados"] = eco.minutos * itens
            texto += f" Economia desta execução: {_minutos(eco.minutos * itens)}."
    elif itens != 0:
        dados["minutos_economizados"] = eco.minutos
        texto += f" Economia desta execução: {_minutos(eco.minutos)}."
    return texto, dados


def _sucesso_do_teste(robo_id: int, mensagem: str) -> None:
    try:
        with SessionLocal() as db:
            robo = db.scalar(select(Robo).where(Robo.id == robo_id).options(joinedload(Robo.setor)))
            if robo is not None and robo.status == "working":
                registrar_evento(db, robo, "success", mensagem, conta_economia=False)
    except Exception as e:  # a test must never break anything
        print(f"[conector] teste não concluído: {e}")


def testar_robo(db: Session, conexao: ConexaoIA, _request: Request, args: dict):
    _exigir_admin(conexao, "testar robôs")
    robo = _robo(db, conexao, args.get("robo_id"))
    _permitir_evento(db, conexao, robo.codigo)
    mensagem = f"{MENSAGEM_TESTE} ({conexao.nome_app}, por {conexao.usuario.nome})"
    registrar_evento(db, robo, "working", mensagem, conta_economia=False)
    timer = threading.Timer(TESTE_SEGUNDOS, _sucesso_do_teste, args=(robo.id, mensagem))
    timer.daemon = True
    timer.start()
    return (
        f"Teste de '{robo.nome}' enviado: o robô vai até a mesa e comemora em cerca de {TESTE_SEGUNDOS} segundos. "
        "O teste não conta na economia.",
        {"teste": True},
    )


EXECUTORES = {
    "ver_colmeia": ver_colmeia,
    "ver_resultados": ver_resultados,
    "cadastrar_robo": cadastrar_robo,
    "atualizar_robo": atualizar_robo,
    "atualizar_funcao": atualizar_funcao,
    "iniciar_execucao": iniciar_execucao,
    "aguardar_validacao": aguardar_validacao,
    "finalizar_execucao": finalizar_execucao,
    "testar_robo": testar_robo,
}


# ---- time limit ---------------------------------------------------------------


def limite_minutos(robo: Robo) -> int:
    if robo.tempo_limite_min is not None:
        return robo.tempo_limite_min
    return TEMPO_LIMITE_PADRAO_MIN.get(robo.tipo_ia or "autonoma", TEMPO_LIMITE_PADRAO_MIN["autonoma"])


def fechar_execucoes_vencidas(db: Session) -> int:
    """AI runs past their robot's time limit: an autonomous run that never
    said it ended stopped somewhere (error); an assisted one was left by the
    person (abandoned). Neither counts savings."""
    agora = utcnow()
    fechadas = 0
    abertas = db.scalars(select(ExecucaoAberta).options(joinedload(ExecucaoAberta.robo).joinedload(Robo.setor)))
    for aberta in list(abertas):
        robo = aberta.robo
        minutos = limite_minutos(robo)
        if minutos <= 0 or _com_fuso(aberta.iniciada_em) + timedelta(minutes=minutos) > agora:
            continue
        db.delete(aberta)
        outras = db.scalar(select(ExecucaoAberta.id).where(ExecucaoAberta.robo_id == robo.id, ExecucaoAberta.id != aberta.id))
        if outras:
            db.commit()  # someone else is still on this robot: no event over their run
        elif robo.tipo_ia == "assistida":
            registrar_evento(db, robo, "abandoned", f"Encerrada sem confirmação depois de {_minutos(minutos)} (a pessoa não concluiu)", conta_economia=False)
        else:
            registrar_evento(db, robo, "error", f"A automação não avisou o fim em {_minutos(minutos)} (pode ter parado no meio)", conta_economia=False)
        fechadas += 1
    return fechadas


# ---- JSON-RPC -----------------------------------------------------------------


def _resultado(id_msg, resultado: dict) -> dict:
    return {"jsonrpc": "2.0", "id": id_msg, "result": resultado}


def _erro_rpc(id_msg, codigo: int, mensagem: str) -> dict:
    return {"jsonrpc": "2.0", "id": id_msg, "error": {"code": codigo, "message": mensagem}}


def _chamar_ferramenta(db: Session, conexao: ConexaoIA, request: Request, params: dict) -> dict:
    executor = EXECUTORES.get(params.get("name"))
    if executor is None:
        raise KeyError(params.get("name"))
    args = params.get("arguments") or {}
    if not isinstance(args, dict):
        args = {}
    try:
        texto, dados = executor(db, conexao, request, args)
    except ErroFerramenta as e:
        db.rollback()
        return {"content": [{"type": "text", "text": str(e)}], "isError": True}
    return {"content": [{"type": "text", "text": texto}], "structuredContent": dados, "isError": False}


def _processar(request: Request, mensagem: dict):
    with SessionLocal() as db:
        conexao = _conexao(db, request)
        if conexao is None:
            return None
        id_msg, metodo = mensagem.get("id"), mensagem.get("method")
        params = mensagem.get("params") if isinstance(mensagem.get("params"), dict) else {}
        if metodo == "initialize":
            pedida = params.get("protocolVersion")
            return _resultado(
                id_msg,
                {
                    "protocolVersion": pedida if pedida in VERSOES else VERSOES[0],
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "colmeia-rpa", "title": "Colmeia RPA", "version": VERSAO_SERVIDOR},
                    "instructions": INSTRUCOES,
                },
            )
        if metodo == "ping":
            return _resultado(id_msg, {})
        if metodo == "tools/list":
            return _resultado(id_msg, {"tools": FERRAMENTAS})
        if metodo == "tools/call":
            try:
                return _resultado(id_msg, _chamar_ferramenta(db, conexao, request, params))
            except KeyError:
                return _erro_rpc(id_msg, -32602, f"Ferramenta desconhecida: {params.get('name')}")
        return _erro_rpc(id_msg, -32601, f"Método não suportado: {metodo}")


def _tem_acesso(request: Request) -> bool:
    with SessionLocal() as db:
        return _conexao(db, request) is not None


@router.post("/mcp")
async def mcp(request: Request):
    corpo = await request.body()
    try:
        mensagem = json.loads(corpo or b"null")
    except ValueError:
        mensagem = None
    # without a valid token the answer is always "log in" (401 + where), whatever was sent: that is how
    # an AI app discovers the login
    if not isinstance(mensagem, dict) or mensagem.get("jsonrpc") != "2.0":
        if not await run_in_threadpool(_tem_acesso, request):
            return _nao_autorizado(request, "Token ausente, inválido ou expirado.")
        if mensagem is None:
            return JSONResponse(_erro_rpc(None, -32700, "JSON inválido."), status_code=400)
        return JSONResponse(_erro_rpc(None, -32600, "Mensagem JSON-RPC inválida."), status_code=400)

    resposta = await run_in_threadpool(_processar, request, mensagem)
    if resposta is None:
        return _nao_autorizado(request, "Token ausente, inválido ou expirado.")
    # notifications and replies to the server carry no id: nothing to answer
    if "id" not in mensagem or "method" not in mensagem:
        return Response(status_code=202)
    return JSONResponse(resposta)


@router.get("/mcp")
@router.delete("/mcp")
def mcp_sem_suporte(request: Request):
    """No server-to-client stream (GET) and no session to end (DELETE); without a token, "log in" first."""
    if not _tem_acesso(request):
        return _nao_autorizado(request, "Token ausente, inválido ou expirado.")
    return Response(status_code=405, headers={"Allow": "POST"})
