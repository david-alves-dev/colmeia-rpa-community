# Feature: API de eventos para robôs reais

Status: **implementada** (veja [produto-e-negocio.md](produto-e-negocio.md))

## Objetivo

Os robôs Python avisam o monitor quando começam e terminam uma execução, e o
escritório virtual mostra esse trabalho em tempo real.

Decisão: usar **API HTTP** (os robôs chamam o monitor) em vez de ler uma
tabela de logs no banco, porque:

- funciona para todos os robôs, inclusive os que não gravam log em banco;
- a animação reage na hora (sem atraso de polling);
- pouco código em cada robô (2 linhas com o helper Python);
- o monitor não depende de credenciais, esquema ou carga do banco de produção.

Ler uma tabela de logs pode ser adicionado depois como segunda fonte de
eventos, só para robôs antigos que não possam ser alterados.

## 1. Onde roda

O monitor é hospedado na nuvem da Colmeia RPA e atende vários clientes (ver
[produto-e-negocio.md](produto-e-negocio.md)). Os robôs continuam rodando na rede de cada cliente
e enviam os eventos por **HTTPS de saída**:

```
 Rede do cliente                         Nuvem Colmeia RPA
 ┌──────────────────────┐               ┌──────────────────────────────────┐
 │ Robôs Python         │── HTTPS ─────▶│  Monitor (Docker)                │
 │ POST /api/eventos    │               │  *.seudominio.com.br             │
 └──────────────────────┘               │  PostgreSQL                      │
 Usuários (navegador) ─── HTTPS ───────▶│                                  │
                                        └──────────────────────────────────┘
```

- Cada cliente tem seu endereço: `demo.seudominio.com.br`.
- A rede do cliente precisa liberar saída HTTPS para
  `*.seudominio.com.br`.
- Instalação local (dentro da rede do cliente) usa a mesma imagem Docker com
  `SINGLE_TENANT=<slug>` (ver README).

## 2. ID do robô

- O cadastro (pelo escritório ou em **Administração > Robôs**) tem o campo
  **ID**, sugerido a partir do nome (ex.: "Robô Conciliação" →
  `rpa_robo_conciliacao`) e editável.
- Formato: 2 a 60 caracteres entre letras minúsculas, números, `_` e `-`.
- O ID é **único dentro do cliente** e **não muda** depois de criado. Nome e
  setor podem ser alterados.
- O painel do robô no escritório mostra o ID com um botão de copiar.

## 3. Tokens de API

- Criados em **Administração > Integração > Tokens de API**, por administradores do cliente
  ou da Colmeia RPA.
- Cada cliente pode ter **vários tokens nomeados** (ex.: "Robôs Colmeia RPA",
  "Processos internos"); revogar um não afeta os outros.
- O token **identifica o cliente**: o robô não informa de qual cliente é.
- O token completo é mostrado **uma única vez**, ao ser criado. O servidor
  guarda apenas o hash.

## 4. Métodos da API

Todas as rotas ficam sob `/api`. As rotas da tela usam a sessão do navegador
(cookie); a rota dos robôs usa o token.

### Usada pelos robôs

| Método | Rota | Autenticação |
|---|---|---|
| **POST** | **`/api/eventos`** | **cabeçalho `X-Token`** |

### Usadas pela tela

