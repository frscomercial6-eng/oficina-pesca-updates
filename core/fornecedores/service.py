# -*- coding: utf-8 -*-
"""Regras de negócio para fornecedores."""

from __future__ import annotations

import re
from typing import Any

from config import get_logger
from core.i18n import t

logger = get_logger()


def validar_cnpj_cpf(valor: str) -> tuple[bool, str]:
    """Validação simples de formato de CNPJ ou CPF (somente dígitos e tamanho)."""
    somente_digitos = re.sub(r"\D", "", valor)
    if not somente_digitos:
        return True, ""  # campo opcional — vazio é aceito
    if len(somente_digitos) == 11:
        return True, somente_digitos
    if len(somente_digitos) == 14:
        return True, somente_digitos
    return False, t("forn_msg_cnpj_invalido", default="CNPJ deve ter 14 dígitos e CPF deve ter 11 dígitos.")


def formatar_cnpj_cpf(valor: str) -> str:
    """Formata CNPJ ou CPF para exibição."""
    digitos = re.sub(r"\D", "", valor)
    if len(digitos) == 11:
        return f"{digitos[:3]}.{digitos[3:6]}.{digitos[6:9]}-{digitos[9:]}"
    if len(digitos) == 14:
        return f"{digitos[:2]}.{digitos[2:5]}.{digitos[5:8]}/{digitos[8:12]}-{digitos[12:]}"
    return valor


def validar_dados_fornecedor(dados: dict[str, Any]) -> tuple[bool, str]:
    """Valida dados obrigatórios antes de salvar."""
    razao = str(dados.get("razao_social", "")).strip()
    if not razao:
        return False, t("forn_msg_razao_obrigatoria", default="Razão social é obrigatória.")

    cnpj_cpf = str(dados.get("cnpj_cpf", "")).strip()
    if cnpj_cpf:
        ok, msg = validar_cnpj_cpf(cnpj_cpf)
        if not ok:
            return False, msg

    return True, ""
