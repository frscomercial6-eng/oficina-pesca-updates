# -*- coding: utf-8 -*-
"""Regras de negócio do acompanhamento de abandono por O.S.

Controla, por ORDEM DE SERVIÇO, o acompanhamento de equipamentos não
retirados, com contagem de dias efetivos, prorrogações, notificações
idempotentes e baixa administrativa aos 180 dias efetivos.

Não cria acompanhamento individual por equipamento: um registro por O.S.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import os
import shutil
import uuid

from config import get_db_connection, get_logger
from core.os_repository import registrar_historico_os, obter_status_os

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# Constantes de marcos (dias efetivos)
# ---------------------------------------------------------------------------

MARCO_AVISO_75 = 75
MARCO_ALERTA_90 = 90
MARCO_LEMBRETE_105 = 105
MARCO_AVALIACAO_120 = 120
MARCO_LEMBRETE_135 = 135
MARCO_LEMBRETE_150 = 150
MARCO_LEMBRETE_165 = 165
MARCO_DESTINACAO_180 = 180

MARCO_TIPOS = {
    MARCO_AVISO_75: "AVISO_75",
    MARCO_ALERTA_90: "ALERTA_90",
    MARCO_LEMBRETE_105: "LEMBRETE_105",
    MARCO_AVALIACAO_120: "ALERTA_AVALIACAO_120",
    MARCO_LEMBRETE_135: "LEMBRETE_135",
    MARCO_LEMBRETE_150: "LEMBRETE_150",
    MARCO_LEMBRETE_165: "LEMBRETE_165",
    MARCO_DESTINACAO_180: "PENDENCIA_DESTINACAO_180",
}

ETAPA_PRIMEIRA = "primeira"
ETAPA_SEGUNDA = "segunda"
ETAPA_CONCLUIDA = "concluida"

CUSTODIA_EM_CUSTODIA = "em_custodia"
CUSTODIA_SAIDA_REGISTRADA = "saida_registrada"

PRORROGACAO_ATIVA = "ativa"
PRORROGACAO_VENCIDA = "vencida"
PRORROGACAO_CANCELADA = "cancelada"

MOTIVO_ENCERRAMENTO_REVERTIDO_APROVACAO = "REVERTIDO_APROVACAO"
MOTIVO_CICLO_DESTINACAO_ADMINISTRATIVA = "DESTINACAO_ADMINISTRATIVA"
MOTIVO_CICLO_ENCERRAMENTO_ANTECIPADO = "ENCERRAMENTO_ANTECIPADO_AUTORIZACAO"
ACAO_ABANDONO_REVERTIDO_APROVACAO = "ABANDONO_REVERTIDO_APROVACAO"

NOTIFICACAO_PLANEJADO = "planejado"
NOTIFICACAO_TENTATIVA = "tentativa"
NOTIFICACAO_ENVIADO = "enviado_confirmado"
NOTIFICACAO_FALHA = "falha"


def _obter_anexo_dir() -> str:
    """Retorna o diretório de armazenamento de anexos de abandono, criando-o se necessário."""
    try:
        from config import _obter_diretorio_dados_usuario
        base = _obter_diretorio_dados_usuario()
    except Exception:
        base = os.path.dirname(os.path.abspath(__file__))
    diretorio = os.path.join(base, "anexos_abandono")
    try:
        os.makedirs(diretorio, exist_ok=True)
    except Exception:
        logger.exception("Falha ao criar diretório de anexos de abandono: %s", diretorio)
    return diretorio
NOTIFICACAO_RESPOSTA = "resposta_cliente"


DDL_TABELAS_ACOMPANHAMENTO = (
    """
    CREATE TABLE IF NOT EXISTS acompanhamento_os (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        os_id INTEGER,
        cliente TEXT,
        telefone_cliente_whatsapp TEXT,
        data_entrada_fisica TEXT,
        entrada_exata INTEGER DEFAULT 0,
        data_legada_estimativa TEXT,
        pendente_validacao INTEGER DEFAULT 0,
        dias_efetivos_acumulados REAL DEFAULT 0,
        marco_inicio_ultimo_periodo TEXT,
        etapa TEXT,
        situacao_custodia TEXT,
        data_saida_custodia TEXT,
        data_encerramento_administrativo TEXT,
        motivo_encerramento TEXT,
        destino_decisao TEXT,
        destino_executada INTEGER DEFAULT 0,
        destino_comprovante TEXT,
        caminho_pdf_dossie TEXT,
        config_jurisdicao TEXT,
        usuario_ultima_alteracao TEXT,
        data_ultima_alteracao TEXT,
        origem_ciclo TEXT,
        orcamento_id INTEGER,
        autorizacao_cliente TEXT,
        autorizacao_data_hora TEXT,
        autorizacao_responsavel TEXT,
        autorizacao_conteudo TEXT,
        ciclo_atual_id INTEGER,
        numero_ciclo_atual INTEGER DEFAULT 1
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_acompanhamento_os_os_id ON acompanhamento_os (os_id)",
    """
    CREATE TABLE IF NOT EXISTS acompanhamento_os_ciclo (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        os_id INTEGER,
        acompanhamento_id INTEGER,
        numero_ciclo INTEGER,
        data_inicio TEXT,
        data_encerramento TEXT,
        motivo_encerramento TEXT,
        dias_efetivos_final REAL,
        origem_ciclo TEXT,
        orcamento_id INTEGER,
        destino_decisao TEXT,
        cliente TEXT,
        data_saida_custodia TEXT,
        usuario_ultima_alteracao TEXT,
        data_ultima_alteracao TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_acomp_ciclo_os_id ON acompanhamento_os_ciclo (os_id)",
    "CREATE INDEX IF NOT EXISTS idx_acomp_ciclo_acomp_id ON acompanhamento_os_ciclo (acompanhamento_id)",
    """
    CREATE TABLE IF NOT EXISTS acompanhamento_orcamento (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        orcamento_id INTEGER,
        data_emissao_original TEXT,
        situacao_ciclo TEXT,
        data_aprovacao TEXT,
        data_reprovacao TEXT,
        dias_efetivos_acumulados REAL DEFAULT 0,
        marco_inicio_ultimo_periodo TEXT,
        usuario_ultima_alteracao TEXT,
        data_ultima_alteracao TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_acompanhamento_orcamento_id ON acompanhamento_orcamento (orcamento_id)",
    """
    CREATE TABLE IF NOT EXISTS prorrogacao_os (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        os_id INTEGER,
        contato_data_hora TEXT,
        justificativa TEXT,
        prazo_concedido_dias_corridos INTEGER,
        data_inicio_pausa TEXT,
        data_fim_pausa TEXT,
        data_limite TEXT,
        dias_efetivos_no_inicio_da_pausa REAL,
        responsavel TEXT,
        situacao TEXT,
        ciclo_id INTEGER
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_prorrogacao_os_os_id ON prorrogacao_os (os_id)",
    "CREATE INDEX IF NOT EXISTS idx_prorrogacao_os_ciclo_id ON prorrogacao_os (ciclo_id)",
    """
    CREATE TABLE IF NOT EXISTS notificacao_os (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        os_id INTEGER,
        tipo_evento TEXT,
        canal TEXT,
        destinatario TEXT,
        data_planejada TEXT,
        data_tentativa TEXT,
        resultado TEXT,
        responsavel TEXT,
        resposta_cliente TEXT,
        tentativa_numero INTEGER,
        documento_tipo TEXT,
        periodo_id INTEGER,
        ciclo_id INTEGER
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_notificacao_os_os_id ON notificacao_os (os_id)",
    "CREATE INDEX IF NOT EXISTS idx_notificacao_os_ciclo_id ON notificacao_os (ciclo_id)",
    """
    CREATE TABLE IF NOT EXISTS anexo_abandono (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        os_id INTEGER,
        historico_id INTEGER,
        nome_arquivo TEXT,
        caminho_arquivo TEXT,
        tipo TEXT,
        usuario TEXT,
        data_registro TEXT,
        ciclo_id INTEGER
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_anexo_abandono_os_id ON anexo_abandono (os_id)",
    "CREATE INDEX IF NOT EXISTS idx_anexo_abandono_ciclo_id ON anexo_abandono (ciclo_id)",
    """
    CREATE TABLE IF NOT EXISTS periodo_ausencia_retorno (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        os_id INTEGER,
        marco_dias INTEGER,
        periodo_inicio TEXT,
        periodo_fim TEXT,
        situacao TEXT,
        dias_efetivos_no_inicio REAL,
        usuario TEXT,
        data_ultima_alteracao TEXT,
        ciclo_id INTEGER
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_periodo_ausencia_os_id ON periodo_ausencia_retorno (os_id)",
    "CREATE INDEX IF NOT EXISTS idx_periodo_ausencia_ciclo_id ON periodo_ausencia_retorno (ciclo_id)",
)


def _colunas_tabela_rt(cursor, tabela: str) -> set[str]:
    try:
        cursor.execute(f"PRAGMA table_info({tabela})")
        return {row[1] for row in cursor.fetchall()}
    except Exception:
        return set()


def _garantir_colunas_ciclos(cursor) -> None:
    """Migracoes aditivas das Fases 6P/6R (idempotentes, sem apagar registros).

    Adiciona `motivo_encerramento` (6P), `ciclo_atual_id`/`numero_ciclo_atual`
    em `acompanhamento_os` e `ciclo_id` nas tabelas filhas e em
    `historico_os` quando ausentes. Bancos novos ja recebem tudo via DDL.
    """
    cursor.execute("PRAGMA table_info(acompanhamento_os)")
    colunas = {row[1] for row in cursor.fetchall()}
    if colunas:
        if "motivo_encerramento" not in colunas:
            cursor.execute(
                "ALTER TABLE acompanhamento_os ADD COLUMN motivo_encerramento TEXT"
            )
        if "ciclo_atual_id" not in colunas:
            cursor.execute(
                "ALTER TABLE acompanhamento_os ADD COLUMN ciclo_atual_id INTEGER"
            )
        if "numero_ciclo_atual" not in colunas:
            cursor.execute(
                "ALTER TABLE acompanhamento_os ADD COLUMN numero_ciclo_atual INTEGER DEFAULT 1"
            )
    for tabela in (
        "prorrogacao_os",
        "notificacao_os",
        "anexo_abandono",
        "periodo_ausencia_retorno",
        "historico_os",
    ):
        colunas_filha = _colunas_tabela_rt(cursor, tabela)
        if colunas_filha and "ciclo_id" not in colunas_filha:
            cursor.execute(f"ALTER TABLE {tabela} ADD COLUMN ciclo_id INTEGER")


def _inserir_ciclo_cursor(
    cursor,
    os_id: int,
    acompanhamento_id: int | None,
    numero_ciclo: int,
    data_inicio: str | None,
    origem_ciclo: str | None = None,
    orcamento_id: int | None = None,
    cliente: str | None = None,
    usuario: str | None = None,
    agora_iso: str | None = None,
) -> int:
    """Insere um registro de ciclo em `acompanhamento_os_ciclo` (mesma TX)."""
    cursor.execute(
        """
        INSERT INTO acompanhamento_os_ciclo
        (os_id, acompanhamento_id, numero_ciclo, data_inicio,
         origem_ciclo, orcamento_id, cliente,
         usuario_ultima_alteracao, data_ultima_alteracao)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            int(os_id),
            int(acompanhamento_id) if acompanhamento_id is not None else None,
            int(numero_ciclo),
            data_inicio,
            origem_ciclo,
            int(orcamento_id) if orcamento_id is not None else None,
            cliente,
            usuario,
            agora_iso or data_inicio,
        ),
    )
    return int(cursor.lastrowid or 0)


def _parse_dt_local(valor: str | None) -> datetime | None:
    """Converte ISO/`YYYY-MM-DD HH:MM:SS` para datetime tz-aware local."""
    if not valor:
        return None
    try:
        dt = datetime.fromisoformat(str(valor).strip())
    except Exception:
        return None
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt


def _backfill_ciclos_cursor(cursor, os_id: int | None = None) -> None:
    """Backfill idempotente (Fase 6R): um ciclo legado por acompanhamento.

    - Cria o registro de ciclo (numero 1, ou `numero_ciclo_atual` existente)
      para cada `acompanhamento_os` ainda sem `ciclo_atual_id`, preservando
      estado atual (encerramento/motivo/dias/destino) como snapshot inicial.
    - Vincula registros filhos com `ciclo_id` NULL ao ciclo atual da O.S.
    - Vincula eventos de `historico_os` sem ciclo pela janela temporal.
    Nunca apaga nem sobrescreve registros existentes.
    """
    if "ciclo_atual_id" not in _colunas_tabela_rt(cursor, "acompanhamento_os"):
        return
    if os_id is not None:
        cursor.execute(
            """
            SELECT id, os_id, data_entrada_fisica, data_encerramento_administrativo,
                   motivo_encerramento, dias_efetivos_acumulados, origem_ciclo,
                   orcamento_id, destino_decisao, cliente, data_saida_custodia,
                   COALESCE(numero_ciclo_atual, 1), data_ultima_alteracao
            FROM acompanhamento_os
            WHERE os_id = ? AND ciclo_atual_id IS NULL
            """,
            (int(os_id),),
        )
    else:
        cursor.execute(
            """
            SELECT id, os_id, data_entrada_fisica, data_encerramento_administrativo,
                   motivo_encerramento, dias_efetivos_acumulados, origem_ciclo,
                   orcamento_id, destino_decisao, cliente, data_saida_custodia,
                   COALESCE(numero_ciclo_atual, 1), data_ultima_alteracao
            FROM acompanhamento_os
            WHERE ciclo_atual_id IS NULL
            """
        )
    for row in cursor.fetchall():
        (acomp_id, row_os_id, data_entrada, data_enc, motivo, dias_acum,
         origem, orc_id, destino, cliente, data_saida, numero, _ult_alt) = row
        if row_os_id is None:
            continue
        ciclo_id = _inserir_ciclo_cursor(
            cursor,
            int(row_os_id),
            int(acomp_id) if acomp_id is not None else None,
            int(numero or 1),
            data_entrada,
            origem_ciclo=origem,
            orcamento_id=orc_id,
            cliente=cliente,
            agora_iso=data_entrada,
        )
        cursor.execute(
            """
            UPDATE acompanhamento_os_ciclo
            SET data_encerramento = ?, motivo_encerramento = ?,
                dias_efetivos_final = ?, destino_decisao = ?,
                data_saida_custodia = ?
            WHERE id = ?
            """,
            (
                data_enc,
                motivo,
                float(dias_acum or 0) if data_enc is not None else None,
                destino,
                data_saida,
                ciclo_id,
            ),
        )
        cursor.execute(
            """
            UPDATE acompanhamento_os
            SET ciclo_atual_id = ?, numero_ciclo_atual = ?
            WHERE id = ?
            """,
            (ciclo_id, int(numero or 1), int(acomp_id)),
        )

    # Registros filhos legados (ciclo_id NULL) passam ao ciclo atual da O.S.
    # (UPDATE apenas quando ha pendentes, para nao abrir TX implicita em leituras).
    for tabela in (
        "prorrogacao_os",
        "notificacao_os",
        "anexo_abandono",
        "periodo_ausencia_retorno",
    ):
        if "ciclo_id" not in _colunas_tabela_rt(cursor, tabela):
            continue
        if os_id is not None:
            cursor.execute(
                f"""
                SELECT 1 FROM {tabela} t
                WHERE t.ciclo_id IS NULL AND t.os_id = ?
                  AND EXISTS (
                    SELECT 1 FROM acompanhamento_os a2
                    WHERE a2.os_id = t.os_id AND a2.ciclo_atual_id IS NOT NULL
                  ) LIMIT 1
                """,
                (int(os_id),),
            )
            if not cursor.fetchone():
                continue
            cursor.execute(
                f"""
                UPDATE {tabela} SET ciclo_id = (
                    SELECT a.ciclo_atual_id FROM acompanhamento_os a
                    WHERE a.os_id = {tabela}.os_id
                )
                WHERE ciclo_id IS NULL AND os_id = ?
                  AND EXISTS (
                    SELECT 1 FROM acompanhamento_os a2
                    WHERE a2.os_id = {tabela}.os_id AND a2.ciclo_atual_id IS NOT NULL
                  )
                """,
                (int(os_id),),
            )
        else:
            cursor.execute(
                f"""
                SELECT 1 FROM {tabela} t
                WHERE t.ciclo_id IS NULL
                  AND EXISTS (
                    SELECT 1 FROM acompanhamento_os a2
                    WHERE a2.os_id = t.os_id AND a2.ciclo_atual_id IS NOT NULL
                  ) LIMIT 1
                """
            )
            if not cursor.fetchone():
                continue
            cursor.execute(
                f"""
                UPDATE {tabela} SET ciclo_id = (
                    SELECT a.ciclo_atual_id FROM acompanhamento_os a
                    WHERE a.os_id = {tabela}.os_id
                )
                WHERE ciclo_id IS NULL
                  AND EXISTS (
                    SELECT 1 FROM acompanhamento_os a2
                    WHERE a2.os_id = {tabela}.os_id AND a2.ciclo_atual_id IS NOT NULL
                  )
                """
            )

    # Eventos de historico sem ciclo: janela [inicio, encerramento] do ciclo.
    # Fase 6T: ordena ciclos por data_inicio DESC para que o mais recente prevaleça
    # em fronteiras compartilhadas (encerramento == inicio do próximo).
    if "ciclo_id" in _colunas_tabela_rt(cursor, "historico_os"):
        if os_id is not None:
            cursor.execute(
                "SELECT id, os_id, data_hora FROM historico_os "
                "WHERE ciclo_id IS NULL AND os_id = ?",
                (int(os_id),),
            )
        else:
            cursor.execute(
                "SELECT id, os_id, data_hora FROM historico_os WHERE ciclo_id IS NULL"
            )
        eventos_sem_ciclo = cursor.fetchall()
        if eventos_sem_ciclo:
            cursor.execute(
                """
                SELECT id, os_id, data_inicio, data_encerramento
                FROM acompanhamento_os_ciclo
                ORDER BY os_id, data_inicio DESC, numero_ciclo DESC, id DESC
                """
            )
            ciclos_por_os: dict[int, list[tuple[int, datetime | None, datetime | None]]] = {}
            for cid, c_os, c_ini, c_fim in cursor.fetchall():
                if c_os is None:
                    continue
                ciclos_por_os.setdefault(int(c_os), []).append(
                    (
                        int(cid),
                        _parse_dt_local(c_ini),
                        _parse_dt_local(c_fim),
                    )
                )
            for evento_id, ev_os, ev_data in eventos_sem_ciclo:
                if ev_os is None:
                    continue
                instante = _parse_dt_local(ev_data)
                if instante is None:
                    continue
                for cid, c_ini, c_fim in ciclos_por_os.get(int(ev_os), []):
                    if c_ini is not None and instante < c_ini:
                        continue
                    if c_fim is not None and instante > c_fim:
                        continue
                    cursor.execute(
                        "UPDATE historico_os SET ciclo_id = ? WHERE id = ?",
                        (cid, int(evento_id)),
                    )
                    break


def _garantir_migracao_ciclos(cursor, os_id: int | None = None) -> None:
    """Garante DDL + colunas de ciclo (6R) e backfill, tudo na TX do cursor."""
    for ddl in DDL_TABELAS_ACOMPANHAMENTO:
        if "CREATE TABLE" in ddl.upper():
            cursor.execute(ddl)
    _garantir_colunas_ciclos(cursor)
    for ddl in DDL_TABELAS_ACOMPANHAMENTO:
        if "CREATE TABLE" not in ddl.upper():
            cursor.execute(ddl)
    _backfill_ciclos_cursor(cursor, os_id=os_id)


def _garantir_coluna_motivo_encerramento(cursor) -> None:
    """Migracao aditiva (Fase 6P): coluna de identificacao do encerramento.

    Mantida por compatibilidade; delega para a migracao completa de ciclos.
    """
    _garantir_colunas_ciclos(cursor)


def _ciclo_atual_id_cursor(cursor, os_id: int) -> int | None:
    """Id do ciclo atual da O.S., criando o backfill legado se necessario."""
    _garantir_migracao_ciclos(cursor, os_id=int(os_id))
    cursor.execute(
        "SELECT ciclo_atual_id FROM acompanhamento_os WHERE os_id = ?",
        (int(os_id),),
    )
    row = cursor.fetchone()
    if not row or row[0] is None:
        return None
    return int(row[0])


def _numero_ciclo_atual_cursor(cursor, os_id: int, ciclo_id: int | None = None) -> int:
    """Numero do ciclo atual (1 quando nao ha acompanhamento/ciclo)."""
    try:
        if ciclo_id is not None:
            cursor.execute(
                "SELECT numero_ciclo FROM acompanhamento_os_ciclo WHERE id = ?",
                (int(ciclo_id),),
            )
            row = cursor.fetchone()
            if row and row[0] is not None:
                return int(row[0])
        cursor.execute(
            "SELECT COALESCE(numero_ciclo_atual, 1) FROM acompanhamento_os WHERE os_id = ?",
            (int(os_id),),
        )
        row = cursor.fetchone()
        if row and row[0] is not None:
            return int(row[0])
    except Exception:
        logger.exception("Falha ao obter numero do ciclo da O.S. %s.", os_id)
    return 1


def _ciclo_ocorrido_no_ciclo_atual(cursor, os_id: int, ciclo_id: int | None) -> bool:
    """True quando o registro pode pertencer ao ciclo atual (legado incluso)."""
    if ciclo_id is None:
        return True
    atual = _ciclo_atual_id_cursor(cursor, int(os_id))
    if atual is None:
        return True
    return int(ciclo_id) == atual


def _fechar_ciclo_atual_cursor(
    cursor,
    os_id: int,
    ciclo_id: int | None,
    agora_iso: str,
    motivo: str | None,
    dias_final: float | None = None,
    destino_decisao: str | None = None,
    usuario: str | None = None,
) -> None:
    """Registra o encerramento do ciclo atual (idempotente, nao sobrescreve)."""
    if ciclo_id is None:
        return
    cursor.execute(
        """
        UPDATE acompanhamento_os_ciclo
        SET data_encerramento = ?,
            motivo_encerramento = COALESCE(motivo_encerramento, ?),
            dias_efetivos_final = COALESCE(?, dias_efetivos_final),
            destino_decisao = COALESCE(?, destino_decisao),
            usuario_ultima_alteracao = COALESCE(?, usuario_ultima_alteracao),
            data_ultima_alteracao = ?
        WHERE id = ? AND data_encerramento IS NULL
        """,
        (agora_iso, motivo, dias_final, destino_decisao, usuario, agora_iso, int(ciclo_id)),
    )


def garantir_tabelas_acompanhamento(cursor=None) -> None:
    """Cria as tabelas do acompanhamento de abandono se ausentes (aditivo).

    Usa apenas ``cursor.execute`` (nunca ``executescript``) para nao
    commitar transacoes do chamador quando um cursor e fornecido.
    Inclui a migracao aditiva/idempotente de ciclos da Fase 6R.
    """
    owns_connection = cursor is None
    if owns_connection:
        with get_db_connection() as conn:
            cur = conn.cursor()
            _garantir_migracao_ciclos(cur)
            conn.commit()
    else:
        _garantir_migracao_ciclos(cursor)


def _agora() -> datetime:
    """Instante atual com fuso horário local do sistema."""
    return datetime.now().astimezone()


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def _parse_iso(valor: str | None) -> datetime | None:
    if not valor:
        return None
    try:
        dt = datetime.fromisoformat(str(valor))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZoneInfo("UTC"))
        return dt
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Acesso ao acompanhamento
# ---------------------------------------------------------------------------


def obter_acompanhamento_os(os_id: int) -> dict[str, Any] | None:
    """Retorna o acompanhamento de uma O.S. ou None se não existir."""
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            try:
                _garantir_migracao_ciclos(cursor, os_id=int(os_id))
                _retomar_prorrogacoes_vencidas_cursor(cursor, int(os_id))
                conn.commit()
            except Exception:
                try:
                    conn.rollback()
                except Exception:
                    pass
            cursor.execute(
                """
                SELECT id, os_id, cliente, telefone_cliente_whatsapp,
                       data_entrada_fisica, entrada_exata,
                       data_legada_estimativa, pendente_validacao,
                       dias_efetivos_acumulados, marco_inicio_ultimo_periodo,
                       etapa, situacao_custodia, data_saida_custodia,
                       data_encerramento_administrativo, motivo_encerramento,
                       destino_decisao,
                       destino_executada, caminho_pdf_dossie,
                       config_jurisdicao, usuario_ultima_alteracao,
                       data_ultima_alteracao, origem_ciclo, orcamento_id,
                       ciclo_atual_id, numero_ciclo_atual
                FROM acompanhamento_os
                WHERE os_id = ?
                """,
                (int(os_id),),
            )
            row = cursor.fetchone()
            if not row:
                return None
            colunas = [d[0] for d in cursor.description]
            resultado = dict(zip(colunas, row))
            if resultado.get("numero_ciclo_atual") is None:
                resultado["numero_ciclo_atual"] = 1
            return resultado
    except Exception:
        logger.exception("Falha ao obter acompanhamento da O.S. %s.", os_id)
        return None


def existe_acompanhamento_os(os_id: int) -> bool:
    return obter_acompanhamento_os(os_id) is not None


# ---------------------------------------------------------------------------
# Contagem de dias efetivos
# ---------------------------------------------------------------------------


def _ciclo_id_para_instante_cursor(cursor, os_id: int, instante: datetime) -> int | None:
    """Ciclo cuja janela contem o instante; na falta, o ciclo atual."""
    atual = _ciclo_atual_id_cursor(cursor, int(os_id))
    try:
        cursor.execute(
            """
            SELECT id, data_inicio, data_encerramento
            FROM acompanhamento_os_ciclo WHERE os_id = ?
            ORDER BY numero_ciclo ASC, id ASC
            """,
            (int(os_id),),
        )
        linhas = cursor.fetchall()
    except Exception:
        return atual
    for cid, c_ini, c_fim in linhas:
        inicio = _parse_dt_local(c_ini)
        fim = _parse_dt_local(c_fim)
        if inicio is not None and instante < inicio:
            continue
        if fim is not None and instante > fim:
            continue
        return int(cid)
    return atual


def _prorrogacao_pausa_ativa(cursor, os_id: int, agora: datetime, ciclo_id: int | None = None) -> dict[str, Any] | None:
    """Retorna a prorrogacao em pausa ativa que cobre o instante agora.

    Fase 6R: apenas prorrogacoes do ciclo informado (ou do ciclo atual)
    sao consideradas; registros legados com `ciclo_id` NULL sao incluidos.
    """
    try:
        if ciclo_id is None:
            ciclo_id = _ciclo_atual_id_cursor(cursor, int(os_id))
        if ciclo_id is not None:
            cursor.execute(
                """
                SELECT id, data_inicio_pausa, data_fim_pausa,
                       dias_efetivos_no_inicio_da_pausa, situacao, ciclo_id
                FROM prorrogacao_os
                WHERE os_id = ? AND (ciclo_id = ? OR ciclo_id IS NULL)
                  AND UPPER(situacao) = UPPER(?)
                ORDER BY id DESC
                """,
                (int(os_id), int(ciclo_id), PRORROGACAO_ATIVA),
            )
        else:
            cursor.execute(
                """
                SELECT id, data_inicio_pausa, data_fim_pausa,
                       dias_efetivos_no_inicio_da_pausa, situacao, ciclo_id
                FROM prorrogacao_os
                WHERE os_id = ? AND UPPER(situacao) = UPPER(?)
                ORDER BY id DESC
                """,
                (int(os_id), PRORROGACAO_ATIVA),
            )
        for row in cursor.fetchall():
            inicio = _parse_iso(row[1])
            fim = _parse_iso(row[2])
            if inicio and fim and inicio <= agora <= fim:
                return {
                    "id": row[0],
                    "data_inicio_pausa": inicio,
                    "data_fim_pausa": fim,
                    "dias_efetivos_no_inicio_da_pausa": int(row[3] or 0),
                    "situacao": row[4],
                    "ciclo_id": row[5],
                }
        return None
    except Exception:
        logger.exception("Falha ao verificar prorrogação ativa da O.S. %s.", os_id)
        return None


def _retomar_prorrogacoes_vencidas_cursor(cursor, os_id: int, agora: datetime | None = None, usuario: str = "SISTEMA") -> int:
    """Retoma automaticamente prorrogações vencidas de uma O.S. no cursor dado.

    Para cada prorrogação ainda 'ativa' com `data_fim_pausa <= agora`, encerra
    como vencida e define `marco_inicio_ultimo_periodo = data_fim_pausa`
    (nunca o instante atual da leitura), preservando os dias corridos entre
    o fim da pausa e a retomada. Idempotente: após encerrada, a prorrogação
    sai da condição 'ativa', então chamadas repetidas não duplicam nada.
    Participa da transação do cursor (sem commit próprio).
    """
    agora = agora or _agora()
    try:
        ciclo_id_atual = _ciclo_atual_id_cursor(cursor, int(os_id))
        if ciclo_id_atual is not None:
            cursor.execute(
                """
                SELECT id, data_fim_pausa FROM prorrogacao_os
                WHERE os_id = ? AND (ciclo_id = ? OR ciclo_id IS NULL)
                  AND UPPER(COALESCE(situacao, '')) = UPPER(?)
                ORDER BY id
                """,
                (int(os_id), int(ciclo_id_atual), PRORROGACAO_ATIVA),
            )
        else:
            cursor.execute(
                """
                SELECT id, data_fim_pausa FROM prorrogacao_os
                WHERE os_id = ? AND UPPER(COALESCE(situacao, '')) = UPPER(?)
                ORDER BY id
                """,
                (int(os_id), PRORROGACAO_ATIVA),
            )
        pendentes = cursor.fetchall()
    except Exception:
        logger.exception("Falha ao verificar prorrogações vencidas da O.S. %s.", os_id)
        return 0

    retomadas = 0
    for prorrogacao_id, fim_bruto in pendentes:
        fim_pausa = _parse_iso(fim_bruto) if fim_bruto else None
        if fim_pausa is None or fim_pausa > agora:
            continue
        try:
            if _executar_encerrar_prorrogacao(
                cursor,
                int(prorrogacao_id),
                PRORROGACAO_VENCIDA,
                str(usuario or "SISTEMA"),
                agora,
                marco_retomada=fim_pausa,
            ):
                retomadas += 1
        except Exception:
            logger.exception(
                "Falha ao retomar contagem da prorrogação %s da O.S. %s.", prorrogacao_id, os_id
            )
    return retomadas


def calcular_dias_efetivos(os_id: int) -> float:
    """Calcula os dias efetivos acumulados até o instante atual.

    Pausas por prorrogação são descontadas. Quando uma prorrogação está ativa,
    a contagem fica travada no valor acumulado até o início da pausa.
    Prorrogação vencida é retomada automaticamente em `data_fim_pausa`
    (materializada nesta chamada, de forma idempotente) antes do cálculo.
    """
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            try:
                _retomar_prorrogacoes_vencidas_cursor(cursor, int(os_id))
                valor = _calcular_dias_efetivos_cursor(cursor, int(os_id))
                conn.commit()
                return valor
            except Exception:
                try:
                    conn.rollback()
                except Exception:
                    pass
                raise
    except Exception:
        logger.exception("Falha ao calcular dias efetivos da O.S. %s.", os_id)
        return 0.0


def calcular_dias_efetivos_em(os_id: int, instante: datetime) -> float:
    """Dias efetivos em um instante específico do passado (para marcos históricos)."""
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT dias_efetivos_acumulados, marco_inicio_ultimo_periodo
                FROM acompanhamento_os WHERE os_id = ?
                """,
                (int(os_id),),
            )
            row = cursor.fetchone()
            if not row:
                return 0.0
            acumulado = float(row[0] or 0)
            marco = _parse_iso(row[1])

            pausa = _prorrogacao_pausa_ativa(
                cursor, os_id, instante,
                ciclo_id=_ciclo_id_para_instante_cursor(cursor, int(os_id), instante),
            )
            if pausa is not None:
                return float(pausa["dias_efetivos_no_inicio_da_pausa"])

            if marco is None:
                # Pausa vencida ainda não materializada: retoma em data_fim_pausa.
                try:
                    _ciclo_hist = _ciclo_id_para_instante_cursor(cursor, int(os_id), instante)
                    if _ciclo_hist is not None:
                        cursor.execute(
                            """
                            SELECT data_fim_pausa, dias_efetivos_no_inicio_da_pausa
                            FROM prorrogacao_os
                            WHERE os_id = ? AND (ciclo_id = ? OR ciclo_id IS NULL)
                            ORDER BY id
                            """,
                            (int(os_id), int(_ciclo_hist)),
                        )
                    else:
                        cursor.execute(
                            """
                            SELECT data_fim_pausa, dias_efetivos_no_inicio_da_pausa
                            FROM prorrogacao_os WHERE os_id = ?
                            ORDER BY id
                            """,
                            (int(os_id),),
                        )
                    _candidata = None
                    for _fim_bruto, _dias_ini in cursor.fetchall():
                        _fim = _parse_iso(_fim_bruto) if _fim_bruto else None
                        if _fim is not None and _fim <= instante:
                            if _candidata is None or _fim > _candidata[0]:
                                _candidata = (_fim, float(_dias_ini or 0))
                    if _candidata is not None:
                        return _candidata[1] + (instante - _candidata[0]).total_seconds() / 86400.0
                except Exception:
                    logger.exception("Falha ao derivar retomada histórica da O.S. %s.", os_id)
                return acumulado

            if instante < marco:
                return acumulado
            segundos = (instante - marco).total_seconds()
            if segundos < 0:
                segundos = 0
            return acumulado + segundos / 86400.0
    except Exception:
        logger.exception("Falha ao calcular dias efetivos da O.S. %s em instante.", os_id)
        return 0.0


def _calcular_dias_efetivos_cursor(cursor, os_id: int, agora: datetime | None = None) -> float:
    """Dias efetivos usando exclusivamente o cursor informado (mesma TX)."""
    agora = agora or _agora()
    _retomar_prorrogacoes_vencidas_cursor(cursor, int(os_id), agora=agora)
    cursor.execute(
        """
        SELECT dias_efetivos_acumulados, marco_inicio_ultimo_periodo
        FROM acompanhamento_os WHERE os_id = ?
        """,
        (int(os_id),),
    )
    row = cursor.fetchone()
    if not row:
        return 0.0
    acumulado = float(row[0] or 0)
    marco = _parse_iso(row[1]) if row[1] else None

    pausa = _prorrogacao_pausa_ativa(cursor, int(os_id), agora)
    if pausa is not None:
        return float(pausa["dias_efetivos_no_inicio_da_pausa"] or 0)

    if marco is None:
        return acumulado
    segundos = (agora - marco).total_seconds()
    if segundos < 0:
        segundos = 0
    return acumulado + segundos / 86400.0


# ---------------------------------------------------------------------------
# Criação de acompanhamento (entrada física)
# ---------------------------------------------------------------------------


def criar_acompanhamento_os(
    os_id: int,
    cliente: str,
    telefone: str,
    data_entrada_fisica: str | None = None,
    entrada_exata: int = 0,
    data_legada_estimativa: str | None = None,
    pendente_validacao: int = 1,
    usuario: str | None = None,
    configuracao_jurisdicao: str | None = None,
    origem_ciclo: str | None = None,
    orcamento_id: int | None = None,
    documento_tipo: str | None = None,
    cursor=None,
) -> int | None:
    """Cria o acompanhamento de uma O.S. na entrada física.

    Retorna o id do acompanhamento criado ou None se já existir.

    `origem_ciclo` classifica a origem do acompanhamento
    ('OS_FINALIZADA', 'ORCAMENTO_REPROVADO' ou NULL legado).
    `orcamento_id` vincula ao orçamento de origem, quando aplicável.
    `documento_tipo` classifica o evento de entrada física
    ('OS', 'ORCAMENTO' ou NULL legado).

    Quando `cursor` é fornecido, utiliza a conexão do chamador e não realiza
    commit nem fecha a conexão (a transação é gerenciada pelo orquestrador).
    Quando chamado sem cursor, preserva o comportamento autônomo atual.
    """
    if cursor is None and existe_acompanhamento_os(os_id):
        return None

    agora = _agora()
    entrada = data_entrada_fisica or _iso(agora)

    owns_connection = cursor is None
    if owns_connection:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            try:
                acompanhamento_id = _executar_criar_acompanhamento(
                    cursor,
                    os_id,
                    cliente,
                    telefone,
                    entrada,
                    entrada_exata,
                    data_legada_estimativa,
                    pendente_validacao,
                    configuracao_jurisdicao,
                    usuario,
                    agora,
                    origem_ciclo,
                    orcamento_id,
                    documento_tipo,
                )
                conn.commit()
                return acompanhamento_id
            except Exception:
                logger.exception("Falha ao criar acompanhamento da O.S. %s.", os_id)
                raise
    else:
        return _executar_criar_acompanhamento(
            cursor,
            os_id,
            cliente,
            telefone,
            entrada,
            entrada_exata,
            data_legada_estimativa,
            pendente_validacao,
            configuracao_jurisdicao,
            usuario,
            agora,
            origem_ciclo,
            orcamento_id,
            documento_tipo,
        )


def _executar_criar_acompanhamento(
    cursor,
    os_id: int,
    cliente: str,
    telefone: str,
    entrada: str,
    entrada_exata: int,
    data_legada_estimativa: str | None,
    pendente_validacao: int,
    configuracao_jurisdicao: str | None,
    usuario: str | None,
    agora,
    origem_ciclo: str | None = None,
    orcamento_id: int | None = None,
    documento_tipo: str | None = None,
) -> int | None:
    """Corpo da criação de acompanhamento executado sobre um cursor existente."""
    _garantir_migracao_ciclos(cursor, os_id=int(os_id))
    cursor.execute(
        "SELECT id, motivo_encerramento, situacao_custodia, ciclo_atual_id, "
        "COALESCE(numero_ciclo_atual, 1) "
        "FROM acompanhamento_os WHERE os_id = ?",
        (int(os_id),),
    )
    _existente = cursor.fetchone()
    if _existente:
        if (
            str(_existente[1] or "") == MOTIVO_ENCERRAMENTO_REVERTIDO_APROVACAO
            and str(_existente[2] or "").strip().lower() != CUSTODIA_SAIDA_REGISTRADA
        ):
            # Fase 6P/6R: novo ciclo apos reversao reabre a mesma linha com
            # contagem independente e identidade propria de ciclo, sem tocar
            # nos registros do ciclo anterior.
            _numero_novo_ciclo = int(_existente[4] or 1) + 1
            _novo_ciclo_id = _inserir_ciclo_cursor(
                cursor,
                int(os_id),
                int(_existente[0]),
                _numero_novo_ciclo,
                str(entrada),
                origem_ciclo=origem_ciclo,
                orcamento_id=int(orcamento_id) if orcamento_id is not None else None,
                cliente=str(cliente or ""),
                usuario=usuario,
                agora_iso=_iso(agora),
            )
            cursor.execute(
                """
                UPDATE acompanhamento_os
                SET cliente = ?, telefone_cliente_whatsapp = ?,
                    data_entrada_fisica = ?, entrada_exata = ?,
                    data_legada_estimativa = ?, pendente_validacao = ?,
                    dias_efetivos_acumulados = 0,
                    marco_inicio_ultimo_periodo = ?,
                    etapa = 'primeira', situacao_custodia = 'em_custodia',
                    data_saida_custodia = NULL,
                    data_encerramento_administrativo = NULL,
                    motivo_encerramento = NULL,
                    destino_decisao = NULL, destino_executada = 0,
                    destino_comprovante = NULL, caminho_pdf_dossie = NULL,
                    config_jurisdicao = ?,
                    usuario_ultima_alteracao = ?, data_ultima_alteracao = ?,
                    origem_ciclo = ?, orcamento_id = ?,
                    autorizacao_cliente = NULL, autorizacao_data_hora = NULL,
                    autorizacao_responsavel = NULL, autorizacao_conteudo = NULL,
                    ciclo_atual_id = ?, numero_ciclo_atual = ?
                WHERE os_id = ?
                """,
                (
                    str(cliente or ""),
                    str(telefone or ""),
                    str(entrada),
                    int(1 if entrada_exata else 0),
                    data_legada_estimativa,
                    int(1 if pendente_validacao else 0),
                    _iso(agora),
                    configuracao_jurisdicao,
                    usuario,
                    _iso(agora),
                    origem_ciclo,
                    int(orcamento_id) if orcamento_id is not None else None,
                    int(_novo_ciclo_id),
                    int(_numero_novo_ciclo),
                    int(os_id),
                ),
            )
            registrar_historico_os(
                os_id=int(os_id),
                status_novo=obter_status_os(int(os_id)) or "",
                acao="ENTRADA_FISICA",
                usuario=usuario,
                status_anterior=None,
                detalhes=(
                    "Novo ciclo de acompanhamento de abandono iniciado apos "
                    f"reversao por aprovacao posterior (origem: {origem_ciclo})."
                ),
                dados_adicionais=None,
                manutencao_preventiva=None,
                documento_tipo=documento_tipo,
                cursor=cursor,
                ciclo_id=int(_novo_ciclo_id),
            )
            return int(_existente[0])
        return None

    cursor.execute(
        """
        INSERT INTO acompanhamento_os
        (os_id, cliente, telefone_cliente_whatsapp, data_entrada_fisica,
         entrada_exata, data_legada_estimativa, pendente_validacao,
         dias_efetivos_acumulados, marco_inicio_ultimo_periodo,
         etapa, situacao_custodia, config_jurisdicao,
         usuario_ultima_alteracao, data_ultima_alteracao,
         origem_ciclo, orcamento_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, 'primeira', 'em_custodia', ?, ?, ?, ?, ?)
        """,
        (
            int(os_id),
            str(cliente or ""),
            str(telefone or ""),
            str(entrada),
            int(1 if entrada_exata else 0),
            data_legada_estimativa,
            int(1 if pendente_validacao else 0),
            _iso(agora),
            configuracao_jurisdicao,
            usuario,
            _iso(agora),
            origem_ciclo,
            int(orcamento_id) if orcamento_id is not None else None,
        ),
    )
    acompanhamento_id = int(cursor.lastrowid or 0)

    _ciclo_id_inicial = _inserir_ciclo_cursor(
        cursor,
        int(os_id),
        acompanhamento_id,
        1,
        str(entrada),
        origem_ciclo=origem_ciclo,
        orcamento_id=int(orcamento_id) if orcamento_id is not None else None,
        cliente=str(cliente or ""),
        usuario=usuario,
        agora_iso=_iso(agora),
    )
    cursor.execute(
        "UPDATE acompanhamento_os SET ciclo_atual_id = ?, numero_ciclo_atual = 1 "
        "WHERE id = ?",
        (int(_ciclo_id_inicial), acompanhamento_id),
    )

    registrar_historico_os(
        os_id=int(os_id),
        status_novo=obter_status_os(int(os_id)) or "",
        acao="ENTRADA_FISICA",
        usuario=usuario,
        status_anterior=None,
        detalhes="Entrada física registrada e acompanhamento de abandono iniciado.",
        dados_adicionais=None,
        manutencao_preventiva=None,
        documento_tipo=documento_tipo,
        cursor=cursor,
        ciclo_id=int(_ciclo_id_inicial),
    )
    return acompanhamento_id


# ---------------------------------------------------------------------------
# Prorrogações
# ---------------------------------------------------------------------------


def registrar_prorrogacao(
    os_id: int,
    contato_data_hora: str,
    justificativa: str,
    prazo_concedido_dias_corridos: int,
    responsavel: str,
    usuario: str | None = None,
    documento_tipo: str | None = None,
    cursor=None,
) -> int | None:
    """Registra uma prorrogação e pausa a contagem efetiva a partir de agora.

    O cliente recebe `prazo_concedido_dias_corridos` dias corridos de calendário.
    Durante esse período, a contagem de dias efetivos fica pausada.

    `documento_tipo` classifica o evento ('OS', 'ORCAMENTO' ou NULL legado).

    Quando `cursor` é fornecido, utiliza a conexão do chamador e não realiza
    commit nem fecha a conexão (a transação é gerenciada pelo orquestrador).
    Quando chamado sem cursor, preserva o comportamento autônomo atual.
    """
    agora = _agora()
    data_inicio_pausa = agora
    data_fim_pausa = agora + timedelta(days=prazo_concedido_dias_corridos)
    data_limite = data_fim_pausa

    dias_no_inicio = int(calcular_dias_efetivos(os_id))

    owns_connection = cursor is None
    if owns_connection:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            try:
                prorrogacao_id = _executar_registrar_prorrogacao(
                    cursor,
                    os_id,
                    contato_data_hora,
                    justificativa,
                    prazo_concedido_dias_corridos,
                    responsavel,
                    usuario,
                    agora,
                    dias_no_inicio,
                    documento_tipo,
                )
                conn.commit()
                return prorrogacao_id
            except Exception:
                logger.exception("Falha ao registrar prorrogação da O.S. %s.", os_id)
                raise
    else:
        return _executar_registrar_prorrogacao(
            cursor,
            os_id,
            contato_data_hora,
            justificativa,
            prazo_concedido_dias_corridos,
            responsavel,
            usuario,
            agora,
            dias_no_inicio,
            documento_tipo,
        )


def _executar_registrar_prorrogacao(
    cursor,
    os_id: int,
    contato_data_hora: str,
    justificativa: str,
    prazo_concedido_dias_corridos: int,
    responsavel: str,
    usuario: str | None,
    agora,
    dias_no_inicio: int,
    documento_tipo: str | None = None,
) -> int | None:
    """Corpo do registro de prorrogação executado sobre um cursor existente."""
    # Fase 6P: nao prorrogar acompanhamento encerrado (destinacao legitima ou
    # reversao por aprovacao posterior) nem apos saida fisica registrada.
    cursor.execute(
        "SELECT situacao_custodia, data_encerramento_administrativo "
        "FROM acompanhamento_os WHERE os_id = ?",
        (int(os_id),),
    )
    _row_ciclo = cursor.fetchone()
    if _row_ciclo:
        _custodia_pr = str(_row_ciclo[0] or "").strip().lower()
        if _row_ciclo[1] is not None or _custodia_pr == CUSTODIA_SAIDA_REGISTRADA:
            logger.warning(
                "Prorrogacao rejeitada: acompanhamento encerrado ou saida registrada para a O.S. %s.",
                os_id,
            )
            return None

    data_inicio_pausa = agora
    data_fim_pausa = agora + timedelta(days=prazo_concedido_dias_corridos)
    data_limite = data_fim_pausa

    ciclo_id_atual = _ciclo_atual_id_cursor(cursor, int(os_id))
    cursor.execute(
        """
        INSERT INTO prorrogacao_os
        (os_id, contato_data_hora, justificativa,
         prazo_concedido_dias_corridos, data_inicio_pausa,
         data_fim_pausa, data_limite, dias_efetivos_no_inicio_da_pausa,
         responsavel, situacao, ciclo_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'ativa', ?)
        """,
        (
            int(os_id),
            str(contato_data_hora),
            str(justificativa),
            int(prazo_concedido_dias_corridos),
            _iso(data_inicio_pausa),
            _iso(data_fim_pausa),
            _iso(data_limite),
            dias_no_inicio,
            str(responsavel or ""),
            ciclo_id_atual,
        ),
    )
    prorrogacao_id = int(cursor.lastrowid or 0)

    # Trava a contagem efetiva no valor atual; o marco de retomada será
    # definido quando a prorrogação for encerrada (vencida/cancelada).
    cursor.execute(
        """
        UPDATE acompanhamento_os
        SET dias_efetivos_acumulados = ?,
            marco_inicio_ultimo_periodo = NULL,
            etapa = 'segunda',
            usuario_ultima_alteracao = ?,
            data_ultima_alteracao = ?
        WHERE os_id = ?
        """,
        (dias_no_inicio, usuario, _iso(agora), int(os_id)),
    )

    registrar_historico_os(
        os_id=int(os_id),
        status_novo=obter_status_os(int(os_id)) or "",
        acao="PRORROGACAO_REGISTRADA",
        usuario=usuario,
        status_anterior=None,
        detalhes=f"Prorrogação de {prazo_concedido_dias_corridos} dias corridos registrada.",
        dados_adicionais=None,
        manutencao_preventiva=None,
        documento_tipo=documento_tipo,
        cursor=cursor,
        ciclo_id=ciclo_id_atual,
    )
    return prorrogacao_id


def encerrar_prorrogacao(
    prorrogacao_id: int,
    situacao: str = PRORROGACAO_VENCIDA,
    usuario: str | None = None,
    documento_tipo: str | None = None,
    cursor=None,
) -> bool:
    """Encerra uma prorrogação e retoma a contagem efetiva do ponto onde parou.

    `documento_tipo` classifica o evento ('OS', 'ORCAMENTO' ou NULL legado).

    Quando `cursor` é fornecido, utiliza a conexão do chamador e não realiza
    commit nem fecha a conexão (a transação é gerenciada pelo orquestrador).
    Quando chamado sem cursor, preserva o comportamento autônomo atual.
    """
    agora = _agora()
    owns_connection = cursor is None
    if owns_connection:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            try:
                ok = _executar_encerrar_prorrogacao(
                    cursor,
                    prorrogacao_id,
                    situacao,
                    usuario,
                    agora,
                    documento_tipo,
                )
                conn.commit()
                return ok
            except Exception:
                logger.exception("Falha ao encerrar prorrogação %s.", prorrogacao_id)
                raise
    else:
        return _executar_encerrar_prorrogacao(
            cursor,
            prorrogacao_id,
            situacao,
            usuario,
            agora,
            documento_tipo,
        )


def _executar_encerrar_prorrogacao(
    cursor,
    prorrogacao_id: int,
    situacao: str,
    usuario: str | None,
    agora,
    documento_tipo: str | None = None,
    caminho_pdf_dossie: str | None = None,
    marco_retomada=None,
) -> bool:
    """Corpo do encerramento de prorrogação executado sobre um cursor existente.

    `marco_retomada` define em que instante a contagem recomeça; quando
    omitido, usa `agora` (encerramento manual imediato). A retomada
    automática de prorrogação vencida passa `data_fim_pausa`, para que os
    dias entre o fim da pausa e a retomada sejam contados.

    Fase 6R: a retomada do relógio (`marco_inicio_ultimo_periodo`) so ocorre
    quando a prorrogação pertence ao ciclo atual e o acompanhamento esta
    aberto. Prorrogacao de ciclo anterior, ou sobre linha ja encerrada
    (destinacao legitima, reversao ou saida registrada), tem apenas a sua
    situacao/historico atualizados — nunca contamina o ciclo vigente.
    """
    _garantir_migracao_ciclos(cursor)
    cursor.execute(
        "SELECT os_id, dias_efetivos_no_inicio_da_pausa, ciclo_id "
        "FROM prorrogacao_os WHERE id = ?",
        (int(prorrogacao_id),),
    )
    row = cursor.fetchone()
    if not row:
        return False
    os_id = int(row[0])
    dias_no_inicio = int(row[1] or 0)
    ciclo_id_prorrogacao = int(row[2]) if row[2] is not None else None

    cursor.execute(
        """
        UPDATE prorrogacao_os
        SET situacao = ?
        WHERE id = ?
        """,
        (situacao, int(prorrogacao_id)),
    )

    # Retoma a contagem apenas no ciclo vigente com acompanhamento aberto.
    ciclo_atual_id = _ciclo_atual_id_cursor(cursor, os_id)
    _pode_retomar = (
        ciclo_id_prorrogacao is None or ciclo_atual_id is None
        or ciclo_id_prorrogacao == ciclo_atual_id
    )
    if _pode_retomar:
        cursor.execute(
            "SELECT data_encerramento_administrativo, motivo_encerramento, "
            "situacao_custodia FROM acompanhamento_os WHERE os_id = ?",
            (os_id,),
        )
        _row_acomp = cursor.fetchone()
        if _row_acomp:
            if (
                _row_acomp[0] is not None
                or str(_row_acomp[1] or "") == MOTIVO_ENCERRAMENTO_REVERTIDO_APROVACAO
                or str(_row_acomp[2] or "").strip().lower() == CUSTODIA_SAIDA_REGISTRADA
            ):
                _pode_retomar = False
    if _pode_retomar:
        _marco_retomada = marco_retomada if marco_retomada is not None else agora
        cursor.execute(
            """
            UPDATE acompanhamento_os
            SET dias_efetivos_acumulados = ?,
                marco_inicio_ultimo_periodo = ?,
                usuario_ultima_alteracao = ?,
                data_ultima_alteracao = ?
            WHERE os_id = ?
            """,
            (dias_no_inicio, _iso(_marco_retomada), usuario, _iso(agora), int(os_id)),
        )

    registrar_historico_os(
        os_id=os_id,
        status_novo=obter_status_os(os_id) or "",
        acao=f"PRORROGACAO_{situacao.upper()}",
        usuario=usuario,
        status_anterior=None,
        detalhes=f"Prorrogação encerrada como {situacao}.",
        dados_adicionais=None,
        manutencao_preventiva=None,
        documento_tipo=documento_tipo,
        cursor=cursor,
        ciclo_id=ciclo_id_prorrogacao if ciclo_id_prorrogacao is not None else ciclo_atual_id,
    )
    return True


def _preparar_fechamento_prorrogacoes_cursor(
    cursor,
    os_id: int,
    agora,
    usuario: str | None = None,
    documento_tipo: str | None = None,
) -> float:
    """Encerra prorrogações do ciclo atual antes de um fechamento (Fase 6R).

    Materializa prorrogações vencidas ainda nao retomadas (em
    `data_fim_pausa`) e cancela as pausas ainda ativas do ciclo atual,
    preservando o historico de ambas. Retorna os dias efetivos congelados
    no instante do fechamento. Nunca toca em prorrogacoes de ciclos
    anteriores nem deixa pausa residual materializavel apos o encerramento.
    """
    ciclo_id_atual = _ciclo_atual_id_cursor(cursor, int(os_id))
    _retomar_prorrogacoes_vencidas_cursor(
        cursor, int(os_id), agora=agora, usuario=str(usuario or "SISTEMA")
    )
    if ciclo_id_atual is not None:
        cursor.execute(
            """
            SELECT id FROM prorrogacao_os
            WHERE os_id = ? AND (ciclo_id = ? OR ciclo_id IS NULL)
              AND UPPER(COALESCE(situacao, '')) = UPPER(?)
            ORDER BY id
            """,
            (int(os_id), int(ciclo_id_atual), PRORROGACAO_ATIVA),
        )
    else:
        cursor.execute(
            """
            SELECT id FROM prorrogacao_os
            WHERE os_id = ? AND UPPER(COALESCE(situacao, '')) = UPPER(?)
            ORDER BY id
            """,
            (int(os_id), PRORROGACAO_ATIVA),
        )
    for (prorrogacao_id,) in cursor.fetchall():
        _executar_encerrar_prorrogacao(
            cursor,
            int(prorrogacao_id),
            PRORROGACAO_CANCELADA,
            usuario,
            agora,
            documento_tipo,
            marco_retomada=agora,
        )
    return float(_calcular_dias_efetivos_cursor(cursor, int(os_id), agora))


# ---------------------------------------------------------------------------
# Notificações (idempotentes)
# ---------------------------------------------------------------------------


def ja_notificado(os_id: int, tipo_evento: str, data_planejada: str, cursor=None, ciclo_id: int | None = None) -> bool:
    """Verifica se ja existe notificacao para o evento no ciclo atual.

    Fase 6R: a idempotencia e por ciclo — notificacao de ciclo anterior com
    a mesma tupla nao bloqueia o ciclo novo (registros legados com
    `ciclo_id` NULL continuam contando para o ciclo atual).

    Quando `cursor` é fornecido, utiliza a conexão do chamador (leitura dentro
    da transação). Caso contrário, abre conexão autônoma.
    """
    def _contar(cur, ciclo_resolvido: int | None) -> int:
        if ciclo_resolvido is not None and "ciclo_id" in _colunas_tabela_rt(cur, "notificacao_os"):
            cur.execute(
                """
                SELECT COUNT(*) FROM notificacao_os
                WHERE os_id = ? AND tipo_evento = ? AND data_planejada = ?
                  AND (ciclo_id = ? OR ciclo_id IS NULL)
                """,
                (int(os_id), tipo_evento, data_planejada, int(ciclo_resolvido)),
            )
        else:
            cur.execute(
                """
                SELECT COUNT(*) FROM notificacao_os
                WHERE os_id = ? AND tipo_evento = ? AND data_planejada = ?
                """,
                (int(os_id), tipo_evento, data_planejada),
            )
        return int((cur.fetchone() or [0])[0] or 0)

    owns_connection = cursor is None
    if owns_connection:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            ciclo_resolvido = ciclo_id
            if ciclo_resolvido is None:
                ciclo_resolvido = _ciclo_atual_id_cursor(cursor, int(os_id))
            return _contar(cursor, ciclo_resolvido) > 0
    else:
        ciclo_resolvido = ciclo_id
        if ciclo_resolvido is None:
            ciclo_resolvido = _ciclo_atual_id_cursor(cursor, int(os_id))
        return _contar(cursor, ciclo_resolvido) > 0


def registrar_notificacao(
    os_id: int,
    tipo_evento: str,
    canal: str,
    destinatario: str,
    data_planejada: str,
    resultado: str = NOTIFICACAO_PLANEJADO,
    responsavel: str | None = None,
    resposta_cliente: str | None = None,
    tentativa_numero: int = 0,
    data_tentativa: str | None = None,
    documento_tipo: str | None = None,
    periodo_id: int | None = None,
    cursor=None,
) -> int | None:
    """Registra uma tentativa de notificação de forma idempotente.

    Não cria duplicatas para a mesma tupla (os_id, tipo_evento, data_planejada).

    `documento_tipo` classifica o evento ('OS', 'ORCAMENTO' ou NULL legado).
    `periodo_id` vincula a notificação a um período de ausência/retorno.

    Quando `cursor` é fornecido, utiliza a conexão do chamador e não realiza
    commit nem fecha a conexão (a transação é gerenciada pelo orquestrador).
    Quando chamado sem cursor, preserva o comportamento autônomo atual.
    """
    owns_connection = cursor is None
    if owns_connection:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            try:
                notificacao_id = _executar_registrar_notificacao(
                    cursor,
                    os_id,
                    tipo_evento,
                    canal,
                    destinatario,
                    data_planejada,
                    resultado,
                    responsavel,
                    resposta_cliente,
                    tentativa_numero,
                    data_tentativa,
                    documento_tipo,
                    periodo_id,
                )
                conn.commit()
                return notificacao_id
            except Exception:
                logger.exception("Falha ao registrar notificação da O.S. %s.", os_id)
                raise
    else:
        return _executar_registrar_notificacao(
            cursor,
            os_id,
            tipo_evento,
            canal,
            destinatario,
            data_planejada,
            resultado,
            responsavel,
            resposta_cliente,
            tentativa_numero,
            data_tentativa,
            documento_tipo,
            periodo_id,
        )


def _executar_registrar_notificacao(
    cursor,
    os_id: int,
    tipo_evento: str,
    canal: str,
    destinatario: str,
    data_planejada: str,
    resultado: str,
    responsavel: str | None,
    resposta_cliente: str | None,
    tentativa_numero: int,
    data_tentativa: str | None,
    documento_tipo: str | None = None,
    periodo_id: int | None = None,
) -> int | None:
    """Corpo do registro de notificação executado sobre um cursor existente."""
    ciclo_id_atual = _ciclo_atual_id_cursor(cursor, int(os_id))
    if ja_notificado(os_id, tipo_evento, data_planejada, cursor=cursor, ciclo_id=ciclo_id_atual):
        return None

    # Fase 6R: vinculo a periodo de outro ciclo e ignorado (a notificacao e
    # registrada no ciclo atual, sem alterar periodos de ciclos anteriores).
    if periodo_id is not None:
        cursor.execute(
            "SELECT os_id, ciclo_id FROM periodo_ausencia_retorno WHERE id = ?",
            (int(periodo_id),),
        )
        _row_periodo = cursor.fetchone()
        if not _row_periodo or int(_row_periodo[0] or 0) != int(os_id):
            logger.warning(
                "Notificacao da O.S. %s: periodo_id %s inexistente ou de outra O.S.; registro sem vinculo.",
                os_id, periodo_id,
            )
            periodo_id = None
        elif (
            _row_periodo[1] is not None and ciclo_id_atual is not None
            and int(_row_periodo[1]) != int(ciclo_id_atual)
        ):
            logger.warning(
                "Notificacao da O.S. %s: periodo_id %s pertence a ciclo anterior; registro sem vinculo.",
                os_id, periodo_id,
            )
            periodo_id = None

    cursor.execute(
        """
        INSERT INTO notificacao_os
        (os_id, tipo_evento, canal, destinatario, data_planejada,
         data_tentativa, resultado, responsavel, resposta_cliente,
         tentativa_numero, documento_tipo, periodo_id, ciclo_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            int(os_id),
            str(tipo_evento),
            str(canal),
            str(destinatario),
            str(data_planejada),
            data_tentativa,
            str(resultado),
            str(responsavel or ""),
            resposta_cliente,
            int(tentativa_numero or 0),
            documento_tipo,
            int(periodo_id) if periodo_id is not None else None,
            ciclo_id_atual,
        ),
    )
    notificacao_id = int(cursor.lastrowid or 0)

    registrar_historico_os(
        os_id=int(os_id),
        status_novo=obter_status_os(int(os_id)) or "",
        acao=f"NOTIFICACAO_{tipo_evento}",
        usuario=responsavel,
        status_anterior=None,
        detalhes=f"Notificação {tipo_evento} ({resultado}).",
        dados_adicionais=None,
        manutencao_preventiva=None,
        documento_tipo=documento_tipo,
        cursor=cursor,
        raise_on_error=True,
        ciclo_id=ciclo_id_atual,
    )
    return notificacao_id


def atualizar_resultado_notificacao(notificacao_id: int, resultado: str, resposta_cliente: str | None = None) -> bool:
    """Atualiza o resultado de uma notificação já registrada.

    Fase 6R: notificacao de ciclo anterior nao e atualizada por fluxos do
    ciclo atual.
    """
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT os_id FROM notificacao_os WHERE id = ?",
                (int(notificacao_id),),
            )
            _row_notif = cursor.fetchone()
            if not _row_notif:
                return False
            _os_notif = int(_row_notif[0])
            _ciclo_atual = _ciclo_atual_id_cursor(cursor, _os_notif)
            cursor.execute(
                "SELECT ciclo_id FROM notificacao_os WHERE id = ?",
                (int(notificacao_id),),
            )
            _row_ciclo = cursor.fetchone()
            if (
                _row_ciclo and _row_ciclo[0] is not None
                and _ciclo_atual is not None
                and int(_row_ciclo[0]) != int(_ciclo_atual)
            ):
                logger.warning(
                    "Atualizacao ignorada: notificacao %s pertence a ciclo anterior da O.S. %s.",
                    notificacao_id, _os_notif,
                )
                return False
            cursor.execute(
                """
                UPDATE notificacao_os
                SET resultado = ?, resposta_cliente = COALESCE(?, resposta_cliente)
                WHERE id = ?
                """,
                (resultado, resposta_cliente, int(notificacao_id)),
            )
            conn.commit()
            return cursor.rowcount > 0
    except Exception:
        logger.exception("Falha ao atualizar notificação %s.", notificacao_id)
        return False


# ---------------------------------------------------------------------------
# Baixa administrativa (encerramento)
# ---------------------------------------------------------------------------


def obter_acompanhamentos_ativos() -> list[dict[str, Any]]:
    """Lista acompanhamentos que ainda não foram encerrados administrativamente."""
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            try:
                cursor.execute(
                    """
                    SELECT DISTINCT os_id FROM prorrogacao_os
                    WHERE UPPER(COALESCE(situacao, '')) = UPPER(?)
                    """,
                    (PRORROGACAO_ATIVA,),
                )
                for (_os_pend,) in cursor.fetchall():
                    _retomar_prorrogacoes_vencidas_cursor(cursor, int(_os_pend))
                conn.commit()
            except Exception:
                try:
                    conn.rollback()
                except Exception:
                    pass
            cursor.execute(
                """
                SELECT id, os_id, cliente, telefone_cliente_whatsapp,
                       data_entrada_fisica, etapa, situacao_custodia,
                       dias_efetivos_acumulados, marco_inicio_ultimo_periodo,
                       destino_decisao, data_encerramento_administrativo
                FROM acompanhamento_os
                WHERE data_encerramento_administrativo IS NULL
                  AND COALESCE(situacao_custodia, '') <> 'saida_registrada'
                ORDER BY os_id
                """
            )
            colunas = [d[0] for d in cursor.description]
            return [dict(zip(colunas, row)) for row in cursor.fetchall()]
    except Exception:
        logger.exception("Falha ao listar acompanhamentos ativos.")
        return []


def obter_acompanhamentos_finalizados() -> list[dict[str, Any]]:
    """Lista acompanhamentos encerrados administrativamente (baixa administrativa)."""
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, os_id, cliente, telefone_cliente_whatsapp,
                       data_entrada_fisica, etapa, situacao_custodia,
                       destino_decisao, destino_executada,
                       data_encerramento_administrativo, caminho_pdf_dossie
                FROM acompanhamento_os
                WHERE data_encerramento_administrativo IS NOT NULL
                ORDER BY data_encerramento_administrativo DESC
                """
            )
            colunas = [d[0] for d in cursor.description]
            return [dict(zip(colunas, row)) for row in cursor.fetchall()]
    except Exception:
        logger.exception("Falha ao listar acompanhamentos finalizados.")
        return []


def encerrar_acompanhamento_administrativo(
    os_id: int,
    destino_decisao: str | None,
    usuario: str | None = None,
    caminho_pdf_dossie: str | None = None,
    destino_executada: int = 0,
    documento_tipo: str | None = None,
    cursor=None,
) -> bool:
    """Efetiva a baixa administrativa do acompanhamento.

    Só pode ser chamado quando o acompanhamento ainda não está encerrado.
    Não depende da saída física (situacao_custodia continua independente).

    Regras de validação (hard):
    - Rejeita se destino_decisao não estiver preenchido.
    - Rejeita se tiver menos de 180 dias efetivos (prorrogação válida pausa
      a contagem) ou se a saída/retirada já estiver registrada.
    - Rejeita se caminho_pdf_dossie não estiver preenchido ou o arquivo for
      inválido/ausente (existe, tamanho > 0 e cabeçalho %PDF-).
    - Rejeita se destino_executada=1 e destino_comprovante estiver ausente.

    `documento_tipo` classifica o evento ('OS', 'ORCAMENTO' ou NULL legado).

    Quando `cursor` é fornecido, utiliza a conexão do chamador e não realiza
    commit nem fecha a conexão (a transação é gerenciada pelo orquestrador).
    Quando chamado sem cursor, preserva o comportamento autônomo atual.
    """
    if not destino_decisao or not str(destino_decisao).strip():
        logger.exception("Encerramento rejeitado: destino_decisao não informado para O.S. %s.", os_id)
        return False

    # Fase 6P: ciclo revertido por aprovacao posterior nunca e destino de
    # abandono, ainda que os dias congelados ja tenham atingido 180.
    _motivo_guard = ""
    try:
        if cursor is not None:
            cursor.execute(
                "SELECT motivo_encerramento FROM acompanhamento_os WHERE os_id = ?",
                (int(os_id),),
            )
            _row_motivo = cursor.fetchone()
            _motivo_guard = str(_row_motivo[0] or "") if _row_motivo else ""
        else:
            _acomp_motivo = obter_acompanhamento_os(os_id)
            _motivo_guard = str((_acomp_motivo or {}).get("motivo_encerramento") or "")
    except Exception:
        _motivo_guard = ""
    if _motivo_guard == MOTIVO_ENCERRAMENTO_REVERTIDO_APROVACAO:
        logger.warning(
            "Encerramento administrativo rejeitado: acompanhamento revertido por aprovacao posterior para a O.S. %s.",
            os_id,
        )
        return False

    if caminho_pdf_dossie:
        if not _validar_pdf_dossie(caminho_pdf_dossie):
            logger.exception("Encerramento rejeitado: PDF do dossiê inválido para O.S. %s: %s.", os_id, caminho_pdf_dossie)
            return False
    else:
        logger.exception("Encerramento rejeitado: caminho_pdf_dossie não informado para O.S. %s.", os_id)
        return False

    if int(destino_executada or 0) == 1:
        acompanhamento = obter_acompanhamento_os(os_id)
        if acompanhamento and not acompanhamento.get("destino_comprovante"):
            logger.exception("Encerramento rejeitado: destino_executada=1 sem comprovante para O.S. %s.", os_id)
            return False

    # Guarda de 180 dias efetivos (Fase 6K): a destinação administrativa so e
    # apta com >= 180 dias efetivos (prorrogacao valida pausa a contagem);
    # nunca destina automaticamente. Saida/retirada ja registrada bloqueia.
    # O encerramento antecipado por autorizacao expressa NAO passa por esta
    # guarda (ver encerrar_antecipado_por_autorizacao).
    try:
        if cursor is not None:
            cursor.execute(
                "SELECT situacao_custodia FROM acompanhamento_os WHERE os_id = ?",
                (int(os_id),),
            )
            _row_custodia = cursor.fetchone()
            if _row_custodia and str(_row_custodia[0] or "").strip().lower() == CUSTODIA_SAIDA_REGISTRADA:
                logger.warning(
                    "Encerramento administrativo rejeitado: saida ja registrada para a O.S. %s.", os_id
                )
                return False
            _dias_efetivos = _calcular_dias_efetivos_cursor(cursor, int(os_id))
        else:
            _acomp_guard = obter_acompanhamento_os(os_id)
            if _acomp_guard and str(_acomp_guard.get("situacao_custodia") or "").strip().lower() == CUSTODIA_SAIDA_REGISTRADA:
                logger.warning(
                    "Encerramento administrativo rejeitado: saida ja registrada para a O.S. %s.", os_id
                )
                return False
            _dias_efetivos = calcular_dias_efetivos(int(os_id))
    except Exception:
        logger.exception("Falha ao validar prazo de 180 dias para a O.S. %s.", os_id)
        return False
    if _dias_efetivos < MARCO_DESTINACAO_180:
        logger.warning(
            "Encerramento administrativo rejeitado: %s dias efetivos (< %s) para a O.S. %s.",
            _dias_efetivos,
            MARCO_DESTINACAO_180,
            os_id,
        )
        return False

    agora = _agora()
    owns_connection = cursor is None
    if owns_connection:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            try:
                ok = _executar_encerrar_acompanhamento(
                    cursor,
                    os_id,
                    destino_decisao,
                    usuario,
                    caminho_pdf_dossie,
                    destino_executada,
                    agora,
                    documento_tipo,
                )
                conn.commit()
                return ok
            except Exception:
                logger.exception("Falha ao encerrar acompanhamento da O.S. %s.", os_id)
                raise
    else:
        return _executar_encerrar_acompanhamento(
            cursor,
            os_id,
            destino_decisao,
            usuario,
            caminho_pdf_dossie,
            destino_executada,
            agora,
            documento_tipo,
        )


def _executar_encerrar_acompanhamento(
    cursor,
    os_id: int,
    destino_decisao: str,
    usuario: str | None,
    caminho_pdf_dossie: str | None,
    destino_executada: int,
    agora,
    documento_tipo: str | None = None,
) -> bool:
    """Corpo do encerramento administrativo executado sobre um cursor existente."""
    cursor.execute(
        "SELECT data_encerramento_administrativo, motivo_encerramento "
        "FROM acompanhamento_os WHERE os_id = ?",
        (int(os_id),),
    )
    row = cursor.fetchone()
    if not row:
        return False
    if str(row[1] or "") == MOTIVO_ENCERRAMENTO_REVERTIDO_APROVACAO:
        # Fase 6P: ciclo revertido nao e encerramento administrativo legitimo.
        return False
    if row[0] is not None:
        # Já encerrado: idempotente, não faz nada de novo.
        return True

    # Fase 6R: antes de encerrar, materializa vencidas e cancela pausas
    # ativas do ciclo atual (historico preservado) e congela os dias, para
    # que nenhuma pausa/prorrogacao residual seja materializada depois
    # sobre a linha encerrada nem retome a contagem.
    ciclo_id_atual = _ciclo_atual_id_cursor(cursor, int(os_id))
    dias_congelados = _preparar_fechamento_prorrogacoes_cursor(
        cursor, int(os_id), agora, usuario, documento_tipo
    )

    cursor.execute(
        """
        UPDATE acompanhamento_os
        SET etapa = 'concluida',
            destino_decisao = ?,
            destino_executada = ?,
            data_encerramento_administrativo = ?,
            caminho_pdf_dossie = COALESCE(?, caminho_pdf_dossie),
            dias_efetivos_acumulados = ?,
            marco_inicio_ultimo_periodo = NULL,
            usuario_ultima_alteracao = ?,
            data_ultima_alteracao = ?
        WHERE os_id = ?
        """,
        (
            str(destino_decisao).strip(),
            int(1 if destino_executada else 0),
            _iso(agora),
            caminho_pdf_dossie,
            float(dias_congelados),
            usuario,
            _iso(agora),
            int(os_id),
        ),
    )
    _fechar_ciclo_atual_cursor(
        cursor,
        int(os_id),
        ciclo_id_atual,
        _iso(agora),
        MOTIVO_CICLO_DESTINACAO_ADMINISTRATIVA,
        dias_final=float(dias_congelados),
        destino_decisao=str(destino_decisao).strip() or None,
        usuario=usuario,
    )

    registrar_historico_os(
        os_id=int(os_id),
        status_novo=obter_status_os(int(os_id)) or "",
        acao="ENCERRAMENTO_ADMINISTRATIVO",
        usuario=usuario,
        status_anterior=None,
        detalhes=f"Acompanhamento encerrado administrativamente (destino: {destino_decisao or 'não informado'}).",
        dados_adicionais=None,
        manutencao_preventiva=None,
        documento_tipo=documento_tipo,
        cursor=cursor,
        ciclo_id=ciclo_id_atual,
    )
    return True


def _validar_pdf_dossie(caminho_pdf: str) -> bool:
    """Valida que o arquivo existe, tem tamanho > 0 e cabeçalho %PDF-."""
    try:
        if not os.path.exists(caminho_pdf):
            return False
        if os.path.getsize(caminho_pdf) == 0:
            return False
        with open(caminho_pdf, "rb") as f:
            header = f.read(5)
            return header == b"%PDF-"
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Autorização expressa do cliente para encerramento antecipado
# ---------------------------------------------------------------------------


def registrar_autorizacao_cliente(
    os_id: int,
    cliente: str,
    tipo_destinacao: str,
    conteudo_manifestacao: str,
    responsavel: str,
    caminho_comprovante: str | None = None,
    documento_tipo: str | None = None,
    cursor=None,
) -> int | None:
    """Registra a autorização expressa do cliente para encerramento antecipado.

    A autorização só é válida quando o cliente manifesta de forma clara e
    expressa que deseja que a oficina fique com o equipamento para:

    - 'SUCATA': destino à sucata.
    - 'DESMONTAGEM_PECAS': desmontagem para aproveitamento de peças.

    O silêncio, a falta de resposta ou o não-retirar do equipamento NUNCA
    são interpretados como autorização.

    Armazena:
    - Em acompanhamento_os: colunas autorizacao_* (estado rápido de consulta).
    - Em historico_os: evento detalhado com acao="AUTORIZACAO_CLIENTE_EXPRESSA".
    - Em anexo_abandono: comprovante/documento, quando informado.

    Quando `cursor` é fornecido, utiliza a conexão do chamador e não realiza
    commit nem fecha a conexão.
    """
    tipos_validos = ("SUCATA", "DESMONTAGEM_PECAS", "OUTROS")
    tipo = str(tipo_destinacao or "").strip().upper()
    if tipo not in tipos_validos:
        logger.exception(
            "Tipo de destinacao invalido para autorizacao da O.S. %s: %s", os_id, tipo_destinacao
        )
        return None
    if tipo == "OUTROS" and (not conteudo_manifestacao or not str(conteudo_manifestacao).strip()):
        logger.exception(
            "OUTROS exige descricao da destinacao para autorizacao da O.S. %s.", os_id
        )
        return None

    agora = _agora()
    owns_connection = cursor is None
    if owns_connection:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            try:
                historico_id = _executar_registrar_autorizacao_cliente(
                    cursor,
                    os_id,
                    cliente,
                    tipo,
                    conteudo_manifestacao,
                    responsavel,
                    agora,
                    documento_tipo,
                )
                if caminho_comprovante:
                    registrar_anexo_abandono(
                        os_id=int(os_id),
                        caminho_arquivo_origem=caminho_comprovante,
                        tipo="comprovante_autorizacao",
                        usuario=responsavel,
                        historico_id=int(historico_id) if historico_id else None,
                    )
                conn.commit()
                return int(historico_id or 0)
            except Exception:
                logger.exception(
                    "Falha ao registrar autorizacao do cliente da O.S. %s.", os_id
                )
                raise
    else:
        return _executar_registrar_autorizacao_cliente(
            cursor,
            os_id,
            cliente,
            tipo,
            conteudo_manifestacao,
            responsavel,
            agora,
            documento_tipo,
        )


def _executar_registrar_autorizacao_cliente(
    cursor,
    os_id: int,
    cliente: str,
    tipo_destinacao: str,
    conteudo_manifestacao: str,
    responsavel: str,
    agora,
    documento_tipo: str | None = None,
) -> int | None:
    """Corpo do registro de autorizacao executado sobre um cursor existente."""
    # Atualiza colunas de estado rápido em acompanhamento_os.
    cursor.execute(
        """
        UPDATE acompanhamento_os
        SET autorizacao_cliente = ?,
            autorizacao_data_hora = ?,
            autorizacao_responsavel = ?,
            autorizacao_conteudo = ?,
            usuario_ultima_alteracao = ?,
            data_ultima_alteracao = ?
        WHERE os_id = ?
        """,
        (
            tipo_destinacao,
            _iso(agora),
            str(responsavel or "").strip() or None,
            str(conteudo_manifestacao or "").strip() or None,
            str(responsavel or "").strip() or None,
            _iso(agora),
            int(os_id),
        ),
    )

    # Registra evento detalhado no historico (append-only, nunca substitui).
    historico_id = registrar_historico_os(
        os_id=int(os_id),
        status_novo=obter_status_os(int(os_id)) or "",
        acao="AUTORIZACAO_CLIENTE_EXPRESSA",
        usuario=str(responsavel or "").strip() or None,
        status_anterior=None,
        detalhes=f"Autorizacao expressa do cliente para encerramento antecipado: {tipo_destinacao}. Manifestacao: {conteudo_manifestacao}",
        dados_adicionais=None,
        manutencao_preventiva=None,
        documento_tipo=documento_tipo,
        cursor=cursor,
        ciclo_id=_ciclo_atual_id_cursor(cursor, int(os_id)),
    )
    return historico_id


def obter_autorizacao_cliente(os_id: int) -> dict[str, Any] | None:
    """Retorna a autorizacao expressa do cliente para uma O.S., se existir.

    Retorna None quando nao ha autorizacao registrada.
    """
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT autorizacao_cliente, autorizacao_data_hora,
                       autorizacao_responsavel, autorizacao_conteudo
                FROM acompanhamento_os
                WHERE os_id = ?
                """,
                (int(os_id),),
            )
            row = cursor.fetchone()
            if not row or not row[0]:
                return None
            colunas = [d[0] for d in cursor.description]
            return dict(zip(colunas, row))
    except Exception:
        logger.exception("Falha ao obter autorizacao do cliente da O.S. %s.", os_id)
        return None


def encerrar_antecipado_por_autorizacao(
    os_id: int,
    destino_decisao: str,
    justificativa: str,
    responsavel: str,
    caminho_pdf_dossie: str | None = None,
    documento_tipo: str | None = None,
    cursor=None,
) -> bool:
    """Encerra o acompanhamento antecipadamente por autorizacao expressa do cliente.

    Regras de validacao (hard):
    - Rejeita se nao houver autorizacao expressa registrada.
    - Rejeita se destino_decisao nao for 'SUCATA', 'DESMONTAGEM_PECAS' ou 'OUTROS'.
    - Rejeita se ja estiver encerrado (qualquer tipo).
    - Rejeita se justificativa estiver vazia.
    - Rejeita se responsavel estiver vazio.
    - Exige geracao e validacao do dossiê PDF antes de persistir o encerramento.
    - Nao depende de 180 dias efetivos nem de prorrogação.

    Quando `cursor` é fornecido, utiliza a conexão do chamador.
    """
    tipos_validos = ("SUCATA", "DESMONTAGEM_PECAS", "OUTROS")
    tipo = str(destino_decisao or "").strip().upper()
    if tipo not in tipos_validos:
        logger.exception(
            "Encerramento antecipado rejeitado: destino invalido '%s' para O.S. %s.",
            destino_decisao,
            os_id,
        )
        return False

    if not justificativa or not str(justificativa).strip():
        logger.exception(
            "Encerramento antecipado rejeitado: justificativa vazia para O.S. %s.", os_id
        )
        return False

    if tipo == "OUTROS" and (not justificativa or not str(justificativa).strip()):
        logger.exception(
            "Encerramento antecipado rejeitado: OUTROS exige descricao para O.S. %s.", os_id
        )
        return False

    if not responsavel or not str(responsavel).strip():
        logger.exception(
            "Encerramento antecipado rejeitado: responsavel vazio para O.S. %s.", os_id
        )
        return False

    autorizacao = obter_autorizacao_cliente(os_id)
    if not autorizacao:
        logger.exception(
            "Encerramento antecipado rejeitado: sem autorizacao expressa para O.S. %s.", os_id
        )
        return False

    agora = _agora()

    # Fluxo seguro do PDF: gerar, validar e somente depois persistir.
    caminho_pdf_validado = None
    if caminho_pdf_dossie:
        try:
            from core.pdf_dossie_abandono import gerar_pdf_dossie_abandono
            caminho_gerado = gerar_pdf_dossie_abandono(
                int(os_id),
                str(caminho_pdf_dossie),
                encerramento_antecipado=True,
                destino_decisao=tipo,
                data_encerramento=_iso(agora),
                justificativa=str(justificativa).strip(),
                autorizacao_data_hora=str(autorizacao.get("autorizacao_data_hora") or ""),
                autorizacao_responsavel=str(autorizacao.get("autorizacao_responsavel") or ""),
            )
            if not _validar_pdf_dossie(caminho_gerado):
                logger.exception(
                    "PDF gerado invalido para encerramento antecipado da O.S. %s.", os_id
                )
                return False
            caminho_pdf_validado = caminho_gerado
        except Exception:
            logger.exception(
                "Falha ao gerar PDF do dossiê para encerramento antecipado da O.S. %s.", os_id
            )
            return False

    owns_connection = cursor is None
    if owns_connection:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            try:
                ok = _executar_encerrar_antecipado(
                    cursor,
                    os_id,
                    tipo,
                    str(justificativa).strip(),
                    str(responsavel).strip(),
                    autorizacao,
                    agora,
                    documento_tipo,
                    caminho_pdf_validado,
                )
                conn.commit()
                return ok
            except Exception:
                logger.exception(
                    "Falha ao encerrar antecipadamente a O.S. %s.", os_id
                )
                raise
    else:
        return _executar_encerrar_antecipado(
            cursor,
            os_id,
            tipo,
            str(justificativa).strip(),
            str(responsavel).strip(),
            autorizacao,
            agora,
            documento_tipo,
            caminho_pdf_validado,
        )


def _executar_encerrar_antecipado(
    cursor,
    os_id: int,
    destino_decisao: str,
    justificativa: str,
    responsavel: str,
    autorizacao: dict[str, Any],
    agora,
    documento_tipo: str | None = None,
    caminho_pdf_dossie: str | None = None,
) -> bool:
    """Corpo do encerramento antecipado executado sobre um cursor existente."""
    # Verifica se ja foi encerrado (qualquer tipo).
    cursor.execute(
        "SELECT data_encerramento_administrativo FROM acompanhamento_os WHERE os_id = ?",
        (int(os_id),),
    )
    row = cursor.fetchone()
    if not row:
        return False
    if row[0] is not None:
        # Ja encerrado: idempotente.
        return True

    # Fase 6R: mesma higienizacao de prorrogacoes/pausas do ciclo atual do
    # encerramento administrativo legitimo, com congelamento dos dias.
    ciclo_id_atual = _ciclo_atual_id_cursor(cursor, int(os_id))
    dias_congelados = _preparar_fechamento_prorrogacoes_cursor(
        cursor, int(os_id), agora, responsavel, documento_tipo
    )

    cursor.execute(
        """
        UPDATE acompanhamento_os
        SET etapa = 'concluida',
            destino_decisao = ?,
            data_encerramento_administrativo = ?,
            caminho_pdf_dossie = ?,
            dias_efetivos_acumulados = ?,
            marco_inicio_ultimo_periodo = NULL,
            usuario_ultima_alteracao = ?,
            data_ultima_alteracao = ?
        WHERE os_id = ?
        """,
        (
            str(destino_decisao).strip(),
            _iso(agora),
            caminho_pdf_dossie,
            float(dias_congelados),
            str(responsavel or "").strip() or None,
            _iso(agora),
            int(os_id),
        ),
    )
    _fechar_ciclo_atual_cursor(
        cursor,
        int(os_id),
        ciclo_id_atual,
        _iso(agora),
        MOTIVO_CICLO_ENCERRAMENTO_ANTECIPADO,
        dias_final=float(dias_congelados),
        destino_decisao=str(destino_decisao).strip() or None,
        usuario=str(responsavel or "").strip() or None,
    )

    # Registra o encerramento antecipado no historico (acao distinta do administrativo).
    detalhes = (
        f"Encerramento antecipado por autorizacao expressa do cliente "
        f"(destino: {destino_decisao}). "
        f"Autorizacao registrada em: {autorizacao.get('autorizacao_data_hora') or '—'} "
        f"por: {autorizacao.get('autorizacao_responsavel') or '—'}. "
        f"Justificativa: {justificativa}"
    )
    registrar_historico_os(
        os_id=int(os_id),
        status_novo=obter_status_os(int(os_id)) or "",
        acao="ENCERRAMENTO_ANTECIPADO_AUTORIZADO",
        usuario=str(responsavel or "").strip() or None,
        status_anterior=None,
        detalhes=detalhes,
        dados_adicionais=None,
        manutencao_preventiva=None,
        documento_tipo=documento_tipo,
        cursor=cursor,
        ciclo_id=ciclo_id_atual,
    )
    return True


# ---------------------------------------------------------------------------
# Validação de marcos
# ---------------------------------------------------------------------------


def marcos_atingidos(os_id: int) -> list[dict[str, Any]]:
    """Retorna os marcos já atingidos com base nos dias efetivos atuais."""
    dias = calcular_dias_efetivos(os_id)
    atingidos = []
    for limite, tipo in sorted(MARCO_TIPOS.items()):
        if dias >= limite:
            atingidos.append({"dias_efetivos": dias, "marco_dias": limite, "tipo": tipo})
    return atingidos


def proximo_marco_pendente(os_id: int) -> dict[str, Any] | None:
    """Retorna o próximo marco ainda não atingido, ou None se todos atingidos."""
    dias = calcular_dias_efetivos(os_id)
    for limite in sorted(MARCO_TIPOS.keys()):
        if dias < limite:
            return {"marco_dias": limite, "tipo": MARCO_TIPOS[limite], "dias_efetivos": dias}
    return None


def etapa_atual(dias_efetivos: float) -> str:
    if dias_efetivos < MARCO_ALERTA_90:
        return ETAPA_PRIMEIRA
    if dias_efetivos < MARCO_DESTINACAO_180:
        return ETAPA_SEGUNDA
    return ETAPA_CONCLUIDA


# ---------------------------------------------------------------------------
# Anexos de eventos de abandono
# ---------------------------------------------------------------------------


def _filtro_ciclo_consulta(
    cursor,
    tabela: str,
    os_id: int,
    ciclo_id: int | None = None,
    incluir_todos_ciclos: bool = False,
) -> tuple[str, list[Any]]:
    """Fragmento SQL de escopo de ciclo para consultas de listagem (Fase 6R).

    Padrao: ciclo atual da O.S. (incluindo legados com `ciclo_id` NULL);
    `ciclo_id` explicito filtra exatamente esse ciclo; `incluir_todos_ciclos`
    retorna o historico completo de todos os ciclos.
    """
    if incluir_todos_ciclos:
        return "", []
    if "ciclo_id" not in _colunas_tabela_rt(cursor, tabela):
        return "", []
    if ciclo_id is not None:
        return " AND ciclo_id = ?", [int(ciclo_id)]
    ciclo_atual = _ciclo_atual_id_cursor(cursor, int(os_id))
    if ciclo_atual is None:
        return "", []
    return " AND (ciclo_id = ? OR ciclo_id IS NULL)", [int(ciclo_atual)]


def registrar_anexo_abandono(
    os_id: int,
    caminho_arquivo_origem: str,
    tipo: str | None,
    usuario: str | None,
    historico_id: int | None = None,
    ciclo_id: int | None = None,
) -> int | None:
    """Copia um arquivo para o diretório de anexos de abandono e registra o vínculo.

    O arquivo original não é movido: uma cópia é armazenada sob o diretório
    de anexos, preservando a relação com a O.S. e (opcionalmente) com o evento
    do histórico.
    """
    origem = str(caminho_arquivo_origem or "")
    if not origem or not os.path.isfile(origem):
        logger.exception("Arquivo de anexo não encontrado: %s", origem)
        return None

    nome_arquivo = os.path.basename(origem)
    destino_dir = _obter_anexo_dir()
    nome_unico = f"{uuid.uuid4().hex}_{nome_arquivo}"
    destino = os.path.join(destino_dir, nome_unico)

    try:
        shutil.copy2(origem, destino)
    except Exception:
        logger.exception("Falha ao copiar anexo para %s", destino)
        return None

    agora = _agora()
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            # Fase 6R: o anexo pertence ao ciclo atual, salvo indicacao
            # explicita ou vinculo a evento historico de outro ciclo.
            _garantir_migracao_ciclos(cursor, os_id=int(os_id))
            _ciclo_anexo = ciclo_id
            if _ciclo_anexo is None and historico_id is not None:
                cursor.execute(
                    "SELECT ciclo_id FROM historico_os WHERE id = ?",
                    (int(historico_id),),
                )
                _row_hist_ciclo = cursor.fetchone()
                if _row_hist_ciclo and _row_hist_ciclo[0] is not None:
                    _ciclo_anexo = int(_row_hist_ciclo[0])
            if _ciclo_anexo is None:
                _ciclo_anexo = _ciclo_atual_id_cursor(cursor, int(os_id))
            cursor.execute(
                """
                INSERT INTO anexo_abandono
                (os_id, historico_id, nome_arquivo, caminho_arquivo, tipo, usuario, data_registro, ciclo_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(os_id),
                    int(historico_id) if historico_id is not None else None,
                    nome_arquivo,
                    destino,
                    tipo,
                    str(usuario or ""),
                    _iso(agora),
                    _ciclo_anexo,
                ),
            )
            conn.commit()
            return int(cursor.lastrowid or 0)
    except Exception:
        logger.exception("Falha ao registrar anexo da O.S. %s.", os_id)
        try:
            if os.path.exists(destino):
                os.remove(destino)
        except Exception:
            pass
        return None


def listar_anexos_abandono(os_id: int, ciclo_id: int | None = None, incluir_todos_ciclos: bool = False) -> list[dict[str, Any]]:
    """Lista os anexos da O.S. (padrao: apenas o ciclo atual - Fase 6R)."""
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            _filtro, _params = _filtro_ciclo_consulta(
                cursor, "anexo_abandono", int(os_id), ciclo_id, incluir_todos_ciclos
            )
            _tem_ciclo = "ciclo_id" in _colunas_tabela_rt(cursor, "anexo_abandono")
            _sel_ciclo = "ciclo_id" if _tem_ciclo else "NULL AS ciclo_id"
            cursor.execute(
                f"""
                SELECT id, os_id, historico_id, nome_arquivo, caminho_arquivo,
                       tipo, usuario, data_registro, {_sel_ciclo}
                FROM anexo_abandono
                WHERE os_id = ?{_filtro}
                ORDER BY data_registro DESC, id DESC
                """,
                (int(os_id), *_params),
            )
            colunas = [d[0] for d in cursor.description]
            return [dict(zip(colunas, row)) for row in cursor.fetchall()]
    except Exception:
        logger.exception("Falha ao listar anexos da O.S. %s.", os_id)
        return []


def obter_caminho_anexo(anexo_id: int) -> str | None:
    """Retorna o caminho armazenado de um anexo para abertura externa."""
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT caminho_arquivo FROM anexo_abandono WHERE id = ?",
                (int(anexo_id),),
            )
            row = cursor.fetchone()
            return str(row[0]) if row else None
    except Exception:
        logger.exception("Falha ao obter caminho do anexo %s.", anexo_id)
        return None


def listar_prorrogacoes_abandono(os_id: int, ciclo_id: int | None = None, incluir_todos_ciclos: bool = False) -> list[dict[str, Any]]:
    """Lista as prorrogacoes da O.S. (padrao: apenas o ciclo atual - Fase 6R)."""
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            _filtro, _params = _filtro_ciclo_consulta(
                cursor, "prorrogacao_os", int(os_id), ciclo_id, incluir_todos_ciclos
            )
            _tem_ciclo = "ciclo_id" in _colunas_tabela_rt(cursor, "prorrogacao_os")
            _sel_ciclo = "ciclo_id" if _tem_ciclo else "NULL AS ciclo_id"
            cursor.execute(
                f"""
                SELECT id, os_id, contato_data_hora, justificativa,
                       prazo_concedido_dias_corridos, data_inicio_pausa,
                       data_fim_pausa, data_limite, dias_efetivos_no_inicio_da_pausa,
                       responsavel, situacao, {_sel_ciclo}
                FROM prorrogacao_os
                WHERE os_id = ?{_filtro}
                ORDER BY id DESC
                """,
                (int(os_id), *_params),
            )
            colunas = [d[0] for d in cursor.description]
            return [dict(zip(colunas, row)) for row in cursor.fetchall()]
    except Exception:
        logger.exception("Falha ao listar prorrogações da O.S. %s.", os_id)
        return []


def listar_notificacoes_abandono(os_id: int, ciclo_id: int | None = None, incluir_todos_ciclos: bool = False) -> list[dict[str, Any]]:
    """Lista as notificações da O.S. (padrao: apenas o ciclo atual - Fase 6R)."""
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            _filtro, _params = _filtro_ciclo_consulta(
                cursor, "notificacao_os", int(os_id), ciclo_id, incluir_todos_ciclos
            )
            _tem_ciclo = "ciclo_id" in _colunas_tabela_rt(cursor, "notificacao_os")
            _sel_ciclo = "ciclo_id" if _tem_ciclo else "NULL AS ciclo_id"
            cursor.execute(
                f"""
                SELECT id, os_id, tipo_evento, canal, destinatario,
                       data_planejada, data_tentativa, resultado, responsavel,
                       resposta_cliente, tentativa_numero, periodo_id, {_sel_ciclo}
                FROM notificacao_os
                WHERE os_id = ?{_filtro}
                ORDER BY id DESC
                """,
                (int(os_id), *_params),
            )
            colunas = [d[0] for d in cursor.description]
            return [dict(zip(colunas, row)) for row in cursor.fetchall()]
    except Exception:
        logger.exception("Falha ao listar notificações da O.S. %s.", os_id)
        return []


# ---------------------------------------------------------------------------
# Gestão de períodos de ausência de retorno
# ---------------------------------------------------------------------------

MARCOS_PERIODO = (75, 90, 105, 120, 135, 150, 165, 180)

SITUACAO_ABERTO = "aberto"
SITUACAO_COMUNICACAO_PREPARADA = "comunicacao_preparada"
SITUACAO_COMUNICACAO_TENTADA = "comunicacao_tentada"
SITUACAO_COMUNICACAO_CONFIRMADA = "comunicacao_confirmada"
SITUACAO_RESPOSTA_RECEBIDA = "resposta_recebida"
SITUACAO_ENCERRADO_SEM_RETORNO = "encerrado_sem_retorno"


def _marco_valido(marco_dias: int) -> bool:
    return int(marco_dias) in MARCOS_PERIODO


def obter_periodo_aberto(os_id: int, marco_dias: int, ciclo_id: int | None = None) -> dict[str, Any] | None:
    """Retorna o período aberto para o dado O.S. e marco, se existir.

    Fase 6R: por padrão, apenas o período aberto do ciclo atual; período
    aberto de ciclo anterior nunca é reaproveitado no ciclo novo.
    """
    if not _marco_valido(marco_dias):
        return None
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            _filtro, _params = _filtro_ciclo_consulta(
                cursor, "periodo_ausencia_retorno", int(os_id), ciclo_id
            )
            _tem_ciclo = "ciclo_id" in _colunas_tabela_rt(cursor, "periodo_ausencia_retorno")
            _sel_ciclo = "ciclo_id" if _tem_ciclo else "NULL AS ciclo_id"
            cursor.execute(
                f"""
                SELECT id, os_id, marco_dias, periodo_inicio, periodo_fim,
                       situacao, dias_efetivos_no_inicio, usuario,
                       data_ultima_alteracao, {_sel_ciclo}
                FROM periodo_ausencia_retorno
                WHERE os_id = ? AND marco_dias = ?{_filtro} AND periodo_fim IS NULL
                ORDER BY id DESC LIMIT 1
                """,
                (int(os_id), int(marco_dias), *_params),
            )
            row = cursor.fetchone()
            if not row:
                return None
            colunas = [d[0] for d in cursor.description]
            return dict(zip(colunas, row))
    except Exception:
        logger.exception("Falha ao obter período aberto da O.S. %s marco %s.", os_id, marco_dias)
        return None


def abrir_periodo_ausencia(
    os_id: int,
    marco_dias: int,
    dias_efetivos_no_inicio: float,
    usuario: str | None = None,
    cursor=None,
    ciclo_id: int | None = None,
) -> int | None:
    """Abre um período de ausência de retorno de forma idempotente.

    Só abre se o marco for válido e ainda não existir período aberto para
    esse (os_id, marco_dias) no ciclo atual. Período aberto de ciclo
    anterior não é reaproveitado apenas pela coincidência de O.S./marco
    (Fase 6R). Não reabre períodos já encerrados.

    Retorna o id do período (existente ou recém-criado) ou None em caso de
    marco inválido.
    """
    if not _marco_valido(marco_dias):
        return None

    agora = _agora()
    # A existencia no mesmo ciclo e reverificada dentro da transacao por
    # _executar_abrir_periodo_ausencia (sem leitura pre-transacao).
    owns_connection = cursor is None
    if owns_connection:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            try:
                periodo_id = _executar_abrir_periodo_ausencia(
                    cursor, os_id, marco_dias, agora, dias_efetivos_no_inicio, usuario,
                    ciclo_id=ciclo_id,
                )
                conn.commit()
                return periodo_id
            except Exception:
                logger.exception("Falha ao abrir período de ausência da O.S. %s marco %s.", os_id, marco_dias)
                raise
    else:
        return _executar_abrir_periodo_ausencia(
            cursor, os_id, marco_dias, agora, dias_efetivos_no_inicio, usuario,
            ciclo_id=ciclo_id,
        )


def _executar_abrir_periodo_ausencia(
    cursor,
    os_id: int,
    marco_dias: int,
    agora,
    dias_efetivos_no_inicio: float,
    usuario: str | None,
    ciclo_id: int | None = None,
) -> int | None:
    """Corpo da abertura de período executado sobre um cursor existente."""
    ciclo_id_atual = ciclo_id
    if ciclo_id_atual is None:
        ciclo_id_atual = _ciclo_atual_id_cursor(cursor, int(os_id))
    # Verifica novamente dentro da transação (race condition), no mesmo ciclo.
    if ciclo_id_atual is not None:
        cursor.execute(
            """
            SELECT id FROM periodo_ausencia_retorno
            WHERE os_id = ? AND marco_dias = ?
              AND (ciclo_id = ? OR ciclo_id IS NULL) AND periodo_fim IS NULL
            ORDER BY id DESC LIMIT 1
            """,
            (int(os_id), int(marco_dias), int(ciclo_id_atual)),
        )
    else:
        cursor.execute(
            """
            SELECT id FROM periodo_ausencia_retorno
            WHERE os_id = ? AND marco_dias = ? AND periodo_fim IS NULL
            ORDER BY id DESC LIMIT 1
            """,
            (int(os_id), int(marco_dias)),
        )
    row = cursor.fetchone()
    if row:
        return int(row[0])

    cursor.execute(
        """
        INSERT INTO periodo_ausencia_retorno
        (os_id, marco_dias, periodo_inicio, periodo_fim, situacao,
         dias_efetivos_no_inicio, usuario, data_ultima_alteracao, ciclo_id)
        VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?)
        """,
        (
            int(os_id),
            int(marco_dias),
            _iso(agora),
            SITUACAO_ABERTO,
            float(dias_efetivos_no_inicio or 0),
            str(usuario or ""),
            _iso(agora),
            ciclo_id_atual,
        ),
    )
    return int(cursor.lastrowid or 0)


def atualizar_situacao_periodo(
    periodo_id: int,
    situacao: str,
    usuario: str | None = None,
    cursor=None,
) -> bool:
    """Atualiza a situação de um período de ausência de retorno."""
    agora = _agora()
    owns_connection = cursor is None
    if owns_connection:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            try:
                _resultado = _executar_atualizar_situacao_periodo(
                    cursor, periodo_id, situacao, usuario, agora
                )
                conn.commit()
                return _resultado
            except Exception:
                logger.exception("Falha ao atualizar situação do período %s.", periodo_id)
                raise
    else:
        return _executar_atualizar_situacao_periodo(
            cursor, periodo_id, situacao, usuario, agora
        )


def _executar_atualizar_situacao_periodo(
    cursor,
    periodo_id: int,
    situacao: str,
    usuario: str | None,
    agora,
) -> bool:
    """Corpo da atualização de situação executado sobre um cursor existente."""
    _garantir_migracao_ciclos(cursor)
    cursor.execute(
        "SELECT os_id, ciclo_id FROM periodo_ausencia_retorno WHERE id = ?",
        (int(periodo_id),),
    )
    _row_periodo = cursor.fetchone()
    if not _row_periodo:
        return False
    # Fase 6R: fluxos do ciclo atual nao alteram periodos de ciclos anteriores.
    if _row_periodo[1] is not None:
        _ciclo_atual = _ciclo_atual_id_cursor(cursor, int(_row_periodo[0]))
        if _ciclo_atual is not None and int(_row_periodo[1]) != int(_ciclo_atual):
            logger.warning(
                "Atualizacao de situacao ignorada: periodo %s pertence a ciclo anterior da O.S. %s.",
                periodo_id, _row_periodo[0],
            )
            return False
    cursor.execute(
        """
        UPDATE periodo_ausencia_retorno
        SET situacao = ?, usuario = COALESCE(?, usuario),
            data_ultima_alteracao = ?
        WHERE id = ?
        """,
        (situacao, str(usuario or ""), _iso(agora), int(periodo_id)),
    )
    return cursor.rowcount > 0


def encerrar_periodo_sem_retorno(
    periodo_id: int,
    usuario: str | None = None,
    cursor=None,
) -> bool:
    """Encerra um período como 'encerrado_sem_retorno'.

    Somente após o encerramento efetivo da janela, nunca apenas porque o
    marco foi atingido.
    """
    return atualizar_situacao_periodo(
        periodo_id, SITUACAO_ENCERRADO_SEM_RETORNO, usuario, cursor=cursor
    )


def vincular_notificacao_ao_periodo(
    notificacao_id: int,
    periodo_id: int,
    cursor=None,
) -> bool:
    """Vincula uma notificação a um período de ausência de retorno."""
    agora = _agora()
    owns_connection = cursor is None
    if owns_connection:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            try:
                _resultado_vinc = _executar_vincular_notificacao_ao_periodo(
                    cursor, notificacao_id, periodo_id
                )
                conn.commit()
                return _resultado_vinc
            except Exception:
                logger.exception("Falha ao vincular notificação %s ao período %s.", notificacao_id, periodo_id)
                raise
    else:
        return _executar_vincular_notificacao_ao_periodo(
            cursor, notificacao_id, periodo_id
        )


def _executar_vincular_notificacao_ao_periodo(
    cursor,
    notificacao_id: int,
    periodo_id: int,
) -> bool:
    """Corpo do vínculo de notificação executado sobre um cursor existente."""
    _garantir_migracao_ciclos(cursor)
    cursor.execute(
        "SELECT os_id, ciclo_id FROM notificacao_os WHERE id = ?",
        (int(notificacao_id),),
    )
    _row_notif = cursor.fetchone()
    cursor.execute(
        "SELECT os_id, ciclo_id FROM periodo_ausencia_retorno WHERE id = ?",
        (int(periodo_id),),
    )
    _row_per = cursor.fetchone()
    if not _row_notif or not _row_per:
        return False
    if int(_row_notif[0] or 0) != int(_row_per[0] or 0):
        logger.warning(
            "Vinculo recusado: notificacao %s e periodo %s sao de O.S. distintas.",
            notificacao_id, periodo_id,
        )
        return False
    if (
        _row_notif[1] is not None and _row_per[1] is not None
        and int(_row_notif[1]) != int(_row_per[1])
    ):
        logger.warning(
            "Vinculo recusado: notificacao %s e periodo %s pertencem a ciclos distintos.",
            notificacao_id, periodo_id,
        )
        return False
    cursor.execute(
        "UPDATE notificacao_os SET periodo_id = ? WHERE id = ?",
        (int(periodo_id), int(notificacao_id)),
    )
    return cursor.rowcount > 0


def registrar_resposta_cliente_periodo(
    os_id: int,
    periodo_id: int,
    resposta_cliente: str,
    detalhes: str | None = None,
    usuario: str | None = None,
    documento_tipo: str | None = None,
    cursor=None,
) -> int | None:
    """Registra a resposta do cliente e marca o período como resposta_recebida.

    `documento_tipo` classifica o evento ('OS', 'ORCAMENTO' ou NULL legado).
    """
    agora = _agora()
    owns_connection = cursor is None
    if owns_connection:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            try:
                _resultado_resp = _executar_registrar_resposta_cliente_periodo(
                    cursor,
                    os_id,
                    periodo_id,
                    resposta_cliente,
                    detalhes,
                    usuario,
                    agora,
                    documento_tipo,
                )
                conn.commit()
                return _resultado_resp
            except Exception:
                logger.exception("Falha ao registrar resposta do cliente da O.S. %s.", os_id)
                raise
    else:
        return _executar_registrar_resposta_cliente_periodo(
            cursor,
            os_id,
            periodo_id,
            resposta_cliente,
            detalhes,
            usuario,
            agora,
            documento_tipo,
        )


def _executar_registrar_resposta_cliente_periodo(
    cursor,
    os_id: int,
    periodo_id: int,
    resposta_cliente: str,
    detalhes: str | None,
    usuario: str | None,
    agora,
    documento_tipo: str | None = None,
) -> int | None:
    """Corpo do registro de resposta executado sobre um cursor existente."""
    _garantir_migracao_ciclos(cursor, os_id=int(os_id))
    cursor.execute(
        "SELECT os_id, ciclo_id FROM periodo_ausencia_retorno WHERE id = ?",
        (int(periodo_id),),
    )
    _row_periodo = cursor.fetchone()
    if not _row_periodo or int(_row_periodo[0] or 0) != int(os_id):
        logger.warning(
            "Resposta recusada: periodo %s inexistente ou de outra O.S. (O.S. %s).",
            periodo_id, os_id,
        )
        return None
    ciclo_id_periodo = int(_row_periodo[1]) if _row_periodo[1] is not None else None
    ciclo_id_atual = _ciclo_atual_id_cursor(cursor, int(os_id))
    if (
        ciclo_id_periodo is not None and ciclo_id_atual is not None
        and ciclo_id_periodo != ciclo_id_atual
    ):
        # Fase 6R: resposta do ciclo novo nunca altera periodo antigo.
        logger.warning(
            "Resposta recusada: periodo %s pertence a ciclo anterior da O.S. %s.",
            periodo_id, os_id,
        )
        return None
    # Marca o período como resposta recebida
    cursor.execute(
        """
        UPDATE periodo_ausencia_retorno
        SET situacao = ?, usuario = COALESCE(?, usuario),
            data_ultima_alteracao = ?
        WHERE id = ? AND periodo_fim IS NULL
        """,
        (SITUACAO_RESPOSTA_RECEBIDA, str(usuario or ""), _iso(agora), int(periodo_id)),
    )

    # Registra a resposta no histórico da O.S. (vinculada ao ciclo do periodo).
    historico_id = registrar_historico_os(
        os_id=int(os_id),
        status_novo=obter_status_os(int(os_id)) or "",
        acao="RESPOSTA_CLIENTE",
        usuario=usuario,
        status_anterior=None,
        detalhes=detalhes or "Resposta do cliente registrada.",
        dados_adicionais=None,
        manutencao_preventiva=None,
        documento_tipo=documento_tipo,
        cursor=cursor,
        ciclo_id=ciclo_id_periodo if ciclo_id_periodo is not None else ciclo_id_atual,
    )
    return historico_id


def listar_periodos_ausencia(os_id: int, ciclo_id: int | None = None, incluir_todos_ciclos: bool = False) -> list[dict[str, Any]]:
    """Lista os periodos de ausencia da O.S. (padrao: ciclo atual - Fase 6R)."""
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            _filtro, _params = _filtro_ciclo_consulta(
                cursor, "periodo_ausencia_retorno", int(os_id), ciclo_id, incluir_todos_ciclos
            )
            _tem_ciclo = "ciclo_id" in _colunas_tabela_rt(cursor, "periodo_ausencia_retorno")
            _sel_ciclo = "ciclo_id" if _tem_ciclo else "NULL AS ciclo_id"
            cursor.execute(
                f"""
                SELECT id, os_id, marco_dias, periodo_inicio, periodo_fim,
                       situacao, dias_efetivos_no_inicio, usuario,
                       data_ultima_alteracao, {_sel_ciclo}
                FROM periodo_ausencia_retorno
                WHERE os_id = ?{_filtro}
                ORDER BY marco_dias ASC, periodo_inicio ASC, id ASC
                """,
                (int(os_id), *_params),
            )
            colunas = [d[0] for d in cursor.description]
            return [dict(zip(colunas, row)) for row in cursor.fetchall()]
    except Exception:
        logger.exception("Falha ao listar períodos de ausência da O.S. %s.", os_id)
        return []


def listar_ciclos_acompanhamento(os_id: int) -> list[dict[str, Any]]:
    """Lista todos os ciclos de acompanhamento da O.S. em ordem cronologica.

    Fase 6R: fonte unica para separar o historico por ciclo. Bancos legados
    sem registros em `acompanhamento_os_ciclo` recebem um ciclo sintetizado
    a partir da linha atual de `acompanhamento_os` (numero 1), preservando
    o comportamento anterior.
    """
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            _garantir_migracao_ciclos(cursor, os_id=int(os_id))
            cursor.execute(
                """
                SELECT id, os_id, acompanhamento_id, numero_ciclo, data_inicio,
                       data_encerramento, motivo_encerramento, dias_efetivos_final,
                       origem_ciclo, orcamento_id, destino_decisao, cliente,
                       data_saida_custodia, usuario_ultima_alteracao,
                       data_ultima_alteracao
                FROM acompanhamento_os_ciclo
                WHERE os_id = ?
                ORDER BY numero_ciclo ASC, id ASC
                """,
                (int(os_id),),
            )
            colunas = [d[0] for d in cursor.description]
            ciclos = [dict(zip(colunas, row)) for row in cursor.fetchall()]
            if ciclos:
                return ciclos
            cursor.execute(
                """
                SELECT id, data_entrada_fisica, data_encerramento_administrativo,
                       motivo_encerramento, dias_efetivos_acumulados, origem_ciclo,
                       orcamento_id, destino_decisao, cliente, data_saida_custodia
                FROM acompanhamento_os WHERE os_id = ?
                """,
                (int(os_id),),
            )
            row = cursor.fetchone()
            if not row:
                return []
            return [{
                "id": None,
                "os_id": int(os_id),
                "acompanhamento_id": row[0],
                "numero_ciclo": 1,
                "data_inicio": row[1],
                "data_encerramento": row[2],
                "motivo_encerramento": row[3],
                "dias_efetivos_final": row[4],
                "origem_ciclo": row[5],
                "orcamento_id": row[6],
                "destino_decisao": row[7],
                "cliente": row[8],
                "data_saida_custodia": row[9],
                "usuario_ultima_alteracao": None,
                "data_ultima_alteracao": None,
            }]
    except Exception:
        logger.exception("Falha ao listar ciclos da O.S. %s.", os_id)
        return []


def obter_ciclo_atual(os_id: int) -> dict[str, Any] | None:
    """Retorna o ciclo atual (mais recente) de acompanhamento da O.S."""
    ciclos = listar_ciclos_acompanhamento(os_id)
    return ciclos[-1] if ciclos else None


# ---------------------------------------------------------------------------
# Acompanhamento de ciclo de orçamento (independente de O.S.)
# ---------------------------------------------------------------------------


def obter_acompanhamento_orcamento(orcamento_id: int) -> dict[str, Any] | None:
    """Retorna o acompanhamento de ciclo de um orçamento ou None se não existir."""
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, orcamento_id, data_emissao_original, situacao_ciclo,
                       data_aprovacao, data_reprovacao, dias_efetivos_acumulados,
                       marco_inicio_ultimo_periodo, usuario_ultima_alteracao,
                       data_ultima_alteracao
                FROM acompanhamento_orcamento
                WHERE orcamento_id = ?
                """,
                (int(orcamento_id),),
            )
            row = cursor.fetchone()
            if not row:
                return None
            colunas = [d[0] for d in cursor.description]
            return dict(zip(colunas, row))
    except Exception:
        logger.exception("Falha ao obter acompanhamento do orçamento %s.", orcamento_id)
        return None


def criar_ou_obter_acompanhamento_orcamento(
    orcamento_id: int,
    data_emissao_original: str,
    usuario: str | None = None,
    cursor=None,
) -> int | None:
    """Cria ou obtém o acompanhamento de ciclo de um orçamento (idempotente).

    A data de emissão original é imutável: salvo apenas na primeira criação.
    Salvamentos posteriores não a alteram.

    Quando `cursor` é fornecido, utiliza a conexão do chamador e não realiza
    commit nem fecha a conexão.
    """
    agora = _agora()
    agora_iso = _iso(agora)

    owns_connection = cursor is None
    if owns_connection:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            try:
                acompanhamento_id = _executar_criar_ou_obter_acompanhamento_orcamento(
                    cursor,
                    int(orcamento_id),
                    str(data_emissao_original),
                    usuario,
                    agora_iso,
                )
                conn.commit()
                return acompanhamento_id
            except Exception:
                logger.exception(
                    "Falha ao criar/obter acompanhamento do orçamento %s.", orcamento_id
                )
                raise
    else:
        return _executar_criar_ou_obter_acompanhamento_orcamento(
            cursor,
            int(orcamento_id),
            str(data_emissao_original),
            usuario,
            agora_iso,
        )


def _executar_criar_ou_obter_acompanhamento_orcamento(
    cursor,
    orcamento_id: int,
    data_emissao_original: str,
    usuario: str | None,
    agora_iso: str,
) -> int | None:
    """Corpo da criação/obtenção de acompanhamento de orçamento sobre cursor existente."""
    cursor.execute(
        "SELECT id FROM acompanhamento_orcamento WHERE orcamento_id = ?",
        (int(orcamento_id),),
    )
    row = cursor.fetchone()
    if row:
        return int(row[0])

    cursor.execute(
        """
        INSERT INTO acompanhamento_orcamento
        (orcamento_id, data_emissao_original, situacao_ciclo,
         dias_efetivos_acumulados, marco_inicio_ultimo_periodo,
         usuario_ultima_alteracao, data_ultima_alteracao)
        VALUES (?, ?, 'AGUARDANDO_RESPOSTA', 0, NULL, ?, ?)
        """,
        (
            int(orcamento_id),
            str(data_emissao_original),
            str(usuario or ""),
            agora_iso,
        ),
    )
    return int(cursor.lastrowid or 0)


def encerrar_ciclo_orcamento(
    orcamento_id: int,
    situacao: str,
    usuario: str | None = None,
    cursor=None,
) -> bool:
    """Encerra o ciclo de espera de um orçamento (aprovado ou reprovado).

    `situacao` deve ser 'APROVADO' ou 'REPROVADO'.
    Registra a data/hora efetiva do encerramento.

    Quando `cursor` é fornecido, utiliza a conexão do chamador e não realiza
    commit nem fecha a conexão.
    """
    agora = _agora()
    agora_iso = _iso(agora)

    coluna_data = "data_aprovacao" if situacao.upper() == "APROVADO" else "data_reprovacao"

    owns_connection = cursor is None
    if owns_connection:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            try:
                ok = _executar_encerrar_ciclo_orcamento(
                    cursor,
                    int(orcamento_id),
                    situacao.upper(),
                    coluna_data,
                    agora_iso,
                    usuario,
                )
                conn.commit()
                return ok
            except Exception:
                logger.exception("Falha ao encerrar ciclo do orçamento %s.", orcamento_id)
                raise
    else:
        return _executar_encerrar_ciclo_orcamento(
            cursor,
            int(orcamento_id),
            situacao.upper(),
            coluna_data,
            agora_iso,
            usuario,
        )


def reverter_acompanhamento_por_aprovacao_posterior(
    os_id: int,
    usuario: str | None = None,
    motivo: str | None = None,
    documento_tipo: str | None = None,
    cursor=None,
) -> bool:
    """Reverte o acompanhamento de abandono quando o cliente aprova depois.

    Fase 6P: O.S./orcamento antes REPROVADO e depois APROVADO volta a
    execucao; o ciclo de abandono e encerrado como revertido, com os dias
    efetivos congelados e o historico integral preservado. Nao registra
    saida fisica, nao altera custódia nem `data_saida_custodia`, nao cria
    pagamento e nao apaga documentos/comunicacoes/prorrogacoes.

    Retorna True quando reverte (ou ja estava revertido, sem duplicar
    historico) e False quando nao ha o que reverter (sem acompanhamento,
    saida fisica ja registrada ou encerramento administrativo legitimo).
    Falhas reais propagam excecao para o chamador decidir o rollback.

    Quando `cursor` e fornecido, participa da transacao do chamador sem
    commit; sem cursor, commita sozinho.
    """
    agora = _agora()
    owns_connection = cursor is None
    if owns_connection:
        with get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute("BEGIN IMMEDIATE")
            try:
                ok = _executar_reverter_acompanhamento(
                    cur, int(os_id), usuario, motivo, documento_tipo, agora
                )
                conn.commit()
                return ok
            except Exception:
                logger.exception(
                    "Falha ao reverter acompanhamento da O.S. %s por aprovacao posterior.",
                    os_id,
                )
                raise
    else:
        return _executar_reverter_acompanhamento(
            cursor, int(os_id), usuario, motivo, documento_tipo, agora
        )


def _executar_reverter_acompanhamento(
    cursor,
    os_id: int,
    usuario: str | None,
    motivo: str | None,
    documento_tipo: str | None,
    agora: datetime,
) -> bool:
    """Corpo da reversao por aprovacao posterior sobre cursor existente."""
    cursor.execute(
        "SELECT situacao_custodia, data_encerramento_administrativo, "
        "motivo_encerramento, origem_ciclo "
        "FROM acompanhamento_os WHERE os_id = ?",
        (int(os_id),),
    )
    row = cursor.fetchone()
    if not row:
        return False
    custodia, data_encerramento, motivo_encerramento, origem_ciclo = row

    if str(motivo_encerramento or "") == MOTIVO_ENCERRAMENTO_REVERTIDO_APROVACAO:
        # Idempotente: ja revertido, sem duplicar historico nem alteracoes.
        return True
    if str(custodia or "").strip().lower() == CUSTODIA_SAIDA_REGISTRADA:
        return False
    if data_encerramento is not None:
        # Encerramento administrativo legitimo nao e tocado.
        return False

    # Materializa retomada de prorrogacao vencida nao materializada no marco
    # correto (data_fim_pausa) e congela o total ate o instante da aprovacao.
    dias_congelados = _calcular_dias_efetivos_cursor(cursor, int(os_id), agora)

    # Prorrogacoes ainda em pausa ativa DESTE ciclo sao canceladas (nao
    # retomam o relogio); prorrogacoes de ciclos anteriores nao sao tocadas.
    ciclo_id_atual = _ciclo_atual_id_cursor(cursor, int(os_id))
    if ciclo_id_atual is not None:
        cursor.execute(
            "SELECT id FROM prorrogacao_os "
            "WHERE os_id = ? AND (ciclo_id = ? OR ciclo_id IS NULL) "
            "AND UPPER(COALESCE(situacao, '')) = UPPER(?)",
            (int(os_id), int(ciclo_id_atual), PRORROGACAO_ATIVA),
        )
    else:
        cursor.execute(
            "SELECT id FROM prorrogacao_os "
            "WHERE os_id = ? AND UPPER(COALESCE(situacao, '')) = UPPER(?)",
            (int(os_id), PRORROGACAO_ATIVA),
        )
    for (prorrogacao_id,) in cursor.fetchall():
        _executar_encerrar_prorrogacao(
            cursor,
            int(prorrogacao_id),
            PRORROGACAO_CANCELADA,
            usuario,
            agora,
            documento_tipo,
            marco_retomada=agora,
        )

    cursor.execute(
        """
        UPDATE acompanhamento_os
        SET dias_efetivos_acumulados = ?,
            marco_inicio_ultimo_periodo = NULL,
            data_encerramento_administrativo = ?,
            motivo_encerramento = ?,
            usuario_ultima_alteracao = ?,
            data_ultima_alteracao = ?
        WHERE os_id = ?
        """,
        (
            float(dias_congelados),
            _iso(agora),
            MOTIVO_ENCERRAMENTO_REVERTIDO_APROVACAO,
            str(usuario or ""),
            _iso(agora),
            int(os_id),
        ),
    )
    _fechar_ciclo_atual_cursor(
        cursor,
        int(os_id),
        ciclo_id_atual,
        _iso(agora),
        MOTIVO_ENCERRAMENTO_REVERTIDO_APROVACAO,
        dias_final=float(dias_congelados),
        usuario=usuario,
    )

    if not documento_tipo:
        documento_tipo = (
            "OS" if str(origem_ciclo or "") == "OS_FINALIZADA" else "ORCAMENTO"
        )
    registrar_historico_os(
        os_id=int(os_id),
        status_novo=obter_status_os(int(os_id)) or "",
        acao=ACAO_ABANDONO_REVERTIDO_APROVACAO,
        usuario=usuario,
        status_anterior=None,
        detalhes=(
            "Acompanhamento de abandono revertido por aprovacao posterior "
            f"do cliente. Dias efetivos congelados: {float(dias_congelados):.2f}. "
            f"Motivo: {str(motivo or 'aprovacao posterior')}"
        ),
        dados_adicionais=None,
        manutencao_preventiva=None,
        documento_tipo=documento_tipo,
        cursor=cursor,
        raise_on_error=True,
        ciclo_id=ciclo_id_atual,
    )
    return True


def _executar_encerrar_ciclo_orcamento(
    cursor,
    orcamento_id: int,
    situacao: str,
    coluna_data: str,
    agora_iso: str,
    usuario: str | None,
) -> bool:
    """Corpo do encerramento de ciclo de orçamento sobre cursor existente."""
    cursor.execute(
        f"""
        UPDATE acompanhamento_orcamento
        SET situacao_ciclo = ?,
            {coluna_data} = ?,
            usuario_ultima_alteracao = ?,
            data_ultima_alteracao = ?
        WHERE orcamento_id = ?
        """,
        (situacao, agora_iso, str(usuario or ""), agora_iso, int(orcamento_id)),
    )
    return cursor.rowcount > 0


def registrar_saida_custodia(
    os_id: int,
    usuario: str | None = None,
    cursor=None,
    detalhes: str | None = None,
) -> bool:
    """Registra a saida fisica do equipamento da custodia da oficina.

    Marca ``situacao_custodia='saida_registrada'``, preenche
    ``data_saida_custodia`` e congela os dias efetivos acumulados.
    Nao altera o status principal da O.S., nao gera pagamento e nao
    executa o encerramento administrativo (destinacao aos 180 dias).

    Idempotente: saida ja registrada retorna True sem duplicar historico.
    Sem acompanhamento para a O.S., retorna False (nenhum encerramento
    ficticio e criado) com registro observavel em log.

    Quando ``cursor`` e fornecido, participa da transacao do chamador e
    propaga falhas (rollback do conjunto); sem cursor, commita sozinho.
    """
    agora = _agora()
    owns_connection = cursor is None
    if owns_connection:
        with get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute("BEGIN IMMEDIATE")
            try:
                ok = _executar_registrar_saida_custodia(cur, int(os_id), agora, usuario, detalhes)
                conn.commit()
                return ok
            except Exception:
                logger.exception("Falha ao registrar saida de custodia da O.S. %s.", os_id)
                raise
    else:
        return _executar_registrar_saida_custodia(cursor, int(os_id), agora, usuario, detalhes)


def _executar_registrar_saida_custodia(cursor, os_id: int, agora, usuario, detalhes=None) -> bool:
    """Corpo do registro de saida executado sobre um cursor existente."""
    garantir_tabelas_acompanhamento(cursor)
    cursor.execute(
        "SELECT situacao_custodia, dias_efetivos_acumulados, marco_inicio_ultimo_periodo "
        "FROM acompanhamento_os WHERE os_id = ?",
        (int(os_id),),
    )
    row = cursor.fetchone()
    if not row:
        logger.info(
            "Saida de custodia sem acompanhamento registrado para a O.S. %s; nenhum encerramento ficticio criado.",
            os_id,
        )
        return False
    situacao_atual, acumulado_bruto, marco_bruto = row
    if str(situacao_atual or "").strip().lower() == CUSTODIA_SAIDA_REGISTRADA:
        return True

    # Fase 6R: materializa vencidas e cancela pausas ativas do ciclo atual
    # antes de congelar, para nenhuma pausa residual retomar o relogio apos
    # a saida registrada.
    ciclo_id_atual = _ciclo_atual_id_cursor(cursor, int(os_id))
    acumulado = _preparar_fechamento_prorrogacoes_cursor(
        cursor, int(os_id), agora, usuario, None
    )

    cursor.execute(
        """
        UPDATE acompanhamento_os
        SET situacao_custodia = ?,
            data_saida_custodia = ?,
            dias_efetivos_acumulados = ?,
            marco_inicio_ultimo_periodo = NULL,
            usuario_ultima_alteracao = ?,
            data_ultima_alteracao = ?
        WHERE os_id = ?
        """,
        (
            CUSTODIA_SAIDA_REGISTRADA,
            _iso(agora),
            acumulado,
            str(usuario or ""),
            _iso(agora),
            int(os_id),
        ),
    )
    if ciclo_id_atual is not None:
        cursor.execute(
            """
            UPDATE acompanhamento_os_ciclo
            SET data_saida_custodia = ?,
                usuario_ultima_alteracao = COALESCE(?, usuario_ultima_alteracao),
                data_ultima_alteracao = ?
            WHERE id = ?
            """,
            (_iso(agora), str(usuario or ""), _iso(agora), int(ciclo_id_atual)),
        )

    registrar_historico_os(
        os_id=int(os_id),
        status_novo=obter_status_os(int(os_id)) or "",
        acao="SAIDA_CUSTODIA",
        usuario=str(usuario or ""),
        status_anterior=None,
        detalhes=str(detalhes or "Saida fisica da custodia registrada (entrega/devolucao do equipamento)."),
        dados_adicionais=None,
        manutencao_preventiva=None,
        documento_tipo=None,
        cursor=cursor,
        ciclo_id=ciclo_id_atual,
    )
    return True


def criar_acompanhamento_os_a_partir_orcamento(
    os_id: int,
    cliente: str,
    telefone: str,
    origem_ciclo: str,
    orcamento_id: int,
    documento_tipo: str | None = None,
    usuario: str | None = None,
    cursor=None,
) -> int | None:
    """Cria o acompanhamento de retirada de O.S. a partir de um orçamento.

    Usado quando o orçamento é reprovado (origem_ciclo='ORCAMENTO_REPROVADO')
    ou quando a O.S. é efetivamente finalizada (origem_ciclo='OS_FINALIZADA').

    Idempotente: não cria se já existir acompanhamento para esta O.S.

    Quando `cursor` é fornecido, utiliza a conexão do chamador e não realiza
    commit nem fecha a conexão.
    """
    if cursor is None and existe_acompanhamento_os(os_id):
        return None

    agora = _agora()
    agora_iso = _iso(agora)

    owns_connection = cursor is None
    if owns_connection:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            try:
                acompanhamento_id = _executar_criar_acompanhamento_os_a_partir_orcamento(
                    cursor,
                    int(os_id),
                    str(cliente or ""),
                    str(telefone or ""),
                    agora_iso,
                    origem_ciclo,
                    int(orcamento_id),
                    documento_tipo,
                    usuario,
                )
                conn.commit()
                return acompanhamento_id
            except Exception:
                logger.exception(
                    "Falha ao criar acompanhamento da O.S. %s a partir do orçamento %s.",
                    os_id,
                    orcamento_id,
                )
                raise
    else:
        return _executar_criar_acompanhamento_os_a_partir_orcamento(
            cursor,
            int(os_id),
            str(cliente or ""),
            str(telefone or ""),
            agora_iso,
            origem_ciclo,
            int(orcamento_id),
            documento_tipo,
            usuario,
        )


def _executar_criar_acompanhamento_os_a_partir_orcamento(
    cursor,
    os_id: int,
    cliente: str,
    telefone: str,
    agora_iso: str,
    origem_ciclo: str,
    orcamento_id: int,
    documento_tipo: str | None,
    usuario: str | None,
) -> int | None:
    """Corpo da criação de acompanhamento de O.S. a partir de orçamento."""
    _garantir_migracao_ciclos(cursor, os_id=int(os_id))
    cursor.execute(
        "SELECT id, motivo_encerramento, situacao_custodia, ciclo_atual_id, "
        "COALESCE(numero_ciclo_atual, 1) "
        "FROM acompanhamento_os WHERE os_id = ?",
        (int(os_id),),
    )
    _existente = cursor.fetchone()
    if _existente:
        if (
            str(_existente[1] or "") == MOTIVO_ENCERRAMENTO_REVERTIDO_APROVACAO
            and str(_existente[2] or "").strip().lower() != CUSTODIA_SAIDA_REGISTRADA
        ):
            # Fase 6P/6R: nova reprovacao/finalizacao apos reversao inicia ciclo
            # independente (identidade propria) na mesma linha, sem herdar os
            # dias congelados nem os registros do ciclo anterior.
            _numero_novo_ciclo = int(_existente[4] or 1) + 1
            _novo_ciclo_id = _inserir_ciclo_cursor(
                cursor,
                int(os_id),
                int(_existente[0]),
                _numero_novo_ciclo,
                agora_iso,
                origem_ciclo=origem_ciclo,
                orcamento_id=int(orcamento_id),
                cliente=str(cliente or ""),
                usuario=usuario,
                agora_iso=agora_iso,
            )
            cursor.execute(
                """
                UPDATE acompanhamento_os
                SET cliente = ?, telefone_cliente_whatsapp = ?,
                    data_entrada_fisica = ?, entrada_exata = 1,
                    data_legada_estimativa = NULL, pendente_validacao = 1,
                    dias_efetivos_acumulados = 0,
                    marco_inicio_ultimo_periodo = ?,
                    etapa = 'primeira', situacao_custodia = 'em_custodia',
                    data_saida_custodia = NULL,
                    data_encerramento_administrativo = NULL,
                    motivo_encerramento = NULL,
                    destino_decisao = NULL, destino_executada = 0,
                    destino_comprovante = NULL, caminho_pdf_dossie = NULL,
                    config_jurisdicao = NULL,
                    usuario_ultima_alteracao = ?, data_ultima_alteracao = ?,
                    origem_ciclo = ?, orcamento_id = ?,
                    autorizacao_cliente = NULL, autorizacao_data_hora = NULL,
                    autorizacao_responsavel = NULL, autorizacao_conteudo = NULL,
                    ciclo_atual_id = ?, numero_ciclo_atual = ?
                WHERE os_id = ?
                """,
                (
                    str(cliente),
                    str(telefone or ""),
                    agora_iso,
                    agora_iso,
                    usuario,
                    agora_iso,
                    origem_ciclo,
                    int(orcamento_id),
                    int(_novo_ciclo_id),
                    int(_numero_novo_ciclo),
                    int(os_id),
                ),
            )
            registrar_historico_os(
                os_id=int(os_id),
                status_novo=obter_status_os(int(os_id)) or "",
                acao="ENTRADA_FISICA",
                usuario=usuario,
                status_anterior=None,
                detalhes=(
                    "Novo ciclo de acompanhamento de retirada iniciado apos "
                    f"reversao por aprovacao posterior (origem: {origem_ciclo})."
                ),
                dados_adicionais=None,
                manutencao_preventiva=None,
                documento_tipo=documento_tipo,
                cursor=cursor,
                raise_on_error=True,
                ciclo_id=int(_novo_ciclo_id),
            )
            return int(_existente[0])
        return None

    cursor.execute(
        """
        INSERT INTO acompanhamento_os
        (os_id, cliente, telefone_cliente_whatsapp, data_entrada_fisica,
         entrada_exata, data_legada_estimativa, pendente_validacao,
         dias_efetivos_acumulados, marco_inicio_ultimo_periodo,
         etapa, situacao_custodia, config_jurisdicao,
         usuario_ultima_alteracao, data_ultima_alteracao,
         origem_ciclo, orcamento_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'primeira', 'em_custodia', NULL, ?, ?, ?, ?)
        """,
        (
            int(os_id),
            str(cliente),
            str(telefone),
            agora_iso,
            int(1),
            None,
            int(1),
            int(0),
            agora_iso,
            usuario,
            agora_iso,
            origem_ciclo,
            int(orcamento_id),
        ),
    )
    acompanhamento_id = int(cursor.lastrowid or 0)

    _ciclo_id_inicial = _inserir_ciclo_cursor(
        cursor,
        int(os_id),
        acompanhamento_id,
        1,
        agora_iso,
        origem_ciclo=origem_ciclo,
        orcamento_id=int(orcamento_id),
        cliente=str(cliente or ""),
        usuario=usuario,
        agora_iso=agora_iso,
    )
    cursor.execute(
        "UPDATE acompanhamento_os SET ciclo_atual_id = ?, numero_ciclo_atual = 1 "
        "WHERE id = ?",
        (int(_ciclo_id_inicial), acompanhamento_id),
    )

    registrar_historico_os(
        os_id=int(os_id),
        status_novo=obter_status_os(int(os_id)) or "",
        acao="ENTRADA_FISICA",
        usuario=usuario,
        status_anterior=None,
        detalhes=f"Acompanhamento de retirada iniciado (origem: {origem_ciclo}).",
        dados_adicionais=None,
        manutencao_preventiva=None,
        documento_tipo=documento_tipo,
        cursor=cursor,
        raise_on_error=True,
        ciclo_id=int(_ciclo_id_inicial),
    )
    return acompanhamento_id