| Método | Rota | Uso |
|---|---|---|
| POST | `/api/auth/login` | entrar (e-mail e senha) |
| POST | `/api/auth/logout` | sair |
| GET | `/api/auth/me` | usuário, perfil e cliente atual (com marca) |
| POST | `/api/auth/cliente-ativo` | admin Colmeia RPA troca o cliente que está vendo |
| POST | `/api/auth/senha` | trocar a própria senha |
| GET | `/api/publico/marca` | nome, cor e logo do cliente do endereço (tela de login) |
| GET | `/api/publico/clientes/{slug}/logo` | imagem do logo |
| GET | `/api/publico/sdk/painel_robos.py` | download do helper Python |
| GET | `/api/robos` | robôs do cliente e status atual |
| GET | `/api/robos/sugerir-id?nome=` | sugestão de ID a partir do nome |
| POST | `/api/robos` | cadastrar robô (`nome`, `setor`, `id` opcional) |
| PUT | `/api/robos/{id}` | alterar nome ou setor |
| DELETE | `/api/robos/{id}` | remover robô |
| GET | `/api/setores` | setores do cliente |
| POST | `/api/setores` | cadastrar setor |
| DELETE | `/api/setores/{nome}` | remover setor (e os robôs dele) |
| GET | `/api/eventos` | histórico recente (`?robo_id=` e `?limite=`) |
| WS | `/api/ws` | atualizações ao vivo, só do cliente da sessão |
| GET/POST/DELETE | `/api/tokens` | tokens de API do cliente |
| GET/POST/PUT/DELETE | `/api/usuarios` | usuários do cliente |
| GET/POST/PUT | `/api/admin/clientes` | clientes (só Colmeia RPA) |
| PUT/DELETE | `/api/admin/clientes/{id}/logo` | logo do cliente (só Colmeia RPA) |
| GET/POST/DELETE | `/api/admin/equipe` | equipe Colmeia RPA (só Colmeia RPA) |

### `POST /api/eventos`

Cabeçalho:

```
X-Token: crpa_...
```

Corpo:

```json
{
  "robo_id": "rpa_conciliacao",
  "status": "working",
  "mensagem": "Processando 120 lançamentos"
}
```

| Campo | Obrigatório | Descrição |
|---|---|---|
| `robo_id` | sim | ID do robô cadastrado no monitor |
| `status` | sim | `working`, `success`, `error` ou `idle` |
| `mensagem` | não | texto livre exibido no histórico do robô (guardados até 500 caracteres) |
| `quantidade` | não | itens processados na execução (inteiro ≥ 0), enviado no `success`; usado na economia dos robôs "por item". `0` = não havia nada para processar (não conta economia) |
| `id_envio` | não | identificador único do evento (até 64 caracteres). Um reenvio com o mesmo `id_envio` (por 15 minutos) responde `204` e não é gravado de novo, então a execução não conta duas vezes |

Setor e horário são preenchidos pelo servidor.

Respostas:

| Código | Quando |
|---|---|
| `204` | evento aceito |
| `401` | token ausente, inválido ou revogado |
| `403` | barrado pelo Cloudflare antes de chegar ao app. `error code: 1010` = User-Agent bloqueado (o padrão do urllib do Python é); envie um User-Agent próprio |
| `404` | `robo_id` não cadastrado para o cliente do token |
| `422` | `status` inválido ou corpo malformado |
| `429` | limite de eventos excedido; o cabeçalho `Retry-After` diz em quantos segundos tentar de novo |

Semântica na animação:

| Status | O que acontece no escritório |
|---|---|
| `working` | robô vai até a mesa, monitor liga e mostra código sendo digitado |
| `success` | confete, tela verde com ✓; depois o robô volta a passear |
| `error` | fumaça e faíscas, tela vermelha com !; depois o robô volta a passear |
| `idle` | robô volta a passear (opcional; após `success`/`error` isso já ocorre sozinho) |

Por execução, o robô faz só **duas chamadas**: `working` no início e
`success` ou `error` no fim.

Robôs que verificam a cada poucos segundos se há trabalho devem chamar a API
**só quando houver o que processar**: verificação vazia não é execução.

### Limites de eventos

Para que um robô mal configurado não deixe o sistema lento para os outros
clientes, o monitor limita os eventos ([backend/limites.py](../backend/limites.py)):

| Limite | Padrão |
|---|---|
| Por cliente | 600 eventos por minuto (10 por segundo), com folga para picos de até 10 segundos. A equipe Colmeia RPA ajusta por cliente em **Clientes > Eventos por minuto** (60 a 60.000) |
| Por robô | um quinto do limite do cliente, no mínimo 2 por segundo (com a mesma folga) |
| Repetidos | um `working` ou `idle` igual ao último do robô (mesma mensagem), em menos de 1 segundo, recebe `204` mas não é gravado |
| Token inválido | depois de 20 tentativas com token inválido, o IP espera (1 nova tentativa por segundo). Tokens válidos usados no último dia não são afetados |

