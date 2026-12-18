# -*- coding: utf-8 -*-
"""Resolvedor SEGURO de clientes para o módulo FRS Logística.

Identifica o cadastro de cliente a partir dos dados de uma O.S. sem escolher
silenciosamente um homônimo. A consulta é exclusivamente de leitura (SELECT)
sobre a tabela ``clientes``, com uma única conexão por execução, SQL
parametrizado e carregando apenas os registros relevantes aos critérios
informados. Nunca grava, atualiza, exclui, altera schema ou cria índices.

Retorno explícito (dict):
    {
        "status": "ENCONTRADO" | "AMBIGUO" | "NAO_ENCONTRADO"
                  | "DADOS_INSUFICIENTES" | "ERRO_CONSULTA",
        "cliente": dict | None,      # apenas em ENCONTRADO
        "candidatos": list[dict],    # dados mínimos para seleção manual
        "motivo": str,
    }
"""

from __future__ import annotations

from typing import Any

from config import get_db_connection
from validador_fiscal import somente_digitos

# Status possíveis.
ENCONTRADO = "ENCONTRADO"
AMBIGUO = "AMBIGUO"
NAO_ENCONTRADO = "NAO_ENCONTRADO"
DADOS_INSUFICIENTES = "DADOS_INSUFICIENTES"
ERRO_CONSULTA = "ERRO_CONSULTA"

#: Colunas de clientes usadas na identificação/exibição (conforme schema real).
_CAMPOS_CLIENTE = (
    "id",
    "nome",
    "telefone",
    "cpf_cnpj",
    "cpf_cnpj_normalizado",
    "cep",
    "rua",
    "numero",
    "bairro",
    "cidade",
    "estado",
)


def _normalizar_nome(valor: Any) -> str:
    """Normaliza um nome para comparação: ``strip()`` + ``casefold()``.

    Preserva os acentos (``João`` e ``Joao`` permanecem diferentes) e ignora
    diferenças de maiúsculas/minúsculas de forma Unicode.
    """
    return str(valor or "").strip().casefold()


def _resultado(status: str, motivo: str, cliente: dict | None = None,
               candidatos: list[dict] | None = None) -> dict[str, Any]:
    return {
        "status": status,
        "cliente": cliente,
        "candidatos": list(candidatos or []),
        "motivo": motivo,
    }


def _mascarar_documento(valor: Any) -> str:
    """Mascara o documento, preservando apenas os 2 últimos dígitos."""
    digitos = somente_digitos(valor)
    if not digitos:
        return ""
    return "*" * max(0, len(digitos) - 2) + digitos[-2:]


def _candidato(row: dict[str, Any]) -> dict[str, Any]:
    """Monta um candidato com dados mínimos de seleção (sem dados sensíveis)."""
    doc = row.get("cpf_cnpj_normalizado") or row.get("cpf_cnpj") or ""
    return {
        "id": row.get("id"),
        "nome": str(row.get("nome") or "").strip(),
        "telefone": str(row.get("telefone") or "").strip(),
        "cpf_cnpj": _mascarar_documento(doc),
        "cep": str(row.get("cep") or "").strip(),
        "rua": str(row.get("rua") or "").strip(),
        "numero": str(row.get("numero") or "").strip(),
        "bairro": str(row.get("bairro") or "").strip(),
        "cidade": str(row.get("cidade") or "").strip(),
        "estado": str(row.get("estado") or "").strip(),
    }


def _nome_ok(row: dict[str, Any], nome_key: str) -> bool:
    return _normalizar_nome(row.get("nome")) == nome_key


def _tel_ok(row: dict[str, Any], telefone: str) -> bool:
    return bool(telefone) and somente_digitos(row.get("telefone")) == telefone


def _doc_ok(row: dict[str, Any], documento: str) -> bool:
    bruto = row.get("cpf_cnpj_normalizado") or row.get("cpf_cnpj") or ""
    return bool(documento) and somente_digitos(bruto) == documento


