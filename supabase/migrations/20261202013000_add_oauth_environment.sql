-- Migracao incremental: isolamento OAuth por ambiente.
-- Requer a migration 20261202000001_create_oauth_connections.sql.
--
-- Registros preexistentes nao sao classificados por aproximacao.
-- Se houver registros, a sessao de aplicacao deve definir, na mesma
-- transacao, frs.oauth_environment_map como JSON array de objetos:
-- [{"table":"states","id":"<state>","ambiente":"sandbox"}, ...]
-- e para conexoes: {"table":"connections","id":"<uuid>","ambiente":"producao"}.
-- Ausencia, ID desconhecido, registro nao mapeado ou ambiente invalido aborta
-- toda a transacao. Com tabelas vazias, a variavel nao e necessaria.

begin;

alter table public.central_oauth_states
    add column ambiente text;

alter table public.central_oauth_connections
    add column ambiente text;

do $$
declare
    v_map jsonb := coalesce(
        nullif(current_setting('frs.oauth_environment_map', true), ''),
        '[]'::text
    )::jsonb;
    v_state_count bigint;
    v_connection_count bigint;
    v_mapped_states bigint;
    v_mapped_connections bigint;
begin
    if jsonb_typeof(v_map) is distinct from 'array' then
        raise exception 'frs.oauth_environment_map deve ser um JSON array';
    end if;

    select count(*) into v_state_count
    from public.central_oauth_states;

    select count(*) into v_connection_count
    from public.central_oauth_connections;

    if exists (
        select 1
        from jsonb_array_elements(v_map) item
        where item->>'table' not in ('states', 'connections')
           or item->>'ambiente' not in ('sandbox', 'producao')
           or nullif(item->>'id', '') is null
    ) then
        raise exception 'frs.oauth_environment_map contem item invalido';
    end if;

    update public.central_oauth_states state
       set ambiente = mapping.item->>'ambiente'
      from jsonb_array_elements(v_map) mapping(item)
     where mapping.item->>'table' = 'states'
       and mapping.item->>'id' = state.state;

    update public.central_oauth_connections connection
       set ambiente = mapping.item->>'ambiente'
      from jsonb_array_elements(v_map) mapping(item)
     where mapping.item->>'table' = 'connections'
       and mapping.item->>'id' = connection.id::text;

    select count(*) into v_mapped_states
    from jsonb_array_elements(v_map) item
    where item->>'table' = 'states'
      and item->>'id' in (
          select state from public.central_oauth_states
      );

    select count(*) into v_mapped_connections
    from jsonb_array_elements(v_map) item
    where item->>'table' = 'connections'
      and item->>'id' in (
          select id::text from public.central_oauth_connections
      );

    if v_state_count <> v_mapped_states
       or v_connection_count <> v_mapped_connections
       or jsonb_array_length(v_map) <> (
           v_mapped_states + v_mapped_connections
       ) then
        raise exception
            'Mapeamento incompleto: environments existentes exigem correspondencia explicita por registro';
    end if;
end
$$;

alter table public.central_oauth_states
    alter column ambiente set not null;

alter table public.central_oauth_connections
    alter column ambiente set not null;

alter table public.central_oauth_states
    add constraint central_oauth_states_ambiente_check
        check (ambiente in ('sandbox', 'producao'));

alter table public.central_oauth_connections
    add constraint central_oauth_connections_ambiente_check
        check (ambiente in ('sandbox', 'producao'));

alter table public.central_oauth_connections
    drop constraint central_oauth_connections_oficina_id_provider_key;

alter table public.central_oauth_connections
    add constraint central_oauth_connections_oficina_provider_ambiente_key
        unique (oficina_id, provider, ambiente);

create index idx_central_oauth_states_claim
    on public.central_oauth_states (
        state,
        provider,
        ambiente,
        usado,
        expires_at
    );

create index idx_central_oauth_connections_oficina_provider_ambiente
    on public.central_oauth_connections (
        oficina_id,
        provider,
        ambiente
    );

commit;