O excesso recebe `429` sem tocar no banco de dados. Os eventos recusados
aparecem como aviso na administração: um selo **⚠ Limite** no robô e um
aviso no topo da página Robôs (por 24 horas), e a contagem no cartão do
cliente para a equipe Colmeia RPA.

Capacidade medida em novembro de 2026 (1 CPU, 512 MB): o servidor grava
~40 eventos por segundo (antes da otimização do caminho do evento eram ~27).
100 robôs de clientes diferentes no mesmo instante são atendidos em ~3 s; com
o SDK, 150 robôs terminando juntos entregaram 150 de 150 resultados, e cada
robô ficou preso no máximo 2,5 s. Dá para algumas centenas de clientes
pequenos ou ~65 típicos (10 robôs, 2 telas).

Uso normal nunca chega perto dos limites. Quem integra sem o helper Python
nem o script PowerShell (chamando a API direto) deve:

- enviar eventos só no início e no fim de cada execução, nunca a cada item;
- ao receber `429`, esperar os segundos do `Retry-After` antes de enviar de
  novo para aquele robô;
- usar um timeout curto (até 3 segundos) e seguir o processo mesmo se o
  envio falhar: o monitor é só visualização;
- para reenviar um `success`/`error` que falhou, mandar o mesmo `id_envio`;
- enviar um `User-Agent` próprio (ex.: `meu-robo/1.0`): o Cloudflare na frente
  do painel bloqueia alguns padrões de bibliotecas, como o
  `Python-urllib/3.x`, com `403 error code: 1010`.

### Agendamentos

O servidor grava ~40 eventos por segundo (1 CPU, medido em novembro de 2026).
Uma rajada maior entra numa fila: 100 robôs de clientes diferentes começando
no mesmo segundo são atendidos em ~3 segundos. Por isso, oriente os clientes a
**não agendar todos os robôs exatamente na hora cheia** (8:00, 9:00): espalhar
os horários por alguns minutos mantém as respostas rápidas.

Os limites ficam na memória do app, que roda numa única cópia (com várias
cópias, eles teriam de ir para um armazenamento compartilhado, como Redis).

## Economia (horas e R$)

Em **Administração > Economia**:

- **Custos por função** (administradores): custo-hora médio de referência por
  função (nunca o salário de uma pessoa). Também define se visualizadores
  veem o valor em R$ (desligado por padrão).
- **Tempo por robô** (administradores): quantos minutos uma pessoa levaria,
  *por execução* ou *por item*, e a função de referência do robô.
- **Resultados** (todos do cliente): horas e, para quem pode ver, R$ por robô
  e por setor, no mês atual, mês anterior, últimos 3/6/12 meses ou período
  personalizado (horário de Brasília).

Regras: só execuções com sucesso contam; `quantidade: 0` nunca conta; robôs
"por item" sem quantidade não contam (e aparecem como aviso). Os valores usam
a configuração atual, inclusive para meses anteriores. As contagens ficam em
um resumo diário que não é apagado com o histórico de eventos, e os eventos
de teste do painel não contam. O custo-hora nunca é enviado a visualizadores,
e o modo TV mostra só o total de horas.

## 5. Helper Python

Arquivo [sdk/painel_robos.py](../sdk/painel_robos.py), sem dependências
(biblioteca padrão do Python 3.8+). Também pode ser baixado em
**Administração > Integração > Python**.

```python
from painel_robos import execucao

with execucao("rpa_conciliacao"):
    roda_conciliacao()   # se levantar exceção, o monitor mostra "erro"
```

Também funciona como decorator (`@execucao("rpa_conciliacao")`).

O helper protege o robô e o monitor:

- o `working` do início vai por uma fila em segundo plano: o robô começa a
  trabalhar sem esperar o monitor;
- o `success`/`error` do fim é enviado na hora (o robô espera no máximo 3
  segundos, normalmente alguns milissegundos) e, se não chegar, é reenviado
  em segundo plano por até ~2 minutos com o mesmo `id_envio`, para não perder
  a economia daquela execução. Um `working` ainda na fila quando a execução
  termina é descartado. Ao sair, o programa espera até 5 segundos
  (`PAINEL_ROBOS_ESPERA_SAIDA`) pelos reenvios pendentes;
