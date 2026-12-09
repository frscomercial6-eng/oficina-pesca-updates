# Mapa mestre do FRS Oficina de Pesca

## Objetivo e leitura deste mapa

Este documento organiza as evidências recuperadas nas auditorias somente de leitura e na matriz comparativa. Ele descreve o estado registrado durante aquelas auditorias; não substitui uma inspeção posterior do workspace nem uma decisão do responsável pelo produto.

Rótulos usados:

- **Fato observado:** confirmado em arquivo, referência Git, teste existente ou instrução explícita do usuário.
- **Inferência:** interpretação técnica apoiada por evidências, mas não uma decisão aprovada.
- **Proposta histórica:** sugestão contida em relatório; não equivale a aprovação.
- **Pendente:** exige decisão ou confirmação do responsável.

As auditorias anteriores foram somente de leitura. Nenhum stash foi aplicado e nenhuma implementação histórica foi restaurada como parte delas. Esta documentação é a única alteração autorizada nesta etapa.

## Estado geral registrado

- Branch observada: `recuperacao/pos-formatacao`.
- HEAD observado: `7ce03645b08bf01ff75b4062d3d7c962e0f7ead0`, igual a `origin/main` na auditoria.
- No inventário anterior ao início desta documentação havia 32 arquivos rastreados modificados, 140 entradas não rastreadas e dois stashes. Esses números são o retrato daquela auditoria, não uma afirmação sobre o status posterior à criação destes documentos.
- Stashes `stash@{1}` e `stash@{0}` foram preservados. O primeiro contém mudanças rastreadas; o segundo inclui uma árvore de arquivos não rastreados.
- **HEAD:** é o commit `7ce03645`; não contém as alterações locais não commitadas.
- **Workspace:** além do HEAD, havia 32 arquivos rastreados modificados e 140 entradas não rastreadas. Entre os módulos de código não rastreados estavam `core/logistica/`, `core/fornecedores/`, `core/central/`, `core/ncm_assistente.py`, `fornecedor_ui.py` e fontes adicionais do Android. Um build feito somente a partir de HEAD pode não conter esses recursos.
- **Fontes históricas:** `stash@{1}` e `stash@{0}`, branches alternativas, checkpoints e backups são referências distintas; nenhum foi incorporado automaticamente ao workspace ou ao HEAD. Detalhes e limites estão em `HISTORICO_DE_IMPLEMENTACOES.md`.
- O histórico da linha atual é limitado/grafted em torno de `v1.0.66`. Um clone separado contém tags mais antigas, até `v1.0.65`, mas representa outra linha histórica.
- Arquivos SQLite auxiliares e artefatos de execução foram observados. As auditorias não estabeleceram evidência suficiente para afirmar se algum arquivo SQLite foi aberto; não atribuir estado de acesso sem registro verificável. Também não há nesta documentação uma trilha completa de leitura/escrita de bancos temporários por testes anteriores.

## Mapa de módulos e fontes

