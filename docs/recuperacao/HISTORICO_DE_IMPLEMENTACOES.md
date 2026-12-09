# Histórico de implementações e fontes

## Como interpretar as fontes

HEAD, workspace, stash, checkpoint, clone e backup são fontes distintas. Diferença entre duas delas não prova que uma funcionalidade foi deliberadamente removida. Uma proposta em relatório não é funcionalidade aprovada. As auditorias históricas citadas aqui foram somente de leitura; nenhum stash foi aplicado por elas.

## Estado Git registrado na auditoria

- Branch: `recuperacao/pos-formatacao`.
- **HEAD commitado:** `7ce03645b08bf01ff75b4062d3d7c962e0f7ead0`, igual a `origin/main` no levantamento. Ele é uma fonte distinta do estado dos arquivos locais.
- **Workspace no levantamento:** 32 arquivos rastreados modificados e 140 entradas não rastreadas. Isso descreve alterações locais da auditoria; não significa que estejam em HEAD ou aprovadas. A contagem é histórica e anterior à criação de `docs/recuperacao/`.
- **Branches:** `fix/jwt-secret-key-production` (`79b36013`), `integracao/frs-central-backend` (`9649e86d`), `misty-ferret` e `tarry-spirit` (`89835efc`), além da branch atual. Nenhuma branch foi feita checkout durante as auditorias.
- **Stashes/checkpoints/snapshots:** não fazem parte do HEAD nem foram aplicados. Stash e checkpoint podem conter código, mas a existência neles prova apenas que aquela versão foi salva.
- Stashes preservados:
  - `stash@{1}`: `d3948dbaa56f50e854393e940852d17cc96625c7`, base `f1b611a3`; 43 arquivos com mudanças rastreadas, incluindo PDV, O.S., dashboard, financeiro, clientes, busca visual e testes.
  - `stash@{0}`: `a139548a4bac046385efa1f720d957a05836ec7b`, base `f1b611a3`, com árvore de não rastreados. Inclui pacotes e testes de logística, Central, fornecedores, NCM, dossiê, fontes Kotlin e migrações SQL, além de relatórios, dados e artefatos.
- Há 63 refs `refs/agents`, 25 `refs/cline`, 4 `refs/codex` e 3 `refs/kilo`. As refs Codex/Kilo examinadas são árvores/snapshots; não atribuir autoria de linha de código só pelo nome da ref.
- A linha atual tem histórico grafted em torno da release v1.0.66. O histórico recuperável do repositório principal não cobre todo o período alegado de desenvolvimento.

## Commits, branches e checkpoints importantes

| Ref/commit | O que comprova | Limite da evidência |
|---|---|---|
| `82164049` | Exige segredo JWT de produção e remove fallback inseguro. | Regra de segurança; não aprovação visual. |
| `9b6de772` | Restringe visibilidade de custo de produto a administradores. | Evidência de regra técnica a preservar. |
| `0cd6a514` | Corrige falhas críticas de segurança e permissões. | Commit na linha atual. |
| `da093cc7` e checkpoints relacionados | Histórico da implementação de auditoria visual. | Deve-se preservar isolamento; código antigo não é autorização permissiva. |
| `37c91409` (`refs/cline`, 19/nov) | Snapshot amplo de clientes, financeiro, O.S., PDV, rede e menu. | Checkpoint associado a Cline; não confirma aprovação das telas. |
| `4471869b` (`refs/cline`, 2/dez) | Snapshot amplo com alterações de PDV, O.S., clientes, menu, Android e backend. | Snapshot divergente; exclusões em relação ao HEAD não provam remoção intencional na linha atual. |
| `c0fad567` (`refs/agents`, turn 54) | Snapshot que contém pacote de logística, fornecedores, NCM, PDV e O.S. | Nome “Agent host” não permite atribuir o conteúdo a fornecedor específico. |
| `73f701a8` e `ddc1fa7b` (`refs/codex`) | Árvores de snapshot com código local, Android e testes. | São árvores, não commits com mensagem/autor por implementação. |
| `236cbf67` (`refs/kilo/materialize`) | Árvore apontada por três refs Kilo. | Snapshot não comprova autoria detalhada nem aprovação. Não usar `.kilo` como fonte. |
| `ae048b97` a `9649e86d` em `integracao/frs-central-backend` | Evolução do backend FRS Central, OAuth e integração SuperFrete. | Branch alternativa; comparar com HEAD antes de qualquer reaproveitamento. |
| `79b36013` em `fix/jwt-secret-key-production` | Correção JWT anterior. | A linha atual também contém commits posteriores de segurança. |
| `f1b611a3` (27/nov) | Integra em `login.py` a migração preventiva. | Não é ancestral de HEAD; relatórios dizem que a etapa aguardava autorização. Não prova aprovação para ligar o startup. |
| `89835efc`, tag `v1.0.67` | Publicação/hash oficial v1.0.67; branches `misty-ferret` e `tarry-spirit` apontam para o mesmo commit. | Não é a versão de todos os arquivos do workspace. |

