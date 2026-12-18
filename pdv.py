# -*- coding: utf-8 -*-
import os
import json
import math
import queue
import tempfile
import threading
import uuid
import unicodedata
import tkinter as tk
from copy import deepcopy
from typing import Any
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

import customtkinter as ctk
import rede_validacao

from config import CAMINHO_BANCO, get_db_connection
from configuracao_fiscal import (
    tentar_enviar_venda,
    consultar_nota_fiscal,
    imprimir_danfe_fiscal,
    verificar_status_motor_fiscal,
    carregar_configuracao_fiscal,
    validar_prerequisitos_documento_nfe,
    _obter_estabelecimento_ativo_para_venda,
)
from central_notas_fiscais import abrir_central_notas_fiscais
from core.i18n import t
from dados_oficina import obter_dados_oficina, obter_modalidade_emissao, abrir_portal_oficial
from validador_fiscal import (
    obter_cliente_por_id,
    obter_cliente_por_nome_telefone,
    validar_pre_emissao_nota,
    formatar_mensagem_bloqueio_emissao,
)

try:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import simpleSplit
    from reportlab.pdfgen import canvas

    _REPORTLAB_OK = True
except Exception:
    _REPORTLAB_OK = False


def _patch_ctklabel_destroy_safely():
    """Workaround global para evitar excecao de destroy em CTkLabel sem _font."""
    try:
        if getattr(ctk.CTkLabel, "_ofp_safe_destroy_patched", False):
            return
        original_destroy = ctk.CTkLabel.destroy

        def safe_destroy(widget):
            try:
                if not hasattr(widget, "_font"):
                    widget._font = None
            except Exception:
                pass
            try:
                original_destroy(widget)
            except Exception:
                try:
                    tk.Label.destroy(widget)
                except Exception:
                    pass

        ctk.CTkLabel.destroy = safe_destroy
        ctk.CTkLabel._ofp_safe_destroy_patched = True
    except Exception:
        pass


_patch_ctklabel_destroy_safely()


def _to_float(valor):
    try:
        txt = str(valor).strip()
        txt = txt.replace(".", "").replace(",", ".") if "," in txt else txt
        numero = float(txt)
        return numero if math.isfinite(numero) else 0.0
    except Exception:
        return 0.0


def _fmt_moeda(valor):
    return f"R$ {float(valor or 0):.2f}".replace(".", ",")


def _retorno_nfe_autorizada(retorno):
    """Aceita sucesso fiscal somente com autorização SEFAZ e protocolo explícitos."""
    if not isinstance(retorno, dict):
        return False

    fontes = [retorno]
    for chave in ("monitor", "acbr_call"):
        aninhado = retorno.get(chave)
        if isinstance(aninhado, dict):
            fontes.append(aninhado)

    campos = {}
    textos = []
    for fonte in fontes:
        for chave, valor in fonte.items():
            campos[str(chave).strip().lower()] = valor
            if isinstance(valor, str):
                textos.append(valor)

    resposta = "\n".join(textos)

    def obter(nome):
        valor = campos.get(nome.lower())
        if valor not in (None, ""):
            return str(valor).strip()
        import re

        encontrado = re.search(rf"(?im)\b{re.escape(nome)}\s*=\s*([^\s\]]+)", resposta)
        return encontrado.group(1).strip('"\'') if encontrado else ""

    cstat = obter("cStat")
    protocolo = obter("nProt") or obter("protocolo")
    return cstat in {"100", "150"} and bool(protocolo)


