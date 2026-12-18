# -*- coding: utf-8 -*-
"""Regras de negócio do módulo FRS Logística.

Orquestração de cotação, contratação de etiqueta, rastreamento e cancelamento
delegada para ``core.logistica.frete``, que por sua vez chama os adapters de
provedor (SuperFrete, Melhor Envio, Correios).
"""

from __future__ import annotations

import json
import math
from typing import Any

from config import get_logger

logger = get_logger()

# Provedores suportados. Correios mantém apenas rastreamento/manual.
PROVIDERS_SUPORTADOS = ("superfrete", "melhor_envio", "correios")

# Ciclo de vida do envio (strings estáveis para persistência).
STATUS_RASCUNHO = "RASCUNHO"
STATUS_COTADO = "COTADO"
STATUS_CONTRATADO = "CONTRATADO"
STATUS_ETIQUETA_GERADA = "ETIQUETA_GERADA"
STATUS_POSTADO = "POSTADO"
STATUS_EM_TRANSITO = "EM_TRANSITO"
STATUS_ENTREGUE = "ENTREGUE"
STATUS_CANCELADO = "CANCELADO"
STATUS_ERRO = "ERRO"

STATUS_VALIDOS = frozenset(
    {
        STATUS_RASCUNHO,
        STATUS_COTADO,
        STATUS_CONTRATADO,
        STATUS_ETIQUETA_GERADA,
        STATUS_POSTADO,
        STATUS_EM_TRANSITO,
        STATUS_ENTREGUE,
        STATUS_CANCELADO,
        STATUS_ERRO,
    }
)

OPERACAO_RASCUNHO = "RASCUNHO"
OPERACAO_COTADO = "COTADO"
OPERACAO_ENTREGA_PROPRIA = "ENTREGA_PROPRIA"
OPERACAO_CARTA_INICIADA = "CARTA_INICIADA"
OPERACAO_CARTA_DESCONHECIDA = "CARTA_DESCONHECIDA"
OPERACAO_CARTA_CRIADA = "CARTA_CRIADA"
OPERACAO_CHECKOUT_INICIADO = "CHECKOUT_INICIADO"
OPERACAO_CHECKOUT_DESCONHECIDO = "CHECKOUT_DESCONHECIDO"
OPERACAO_PAGO = "PAGO"
OPERACAO_ETIQUETA_GERADA = "ETIQUETA_GERADA"
OPERACAO_VINCULADO = "VINCULADO"
OPERACAO_PENDENTE_CONCILIACAO = "PENDENTE_CONCILIACAO"
OPERACAO_FALHA = "FALHA"
OPERACAO_CANCELADO = "CANCELADO"

OPERACOES_VALIDAS = frozenset(
    {
        OPERACAO_RASCUNHO,
        OPERACAO_COTADO,
        OPERACAO_ENTREGA_PROPRIA,
        OPERACAO_CARTA_INICIADA,
        OPERACAO_CARTA_DESCONHECIDA,
        OPERACAO_CARTA_CRIADA,
        OPERACAO_CHECKOUT_INICIADO,
        OPERACAO_CHECKOUT_DESCONHECIDO,
        OPERACAO_PAGO,
        OPERACAO_ETIQUETA_GERADA,
        OPERACAO_VINCULADO,
        OPERACAO_PENDENTE_CONCILIACAO,
        OPERACAO_FALHA,
        OPERACAO_CANCELADO,
    }
)

