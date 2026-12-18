# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import shutil
import sqlite3
from datetime import datetime
from typing import Any


def _tabela_existe(cursor: sqlite3.Cursor, nome_tabela: str) -> bool:
    cursor.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ? LIMIT 1",
        (nome_tabela,),
    )
    return cursor.fetchone() is not None


def _colunas_tabela(cursor: sqlite3.Cursor, nome_tabela: str) -> set[str]:
    if not _tabela_existe(cursor, nome_tabela):
        return set()
    cursor.execute(f"PRAGMA table_info({nome_tabela})")
    return {str(row[1] or "").strip().lower() for row in cursor.fetchall()}


def _pendencias_fiscais_central(cursor: sqlite3.Cursor) -> dict[str, Any]:
    falta_estabelecimentos = not _tabela_existe(cursor, "estabelecimentos_fiscais")
    falta_notas_fiscais = not _tabela_existe(cursor, "notas_fiscais")
    falta_historico_fiscal = not _tabela_existe(cursor, "historico_notas_fiscais")
    return {
        "estabelecimentos_fiscais": falta_estabelecimentos,
        "notas_fiscais": falta_notas_fiscais,
        "historico_notas_fiscais": falta_historico_fiscal,
    }


def criar_backup_seguranca(caminho_banco: str) -> str | None:
    if not caminho_banco or not os.path.exists(caminho_banco):
        return None
    if os.path.getsize(caminho_banco) <= 0:
        return None

    pasta_backup = os.path.join(os.path.dirname(caminho_banco), "backup_seguranca")
    os.makedirs(pasta_backup, exist_ok=True)

    carimbo = datetime.now().strftime("%Y%m%d_%H%M%S")
    destino = os.path.join(pasta_backup, f"oficina_pre_migracao_fiscal_central_{carimbo}.db")
    shutil.copy2(caminho_banco, destino)
    return destino


