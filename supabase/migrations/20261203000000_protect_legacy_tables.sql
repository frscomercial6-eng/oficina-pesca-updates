-- Migration: 20261203000000_protect_legacy_tables.sql
-- Objetivo: habilitar RLS e revogar acesso direto às tabelas legadas.
-- NÃO cria policies: acesso direto via PostgREST será negado por default.
-- NÃO concede acesso a service_role: tabelas não são usadas pelo backend.
-- Transacional e idempotente.

begin;

-- Verificar existência das tabelas antes de operar
do $$
begin
  if to_regclass('public.usuarios') is null then
    raise exception 'Tabela public.usuarios não existe.';
  end if;
  if to_regclass('public.clientes') is null then
    raise exception 'Tabela public.clientes não existe.';
  end if;
  if to_regclass('public.ordens_servico') is null then
    raise exception 'Tabela public.ordens_servico não existe.';
  end if;
  if to_regclass('public.produtos_servicos') is null then
    raise exception 'Tabela public.produtos_servicos não existe.';
  end if;
end
$$;

-- Habilitar RLS (idempotente)
alter table public.usuarios enable row level security;
alter table public.clientes enable row level security;
alter table public.ordens_servico enable row level security;
alter table public.produtos_servicos enable row level security;

-- Revogar todos os privilégios de PUBLIC, anon e authenticated (tabelas)
revoke all on public.usuarios from public, anon, authenticated;
revoke all on public.clientes from public, anon, authenticated;
revoke all on public.ordens_servico from public, anon, authenticated;
revoke all on public.produtos_servicos from public, anon, authenticated;

-- Revogar privilégios por coluna (defensivo)
revoke all (id, nome, email, senha_hash, perfil, ativo, criado_em)
  on public.usuarios from public, anon, authenticated;
revoke all (id, nome, cpf_cnpj, telefone, email, endereco, ativo, criado_em)
  on public.clientes from public, anon, authenticated;
revoke all (id, numero, cliente_id, status, valor_total, observacoes, criado_em)
  on public.ordens_servico from public, anon, authenticated;
revoke all (id, nome, tipo, valor, ativo, criado_em)
  on public.produtos_servicos from public, anon, authenticated;

-- Revogar acesso a sequências associadas (se existirem)
do $$
declare
  seq_name text;
begin
  for seq_name in
    select c.relname
    from pg_class c
    join pg_namespace n on n.oid = c.relnamespace
    where n.nspname = 'public'
      and c.relkind = 'S'
      and c.relname in (
        'usuarios_id_seq',
        'clientes_id_seq',
        'ordens_servico_id_seq',
        'produtos_servicos_id_seq'
      )
  loop
    execute format('revoke all on sequence public.%I from public, anon, authenticated', seq_name);
  end loop;
end
$$;

-- Nenhuma policy criada: deny-by-default para anon/authenticated.
-- Nenhum grant a service_role: tabelas não acessadas pelo backend.

commit;