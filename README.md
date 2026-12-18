# Colmeia RPA Community

> **In English:** Colmeia RPA is a pixel-art virtual office for RPA robots.
> Each robot is a character that walks to its desk when a run starts, its
> monitor types code, and the run ends in confetti (success) or smoke
> (error). A dashboard shows the hours and money the robots saved. Robots
> report through a tiny Python helper, a PowerShell script (Power Automate
> Desktop, UiPath) or a plain HTTP API. This is the self-hosted edition:
> FastAPI + PostgreSQL in Docker, one `docker compose up`. The interface is
> in Brazilian Portuguese. License: AGPL-3.0.

Escritório virtual em pixel art para acompanhar robôs RPA. Cada robô é um
personagem: vai até a mesa quando uma execução começa, o monitor liga e
mostra código sendo digitado, e no fim aparece confete (sucesso) ou fumaça
(erro). Um painel mostra quantas horas de trabalho manual os robôs
economizaram e quanto isso vale em R$.

![O escritório com robôs trabalhando](docs/escritorio.gif)

Esta é a edição para instalar no seu servidor, sem limite de robôs. A versão
hospedada fica em [colmeiarpa.com.br](https://colmeiarpa.com.br).

## O que tem

- **Escritório ao vivo:** um setor por sala, robôs andando, monitores,
  confete e fumaça, dia e noite, modo TV para deixar na parede.
- **Painel de economia:** horas e R$ economizados por robô e no total, a
  partir do tempo que uma pessoa levaria e do custo-hora por função.
- **Integração simples:** helper Python sem dependências, script PowerShell
  para Power Automate Desktop e UiPath, ou a API HTTP de qualquer linguagem.
- **TVs:** uma Smart TV abre `/tv/`, mostra um QR code e um administrador
  confirma pelo celular.
- **Segurança:** verificação em duas etapas, regras de senha, limites de
  tentativas de login e de eventos, sessões e histórico de acessos.
- **E-mails opcionais** (pelo [Resend](https://resend.com)): esqueci minha
  senha, alerta de robô com erro e resumo semanal de economia.

## Instalação

Precisa de Docker com o Compose (Docker Desktop no Windows/macOS, ou Docker
Engine no Linux).

1. Baixe o código e entre na pasta.
2. Crie o `.env` a partir do exemplo: `cp .env.example .env` (no Windows,
   `copy .env.example .env`) e preencha:

   | Variável | O que pôr |
   |---|---|
   | `POSTGRES_PASSWORD` | uma senha longa para o banco |
   | `ADMIN_EMAIL` / `ADMIN_PASSWORD` | o primeiro acesso (senha com 12 caracteres ou mais) |
   | `SINGLE_TENANT` | um código curto da empresa, como `minhaempresa` (letras minúsculas, números e hífen) |
   | `NOME_EMPRESA` | o nome que aparece no sistema, como `Minha Empresa` |
   | `BASE_DOMAIN` | o endereço pelo qual as pessoas vão abrir o sistema, como `robos.minhaempresa.com.br`, ou `localhost` para testar |
   | `COOKIE_SECURE` | `0` acessando por `http://` (teste ou rede interna); `1` com HTTPS |
   | `PORTA` | opcional; a porta do computador (padrão `8000`) |
   | `SEED_DEMO` | `0` |

   O resto é opcional: sem `RESEND_API_KEY` não há e-mails ("Esqueci minha
   senha" fica escondido e os usuários são criados com senha definida pelo
   administrador).
3. Suba: `docker compose up -d --build`. Na primeira vez o log mostra
   `Empresa '<nome>' criada` (`docker compose logs app`).
4. Abra `http://localhost:8000` (ou o endereço e a porta que você usou) e
   entre com o `ADMIN_EMAIL`. Na primeira entrada o sistema pede para
   configurar a verificação em duas etapas: leia o QR code com um app
   autenticador (Google Authenticator, Microsoft Authenticator, 1Password...)
   e guarde os códigos de recuperação.
5. Em **Administração**: crie um setor e um robô, gere um token em **Tokens
   de API** e siga **Integração** com o endereço da instalação.

**HTTPS:** ponha um proxy reverso na frente (Caddy, Nginx, Traefik) e use
`COOKIE_SECURE=1`. Ponha o IP do proxy em `FORWARDED_ALLOW_IPS` para o
sistema ver o IP real de quem acessa (usado nos limites de login).

**Atualizar:** baixe a versão nova e rode `docker compose up -d --build` de
novo; o banco fica no volume `pgdata`.

**Backup do banco:**
`docker compose exec db pg_dump -U monitor -d monitor -Fc > backup.dump`.

Todas as variáveis estão comentadas no [.env.example](.env.example).

## Ligando os robôs

Python, com o helper [sdk/painel_robos.py](sdk/painel_robos.py) (só a
biblioteca padrão; nunca derruba nem trava o robô):

```python
from painel_robos import execucao

with execucao("rpa_conciliacao"):
    roda_conciliacao()
```

com `PAINEL_ROBOS_URL` (o endereço da instalação) e `PAINEL_ROBOS_TOKEN` (o
token) nas variáveis de ambiente. `python painel_robos.py rpa_conciliacao`
confere a configuração.

Power Automate Desktop e UiPath: o script
[sdk/painel_robos.ps1](sdk/painel_robos.ps1), com os trechos prontos em
**Administração > Integração > Power Automate e UiPath** (ainda não testado
no Windows).

Qualquer outra ferramenta: `POST /api/eventos` com o token no cabeçalho
`X-Token`. A referência completa está em
[docs/feature-api.md](docs/feature-api.md).

## Desenvolvimento

```bash
cd backend
pip install -r requirements.txt pytest httpx
python -m pytest -q
```

Backend em FastAPI + SQLAlchemy 2 (SQLite local, PostgreSQL no Docker);
frontend em JavaScript puro, sem build, com o escritório em
[Phaser](https://phaser.io). Rodando sem Docker:

```bash
cd backend
export ADMIN_PASSWORD="escolha uma senha longa"
SIMULADOR=all uvicorn main:app --reload
```

Abra http://demo.localhost:8000 e entre com `admin@colmeiarpa.local` e a
senha de `ADMIN_PASSWORD`. Sem `SINGLE_TENANT`, cada empresa tem o próprio
endereço (`<empresa>.<BASE_DOMAIN>`), e a primeira execução cria a empresa
`demo` com robôs de exemplo (`SEED_DEMO`). `SIMULADOR=all` gera eventos
fictícios para o escritório ficar animado. Os dados ficam em
`backend/monitor.db` (SQLite); apague o arquivo para recomeçar.

```
backend/   API, regras, tarefas de fundo e testes (tests/)
frontend/  escritório, painel, login, administração e TV
sdk/       helper Python, script PowerShell e modelo da skill do Claude
tools/     geradores dos sprites
docs/      referência da API de eventos
```

Contribuições: veja [CONTRIBUTING.md](CONTRIBUTING.md). Falhas de segurança:
[SECURITY.md](SECURITY.md).

## Licença

Copyright (C) 2026 David Alves.

[GNU Affero General Public License v3.0](LICENSE): pode usar, estudar,
modificar e distribuir; quem oferecer uma versão modificada como serviço pela
internet precisa disponibilizar o código dessa versão aos usuários.
