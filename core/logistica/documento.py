# -*- coding: utf-8 -*-
"""Classificação documental do envio (Etapa 5D.5.4.1).

Função pura, sem emitir/consultar/transmitir documentos fiscais e sem acessar
provedores. Classifica a documentação do envio em ``NF``, ``DECLARACAO`` ou
``INSUFICIENTE`` a partir de informações explícitas fornecidas pelo chamador.
``valor_total`` nunca é usado; ``valor_declarado`` permanece ``None``.
"""

from __future__ import annotations

import math
from typing import Any

#: Situações documentais.
SITUACAO_NF = "NF"
SITUACAO_DECLARACAO = "DECLARACAO"
SITUACAO_INSUFICIENTE = "INSUFICIENTE"

#: Status de correspondência por item.
CORRESPONDENTE = "correspondente"
DIVERGENTE = "divergente"
NAO_COMPARAVEL = "nao_comparavel"


def _texto(valor: Any) -> str:
    return "" if valor is None else str(valor).strip()


def _chave_valida(chave: Any) -> bool:
    """Chave de acesso: exatamente 44 caracteres, todos numéricos.

    Não remove letras, espaços ou pontuação: qualquer caractere não numérico
    ASCII (0-9) ou tamanho diferente de 44 reprova a chave.
    """
    if not isinstance(chave, str):
        return False
    return len(chave) == 44 and all(ch in "0123456789" for ch in chave)


def _numero(valor: Any) -> float | None:
    if isinstance(valor, bool):
        return None
    if isinstance(valor, (int, float)):
        try:
            numero = float(valor)
        except OverflowError:
            return None
    else:
        texto = _texto(valor).replace(",", ".")
        if not texto:
            return None
        try:
            numero = float(texto)
        except (TypeError, ValueError, OverflowError):
            return None
    return numero if math.isfinite(numero) else None


def _inteiro(valor: Any) -> int | None:
    numero = _numero(valor)
    if numero is None or not numero.is_integer():
        return None
    return int(numero)


def _comparar_item(item_conteudo: Any, item_nf: Any) -> dict[str, Any]:
    """Compara um item de conteúdo com um item da NF (sem aproximação).

    Itens que não sejam dicionários ou com estrutura inválida resultam em
    ``nao_comparavel``; nunca lançam exceção.
    """
    if not isinstance(item_conteudo, dict):
        return {"ref": "", "nome": "", "status": NAO_COMPARAVEL,
                "detalhes": ["item_conteudo_invalido"]}
    if not isinstance(item_nf, dict):
        return {"ref": _texto(item_conteudo.get("ref")), "nome": _texto(item_conteudo.get("nome")),
                "status": NAO_COMPARAVEL, "detalhes": ["item_nf_invalido"]}

    nome_c = _texto(item_conteudo.get("nome"))
    nome_n = _texto(item_nf.get("nome") or item_nf.get("nome_produto") or item_nf.get("descricao"))
    qtd_c = _inteiro(item_conteudo.get("quantidade"))
    qtd_n = _inteiro(item_nf.get("quantidade") if "quantidade" in item_nf else item_nf.get("qtd"))
    unit_c = _numero(item_conteudo.get("valor_unitario"))
    unit_n = _numero(
        item_nf.get("valor_unitario")
        if "valor_unitario" in item_nf
        else item_nf.get("preco_unitario")
    )

    status = CORRESPONDENTE
    detalhes: list[str] = []

    if not nome_c or not nome_n:
        status = NAO_COMPARAVEL
        detalhes.append("descricao_insuficiente")
    elif nome_c.casefold() != nome_n.casefold():
        status = DIVERGENTE
        detalhes.append("descricao_divergente")

    if qtd_c is None or qtd_n is None:
        if status != DIVERGENTE:
            status = NAO_COMPARAVEL
        detalhes.append("quantidade_indisponivel")
    elif qtd_c != qtd_n:
        status = DIVERGENTE
        detalhes.append("quantidade_divergente")

    if unit_c is None or unit_n is None:
        if status != DIVERGENTE:
            status = NAO_COMPARAVEL
        detalhes.append("valor_unitario_indisponivel")
    elif not math.isclose(unit_c, unit_n, rel_tol=1e-9, abs_tol=1e-9):
        status = DIVERGENTE
        detalhes.append("valor_unitario_divergente")

    return {
        "ref": _texto(item_conteudo.get("ref")),
        "nome": nome_c,
        "status": status,
        "detalhes": detalhes,
    }


