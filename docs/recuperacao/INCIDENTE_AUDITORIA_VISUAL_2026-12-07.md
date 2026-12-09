# Registro de incidente — auditoria visual

**Data registrada:** 2026-12-07 (horário exato não preservado).

**Escopo:** execução diagnóstica local anterior à revisão de segurança da auditoria visual.

## Fatos confirmados

- Um diagnóstico executou `_preparar_ambiente_visual()` sem definir `OFP_VISUAL_AUDIT=1`. O ambiente foi redirecionado para caminhos temporários, mas `rede_validacao.iniciar_auditoria_visual()` não ativou o modo estrito porque a variável não estava presente.
- No mesmo diagnóstico, `config.enviar_log_automatico_quinzenal()` foi chamada sem a proteção visual ativa. A saída preservada informa resposta HTTP **403** para o envio.
- A função monta uma requisição HTTP POST com um JSON contendo os campos `app`, `versao`, `destino_suporte`, `host`, `enviado_em`, `arquivo` e `conteudo`. `conteudo` corresponde aos últimos até 800.000 bytes do log, decodificados com substituição de caracteres inválidos. Se configurado, um token também pode ser enviado em cabeçalho de autorização separado. Valores, URL, cabeçalho e conteúdo do log não são reproduzidos neste registro.
- Na mesma execução diagnóstica, `config.obter_info_nova_versao()` consultou e retornou informações remotas de versão. `config.validar_licenca_remota()` tentou consultar a fonte remota e retornou erro DNS. `config.sincronizar_licenca_com_supabase()` falhou ao criar o cliente porque a URL necessária não estava configurada; não há evidência de requisição Supabase concluída.
- Esta revisão não repetiu nenhuma dessas chamadas.

## Limites da evidência

- Não foi preservado o corpo exato enviado, o conteúdo do log àquele momento, o endpoint, os cabeçalhos efetivos ou o instante preciso da requisição. Portanto, não é possível reconstruir os valores do payload nem confirmar se o servidor armazenou ou processou seu corpo antes de responder 403.
- A resposta 403 confirma que houve uma tentativa HTTP e uma resposta do servidor; não comprova, por si só, descarte do conteúdo recebido.
- Não há evidência local suficiente para determinar quais dados específicos estavam no trecho do log transmitido. Dados pessoais e segredos não foram lidos para produzir este registro.

## Causa e contenção

A causa confirmada foi a execução do diagnóstico sem o sinalizador que ativa o modo visual. Com o sinalizador ausente, as funções de configuração seguiram o fluxo normal e puderam alcançar serviços remotos.

Na recuperação documentada nesta etapa, o modo visual passou a ser selecionado explicitamente pelo lançador e as operações de envio de logs, consulta de atualização, validação/sincronização remota, leitura de caminhos de credenciais e restauração de backup receberam retornos de bloqueio condicionados a `OFP_VISUAL_AUDIT=1`. Os testes de auditoria visual e de bloqueio logístico foram executados em subprocessos isolados; todos os casos selecionados passaram.

## Classificação

- **Confirmado:** houve tentativa de POST de logs com resposta 403 e consulta remota de atualização na execução diagnóstica sem modo visual ativo.
- **Confirmado:** a consulta remota de licença terminou em falha DNS; a tentativa de sincronização Supabase falhou por ausência de URL na criação do cliente.
- **Não comprovado:** conteúdo exato transmitido, presença/valor de cabeçalho de autorização, armazenamento do payload pelo servidor e exposição de quaisquer dados específicos.
- **Ação nesta revisão:** registrar o incidente e verificar as barreiras atuais; nenhuma chamada externa foi feita.