## Stashes: conteúdo e divergências

### `stash@{1}` — alterações rastreadas

Contém mudanças extensas em `menu.py`, `pdv.py`, `tela_os.py`, `clientes.py`, `config.py`, `core/os_repository.py`, `core/os_service.py`, `core/financeiro/repository.py`, `gestao_os.py`, `login.py`, `rede_validacao.py`, APIs, módulos Busca Vista e testes.

Pontos úteis para comparação:

- `pdv.py`: fluxos de venda e fiscal em uma versão anterior com controles de PDF/DANFE e emissão disponíveis. A versão antiga é evidência de implementação histórica, não aprovação para reexpor controles.
- `tela_os.py`: contém `btn_frete_os` e `_abrir_frete_os()`, além de chamadas ao serviço logístico. A arquitetura vigente instruída pelo usuário é logística independente; não restaurar o antigo botão.
- `rede_validacao.py`: contém `auditoria_visual_ativa()` e controles do modo visual, útil para comparar isolamento.
- `core/financeiro/repository.py`: amplia recebimentos, restrições por perfil e prevenção de repetição; comparar com implementação atual e testes.
- `core/os_repository.py`/`core/os_service.py`: histórico transacional, alterações logísticas e manutenção preventiva.

Essas descrições referem-se à árvore guardada no stash sobre sua base `f1b611a3`; não devem ser lidas como alterações presentes em HEAD. Diferenças de arquivo em relação ao HEAD podem decorrer da base divergente, não necessariamente de remoção funcional.

### `stash@{0}` — snapshot com não rastreados

Inclui `core/logistica/` (acesso, serviço, UI, repositório, integrações PDV/O.S., Correios, Melhor Envio e SuperFrete), `core/fornecedores/`, `core/central/`, `core/ncm_assistente.py`, `core/pdf_dossie_abandono.py`, `core/acompanhamento_os_service.py`, `fornecedor_ui.py`, `infra/central_*`, testes Python, testes Kotlin, seis migrações Supabase e material de diagnóstico/homologação.

O conteúdo tem fontes funcionais junto de dados, caches, logs, PDFs e ambientes de teste. Não aplicar o stash inteiro como uma unidade.

`core/logistica/`, `core/fornecedores/`, `core/central/`, `core/ncm_assistente.py` e fontes Kotlin citados acima estavam no workspace como não rastreados no inventário anterior. Separar isso de `infra/central_*.py`, que está rastreado no HEAD. O stash também pode guardar versões adicionais; sua presença ali não muda a classificação de rastreamento atual.

## Backups e clones

