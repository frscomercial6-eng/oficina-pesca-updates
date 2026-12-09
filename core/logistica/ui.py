# -*- coding: utf-8 -*-
"""Janela inicial do módulo FRS Logística.

Esta tela permite consultar uma O.S. existente (somente leitura) e visualizar
os dados operacionais disponíveis e os envios já associados. Não executa
operações externas, não grava dados e não chama provedores. As funcionalidades
de cotação, contratação, etiqueta e rastreamento serão acopladas em etapas
futuras.
"""

from __future__ import annotations

from typing import Any

import customtkinter as ctk

from config import get_db_connection
from core.logistica.acesso import pode_acessar_logistica
from core.logistica.cliente_resolver import resolver_cliente_logistica
from core.logistica.conteudo import preparar_conteudo_fisico
from core.logistica.etiquetas import (
    extrair_dados_etiqueta,
    montar_resumo_etiqueta,
    preparar_payload_etiqueta_envio,
)
from core.logistica.frete import (
    cancelar_envio,
    criar_etiqueta,
    cotar_fretes,
    rastrear_envio,
)
from core.logistica.os_read import obter_os_para_logistica

#: Texto exibido quando um valor está ausente.
_VAZIO = "—"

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

    def __init__(self, master):
        super().__init__(master)
        self.title("FRS Logística")
        self.geometry("1100x700")
        self.configure(fg_color="#0f1720")
        self._cliente_logistica_id = None
        self._cliente_nome = ""
        self._cliente_telefone = ""
        self._status_resolver_original = None
        self._inicializar_estado_logistica()
        self._construir_interface()
        self.protocol("WM_DELETE_WINDOW", self.destroy)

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

        ctk.CTkLabel(
            cabecalho,
            text="Consulta de O.S. (somente leitura)",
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

    def _limpar_estado_logistica(self) -> None:
        """Descarta a O.S. anterior e a seleção temporária de conteúdo."""
        self._inicializar_estado_logistica()
        self.btn_cotar.configure(state="disabled")
        self.btn_etiqueta.configure(state="disabled")
        self.btn_rastrear.configure(state="disabled")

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
        pode = pode_acessar_logistica("operador")
        estado = "normal" if (tem_os and pode) else "disabled"
        self.btn_cotar.configure(state=estado)
        self.btn_etiqueta.configure(state=estado)
        self.btn_rastrear.configure(state=estado)

    # -- Ações de frete ------------------------------------------------------

    def _acao_cotar_frete(self) -> None:
        """Executa cotação de frete para a O.S. consultada."""
        if not isinstance(self._os_resultado, dict):
            self._definir_mensagem("O.S. não carregada.", cor="#f1c40f")
            return
        if not pode_acessar_logistica("operador"):
            self._definir_mensagem(
                "Licença de logística não ativa.", cor="#e74c3c"
            )
            return

        os_dados = self._os_resultado.get("os") or {}
        destinatario = self._os_resultado.get("cliente_endereco") or {}
        conteudo = self._resultado_conteudo()

        volumes = []
        for item in conteudo.get("itens_conteudo", []):
            peso = float(item.get("valor_unitario") or 0) * float(
                item.get("quantidade") or 1
            )
            volumes.append(
                {
                    "peso_kg": max(peso, 0.1),
                    "altura_cm": 10.0,
                    "largura_cm": 10.0,
                    "comprimento_cm": 15.0,
                }
            )
        if not volumes:
            volumes = [
                {
                    "peso_kg": 1.0,
                    "altura_cm": 10.0,
                    "largura_cm": 10.0,
                    "comprimento_cm": 15.0,
                }
            ]

        dados_cotacao = {
            "origem_cep": str(os_dados.get("cep") or ""),
            "destino_cep": str(destinatario.get("cep") or ""),
            "volumes": volumes,
            "valor_segurado": conteudo.get("valor_declarado") or 0,
            "mao_propria": False,
            "aviso_recebimento": False,
        }

        try:
            cotacoes = cotar_fretes(dados_cotacao)
        except Exception as exc:
            self._definir_mensagem(f"Erro na cotação: {exc}", cor="#e74c3c")
            return

        if not cotacoes:
            self._definir_mensagem("Nenhum serviço de frete disponível.", cor="#f1c40f")
            return

        linhas = ["Cotações disponíveis:"]
        for c in cotacoes:
            linhas.append(
                f"- {c.get('transportadora', '?')} {c.get('servico', '?')} "
                f"R$ {c.get('valor_cotado', 0):.2f} ({c.get('prazo_dias', 0)} dias)"
            )
        self._definir_mensagem("\n".join(linhas), cor="#2ecc71")

    def _acao_gerar_etiqueta(self) -> None:
        """Executa geração de etiqueta para a O.S. consultada."""
        if not isinstance(self._os_resultado, dict):
            self._definir_mensagem("O.S. não carregada.", cor="#f1c40f")
            return
        if not pode_acessar_logistica("operador"):
            self._definir_mensagem(
                "Licença de logística não ativa.", cor="#e74c3c"
            )
            return

        os_dados = self._os_resultado.get("os") or {}
        destinatario = self._os_resultado.get("cliente_endereco") or {}
        remetente = self._os_resultado.get("remetente") or {}
        conteudo = self._resultado_conteudo()

        volumes = []
        for item in conteudo.get("itens_conteudo", []):
            volumes.append(
                {
                    "peso_kg": max(float(item.get("valor_unitario") or 0), 0.1),
                    "altura_cm": 10.0,
                    "largura_cm": 10.0,
                    "comprimento_cm": 15.0,
                }
            )
        if not volumes:
            volumes = [
                {
                    "peso_kg": 1.0,
                    "altura_cm": 10.0,
                    "largura_cm": 10.0,
                    "comprimento_cm": 15.0,
                }
            ]

        envio = {
            "provider": "melhor_envio",
            "oficina_id": str(os_dados.get("id") or ""),
            "remetente": {
                "postal_code": str(remetente.get("cep") or ""),
                "nome": str(remetente.get("nome") or ""),
                "cep": str(remetente.get("cep") or ""),
                "rua": str(remetente.get("rua") or ""),
                "numero": str(remetente.get("numero") or ""),
                "bairro": str(remetente.get("bairro") or ""),
                "cidade": str(remetente.get("cidade") or ""),
                "estado": str(remetente.get("estado") or ""),
            },
            "destinatario": {
                "postal_code": str(destinatario.get("cep") or ""),
                "nome": str(destinatario.get("nome") or ""),
                "cep": str(destinatario.get("cep") or ""),
                "rua": str(destinatario.get("rua") or ""),
                "numero": str(destinatario.get("numero") or ""),
                "bairro": str(destinatario.get("bairro") or ""),
                "cidade": str(destinatario.get("cidade") or ""),
                "estado": str(destinatario.get("estado") or ""),
            },
            "volumes": volumes,
            "valor_segurado": conteudo.get("valor_declarado") or 0,
            "valor_cobrado_cliente": 0.0,
            "nota_fiscal": None,
            "referencia": str(os_dados.get("id") or ""),
            "os_id": os_dados.get("id"),
        }

        try:
            resultado = criar_etiqueta(envio)
        except Exception as exc:
            self._definir_mensagem(f"Erro ao gerar etiqueta: {exc}", cor="#e74c3c")
            return

        dados_etiqueta = extrair_dados_etiqueta(resultado)
        resumo = montar_resumo_etiqueta(dados_etiqueta)
        self._definir_mensagem(resumo, cor="#2ecc71")

        # Persiste o envio localmente.
        try:
            from core.logistica.repository import criar_envio

            payload_envio = preparar_payload_etiqueta_envio(envio, resultado)
            criar_envio(payload_envio)
        except Exception as exc:
            self._definir_mensagem(
                f"Etiqueta gerada, mas falha ao persistir localmente: {exc}",
                cor="#f1c40f",
            )

    def _acao_rastrear(self) -> None:
        """Executa rastreamento do envio da O.S. consultada."""
        if not isinstance(self._os_resultado, dict):
            self._definir_mensagem("O.S. não carregada.", cor="#f1c40f")
            return
        if not pode_acessar_logistica("operador"):
            self._definir_mensagem(
                "Licença de logística não ativa.", cor="#e74c3c"
            )
            return

        os_dados = self._os_resultado.get("os") or {}

        envio = {
            "provider": "melhor_envio",
            "oficina_id": str(os_dados.get("id") or ""),
            "provider_shipment_id": "",
            "status_envio": "",
        }

        try:
            resultado = rastrear_envio(envio)
        except Exception as exc:
            self._definir_mensagem(f"Erro ao rastrear: {exc}", cor="#e74c3c")
            return

        status = str(resultado.get("status") or "—")
        codigo = str(resultado.get("codigo_rastreio") or "—")
        self._definir_mensagem(
            f"Rastreamento: {status} | Código: {codigo}", cor="#2ecc71"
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