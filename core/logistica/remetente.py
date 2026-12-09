# -*- coding: utf-8 -*-
"""Leitura e preparação dos dados do REMETENTE (oficina) para a Logística.

Fonte oficial: tabela ``dados_oficina`` (registro ``id = 1``). A leitura é
exclusivamente ``SELECT`` parametrizado, sem criar/atualizar registros e sem
interpretar o texto livre ``endereco_oficina`` como endereço estruturado.
"""

from __future__ import annotations

from typing import Any

from config import get_db_connection

#: Campos obrigatórios para considerar o remetente pronto para cotação.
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

#: Rótulos legíveis dos campos pendentes.
_ROTULOS = {
    "nome": "Nome",
    "telefone": "Telefone",
    "email": "E-mail",
    "inscricao_estadual": "Inscrição Estadual",
    "documento": "Documento",
    "cep": "CEP",
    "rua": "Rua",
    "numero": "Número",
    "complemento": "Complemento",
    "bairro": "Bairro",
    "cidade": "Cidade",
    "estado": "Estado",
}


def _texto(valor: Any) -> str:
    return "" if valor is None else str(valor).strip()


def _obter_inscricao_estadual() -> str:
    """Lê a inscrição estadual da configuração fiscal oficial.

    Fonte: ``carregar_configuracao_fiscal().parametros_gerais["emitente_ie"]``.
    Retorna ``""`` quando ausente, vazia ou em erro (nunca inventa "ISENTO").
    """
    try:
        from configuracao_fiscal import carregar_configuracao_fiscal

        cfg = carregar_configuracao_fiscal()
        parametros = getattr(cfg, "parametros_gerais", None) or {}
        return _texto(parametros.get("emitente_ie"))
    except Exception:
        return ""


def _montar_view_model(
    registro: dict[str, Any], inscricao_estadual: str = ""
) -> dict[str, Any]:
    """Monta o view-model normalizado a partir do registro de ``dados_oficina``."""
    from validador_fiscal import cnpj_valido, cpf_valido, somente_digitos

    tipo_log = _texto(registro.get("logistica_documento_tipo")).upper()
    num_log = _texto(registro.get("logistica_documento_numero"))
    doc_legado = _texto(registro.get("cnpj_oficina"))

    documento = ""
    documento_tipo = ""
    inconsistente = False

    if num_log and tipo_log:
        documento = num_log
        documento_tipo = tipo_log
        if tipo_log == "CPF":
            if not cpf_valido(num_log):
                inconsistente = True
        elif tipo_log == "CNPJ":
            if not cnpj_valido(num_log):
                inconsistente = True
        else:
            # Tipo desconhecido (ex.: RG) nunca é aceito silenciosamente.
            inconsistente = True
    elif num_log and not tipo_log:
        # Número sem tipo: não infere; trata como pendente.
        documento = num_log
        documento_tipo = ""
        inconsistente = True
    elif tipo_log and not num_log:
        # Tipo sem número: configuração parcial, sem fallback silencioso.
        documento_tipo = tipo_log
        inconsistente = True
    elif doc_legado:
        # Compatibilidade com bancos antigos (sem campos logísticos).
        documento = doc_legado
        documento_tipo = (
            "CPF" if len(somente_digitos(doc_legado)) <= 11 else "CNPJ"
        )
        if documento_tipo == "CPF":
            if not cpf_valido(doc_legado):
                inconsistente = True
        else:
            if not cnpj_valido(doc_legado):
                inconsistente = True

    dados = {
        "nome": _texto(registro.get("nome_oficina")),
        "cpf_cnpj": documento,
        "cpf_cnpj_tipo": documento_tipo,
        "documento_inconsistente": inconsistente,
        "endereco_original": _texto(registro.get("endereco_oficina")),
        "telefone": _texto(registro.get("telefone_oficina")),
        # Fonte oficial: configuração fiscal (emitente_ie).
        "inscricao_estadual": _texto(inscricao_estadual),
        # Não há fonte oficial de e-mail do remetente; permanece vazio.
        "email": "",
        # Endereço estruturado não é derivado do texto livre.
        "cep": "",
        "rua": "",
        "numero": "",
        "complemento": "",
        "bairro": "",
        "cidade": "",
        "estado": "",
    }

    pendentes = [
        _ROTULOS[campo]
        for campo in _CAMPOS_OBRIGATORIOS
        if not dados[campo]
    ]
    # E-mail e inscrição estadual não são obrigatórios, mas ficam pendentes se vazios.
    if not dados["email"]:
        pendentes.append(_ROTULOS["email"])
    if not dados["inscricao_estadual"]:
        pendentes.append(_ROTULOS["inscricao_estadual"])
    if inconsistente or not documento:
        pendentes.append(_ROTULOS["documento"])

    dados["campos_pendentes"] = pendentes
    dados["pronto_para_cotacao"] = not any(
        not dados[campo] for campo in _CAMPOS_OBRIGATORIOS
    )
    return dados


#: Colunas lidas de ``dados_oficina`` (algumas podem não existir em bancos antigos).
_COLUNAS_REMETENTE = (
    "nome_oficina",
    "cnpj_oficina",
    "endereco_oficina",
    "telefone_oficina",
    "logistica_documento_tipo",
    "logistica_documento_numero",
)


def obter_dados_remetente() -> dict[str, Any] | None:
    """Retorna o view-model do remetente (oficina) ou ``None`` se indisponível.

    - Lê ``dados_oficina`` id=1 (somente SELECT, parametrizado).
    - Prioriza ``logistica_documento_tipo/numero``; usa ``cnpj_oficina`` apenas
      como compatibilidade quando os campos logísticos estão vazios.
    - Não cria registro quando ausente; retorna ``None``.
    - Não interpreta ``endereco_oficina``; preserva o texto original.
    - Em erro de leitura, retorna ``None`` (sem dados fictícios).
    """
    try:
        with get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute("PRAGMA table_info(dados_oficina)")
            colunas = {str(row[1]) for row in cur.fetchall()}
            if not colunas:
                return None
            selecionar = [c for c in _COLUNAS_REMETENTE if c in colunas]
            cur.execute(
                f"SELECT {', '.join(selecionar)} FROM dados_oficina WHERE id = 1"
            )
            row = cur.fetchone()
            if not row:
                return None
            registro = dict(zip(selecionar, row))
    except Exception:
        return None

    return _montar_view_model(registro, _obter_inscricao_estadual())