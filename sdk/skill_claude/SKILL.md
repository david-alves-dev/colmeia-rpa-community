---
name: integrar-colmeia-rpa
description: Integra um robô RPA em Python com o painel Colmeia RPA (escritório virtual de robôs), avisando quando cada execução começa e termina e, se for o caso, quantos itens ela processou. Use quando pedirem para integrar, conectar ou ligar este robô à Colmeia RPA, ao painel de robôs ou ao escritório virtual, ou para fazer o robô aparecer no painel.
---

# Integrar este robô com a Colmeia RPA

O painel Colmeia RPA mostra cada robô do cliente num escritório virtual: o robô
vai até a mesa quando uma execução começa e comemora (ou solta fumaça) quando
ela termina. O painel também calcula quantas horas de trabalho manual o robô
economizou. Para isso, o robô só precisa avisar o painel no **início** e no
**fim** de cada execução, usando o helper `painel_robos.py` que vem junto com
esta skill.

## Dados deste robô (preenchidos no download)

| | |
|---|---|
| Robô | {{ROBO_NOME}} (setor {{SETOR}}) |
| ID no painel (`robo_id`) | `{{ROBO_ID}}` |
| Como o painel conta a economia | {{MODO_TEXTO}} |
| Endereço do painel | {{URL}} |
| Arquivo gerado em | {{GERADO_EM}} |

{{MODO_DETALHE}}

## Regras que você nunca quebra

1. **Não altere a lógica de negócio do robô.** Você só envolve a execução com o
   helper e, no modo por item, conta os itens. Nada de refatorar, renomear ou
   "melhorar" o resto do código.
2. **Nunca escreva o token no código**, em arquivos versionados ou em logs. Ele
   vem sempre da variável de ambiente `PAINEL_ROBOS_TOKEN`.
3. **O painel nunca pode derrubar o robô.** O helper já garante isso: se o
   painel estiver fora do ar ou mal configurado, o envio é ignorado. Não
   acrescente nada que levante exceção por causa do painel.
4. **Uma execução = um bloco `with execucao(...)`**, envolvendo a rodada de
   trabalho inteira. Nunca coloque o bloco dentro do loop que processa os itens:
   cada item viraria uma execução separada e o painel ficaria poluído.
5. **Mostre as mudanças e peça confirmação antes de editar** os arquivos do
   robô.
6. **Não altere o `painel_robos.py`.** Se algo não funcionar, rode o teste do
   passo 8: ele diz a causa e o que corrigir na máquina ou na configuração.
   Correções do helper chegam trocando o arquivo pela versão mais recente
   (**Administração > Integração > Python**).

## Passo a passo

### 1. Confirme os dados com a pessoa

Antes de mexer em qualquer coisa, mostre os dados da tabela acima e pergunte se
estão certos: se este é mesmo o robô `{{ROBO_ID}}` e se o modo de contar a
economia continua sendo esse. O modo pode ter mudado no painel depois que este
arquivo foi baixado.

Se o modo for "ainda não configurado", explique as duas opções e pergunte qual
faz sentido para este robô:

- **Por execução**: cada execução com sucesso vale os mesmos minutos. Para
  robôs que fazem sempre a mesma tarefa (relatório diário, backup, envio fixo).
- **Por item**: cada item processado vale os minutos, e o robô informa a
  quantidade ao terminar. Para listas de tamanho variável (notas, lançamentos,
  boletos).

Lembre a pessoa de cadastrar o modo escolhido no painel, em
**Administração > Economia > Tempo por robô**. O código é quase igual nos dois
modos; só o modo por item precisa informar a quantidade.

### 2. Entenda o robô

Leia o código e identifique, sem alterar nada ainda:

- o **ponto de entrada** (o `if __name__ == "__main__":`, a função `main`, o
  agendador);
- onde uma **rodada de trabalho começa e termina**;
- se existe um **loop que processa itens** (notas, linhas de planilha,
  lançamentos) e onde ele está;
