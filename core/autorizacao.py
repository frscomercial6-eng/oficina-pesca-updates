# -*- coding: utf-8 -*-
"""Autorização centralizada por perfil para o Desktop FRS.

Perfis oficiais: ADMIN, OFICINA, VENDEDOR.

ADMIN: acesso completo, incluindo financeiro.
OFICINA: operacional amplo, sem custo/margem/lucro/faturamento.
VENDEDOR: operacional amplo, sem custo/margem/lucro/faturamento.

A autorização deve ser aplicada nas funções de negócio, não apenas na UI.
"""

from __future__ import annotations

PERFIS_VALIDOS = {"ADMIN", "OFICINA", "VENDEDOR", "FINANCEIRO", "LOGISTICA", "DESCONHECIDO", "ADMIN_OFICINA", "OPERADOR"}

PERMISSOES_FINANCEIRAS = {
    "preco_custo",
    "preco_compra",
    "margem",
    "margem_percentual",
    "lucro_bruto",
    "lucro_liquido",
    "lucro_estimado",
    "faturamento_consolidado",
    "contas_pagar",
    "contas_receber",
    "caixa",
    "fluxo_caixa",
    "resultado_financeiro",
    "relatorio_financeiro",
    "indicador_financeiro",
    "informacao_estrategica",
}


class AcessoNegado(PermissionError):
    """Lançada quando um perfil não tem permissão para uma operação."""


def normalizar_role(role: str | None) -> str:
    role_norm = str(role or "").strip().upper()
    if role_norm not in PERFIS_VALIDOS:
        return "DESCONHECIDO"
    return role_norm


def eh_admin(role: str | None) -> bool:
    return normalizar_role(role) == "ADMIN"


def pode_acessar_financeiro(role: str | None) -> bool:
    return eh_admin(role)


def pode_acessar_modulo(role: str | None, modulo: str) -> bool:
    role_norm = normalizar_role(role)
    modulo_norm = str(modulo or "").strip().lower()

    # Perfis desconhecidos ou legados não recebem acesso automático
    if role_norm in {"DESCONHECIDO", "FINANCEIRO", "LOGISTICA", "ADMIN_OFICINA", "OPERADOR"}:
        return False

    if role_norm == "ADMIN":
        return True

    modulos_oficina_vendedor = {
        "clientes",
        "orcamentos",
        "ordens_servico",
        "pdv",
        "vendas",
        "produtos",
        "estoque",
        "logistica",
        "relatorios_operacionais",
        "app_celular",
    }

    if modulo_norm in modulos_oficina_vendedor:
        return True

    modulos_admin_only = {
        "financeiro",
        "caixa",
        "relatorios_financeiros",
        "configuracoes",
        "cadastro_funcionarios",
        "licenciamento",
        "sincronizacao",
        "dados_oficina",
        "atualizacoes",
        "novo_usuario",
        "relatorio_desempenho",
    }

    if modulo_norm in modulos_admin_only:
        return False

    return False


def exigir_admin(role: str | None, acao: str = "") -> None:
    if not eh_admin(role):
        raise AcessoNegado(
            f"Ação '{acao}' requer perfil ADMIN. Perfil atual: {normalizar_role(role)}."
        )


def exigir_permissao_financeira(role: str | None, campo: str = "") -> None:
    if not pode_acessar_financeiro(role):
        raise AcessoNegado(
            f"Acesso a informação financeira '{campo}' requer perfil ADMIN. "
            f"Perfil atual: {normalizar_role(role)}."
        )


def filtrar_campos_financeiros(dados: dict, role: str | None) -> dict:
    """Remove campos financeiros de um dicionário se o role não for ADMIN."""
    if eh_admin(role):
        return dict(dados)
    resultado = {}
    for chave, valor in dados.items():
        if chave.lower() in PERFIS_VALIDOS:
            continue
        if any(fin in chave.lower() for fin in ("custo", "margem", "lucro", "faturamento")):
            continue
        resultado[chave] = valor
    return resultado
