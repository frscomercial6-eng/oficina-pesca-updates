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
            cursor.execute(
                """
                SELECT id, os_id, cliente, telefone_cliente_whatsapp,
                       data_entrada_fisica, entrada_exata,
                       data_legada_estimativa, pendente_validacao,
                       dias_efetivos_acumulados, marco_inicio_ultimo_periodo,
                       etapa, situacao_custodia, data_saida_custodia,
                       data_encerramento_administrativo, destino_decisao,
                       destino_executada, caminho_pdf_dossie,
                       config_jurisdicao, usuario_ultima_alteracao,
                       data_ultima_alteracao, origem_ciclo, orcamento_id
                FROM acompanhamento_os
                WHERE os_id = ?
                """,
                (int(os_id),),
            )
            row = cursor.fetchone()
            if not row:
                return None
            colunas = [d[0] for d in cursor.description]
            return dict(zip(colunas, row))
    except Exception:
        logger.exception("Falha ao obter acompanhamento da O.S. %s.", os_id)
        return None


def existe_acompanhamento_os(os_id: int) -> bool:
    return obter_acompanhamento_os(os_id) is not None


# ---------------------------------------------------------------------------
# Contagem de dias efetivos
# ---------------------------------------------------------------------------


def _prorrogacao_pausa_ativa(cursor, os_id: int, agora: datetime) -> dict[str, Any] | None:
    """Retorna a prorrogação em pausa ativa que cobre o instante agora, se houver."""
    try:
        cursor.execute(
            """
            SELECT id, data_inicio_pausa, data_fim_pausa,
                   dias_efetivos_no_inicio_da_pausa, situacao
            FROM prorrogacao_os
            WHERE os_id = ? AND UPPER(situacao) = ?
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
                }
        return None
    except Exception:
        logger.exception("Falha ao verificar prorrogação ativa da O.S. %s.", os_id)
        return None


def calcular_dias_efetivos(os_id: int) -> float:
    """Calcula os dias efetivos acumulados até o instante atual.

    Pausas por prorrogação são descontadas. Quando uma prorrogação está ativa,
    a contagem fica travada no valor acumulado até o início da pausa.
    """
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

            agora = _agora()
            pausa = _prorrogacao_pausa_ativa(cursor, os_id, agora)

            if pausa is not None:
                # Contagem pausada: retorna o acumulado no início da pausa.
                return float(pausa["dias_efetivos_no_inicio_da_pausa"])

            if marco is None:
                return acumulado

            segundos = (agora - marco).total_seconds()
            if segundos < 0:
                segundos = 0
            return acumulado + segundos / 86400.0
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

            pausa = _prorrogacao_pausa_ativa(cursor, os_id, instante)
            if pausa is not None:
                return float(pausa["dias_efetivos_no_inicio_da_pausa"])

            if marco is None or instante < marco:
                return acumulado
            segundos = (instante - marco).total_seconds()
            if segundos < 0:
                segundos = 0
            return acumulado + segundos / 86400.0
    except Exception:
        logger.exception("Falha ao calcular dias efetivos da O.S. %s em instante.", os_id)
        return 0.0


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
    if existe_acompanhamento_os(os_id):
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
    data_inicio_pausa = agora
    data_fim_pausa = agora + timedelta(days=prazo_concedido_dias_corridos)
    data_limite = data_fim_pausa

    cursor.execute(
        """
        INSERT INTO prorrogacao_os
        (os_id, contato_data_hora, justificativa,
         prazo_concedido_dias_corridos, data_inicio_pausa,
         data_fim_pausa, data_limite, dias_efetivos_no_inicio_da_pausa,
         responsavel, situacao)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'ativa')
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
) -> bool:
    """Corpo do encerramento de prorrogação executado sobre um cursor existente."""
    cursor.execute(
        "SELECT os_id, dias_efetivos_no_inicio_da_pausa FROM prorrogacao_os WHERE id = ?",
        (int(prorrogacao_id),),
    )
    row = cursor.fetchone()
    if not row:
        return False
    os_id = int(row[0])
    dias_no_inicio = int(row[1] or 0)

    cursor.execute(
        """
        UPDATE prorrogacao_os
        SET situacao = ?
        WHERE id = ?
        """,
        (situacao, int(prorrogacao_id)),
    )

    # Retoma a contagem a partir dos dias efetivos acumulados no início da pausa.
    cursor.execute(
        """
        UPDATE acompanhamento_os
        SET dias_efetivos_acumulados = ?,
            marco_inicio_ultimo_periodo = ?,
            usuario_ultima_alteracao = ?,
            data_ultima_alteracao = ?
        WHERE os_id = ?
        """,
        (dias_no_inicio, _iso(agora), usuario, _iso(agora), os_id),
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
    )
    return True


