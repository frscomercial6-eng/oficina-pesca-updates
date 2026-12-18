# -*- coding: utf-8 -*-
"""Database migration for fornecedores module.
Ensures tables `fornecedores` and `produto_fornecedor` exist.
"""

import config
from config import get_logger

logger = get_logger()

_COLUNAS_FORNECEDORES = {
    "razao_social": "TEXT NOT NULL DEFAULT ''",
    "nome_fantasia": "TEXT",
    "cnpj_cpf": "TEXT",
    "contato": "TEXT",
    "telefone": "TEXT",
    "whatsapp": "TEXT",
    "email": "TEXT",
    "endereco": "TEXT",
    "observacoes": "TEXT",
    "situacao": "TEXT NOT NULL DEFAULT 'ativo'",
}

_COLUNAS_PRODUTO_FORNECEDOR = {
    "codigo_catalogo": "TEXT",
    "preco_compra": "REAL",
    "data_compra": "TEXT",
    "preferencial": "INTEGER DEFAULT 0",
}


def _garantir_colunas(cursor, tabela: str, colunas: dict) -> None:
    """Adiciona colunas ausentes a uma tabela preexistente (aditivo/idempotente)."""
    cursor.execute(f"PRAGMA table_info({tabela})")
    existentes = {str(row[1] or "").lower() for row in cursor.fetchall()}
    if not existentes:
        return
    for nome, definicao in colunas.items():
        if nome not in existentes:
            cursor.execute(f"ALTER TABLE {tabela} ADD COLUMN {nome} {definicao}")


def garantir_estrutura_fornecedores() -> None:
    """Create tables if they do not exist. Idempotent."""
    try:
        with config.get_db_connection() as conn:
            cur = conn.cursor()
            # fornecedores table
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS fornecedores (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    razao_social TEXT NOT NULL,
                    nome_fantasia TEXT,
                    cnpj_cpf TEXT UNIQUE,
                    contato TEXT,
                    telefone TEXT,
                    whatsapp TEXT,
                    email TEXT,
                    endereco TEXT,
                    observacoes TEXT,
                    situacao TEXT NOT NULL DEFAULT 'ativo'
                )
                """
            )
            # junction table product-supplier
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS produto_fornecedor (
                    produto_id INTEGER NOT NULL,
                    fornecedor_id INTEGER NOT NULL,
                    codigo_catalogo TEXT,
                    preco_compra REAL,
                    data_compra TEXT,
                    preferencial INTEGER CHECK (preferencial IN (0,1)) DEFAULT 0,
                    PRIMARY KEY (produto_id, fornecedor_id),
                    FOREIGN KEY (produto_id) REFERENCES produtos(id) ON DELETE CASCADE,
                    FOREIGN KEY (fornecedor_id) REFERENCES fornecedores(id) ON DELETE CASCADE
                )
                """
            )
            # Bancos anteriores podem ter as tabelas com menos colunas:
            # completa somente o que faltar, sem alterar dados existentes.
            _garantir_colunas(cur, "fornecedores", _COLUNAS_FORNECEDORES)
            _garantir_colunas(cur, "produto_fornecedor", _COLUNAS_PRODUTO_FORNECEDOR)
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_produto_fornecedor_produto "
                "ON produto_fornecedor (produto_id)"
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_produto_fornecedor_fornecedor "
                "ON produto_fornecedor (fornecedor_id)"
            )
            conn.commit()
    except Exception as e:
        logger.exception("Failed to ensure fornecedores schema: %s", e)
        raise
