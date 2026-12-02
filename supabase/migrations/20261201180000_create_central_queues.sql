begin;

do $$
begin
  if to_regclass('public.apk_solicitacoes') is not null
     or to_regclass('public.logistica_eventos_central') is not null
     or to_regprocedure('public.frs_claim_apk_solicitacao(uuid,uuid,integer)') is not null
     or to_regprocedure('public.frs_claim_logistica_evento(uuid,uuid,integer)') is not null then
    raise exception
      'Migration 20261201180000 abortada: objeto de fila já existe.';
  end if;
end
$$;

create table public.apk_solicitacoes (
  id uuid primary key,
  oficina_id uuid not null
    references public.oficinas (id)
    on update restrict
    on delete restrict,
  usuario_id uuid not null
    references public.usuarios (id)
    on update restrict
    on delete restrict,
  idempotency_key text not null,
  tipo text not null default 'CRIAR_OS',
  payload jsonb,
  payload_hash text not null,
  estado text not null default 'PENDENTE',
  claim_id uuid,
  claim_instalacao_id uuid,
  claim_expira_em timestamptz,
  fencing_version bigint not null default 0,
  ack_claim_id uuid,
  ack_instalacao_id uuid,
  os_id integer,
  resultado jsonb not null default '{}'::jsonb,
  erro text,
  criado_em timestamptz not null default now(),
  atualizado_em timestamptz not null default now(),
  processado_em timestamptz,
  ack_em timestamptz,
  constraint apk_solicitacoes_idempotencia
    unique (oficina_id, idempotency_key),
  constraint apk_solicitacoes_tipo_valido
    check (tipo in ('CRIAR_OS')),
  constraint apk_solicitacoes_estado_valido
    check (estado in (
      'PENDENTE',
      'PROCESSANDO',
      'CONCLUIDA',
      'FALHA'
    )),
  constraint apk_solicitacoes_claim_valido
    check (
      (estado <> 'PROCESSANDO'
        and claim_id is null
        and claim_instalacao_id is null
        and claim_expira_em is null)
      or
      (estado = 'PROCESSANDO'
        and claim_id is not null
        and claim_instalacao_id is not null
        and claim_expira_em is not null)
    ),
  constraint apk_solicitacoes_payload_aprovado
    check (
      estado = 'CONCLUIDA'
      or payload is not null
    ),
  constraint apk_solicitacoes_payload_hash_valido
    check (payload_hash ~ '^[0-9a-f]{64}$')
);

create index apk_solicitacoes_pendentes_idx
  on public.apk_solicitacoes (oficina_id, estado, criado_em)
  where estado in ('PENDENTE', 'PROCESSANDO');

create index apk_solicitacoes_claim_idx
  on public.apk_solicitacoes (claim_expira_em)
  where estado = 'PROCESSANDO';

create index apk_solicitacoes_usuario_idx
  on public.apk_solicitacoes (oficina_id, usuario_id, criado_em desc);

create table public.logistica_eventos_central (
  id uuid primary key default gen_random_uuid(),
  oficina_id uuid not null
    references public.oficinas (id)
    on update restrict
    on delete restrict,
  provider text not null,
  provider_event_id text not null,
  provider_operation_id text,
  tipo text not null,
  payload jsonb,
  payload_hash text not null,
  estado text not null default 'PENDENTE',
  claim_id uuid,
  claim_instalacao_id uuid,
  claim_expira_em timestamptz,
  fencing_version bigint not null default 0,
  ack_claim_id uuid,
  ack_instalacao_id uuid,
  recebido_em timestamptz not null default now(),
  atualizado_em timestamptz not null default now(),
  processado_em timestamptz,
  ack_em timestamptz,
  constraint logistica_eventos_unico
    unique (provider, provider_event_id),
  constraint logistica_eventos_provider_valido
    check (provider = lower(btrim(provider)) and length(provider) > 0),
  constraint logistica_eventos_estado_valido
    check (estado in (
      'PENDENTE',
      'PROCESSANDO',
      'ACK'
    )),
  constraint logistica_eventos_claim_valido
    check (
      (estado <> 'PROCESSANDO'
        and claim_id is null
        and claim_instalacao_id is null
        and claim_expira_em is null)
      or
      (estado = 'PROCESSANDO'
        and claim_id is not null
        and claim_instalacao_id is not null
        and claim_expira_em is not null)
    ),
  constraint logistica_eventos_payload_hash_valido
    check (payload_hash ~ '^[0-9a-f]{64}$'),
  constraint logistica_eventos_payload_retido
    check (estado <> 'ACK' or payload is null)
);

