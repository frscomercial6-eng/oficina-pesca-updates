# -*- coding: utf-8 -*-
"""Extração conservadora do CONTEÚDO dos envios (Etapa 5D.5.3.1).

Funções puras, sem acesso a banco, interface ou provedores. Normaliza os itens
de uma O.S. (``itens_detalhes``) e permite selecionar explicitamente quais
itens serão enviados. Nenhum item é selecionado automaticamente; itens
REPROVADO são sempre excluídos; ``valor_total`` nunca é usado como valor
declarado; a situação documental permanece ``INSUFICIENTE`` nesta etapa.
"""

from __future__ import annotations

import json
import math
from typing import Any

from core.logistica.models import ConteudoFisico, EquipamentoTransportado, ItemSolto

#: Status de item que impede o envio.
STATUS_REPROVADO = "REPROVADO"

#: Situação documental padrão (nada decidido nesta etapa).
DOC_INSUFICIENTE = "INSUFICIENTE"

#: Campos de descrição/quantidade/valor/status reconhecidos (auditoria 5D.5.3).
_NOME_KEYS = ("nome_produto", "descricao", "item", "nome", "produto")
_QTD_KEYS = ("quantidade", "qtd")
_UNIT_KEYS = ("preco_unitario", "valor_unitario", "unitario")
_TOTAL_KEYS = ("total_item", "valor_total", "total")
_STATUS_KEYS = ("status", "status_item")


def _texto(valor: Any) -> str:
    return "" if valor is None else str(valor).strip()


def _parse_float(valor: Any) -> float | None:
    """Converte em float finito; ``None`` se inválido (bool/NaN/inf/texto)."""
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
    if not math.isfinite(numero):
        return None
    return numero


def _parse_int(valor: Any) -> int | None:
    """Converte em inteiro somente se numericamente inteiro; senão ``None``."""
    numero = _parse_float(valor)
    if numero is None or not numero.is_integer():
        return None
    return int(numero)


def _primeiro(dados: dict[str, Any], chaves: tuple[str, ...]) -> Any:
    for chave in chaves:
        if chave in dados and dados[chave] not in (None, ""):
            return dados[chave]
    return None


def _normalizar_item(item: Any, ref: str) -> dict[str, Any]:
    """Normaliza um item (lista/tupla ou dict) preservando a origem ``ref``."""
    status = ""
    if isinstance(item, (list, tuple)):
        nome = _texto(item[0]) if len(item) > 0 else ""
        qtd_raw = item[1] if len(item) > 1 else None
        unit_raw = item[2] if len(item) > 2 else None
        total_raw = item[3] if len(item) > 3 else None
        status = _texto(item[4]).upper() if len(item) > 4 else ""
    elif isinstance(item, dict):
        nome = _texto(_primeiro(item, _NOME_KEYS))
        qtd_raw = _primeiro(item, _QTD_KEYS)
        unit_raw = _primeiro(item, _UNIT_KEYS)
        total_raw = _primeiro(item, _TOTAL_KEYS)
        status = _texto(_primeiro(item, _STATUS_KEYS)).upper()
    else:
        return {
            "ref": ref,
            "nome": "",
            "quantidade": None,
            "valor_unitario": None,
            "total_item": None,
            "status": "",
            "reprovado": False,
            "problemas": ["formato_invalido"],
        }

    quantidade = _parse_int(qtd_raw)
    valor_unitario = _parse_float(unit_raw)
    total_item = _parse_float(total_raw)

    problemas: list[str] = []
    if quantidade is None or quantidade <= 0:
        problemas.append("quantidade_invalida")
    # Não substitui unitário ausente por total/quantidade (regra 9).
    if valor_unitario is None or valor_unitario < 0:
        problemas.append("valor_unitario_invalido")
    elif valor_unitario == 0:
        problemas.append("valor_unitario_zero")

    reprovado = status == STATUS_REPROVADO
    if reprovado:
        problemas.append("reprovado")

    return {
        "ref": ref,
        "nome": nome,
        "quantidade": quantidade,
        "valor_unitario": valor_unitario,
        "total_item": total_item,
        "status": status,
        "reprovado": reprovado,
        "problemas": problemas,
    }