- se o robô **roda em intervalos curtos** verificando se há trabalho (um
  `while True` com `sleep`, um agendamento a cada poucos segundos ou minutos);
- como o robô **trata erros** hoje.

Conte à pessoa o que encontrou, em poucas linhas, antes de propor a mudança.

### 3. Copie o helper

Copie o arquivo `painel_robos.py` desta skill para a pasta do robô, ao lado do
código que vai importá-lo (ou para o pacote do projeto, se houver um). Ele usa
só a biblioteca padrão do Python 3.8+: não acrescente dependências. (Se o
pacote `certifi` já estiver instalado, o helper o usa sozinho quando a máquina
não consegue validar o certificado do painel.)

### 4. Envolva a execução

Importe no topo do arquivo:

```python
from painel_robos import execucao
```

e envolva a rodada de trabalho inteira:

```python
with execucao("{{ROBO_ID}}"):
    roda_robo()          # o código que já existia, sem mudanças
```

Se o robô já tem uma função principal, o decorator também serve:

```python
@execucao("{{ROBO_ID}}")
def main():
    ...
```

O helper envia `working` ao entrar no bloco e `success` ao sair. Se houver
exceção, envia `error` com a mensagem dela, e a exceção continua normalmente:
o robô falha exatamente como falharia sem o painel.

### 5. Modo por item: informe a quantidade

Só no modo por item. Conte os itens **dentro** do loop e informe a quantidade
**uma vez**, no fim do bloco:

```python
with execucao("{{ROBO_ID}}") as ex:
    processados = 0
    for nota in notas:
        faturar(nota)
        processados += 1
    ex.quantidade = processados
```

Pergunte à pessoa o que deve acontecer quando **um item falha**:

- **Interromper a execução** (comportamento atual, se o robô não trata o erro):
  o painel mostra "erro" e a execução não conta economia, nem os itens que já
  tinham sido processados. Não mude nada.
- **Pular o item e seguir**: trate o erro dentro do loop e conte só os que deram
  certo. Use o logger que o robô já usa:

  ```python
  for nota in notas:
      try:
          faturar(nota)
          processados += 1
      except Exception as e:
          log.warning("nota %s falhou: %s", nota, e)
  ex.quantidade = processados
  ```

Quantidade `0` significa que não havia nada para processar e não conta
economia.

### 6. Robôs que verificam em intervalos curtos

Se o robô roda a cada poucos segundos ou minutos para ver se há trabalho, a
verificação **não é uma execução**. Coloque a checagem **antes** do bloco, para
o painel só ser avisado quando houver o que processar:

```python
while True:
    notas = buscar_notas_pendentes()
    if notas:                                  # só avisa quando há trabalho
        with execucao("{{ROBO_ID}}") as ex:
            faturar(notas)
            ex.quantidade = len(notas)         # só no modo por item
    time.sleep(15)
```

Sem isso, o robô iria à mesa a cada verificação vazia, o histórico encheria de
execuções sem nada e o contador de sucessos ficaria inflado.

### 7. Configure as variáveis de ambiente

O helper lê duas variáveis na máquina onde o robô roda:

```
PAINEL_ROBOS_URL={{URL}}
PAINEL_ROBOS_TOKEN=<token criado no painel>
```

O token é criado em **Administração > Integração > Tokens de API** e aparece
uma vez só, ao ser criado. Ensine a pessoa a configurar, conforme a máquina:

- **Windows (permanente, para o usuário que roda o robô):**
  `setx PAINEL_ROBOS_URL "{{URL}}"` e `setx PAINEL_ROBOS_TOKEN "<token>"`
  (vale para os próximos terminais e agendamentos, não para o atual).
- **Linux/macOS:** `export PAINEL_ROBOS_URL=...` no ambiente do serviço
  (systemd, cron, docker-compose ou `.env`).
- Se o projeto já usa um arquivo `.env` com `python-dotenv`, pode colocar lá,
  **desde que o `.env` esteja no `.gitignore`**. Confira antes.