def _valor_monetario(valor):
    return Decimal(str(valor or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _normalizar_texto_pagamento(valor):
    txt = str(valor or "").strip().upper()
    if not txt:
        return ""
    txt = unicodedata.normalize("NFKD", txt)
    txt = "".join(ch for ch in txt if not unicodedata.combining(ch))
    return " ".join(txt.replace("_", " ").replace("-", " ").split())


def _mapear_tpag_fiscal(metodo_pagamento):
    # Codigos oficiais de tPag usados em NF-e/NFC-e (layout 4.00 e NTs vigentes).
    metodo = _normalizar_texto_pagamento(metodo_pagamento)
    if not metodo:
        return "99"

    if "PIX" in metodo or "INSTANTANEO" in metodo:
        return "17"
    if "DINHEIRO" in metodo or metodo in {"CASH", "ESPECIE"}:
        return "01"
    if "CHEQUE" in metodo:
        return "02"
    if "DEBITO" in metodo:
        return "04"
    if "CREDITO" in metodo:
        return "03"
    if "CARTAO" in metodo:
        # Sem detalhamento credito/debito no PDV: assume credito como padrao de mercado.
        return "03"
    if "CREDIARIO" in metodo or "CREDITO LOJA" in metodo:
        return "05"
    if "VALE ALIMENT" in metodo:
        return "10"
    if "VALE REFEICAO" in metodo:
        return "11"
    if "VALE PRESENTE" in metodo:
        return "12"
    if "VALE COMBUST" in metodo:
        return "13"
    if "DUPLICATA" in metodo:
        return "14"
    if "BOLETO" in metodo:
        return "15"
    if "DEPOSITO" in metodo:
        return "16"
    if "TRANSFERENCIA" in metodo or "TED" in metodo or "DOC" in metodo:
        return "18"
    if "CARTEIRA DIGITAL" in metodo:
        return "18"
    if "FIDELIDADE" in metodo or "CASHBACK" in metodo or "CREDITO VIRTUAL" in metodo:
        return "19"
    if "SEM PAGAMENTO" in metodo:
        return "90"
    return "99"


class FrmPDV(ctk.CTkToplevel):
    def __init__(self, master, on_os_update_callback=None):
        super().__init__(master)
        self.title(t('titulo_pdv'))
        self.geometry("1220x760")
        self.configure(fg_color="#0f1720")
        self.on_os_update_callback = on_os_update_callback

        self._carrinho = []
        self._pagamentos = []
        self._ultima_venda = None
        self._orcamento_vinculado = None
        self._metodo_pagamento = "DINHEIRO"
        self._produto_cols = set()
        self._produto_preselecionado = None
        self._busca_direta_pendente = None
        self._buscas_diretas_ativas = set()
        self._busca_direta_polling = False
        self._fila_busca_direta = queue.Queue()
        self._pdv_timers = set()
        self._finalizando_venda = False
        self._operacao_venda_id = uuid.uuid4().hex
        self._frete_cobrado = 0.0
        self._frete_modalidade = "RETIRADA"
        self._frete_envio_id = None
        self._frete_cotacao = None
        self._frete_operation_id = None
        self._frete_contexto = None
        self._frete_context_hash = ""
        self._frete_cliente = None
        self._frete_destinatario = None
        self._frete_claim_owner = uuid.uuid4().hex
        self._frete_claim_token = ""
        self._frete_claim_version = 0
        self._recuperar_frete_pdv()

        self._garantir_tabelas_pdv()
        self._carregar_colunas_produtos()
        self._configurar_estilo_treeviews()
        self._montar_interface()
        self._configurar_atalhos()
        self.protocol("WM_DELETE_WINDOW", self._safe_destroy_window)

        self._agendar_pdv(80, self._aplicar_maximizacao)
        self._agendar_pdv(120, self._focar_busca)

    def _agendar_pdv(self, atraso, callback):
        def executar():
            self._pdv_timers.discard(identificador)
            callback()
        identificador = self.after(atraso, executar)
        self._pdv_timers.add(identificador)
        return identificador

    def _safe_destroy_window(self):
        try:
            if not bool(self.winfo_exists()):
                return
            try:
                for after_id in tuple(self._pdv_timers):
                    self.after_cancel(after_id)
                self._pdv_timers.clear()
            except Exception:
                pass
            self.withdraw()
            super().destroy()
        except Exception:
            pass

    def destroy(self):
        self._safe_destroy_window()

    def _configurar_estilo_treeviews(self):
        estilo = ttk.Style()
        try:
            estilo.theme_use("default")
        except Exception:
            pass

        estilo.configure(
            "PDV.Treeview",
            background="#111827",
            fieldbackground="#111827",
            foreground="#e5edf5",
            rowheight=30,
            borderwidth=0,
        )
        estilo.map(
            "PDV.Treeview",
            background=[("selected", "#f59e0b")],
            foreground=[("selected", "#0f1720")],
        )
        estilo.configure(
            "PDV.Treeview.Heading",
            background="#1f2937",
            foreground="#f8fafc",
            relief="flat",
            font=("Arial", 10, "bold"),
        )

    def _configurar_atalhos(self):
        self.bind("<F1>", self._atalho_finalizar)
        self.bind("<F2>", self._atalho_limpar)
        self.bind("<F3>", self._atalho_busca_estoque)
        self.bind("<Delete>", lambda _e: self._remover_item())

    def _atalho_finalizar(self, _event=None):
        self._finalizar_venda()
        return "break"

    def _atalho_limpar(self, _event=None):
        self._limpar_venda()
        return "break"

    def _atalho_busca_estoque(self, _event=None):
        self._abrir_busca_estoque()
        return "break"

    def _aplicar_maximizacao(self):
        try:
            self.state("zoomed")
            return
        except Exception:
            pass
        try:
            self.attributes("-zoomed", True)
        except Exception:
            pass

    def _garantir_tabelas_pdv(self):
        with get_db_connection() as conn:
            cur = conn.cursor()
            from reforma_tributaria import garantir_estrutura_reforma_tributaria
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS pdv_vendas (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    data TEXT,
                    total REAL,
                    forma_pagamento TEXT,
                    status TEXT DEFAULT 'aberto'
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS pdv_itens (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    venda_id INTEGER,
                    produto_id INTEGER,
                    nome_produto TEXT,
                    quantidade INTEGER,
                    preco_unitario REAL,
                    total_item REAL
                )
                """
            )

            # Migração segura para bancos já existentes.
            cur.execute("PRAGMA table_info(pdv_vendas)")
            cols_pdv_vendas = {str(row[1]).lower() for row in cur.fetchall()}
            if "data" not in cols_pdv_vendas:
                cur.execute("ALTER TABLE pdv_vendas ADD COLUMN data TEXT")
            if "forma_pagamento" not in cols_pdv_vendas:
                cur.execute("ALTER TABLE pdv_vendas ADD COLUMN forma_pagamento TEXT")
            if "status" not in cols_pdv_vendas:
                cur.execute("ALTER TABLE pdv_vendas ADD COLUMN status TEXT DEFAULT 'aberto'")
            if "fiscal_modo" not in cols_pdv_vendas:
                cur.execute("ALTER TABLE pdv_vendas ADD COLUMN fiscal_modo TEXT")
            if "fiscal_status" not in cols_pdv_vendas:
                cur.execute("ALTER TABLE pdv_vendas ADD COLUMN fiscal_status TEXT")
            if "fiscal_referencia" not in cols_pdv_vendas:
                cur.execute("ALTER TABLE pdv_vendas ADD COLUMN fiscal_referencia TEXT")
            if "fiscal_retorno_json" not in cols_pdv_vendas:
                cur.execute("ALTER TABLE pdv_vendas ADD COLUMN fiscal_retorno_json TEXT")
            if "fiscal_atualizado_em" not in cols_pdv_vendas:
                cur.execute("ALTER TABLE pdv_vendas ADD COLUMN fiscal_atualizado_em TEXT")
            if "frete" not in cols_pdv_vendas:
                cur.execute("ALTER TABLE pdv_vendas ADD COLUMN frete REAL DEFAULT 0")
            if "frete_modalidade" not in cols_pdv_vendas:
                cur.execute("ALTER TABLE pdv_vendas ADD COLUMN frete_modalidade TEXT")
            if "frete_envio_id" not in cols_pdv_vendas:
                cur.execute("ALTER TABLE pdv_vendas ADD COLUMN frete_envio_id INTEGER")

            garantir_estrutura_reforma_tributaria(cur)

            # Compatibilidade com versão antiga: aproveita colunas existentes.
            if "data_hora" in cols_pdv_vendas:
                cur.execute(
                    """
                    UPDATE pdv_vendas
                    SET data = substr(COALESCE(data_hora, ''), 1, 10)
                    WHERE COALESCE(data, '') = ''
                    """
                )
            if "metodo_pagamento" in cols_pdv_vendas:
                cur.execute(
                    """
                    UPDATE pdv_vendas
                    SET forma_pagamento = metodo_pagamento
                    WHERE COALESCE(forma_pagamento, '') = ''
                    """
                )
            cur.execute("UPDATE pdv_vendas SET status = 'aberto' WHERE COALESCE(status, '') = ''")

            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS financeiro_geral (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    data_hora TEXT,
                    data_referencia TEXT,
                    descricao TEXT,
                    tipo TEXT,
                    total_dinheiro REAL,
                    total_pix REAL,
                    total_cartao REAL,
                    total_geral REAL,
                    detalhe_json TEXT
                )
                """
            )

            cur.execute("PRAGMA table_info(financeiro_geral)")
            cols_financeiro = {str(row[1]).lower() for row in cur.fetchall()}
            if "descricao" not in cols_financeiro:
                cur.execute("ALTER TABLE financeiro_geral ADD COLUMN descricao TEXT")
            if "aliquota_ibs" not in cols_financeiro:
                cur.execute("ALTER TABLE financeiro_geral ADD COLUMN aliquota_ibs REAL DEFAULT 0")
            if "aliquota_cbs" not in cols_financeiro:
                cur.execute("ALTER TABLE financeiro_geral ADD COLUMN aliquota_cbs REAL DEFAULT 0")
            if "valor_ibs" not in cols_financeiro:
                cur.execute("ALTER TABLE financeiro_geral ADD COLUMN valor_ibs REAL DEFAULT 0")
            if "valor_cbs" not in cols_financeiro:
                cur.execute("ALTER TABLE financeiro_geral ADD COLUMN valor_cbs REAL DEFAULT 0")
            if "split_payment_json" not in cols_financeiro:
                cur.execute("ALTER TABLE financeiro_geral ADD COLUMN split_payment_json TEXT DEFAULT '{}'" )
            conn.commit()

    def _persistir_retorno_fiscal(self, venda_id, retorno_fiscal):
        if int(venda_id or 0) <= 0:
            return

        dados = retorno_fiscal if isinstance(retorno_fiscal, dict) else {"raw": str(retorno_fiscal)}
        referencia = (
            str(dados.get("referencia") or "").strip()
            or str(dados.get("chave") or "").strip()
            or str(dados.get("sale_id") or "").strip()
            or str(venda_id)
        )
        modo = str(dados.get("modo") or "standalone").strip() or "standalone"
        status = str(dados.get("status") or ("ok" if dados.get("ok") else "erro")).strip() or "erro"

        with get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                UPDATE pdv_vendas
                SET fiscal_modo = ?,
                    fiscal_status = ?,
                    fiscal_referencia = ?,
                    fiscal_retorno_json = ?,
                    fiscal_atualizado_em = ?
                WHERE id = ?
                """,
                (
                    modo,
                    status,
                    referencia,
                    json.dumps(dados, ensure_ascii=False),
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    int(venda_id),
                ),
            )
            conn.commit()

    def _carregar_colunas_produtos(self):
        try:
            with get_db_connection() as conn:
                cur = conn.cursor()
                cur.execute("PRAGMA table_info(produtos)")
                self._produto_cols = {str(row[1]).lower() for row in cur.fetchall()}
        except Exception:
            self._produto_cols = set()

    def _montar_interface(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=0)
        self.grid_rowconfigure(1, weight=0)
        self.grid_rowconfigure(2, weight=1)
        self.grid_rowconfigure(3, weight=0)

        # ---------- TOPO: entrada de item ----------
        topo = ctk.CTkFrame(self, fg_color="#0d1b2a", corner_radius=8)
        topo.grid(row=0, column=0, sticky="ew", padx=10, pady=(10, 4))
        topo.grid_columnconfigure(2, weight=1)

        ctk.CTkLabel(topo, text=t("ui_qtd_1"), font=("Arial", 11, "bold"), text_color="#dbe4ee").grid(
            row=0, column=0, padx=(10, 6), pady=8, sticky="w"
        )
        self.ent_qtd = ctk.CTkEntry(
            topo,
            width=64,
            height=30,
            justify="center",
            fg_color="#111827",
            border_color="#93c5fd",
            border_width=2,
        )
        self.ent_qtd.grid(row=0, column=1, padx=(0, 8), pady=8, sticky="w")
        self.ent_qtd.insert(0, "1")
        self.ent_qtd.bind("<Return>", self._enter_na_qtd)

        self.ent_busca = ctk.CTkEntry(
            topo,
            placeholder_text=t("ui_produto_codigo_de_barras_enter_adiciona_tab_abre_busca"),
            height=30,
            fg_color="#111827",
            border_color="#93c5fd",
            border_width=2,
        )
        self.ent_busca.grid(row=0, column=2, padx=(0, 8), pady=8, sticky="ew")
        self.ent_busca.bind("<Return>", self._enter_na_busca)
        self.ent_busca.bind("<Tab>", self._tab_na_busca)
        self.ent_busca.bind("<KeyRelease>", self._invalidar_busca_direta)

        acoes_topo = ctk.CTkFrame(topo, fg_color="transparent")
        acoes_topo.grid(row=0, column=3, padx=(8, 12), pady=6, sticky="e")
        acoes_topo.grid_columnconfigure((0, 1, 2), weight=0)
        ctk.CTkButton(
            acoes_topo,
            text=t("ui_adicionar_item_da_oficina"),
            width=220,
            height=30,
            fg_color="#2563eb",
            hover_color="#1d4ed8",
            command=self._abrir_seletor_item_oficina,
        ).grid(row=0, column=0, sticky="e", padx=(0, 6))
        ctk.CTkButton(
            acoes_topo,
            text=t("btn_buscar_produto"),
            width=170,
            height=30,
            fg_color="#0ea5e9",
            hover_color="#0284c7",
            command=self._abrir_busca_estoque,
        ).grid(row=0, column=1, sticky="e", padx=(0, 6))
        ctk.CTkButton(
            acoes_topo,
            text=t("ui_solicita_o_para_oficina"),
            width=230,
            height=30,
            fg_color="#7c3aed",
            hover_color="#6d28d9",
            command=self._abrir_modal_solicitacao_oficina,
        ).grid(row=0, column=2, sticky="e")

        self.ent_item_id = None
        self.ent_item_nome = None
        self.ent_item_valor = None

        # ---------- BARRA DE AÇÕES PRINCIPAIS (parte superior) ----------
        acoes_principais = ctk.CTkFrame(self, fg_color="#0d1b2a", corner_radius=8)
        acoes_principais.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 6))
        for i in range(7):
            acoes_principais.grid_columnconfigure(i, weight=1, uniform="acao_pdv")

        self.btn_limpar_venda = ctk.CTkButton(
            acoes_principais,
            text=t("ui_limpar_f2"),
            height=34,
            font=("Arial", 11, "bold"),
            fg_color="#64748b",
            hover_color="#475569",
            command=self._limpar_venda,
        )
        self.btn_limpar_venda.grid(row=0, column=0, padx=3, pady=6, sticky="ew")

        self.btn_adicionar_pagamento = ctk.CTkButton(
            acoes_principais,
            text=t('btn_adicionar_pagamento', default='Adicionar Pagamento'),
            height=34,
            font=("Arial", 11, "bold"),
            fg_color="#16a34a",
            hover_color="#15803d",
            command=self._adicionar_pagamento_atual,
        )
        self.btn_adicionar_pagamento.grid(row=0, column=1, padx=3, pady=6, sticky="ew")

        self.btn_remover_pagamento = ctk.CTkButton(
            acoes_principais,
            text=t("pdv_remover_pagamento", default="Remover Pagto"),
            height=34,
            font=("Arial", 11, "bold"),
            fg_color="#475569",
            hover_color="#334155",
            command=self._remover_pagamento_selecionado,
        )
        self.btn_remover_pagamento.grid(row=0, column=2, padx=3, pady=6, sticky="ew")

        self.btn_orcamento = ctk.CTkButton(
            acoes_principais,
            text=t("pdv_orcamento_comercial").upper(),
            height=34,
            font=("Arial", 11, "bold"),
            fg_color="#0e7490",
            hover_color="#0c5a7a",
            command=self._gerar_orcamento_comercial,
        )
        self.btn_orcamento.grid(row=0, column=3, padx=3, pady=6, sticky="ew")

        self.btn_ver_orcamentos = ctk.CTkButton(
            acoes_principais,
            text=t("pdv_ver_orcamentos", default="Ver orçamentos").upper(),
            height=34,
            font=("Arial", 11, "bold"),
            fg_color="#334155",
            hover_color="#475569",
            command=lambda: self._recuperar_documento_pdv("orcamento"),
        )
        self.btn_ver_orcamentos.grid(row=0, column=4, padx=3, pady=6, sticky="ew")

        self.btn_frete = ctk.CTkButton(
            acoes_principais,
            text=t("ui_frete", default="FRETE").upper(),
            height=34,
            font=("Arial", 11, "bold"),
            fg_color="#0284c7",
            hover_color="#0369a1",
            command=self._abrir_frete,
        )
        self.btn_frete.grid(row=0, column=5, padx=3, pady=6, sticky="ew")

        self.btn_fechamento_caixa = ctk.CTkButton(
            acoes_principais,
            text=t("ui_fechamento_de_caixa").upper(),
            height=34,
            font=("Arial", 11, "bold"),
            fg_color="#16a34a",
            hover_color="#15803d",
            command=self._fechamento_de_caixa,
        )
        self.btn_fechamento_caixa.grid(row=0, column=6, padx=3, pady=6, sticky="ew")

        self.ent_item_id = None
        self.ent_item_nome = None
        self.ent_item_valor = None

        # ---------- CENTRO: carrinho ----------
        centro = ctk.CTkFrame(self, fg_color="#111827", corner_radius=8)
        centro.grid(row=2, column=0, sticky="nsew", padx=10, pady=(0, 6))
        centro.grid_rowconfigure(0, weight=1)
        centro.grid_columnconfigure(0, weight=1)

        self.tree_carrinho = ttk.Treeview(
            centro,
            columns=("id", "nome", "qtd", "unit", "total"),
            show="headings",
            height=14,
            style="PDV.Treeview",
        )
        self.tree_carrinho.heading("id", text=t("col_id"))
        self.tree_carrinho.heading("nome", text=t("ui_item"))
        self.tree_carrinho.heading("qtd", text=t("ui_qtd_1"))
        self.tree_carrinho.heading("unit", text=t("ui_unit_1"))
        self.tree_carrinho.heading("total", text=t("ui_total_1"))
        self.tree_carrinho.column("id", width=60, anchor="center")
        self.tree_carrinho.column("nome", width=620)
        self.tree_carrinho.column("qtd", width=90, anchor="center")
        self.tree_carrinho.column("unit", width=110, anchor="e")
        self.tree_carrinho.column("total", width=130, anchor="e")
        self.tree_carrinho.grid(row=0, column=0, sticky="nsew", padx=(10, 0), pady=10)

        self.scroll_carrinho = ttk.Scrollbar(centro, orient="vertical", command=self.tree_carrinho.yview)
        self.scroll_carrinho.grid(row=0, column=1, sticky="ns", padx=(0, 10), pady=10)
        self.tree_carrinho.configure(yscrollcommand=self.scroll_carrinho.set)

        # ---------- RODAPE: pagamento + resumo ----------
        rodape = ctk.CTkFrame(self, fg_color="#0d1b2a", corner_radius=8)
        rodape.grid(row=3, column=0, sticky="ew", padx=10, pady=(0, 10))
        rodape.grid_columnconfigure(0, weight=1)
        rodape.grid_columnconfigure(1, weight=0)

        painel_pagamento = ctk.CTkFrame(rodape, fg_color="transparent")
        painel_pagamento.grid(row=0, column=0, sticky="nsew", padx=(10, 8), pady=10)
        painel_pagamento.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            painel_pagamento,
            text=t('label_pagamentos'),
            font=("Arial", 12, "bold"),
            text_color="#e2e8f0",
        ).grid(row=0, column=0, sticky="w", pady=(0, 6))

        self.seg_pagamento = ctk.CTkSegmentedButton(
            painel_pagamento,
            values=["DINHEIRO", "PIX", "CARTAO"],
            command=self._sync_metodo_pagamento,
            fg_color="#1f2937",
            selected_color="#f59e0b",
            selected_hover_color="#fbbf24",
            unselected_color="#334155",
            unselected_hover_color="#475569",
            text_color="#f8fafc",
        )
        self.seg_pagamento.grid(row=1, column=0, sticky="w")
        self.seg_pagamento.set(self._metodo_pagamento)

        linha_pagto = ctk.CTkFrame(painel_pagamento, fg_color="transparent")
        linha_pagto.grid(row=2, column=0, sticky="ew", pady=(8, 6))
        ctk.CTkLabel(linha_pagto, text=t("col_valor"), text_color="#cbd5e1").grid(row=0, column=0, padx=(0, 6))
        self.ent_valor_pagamento = ctk.CTkEntry(
            linha_pagto,
            width=120,
            height=32,
            justify="right",
            fg_color="#111827",
            border_color="#93c5fd",
            border_width=2,
        )
        self.ent_valor_pagamento.grid(row=0, column=1, padx=(0, 8))
        self.ent_valor_pagamento.bind("<Return>", lambda _e: self._adicionar_pagamento_atual())
        ctk.CTkButton(
            linha_pagto,
            text=t('btn_adicionar_pagamento', default='Adicionar Pagamento'),
            width=165,
            height=32,
            fg_color="#16a34a",
            command=self._adicionar_pagamento_atual,
        ).grid(row=0, column=2, padx=(0, 8))
        ctk.CTkButton(
            linha_pagto,
            text=t("ui_limpar_f2"),
            width=100,
            height=32,
            fg_color="#64748b",
            command=self._limpar_venda,
        ).grid(row=0, column=3, padx=(0, 8))
        ctk.CTkButton(
            linha_pagto,
            text=t("pdv_remover_pagamento", default="Remover Pagto"),
            width=120,
            height=32,
            fg_color="#475569",
            command=self._remover_pagamento_selecionado,
        ).grid(row=0, column=4, padx=(0, 8))
        self.lbl_frete_info = ctk.CTkLabel(
            linha_pagto,
            text="",
            font=("Arial", 11, "bold"),
            text_color="#38bdf8",
        )
        self.lbl_frete_info.grid(row=0, column=5, sticky="w")

        self.tree_pagamentos = ttk.Treeview(
            painel_pagamento,
            columns=("metodo", "valor"),
            show="headings",
            height=4,
            style="PDV.Treeview",
        )
        self.tree_pagamentos.heading("metodo", text=t("ui_metodo"))
        self.tree_pagamentos.heading("valor", text=t("col_valor"))
        self.tree_pagamentos.column("metodo", width=170, anchor="w")
        self.tree_pagamentos.column("valor", width=130, anchor="e")
        self.tree_pagamentos.grid(row=4, column=0, sticky="nsew")

        painel_resumo = ctk.CTkFrame(rodape, fg_color="#111827", corner_radius=8)
        painel_resumo.grid(row=0, column=1, sticky="nsew", padx=(8, 10), pady=10)
        painel_resumo.grid_columnconfigure(0, weight=1, minsize=120)
        painel_resumo.grid_columnconfigure(1, weight=1, minsize=140)

        ctk.CTkLabel(painel_resumo, text=t("ui_resumo"), font=("Arial", 13, "bold"), text_color="#f8fafc").grid(
            row=0, column=0, columnspan=2, sticky="e", padx=12, pady=(10, 6)
        )
        ctk.CTkLabel(painel_resumo, text=t("ui_total_1"), text_color="#cbd5e1").grid(row=1, column=0, sticky="e", padx=(12, 8), pady=3)
        self.lbl_subtotal = ctk.CTkLabel(painel_resumo, text=t("ui_r_0_00"), font=("Arial", 12, "bold"), text_color="#e2e8f0")
        self.lbl_subtotal.grid(row=1, column=1, sticky="e", padx=(8, 12), pady=3)

        ctk.CTkLabel(painel_resumo, text=t("ui_desconto_1"), text_color="#cbd5e1").grid(row=2, column=0, sticky="e", padx=(12, 8), pady=3)
        self.ent_desconto = ctk.CTkEntry(
            painel_resumo,
            width=126,
            height=30,
            justify="right",
            fg_color="#111827",
            border_color="#93c5fd",
            border_width=2,
        )
        self.ent_desconto.grid(row=2, column=1, sticky="e", padx=(8, 12), pady=3)
        self.ent_desconto.insert(0, "0")
        self.ent_desconto.bind("<KeyRelease>", self._ao_alterar_desconto)

        ctk.CTkLabel(painel_resumo, text=t("pdv_frete", default="Frete"), text_color="#cbd5e1").grid(row=3, column=0, sticky="e", padx=(12, 8), pady=3)
        self.ent_frete = ctk.CTkEntry(
            painel_resumo,
            width=126,
            height=30,
            justify="right",
            fg_color="#111827",
            border_color="#93c5fd",
            border_width=2,
        )
        self.ent_frete.grid(row=3, column=1, sticky="e", padx=(8, 12), pady=3)
        self.ent_frete.insert(0, "0")
        self.ent_frete.bind("<KeyRelease>", self._ao_alterar_frete)

        ctk.CTkLabel(painel_resumo, text=t("ui_valor_pago"), text_color="#cbd5e1").grid(row=4, column=0, sticky="e", padx=(12, 8), pady=3)
        self.lbl_pago = ctk.CTkLabel(painel_resumo, text=t("ui_r_0_00"), font=("Arial", 12, "bold"), text_color="#22c55e")
        self.lbl_pago.grid(row=4, column=1, sticky="e", padx=(8, 12), pady=3)

        ctk.CTkLabel(painel_resumo, text=t("ui_saldo"), text_color="#cbd5e1").grid(row=5, column=0, sticky="e", padx=(12, 8), pady=3)
        self.lbl_restante = ctk.CTkLabel(painel_resumo, text=t("ui_r_0_00"), font=("Arial", 12, "bold"), text_color="#f87171")
        self.lbl_restante.grid(row=5, column=1, sticky="e", padx=(8, 12), pady=3)

        ctk.CTkLabel(painel_resumo, text=t("ui_troco"), text_color="#cbd5e1").grid(row=6, column=0, sticky="e", padx=(12, 8), pady=3)
        self.lbl_troco = ctk.CTkLabel(painel_resumo, text=t("ui_r_0_00"), font=("Arial", 12, "bold"), text_color="#f59e0b")
        self.lbl_troco.grid(row=6, column=1, sticky="e", padx=(8, 12), pady=3)

        ctk.CTkLabel(painel_resumo, text=t("ui_total_liquido"), font=("Arial", 12, "bold"), text_color="#e2e8f0").grid(row=7, column=0, sticky="e", padx=(12, 8), pady=(6, 10))
        self.lbl_total = ctk.CTkLabel(painel_resumo, text=t("ui_r_0_00"), font=("Arial", 18, "bold"), text_color="#22c55e")
        self.lbl_total.grid(row=7, column=1, sticky="e", padx=(8, 12), pady=(6, 10))

        self.btn_finalizar = ctk.CTkButton(
            painel_resumo,
            text=f"{t('btn_finalizar')} (F1)",
            width=210,
            height=36,
            font=("Arial", 13, "bold"),
            fg_color="#16a34a",
            command=self._finalizar_venda,
        )
        self.btn_finalizar.grid(row=8, column=0, columnspan=2, sticky="e", padx=(12, 12), pady=(0, 12))

        self._atualizar_indicador_frete()
        self._atualizar_resumo()

    def _atualizar_estado_acoes_pos_venda(self, ativo: bool):
        if hasattr(self, "btn_imprimir_cupom"):
            self.btn_imprimir_cupom.configure(
                state="normal" if ativo else "disabled",
                fg_color="#0ea5e9" if ativo else "#334155",
                text_color="#ffffff" if ativo else "#94a3b8",
            )
        if hasattr(self, "btn_emitir_nota"):
            self.btn_emitir_nota.configure(
                state="disabled",
                fg_color="#334155",
                text_color="#94a3b8",
            )

    def _atualizar_indicador_frete(self):
        if not hasattr(self, "lbl_frete_info"):
            return
        envio_id = getattr(self, "_frete_envio_id", None)
        cotacao = dict(getattr(self, "_frete_cotacao", None) or {})
        valor = float(getattr(self, "_frete_cobrado", 0.0) or 0.0)
        if envio_id:
            transp = str(cotacao.get("transportadora") or cotacao.get("provider") or "Transportadora").strip()
            self.lbl_frete_info.configure(text=f"Frete #{envio_id}: {transp} ({_fmt_moeda(valor)})")
        elif valor > 0:
            self.lbl_frete_info.configure(text=f"Frete informado: {_fmt_moeda(valor)}")
        else:
            self.lbl_frete_info.configure(text="")

    def _sync_metodo_pagamento(self, valor):
        self._metodo_pagamento = valor or "DINHEIRO"

    def _alternar_estado_finalizacao(self, finalizando: bool):
        self._finalizando_venda = bool(finalizando)
        if hasattr(self, "btn_finalizar"):
            self.btn_finalizar.configure(
                state="disabled" if finalizando else "normal",
                text=t("ui_finalizando") if finalizando else "Finalizar (F1)",
            )

    def _focar_qtd(self):
        try:
            self.ent_qtd.focus_force()
            self.ent_qtd.select_range(0, "end")
        except Exception:
            pass

    def _focar_busca(self):
        try:
            self.ent_busca.focus_force()
            self.ent_busca.select_range(0, "end")
        except Exception:
            pass

    def _set_entry_value(self, entry, valor):
        if entry is None:
            return
        try:
            entry.configure(state="normal")
            entry.delete(0, "end")
            entry.insert(0, str(valor or ""))
            entry.configure(state="readonly")
        except Exception:
            pass

    def _limpar_item_preselecionado(self):
        self._produto_preselecionado = None
        self._set_entry_value(getattr(self, "ent_item_id", None), "")
        self._set_entry_value(getattr(self, "ent_item_nome", None), "")
        self._set_entry_value(getattr(self, "ent_item_valor", None), "")

    def _preencher_item_preselecionado(self, row):
        try:
            produto_id = int(row[0])
            nome = str(row[1])
            preco = float(row[2] or 0)
            estoque = int(float(row[3] or 0))
        except Exception:
            return

        self._produto_preselecionado = (produto_id, nome, preco, estoque)
        self._set_entry_value(getattr(self, "ent_item_id", None), produto_id)
        self._set_entry_value(getattr(self, "ent_item_nome", None), nome)
        self._set_entry_value(getattr(self, "ent_item_valor", None), f"{preco:.2f}")
        self.ent_busca.delete(0, "end")
        self._focar_qtd()

    def _buscar_produto_por_id(self, produto_id):
        with get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT id, COALESCE(nome,''), COALESCE(preco_venda,0), COALESCE(estoque,0)
                FROM produtos
                WHERE id = ?
                LIMIT 1
                """,
                (int(produto_id),),
            )
            return cur.fetchone()

    def receber_item_estoque(self, produto_id, nome, preco):
        row = None
        try:
            row = self._buscar_produto_por_id(produto_id)
        except Exception:
            row = None

        if not row:
            row = (int(produto_id or 0), str(nome or ""), float(preco or 0), 0)

        self._preencher_item_preselecionado(row)

    def _enter_na_qtd(self, _event=None):
        if self._produto_preselecionado:
            qtd = int(_to_float(self.ent_qtd.get() or 1) or 1)
            if qtd <= 0:
                qtd = 1
            if self._adicionar_item_no_carrinho(row=self._produto_preselecionado, qtd=qtd):
                self._preparar_proximo_item()
            return "break"
        self._focar_busca()
        return "break"

    def _preparar_proximo_item(self):
        try:
            self.ent_busca.delete(0, "end")
            self.ent_qtd.delete(0, "end")
            self.ent_qtd.insert(0, "1")
        except Exception:
            pass
        self._limpar_item_preselecionado()
        self._focar_busca()

    def _ao_alterar_desconto(self, _event=None):
        self._atualizar_resumo()

    def _total_desconto(self):
        try:
            desconto = max(float(_valor_monetario(_to_float(self.ent_desconto.get() or 0))), 0.0)
        except Exception:
            desconto = 0.0
        return min(desconto, self._total_itens())

    def _total_liquido(self):
        subtotal = _valor_monetario(self._total_itens())
        desconto = _valor_monetario(self._total_desconto())
        frete = max(_valor_monetario(getattr(self, "_frete_cobrado", 0.0)), Decimal("0"))
        return float(max(subtotal - desconto + frete, Decimal("0")))

    def _ao_alterar_frete(self, _event=None):
        try:
            novo_valor = max(
                float(_valor_monetario(_to_float(self.ent_frete.get() or 0))), 0.0
            )
        except Exception:
            novo_valor = 0.0
        valor_anterior = float(getattr(self, "_frete_cobrado", 0.0) or 0)
        operation_id = str(getattr(self, "_frete_operation_id", "") or "")
        if operation_id:
            try:
                from core.logistica.pdv_integration import (
                    atualizar_valor_frete_pdv,
                    renovar_claim_pdv,
                )

                renovar_claim_pdv(
                    str(getattr(self, "_operacao_venda_id", "") or ""),
                    str(getattr(self, "_frete_claim_token", "") or ""),
                    int(getattr(self, "_frete_claim_version", 0) or 0),
                )
                atualizado = atualizar_valor_frete_pdv(
                    operation_id,
                    novo_valor,
                    claim_token=str(
                        getattr(self, "_frete_claim_token", "") or ""
                    ),
                    claim_fencing_version=int(
                        getattr(self, "_frete_claim_version", 0) or 0
                    ),
                )
            except Exception as exc:
                self.ent_frete.delete(0, "end")
                self.ent_frete.insert(0, f"{valor_anterior:.2f}")
                self._atualizar_resumo()
                messagebox.showerror(
                    "FRS Logística",
                    f"Não foi possível atualizar o valor do frete: {exc}",
                    parent=self,
                )
                return
            self._frete_contexto = dict(atualizado.get("contexto") or {})
            self._frete_context_hash = str(atualizado.get("hash") or "")
            self._frete_cotacao = dict(atualizado.get("cotacao") or {})
        self._frete_cobrado = novo_valor
        cotacao = getattr(self, "_frete_cotacao", None)
        if isinstance(cotacao, dict):
            cotacao["valor_cobrado_cliente"] = self._frete_cobrado
        self._atualizar_indicador_frete()
        self._atualizar_resumo()

    def _abrir_frete(self):
        from core.logistica.acesso import (
            LicencaLogisticaInativa,
            MENSAGEM_LICENCA_INATIVA,
            pode_abrir_interface_logistica,
        )

        if not pode_abrir_interface_logistica(
            str(
                getattr(self.master, "role", getattr(self, "role", ""))
                or ""
            ).strip().upper()
        ):
            messagebox.showwarning(
                "FRS Logística",
                MENSAGEM_LICENCA_INATIVA,
                parent=self,
            )
            return
        self._recuperar_frete_pdv()
        estado_recuperado = self._estado_frete_pdv_recuperado()
        if (
            estado_recuperado
            and not estado_recuperado.get("envio")
            and not self._conciliar_frete_pdv_pendente(estado_recuperado)
        ):
            return

        # Tela unificada FRS Logística: o botão/layout do PDV permanecem;
        # apenas o handler abre FrmLogistica com o contexto da venda
        # (cliente e destinatário já vinculados, sem nova pesquisa).
        try:
            import re as _re

            from core.logistica.ui import ContextoLogistica, FrmLogistica

            _orc = dict(getattr(self, "_orcamento_vinculado", None) or {})
            _dest = dict(getattr(self, "_frete_destinatario", None) or {})
            _cliente_frete = dict(getattr(self, "_frete_cliente", None) or {})
            _base = self._destinatario_de_cliente_pdv(
                {
                    **_orc,
                    **_cliente_frete,
                    "nome": (
                        _cliente_frete.get("nome")
                        or _orc.get("cliente")
                        or _dest.get("nome")
                        or ""
                    ),
                    "telefone": (
                        _cliente_frete.get("telefone")
                        or _orc.get("cliente_telefone")
                        or _dest.get("telefone")
                        or ""
                    ),
                    "id": (
                        _cliente_frete.get("id")
                        or _orc.get("cliente_id")
                        or _dest.get("cliente_id")
                        or 0
                    ),
                }
            )
            _cliente = {
                **_base,
                **{k: v for k, v in _dest.items() if v not in (None, "")},
            }
            _cliente["cliente_id"] = (
                _cliente.get("cliente_id") or _orc.get("cliente_id") or None
            )
            if not _cliente.get("cep"):
                _achado = _re.search(
                    r"\b(\d{5}-?\d{3})\b",
                    str(_orc.get("cliente_endereco") or ""),
                )
                if _achado:
                    _cliente["cep"] = _achado.group(1)
            _cep_origem = ""
            try:
                _achado_origem = _re.search(
                    r"\b(\d{5}-?\d{3})\b",
                    str(obter_dados_oficina().get("endereco_oficina") or ""),
                )
                if _achado_origem:
                    _cep_origem = _achado_origem.group(1)
            except Exception:
                pass
            _valor_total = None
            try:
                if hasattr(self, "atualizar_total"):
                    _valor_total = float(self.atualizar_total() or 0) or None
            except Exception:
                _valor_total = None
            _contexto = ContextoLogistica.do_pdv(
                self,
                cliente=_cliente,
                remetente={"cep": _cep_origem},
                destinatario=_dest,
                valor_total=_valor_total,
                envio_atual=self._envio_atual_pdv(),
                venda_ref=getattr(self, "_operacao_venda_id", None),
            )
            FrmLogistica(self, _contexto)
            return
        except Exception as exc:
            messagebox.showerror(
                "FRS Logística",
                f"Não foi possível abrir a logística do PDV: {exc}",
                parent=self,
            )
            return

        win = ctk.CTkToplevel(self)
        win.title("FRS Logística - PDV")
        win.geometry("660x640")
        win.grab_set()
        win.focus_force()

        ctk.CTkLabel(
            win,
            text="PDV - Venda em andamento",
            font=("Arial", 13, "bold"),
        ).pack(anchor="w", padx=14, pady=(12, 4))
        ctk.CTkLabel(
            win,
            text=(
                "Modalidade: TRANSPORTADORA "
                "(o frete será contabilizado nesta venda)"
            ),
            text_color="#bdc3c7",
            wraplength=620,
            justify="left",
        ).pack(anchor="w", padx=14, pady=(0, 8))

        cliente_frete = ctk.CTkFrame(win, fg_color="#1f2a38")
        cliente_frete.pack(fill="x", padx=14, pady=(0, 4))
        lbl_cliente_frete = ctk.CTkLabel(
            cliente_frete,
            text=self._rotulo_cliente_destinatario_frete(),
            anchor="w",
            justify="left",
            wraplength=360,
        )
        lbl_cliente_frete.pack(side="left", padx=8, pady=6, fill="x", expand=True)
        ctk.CTkButton(
            cliente_frete,
            text="CADASTRAR CLIENTE",
            width=150,
            fg_color="#16a34a",
            command=lambda: self._abrir_cliente_frete_pdv(
                win, lbl_cliente_frete, ent_destino
            ),
        ).pack(side="right", padx=(0, 6), pady=6)
        btn_destinatario = ctk.CTkButton(
            cliente_frete,
            text="DESTINATÁRIO",
            width=120,
            fg_color="#64748b",
            command=lambda: self._editar_destinatario_frete_pdv(
                win, lbl_cliente_frete, ent_destino
            ),
        )
        btn_destinatario.pack(side="right", padx=(0, 6), pady=6)

        campos = ctk.CTkFrame(win)
        campos.pack(fill="x", padx=14, pady=4)
        campos.grid_columnconfigure((0, 1), weight=1)
        ctk.CTkLabel(campos, text="CEP de origem").grid(
            row=0, column=0, padx=8, pady=(8, 2), sticky="w"
        )
        ctk.CTkLabel(campos, text="CEP de destino").grid(
            row=0, column=1, padx=8, pady=(8, 2), sticky="w"
        )
        ent_origem = ctk.CTkEntry(campos)
        ent_destino = ctk.CTkEntry(campos)
        ent_origem.grid(row=1, column=0, padx=8, pady=(0, 8), sticky="ew")
        ent_destino.grid(row=1, column=1, padx=8, pady=(0, 8), sticky="ew")
        try:
            endereco = str(obter_dados_oficina().get("endereco_oficina") or "")
            import re

            achado = re.search(r"\b(\d{5}-?\d{3})\b", endereco)
            if achado:
                ent_origem.insert(0, achado.group(1))
        except Exception:
            pass
        destino_inicial = str(
            (
                getattr(self, "_frete_destinatario", None)
                or self._orcamento_vinculado
                or {}
            ).get("cliente_endereco")
            or (
                getattr(self, "_frete_destinatario", None)
                or self._orcamento_vinculado
                or {}
            ).get("cep")
            or ""
        )
        try:
            import re

            achado_destino = re.search(
                r"\b(\d{5}-?\d{3})\b", destino_inicial
            )
            if achado_destino:
                ent_destino.insert(0, achado_destino.group(1))
        except Exception:
            pass

        ctk.CTkLabel(
            campos, text="Peso (kg)"
        ).grid(row=2, column=0, padx=8, pady=(2, 2), sticky="w")
        ctk.CTkLabel(
            campos, text="Altura x Largura x Comprimento (cm)"
        ).grid(row=2, column=1, padx=8, pady=(2, 2), sticky="w")
        ent_peso = ctk.CTkEntry(campos, placeholder_text="0.3")
        ent_dimensoes = ctk.CTkEntry(
            campos, placeholder_text="10 x 20 x 30"
        )
        ent_peso.grid(row=3, column=0, padx=8, pady=(0, 8), sticky="ew")
        ent_dimensoes.grid(
            row=3, column=1, padx=8, pady=(0, 8), sticky="ew"
        )

        ctk.CTkLabel(
            win, text="Opções de frete", font=("Arial", 12, "bold")
        ).pack(anchor="w", padx=14, pady=(6, 2))

        botoes = ctk.CTkFrame(win, fg_color="transparent")
        botoes.pack(side="bottom", fill="x", padx=14, pady=(6, 12))

        ent_valor = ctk.CTkEntry(win)
        ent_valor.pack(side="bottom", fill="x", padx=14, pady=(0, 6))
        ctk.CTkLabel(win, text="Valor a cobrar do cliente").pack(
            side="bottom", anchor="w", padx=14, pady=(6, 2)
        )

        tree = ttk.Treeview(
            win,
            columns=("provider", "transportadora", "servico", "valor", "prazo"),
            show="headings",
            height=5,
            style="PDV.Treeview",
        )
        for coluna, titulo, largura in (
            ("provider", "Provedor", 95),
            ("transportadora", "Transportadora", 130),
            ("servico", "Serviço", 150),
            ("valor", "Custo estimado", 95),
            ("prazo", "Prazo", 70),
        ):
            tree.heading(coluna, text=titulo)
            tree.column(coluna, width=largura)
        tree.pack(fill="both", expand=True, padx=14, pady=4)
        estado = {"cotacoes": [], "ocupado": False}

        cotacao_atual = dict(getattr(self, "_frete_cotacao", None) or {})
        if cotacao_atual:
            estado["cotacoes"] = [cotacao_atual]
            tree.insert(
                "",
                "end",
                iid="0",
                values=(
                    cotacao_atual.get("provider"),
                    cotacao_atual.get("transportadora"),
                    cotacao_atual.get("servico"),
                    f"R$ {float(cotacao_atual.get('valor_cotado') or 0):.2f}",
                    cotacao_atual.get("prazo_dias"),
                ),
            )
            tree.selection_set("0")
            tree.focus("0")
            ent_valor.insert(
                0,
                f"{float(getattr(self, '_frete_cobrado', 0.0) or cotacao_atual.get('valor_cotado') or 0):.2f}",
            )

        def selecionar_cotacao(_evento=None):
            selecao = tree.selection()
            if not selecao or not estado["cotacoes"]:
                return
            try:
                cotacao = estado["cotacoes"][int(selecao[0])]
            except (IndexError, TypeError, ValueError):
                return
            ent_valor.delete(0, "end")
            ent_valor.insert(
                0,
                f"{float(cotacao.get('valor_cotado') or 0):.2f}",
            )

        tree.bind("<<TreeviewSelect>>", selecionar_cotacao)

        def fechar():
            if estado["ocupado"]:
                messagebox.showwarning(
                    "FRS Logística",
                    "Aguarde a conclusão da operação externa.",
                    parent=win,
                )
                return
            try:
                win.destroy()
            except Exception:
                pass

        def ler_volumes():
            try:
                partes = [
                    parte.strip().replace(",", ".")
                    for parte in ent_dimensoes.get().lower().split("x")
                ]
                if len(partes) != 3:
                    raise ValueError
                return [
                    {
                        "peso_kg": float(
                            str(ent_peso.get()).replace(",", ".")
                        ),
                        "altura_cm": float(partes[0]),
                        "largura_cm": float(partes[1]),
                        "comprimento_cm": float(partes[2]),
                    }
                ]
            except (TypeError, ValueError):
                raise ValueError(
                    "Informe peso e dimensões válidas, por exemplo "
                    "0,3 e 10 x 20 x 30."
                )

        def cotar():
            if estado["ocupado"]:
                return
            try:
                volumes = ler_volumes()
                cotacoes = self._cotar_frete_pdv(
                    {
                        "origem_cep": ent_origem.get().strip(),
                        "destino_cep": ent_destino.get().strip(),
                        "volumes": volumes,
                        "valor_segurado": 0,
                    }
                )
                estado["cotacoes"] = cotacoes
                tree.delete(*tree.get_children())
                for indice_cot, cotacao in enumerate(cotacoes):
                    tree.insert(
                        "",
                        "end",
                        iid=str(indice_cot),
                        values=(
                            cotacao.get("provider"),
                            cotacao.get("transportadora"),
                            cotacao.get("servico"),
                            f"R$ {float(cotacao.get('valor_cotado') or 0):.2f}",
                            cotacao.get("prazo_dias"),
                        ),
                    )
                if cotacoes:
                    ent_valor.delete(0, "end")
                    ent_valor.insert(
                        0,
                        f"{float(cotacoes[0].get('valor_cotado') or 0):.2f}",
                    )
                    tree.selection_set("0")
                    tree.focus("0")
            except LicencaLogisticaInativa as exc:
                messagebox.showwarning("FRS Logística", str(exc), parent=win)
                return
            except Exception as exc:
                messagebox.showerror("PDV", f"Falha ao cotar frete: {exc}", parent=win)

        def contratar():
            selecao = tree.selection()
            if not selecao:
                messagebox.showwarning(
                    "PDV", "Selecione uma cotação.", parent=win
                )
                return
            if getattr(self, "_frete_envio_id", None):
                messagebox.showinfo(
                    "PDV",
                    "Esta venda já possui frete contratado. "
                    "A operação não será duplicada.",
                    parent=win,
                )
                return
            try:
                volumes = ler_volumes()
                cotacao = estado["cotacoes"][int(selecao[0])]
                valor = _to_float(
                    ent_valor.get() or cotacao.get("valor_cotado") or 0
                )
            except (IndexError, TypeError, ValueError) as exc:
                messagebox.showwarning(
                    "PDV",
                    str(exc) or "Confirme os dados do frete.",
                    parent=win,
                )
                return
            confirmado = messagebox.askyesno(
                "Confirmar contratação",
                (
                    "Contratar o frete desta venda?\n\n"
                    f"Provedor: {cotacao.get('provider')}\n"
                    f"Transportadora: {cotacao.get('transportadora')}\n"
                    f"Serviço: {cotacao.get('servico')}\n"
                    f"Valor do provedor: R$ {float(cotacao.get('valor_cotado') or 0):.2f}\n"
                    f"Valor do cliente: R$ {valor:.2f}\n\n"
                    "A contratação externa pode gerar cobrança. Confirma?"
                ),
                parent=win,
            )
            if not confirmado:
                return
            estado["ocupado"] = True
            btn_contratar.configure(state="disabled", text="CONTRATANDO...")
            btn_cotar.configure(state="disabled")
            try:
                resultado = self._contratar_frete_pdv(
                    cotacao,
                    volumes,
                    ent_origem.get().strip(),
                    ent_destino.get().strip(),
                    valor,
                    dict(getattr(self, "_frete_destinatario", None) or {}),
                )
                win.destroy()
                messagebox.showinfo(
                    "FRS Logística",
                    (
                        "Frete contratado e vinculado à venda em andamento.\n"
                        f"Envio: {resultado['envio_id']}\n"
                        f"Rastreio: {resultado.get('codigo_rastreio') or 'ainda indisponível'}"
                    ),
                    parent=self,
                )
            except LicencaLogisticaInativa as exc:
                messagebox.showwarning("FRS Logística", str(exc), parent=win)
                return
            except Exception as exc:
                messagebox.showerror("PDV", f"Falha ao contratar frete: {exc}", parent=win)
            finally:
                estado["ocupado"] = False
                try:
                    btn_contratar.configure(state="normal", text="CONTRATAR")
                    btn_cotar.configure(state="normal")
                except Exception:
                    pass

        btn_cotar = ctk.CTkButton(
            botoes,
            text="COTAR",
            fg_color="#2980b9",
            command=cotar,
        )
        btn_cotar.pack(side="left", padx=(0, 8))
        btn_contratar = ctk.CTkButton(
            botoes,
            text="CONTRATAR",
            fg_color="#27ae60",
            command=contratar,
        )
        btn_contratar.pack(side="left", padx=(0, 8))

        def _habilitar_acoes_envio():
            tem_envio = bool(getattr(self, "_frete_envio_id", None))
            try:
                btn_gerar_etiqueta.configure(
                    state="normal" if tem_envio else "disabled"
                )
                btn_rastrear.configure(state="normal" if tem_envio else "disabled")
                btn_imprimir_etiqueta.configure(
                    state="normal" if tem_envio else "disabled"
                )
            except Exception:
                pass

        btn_gerar_etiqueta = ctk.CTkButton(
            botoes,
            text="GERAR ETIQUETA",
            fg_color="#8e44ad",
            command=self._acao_gerar_etiqueta_pdv,
            state="disabled",
        )
        btn_gerar_etiqueta.pack(side="left", padx=(0, 8))
        btn_rastrear = ctk.CTkButton(
            botoes,
            text="RASTREAR",
            fg_color="#16a085",
            command=self._acao_rastrear_pdv,
            state="disabled",
        )
        btn_rastrear.pack(side="left", padx=(0, 8))
        btn_imprimir_etiqueta = ctk.CTkButton(
            botoes,
            text="IMPRIMIR ETIQUETA",
            fg_color="#d35400",
            command=self._acao_imprimir_etiqueta_pdv,
            state="disabled",
        )
        btn_imprimir_etiqueta.pack(side="left", padx=(0, 8))
        _habilitar_acoes_envio()

        ctk.CTkButton(
            botoes,
            text="CANCELAR",
            fg_color="#7f8c8d",
            command=fechar,
        ).pack(side="right")
        win.protocol("WM_DELETE_WINDOW", fechar)

    def _recuperar_frete_pdv(self):
        estado = self._estado_frete_pdv_recuperado()
        if not estado:
            return
        draft_recuperado = str(
            estado.get("payload", {}).get("draft_operation_id") or ""
        )
        if (
            self._carrinho
            and str(self._operacao_venda_id) != draft_recuperado
        ):
            try:
                from core.logistica.pdv_integration import (
                    liberar_rascunho_pdv_reivindicado,
                )

                liberar_rascunho_pdv_reivindicado(draft_recuperado)
            except Exception:
                pass
            return
        self._operacao_venda_id = draft_recuperado
        self._frete_operation_id = str(estado.get("operation_id") or "")
        self._frete_context_hash = str(
            estado.get("operacao", {}).get("draft_context_hash") or ""
        )
        payload = dict(estado.get("payload") or {})
        self._frete_contexto = dict(payload.get("draft_context") or {})
        self._frete_cliente = dict(payload.get("cliente_venda") or {})
        self._frete_destinatario = dict(payload.get("destinatario") or {})
        snapshot = dict(payload.get("draft_snapshot") or {})
        if snapshot and not self._carrinho:
            self._carrinho = [
                dict(item) for item in (snapshot.get("items") or [])
            ]
            self._pagamentos = [
                dict(item) for item in (snapshot.get("payments") or [])
            ]
            self._orcamento_vinculado = dict(
                snapshot.get("orcamento_vinculado") or {}
            ) or None
            self._metodo_pagamento = str(
                snapshot.get("metodo_pagamento") or self._metodo_pagamento
            )
            if hasattr(self, "ent_desconto"):
                self.ent_desconto.delete(0, "end")
                self.ent_desconto.insert(
                    0, str(snapshot.get("desconto") or 0)
                )
            self._renderizar_carrinho()
            self._renderizar_pagamentos()
        envio = estado.get("envio") or {}
        if not envio:
            return
        cotacao = dict(payload.get("cotacao") or {})
        valor = float(
            payload.get("valor_cobrado_cliente")
            or envio.get("valor_cobrado_cliente")
            or 0
        )
        self._frete_envio_id = int(envio["id"])
        self._frete_cotacao = {**cotacao, "valor_cobrado_cliente": valor}
        self._frete_modalidade = "TRANSPORTADORA"
        self._frete_cobrado = valor
        if hasattr(self, "ent_frete"):
            self.ent_frete.delete(0, "end")
            self.ent_frete.insert(0, f"{valor:.2f}")
        if hasattr(self, "_atualizar_indicador_frete"):
            self._atualizar_indicador_frete()
        if hasattr(self, "_atualizar_resumo"):
            self._atualizar_resumo()

    def _cotar_frete_pdv(self, dados):
        from core.logistica.frete import cotar_fretes

        return cotar_fretes(dados)

    def _contratar_frete_pdv(
        self,
        cotacao,
        volumes,
        origem,
        destino,
        valor,
        destinatario=None,
    ):
        from core.logistica.pdv_integration import contratar_frete_pdv

        if getattr(self, "_frete_envio_id", None):
            raise ValueError("Esta venda já possui frete contratado.")
        role = str(
            getattr(
                getattr(self, "master", None),
                "role",
                getattr(self, "role", ""),
            )
            or ""
        ).strip().upper()
        valor = float(_valor_monetario(_to_float(valor)))
        try:
            resultado = contratar_frete_pdv(
                role,
                dict(cotacao or {}),
                list(volumes or []),
                origem,
                destino,
                valor,
                str(
                    (self._orcamento_vinculado or {}).get("cliente") or ""
                ),
                self._operacao_venda_id,
                self._snapshot_rascunho_pdv(),
                self._frete_claim_owner,
                self._frete_claim_token,
                self._frete_claim_version or None,
                int(
                    (self._orcamento_vinculado or {}).get("cliente_id") or 0
                )
                or None,
                dict(destinatario or self._frete_destinatario or {}),
            )
        except Exception as exc:
            operation_id = str(getattr(exc, "operation_id", "") or "")
            if operation_id:
                self._frete_operation_id = operation_id
                claim = dict(getattr(exc, "claim", {}) or {})
                self._frete_claim_token = str(
                    claim.get("owner_token") or self._frete_claim_token
                )
                self._frete_claim_version = int(
                    claim.get("fencing_version")
                    or self._frete_claim_version
                    or 0
                )
            raise
        self._frete_operation_id = str(resultado["operation_id"])
        claim = dict(resultado.get("claim") or {})
        self._frete_claim_token = str(
            claim.get("owner_token") or self._frete_claim_token
        )
        self._frete_claim_version = int(
            claim.get("fencing_version") or self._frete_claim_version or 0
        )
        payload = dict(resultado.get("payload") or {})
        self._frete_contexto = dict(payload.get("draft_context") or {})
        self._frete_context_hash = str(
            resultado.get("draft_context_hash")
            or payload.get("draft_context_hash")
            or ""
        )
        self._frete_envio_id = int(resultado["envio_id"])
        self._frete_cotacao = {
            **dict(cotacao or {}),
            "valor_cobrado_cliente": valor,
        }
        self._frete_modalidade = "TRANSPORTADORA"
        self._frete_cobrado = valor
        if hasattr(self, "ent_frete"):
            self.ent_frete.delete(0, "end")
            self.ent_frete.insert(0, f"{valor:.2f}")
        if hasattr(self, "_atualizar_indicador_frete"):
            self._atualizar_indicador_frete()
        self._atualizar_resumo()
        return {
            **resultado,
            "valor_cobrado_cliente": valor,
        }

    # ------------------------------------------------------------------
    #  Etiquetas, rastreamento e impressao no PDV
    # ------------------------------------------------------------------

    def _envio_atual_pdv(self) -> dict[str, Any] | None:
        """Retorna o registro local do envio da venda em andamento."""
        envio_id = int(getattr(self, "_frete_envio_id", 0) or 0)
        if envio_id <= 0:
            return None
        from core.logistica.repository import obter_envio

        return obter_envio(envio_id)

    def _acao_gerar_etiqueta_pdv(self) -> None:
        """Recupera a etiqueta do envio já contratado (cache local ou URL persistida).

        Nunca contrata novamente: apenas reutiliza o arquivo em cache ou baixa
        a etiqueta já existente do envio vinculado à venda.
        """
        from core.logistica.acesso import pode_acessar_logistica

        if not pode_acessar_logistica("operador"):
            messagebox.showerror(
                "FRS Logística",
                t(
                    "log_ui_licenca_inativa",
                    default="A licença de logística não está ativa para esta instalação.",
                ),
                parent=self,
            )
            return
        envio = self._envio_atual_pdv()
        if not envio:
            messagebox.showwarning(
                "FRS Logística",
                t("pdv_log_etq_sem_envio", default="Nenhum envio contratado para esta venda."),
                parent=self,
            )
            return
        provider = str(envio.get("provider") or "").strip().lower()
        envio_id_externo = str(envio.get("provider_shipment_id") or "").strip()
        if not envio_id_externo:
            messagebox.showerror(
                "FRS Logística",
                t(
                    "pdv_log_etq_sem_id_externo",
                    default="O envio não possui identificador externo.",
                ),
                parent=self,
            )
            return
        from core.logistica.impressao_etiqueta import (
            baixar_etiqueta,
            caminho_etiqueta_local,
        )

        caminho = caminho_etiqueta_local(provider, envio_id_externo)
        if caminho:
            formato = caminho.rsplit(".", 1)[-1].upper() if "." in caminho else ""
            messagebox.showinfo(
                "FRS Logística",
                t(
                    "pdv_log_etq_cache",
                    default="Etiqueta recuperada do cache local.\nArquivo: {arquivo}",
                ).format(arquivo=caminho, formato=formato),
                parent=self,
            )
            return
        tracking_url = str(
            envio.get("label_url") or envio.get("tracking_url") or ""
        ).strip()
        if not tracking_url:
            messagebox.showerror(
                "FRS Logística",
                t(
                    "pdv_log_etq_indisponivel",
                    default="A etiqueta deste envio está indisponível.",
                ),
                parent=self,
            )
            return
        try:
            arquivo = baixar_etiqueta(
                tracking_url,
                provider,
                envio_id_externo,
            )
        except Exception as exc:
            messagebox.showerror(
                "FRS Logística",
                t(
                    "pdv_log_etq_falha_download",
                    default="Falha ao baixar a etiqueta existente: {erro}",
                ).format(erro=exc),
                parent=self,
            )
            return
        try:
            from core.logistica.repository import atualizar_envio

            atualizar_envio(
                int(envio["id"]),
                {"status_envio": "ETIQUETA_GERADA"},
            )
        except Exception:
            pass
        messagebox.showinfo(
            "FRS Logística",
            t(
                "pdv_log_etq_baixada",
                default="Etiqueta recuperada e salva em cache local.\nArquivo: {arquivo}",
            ).format(
                arquivo=arquivo["caminho"], formato=str(arquivo.get("formato") or "").upper()
            ),
            parent=self,
        )


    def _acao_rastrear_pdv(self) -> None:
        """Consulta o rastreamento do envio da venda PDV e exibe status."""
        envio = self._envio_atual_pdv()
        if not envio:
            messagebox.showwarning(
                "FRS Logística",
                "Nenhum envio contratado para esta venda.",
                parent=self,
            )
            return
        from core.logistica.frete import rastrear_envio

        consulta = {
            "provider": str(envio.get("provider") or ""),
            "provider_shipment_id": str(envio.get("provider_shipment_id") or ""),
            "status_envio": str(envio.get("status_envio") or ""),
            "codigo_rastreio": str(envio.get("codigo_rastreio") or ""),
        }
        if not consulta["provider_shipment_id"]:
            messagebox.showerror(
                "FRS Logística",
                "O envio não possui identificador externo para rastreamento.",
                parent=self,
            )
            return
        try:
            resultado = rastrear_envio(consulta)
        except Exception as exc:
            messagebox.showerror(
                "FRS Logística",
                f"Falha ao consultar rastreamento: {exc}",
                parent=self,
            )
            return
        status = str(resultado.get("status") or envio.get("status_envio") or "")
        codigo = str(
            resultado.get("codigo_rastreio") or envio.get("codigo_rastreio") or ""
        )
        tracking_url = str(
            resultado.get("tracking_url") or envio.get("tracking_url") or ""
        )
        from core.logistica.repository import atualizar_status_envio

        try:
            atualizar_status_envio(
                int(envio["id"]),
                status or envio.get("status_envio") or "CONTRATADO",
                codigo_rastreio=codigo or "",
                tracking_url=tracking_url or "",
            )
        except Exception:
            pass
        linhas = [
            f"Status: {status or '—'}",
            f"Código de rastreio: {codigo or '—'}",
        ]
        if tracking_url:
            linhas.append(f"URL de rastreio: {tracking_url}")
        messagebox.showinfo(
            "FRS Logística", "\n".join(linhas), parent=self
        )

    def _acao_imprimir_etiqueta_pdv(self) -> None:
        """Imprime a etiqueta em cache local do envio da venda PDV."""
        envio = self._envio_atual_pdv()
        if not envio:
            messagebox.showwarning(
                "FRS Logística",
                "Nenhum envio contratado para esta venda.",
                parent=self,
            )
            return
        provider = str(envio.get("provider") or "")
        envio_id_externo = str(envio.get("provider_shipment_id") or "")
        if not envio_id_externo:
            messagebox.showerror(
                "FRS Logística",
                "O envio não possui identificador externo.",
                parent=self,
            )
            return
        from core.logistica.impressao_etiqueta import (
            caminho_etiqueta_local,
            baixar_etiqueta,
            visualizar_etiqueta,
            imprimir_etiqueta,
        )

        caminho = caminho_etiqueta_local(provider, envio_id_externo)
        if not caminho:
            tracking_url = str(
                envio.get("label_url") or envio.get("tracking_url") or ""
            ).strip()
            if not tracking_url:
                messagebox.showwarning(
                    "FRS Logística",
                    "Nenhuma etiqueta em cache. Gere a etiqueta primeiro.",
                    parent=self,
                )
                return
            try:
                arquivo = baixar_etiqueta(
                    tracking_url, provider, envio_id_externo
                )
                caminho = arquivo["caminho"]
            except Exception as exc:
                messagebox.showerror(
                    "FRS Logística",
                    f"Falha ao baixar etiqueta para impressão: {exc}",
                    parent=self,
                )
                return
        try:
            visualizar_etiqueta(caminho)
            imprimir_etiqueta(caminho)
            messagebox.showinfo(
                "FRS Logística",
                f"Etiqueta enviada para impressão: {caminho}",
                parent=self,
            )
        except Exception as exc:
            messagebox.showerror(
                "FRS Logística",
                f"Falha ao imprimir etiqueta: {exc}",
                parent=self,
            )

    def _estado_frete_pdv_recuperado(self):
        from core.logistica.pdv_integration import (
            obter_estado_logistica_pdv,
            reivindicar_rascunho_pdv_para_recuperacao,
            reivindicar_rascunho_persistente,
        )

        draft_atual = str(getattr(self, "_operacao_venda_id", "") or "")
        if str(getattr(self, "_frete_operation_id", "") or "") and draft_atual:
            claim = reivindicar_rascunho_persistente(
                draft_atual, self._frete_claim_owner
            )
            draft = draft_atual
        else:
            claim = reivindicar_rascunho_pdv_para_recuperacao(
                self._frete_claim_owner
            )
            draft = str((claim or {}).get("draft_operation_id") or "")
        if claim:
            self._frete_claim_token = str(claim.get("owner_token") or "")
            self._frete_claim_version = int(
                claim.get("fencing_version") or 0
            )
        return obter_estado_logistica_pdv(draft) if draft else None

    def _conciliar_frete_pdv_pendente(self, estado):
        from core.logistica.pdv_integration import (
            conciliar_contratacao_pdv,
        )

        operation_id = str(estado.get("operation_id") or "")
        if not operation_id:
            return False
        confirmado = messagebox.askyesno(
            "FRS Logística",
            (
                "Existe uma contratação logística do PDV pendente ou incerta. "
                "Não será criada nova etiqueta. Deseja conciliar a identificação "
                "confirmada no painel do provedor?"
            ),
            parent=self,
        )
        if not confirmado:
            return False
        provider_id = simpledialog.askstring(
            "Conciliar frete do PDV",
            "Identificador externo confirmado no painel do provedor:",
            parent=self,
        )
        if not str(provider_id or "").strip():
            return False
        justificativa = simpledialog.askstring(
            "Conciliar frete do PDV",
            "Justificativa da conciliação:",
            parent=self,
        )
        if not str(justificativa or "").strip():
            messagebox.showwarning(
                "FRS Logística",
                "Informe uma justificativa para conciliar a operação.",
                parent=self,
            )
            return False
        usuario = str(
            getattr(
                getattr(self, "master", None),
                "usuario",
                getattr(self, "usuario", ""),
            )
            or ""
        ).strip()
        if not usuario:
            usuario = simpledialog.askstring(
                "Conciliar frete do PDV",
                "Usuário responsável pela confirmação:",
                parent=self,
            )
        if not str(usuario or "").strip():
            return False
        role = str(
            getattr(
                getattr(self, "master", None),
                "role",
                getattr(self, "role", ""),
            )
            or ""
        ).strip().upper()
        try:
            resultado = conciliar_contratacao_pdv(
                operation_id,
                str(provider_id),
                role,
                confirmado_por=str(usuario),
                justificativa=str(justificativa),
                claim_token=self._frete_claim_token,
                claim_fencing_version=self._frete_claim_version,
            )
        except Exception as exc:
            messagebox.showerror(
                "FRS Logística",
                f"Não foi possível conciliar a operação: {exc}",
                parent=self,
            )
            return False
        payload = dict(estado.get("payload") or {})
        self._frete_operation_id = operation_id
        self._frete_contexto = dict(payload.get("draft_context") or {})
        self._frete_cliente = dict(payload.get("cliente_venda") or {})
        self._frete_destinatario = dict(payload.get("destinatario") or {})
        self._frete_context_hash = str(
            estado.get("operacao", {}).get("draft_context_hash")
            or payload.get("draft_context_hash")
            or ""
        )
        self._frete_envio_id = int(resultado["envio_id"])
        cotacao = dict(payload.get("cotacao") or {})
        valor = float(resultado.get("valor_cobrado_cliente") or 0)
        self._frete_cotacao = {**cotacao, "valor_cobrado_cliente": valor}
        self._frete_modalidade = "TRANSPORTADORA"
        self._frete_cobrado = valor
        self.ent_frete.delete(0, "end")
        self.ent_frete.insert(0, f"{valor:.2f}")
        if hasattr(self, "_atualizar_indicador_frete"):
            self._atualizar_indicador_frete()
        self._atualizar_resumo()
        messagebox.showinfo(
            "FRS Logística",
            "Frete conciliado sem nova contratação. "
            "Finalize a venda para concluir o vínculo.",
            parent=self,
        )
        return True

    def _snapshot_rascunho_pdv(self):
        return {
            "draft_operation_id": str(self._operacao_venda_id),
            "items": [dict(item) for item in self._carrinho],
            "payments": [dict(item) for item in self._pagamentos],
            "orcamento_vinculado": dict(self._orcamento_vinculado or {}),
            "cliente_frete": dict(
                getattr(self, "_frete_cliente", None) or {}
            ),
            "destinatario_frete": dict(
                getattr(self, "_frete_destinatario", None) or {}
            ),
            "metodo_pagamento": str(self._metodo_pagamento or "DINHEIRO"),
            "desconto": str(self.ent_desconto.get() or "0")
            if hasattr(self, "ent_desconto")
            else "0",
        }

    def _rotulo_cliente_destinatario_frete(self):
        cliente = dict(getattr(self, "_frete_cliente", None) or {})
        destinatario = dict(getattr(self, "_frete_destinatario", None) or {})
        comprador = str(cliente.get("nome") or "").strip()
        destinatario_nome = str(
            destinatario.get("nome") or destinatario.get("name") or ""
        ).strip()
        partes = []
        if comprador:
            partes.append(f"Cliente da venda: {comprador}")
        if destinatario_nome:
            partes.append(f"Destinatário: {destinatario_nome}")
        return " | ".join(partes) or "Selecione o cliente e confirme o destinatário."

    def _destinatario_de_cliente_pdv(self, cliente):
        dados = dict(cliente or {})
        return {
            "cliente_id": int(dados.get("id") or 0) or None,
            "nome": str(dados.get("nome") or "").strip(),
            "telefone": str(dados.get("telefone") or "").strip(),
            "cpf_cnpj": str(dados.get("cpf_cnpj") or "").strip(),
            "email": str(dados.get("email") or "").strip(),
            "cep": str(dados.get("cep") or "").strip(),
            "rua": str(dados.get("rua") or "").strip(),
            "numero": str(dados.get("numero") or "").strip(),
            "complemento": str(dados.get("complemento") or "").strip(),
            "bairro": str(dados.get("bairro") or "").strip(),
            "cidade": str(dados.get("cidade") or "").strip(),
            "estado": str(dados.get("estado") or "").strip(),
        }

    def _abrir_cliente_frete_pdv(self, parent, label, ent_destino):
        from clientes import JanelaListaClientes

        def selecionado(cliente):
            if not isinstance(cliente, dict) or not cliente.get("id"):
                return
            dados = dict(cliente)
            self._frete_cliente = dados
            self._frete_destinatario = self._destinatario_de_cliente_pdv(
                dados
            )
            anterior = dict(getattr(self, "_orcamento_vinculado", None) or {})
            self._orcamento_vinculado = {
                **anterior,
                "cliente_id": int(dados["id"]),
                "cliente": str(dados.get("nome") or ""),
                "cliente_telefone": str(dados.get("telefone") or ""),
                "cliente_endereco": self._formatar_endereco_destinatario(
                    self._frete_destinatario
                ),
            }
            ent_destino.delete(0, "end")
            ent_destino.insert(
                0, str(self._frete_destinatario.get("cep") or "")
            )
            label.configure(text=self._rotulo_cliente_destinatario_frete())

        JanelaListaClientes(
            parent,
            on_cliente_escolhido=selecionado,
            modo_pdv_logistica=True,
        )

    def _editar_destinatario_frete_pdv(self, parent, label, ent_destino):
        cliente = dict(
            getattr(self, "_frete_destinatario", None)
            or getattr(self, "_frete_cliente", None)
            or {}
        )
        win = ctk.CTkToplevel(parent)
        win.title("Destinatário do frete")
        win.geometry("560x560")
        win.grab_set()
        campos = ctk.CTkFrame(win)
        campos.pack(fill="both", expand=True, padx=12, pady=12)
        nomes = (
            ("nome", "Nome"),
            ("telefone", "Telefone"),
            ("cpf_cnpj", "CPF/CNPJ"),
            ("email", "E-mail"),
            ("cep", "CEP"),
            ("rua", "Rua"),
            ("numero", "Número"),
            ("complemento", "Complemento"),
            ("bairro", "Bairro"),
            ("cidade", "Cidade"),
            ("estado", "UF"),
        )
        entradas = {}
        for indice, (chave, rotulo) in enumerate(nomes):
            ctk.CTkLabel(campos, text=rotulo, anchor="w").grid(
                row=indice, column=0, padx=8, pady=4, sticky="w"
            )
            entrada = ctk.CTkEntry(campos, width=360)
            entrada.grid(
                row=indice, column=1, padx=8, pady=4, sticky="ew"
            )
            entrada.insert(0, str(cliente.get(chave) or ""))
            entradas[chave] = entrada

        def salvar_destinatario():
            dados = {
                chave: str(entrada.get() or "").strip()
                for chave, entrada in entradas.items()
            }
            dados["cliente_id"] = cliente.get("cliente_id") or cliente.get("id")
            from core.logistica.pdv_integration import (
                validar_destinatario_pdv,
            )

            pendentes = validar_destinatario_pdv(dados)
            if pendentes:
                messagebox.showwarning(
                    "Destinatário",
                    "Complete antes de contratar: " + ", ".join(pendentes),
                    parent=win,
                )
                return
            self._frete_destinatario = dados
            ent_destino.delete(0, "end")
            ent_destino.insert(0, dados["cep"])
            label.configure(text=self._rotulo_cliente_destinatario_frete())
            win.destroy()

        botoes = ctk.CTkFrame(win, fg_color="transparent")
        botoes.pack(fill="x", padx=12, pady=(0, 12))
        ctk.CTkButton(
            botoes,
            text="USAR DESTINATÁRIO",
            fg_color="#2980b9",
            command=salvar_destinatario,
        ).pack(side="left")
        ctk.CTkButton(
            botoes,
            text="CANCELAR",
            fg_color="#7f8c8d",
            command=win.destroy,
        ).pack(side="right")

    def _formatar_endereco_destinatario(self, destinatario):
        dados = dict(destinatario or {})
        partes = [
            str(dados.get("rua") or "").strip(),
            str(dados.get("numero") or "").strip(),
            str(dados.get("complemento") or "").strip(),
            str(dados.get("bairro") or "").strip(),
            str(dados.get("cidade") or "").strip(),
            str(dados.get("estado") or "").strip(),
            str(dados.get("cep") or "").strip(),
        ]
        return ", ".join(parte for parte in partes if parte)

    def _validar_desconto(self):
        texto = (self.ent_desconto.get() or "").strip()
        if not texto:
            return
        texto = texto.replace(".", "").replace(",", ".") if "," in texto else texto
        try:
            valor = Decimal(texto)
        except InvalidOperation as exc:
            raise ValueError("Informe um desconto numérico válido.") from exc
        if not valor.is_finite() or valor < 0 or valor > _valor_monetario(self._total_itens()):
            raise ValueError("O desconto deve estar entre zero e o subtotal.")

    def _tab_na_busca(self, _event=None):
        self._invalidar_busca_direta()
        self._abrir_busca_estoque()
        return "break"

    def _invalidar_busca_direta(self, _event=None):
        if _event is not None and self._busca_direta_pendente is not None:
            if (self.ent_busca.get() or "").strip() == self._busca_direta_pendente[0]:
                return
        self._busca_direta_pendente = None

    def _enter_na_busca(self, _event=None):
        termo = (self.ent_busca.get() or "").strip()
        if not termo:
            return "break"
        qtd = int(_to_float(self.ent_qtd.get() or 1) or 1)
        if qtd <= 0:
            qtd = 1
        if self._busca_direta_pendente == (termo, qtd):
            return "break"
        self._busca_direta_pendente = (termo, qtd)

        def consultar():
            try:
                row = self._buscar_produto_por_termo(termo)
                self._fila_busca_direta.put((termo, row, None))
            except Exception as exc:
                self._fila_busca_direta.put((termo, None, exc))

        if termo not in self._buscas_diretas_ativas:
            self._buscas_diretas_ativas.add(termo)
            threading.Thread(target=consultar, daemon=True).start()
        if not self._busca_direta_polling:
            self._busca_direta_polling = True
            self._agendar_pdv(40, self._processar_busca_direta)
        return "break"

    def _processar_busca_direta(self):
        if not self.winfo_exists():
            return
        try:
            while True:
                termo, row, erro = self._fila_busca_direta.get_nowait()
                self._buscas_diretas_ativas.discard(termo)
                pendente = self._busca_direta_pendente
                if pendente is None or pendente[0] != termo:
                    continue
                qtd = pendente[1]
                self._busca_direta_pendente = None
                if termo != (self.ent_busca.get() or "").strip() or qtd != int(_to_float(self.ent_qtd.get() or 1) or 1):
                    continue
                if erro:
                    messagebox.showerror("PDV", f"Falha ao pesquisar produto: {erro}", parent=self)
                elif not row:
                    messagebox.showwarning("PDV", f"Produto nao encontrado: {termo}", parent=self)
                elif self._adicionar_item_no_carrinho(row=row, qtd=qtd):
                    self._preparar_proximo_item()
        except queue.Empty:
            pass
        if self._buscas_diretas_ativas:
            self._agendar_pdv(40, self._processar_busca_direta)
        else:
            self._busca_direta_polling = False

    def _buscar_produto_por_termo(self, termo):
        termo = (termo or "").strip()
        if not termo:
            return None

        campo_barra = "codigo_barras" if "codigo_barras" in self._produto_cols else None
        with get_db_connection() as conn:
            cur = conn.cursor()

            if termo.isdigit():
                cur.execute(
                    """
                    SELECT id, COALESCE(nome,''), COALESCE(preco_venda,0), COALESCE(estoque,0)
                    FROM produtos
                    WHERE id = ?
                    LIMIT 1
                    """,
                    (int(termo),),
                )
                row = cur.fetchone()
                if row:
                    return row

            if campo_barra:
                cur.execute(
                    f"""
                    SELECT id, COALESCE(nome,''), COALESCE(preco_venda,0), COALESCE(estoque,0)
                    FROM produtos
                    WHERE COALESCE({campo_barra}, '') = ?
                    LIMIT 1
                    """,
                    (termo,),
                )
                row = cur.fetchone()
                if row:
                    return row

            cur.execute(
                """
                SELECT id, COALESCE(nome,''), COALESCE(preco_venda,0), COALESCE(estoque,0)
                FROM produtos
                WHERE UPPER(COALESCE(nome,'')) = UPPER(?)
                LIMIT 1
                """,
                (termo,),
            )
            row = cur.fetchone()
            if row:
                return row

            cur.execute(
                """
                SELECT id, COALESCE(nome,''), COALESCE(preco_venda,0), COALESCE(estoque,0)
                FROM produtos
                WHERE UPPER(COALESCE(nome,'')) LIKE UPPER(?)
                ORDER BY nome ASC
                LIMIT 1
                """,
                (f"{termo}%",),
            )
            row = cur.fetchone()
            if row:
                return row

            cur.execute(
                """
                SELECT id, COALESCE(nome,''), COALESCE(preco_venda,0), COALESCE(estoque,0)
                FROM produtos
                WHERE UPPER(COALESCE(nome,'')) LIKE UPPER(?)
                ORDER BY nome ASC
                LIMIT 1
                """,
                (f"%{termo}%",),
            )
            return cur.fetchone()

    def _adicionar_item_no_carrinho(self, row, qtd):
        produto_id = int(row[0])
        nome = str(row[1])
        preco = _to_float(row[2])
        estoque = int(float(row[3] or 0))
        qtd = int(qtd or 1)
        if qtd <= 0:
            qtd = 1

        item_existente = next((i for i in self._carrinho if i["produto_id"] == produto_id), None)
        qtd_total = qtd + (item_existente["quantidade"] if item_existente else 0)
        if qtd_total > estoque:
            messagebox.showwarning("PDV", f"Estoque insuficiente para {nome}. Disponivel: {estoque}", parent=self)
            return False

        if item_existente:
            item_existente["quantidade"] += qtd
            item_existente["total_item"] = float(_valor_monetario(item_existente["quantidade"] * item_existente["preco_unitario"]))
        else:
            self._carrinho.append(
                {
                    "produto_id": produto_id,
                    "nome_produto": nome,
                    "quantidade": qtd,
                    "preco_unitario": preco,
                    "total_item": float(_valor_monetario(Decimal(qtd) * Decimal(str(preco)))),
                }
            )
        self._renderizar_carrinho()
        return True

    def _adicionar_produto_por_termo(self, termo, qtd):
        row = self._buscar_produto_por_termo(termo)
        if not row:
            messagebox.showwarning("PDV", f"Produto nao encontrado: {termo}", parent=self)
            return False
        return self._adicionar_item_no_carrinho(row=row, qtd=qtd)

    def _abrir_busca_estoque(self):
        win = ctk.CTkToplevel(self)
        win.title("Busca de Estoque")
        win.geometry("760x520")
        win.grab_set()
        win.focus_force()

        ctk.CTkLabel(win, text=t("ui_buscar_produto"), font=("Arial", 12, "bold")).pack(anchor="w", padx=12, pady=(12, 4))
        ent_filtro = ctk.CTkEntry(
            win,
            placeholder_text=t("ui_digite_para_filtrar"),
            height=32,
            fg_color="#1e293b",
            border_color="#f8fafc",
            border_width=1,
        )
        ent_filtro.pack(fill="x", padx=12, pady=(0, 8))

        tree = ttk.Treeview(win, columns=("id", "nome", "preco", "estoque"), show="headings", style="PDV.Treeview")
        tree.heading("id", text=t("col_id"))
        tree.heading("nome", text=t("ui_produto"))
        tree.heading("preco", text=t("ui_preco"))
        tree.heading("estoque", text=t("btn_estoque"))
        tree.column("id", width=60, anchor="center")
        tree.column("nome", width=430)
        tree.column("preco", width=110, anchor="e")
        tree.column("estoque", width=100, anchor="center")
        tree.pack(fill="both", expand=True, padx=12, pady=(0, 12))

        estado = {"geracao": 0, "texto": None, "timer": None, "ativo": False, "pedido": None, "exibida": -1}
        resultados = queue.Queue()
        timers = set()

        def agendar(atraso, callback):
            def executar():
                timers.discard(identificador)
                callback()
            identificador = win.after(atraso, executar)
            timers.add(identificador)
            return identificador

        def cancelar_timers(evento):
            if evento.widget is win:
                for identificador in tuple(timers):
                    win.after_cancel(identificador)
                timers.clear()

        win.bind("<Destroy>", cancelar_timers, add="+")
        aviso = ctk.CTkLabel(win, text="Pesquisando...", text_color="#cbd5e1")
        aviso.pack(anchor="w", padx=12)

        def iniciar_consulta():
            estado["timer"] = None
            if estado["ativo"] or estado["pedido"] is None:
                return
            geracao, termo = estado["pedido"]
            estado["pedido"] = None
            estado["ativo"] = True
            tem_barras = "codigo_barras" in self._produto_cols

            def consultar():
                try:
                    with get_db_connection() as conn:
                        cur = conn.cursor()
                        filtros = "UPPER(COALESCE(nome,'')) LIKE UPPER(?) OR CAST(id AS TEXT) LIKE ?"
                        params = [f"%{termo}%", f"{termo}%"]
                        if tem_barras:
                            filtros += " OR COALESCE(codigo_barras,'') LIKE ?"
                            params.append(f"%{termo}%")
                        cur.execute(
                            "SELECT id, COALESCE(nome,''), COALESCE(preco_venda,0), COALESCE(estoque,0) "
                            f"FROM produtos WHERE {filtros} ORDER BY nome ASC LIMIT 400", params,
                        )
                        linhas = cur.fetchall()
                    resultados.put((geracao, linhas, None))
                except Exception as exc:
                    resultados.put((geracao, None, exc))

            threading.Thread(target=consultar, daemon=True).start()

        def exibir_lote(geracao, linhas, inicio=0):
            if geracao != estado["geracao"]:
                return
            for row in linhas[inicio:inicio + 40]:
                tree.insert("", "end", values=(row[0], row[1], f"{float(row[2]):.2f}", int(row[3] or 0)))
            if inicio + 40 < len(linhas):
                agendar(1, lambda: exibir_lote(geracao, linhas, inicio + 40))
            else:
                estado["exibida"] = geracao
                aviso.configure(text=f"{len(linhas)} produto(s) encontrado(s).")
                itens = tree.get_children()
                if itens:
                    tree.selection_set(itens[0])
                    tree.focus(itens[0])

        def processar_resultados():
            if not win.winfo_exists():
                return
            try:
                while True:
                    geracao, linhas, erro = resultados.get_nowait()
                    estado["ativo"] = False
                    if geracao == estado["geracao"]:
                        if erro:
                            aviso.configure(text=f"Falha ao pesquisar produtos: {erro}")
                        else:
                            exibir_lote(geracao, linhas)
                    if estado["pedido"] is not None and estado["timer"] is None:
                        iniciar_consulta()
            except queue.Empty:
                pass
            agendar(40, processar_resultados)

        def agendar_consulta(_event=None, imediato=False):
            termo = (ent_filtro.get() or "").strip()
            if termo == estado["texto"]:
                return
            estado["texto"] = termo
            estado["geracao"] += 1
            estado["exibida"] = -1
            estado["pedido"] = (estado["geracao"], termo)
            if estado["timer"] is not None:
                win.after_cancel(estado["timer"])
                timers.discard(estado["timer"])
            tree.delete(*tree.get_children())
            aviso.configure(text="Pesquisando...")
            estado["timer"] = agendar(0 if imediato else 250, iniciar_consulta)

        def confirmar_selecao(_event=None):
            if estado["exibida"] != estado["geracao"]:
                return "break"
            sel = tree.selection()
            if not sel:
                return "break"
            valores = tree.item(sel[0], "values")
            if not valores:
                return "break"
            row = (int(valores[0]), str(valores[1]), _to_float(valores[2]), int(float(valores[3] or 0)))
            # Quantidade atual informada no PDV (padrao 1) e aplicada ao produto.
            qtd = int(_to_float(self.ent_qtd.get() or 1) or 1)
            if qtd <= 0:
                qtd = 1
            # Integra o produto DIRETAMENTE ao carrinho principal do PDV:
            # _adicionar_item_no_carrinho insere a linha no tree_carrinho e
            # chama _renderizar_carrinho -> _atualizar_resumo (recalcula totais).
            if self._adicionar_item_no_carrinho(row=row, qtd=qtd):
                win.destroy()
                self._preparar_proximo_item()
            return "break"

        ent_filtro.bind("<KeyRelease>", agendar_consulta)
        ent_filtro.bind("<Return>", confirmar_selecao)
        tree.bind("<Double-1>", confirmar_selecao)
        tree.bind("<Return>", confirmar_selecao)

        # Rodapé com botão de confirmação explícito (fluxo via mouse).
        rodape = ctk.CTkFrame(win, fg_color="transparent")
        rodape.pack(fill="x", padx=12, pady=(0, 12))
        ctk.CTkLabel(
            rodape,
            text=t("ui_duplo_clique_enter_ou_bot_o_para_adicionar_ao_carrinho"),
            font=("Arial", 10),
            text_color="#94a3b8",
        ).pack(side="left")
        ctk.CTkButton(
            rodape,
            text=t("ui_fechar_1"),
            width=110,
            height=34,
            fg_color="#374151",
            hover_color="#4b5563",
            command=win.destroy,
        ).pack(side="right", padx=(0, 8))
        ctk.CTkButton(
            rodape,
            text=t("ui_adicionar_ao_carrinho"),
            width=200,
            height=34,
            fg_color="#16a34a",
            hover_color="#15803d",
            command=lambda: confirmar_selecao(),
        ).pack(side="right")

        termo_inicial = (self.ent_busca.get() or "").strip()
        if termo_inicial:
            ent_filtro.insert(0, termo_inicial)
        agendar_consulta(imediato=True)
        agendar(40, processar_resultados)
        ent_filtro.focus_force()

    def _coletar_orcamentos_para_pdv(self, termo=""):
        termo_like = f"%{str(termo or '').strip()}%"
        with get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT
                    COALESCE(id, 0),
                    COALESCE(cliente, ''),
                    COALESCE(equipamento, ''),
                    COALESCE(valor_total, 0),
                    UPPER(COALESCE(status, '')),
                    COALESCE(data, ''),
                    COALESCE(itens_detalhes, ''),
                    COALESCE(dados_adicionais, '')
                FROM orcamentos_aguardo
                WHERE (
                    UPPER(COALESCE(cliente, '')) LIKE UPPER(?)
                    OR UPPER(COALESCE(equipamento, '')) LIKE UPPER(?)
                    OR CAST(COALESCE(id, 0) AS TEXT) LIKE ?
                )
                AND UPPER(COALESCE(status, '')) <> 'REPROVADO'
                ORDER BY id DESC
                LIMIT 300
                """,
                (termo_like, termo_like, termo_like),
            )
            return cur.fetchall() or []

    def _proximo_numero_solicitacao_oficina(self):
        try:
            import tela_os

            return int(tela_os.obter_proximo_numero_orcamento_oficial())
        except Exception:
            return 501

    def _abrir_modal_solicitacao_oficina(self):
        win = ctk.CTkToplevel(self)
        win.title("Solicitação para Oficina")
        win.geometry("1220x700")
        win.minsize(1100, 620)
        win.grab_set()
        win.focus_force()

        numero_preview = self._proximo_numero_solicitacao_oficina()

        itens_solicitacao = []

        cabecalho = ctk.CTkFrame(win, fg_color="#0f172a", corner_radius=10)
        cabecalho.pack(fill="x", padx=14, pady=(14, 8))

        ctk.CTkLabel(
            cabecalho,
            text=f"ORÇAMENTO N°: {numero_preview}",
            font=("Arial", 28, "bold"),
            text_color="#f97316",
        ).pack(anchor="w", padx=16, pady=(14, 0))
        ctk.CTkLabel(
            cabecalho,
            text=t("ui_registro_r_pido_cliente_equipamentos_or_amento_por_item_quan_1"),
            font=("Arial", 12),
            text_color="#94a3b8",
        ).pack(anchor="w", padx=16, pady=(2, 12))

        grid = ctk.CTkFrame(cabecalho, fg_color="transparent")
        grid.pack(fill="x", padx=16, pady=(0, 14))
        grid.grid_columnconfigure(0, weight=3)
        grid.grid_columnconfigure(1, weight=1)
        grid.grid_columnconfigure(2, weight=3)
        grid.grid_columnconfigure(3, weight=5)

        ctk.CTkLabel(grid, text=t("ui_cliente_1"), font=("Arial", 11, "bold")).grid(row=0, column=0, sticky="w", pady=(0, 4))
        ctk.CTkLabel(grid, text=t("ui_busca"), font=("Arial", 11, "bold")).grid(row=0, column=1, sticky="w", padx=(10, 0), pady=(0, 4))
        ctk.CTkLabel(grid, text=t("ui_telefone_whatsapp"), font=("Arial", 11, "bold")).grid(row=0, column=2, columnspan=2, sticky="w", padx=(10, 0), pady=(0, 4))

        ent_cliente = ctk.CTkEntry(grid, placeholder_text=t("ui_nome_do_cliente"), height=34)
        ent_cliente.grid(row=1, column=0, sticky="ew", padx=(0, 0), pady=(0, 12))

        cliente_selecionado = {"id": None}

        ctk.CTkButton(
            grid,
            text="🔍",
            width=60,
            height=34,
            fg_color="#2563eb",
            hover_color="#1d4ed8",
            command=lambda: self._abrir_busca_cliente_solicitacao(ent_cliente, ent_telefone, cliente_selecionado, win),
        ).grid(row=1, column=1, sticky="ew", padx=(10, 0), pady=(0, 12))

        ent_telefone = ctk.CTkEntry(grid, placeholder_text=t("ui_telefone_whatsapp"), height=34)
        ent_telefone.grid(row=1, column=2, columnspan=2, sticky="ew", padx=(10, 0), pady=(0, 12))

        ctk.CTkLabel(grid, text=t("ui_modelo_equipamento"), font=("Arial", 11, "bold")).grid(row=2, column=0, sticky="w", pady=(0, 4))
        ctk.CTkLabel(grid, text=t("ui_defeito_relatado"), font=("Arial", 11, "bold")).grid(row=2, column=1, columnspan=3, sticky="w", padx=(10, 0), pady=(0, 4))

        ent_equipamento = ctk.CTkEntry(grid, placeholder_text=t("ui_modelo_equipamento"), height=34)
        ent_equipamento.grid(row=3, column=0, sticky="ew", pady=(0, 0))

        ent_defeito = ctk.CTkEntry(grid, placeholder_text=t("ui_defeito_relatado"), height=34)
        ent_defeito.grid(row=3, column=1, columnspan=3, sticky="ew", padx=(10, 0), pady=(0, 0))

        ent_cliente.bind("<KeyRelease>", lambda _e: cliente_selecionado.update({"id": None}))
        ent_telefone.bind("<KeyRelease>", lambda _e: cliente_selecionado.update({"id": None}))

        bloco_itens = ctk.CTkFrame(win, fg_color="#0f172a", corner_radius=10)
        bloco_itens.pack(fill="both", expand=True, padx=14, pady=(0, 14))

        ctk.CTkLabel(
            bloco_itens,
            text=t("ui_itens_da_o_s_envelope_do_cliente"),
            font=("Arial", 14, "bold"),
        ).pack(anchor="w", padx=16, pady=(12, 8))

        barra_acoes = ctk.CTkFrame(bloco_itens, fg_color="transparent")
        barra_acoes.pack(fill="x", padx=16, pady=(0, 8))
        barra_acoes.grid_columnconfigure(0, weight=0)
        barra_acoes.grid_columnconfigure(1, weight=0)
        barra_acoes.grid_columnconfigure(2, weight=1)
        barra_acoes.grid_columnconfigure(3, weight=0)
        barra_acoes.grid_columnconfigure(4, weight=0)

        tree = ttk.Treeview(
            bloco_itens,
            columns=("idx", "equipamento", "defeito", "subtotal", "status"),
            show="headings",
            style="PDV.Treeview",
            height=9,
        )
        tree.heading("idx", text="#")
        tree.heading("equipamento", text=t("ui_equipamento"))
        tree.heading("defeito", text=t("ui_defeito"))
        tree.heading("subtotal", text=t("ui_subtotal"))
        tree.heading("status", text=t("ui_status"))
        tree.column("idx", width=60, anchor="center")
        tree.column("equipamento", width=390)
        tree.column("defeito", width=390)
        tree.column("subtotal", width=130, anchor="e")
        tree.column("status", width=130, anchor="center")
        tree.pack(fill="both", expand=True, padx=16, pady=(0, 14))

        def atualizar_tabela_itens():
            for iid in tree.get_children():
                tree.delete(iid)
            for idx, item in enumerate(itens_solicitacao, start=1):
                tree.insert(
                    "",
                    "end",
                    iid=str(idx - 1),
                    values=(idx, item.get("equipamento", ""), item.get("defeito", ""), "R$ 0,00", "AGUARDANDO"),
                )

        def adicionar_item():
            equipamento = str(ent_equipamento.get() or "").strip().upper()
            defeito = str(ent_defeito.get() or "").strip()
            if not equipamento:
                messagebox.showwarning("PDV", "Informe o modelo/equipamento para adicionar o item.", parent=win)
                return
            itens_solicitacao.append(
                {
                    "equipamento": equipamento,
                    "modelo": "",
                    "defeito": defeito or "A DEFINIR",
                    "itens": [],
                    "prazo": "A DEFINIR",
                    "obs": "Solicitação criada pelo PDV",
                }
            )
            atualizar_tabela_itens()
            ent_equipamento.delete(0, "end")
            ent_defeito.delete(0, "end")
            ent_equipamento.focus_force()

        def remover_item():
            selecao = tree.selection()
            if not selecao:
                foco = tree.focus()
                if foco:
                    selecao = (foco,)
            if not selecao:
                messagebox.showwarning("PDV", "Selecione um item para remover.", parent=win)
                return
            try:
                idx = int(str(selecao[0]))
            except Exception:
                valores = tree.item(selecao[0], "values")
                idx = int(valores[0]) - 1 if valores else -1
            if idx < 0 or idx >= len(itens_solicitacao):
                return
            itens_solicitacao.pop(idx)
            atualizar_tabela_itens()

        def cancelar_solicitacao():
            possui_dados = any(
                [
                    ent_cliente.get().strip(),
                    ent_telefone.get().strip(),
                    ent_equipamento.get().strip(),
                    ent_defeito.get().strip(),
                    bool(itens_solicitacao),
                ]
            )
            if possui_dados and not messagebox.askyesno(
                "Cancelar solicitação",
                "Descartar os dados preenchidos e cancelar esta solicitação?",
                parent=win,
            ):
                return
            # O número exibido é apenas uma prévia local; como não houve commit, ele permanece livre.
            win.destroy()

        def salvar_solicitacao():
            self._salvar_solicitacao_oficina(
                ent_cliente.get(),
                ent_telefone.get(),
                ent_equipamento.get(),
                "",
                ent_defeito.get(),
                win,
                cliente_selecionado.get("id"),
                equipamentos=list(itens_solicitacao),
                numero_solicitacao=numero_preview,
            )

        ctk.CTkButton(
            barra_acoes,
            text=t("ui_adicionar_item"),
            fg_color="#16a34a",
            hover_color="#15803d",
            width=170,
            command=adicionar_item,
        ).grid(row=0, column=0, sticky="w", padx=(0, 8))

        ctk.CTkButton(
            barra_acoes,
            text=t("ui_remover_item_1"),
            fg_color="#ef4444",
            hover_color="#dc2626",
            width=170,
            command=remover_item,
        ).grid(row=0, column=1, sticky="w")

        ctk.CTkButton(
            barra_acoes,
            text=t("ui_salvar_solicita_o"),
            fg_color="#16a34a",
            hover_color="#15803d",
            width=210,
            command=salvar_solicitacao,
        ).grid(row=0, column=3, sticky="e", padx=(8, 8))

        ctk.CTkButton(
            barra_acoes,
            text=t("ui_cancelar_solicita_o"),
            fg_color="#dc2626",
            hover_color="#b91c1c",
            width=220,
            command=cancelar_solicitacao,
        ).grid(row=0, column=4, sticky="e")

        ent_cliente.focus_force()

    def _abrir_busca_cliente_solicitacao(self, ent_cliente, ent_telefone, cliente_selecionado, parent_modal):
        win = ctk.CTkToplevel(self)
        win.title("Buscar Cliente")
        win.geometry("760x460")
        win.grab_set()
        win.focus_force()

        ctk.CTkLabel(win, text=t("ui_buscar_por_nome_ou_telefone"), font=("Arial", 12, "bold")).pack(anchor="w", padx=12, pady=(12, 4))
        ent_filtro = ctk.CTkEntry(
            win,
            placeholder_text=t("ui_digite_nome_ou_telefone"),
            height=32,
            fg_color="#1e293b",
            border_color="#f8fafc",
            border_width=1,
        )
        ent_filtro.pack(fill="x", padx=12, pady=(0, 8))

        tree = ttk.Treeview(win, columns=("id", "nome", "telefone"), show="headings", style="PDV.Treeview")
        tree.heading("id", text=t("col_id"))
        tree.heading("nome", text=t("ui_cliente"))
        tree.heading("telefone", text=t("ui_telefone"))
        tree.column("id", width=70, anchor="center")
        tree.column("nome", width=440)
        tree.column("telefone", width=180, anchor="w")
        tree.pack(fill="both", expand=True, padx=12, pady=(0, 12))

        def carregar_lista():
            termo = (ent_filtro.get() or "").strip()
            termo_up = termo.upper()
            termo_digitos = "".join(ch for ch in termo if ch.isdigit())
            for iid in tree.get_children():
                tree.delete(iid)

            with get_db_connection() as conn:
                cur = conn.cursor()
                cur.execute(
                    """
                    SELECT id, COALESCE(nome,''), COALESCE(telefone,'')
                    FROM clientes
                    WHERE (
                        UPPER(COALESCE(nome,'')) LIKE ?
                        OR REPLACE(REPLACE(REPLACE(REPLACE(COALESCE(telefone,''), '(', ''), ')', ''), '-', ''), ' ', '') LIKE ?
                    )
                    ORDER BY nome ASC
                    LIMIT 500
                    """,
                    (f"%{termo_up}%", f"%{termo_digitos}%" if termo_digitos else "%"),
                )
                for row in cur.fetchall():
                    tree.insert("", "end", values=(row[0], row[1], row[2]))

            itens = tree.get_children()
            if itens:
                tree.selection_set(itens[0])
                tree.focus(itens[0])

        def confirmar(_event=None):
            sel = tree.selection()
            if not sel:
                return "break"
            valores = tree.item(sel[0], "values")
            if not valores:
                return "break"

            cliente_id = int(valores[0])
            nome = str(valores[1] or "").strip().upper()
            telefone = str(valores[2] or "").strip()

            ent_cliente.delete(0, "end")
            ent_cliente.insert(0, nome)
            ent_telefone.delete(0, "end")
            ent_telefone.insert(0, telefone)
            cliente_selecionado["id"] = cliente_id

            win.destroy()
            try:
                parent_modal.focus_force()
            except Exception:
                pass
            return "break"

        ent_filtro.bind("<KeyRelease>", lambda _e: carregar_lista())
        ent_filtro.bind("<Return>", confirmar)
        tree.bind("<Double-1>", confirmar)
        tree.bind("<Return>", confirmar)

        carregar_lista()
        ent_filtro.focus_force()

    def _normalizar_telefone_cliente(self, telefone):
        digitos = "".join(ch for ch in str(telefone or "") if ch.isdigit())
        if len(digitos) == 11:
            return f"({digitos[:2]}) {digitos[2:7]}-{digitos[7:]}"
        if len(digitos) == 10:
            return f"({digitos[:2]}) {digitos[2:6]}-{digitos[6:]}"
        return str(telefone or "").strip()

    def _buscar_ou_criar_cliente_rapido(self, cursor, nome_cliente, telefone):
        nome = str(nome_cliente or "").strip().upper()
        telefone_fmt = self._normalizar_telefone_cliente(telefone)
        telefone_digits = "".join(ch for ch in telefone_fmt if ch.isdigit())

        if telefone_digits:
            cursor.execute(
                """
                SELECT id, COALESCE(nome,''), COALESCE(telefone,''),
                       COALESCE(rua,''), COALESCE(numero,''),
                       COALESCE(bairro,''), COALESCE(cidade,''), COALESCE(estado,'')
                FROM clientes
                WHERE UPPER(COALESCE(nome,'')) = UPPER(?)
                  AND REPLACE(REPLACE(REPLACE(REPLACE(COALESCE(telefone,''), '(', ''), ')', ''), '-', ''), ' ', '') = ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (nome, telefone_digits),
            )
            row = cursor.fetchone()
            if row:
                endereco = " ".join(part for part in [row[3], row[4], row[5], row[6], row[7]] if str(part or "").strip())
                return int(row[0]), str(row[1] or nome).strip().upper(), str(row[2] or telefone_fmt).strip(), endereco.strip(), False

        cursor.execute(
            """
            SELECT id, COALESCE(nome,''), COALESCE(telefone,''),
                   COALESCE(rua,''), COALESCE(numero,''),
                   COALESCE(bairro,''), COALESCE(cidade,''), COALESCE(estado,'')
            FROM clientes
            WHERE UPPER(COALESCE(nome,'')) = UPPER(?)
            ORDER BY id DESC
            LIMIT 1
            """,
            (nome,),
        )
        row = cursor.fetchone()
        if row:
            endereco = " ".join(part for part in [row[3], row[4], row[5], row[6], row[7]] if str(part or "").strip())
            telefone_final = str(row[2] or telefone_fmt).strip()
            if telefone_fmt and not str(row[2] or "").strip():
                cursor.execute("UPDATE clientes SET telefone = ? WHERE id = ?", (telefone_fmt, int(row[0])))
                telefone_final = telefone_fmt
            return int(row[0]), str(row[1] or nome).strip().upper(), telefone_final, endereco.strip(), False

        data_cadastro = datetime.now().strftime("%d/%m/%Y")
        cursor.execute(
            """
            INSERT INTO clientes (nome, telefone, email, cep, rua, numero, bairro, cidade, estado, data_cadastro)
            VALUES (?, ?, '', '', '', '', '', '', '', ?)
            """,
            (nome, telefone_fmt, data_cadastro),
        )
        cliente_id = int(cursor.lastrowid)
        return cliente_id, nome, telefone_fmt, "", True

    def _buscar_cliente_por_id_rapido(self, cursor, cliente_id):
        try:
            cid = int(cliente_id)
        except Exception:
            return None
        if cid <= 0:
            return None

        cursor.execute(
            """
            SELECT id, COALESCE(nome,''), COALESCE(telefone,''),
                   COALESCE(rua,''), COALESCE(numero,''),
                   COALESCE(bairro,''), COALESCE(cidade,''), COALESCE(estado,'')
            FROM clientes
            WHERE id = ?
            LIMIT 1
            """,
            (cid,),
        )
        row = cursor.fetchone()
        if not row:
            return None
        endereco = " ".join(part for part in [row[3], row[4], row[5], row[6], row[7]] if str(part or "").strip())
        return int(row[0]), str(row[1] or "").strip().upper(), str(row[2] or "").strip(), endereco.strip()

    def _salvar_solicitacao_oficina(self, nome_cliente, telefone, nome_equipamento, modelo, defeito, janela_modal=None, cliente_id_preferido=None, equipamentos=None, numero_solicitacao=None):
        cliente = str(nome_cliente or "").strip().upper() or "CLIENTE NÃO INFORMADO"
        telefone_txt = str(telefone or "").strip()
        equipamento = str(nome_equipamento or "").strip().upper()
        modelo_txt = str(modelo or "").strip().upper()
        defeito_txt = str(defeito or "").strip()

        equipamentos_limpos = []
        for item in list(equipamentos or []):
            if not isinstance(item, dict):
                continue
            nome_eq = str(item.get("equipamento") or "").strip().upper()
            if not nome_eq:
                continue
            equipamentos_limpos.append(
                {
                    "equipamento": nome_eq,
                    "modelo": str(item.get("modelo") or "").strip().upper(),
                    "defeito": str(item.get("defeito") or "").strip() or "A DEFINIR",
                    "itens": list(item.get("itens") or []),
                    "prazo": str(item.get("prazo") or "A DEFINIR"),
                    "obs": str(item.get("obs") or "Solicitação criada pelo PDV"),
                }
            )

        if not equipamentos_limpos:
            equipamentos_limpos.append(
                {
                    "equipamento": equipamento or "EQUIPAMENTO NÃO INFORMADO",
                    "modelo": modelo_txt,
                    "defeito": defeito_txt or "A DEFINIR",
                    "itens": [],
                    "prazo": "A DEFINIR",
                    "obs": "Solicitação criada pelo PDV",
                }
            )

        primeiro_item = equipamentos_limpos[0]
        equipamento_exibicao = primeiro_item.get("equipamento", "")
        if primeiro_item.get("modelo"):
            equipamento_exibicao = f"{equipamento_exibicao} | {primeiro_item['modelo']}"
        defeito_final = primeiro_item.get("defeito", "A DEFINIR")

        data_atual = datetime.now().strftime("%d/%m/%Y")
        os_id_desejado = int(numero_solicitacao or 0)

        try:
            import tela_os

            if os_id_desejado <= 0:
                os_id_desejado = int(tela_os.obter_proximo_numero_orcamento_oficial())

            with get_db_connection() as conn:
                cur = conn.cursor()
                cur.execute("SELECT COALESCE(MAX(id), 0) FROM orcamentos_aguardo")
                ultimo_id_real = int((cur.fetchone() or [0])[0] or 0)
                os_id_desejado = max(os_id_desejado, ultimo_id_real + 1, 501)

                cliente_vinculado = self._buscar_cliente_por_id_rapido(cur, cliente_id_preferido)
                if cliente_vinculado:
                    cliente_id, cliente_final, telefone_existente, endereco_final = cliente_vinculado
                    telefone_final = telefone_existente or self._normalizar_telefone_cliente(telefone_txt)
                    if telefone_txt and not telefone_existente:
                        cur.execute("UPDATE clientes SET telefone = ? WHERE id = ?", (telefone_final, cliente_id))
                else:
                    cliente_id, cliente_final, telefone_final, endereco_final, _foi_criado = self._buscar_ou_criar_cliente_rapido(
                        cur,
                        cliente,
                        telefone_txt,
                    )

                conn.commit()

                for eq in equipamentos_limpos:
                    eq["cliente_id"] = cliente_id
                    eq["cliente_telefone"] = telefone_final
                    eq["cliente_endereco"] = endereco_final
                    eq["origem"] = "PDV"

            tela_os.salvar_os_completa(
                os_id_desejado,
                cliente_final,
                telefone_final,
                endereco_final,
                equipamentos_limpos,
                status="AGUARDANDO ORÇAMENTO",
                forma_pagamento=None,
                on_save_callback=self.on_os_update_callback,
            )

            if janela_modal is not None:
                try:
                    janela_modal.destroy()
                except Exception:
                    pass

            # Fluxo sem travas: após salvar, fecha modal e já deixa PDV pronto para próxima solicitação.
            self._focar_busca()
        except Exception as exc:
            messagebox.showerror("PDV", f"Erro ao salvar solicitação: {exc}", parent=self)

    def _extrair_itens_orcamento_para_pdv(self, itens_detalhes_raw, dados_adicionais_raw):
        itens = []
        desconto_total = 0.0
        valor_total_orc = 0.0
        try:
            dados_adicionais = json.loads(str(dados_adicionais_raw or "").strip() or "{}")
        except Exception:
            dados_adicionais = {}

        equipamentos = dados_adicionais.get("equipamentos") if isinstance(dados_adicionais, dict) else None
        if isinstance(equipamentos, list) and equipamentos:
            for idx_eq, equipamento in enumerate(equipamentos):
                if not isinstance(equipamento, dict):
                    continue
                nome_eq = str(equipamento.get("equipamento") or "Equipamento").strip()
                desconto_total += _to_float(equipamento.get("desconto", 0))
                for idx_item, item in enumerate(equipamento.get("itens") or []):
                    if not isinstance(item, (list, tuple)) or len(item) < 4:
                        continue
                    descricao = str(item[0] or "Item").strip()
                    qtd = max(int(_to_float(item[1] or 1) or 1), 1)
                    unit = _to_float(item[2] or 0)
                    total_item = _to_float(item[3] or (qtd * unit))
                    valor_total_orc += total_item
                    itens.append(
                        {
                            "produto_id": -200000 - (idx_eq * 1000) - idx_item,
                            "nome_produto": f"{nome_eq} | {descricao}" if nome_eq else descricao,
                            "quantidade": qtd,
                            "preco_unitario": unit if unit > 0 else (total_item / qtd if qtd else 0),
                            "total_item": total_item,
                        }
                    )
        else:
            try:
                bruto = json.loads(str(itens_detalhes_raw or "").strip() or "[]")
            except Exception:
                bruto = []
            for idx_item, item in enumerate(bruto):
                if isinstance(item, dict):
                    descricao = str(item.get("descricao") or item.get("item") or "Item").strip()
                    qtd = max(int(_to_float(item.get("quantidade", item.get("qtd", 1))) or 1), 1)
                    unit = _to_float(item.get("valor_unitario", item.get("unitario", 0)))
                    total_item = _to_float(item.get("valor_total", item.get("total", qtd * unit)))
                elif isinstance(item, (list, tuple)) and len(item) >= 4:
                    descricao = str(item[0] or "Item").strip()
                    qtd = max(int(_to_float(item[1] or 1) or 1), 1)
                    unit = _to_float(item[2] or 0)
                    total_item = _to_float(item[3] or (qtd * unit))
                else:
                    continue
                valor_total_orc += total_item
                itens.append(
                    {
                        "produto_id": -250000 - idx_item,
                        "nome_produto": descricao,
                        "quantidade": qtd,
                        "preco_unitario": unit if unit > 0 else (total_item / qtd if qtd else 0),
                        "total_item": total_item,
                    }
                )

        if desconto_total <= 0:
            desconto_total = _to_float((dados_adicionais or {}).get("desconto", 0))

        return itens, max(desconto_total, 0.0), max(valor_total_orc, 0.0)

    def _carregar_orcamento_no_pdv(self, row_orc):
        if not row_orc:
            return False
        orc_id, cliente, equipamento, valor_total, status, data_orc, itens_detalhes, dados_adicionais = row_orc
        itens, desconto_orc, _total_itens_orc = self._extrair_itens_orcamento_para_pdv(itens_detalhes, dados_adicionais)
        if not itens:
            messagebox.showwarning("PDV", f"Orçamento #{orc_id} sem itens válidos para lançamento no PDV.", parent=self)
            return False

        if self._carrinho:
            if not messagebox.askyesno(
                "PDV",
                "Existe uma venda em andamento. Deseja substituir pelos itens do orçamento selecionado?",
                parent=self,
            ):
                return False

        cliente_id_vinculado = None
        cliente_telefone_vinculado = ""
        cliente_endereco_vinculado = ""
        try:
            dados = json.loads(str(dados_adicionais or "").strip() or "{}")
            equipamentos = dados.get("equipamentos") if isinstance(dados, dict) else []
            if isinstance(equipamentos, list) and equipamentos:
                primeiro = equipamentos[0] if isinstance(equipamentos[0], dict) else {}
                cliente_id_vinculado = primeiro.get("cliente_id")
                cliente_telefone_vinculado = str(primeiro.get("cliente_telefone") or "").strip()
                cliente_endereco_vinculado = str(primeiro.get("cliente_endereco") or "").strip()
        except Exception:
            pass

        self._orcamento_vinculado = {
            "id": int(orc_id or 0),
            "cliente": str(cliente or ""),
            "cliente_id": int(cliente_id_vinculado or 0) if str(cliente_id_vinculado or "").strip() else 0,
            "cliente_telefone": cliente_telefone_vinculado,
            "cliente_endereco": cliente_endereco_vinculado,
            "equipamento": str(equipamento or ""),
            "status": str(status or ""),
            "data": str(data_orc or ""),
            "valor_total_orcamento": _to_float(valor_total or 0),
        }
        self._carrinho = itens
        self._pagamentos = []
        self.ent_valor_pagamento.delete(0, "end")
        self.ent_desconto.delete(0, "end")
        self.ent_desconto.insert(0, f"{max(desconto_orc, 0.0):.2f}")
        self._renderizar_carrinho()
        self._renderizar_pagamentos()
        self._atualizar_resumo()
        self._preparar_proximo_item()
        return True

    def _abrir_seletor_item_oficina(self):
        win = ctk.CTkToplevel(self)
        win.title("Selecionar orçamento para fechamento no PDV")
        win.geometry("1040x620")
        win.configure(fg_color="#0f1720")
        win.grab_set()
        win.focus_force()

        ctk.CTkLabel(
            win,
            text=t("ui_selecione_um_or_amento_para_carregar_itens_e_valores_automat"),
            font=("Arial", 12, "bold"),
            text_color="#e2e8f0",
        ).pack(anchor="w", padx=12, pady=(12, 6))

        ent_filtro = ctk.CTkEntry(
            win,
            placeholder_text=t("ui_filtrar_por_n_or_amento_cliente_ou_equipamento"),
            height=34,
            fg_color="#1e293b",
            border_color="#f8fafc",
            border_width=1,
        )
        ent_filtro.pack(fill="x", padx=12, pady=(0, 8))

        tree = ttk.Treeview(
            win,
            columns=("id", "cliente", "equipamento", "valor_total", "status", "data"),
            show="headings",
            style="PDV.Treeview",
        )
        tree.heading("id", text=t("ui_or_amento"))
        tree.heading("cliente", text=t("ui_cliente"))
        tree.heading("equipamento", text=t("ui_equipamento"))
        tree.heading("valor_total", text=t("col_valor"))
        tree.heading("status", text=t("ui_status"))
        tree.heading("data", text=t("col_data"))
        tree.column("id", width=100, anchor="center")
        tree.column("cliente", width=250)
        tree.column("equipamento", width=310)
        tree.column("valor_total", width=120, anchor="e")
        tree.column("status", width=120, anchor="center")
        tree.column("data", width=110, anchor="center")
        tree.pack(fill="both", expand=True, padx=12, pady=(0, 10))

        rows_index = {}

        def carregar_itens():
            termo = (ent_filtro.get() or "").strip()
            for iid in tree.get_children():
                tree.delete(iid)
            rows_index.clear()
            for row_orc in self._coletar_orcamentos_para_pdv(termo):
                oid, cliente, equipamento, valor_total, status, data_orc, _itens, _dados = row_orc
                iid = str(int(oid or 0))
                rows_index[iid] = row_orc
                tree.insert(
                    "",
                    "end",
                    iid=iid,
                    values=(
                        int(oid or 0),
                        str(cliente or ""),
                        str(equipamento or ""),
                        f"{float(valor_total or 0):.2f}",
                        str(status or ""),
                        str(data_orc or ""),
                    ),
                )
            filhos = tree.get_children()
            if filhos:
                tree.selection_set(filhos[0])
                tree.focus(filhos[0])

        def confirmar_item(_event=None):
            sel = tree.selection()
            if not sel:
                return "break"
            row_orc = rows_index.get(str(sel[0]))
            if not row_orc:
                return "break"
            if self._carregar_orcamento_no_pdv(row_orc):
                win.destroy()
            return "break"

        ent_filtro.bind("<KeyRelease>", lambda _e: carregar_itens())
        ent_filtro.bind("<Return>", confirmar_item)
        tree.bind("<Double-1>", confirmar_item)
        tree.bind("<Return>", confirmar_item)

        carregar_itens()
        ent_filtro.focus_force()

    def _renderizar_carrinho(self):
        for item in self.tree_carrinho.get_children():
            self.tree_carrinho.delete(item)

        for i, item in enumerate(self._carrinho, start=1):
            self.tree_carrinho.insert(
                "",
                "end",
                iid=str(i),
                values=(
                    item["produto_id"],
                    item["nome_produto"],
                    item["quantidade"],
                    f"{item['preco_unitario']:.2f}",
                    f"{item['total_item']:.2f}",
                ),
            )

        self._atualizar_resumo()

    def _renderizar_pagamentos(self):
        for item in self.tree_pagamentos.get_children():
            self.tree_pagamentos.delete(item)
        for i, pag in enumerate(self._pagamentos, start=1):
            self.tree_pagamentos.insert("", "end", iid=str(i), values=(pag["metodo"], f"{pag['valor']:.2f}"))

    def _total_itens(self):
        return float(sum((_valor_monetario(i["total_item"]) for i in self._carrinho), Decimal("0")))

    def _total_pago(self):
        return float(sum((_valor_monetario(p["valor"]) for p in self._pagamentos), Decimal("0")))

    def _atualizar_resumo(self):
        subtotal = self._total_itens()
        desconto = self._total_desconto()
        total_liquido = self._total_liquido()
        pago = self._total_pago()
        restante = max(total_liquido - pago, 0.0)
        troco = max(pago - total_liquido, 0.0)

        self.lbl_subtotal.configure(text=_fmt_moeda(subtotal))
        self.lbl_total.configure(text=_fmt_moeda(total_liquido))
        self.lbl_pago.configure(text=_fmt_moeda(pago))
        self.lbl_restante.configure(text=_fmt_moeda(restante))
        self.lbl_troco.configure(text=_fmt_moeda(troco))

    def _adicionar_pagamento_atual(self):
        total = self._total_liquido()
        if total <= 0:
            messagebox.showwarning("PDV", "Adicione itens antes de lancar pagamentos.", parent=self)
            self._focar_busca()
            return

        restante = max(total - self._total_pago(), 0.0)
        valor_txt = (self.ent_valor_pagamento.get() or "").strip()
        valor = float(_valor_monetario(_to_float(valor_txt))) if valor_txt else restante
        if valor <= 0:
            messagebox.showwarning("PDV", "Informe um valor de pagamento valido.", parent=self)
            return

        self._pagamentos.append({"metodo": self._metodo_pagamento, "valor": float(valor)})
        self.ent_valor_pagamento.delete(0, "end")
        self._renderizar_pagamentos()
        self._atualizar_resumo()
        self._focar_busca()

    def _remover_item(self):
        sel = self.tree_carrinho.selection()
        if not sel:
            return
        idx = int(sel[0]) - 1
        if 0 <= idx < len(self._carrinho):
            self._carrinho.pop(idx)
            self._renderizar_carrinho()

    def _remover_pagamento_selecionado(self):
        sel = self.tree_pagamentos.selection()
        if not sel:
            messagebox.showwarning("PDV", "Selecione um pagamento na lista para remover.", parent=self)
            return
        idx = int(sel[0]) - 1
        if 0 <= idx < len(self._pagamentos):
            self._pagamentos.pop(idx)
            self._renderizar_pagamentos()
            self._atualizar_resumo()
            self._focar_busca()

    def _resetar_estado_frete(self):
        self._operacao_venda_id = uuid.uuid4().hex
        self._frete_cobrado = 0.0
        self._frete_modalidade = "RETIRADA"
        self._frete_envio_id = None
        self._frete_cotacao = None
        self._frete_operation_id = None
        self._frete_contexto = None
        self._frete_context_hash = ""
        self._frete_cliente = None
        self._frete_destinatario = None
        self._frete_claim_token = ""
        self._frete_claim_version = 0

    def _limpar_venda(self):
        self._carrinho = []
        self._pagamentos = []
        self._orcamento_vinculado = None
        self._metodo_pagamento = "DINHEIRO"
        self._resetar_estado_frete()
        self._limpar_item_preselecionado()
        self.seg_pagamento.set("DINHEIRO")
        self.ent_qtd.delete(0, "end")
        self.ent_qtd.insert(0, "1")
        self.ent_busca.delete(0, "end")
        self.ent_valor_pagamento.delete(0, "end")
        self.ent_desconto.delete(0, "end")
        self.ent_desconto.insert(0, "0")
        self.ent_frete.delete(0, "end")
        self.ent_frete.insert(0, "0")
        self._renderizar_carrinho()
        self._renderizar_pagamentos()
        if hasattr(self, "_atualizar_indicador_frete"):
            self._atualizar_indicador_frete()
        self._atualizar_resumo()
        self._focar_busca()
        if hasattr(self, "_atualizar_estado_acoes_pos_venda"):
            self._atualizar_estado_acoes_pos_venda(False)
        elif hasattr(self, "btn_imprimir_cupom"):
            self.btn_imprimir_cupom.configure(state="disabled")

    def _proximo_numero_venda(self):
        with get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM pdv_vendas")
            return int(cur.fetchone()[0] or 1)

    def _proximo_numero_venda_diario(self):
        data_base = datetime.now().strftime("%d/%m/%Y")
        with get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT COUNT(*)
                FROM pdv_vendas
                WHERE COALESCE(data, '') = ?
                """,
                (data_base,),
            )
            return int(cur.fetchone()[0] or 0) + 1

    def _pagamentos_descricao(self):
        if not self._pagamentos:
            return self._metodo_pagamento
        partes = [f"{p['metodo']} {_fmt_moeda(p['valor'])}" for p in self._pagamentos]
        return "MISTO: " + " | ".join(partes)

    def _snapshot_venda(self):
        subtotal = self._total_itens()
        desconto = self._total_desconto()
        frete = float(max(_valor_monetario(getattr(self, "_frete_cobrado", 0.0)), Decimal("0")))
        total_liquido = self._total_liquido()
        formas = sorted({_normalizar_texto_pagamento(p.get("metodo") or "") for p in self._pagamentos if p.get("metodo")})
        forma_pagamento = "MISTO" if len(formas) > 1 else (formas[0] if formas else _normalizar_texto_pagamento(self._metodo_pagamento))
        orc_vinculado = dict(getattr(self, "_orcamento_vinculado", None) or {})
        frete_cliente = dict(getattr(self, "_frete_cliente", None) or {})
        cliente_nome = str(orc_vinculado.get("cliente") or frete_cliente.get("nome") or "").strip()
        operacao_venda_id = str(getattr(self, "_operacao_venda_id", "") or "")
        return {
            "sale_id": None,
            "daily_seq": None,
            "date": datetime.now().strftime("%d/%m/%Y %H:%M"),
            "date_only": datetime.now().strftime("%d/%m/%Y"),
            "forma_pagamento": forma_pagamento or "DINHEIRO",
            "payment_method": self._pagamentos_descricao(),
            "total_bruto": subtotal,
            "desconto": desconto,
            "frete": frete,
            "frete_modalidade": str(getattr(self, "_frete_modalidade", "RETIRADA") or "RETIRADA"),
            "frete_envio_id": getattr(self, "_frete_envio_id", None),
            "frete_operation_id": str(getattr(self, "_frete_operation_id", "") or ""),
            "frete_context_hash": str(getattr(self, "_frete_context_hash", "") or ""),
            "frete_contexto": deepcopy(getattr(self, "_frete_contexto", None)),
            "frete_claim_token": str(getattr(self, "_frete_claim_token", "") or ""),
            "frete_claim_version": int(getattr(self, "_frete_claim_version", 0) or 0),
            "frete_cliente": frete_cliente or None,
            "frete_destinatario": deepcopy(getattr(self, "_frete_destinatario", None)),
            "operation_id": operacao_venda_id,
            "draft_operation_id": operacao_venda_id,
            "total": total_liquido,
            "total_pago": self._total_pago(),
            "troco": float(max(_valor_monetario(self._total_pago()) - _valor_monetario(total_liquido), Decimal("0"))),
            "items": [dict(i) for i in self._carrinho],
            "payments": [dict(p) for p in self._pagamentos],
            "orcamento_vinculado": orc_vinculado,
            "cliente": cliente_nome,
        }

    def _base_venda_para_saida(self):
        if self._carrinho:
            return self._snapshot_venda()
        if self._ultima_venda:
            return deepcopy(self._ultima_venda)
        return None

    def _montar_ticket_nao_fiscal(self, venda):
        dados = obter_dados_oficina()
        nome_oficina = (dados.get("nome_oficina") or "OFICINA DE PESCA").upper()
        cnpj = dados.get("cnpj_oficina") or ""
        endereco = dados.get("endereco_oficina") or ""
        telefone = dados.get("telefone_oficina") or ""
        linhas = [
            nome_oficina,
            "CUPOM NAO FISCAL",
            "-" * 42,
        ]
        if cnpj:
            linhas.append(f"CNPJ: {cnpj}")
        if endereco:
            linhas.append(f"End: {endereco}")
        if telefone:
            linhas.append(f"Tel: {telefone}")
        linhas.extend([
            "-" * 42,
            (f"Venda: {venda['sale_id']}  Dia: {int(venda.get('daily_seq') or 0):03d}"
             if venda.get("sale_id") is not None else "VENDA EM ANDAMENTO"),
            f"Data: {venda['date']}",
            "-" * 42,
        ])

        for item in venda["items"]:
            qtd = int(item.get("quantidade") or 1)
            nome = str(item.get("nome_produto") or "Item")
            un = float(item.get("preco_unitario") or 0)
            total = float(item.get("total_item") or 0)
            linhas.append(f"{qtd}x {nome[:32]}")
            linhas.append(f"  UN {un:.2f}  TOTAL {total:.2f}")

        linhas.append("-" * 42)
        if float(venda.get("frete") or 0) > 0:
            linhas.append(f"FRETE: R$ {float(venda.get('frete') or 0):.2f}")
        for pag in venda.get("payments", []):
            linhas.append(f"{pag.get('metodo')}: R$ {float(pag.get('valor') or 0):.2f}")

        linhas.extend(
            [
                "-" * 42,
                f"TOTAL: R$ {float(venda['total']):.2f}",
                f"PAGO: R$ {float(venda.get('total_pago') or 0):.2f}",
                f"TROCO: R$ {float(venda.get('troco') or 0):.2f}",
                "NAO E DOCUMENTO FISCAL",
                "CUPOM NAO FISCAL - SEM VALOR FISCAL",
            ]
        )
        return "\n".join(linhas)

    def _build_escpos_payload(self, texto_ticket):
        return b"\x1b@" + texto_ticket.encode("cp850", errors="replace") + b"\n\n\x1dV\x00"

    def _print_windows_native(self, texto_ticket):
        """Tenta imprimir usando o mecanismo nativo do Windows (modo TEXT)."""
        try:
            import win32print  # type: ignore
        except Exception:
            return {"ok": False, "error": "win32print nao disponivel"}

        try:
            target = win32print.GetDefaultPrinter()
            if not target:
                return {"ok": False, "error": "Nenhuma impressora padrao configurada"}

            hprinter = win32print.OpenPrinter(target)
            try:
                # Usar modo TEXT para deixar o driver do Windows formatar
                job = win32print.StartDocPrinter(hprinter, 1, ("Comprovante Oficina de Pesca", "", "TEXT"))
                win32print.StartPagePrinter(hprinter)
                # Enviar o texto direto (Windows cuida da conversao para a impressora)
                texto_bytes = texto_ticket.encode("cp1252", errors="replace")
                win32print.WritePrinter(hprinter, texto_bytes)
                win32print.EndPagePrinter(hprinter)
                win32print.EndDocPrinter(hprinter)
                return {"ok": True, "target": target, "job": job, "fallback": None}
            finally:
                win32print.ClosePrinter(hprinter)
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def _gerar_pdf_cupom(self, texto_ticket, caminho_pdf):
        """Gera PDF do cupom usando reportlab."""
        if not _REPORTLAB_OK:
            return {"ok": False, "error": "reportlab nao disponivel"}

        try:
            from reportlab.lib.pagesizes import A4
            from reportlab.pdfgen import canvas
            from reportlab.lib.units import mm

            c = canvas.Canvas(caminho_pdf, pagesize=A4)
            width, height = A4

            # Configurar fonte monoespaçada para cupom
            c.setFont("Courier", 10)
            y = height - 20 * mm

            for linha in texto_ticket.split("\n"):
                if y < 15 * mm:
                    c.showPage()
                    c.setFont("Courier", 10)
                    y = height - 20 * mm
                c.drawString(15 * mm, y, linha)
                y -= 5 * mm

            c.save()
            return {"ok": True, "caminho": caminho_pdf}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def _salvar_pdf_com_dialogo(self, texto_ticket):
        """Abre dialogo para usuario escolher onde salvar o PDF."""
        try:
            caminho = filedialog.asksaveasfilename(
                parent=self,
                title="Salvar Cupom como PDF",
                defaultextension=".pdf",
                filetypes=[("PDF", "*.pdf"), ("Todos os arquivos", "*.*")],
                initialfile=f"cupom_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf",
            )
            if not caminho:
                return {"ok": False, "error": "Usuario cancelou", "cancelled": True}

            return self._gerar_pdf_cupom(texto_ticket, caminho)
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def _fallback_arquivo_fixo(self, payload_escpos):
        """Ultimo recurso: salva arquivo RAW em pasta fixa."""
        try:
            pasta = Path(os.path.dirname(CAMINHO_BANCO)) / "pdv_comprovantes"
            pasta.mkdir(parents=True, exist_ok=True)
            fallback_file = pasta / f"escpos_{datetime.now().strftime('%Y%m%d_%H%M%S')}.bin"
            with open(fallback_file, "wb") as f:
                f.write(payload_escpos)
            return {"ok": True, "target": None, "job": None, "fallback": str(fallback_file)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def _imprimir_cupom_background(self, venda):
        texto_ticket = self._montar_ticket_nao_fiscal(venda)
        payload_escpos = self._build_escpos_payload(texto_ticket)

        def worker():
            # 1. Tentar impressao nativa do Windows (modo TEXT)
            result = self._print_windows_native(texto_ticket)

            # 2. Se falhar, tentar gerar PDF com dialogo de salvamento
            if not result.get("ok"):
                pdf_result = self._salvar_pdf_com_dialogo(texto_ticket)
                if pdf_result.get("ok"):
                    result = {"ok": True, "target": "PDF", "job": None, "fallback": None, "pdf_path": pdf_result.get("caminho")}
                elif pdf_result.get("cancelled"):
                    # Usuario cancelou - nao mostra erro, apenas nao imprime
                    result = {"ok": False, "error": "Usuario cancelou salvamento do PDF", "cancelled": True}
                else:
                    # 3. Ultimo recurso: arquivo RAW em pasta fixa
                    fallback = self._fallback_arquivo_fixo(payload_escpos)
                    if fallback.get("ok"):
                        result = fallback
                    else:
                        result = {"ok": False, "error": f"Falha total: {fallback.get('error')}"}

            # Mostrar resultado na thread principal
            if result.get("ok"):
                msg = f"Cupom enviado para {result.get('target', 'impressora')}"
                if result.get("pdf_path"):
                    msg += f"\nPDF salvo em: {result['pdf_path']}"
                self.after(0, lambda: messagebox.showinfo("PDV", msg, parent=self))
            elif not result.get("cancelled"):
                self.after(0, lambda: messagebox.showwarning(
                    "PDV",
                    f"Falha ao imprimir cupom:\n{result.get('error', 'Erro desconhecido')}",
                    parent=self
                ))

        threading.Thread(target=worker, daemon=True).start()

    def _obter_mapa_fiscal_produtos(self, venda):
        produto_ids = [int(i.get("produto_id") or 0) for i in venda.get("items", []) if int(i.get("produto_id") or 0) > 0]
        if not produto_ids:
            return {}

        with get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute("PRAGMA table_info(produtos)")
            cols = {str(r[1]).lower() for r in cur.fetchall()}

            campos = ["id"] + [
                campo for campo in ("ncm", "cfop", "unidade", "origem", "cst", "csosn", "pis_cst", "cofins_cst")
                if campo in cols
            ]

            placeholders = ",".join("?" for _ in produto_ids)
            cur.execute(
                f"SELECT {', '.join(campos)} FROM produtos WHERE id IN ({placeholders})",
                tuple(produto_ids),
            )

            mapa = {}
            for row in cur.fetchall():
                pid = int(row[0])
                mapa[pid] = {campo: row[indice] for indice, campo in enumerate(campos[1:], start=1)}
            return mapa

    def _validar_pre_emissao_fiscal(self, venda):
        orc = venda.get("orcamento_vinculado") or {}
        frete_cli = venda.get("frete_cliente") or {}
        cliente_id_raw = orc.get("cliente_id") or frete_cli.get("id") or 0
        cliente_id = int(cliente_id_raw) if str(cliente_id_raw or "").strip() else 0
        cliente = obter_cliente_por_id(cliente_id) if cliente_id > 0 else None
        if not cliente:
            cliente = obter_cliente_por_nome_telefone(
                str(orc.get("cliente") or frete_cli.get("nome") or venda.get("cliente") or "").strip(),
                str(orc.get("cliente_telefone") or frete_cli.get("telefone") or "").strip(),
            )
        if not cliente:
            cliente = {
                "nome": str(orc.get("cliente") or frete_cli.get("nome") or venda.get("cliente") or "").strip(),
                "cpf_cnpj": str(frete_cli.get("cpf_cnpj") or "").strip(),
                "cep": str(frete_cli.get("cep") or "").strip(),
                "rua": str(frete_cli.get("rua") or "").strip(),
                "numero": str(frete_cli.get("numero") or "").strip(),
                "cidade": str(frete_cli.get("cidade") or "").strip(),
                "estado": str(frete_cli.get("estado") or "").strip(),
            }

        faltantes = validar_pre_emissao_nota(
            cliente=cliente,
            itens=list(venda.get("items") or []),
            tipo_documento="nfe",
        )
        cfg = carregar_configuracao_fiscal()
        params = cfg.parametros_gerais if isinstance(cfg.parametros_gerais, dict) else {}
        if str(params.get("acbr_modo") or "").lower() != "lib":
            faltantes.append("ACBrLibNFe selecionada como motor fiscal (Dados da Oficina → Configuração Fiscal)")
        if str(cfg.ambiente or "").lower() not in {"homologacao", "homologação"}:
            faltantes.append("Ambiente de homologação; produção permanece bloqueada")
        if not bool(params.get("acbr_transmissao_homologacao_autorizada", False)):
            faltantes.append("Autorização explícita para transmissão em homologação (Dados da Oficina)")
        if str(params.get("modalidade_fiscal") or "nfe").lower() != "nfe":
            faltantes.append("Modalidade NF-e; NFS-e não utiliza o emissor deste PDV")
        for chave, rotulo in (
            ("emitente_cnpj", "CNPJ do emitente"),
            ("emitente_ie", "Inscrição estadual do emitente"),
            ("acbr_certificado_a1_path", "Caminho do certificado A1"),
        ):
            if not str(params.get(chave) or "").strip():
                faltantes.append(f"{rotulo} (Dados da Oficina → Configuração Fiscal)")
        if not str(params.get("acbr_certificado_senha_dpapi") or "").startswith("dpapi:"):
            faltantes.append("Senha do certificado A1 protegida neste Windows")
        else:
            certificado = str(params.get("acbr_certificado_a1_path") or "").strip()
            try:
                from core.fiscal.seguranca import revelar_senha_certificado, validar_certificado_a1

                senha_certificado = revelar_senha_certificado(params["acbr_certificado_senha_dpapi"])
                validacao_a1 = validar_certificado_a1(certificado, senha_certificado, str(params.get("emitente_cnpj") or ""))
                if not validacao_a1.get("ok"):
                    faltantes.append(str(validacao_a1.get("mensagem") or validacao_a1.get("motivo") or "Certificado A1 inválido"))
            except Exception:
                faltantes.append("Senha protegida ou certificado A1 inválido/não legível")
        mapa_fiscal = self._obter_mapa_fiscal_produtos(venda)
        itens_documento = []
        for item in list(venda.get("items") or []):
            item_documento = dict(item)
            fiscal_item = mapa_fiscal.get(int(item.get("produto_id") or 0), {})
            item_documento.update({chave: valor for chave, valor in fiscal_item.items() if chave not in item_documento})
            item_documento["tributacao"] = dict(fiscal_item)
            itens_documento.append(item_documento)
        venda_documento = dict(venda)
        venda_documento["destinatario_fiscal"] = dict(cliente or {})
        venda_documento["items"] = itens_documento
        faltantes.extend(validar_prerequisitos_documento_nfe(venda_documento, params))
        if not str(venda.get("acbr_documento_ini") or "").strip():
            faltantes.append("Documento ACBrLibNFe montado e validado a partir dos dados fiscais acima")
        return list(dict.fromkeys(faltantes))

    def _construir_operacao_central(self, venda: dict) -> dict:
        """Constrói o dicionário operacao_origem para a Central Única a partir de uma venda PDV."""
        # Cliente
        orc = venda.get("orcamento_vinculado") or {}
        frete_cli = venda.get("frete_cliente") or {}
        cliente_id_raw = orc.get("cliente_id") or frete_cli.get("id") or 0
        cliente_id = int(cliente_id_raw) if str(cliente_id_raw or "").strip() else 0
        cliente = obter_cliente_por_id(cliente_id) if cliente_id > 0 else None
        if not cliente:
            cliente = obter_cliente_por_nome_telefone(
                str(orc.get("cliente") or frete_cli.get("nome") or venda.get("cliente") or "").strip(),
                str(orc.get("cliente_telefone") or frete_cli.get("telefone") or "").strip(),
            )
        if not cliente:
            cliente = {
                "nome": str(orc.get("cliente") or frete_cli.get("nome") or venda.get("cliente") or "").strip(),
                "cpf_cnpj": str(frete_cli.get("cpf_cnpj") or "").strip(),
                "cep": str(frete_cli.get("cep") or "").strip(),
                "rua": str(frete_cli.get("rua") or "").strip(),
                "numero": str(frete_cli.get("numero") or "").strip(),
                "cidade": str(frete_cli.get("cidade") or "").strip(),
                "estado": str(frete_cli.get("estado") or "").strip(),
            }

        # Itens
        itens = []
        for item in list(venda.get("items") or []):
            itens.append({
                "descricao": str(item.get("nome_produto") or "Item"),
                "quantidade": float(item.get("quantidade") or 1),
                "unidade": str(item.get("unidade") or "UN"),
                "valor_unitario": float(item.get("preco_unitario") or 0),
                "tipo": "produto",
            })

        # Estabelecimento ativo
        estab = _obter_estabelecimento_ativo_para_venda(venda)
        estab_id = estab.get("id", 1)

        # Modalidade fiscal
        cfg = carregar_configuracao_fiscal()
        params = cfg.parametros_gerais if isinstance(cfg.parametros_gerais, dict) else {}
        modalidade = str(params.get("modalidade_fiscal") or "nfe").lower()

        return {
            "origem_tipo": "PDV",
            "origem_id": int(venda.get("sale_id") or 0),
            "estabelecimento_id": estab_id,
            "modalidade_fiscal": modalidade,
            "cliente": cliente,
            "itens": itens,
            "payment_method": venda.get("payment_method", "A DEFINIR"),
        }

    def _gerar_xml_fiscal(self, venda):
        """O XML legado FiscalSale n?o ? NF-e e n?o deve ser entregue como nota."""
        faltantes = self._validar_pre_emissao_fiscal(venda or {})
        if faltantes:
            raise ValueError(formatar_mensagem_bloqueio_emissao(faltantes, tipo_documento="nfe"))
        raise RuntimeError("A montagem de documento NF-e requer os dados fiscais pendentes validados; nenhum XML fict?cio foi gerado.")

    def _gerar_pdf_venda(self, venda):
        identificador = str(int(venda["sale_id"])).zfill(5) if venda.get("sale_id") is not None else "em_andamento"
        pasta = Path(os.path.dirname(CAMINHO_BANCO)) / "pdv_comprovantes"
        pasta.mkdir(parents=True, exist_ok=True)
        arquivo = pasta / f"venda_{identificador}_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.pdf"
        self._salvar_pdf_documento(venda, arquivo, orcamento=False)
        return str(arquivo)

    def _salvar_pdf_documento(self, documento, arquivo, orcamento):
        destino = Path(arquivo)
        fd, temporario = tempfile.mkstemp(prefix=".pdv_", suffix=".pdf", dir=str(destino.parent))
        os.close(fd)
        try:
            self._gerar_pdf_documento(documento, temporario, orcamento)
            os.replace(temporario, destino)
        finally:
            if os.path.exists(temporario):
                os.remove(temporario)

    def _gerar_pdf_documento(self, documento, arquivo, orcamento):
        if not _REPORTLAB_OK:
            raise RuntimeError("Biblioteca reportlab nao disponivel no ambiente.")
        dados = obter_dados_oficina()
        c = canvas.Canvas(str(arquivo), pagesize=A4)
        y = 800

        def linha(texto, negrito=False):
            nonlocal y
            fonte = "Helvetica-Bold" if negrito else "Helvetica"
            partes = []
            for trecho in str(texto).split("\n"):
                for parte in simpleSplit(trecho, fonte, 10, 510) or [""]:
                    while c.stringWidth(parte, fonte, 10) > 510:
                        limite = len(parte)
                        while limite > 1 and c.stringWidth(parte[:limite], fonte, 10) > 510:
                            limite -= 1
                        partes.append(parte[:limite])
                        parte = parte[limite:]
                    partes.append(parte)
            for parte in partes:
                if y < 55:
                    c.showPage()
                    y = 800
                c.setFont(fonte, 10)
                c.drawString(40, y, parte)
                y -= 15

        linha("ORCAMENTO COMERCIAL" if orcamento else "VENDA - COMPROVANTE NAO FISCAL", True)
        if orcamento:
            linha(f"Orcamento #{documento['numero']}", True)
        elif documento.get("sale_id") is None:
            linha("Venda em andamento - nao finalizada", True)
        else:
            linha(f"Venda #{documento['sale_id']} - Seq Dia {int(documento.get('daily_seq') or 0):03d}", True)
        linha(f"Loja: {dados.get('nome_oficina') or 'OFICINA DE PESCA'}")
        linha(f"Cliente: {documento.get('cliente') or 'Nao informado'}")
        linha(f"Data: {documento['date']}")
        linha("Itens:", True)
        for item in documento["items"]:
            linha(str(item.get("nome_produto") or "Item"))
            linha(f"  Qtd: {int(item['quantidade'])}  Unit: {_fmt_moeda(item['preco_unitario'])}  Total: {_fmt_moeda(item['total_item'])}")
        linha(f"Subtotal: {_fmt_moeda(documento['total_bruto'])}")
        linha(f"Desconto: {_fmt_moeda(documento['desconto'])}")
        if float(documento.get("frete") or 0) > 0:
            linha(f"Frete: {_fmt_moeda(documento.get('frete') or 0)}")
        linha(f"TOTAL: {_fmt_moeda(documento['total'])}", True)
        if not orcamento:
            for pagamento in documento.get("payments", []):
                linha(f"Pagamento {pagamento['metodo']}: {_fmt_moeda(pagamento['valor'])}")
            if not documento.get("payments"):
                linha(f"Pagamento: {documento['payment_method']}")
            linha(f"PAGO: {_fmt_moeda(documento.get('total_pago', 0))}")
            linha(f"TROCO: {_fmt_moeda(documento.get('troco', 0))}")
        c.save()

    def _registrar_orcamento_comercial(self, documento):
        with get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute("BEGIN IMMEDIATE")
            cur.execute(
                "CREATE TABLE IF NOT EXISTS pdv_sequencia_orcamento "
                "(id INTEGER PRIMARY KEY CHECK(id = 1), ultimo INTEGER NOT NULL)"
            )
            cur.execute(
                "CREATE TABLE IF NOT EXISTS pdv_orcamentos_comerciais "
                "(numero INTEGER PRIMARY KEY CHECK(numero >= 0), data TEXT NOT NULL, "
                "cliente TEXT NOT NULL, dados_json TEXT NOT NULL)"
            )
            cur.execute("INSERT OR IGNORE INTO pdv_sequencia_orcamento (id, ultimo) VALUES (1, -1)")
            cur.execute("UPDATE pdv_sequencia_orcamento SET ultimo = ultimo + 1 WHERE id = 1")
            numero = int(cur.execute("SELECT ultimo FROM pdv_sequencia_orcamento WHERE id = 1").fetchone()[0])
            documento = {**documento, "numero": numero}
            cur.execute(
                "INSERT INTO pdv_orcamentos_comerciais (numero, data, cliente, dados_json) VALUES (?, ?, ?, ?)",
                (numero, documento["date"], documento["cliente"], json.dumps(documento, ensure_ascii=False)),
            )
            conn.commit()
        return documento

    def _gerar_orcamento_comercial(self):
        if not self._carrinho:
            messagebox.showwarning("PDV", "Adicione produtos para gerar o orçamento comercial.", parent=self)
            return
        try:
            self._validar_desconto()
        except ValueError as exc:
            messagebox.showwarning("PDV", str(exc), parent=self)
            return
        cliente = simpledialog.askstring(
            "Orçamento comercial", "Nome do cliente:", parent=self,
            initialvalue=str((self._orcamento_vinculado or {}).get("cliente") or ""),
        )
        if cliente is None:
            return
        cliente = cliente.strip()
        if not cliente:
            messagebox.showwarning("PDV", "Informe o cliente para gerar o orçamento.", parent=self)
            return
        arquivo = filedialog.asksaveasfilename(
            parent=self, title="Salvar orçamento comercial", defaultextension=".pdf",
            filetypes=[("PDF", "*.pdf")], initialfile="orcamento_comercial.pdf",
        )
        if not arquivo:
            return
        snapshot = self._snapshot_venda()
        documento = {
            "date": snapshot["date"], "cliente": cliente, "items": snapshot["items"],
            "total_bruto": snapshot["total_bruto"], "desconto": snapshot["desconto"], "total": snapshot["total"],
        }
        try:
            documento = self._registrar_orcamento_comercial(documento)
            self._salvar_pdf_documento(documento, arquivo, orcamento=True)
        except Exception as exc:
            numero = documento.get("numero")
            detalhe = f" O orçamento #{numero} ficou registrado; o PDF não foi gerado." if numero is not None else ""
            messagebox.showerror("PDV", f"Falha ao gerar orçamento: {exc}.{detalhe}", parent=self)
            return
        messagebox.showinfo("PDV", f"Orçamento #{documento['numero']} salvo em:\n{arquivo}", parent=self)
        self._abrir_pdf_salvo(arquivo)

    def _recuperar_documento_pdv(self, tipo):
        orcamento = tipo == "orcamento"
        numero = simpledialog.askinteger(
            "Recuperar documento", "Número do orçamento:" if orcamento else "Número da venda:",
            parent=self, minvalue=0 if orcamento else 1,
        )
        if numero is None:
            return
        tabela = "pdv_orcamentos_comerciais" if orcamento else "pdv_documentos_venda"
        chave = "numero" if orcamento else "venda_id"
        try:
            with get_db_connection() as conn:
                existe = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (tabela,)).fetchone()
                row = conn.execute(f"SELECT dados_json FROM {tabela} WHERE {chave} = ?", (numero,)).fetchone() if existe else None
            if not row:
                messagebox.showwarning("PDV", "Documento não encontrado ou sem dados completos para recuperação.", parent=self)
                return
            documento = json.loads(row[0])
            arquivo = filedialog.asksaveasfilename(
                parent=self, title="Salvar documento", defaultextension=".pdf",
                filetypes=[("PDF", "*.pdf")], initialfile=f"{tipo}_{numero}.pdf",
            )
            if not arquivo:
                return
            self._salvar_pdf_documento(documento, arquivo, orcamento=orcamento)
        except Exception as exc:
            messagebox.showerror("PDV", f"Falha ao recuperar documento: {exc}", parent=self)
            return
        messagebox.showinfo("PDV", f"Documento salvo em:\n{arquivo}", parent=self)
        self._abrir_pdf_salvo(arquivo)

    def _abrir_pdf_salvo(self, caminho):
        if not rede_validacao.ativo() and hasattr(os, "startfile"):
            try:
                os.startfile(caminho)  # type: ignore[attr-defined]
            except OSError as exc:
                messagebox.showwarning("PDV", f"PDF salvo, mas não foi possível abri-lo: {exc}", parent=self)
            return
        self._visualizar_pdf_local(caminho)

    def _visualizar_pdf_local(self, caminho):
        from busca_vista_visualizador import _LOCK_PDFIUM
        from PIL import ImageTk
        import pypdfium2 as pdfium

        janela = ctk.CTkToplevel(self)
        janela.title("Visualização do documento")
        janela.geometry("850x700")
        barra = ctk.CTkFrame(janela)
        barra.pack(fill="x")
        anterior = ctk.CTkButton(barra, text="◀", width=45, command=lambda: solicitar(-1))
        anterior.pack(side="left", padx=5, pady=5)
        status = ctk.CTkLabel(barra, text="Abrindo PDF...")
        status.pack(side="left", padx=8)
        proximo = ctk.CTkButton(barra, text="▶", width=45, command=lambda: solicitar(1))
        proximo.pack(side="left", padx=5)
        area = tk.Canvas(janela, background="#777777", highlightthickness=0)
        rolagem_y = ttk.Scrollbar(janela, orient="vertical", command=area.yview)
        rolagem_x = ttk.Scrollbar(janela, orient="horizontal", command=area.xview)
        area.configure(yscrollcommand=rolagem_y.set, xscrollcommand=rolagem_x.set)
        rolagem_y.pack(side="right", fill="y")
        rolagem_x.pack(side="bottom", fill="x")
        area.pack(fill="both", expand=True)
        fila = queue.Queue()
        estado = {"pagina": 0, "total": 0, "geracao": 0, "timer": None, "fechada": False}

        def renderizar(pagina, geracao):
            try:
                with _LOCK_PDFIUM:
                    documento = pdfium.PdfDocument(caminho)
                    try:
                        total = len(documento)
                        imagem = documento[pagina].render(scale=1.2).to_pil().copy()
                    finally:
                        documento.close()
                fila.put((geracao, total, imagem, None))
            except Exception as exc:
                fila.put((geracao, 0, None, exc))

        def solicitar(delta):
            pagina = estado["pagina"] + delta
            if pagina < 0 or (estado["total"] and pagina >= estado["total"]):
                return
            estado["pagina"] = pagina
            estado["geracao"] += 1
            status.configure(text="Renderizando PDF...")
            threading.Thread(target=renderizar, args=(pagina, estado["geracao"]), daemon=True).start()

        def processar():
            if estado["fechada"]:
                return
            try:
                while True:
                    geracao, total, imagem, erro = fila.get_nowait()
                    if geracao != estado["geracao"]:
                        continue
                    if erro:
                        status.configure(text="Não foi possível visualizar o PDF.")
                        messagebox.showerror("PDV", f"PDF salvo, mas a visualização falhou: {erro}", parent=janela)
                        continue
                    estado["total"] = total
                    janela._imagem_pdf = ImageTk.PhotoImage(imagem)
                    area.delete("all")
                    area.create_image(0, 0, anchor="nw", image=janela._imagem_pdf)
                    area.configure(scrollregion=(0, 0, imagem.width, imagem.height))
                    area.xview_moveto(0)
                    area.yview_moveto(0)
                    status.configure(text=f"Página {estado['pagina'] + 1} de {total}")
            except queue.Empty:
                pass
            estado["timer"] = janela.after(50, processar)

        def fechar(evento):
            if evento.widget is janela:
                estado["fechada"] = True
                if estado["timer"] is not None:
                    janela.after_cancel(estado["timer"])

        janela.bind("<Destroy>", fechar, add="+")
        solicitar(0)
        processar()

    def _gerar_pdf_da_tela(self):
        try:
            if self._carrinho:
                self._validar_desconto()
            venda = self._base_venda_para_saida()
        except ValueError as exc:
            messagebox.showwarning("PDV", str(exc), parent=self)
            return
        if not venda:
            messagebox.showwarning("PDV", "Nenhuma venda disponivel para gerar PDF.", parent=self)
            return
        try:
            caminho = self._gerar_pdf_venda(venda)
            messagebox.showinfo("PDV", f"PDF gerado com sucesso:\n{caminho}", parent=self)
        except Exception as e:
            messagebox.showerror("PDV", f"Erro ao gerar PDF: {e}", parent=self)
            return
        self._abrir_pdf_salvo(caminho)

    def _emitir_nota_fiscal_venda(self, venda):
        if not venda:
            messagebox.showwarning("PDV", "Nenhuma venda disponivel para emitir nota fiscal.", parent=self)
            return False
        if venda.get("sale_id") is None:
            messagebox.showwarning("PDV", "Finalize a venda antes de emitir nota fiscal.", parent=self)
            return False

        faltantes = self._validar_pre_emissao_fiscal(venda)
        if faltantes:
            mensagem = formatar_mensagem_bloqueio_emissao(faltantes, tipo_documento="nfe")
            messagebox.showwarning("PDV", mensagem, parent=self)
            return False

        status_motor = verificar_status_motor_fiscal()
        if not bool(status_motor.get("ok")):
            messagebox.showwarning(
                "PDV",
                str(status_motor.get("mensagem") or "Motor fiscal não detectado. Verifique se o ACBrMonitor está aberto"),
                parent=self,
            )
            return False

        try:
            venda["fiscal_tipo"] = "nfe"
            retorno_fiscal = tentar_enviar_venda(venda)
            sale_id = int(venda.get("sale_id") or 0)
            if sale_id > 0:
                try:
                    self._persistir_retorno_fiscal(sale_id, retorno_fiscal)
                except Exception:
                    pass

            if _retorno_nfe_autorizada(retorno_fiscal):
                protocolo = str(retorno_fiscal.get("nProt") or retorno_fiscal.get("protocolo") or "").strip()
                venda["nProt"] = protocolo
                venda["chave"] = str(retorno_fiscal.get("chave") or "").strip()
                venda["arquivo_xml"] = str(retorno_fiscal.get("arquivo_xml") or "").strip()
                messagebox.showinfo(
                    "PDV",
                    f"Nota autorizada pela SEFAZ. Protocolo: {protocolo}",
                    parent=self,
                )
                if messagebox.askyesno("PDV", "Deseja imprimir o DANFE desta nota agora?", parent=self):
                    self._imprimir_danfe_para_venda(venda)
                return True
            msg = str((retorno_fiscal or {}).get("mensagem") or "")
            motivo = str((retorno_fiscal or {}).get("motivo") or "retorno_fiscal_indisponivel")
            corpo = msg or (
                "A autorização da SEFAZ não foi comprovada. A venda não deve ser considerada uma nota emitida.\n"
                f"Motivo: {motivo}"
            )
            messagebox.showwarning("PDV", corpo, parent=self)
            return False
        except Exception as e:
            messagebox.showerror("PDV", f"Erro ao emitir nota fiscal: {e}", parent=self)
            return False

    def _gerar_xml_fiscal_da_tela(self):
        venda = self._base_venda_para_saida()
        self._emitir_nota_fiscal_venda(venda)

    def _consultar_nota_fiscal_da_tela(self):
        venda = self._base_venda_para_saida()
        if not venda:
            messagebox.showwarning("PDV", "Nenhuma venda disponível para consulta fiscal.", parent=self)
            return
        if venda.get("sale_id") is None:
            messagebox.showwarning("PDV", "Finalize a venda antes de consultar nota fiscal.", parent=self)
            return
        referencia = str(venda.get("sale_id") or "").strip()
        retorno = consultar_nota_fiscal(referencia)
        if bool(retorno.get("ok")):
            messagebox.showinfo("PDV", f"Consulta de nota concluída com sucesso.\nReferência: {referencia}", parent=self)
        else:
            corpo = str(retorno.get("mensagem") or retorno.get("motivo") or "Falha na consulta fiscal.")
            messagebox.showwarning("PDV", corpo, parent=self)

    def _imprimir_danfe_para_venda(self, venda):
        venda = dict(venda or {})
        venda["fiscal_tipo"] = "nfe"
        retorno = imprimir_danfe_fiscal(venda)
        if bool(retorno.get("ok")):
            caminho = str(retorno.get("arquivo") or "")
            messagebox.showinfo("PDV", f"DANFE gerado com sucesso.\nArquivo: {caminho}", parent=self)
            if caminho and hasattr(os, "startfile"):
                try:
                    os.startfile(caminho, "print")  # type: ignore[attr-defined]
                except Exception:
                    try:
                        os.startfile(caminho)  # type: ignore[attr-defined]
                    except Exception:
                        pass
        else:
            corpo = str(retorno.get("mensagem") or retorno.get("motivo") or "Falha ao gerar DANFE.")
            messagebox.showwarning("PDV", corpo, parent=self)

    def _imprimir_danfe_fiscal_da_tela(self):
        venda = self._base_venda_para_saida()
        if not venda:
            messagebox.showwarning("PDV", "Nenhuma venda disponível para imprimir DANFE.", parent=self)
            return
        if venda.get("sale_id") is None:
            messagebox.showwarning("PDV", "Finalize a venda antes de imprimir DANFE.", parent=self)
            return
        self._imprimir_danfe_para_venda(venda)

    def _imprimir_nao_fiscal_da_tela(self):
        venda = self._base_venda_para_saida()
        if not venda:
            messagebox.showwarning("PDV", "Nenhuma venda para impressao.", parent=self)
            return
        if venda.get("sale_id") is None:
            messagebox.showwarning(
                "PDV", "Finalize a venda antes de imprimir o cupom nao fiscal.", parent=self
            )
            return

        self._imprimir_cupom_background(venda)
        messagebox.showinfo("PDV", "Impressao enviada em background.", parent=self)

    def _exibir_opcoes_pos_venda(self, venda):
        """Exibe pop-up pós-venda com 4 opções:
        1. Imprimir cupom não fiscal
        2. Emitir nota fiscal (abre portal NFF se portais, ou Central se ACBr)
        3. Voltar à venda
        4. Não imprimir
        """
        modalidade_emissao = obter_modalidade_emissao()

        win = ctk.CTkToplevel(self)
        win.title("Venda finalizada - Escolha uma opção")
        win.geometry("420x420")
        win.resizable(False, False)
        win.configure(fg_color="#0f1720")
        win.grab_set()
        win.focus_force()

        botoes = ctk.CTkFrame(win, fg_color="transparent")
        botoes.pack(fill="x", padx=16, pady=(20, 20))

        def fechar_e_focar():
            try:
                win.destroy()
            except Exception:
                pass
            self._focar_qtd()

        def escolher_cupom_nao_fiscal():
            try:
                win.destroy()
            except Exception:
                pass
            try:
                self._imprimir_cupom_background(venda)
                messagebox.showinfo("PDV", "Cupom não fiscal enviado para impressão.", parent=self)
            except Exception as exc:
                messagebox.showwarning("PDV", f"Venda registrada, mas a impressão falhou: {exc}", parent=self)
            self._focar_qtd()

        def escolher_emitir_nota_fiscal():
            try:
                win.destroy()
            except Exception:
                pass
            
            # Verificar modalidade e agir conforme configuração
            modalidade = obter_modalidade_emissao()
            if modalidade == "portais":
                # SEM CERTIFICADO DIGITAL - abre o portal NFF no navegador padrão do SO
                abrir_portal_oficial(
                    "https://nff-emissor.svrs.rs.gov.br/",
                    "Emissão NFC-e/NF-e - NFF Emissor Web",
                    "• Emissão simplificada de NFC-e e NF-e\n"
                    "• Acesse com seu gov.br (nível prata ou ouro)\n"
                    "• Não requer certificado digital\n\n"
                    "⚠️ AVAILABILIDADE: a primeira versão do Emissor Web da NFF foi disponibilizada "
                    "prioritariamente para produtores rurais. Antes de emitir, confirme no portal se o "
                    "módulo correspondente ao seu perfil (MEI/CNPJ) e à operação fiscal (venda/NF-e "
                    "ou serviço/NFS-e) está disponível. Se o módulo não estiver disponível, utilize "
                    "o aplicativo oficial NFF ou o Sefaz/SUV/Sistema Federal da prefeitura:\n"
                    "  Android: Google Play Store → 'Nota Fiscal Fácil'\n"
                    "  iOS: App Store → 'Nota Fiscal Fácil'\n\n"
                    "Esta modalidade não utiliza ACBr nem a Central de Notas Fiscais.",
                )
            else:
                # COM CERTIFICADO DIGITAL - Verificar licença antes de usar ACBr/Central
                try:
                    from core.logistica.acesso import exigir_licenca_fiscal, LicencaFiscalInativa
                    exigir_licenca_fiscal()
                except LicencaFiscalInativa as exc:
                    messagebox.showwarning("RECURSO BLOQUEADO", str(exc), parent=self)
                    self._focar_qtd()
                    return
                except Exception as e:
                    messagebox.showerror("Erro de Licença", f"Erro ao verificar licença: {e}", parent=self)
                    self._focar_qtd()
                    return
                
                # COM CERTIFICADO DIGITAL - Usar ACBr/Central (fluxo original)
                operacao = self._construir_operacao_central(venda)
                central = abrir_central_notas_fiscais(
                    self, 
                    getattr(self, 'usuario', ''), 
                    getattr(self, 'role', 'ADMIN'), 
                    operacao
                )
                if central:
                    central.focus_force()
            self._focar_qtd()

        def escolher_voltar_venda():
            try:
                win.destroy()
            except Exception:
                pass
            # Preservar a venda - não faz nada, apenas fecha o pop-up
            # O usuário continua na tela do PDV com os dados da venda
            self._focar_qtd()

        def escolher_nao_imprimir():
            try:
                win.destroy()
            except Exception:
                pass
            # Concluir venda sem imprimir cupom nem abrir portal
            self._focar_qtd()

        # Botão 1: Imprimir cupom não fiscal
        ctk.CTkButton(
            botoes,
            text="🖨️ IMPRIMIR CUPOM NÃO FISCAL",
            height=44,
            font=("Arial", 12, "bold"),
            fg_color="#0ea5e9",
            hover_color="#0284c7",
            command=escolher_cupom_nao_fiscal,
        ).pack(fill="x", pady=(0, 10))

        # Botão 2: Emitir nota fiscal
        ctk.CTkButton(
            botoes,
            text="📋 EMITIR NOTA FISCAL",
            height=44,
            font=("Arial", 12, "bold"),
            fg_color="#8b5cf6",
            hover_color="#7c3aed",
            text_color="#0f1720",
            command=escolher_emitir_nota_fiscal,
        ).pack(fill="x", pady=(0, 10))

        # Botão 3: Voltar à venda
        ctk.CTkButton(
            botoes,
            text="↩️ VOLTAR À VENDA",
            height=44,
            font=("Arial", 12, "bold"),
            fg_color="#f59e0b",
            hover_color="#d97706",
            text_color="#0f1720",
            command=escolher_voltar_venda,
        ).pack(fill="x", pady=(0, 10))

        # Botão 4: Não imprimir
        ctk.CTkButton(
            botoes,
            text="❌ NÃO IMPRIMIR / CONCLUIR SEM CUPOM",
            height=40,
            font=("Arial", 12, "bold"),
            fg_color="#475569",
            hover_color="#64748b",
            command=escolher_nao_imprimir,
        ).pack(fill="x")

        win.bind("<Escape>", lambda _e: fechar_e_focar())
        win.protocol("WM_DELETE_WINDOW", fechar_e_focar)

    def _resumo_fechamento_dia(self, data_base):
        total_vendas = Decimal("0")
        totais = {"DINHEIRO": Decimal("0"), "PIX": Decimal("0"), "CARTAO": Decimal("0")}
        ids_vendas = []

        with get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT id, COALESCE(total, 0), UPPER(COALESCE(forma_pagamento, ''))
                FROM pdv_vendas
                WHERE COALESCE(data, '') = ?
                  AND UPPER(COALESCE(status, 'ABERTO')) = 'ABERTO'
                """,
                (data_base,),
            )
            for venda_id, total, forma in cur.fetchall():
                v = _valor_monetario(total)
                total_vendas += v
                ids_vendas.append(int(venda_id))
                pagamentos = conn.execute(
                    "SELECT metodo_pagamento, valor FROM fluxo_caixa "
                    "WHERE categoria = 'PDV' AND descricao = ? AND tipo = 'ENTRADA'",
                    (f"VENDA BALCAO #{venda_id}",),
                ).fetchall()
                if not pagamentos:
                    pagamentos = [(forma, v)]
                valores = {"DINHEIRO": Decimal("0"), "PIX": Decimal("0"), "CARTAO": Decimal("0")}
                for metodo, valor in pagamentos:
                    m = _normalizar_texto_pagamento(metodo)
                    if "PIX" in m:
                        chave = "PIX"
                    elif "CARTAO" in m or "CREDITO" in m or "DEBITO" in m:
                        chave = "CARTAO"
                    elif "DINHEIRO" in m:
                        chave = "DINHEIRO"
                    else:
                        raise ValueError(f"Pagamento não identificável para a venda #{venda_id}.")
                    valores[chave] += _valor_monetario(valor)
                excesso = sum(valores.values()) - v
                if excesso > 0 and valores["DINHEIRO"] >= excesso:
                    valores["DINHEIRO"] -= excesso
                if sum(valores.values()) != v:
                    raise ValueError(f"Pagamentos divergentes para a venda #{venda_id}.")
                for chave in totais:
                    totais[chave] += valores[chave]

        return {
            "data": data_base,
            "total_vendas": float(total_vendas),
            "dinheiro": float(totais["DINHEIRO"]),
            "pix": float(totais["PIX"]),
            "cartao": float(totais["CARTAO"]),
            "ids_vendas": ids_vendas,
        }

    def _fechamento_de_caixa(self):
        data_base = datetime.now().strftime("%d/%m/%Y")
        try:
            resumo = self._resumo_fechamento_dia(data_base)
        except Exception as exc:
            messagebox.showerror("PDV", f"Falha ao apurar fechamento: {exc}", parent=self)
            return

        if resumo["total_vendas"] <= 0:
            messagebox.showwarning("PDV", "Nao ha vendas do dia para fechamento.", parent=self)
            return

        msg = (
            f"Data: {resumo['data']}\n\n"
            f"Total Dinheiro: {_fmt_moeda(resumo['dinheiro'])}\n"
            f"Total PIX: {_fmt_moeda(resumo['pix'])}\n"
            f"Total Cartao: {_fmt_moeda(resumo['cartao'])}\n"
            f"Total Geral: {_fmt_moeda(resumo['total_vendas'])}\n\n"
            "Confirmar fechamento e encerrar vendas abertas do dia?"
        )
        if not messagebox.askyesno("Fechamento de Caixa", msg, parent=self):
            return

        try:
            with get_db_connection() as conn:
                cur = conn.cursor()
                cur.execute("BEGIN IMMEDIATE")
                marcadores = ",".join("?" for _ in resumo["ids_vendas"])
                ativos = cur.execute(
                    f"SELECT COUNT(*) FROM pdv_vendas WHERE id IN ({marcadores}) "
                    "AND UPPER(COALESCE(status, 'ABERTO')) = 'ABERTO'",
                    resumo["ids_vendas"],
                ).fetchone()[0]
                if ativos != len(resumo["ids_vendas"]):
                    raise ValueError("As vendas do fechamento foram alteradas. Refaça a apuração.")
                descricao = (
                    "FECHAMENTO PDV | "
                    f"Dinheiro: {_fmt_moeda(resumo['dinheiro'])} | "
                    f"PIX: {_fmt_moeda(resumo['pix'])} | "
                    f"Cartao: {_fmt_moeda(resumo['cartao'])}"
                )
                cur.execute(
                    """
                    INSERT INTO financeiro_geral (
                        data_hora, data_referencia, descricao, tipo,
                        total_dinheiro, total_pix, total_cartao, total_geral, detalhe_json
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
                        resumo["data"],
                        descricao,
                        "FECHAMENTO_PDV",
                        resumo["dinheiro"],
                        resumo["pix"],
                        resumo["cartao"],
                        resumo["total_vendas"],
                        json.dumps(resumo, ensure_ascii=False),
                    ),
                )

                cur.execute(
                    """
                    UPDATE pdv_vendas
                    SET status = 'fechado'
                    WHERE id IN ({marcadores})
                      AND UPPER(COALESCE(status, 'ABERTO')) = 'ABERTO'
                    """.format(marcadores=marcadores),
                    resumo["ids_vendas"],
                )
                conn.commit()

            messagebox.showinfo(
                "Fechamento de Caixa",
                f"Fechamento realizado com sucesso. Total: {_fmt_moeda(resumo['total_vendas'])}",
                parent=self,
            )
        except Exception as e:
            messagebox.showerror("PDV", f"Erro no fechamento de caixa: {e}", parent=self)

    def _finalizar_venda(self):
        if self._finalizando_venda:
            return
        if not self._carrinho:
            messagebox.showwarning("PDV", "Adicione ao menos um item para finalizar a venda.", parent=self)
            return
        try:
            self._validar_desconto()
        except ValueError as exc:
            messagebox.showwarning("PDV", str(exc), parent=self)
            return

        total = self._total_liquido()
        if total <= 0:
            messagebox.showwarning("PDV", "Total invalido para finalizacao.", parent=self)
            return

        if not self._pagamentos:
            self._pagamentos.append({"metodo": self._metodo_pagamento, "valor": total})

        total_pago = self._total_pago()
        if total_pago + 1e-6 < total:
            messagebox.showwarning("PDV", f"Pagamento insuficiente. Falta {_fmt_moeda(total - total_pago)}.", parent=self)
            return
        troco = max(_valor_monetario(total_pago) - _valor_monetario(total), Decimal("0"))
        dinheiro = sum(
            (_valor_monetario(p["valor"]) for p in self._pagamentos
             if _normalizar_texto_pagamento(p.get("metodo")) == "DINHEIRO"),
            Decimal("0"),
        )
        if troco > dinheiro:
            messagebox.showwarning("PDV", "O troco não pode exceder o pagamento em dinheiro.", parent=self)
            return

        self._alternar_estado_finalizacao(True)
        tem_logistica = False
        try:
            venda = self._snapshot_venda()
            with get_db_connection() as conn:
                cur = conn.cursor()
                cur.execute("BEGIN IMMEDIATE")
                tem_logistica = bool(
                    cur.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='operacoes_logisticas' LIMIT 1"
                    ).fetchone()
                )
                if tem_logistica:
                    possui_frete_ou_rascunho = bool(
                        venda.get("frete_operation_id")
                        or venda.get("frete_envio_id")
                        or str(venda.get("frete_modalidade") or "").upper() == "TRANSPORTADORA"
                    )
                    if not possui_frete_ou_rascunho and venda.get("draft_operation_id"):
                        possui_frete_ou_rascunho = bool(
                            cur.execute(
                                "SELECT 1 FROM operacoes_logisticas "
                                "WHERE source_type='PDV' AND source_id IS NULL "
                                "AND draft_operation_id=? AND state NOT IN ('FALHA', 'CANCELADO') LIMIT 1",
                                (venda["draft_operation_id"],),
                            ).fetchone()
                        )
                    if possui_frete_ou_rascunho:
                        from core.logistica.pdv_integration import validar_finalizacao_pdv

                        validar_finalizacao_pdv(conn, venda)

                cols_vendas = {
                    str(row[1]).lower()
                    for row in cur.execute("PRAGMA table_info(pdv_vendas)").fetchall()
                }
                if {"frete", "frete_modalidade", "frete_envio_id"} <= cols_vendas:
                    cur.execute(
                        """
                        INSERT INTO pdv_vendas (data, total, forma_pagamento, status, frete, frete_modalidade, frete_envio_id)
                        VALUES (?, ?, ?, 'aberto', ?, ?, ?)
                        """,
                        (
                            venda["date_only"],
                            venda["total"],
                            venda.get("forma_pagamento") or "DINHEIRO",
                            float(venda.get("frete") or 0.0),
                            str(venda.get("frete_modalidade") or "RETIRADA"),
                            venda.get("frete_envio_id"),
                        ),
                    )
                else:
                    cur.execute(
                        """
                        INSERT INTO pdv_vendas (data, total, forma_pagamento, status)
                        VALUES (?, ?, ?, 'aberto')
                        """,
                        (venda["date_only"], venda["total"], venda.get("forma_pagamento") or "DINHEIRO"),
                    )
                venda_id = int(cur.lastrowid or 0)
                if venda_id <= 0:
                    raise RuntimeError("Falha ao gerar identificador da venda.")
                venda["sale_id"] = venda_id
                venda["daily_seq"] = int(cur.execute(
                    "SELECT COUNT(*) FROM pdv_vendas WHERE COALESCE(data, '') = ?", (venda["date_only"],)
                ).fetchone()[0])

                for item in self._carrinho:
                    cur.execute(
                        """
                        INSERT INTO pdv_itens (venda_id, produto_id, nome_produto, quantidade, preco_unitario, total_item)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            venda_id,
                            item["produto_id"],
                            item["nome_produto"],
                            item["quantidade"],
                            item["preco_unitario"],
                            item["total_item"],
                        ),
                    )

                    if item["produto_id"] > 0:
                        cur.execute(
                            "UPDATE produtos SET estoque = COALESCE(estoque, 0) - ? "
                            "WHERE id = ? AND COALESCE(estoque, 0) >= ?",
                            (item["quantidade"], item["produto_id"], item["quantidade"]),
                        )
                        if cur.rowcount != 1:
                            raise ValueError(f"Estoque insuficiente ou produto indisponível: {item['nome_produto']}")

                troco_restante = troco
                for pag in self._pagamentos:
                    valor_fluxo = _valor_monetario(pag.get("valor"))
                    if _normalizar_texto_pagamento(pag.get("metodo")) == "DINHEIRO":
                        abatimento = min(valor_fluxo, troco_restante)
                        valor_fluxo -= abatimento
                        troco_restante -= abatimento
                    if valor_fluxo == 0:
                        continue
                    descricao_fluxo = f"VENDA BALCAO #{venda_id}"
                    cur.execute(
                        """
                        INSERT INTO fluxo_caixa (data, descricao, tipo, valor, categoria, metodo_pagamento)
                        VALUES (?, ?, 'ENTRADA', ?, ?, ?)
                        """,
                        (
                            datetime.now().strftime("%d/%m/%Y"),
                            descricao_fluxo,
                            float(valor_fluxo),
                            "PDV",
                            str(pag.get("metodo") or "DINHEIRO"),
                        ),
                    )

                if tem_logistica and venda.get("frete_operation_id") and venda.get("frete_envio_id"):
                    from core.logistica.repository import vincular_operacao_a_venda

                    vincular_operacao_a_venda(venda["frete_operation_id"], venda_id, conn=conn)
                    cols_envio = {
                        str(row[1]).lower()
                        for row in cur.execute("PRAGMA table_info(envios)").fetchall()
                    }
                    if "source_id" in cols_envio:
                        cur.execute(
                            "UPDATE envios SET source_id = ? "
                            "WHERE id = ? AND source_type = 'PDV' AND (source_id IS NULL OR source_id = ?)",
                            (venda_id, int(venda["frete_envio_id"]), venda_id),
                        )

                cur.execute(
                    "CREATE TABLE IF NOT EXISTS pdv_documentos_venda "
                    "(venda_id INTEGER PRIMARY KEY, dados_json TEXT NOT NULL)"
                )
                cur.execute(
                    "INSERT INTO pdv_documentos_venda (venda_id, dados_json) VALUES (?, ?)",
                    (venda_id, json.dumps(venda, ensure_ascii=False)),
                )
                conn.commit()
        except Exception as e:
            messagebox.showerror("PDV", f"Erro ao finalizar venda: {e}", parent=self)
            return
        finally:
            self._alternar_estado_finalizacao(False)

        if tem_logistica and venda.get("draft_operation_id") and venda.get("frete_operation_id"):
            try:
                from core.logistica.pdv_integration import concluir_rascunho_pdv

                concluir_rascunho_pdv(
                    str(venda["draft_operation_id"]),
                    owner_token=str(venda.get("frete_claim_token") or ""),
                    fencing_version=venda.get("frete_claim_version") or None,
                )
            except Exception:
                pass

        self._ultima_venda = venda
        self._limpar_venda()
        if hasattr(self, "_atualizar_estado_acoes_pos_venda"):
            self._atualizar_estado_acoes_pos_venda(True)
        elif hasattr(self, "btn_imprimir_cupom"):
            self.btn_imprimir_cupom.configure(state="normal")

        if bool(getattr(self, "tk", None)) and hasattr(self, "_exibir_opcoes_pos_venda"):
            self._exibir_opcoes_pos_venda(venda)
            return

        messagebox.showinfo(
            "PDV",
            f"Venda #{venda_id} finalizada com sucesso.\n"
            f"Sequencia do dia: {int(venda.get('daily_seq') or 0):03d}\n"
            f"Total: {_fmt_moeda(venda['total'])}\n"
            f"Pago: {_fmt_moeda(venda.get('total_pago') or 0)}\n"
            f"Troco: {_fmt_moeda(venda.get('troco') or 0)}",
            parent=self,
        )
        self._focar_qtd()