def _obter_itens_brutos(os_resultado: Any) -> list[Any]:
    if not isinstance(os_resultado, dict):
        return []
    itens = os_resultado.get("itens")
    if isinstance(itens, (list, tuple)):
        return list(itens)
    os_dados = os_resultado.get("os")
    if isinstance(os_dados, dict):
        bruto = os_dados.get("itens_detalhes")
        if isinstance(bruto, (list, tuple)):
            return list(bruto)
        if isinstance(bruto, str) and bruto.strip():
            try:
                dados = json.loads(bruto)
            except (TypeError, ValueError):
                return []
            if isinstance(dados, (list, tuple)):
                return list(dados)
    return []


def extrair_conteudo_envio(
    os_resultado: Any,
    itens_selecionados: Any = None,
    valor_declarado: float | None = None,
    valor_segurado: float | None = None,
) -> dict[str, Any]:
    """Extrai e normaliza o conteúdo do envio, sem seleção automática.

    ``itens_selecionados``: coleção de ``ref`` (ex.: ``{"item-0"}``) escolhidos
    explicitamente pelo chamador. ``None``/vazio seleciona nada.

    ``valor_declarado`` e ``valor_segurado``, quando informados, são validados
    (finito, não negativo) e repassados para o envio; quando ausentes,
    permanecem ``None``.

    Retorna dict com: ``itens`` (normalizados), ``selecionados``,
    ``nao_selecionados``, ``reprovados``, ``invalidos``, ``itens_conteudo``
    (apenas aceitos), ``pendencias``, ``valor_declarado`` e
    ``situacao_documental`` (sempre ``INSUFICIENTE`` nesta etapa).
    """
    brutos = _obter_itens_brutos(os_resultado)
    selecionados_refs = (
        {_texto(r) for r in itens_selecionados}
        if isinstance(itens_selecionados, (list, tuple, set))
        else set()
    )

    # Valida valores declarado/segurado quando informados.
    if valor_declarado is not None:
        try:
            valor_declarado = float(valor_declarado)
        except (TypeError, ValueError):
            raise ValueError("valor_declarado deve ser numérico.")
        if not math.isfinite(valor_declarado) or valor_declarado < 0:
            raise ValueError("valor_declarado deve ser finito e não negativo.")
    if valor_segurado is not None:
        try:
            valor_segurado = float(valor_segurado)
        except (TypeError, ValueError):
            raise ValueError("valor_segurado deve ser numérico.")
        if not math.isfinite(valor_segurado) or valor_segurado < 0:
            raise ValueError("valor_segurado deve ser finito e não negativo.")

    itens: list[dict[str, Any]] = []
    selecionados: list[str] = []
    nao_selecionados: list[str] = []
    reprovados: list[str] = []
    invalidos: list[str] = []
    itens_conteudo: list[dict[str, Any]] = []

    for idx, bruto in enumerate(brutos):
        ref = f"item-{idx}"
        item = _normalizar_item(bruto, ref)
        itens.append(item)

        if item["reprovado"]:
            reprovados.append(ref)
            continue
        if item["problemas"]:
            invalidos.append(ref)
            # Mesmo selecionado, não entra no conteúdo por estar inválido.
            continue
        if ref in selecionados_refs:
            selecionados.append(ref)
            itens_conteudo.append(
                {
                    "nome": item["nome"],
                    "quantidade": item["quantidade"],
                    "valor_unitario": item["valor_unitario"],
                }
            )
        else:
            nao_selecionados.append(ref)

    pendencias: list[str] = []
    if not brutos:
        pendencias.append("Nenhum item encontrado na O.S.")
    if brutos and not selecionados_refs:
        pendencias.append("Selecione explicitamente os itens que serão enviados.")
    # Referências selecionadas que não existem: pendência explícita, sem fallback.
    inexistentes = selecionados_refs - {item["ref"] for item in itens}
    if inexistentes:
        pendencias.append(
            "Referências selecionadas inexistentes: "
            + ", ".join(sorted(inexistentes))
        )
    if invalidos:
        pendencias.append("Há itens com dados inválidos/incompletos.")
    if reprovados:
        pendencias.append("Há itens REPROVADO que não podem ser enviados.")
    # Limitação conhecida: estruturas aninhadas em dados_adicionais não expostas.
    if isinstance(os_resultado, dict):
        os_dados = os_resultado.get("os")
        if isinstance(os_dados, dict):
            adicionais = os_dados.get("dados_adicionais")
            if isinstance(adicionais, str) and "equipamentos" in adicionais:
                pendencias.append(
                    "Itens em dados_adicionais.equipamentos não expostos pelo contrato atual."
                )

    return {
        "itens": itens,
        "selecionados": selecionados,
        "nao_selecionados": nao_selecionados,
        "reprovados": reprovados,
        "invalidos": invalidos,
        "itens_conteudo": itens_conteudo,
        "pendencias": pendencias,
        "valor_declarado": valor_declarado,
        "valor_segurado": valor_segurado,
        "situacao_documental": DOC_INSUFICIENTE,
    }