Nunca peça para a pessoa colar o token na conversa e nunca o escreva em um
arquivo do projeto.

### 8. Teste

Peça para a pessoa rodar, na máquina do robô e com as variáveis configuradas:

```
python painel_robos.py {{ROBO_ID}}
```

O teste confere, em ordem, as variáveis, o acesso ao painel (rede, certificado,
Cloudflare), o token e o ID do robô. Se tudo der certo, todas as linhas
começam com `[ok]` e o robô aparece no escritório trabalhando e depois com
sucesso. Se algo falhar, a linha `[ERRO]` diz a causa e a linha de baixo, o que
fazer:

- **variável não definida**: configure `PAINEL_ROBOS_URL` e
  `PAINEL_ROBOS_TOKEN` (passo 7) no ambiente em que o robô roda (serviço,
  agendador, launchd, `.env`...).
- **certificado não validado** (`CERTIFICATE_VERIFY_FAILED`): comum no Python
  do python.org no macOS. Rode `Install Certificates.command` (na pasta
  `/Applications/Python 3.x`) ou instale o pacote `certifi`. Em redes com proxy
  que inspeciona HTTPS, a TI precisa fornecer o certificado da empresa. Nunca
  desligue a verificação de certificado.
- **bloqueado pelo Cloudflare** (`403`, `error code: 1010`): não é problema de
  token. O `painel_robos.py` está desatualizado: baixe a versão mais recente.
- **token** (`401`): token ausente, errado ou revogado. Crie outro no painel.
- **robô não cadastrado** (`404`): o ID `{{ROBO_ID}}` não existe neste
  cliente. Confira em **Administração > Robôs**.
- **painel não alcançado**: o endereço em `PAINEL_ROBOS_URL` está errado ou a
  máquina não alcança o painel (proxy, firewall).

Depois de integrado, os problemas de envio aparecem no logger `painel_robos`
com as mesmas explicações. Configure o log do robô para mostrar avisos
(`logging.WARNING`) desse logger.

Sem mexer no robô, também dá para ver o fluxo no escritório pelo botão
**Simular sucesso** em **Administração > Integração > Python**.

### 9. Resuma o que foi feito

Ao terminar, diga à pessoa, em poucas linhas: quais arquivos mudaram, onde
ficou o bloco `with execucao`, se a quantidade é informada e como, e o que ela
ainda precisa fazer (variáveis de ambiente, cadastrar o modo no painel, rodar o
teste).

## Referência rápida do helper

- `execucao(robo_id)`: context manager e decorator. Envia `working` ao entrar;
  `success` (com `ex.quantidade`, se definida) ou `error` ao sair.
- `enviar_evento(robo_id, status, mensagem=None, quantidade=None)`: envio
  manual. `status` é `working`, `success`, `error` ou `idle`. Retorna `True` se
  o painel aceitou; nunca levanta exceção.
- Dentro de `execucao`, o `working` vai em segundo plano (o robô não espera)
  e o `success`/`error` espera no máximo 3 segundos; se não chegar, é
  reenviado em segundo plano por até ~2 minutos, sem contar duas vezes.
  Depois de 3 falhas seguidas de conexão, o helper para de enviar por 30
  segundos, para não atrasar o robô.
- Se o robô terminar com `os._exit` ou rodar em processos do
  `multiprocessing`, o resultado já foi enviado na hora; para garantir os
  reenvios pendentes, chame `esperar_envios()` antes de sair.
- Ao configurar o agendamento, evite colocar todos os robôs exatamente na hora
  cheia (8:00, 9:00): espalhe por alguns minutos.
- O painel limita os eventos por robô e por cliente. Se o limite for
  excedido (HTTP 429), o helper pausa os envios daquele robô pelo tempo pedido.
  Por isso, envie eventos só no início e no fim de cada execução, nunca a cada
  item: a quantidade de itens vai no `success` (`ex.quantidade`).
- Um `working` igual ao anterior, em menos de 1 segundo, não é reenviado.
- Falhas de envio vão para o logger `painel_robos`.
