# Instruções para agentes que trabalham no FRS

Antes de modificar qualquer módulo, leia nesta ordem:

1. `MAPA_MESTRE_FRS.md`
2. `APROVACOES_E_REGRAS.md`
3. `HISTORICO_DE_IMPLEMENTACOES.md`
4. `PLANO_DE_RECUPERACAO.md`

## Regras obrigatórias

- Não remover funcionalidades explicitamente aprovadas.
- Não alterar regras de negócio sem autorização explícita do usuário.
- Não tratar relatório, hipótese, proposta, teste, branch, stash, checkpoint ou backup como aprovação de produto.
- Não restaurar código histórico automaticamente. Compare função, chamadas, dados e testes antes de propor recuperação.
- Fazer auditoria de causa antes de corrigir bug ou teste. Não inventar API, mockar atributo inexistente ou enfraquecer assertions.
- Preservar alterações locais e todos os arquivos não rastreados. Não sobrescrever trabalho atribuído ou potencialmente associado a outros agentes.
- Não aplicar stashes, fazer checkout/reset/restore, apagar arquivos ou reorganizar fontes sem autorização específica.
- Não acessar nem alterar `.kilo`.
- Não alterar bancos/dados nem executar migrações ou SQL remoto sem autorização específica.
- Não realizar commit, push, deploy ou build de distribuição sem autorização.
- Manter as regras de licença, autorização, segurança, auditoria visual, financeiro e logística documentadas em `APROVACOES_E_REGRAS.md`.
- Distinguir explicitamente invariantes técnicos observados de regras de negócio autorizadas pelo usuário; não promover um teste ou comportamento existente a aprovação.
- Ao inventariar código, classificar separadamente HEAD, workspace, branches, stashes, checkpoints e backups. “Presente no workspace” não significa rastreado, integrado, aprovado ou pronto para distribuição.
- Se a tarefa tocar emissão fiscal, telas aprovadas, integração de migração preventiva ou outra decisão marcada pendente, pare a alteração dependente e peça confirmação. Continue apenas trabalho independente e autorizado.
- Ao validar, informe comandos executados, ambiente, resultado individual de cada suíte e alterações observadas. Não declare testes executados se não os executou.

## Limites da documentação

Os documentos são uma referência técnica construída a partir das evidências disponíveis. Eles não afirmam que cada item do workspace foi aprovado, nem que uma fonte histórica substitui HEAD. As auditorias anteriores foram somente de leitura; qualquer decisão nova deve ser registrada como explícita, com data e escopo, sem reclassificar propostas antigas como aprovação.