# ---------------------------------------------------------------------------
#  Conteúdo físico da remessa (Etapa 5D.7C)
#
#  Camada pura, em memória, que usa os equipamentos expostos por
#  ``os_read.obter_os_para_logistica()``. Não persiste seleções, não gera
#  volumes e não altera a classificação documental.
# ---------------------------------------------------------------------------

#: Condição física de um item solto.
CONDICAO_SOLTO = "SOLTO"
CONDICAO_INSTALADO = "INSTALADO"


def _quantidade_positiva(valor: Any, padrao: int = 1) -> tuple[bool, int, bool]:
    """Valida quantidade inteira positiva.

    Retorna ``(ok, valor, invalido)``. ``invalido`` indica valor presente e
    reprovado (bool, float, texto, <= 0). Ausência usa ``padrao``.
    """
    if valor is None:
        return True, padrao, False
    if isinstance(valor, bool) or not isinstance(valor, int):
        return False, padrao, True
    if valor <= 0:
        return False, padrao, True
    return True, valor, False


def _valor_manual(valor: Any) -> tuple[bool, float | None, bool]:
    """Valida valor manual não negativo e finito.

    Retorna ``(ok, valor, invalido)``. Aceita apenas ``int``/``float`` (não
    ``bool``); não aceita texto nem conversões silenciosas. Ausência → ``None``.
    """
    if valor is None:
        return True, None, False
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        return False, None, True
    try:
        numero = float(valor)
    except (TypeError, ValueError, OverflowError):
        return False, None, True
    if not math.isfinite(numero) or numero < 0:
        return False, None, True
    return True, numero, False