# ---------------------------------------------------------------------------
# Notificações (idempotentes)
# ---------------------------------------------------------------------------


def ja_notificado(os_id: int, tipo_evento: str, data_planejada: str, cursor=None) -> bool:
    """Verifica se já existe notificação planejada/confirmada para o evento.

    Quando `cursor` é fornecido, utiliza a conexão do chamador (leitura dentro
    da transação). Caso contrário, abre conexão autônoma.
    """
    owns_connection = cursor is None
    if owns_connection:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT COUNT(*) FROM notificacao_os
                WHERE os_id = ? AND tipo_evento = ? AND data_planejada = ?
                """,
                (int(os_id), tipo_evento, data_planejada),
            )
            return int((cursor.fetchone() or [0])[0] or 0) > 0
    else:
        cursor.execute(
            """
            SELECT COUNT(*) FROM notificacao_os
            WHERE os_id = ? AND tipo_evento = ? AND data_planejada = ?
            """,
            (int(os_id), tipo_evento, data_planejada),
        )
        return int((cursor.fetchone() or [0])[0] or 0) > 0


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
    if ja_notificado(os_id, tipo_evento, data_planejada, cursor=cursor):
        return None

    cursor.execute(
        """
        INSERT INTO notificacao_os
        (os_id, tipo_evento, canal, destinatario, data_planejada,
         data_tentativa, resultado, responsavel, resposta_cliente,
         tentativa_numero, documento_tipo, periodo_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
    )
    return notificacao_id


def atualizar_resultado_notificacao(notificacao_id: int, resultado: str, resposta_cliente: str | None = None) -> bool:
    """Atualiza o resultado de uma notificação já registrada."""
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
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
            cursor.execute(
                """
                SELECT id, os_id, cliente, telefone_cliente_whatsapp,
                       data_entrada_fisica, etapa, situacao_custodia,
                       dias_efetivos_acumulados, marco_inicio_ultimo_periodo,
                       destino_decisao, data_encerramento_administrativo
                FROM acompanhamento_os
                WHERE data_encerramento_administrativo IS NULL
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
        "SELECT data_encerramento_administrativo FROM acompanhamento_os WHERE os_id = ?",
        (int(os_id),),
    )
    row = cursor.fetchone()
    if not row:
        return False
    if row[0] is not None:
        # Já encerrado: idempotente, não faz nada de novo.
        return True

    cursor.execute(
        """
        UPDATE acompanhamento_os
        SET etapa = 'concluida',
            destino_decisao = ?,
            destino_executada = ?,
            data_encerramento_administrativo = ?,
            caminho_pdf_dossie = COALESCE(?, caminho_pdf_dossie),
            usuario_ultima_alteracao = ?,
            data_ultima_alteracao = ?
        WHERE os_id = ?
        """,
        (
            str(destino_decisao).strip(),
            int(1 if destino_executada else 0),
            _iso(agora),
            caminho_pdf_dossie,
            usuario,
            _iso(agora),
            int(os_id),
        ),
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

    cursor.execute(
        """
        UPDATE acompanhamento_os
        SET etapa = 'concluida',
            destino_decisao = ?,
            data_encerramento_administrativo = ?,
            caminho_pdf_dossie = ?,
            usuario_ultima_alteracao = ?,
            data_ultima_alteracao = ?
        WHERE os_id = ?
        """,
        (
            str(destino_decisao).strip(),
            _iso(agora),
            caminho_pdf_dossie,
            str(responsavel or "").strip() or None,
            _iso(agora),
            int(os_id),
        ),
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


def registrar_anexo_abandono(
    os_id: int,
    caminho_arquivo_origem: str,
    tipo: str | None,
    usuario: str | None,
    historico_id: int | None = None,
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
            cursor.execute(
                """
                INSERT INTO anexo_abandono
                (os_id, historico_id, nome_arquivo, caminho_arquivo, tipo, usuario, data_registro)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(os_id),
                    int(historico_id) if historico_id is not None else None,
                    nome_arquivo,
                    destino,
                    tipo,
                    str(usuario or ""),
                    _iso(agora),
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


def listar_anexos_abandono(os_id: int) -> list[dict[str, Any]]:
    """Lista os anexos registrados para uma O.S. de abandono."""
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, os_id, historico_id, nome_arquivo, caminho_arquivo,
                       tipo, usuario, data_registro
                FROM anexo_abandono
                WHERE os_id = ?
                ORDER BY data_registro DESC, id DESC
                """,
                (int(os_id),),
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


def listar_prorrogacoes_abandono(os_id: int) -> list[dict[str, Any]]:
    """Lista as prorrogações registradas para uma O.S. de abandono."""
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, os_id, contato_data_hora, justificativa,
                       prazo_concedido_dias_corridos, data_inicio_pausa,
                       data_fim_pausa, data_limite, dias_efetivos_no_inicio_da_pausa,
                       responsavel, situacao
                FROM prorrogacao_os
                WHERE os_id = ?
                ORDER BY id DESC
                """,
                (int(os_id),),
            )
            colunas = [d[0] for d in cursor.description]
            return [dict(zip(colunas, row)) for row in cursor.fetchall()]
    except Exception:
        logger.exception("Falha ao listar prorrogações da O.S. %s.", os_id)
        return []