| Módulo | Código e ligações observadas | Estado registrado | Testes/evidência | Fonte histórica de comparação |
|---|---|---|---|---|
| Login, autenticação e licenciamento | `login.py`, `config.py`, `licensing/`, `api/main.py`, `servidor.py`, `rede_validacao.py` | Há validação de licença e controles de segurança. `auditoria_visual_ativa()` está em `rede_validacao.py`; a logística consulta o estado visual. Preservar segredo JWT e permissões. | `test_licensing_activation_persistence.py`, `test_jwt_seguranca.py`, `test_jwt_servidor_seguranca.py`, `test_seguranca_permissoes.py`, `test_rede_validacao.py`, `test_visual_audit.py` | HEAD e commits `82164049`, `0cd6a514`; checkpoint `da093cc7`; clone antigo para contexto de versões pré-v1.0.66. |
| Menu e dashboard | `menu.py`; consultas em `config.py`, `core/acompanhamento_os_service.py` e `core/pdf_dossie_abandono.py` | Dashboard modular presente no workspace. O painel de abandono e a geração de dossiê têm ligações na interface/serviço. Não há prova localizada de aprovação visual. | `test_menu_inicializacao.py`, `test_core_menu_services.py` | `stash@{1}:menu.py`, checkpoints Cline `37c91409` e `4471869b`; relatório de abandono é proposta/auditoria, não aprovação. |
| Clientes e fornecedores | `clientes.py`, `fornecedor_ui.py`, `core/fornecedores/`, chamadas em `menu.py` | Clientes têm alterações locais; cadastro e vínculo de fornecedores estão conectados no workspace. Parte dos módulos de fornecedor não está rastreada por HEAD. | `test_fornecedores.py`, testes de serviços de menu | `stash@{1}:clientes.py`; stash/checkpoint `c0fad567` para fornecedor. |
| Produtos e estoque | `menu.py` (`FrmProdutos`), `core/ncm_assistente.py` | O formulário de produtos está no menu; sugestão NCM e fornecedor são recursos do workspace. A sugestão NCM depende de módulo não rastreado por HEAD. | `test_frm_produtos_estoque.py`, `test_produtos_custo_perfil.py`, `test_ncm_assistente.py` | `stash@{1}:menu.py`, `stash@{0}` e checkpoint `c0fad567`. Preservar a restrição de visibilidade de custo do commit `9b6de772`. |
| Orçamentos e O.S. | `tela_os.py`, `gestao_os.py`, `core/os_repository.py`, `core/os_service.py` | Salvamento, histórico e operações de O.S. estão no código. A ação atual cancela reserva logística. A migração preventiva existe, mas a integração de inicialização vista em `f1b611a3` não está na linha atual e requer decisão. | `test_os_service.py`, `test_tela_os_transacao.py`, `test_correcao_sinal_e_aprovacao_os.py`, testes de manutenção preventiva e migração | `stash@{1}` e checkpoint `c0fad567`; `f1b611a3` para a integração de migração. O antigo botão de frete na O.S. não deve ser restaurado sem nova autorização. |
| Financeiro | `core/financeiro/repository.py`, `tela_financeiro.py`, `util_recibo.py` | Há registro de recebimentos da O.S., controles de repetição/idempotência e alterações de permissão no workspace. | `test_financeiro_recibos.py`, `test_fluxo_financeiro_os.py` | `stash@{1}` e checkpoint Cline; backup `BACKUP_PRE_FINANCE_RECEIPTS_20261103_072422` serve como estado anterior. |
| PDV e emissão fiscal | `pdv.py`: `_finalizar_venda()`, `_emitir_nota_fiscal_venda()`, `_exibir_opcoes_pos_venda()` | Os quatro botões da tela principal foram autorizados para remoção; rotinas internas de emissão/impressão/PDF devem ser preservadas enquanto usadas. A regra aprovada para “Emitir Nota” e diálogo pós-venda não foi localizada. | `test_pdv_frete.py`, `test_pdv_fluxos.py`, `test_pdv_busca_estoque.py` | `stash@{1}:pdv.py`, checkpoint `4471869b` e backups de outubro/novembro. Os backups mostram interface antiga, não aprovam sua restauração. |
| Logística | Pacote `core/logistica/`; entrada `menu.py:abrir_logistica()`; cancelamento na `tela_os.py` | Arquitetura independente presente no workspace. Pacote principal não rastreado por HEAD. Regras de licença e bloqueio de operações devem permanecer. | Suítes `test_logistica_*`, incluindo acesso, UI, integração com PDV/O.S. | `stash@{0}` e checkpoint Agent `c0fad567`; confrontar com o código local atual. Não usar `_abrir_frete_os()` como caminho desejado. |
| APK | `android_apk/`, fontes Kotlin, banco local e sincronização | Há código local de idioma, persistência e rede, além de testes Android. Build/distribuição não foi validado nas auditorias. | Testes Kotlin sob `android_apk/app/src/test/` | Árvore Codex `73f701a8`, stash e checkpoint; `README_BUILD_APK.md` orienta build, mas não comprova aprovação. |
| FRS Central | `infra/central_*.py`, `core/central/`, `config.py`, `login.py`, API/backend | `infra/central_*.py` e backend estão rastreados no HEAD; `core/central/` com cliente/worker estava no workspace como não rastreado. A configuração e a integração precisam ser avaliadas separadamente. | `test_central_*`, `test_identity_provisioning.py`, `test_rate_limiter.py` | Branch `integracao/frs-central-backend` e commits `ae048b97` a `9649e86d`; checkpoints divergentes não provam remoção na linha atual. |
| Configurações e demais módulos | `config.py`, `config.cfg`, `locales/`, `busca_vista_*.py`, build e versões | Há alterações locais de configuração/tradução/build. Arquivos de versão mencionam `1.0.68` enquanto partes do texto/download referenciam `1.0.67`; divergência pendente de reconciliação. | `test_busca_vista_*`, `test_startup_schema_and_clipboard.py`, `test_release_verificacao.py`, `test_update_integrity.py` | `stash@{1}`, checkpoints Cline e `.backup_i18n/`; clone antigo para histórico de release. |

