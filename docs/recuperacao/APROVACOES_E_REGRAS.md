# Aprovações e regras do FRS

## Escopo e classificação

Este registro diferencia autorização explícita do usuário, regra observável no código, proposta documental e decisão pendente. Relatório técnico, teste, nome de checkpoint ou presença em backup não equivalem a aprovação de produto.

As auditorias que deram origem a este registro foram somente de leitura. Nenhuma funcionalidade histórica foi restaurada durante elas. A criação desta documentação foi autorizada separadamente.

## Decisões explicitamente autorizadas pelo usuário

1. **PDV — remover controles da tela principal:** remover “Consultar”, “Imprimir DANFE”, “Gerar PDF” e “Recuperar venda”. Preservar funções internas potencialmente usadas por outros fluxos. A autorização não determina a regra fiscal de “Emitir Nota”.
2. **Auditoria visual:** restaurar `auditoria_visual_ativa()` em `rede_validacao.py`, usando isolamento/validação existentes no histórico; não criar autorização permissiva.
3. **Cancelamento de reserva da O.S.:** reconectar à interface a chamada de `cancelar_reserva_pendente_os()`, com as validações, confirmações e mensagens já existentes.
4. **Arquitetura logística:** não restaurar `_abrir_frete_os()` nem o botão antigo. A logística independente permanece.
5. **Preservação:** não sobrescrever nem descartar alterações locais e não rastreadas; não aplicar stashes, fazer checkout, apagar arquivos ou alterar dados durante auditorias.

As autorizações acima são específicas. Não constituem aprovação de redesenho do dashboard, estoque, clientes, fornecedores, O.S., financeiro, APK ou demais telas.

## Invariantes técnicos observados — não são aprovações de produto

Os itens desta seção descrevem controles identificados no código, commits ou testes. Devem ser tratados como invariantes de segurança/consistência durante uma correção, mas não como decisões de produto expressamente aprovadas pelo usuário, salvo onde indicado separadamente abaixo.

- A autorização de logística deve continuar condicionada às regras de licença e perfil. `core/logistica/acesso.py` contém `logistica_liberada()`, `pode_acessar_logistica()`, `pode_abrir_interface_logistica_visual()` e `exigir_licenca_logistica()`.
- O modo de auditoria visual não pode liberar operações externas. `rede_validacao.py` implementa verificações de isolamento; a chamada de acesso visual está em `core/logistica/acesso.py`.
- O cancelamento de reserva deve manter confirmação, validação e mensagens existentes. A tela da O.S. chama o serviço em `core/logistica/os_integration.py`.
- Não alterar permissões/segredos de produção: commit `82164049` exige `OFP_JWT_SECRET` em produção; `0cd6a514` corrige controles críticos; `9b6de772` restringe visualização de custo de produtos a administradores.
- O código e os testes registram consistência/histórico de O.S., recebimentos e idempotência. Preservar esses controles ao corrigir; qualquer alteração de regra financeira ou operacional requer validação com o responsável.
- Manter funcionalidades internas do PDV que não foram autorizadas para remoção e que possam servir a outros fluxos.

## Regras de negócio explicitamente autorizadas

- Preservar funcionalidades internas do PDV não abrangidas pela remoção dos quatro controles de interface.
- Manter o isolamento da auditoria visual ao restaurar `auditoria_visual_ativa()`; não criar autorização permissiva.
- Reconectar o cancelamento da reserva logística à O.S. respeitando validações, confirmação e mensagens já existentes.
- Manter a logística como arquitetura independente e não restaurar o botão/método antigo de abertura de frete na O.S.

As decisões acima vêm de instruções explícitas do usuário. Commit, teste ou código histórico não amplia esse escopo.

## Alterações que exigem nova autorização

- Alterar emissão fiscal, “Emitir Nota”, DANFE, pós-venda, autorização fiscal ou persistência fiscal.
- Reintroduzir botões removidos do PDV ou o botão antigo de frete na O.S.
- Alterar política de licença, perfil, acesso a custo, segurança JWT ou isolamento de auditoria visual.
- Integrar migração preventiva ao startup. A função existe; o commit `f1b611a3` fez a chamada em `login.py`, mas esse commit não é ancestral de HEAD. Relatórios locais registram a etapa como aguardando autorização.
- Mudar dashboard, estoque, clientes/fornecedores, fluxo financeiro, status de abandono, banco, integrações externas, APK ou estrutura arquitetural além do escopo específico já autorizado.
- Restaurar qualquer código de stash, checkpoint, branch ou backup sem comparação e autorização específica.
- Executar migração, SQL, build de distribuição, deploy, commit ou push.

## Decisões pendentes

| Decisão | Evidência disponível | Estado |
|---|---|---|
| Regra do botão “Emitir Nota” e diálogo pós-venda | Há `_emitir_nota_fiscal_venda()` e `_exibir_opcoes_pos_venda()` em `pdv.py`; não foi encontrada decisão formal que descreva o comportamento aprovado. | **Pendente do usuário** |
| Integração da migração preventiva ao startup | `f1b611a3` implementa chamada; `AUDITORIA_INDEPENDENTE_CLINE_MIGRACAO_MP.md` e relatórios correlatos registram etapa bloqueada. | **Pendente do usuário** |
| Telas visualmente aprovadas (dashboard, PDV, O.S., fornecedores, estoque, financeiro e APK) | Não foram localizadas capturas/atas inequívocas de aprovação no projeto. | **Pendente de evidência** |
| Versão canônica de módulos locais e não rastreados | Há stashes, checkpoints, cópias e código local divergente. Nenhuma fonte histórica deve substituir automaticamente a atual. | **Pendente de decisão por módulo** |
| Status de entrega do APK e serviços Central | Existem código e testes; isso não comprova aprovação, homologação ou distribuição. | **Pendente de confirmação** |

## Propostas que não devem ser tratadas como aprovação

- O relatório `AUDITORIA_ABANDONO_90_DIAS_MELHOR_ENVIO_DASHBOARD.md` contém propostas de transição automática de O.S. após 90 dias, campos/fluxos de transporte, cards e reorganização do dashboard. A presença posterior de código semelhante não converte retroativamente essas propostas em decisão aprovada.
- Os relatórios de migração preventiva apresentam recomendações e casos de teste. Eles registram explicitamente que a etapa de integração aguardava decisão expressa.
- Testes comprovam comportamento esperado pelo teste; não documentam aprovação visual ou decisão comercial por si sós.

