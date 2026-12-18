"""Testes isolados de manutenção preventiva: cálculo e fluxo de finalização.

Não toca em dados reais; usa banco em memória e a função centralizada
calcular_proxima_revisao_mp.
"""

import json
import sqlite3
from datetime import datetime
from unittest.mock import patch

import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "core"))
from os_service import calcular_proxima_revisao_mp  # noqa: E402


# ---------------------------------------------------------------------------
# Cálculo da próxima revisão por intervalo
# ---------------------------------------------------------------------------

def test_calculo_12_meses_os_1002():
    """OS 1002: finalizada em 18/11/2026, intervalo 12 meses -> 18/11/2027."""
    assert calcular_proxima_revisao_mp("12_meses", None, "18/11/2026") == "18/11/2027"


def test_calculo_3_meses():
    assert calcular_proxima_revisao_mp("3_meses", None, "18/11/2026") == "18/02/2027"


def test_calculo_6_meses():
    assert calcular_proxima_revisao_mp("6_meses", None, "18/11/2026") == "18/05/2027"


def test_calculo_personalizado():
    assert calcular_proxima_revisao_mp("personalizado", 9, "18/11/2026") == "18/08/2027"


def test_calculo_personalizado_sem_meses_retorna_none():
    assert calcular_proxima_revisao_mp("personalizado", None, "18/11/2026") is None


def test_calculo_sem_intervalo_retorna_none():
    assert calcular_proxima_revisao_mp("sem_recomendacao", None, "18/11/2026") is None


def test_calculo_formato_sem_horario():
    """A próxima revisão deve ser apenas data (DD/MM/YYYY), sem horário."""
    resultado = calcular_proxima_revisao_mp("12_meses", None, "18/11/2026")
    assert resultado == "18/11/2027"
    assert " " not in resultado
    assert len(resultado) == 10


# ---------------------------------------------------------------------------
# Fluxo de finalização com banco em memória (simula gestao_os.py:aplicar)
# ---------------------------------------------------------------------------

def _criar_banco_teste():
    conn = sqlite3.connect(":memory:")
    conn.execute(
        """
        CREATE TABLE orcamentos_aguardo (
            id INTEGER PRIMARY KEY, cliente TEXT, equipamento TEXT, defeito TEXT,
            status TEXT, data TEXT, itens_detalhes TEXT, dados_adicionais TEXT,
            status_entrega TEXT, data_finalizacao TEXT, data_entrega TEXT,
            manutencao_preventiva TEXT
        )
        """
    )
    return conn