- não reenvia um `working` repetido em menos de 1 segundo, pausa os envios
  daquele robô pelo tempo pedido quando recebe `429` e, depois de 3 falhas
  seguidas de conexão, para de tentar por 30 segundos.

O helper envia o User-Agent `painel-robos/<versão> (Python x.y; sistema)`
(sem ele, o Cloudflare devolve `403 error code: 1010`). Se a máquina não
consegue validar o certificado do painel (comum no Python do python.org no
macOS) e o pacote `certifi` estiver instalado, ele tenta de novo com os
certificados do `certifi`, sem desligar a verificação. Os avisos no logger
`painel_robos` dizem a causa de cada recusa e o que fazer.

`python painel_robos.py <id_do_robo>` testa a configuração passo a passo
(variáveis, acesso ao painel, certificado, Cloudflare, token, ID do robô) e
diz o que corrigir.

Com 150 robôs de clientes diferentes terminando no mesmo instante, o helper
prendeu cada robô no máximo 2,5 segundos (antes, até 6,5) e todos os
resultados chegaram.

### Script PowerShell (Power Automate Desktop, UiPath e outras ferramentas)

`sdk/painel_robos.ps1` faz o mesmo papel do helper Python para robôs no
Windows. É baixado em `/api/publico/sdk/painel_robos.ps1` e explicado, com
os trechos já preenchidos para cada robô, em **Administração > Integração >
Power Automate e UiPath**. Cada chamada envia um evento:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File C:\ColmeiaRPA\painel_robos.ps1 -Robo rpa_faturamento -Status success -Quantidade 42
```

- **Power Automate Desktop:** ação "Executar script do PowerShell" no início,
  depois das ações (sucesso) e no rótulo de erro, com a mensagem de
  `%LastError.Message%` num here-string (`@'`…`'@`), que aceita aspas e
  quebras de linha.
- **UiPath:** atividade "Invoke Power Shell" (`IsScript`, `ContinueOnError`
  True) no início, no fim do Try e no Catch. As expressões usam barras
  normais no caminho para funcionar em projetos VB e C#.
- As duas rodam o script no mesmo PowerShell (`&`), depois de
  `Set-ExecutionPolicy -Scope Process Bypass`, porque o Windows bloqueia
  scripts por padrão.

O script protege o robô como o helper Python: nunca gera erro (os avisos
saem com `Write-Host`), espera no máximo 3 segundos e manda um `id_envio`.
Um `success`/`error` que não chegou é reenviado por outro processo, sem
janela, por até ~2 minutos. Como cada chamada é um processo novo, o estado
entre chamadas fica em arquivos na pasta temporária (`painel_robos`): a pausa
pedida por um `429` e uma pausa de 30 s nos `working` quando o painel não
respondeu. `-Testar -Robo <id>` testa a configuração e diz o que corrigir.
O arquivo é salvo em UTF-8 **com BOM**: sem ele, o Windows PowerShell 5.1 lê
os acentos errado.

Testado no PowerShell 7 (Linux) contra o app: envio, recusas explicadas,
`429`, painel fora do ar e de volta (o sucesso chega uma vez só) e as
chamadas como o Power Automate e o UiPath as montam. Falta testar no Windows.

### Skill do Claude para integrar um robô

Em **Administração > Integração > Python**, o botão *Baixar skill para
<robô>* gera um `.zip` com uma skill do Claude (`integrar-colmeia-rpa`) já
preenchida com o ID do robô, o modo de contar a economia e o endereço do
painel, mais o `painel_robos.py`. Descompactada em `.claude/skills/` no
projeto do robô, ela guia o Claude Code a integrar o robô: confirma os dados,
envolve a execução, conta os itens no modo por item, trata robôs que
verificam em intervalos curtos e explica como configurar e testar. O modelo
fica em [sdk/skill_claude/SKILL.md](../sdk/skill_claude/SKILL.md); o `.zip`
nunca contém token.

Configuração por variáveis de ambiente na máquina do robô:

```
PAINEL_ROBOS_URL=https://demo.seudominio.com.br
PAINEL_ROBOS_TOKEN=crpa_...
```

Comportamento:

- envia `working` ao entrar no bloco;
- ao sair, envia `success` ou, se houve exceção, `error` com o tipo e a
  mensagem da exceção; a exceção continua sendo propagada normalmente;
- timeout de 3 s e falhas ignoradas (só registradas no logger
  `painel_robos`): se o monitor estiver fora do ar, o robô segue normalmente.

Teste de configuração: `python painel_robos.py rpa_conciliacao`.

### Conector MCP: automações feitas com IA (Claude e outras)

Para quem automatiza conversando com uma IA, sem código. Ligado pela variável
`CONECTOR_IA` (desligado, as rotas respondem 404).

- **Conectar:** no Claude, *Configurações > Conectores > Adicionar conector
  personalizado* com `https://app.seudominio.com.br/mcp`. A pessoa entra com a
  conta da Colmeia e clica em **Permitir** (OAuth 2.1 com PKCE; o cliente vem
  do login, nunca da IA). Administração > Integração > **Claude e ChatGPT**
  mostra o endereço, as conexões e o botão *Desconectar*; Minha conta mostra as
  conexões da própria pessoa.
