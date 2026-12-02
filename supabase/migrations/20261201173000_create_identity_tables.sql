begin;

do $$
declare
  v_usuarios_id_type text;
begin
  if to_regclass('public.oficinas') is not null
     or to_regclass('public.instalacoes') is not null
     or to_regclass('public.dispositivos') is not null
     or to_regclass('public.oficina_usuarios') is not null
     or to_regclass('public.auditoria_central') is not null then
    raise exception
      'Migration 20261201173000 abortada: algum objeto de identidade já existe.';
  end if;

  if to_regclass('public.usuarios') is null then
    raise exception
      'Migration 20261201173000 abortada: public.usuarios não existe.';
  end if;

  select data_type
    into v_usuarios_id_type
    from information_schema.columns
   where table_schema = 'public'
     and table_name = 'usuarios'
     and column_name = 'id';

  if v_usuarios_id_type is distinct from 'uuid' then
    raise exception
      'Migration 20261201173000 exige public.usuarios.id uuid; estrutura remota deve ser conferida.';
  end if;
end
$$;

create extension if not exists pgcrypto;

create table public.oficinas (
  id uuid primary key default gen_random_uuid(),
  nome text not null,
  documento text,
  documento_normalizado text generated always as (
    nullif(regexp_replace(coalesce(documento, ''), '[^0-9]', '', 'g'), '')
  ) stored,
  email text,
  status text not null default 'ATIVA',
  fuso_horario text not null default 'America/Sao_Paulo',
  criado_em timestamptz not null default now(),
  atualizado_em timestamptz not null default now(),
  excluido_em timestamptz,
  constraint oficinas_nome_valido check (
    length(btrim(nome)) between 1 and 200
  ),
  constraint oficinas_documento_valido check (
    documento is null
    or (
      documento = btrim(documento)
      and documento ~ '^[0-9./-]+$'
      and char_length(documento_normalizado) in (11, 14)
    )
  ),
  constraint oficinas_email_valido check (
    email is null
    or (
      email = lower(email)
      and email = btrim(email)
      and char_length(email) <= 254
      and email ~ '^[^[:space:]@]+@[^[:space:]@]+\.[^[:space:]@]+$'
    )
  ),
  constraint oficinas_status_valido check (
    status in ('ATIVA', 'SUSPENSA', 'BLOQUEADA')
  ),
  constraint oficinas_fuso_valido check (
    char_length(fuso_horario) between 3 and 100
    and fuso_horario = btrim(fuso_horario)
  ),
  constraint oficinas_datas_validas check (atualizado_em >= criado_em),
  constraint oficinas_exclusao_valida check (
    excluido_em is null
    or status = 'BLOQUEADA'
  )
);

create unique index oficinas_documento_normalizado_unico_idx
  on public.oficinas (documento_normalizado)
  where documento_normalizado is not null;

create index oficinas_email_idx
  on public.oficinas (email);

create unique index oficinas_email_ativo_unico_idx
  on public.oficinas (email)
  where email is not null and excluido_em is null;

create table public.instalacoes (
  id uuid primary key default gen_random_uuid(),
  oficina_id uuid not null,
  identificador_publico text not null,
  credencial_instalacao_hash text not null,
  apelido text,
  status text not null default 'PENDENTE',
  criado_em timestamptz not null default now(),
  atualizado_em timestamptz not null default now(),
  ultimo_contato_em timestamptz,
  constraint instalacoes_oficina_fk
    foreign key (oficina_id)
    references public.oficinas (id)
    on update restrict
    on delete restrict,
  constraint instalacoes_publico_unico_oficina
    unique (oficina_id, identificador_publico),
  constraint instalacoes_hash_unico
    unique (credencial_instalacao_hash),
  constraint instalacoes_publico_valido check (
    identificador_publico = lower(identificador_publico)
    and identificador_publico = btrim(identificador_publico)
    and char_length(identificador_publico) between 8 and 128
    and identificador_publico ~ '^[a-z0-9][a-z0-9._-]+$'
  ),
  constraint instalacoes_hash_valido check (
    credencial_instalacao_hash ~ '^hmac-sha256:[0-9a-f]{64}$'
  ),
  constraint instalacoes_status_valido check (
    status in ('PENDENTE', 'ATIVA', 'SUSPENSA', 'BLOQUEADA', 'REVOGADA')
  ),
  constraint instalacoes_datas_validas check (
    atualizado_em >= criado_em
    and (ultimo_contato_em is null or ultimo_contato_em >= criado_em)
  )
);

create index instalacoes_oficina_status_idx
  on public.instalacoes (oficina_id, status);

