# Plano de recuperação do FRS

## Princípios

- Usar `MAPA_MESTRE_FRS.md`, `APROVACOES_E_REGRAS.md` e `HISTORICO_DE_IMPLEMENTACOES.md` como referência de trabalho, mantendo fato, inferência, proposta e pendência separados.
- Preservar HEAD, alterações rastreadas, arquivos não rastreados, stashes, checkpoints e backups. Não aplicar uma fonte histórica inteira.
- Recuperar comportamento por função/fluxo, com origem registrada e comparação antes/depois.
- Não tocar em `.kilo`, dados reais, bancos, licenciamento ou integrações externas sem autorização específica.

## Prioridades e sequência

### P0 — Fixar baseline e decidir lacunas de produto

Antes de codificar, registrar por módulo se cada peça vem de HEAD, workspace, branch, stash, checkpoint ou backup. Não usar “existe em um snapshot” como critério de conclusão.

**Pendências:** regra de “Emitir Nota” e diálogo pós-venda; aprovação de telas; decisão de integrar a migração preventiva no startup; status de entrega/homologação do APK.

**Dependências:** confirmação do responsável e evidência visual/documental aprovada, quando aplicável.

**Validação futura:** converter cada decisão em casos de aceitação antes de alterar código. Para o fluxo fiscal, combinar testes de `tests/test_pdv_fluxos.py` e `tests/test_pdv_frete.py` com validação fiscal isolada. Para migração, rever `tests/test_migracao_manutencao_preventiva.py` e decidir explicitamente o ponto de inicialização.

### P1 — Validar as partes já autorizadas antes de reconstruir

O primeiro recorte elegível é a ligação da ação de cancelar reserva logística na O.S., cuja autorização é explícita. O código atual já contém botão/handlers em `tela_os.py` e chamada ao serviço em `core/logistica/os_integration.py`; portanto, a primeira atividade deve comparar o fluxo e a cobertura, não reimplementar. Usar testes específicos isolados. Se confirmação, bloqueio de licença e cancelamento já estiverem corretos, registrar “sem alteração necessária” e avançar.

Também verificar a presença de `auditoria_visual_ativa()` e da remoção dos quatro controles do PDV: ambos são escopos autorizados anteriormente e constam implementados no workspace. Não reconstruir sem falha comprovada.

### P2 — Reconciliar workspace e HEAD por módulo

**Pendências:** módulos de logística, fornecedores, NCM, acompanhamento/dossiê, Central desktop e Android existem como alterações locais/não rastreadas; versões também divergem entre `1.0.68` e referências `1.0.67`.

**Dependências:** inventário aprovado dos arquivos locais e definição de versão/release; não assumir autoria pelo nome do arquivo.

**Validação futura:** revisão de dependências/imports e empacotamento em ambiente isolado somente após autorização de build. Antes disso, revisar `Oficina_Pesca.spec`, `mestre_build.py` e testes de release sem executar build.

### P3 — Fechar fluxos de maior risco operacional após confirmação de regra

1. **Acesso/logística:** validar licença, perfil, modo visual, reserva e cancelamento. Manter arquitetura independente e bloqueios.
2. **O.S./financeiro:** validar salvamento transacional, sinal, parcelas, estornos, histórico e idempotência.
3. **PDV:** validar carrinho, pagamentos, frete, finalização e emissão fiscal apenas depois da decisão P0.

**Testes futuros:** `tests/test_logistica_acesso.py`, `test_logistica_os_integracao.py`, `test_logistica_pdv_integracao.py`, `test_logistica_ui.py`, `test_os_service.py`, `test_tela_os_transacao.py`, `test_fluxo_financeiro_os.py`, `test_financeiro_recibos.py`, `test_pdv_frete.py`, `test_pdv_fluxos.py` e `test_pdv_busca_estoque.py`.

### P4 — Revisar cadastros, estoque e interfaces

**Pendências:** confirmar regras de fornecedor preferencial, NCM, visibilidade de custos e telas aprovadas. Separar aprovação visual de cobertura de teste.

**Dependências:** decisões do produto; banco de teste isolado.

**Testes futuros:** `tests/test_fornecedores.py`, `test_frm_produtos_estoque.py`, `test_ncm_assistente.py`, `test_produtos_custo_perfil.py` e `test_menu_inicializacao.py`.

### P5 — Validar Central e APK

**Pendências:** confirmar escopo do worker desktop, autenticação, filas, OAuth e comportamento offline/sync no APK; não assumir que código e testes equivalem a homologação.

**Dependências:** ambiente de integração de teste, credenciais de teste autorizadas e confirmação do destino de API. Não executar chamadas externas durante auditoria local.

**Testes futuros:** `tests/test_central_*`, `test_identity_provisioning.py`, `test_rate_limiter.py` e testes Kotlin sob `android_apk/app/src/test/`. Build de distribuição depende de autorização expressa.

### P6 — Atualizar documentação de release e módulos restantes

**Pendências:** reconciliar metadados de versão, Busca Vista, internacionalização, backup/restore e outros utilitários.

**Testes futuros:** `tests/test_busca_vista_*`, `test_release_verificacao.py`, `test_update_integrity.py`, `test_backup_drive.py` e `test_drive_restauracao.py`, em ambiente seguro.

## Protocolo de recuperação por divergência

1. Registrar módulo, função, arquivos envolvidos e decisão aprovada aplicável.
2. Identificar fonte histórica exata (commit/ref, stash, backup e data); conferir sua relação com HEAD.
3. Comparar sem aplicar; anotar diferenças de regra, chamada, persistência e interface.
4. Se faltar decisão, parar nessa funcionalidade e pedir confirmação.
5. Propor alteração mínima e revisável; não copiar arquivos inteiros de snapshots.
6. Após autorização de implementação, executar apenas testes seguros e específicos primeiro, depois regressão cruzada. Não enfraquecer assertions.
7. Atualizar esta documentação somente com fatos verificados e registrar resultados reais; não registrar testes como aprovados sem execução.

## Restrições para toda a recuperação

Não fazer `reset`, `restore`, `checkout` ou `stash` para manipular o estado local; não apagar artefatos; não executar SQL/migração em dados reais; não alterar Dashboard, Estoque, O.S., login, licenciamento ou integrações fora do escopo aprovado; não fazer commit, push, deploy ou build sem autorização.

## Estado de testes

Os resultados anteriores da conversa são históricos e devem ser reexecutados antes de servirem como aceite de qualquer correção. **Nenhum teste foi executado durante a criação deste plano ou dos demais documentos.**

## Primeiro módulo para iniciar

**O.S. — cancelamento de reserva logística**, limitado à ligação já autorizada. É o primeiro recorte com autorização explícita e superfície técnica delimitada. A ação já existe no workspace; a etapa inicial é validação direcionada de `tests/test_logistica_os_integracao.py`, `tests/test_tela_os_transacao.py` e dos casos aplicáveis de `tests/test_logistica_acesso.py`, em ambiente que não use dados reais nem faça chamadas externas. A falha histórica de `test_logistica_acesso.py` ligada a `_abrir_frete_os()` não autoriza restaurar o fluxo antigo. Se o cancelamento atual passar nos casos de comportamento e autorização, não há implementação a refazer neste módulo; solicitar a próxima decisão de escopo antes de uma nova alteração.

