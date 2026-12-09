# -*- coding: utf-8 -*-
"""Database migration for fornecedores module.
Ensures tables `fornecedores` and `produto_fornecedor` exist.
"""

import config
from config import get_logger

logger = get_logger()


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
            conn.commit()
    except Exception as e:
        logger.exception("Failed to ensure fornecedores schema: %s", e)
        raise