def _dedup_por_id(linhas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Remove duplicidades preservando a ordem, usando o id do cliente."""
    vistos: set[Any] = set()
    saida: list[dict[str, Any]] = []
    for linha in linhas:
        chave = linha.get("id")
        if chave in vistos:
            continue
        vistos.add(chave)
        saida.append(linha)
    return saida


def resolver_cliente_logistica(nome: str = "", telefone: str = "",
                               cpf_cnpj: str = "") -> dict[str, Any]:
    """Identifica o cliente de uma O.S. de forma segura (somente leitura).

    - ``ENCONTRADO``: correspondência única e confiável (documento único, ou
      nome + telefone normalizado coincidentes em exatamente um cadastro, sem
      homônimos nem telefone compartilhado).
    - ``AMBIGUO``: múltiplos candidatos, divergência nome/telefone, homônimos,
      telefone compartilhado, ou apenas nome/telefone isolado.
    - ``NAO_ENCONTRADO``: nenhum candidato (inclui documento informado sem
      correspondência, que encerra a busca).
    - ``DADOS_INSUFICIENTES``: sem nome, telefone ou documento.
    - ``ERRO_CONSULTA``: falha de conexão/consulta (não propaga exceção).
    """
    nome_key = _normalizar_nome(nome)
    telefone_norm = somente_digitos(telefone)
    documento_norm = somente_digitos(cpf_cnpj)

    if not nome_key and not telefone_norm and not documento_norm:
        return _resultado(
            DADOS_INSUFICIENTES,
            "Informe nome, telefone ou CPF/CNPJ para uma busca segura.",
        )

    # Uma única conexão para toda a execução; apenas SELECT.
    try:
        with get_db_connection() as conn:
            # Funções Python registradas na conexão: normalização Unicode do nome
            # (casefold, preserva acentos) e telefone por somente_digitos().
            conn.create_function("normalizar_nome", 1, _normalizar_nome)
            conn.create_function("somente_digitos_sql", 1, somente_digitos)

            cur = conn.cursor()
            cur.execute("PRAGMA table_info(clientes)")
            colunas = {str(row[1]) for row in cur.fetchall()}
            if not colunas:
                return _resultado(ERRO_CONSULTA, "Tabela 'clientes' ausente.")
            selecionar = [c for c in _CAMPOS_CLIENTE if c in colunas]
            sql_select = f"SELECT {', '.join(selecionar)} FROM clientes"

            # 1) Documento (CPF/CNPJ): busca dedicada e conclusiva.
            if documento_norm:
                if "cpf_cnpj_normalizado" in colunas:
                    cur.execute(
                        f"{sql_select} WHERE cpf_cnpj_normalizado = ?",
                        (documento_norm,),
                    )
                    linhas_doc = [dict(zip(selecionar, r)) for r in cur.fetchall()]
                else:
                    cur.execute(
                        f"{sql_select} WHERE COALESCE(cpf_cnpj,'') <> ''"
                    )
                    linhas_doc = [
                        dict(zip(selecionar, r))
                        for r in cur.fetchall()
                        if _doc_ok(dict(zip(selecionar, r)), documento_norm)
                    ]

                if len(linhas_doc) == 1:
                    return _resultado(
                        ENCONTRADO,
                        "Correspondência única por CPF/CNPJ.",
                        cliente=_candidato(linhas_doc[0]),
                        candidatos=[_candidato(linhas_doc[0])],
                    )
                if len(linhas_doc) > 1:
                    return _resultado(
                        AMBIGUO,
                        "Mais de um cadastro com o mesmo CPF/CNPJ.",
                        candidatos=[_candidato(r) for r in linhas_doc],
                    )
                # Documento informado sem correspondência encerra a busca.
                return _resultado(
                    NAO_ENCONTRADO,
                    "Nenhum cadastro com o CPF/CNPJ informado.",
                )

            # 2) Nome e/ou telefone: consulta parametrizada, só relevantes.
            condicoes: list[str] = []
            params: list[Any] = []
            if telefone_norm:
                # Comparação por somente_digitos() idêntico ao da comparação Python.
                condicoes.append("somente_digitos_sql(telefone) = ?")
                params.append(telefone_norm)
            if nome_key:
                # normalizar_nome = strip + casefold (Unicode, preserva acentos);
                # não usa UPPER/LIKE do SQLite e não interpreta % ou _ como curinga.
                condicoes.append("normalizar_nome(nome) = ?")
                params.append(nome_key)

            cur.execute(
                f"{sql_select} WHERE {' OR '.join(condicoes)}",
                params,
            )
            linhas = _dedup_por_id(
                [dict(zip(selecionar, r)) for r in cur.fetchall()]
            )
    except Exception:
        return _resultado(ERRO_CONSULTA, "Falha ao consultar a tabela de clientes.")

    # 3) Nome + telefone normalizado (ambos obrigatórios para ENCONTRADO).
    if nome_key and telefone_norm:
        coincidentes = [
            r for r in linhas
            if _nome_ok(r, nome_key) and _tel_ok(r, telefone_norm)
        ]
        por_tel = [r for r in linhas if _tel_ok(r, telefone_norm)]
        por_nome = [r for r in linhas if _nome_ok(r, nome_key)]

        # ENCONTRADO exige unicidade de nome E de telefone (sem homônimos).
        if len(coincidentes) == 1 and len(por_nome) == 1 and len(por_tel) == 1:
            return _resultado(
                ENCONTRADO,
                "Correspondência única por nome e telefone.",
                cliente=_candidato(coincidentes[0]),
                candidatos=[_candidato(coincidentes[0])],
            )

        # Qualquer ambiguidade: reúne todos os registros por qualquer critério.
        if linhas:
            return _resultado(
                AMBIGUO,
                "Há mais de um cadastro compatível ou nome/telefone divergentes; seleção manual.",
                candidatos=[_candidato(r) for r in linhas],
            )
        return _resultado(NAO_ENCONTRADO, "Nenhum cadastro com nome/telefone informados.")

    # 4) Apenas telefone (sem nome): não confirma identidade.
    if telefone_norm:
        if linhas:
            return _resultado(
                AMBIGUO,
                "Telefone encontrado, mas nome não informado; seleção manual.",
                candidatos=[_candidato(r) for r in linhas],
            )
        return _resultado(NAO_ENCONTRADO, "Nenhum cadastro com o telefone informado.")

    # 5) Apenas nome: nunca resolve automaticamente.
    if linhas:
        return _resultado(
            AMBIGUO,
            "Nome informado sem telefone/documento; seleção manual obrigatória.",
            candidatos=[_candidato(r) for r in linhas],
        )
    return _resultado(NAO_ENCONTRADO, "Nenhum cadastro com o nome informado.")