## Inventário de implementação para execução

**Base de estado:** HEAD/workspace/ref foram diferenciados conforme o inventário anterior. “No workspace” não significa rastreado, aprovado ou pronto para distribuição. Riscos são avaliação técnica qualitativa. “Autorizado” se limita ao escopo explícito registrado em `APROVACOES_E_REGRAS.md`; a intenção geral de recuperar o FRS não resolve regras de produto pendentes.

### 1. Dashboard

- **Funcionalidade / situação:** dashboard modular e indicadores de abandono estão no workspace; não há evidência de aprovação visual. Não afirmar que o fluxo de 90 dias foi aprovado.
- **Implementação/localização:** `menu.py` (`_criar_dashboard_modular()` e cards), `config.py` (`listar_os_rejeitados_abandono_dashboard()`), `core/acompanhamento_os_service.py`, `core/pdf_dossie_abandono.py`. Os dois serviços auxiliares estavam não rastreados por HEAD.
- **Fonte histórica:** `stash@{1}:menu.py`, checkpoints Cline; relatório de abandono contém propostas, não requisitos aprovados.
- **Falta/dependências:** comparar interface atual com captura aprovada (não localizada); decidir se propostas de 90 dias são desejadas. Dossiê e serviço têm ligação no workspace, mas requerem validação de integração.
- **Testes:** `tests/test_menu_inicializacao.py`, `tests/test_core_menu_services.py`; cobertura visual/funcional completa não comprovada.
- **Risco:** médio, por envolver indicadores e navegação de gestão.
- **Autorização:** sem autorização específica para alterar dashboard; decisão visual/funcional pendente.

### 2. Clientes e fornecedores

- **Funcionalidade / situação:** cadastro de clientes existente e `clientes.py` modificado no workspace; telas/repositório de fornecedores existem no workspace, mas `fornecedor_ui.py` e `core/fornecedores/` não estavam rastreados por HEAD.
- **Implementação/localização:** `clientes.py`; `fornecedor_ui.py`; `core/fornecedores/{migration,repository,service}.py`; entradas em `menu.py` (`abrir_fornecedores_produto()`).
- **Fonte histórica:** `stash@{1}:clientes.py`; stash e checkpoint `c0fad567` para fornecedor.
- **Falta/dependências:** reconciliar os arquivos locais com HEAD; confirmar regras de fornecedor preferencial, validação de documento e fluxos aprovados antes de modificar. Depende da persistência e da estrutura de banco local, que não deve ser alterada nesta etapa.
- **Testes:** `tests/test_fornecedores.py`, `tests/test_core_menu_services.py`; revisar testes de clientes existentes antes de definir cobertura.
- **Risco:** médio, por impactar cadastro e vínculo com produtos.
- **Autorização:** nenhuma alteração de comportamento de cliente/fornecedor foi aprovada especificamente; depende de decisão/escopo.