create index logistica_eventos_pendentes_idx
  on public.logistica_eventos_central (
    oficina_id,
    estado,
    recebido_em
  )
  where estado in ('PENDENTE', 'PROCESSANDO');

create index logistica_eventos_operacao_idx
  on public.logistica_eventos_central (
    oficina_id,
    provider,
    provider_operation_id
  )
  where provider_operation_id is not null;

create function public.frs_claim_apk_solicitacao(
  p_oficina_id uuid,
  p_instalacao_id uuid,
  p_lease_segundos integer default 90
)
returns public.apk_solicitacoes
language plpgsql
security definer
set search_path = public
as $$
declare
  v_row public.apk_solicitacoes;
  v_claim uuid := gen_random_uuid();
begin
  if p_lease_segundos < 15 or p_lease_segundos > 300 then
    raise exception 'lease inválido';
  end if;

  select *
    into v_row
    from public.apk_solicitacoes
   where oficina_id = p_oficina_id
     and (
       estado = 'PENDENTE'
       or (
         estado = 'PROCESSANDO'
         and claim_expira_em <= now()
       )
     )
   order by criado_em, id
   limit 1
   for update skip locked;

  if not found then
    return null;
  end if;

  update public.apk_solicitacoes
     set estado = 'PROCESSANDO',
         claim_id = v_claim,
         claim_instalacao_id = p_instalacao_id,
         claim_expira_em = now() + make_interval(secs => p_lease_segundos),
         fencing_version = fencing_version + 1,
         atualizado_em = now()
   where id = v_row.id
   returning * into v_row;

  return v_row;
end
$$;

create function public.frs_ack_apk_solicitacao(
  p_solicitacao_id uuid,
  p_oficina_id uuid,
  p_instalacao_id uuid,
  p_claim_id uuid,
  p_fencing_version bigint,
  p_os_id integer
)
returns public.apk_solicitacoes
language plpgsql
security definer
set search_path = public
as $$
declare
  v_row public.apk_solicitacoes;
begin
  update public.apk_solicitacoes
     set estado = 'CONCLUIDA',
         os_id = p_os_id,
         resultado = jsonb_build_object('os_id', p_os_id),
         payload = null,
         claim_id = null,
         claim_instalacao_id = null,
         claim_expira_em = null,
         ack_claim_id = p_claim_id,
         ack_instalacao_id = p_instalacao_id,
         processado_em = now(),
         ack_em = now(),
         atualizado_em = now(),
         erro = null
   where id = p_solicitacao_id
     and oficina_id = p_oficina_id
     and estado = 'PROCESSANDO'
     and claim_instalacao_id = p_instalacao_id
     and claim_id = p_claim_id
     and fencing_version = p_fencing_version
     and claim_expira_em > now()
   returning * into v_row;

  if not found then
    select *
      into v_row
      from public.apk_solicitacoes
     where id = p_solicitacao_id
       and oficina_id = p_oficina_id
       and estado = 'CONCLUIDA'
     and ack_claim_id = p_claim_id
     and ack_instalacao_id = p_instalacao_id
     and fencing_version = p_fencing_version
       and os_id = p_os_id;
    if found then
      return v_row;
    end if;
    raise exception 'claim inválido ou expirado';
  end if;

  return v_row;
end
$$;

create function public.frs_claim_logistica_evento(
  p_oficina_id uuid,
  p_instalacao_id uuid,
  p_lease_segundos integer default 90
)
returns public.logistica_eventos_central
language plpgsql
security definer
set search_path = public
as $$
declare
  v_row public.logistica_eventos_central;
  v_claim uuid := gen_random_uuid();
