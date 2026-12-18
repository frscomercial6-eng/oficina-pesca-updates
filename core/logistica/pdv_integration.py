# -*- coding: utf-8 -*-
"""Orquestração durável da FRS Logística para vendas ainda abertas no PDV."""

from __future__ import annotations

import json
import hashlib
import re
import sqlite3
import uuid
import time
from datetime import datetime
from typing import Any, Callable

import config
from config import get_logger
from core.logistica.acesso import (
    LicencaLogisticaInativa,
    pode_acessar_logistica,
)
from core.logistica.credentials import credencial_disponivel, resolver_oficina_id
from core.logistica.frete import criar_etiqueta, rastrear_envio
from core.logistica.migration import garantir_estrutura_logistica
from core.logistica.providers.base import ErroProvedorLocal
from core.logistica.repository import (
    atualizar_operacao_logistica,
    avancar_operacao_logistica,
    criar_envio,
    criar_operacao_logistica,
    listar_operacoes_logisticas,
    obter_operacao_logistica,
    verificar_envio_externo_livre_para_origem,
    verificar_operacao_externa_livre_para_origem,
)
from core.logistica.service import (
    OPERACAO_CANCELADO,
    OPERACAO_CARTA_CRIADA,
    OPERACAO_CARTA_DESCONHECIDA,
    OPERACAO_CARTA_INICIADA,
    OPERACAO_CHECKOUT_DESCONHECIDO,
    OPERACAO_CHECKOUT_INICIADO,
    OPERACAO_COTADO,
    OPERACAO_ETIQUETA_GERADA,
    OPERACAO_FALHA,
    OPERACAO_PAGO,
    OPERACAO_PENDENTE_CONCILIACAO,
    OPERACAO_RASCUNHO,
    normalizar_volumes,
    serializar_volumes,
)

logger = get_logger()
SOURCE_TYPE_PDV = "PDV"
_ESTADOS_INATIVOS = frozenset({OPERACAO_FALHA, OPERACAO_CANCELADO})
_ESTADOS_RECUPERAVEIS = frozenset(
    {
        OPERACAO_CARTA_INICIADA,
        OPERACAO_CARTA_CRIADA,
        OPERACAO_CARTA_DESCONHECIDA,
        OPERACAO_CHECKOUT_INICIADO,
        OPERACAO_CHECKOUT_DESCONHECIDO,
        OPERACAO_PAGO,
        OPERACAO_ETIQUETA_GERADA,
        OPERACAO_PENDENTE_CONCILIACAO,
    }
)
_ESTADOS_FINALIZAVEIS = frozenset({OPERACAO_ETIQUETA_GERADA})
_STATUS_CONCILIACAO_VALIDOS = {
    "CONTRATADO": "CONTRATADO",
    "ETIQUETA_GERADA": "ETIQUETA_GERADA",
    "POSTADO": "POSTADO",
    "EM_TRANSITO": "EM_TRANSITO",
    "ENTREGUE": "ENTREGUE",
    "PAGO": "CONTRATADO",
    "PAID": "CONTRATADO",
    "POSTED": "POSTADO",
    "IN_TRANSIT": "EM_TRANSITO",
    "DELIVERED": "ENTREGUE",
    "GENERATED": "ETIQUETA_GERADA",
    "READY": "CONTRATADO",
}
_CHAVE_RASCUNHOS_PDV = "pdv_rascunhos_logistica_ativos"
_RASCUNHOS_REIVINDICADOS: set[str] = set()
_CLAIM_TTL_SEGUNDOS = 900


class ErroLogisticaPDV(RuntimeError):
    """Erro operacional da integração logística com venda em andamento."""


class OperacaoPendenteConciliacaoPDV(ErroLogisticaPDV):
    """A contratação do PDV ficou incerta e exige conciliação."""

    def __init__(
        self,
        mensagem: str,
        operation_id: str,
        claim: dict[str, Any] | None = None,
    ):
        super().__init__(mensagem)
        self.operation_id = operation_id
        self.claim = dict(claim or {})


class FalhaPersistirPendenciaPDV(ErroLogisticaPDV):
    """A resposta externa não pôde ser registrada como pendência local."""

    def __init__(self, operation_id: str, causa: BaseException):
        super().__init__(
            "O resultado externo é incerto, mas a pendência não pôde ser "
            "registrada localmente. Não tente nova contratação."
        )
        self.operation_id = operation_id
        self.causa = causa


def _agora() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _json(valor: Any, tipo: type) -> Any:
    if isinstance(valor, tipo):
        return valor
    try:
        convertido = json.loads(str(valor or tipo()))
    except (TypeError, ValueError):
        return tipo()
    return convertido if isinstance(convertido, tipo) else tipo()


def _texto(valor: Any) -> str:
    return "" if valor is None else str(valor).strip()


def _extrair_cep(valor: Any) -> str:
    texto = str(valor or "")
    achado = re.search(r"\b(\d{5})-?(\d{3})\b", texto)
    if achado:
        return f"{achado.group(1)}{achado.group(2)}"
    if texto.isdigit() and len(texto) == 8:
        return texto
    return ""


def _normalizar_destinatario_pdv(dados: dict[str, Any]) -> dict[str, str]:
    bruto = dict(dados or {})
    return {
        "cliente_id": str(bruto.get("cliente_id") or bruto.get("id") or ""),
        "name": str(bruto.get("name") or bruto.get("nome") or "").strip(),
        "nome": str(bruto.get("nome") or bruto.get("name") or "").strip(),
        "phone": str(
            bruto.get("phone") or bruto.get("telefone") or ""
        ).strip(),
        "telefone": str(
            bruto.get("telefone") or bruto.get("phone") or ""
        ).strip(),
        "document": str(
            bruto.get("document")
            or bruto.get("documento")
            or bruto.get("cpf_cnpj")
            or ""
        ).strip(),
        "cpf_cnpj": str(
            bruto.get("cpf_cnpj")
            or bruto.get("document")
            or bruto.get("documento")
            or ""
        ).strip(),
        "email": str(bruto.get("email") or "").strip(),
        "postal_code": _extrair_cep(
            bruto.get("postal_code") or bruto.get("cep")
        ),
        "cep": str(
            bruto.get("cep") or bruto.get("postal_code") or ""
        ).strip(),
        "address": str(
            bruto.get("address") or bruto.get("rua") or ""
        ).strip(),
        "rua": str(bruto.get("rua") or bruto.get("address") or "").strip(),
        "number": str(
            bruto.get("number") or bruto.get("numero") or ""
        ).strip(),
        "numero": str(
            bruto.get("numero") or bruto.get("number") or ""
        ).strip(),
        "complement": str(
            bruto.get("complement")
            or bruto.get("complemento")
            or ""
        ).strip(),
        "complemento": str(
            bruto.get("complemento") or bruto.get("complement") or ""
        ).strip(),
        "neighborhood": str(
            bruto.get("neighborhood") or bruto.get("bairro") or ""
        ).strip(),
        "bairro": str(
            bruto.get("bairro") or bruto.get("neighborhood") or ""
        ).strip(),
        "city": str(
            bruto.get("city") or bruto.get("cidade") or ""
        ).strip(),
        "cidade": str(
            bruto.get("cidade") or bruto.get("city") or ""
        ).strip(),
        "state": str(
            bruto.get("state") or bruto.get("estado") or ""
        ).strip(),
        "estado": str(
            bruto.get("estado") or bruto.get("state") or ""
        ).strip(),
    }