### 3. Produtos e estoque

- **Funcionalidade / situação:** `FrmProdutos` está no menu; `menu.py` chama sugestão NCM e fluxo de fornecedor no workspace. `core/ncm_assistente.py` não estava rastreado por HEAD.
- **Implementação/localização:** `menu.py` (`FrmProdutos`, `abrir_fornecedores_produto()`); `core/ncm_assistente.py` (`buscar_ncm()`); `core/fornecedores/`.
- **Fonte histórica:** `stash@{1}:menu.py`, `stash@{0}` e checkpoint `c0fad567`; commit `9b6de772` é referência para restrição de visualização de custo.
- **Falta/dependências:** confirmar quais recursos de NCM e fornecedor fazem parte do produto aprovado; reconciliar módulos não rastreados; não alterar estoque ou dados.
- **Testes:** `tests/test_frm_produtos_estoque.py`, `tests/test_produtos_custo_perfil.py`, `tests/test_ncm_assistente.py`.
- **Risco:** alto para estoque/custos; médio para sugestões cadastrais.
- **Autorização:** não alterar estoque ou regra de custo sem autorização específica; preservar a restrição de custo já registrada.

### 4. Orçamentos e O.S.

- **Funcionalidade / situação:** salvamento, histórico e serviço de O.S. existem. O cancelamento de reserva logística está ligado à interface no workspace. A migração preventiva existe no código local, mas chamada de startup de `f1b611a3` não está na linha HEAD.
- **Implementação/localização:** `tela_os.py` (`_cancelar_reserva_pendente_os()`, `_cancelar_reserva_logistica()`); `core/logistica/os_integration.py` (`cancelar_reserva_pendente_os()`); `core/os_service.py`; `core/os_repository.py` (`migrar_manutencao_preventiva_bases_antigas()`).
- **Fonte histórica:** `stash@{1}`, checkpoint `c0fad567`; commit não ancestral `f1b611a3` para startup da migração. O stash contém a antiga abertura de frete integrada à O.S., que foi expressamente rejeitada como arquitetura atual.
- **Falta/dependências:** não reconstruir fluxo correto. Validar o cancelamento já conectado; para a migração de manutenção, obter decisão sobre startup antes de integrar. Depende de licença logística e serviço de persistência.
- **Testes:** `tests/test_os_service.py`, `tests/test_tela_os_transacao.py`, `tests/test_logistica_os_integracao.py`, `tests/test_logistica_acesso.py`, `tests/test_migracao_manutencao_preventiva.py`.
- **Risco:** alto, por transação, estado de O.S. e efeitos logísticos.
- **Autorização:** somente o acionamento do cancelamento foi explicitamente autorizado; essa ligação já existe. Outras mudanças de O.S. e integração da migração dependem de decisão.

### 5. Financeiro

- **Funcionalidade / situação:** recebimentos de O.S. e controles de repetição/idempotência estão no workspace; `core/financeiro/repository.py` está modificado.
- **Implementação/localização:** `core/financeiro/repository.py` (`registrar_recebimentos_os()` e verificações de repetição), `tela_financeiro.py`, `core/os_service.py`.
- **Fonte histórica:** `stash@{1}` e checkpoint Cline; backup `BACKUP_PRE_FINANCE_RECEIPTS_20261103_072422` é referência anterior, não versão final.
- **Falta/dependências:** comparar regra de parcelas, permissão, estorno e persistência com a versão aprovada; não alterar banco.
- **Testes:** `tests/test_financeiro_recibos.py`, `tests/test_fluxo_financeiro_os.py`.
- **Risco:** alto, por impacto em saldos e registros financeiros.
- **Autorização:** nenhuma mudança financeira específica está aprovada; requer escopo e regra confirmados.