begin
  if p_lease_segundos < 15 or p_lease_segundos > 300 then
    raise exception 'lease inválido';
  end if;

  select *
    into v_row
    from public.logistica_eventos_central
   where oficina_id = p_oficina_id
     and (
       estado = 'PENDENTE'
       or (
         estado = 'PROCESSANDO'
         and claim_expira_em <= now()
       )
     )
   order by recebido_em, id
   limit 1
   for update skip locked;

  if not found then
    return null;
  end if;

  update public.logistica_eventos_central
     set estado = 'PROCESSANDO',
         claim_id = v_claim,
         claim_instalacao_id = p_instalacao_id,
         claim_expira_em = now() + make_interval(secs => p_lease_segundos),
         fencing_version = fencing_version + 1,
         atualizado_em = now()
   where id = v_row.id
   returning * into v_row;

  return v_row;
end
$$;

create function public.frs_ack_logistica_evento(
  p_evento_id uuid,
  p_oficina_id uuid,
  p_instalacao_id uuid,
  p_claim_id uuid,
  p_fencing_version bigint
)
returns public.logistica_eventos_central
language plpgsql
security definer
set search_path = public
as $$
declare
  v_row public.logistica_eventos_central;
begin
  update public.logistica_eventos_central
     set estado = 'ACK',
         payload = null,
         claim_id = null,
         claim_instalacao_id = null,
         claim_expira_em = null,
         ack_claim_id = p_claim_id,
         ack_instalacao_id = p_instalacao_id,
         processado_em = now(),
         ack_em = now(),
         atualizado_em = now()
   where id = p_evento_id
     and oficina_id = p_oficina_id
     and estado = 'PROCESSANDO'
     and claim_instalacao_id = p_instalacao_id
     and claim_id = p_claim_id
     and fencing_version = p_fencing_version
     and claim_expira_em > now()
   returning * into v_row;

  if not found then
    select *
      into v_row
      from public.logistica_eventos_central
     where id = p_evento_id
       and oficina_id = p_oficina_id
       and estado = 'ACK'
       and ack_claim_id = p_claim_id
       and ack_instalacao_id = p_instalacao_id
       and fencing_version = p_fencing_version;
    if found then
      return v_row;
    end if;
    raise exception 'claim inválido ou expirado';
  end if;

  return v_row;
end
$$;

create function public.frs_fila_atualizado_em()
returns trigger
language plpgsql
as $$
begin
  new.atualizado_em := now();
  return new;
end
$$;

create trigger apk_solicitacoes_atualizado_em
  before update on public.apk_solicitacoes
  for each row execute function public.frs_fila_atualizado_em();

create trigger logistica_eventos_atualizado_em
  before update on public.logistica_eventos_central
  for each row execute function public.frs_fila_atualizado_em();

alter table public.apk_solicitacoes enable row level security;
alter table public.logistica_eventos_central enable row level security;

revoke all on public.apk_solicitacoes from public, anon, authenticated;
revoke all on public.logistica_eventos_central from public, anon, authenticated;
grant select, insert, update, delete
  on public.apk_solicitacoes to service_role;
grant select, insert, update, delete
  on public.logistica_eventos_central to service_role;

revoke all on function public.frs_claim_apk_solicitacao(uuid,uuid,integer)
  from public, anon, authenticated;
revoke all on function public.frs_ack_apk_solicitacao(uuid,uuid,uuid,uuid,bigint,integer)
  from public, anon, authenticated;
revoke all on function public.frs_claim_logistica_evento(uuid,uuid,integer)
  from public, anon, authenticated;
revoke all on function public.frs_ack_logistica_evento(uuid,uuid,uuid,uuid,bigint)
  from public, anon, authenticated;

grant execute on function public.frs_claim_apk_solicitacao(uuid,uuid,integer)
  to service_role;
grant execute on function public.frs_ack_apk_solicitacao(uuid,uuid,uuid,uuid,bigint,integer)
  to service_role;
grant execute on function public.frs_claim_logistica_evento(uuid,uuid,integer)
  to service_role;
grant execute on function public.frs_ack_logistica_evento(uuid,uuid,uuid,uuid,bigint)
  to service_role;

commit;