def _executar_migracao_com_cursor(cursor: sqlite3.Cursor, resultado: dict[str, Any], caminho_banco: str) -> None:
    pendencias = _pendencias_fiscais_central(cursor)
    precisa_migrar = any(pendencias.values())

    if not precisa_migrar:
        return

    resultado["backup"] = criar_backup_seguranca(caminho_banco)

    if pendencias["estabelecimentos_fiscais"]:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS estabelecimentos_fiscais (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                codigo TEXT UNIQUE NOT NULL,
                razao_social TEXT NOT NULL,
                nome_fantasia TEXT,
                cnpj TEXT NOT NULL,
                ie TEXT,
                im TEXT,
                cnae TEXT,
                crt INTEGER DEFAULT 1,
                regime_tributario TEXT,
                endereco_logradouro TEXT,
                endereco_numero TEXT,
                endereco_complemento TEXT,
                endereco_bairro TEXT,
                endereco_cep TEXT,
                endereco_cidade TEXT,
                endereco_uf TEXT,
                endereco_cmun INTEGER,
                telefone TEXT,
                email TEXT,
                certificado_a1_path TEXT,
                certificado_senha_dpapi TEXT,
                ambiente TEXT DEFAULT 'homologacao',
                acbr_path TEXT,
                acbr_storage_path TEXT,
                acbr_ini TEXT,
                acbr_crypt_key TEXT,
                acbr_modo TEXT DEFAULT 'lib',
                acbr_token TEXT,
                modalidade_fiscal TEXT DEFAULT 'nfe',
                nfe_serie INTEGER DEFAULT 1,
                nfe_proximo_numero INTEGER DEFAULT 1,
                nfce_serie INTEGER DEFAULT 1,
                nfce_proximo_numero INTEGER DEFAULT 1,
                nfce_csc_id TEXT,
                nfce_csc_token TEXT,
                nfse_prestador_inscricao_municipal TEXT,
                nfse_codigo_ibge INTEGER,
                nfse_item_lista_servico TEXT,
                nfse_codigo_servico TEXT,
                nfse_aliquota_iss REAL,
                nfse_regime_tributario TEXT,
                nfse_provedor TEXT,
                nfse_homologacao_url TEXT,
                nfse_producao_url TEXT,
                nfse_serie INTEGER DEFAULT 1,
                nfse_proximo_numero INTEGER DEFAULT 1,
                transmissao_homologacao_autorizada INTEGER DEFAULT 0,
                ativo INTEGER DEFAULT 1,
                criado_em TEXT DEFAULT CURRENT_TIMESTAMP,
                atualizado_em TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        resultado["acoes"].append("CREATE TABLE estabelecimentos_fiscais")

    if pendencias["notas_fiscais"]:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS notas_fiscais (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                estabelecimento_id INTEGER NOT NULL,
                tipo_documento TEXT NOT NULL,
                modelo INTEGER NOT NULL,
                serie INTEGER NOT NULL,
                numero INTEGER NOT NULL,
                chave_acesso TEXT,
                data_emissao TEXT NOT NULL,
                data_autorizacao TEXT,
                cliente_nome TEXT,
                cliente_cnpj_cpf TEXT,
                valor_total REAL DEFAULT 0,
                valor_servicos REAL DEFAULT 0,
                valor_produtos REAL DEFAULT 0,
                situacao TEXT DEFAULT 'pendente',
                cstat TEXT,
                xmotivo TEXT,
                nprotocolo TEXT,
                nrec TEXT,
                xml_path TEXT,
                xml_autorizado_path TEXT,
                danfe_path TEXT,
                pdf_path TEXT,
                lote INTEGER DEFAULT 1,
                idempotencia_id TEXT,
                observacao TEXT,
                criado_em TEXT DEFAULT CURRENT_TIMESTAMP,
                atualizado_em TEXT DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (estabelecimento_id) REFERENCES estabelecimentos_fiscais(id)
            )
            """
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_notas_fiscais_estabelecimento ON notas_fiscais(estabelecimento_id)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_notas_fiscais_chave ON notas_fiscais(chave_acesso)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_notas_fiscais_numero_serie ON notas_fiscais(modelo, serie, numero)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_notas_fiscais_data ON notas_fiscais(data_emissao)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_notas_fiscais_situacao ON notas_fiscais(situacao)"
        )
        resultado["acoes"].append("CREATE TABLE notas_fiscais + indices")

    if pendencias["historico_notas_fiscais"]:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS historico_notas_fiscais (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nota_fiscal_id INTEGER NOT NULL,
                acao TEXT NOT NULL,
                detalhe TEXT,
                resposta_bruta TEXT,
                usuario TEXT,
                ip TEXT,
                criado_em TEXT DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (nota_fiscal_id) REFERENCES notas_fiscais(id)
            )
            """
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_historico_nota ON historico_notas_fiscais(nota_fiscal_id)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_historico_data ON historico_notas_fiscais(criado_em)"
        )
        resultado["acoes"].append("CREATE TABLE historico_notas_fiscais + indices")

    if pendencias["estabelecimentos_fiscais"]:
        cursor.execute(
            """
            INSERT OR IGNORE INTO estabelecimentos_fiscais (
                id, codigo, razao_social, cnpj, ambiente, acbr_modo, modalidade_fiscal,
                nfe_serie, nfe_proximo_numero, nfce_serie, nfce_proximo_numero,
                nfse_serie, nfse_proximo_numero, ativo
            ) VALUES (
                1, 'MATRIZ', 'Estabelecimento Principal', '', 'homologacao', 'lib', 'nfe',
                1, 1, 1, 1, 1, 1, 1
            )
            """
        )
        resultado["acoes"].append("INSERT estabelecimento padrão (id=1)")

    resultado["alterado"] = True


def executar_migracao_fiscal_central(caminho_banco: str, conn: sqlite3.Connection | None = None) -> dict[str, Any]:
    resultado = {
        "alterado": False,
        "backup": None,
        "acoes": [],
    }

    if not caminho_banco:
        return resultado

    os.makedirs(os.path.dirname(caminho_banco), exist_ok=True)

    if conn is not None:
        cursor = conn.cursor()
        _executar_migracao_com_cursor(cursor, resultado, caminho_banco)
        conn.commit()
    else:
        with sqlite3.connect(caminho_banco) as conn:
            cursor = conn.cursor()
            _executar_migracao_com_cursor(cursor, resultado, caminho_banco)
            conn.commit()

    return resultado


if __name__ == "__main__":
    import config
    banco = config.CAMINHO_BANCO
    resultado = executar_migracao_fiscal_central(banco)
    print(resultado)