def _inserir_os(conn, os_id, mp_json=None, status="AGUARDANDO", data_finalizacao=None):
    conn.execute(
        """
        INSERT INTO orcamentos_aguardo
        (id, cliente, equipamento, defeito, status, data, itens_detalhes,
         dados_adicionais, status_entrega, data_finalizacao, data_entrega,
         manutencao_preventiva)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            os_id, "CLIENTE TESTE", "CARRETILHA", "TRAVA", status, "18/11/2026",
            json.dumps([["M.O", "1", "180.00", "180.00", "ATIVO"]]),
            json.dumps({"modo_os_por_cliente": True}),
            "PENDENTE", data_finalizacao, None, mp_json,
        ),
    )
    conn.commit()


def _simular_finalizacao(conn, os_id):
    """Replica a lógica de gestao_os.py:aplicar para FINALIZADO."""
    cursor = conn.cursor()
    data_finalizacao = "18/11/2026"
    data_hora_finalizacao = "2026-11-18 09:37:33"

    cursor.execute(
        "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id = ?",
        (os_id,),
    )
    row = cursor.fetchone()
    manutencao_preventiva = {}
    if row and row[0]:
        try:
            manutencao_preventiva = json.loads(row[0])
        except Exception:
            manutencao_preventiva = {}

    manutencao = manutencao_preventiva.get("manutencao", {}) if isinstance(manutencao_preventiva, dict) else {}
    tipo_intervalo = str(manutencao.get("tipo_intervalo", ""))
    meses = manutencao.get("meses")

    from core.os_service import calcular_proxima_revisao_mp
    proxima_revisao = calcular_proxima_revisao_mp(tipo_intervalo, meses, data_finalizacao)

    if "manutencao" not in manutencao_preventiva:
        manutencao_preventiva["manutencao"] = {}
    manutencao_preventiva["manutencao"]["data_hora_finalizacao"] = data_hora_finalizacao
    manutencao_preventiva["manutencao"]["proxima_revisao"] = proxima_revisao

    cursor.execute(
        """
        UPDATE orcamentos_aguardo
        SET status = ?, data_finalizacao = ?, manutencao_preventiva = ?
        WHERE id = ?
        """,
        ("FINALIZADO", data_finalizacao, json.dumps(manutencao_preventiva, ensure_ascii=False), os_id),
    )
    conn.commit()


def test_fluxo_finalizacao_12_meses_grava_proxima_revisao():
    """Fluxo completo: finalização com 12 meses grava proxima_revisao."""
    conn = _criar_banco_teste()
    mp_inicial = json.dumps({
        "aprovacao": {"data_hora": "2026-11-18 09:36:17", "canal": "whatsapp"},
        "manutencao": {"tipo_intervalo": "12_meses", "meses": None},
    })
    _inserir_os(conn, 1002, mp_json=mp_inicial)

    _simular_finalizacao(conn, 1002)

    mp_salva = conn.execute(
        "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id = 1002"
    ).fetchone()[0]
    mp = json.loads(mp_salva)

    assert mp["manutencao"]["proxima_revisao"] == "18/11/2027"
    assert mp["manutencao"]["data_hora_finalizacao"] == "2026-11-18 09:37:33"
    assert mp["aprovacao"]["data_hora"] == "2026-11-18 09:36:17"  # preservado
    assert mp["aprovacao"]["canal"] == "whatsapp"  # preservado
    assert mp["manutencao"]["tipo_intervalo"] == "12_meses"  # preservado


def test_fluxo_finalizacao_3_meses():
    conn = _criar_banco_teste()
    mp_inicial = json.dumps({
        "aprovacao": {"data_hora": "2026-11-18 09:36:17", "canal": "whatsapp"},
        "manutencao": {"tipo_intervalo": "3_meses", "meses": None},
    })
    _inserir_os(conn, 1003, mp_json=mp_inicial)
    _simular_finalizacao(conn, 1003)
    mp = json.loads(conn.execute(
        "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id = 1003"
    ).fetchone()[0])
    assert mp["manutencao"]["proxima_revisao"] == "18/02/2027"


def test_fluxo_finalizacao_6_meses():
    conn = _criar_banco_teste()
    mp_inicial = json.dumps({
        "aprovacao": {"data_hora": "2026-11-18 09:36:17", "canal": "whatsapp"},
        "manutencao": {"tipo_intervalo": "6_meses", "meses": None},
    })
    _inserir_os(conn, 1004, mp_json=mp_inicial)
    _simular_finalizacao(conn, 1004)
    mp = json.loads(conn.execute(
        "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id = 1004"
    ).fetchone()[0])
    assert mp["manutencao"]["proxima_revisao"] == "18/05/2027"


def test_fluxo_finalizacao_personalizado():
    conn = _criar_banco_teste()
    mp_inicial = json.dumps({
        "aprovacao": {"data_hora": "2026-11-18 09:36:17", "canal": "whatsapp"},
        "manutencao": {"tipo_intervalo": "personalizado", "meses": 9},
    })
    _inserir_os(conn, 1005, mp_json=mp_inicial)
    _simular_finalizacao(conn, 1005)
    mp = json.loads(conn.execute(
        "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id = 1005"
    ).fetchone()[0])
    assert mp["manutencao"]["proxima_revisao"] == "18/08/2027"


def test_fluxo_finalizacao_sem_intervalo_proxima_revisao_none():
    conn = _criar_banco_teste()
    mp_inicial = json.dumps({
        "aprovacao": {"data_hora": "2026-11-18 09:36:17", "canal": "whatsapp"},
        "manutencao": {"tipo_intervalo": "sem_recomendacao", "meses": None},
    })
    _inserir_os(conn, 1006, mp_json=mp_inicial)
    _simular_finalizacao(conn, 1006)
    mp = json.loads(conn.execute(
        "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id = 1006"
    ).fetchone()[0])
    assert mp["manutencao"]["proxima_revisao"] is None


def test_fluxo_finalizacao_preserva_campos_existentes():
    """Campos existentes no JSON devem ser preservados na finalização."""
    conn = _criar_banco_teste()
    mp_inicial = json.dumps({
        "aprovacao": {"data_hora": "2026-11-18 09:36:17", "canal": "whatsapp"},
        "manutencao": {
            "tipo_intervalo": "12_meses",
            "meses": None,
            "outro_campo_existente": "valor_qualquer",
        },
    })
    _inserir_os(conn, 1007, mp_json=mp_inicial)
    _simular_finalizacao(conn, 1007)
    mp = json.loads(conn.execute(
        "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id = 1007"
    ).fetchone()[0])
    assert mp["aprovacao"]["data_hora"] == "2026-11-18 09:36:17"
    assert mp["aprovacao"]["canal"] == "whatsapp"
    assert mp["manutencao"]["tipo_intervalo"] == "12_meses"
    assert mp["manutencao"]["outro_campo_existente"] == "valor_qualquer"
    assert mp["manutencao"]["proxima_revisao"] == "18/11/2027"