def validar_destinatario_pdv(dados: dict[str, Any]) -> list[str]:
    destinatario = _normalizar_destinatario_pdv(dados)
    obrigatorios = (
        ("Nome", destinatario.get("nome")),
        ("Telefone", destinatario.get("telefone")),
        ("CEP", destinatario.get("postal_code")),
        ("Rua", destinatario.get("rua")),
        ("Número", destinatario.get("numero")),
        ("Bairro", destinatario.get("bairro")),
        ("Cidade", destinatario.get("cidade")),
        ("UF", destinatario.get("estado")),
    )
    return [rotulo for rotulo, valor in obrigatorios if not str(valor or "").strip()]


def validar_acesso_logistica_pdv(role: str) -> None:
    if not pode_acessar_logistica(role):
        raise LicencaLogisticaInativa()


def calcular_assinatura_rascunho_pdv(contexto: dict[str, Any]) -> str:
    """Calcula assinatura canônica sem usar dados de identidade do cliente como ID."""
    canonico = json.dumps(
        contexto or {},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonico.encode("utf-8")).hexdigest()


def contexto_comercial_reservado(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Projeta somente os dados físicos/comerciais imutáveis da reserva."""
    itens = []
    for item in list((snapshot or {}).get("items") or []):
        if not isinstance(item, dict):
            continue
        projetado = {
            "produto_id": item.get("produto_id"),
            "codigo": item.get("codigo")
            or item.get("codigo_barras")
            or item.get("sku")
            or "",
            "descricao": str(
                item.get("nome_produto")
                or item.get("descricao")
                or item.get("nome")
                or ""
            ),
            "quantidade": str(item.get("quantidade") or 0),
        }
        for campo in (
            "peso_kg",
            "altura_cm",
            "largura_cm",
            "comprimento_cm",
            "valor_declarado",
        ):
            if campo in item and item.get(campo) not in (None, ""):
                projetado[campo] = str(item.get(campo))
        itens.append(projetado)
    return {"items": itens}


def _operacoes_pdv_nao_vinculadas(
    draft_operation_id: str, conn: Any | None = None
) -> list[dict[str, Any]]:
    draft = str(draft_operation_id or "").strip()
    if not draft:
        return []
    return [
        operacao
        for operacao in listar_operacoes_logisticas(
            source_type=SOURCE_TYPE_PDV, conn=conn
        )
        if operacao.get("source_id") in (None, "")
        and str(operacao.get("draft_operation_id") or "") == draft
        and str(operacao.get("state") or "").upper() not in _ESTADOS_INATIVOS
    ]


def _operacao_ativa_pdv(
    draft_operation_id: str, conn: Any | None = None
) -> dict[str, Any] | None:
    operacoes = _operacoes_pdv_nao_vinculadas(
        draft_operation_id, conn=conn
    )
    if len(operacoes) > 1:
        raise ErroLogisticaPDV(
            "Há mais de uma operação logística PDV não vinculada. "
            "Concilie as operações antes de continuar."
        )
    return operacoes[0] if operacoes else None


def _rascunhos_registrados(conn: Any | None = None) -> list[str]:
    try:
        if conn is None:
            with config.get_db_connection() as aberta:
                row = aberta.execute(
                    "SELECT valor FROM configuracoes WHERE chave = ?",
                    (_CHAVE_RASCUNHOS_PDV,),
                ).fetchone()
        else:
            row = conn.execute(
                "SELECT valor FROM configuracoes WHERE chave = ?",
                (_CHAVE_RASCUNHOS_PDV,),
            ).fetchone()
        valor = row[0] if row else "[]"
        dados = json.loads(str(valor or "[]"))
    except (OSError, sqlite3.Error, TypeError, ValueError, json.JSONDecodeError):
        return []
    if not isinstance(dados, list):
        return []
    return [str(item) for item in dados if str(item or "").strip()]


def _registrar_rascunho(
    draft_operation_id: str, conn: Any | None = None
) -> None:
    draft = str(draft_operation_id or "").strip()
    if not draft:
        return
    rascunhos = _rascunhos_registrados(conn)
    if draft not in rascunhos:
        rascunhos.append(draft)
    if conn is None:
        with config.get_db_connection() as aberta:
            aberta.execute(
                "INSERT INTO configuracoes (chave, valor) VALUES (?, ?) "
                "ON CONFLICT(chave) DO UPDATE SET valor = excluded.valor",
                (_CHAVE_RASCUNHOS_PDV, json.dumps(rascunhos)),
            )
            aberta.commit()
    else:
        conn.execute(
            "INSERT INTO configuracoes (chave, valor) VALUES (?, ?) "
            "ON CONFLICT(chave) DO UPDATE SET valor = excluded.valor",
            (_CHAVE_RASCUNHOS_PDV, json.dumps(rascunhos)),
        )


def reivindicar_rascunho_persistente(
    draft_operation_id: str,
    owner_id: str,
    *,
    ttl_segundos: int = _CLAIM_TTL_SEGUNDOS,
) -> dict[str, Any]:
    """Reivindica um rascunho com fencing persistente e renovação atômica."""
    draft = str(draft_operation_id or "").strip()
    owner = str(owner_id or "").strip()
    if not draft or not owner:
        raise ErroLogisticaPDV("Rascunho e proprietário são obrigatórios.")
    agora = int(time.time())
    validade = agora + max(30, int(ttl_segundos))
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        row = cur.execute(
            """
            SELECT owner_id, owner_token, fencing_version, expira_em
            FROM pdv_rascunho_claims WHERE draft_operation_id = ?
            """,
            (draft,),
        ).fetchone()
        if row and str(row[0]) != owner and int(row[3] or 0) > agora:
            conn.rollback()
            raise ErroLogisticaPDV(
                "Este rascunho já está aberto em outra janela ou processo."
            )
        if row and str(row[0]) == owner:
            token = str(row[1])
            versao = int(row[2] or 0)
        else:
            token = uuid.uuid4().hex
            versao = int(row[2] or 0) + 1 if row else 1
        cur.execute(
            """
            INSERT INTO pdv_rascunho_claims
                (draft_operation_id, owner_id, owner_token, fencing_version,
                 expira_em, criado_em, atualizado_em)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(draft_operation_id) DO UPDATE SET
                owner_id=excluded.owner_id,
                owner_token=excluded.owner_token,
                fencing_version=excluded.fencing_version,
                expira_em=excluded.expira_em,
                atualizado_em=excluded.atualizado_em
            """,
            (draft, owner, token, versao, validade, _agora(), _agora()),
        )
        conn.commit()
    return {
        "draft_operation_id": draft,
        "owner_id": owner,
        "owner_token": token,
        "fencing_version": versao,
        "expira_em": validade,
    }


def validar_claim_pdv(
    conn: Any,
    draft_operation_id: str,
    owner_token: str,
    fencing_version: Any,
) -> dict[str, Any]:
    draft = str(draft_operation_id or "").strip()
    token = str(owner_token or "").strip()
    try:
        versao = int(fencing_version or 0)
    except (TypeError, ValueError):
        versao = 0
    row = conn.execute(
        """
        SELECT owner_id, owner_token, fencing_version, expira_em
        FROM pdv_rascunho_claims WHERE draft_operation_id = ?
        """,
        (draft,),
    ).fetchone()
    if (
        not row
        or str(row[1]) != token
        or int(row[2] or 0) != versao
        or int(row[3] or 0) <= int(time.time())
    ):
        raise ErroLogisticaPDV(
            "A propriedade do rascunho expirou ou foi assumida por outra janela."
        )
    return {
        "draft_operation_id": draft,
        "owner_id": str(row[0]),
        "owner_token": token,
        "fencing_version": versao,
        "expira_em": int(row[3]),
    }


def renovar_claim_pdv(
    draft_operation_id: str,
    owner_token: str,
    fencing_version: Any,
    *,
    ttl_segundos: int = _CLAIM_TTL_SEGUNDOS,
) -> dict[str, Any]:
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        row = cur.execute(
            """
            SELECT owner_id, owner_token, fencing_version
            FROM pdv_rascunho_claims WHERE draft_operation_id = ?
            """,
            (str(draft_operation_id),),
        ).fetchone()
        if (
            not row
            or str(row[1]) != str(owner_token or "")
            or int(row[2] or 0) != int(fencing_version or 0)
        ):
            conn.rollback()
            raise ErroLogisticaPDV(
                "A reivindicação do rascunho foi perdida."
            )
        expira = int(time.time()) + max(30, int(ttl_segundos))
        cur.execute(
            """
            UPDATE pdv_rascunho_claims
            SET expira_em = ?, atualizado_em = ?
            WHERE draft_operation_id = ? AND owner_token = ?
              AND fencing_version = ?
            """,
            (
                expira,
                _agora(),
                str(draft_operation_id),
                str(owner_token),
                int(fencing_version),
            ),
        )
        if cur.rowcount != 1:
            conn.rollback()
            raise ErroLogisticaPDV(
                "A reivindicação do rascunho foi perdida."
            )
        conn.commit()
    return {
        "draft_operation_id": str(draft_operation_id),
        "owner_id": str(row[0]),
        "owner_token": str(owner_token),
        "fencing_version": int(fencing_version),
        "expira_em": expira,
    }


def concluir_rascunho_pdv(
    draft_operation_id: str,
    *,
    owner_token: str = "",
    fencing_version: Any = None,
) -> None:
    draft = str(draft_operation_id or "").strip()
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        claim = cur.execute(
            """
            SELECT owner_token, fencing_version, expira_em
            FROM pdv_rascunho_claims WHERE draft_operation_id = ?
            """,
            (draft,),
        ).fetchone()
        operacao_existe = cur.execute(
            """
            SELECT 1 FROM operacoes_logisticas
            WHERE source_type = 'PDV' AND draft_operation_id = ?
              AND source_id IS NULL LIMIT 1
            """,
            (draft,),
        ).fetchone()
        if claim and operacao_existe:
            validar_claim_pdv(conn, draft, owner_token, fencing_version)
        elif (
            claim
            and str(claim[0] or "")
            and int(claim[2] or 0) > int(time.time())
            and not str(owner_token or "")
        ):
            conn.rollback()
            return
        rascunhos = [
            item for item in _rascunhos_registrados(conn) if item != draft
        ]
        conn.execute(
            "INSERT INTO configuracoes (chave, valor) VALUES (?, ?) "
            "ON CONFLICT(chave) DO UPDATE SET valor = excluded.valor",
            (_CHAVE_RASCUNHOS_PDV, json.dumps(rascunhos)),
        )
        if claim and str(owner_token or ""):
            conn.execute(
                """
                UPDATE pdv_rascunho_claims
                SET owner_id = '', owner_token = '', expira_em = 0,
                    atualizado_em = ?
                WHERE draft_operation_id = ? AND owner_token = ?
                  AND fencing_version = ?
                """,
                (_agora(), draft, str(owner_token), int(fencing_version or 0)),
            )
        elif claim and int(claim[2] or 0) <= int(time.time()):
            conn.execute(
                "DELETE FROM pdv_rascunho_claims WHERE draft_operation_id = ?",
                (draft,),
            )
        conn.commit()
    _RASCUNHOS_REIVINDICADOS.discard(draft)


def reivindicar_rascunho_pdv_para_recuperacao(
    owner_id: str
) -> dict[str, Any] | None:
    """Reivindica uma operação durável por janela, sem adotar legado sem assinatura."""
    for draft in _rascunhos_registrados():
        if draft in _RASCUNHOS_REIVINDICADOS:
            continue
        estado = obter_estado_logistica_pdv(draft)
        if not estado:
            concluir_rascunho_pdv(draft)
            continue
        payload = dict(estado.get("payload") or {})
        if not payload.get("draft_snapshot") or not estado["operacao"].get(
            "draft_context_hash"
        ):
            continue
        claim = reivindicar_rascunho_persistente(draft, owner_id)
        _RASCUNHOS_REIVINDICADOS.add(draft)
        return claim
    return None


def liberar_rascunho_pdv_reivindicado(draft_operation_id: str) -> None:
    _RASCUNHOS_REIVINDICADOS.discard(str(draft_operation_id or "").strip())


def liberar_claim_pdv(
    draft_operation_id: str,
    owner_token: str,
    fencing_version: Any,
) -> bool:
    """Libera somente o claim ainda pertencente ao proprietário informado."""
    draft = str(draft_operation_id or "").strip()
    token = str(owner_token or "").strip()
    try:
        versao = int(fencing_version or 0)
    except (TypeError, ValueError):
        return False
    if not draft or not token or versao <= 0:
        return False
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        cur.execute(
            """
            UPDATE pdv_rascunho_claims
            SET owner_id = '', owner_token = '', expira_em = 0,
                atualizado_em = ?
            WHERE draft_operation_id = ?
              AND owner_token = ?
              AND fencing_version = ?
            """,
            (_agora(), draft, token, versao),
        )
        liberado = cur.rowcount == 1
        conn.commit()
    if liberado:
        _RASCUNHOS_REIVINDICADOS.discard(draft)
    return liberado


def obter_estado_logistica_pdv(
    draft_operation_id: str
) -> dict[str, Any] | None:
    """Recupera operação/envio pendentes de uma venda sem iniciar I/O externo."""
    garantir_estrutura_logistica()
    operacao = _operacao_ativa_pdv(draft_operation_id)
    if not operacao:
        return None
    operation_id = str(operacao.get("operation_id") or "")
    payload = _json(operacao.get("payload_json"), dict)
    envio = None
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT * FROM envios
            WHERE operation_id = ? AND source_type = 'PDV' AND source_id IS NULL
            ORDER BY id DESC
            """,
            (operation_id,),
        )
        row = cur.fetchone()
        if row:
            envio = dict(zip([item[0] for item in cur.description], row))
    return {
        "operation_id": operation_id,
        "state": str(operacao.get("state") or "").upper(),
        "provider": str(operacao.get("provider") or ""),
        "payload": payload,
        "operacao": operacao,
        "envio": envio,
    }