- **Ferramentas:**

  | Ferramenta | Quem | O que faz |
  |---|---|---|
  | `ver_colmeia` | todos | empresa, setores, funções com custo/h (só admins) e robôs com descrição, tipo, status e o que falta configurar |
  | `cadastrar_robo` | admins | cadastra o robô pela conversa, criando setor e função se preciso; detecta nome parecido; devolve a frase de aviso para a tarefa ou skill |
  | `iniciar_execucao` | todos | `working`; sem `execucao_id` começa uma nova (e encerra como não concluída a anterior da mesma pessoa no robô); com ele, retoma a mesma execução |
  | `aguardar_validacao` | todos | `waiting`: tarefa acompanhada esperando a pessoa aprovar |
  | `finalizar_execucao` | todos | `success`, `error` ou `abandoned` (não concluída), com `itens_processados` |
  | `testar_robo` | admins | o robô vai à mesa e comemora, sem contar economia |

- **Status a mais** (só do conector): `waiting` (aguardando você: anel e LED
  azuis, monitor em pausa) e `abandoned` (não concluída: sem fumaça, rótulo
  cinza). Nenhum dos dois conta como sucesso ou erro na economia.
- **Tempo limite:** execução de IA sem fim é encerrada depois de 120 min
  (robô "roda sozinha", vira `error`) ou 8 h ("acompanhada", vira
  `abandoned`), sem economia. Cada robô pode ter o próprio limite no
  formulário (0 = nunca).
- Os avisos passam pelos mesmos limites de eventos e pela mesma proteção
  contra duplicidade de `POST /api/eventos`.

## 6. Persistência

- Clientes, usuários, setores, robôs, tokens e eventos ficam no
  **PostgreSQL** (nuvem) ou SQLite (desenvolvimento local).
- O histórico de eventos é apagado após o período de retenção de cada cliente
  (padrão 30 dias, configurável em **Administração > Clientes**).

## 7. Simulador

Eventos fictícios para demonstração, **desligado por padrão**. Liga com a
variável `SIMULADOR=all` (ou `SIMULADOR=demo,outro`).

## Checklist

- [x] Backend serve o frontend; JS usa o endereço da própria página
- [x] `POST /api/eventos` com validação de status e token (`X-Token`)
- [x] Campo `mensagem` no evento e no histórico do robô
- [x] Campo ID no cadastro (sugestão automática, único por cliente, imutável) e botão de copiar
- [x] `PUT /api/robos/{id}`
- [x] Persistência em banco (PostgreSQL/SQLite) com seed inicial
- [x] Simulador controlado por configuração
- [x] `painel_robos.py` com `execucao(...)`
- [x] Docker e instruções de implantação (README)

Pendência conhecida: migrações de banco com Alembic (hoje `create_all` só
cria tabelas novas e `db.COLUNAS_NOVAS` acrescenta colunas).