_TRANSICOES_OPERACAO = {
    OPERACAO_RASCUNHO: frozenset(
        {OPERACAO_COTADO, OPERACAO_FALHA, OPERACAO_CANCELADO}
    ),
    OPERACAO_ENTREGA_PROPRIA: frozenset(
        {OPERACAO_VINCULADO, OPERACAO_FALHA, OPERACAO_CANCELADO}
    ),
    OPERACAO_COTADO: frozenset(
        {OPERACAO_CARTA_INICIADA, OPERACAO_FALHA, OPERACAO_CANCELADO}
    ),
    OPERACAO_CARTA_INICIADA: frozenset(
        {
            OPERACAO_CARTA_DESCONHECIDA,
            OPERACAO_CARTA_CRIADA,
            OPERACAO_FALHA,
            OPERACAO_CANCELADO,
        }
    ),
    OPERACAO_CARTA_DESCONHECIDA: frozenset(
        {
            OPERACAO_CARTA_CRIADA,
            OPERACAO_PENDENTE_CONCILIACAO,
            OPERACAO_FALHA,
            OPERACAO_CANCELADO,
        }
    ),
    OPERACAO_CARTA_CRIADA: frozenset(
        {OPERACAO_CHECKOUT_INICIADO, OPERACAO_FALHA, OPERACAO_CANCELADO}
    ),
    OPERACAO_CHECKOUT_INICIADO: frozenset(
        {
            OPERACAO_CHECKOUT_DESCONHECIDO,
            OPERACAO_PAGO,
            OPERACAO_FALHA,
            OPERACAO_CANCELADO,
        }
    ),
    OPERACAO_CHECKOUT_DESCONHECIDO: frozenset(
        {
            OPERACAO_PAGO,
            OPERACAO_PENDENTE_CONCILIACAO,
            OPERACAO_FALHA,
            OPERACAO_CANCELADO,
        }
    ),
    OPERACAO_PAGO: frozenset(
        {
            OPERACAO_ETIQUETA_GERADA,
            OPERACAO_PENDENTE_CONCILIACAO,
            OPERACAO_FALHA,
            OPERACAO_CANCELADO,
        }
    ),
    OPERACAO_ETIQUETA_GERADA: frozenset(
        {
            OPERACAO_VINCULADO,
            OPERACAO_PENDENTE_CONCILIACAO,
            OPERACAO_FALHA,
            OPERACAO_CANCELADO,
        }
    ),
    OPERACAO_VINCULADO: frozenset({OPERACAO_CANCELADO}),
    OPERACAO_PENDENTE_CONCILIACAO: frozenset(
        {
            OPERACAO_CARTA_CRIADA,
            OPERACAO_PAGO,
            OPERACAO_ETIQUETA_GERADA,
            OPERACAO_VINCULADO,
            OPERACAO_FALHA,
            OPERACAO_CANCELADO,
        }
    ),
    OPERACAO_FALHA: frozenset({OPERACAO_CANCELADO}),
    OPERACAO_CANCELADO: frozenset(),
}


def validar_operacao(estado: str) -> tuple[bool, str]:
    """Verifica se o estado pertence ao ciclo persistente da operação."""
    normalizado = str(estado or "").strip().upper()
    if normalizado not in OPERACOES_VALIDAS:
        return False, f"Estado de operação inválido: {estado!r}."
    return True, ""


def transicao_operacao_permitida(origem: str, destino: str) -> tuple[bool, str]:
    """Verifica se a transição entre estados é permitida."""
    origem_norm = str(origem or "").strip().upper()
    destino_norm = str(destino or "").strip().upper()
    ok, msg = validar_operacao(origem_norm)
    if not ok:
        return False, msg
    ok, msg = validar_operacao(destino_norm)
    if not ok:
        return False, msg
    if origem_norm == destino_norm:
        return False, "O estado de origem é igual ao destino."
    if destino_norm not in _TRANSICOES_OPERACAO[origem_norm]:
        return False, f"Transição inválida: {origem_norm} -> {destino_norm}."
    return True, ""


def normalizar_provider(provider: str) -> str:
    """Normaliza o identificador do provedor."""
    return str(provider or "").strip().lower()


def validar_provider(provider: str) -> tuple[bool, str]:
    """Verifica se o provedor é suportado."""
    if normalizar_provider(provider) not in PROVIDERS_SUPORTADOS:
        return False, f"Provedor não suportado: {provider!r}."
    return True, ""