def validar_finalizacao_pdv(
    conn: Any, venda: dict[str, Any]
) -> None:
    """Valida identidade, assinatura e estado antes do primeiro INSERT da venda."""
    draft = str(
        venda.get("draft_operation_id")
        or venda.get("operation_id")
        or ""
    ).strip()
    modalidade = str(venda.get("frete_modalidade") or "RETIRADA").upper()
    frete_operation_id = str(venda.get("frete_operation_id") or "").strip()
    cur = conn.cursor()
    cur.execute("PRAGMA table_info(operacoes_logisticas)")
    colunas_op = {str(row[1]).lower() for row in cur.fetchall()}
    if "draft_operation_id" not in colunas_op:
        return
    claim_token = str(venda.get("frete_claim_token") or "")
    claim_version = venda.get("frete_claim_version")
    cur.execute(
        """
        SELECT operation_id, state, draft_operation_id,
               draft_context_hash, provider, provider_operation_id
        FROM operacoes_logisticas
        WHERE source_type = 'PDV' AND source_id IS NULL
          AND draft_operation_id = ?
          AND state NOT IN ('FALHA', 'CANCELADO')
        ORDER BY id DESC
        """,
        (draft,),
    )
    operacoes = cur.fetchall()
    if not operacoes:
        if modalidade == "TRANSPORTADORA" and frete_operation_id:
            raise ErroLogisticaPDV(
                "A operação logística da venda não foi encontrada para este rascunho."
            )
        return
    if len(operacoes) != 1:
        raise ErroLogisticaPDV(
            "O rascunho possui operações logísticas ambiguas."
        )
    (
        operation_id_db,
        estado,
        draft_db,
        assinatura_db,
        _provider,
        provider_id,
    ) = operacoes[0]
    if draft_db != draft:
        raise ErroLogisticaPDV(
            "A operação logística pertence a outro rascunho."
        )
    if modalidade != "TRANSPORTADORA":
        raise ErroLogisticaPDV(
            "A modalidade selecionada não pode ignorar a operação logística ativa."
        )
    validar_claim_pdv(
        conn, draft, claim_token, claim_version
    )
    if not frete_operation_id or frete_operation_id != operation_id_db:
        raise ErroLogisticaPDV(
            "A operação logística não corresponde ao rascunho da venda."
        )
    if str(estado or "").upper() != OPERACAO_ETIQUETA_GERADA:
        raise ErroLogisticaPDV(
            f"A operação logística não está pronta para finalização ({estado})."
        )
    contexto = dict(venda.get("frete_contexto") or {})
    assinatura_atual = calcular_assinatura_rascunho_pdv(contexto)
    if (
        not assinatura_db
        or str(venda.get("frete_context_hash") or "") != assinatura_db
        or assinatura_atual != assinatura_db
        or str(contexto.get("draft_operation_id") or "") != draft
    ):
        raise ErroLogisticaPDV(
            "O destino, os volumes ou o contexto da cotação foram alterados."
        )
    conteudo_reservado = dict(
        contexto.get("conteudo_comercial") or {}
    )
    conteudo_atual = contexto_comercial_reservado(
        {"items": list(venda.get("items") or [])}
    )
    if conteudo_reservado and conteudo_atual != conteudo_reservado:
        raise ErroLogisticaPDV(
            "Os produtos ou quantidades transportados foram alterados "
            "após a contratação."
        )
    cliente_contexto_id = int(contexto.get("cliente_id") or 0)
    cliente_venda_id = int(
        (venda.get("orcamento_vinculado") or {}).get("cliente_id") or 0
    )
    if cliente_contexto_id and cliente_venda_id != cliente_contexto_id:
        raise ErroLogisticaPDV(
            "O cliente vinculado à venda foi alterado após a contratação."
        )
    valor_contexto = float(contexto.get("valor_cobrado_cliente") or 0)
    if abs(float(venda.get("frete") or 0) - valor_contexto) > 0.01:
        raise ErroLogisticaPDV(
            "O valor de frete da venda diverge do valor reservado."
        )
    destinatario_reservado = dict(contexto.get("destinatario") or {})
    cliente_atual = str(
        venda.get("cliente")
        or (venda.get("orcamento_vinculado") or {}).get("cliente")
        or "Cliente"
    ).strip()
    if cliente_atual != str(destinatario_reservado.get("name") or "Cliente").strip():
        raise ErroLogisticaPDV(
            "O cliente vinculado ao rascunho foi alterado após a contratação."
        )
    endereco_atual = str(
        (venda.get("orcamento_vinculado") or {}).get("cliente_endereco") or ""
    )
    cep_atual = _extrair_cep(endereco_atual)
    cep_reservado = _extrair_cep(
        destinatario_reservado.get("postal_code")
    )
    if cep_atual and cep_reservado and cep_atual != cep_reservado:
        raise ErroLogisticaPDV(
            "O destino do cliente foi alterado após a contratação."
        )
    envio_id = int(venda.get("frete_envio_id") or 0)
    if envio_id <= 0:
        raise ErroLogisticaPDV("Venda por transportadora exige envio válido.")
    cur.execute("PRAGMA table_info(envios)")
    colunas_envio = {str(row[1]).lower() for row in cur.fetchall()}
    campos = ["id", "source_type", "source_id", "provider", "provider_shipment_id"]
    if "operation_id" in colunas_envio:
        campos.append("operation_id")
    if "draft_operation_id" in colunas_envio:
        campos.append("draft_operation_id")
    if "draft_context_hash" in colunas_envio:
        campos.append("draft_context_hash")
    if "valor_cobrado_cliente" in colunas_envio:
        campos.append("valor_cobrado_cliente")
    cur.execute(
        f"SELECT {', '.join(campos)} FROM envios WHERE id = ?",
        (envio_id,),
    )
    envio = cur.fetchone()
    if not envio:
        raise ErroLogisticaPDV("O envio logístico da venda não foi encontrado.")
    dados_envio = dict(zip(campos, envio))
    if (
        str(dados_envio.get("source_type") or "").upper() != SOURCE_TYPE_PDV
        or dados_envio.get("source_id") not in (None, "")
    ):
        raise ErroLogisticaPDV("O envio já pertence a outra venda.")
    if (
        dados_envio.get("operation_id") not in (None, "")
        and dados_envio.get("operation_id") != operation_id_db
    ):
        raise ErroLogisticaPDV(
            "O envio logístico pertence a outra operação."
        )
    if (
        dados_envio.get("draft_operation_id")
        and dados_envio.get("draft_operation_id") != draft
    ):
        raise ErroLogisticaPDV("O envio pertence a outro rascunho.")
    if (
        dados_envio.get("draft_context_hash")
        and dados_envio.get("draft_context_hash") != assinatura_db
    ):
        raise ErroLogisticaPDV("A assinatura logística do envio diverge.")
    if (
        "valor_cobrado_cliente" in dados_envio
        and abs(
            float(dados_envio.get("valor_cobrado_cliente") or 0)
            - valor_contexto
        )
        > 0.01
    ):
        raise ErroLogisticaPDV(
            "O valor cobrado no envio diverge do contexto reservado."
        )
    if provider_id and str(dados_envio.get("provider_shipment_id") or "") != str(
        provider_id
    ):
        raise ErroLogisticaPDV(
            "O envio não corresponde ao identificador externo da operação."
        )


