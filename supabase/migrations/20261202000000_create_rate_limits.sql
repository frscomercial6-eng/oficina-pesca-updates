begin;

do $$
begin
  if to_regclass('public.central_rate_limits') is not null then
    raise exception
      'Migration 20261202000000 abortada: public.central_rate_limits já existe.';
  end if;
end
$$;

create table public.central_rate_limits (
  id uuid primary key default gen_random_uuid(),
  key text not null,
  created_at timestamptz not null default now()
);

create index central_rate_limits_key_created_idx
  on public.central_rate_limits (key, created_at);

create index central_rate_limits_created_at_idx
  on public.central_rate_limits (created_at);

alter table public.central_rate_limits enable row level security;

revoke all on public.central_rate_limits from public, anon, authenticated;
grant select, insert on public.central_rate_limits to service_role;

create function public.frs_rate_limit_check(
  p_key text,
  p_window_seconds integer default 60,
  p_max_requests integer default 60
)
returns boolean
language plpgsql
security definer
set search_path = public
as $$
declare
  v_count bigint;
  v_window_start timestamptz;
begin
  if p_window_seconds < 1 then
    return false;
  end if;

  if p_max_requests < 1 then
    return false;
  end if;

  v_window_start := now() - (p_window_seconds || ' seconds')::interval;

  -- Inserir o carimbo desta requisição (atomicidade no nível do banco).
  insert into public.central_rate_limits (key, created_at)
  values (p_key, now());

  -- Contar carimbos dentro da janela deslizante.
  select count(*)
    into v_count
    from public.central_rate_limits
   where key = p_key
     and created_at >= v_window_start;

  return v_count <= p_max_requests;
end
$$;

revoke all on function public.frs_rate_limit_check(text,integer,integer)
  from public, anon, authenticated;
grant execute on function public.frs_rate_limit_check(text,integer,integer)
  to service_role;

-- Função auxiliar para limpeza de registros antigos (executar via job agendado
-- ou manualmente pelo administrador do backend). Não é chamada automaticamente
-- pela aplicação.
create function public.frs_rate_limit_limpar_antigos(
  p_older_than_interval interval default '7 days'
)
returns integer
language plpgsql
security definer
set search_path = public
as $$
declare
  v_removidos integer;
begin
  delete from public.central_rate_limits
   where created_at < now() - p_older_than_interval
  returning id into v_removidos;

  return coalesce(v_removidos, 0);
end
$$;

revoke all on function public.frs_rate_limit_limpar_antigos(interval)
  from public, anon, authenticated;
grant execute on function public.frs_rate_limit_limpar_antigos(interval)
  to service_role;

commit;
