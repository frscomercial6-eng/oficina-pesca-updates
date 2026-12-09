# -*- coding: utf-8 -*-
"""Modelos de dados do módulo FRS Logística.

Apenas estruturas locais (dataclasses) usadas pela camada de serviço e
repositório. Não contêm credenciais nem segredos.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from typing import Any


@dataclass
class Envio:
    """Representa um envio logístico vinculado (opcionalmente) a uma O.S."""

    id: int | None = None
    os_id: int | None = None
    source_type: str = ""
    source_id: int | None = None
    provider: str = ""
    provider_shipment_id: str = ""
    transportadora: str = ""
    servico: str = ""
    codigo_rastreio: str = ""
    tracking_url: str = ""
    valor_frete: float = 0.0
    valor_cotado: float = 0.0
    valor_cobrado_cliente: float = 0.0
    custo_real_transportadora: float = 0.0
    custo_estimado: float = 0.0
    custo_confirmado_estado: str = ""
    custo_confirmado_origem: str = ""
    resultado_frete: float = 0.0
    peso: float = 0.0
    dims_json: str = ""
    status_envio: str = ""
    data_envio: str = ""
    previsao_entrega: str = ""
    quote_id: str = ""
    label_url: str = ""
    modalidade_entrega: str = ""
    destinatario_json: str = ""
    contratado_em: str = ""
    cancelado_em: str = ""
    payload_json: str = ""
    criado_em: str = ""
    atualizado_em: str = ""
    equipamento_id: str = ""
    operation_id: str = ""
    draft_operation_id: str = ""
    draft_context_hash: str = ""
    valor_repassado_cliente: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, dados: dict[str, Any]) -> "Envio":
        conhecidos = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in (dados or {}).items() if k in conhecidos})


@dataclass
class OperacaoLogistica:
    """Operação logística persistente usada para correlacionar contratação e origem."""

    id: int | None = None
    operation_id: str = ""
    source_type: str = ""
    source_id: int | None = None
    provider: str = ""
    state: str = ""
    payload_json: str = ""
    payload_hash: str = ""
    provider_operation_id: str = ""
    contratado_em: str = ""
    atualizado_em: str = ""
    criado_em: str = ""
    equipamento_id: str = ""
    draft_operation_id: str = ""
    draft_context_hash: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, dados: dict[str, Any]) -> "OperacaoLogistica":
        conhecidos = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in (dados or {}).items() if k in conhecidos})


@dataclass
class EventoEnvio:
    """Evento de rastreio recebido (idempotente por provider + event_id)."""

    id: int | None = None
    provider: str = ""
    event_id: str = ""
    status: str = ""
    payload_json: str = ""
    recebido_em: str = ""
    processado: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, dados: dict[str, Any]) -> "EventoEnvio":
        conhecidos = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in (dados or {}).items() if k in conhecidos})


@dataclass
class ConfigLogistica:
    """Configuração NÃO secreta de logística (chave/valor).

    Nunca armazene tokens, senhas ou chaves privadas aqui.
    """

    chave: str = ""
    valor: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, dados: dict[str, Any]) -> "ConfigLogistica":
        conhecidos = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in (dados or {}).items() if k in conhecidos})


@dataclass
class Volume:
    """Representa um volume físico de um envio.

    Unidades fixas: peso em quilogramas (kg) e dimensões em centímetros (cm).
    ``tipo_embalagem`` é opcional. A validação de positividade é feita na
    camada de serviço; esta estrutura apenas carrega os dados.
    """

    peso_kg: float
    altura_cm: float
    largura_cm: float
    comprimento_cm: float
    tipo_embalagem: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, dados: dict[str, Any]) -> "Volume":
        return cls(
            peso_kg=dados.get("peso_kg"),
            altura_cm=dados.get("altura_cm"),
            largura_cm=dados.get("largura_cm"),
            comprimento_cm=dados.get("comprimento_cm"),
            tipo_embalagem=str(dados.get("tipo_embalagem") or ""),
        )


@dataclass
class EquipamentoTransportado:
    """Equipamento principal efetivamente selecionado para transporte.

    ``ref`` é posicional e temporário (``equip-N``); ``assinatura`` é a
    impressão digital determinística dos dados relevantes da O.S.
    """

    ref: str
    assinatura: str
    descricao: str = ""
    defeito: str = ""
    quantidade: int = 1
    valor_comercial: float | None = None
    valor_declarado: float | None = None
    valor_segurado: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ItemSolto:
    """Mercadoria física solta que acompanha a remessa.

    ``ref`` é temporário no formato ``equip-N:item-N``. ``condicao`` é sempre
    ``SOLTO`` para itens incluídos nesta lista.
    """

    ref: str
    equip_origem: str
    descricao: str = ""
    quantidade: int = 1
    valor_comercial: float | None = None
    valor_declarado: float | None = None
    valor_segurado: float | None = None
    condicao: str = "SOLTO"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ConteudoFisico:
    """Conteúdo físico selecionado de uma remessa (em memória)."""

    os_id: int | None = None
    equipamentos_transportados: list[EquipamentoTransportado] = field(
        default_factory=list
    )
    itens_soltos: list[ItemSolto] = field(default_factory=list)
    quantidade_mercadorias: int = 0
    valores: dict[str, Any] = field(default_factory=dict)
    pendencias: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "os_id": self.os_id,
            "equipamentos_transportados": [
                e.to_dict() for e in self.equipamentos_transportados
            ],
            "itens_soltos": [i.to_dict() for i in self.itens_soltos],
            "quantidade_mercadorias": self.quantidade_mercadorias,
            "valores": dict(self.valores),
            "pendencias": list(self.pendencias),
        }