def _equipamentos_atuais(os_resultado: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(os_resultado, dict):
        return {}
    equipamentos = os_resultado.get("equipamentos")
    if not isinstance(equipamentos, (list, tuple)):
        return {}
    mapa: dict[str, dict[str, Any]] = {}
    for equipamento in equipamentos:
        if isinstance(equipamento, dict) and isinstance(equipamento.get("ref"), str):
            mapa[equipamento["ref"]] = equipamento
    return mapa


def _selecoes_de_equipamentos(selecao: Any) -> list[Any]:
    if not isinstance(selecao, dict):
        return []
    equipamentos = selecao.get("equipamentos")
    return list(equipamentos) if isinstance(equipamentos, (list, tuple)) else []


def _avaliar_valores(item: dict[str, Any], rotulo: str,
                     pendencias: list[str]) -> dict[str, float | None]:
    valores: dict[str, float | None] = {}
    for campo in ("valor_comercial", "valor_declarado", "valor_segurado"):
        ok, valor, invalido = _valor_manual(item.get(campo))
        if invalido:
            pendencias.append(f"{rotulo}: {campo} inválido; ignorado.")
            valores[campo] = None
        else:
            valores[campo] = valor
    return valores


def _assinatura_valida(assinatura: Any) -> bool:
    """Verifica assinatura SHA-256: string hexadecimal de exatos 64 caracteres."""
    if not isinstance(assinatura, str) or len(assinatura) != 64:
        return False
    return all(ch in "0123456789abcdefABCDEF" for ch in assinatura)


def _indice_item(ref: Any, equip_ref: str, total: int) -> int | None:
    """Extrai o índice M de ``equip-N:item-M`` de forma estrita.

    Rejeita qualquer formato diferente, sufixo malformado, índice negativo,
    não numérico, excessivamente longo ou fora dos limites. Retorna ``None``
    quando inválido; nunca lança exceção.
    """
    if not isinstance(ref, str):
        return None
    partes = ref.split(":")
    if len(partes) != 2 or partes[0] != equip_ref:
        return None
    sufixo = partes[1]
    if not sufixo.startswith("item-"):
        return None
    digitos = sufixo[len("item-"):]
    if not digitos or len(digitos) > 64:
        return None
    if not all(ch in "0123456789" for ch in digitos):
        return None
    try:
        indice = int(digitos)
    except (ValueError, OverflowError):
        return None
    if indice < 0 or indice >= total:
        return None
    if ref != f"{equip_ref}:item-{indice}":
        return None
    return indice


def _refs_duplicadas(itens: Any) -> set[str]:
    """Retorna as referências que aparecem mais de uma vez na seleção."""
    if not isinstance(itens, (list, tuple)):
        return set()
    contagem: dict[str, int] = {}
    for item in itens:
        if isinstance(item, dict) and isinstance(item.get("ref"), str):
            ref = item["ref"]
            contagem[ref] = contagem.get(ref, 0) + 1
    return {ref for ref, total in contagem.items() if total > 1}


def _processar_item_solto(
    item: Any,
    equip_ref: str,
    atual: dict[str, Any],
    pendencias: list[str],
    duplicados: set[str],
) -> ItemSolto | None:
    if not isinstance(item, dict):
        return None

    ref = item.get("ref")
    itens = atual.get("itens") if isinstance(atual, dict) else None
    total = len(itens) if isinstance(itens, (list, tuple)) else 0
    indice = _indice_item(ref, equip_ref, total)
    if indice is None:
        pendencias.append(f"Referência de item inválida para {equip_ref}: {ref!r}.")
        return None
    if ref in duplicados:
        # Duplicidade é rejeitada de forma conservadora (não inclui o item).
        return None

    mercadoria = item.get("mercadoria_fisica")
    condicao = item.get("condicao")

    if mercadoria is not True:
        if mercadoria is None and condicao in (None, ""):
            # Classificação não iniciada: não inclui e não gera pendência.
            return None
        if mercadoria is False:
            # Exclusão explícita por não ser mercadoria física.
            return None
        pendencias.append(
            f"{ref}: natureza/condição não confirmada; item não incluído."
        )
        return None

    if condicao == CONDICAO_INSTALADO:
        return None
    if condicao != CONDICAO_SOLTO:
        pendencias.append(f"{ref}: condição não confirmada; item não incluído.")
        return None

    ok_qtd, quantidade, _ = _quantidade_positiva(item.get("quantidade"))
    if not ok_qtd:
        pendencias.append(f"{ref}: quantidade inválida; item não incluído.")
        return None

    valores = _avaliar_valores(item, ref, pendencias)
    descricao = _descricao_item_original(atual, indice) or ""

    return ItemSolto(
        ref=ref,
        equip_origem=equip_ref,
        descricao=descricao,
        quantidade=quantidade,
        valor_comercial=valores["valor_comercial"],
        valor_declarado=valores["valor_declarado"],
        valor_segurado=valores["valor_segurado"],
        condicao=CONDICAO_SOLTO,
    )


def _descricao_item_original(atual: dict[str, Any], indice: int) -> str | None:
    """Recupera a descrição original do item pelo índice (sem inferir)."""
    itens = atual.get("itens") if isinstance(atual, dict) else None
    if not isinstance(itens, (list, tuple)):
        return None
    if indice < 0 or indice >= len(itens):
        return None
    bruto = itens[indice]
    if isinstance(bruto, (list, tuple)) and bruto:
        return _texto(bruto[0])
    if isinstance(bruto, dict):
        return _texto(_primeiro(bruto, _NOME_KEYS))
    return ""


def preparar_conteudo_fisico(
    os_resultado: Any,
    selecao: Any,
    valor_declarado: float | None = None,
    valor_segurado: float | None = None,
) -> dict[str, Any]:
    """Prepara o conteúdo físico selecionado da remessa (função pura).

    - Nenhum equipamento é selecionado automaticamente.
    - Equipamento só entra com ``selecionado is True``, ``ref`` existente e
      ``assinatura`` igual à atual da O.S.; divergência invalida o equipamento
      e seus itens soltos.
    - Item só entra como solto com ``mercadoria_fisica is True`` e
      ``condicao == "SOLTO"``; ``INSTALADO`` e não confirmados ficam de fora.
    - ``valor_declarado``/``valor_segurado``, quando informados, são validados
      (finito, não negativo) e repassados; não são preenchidos automaticamente.
      ``valor_total``/``sinal``/``saldo`` são ignorados.
    - Não cria volumes e não altera a classificação documental.
    """
    # Valida valores declarado/segurado quando informados.
    if valor_declarado is not None:
        try:
            valor_declarado = float(valor_declarado)
        except (TypeError, ValueError):
            raise ValueError("valor_declarado deve ser numérico.")
        if not math.isfinite(valor_declarado) or valor_declarado < 0:
            raise ValueError("valor_declarado deve ser finito e não negativo.")
    if valor_segurado is not None:
        try:
            valor_segurado = float(valor_segurado)
        except (TypeError, ValueError):
            raise ValueError("valor_segurado deve ser numérico.")
        if not math.isfinite(valor_segurado) or valor_segurado < 0:
            raise ValueError("valor_segurado deve ser finito e não negativo.")
    os_dados = os_resultado.get("os") if isinstance(os_resultado, dict) else {}
    os_id = os_dados.get("id") if isinstance(os_dados, dict) else None
    mapa = _equipamentos_atuais(os_resultado)

    transportados: list[EquipamentoTransportado] = []
    itens_soltos: list[ItemSolto] = []
    pendencias: list[str] = []
    vistos_equip: set[str] = set()
    quantidade_total = 0

    for selecao_eq in _selecoes_de_equipamentos(selecao):
        if not isinstance(selecao_eq, dict):
            continue
        ref = selecao_eq.get("ref")
        atual = mapa.get(ref) if isinstance(ref, str) else None
        if atual is None:
            pendencias.append(f"Referência inexistente na O.S.: {ref!r}.")
            continue
        if ref in vistos_equip:
            continue
        if selecao_eq.get("selecionado") is not True:
            continue

        assinatura_atual = atual.get("assinatura")
        assinatura_sel = selecao_eq.get("assinatura")
        if not _assinatura_valida(assinatura_atual):
            pendencias.append(
                f"{ref}: assinatura atual ausente ou inválida; equipamento não incluído."
            )
            continue
        if not _assinatura_valida(assinatura_sel):
            pendencias.append(
                f"{ref}: assinatura da seleção ausente ou inválida; seleção e itens invalidados."
            )
            continue
        if assinatura_sel != assinatura_atual:
            pendencias.append(
                f"{ref}: assinatura divergente; seleção e itens invalidados."
            )
            continue

        ok_qtd, quantidade, _ = _quantidade_positiva(selecao_eq.get("quantidade"))
        if not ok_qtd:
            pendencias.append(f"{ref}: quantidade inválida; equipamento não incluído.")
            continue

        valores = _avaliar_valores(selecao_eq, str(ref), pendencias)
        vistos_equip.add(ref)
        transportados.append(
            EquipamentoTransportado(
                ref=str(ref),
                assinatura=str(assinatura_atual),
                descricao=_texto(atual.get("descricao")),
                defeito=_texto(atual.get("defeito")),
                quantidade=quantidade,
                valor_comercial=valores["valor_comercial"],
                valor_declarado=valores["valor_declarado"],
                valor_segurado=valores["valor_segurado"],
            )
        )
        quantidade_total += quantidade

        itens_sel = selecao_eq.get("itens")
        duplicados = _refs_duplicadas(itens_sel)
        for ref_dup in sorted(duplicados):
            pendencias.append(f"{ref_dup}: referência duplicada; item não incluído.")
        for item in itens_sel if isinstance(itens_sel, (list, tuple)) else []:
            solto = _processar_item_solto(
                item, str(ref), atual, pendencias, duplicados
            )
            if solto is not None:
                itens_soltos.append(solto)
                quantidade_total += solto.quantidade

    return ConteudoFisico(
        os_id=os_id if isinstance(os_id, int) and not isinstance(os_id, bool) else None,
        equipamentos_transportados=transportados,
        itens_soltos=itens_soltos,
        quantidade_mercadorias=quantidade_total,
        valores={
            "declarado": valor_declarado,
            "segurado": valor_segurado,
        },
        pendencias=pendencias,
    ).to_dict()