# Segurança

Achou uma falha de segurança? **Não abra uma issue pública.** Use o aviso
privado do GitHub: aba **Security > Report a vulnerability** deste
repositório. Só quem mantém o projeto vê o relato.

Conte o que for possível: a versão (ou o commit), os passos para reproduzir,
o que acontece e o impacto que você imagina. Respondo assim que puder e aviso
quando a correção sair.

Vale para o código deste repositório. A versão hospedada
([colmeiarpa.com.br](https://colmeiarpa.com.br)) usa o mesmo código; não
faça testes contra ela nem contra instalações de outras pessoas.

## Para quem instala

- Use HTTPS (proxy reverso) e `COOKIE_SECURE=1` em produção.
- Ponha em `FORWARDED_ALLOW_IPS` só o IP do seu proxy; `*` deixa qualquer um
  falsificar o próprio IP se a porta da aplicação estiver aberta.
- Troque `POSTGRES_PASSWORD` e não exponha a porta do banco.
- Mantenha o sistema atualizado e faça backup do banco.