def _avaliar_nf(conteudo_itens: list[Any], nf_info: Any) -> dict[str, Any]:
    if not isinstance(nf_info, dict):
        return {"aplicavel": False, "situacao": None, "correspondencia": None,
                "pendencias": [], "dados": None, "autorizada": False, "gerado": False}

    chave = nf_info.get("chave")
    if not _chave_valida(chave):
        return {
            "aplicavel": True,
            "situacao": None,
            "correspondencia": None,
            "pendencias": ["NF com chave de acesso ausente ou inválida (44 dígitos numéricos)."],
            "dados": {"chave": "", "numero": _texto(nf_info.get("numero"))},
            "autorizada": False,
            "gerado": False,
        }

    itens_nf = nf_info.get("itens")
    if not isinstance(itens_nf, (list, tuple)) or not itens_nf:
        return {
            "aplicavel": True,
            "situacao": None,
            "correspondencia": None,
            "pendencias": ["NF informada sem itens para comparação."],
            "dados": {"chave": chave, "numero": _texto(nf_info.get("numero"))},
            "autorizada": False,
            "gerado": False,
        }

    correspondencia: list[dict[str, Any]] = []
    usados: set[int] = set()
    falhou = False

    for item_c in conteudo_itens:
        if not isinstance(item_c, dict):
            correspondencia.append({
                "ref": "", "nome": "", "status": NAO_COMPARAVEL,
                "detalhes": ["item_conteudo_invalido"],
            })
            falhou = True
            continue

        candidatos: list[tuple[int, dict[str, Any]]] = []
        for idx_n, item_n in enumerate(itens_nf):
            if idx_n in usados:
                continue
            resultado = _comparar_item(item_c, item_n)
            if resultado["status"] == CORRESPONDENTE:
                candidatos.append((idx_n, resultado))

        if len(candidatos) == 1:
            idx_n, resultado = candidatos[0]
            usados.add(idx_n)
            resultado = dict(resultado)
            resultado["nf_indice"] = idx_n
            correspondencia.append(resultado)
        elif not candidatos:
            # Sem correspondência inequívoca: preserva detalhes do primeiro item não usado.
            base = _comparar_item(item_c, itens_nf[0]) if itens_nf else {
                "ref": _texto(item_c.get("ref")), "nome": _texto(item_c.get("nome")),
                "status": NAO_COMPARAVEL, "detalhes": [],
            }
            if base["status"] == CORRESPONDENTE:
                base["status"] = DIVERGENTE
                base["detalhes"] = ["sem_associacao_inequivoca"]
            correspondencia.append(base)
            falhou = True
        else:
            correspondencia.append({
                "ref": _texto(item_c.get("ref")),
                "nome": _texto(item_c.get("nome")),
                "status": NAO_COMPARAVEL,
                "detalhes": ["associacao_ambigua"],
            })
            falhou = True

    integral = (
        not falhou
        and len(correspondencia) == len(conteudo_itens)
        and len(usados) == len(itens_nf)
    )

    pendencias: list[str] = []
    if not integral:
        pendencias.append("Correspondência integral e inequívoca não comprovada entre itens e NF.")
    if integral and nf_info.get("autorizada") is not True:
        pendencias.append("Autorização da NF não confirmada.")

    return {
        "aplicavel": True,
        "situacao": SITUACAO_NF if (integral and nf_info.get("autorizada") is True) else None,
        "correspondencia": {"itens": correspondencia, "integral": integral},
        "pendencias": pendencias,
        "dados": {
            "chave": chave,
            "numero": _texto(nf_info.get("numero")),
            "serie": _texto(nf_info.get("serie")),
            "modelo": _texto(nf_info.get("modelo")),
        },
        "autorizada": nf_info.get("autorizada") is True,
        "gerado": nf_info.get("gerado") is True,
    }