create index instalacoes_contato_idx
  on public.instalacoes (ultimo_contato_em)
  where ultimo_contato_em is not null;

create table public.dispositivos (
  id uuid primary key default gen_random_uuid(),
  instalacao_id uuid not null,
  identificacao_tecnica_hash text not null,
  nome_dispositivo text,
  familia_sessao_id uuid not null default gen_random_uuid(),
  versao_sessao bigint not null default 1,
  status text not null default 'ATIVO',
  primeiro_acesso_em timestamptz not null default now(),
  ultimo_acesso_em timestamptz not null default now(),
  revogado_em timestamptz,
  atualizado_em timestamptz not null default now(),
  constraint dispositivos_instalacao_fk
    foreign key (instalacao_id)
    references public.instalacoes (id)
    on update restrict
    on delete restrict,
  constraint dispositivos_hash_valido check (
    identificacao_tecnica_hash ~ '^hmac-sha256:[0-9a-f]{64}$'
  ),
  constraint dispositivos_status_valido check (
    status in ('ATIVO', 'REVOGADO')
  ),
  constraint dispositivos_sessao_valida check (versao_sessao >= 1),
  constraint dispositivos_revogacao_valida check (
    (status = 'ATIVO' and revogado_em is null)
    or (status = 'REVOGADO' and revogado_em is not null)
  ),
  constraint dispositivos_datas_validas check (
    ultimo_acesso_em >= primeiro_acesso_em
    and atualizado_em >= primeiro_acesso_em
  )
);

create unique index dispositivos_ativo_hash_unico_idx
  on public.dispositivos (instalacao_id, identificacao_tecnica_hash)
  where status = 'ATIVO';

create index dispositivos_instalacao_status_idx
  on public.dispositivos (instalacao_id, status);

create table public.oficina_usuarios (
  id uuid primary key default gen_random_uuid(),
  oficina_id uuid not null
    references public.oficinas (id)
    on update restrict
    on delete restrict,
  usuario_id uuid not null
    references public.usuarios (id)
    on update restrict
    on delete restrict,
  perfil text not null default 'OPERADOR',
  status text not null default 'ATIVO',
  criado_em timestamptz not null default now(),
  revogado_em timestamptz,
  constraint oficina_usuarios_unico unique (oficina_id, usuario_id),
  constraint oficina_usuarios_perfil_valido check (
    perfil in ('ADMIN_OFICINA', 'OPERADOR', 'FINANCEIRO', 'LOGISTICA')
  ),
  constraint oficina_usuarios_status_valido check (
    status in ('ATIVO', 'SUSPENSO', 'REVOGADO')
  ),
  constraint oficina_usuarios_revogacao_valida check (
    (status <> 'REVOGADO' and revogado_em is null)
    or (status = 'REVOGADO' and revogado_em is not null)
  )
);

create index oficina_usuarios_usuario_status_idx
  on public.oficina_usuarios (usuario_id, status);

create table public.auditoria_central (
  id uuid primary key default gen_random_uuid(),
  oficina_id uuid
    references public.oficinas (id)
    on update restrict
    on delete restrict,
  instalacao_id uuid
    references public.instalacoes (id)
    on update restrict
    on delete restrict,
  dispositivo_id uuid
    references public.dispositivos (id)
    on update restrict
    on delete restrict,
  actor text not null,
  acao text not null,
  entidade text not null,
  entidade_id uuid,
  request_id text,
  detalhe jsonb not null default '{}'::jsonb,
  ocorrido_em timestamptz not null default now(),
  constraint auditoria_actor_valido check (length(btrim(actor)) > 0),
  constraint auditoria_acao_valida check (length(btrim(acao)) > 0),
  constraint auditoria_entidade_valida check (length(btrim(entidade)) > 0)
);

create index auditoria_central_oficina_data_idx
  on public.auditoria_central (oficina_id, ocorrido_em desc);

create function public.frs_set_atualizado_em()
returns trigger
language plpgsql
as $$
begin
  new.atualizado_em := now();
  return new;
end
$$;

create function public.frs_proteger_vinculo_instalacao()
returns trigger
language plpgsql
as $$
begin
  if new.oficina_id is distinct from old.oficina_id then
    raise exception 'oficina_id de instalação é imutável'
      using errcode = '42501';
  end if;
  return new;
end
$$;

create function public.frs_proteger_vinculo_dispositivo()
returns trigger
language plpgsql
as $$
begin
  if new.instalacao_id is distinct from old.instalacao_id then
    raise exception 'instalacao_id de dispositivo é imutável'
      using errcode = '42501';
  end if;
  return new;
end
$$;

