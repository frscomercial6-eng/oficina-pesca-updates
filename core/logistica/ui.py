# -*- coding: utf-8 -*-
"""Janela inicial do módulo FRS Logística.

Esta tela permite consultar uma O.S. existente (somente leitura) e visualizar
os dados operacionais disponíveis e os envios já associados. Não executa
operações externas, não grava dados e não chama provedores. As funcionalidades
de cotação, contratação, etiqueta e rastreamento serão acopladas em etapas
futuras.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from tkinter import messagebox
from typing import Any

import customtkinter as ctk

from config import get_db_connection
from core.i18n import t
from core.logistica.acesso import pode_abrir_interface_logistica
from core.logistica.cliente_resolver import resolver_cliente_logistica
from core.logistica.conteudo import preparar_conteudo_fisico
from core.logistica.credentials import (
    credencial_disponivel,
    obter_ambiente,
    resolver_oficina_id,
)
from core.logistica.impressao_etiqueta import (
    baixar_etiqueta,
    caminho_etiqueta_local,
    imprimir_etiqueta,
    visualizar_etiqueta,
)
from core.logistica.os_integration import (
    ErroLogisticaOS,
    OperacaoPendenteConciliacao,
    cancelar_envio_os,
    consultar_rastreamento_os,
    contratar_frete_os,
    cotar_fretes_os,
)
from core.logistica.os_read import obter_os_para_logistica

#: Texto exibido quando um valor está ausente.
_VAZIO = "—"

#: Cancelamento externo (F6) implementado e testado com mocks, mas NAO
#: homologado em sandbox real: o botao fica oculto na 1.0.68 e pode ser
#: reexposto apos a homologacao (nenhum codigo da F6 e removido).
_EXIBIR_CANCELAMENTO_EXTERNO = False

#: Rótulos (ordem) dos campos de resumo da O.S.
_CAMPOS_RESUMO = (
    ("Número da O.S.", "numero"),
    ("Cliente", "cliente"),
    ("Telefone", "telefone"),
    ("Equipamento", "equipamento"),
    ("Defeito / serviço", "defeito"),
    ("Status da O.S.", "status"),
    ("Status de entrega", "status_entrega"),
    ("Data de entrada", "data"),
    ("Data de finalização", "data_finalizacao"),
    ("Data de entrega", "data_entrega"),
    ("Endereço histórico", "endereco"),
)


#: Rótulos das condições físicas de um item na seleção temporária.
_CONDICAO_NAO_CLASSIFICADO = ""
_CONDICAO_SOLTO = "SOLTO"
_CONDICAO_INSTALADO = "INSTALADO"
_CONDICAO_NAO_INCLUIDO = "NAO_INCLUIDO"

_ROTULOS_CONDICAO = {
    _CONDICAO_NAO_CLASSIFICADO: "Não classificado",
    _CONDICAO_SOLTO: "Mercadoria física solta",
    _CONDICAO_INSTALADO: "Instalado no equipamento",
    _CONDICAO_NAO_INCLUIDO: "Não incluir",
}

_CONDICOES_VALIDAS = tuple(_ROTULOS_CONDICAO)

_ROTULO_POR_CONDICAO = {rotulo: condicao for condicao, rotulo in _ROTULOS_CONDICAO.items()}

#: Rótulos legíveis dos provedores nas cotações.
_PROVEDOR_ROTULO = {"superfrete": "SuperFrete", "melhor_envio": "Melhor Envio"}


@dataclass
class ContextoLogistica:
    """Contexto único da tela FRS Logística (origem O.S. ou PDV).

    A mesma tela/componentes/serviços atendem às duas origens; apenas a
    fonte do cliente e o adaptador de cotação/contratação mudam: O.S.
    despacha via ``os_integration`` e PDV via métodos do PDV que encapsulam
    ``pdv_integration`` (reserva/claim da venda). O cliente já vem vinculado
    ao contexto (O.S. consultada ou venda em andamento), sem nova pesquisa.
    """

    origem: str = "os"
    os_id: Any = None
    venda_ref: Any = None
    cliente: dict = field(default_factory=dict)
    itens: list = field(default_factory=list)
    equipamento_ref: str | None = None
    remetente: dict = field(default_factory=dict)
    destinatario: dict = field(default_factory=dict)
    pdv_ref: Any = None
    valor_total: float | None = None
    envio_atual: dict | None = None

    @classmethod
    def da_os(cls, os_id, cliente=None, equipamento_ref=None):
        return cls(
            origem="os",
            os_id=os_id,
            cliente=dict(cliente or {}),
            equipamento_ref=equipamento_ref,
        )

    @classmethod
    def do_pdv(cls, pdv_ref, cliente=None, remetente=None, destinatario=None,
               valor_total=None, envio_atual=None, venda_ref=None):
        return cls(
            origem="pdv",
            venda_ref=venda_ref,
            cliente=dict(cliente or {}),
            remetente=dict(remetente or {}),
            destinatario=dict(destinatario or {}),
            pdv_ref=pdv_ref,
            valor_total=valor_total,
            envio_atual=dict(envio_atual) if isinstance(envio_atual, dict) else None,
        )


def _numero_real(valor: Any) -> float:
    """Converte texto/número (aceita vírgula decimal) em float; erro se inválido."""
    if isinstance(valor, (int, float)):
        return float(valor)
    texto = str(valor or "").strip()
    if not texto:
        raise ValueError("valor vazio")
    if "," in texto:
        texto = texto.replace(".", "").replace(",", ".")
    return float(texto)


def montar_volumes_reais(
    peso: Any, altura: Any, largura: Any, comprimento: Any, quantidade: Any
) -> list[dict[str, float]]:
    """Monta volumes SOMENTE a partir de dados reales informados pelo usuário.

    Levanta ``ValueError`` quando qualquer dado está ausente/inválido ou não é
    positivo. Nunca usa valores padrão/fictícios.
    """
    peso_v = _numero_real(peso)
    altura_v = _numero_real(altura)
    largura_v = _numero_real(largura)
    comprimento_v = _numero_real(comprimento)
    try:
        qtd = int(float(str(quantidade).strip().replace(",", ".")))
    except (TypeError, ValueError):
        raise ValueError("quantidade inválida") from None
    if peso_v <= 0 or altura_v <= 0 or largura_v <= 0 or comprimento_v <= 0:
        raise ValueError("dimensões/peso devem ser maiores que zero")
    if qtd < 1:
        raise ValueError("quantidade de volumes inválida")
    volume = {
        "peso_kg": peso_v,
        "altura_cm": altura_v,
        "largura_cm": largura_v,
        "comprimento_cm": comprimento_v,
    }
    return [dict(volume) for _ in range(qtd)]


def rota_cep_valido(valor: Any) -> bool:
    return len("".join(c for c in str(valor or "") if c.isdigit())) == 8


def rotulo_cotacao(cotacao: dict) -> str:
    """Rótulo curto e inequívoco de uma cotação (provedor distinto)."""
    provedor = str((cotacao or {}).get("provider") or "").strip().lower()
    nome_provedor = _PROVEDOR_ROTULO.get(provedor, provedor or "?")
    transportadora = str(cotacao.get("transportadora") or "").strip()
    servico = str(cotacao.get("servico") or "").strip()
    try:
        valor = float(cotacao.get("valor_cotado") or 0)
    except (TypeError, ValueError):
        valor = 0.0
    prazo = cotacao.get("prazo_dias")
    trecho_servico = " ".join(p for p in (transportadora, servico) if p)
    return f"{nome_provedor} — {trecho_servico} | R$ {valor:.2f} ({prazo}d)"


def envio_persistido_mais_recente(envios: Any) -> dict | None:
    """Último envio persistido com identificador externo real (ignora vazios)."""
    candidatos = [
        e
        for e in (envios or [])
        if isinstance(e, dict) and str(e.get("provider_shipment_id") or "").strip()
    ]
    if not candidatos:
        return None

    def _chave(item: dict, indice: int) -> tuple[int, int]:
        try:
            return (int(item.get("id") or 0), indice)
        except (TypeError, ValueError):
            return (0, indice)

    return max(enumerate(candidatos), key=lambda par: _chave(par[1], par[0]))[1]


_STATUS_ENVIO_SEM_CANCELAMENTO = frozenset(
    {"CANCELADO", "POSTADO", "EM_TRANSITO", "ENTREGUE"}
)


def envio_pode_cancelar(envio: Any) -> bool:
    """Elegibilidade local para exibir/acionar o cancelamento externo.

    Somente SuperFrete/Melhor Envio com identificador externo e status que
    ainda admite cancelamento pelas regras dos provedores (nao postado,
    nao entregue, nao cancelado). A decisao final e sempre do provedor.
    """
    if not isinstance(envio, dict):
        return False
    provider = str(envio.get("provider") or "").strip().lower()
    if provider not in _PROVEDOR_ROTULO:
        return False
    if not str(envio.get("provider_shipment_id") or "").strip():
        return False
    status = str(envio.get("status_envio") or "").strip().upper()
    return status not in _STATUS_ENVIO_SEM_CANCELAMENTO


def _texto(valor: Any) -> str:
    """Converte ``valor`` em texto legível, usando ``_VAZIO`` quando ausente."""
    if valor is None:
        return _VAZIO
    texto = str(valor).strip()
    if not texto or texto.upper() == "VAZIO":
        return _VAZIO
    return texto


#: Rótulos das posições do formato canônico de item (lista de 5 campos):
#: [descrição, quantidade, unitário, total, status] — conforme ``tela_os``.
_ROTULOS_ITEM = ("Descrição", "Qtd", "Unit", "Total", "Status")

#: Mapeamento de chaves do formato de item em dicionário (emissão fiscal).
_CAMPOS_ITEM_DICT = (
    ("nome_produto", "Descrição"),
    ("quantidade", "Qtd"),
    ("preco_unitario", "Unit"),
    ("total_item", "Total"),
)

#: Campos de envio exibidos no resumo (somente quando disponíveis).
_CAMPOS_ENVIO_RESUMO = (
    ("provider", "Provedor"),
    ("transportadora", "Transportadora"),
    ("servico", "Modalidade"),
    ("status_envio", "Status"),
    ("valor_frete", "Frete"),
    ("codigo_rastreio", "Rastreio"),
)


def _formatar_item_dict(item: dict) -> str | None:
    """Formata um item em dicionário preservando chaves conhecidas e extras."""
    partes: list[str] = []
    mapeadas = {chave for chave, _ in _CAMPOS_ITEM_DICT}
    for chave, rotulo in _CAMPOS_ITEM_DICT:
        texto = str(item.get(chave, "")).strip()
        if texto:
            partes.append(f"{rotulo}: {texto}")
    for chave, valor in item.items():
        if chave in mapeadas:
            continue
        texto = str(valor).strip()
        if texto:
            partes.append(f"{chave}: {texto}")
    return " | ".join(partes) if partes else None


def _formatar_item(item: Any) -> str | None:
    """Formata um item da O.S. em uma linha, preservando todos os campos.

    Aceita listas/tuplas (formato canônico de ``itens_detalhes``, com 5 ou mais
    posições) e dicionários (formato de emissão fiscal). Retorna ``None`` apenas
    quando o item não tem conteúdo aproveitável.
    """
    if isinstance(item, dict):
        return _formatar_item_dict(item)
    if isinstance(item, (list, tuple)):
        partes = [str(p).strip() for p in item]
        if not any(partes):
            return None
        if len(partes) >= len(_ROTULOS_ITEM):
            rotulos = list(_ROTULOS_ITEM) + [
                f"Campo {i + 1}" for i in range(len(_ROTULOS_ITEM), len(partes))
            ]
            return " | ".join(
                f"{rotulo}: {valor}"
                for rotulo, valor in zip(rotulos, partes)
                if valor
            )
        return " | ".join(p for p in partes if p)
    texto = str(item).strip()
    return texto or None


def _formatar_itens(itens: Any) -> list[str]:
    """Converte a lista de itens em linhas legíveis, ignorando entradas vazias."""
    if not isinstance(itens, (list, tuple)):
        return []
    linhas: list[str] = []
    for item in itens:
        linha = _formatar_item(item)
        if linha:
            linhas.append(linha)
    return linhas


def _formatar_envios(envios: Any) -> list[str]:
    """Converte a lista de envios em linhas legíveis, ignorando entradas vazias.

    Exibe somente os campos realmente existentes no repositório/modelo
    (``provider``, ``transportadora``, ``servico``, ``status_envio``,
    ``valor_frete``, ``codigo_rastreio``) e apenas quando preenchidos.
    """
    if not isinstance(envios, (list, tuple)):
        return []
    linhas: list[str] = []
    for envio in envios:
        if not isinstance(envio, dict):
            continue
        partes: list[str] = []
        for chave, rotulo in _CAMPOS_ENVIO_RESUMO:
            if chave not in envio:
                continue
            valor = envio.get(chave)
            if valor is None:
                continue
            texto = str(valor).strip()
            if not texto:
                continue
            if chave == "valor_frete":
                try:
                    if float(texto) == 0.0:
                        continue
                    texto = f"R$ {float(texto):.2f}"
                except (TypeError, ValueError):
                    pass
            partes.append(f"{rotulo}: {texto}")
        if partes:
            linhas.append("  •  " + " | ".join(partes))
    return linhas


def montar_dados_exibicao(resultado: dict | None) -> dict | None:
    """Monta a estrutura de exibição a partir do retorno de ``obter_os_para_logistica``.

    Função pura (não toca em Tk), para permitir testes isolados. Retorna ``None``
    quando a O.S. não existe. Campos ausentes, listas vazias e estruturas
    inesperadas são tratados sem lançar exceção.
    """
    if not isinstance(resultado, dict):
        return None
    os_dados = resultado.get("os")
    if not isinstance(os_dados, dict):
        return None

    resumo = {
        "numero": _texto(os_dados.get("id")),
        "cliente": _texto(os_dados.get("cliente")),
        "telefone": _texto(os_dados.get("telefone_cliente_whatsapp")),
        "equipamento": _texto(os_dados.get("equipamento")),
        "defeito": _texto(os_dados.get("defeito") or os_dados.get("resumo_equipamento_defeito")),
        "status": _texto(os_dados.get("status")),
        "status_entrega": _texto(os_dados.get("status_entrega")),
        "data": _texto(os_dados.get("data")),
        "data_finalizacao": _texto(os_dados.get("data_finalizacao")),
        "data_entrega": _texto(os_dados.get("data_entrega")),
        "endereco": _texto(resultado.get("cliente_endereco")),
    }

    return {
        "resumo": resumo,
        "itens": _formatar_itens(resultado.get("itens")),
        "envios": _formatar_envios(resultado.get("envios")),
    }


def _conteudo_texto(valor: Any) -> str:
    """Converte um valor do conteúdo físico em texto, sem usar travessão."""
    return "" if valor is None else str(valor).strip()


def _conteudo_quantidade(valor: Any) -> int:
    """Normaliza quantidade para inteiro não negativo, sem recalcular valores."""
    if isinstance(valor, bool) or not isinstance(valor, int) or valor < 0:
        return 0
    return valor


def _conteudo_como_dict(conteudo_fisico: Any) -> dict:
    """Aceita o dict de ``preparar_conteudo_fisico`` ou um dataclass equivalente."""
    if isinstance(conteudo_fisico, dict):
        return conteudo_fisico
    conversor = getattr(conteudo_fisico, "to_dict", None)
    if callable(conversor):
        try:
            dados = conversor()
        except Exception:
            return {}
        return dados if isinstance(dados, dict) else {}
    return {}


def _conteudo_lista(valor: Any) -> list:
    return list(valor) if isinstance(valor, (list, tuple)) else []


def _indice_item_selecao(ref: Any, equip_ref: Any, total: int) -> int | None:
    """Extrai o índice de ``equip-N:item-M`` sem reconstruir a referência."""
    if not isinstance(ref, str) or not isinstance(equip_ref, str):
        return None
    prefixo = f"{equip_ref}:item-"
    if not ref.startswith(prefixo):
        return None
    digitos = ref[len(prefixo):]
    if not digitos or len(digitos) > 64 or not digitos.isdigit():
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


def _quantidade_item_original(item: Any) -> int | None:
    """Lê a quantidade original válida; ``None`` quando ausente/inválida."""
    valor = None
    if isinstance(item, (list, tuple)) and len(item) > 1:
        valor = item[1]
    elif isinstance(item, dict):
        valor = item.get("quantidade", item.get("qtd"))
    if isinstance(valor, bool):
        return None
    if isinstance(valor, int):
        return valor if valor > 0 else None
    if isinstance(valor, str) and valor.strip().isdigit():
        numero = int(valor.strip())
        return numero if numero > 0 else None
    return None


def _formatar_volume_conteudo(volume: Any, indice: int) -> dict | None:
    """Formata um volume preservando número, dimensões e unidade originais."""
    if not isinstance(volume, dict) and not callable(getattr(volume, "to_dict", None)):
        return None
    dados = _conteudo_como_dict(volume)
    return {
        "indice": indice,
        "peso_kg": dados.get("peso_kg"),
        "altura_cm": dados.get("altura_cm"),
        "largura_cm": dados.get("largura_cm"),
        "comprimento_cm": dados.get("comprimento_cm"),
        "tipo_embalagem": _conteudo_texto(dados.get("tipo_embalagem")),
    }


def montar_dados_conteudo(conteudo_fisico: Any) -> dict:
    """Monta a view-model do conteúdo físico para exibição (função pura).

    Recebe o retorno de ``preparar_conteudo_fisico()`` (dict) e devolve uma
    estrutura previsível, sem lançar exceções para entradas ``None``, inválidas
    ou incompletas. Não recalcula valores, não converte unidades e não inventa
    volumes: ``quantidade_mercadorias`` e ``quantidade_volumes`` permanecem
    grandezas distintas.
    """
    dados = _conteudo_como_dict(conteudo_fisico)

    equipamentos = []
    for equipamento in _conteudo_lista(dados.get("equipamentos_transportados")):
        item = _conteudo_como_dict(equipamento)
        if not item:
            continue
        equipamentos.append(
            {
                "ref": _conteudo_texto(item.get("ref")),
                "descricao": _conteudo_texto(item.get("descricao")),
                "defeito": _conteudo_texto(item.get("defeito")),
                "quantidade": _conteudo_quantidade(item.get("quantidade")),
                "valor_comercial": item.get("valor_comercial"),
                "valor_declarado": item.get("valor_declarado"),
                "valor_segurado": item.get("valor_segurado"),
            }
        )

    itens_soltos = []
    for solto in _conteudo_lista(dados.get("itens_soltos")):
        item = _conteudo_como_dict(solto)
        if not item:
            continue
        itens_soltos.append(
            {
                "ref": _conteudo_texto(item.get("ref")),
                "equip_origem": _conteudo_texto(item.get("equip_origem")),
                "descricao": _conteudo_texto(item.get("descricao")),
                "quantidade": _conteudo_quantidade(item.get("quantidade")),
                "condicao": _conteudo_texto(item.get("condicao")),
                "valor_comercial": item.get("valor_comercial"),
                "valor_declarado": item.get("valor_declarado"),
                "valor_segurado": item.get("valor_segurado"),
            }
        )

    volumes = []
    for indice, volume in enumerate(_conteudo_lista(dados.get("volumes"))):
        formatado = _formatar_volume_conteudo(volume, indice)
        if formatado is not None:
            volumes.append(formatado)

    valores = dados.get("valores")
    pendencias = [
        _conteudo_texto(pendencia)
        for pendencia in _conteudo_lista(dados.get("pendencias"))
    ]
    os_id = dados.get("os_id")

    return {
        "os_id": os_id if isinstance(os_id, int) and not isinstance(os_id, bool) else None,
        "equipamentos_transportados": equipamentos,
        "itens_soltos": itens_soltos,
        "quantidade_mercadorias": _conteudo_quantidade(
            dados.get("quantidade_mercadorias")
        ),
        "quantidade_volumes": len(volumes),
        "volumes": volumes,
        "valores": dict(valores) if isinstance(valores, dict) else {},
        "pendencias": pendencias,
    }


#: Campos cadastrais existentes no schema de ``clientes`` (Etapa 5C.5a).
_CAMPOS_CADASTRais = (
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

#: Rótulos legíveis dos campos cadastrais.
_ROTULOS_CADASTRais = {
    "nome": "Nome",
    "telefone": "Telefone",
    "email": "E-mail",
    "cpf_cnpj": "CPF/CNPJ",
    "cep": "CEP",
    "rua": "Rua",
    "numero": "Número",
    "bairro": "Bairro",
    "cidade": "Cidade",
    "estado": "Estado",
}


def _campo_preenchido(valor: Any) -> bool:
    """Indica se um campo cadastral tem conteúdo aproveitável."""
    return bool(str(valor or "").strip())


def situacao_cadastral_cliente(cliente: Any) -> dict:
    """Informa a situação cadastral de um cliente (função pura, sem Tk).

    Retorna:
        {
            "preenchidos": [chaves...],
            "ausentes": [chaves...],
            "completo": bool,
            "complementar": [rótulos...],
            "nome_preenchido": bool,
            "telefone_preenchido": bool,
        }

    Não expõe valores (documento nunca é retornado), não decide autorização de
    envio e não modifica o dicionário de entrada. Entrada inválida é tratada
    como cadastro vazio (todos os campos ausentes).
    """
    dados = cliente if isinstance(cliente, dict) else {}

    preenchidos: list[str] = []
    ausentes: list[str] = []
    for campo in _CAMPOS_CADASTRais:
        if _campo_preenchido(dados.get(campo)):
            preenchidos.append(campo)
        else:
            ausentes.append(campo)

    return {
        "preenchidos": preenchidos,
        "ausentes": ausentes,
        "completo": not ausentes,
        "complementar": [_ROTULOS_CADASTRais[c] for c in ausentes],
        "nome_preenchido": "nome" in preenchidos,
        "telefone_preenchido": "telefone" in preenchidos,
    }


#: Ordem dos campos lidos de ``clientes`` para preencher o formulário oficial.
_ORDEM_CLIENTE = (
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


def carregar_cliente_completo(cliente_id: Any) -> dict | None:
    """Carrega o registro completo de um cliente pelo id (somente leitura).

    Retorna ``dict`` com ``id, nome, telefone, email, cpf_cnpj, cep, rua,
    numero, bairro, cidade, estado`` ou ``None`` se não existir / falhar.
    Não altera o banco.
    """
    try:
        cid = int(cliente_id or 0)
    except (TypeError, ValueError):
        return None
    if cid <= 0:
        return None
    try:
        with get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                f"SELECT {', '.join(_ORDEM_CLIENTE)} FROM clientes WHERE id = ?",
                (cid,),
            )
            row = cur.fetchone()
            if not row:
                return None
            colunas = [d[0] for d in cur.description]
            return dict(zip(colunas, row))
    except Exception:
        return None


def montar_dados_cliente(cliente: Any) -> dict:
    """Monta a view-model de exibição do cliente (função pura, sem Tk).

    Não expõe valores sensíveis (CPF/CNPJ não é retornado). ``complementar``
    lista os campos ausentes para orientar a complementação.
    """
    dados = cliente if isinstance(cliente, dict) else {}
    situacao = situacao_cadastral_cliente(dados)

    endereco = ", ".join(
        p for p in (
            " ".join(
                x for x in (
                    _texto(dados.get("rua")),
                    _texto(dados.get("numero")),
                ) if x != _VAZIO
            ),
            _texto(dados.get("bairro")),
            " ".join(
                x for x in (
                    _texto(dados.get("cidade")),
                    _texto(dados.get("estado")),
                ) if x != _VAZIO
            ),
        ) if p
    )

    return {
        "id": dados.get("id"),
        "nome": _texto(dados.get("nome")),
        "telefone": _texto(dados.get("telefone")),
        "email": _texto(dados.get("email")),
        "cpf_cnpj_preenchido": "cpf_cnpj" in situacao["preenchidos"],
        "endereco": endereco or _VAZIO,
        "completo": situacao["completo"],
        "complementar": situacao["complementar"],
    }


def aplicar_atualizacao_cliente(cliente_id: Any,
                                carregador=carregar_cliente_completo) -> dict:
    """Recarrega o cliente após salvar e devolve o resultado da operação.

    Retorna ``{"ok": bool, "dados": dict|None, "motivo": str}``. Em falha,
    ``ok`` é ``False`` e ``dados`` é ``None`` (não apresentar como atualizado).
    """
    dados = carregador(cliente_id)
    if not dados:
        return {
            "ok": False,
            "dados": None,
            "motivo": "Não foi possível carregar o cadastro do cliente após salvar.",
        }
    return {"ok": True, "dados": montar_dados_cliente(dados), "motivo": ""}


def pode_cadastrar_novo(status_original: Any) -> bool:
    """Indica se a ação de cadastrar novo cliente pode ser oferecida.

    Só é permitida quando o resultado original do resolvedor for exatamente
    ``NAO_ENCONTRADO``. Falha de consulta nunca autoriza cadastro.
    """
    return status_original == "NAO_ENCONTRADO"


def sequencia_preenchimento(nome: Any, telefone: Any) -> list:
    """Sequência posicional compatível com ``FrmClientes`` (id=None)."""
    return [None, str(nome or ""), str(telefone or ""), "", "", "", "", "", "", "", ""]


def pre_cadastro_novo(nome: Any, telefone: Any,
                      resolver=resolver_cliente_logistica) -> dict:
    """Segunda verificação nome+telefone antes de abrir o cadastro novo.

    Retorna ``{"ok": bool, "status": str, "motivo": str, "resultado": dict}``.
    Bloqueia se faltar nome/telefone ou se a consulta não retornar
    ``NAO_ENCONTRADO``.
    """
    if not str(nome or "").strip() or not str(telefone or "").strip():
        return {
            "ok": False,
            "status": "DADOS_INSUFICIENTES",
            "motivo": "Nome e telefone são obrigatórios para cadastrar novo cliente.",
            "resultado": None,
        }

    resultado = resolver(nome, telefone, cpf_cnpj="")
    status = (resultado or {}).get("status")
    if status == "NAO_ENCONTRADO":
        return {"ok": True, "status": status, "motivo": "", "resultado": resultado}
    return {
        "ok": False,
        "status": status,
        "motivo": "Já existe cliente compatível (ou a consulta falhou); selecione/identifique o cadastro correto.",
        "resultado": resultado,
    }


def _id_valido(valor: Any) -> int | None:
    """Converte ``valor`` em inteiro positivo, ou ``None`` se inválido."""
    if isinstance(valor, bool):
        return None
    try:
        cid = int(valor)
    except (TypeError, ValueError):
        return None
    return cid if cid > 0 else None


_MOTIVOS_ESTADO = {
    "AMBIGUO": "Há mais de um cliente compatível; é necessária identificação manual.",
    "DADOS_INSUFICIENTES": "Dados de identificação insuficientes (nome/telefone).",
    "ERRO_CONSULTA": "Falha ao consultar o cadastro de clientes.",
    "NAO_ENCONTRADO": "Cliente não encontrado no cadastro.",
}


def identificar_cliente_da_os(os_dados: Any,
                              resolver=resolver_cliente_logistica,
                              carregador=carregar_cliente_completo) -> dict:
    """Identifica o cliente a partir dos dados da O.S. (função pura).

    Retorna ``{"status", "cliente_id", "dados", "nome", "telefone", "motivo"}``.
    Só retorna ``status="ENCONTRADO"`` com ``dados`` quando o id é válido e o
    cadastro oficial é carregado com sucesso.
    """
    dados = os_dados if isinstance(os_dados, dict) else {}
    nome = str(dados.get("cliente") or "").strip()
    telefone = str(dados.get("telefone_cliente_whatsapp") or "").strip()

    resultado = resolver(nome, telefone) or {}
    status = resultado.get("status")

    if status == "ENCONTRADO" and isinstance(resultado.get("cliente"), dict):
        cid = _id_valido(resultado["cliente"].get("id"))
        if cid is not None:
            cliente = carregador(cid)
            if cliente:
                return {
                    "status": "ENCONTRADO", "cliente_id": cid, "dados": cliente,
                    "nome": nome, "telefone": telefone, "motivo": "",
                }
        return {
            "status": "ERRO_CONSULTA", "cliente_id": None, "dados": None,
            "nome": nome, "telefone": telefone,
            "motivo": "Não foi possível carregar o cadastro do cliente identificado.",
        }

    return {
        "status": status, "cliente_id": None, "dados": None,
        "nome": nome, "telefone": telefone,
        "motivo": _MOTIVOS_ESTADO.get(status, "Situação do cliente desconhecida."),
    }


def dados_pos_salvamento(nome: Any, telefone: Any,
                         resolver=resolver_cliente_logistica) -> dict:
    """Após salvar, tenta identificar o novo cadastro (nome+telefone).

    Retorna ``{"identificado": bool, "cliente_id": int|None, "status": str,
    "motivo": str}``. Só vincula quando ``ENCONTRADO`` com id inteiro positivo.
    """
    resultado = resolver(nome, telefone, cpf_cnpj="") or {}
    status = resultado.get("status")
    cid = _id_valido(
        resultado["cliente"].get("id")
        if isinstance(resultado.get("cliente"), dict) else None
    )
    if status == "ENCONTRADO" and cid is not None:
        return {
            "identificado": True, "cliente_id": cid,
            "status": status, "motivo": "",
        }
    return {
        "identificado": False, "cliente_id": None, "status": status,
        "motivo": "Cadastro salvo, mas não foi possível confirmar identificação única na Logística.",
    }


class FrmLogistica(ctk.CTkToplevel):
    """Janela independente da Logística, no padrão visual do FRS Oficina."""

    def __init__(self, master, contexto: ContextoLogistica | None = None):
        super().__init__(master)
        self.title("FRS Logística")
        self.geometry("1100x700")
        self.configure(fg_color="#0f1720")
        self._contexto = contexto
        self._cliente_logistica_id = None
        self._cliente_nome = ""
        self._cliente_telefone = ""
        self._status_resolver_original = None
        self._cotacoes: list[dict] = []
        self._cotacao_selecionada: dict | None = None
        self._volumes_cotacao: list[dict] = []
        self._equipamento_ref_cotacao: str | None = None
        self._ultimo_envio: dict | None = None
        self._inicializar_estado_logistica()
        self._construir_interface()
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self._carregar_contexto_inicial()

    def _origem(self) -> str:
        ctx = getattr(self, "_contexto", None)
        origem = str(getattr(ctx, "origem", "") or "os").strip().lower()
        return origem if origem in ("os", "pdv") else "os"

    def _pdv_ref(self):
        ctx = getattr(self, "_contexto", None)
        return getattr(ctx, "pdv_ref", None) if ctx is not None else None

    def _carregar_contexto_inicial(self) -> None:
        """Aplica o contexto: PDV monta o resultado sintético da venda;
        O.S. pré-preenche e consulta automaticamente (sem nova pesquisa)."""
        ctx = getattr(self, "_contexto", None)
        if ctx is None:
            return
        cliente = dict(getattr(ctx, "cliente", None) or {})
        if cliente:
            self._cliente_logistica_id = (
                cliente.get("cliente_id") or cliente.get("id")
            )
            self._cliente_nome = str(
                cliente.get("nome") or cliente.get("cliente") or ""
            )
            self._cliente_telefone = str(cliente.get("telefone") or "")
        if self._origem() == "pdv":
            remetente = dict(getattr(ctx, "remetente", None) or {})
            destino = dict(cliente)
            envios = []
            envio_atual = getattr(ctx, "envio_atual", None)
            if isinstance(envio_atual, dict) and envio_atual:
                envios = [dict(envio_atual)]
                self._ultimo_envio = dict(envio_atual)
            self._os_resultado = {
                "os": {
                    "id": getattr(ctx, "venda_ref", None),
                    "valor_total": getattr(ctx, "valor_total", None),
                },
                "cliente_endereco": {
                    "cep": str(destino.get("cep") or ""),
                    "nome": self._cliente_nome,
                    "telefone": self._cliente_telefone,
                    "rua": str(destino.get("rua") or destino.get("endereco") or ""),
                    "numero": str(destino.get("numero") or ""),
                    "bairro": str(destino.get("bairro") or ""),
                    "cidade": str(destino.get("cidade") or ""),
                    "estado": str(destino.get("estado") or ""),
                },
                "remetente": {"cep": str(remetente.get("cep") or "")},
                "equipamentos": [],
                "envios": envios,
            }
            self._definir_mensagem(
                t(
                    "log_ctx_pdv_carregado",
                    default="Venda do PDV vinculada à logística.",
                ),
                cor="#2ecc71",
            )
            self._habilitar_botoes_frete()
            return
        os_id = getattr(ctx, "os_id", None)
        if os_id is not None and str(os_id).strip():
            try:
                self.ent_os.delete(0, "end")
                self.ent_os.insert(0, str(os_id))
            except Exception:
                pass
            self.consultar_os()

    # -- Construção da interface ------------------------------------------

    def _construir_interface(self) -> None:
        cabecalho = ctk.CTkFrame(self, fg_color="#1f2a38", corner_radius=15)
        cabecalho.pack(fill="x", padx=20, pady=(18, 10))

        ctk.CTkLabel(
            cabecalho,
            text="FRS Logística",
            font=("Arial", 22, "bold"),
            text_color="orange",
        ).pack(side="left", padx=18, pady=14)

        _ctx = getattr(self, "_contexto", None)
        _subtitulo = (
            t("log_ctx_titulo_pdv", default="PDV — venda vinculada")
            if _ctx is not None and str(getattr(_ctx, "origem", "") or "").lower() == "pdv"
            else t("log_ctx_titulo_os", default="Consulta de O.S. (somente leitura)")
        )
        ctk.CTkLabel(
            cabecalho,
            text=_subtitulo,
            font=("Arial", 12, "bold"),
            text_color="#f1c40f",
        ).pack(side="right", padx=18)

        # Área de consulta.
        consulta = ctk.CTkFrame(self, fg_color="#1f2a38", corner_radius=15)
        consulta.pack(fill="x", padx=20, pady=(0, 10))

        ctk.CTkLabel(
            consulta,
            text="Número da O.S.",
            font=("Arial", 13, "bold"),
            text_color="#ecf0f1",
        ).pack(side="left", padx=(18, 8), pady=12)

        self.ent_os = ctk.CTkEntry(consulta, width=160, placeholder_text="Ex.: 10")
        self.ent_os.pack(side="left", pady=12)
        self.ent_os.bind("<Return>", lambda _e: self.consultar_os())

        ctk.CTkButton(
            consulta,
            text="Consultar",
            fg_color="#e67e22",
            hover_color="#d35400",
            command=self.consultar_os,
        ).pack(side="left", padx=8, pady=12)

        # Fluxos de frete (habilitados após consulta de O.S.).
        self.btn_cotar = ctk.CTkButton(
            consulta,
            text="Cotar Frete",
            fg_color="#3498db",
            hover_color="#2980b9",
            command=self._acao_cotar_frete,
            state="disabled",
        )
        self.btn_cotar.pack(side="left", padx=4, pady=12)

        self.btn_etiqueta = ctk.CTkButton(
            consulta,
            text="Gerar Etiqueta",
            fg_color="#2ecc71",
            hover_color="#27ae60",
            command=self._acao_gerar_etiqueta,
            state="disabled",
        )
        self.btn_etiqueta.pack(side="left", padx=4, pady=12)

        self.btn_rastrear = ctk.CTkButton(
            consulta,
            text="Rastrear",
            fg_color="#9b59b6",
            hover_color="#8e44ad",
            command=self._acao_rastrear,
            state="disabled",
        )
        self.btn_rastrear.pack(side="left", padx=4, pady=12)

        self.btn_visualizar = ctk.CTkButton(
            consulta,
            text=t("log_ui_btn_visualizar", default="Visualizar Etiqueta"),
            fg_color="#7f8c8d",
            hover_color="#616a6b",
            command=self._acao_visualizar_etiqueta,
            state="disabled",
        )
        self.btn_visualizar.pack(side="left", padx=4, pady=12)

        self.btn_imprimir = ctk.CTkButton(
            consulta,
            text=t("log_ui_btn_imprimir", default="Imprimir Etiqueta"),
            fg_color="#2c3e50",
            hover_color="#1a252f",
            command=self._acao_imprimir_etiqueta,
            state="disabled",
        )
        self.btn_imprimir.pack(side="left", padx=4, pady=12)

        self.btn_cancelar = None
        if _EXIBIR_CANCELAMENTO_EXTERNO:
            self.btn_cancelar = ctk.CTkButton(
                consulta,
                text=t("log_cancel_btn_cancelar", default="Cancelar Envio"),
                fg_color="#c0392b",
                hover_color="#922b21",
                command=self._acao_cancelar_envio,
                state="disabled",
            )
            self.btn_cancelar.pack(side="left", padx=4, pady=12)

        self.lbl_mensagem = ctk.CTkLabel(
            consulta,
            text="Informe o número da O.S. e clique em Consultar.",
            font=("Arial", 12),
            text_color="#bdc3c7",
        )
        self.lbl_mensagem.pack(side="left", padx=18, pady=12)

        # Área do cliente identificado (preenchida após vinculação).
        self.frame_cliente = ctk.CTkFrame(self, fg_color="#1f2a38", corner_radius=15)
        self.frame_cliente.pack(fill="x", padx=20, pady=(0, 10))

        # Dados reais do pacote (sem valores padrão: a cotação exige preenchimento).
        frame_pacote = ctk.CTkFrame(self, fg_color="#1f2a38", corner_radius=15)
        frame_pacote.pack(fill="x", padx=20, pady=(0, 10))
        ctk.CTkLabel(
            frame_pacote,
            text=t("log_ui_pacote_titulo", default="Pacote (volume real)"),
            font=("Arial", 12, "bold"),
            text_color="#ecf0f1",
        ).pack(side="left", padx=(18, 8), pady=10)
        self.ent_peso = ctk.CTkEntry(frame_pacote, width=90, placeholder_text=t("log_ui_peso", default="Peso (kg)"))
        self.ent_peso.pack(side="left", padx=4, pady=10)
        self.ent_altura = ctk.CTkEntry(frame_pacote, width=90, placeholder_text=t("log_ui_altura", default="Altura (cm)"))
        self.ent_altura.pack(side="left", padx=4, pady=10)
        self.ent_largura = ctk.CTkEntry(frame_pacote, width=90, placeholder_text=t("log_ui_largura", default="Largura (cm)"))
        self.ent_largura.pack(side="left", padx=4, pady=10)
        self.ent_comprimento = ctk.CTkEntry(frame_pacote, width=110, placeholder_text=t("log_ui_comprimento", default="Comprimento (cm)"))
        self.ent_comprimento.pack(side="left", padx=4, pady=10)
        self.ent_volumes = ctk.CTkEntry(frame_pacote, width=90, placeholder_text=t("log_ui_qtd_volumes", default="Qtd. de volumes"))
        self.ent_volumes.pack(side="left", padx=4, pady=10)
        self.ent_valor_cobrado = ctk.CTkEntry(frame_pacote, width=150, placeholder_text=t("log_ui_valor_cobrado", default="Valor cobrado do cliente (R$)"))
        self.ent_valor_cobrado.pack(side="left", padx=4, pady=10)

        # CEPs editáveis somente no contexto PDV (origem/destino da venda);
        # na O.S. os CEPs vêm do cadastro consultado.
        self.ent_cep_origem = None
        self.ent_cep_destino = None
        _ctx_cep = getattr(self, "_contexto", None)
        if _ctx_cep is not None and str(getattr(_ctx_cep, "origem", "") or "").lower() == "pdv":
            frame_ceps = ctk.CTkFrame(self, fg_color="#1f2a38", corner_radius=15)
            frame_ceps.pack(fill="x", padx=20, pady=(0, 10))
            ctk.CTkLabel(
                frame_ceps,
                text=t("log_ctx_cep_origem", default="CEP de origem"),
                font=("Arial", 12, "bold"),
                text_color="#ecf0f1",
            ).pack(side="left", padx=(18, 8), pady=10)
            self.ent_cep_origem = ctk.CTkEntry(frame_ceps, width=140)
            self.ent_cep_origem.pack(side="left", padx=4, pady=10)
            _cep_origem_ini = str(
                (getattr(_ctx_cep, "remetente", None) or {}).get("cep") or ""
            )
            if _cep_origem_ini:
                self.ent_cep_origem.insert(0, _cep_origem_ini)
            ctk.CTkLabel(
                frame_ceps,
                text=t("log_ctx_cep_destino", default="CEP de destino"),
                font=("Arial", 12, "bold"),
                text_color="#ecf0f1",
            ).pack(side="left", padx=(18, 8), pady=10)
            self.ent_cep_destino = ctk.CTkEntry(frame_ceps, width=140)
            self.ent_cep_destino.pack(side="left", padx=4, pady=10)
            _cep_destino_ini = str(
                (getattr(_ctx_cep, "cliente", None) or {}).get("cep") or ""
            )
            if _cep_destino_ini:
                self.ent_cep_destino.insert(0, _cep_destino_ini)

        # Conexões OAuth por provedor: status SOMENTE LEITURA nesta tela.
        # Credenciais são geridas centralmente em Dados da Oficina.
        frame_conexoes = ctk.CTkFrame(self, fg_color="#1f2a38", corner_radius=15)
        frame_conexoes.pack(fill="x", padx=20, pady=(0, 10))
        ctk.CTkLabel(
            frame_conexoes,
            text=t("log_con_titulo", default="Conexões dos provedores"),
            font=("Arial", 12, "bold"),
            text_color="#ecf0f1",
        ).pack(anchor="w", padx=18, pady=(10, 2))
        self._lbl_estado_conexao: dict[str, Any] = {}
        self._btn_conectar_provedor: dict[str, Any] = {}
        # SuperFrete é o único provedor de frete apresentado ao cliente.
        # Melhor Envio permanece preservado internamente (não mostrado aqui).
        for provedor, nome_provedor in (
            ("superfrete", "SuperFrete"),
        ):
            linha = ctk.CTkFrame(frame_conexoes, fg_color="transparent")
            linha.pack(fill="x", padx=12, pady=(2, 8))
            ctk.CTkLabel(linha, text=nome_provedor, text_color="#ecf0f1").pack(
                side="left", padx=(6, 8)
            )
            lbl_estado = ctk.CTkLabel(linha, text="—", text_color="#f1c40f")
            lbl_estado.pack(side="left", padx=4)
            self._lbl_estado_conexao[provedor] = lbl_estado
        ctk.CTkLabel(
            frame_conexoes,
            text=t(
                "log_con_gerenciar_dados_oficina",
                default="Gerencie as credenciais em Dados da Oficina.",
            ),
            text_color="#95a5a6",
            font=("Arial", 11),
        ).pack(anchor="w", padx=18, pady=(0, 8))
        self._atualizar_status_conexoes()

        # Área de resultados com rolagem.
        corpo = ctk.CTkFrame(self, fg_color="#0d1b2a", corner_radius=15)
        corpo.pack(fill="both", expand=True, padx=20, pady=(0, 18))

        self.area_resultados = ctk.CTkScrollableFrame(corpo, fg_color="transparent")
        self.area_resultados.pack(fill="both", expand=True, padx=12, pady=12)

        self._limpar_resultados()

    # -- Ações -------------------------------------------------------------

    def _inicializar_estado_logistica(self) -> None:
        """Inicializa o estado temporário da O.S. e da seleção (sem persistir)."""
        self._os_resultado = None
        self._selecao_conteudo = {"equipamentos": []}
        self._pendencias_selecao = []
        self._cotacoes = []
        self._cotacao_selecionada = None
        self._volumes_cotacao = []
        self._equipamento_ref_cotacao = None
        self._ultimo_envio = None

    def _limpar_estado_logistica(self) -> None:
        """Descarta a O.S. anterior e a seleção temporária de conteúdo."""
        self._inicializar_estado_logistica()
        for nome_botao in (
            "btn_cotar",
            "btn_etiqueta",
            "btn_rastrear",
            "btn_visualizar",
            "btn_imprimir",
        ):
            botao = getattr(self, nome_botao, None)
            if botao is not None:
                try:
                    botao.configure(state="disabled")
                except Exception:
                    pass

    def _equipamentos_da_os(self) -> list:
        """Retorna os equipamentos originais da O.S. consultada."""
        if not isinstance(self._os_resultado, dict):
            return []
        equipamentos = self._os_resultado.get("equipamentos")
        return list(equipamentos) if isinstance(equipamentos, (list, tuple)) else []

    def _equipamento_da_os(self, ref: Any) -> dict | None:
        for equipamento in self._equipamentos_da_os():
            if isinstance(equipamento, dict) and equipamento.get("ref") == ref:
                return equipamento
        return None

    def _garantir_selecao_equipamento(self, ref: Any) -> dict | None:
        """Cria/retorna a seleção temporária de um equipamento da O.S. atual."""
        atual = self._equipamento_da_os(ref)
        if atual is None:
            return None
        if not isinstance(self._selecao_conteudo, dict):
            self._selecao_conteudo = {"equipamentos": []}
        selecoes = self._selecao_conteudo.get("equipamentos")
        if not isinstance(selecoes, list):
            selecoes = []
            self._selecao_conteudo["equipamentos"] = selecoes
        for selecao in selecoes:
            if isinstance(selecao, dict) and selecao.get("ref") == ref:
                return selecao
        nova = {
            "ref": ref,
            "selecionado": False,
            "assinatura": atual.get("assinatura"),
            "quantidade": 1,
            "itens": [],
            "valor_comercial": None,
            "valor_declarado": None,
            "valor_segurado": None,
        }
        selecoes.append(nova)
        return nova

    def _remover_pendencia_item(self, item_ref: Any) -> None:
        """Remove a pendência de quantidade vinculada a um item."""
        pendencias = getattr(self, "_pendencias_selecao", None)
        if not isinstance(pendencias, list):
            pendencias = []
            self._pendencias_selecao = pendencias
        self._pendencias_selecao = [
            texto for texto in pendencias
            if not (isinstance(texto, str) and texto.startswith(f"{item_ref}:"))
        ]

    def _atualizar_resultado_selecao(self) -> None:
        """Atualiza somente o resumo/pendências da seleção, sem recriar widgets."""
        frame = getattr(self, "frame_resultado_selecao", None)
        if frame is None:
            return
        for filho in frame.winfo_children():
            filho.destroy()

        dados = montar_dados_conteudo(self._resultado_conteudo())
        pendencias = list(dados["pendencias"]) + list(
            getattr(self, "_pendencias_selecao", [])
        )
        ctk.CTkLabel(
            frame,
            text=(
                f"Selecionados: {len(dados['equipamentos_transportados'])} equipamento(s), "
                f"{len(dados['itens_soltos'])} item(ns) solto(s), "
                f"{dados['quantidade_mercadorias']} mercadoria(s)."
            ),
            font=("Arial", 12, "bold"),
            text_color="#2ecc71",
            anchor="w",
            justify="left",
            wraplength=760,
        ).pack(anchor="w", padx=18, pady=(10, 1))
        for pendencia in pendencias:
            ctk.CTkLabel(
                frame,
                text=f"Pendência: {pendencia}",
                font=("Arial", 11),
                text_color="#f1c40f",
                anchor="w",
                justify="left",
                wraplength=760,
            ).pack(anchor="w", padx=36, pady=1)

    def _remover_pendencias_equipamento(self, equip_ref: Any) -> None:
        """Remove pendências de quantidade dos itens de um equipamento."""
        prefixo = f"{equip_ref}:item-"
        pendencias = getattr(self, "_pendencias_selecao", None)
        if not isinstance(pendencias, list):
            pendencias = []
        self._pendencias_selecao = [
            texto for texto in pendencias
            if not (isinstance(texto, str) and texto.startswith(prefixo))
        ]

    def _reavaliar_pendencias_equipamento(self, equip_ref: Any) -> None:
        """Volta a identificar pendências de itens SOLTO com quantidade inválida."""
        selecao = self._garantir_selecao_equipamento(equip_ref)
        if selecao is None:
            return
        itens = selecao.get("itens")
        if not isinstance(itens, list):
            return
        for item in itens:
            if not isinstance(item, dict) or item.get("condicao") != _CONDICAO_SOLTO:
                continue
            if _quantidade_item_original(item) is not None:
                continue
            ref = item.get("ref")
            pendencia = (
                f"{ref}: quantidade original ausente ou inválida; "
                "item não incluído."
            )
            if pendencia not in self._pendencias_selecao:
                self._pendencias_selecao.append(pendencia)

    def _alternar_equipamento(self, ref: Any, selecionado: Any) -> bool:
        """Seleciona/desmarca um equipamento, sem persistir."""
        if not isinstance(selecionado, bool):
            return False
        selecao = self._garantir_selecao_equipamento(ref)
        if selecao is None:
            return False
        selecao["selecionado"] = selecionado
        if selecionado:
            self._reavaliar_pendencias_equipamento(ref)
        else:
            self._remover_pendencias_equipamento(ref)
        self._atualizar_resultado_selecao()
        return True

    def _classificar_item(self, equip_ref: Any, item_ref: Any,
                          condicao: Any) -> bool:
        """Classifica explicitamente um item; não inferia nada do item original."""
        if condicao not in _CONDICOES_VALIDAS:
            return False

        atual = self._equipamento_da_os(equip_ref)
        if atual is None:
            return False
        brutos = atual.get("itens")
        total = len(brutos) if isinstance(brutos, (list, tuple)) else 0
        indice = _indice_item_selecao(item_ref, equip_ref, total)
        if indice is None:
            return False

        selecao = self._garantir_selecao_equipamento(equip_ref)
        if selecao is None:
            return False
        itens = selecao.get("itens")
        if not isinstance(itens, list):
            itens = []
            selecao["itens"] = itens
        if not isinstance(getattr(self, "_pendencias_selecao", None), list):
            self._pendencias_selecao = []

        if condicao in (_CONDICAO_NAO_INCLUIDO, _CONDICAO_NAO_CLASSIFICADO):
            selecao["itens"] = [
                item for item in itens
                if not (isinstance(item, dict) and item.get("ref") == item_ref)
            ]
            self._remover_pendencia_item(item_ref)
            self._atualizar_resultado_selecao()
            return True

        quantidade = _quantidade_item_original(brutos[indice])
        selecao["itens"] = [
            item for item in itens
            if not (isinstance(item, dict) and item.get("ref") == item_ref)
        ]

        if condicao == _CONDICAO_INSTALADO:
            self._remover_pendencia_item(item_ref)
            selecao["itens"].append(
                {
                    "ref": item_ref,
                    "mercadoria_fisica": True,
                    "condicao": condicao,
                    "quantidade": quantidade,
                    "valor_comercial": None,
                    "valor_declarado": None,
                    "valor_segurado": None,
                }
            )
            self._atualizar_resultado_selecao()
            return True

        if quantidade is None:
            pendencia = (
                f"{item_ref}: quantidade original ausente ou inválida; "
                "item não incluído."
            )
            self._remover_pendencia_item(item_ref)
            if selecao.get("selecionado") is True and pendencia not in self._pendencias_selecao:
                self._pendencias_selecao.append(pendencia)
            selecao["itens"].append(
                {
                    "ref": item_ref,
                    "mercadoria_fisica": False,
                    "condicao": condicao,
                    "quantidade": None,
                    "valor_comercial": None,
                    "valor_declarado": None,
                    "valor_segurado": None,
                }
            )
            self._atualizar_resultado_selecao()
            return False

        self._remover_pendencia_item(item_ref)
        selecao["itens"].append(
            {
                "ref": item_ref,
                "mercadoria_fisica": True,
                "condicao": condicao,
                "quantidade": quantidade,
                "valor_comercial": None,
                "valor_declarado": None,
                "valor_segurado": None,
            }
        )
        self._atualizar_resultado_selecao()
        return True

    def _resultado_conteudo(self) -> dict:
        """Valida a seleção atual com o núcleo e devolve o conteúdo físico."""
        return preparar_conteudo_fisico(
            self._os_resultado, self._selecao_conteudo
        )

    def consultar_os(self) -> None:
        """Consulta a O.S. informada e atualiza a área de resultados."""
        self._limpar_estado_logistica()
        texto = self.ent_os.get().strip()
        if not texto:
            self._definir_mensagem("Informe o número da O.S.", cor="#f1c40f")
            self._limpar_resultados()
            return

        try:
            resultado = obter_os_para_logistica(texto)
        except Exception as exc:  # falha inesperada não derruba a janela
            self._definir_mensagem(f"Erro ao consultar a O.S.: {exc}", cor="#e74c3c")
            self._limpar_resultados()
            return

        dados = montar_dados_exibicao(resultado)
        if dados is None:
            self._definir_mensagem(
                f"O.S. {texto} não encontrada.", cor="#e74c3c"
            )
            self._limpar_resultados()
            return

        self._os_resultado = resultado
        self._definir_mensagem(
            f"O.S. {dados['resumo']['numero']} carregada.", cor="#2ecc71"
        )
        self._renderizar(dados)
        self._integrar_cliente(resultado)
        self._habilitar_botoes_frete()

    def _habilitar_botoes_frete(self) -> None:
        """Habilita os botões de fluxo de frete após consulta de O.S."""
        tem_os = isinstance(self._os_resultado, dict)
        pode = pode_abrir_interface_logistica(self._role_logistica())
        base = "normal" if (tem_os and pode) else "disabled"
        tem_envio = tem_os and self._envio_persistido() is not None
        tem_cancelavel = tem_os and envio_pode_cancelar(self._envio_persistido())
        estados = {
            "btn_cotar": base,
            "btn_rastrear": base,
            "btn_etiqueta": (
                "normal"
                if (base == "normal" and self._cotacao_selecionada is not None)
                else "disabled"
            ),
            "btn_visualizar": "normal" if (base == "normal" and tem_envio) else "disabled",
            "btn_imprimir": "normal" if (base == "normal" and tem_envio) else "disabled",
            "btn_cancelar": (
                "normal" if (base == "normal" and tem_cancelavel) else "disabled"
            ),
        }
        for nome_botao, estado in estados.items():
            botao = getattr(self, nome_botao, None)
            if botao is not None:
                try:
                    botao.configure(state=estado)
                except Exception:
                    pass

    # -- Ações de frete ------------------------------------------------------

    def _role_logistica(self) -> str:
        """Perfil real da janela-mãe (menu); nunca inventa a partir da O.S."""
        alvo: Any = getattr(self, "master", None)
        for _ in range(4):
            if alvo is None:
                break
            role = str(getattr(alvo, "role", "") or "").strip()
            if role:
                return role
            alvo = getattr(alvo, "master", None)
        pdv_ref = self._pdv_ref()
        if pdv_ref is not None:
            role = str(getattr(pdv_ref, "role", "") or "").strip()
            if role:
                return role
            role = str(
                getattr(getattr(pdv_ref, "master", None), "role", "") or ""
            ).strip()
            if role:
                return role
        return "operador"

    def _cep_origem_atual(self) -> str:
        ent = getattr(self, "ent_cep_origem", None)
        if ent is not None:
            try:
                valor = str(ent.get() or "").strip()
            except Exception:
                valor = ""
            if valor:
                return valor
        remetente = (self._os_resultado or {}).get("remetente") if isinstance(
            getattr(self, "_os_resultado", None), dict
        ) else None
        return str(remetente.get("cep") or "") if isinstance(remetente, dict) else ""

    def _cep_destino_atual(self) -> str:
        ent = getattr(self, "ent_cep_destino", None)
        if ent is not None:
            try:
                valor = str(ent.get() or "").strip()
            except Exception:
                valor = ""
            if valor:
                return valor
        destino = (self._os_resultado or {}).get("cliente_endereco") if isinstance(
            getattr(self, "_os_resultado", None), dict
        ) else None
        return str(destino.get("cep") or "") if isinstance(destino, dict) else ""

    def _oficina_id_real(self) -> str:
        """Identificador real da oficina/instalação (master, env ou config).

        Nunca utiliza o identificador da O.S. Vazio delega a resolução de
        credencial ao caminho local já existente nos provedores.
        """
        alvo: Any = getattr(self, "master", None)
        for _ in range(4):
            if alvo is None:
                break
            for atributo in ("_oficina_id", "oficina_id"):
                valor = str(getattr(alvo, atributo, "") or "").strip()
                if valor:
                    return valor
            alvo = getattr(alvo, "master", None)
        return resolver_oficina_id()

    def _conexoes_centrais(self) -> list[dict[str, Any]]:
        """Conexões OAuth ativas por provedor (estado no servidor central)."""
        try:
            from core.central.client import CentralClient

            linhas = CentralClient.from_environment().oauth_conexoes() or []
        except Exception:
            return []
        return [
            linha
            for linha in linhas
            if isinstance(linha, dict) and str(linha.get("provider") or "").strip()
        ]

    def _atualizar_status_conexoes(self) -> None:
        """Atualiza estado/rótulo de conexão por provedor e ambiente (sem segredos).

        Uma conexão só é apresentada como conectada quando:
        - status == ativo;
        - o registro possui ambiente explícito e válido;
        - o ambiente do registro corresponde ao ambiente configurado para o provedor.
        Credenciais locais nunca são confundidas com autorização OAuth.
        """
        labels = getattr(self, "_lbl_estado_conexao", None) or {}
        botoes = getattr(self, "_btn_conectar_provedor", None) or {}
        linhas = self._conexoes_centrais()

        # Agrupar conexões por provedor
        por_provedor: dict[str, list[dict[str, Any]]] = {}
        for linha in linhas:
            provedor = str(linha.get("provider") or "").strip().lower()
            if provedor:
                por_provedor.setdefault(provedor, []).append(linha)

        for provedor, label in labels.items():
            nome = _PROVEDOR_ROTULO.get(provedor, provedor)
            ambiente_config = obter_ambiente(provedor)
            conexoes = por_provedor.get(provedor, [])

            # Verificar cada ambiente independentemente
            sandbox_conectada = False
            producao_conectada = False
            for linha in conexoes:
                ambiente_registro = str(linha.get("ambiente") or "").strip().lower()
                status = str(linha.get("status") or "").strip().lower()
                if status != "ativo":
                    continue
                if ambiente_registro == "sandbox":
                    sandbox_conectada = True
                elif ambiente_registro == "producao":
                    producao_conectada = True

            # Construir texto mostrando ambos os ambientes explicitamente
            partes = [
                f"Sandbox: {'Conectada' if sandbox_conectada else 'Não conectada'}",
                f"Produção: {'Conectada' if producao_conectada else 'Não conectada'}",
            ]
            texto = " | ".join(partes)

            # Conectado apenas se o ambiente configurado tem conexão ativa e válida
            conectado = (
                (ambiente_config == "sandbox" and sandbox_conectada)
                or (ambiente_config == "producao" and producao_conectada)
            )
            cor = "#2ecc71" if conectado else "#f1c40f"

            try:
                label.configure(text=texto, text_color=cor)
            except Exception:
                pass

            botao = botoes.get(provedor)
            if botao is not None:
                try:
                    chave = (
                        "log_con_btn_reconectar" if conectado else "log_con_btn_conectar"
                    )
                    botao.configure(
                        text=t(chave, default="Conectar {provedor}").format(provedor=nome)
                    )
                except Exception:
                    pass

    def _acao_conectar_provider(self, provider: str) -> None:
        """Inicia o OAuth do provedor via Central (callback servidor-servidor)."""
        provedor = str(provider or "").strip().lower()
        nome = _PROVEDOR_ROTULO.get(provedor, provedor)
        try:
            import webbrowser

            from core.central.client import CentralClient

            resultado = CentralClient.from_environment().oauth_autorizar(provedor)
            webbrowser.open(str(resultado.get("authorization_url") or ""))
        except Exception as exc:
            self._definir_mensagem(
                t("log_con_msg_erro", default="Erro na conexão: {erro}").format(erro=exc),
                cor="#e74c3c",
            )
            return
        self._definir_mensagem(
            t(
                "log_con_msg_conectar_aberto",
                default="Página de conexão de {provedor} aberta no navegador.",
            ).format(provedor=nome),
            cor="#2ecc71",
        )

    def _acao_desconectar_provider(self, provider: str) -> None:
        """Revoga a conexão OAuth do provedor na Central para esta oficina."""
        provedor = str(provider or "").strip().lower()
        try:
            from core.central.client import CentralClient

            CentralClient.from_environment().oauth_revogar(provedor)
        except Exception as exc:
            self._definir_mensagem(
                t("log_con_msg_erro", default="Erro na conexão: {erro}").format(erro=exc),
                cor="#e74c3c",
            )
            return
        self._atualizar_status_conexoes()
        self._definir_mensagem(
            t("log_con_msg_desconectado", default="Conexão desconectada."),
            cor="#2ecc71",
        )

    def _equipamento_ref_selecionado(self) -> str | None:
        equipamentos = (self._selecao_conteudo or {}).get("equipamentos") or []
        for item in equipamentos:
            if isinstance(item, dict) and item.get("selecionado"):
                return item.get("ref")
        return None

    def _volumes_da_interface(self) -> list[dict[str, float]] | None:
        """Volumes a partir dos campos da janela; ``None`` exibe o aviso devido."""
        try:
            return montar_volumes_reais(
                self.ent_peso.get(),
                self.ent_altura.get(),
                self.ent_largura.get(),
                self.ent_comprimento.get(),
                self.ent_volumes.get(),
            )
        except (AttributeError, TypeError, ValueError):
            self._definir_mensagem(
                t("log_ui_pacote_obrigatorio", default="Informe os dados reais do pacote."),
                cor="#f1c40f",
            )
            return None

    def _envio_persistido(self) -> dict | None:
        envios = []
        if isinstance(self._os_resultado, dict):
            envios = list(self._os_resultado.get("envios") or [])
        persistido = envio_persistido_mais_recente(envios)
        if persistido is not None:
            return persistido
        if isinstance(self._ultimo_envio, dict) and str(
            self._ultimo_envio.get("provider_shipment_id") or ""
        ).strip():
            return self._ultimo_envio
        return None

    def _endereco_envio(self, endereco: dict) -> dict[str, str]:
        endereco = endereco or {}
        return {
            "postal_code": str(endereco.get("cep") or ""),
            "nome": str(endereco.get("nome") or ""),
            "cep": str(endereco.get("cep") or ""),
            "rua": str(endereco.get("rua") or ""),
            "numero": str(endereco.get("numero") or ""),
            "bairro": str(endereco.get("bairro") or ""),
            "cidade": str(endereco.get("cidade") or ""),
            "estado": str(endereco.get("estado") or ""),
        }

    def _valor_segurado(self) -> float:
        try:
            conteudo = self._resultado_conteudo()
            valor = conteudo.get("valor_declarado")
        except Exception:
            valor = None
        if valor is None:
            valor = (self._os_resultado.get("os") or {}).get("valor_total")
        try:
            return float(valor or 0)
        except (TypeError, ValueError):
            return 0.0

    def _guarda_acao_frete(self) -> bool:
        if not isinstance(self._os_resultado, dict):
            self._definir_mensagem(
                t("log_ui_os_nao_carregada", default="Nenhuma O.S. carregada."),
                cor="#f1c40f",
            )
            return False
        if not pode_abrir_interface_logistica(self._role_logistica()):
            self._definir_mensagem(
                t(
                    "log_ui_licenca_inativa",
                    default="A licença de logística não está ativa.",
                ),
                cor="#e74c3c",
            )
            return False
        return True

    def _acao_cotar_frete(self) -> None:
        """Cota nos provedores e permite selecionar exatamente uma opção."""
        if not self._guarda_acao_frete():
            return
        volumes = self._volumes_da_interface()
        if volumes is None:
            return
        remetente_cep = self._cep_origem_atual()
        destino_cep = self._cep_destino_atual()
        if not rota_cep_valido(remetente_cep) or not rota_cep_valido(destino_cep):
            self._definir_mensagem(
                t(
                    "log_ui_cep_faltante",
                    default="Informe o CEP de origem e de destino para cotar o frete.",
                ),
                cor="#f1c40f",
            )
            return

        os_id = (self._os_resultado.get("os") or {}).get("id")
        equipamento_ref = self._equipamento_ref_selecionado()
        dados_cotacao = {
            "origem_cep": str(remetente_cep),
            "destino_cep": str(destino_cep),
            "volumes": volumes,
            "valor_segurado": self._valor_segurado(),
            "oficina_id": self._oficina_id_real(),
            "mao_propria": False,
            "aviso_recebimento": False,
        }
        try:
            pdv_ref = self._pdv_ref() if self._origem() == "pdv" else None
            if pdv_ref is not None:
                cotacoes = pdv_ref._cotar_frete_pdv(dados_cotacao)
            else:
                cotacoes = cotar_fretes_os(
                    os_id, self._role_logistica(), equipamento_ref, dados_cotacao
                )
        except Exception as exc:
            self._definir_mensagem(
                t("log_ui_erro_cotar", default="Erro na cotação: {erro}").format(erro=exc),
                cor="#e74c3c",
            )
            return

        self._cotacoes = [dict(c) for c in (cotacoes or []) if isinstance(c, dict)]
        self._cotacao_selecionada = None
        self._volumes_cotacao = [dict(v) for v in volumes]
        self._equipamento_ref_cotacao = equipamento_ref
        if not self._cotacoes:
            self._definir_mensagem(
                t("log_ui_nenhuma_cotacao", default="Nenhum serviço de frete disponível."),
                cor="#f1c40f",
            )
            self._habilitar_botoes_frete()
            return
        self._renderizar_cotacoes()
        self._definir_mensagem(
            t("log_ui_cotacoes_titulo", default="Cotações disponíveis"),
            cor="#2ecc71",
        )
        self._habilitar_botoes_frete()

    def _renderizar_cotacoes(self) -> None:
        """Desenha as cotações como radios; a escolhida fica preservada integral."""
        self._limpar_resultados()
        ctk.CTkLabel(
            self.area_resultados,
            text=t("log_ui_cotacoes_titulo", default="Cotações disponíveis — selecione uma opção:"),
            font=("Arial", 13, "bold"),
            text_color="orange",
        ).pack(anchor="w", padx=6, pady=(14, 4))
        variavel = ctk.StringVar(value="")
        self._variavel_cotacao = variavel
        for indice, cotacao in enumerate(self._cotacoes):
            ctk.CTkRadioButton(
                self.area_resultados,
                text=rotulo_cotacao(cotacao),
                variable=variavel,
                value=str(indice),
                command=lambda i=indice: self._ao_selecionar_cotacao(i),
            ).pack(anchor="w", padx=18, pady=(6, 1))

    def _ao_selecionar_cotacao(self, indice: int) -> None:
        """Preserva a cotação exata escolhida e pré-preenche o valor cobrado."""
        try:
            cotacao = self._cotacoes[int(indice)]
        except (TypeError, ValueError, IndexError):
            return
        self._cotacao_selecionada = dict(cotacao)
        try:
            valor = float(cotacao.get("valor_cotado") or 0)
            self.ent_valor_cobrado.delete(0, "end")
            self.ent_valor_cobrado.insert(0, f"{valor:.2f}".replace(".", ","))
        except Exception:
            pass
        self._definir_mensagem(
            t(
                "log_ui_cotacao_selecionada_msg",
                default="Cotação selecionada: {rotulo}",
            ).format(rotulo=rotulo_cotacao(self._cotacao_selecionada)),
            cor="#2ecc71",
        )
        self._habilitar_botoes_frete()

    def _acao_gerar_etiqueta(self) -> None:
        """Contrata SOMENTE a cotação selecionada, via reserva idempotente da O.S."""
        if not self._guarda_acao_frete():
            return
        if self._cotacao_selecionada is None:
            self._definir_mensagem(
                t("log_ui_selecione_cotacao", default="Selecione uma cotação antes de gerar a etiqueta."),
                cor="#f1c40f",
            )
            return
        volumes = self._volumes_da_interface()
        if volumes is None:
            return
        if volumes != self._volumes_cotacao:
            self._definir_mensagem(
                t(
                    "log_ui_volumes_alterados",
                    default="Os dados do pacote foram alterados após a cotação. Cote novamente.",
                ),
                cor="#f1c40f",
            )
            return
        try:
            valor_cobrado = _numero_real(self.ent_valor_cobrado.get())
            if valor_cobrado < 0:
                raise ValueError("negativo")
        except (AttributeError, TypeError, ValueError):
            self._definir_mensagem(
                t("log_ui_erro_valor_cobrado", default="Informe um valor cobrado válido."),
                cor="#f1c40f",
            )
            return

        rotulo = rotulo_cotacao(self._cotacao_selecionada)
        confirmado = messagebox.askyesno(
            t("log_ui_confirmar_titulo", default="Confirmar contratação"),
            t(
                "log_ui_confirmar_contratacao",
                default="Contratar esta cotação?\n\n{rotulo}",
            ).format(rotulo=rotulo),
            parent=self,
        )
        if not confirmado:
            self._definir_mensagem(
                t("log_ui_contratacao_cancelada", default="Contratação cancelada."),
                cor="#f1c40f",
            )
            return

        os_id = (self._os_resultado.get("os") or {}).get("id")
        destino_bruto = self._os_resultado.get("cliente_endereco")
        remetente_bruto = self._os_resultado.get("remetente")
        dados_envio = {
            "oficina_id": self._oficina_id_real(),
            "remetente": self._endereco_envio(
                remetente_bruto if isinstance(remetente_bruto, dict) else {}
            ),
            "destinatario": self._endereco_envio(
                destino_bruto if isinstance(destino_bruto, dict) else {}
            ),
            "volumes": volumes,
            "valor_segurado": self._valor_segurado(),
            "valor_cobrado_cliente": valor_cobrado,
            "nota_fiscal": None,
            "referencia": f"OS-{os_id}",
            "os_id": os_id,
        }
        try:
            pdv_ref = self._pdv_ref() if self._origem() == "pdv" else None
            if pdv_ref is not None:
                ctx = getattr(self, "_contexto", None)
                res_pdv = pdv_ref._contratar_frete_pdv(
                    dict(self._cotacao_selecionada),
                    volumes,
                    self._cep_origem_atual(),
                    self._cep_destino_atual(),
                    valor_cobrado,
                    dict(getattr(ctx, "destinatario", None) or {}),
                )
                envio_id = int(
                    (res_pdv or {}).get("envio_id") or (res_pdv or {}).get("id") or 0
                )
                resultado = None
                if envio_id:
                    from core.logistica.repository import obter_envio

                    resultado = obter_envio(envio_id)
                if not isinstance(resultado, dict):
                    resultado = {
                        **dict(res_pdv or {}),
                        "id": envio_id or None,
                        "provider_shipment_id": str(
                            (res_pdv or {}).get("provider_shipment_id") or ""
                        ),
                    }
            else:
                resultado = contratar_frete_os(
                    os_id,
                    self._role_logistica(),
                    self._equipamento_ref_cotacao
                    or self._equipamento_ref_selecionado(),
                    dict(self._cotacao_selecionada),
                    dados_envio,
                    valor_cobrado,
                )
        except OperacaoPendenteConciliacao as exc:
            self._definir_mensagem(
                t(
                    "log_ui_operacao_pendente",
                    default="Resposta incerta do provedor. Não contrate novamente.",
                ).format(operation_id=getattr(exc, "operation_id", "") or exc),
                cor="#e74c3c",
            )
            return
        except Exception as exc:
            self._definir_mensagem(
                t("log_ui_erro_contratar", default="Erro ao gerar etiqueta: {erro}").format(erro=exc),
                cor="#e74c3c",
            )
            return

        self._ultimo_envio = dict(resultado or {})
        envios = self._os_resultado.get("envios")
        if isinstance(envios, list):
            envios.append(self._ultimo_envio)
        self._cotacao_selecionada = None
        self._definir_mensagem(
            t("log_ui_etiqueta_gerada", default="Etiqueta contratada e envio persistido."),
            cor="#2ecc71",
        )
        self._habilitar_botoes_frete()

    def _acao_rastrear(self) -> None:
        """Rastreia o envio persistido real da O.S. (nunca identificador vazio)."""
        if not self._guarda_acao_frete():
            return
        envio = self._envio_persistido()
        if envio is None or envio.get("id") is None:
            self._definir_mensagem(
                t(
                    "log_ui_sem_envio_rastrear",
                    default="Esta O.S. ainda não possui envio contratado para rastrear.",
                ),
                cor="#f1c40f",
            )
            return
        if self._origem() == "pdv" and self._pdv_ref() is not None:
            try:
                from core.logistica.frete import rastrear_envio

                consulta = {
                    "provider": str(envio.get("provider") or ""),
                    "provider_shipment_id": str(
                        envio.get("provider_shipment_id") or ""
                    ),
                    "status_envio": str(envio.get("status_envio") or ""),
                    "codigo_rastreio": str(envio.get("codigo_rastreio") or ""),
                }
                if not consulta["provider_shipment_id"]:
                    raise ValueError("envio sem identificador externo")
                resultado_pdv = rastrear_envio(consulta)
            except Exception as exc:
                self._definir_mensagem(
                    t("log_ui_erro_rastrear", default="Erro ao rastrear: {erro}").format(erro=exc),
                    cor="#e74c3c",
                )
                return
            try:
                from core.logistica.repository import atualizar_status_envio

                atualizar_status_envio(
                    int(envio["id"]),
                    str(resultado_pdv.get("status") or envio.get("status_envio") or "CONTRATADO"),
                    codigo_rastreio=str(resultado_pdv.get("codigo_rastreio") or ""),
                    tracking_url=str(resultado_pdv.get("tracking_url") or ""),
                )
            except Exception:
                pass
            eventos_pdv = resultado_pdv.get("eventos") or []
            self._definir_mensagem(
                t(
                    "log_ui_rastreio_resumo",
                    default="Rastreamento: {status} | Código: {codigo} | Eventos: {eventos}",
                ).format(
                    provedor=_PROVEDOR_ROTULO.get(
                        str(envio.get("provider") or "").strip().lower(),
                        str(envio.get("provider") or ""),
                    ),
                    status=str(resultado_pdv.get("status") or envio.get("status_envio") or "—"),
                    codigo=str(resultado_pdv.get("codigo_rastreio") or envio.get("codigo_rastreio") or "—"),
                    eventos=len(eventos_pdv) if isinstance(eventos_pdv, list) else 0,
                ),
                cor="#2ecc71",
            )
            return
        os_id = (self._os_resultado.get("os") or {}).get("id")
        try:
            resultado = consultar_rastreamento_os(
                os_id, self._role_logistica(), int(envio["id"])
            )
        except Exception as exc:
            self._definir_mensagem(
                t("log_ui_erro_rastrear", default="Erro ao rastrear: {erro}").format(erro=exc),
                cor="#e74c3c",
            )
            return
        eventos = resultado.get("eventos") or []
        self._definir_mensagem(
            t(
                "log_ui_rastreio_resumo",
                default="Rastreamento: {status} | Código: {codigo} | Eventos: {eventos}",
            ).format(
                provedor=_PROVEDOR_ROTULO.get(
                    str(envio.get("provider") or "").strip().lower(),
                    str(envio.get("provider") or ""),
                ),
                status=str(resultado.get("status") or envio.get("status_envio") or "—"),
                codigo=str(resultado.get("codigo_rastreio") or envio.get("codigo_rastreio") or "—"),
                eventos=len(eventos) if isinstance(eventos, list) else 0,
            ),
            cor="#2ecc71",
        )

    def _caminho_etiqueta_do_envio(self) -> str | None:
        """Cache local primeiro; download somente da URL real persistida."""
        envio = self._envio_persistido()
        if envio is None:
            self._definir_mensagem(
                t("log_ui_sem_envio_etiqueta", default="Esta O.S. ainda não possui etiqueta gerada."),
                cor="#f1c40f",
            )
            return None
        provider = str(envio.get("provider") or "").strip().lower()
        shipment_id = str(envio.get("provider_shipment_id") or "").strip()
        caminho = caminho_etiqueta_local(provider, shipment_id)
        if caminho:
            return caminho
        url = str(envio.get("label_url") or envio.get("tracking_url") or "").strip()
        if not url or not shipment_id:
            self._definir_mensagem(
                t(
                    "log_ui_etiqueta_indisponivel",
                    default="A etiqueta deste envio está indisponível para impressão.",
                ),
                cor="#f1c40f",
            )
            return None
        resultado = baixar_etiqueta(url, provider, shipment_id)
        return str(resultado.get("caminho") or "") or None

    def _acao_visualizar_etiqueta(self) -> None:
        """Visualiza a etiqueta persistida/cache sem nova contratação."""
        if not self._guarda_acao_frete():
            return
        try:
            caminho = self._caminho_etiqueta_do_envio()
            if not caminho:
                return
            visualizar_etiqueta(caminho)
        except Exception as exc:
            self._definir_mensagem(
                t("log_ui_erro_contratar", default="Erro: {erro}").format(erro=exc),
                cor="#e74c3c",
            )
            return
        self._definir_mensagem(
            t("log_ui_etiqueta_aberta", default="Etiqueta aberta para visualização."),
            cor="#2ecc71",
        )

    def _acao_imprimir_etiqueta(self) -> None:
        """Imprime a etiqueta persistida/cache sem nova contratação."""
        if not self._guarda_acao_frete():
            return
        try:
            caminho = self._caminho_etiqueta_do_envio()
            if not caminho:
                return
            imprimir_etiqueta(caminho)
        except Exception as exc:
            self._definir_mensagem(
                t("log_ui_erro_contratar", default="Erro: {erro}").format(erro=exc),
                cor="#e74c3c",
            )
            return
        self._definir_mensagem(
            t("log_ui_etiqueta_impressa", default="Etiqueta enviada para impressão."),
            cor="#2ecc71",
        )

    def _acao_cancelar_envio(self) -> None:
        """Solicita cancelamento externo da remessa persistida da O.S.

        Pede confirmacao explicita; o resultado so e tratado como cancelado
        quando o provedor confirma. Pendencia de conciliacao nunca vira
        sucesso local e o financeiro/etiqueta sao preservados.
        """
        if not self._guarda_acao_frete():
            return
        envio = self._envio_persistido()
        if envio is None or envio.get("id") is None:
            self._definir_mensagem(
                t(
                    "log_cancel_sem_envio",
                    default="Esta O.S. ainda não possui envio para cancelar.",
                ),
                cor="#f1c40f",
            )
            return
        if not envio_pode_cancelar(envio):
            self._definir_mensagem(
                t(
                    "log_cancel_nao_elegivel",
                    default="Esta remessa não está elegível para cancelamento.",
                ),
                cor="#f1c40f",
            )
            return
        provedor = _PROVEDOR_ROTULO.get(
            str(envio.get("provider") or "").strip().lower(),
            str(envio.get("provider") or ""),
        )
        confirmado = messagebox.askyesno(
            t("log_cancel_confirmar_titulo", default="Confirmar cancelamento"),
            t(
                "log_cancel_confirmar_msg",
                default=(
                    "Cancelar a remessa {codigo} ({provedor})?\n\n"
                    "O cancelamento depende das regras do provedor; se já "
                    "houver postagem, ele poderá ser recusado. Nenhum "
                    "reembolso é garantido por esta ação."
                ),
            ).format(
                codigo=str(envio.get("provider_shipment_id") or ""),
                provedor=provedor,
            ),
            parent=self,
        )
        if not confirmado:
            self._definir_mensagem(
                t(
                    "log_cancel_solicitacao_cancelada",
                    default="Solicitação de cancelamento cancelada.",
                ),
                cor="#f1c40f",
            )
            return
        os_id = (self._os_resultado.get("os") or {}).get("id")
        try:
            resultado = cancelar_envio_os(
                os_id,
                self._role_logistica(),
                int(envio["id"]),
                motivo=t(
                    "log_cancel_motivo_padrao",
                    default="Cancelamento solicitado pelo FRS Oficina de Pesca",
                ),
                oficina_id=self._oficina_id_real(),
            )
        except Exception as exc:
            self._definir_mensagem(
                t("log_cancel_erro", default="Erro ao cancelar envio: {erro}").format(
                    erro=exc
                ),
                cor="#e74c3c",
            )
            return
        estado = str(resultado.get("cancelamento_estado") or "").upper()
        if estado in ("CONFIRMADO", "JA_CANCELADO"):
            for item in self._os_resultado.get("envios") or []:
                if isinstance(item, dict) and int(item.get("id") or 0) == int(
                    envio["id"]
                ):
                    item["status_envio"] = "CANCELADO"
            if isinstance(self._ultimo_envio, dict):
                self._ultimo_envio["status_envio"] = "CANCELADO"
            self._habilitar_botoes_frete()
            chave = (
                "log_cancel_confirmado"
                if estado == "CONFIRMADO"
                else "log_cancel_ja_cancelado"
            )
            padrao = (
                "Cancelamento confirmado pelo provedor. O reembolso, se "
                "devido, segue as regras do provedor."
                if estado == "CONFIRMADO"
                else "Esta remessa já estava cancelada."
            )
            self._definir_mensagem(t(chave, default=padrao), cor="#2ecc71")
            return
        if estado == "PENDENTE_CONCILIACAO":
            self._definir_mensagem(
                t(
                    "log_cancel_pendente",
                    default=(
                        "Cancelamento pendente de conciliação com o "
                        "provedor. Não repita a solicitação; consulte o "
                        "rastreamento para verificar o estado."
                    ),
                ),
                cor="#f1c40f",
            )
            return
        if estado == "NAO_PERMITIDO":
            self._definir_mensagem(
                t(
                    "log_cancel_nao_permitido",
                    default="Cancelamento não permitido pelo provedor para esta remessa.",
                ),
                cor="#e67e22",
            )
            return
        self._definir_mensagem(
            t(
                "log_cancel_recusado",
                default="Cancelamento não confirmado: {detalhe}",
            ).format(detalhe=str(resultado.get("detalhe") or "—")),
            cor="#e74c3c",
        )


    def _integrar_cliente(self, resultado: dict) -> None:
        """Identifica o cliente da O.S. e atualiza a seção/estado da Logística."""
        info = identificar_cliente_da_os(resultado.get("os"))
        self._cliente_nome = info["nome"]
        self._cliente_telefone = info["telefone"]
        self._status_resolver_original = info["status"]

        if info["status"] == "ENCONTRADO" and info["dados"]:
            self._cliente_logistica_id = info["cliente_id"]
            self._atualizar_secao_cliente(montar_dados_cliente(info["dados"]))
            self._definir_mensagem("Cliente identificado.", cor="#2ecc71")
            return

        self._cliente_logistica_id = None
        self._definir_contexto_cliente(info["nome"], info["telefone"], info["status"])
        self._definir_mensagem(info["motivo"], cor="#f1c40f")

    # -- Renderização ------------------------------------------------------

    def _definir_mensagem(self, texto: str, cor: str = "#bdc3c7") -> None:
        self.lbl_mensagem.configure(text=texto, text_color=cor)

    def _limpar_resultados(self) -> None:
        for filho in self.area_resultados.winfo_children():
            filho.destroy()

    def _renderizar_selecao(self) -> None:
        """Desenha a seleção temporária de equipamentos e itens (sem persistir)."""
        self.frame_resultado_selecao = None
        equipamentos = self._equipamentos_da_os()
        if not equipamentos:
            return

        ctk.CTkLabel(
            self.area_resultados,
            text="Conteúdo físico (seleção temporária)",
            font=("Arial", 13, "bold"),
            text_color="orange",
        ).pack(anchor="w", padx=6, pady=(14, 4))

        for equipamento in equipamentos:
            ref = equipamento.get("ref")
            selecao = None
            for item in self._selecao_conteudo.get("equipamentos", []):
                if isinstance(item, dict) and item.get("ref") == ref:
                    selecao = item
                    break
            selecionado = bool(selecao and selecao.get("selecionado"))
            variavel = ctk.BooleanVar(value=selecionado)
            ctk.CTkCheckBox(
                self.area_resultados,
                text=(
                    f"{ref} | {equipamento.get('descricao', '')} | "
                    f"{equipamento.get('defeito', '')}"
                ),
                variable=variavel,
                command=lambda r=ref, v=variavel: self._alternar_equipamento(
                    r, v.get()
                ),
            ).pack(anchor="w", padx=18, pady=(6, 1))

            brutos = equipamento.get("itens")
            if not isinstance(brutos, (list, tuple)):
                brutos = []
            for indice, bruto in enumerate(brutos):
                item_ref = f"{ref}:item-{indice}"
                atual = None
                if isinstance(selecao, dict):
                    for item in selecao.get("itens", []):
                        if isinstance(item, dict) and item.get("ref") == item_ref:
                            atual = item
                            break
                condicao = atual.get("condicao") if isinstance(atual, dict) else ""
                rotulo = _ROTULOS_CONDICAO.get(condicao, _ROTULOS_CONDICAO[""])
                variavel_item = ctk.StringVar(value=rotulo)
                linha = ctk.CTkFrame(
                    self.area_resultados, fg_color="transparent"
                )
                linha.pack(fill="x", padx=36, pady=1)
                ctk.CTkLabel(
                    linha,
                    text=(
                        f"{item_ref} | {_formatar_item(bruto) or ''} | "
                        f"Qtd original: {_texto(_quantidade_item_original(bruto))}"
                    ),
                    font=("Arial", 11),
                    text_color="#ecf0f1",
                    anchor="w",
                    justify="left",
                    wraplength=560,
                ).pack(side="left")
                ctk.CTkOptionMenu(
                    linha,
                    values=list(_ROTULOS_CONDICAO.values()),
                    variable=variavel_item,
                    command=lambda value, e=ref, i=item_ref: self._classificar_item(
                        e, i, _ROTULO_POR_CONDICAO.get(value, "")
                    ),
                    width=210,
                ).pack(side="left", padx=8)

        self.frame_resultado_selecao = ctk.CTkFrame(
            self.area_resultados, fg_color="transparent"
        )
        self.frame_resultado_selecao.pack(fill="x", padx=6, pady=(4, 1))
        self._atualizar_resultado_selecao()

    def _renderizar(self, dados: dict) -> None:
        self._limpar_resultados()

        resumo = dados.get("resumo") or {}
        for rotulo, chave in _CAMPOS_RESUMO:
            linha = ctk.CTkFrame(self.area_resultados, fg_color="transparent")
            linha.pack(fill="x", padx=6, pady=1)
            ctk.CTkLabel(
                linha,
                text=f"{rotulo}:",
                font=("Arial", 12, "bold"),
                text_color="#7f8c8d",
                width=170,
                anchor="w",
            ).pack(side="left")
            ctk.CTkLabel(
                linha,
                text=resumo.get(chave, _VAZIO),
                font=("Arial", 12),
                text_color="#ecf0f1",
                anchor="w",
                justify="left",
                wraplength=760,
            ).pack(side="left")

        itens = dados.get("itens") or []
        ctk.CTkLabel(
            self.area_resultados,
            text=f"Itens da O.S. ({len(itens)})",
            font=("Arial", 13, "bold"),
            text_color="orange",
        ).pack(anchor="w", padx=6, pady=(14, 4))
        if itens:
            for linha in itens:
                ctk.CTkLabel(
                    self.area_resultados,
                    text=linha,
                    font=("Arial", 12),
                    text_color="#ecf0f1",
                    anchor="w",
                    justify="left",
                    wraplength=760,
                ).pack(anchor="w", padx=18, pady=1)
        else:
            ctk.CTkLabel(
                self.area_resultados,
                text="Nenhum item registrado.",
                font=("Arial", 12),
                text_color="#7f8c8d",
                anchor="w",
            ).pack(anchor="w", padx=18, pady=1)

        envios = dados.get("envios") or []
        ctk.CTkLabel(
            self.area_resultados,
            text=f"Envios associados ({len(envios)})",
            font=("Arial", 13, "bold"),
            text_color="orange",
        ).pack(anchor="w", padx=6, pady=(14, 4))
        if envios:
            for linha in envios:
                ctk.CTkLabel(
                    self.area_resultados,
                    text=linha,
                    font=("Arial", 12),
                    text_color="#ecf0f1",
                    anchor="w",
                    justify="left",
                    wraplength=760,
                ).pack(anchor="w", padx=18, pady=1)
        else:
            ctk.CTkLabel(
                self.area_resultados,
                text="Nenhum envio associado.",
                font=("Arial", 12),
                text_color="#7f8c8d",
                anchor="w",
            ).pack(anchor="w", padx=18, pady=1)

        self._renderizar_selecao()

    # -- Cliente identificado / complementação cadastral -------------------

    def _definir_cliente(self, cliente_id: Any) -> None:
        """Define o cliente vinculado e atualiza a seção de exibição."""
        self._cliente_logistica_id = cliente_id
        dados = carregar_cliente_completo(cliente_id)
        if not dados:
            self._definir_mensagem(
                "Não foi possível carregar o cadastro do cliente.", cor="#e74c3c"
            )
            self._limpar_secao_cliente()
            return
        self._atualizar_secao_cliente(montar_dados_cliente(dados))

    def _limpar_secao_cliente(self) -> None:
        for filho in self.frame_cliente.winfo_children():
            filho.destroy()

    def _atualizar_secao_cliente(self, dados: dict) -> None:
        self._limpar_secao_cliente()

        ctk.CTkLabel(
            self.frame_cliente,
            text="Cliente vinculado",
            font=("Arial", 13, "bold"),
            text_color="orange",
        ).pack(anchor="w", padx=16, pady=(12, 4))

        linhas = (
            ("Nome", dados.get("nome")),
            ("Telefone", dados.get("telefone")),
            ("E-mail", dados.get("email")),
            ("CPF/CNPJ", "Preenchido" if dados.get("cpf_cnpj_preenchido") else _VAZIO),
            ("Endereço", dados.get("endereco")),
        )
        for rotulo, valor in linhas:
            linha = ctk.CTkFrame(self.frame_cliente, fg_color="transparent")
            linha.pack(fill="x", padx=16, pady=1)
            ctk.CTkLabel(
                linha, text=f"{rotulo}:", font=("Arial", 12, "bold"),
                text_color="#7f8c8d", width=110, anchor="w",
            ).pack(side="left")
            ctk.CTkLabel(
                linha, text=valor or _VAZIO, font=("Arial", 12),
                text_color="#ecf0f1", anchor="w",
            ).pack(side="left")

        if dados.get("complementar"):
            ctk.CTkLabel(
                self.frame_cliente,
                text="Complementar: " + ", ".join(dados["complementar"]),
                font=("Arial", 12),
                text_color="#f1c40f",
                anchor="w",
                justify="left",
                wraplength=760,
            ).pack(anchor="w", padx=16, pady=(4, 2))

        ctk.CTkButton(
            self.frame_cliente,
            text="Complementar cadastro",
            fg_color="#e67e22",
            hover_color="#d35400",
            command=self._abrir_edicao_cliente,
        ).pack(anchor="w", padx=16, pady=(4, 12))

    def _abrir_edicao_cliente(self) -> None:
        """Abre o formulário oficial ``FrmClientes`` em modo de edição."""
        cliente_id = self._cliente_logistica_id
        dados = carregar_cliente_completo(cliente_id)
        if not dados:
            self._definir_mensagem(
                "Não foi possível carregar o cadastro para edição.", cor="#e74c3c"
            )
            return
        try:
            from clientes import FrmClientes
        except Exception as exc:
            self._definir_mensagem(
                f"Falha ao abrir o cadastro oficial: {exc}", cor="#e74c3c"
            )
            return
        try:
            FrmClientes(
                self,
                ao_salvar=self._apos_salvar_cliente,
                cliente_id=int(cliente_id),
                dados_cliente=[dados.get(campo) for campo in _ORDEM_CLIENTE],
            )
        except Exception as exc:
            self._definir_mensagem(
                f"Falha ao abrir o cadastro oficial: {exc}", cor="#e74c3c"
            )

    def _apos_salvar_cliente(self, _nome=None) -> None:
        """Callback oficial: recarrega o cadastro e atualiza a exibição."""
        resultado = aplicar_atualizacao_cliente(self._cliente_logistica_id)
        if not resultado["ok"]:
            self._definir_mensagem(resultado["motivo"], cor="#e74c3c")
            return
        self._atualizar_secao_cliente(resultado["dados"])
        self._definir_mensagem("Cadastro do cliente atualizado.", cor="#2ecc71")

    # -- Cadastro de novo cliente (somente em NAO_ENCONTRADO) --------------

    def _definir_contexto_cliente(self, nome: Any, telefone: Any,
                                  status_original: Any) -> None:
        """Guarda o contexto do resolvedor e atualiza a ação disponível.

        Qualquer estado diferente de ``NAO_ENCONTRADO`` remove a ação antiga de
        cadastro novo (não deixa botão obsoleto visível).
        """
        self._cliente_nome = str(nome or "")
        self._cliente_telefone = str(telefone or "")
        self._status_resolver_original = status_original
        if pode_cadastrar_novo(status_original):
            self._renderizar_acao_cadastro_novo()
        else:
            self._limpar_secao_cliente()

    def _renderizar_acao_cadastro_novo(self) -> None:
        self._limpar_secao_cliente()
        ctk.CTkLabel(
            self.frame_cliente,
            text="Cliente não encontrado no cadastro.",
            font=("Arial", 13, "bold"),
            text_color="#f1c40f",
        ).pack(anchor="w", padx=16, pady=(12, 2))
        ctk.CTkButton(
            self.frame_cliente,
            text="Cadastrar novo cliente",
            fg_color="#27ae60",
            hover_color="#219150",
            command=self._abrir_cadastro_novo,
        ).pack(anchor="w", padx=16, pady=(4, 12))

    def _abrir_cadastro_novo(self) -> None:
        """Abre ``FrmClientes`` (cliente_id=None) após segunda verificação."""
        if not pode_cadastrar_novo(self._status_resolver_original):
            self._definir_mensagem(
                "Cadastro novo não permitido para este resultado.", cor="#e74c3c"
            )
            return

        previa = pre_cadastro_novo(self._cliente_nome, self._cliente_telefone)
        if not previa["ok"]:
            self._definir_mensagem(previa["motivo"], cor="#e74c3c")
            return

        try:
            from clientes import FrmClientes
        except Exception as exc:
            self._definir_mensagem(
                f"Falha ao abrir o cadastro oficial: {exc}", cor="#e74c3c"
            )
            return
        try:
            FrmClientes(
                self,
                ao_salvar=self._apos_cadastrar_novo,
                cliente_id=None,
                dados_cliente=sequencia_preenchimento(
                    self._cliente_nome, self._cliente_telefone
                ),
            )
        except Exception as exc:
            self._definir_mensagem(
                f"Falha ao abrir o cadastro oficial: {exc}", cor="#e74c3c"
            )

    def _apos_cadastrar_novo(self, _nome=None) -> None:
        """Após salvar: identifica e só confirma se a recarga retornar dados."""
        resultado = dados_pos_salvamento(self._cliente_nome, self._cliente_telefone)
        if resultado["identificado"]:
            dados = carregar_cliente_completo(resultado["cliente_id"])
            if dados:
                self._cliente_logistica_id = resultado["cliente_id"]
                self._atualizar_secao_cliente(montar_dados_cliente(dados))
                self._definir_mensagem(
                    "Cliente cadastrado e identificado.", cor="#2ecc71"
                )
                return
        # Não confirmar vínculo nem exibir sucesso quando a recarga falhar.
        self._cliente_logistica_id = None
        self._definir_mensagem(resultado["motivo"], cor="#f1c40f")

    def destroy(self):
        try:
            try:
                for after_id in self.tk.call("after", "info"):
                    self.after_cancel(after_id)
            except Exception:
                pass
            self.withdraw()
            super().destroy()
        except Exception:
            pass