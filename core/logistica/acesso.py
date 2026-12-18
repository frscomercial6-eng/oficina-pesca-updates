# -*- coding: utf-8 -*-
"""Controle de acesso do módulo FRS Logística.

Reutiliza exclusivamente o mecanismo oficial de licenciamento
(``config.obter_status_acesso_centralizado``). Não implementa validação
paralela e é *fail-closed*: qualquer dado ausente, inconsistente ou erro de
consulta resulta em bloqueio.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import os
from pathlib import Path

import config
from config import get_logger

logger = get_logger()
_LICENCA_OPERACAO_VALIDADA: ContextVar[bool] = ContextVar(
    "licenca_operacao_logistica_validada", default=False
)
_LICENCA_FISCAL_VALIDADA: ContextVar[bool] = ContextVar(
    "licenca_operacao_fiscal_validada", default=False
)

MENSAGEM_LICENCA_INATIVA = (
    "Acesso à logística não autorizado: licença não ativa. "
    "Para utilizar o FRS Logística, favor contratar uma licença."
)

MENSAGEM_LICENCA_FISCAL_INATIVA = (
    "RECURSO BLOQUEADO\n\n"
    "A emissão integrada pelo ACBr e a Central de Notas Fiscais estão disponíveis somente para usuários com licença ativa e válida do FRS Oficina.\n\n"
    "Regularize ou ative sua licença para utilizar esses recursos."
)


class LicencaLogisticaInativa(PermissionError):
    """Bloqueio de operação logística por ausência de licença comercial ativa."""

    def __init__(self):
        super().__init__(MENSAGEM_LICENCA_INATIVA)


class LicencaFiscalInativa(PermissionError):
    """Bloqueio de operação fiscal (ACBr/Central) por ausência de licença comercial ativa."""

    def __init__(self):
        super().__init__(MENSAGEM_LICENCA_FISCAL_INATIVA)


def logistica_liberada() -> bool:
    """Indica se a licença vigente libera o módulo Logística.

    Regra (fail-closed):
    - ``licenca_ativa`` deve ser exatamente ``True``;
    - ``bloqueada`` deve ser exatamente ``False``;
    - a fonte oficial não pode classificar o estado como Trial;
    - novas modalidades comerciais ativas não entram em allowlist e são
      liberadas pela validação oficial.

    Qualquer exceção, ausência de dicionário ou campo inconsistente bloqueia.
    """
    try:
        status = config.obter_status_acesso_centralizado_rapido()
    except Exception as exc:  # fail-closed: erro na consulta bloqueia
        logger.warning("Falha ao consultar licenciamento para a Logística: %s", exc)
        return False

    if not isinstance(status, dict):
        return False

    if status.get("licenca_ativa") is not True:
        return False
    if status.get("bloqueada") is not False:
        return False

    tipo = str(status.get("tipo") or "").strip().upper()
    if not tipo or tipo in {
        "TRIAL",
        "INATIVA",
        "EXPIRADA",
        "SUSPENSA",
        "SUSPENSO",
    }:
        return False

    return True


def pode_acessar_logistica(role: str) -> bool:
    """Permite qualquer perfil quando a licença oficial está ativa."""
    _ = role
    return logistica_liberada()


def pode_abrir_interface_logistica_visual() -> bool:
    """Libera somente a UI em auditoria visual com banco sintético validado."""
    if os.environ.get("OFP_VISUAL_AUDIT") != "1":
        return False
    try:
        import rede_validacao

        if not rede_validacao.auditoria_visual_ativa():
            return False
        raiz = Path(os.environ["OFP_VISUAL_AUDIT_ROOT"]).resolve()
        banco = Path(config.CAMINHO_BANCO).resolve()
        if os.path.commonpath((str(raiz), str(banco))) != str(raiz):
            return False
        esperado = raiz / "oficina_visual.db"
        if os.path.normcase(str(banco)) != os.path.normcase(str(esperado)):
            return False
        with config.get_db_connection() as conn:
            row = conn.execute(
                """
                SELECT valor FROM configuracoes
                WHERE chave = 'visual_audit_synthetic_v1'
                """
            ).fetchone()
        return bool(row and str(row[0]) == "1")
    except Exception:
        logger.warning(
            "Contexto de auditoria visual não autorizado para a interface logística."
        )
        return False


def pode_abrir_interface_logistica(role: str) -> bool:
    """Autoriza UI por licença normal ou pelo contexto visual validado."""
    return pode_acessar_logistica(role) or pode_abrir_interface_logistica_visual()


def exigir_licenca_logistica() -> None:
    """Valida licença no momento da operação, sem confiar na abertura da UI."""
    if _LICENCA_OPERACAO_VALIDADA.get():
        return
    if not logistica_liberada():
        raise LicencaLogisticaInativa()


@contextmanager
def licenca_logistica_validada():
    """Valida uma vez e compartilha o resultado apenas nesta chamada síncrona."""
    exigir_licenca_logistica()
    token = _LICENCA_OPERACAO_VALIDADA.set(True)
    try:
        yield
    finally:
        _LICENCA_OPERACAO_VALIDADA.reset(token)


def licenca_fiscal_permitida() -> bool:
    """Regra única de elegibilidade para ACBr e Central de Notas Fiscais.

    Reutiliza a regra validada da Central Logística (``logistica_liberada``),
    baseada exclusivamente em ``config.obter_status_acesso_centralizado_rapido``.
    Não cria regra paralela de licenciamento.

    A auditoria visual NÃO pode simular licença válida nem contornar essa regra.
    """
    return logistica_liberada()


def pode_exibir_interface_fiscal_visual() -> bool:
    """Permite apenas a exibição da UI fiscal em auditoria visual com banco sintético validado.

    NÃO autoriza operações fiscais reais, apenas a visualização da interface.
    """
    try:
        return pode_abrir_interface_logistica_visual()
    except Exception:
        return False


def pode_abrir_interface_fiscal(role: str) -> bool:
    """Autoriza abertura da interface fiscal (ACBr/Central) por licença normal.

    Diferente da Logística, NÃO permite abertura via auditoria visual.
    A auditoria visual pode exibir a UI mas não autoriza operações.
    """
    _ = role
    return licenca_fiscal_permitida()


def exigir_licenca_fiscal() -> None:
    """Valida licença fiscal no momento da operação, sem confiar na abertura da UI.

    Levanta LicencaFiscalInativa com mensagem padronizada se não houver licença válida.
    """
    if _LICENCA_FISCAL_VALIDADA.get():
        return
    if not licenca_fiscal_permitida():
        raise LicencaFiscalInativa()


@contextmanager
def licenca_fiscal_validada():
    """Valida licença fiscal uma vez e compartilha o resultado apenas nesta chamada síncrona."""
    exigir_licenca_fiscal()
    token = _LICENCA_FISCAL_VALIDADA.set(True)
    try:
        yield
    finally:
        _LICENCA_FISCAL_VALIDADA.reset(token)