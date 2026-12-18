# -*- coding: utf-8 -*-
"""Persistência de fornecedores e vínculos produto↔fornecedor."""

from __future__ import annotations

from typing import Any

import config
from config import get_logger
from core.i18n import t

logger = get_logger()


# ---------------------------------------------------------------------------
#  CRUD — fornecedores
# ---------------------------------------------------------------------------

def criar_fornecedor(dados: dict[str, Any]) -> int:
    """Insere um fornecedor e retorna o ``id`` gerado."""
    campos = [
        "razao_social", "nome_fantasia", "cnpj_cpf", "contato",
        "telefone", "whatsapp", "email", "endereco", "observacoes",
        "situacao",
    ]
    valores = []
    for c in campos:
        val = dados.get(c, "")
        if c == "cnpj_cpf":
            # Converte string vazia para None para não violar UNIQUE no SQLite
            val = val.strip() if isinstance(val, str) else val
            val = val if val else None
        elif c == "situacao":
            val = val if val else "ativo"
        else:
            val = val if val is not None else ""
        valores.append(val)

    if not valores[0]:
        raise ValueError(t("forn_msg_razao_obrigatoria", default="Razão social é obrigatória."))

    placeholders = ", ".join(["?"] * len(campos))
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            f"INSERT INTO fornecedores ({', '.join(campos)}) VALUES ({placeholders})",
            valores,
        )
        conn.commit()
        return cur.lastrowid


def obter_fornecedor(fornecedor_id: int) -> dict[str, Any] | None:
    """Retorna dicionário com os dados do fornecedor ou ``None``."""
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT * FROM fornecedores WHERE id = ?", (int(fornecedor_id),))
        row = cur.fetchone()
        if not row:
            return None
        colunas = [d[0] for d in cur.description]
        return dict(zip(colunas, row))


def listar_fornecedores(situacao: str | None = None) -> list[dict[str, Any]]:
    """Lista fornecedores, opcionalmente filtrando por situação."""
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        if situacao:
            cur.execute(
                "SELECT * FROM fornecedores WHERE situacao = ? ORDER BY razao_social",
                (situacao,),
            )
        else:
            cur.execute("SELECT * FROM fornecedores ORDER BY razao_social")
        colunas = [d[0] for d in cur.description]
        return [dict(zip(colunas, row)) for row in cur.fetchall()]


def atualizar_fornecedor(fornecedor_id: int, dados: dict[str, Any]) -> None:
    """Atualiza campos de um fornecedor existente."""
    campos_permitidos = [
        "razao_social", "nome_fantasia", "cnpj_cpf", "contato",
        "telefone", "whatsapp", "email", "endereco", "observacoes",
        "situacao",
    ]
    atualizacoes = {}
    for k, v in dados.items():
        if k in campos_permitidos:
            if k == "cnpj_cpf":
                v = v.strip() if isinstance(v, str) else v
                v = v if v else None
            atualizacoes[k] = v
    if not atualizacoes:
        return
    set_clause = ", ".join(f"{k} = ?" for k in atualizacoes)
    valores = list(atualizacoes.values()) + [int(fornecedor_id)]
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(f"UPDATE fornecedores SET {set_clause} WHERE id = ?", valores)
        conn.commit()


def inativar_fornecedor(fornecedor_id: int) -> None:
    """Marca um fornecedor como inativo (não exclui)."""
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "UPDATE fornecedores SET situacao = 'inativo' WHERE id = ?",
            (int(fornecedor_id),),
        )
        conn.commit()