- `D:\PROGRAMA\BACKUP_BOM_FIX_20261030`: snapshot com `pdv.py`, `config.py`, build e versão.
- `D:\PROGRAMA\FRS-OFICINA-PESCA-ORIGINAL_BACKUP_PRE_FINANCE_RECEIPTS_20261103_072422`: contém `pdv.py`, `tela_os.py`, `menu.py`, `config.py` e manifesto SHA-256; referência anterior à etapa indicada no nome.
- `D:\PROGRAMA\FRS-OFICINA-PESCA-ORIGINAL_BACKUP_BEFORE_FINAL_ADJUSTMENTS_20261103_0815`: cópia parcial, com `menu.py`, `gestao_os.py`, `util_recibo.py` e componentes de O.S.; não tem cópia completa de todas as telas.
- `D:\PROGRAMA\FRS_OGICINA-PESCA-ORIGINAL` e `D:\PROGRAMA\FRS_Oficina_Pesca_DEV_v1.0.63_GIT_BASE`: cópias de código sem metadados Git próprios identificados.
- `D:\PROGRAMA\OFICINA_CLONE_OFICIAL`: clone Git independente, branch `main` em `b5ae9840` (21/out), tags até v1.0.65 e refs mais antigas.
- `D:\PROGRAMA\FRS-OFICINA-PESCA-ORIGINAL\.backup_i18n`: cópias datadas de fontes de UI e configuração, incluindo `menu.py`, `pdv.py` e `tela_os.py`.

## Divergências e estado por implementação

- **Presente no workspace, mas ausente de HEAD:** módulos não rastreados de logística, fornecedores, Central desktop, NCM, dossiê/acompanhamento e partes do Android. Arquivos rastreados modificados podem complementar as ligações a esses módulos. Um build baseado só em HEAD pode omiti-los.
- **Substituído por arquitetura atual:** abertura de frete dentro da O.S. (`_abrir_frete_os`) foi substituída pelo acesso a `FrmLogistica` a partir do menu. O cancelamento de reserva permanece como ação da O.S. via `cancelar_reserva_pendente_os()`.
- **Função existente com ligação pendente:** `migrar_manutencao_preventiva_bases_antigas()` está em `core/os_repository.py` e tem testes, mas a chamada de startup de `f1b611a3` não está no caminho atual. Relatórios registram a etapa como bloqueada.
- **Regra não recuperada:** o comportamento aprovado de “Emitir Nota” e diálogo pós-venda não foi comprovado pelos snapshots ou relatórios examinados.
- **Relatórios não são especificações aprovadas:** o relatório de abandono/90 dias lista propostas de transição automática, dashboard e logística. Os documentos de migração preventiva explicitam que integração ao startup aguardava autorização.
- **Autoria:** há commits/checkpoints Cline explícitos, refs de snapshots Codex/Kilo e checkpoints genéricos de agentes. Não há evidência suficiente para atribuir todo código a Kilo, Antigravity, Cline ou Codex. Nenhuma evidência de Antigravity foi localizada.

## Relatórios e testes como evidência

Relatórios localizados: `AUDITORIA_ABANDONO_90_DIAS_MELHOR_ENVIO_DASHBOARD.md`, `AUDITORIA_CONFIRMACAO_INTEGRACAO_MP_KILO.md`, `AUDITORIA_FINAL_PONTOS_ENTRADA_MIGRACAO_MP.md`, `AUDITORIA_FINAL_PONTOS_ENTRADA_MIGRACAO_MP_KILO.md`, `AUDITORIA_INDEPENDENTE_CLINE_MIGRACAO_MP.md`, `AUDITORIA_MIGRACAO_PREVENTIVA.md`, `EVIDENCIAS_COMPLETAS_ETAPA_1_5_MP.md`, `RELATORIO_ETAPA_1_5_ATOMICIDADE_MP.md` e `RELATORIO_REVISAO_FINAL_MIGRACAO_MP.md`.

Há testes para PDV, O.S., financeiro, fornecedores, estoque/NCM, logística, manutenção preventiva, licenciamento, rede, Central e Android. Testes existentes documentam expectativas técnicas, não aprovam uma interface ou decisão de negócio por si sós. Resultados anteriormente relatados constam em `MAPA_MESTRE_FRS.md`; não foram executados ao criar estes documentos.