def validar_status(status_envio: str) -> tuple[bool, str]:
    """Verifica se o status é conhecido."""
    if str(status_envio or "").strip().upper() not in STATUS_VALIDOS:
        return False, f"Status de envio inválido: {status_envio!r}."
    return True, ""


def validar_dados_envio(dados: dict[str, Any]) -> tuple[bool, str]:
    """Valida dados mínimos de um envio antes de persistir."""
    provider = normalizar_provider(dados.get("provider", ""))
    if not provider:
        return False, "Provider é obrigatório."
    ok, msg = validar_provider(provider)
    if not ok:
        return False, msg

    status = str(dados.get("status_envio", "") or "").strip().upper()
    if status:
        ok, msg = validar_status(status)
        if not ok:
            return False, msg

    return True, ""


def serializar_payload(payload: Any) -> str:
    """Serializa um payload em JSON de forma determinística."""
    try:
        return json.dumps(payload or {}, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        return json.dumps({"repr": str(payload)}, ensure_ascii=False)


# ---------------------------------------------------------------------------
#  Volumes / pacotes (peso e dimensões)
#
#  Unidades fixas: peso em kg; dimensões em cm. Cada volume é um item da lista
#  ``volumes`` dentro de ``dims_json``. A validação é explícita e só deve ser
#  exigida no contexto de envio por transportadora (retirada/entrega própria
#  não exigem peso/dimensões).
# ---------------------------------------------------------------------------

#: Campos numéricos obrigatórios de um volume (todos > 0).
_CAMPOS_VOLUME = ("peso_kg", "altura_cm", "largura_cm", "comprimento_cm")


def _numero_positivo(valor: Any) -> tuple[bool, float | None, str]:
    """Valida um número estritamente positivo e finito.

    Rejeita booleanos, texto não numérico, ``NaN``, infinito, zero e negativos.
    Retorna ``(ok, valor_float, mensagem)``.
    """
    if isinstance(valor, bool):
        return False, None, "Valor booleano não é aceito como número."
    if isinstance(valor, (int, float)):
        try:
            numero = float(valor)
        except OverflowError:
            return False, None, "Valor numérico fora do intervalo suportado."
    elif isinstance(valor, str):
        texto = valor.strip()
        if not texto:
            return False, None, "Valor numérico ausente."
        try:
            numero = float(texto)
        except (TypeError, ValueError, OverflowError):
            return False, None, f"Texto não numérico: {valor!r}."
    else:
        return False, None, f"Tipo inválido para número: {type(valor).__name__}."

    if not math.isfinite(numero):
        return False, None, "Valor não finito (NaN/infinito) não é aceito."
    if numero <= 0:
        return False, None, "Valor deve ser maior que zero."
    return True, numero, ""


def validar_volume(volume: Any) -> tuple[bool, str]:
    """Valida um único volume (dict). Retorna ``(ok, mensagem)``.

    Exige ``peso_kg``, ``altura_cm``, ``largura_cm`` e ``comprimento_cm`` > 0.
    ``tipo_embalagem`` é opcional.
    """
    if not isinstance(volume, dict):
        return False, "Volume deve ser um dicionário."

    for campo in _CAMPOS_VOLUME:
        if campo not in volume:
            return False, f"Campo obrigatório ausente: {campo}."
        ok, _valor, msg = _numero_positivo(volume.get(campo))
        if not ok:
            return False, f"{campo}: {msg}"

    return True, ""


def normalizar_volume(volume: Any) -> dict[str, Any]:
    """Normaliza um volume válido, preservando a precisão original.

    Levanta ``ValueError`` se o volume for inválido.
    """
    ok, msg = validar_volume(volume)
    if not ok:
        raise ValueError(msg)

    return {
        "peso_kg": float(volume["peso_kg"]),
        "altura_cm": float(volume["altura_cm"]),
        "largura_cm": float(volume["largura_cm"]),
        "comprimento_cm": float(volume["comprimento_cm"]),
        "tipo_embalagem": str(volume.get("tipo_embalagem") or "").strip(),
    }


def normalizar_volumes(volumes: Any) -> list[dict[str, Any]]:
    """Normaliza uma lista de volumes, preservando a ordem e a precisão.

    Levanta ``ValueError`` se a lista não for uma lista ou se algum volume for
    inválido. Não inventa dados.
    """
    if not isinstance(volumes, (list, tuple)):
        raise ValueError("Volumes deve ser uma lista.")
    return [normalizar_volume(v) for v in volumes]


def calcular_peso_total(volumes: Any) -> float:
    """Soma os pesos (kg) dos volumes. Levanta ``ValueError`` se inválido."""
    return float(sum(v["peso_kg"] for v in normalizar_volumes(volumes)))


def calcular_quantidade_volumes(volumes: Any) -> int:
    """Retorna a quantidade de volumes (itens da lista)."""
    return len(normalizar_volumes(volumes))


def serializar_volumes(volumes: Any) -> str:
    """Serializa os volumes no contrato canônico ``{"volumes": [...]}`` (JSON).

    Não inclui quantidade nem peso total (derivados da lista). Levanta
    ``ValueError`` se algum volume for inválido.
    """
    normalizados = normalizar_volumes(volumes)
    return json.dumps(
        {"volumes": normalizados}, ensure_ascii=False, sort_keys=True
    )


def desserializar_volumes(dims_json: Any) -> list[dict[str, Any]]:
    """Desserializa ``dims_json`` em lista de volumes, de forma tolerante.

    JSON vazio, inválido ou de tipo incompatível retorna ``[]`` (ausência de
    volumes), sem inventar dados e sem apagar/sobrescrever nada. Não converte
    peso legado em volume.
    """
    if dims_json is None:
        return []
    if isinstance(dims_json, (list, tuple)):
        dados = dims_json
    elif isinstance(dims_json, str):
        texto = dims_json.strip()
        if not texto:
            return []
        try:
            dados = json.loads(texto)
        except (TypeError, ValueError):
            return []
    else:
        return []

    if isinstance(dados, dict):
        dados = dados.get("volumes", [])
    if not isinstance(dados, (list, tuple)):
        return []

    volumes: list[dict[str, Any]] = []
    for item in dados:
        if isinstance(item, dict):
            volumes.append(dict(item))
    return volumes


def validar_volumes_envio(volumes: Any) -> tuple[bool, str]:
    """Valida volumes no contexto de envio por transportadora.

    A lista não pode ser vazia. Retorna ``(ok, mensagem)``. Não deve ser usada
    para retirada pelo cliente ou entrega própria.
    """
    if not isinstance(volumes, (list, tuple)) or len(volumes) == 0:
        return False, "Informe ao menos um volume para envio por transportadora."
    try:
        normalizar_volumes(volumes)
    except ValueError as e:
        return False, str(e)
    return True, ""


# ---------------------------------------------------------------------------
#  Orquestração
# ---------------------------------------------------------------------------

def cotar_frete(dados_cotacao: dict[str, Any]) -> dict[str, Any]:
    """Cotar frete no provedor selecionado."""
    from core.logistica.frete import cotar_frete as _cotar

    return _cotar(dados_cotacao)


def criar_etiqueta(envio: dict[str, Any]) -> dict[str, Any]:
    """Contratar etiqueta no provedor selecionado."""
    from core.logistica.frete import criar_etiqueta as _criar

    return _criar(envio)


def rastrear_envio(envio: dict[str, Any]) -> dict[str, Any]:
    """Consultar rastreamento no provedor selecionado."""
    from core.logistica.frete import rastrear_envio as _rastrear

    return _rastrear(envio)


def cancelar_envio(envio: dict[str, Any]) -> dict[str, Any]:
    """Solicitar cancelamento externo no provedor selecionado."""
    from core.logistica.frete import cancelar_envio as _cancelar

    return _cancelar(envio)