def buscar_fornecedores(termo: str) -> list[dict[str, Any]]:
    """Busca fornecedores por razão social, nome fantasia ou CNPJ/CPF."""
    like = f"%{termo.upper()}%"
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT * FROM fornecedores
            WHERE UPPER(COALESCE(razao_social,'')) LIKE ?
               OR UPPER(COALESCE(nome_fantasia,'')) LIKE ?
               OR UPPER(COALESCE(cnpj_cpf,'')) LIKE ?
            ORDER BY razao_social
            """,
            (like, like, like),
        )
        colunas = [d[0] for d in cur.description]
        return [dict(zip(colunas, row)) for row in cur.fetchall()]


# ---------------------------------------------------------------------------
#  Vínculos produto ↔ fornecedor
# ---------------------------------------------------------------------------

def adicionar_vinculo(
    produto_id: int,
    fornecedor_id: int,
    codigo_catalogo: str = "",
    preco_compra: float = 0.0,
    data_compra: str = "",
    preferencial: int = 0,
) -> None:
    """Cria vínculo produto↔fornecedor. Falha se já existir (PK composta).

    Se ``preferencial`` for 1, limpa a flag dos demais vínculos do mesmo
    produto na mesma transação (exclusividade do preferencial).
    """
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        if int(preferencial):
            cur.execute(
                "UPDATE produto_fornecedor SET preferencial = 0 WHERE produto_id = ?",
                (int(produto_id),),
            )
        cur.execute(
            """
            INSERT INTO produto_fornecedor
                (produto_id, fornecedor_id, codigo_catalogo, preco_compra, data_compra, preferencial)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (int(produto_id), int(fornecedor_id), codigo_catalogo, preco_compra, data_compra, int(preferencial)),
        )
        conn.commit()


def atualizar_vinculo(
    produto_id: int,
    fornecedor_id: int,
    codigo_catalogo: str = "",
    preco_compra: float = 0.0,
    data_compra: str = "",
    preferencial: int = 0,
) -> None:
    """Atualiza os dados de um vínculo existente."""
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        if int(preferencial):
            cur.execute(
                "UPDATE produto_fornecedor SET preferencial = 0 "
                "WHERE produto_id = ? AND fornecedor_id != ?",
                (int(produto_id), int(fornecedor_id)),
            )
        cur.execute(
            """
            UPDATE produto_fornecedor
            SET codigo_catalogo = ?, preco_compra = ?, data_compra = ?, preferencial = ?
            WHERE produto_id = ? AND fornecedor_id = ?
            """,
            (codigo_catalogo, preco_compra, data_compra, int(preferencial),
             int(produto_id), int(fornecedor_id)),
        )
        conn.commit()


def remover_vinculo(produto_id: int, fornecedor_id: int) -> None:
    """Remove o vínculo entre um produto e um fornecedor."""
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "DELETE FROM produto_fornecedor WHERE produto_id = ? AND fornecedor_id = ?",
            (int(produto_id), int(fornecedor_id)),
        )
        conn.commit()


def obter_fornecedores_do_produto(produto_id: int) -> list[dict[str, Any]]:
    """Retorna fornecedores vinculados a um produto, com dados do vínculo."""
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT f.*, pf.codigo_catalogo, pf.preco_compra, pf.data_compra, pf.preferencial
            FROM fornecedores f
            INNER JOIN produto_fornecedor pf ON pf.fornecedor_id = f.id
            WHERE pf.produto_id = ?
            ORDER BY pf.preferencial DESC, f.razao_social
            """,
            (int(produto_id),),
        )
        colunas = [d[0] for d in cur.description]
        return [dict(zip(colunas, row)) for row in cur.fetchall()]


def obter_produtos_do_fornecedor(fornecedor_id: int) -> list[dict[str, Any]]:
    """Retorna produtos vinculados a um fornecedor, com dados do vínculo."""
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT p.id, p.nome, p.preco_custo, p.preco_venda, p.estoque,
                   pf.codigo_catalogo, pf.preco_compra, pf.data_compra, pf.preferencial
            FROM produtos p
            INNER JOIN produto_fornecedor pf ON pf.produto_id = p.id
            WHERE pf.fornecedor_id = ?
            ORDER BY p.nome
            """,
            (int(fornecedor_id),),
        )
        colunas = [d[0] for d in cur.description]
        return [dict(zip(colunas, row)) for row in cur.fetchall()]


def definir_preferencial(produto_id: int, fornecedor_id: int) -> None:
    """Marca um fornecedor como preferencial para o produto. Remove flag dos demais."""
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "UPDATE produto_fornecedor SET preferencial = 0 WHERE produto_id = ?",
            (int(produto_id),),
        )
        cur.execute(
            "UPDATE produto_fornecedor SET preferencial = 1 WHERE produto_id = ? AND fornecedor_id = ?",
            (int(produto_id), int(fornecedor_id)),
        )
        conn.commit()