### 6. PDV e emissão fiscal

- **Funcionalidade / situação:** `pdv.py` modificado no workspace. A remoção dos quatro botões da tela principal foi autorizada anteriormente; funções internas de venda/impressão permanecem. A regra para “Emitir Nota” e diálogo pós-venda não está comprovada.
- **Implementação/localização:** `pdv.py` (`_finalizar_venda()`, `_emitir_nota_fiscal_venda()`, `_exibir_opcoes_pos_venda()`), integração de frete em `core/logistica/pdv_integration.py` no workspace.
- **Fonte histórica:** `stash@{1}:pdv.py`, checkpoint `4471869b`, backups de outubro/novembro. Backups antigos comprovam presença de controles, não aprovação para restaurá-los.
- **Falta/dependências:** confirmar regra fiscal pendente; manter os quatro controles removidos; confirmar presença/rastreabilidade dos módulos logísticos usados pelo PDV.
- **Testes:** `tests/test_pdv_frete.py`, `tests/test_pdv_fluxos.py`, `tests/test_pdv_busca_estoque.py`, além dos testes logísticos PDV.
- **Risco:** alto, fiscal e financeiro.
- **Autorização:** remoção dos quatro controles já autorizada e implementada; qualquer mudança no fluxo fiscal depende de decisão.

### 7. Logística

- **Funcionalidade / situação:** logística independente, autorização, UI, integração PDV/O.S. e provedores existem no workspace. `core/logistica/` e seus testes são não rastreados por HEAD.
- **Implementação/localização:** `core/logistica/acesso.py`, `ui.py`, `service.py`, `repository.py`, `pdv_integration.py`, `os_integration.py`; `menu.py:abrir_logistica()`; botão/handler de cancelamento em `tela_os.py`.
- **Fonte histórica:** árvore de não rastreados de `stash@{0}` e checkpoint `c0fad567`.
- **Falta/dependências:** comparar e integrar de modo seletivo ao fluxo de distribuição; validar credenciais, licença e ambiente sem chamadas externas. Não restaurar `_abrir_frete_os()`.
- **Testes:** `tests/test_logistica_*.py`, principalmente acesso, operações, integração O.S./PDV e UI.
- **Risco:** alto para reservas, etiquetas, credenciais e operações externas.
- **Autorização:** arquitetura independente e limites de acesso devem ser preservados; novas operações/serviços externos precisam de escopo próprio. O cancelamento na O.S. já foi autorizado e conectado.

### 8. Login, licenciamento e segurança

- **Funcionalidade / situação:** `licensing/service.py`, validações em `config.py` e auditoria em `rede_validacao.py`; os arquivos principais têm alterações locais. `auditoria_visual_ativa()` existe em `rede_validacao.py`.
- **Implementação/localização:** `licensing/service.py:verificar_para_app()`, `rede_validacao.py`, `core/logistica/acesso.py`, `login.py`, `config.py`.
- **Fonte histórica:** HEAD e commits `82164049`, `0cd6a514`, `9b6de772`; checkpoint `da093cc7`; clone antigo para história de release.
- **Falta/dependências:** nenhuma lacuna de implementação foi comprovada nesta preparação. Auditar qualquer divergência antes de alterar; a migração preventiva no startup continua pendente.
- **Testes:** `tests/test_licensing_activation_persistence.py`, `test_seguranca_permissoes.py`, `test_jwt_seguranca.py`, `test_jwt_servidor_seguranca.py`, `test_rede_validacao.py`, `test_visual_audit.py`.
- **Risco:** crítico, por acesso, licença e segredo de produção.
- **Autorização:** restauração de auditoria visual foi autorizada e está presente; demais regras não devem ser alteradas sem decisão expressa.