create trigger oficinas_atualizado_em
  before update on public.oficinas
  for each row execute function public.frs_set_atualizado_em();

create trigger instalacoes_atualizado_em
  before update on public.instalacoes
  for each row execute function public.frs_set_atualizado_em();

create trigger dispositivos_atualizado_em
  before update on public.dispositivos
  for each row execute function public.frs_set_atualizado_em();

create trigger instalacoes_vinculo_imutavel
  before update of oficina_id on public.instalacoes
  for each row execute function public.frs_proteger_vinculo_instalacao();

create trigger dispositivos_vinculo_imutavel
  before update of instalacao_id on public.dispositivos
  for each row execute function public.frs_proteger_vinculo_dispositivo();

create function public.frs_revogar_dispositivo(
  p_dispositivo_id uuid,
  p_actor text,
  p_motivo text default ''
)
returns setof public.dispositivos
language plpgsql
security definer
set search_path = public
as $$
declare
  v_dispositivo public.dispositivos;
begin
  update public.dispositivos
     set status = 'REVOGADO',
         revogado_em = now(),
         familia_sessao_id = gen_random_uuid(),
         versao_sessao = versao_sessao + 1,
         atualizado_em = now()
   where id = p_dispositivo_id
   returning * into v_dispositivo;

  if not found then
    return;
  end if;

  insert into public.auditoria_central (
    oficina_id,
    instalacao_id,
    dispositivo_id,
    actor,
    acao,
    entidade,
    entidade_id,
    detalhe
  )
  select i.oficina_id,
         i.id,
         v_dispositivo.id,
         p_actor,
         'dispositivo_revogado',
         'dispositivos',
         v_dispositivo.id,
         jsonb_build_object('motivo', coalesce(p_motivo, ''))
    from public.instalacoes i
   where i.id = v_dispositivo.instalacao_id;

  return next v_dispositivo;
end
$$;

create function public.frs_revogar_instalacao(
  p_instalacao_id uuid,
  p_actor text,
  p_motivo text default ''
)
returns setof public.instalacoes
language plpgsql
security definer
set search_path = public
as $$
declare
  v_instalacao public.instalacoes;
begin
  update public.instalacoes
     set status = 'REVOGADA',
         atualizado_em = now()
   where id = p_instalacao_id
   returning * into v_instalacao;

  if not found then
    return;
  end if;

  update public.dispositivos
     set status = 'REVOGADO',
         revogado_em = coalesce(revogado_em, now()),
         familia_sessao_id = gen_random_uuid(),
         versao_sessao = versao_sessao + 1,
         atualizado_em = now()
   where instalacao_id = p_instalacao_id
     and status = 'ATIVO';

  insert into public.auditoria_central (
    oficina_id,
    instalacao_id,
    actor,
    acao,
    entidade,
    entidade_id,
    detalhe
  )
  values (
    v_instalacao.oficina_id,
    v_instalacao.id,
    p_actor,
    'instalacao_revogada',
    'instalacoes',
    v_instalacao.id,
    jsonb_build_object('motivo', coalesce(p_motivo, ''))
  );

  return next v_instalacao;
end
$$;

alter table public.oficinas enable row level security;
alter table public.instalacoes enable row level security;
alter table public.dispositivos enable row level security;
alter table public.oficina_usuarios enable row level security;
alter table public.auditoria_central enable row level security;

revoke all on public.oficinas from public, anon, authenticated;
revoke all on public.instalacoes from public, anon, authenticated;
revoke all on public.dispositivos from public, anon, authenticated;
revoke all on public.oficina_usuarios from public, anon, authenticated;
revoke all on public.auditoria_central from public, anon, authenticated;

grant select, insert, update, delete on public.oficinas to service_role;
grant select, insert, update, delete on public.instalacoes to service_role;
grant select, insert, update, delete on public.dispositivos to service_role;
grant select, insert, update, delete on public.oficina_usuarios to service_role;
grant select, insert, update, delete on public.auditoria_central to service_role;
grant execute on function public.frs_revogar_dispositivo(uuid,text,text)
  to service_role;
grant execute on function public.frs_revogar_instalacao(uuid,text,text)
  to service_role;

revoke all on function public.frs_set_atualizado_em()
  from public, anon, authenticated;
revoke all on function public.frs_proteger_vinculo_instalacao()
  from public, anon, authenticated;
revoke all on function public.frs_proteger_vinculo_dispositivo()
  from public, anon, authenticated;
revoke all on function public.frs_revogar_dispositivo(uuid,text,text)
  from public, anon, authenticated;
revoke all on function public.frs_revogar_instalacao(uuid,text,text)
  from public, anon, authenticated;

commit;