def listar_notificacoes_abandono(os_id: int) -> list[dict[str, Any]]:
    """Lista as notificações registradas para uma O.S. de abandono."""
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, os_id, tipo_evento, canal, destinatario,
                       data_planejada, data_tentativa, resultado, responsavel,
                       resposta_cliente, tentativa_numero
                FROM notificacao_os
                WHERE os_id = ?
                ORDER BY id DESC
                """,
                (int(os_id),),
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


def obter_periodo_aberto(os_id: int, marco_dias: int) -> dict[str, Any] | None:
    """Retorna o período aberto para o dado O.S. e marco, se existir."""
    if not _marco_valido(marco_dias):
        return None
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, os_id, marco_dias, periodo_inicio, periodo_fim,
                       situacao, dias_efetivos_no_inicio, usuario,
                       data_ultima_alteracao
                FROM periodo_ausencia_retorno
                WHERE os_id = ? AND marco_dias = ? AND periodo_fim IS NULL
                ORDER BY id DESC LIMIT 1
                """,
                (int(os_id), int(marco_dias)),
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
) -> int | None:
    """Abre um período de ausência de retorno de forma idempotente.

    Só abre se o marco for válido e ainda não existir período aberto para
    esse (os_id, marco_dias). Não reabre períodos já encerrados.

    Retorna o id do período (existente ou recém-criado) ou None em caso de
    marco inválido.
    """
    if not _marco_valido(marco_dias):
        return None

    agora = _agora()
    periodo_existente = obter_periodo_aberto(os_id, marco_dias)
    if periodo_existente:
        return int(periodo_existente["id"])

    owns_connection = cursor is None
    if owns_connection:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            try:
                periodo_id = _executar_abrir_periodo_ausencia(
                    cursor, os_id, marco_dias, agora, dias_efetivos_no_inicio, usuario
                )
                conn.commit()
                return periodo_id
            except Exception:
                logger.exception("Falha ao abrir período de ausência da O.S. %s marco %s.", os_id, marco_dias)
                raise
    else:
        return _executar_abrir_periodo_ausencia(
            cursor, os_id, marco_dias, agora, dias_efetivos_no_inicio, usuario
        )


def _executar_abrir_periodo_ausencia(
    cursor,
    os_id: int,
    marco_dias: int,
    agora,
    dias_efetivos_no_inicio: float,
    usuario: str | None,
) -> int | None:
    """Corpo da abertura de período executado sobre um cursor existente."""
    # Verifica novamente dentro da transação (race condition)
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
         dias_efetivos_no_inicio, usuario, data_ultima_alteracao)
        VALUES (?, ?, ?, NULL, ?, ?, ?, ?)
        """,
        (
            int(os_id),
            int(marco_dias),
            _iso(agora),
            SITUACAO_ABERTO,
            float(dias_efetivos_no_inicio or 0),
            str(usuario or ""),
            _iso(agora),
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
                return _executar_atualizar_situacao_periodo(
                    cursor, periodo_id, situacao, usuario, agora
                )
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
                return _executar_vincular_notificacao_ao_periodo(
                    cursor, notificacao_id, periodo_id
                )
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

    # Registra a resposta no histórico da O.S.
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
        periodo_id=int(periodo_id),
        cursor=cursor,
    )
    return historico_id


def listar_periodos_ausencia(os_id: int) -> list[dict[str, Any]]:
    """Lista os períodos de ausência de retorno de uma O.S. em ordem cronológica."""
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, os_id, marco_dias, periodo_inicio, periodo_fim,
                       situacao, dias_efetivos_no_inicio, usuario,
                       data_ultima_alteracao
                FROM periodo_ausencia_retorno
                WHERE os_id = ?
                ORDER BY marco_dias ASC, periodo_inicio ASC, id ASC
                """,
                (int(os_id),),
            )
            colunas = [d[0] for d in cursor.description]
            return [dict(zip(colunas, row)) for row in cursor.fetchall()]
    except Exception:
        logger.exception("Falha ao listar períodos de ausência da O.S. %s.", os_id)
        return []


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
    if existe_acompanhamento_os(os_id):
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
    )
    return acompanhamento_id
