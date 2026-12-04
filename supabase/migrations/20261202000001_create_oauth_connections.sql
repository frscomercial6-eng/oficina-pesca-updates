-- Migracao: conexoes OAuth multi-oficina para Melhor Envio e SuperFrete
-- Armazena access_token e refresh_token criptografados por oficina,
-- plus estados de autorizacao OAuth (CSRF protection).
-- Aplicar apenas no projeto Supabase remoto com credenciais do backend.
--
-- ARQUITETURA DE SEGURANCA:
-- - Acesso às tabelas central_oauth_connections e central_oauth_states eh
--   exclusivo do backend, via service_role (SUPABASE_SERVICE_ROLE_KEY).
-- - O APK, o desktop e o navegador nunca recebem a chave service_role.
-- - Nenhuma politica RLS e concedida a public/anon/authenticated.
-- - RLS esta habilitado mas sem políticas para roles nao-admin: apenas
--   service_role (que bypassa RLS) pode ler/gravar tokens.

create table if not exists public.central_oauth_states (
    state text primary key,
    oficina_id text not null,
    provider text not null check (provider in ('melhor_envio', 'superfrete')),
    usado boolean not null default false,
    created_at timestamptz not null default now(),
    expires_at timestamptz not null
);

create index if not exists idx_central_oauth_states_oficina
    on public.central_oauth_states (oficina_id);

create index if not exists idx_central_oauth_states_expires_at
    on public.central_oauth_states (expires_at);

alter table public.central_oauth_states enable row level security;

revoke all on public.central_oauth_states from public, anon, authenticated;

grant select, insert, update, delete on public.central_oauth_states to service_role;

-- Nenhuma política RLS para public/anon/authenticated.
-- Apenas service_role acessa (bypassa RLS).

create table if not exists public.central_oauth_connections (
    id uuid primary key default gen_random_uuid(),
    oficina_id text not null,
    provider text not null check (provider in ('melhor_envio', 'superfrete')),
    access_token_encrypted text not null,
    refresh_token_encrypted text,
    expires_at timestamptz,
    scope text,
    sem_expiracao boolean not null default false,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    status text not null default 'ativo' check (status in ('ativo', 'revogado', 'expirado')),
    unique (oficina_id, provider)
);

-- Nota sobre integridade referencial:
-- oficinas.id eh uuid (migracao 20261201173000_create_identity_tables.sql).
-- central_oauth_connections.oficina_id eh text.
-- Tipos incompatíveis: nao e possivel criar foreign key direta sem alterar
-- o tipo da coluna, o que quebraria dados existentes. O isolamento eh
-- garantido na camada de aplicacao: todas as queries filtram por
-- oficina_id + provider, e a rotas de autorizacao/revogacao verificam que
-- o oficina_id do token JWT confere com o solicitado.

create index if not exists idx_central_oauth_connections_oficina
    on public.central_oauth_connections (oficina_id);

create index if not exists idx_central_oauth_connections_provider
    on public.central_oauth_connections (provider);

create index if not exists idx_central_oauth_connections_expires_at
    on public.central_oauth_connections (expires_at)
    where status = 'ativo';

alter table public.central_oauth_connections enable row level security;

revoke all on public.central_oauth_connections from public, anon, authenticated;

grant select, insert, update, delete on public.central_oauth_connections to service_role;

-- Nenhuma política RLS para public/anon/authenticated.
-- Apenas service_role acessa (bypassa RLS).

create or replace function public.central_oauth_marcar_expirados()
returns void language plpgsql as $$
begin
    update public.central_oauth_connections
    set status = 'expirado'
    where status = 'ativo'
      and sem_expiracao = false
      and expires_at is not null
      and expires_at < now();
end;
$$;

revoke all on function public.central_oauth_marcar_expirados() from public, anon, authenticated;

grant execute on function public.central_oauth_marcar_expirados() to service_role;
