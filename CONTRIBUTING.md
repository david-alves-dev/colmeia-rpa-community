# Contribuindo

Obrigado pelo interesse! Issues com bugs, dúvidas e ideias são bem-vindas.

## Como este repositório funciona

O código nasce num repositório privado (que também tem o site e a operação
da versão hospedada) e é exportado para cá a cada versão. Por isso:

- **Pull requests** são lidos e, quando aceitos, aplicados no repositório de
  origem; a mudança chega aqui na versão seguinte, com o seu crédito no
  [CHANGELOG](CHANGELOG.md).
- Prefira abrir uma issue antes de uma mudança grande, para combinar o
  caminho.

## Antes de mandar

- Rode os testes: `cd backend && pip install -r requirements.txt pytest httpx && python -m pytest -q`.
- Toda rota nova precisa de um teste de isolamento entre empresas: cada
  empresa só vê os próprios dados.
- Textos da interface em português do Brasil; código e comentários em
  inglês, exceto os nomes do domínio que já são em português (`cliente`,
  `robo`, `setor`, `evento`).
- Frontend sem build: JavaScript puro. Ao mudar um `.js` ou `.css`, aumente o
  `?v=` dele em todas as páginas que o carregam.
- O helper `sdk/painel_robos.py` usa só a biblioteca padrão e nunca pode
  derrubar nem travar o robô.

Ao contribuir, você concorda que a sua contribuição fica sob a mesma licença
do projeto ([AGPL-3.0](LICENSE)).