def _avaliar_declaracao(declaracao_info: Any) -> dict[str, Any]:
    if not isinstance(declaracao_info, dict):
        return {"aplicavel": False, "situacao": None, "pendencias": [],
                "preparada": False, "gerado": False}

    elegivel = declaracao_info.get("elegivel") is True
    dados_completos = declaracao_info.get("dados_completos") is True
    gerado = declaracao_info.get("gerado") is True

    if not elegivel:
        return {
            "aplicavel": True, "situacao": None,
            "pendencias": ["Declaração de conteúdo sem elegibilidade confirmada."],
            "preparada": False, "gerado": False,
        }
    if not dados_completos:
        return {
            "aplicavel": True, "situacao": None,
            "pendencias": ["Declaração elegível, porém com dados incompletos."],
            "preparada": False, "gerado": False,
        }
    if gerado:
        return {
            "aplicavel": True, "situacao": SITUACAO_DECLARACAO,
            "pendencias": [], "preparada": True, "gerado": True,
        }
    return {
        "aplicavel": True, "situacao": None,
        "pendencias": ["Declaração preparada, mas ainda não gerada/confirmada."],
        "preparada": True, "gerado": False,
    }


def classificar_documento(
    os_resultado: Any,
    conteudo: Any,
    nf_info: Any = None,
    declaracao_info: Any = None,
    valor_declarado: float | None = None,
) -> dict[str, Any]:
    """Classifica a documentação do envio sem emitir/consultar/transmitir.

    - ``NF``: chave de 44 dígitos numéricos válida, correspondência integral e
      inequívoca dos itens **e** ``nf_info["autorizada"] is True``.
    - ``DECLARACAO``: elegibilidade confirmada, dados completos **e** documento
      efetivamente gerado (``declaracao_info["gerado"] is True``).
    - ``INSUFICIENTE``: demais casos.

    ``valor_declarado``, quando informado, é validado (finito, não negativo)
    e repassado no resultado; caso contrário permanece ``None``.
    """
    # Valida valor_declarado quando informado.
    if valor_declarado is not None:
        try:
            valor_declarado = float(valor_declarado)
        except (TypeError, ValueError):
            raise ValueError("valor_declarado deve ser numérico.")
        if not math.isfinite(valor_declarado) or valor_declarado < 0:
            raise ValueError("valor_declarado deve ser finito e não negativo.")
    itens_conteudo: list[Any] = []
    if isinstance(conteudo, dict) and isinstance(conteudo.get("itens_conteudo"), (list, tuple)):
        itens_conteudo = list(conteudo["itens_conteudo"])

    pendencias: list[str] = []
    if not itens_conteudo:
        pendencias.append("Nenhum item de conteúdo selecionado para o envio.")

    nf = _avaliar_nf(itens_conteudo, nf_info)
    decl = _avaliar_declaracao(declaracao_info)

    situacao = SITUACAO_INSUFICIENTE
    if nf.get("situacao") == SITUACAO_NF:
        situacao = SITUACAO_NF
    elif decl.get("situacao") == SITUACAO_DECLARACAO:
        situacao = SITUACAO_DECLARACAO

    pendencias.extend(nf.get("pendencias", []))
    pendencias.extend(decl.get("pendencias", []))
    if not nf.get("aplicavel") and not decl.get("aplicavel"):
        pendencias.append("Documentação fiscal ou declaração não informada.")

    return {
        "situacao": situacao,
        "documento_gerado": bool(nf.get("gerado") or decl.get("gerado")),
        "declaracao_preparada": bool(decl.get("preparada")),
        "dados_documentais": {
            "nf": nf.get("dados"),
            "nf_autorizada": bool(nf.get("autorizada")),
            "declaracao": {
                "elegivel": isinstance(declaracao_info, dict)
                and declaracao_info.get("elegivel") is True,
                "dados_completos": isinstance(declaracao_info, dict)
                and declaracao_info.get("dados_completos") is True,
                "gerado": bool(decl.get("gerado")),
            },
        },
        "itens_conteudo": itens_conteudo,
        "correspondencia": nf.get("correspondencia"),
        "pendencias": pendencias,
        "valor_declarado": valor_declarado,
    }