def _criar_reserva_pdv(
    draft_operation_id: str,
    cotacao: dict[str, Any],
    volumes: list[dict[str, Any]],
    valor_cobrado: float,
    remetente: dict[str, Any],
    destinatario: dict[str, Any],
    draft_snapshot: dict[str, Any],
    claim: dict[str, Any],
    cliente_venda: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    draft = str(draft_operation_id or "").strip()
    if not draft:
        raise ErroLogisticaPDV(
            "A contratação exige a identidade persistente do rascunho."
        )
    contexto = {
        "draft_operation_id": draft,
        "modalidade_entrega": "TRANSPORTADORA",
        "provider": str(cotacao.get("provider") or "").lower(),
        "cotacao": {
            "provider": str(cotacao.get("provider") or ""),
            "provider_quote_id": str(cotacao.get("provider_quote_id") or ""),
            "service_id": int(cotacao.get("service_id") or 0),
            "valor_cotado": float(cotacao.get("valor_cotado") or 0),
            "transportadora": str(cotacao.get("transportadora") or ""),
            "servico": str(cotacao.get("servico") or ""),
            "origem_cep": str(cotacao.get("origem_cep") or ""),
            "destino_cep": str(cotacao.get("destino_cep") or ""),
            "valor_segurado": float(
                cotacao.get("valor_segurado") or 0
            ),
        },
        "volumes": list(volumes),
        "valor_cobrado_cliente": float(valor_cobrado),
        "remetente": dict(remetente),
        "destinatario": dict(destinatario),
        "conteudo_comercial": contexto_comercial_reservado(
            draft_snapshot
        ),
        "cliente_id": cliente_venda.get("id"),
        "cliente_nome": str(cliente_venda.get("nome") or ""),
    }
    assinatura = calcular_assinatura_rascunho_pdv(contexto)
    operation_id = f"pdv-{uuid.uuid4().hex}"
    payload = {
        "draft_operation_id": draft,
        "draft_context_hash": assinatura,
        "draft_context": contexto,
        "draft_snapshot": dict(draft_snapshot or {}),
        "cotacao": dict(cotacao),
        "volumes": list(volumes),
        "valor_cobrado_cliente": float(valor_cobrado),
        "remetente": dict(remetente),
        "destinatario": dict(destinatario),
        "cliente_venda": dict(cliente_venda),
    }
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        validar_claim_pdv(
            conn,
            draft,
            claim.get("owner_token"),
            claim.get("fencing_version"),
        )
        ativa = _operacao_ativa_pdv(draft, conn)
        if ativa:
            conn.rollback()
            estado = str(ativa.get("state") or "").upper()
            if estado in _ESTADOS_RECUPERAVEIS:
                raise OperacaoPendenteConciliacaoPDV(
                    "Existe operação logística PDV pendente. "
                    "Concilie-a antes de contratar outro frete.",
                    str(ativa.get("operation_id") or ""),
                    claim,
                )
            raise ErroLogisticaPDV(
                f"Já existe operação logística PDV em andamento ({estado})."
            )
        criar_operacao_logistica(
            {
                "operation_id": operation_id,
                "source_type": SOURCE_TYPE_PDV,
                "source_id": None,
                "provider": str(cotacao.get("provider") or "").lower(),
                "draft_operation_id": draft,
                "draft_context_hash": assinatura,
                "payload_json": payload,
            },
            conn=conn,
        )
        avancar_operacao_logistica(operation_id, OPERACAO_COTADO, conn=conn)
        avancar_operacao_logistica(
            operation_id, OPERACAO_CARTA_INICIADA, conn=conn
        )
        _registrar_rascunho(draft, conn=conn)
        conn.commit()
    return operation_id, payload


def _marcar_falha_local(
    operation_id: str,
    erro: BaseException,
    claim: dict[str, Any] | None = None,
) -> None:
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        operacao = obter_operacao_logistica(operation_id, conn=conn)
        if not operacao or str(operacao.get("state") or "") != OPERACAO_CARTA_INICIADA:
            conn.rollback()
            raise ErroLogisticaPDV("A operação local não permite registrar falha.")
        validar_claim_pdv(
            conn,
            str(operacao.get("draft_operation_id") or ""),
            (claim or {}).get("owner_token"),
            (claim or {}).get("fencing_version"),
        )
        payload = _json(operacao.get("payload_json"), dict)
        payload["falha_local"] = str(erro)
        avancar_operacao_logistica(
            operation_id,
            OPERACAO_FALHA,
            conn=conn,
            payload_json=payload,
        )
        conn.commit()


def _marcar_pendente(
    operation_id: str,
    erro: BaseException,
    resultado_externo: dict[str, Any] | None = None,
    claim: dict[str, Any] | None = None,
) -> None:
    try:
        with config.get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute("BEGIN IMMEDIATE")
            operacao = obter_operacao_logistica(operation_id, conn=conn)
            if not operacao:
                raise ErroLogisticaPDV("Operação logística PDV não encontrada.")
            validar_claim_pdv(
                conn,
                str(operacao.get("draft_operation_id") or ""),
                (claim or {}).get("owner_token"),
                (claim or {}).get("fencing_version"),
            )
            estado = str(operacao.get("state") or "").upper()
            payload = _json(operacao.get("payload_json"), dict)
            payload["ultima_falha"] = str(erro)
            provider_id = ""
            erro_payload = getattr(erro, "payload", None)
            if isinstance(erro_payload, dict):
                provider_id = _texto(
                    erro_payload.get("provider_operation_id")
                )
                if provider_id:
                    payload["provider_operation_id"] = provider_id
            if resultado_externo:
                payload["resultado_externo"] = resultado_externo
                provider_id = (
                    _texto(resultado_externo.get("provider_shipment_id"))
                    or provider_id
                )
            if estado == OPERACAO_CARTA_INICIADA:
                avancar_operacao_logistica(
                    operation_id, OPERACAO_CARTA_DESCONHECIDA, conn=conn
                )
                estado = OPERACAO_CARTA_DESCONHECIDA
            elif estado == OPERACAO_CARTA_CRIADA:
                avancar_operacao_logistica(
                    operation_id, OPERACAO_CHECKOUT_INICIADO, conn=conn
                )
                estado = OPERACAO_CHECKOUT_INICIADO
            if estado == OPERACAO_CHECKOUT_INICIADO:
                avancar_operacao_logistica(
                    operation_id, OPERACAO_CHECKOUT_DESCONHECIDO, conn=conn
                )
                estado = OPERACAO_CHECKOUT_DESCONHECIDO
            if estado == OPERACAO_CARTA_DESCONHECIDA:
                avancar_operacao_logistica(
                    operation_id,
                    OPERACAO_PENDENTE_CONCILIACAO,
                    conn=conn,
                    payload_json=payload,
                    provider_operation_id=provider_id
                    or _texto(operacao.get("provider_operation_id")),
                )
            elif estado == OPERACAO_CHECKOUT_DESCONHECIDO:
                avancar_operacao_logistica(
                    operation_id,
                    OPERACAO_PENDENTE_CONCILIACAO,
                    conn=conn,
                    payload_json=payload,
                    provider_operation_id=provider_id
                    or _texto(operacao.get("provider_operation_id")),
                )
            elif estado in {
                OPERACAO_PAGO,
                OPERACAO_ETIQUETA_GERADA,
                OPERACAO_PENDENTE_CONCILIACAO,
            }:
                atualizar_operacao_logistica(
                    operation_id,
                    {
                        "payload_json": payload,
                        "provider_operation_id": provider_id
                        or _texto(operacao.get("provider_operation_id")),
                    },
                    conn=conn,
                )
                if estado != OPERACAO_PENDENTE_CONCILIACAO:
                    avancar_operacao_logistica(
                        operation_id,
                        OPERACAO_PENDENTE_CONCILIACAO,
                        conn=conn,
                    )
            else:
                raise ErroLogisticaPDV(
                    f"Estado {estado} não permite registrar pendência."
                )
            conn.commit()
    except Exception as exc:
        logger.exception(
            "Falha ao persistir pendência da operação logística PDV %s.",
            operation_id,
        )
        raise FalhaPersistirPendenciaPDV(operation_id, exc) from exc


def _dados_envio_resultado(
    payload: dict[str, Any],
    resultado: dict[str, Any],
    operation_id: str,
) -> dict[str, Any]:
    cotacao = dict(payload.get("cotacao") or {})
    volumes = normalizar_volumes(payload.get("volumes"))
    valor = float(payload.get("valor_cobrado_cliente") or 0)
    agora = _agora()
    estado_custo = str(
        resultado.get("custo_confirmado_estado") or "NAO_INFORMADO"
    ).upper()
    return {
        "source_type": SOURCE_TYPE_PDV,
        "source_id": None,
        "provider": str(resultado.get("provider") or cotacao.get("provider") or ""),
        "provider_shipment_id": str(
            resultado.get("provider_shipment_id") or ""
        ),
        "transportadora": str(
            resultado.get("transportadora") or cotacao.get("transportadora") or ""
        ),
        "servico": str(resultado.get("servico") or cotacao.get("servico") or ""),
        "codigo_rastreio": str(resultado.get("codigo_rastreio") or ""),
        "tracking_url": str(resultado.get("tracking_url") or ""),
        "valor_frete": valor,
        "valor_cotado": float(
            resultado.get("valor_cotado") or cotacao.get("valor_cotado") or 0
        ),
        "valor_cobrado_cliente": valor,
        "custo_real_transportadora": float(
            resultado.get("custo_real_transportadora") or 0
        )
        if estado_custo == "CONFIRMADO"
        else 0.0,
        "custo_estimado": float(
            resultado.get("custo_estimado") or cotacao.get("valor_cotado") or 0
        ),
        "custo_confirmado_estado": estado_custo,
        "custo_confirmado_origem": str(
            resultado.get("custo_confirmado_origem") or "COTACAO"
        ),
        "resultado_frete": resultado.get("resultado_frete"),
        "valor_repassado_cliente": valor,
        "peso": sum(float(item.get("peso_kg") or 0) for item in volumes),
        "dims_json": serializar_volumes(volumes),
        "status_envio": str(resultado.get("status_envio") or "CONTRATADO").upper(),
        "data_envio": agora,
        "previsao_entrega": str(cotacao.get("prazo_dias") or ""),
        "quote_id": str(cotacao.get("provider_quote_id") or ""),
        "label_url": str(resultado.get("label_url") or resultado.get("tracking_url") or ""),
        "modalidade_entrega": "TRANSPORTADORA",
        "destinatario_json": json.dumps(
            payload.get("destinatario") or {}, ensure_ascii=False
        ),
        "contratado_em": agora,
        "payload_json": json.dumps(
            {"operation_id": operation_id, "resultado": resultado, "cotacao": cotacao},
            ensure_ascii=False,
        ),
        "operation_id": operation_id,
        "draft_operation_id": str(payload.get("draft_operation_id") or ""),
        "draft_context_hash": str(payload.get("draft_context_hash") or ""),
    }


def registrar_checkpoint_pdv(
    operation_id: str,
    etapa: str,
    dados: dict[str, Any] | None = None,
    *,
    claim: dict[str, Any] | None = None,
) -> None:
    """Persiste checkpoint externo antes de a etapa seguinte produzir efeito."""
    etapa_norm = str(etapa or "").strip().upper()
    detalhes = dict(dados or {})
    provider_id = _texto(detalhes.get("provider_operation_id"))
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        operacao = obter_operacao_logistica(operation_id, conn=conn)
        if not operacao or operacao.get("source_id") not in (None, ""):
            conn.rollback()
            raise ErroLogisticaPDV(
                "Checkpoint não pertence a uma operação PDV aberta."
            )
        claim_atual = dict(claim or {})
        validar_claim_pdv(
            conn,
            str(operacao.get("draft_operation_id") or ""),
            claim_atual.get("owner_token"),
            claim_atual.get("fencing_version"),
        )
        provider_id_atual = _texto(operacao.get("provider_operation_id"))
        if (
            provider_id
            and provider_id_atual
            and provider_id != provider_id_atual
        ):
            conn.rollback()
            raise ErroLogisticaPDV(
                "O provedor retornou identificador divergente."
            )
        estado = str(operacao.get("state") or "").upper()
        destino = ""
        if etapa_norm == "CARRINHO_CRIADO":
            if estado == OPERACAO_CARTA_INICIADA:
                destino = OPERACAO_CARTA_CRIADA
        elif etapa_norm == "CHECKOUT_INICIADO":
            if estado == OPERACAO_CARTA_CRIADA:
                destino = OPERACAO_CHECKOUT_INICIADO
        elif etapa_norm == "CHECKOUT_CONFIRMADO":
            if estado == OPERACAO_CHECKOUT_INICIADO:
                destino = OPERACAO_PAGO
        elif etapa_norm not in {
            "IMPRESSAO_INICIADA",
            "IMPRESSAO_CONFIRMADA",
            "CONSULTA_INICIADA",
        }:
            conn.rollback()
            raise ErroLogisticaPDV(
                f"Checkpoint externo desconhecido: {etapa_norm}."
            )
        payload = _json(operacao.get("payload_json"), dict)
        checkpoints = dict(payload.get("checkpoints") or {})
        checkpoints[etapa_norm] = {
            **detalhes,
            "registrado_em": _agora(),
        }
        payload["checkpoints"] = checkpoints
        if provider_id:
            payload["provider_operation_id"] = provider_id
        extras = {"payload_json": payload}
        if provider_id:
            extras["provider_operation_id"] = provider_id
        if destino:
            avancar_operacao_logistica(
                operation_id, destino, conn=conn, **extras
            )
        else:
            atualizar_operacao_logistica(
                operation_id, extras, conn=conn
            )
        conn.commit()


def atualizar_valor_frete_pdv(
    operation_id: str,
    valor_cobrado: Any,
    *,
    claim_token: str,
    claim_fencing_version: Any,
) -> dict[str, Any]:
    """Atualiza valor do cliente sem alterar o custo do provedor."""
    try:
        valor = float(valor_cobrado)
    except (TypeError, ValueError):
        raise ErroLogisticaPDV("Valor de frete inválido.")
    if valor < 0:
        raise ErroLogisticaPDV("O valor de frete não pode ser negativo.")
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        operacao = obter_operacao_logistica(operation_id, conn=conn)
        if (
            not operacao
            or str(operacao.get("state") or "").upper()
            != OPERACAO_ETIQUETA_GERADA
        ):
            conn.rollback()
            raise ErroLogisticaPDV(
                "Apenas frete contratado pode ter o valor ajustado."
            )
        draft = str(operacao.get("draft_operation_id") or "")
        validar_claim_pdv(
            conn, draft, claim_token, claim_fencing_version
        )
        payload = _json(operacao.get("payload_json"), dict)
        contexto = dict(payload.get("draft_context") or {})
        if str(contexto.get("draft_operation_id") or "") != draft:
            conn.rollback()
            raise ErroLogisticaPDV(
                "O contexto logístico não pertence ao rascunho."
            )
        contexto["valor_cobrado_cliente"] = valor
        novo_hash = calcular_assinatura_rascunho_pdv(contexto)
        payload["draft_context"] = contexto
        payload["draft_context_hash"] = novo_hash
        payload["valor_cobrado_cliente"] = valor
        cotacao = dict(payload.get("cotacao") or {})
        cotacao["valor_cobrado_cliente"] = valor
        payload["cotacao"] = cotacao
        payload_json, payload_hash = repository_payload(payload)
        cur.execute(
            """
            UPDATE operacoes_logisticas
            SET payload_json = ?, payload_hash = ?,
                draft_context_hash = ?, atualizado_em = ?
            WHERE operation_id = ?
            """,
            (payload_json, payload_hash, novo_hash, _agora(), operation_id),
        )
        if cur.rowcount != 1:
            conn.rollback()
            raise ErroLogisticaPDV(
                "Não foi possível atualizar o contexto da operação."
            )
        cur.execute("PRAGMA table_info(envios)")
        colunas = {str(row[1]).lower() for row in cur.fetchall()}
        campos = [
            "id",
            "valor_cobrado_cliente",
            "valor_cotado",
            "custo_real_transportadora",
            "custo_confirmado_estado",
            "valor_frete",
        ]
        campos = [campo for campo in campos if campo in colunas]
        cur.execute(
            f"""
            SELECT {', '.join(campos)}
            FROM envios WHERE operation_id = ?
            ORDER BY id DESC LIMIT 1
            """,
            (operation_id,),
        )
        row = cur.fetchone()
        if not row:
            conn.rollback()
            raise ErroLogisticaPDV(
                "O envio contratado não foi encontrado."
            )
        envio = dict(zip(campos, row))
        custo_confirmado = (
            str(envio.get("custo_confirmado_estado") or "").upper()
            == "CONFIRMADO"
        )
        custo = float(
            envio.get("custo_real_transportadora") or 0
            if custo_confirmado
            else envio.get("valor_cotado") or 0
        )
        resultado = valor - custo
        atualizacoes = [
            "valor_frete = ?",
            "valor_cobrado_cliente = ?",
            "valor_repassado_cliente = ?",
            "resultado_frete = ?",
            "draft_context_hash = ?",
            "atualizado_em = ?",
        ]
        params: list[Any] = [
            valor,
            valor,
            valor,
            resultado,
            novo_hash,
            _agora(),
            int(envio["id"]),
        ]
        cur.execute(
            f"UPDATE envios SET {', '.join(atualizacoes)} WHERE id = ?",
            params,
        )
        if cur.rowcount != 1:
            conn.rollback()
            raise ErroLogisticaPDV(
                "Não foi possível atualizar o envio contratado."
            )
        conn.commit()
    return {
        "valor": valor,
        "contexto": contexto,
        "hash": novo_hash,
        "cotacao": cotacao,
        "envio_id": int(envio["id"]),
        "custo_preservado": float(
            envio.get("custo_real_transportadora") or 0
        ),
    }


def repository_payload(payload: Any) -> tuple[str, str]:
    texto = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return texto, hashlib.sha256(texto.encode("utf-8")).hexdigest()


def _persistir_resultado_pdv(
    operation_id: str,
    payload: dict[str, Any],
    resultado: dict[str, Any],
    claim: dict[str, Any] | None = None,
) -> dict[str, Any]:
    provider_id = _texto(resultado.get("provider_shipment_id"))
    if not provider_id:
        raise ErroLogisticaPDV(
            "O provedor não retornou identificador definitivo do envio."
        )
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        operacao = obter_operacao_logistica(operation_id, conn=conn)
        if (
            not operacao
            or str(operacao.get("source_type") or "").upper() != SOURCE_TYPE_PDV
            or operacao.get("source_id") not in (None, "")
        ):
            conn.rollback()
            raise ErroLogisticaPDV("Operação não pertence a uma venda PDV aberta.")
        if (
            str(operacao.get("draft_operation_id") or "")
            != str(payload.get("draft_operation_id") or "")
            or str(operacao.get("draft_context_hash") or "")
            != str(payload.get("draft_context_hash") or "")
        ):
            conn.rollback()
            raise ErroLogisticaPDV(
                "A reserva logística não corresponde ao rascunho persistido."
            )
        validar_claim_pdv(
            conn,
            str(operacao.get("draft_operation_id") or ""),
            (claim or {}).get("owner_token"),
            (claim or {}).get("fencing_version"),
        )
        provider = str(operacao.get("provider") or "").lower()
        if str(resultado.get("provider") or "").lower() != provider:
            conn.rollback()
            raise ErroLogisticaPDV(
                "O resultado externo pertence a outro provedor."
            )
        verificar_envio_externo_livre_para_origem(
            provider,
            provider_id,
            SOURCE_TYPE_PDV,
            None,
            operation_id,
            conn=conn,
        )
        verificar_operacao_externa_livre_para_origem(
            provider,
            provider_id,
            SOURCE_TYPE_PDV,
            None,
            operation_id,
            conn=conn,
        )
        estado = str(operacao.get("state") or "").upper()
        if estado == OPERACAO_PENDENTE_CONCILIACAO:
            pass
        elif estado == OPERACAO_CARTA_INICIADA:
            avancar_operacao_logistica(
                operation_id, OPERACAO_CARTA_CRIADA, conn=conn
            )
            avancar_operacao_logistica(
                operation_id, OPERACAO_CHECKOUT_INICIADO, conn=conn
            )
            avancar_operacao_logistica(operation_id, OPERACAO_PAGO, conn=conn)
        elif estado == OPERACAO_PAGO:
            pass
        elif estado == OPERACAO_ETIQUETA_GERADA:
            pass
        else:
            conn.rollback()
            raise ErroLogisticaPDV(
                f"Estado {estado} não permite concluir a contratação."
            )
        envio_dados = _dados_envio_resultado(payload, resultado, operation_id)
        cur.execute(
            "SELECT * FROM envios WHERE operation_id = ? ORDER BY id DESC",
            (operation_id,),
        )
        envio_existente = cur.fetchone()
        if envio_existente:
            colunas_envio = [item[0] for item in cur.description]
            existente = dict(zip(colunas_envio, envio_existente))
            if (
                str(existente.get("provider_shipment_id") or "") != provider_id
                or str(existente.get("draft_operation_id") or "")
                != str(payload.get("draft_operation_id") or "")
            ):
                conn.rollback()
                raise ErroLogisticaPDV(
                    "O envio existente não corresponde à conciliação."
                )
            envio_id = int(existente["id"])
            envio_dados = existente
        else:
            envio_id = int(criar_envio(envio_dados, conn=conn))
        if estado != OPERACAO_ETIQUETA_GERADA:
            avancar_operacao_logistica(
                operation_id,
                OPERACAO_ETIQUETA_GERADA,
                conn=conn,
                provider_operation_id=provider_id,
                payload_json={**payload, "resultado_externo": resultado},
                contratado_em=_agora(),
            )
        else:
            atualizar_operacao_logistica(
                operation_id,
                {
                    "provider_operation_id": provider_id,
                    "payload_json": {
                        **payload,
                        "resultado_externo": resultado,
                    },
                },
                conn=conn,
            )
        conn.commit()
    return {
        **envio_dados,
        "envio_id": envio_id,
        "operation_id": operation_id,
        "payload": dict(payload),
        "draft_operation_id": str(payload.get("draft_operation_id") or ""),
        "draft_context_hash": str(payload.get("draft_context_hash") or ""),
        "claim": dict(claim or {}),
        "valor_cobrado_cliente": float(
            payload.get("valor_cobrado_cliente") or 0
        ),
    }


def contratar_frete_pdv(
    role: str,
    cotacao: dict[str, Any],
    volumes: list[dict[str, Any]],
    origem: str,
    destino: str,
    valor_cobrado: Any,
    cliente: str = "",
    draft_operation_id: str = "",
    draft_snapshot: dict[str, Any] | None = None,
    claim_owner_id: str = "",
    claim_token: str = "",
    claim_fencing_version: Any = None,
    cliente_id: int | None = None,
    destinatario_dados: dict[str, Any] | None = None,
    *,
    contratador: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Reserva localmente, contrata e persiste antes de devolver ao PDV."""
    validar_acesso_logistica_pdv(role)
    garantir_estrutura_logistica()
    cotacao_final = dict(cotacao or {})
    volumes_finais = normalizar_volumes(volumes)
    provider = str(cotacao_final.get("provider") or "").strip().lower()
    if not provider:
        raise ErroLogisticaPDV("Selecione uma cotação válida.")
    if float(cotacao_final.get("service_id") or 0) <= 0:
        raise ErroLogisticaPDV("A cotação não possui serviço válido.")
    if (
        contratador is None
        and provider in {"superfrete", "melhor_envio"}
        and not credencial_disponivel(provider)
    ):
        raise ErroLogisticaPDV(f"Credencial do provedor {provider} não configurada.")
    if float(cotacao_final.get("valor_segurado") or 0) != 0:
        raise ErroLogisticaPDV(
            "O PDV não habilita valor declarado. Faça uma nova cotação "
            "sem valor declarado."
        )
    try:
        valor = float(valor_cobrado)
    except (TypeError, ValueError):
        raise ErroLogisticaPDV("Valor cobrado do cliente inválido.")
    if valor < 0:
        raise ErroLogisticaPDV("O valor cobrado não pode ser negativo.")
    destinatario = _normalizar_destinatario_pdv(
        destinatario_dados
        or {
            "nome": cliente,
            "cep": destino,
        }
    )
    pendentes = validar_destinatario_pdv(destinatario)
    if pendentes:
        raise ErroLogisticaPDV(
            "Complete os dados do destinatário antes da contratação: "
            + ", ".join(pendentes)
        )
    remetente = {"name": "Oficina", "postal_code": str(origem or "").strip()}
    claim = reivindicar_rascunho_persistente(
        draft_operation_id, claim_owner_id
    )
    if claim_token and (
        claim["owner_token"] != str(claim_token)
        or claim["fencing_version"] != claim_fencing_version
    ):
        raise ErroLogisticaPDV(
            "A propriedade do rascunho mudou antes da contratação."
        )
    operation_id, payload = _criar_reserva_pdv(
        draft_operation_id,
        cotacao_final,
        volumes_finais,
        valor,
        remetente,
        destinatario,
        dict(draft_snapshot or {}),
        claim,
        {
            "id": cliente_id,
            "nome": str(cliente or "").strip(),
        },
    )
    envio = {
        "provider": provider,
        "oficina_id": resolver_oficina_id(),
        "cotacao": cotacao_final,
        "volumes": volumes_finais,
        "remetente": remetente,
        "destinatario": destinatario,
        "cliente_id": cliente_id,
        "valor_cobrado_cliente": valor,
        "valor_segurado": 0,
        "modalidade_entrega": "TRANSPORTADORA",
        "referencia": operation_id,
        "_registrar_checkpoint": lambda etapa, detalhes=None: (
            registrar_checkpoint_pdv(
                operation_id, etapa, detalhes, claim=claim
            )
        ),
    }
    chamar = contratador or criar_etiqueta
    try:
        resultado = chamar(envio)
    except LicencaLogisticaInativa as exc:
        _marcar_falha_local(operation_id, exc, claim)
        raise
    except ErroProvedorLocal as exc:
        _marcar_falha_local(operation_id, exc, claim)
        raise
    except Exception as exc:
        _marcar_pendente(operation_id, exc, claim=claim)
        raise OperacaoPendenteConciliacaoPDV(
            "A resposta do provedor ficou incerta. Não contrate novamente; "
            "concilie esta operação.",
            operation_id,
            claim,
        ) from exc
    try:
        return _persistir_resultado_pdv(
            operation_id, payload, dict(resultado or {}), claim
        )
    except Exception as exc:
        _marcar_pendente(
            operation_id, exc, dict(resultado or {}), claim=claim
        )
        raise OperacaoPendenteConciliacaoPDV(
            "A contratação respondeu, mas o vínculo local não foi concluído. "
            "Concilie a operação; não crie outra etiqueta.",
            operation_id,
            claim,
        ) from exc


def conciliar_contratacao_pdv(
    operation_id: str,
    provider_shipment_id: str,
    role: str,
    *,
    confirmado_por: str,
    justificativa: str,
    rastreador: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    claim_token: str = "",
    claim_fencing_version: Any = None,
) -> dict[str, Any]:
    """Consulta e vincula um ID externo conhecido, sem contratar novamente."""
    validar_acesso_logistica_pdv(role)
    garantir_estrutura_logistica()
    operacao = obter_operacao_logistica(operation_id)
    if (
        not operacao
        or str(operacao.get("source_type") or "").upper() != SOURCE_TYPE_PDV
        or operacao.get("source_id") not in (None, "")
    ):
        raise ErroLogisticaPDV("A operação não pertence a uma venda PDV aberta.")
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        validar_claim_pdv(
            conn,
            str(operacao.get("draft_operation_id") or ""),
            claim_token,
            claim_fencing_version,
        )
        conn.commit()
    if not _texto(operacao.get("draft_operation_id")) or not _texto(
        operacao.get("draft_context_hash")
    ):
        raise ErroLogisticaPDV(
            "Operação legada sem identidade de rascunho. "
            "A conciliação automática não está autorizada."
        )
    estado = str(operacao.get("state") or "").upper()
    if estado not in _ESTADOS_RECUPERAVEIS:
        raise ErroLogisticaPDV("A operação não está em estado recuperável.")
    if not _texto(confirmado_por) or not _texto(justificativa):
        raise ErroLogisticaPDV(
            "A conciliação exige usuário e justificativa."
        )
    provider_id = _texto(provider_shipment_id)
    if not provider_id:
        raise ErroLogisticaPDV("Informe o identificador externo confirmado.")
    provider_id_salvo = _texto(operacao.get("provider_operation_id"))
    if provider_id_salvo and provider_id_salvo != provider_id:
        raise ErroLogisticaPDV(
            "O identificador não corresponde ao já registrado na operação."
        )
    payload = _json(operacao.get("payload_json"), dict)
    historico = list(payload.get("historico_conciliacao") or [])
    historico.append(
        {
            "provider_shipment_id": provider_id,
            "usuario": str(confirmado_por),
            "justificativa": str(justificativa),
            "data_hora": _agora(),
        }
    )
    payload["historico_conciliacao"] = historico
    consulta = {
        "provider": operacao.get("provider"),
        "provider_shipment_id": provider_id,
        "status_envio": "",
        "codigo_rastreio": "",
    }
    rastreio = (rastreador or rastrear_envio)(consulta)
    if not isinstance(rastreio, dict) or not rastreio:
        raise ErroLogisticaPDV(
            "O provedor não retornou evidência estruturada para conciliação."
        )
    provider_retorno = _texto(
        rastreio.get("provider_shipment_id")
        or rastreio.get("order_id")
        or rastreio.get("id")
    )
    if not provider_retorno:
        raise ErroLogisticaPDV(
            "A resposta do provedor não identificou a contratação consultada."
        )
    if provider_retorno != provider_id:
        raise ErroLogisticaPDV(
            "O identificador retornado pelo provedor diverge do solicitado."
        )
    provider_consulta = _texto(rastreio.get("provider") or operacao.get("provider"))
    if provider_consulta.lower() != str(operacao.get("provider") or "").lower():
        raise ErroLogisticaPDV(
            "A resposta de conciliação pertence a outro provedor."
        )
    status_externo = str(rastreio.get("status") or "").strip().upper()
    status_normalizado = _STATUS_CONCILIACAO_VALIDOS.get(status_externo)
    if not status_normalizado:
        raise ErroLogisticaPDV(
            "O provedor não retornou status reconhecido para conciliação."
        )
    resultado_salvo = dict(payload.get("resultado_externo") or {})
    resultado = {
        **resultado_salvo,
        **rastreio,
        "provider": operacao.get("provider"),
        "provider_shipment_id": provider_id,
        "codigo_rastreio": rastreio.get("codigo_rastreio") or "",
        "status_envio": status_normalizado,
    }
    if estado != OPERACAO_PENDENTE_CONCILIACAO:
        _marcar_pendente(
            operation_id,
            ErroLogisticaPDV("conciliação manual"),
            claim={
                "owner_token": claim_token,
                "fencing_version": claim_fencing_version,
            },
        )
    return _persistir_resultado_pdv(
        operation_id,
        payload,
        resultado,
        {
            "owner_token": claim_token,
            "fencing_version": claim_fencing_version,
        },
    )
