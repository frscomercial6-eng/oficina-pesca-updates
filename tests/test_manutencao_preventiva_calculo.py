from datetime import datetime
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "core"))
from os_service import _adicionar_meses  # noqa: E402


def _calcular_proxima(data_finalizacao: str, tipo_intervalo: str, meses: int | None) -> str | None:
    """Replica a lógica de cálculo de gestao_os.py:aplicar (linhas 295-309)."""
    meses_map = {"3_meses": 3, "6_meses": 6, "12_meses": 12}
    meses_efetivos = meses_map.get(tipo_intervalo, meses)
    if not meses_efetivos:
        return None
    data_fin = datetime.strptime(data_finalizacao, "%d/%m/%Y")
    data_fin_str = data_fin.strftime("%Y-%m-%d")
    prox = _adicionar_meses(data_fin_str, meses_efetivos)
    return datetime.strptime(prox, "%Y-%m-%d").strftime("%d/%m/%Y")


def test_adicionar_meses_12_meses():
    assert _adicionar_meses("2026-11-18", 12) == "2027-11-18"


def test_adicionar_meses_6_meses():
    assert _adicionar_meses("2026-11-18", 6) == "2027-05-18"


def test_adicionar_meses_3_meses():
    assert _adicionar_meses("2026-11-18", 3) == "2027-02-18"


def test_adicionar_meses_personalizado():
    assert _adicionar_meses("2026-11-18", 9) == "2027-08-18"


def test_adicionar_meses_fim_de_mes():
    # 2026-11-30 + 1 mes = 2026-12-30 (não 31, pois dezembro tem 31 mas respeita o dia de origem)
    assert _adicionar_meses("2026-11-30", 1) == "2026-12-30"
    # 2026-01-31 + 1 mes = 2026-02-28 (fevereiro nao tem 31)
    assert _adicionar_meses("2026-01-31", 1) == "2026-02-28"


def test_calculo_os_1002_12_meses():
    """OS 1002: finalizada em 18/11/2026, intervalo 12 meses -> 18/11/2027."""
    resultado = _calcular_proxima("18/11/2026", "12_meses", None)
    assert resultado == "18/11/2027"


def test_calculo_3_meses():
    resultado = _calcular_proxima("18/11/2026", "3_meses", None)
    assert resultado == "18/02/2027"


def test_calculo_6_meses():
    resultado = _calcular_proxima("18/11/2026", "6_meses", None)
    assert resultado == "18/05/2027"


def test_calculo_personalizado():
    resultado = _calcular_proxima("18/11/2026", "personalizado", 9)
    assert resultado == "18/08/2027"


def test_calculo_sem_intervalo_retorna_none():
    resultado = _calcular_proxima("18/11/2026", "sem_recomendacao", None)
    assert resultado is None


def test_calculo_personalizado_sem_meses_retorna_none():
    resultado = _calcular_proxima("18/11/2026", "personalizado", None)
    assert resultado is None