### 9. APK e FRS Central

- **Funcionalidade / situação:** código Central backend está rastreado em `infra/`; cliente/worker desktop em `core/central/` e partes de persistência/sincronização Android existem no workspace sem rastreamento por HEAD. Não há homologação comprovada.
- **Implementação/localização:** `infra/central_*.py`, `api/main.py`, `servidor.py`, `config.py` e `login.py`; `core/central/client.py`, `desktop_worker.py`; fontes Kotlin em `android_apk/app/src/main/...`.
- **Fonte histórica:** branch `integracao/frs-central-backend` (commits `ae048b97`–`9649e86d`); stash/checkpoint e árvore Codex `73f701a8` para cliente e APK.
- **Falta/dependências:** decidir escopo de homologação; reconciliar fontes Android locais; usar ambiente de integração e credenciais de teste autorizadas antes de comunicação externa. Nenhum build foi verificado.
- **Testes:** `tests/test_central_*`, `tests/test_identity_provisioning.py`, `tests/test_rate_limiter.py` e testes Kotlin em `android_apk/app/src/test/`.
- **Risco:** alto, por autenticação, dados sincronizados e integrações externas.
- **Autorização:** nenhuma alteração de API/serviço, operação externa ou release APK está autorizada por decisão funcional específica nesta etapa.

### 10. Configurações, Busca Vista e release

- **Funcionalidade / situação:** `config.py`, `config.cfg`, traduções, build e versões têm alterações locais; Busca Vista possui módulos/testes. Marcadores locais misturam `1.0.68` e referências `1.0.67`.
- **Implementação/localização:** `config.py`, `config.cfg`, `locales/`, `busca_vista_*.py`, `Oficina_Pesca.spec`, `mestre_build.py`, `versao.*` e `version.*`.
- **Fonte histórica:** `stash@{1}`, checkpoints Cline, `.backup_i18n/` e clone `OFICINA_CLONE_OFICIAL`.
- **Falta/dependências:** reconciliar versão após definição de release; confirmar alterações de interface; preservar config local e segredos. Build requer autorização separada.
- **Testes:** `tests/test_busca_vista_*.py`, `test_startup_schema_and_clipboard.py`, `test_release_verificacao.py`, `test_update_integrity.py`, `test_launcher_cmd.py`.
- **Risco:** médio/alto, por configuração, atualização e distribuição.
- **Autorização:** alterações de release, configuração sensível e build dependem de escopo/autorização; Busca Vista não tem aprovação visual localizada.

## Dependências entre módulos

```text
login/config/licensing
        ├── autoriza acesso e operações
        ├── inicializa banco e serviços locais
        └── agenda sincronização Central

menu/dashboard
        ├── clientes e produtos/estoque
        ├── fornecedores e assistente NCM
        ├── O.S. e acompanhamento/dossiê
        └── logística independente

O.S. ── core/os_service ── core/os_repository
  ├── financeiro (recebimentos/histórico)
  └── integração logística (reserva/cancelamento)

PDV ── vendas/pagamentos/impressão fiscal
  └── integração logística e autorização de acesso

APK ── API/FRS Central ── autenticação, filas e sincronização
```

O diagrama representa ligações identificadas no código, não garante prontidão de produção nem aprovação de todos os fluxos.

## Estado de validação conhecido

Resultados de execuções anteriores relatados na conversa: `test_pdv_frete.py` (18 aprovados), `test_pdv_fluxos.py` (18), `test_pdv_busca_estoque.py` (4), `test_logistica_pdv_integracao.py` (35), `test_logistica_os_integracao.py` (54), `test_menu_inicializacao.py` (3) e `test_logistica_acesso.py` (32 aprovados, 1 falha associada à expectativa antiga de `_abrir_frete_os`). Esses números são históricos e podem não representar o código atual. Nenhum teste foi executado ao criar estes documentos.

