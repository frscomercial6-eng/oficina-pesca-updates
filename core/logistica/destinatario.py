# -*- coding: utf-8 -*-
"""Leitura e preparação dos dados do DESTINATÁRIO para a Logística.

Fonte oficial: cadastro ``clientes`` (SELECT por ``cliente_id`` numérico já
confirmado pelo resolvedor). O endereço histórico da O.S.
(``cliente_endereco``, texto livre) é mantido separado e nunca substitui o
endereço cadastral estruturado.

Nesta camada não há INSERT/UPDATE/DELETE, não se busca cliente por nome ou
telefone e não se expõe CPF/CNPJ integral.
"""

from __future__ import annotations

from typing import Any

from config import get_db_connection
from validador_fiscal import somente_digitos

#: Campos obrigatórios do endereço postal para considerar pronto para cotação.
_CAMPOS_OBRIGATORIOS = (
    "nome",
    "telefone",
    "cep",
    "rua",
    "numero",
    "bairro",
    "cidade",
    "estado",
)

#: Rótulos legíveis dos campos (para ``campos_pendentes``).
_ROTULOS = {
    "nome": "Nome",
    "telefone": "Telefone",
    "email": "E-mail",
    "cep": "CEP",
    "rua": "Rua",
    "numero": "Número",
    "complemento": "Complemento",
    "bairro": "Bairro",
    "cidade": "Cidade",
    "estado": "Estado",
}

#: Colunas oficiais lidas do cadastro de clientes.
_COLUNAS_CLIENTE = (
    "id",
    "nome",
    "telefone",
    "email",
    "cpf_cnpj",
    "cep",
    "rua",
    "numero",
    "bairro",
    "cidade",
    "estado",
)


def _texto(valor: Any) -> str:
    return "" if valor is None else str(valor).strip()


def _mascarar_documento(valor: Any) -> str:
    """Mascara o documento, preservando apenas os 2 últimos dígitos."""
    digitos = somente_digitos(valor)
    if not digitos:
        return ""
    return "*" * max(0, len(digitos) - 2) + digitos[-2:]


def _normalizar_cliente_id(cliente_id: Any) -> int | None:
    """Converte ``cliente_id`` em inteiro positivo, ou ``None`` se inválido.

    Rejeita booleanos, floats (inclusive 10.0), zero, negativos, strings vazias
    e textos não numéricos. Strings com espaços são aceitas após ``strip``.
    """
    if isinstance(cliente_id, bool):
        return None
    if isinstance(cliente_id, int):
        return cliente_id if cliente_id > 0 else None
    if isinstance(cliente_id, str):
        texto = cliente_id.strip()
        if not texto or not texto.isdigit():
            return None
        valor = int(texto)
        return valor if valor > 0 else None
    return None


def _montar_view_model(row: dict[str, Any]) -> dict[str, Any]:
    """Monta o view-model normalizado a partir da linha de ``clientes``."""
    dados = {
        "cliente_id": row.get("id"),
        "nome": _texto(row.get("nome")),
        # Documento mascarado: nunca expor o valor integral.
        "cpf_cnpj": _mascarar_documento(row.get("cpf_cnpj")),
        "telefone": _texto(row.get("telefone")),
        "email": _texto(row.get("email")),
        "cep": _texto(row.get("cep")),
        "rua": _texto(row.get("rua")),
        "numero": _texto(row.get("numero")),
        # Não existe coluna oficial de complemento no cadastro.
        "complemento": "",
        "bairro": _texto(row.get("bairro")),
        "cidade": _texto(row.get("cidade")),
        "estado": _texto(row.get("estado")),
    }

    pendentes = [
        _ROTULOS[campo]
        for campo in _CAMPOS_OBRIGATORIOS
        if not dados[campo]
    ]
    if not dados["email"]:
        pendentes.append(_ROTULOS["email"])

    dados["campos_pendentes"] = pendentes
    dados["pronto_para_cotacao"] = not any(
        not dados[campo] for campo in _CAMPOS_OBRIGATORIOS
    )
    return dados


def obter_dados_destinatario(cliente_id: Any) -> dict[str, Any] | None:
    """Retorna o view-model do destinatário (cliente) ou ``None`` se indisponível.

    - Lê ``clientes`` por ``id`` (somente SELECT, parametrizado).
    - Não busca por nome/telefone; ``cliente_id`` deve ser o identificador oficial.
    - ID inválido, cliente inexistente ou erro de leitura → ``None``.
    - Não realiza INSERT/UPDATE/DELETE.
    """
    cid = _normalizar_cliente_id(cliente_id)
    if cid is None:
        return None

    try:
        with get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                f"SELECT {', '.join(_COLUNAS_CLIENTE)} FROM clientes WHERE id = ?",
                (cid,),
            )
            row = cur.fetchone()
            if not row:
                return None
            colunas = [desc[0] for desc in cur.description]
    except Exception:
        return None

    return _montar_view_model(dict(zip(colunas, row)))


def combinar_enderecos(
    destinatario: dict[str, Any] | None,
    cliente_endereco: Any = "",
) -> dict[str, Any]:
    """Combina o cadastro do cliente com o endereço histórico da O.S.

    Mantém estritamente separados:

    - ``endereco_cadastral``: dados postais estruturados do cadastro oficial.
    - ``endereco_os_original``: texto livre de ``cliente_endereco`` (O.S.).

    Nunca substitui nem sobrescreve um pelo outro, e não interpreta o texto
    livre como endereço estruturado.
    """
    if not destinatario:
        return {
            "cliente_id": None,
            "endereco_cadastral": None,
            "endereco_os_original": _texto(cliente_endereco),
            "campos_pendentes": list(_ROTULOS.values()),
            "pronto_para_cotacao": False,
        }

    endereco_cadastral = {
        "cep": destinatario.get("cep", ""),
        "rua": destinatario.get("rua", ""),
        "numero": destinatario.get("numero", ""),
        "complemento": destinatario.get("complemento", ""),
        "bairro": destinatario.get("bairro", ""),
        "cidade": destinatario.get("cidade", ""),
        "estado": destinatario.get("estado", ""),
    }

    return {
        "cliente_id": destinatario.get("cliente_id"),
        "endereco_cadastral": endereco_cadastral,
        "endereco_os_original": _texto(cliente_endereco),
        "campos_pendentes": list(destinatario.get("campos_pendentes", [])),
        "pronto_para_cotacao": bool(destinatario.get("pronto_para_cotacao")),
    }


def preparar_destinatario(
    cliente_id: Any,
    os_resultado: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Atalho: lê o cliente e combina com o endereço histórico da O.S.

    ``os_resultado`` é o retorno de ``os_read.obter_os_para_logistica`` (usa a
    chave ``cliente_endereco``). Não interpreta o texto livre.
    """
    destinatario = obter_dados_destinatario(cliente_id)
    endereco_os = ""
    if isinstance(os_resultado, dict):
        endereco_os = os_resultado.get("cliente_endereco", "")
    return combinar_enderecos(destinatario, endereco_os)