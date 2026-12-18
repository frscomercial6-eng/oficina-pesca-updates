# -*- coding: utf-8 -*-
"""
Central Única de Notas Fiscais - FRS Oficina 1.0.68
Tela unificada para visualização, consulta, cancelamento, histórico, 
preparação e emissão de todas as notas fiscais
(NF-e 55, NFC-e 65, NFS-e) de todos os estabelecimentos.
"""

import customtkinter as ctk
import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog
import sqlite3
import os
import json
import threading
import webbrowser
import base64
import tempfile
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any

from config import CAMINHO_BANCO, get_db_connection
from configuracao_fiscal import (
    consultar_nota_fiscal,
    inutilizar_numero_fiscal,
    _listar_notas_fiscais,
    _buscar_nota_por_chave_ou_numero,
    _carregar_estabelecimento_padrao,
    _salvar_estabelecimento_fiscal,
    tentar_enviar_venda,
    _obter_estabelecimento_ativo_para_venda,
    carregar_configuracao_fiscal,
)
from validador_fiscal import (
    obter_cliente_por_id, 
    obter_cliente_por_nome_telefone,
    validar_pre_emissao_nota,
    formatar_mensagem_bloqueio_emissao,
)
from core.fiscal.acbr_lib_nfse import ACBrLibNFSe
from core.fiscal.acbr_lib_nfe import ACBrLibNFe


class CentralNotasFiscais(ctk.CTkToplevel):
    # Controle de instância única
    _instancia_ativa = None

    def __init__(self, master=None, usuario="", role="ADMIN", 
                 operacao_origem: Optional[Dict[str, Any]] = None):
        super().__init__(master)
        self.usuario = usuario
        self.role = role
        self.operacao_origem = operacao_origem  # Dados da operação (PDV/OS) para emissão
        self.title("Central Única de Notas Fiscais - FRS Oficina")
        self.geometry("1200x700")
        self.minsize(1000, 600)
        
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        
        # Garantir janela na frente e com foco
        self.after(100, self._garantir_foco_e_frente)
        
        # Registrar instância ativa
        CentralNotasFiscais._instancia_ativa = self
        
        # Estado
        self.notas_cache: List[Dict[str, Any]] = []
        self.estabelecimentos_cache: List[Dict[str, Any]] = []
        self.filtro_atual = {}
        self.nota_selecionada: Optional[Dict[str, Any]] = None
        self._carregando = False
        
        # Estado para preparação de nova nota
        self.preparando_nova_nota = False
        self.dados_preparacao: Optional[Dict[str, Any]] = None
        
        self._carregar_estabelecimentos()
        self._criar_interface()
        self._aplicar_filtros_iniciais()
        
        # Se veio dados de operação, preparar nova nota
        if self.operacao_origem:
            self.after(200, lambda: self._preparar_nova_nota_da_operacao(self.operacao_origem))
        else:
            self._carregar_notas()

    def _garantir_foco_e_frente(self):
        """Garante que a janela abra na frente e receba foco, permitindo minimize/maximize/restore normal."""
        try:
            # Colocar no topo temporariamente para garantir visibilidade
            self.attributes("-topmost", True)
            self.lift()
            self.focus_force()
            # Remover topmost após breve momento para permitir comportamento normal de janela
            self.after(200, lambda: self.attributes("-topmost", False))
        except Exception:
            pass

    @classmethod
    def obter_instancia_ativa(cls):
        """Retorna a instância ativa da Central, se houver."""
        try:
            if cls._instancia_ativa and cls._instancia_ativa.winfo_exists():
                return cls._instancia_ativa
        except Exception:
            pass
        return None

    def _carregar_estabelecimentos(self):
        """Carrega lista de estabelecimentos fiscais ativos."""
        try:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT id, codigo, razao_social, nome_fantasia, cnpj, ativo FROM estabelecimentos_fiscais WHERE ativo = 1 ORDER BY codigo"
                )
                self.estabelecimentos_cache = [
                    dict(zip([d[0] for d in cursor.description], row))
                    for row in cursor.fetchall()
                ]
        except Exception:
            self.estabelecimentos_cache = []

    def _criar_interface(self):
        # Layout principal
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)
        
        # Tabview principal: Lista | Nova Nota
        self.tabview = ctk.CTkTabview(self, fg_color="#0f172a")
        self.tabview.grid(row=0, column=0, sticky="nsew", padx=10, pady=10)
        
        self.tab_lista = self.tabview.add("📋 Lista de Notas")
        self.tab_nova = self.tabview.add("📝 Nova Nota")
        
        # Configurar tabs
        self.tab_lista.grid_columnconfigure(0, weight=1)
        self.tab_lista.grid_rowconfigure(1, weight=1)
        self.tab_nova.grid_columnconfigure(0, weight=1)
        self.tab_nova.grid_rowconfigure(0, weight=1)
        
        # Bind mudança de tab
        self.tabview.configure(command=self._on_tab_change)
        
        # ========== TAB LISTA ==========
        self._criar_tab_lista()
        
        # ========== TAB NOVA NOTA ==========
        self._criar_tab_nova_nota()
        
        # Se está preparando nota, ir direto para tab Nova Nota
        if self.preparando_nova_nota:
            self.tabview.set("📝 Nova Nota")

    def _on_tab_change(self):
        """Callback quando muda de tab."""
        tab_atual = self.tabview.get()
        if tab_atual == "📋 Lista de Notas":
            self._carregar_notas()
        elif tab_atual == "📝 Nova Nota" and self.preparando_nova_nota:
            self._atualizar_formulario_preparacao()

    def _criar_tab_lista(self):
        """Cria a aba de listagem de notas (interface original)."""
        # Configurar grid da tab_lista: coluna 0 = sidebar (fixa), coluna 1 = conteúdo (expansível)
        self.tab_lista.grid_columnconfigure(0, weight=0, minsize=280)
        self.tab_lista.grid_columnconfigure(1, weight=1)
        self.tab_lista.grid_rowconfigure(0, weight=0)  # toolbar
        self.tab_lista.grid_rowconfigure(1, weight=1)  # grid + sidebar
        self.tab_lista.grid_rowconfigure(2, weight=0)  # detalhes
        
        # Toolbar superior - spanning both columns
        toolbar = ctk.CTkFrame(self.tab_lista, fg_color="#1e293b", height=50)
        toolbar.grid(row=0, column=0, columnspan=2, sticky="ew", padx=0, pady=0)
        toolbar.grid_propagate(False)
        toolbar.grid_columnconfigure(3, weight=1)

        ctk.CTkLabel(
            toolbar,
            text="📋 Notas Fiscais",
            font=("Arial", 18, "bold"),
            text_color="orange"
        ).grid(row=0, column=0, padx=20, pady=10, sticky="w")

        self.lbl_total_notas = ctk.CTkLabel(
            toolbar,
            text="0 notas",
            font=("Arial", 12),
            text_color="#9ca3af"
        )
        self.lbl_total_notas.grid(row=0, column=1, padx=10, pady=10, sticky="w")

        # Botões de ação principais
        frame_acoes = ctk.CTkFrame(toolbar, fg_color="transparent")
        frame_acoes.grid(row=0, column=3, padx=20, pady=5, sticky="e")

        ctk.CTkButton(
            frame_acoes,
            text="🔍 Consultar SEFAZ/Prefeitura",
            command=self._consultar_nota_selecionada,
            fg_color="#3b82f6",
            hover_color="#2563eb",
            width=180
        ).pack(side="left", padx=3)

        ctk.CTkButton(
            frame_acoes,
            text="📄 Ver XML",
            command=self._ver_xml_nota,
            fg_color="#8b5cf6",
            hover_color="#7c3aed",
            width=120
        ).pack(side="left", padx=3)

        ctk.CTkButton(
            frame_acoes,
            text="📑 Ver PDF/DANFE",
            command=self._ver_pdf_nota,
            fg_color="#ec4899",
            hover_color="#db2777",
            width=130
        ).pack(side="left", padx=3)

        ctk.CTkButton(
            frame_acoes,
            text="❌ Cancelar",
            command=self._cancelar_nota_selecionada,
            fg_color="#ef4444",
            hover_color="#dc2626",
            width=120
        ).pack(side="left", padx=3)

        ctk.CTkButton(
            frame_acoes,
            text="🕐 Histórico",
            command=self._ver_historico_nota,
            fg_color="#6366f1",
            hover_color="#4f46e5",
            width=110
        ).pack(side="left", padx=3)

        # Sidebar de filtros (agora à ESQUERDA, coluna 0)
        self._criar_sidebar_filtros()

        # Grid de notas (Treeview) - coluna 1
        frame_grid = ctk.CTkFrame(self.tab_lista, fg_color="#0f172a")
        frame_grid.grid(row=1, column=1, sticky="nsew", padx=10, pady=(0, 10))
        frame_grid.grid_columnconfigure(0, weight=1)
        frame_grid.grid_rowconfigure(0, weight=1)

        # Style para Treeview
        style = ttk.Style()
        style.theme_use("default")
        style.configure("Custom.Treeview",
            background="#1e293b",
            foreground="#e2e8f0",
            fieldbackground="#1e293b",
            borderwidth=0,
            rowheight=28,
            font=("Segoe UI", 9))
        style.configure("Custom.Treeview.Heading",
            background="#0f172a",
            foreground="#94a3b8",
            font=("Segoe UI", 9, "bold"),
            borderwidth=1)
        style.map("Custom.Treeview",
            background=[("selected", "#3b82f6")],
            foreground=[("selected", "white")])

        colunas = ("tipo", "modelo", "serie", "numero", "chave", "data_emissao", 
                   "cliente", "valor_total", "situacao", "protocolo", "estabelecimento")
        
        self.tree = ttk.Treeview(
            frame_grid,
            columns=colunas,
            show="headings",
            style="Custom.Treeview",
            selectmode="browse"
        )
        
        # Configurar colunas
        self.tree.heading("tipo", text="Tipo")
        self.tree.heading("modelo", text="Modelo")
        self.tree.heading("serie", text="Série")
        self.tree.heading("numero", text="Número")
        self.tree.heading("chave", text="Chave de Acesso")
        self.tree.heading("data_emissao", text="Emissão")
        self.tree.heading("cliente", text="Cliente")
        self.tree.heading("valor_total", text="Valor Total")
        self.tree.heading("situacao", text="Situação")
        self.tree.heading("protocolo", text="Protocolo")
        self.tree.heading("estabelecimento", text="Estabelecimento")

        self.tree.column("tipo", width=80, anchor="center")
        self.tree.column("modelo", width=70, anchor="center")
        self.tree.column("serie", width=60, anchor="center")
        self.tree.column("numero", width=80, anchor="center")
        self.tree.column("chave", width=180)
        self.tree.column("data_emissao", width=100, anchor="center")
        self.tree.column("cliente", width=180)
        self.tree.column("valor_total", width=100, anchor="e")
        self.tree.column("situacao", width=110, anchor="center")
        self.tree.column("protocolo", width=120, anchor="center")
        self.tree.column("estabelecimento", width=150)

        # Scrollbars
        vsb = ttk.Scrollbar(frame_grid, orient="vertical", command=self.tree.yview)
        hsb = ttk.Scrollbar(frame_grid, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")

        frame_grid.grid_columnconfigure(0, weight=1)
        frame_grid.grid_rowconfigure(0, weight=1)

        # Bind eventos
        self.tree.bind("<<TreeviewSelect>>", self._on_nota_selecionada)
        self.tree.bind("<Double-1>", lambda e: self._ver_detalhes_nota())

        # Tags para cores de situação
        self.tree.tag_configure("autorizada", foreground="#22c55e")
        self.tree.tag_configure("pendente", foreground="#f59e0b")
        self.tree.tag_configure("rejeitada", foreground="#ef4444")
        self.tree.tag_configure("cancelada", foreground="#6b7280")
        self.tree.tag_configure("erro_cancelamento", foreground="#f97316")
        self.tree.tag_configure("inutilizada", foreground="#6366f1")

        # Painel de detalhes inferior - coluna 1
        self.frame_detalhes = ctk.CTkFrame(self.tab_lista, fg_color="#1e293b", height=180)
        self.frame_detalhes.grid(row=2, column=1, sticky="ew", padx=10, pady=(0, 10))
        self.frame_detalhes.grid_propagate(False)
        self.frame_detalhes.grid_columnconfigure(1, weight=1)
        self.frame_detalhes.grid_remove()  # Inicialmente oculto

        self._criar_painel_detalhes()

    def _criar_sidebar_filtros(self):
        """Cria a sidebar de filtros à ESQUERDA da tab Lista, com rolagem para acesso a todos os itens."""
        # Frame lateral para filtros - coluna 0 (esquerda)
        # Usar ScrollableFrame para garantir acesso a todos os botões
        self.sidebar = ctk.CTkScrollableFrame(
            self.tab_lista, 
            width=280, 
            fg_color="#1a1a2e", 
            corner_radius=0,
            label_text="📋 Central de Notas Fiscais",
            label_font=("Arial", 16, "bold"),
            label_fg_color="orange",
            label_text_color="white"
        )
        self.sidebar.grid(row=1, column=0, rowspan=2, sticky="nsew", padx=(0, 5), pady=(0, 10))
        # CTkScrollableFrame não aceita argumentos no grid_propagate
        self.sidebar.grid_columnconfigure(0, weight=1)

        # Subtítulo
        ctk.CTkLabel(
            self.sidebar,
            text="Filtros e Ações",
            font=("Arial", 11),
            text_color="#9ca3af"
        ).grid(row=0, column=0, padx=15, pady=(5, 15), sticky="w")

        # Separador
        ctk.CTkFrame(self.sidebar, height=1, fg_color="#2d2d44").grid(row=1, column=0, sticky="ew", padx=10)

        # Estabelecimento
        ctk.CTkLabel(self.sidebar, text="Estabelecimento:", font=("Arial", 11, "bold"), text_color="white").grid(row=2, column=0, padx=15, pady=(10, 2), sticky="w")
        self.cmb_estabelecimento = ctk.CTkComboBox(
            self.sidebar,
            values=[f"{e['codigo']} - {e['nome_fantasia'] or e['razao_social']}" for e in self.estabelecimentos_cache] or ["(nenhum)"],
            command=self._on_filtro_change
        )
        self.cmb_estabelecimento.grid(row=3, column=0, padx=15, pady=(0, 8), sticky="ew")

        # Tipo de Documento
        ctk.CTkLabel(self.sidebar, text="Tipo Documento:", font=("Arial", 11, "bold"), text_color="white").grid(row=4, column=0, padx=15, pady=(5, 2), sticky="w")
        self.cmb_tipo_documento = ctk.CTkComboBox(
            self.sidebar,
            values=["Todos", "NF-e (55)", "NFC-e (65)", "NFS-e"],
            command=self._on_filtro_change
        )
        self.cmb_tipo_documento.set("Todos")
        self.cmb_tipo_documento.grid(row=5, column=0, padx=15, pady=(0, 8), sticky="ew")

        # Situação
        ctk.CTkLabel(self.sidebar, text="Situação:", font=("Arial", 11, "bold"), text_color="white").grid(row=6, column=0, padx=15, pady=(5, 2), sticky="w")
        self.cmb_situacao = ctk.CTkComboBox(
            self.sidebar,
            values=["Todas", "autorizada", "pendente", "rejeitada", "cancelada", "erro_cancelamento", "inutilizada"],
            command=self._on_filtro_change
        )
        self.cmb_situacao.set("Todas")
        self.cmb_situacao.grid(row=7, column=0, padx=15, pady=(0, 8), sticky="ew")

        # Período
        ctk.CTkLabel(self.sidebar, text="Período:", font=("Arial", 11, "bold"), text_color="white").grid(row=8, column=0, padx=15, pady=(5, 2), sticky="w")
        
        frame_periodo = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        frame_periodo.grid(row=9, column=0, padx=15, pady=(0, 8), sticky="ew")
        frame_periodo.grid_columnconfigure((0, 1), weight=1)

        ctk.CTkLabel(frame_periodo, text="Início:", font=("Arial", 10), text_color="white").grid(row=0, column=0, sticky="w")
        self.entry_data_ini = ctk.CTkEntry(frame_periodo, placeholder_text="DD/MM/AAAA", width=100)
        self.entry_data_ini.grid(row=1, column=0, padx=(0, 5), sticky="ew")
        self.entry_data_ini.bind("<KeyRelease>", lambda e: self._on_filtro_change())

        ctk.CTkLabel(frame_periodo, text="Fim:", font=("Arial", 10), text_color="white").grid(row=0, column=1, sticky="w")
        self.entry_data_fim = ctk.CTkEntry(frame_periodo, placeholder_text="DD/MM/AAAA", width=100)
        self.entry_data_fim.grid(row=1, column=1, padx=(5, 0), sticky="ew")
        self.entry_data_fim.bind("<KeyRelease>", lambda e: self._on_filtro_change())

        # Cliente/Busca
        ctk.CTkLabel(self.sidebar, text="Buscar (Cliente/CNPJ/Chave):", font=("Arial", 11, "bold"), text_color="white").grid(row=10, column=0, padx=15, pady=(10, 2), sticky="w")
        self.entry_busca = ctk.CTkEntry(self.sidebar, placeholder_text="Digite para filtrar...")
        self.entry_busca.grid(row=11, column=0, padx=15, pady=(0, 8), sticky="ew")
        self.entry_busca.bind("<KeyRelease>", lambda e: self._on_filtro_change())

        # Número/Serie
        frame_num = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        frame_num.grid(row=12, column=0, padx=15, pady=(5, 8), sticky="ew")
        frame_num.grid_columnconfigure((0, 1), weight=1)
        
        ctk.CTkLabel(frame_num, text="Série:", font=("Arial", 10), text_color="white").grid(row=0, column=0, sticky="w")
        self.entry_serie = ctk.CTkEntry(frame_num, placeholder_text="Série", width=60)
        self.entry_serie.grid(row=1, column=0, padx=(0, 5), sticky="ew")
        self.entry_serie.bind("<KeyRelease>", lambda e: self._on_filtro_change())

        ctk.CTkLabel(frame_num, text="Número:", font=("Arial", 10), text_color="white").grid(row=0, column=1, sticky="w")
        self.entry_numero = ctk.CTkEntry(frame_num, placeholder_text="Número", width=80)
        self.entry_numero.grid(row=1, column=1, padx=(5, 0), sticky="ew")
        self.entry_numero.bind("<KeyRelease>", lambda e: self._on_filtro_change())

        # Botões de ação na sidebar
        ctk.CTkFrame(self.sidebar, height=1, fg_color="#2d2d44").grid(row=13, column=0, sticky="ew", padx=10, pady=10)

        ctk.CTkButton(
            self.sidebar,
            text="🔄 Atualizar",
            command=self._carregar_notas,
            fg_color="#3b82f6",
            hover_color="#2563eb"
        ).grid(row=14, column=0, padx=15, pady=3, sticky="ew")

        ctk.CTkButton(
            self.sidebar,
            text="🧹 Limpar Filtros",
            command=self._limpar_filtros,
            fg_color="#6b7280",
            hover_color="#4b5563"
        ).grid(row=15, column=0, padx=15, pady=3, sticky="ew")

        ctk.CTkButton(
            self.sidebar,
            text="📥 Exportar CSV",
            command=self._exportar_csv,
            fg_color="#059669",
            hover_color="#047857"
        ).grid(row=16, column=0, padx=15, pady=3, sticky="ew")

        # Status bar na sidebar
        self.lbl_status_sidebar = ctk.CTkLabel(
            self.sidebar,
            text="Pronto",
            font=("Arial", 9),
            text_color="#9ca3af"
        )
        self.lbl_status_sidebar.grid(row=17, column=0, padx=15, pady=10, sticky="w")

    def _criar_tab_nova_nota(self):
        """Cria a aba de preparação e emissão de nova nota fiscal."""
        # Frame principal com scroll
        self.frame_preparacao = ctk.CTkScrollableFrame(self.tab_nova, fg_color="#0f172a")
        self.frame_preparacao.grid(row=0, column=0, sticky="nsew", padx=20, pady=20)
        self.frame_preparacao.grid_columnconfigure(0, weight=1)
        
        # Título
        ctk.CTkLabel(
            self.frame_preparacao,
            text="📝 Preparar Nova Nota Fiscal",
            font=("Arial", 20, "bold"),
            text_color="orange"
        ).grid(row=0, column=0, padx=10, pady=(10, 5), sticky="w")
        
        ctk.CTkLabel(
            self.frame_preparacao,
            text="Revise os dados da operação e clique em EMITIR NOTA FISCAL",
            font=("Arial", 11),
            text_color="#9ca3af"
        ).grid(row=1, column=0, padx=10, pady=(0, 15), sticky="w")
        
        # Separador
        ctk.CTkFrame(self.frame_preparacao, height=1, fg_color="#2d2d44").grid(row=2, column=0, sticky="ew", padx=10, pady=5)
        
        # --- Origem da Operação ---
        self.frame_origem = ctk.CTkFrame(self.frame_preparacao, fg_color="#1e293b", corner_radius=10)
        self.frame_origem.grid(row=3, column=0, sticky="ew", padx=10, pady=5)
        self.frame_origem.grid_columnconfigure(1, weight=1)
        
        ctk.CTkLabel(
            self.frame_origem,
            text="📌 Origem da Operação",
            font=("Arial", 13, "bold"),
            text_color="white"
        ).grid(row=0, column=0, columnspan=2, padx=15, pady=(10, 5), sticky="w")
        
        self.lbl_origem_tipo = ctk.CTkLabel(self.frame_origem, text="Tipo: -", font=("Arial", 11), text_color="#9ca3af")
        self.lbl_origem_tipo.grid(row=1, column=0, padx=15, pady=2, sticky="w")
        
        self.lbl_origem_id = ctk.CTkLabel(self.frame_origem, text="ID: -", font=("Arial", 11), text_color="#9ca3af")
        self.lbl_origem_id.grid(row=1, column=1, padx=15, pady=2, sticky="w")
        
        # Botão voltar para operação
        self.btn_voltar_origem = ctk.CTkButton(
            self.frame_origem,
            text="↩ Voltar à Operação",
            command=self._voltar_operacao_origem,
            fg_color="#6b7280",
            hover_color="#4b5563",
            width=150
        )
        self.btn_voltar_origem.grid(row=2, column=0, columnspan=2, padx=15, pady=(5, 10), sticky="ew")
        self.btn_voltar_origem.grid_remove()  # Inicialmente oculto
        
        # --- Estabelecimento Emissor ---
        self.frame_estab = ctk.CTkFrame(self.frame_preparacao, fg_color="#1e293b", corner_radius=10)
        self.frame_estab.grid(row=4, column=0, sticky="ew", padx=10, pady=5)
        self.frame_estab.grid_columnconfigure(1, weight=1)
        
        ctk.CTkLabel(
            self.frame_estab,
            text="🏪 Estabelecimento Emissor",
            font=("Arial", 13, "bold"),
            text_color="white"
        ).grid(row=0, column=0, columnspan=2, padx=15, pady=(10, 5), sticky="w")
        
        ctk.CTkLabel(self.frame_estab, text="Estabelecimento:", font=("Arial", 11, "bold"), text_color="white").grid(row=1, column=0, padx=15, pady=5, sticky="w")
        self.cmb_estab_emissor = ctk.CTkComboBox(
            self.frame_estab,
            values=[f"{e['codigo']} - {e['nome_fantasia'] or e['razao_social']}" for e in self.estabelecimentos_cache] or ["(nenhum)"],
            command=self._on_estab_emissor_change
        )
        self.cmb_estab_emissor.grid(row=1, column=1, padx=15, pady=5, sticky="ew")
        
        # Modalidade fiscal
        ctk.CTkLabel(self.frame_estab, text="Modalidade:", font=("Arial", 11, "bold"), text_color="white").grid(row=2, column=0, padx=15, pady=5, sticky="w")
        self.cmb_modalidade = ctk.CTkComboBox(
            self.frame_estab,
            values=["NF-e (55)", "NFC-e (65)", "NFS-e"],
            command=self._on_modalidade_change
        )
        self.cmb_modalidade.set("NF-e (55)")
        self.cmb_modalidade.grid(row=2, column=1, padx=15, pady=5, sticky="ew")
        
        # --- Dados do Cliente ---
        self.frame_cliente = ctk.CTkFrame(self.frame_preparacao, fg_color="#1e293b", corner_radius=10)
        self.frame_cliente.grid(row=5, column=0, sticky="ew", padx=10, pady=5)
        self.frame_cliente.grid_columnconfigure(1, weight=1)
        self.frame_cliente.grid_columnconfigure(3, weight=1)
        
        ctk.CTkLabel(
            self.frame_cliente,
            text="👤 Dados do Cliente",
            font=("Arial", 13, "bold"),
            text_color="white"
        ).grid(row=0, column=0, columnspan=4, padx=15, pady=(10, 5), sticky="w")
        
        # Linha 1: Nome
        ctk.CTkLabel(self.frame_cliente, text="Nome/Razão Social:", font=("Arial", 11, "bold"), text_color="white").grid(row=1, column=0, padx=15, pady=5, sticky="w")
        self.entry_cliente_nome = ctk.CTkEntry(self.frame_cliente, placeholder_text="Nome do cliente", width=300)
        self.entry_cliente_nome.grid(row=1, column=1, columnspan=3, padx=15, pady=5, sticky="ew")
        
        # Linha 2: CPF/CNPJ
        ctk.CTkLabel(self.frame_cliente, text="CPF/CNPJ:", font=("Arial", 11, "bold"), text_color="white").grid(row=2, column=0, padx=15, pady=5, sticky="w")
        self.entry_cliente_cnpj = ctk.CTkEntry(self.frame_cliente, placeholder_text="00.000.000/0000-00 ou 000.000.000-00", width=200)
        self.entry_cliente_cnpj.grid(row=2, column=1, padx=15, pady=5, sticky="ew")
        
        # Botão buscar/corrigir cliente
        self.btn_buscar_cliente = ctk.CTkButton(
            self.frame_cliente,
            text="🔍 Buscar/Corrigir Cliente",
            command=self._abrir_busca_cliente,
            fg_color="#3b82f6",
            hover_color="#2563eb",
            width=160
        )
        self.btn_buscar_cliente.grid(row=2, column=2, padx=15, pady=5, sticky="ew")
        
        # Linha 3: Endereço
        ctk.CTkLabel(self.frame_cliente, text="Endereço:", font=("Arial", 11, "bold"), text_color="white").grid(row=3, column=0, padx=15, pady=5, sticky="w")
        self.entry_cliente_endereco = ctk.CTkEntry(self.frame_cliente, placeholder_text="Logradouro, Número, Complemento", width=300)
        self.entry_cliente_endereco.grid(row=3, column=1, columnspan=3, padx=15, pady=5, sticky="ew")
        
        # Linha 4: Bairro, Cidade, UF, CEP
        ctk.CTkLabel(self.frame_cliente, text="Bairro:", font=("Arial", 11, "bold"), text_color="white").grid(row=4, column=0, padx=15, pady=5, sticky="w")
        self.entry_cliente_bairro = ctk.CTkEntry(self.frame_cliente, placeholder_text="Bairro", width=150)
        self.entry_cliente_bairro.grid(row=4, column=1, padx=15, pady=5, sticky="ew")
        
        ctk.CTkLabel(self.frame_cliente, text="Cidade:", font=("Arial", 11, "bold"), text_color="white").grid(row=4, column=2, padx=15, pady=5, sticky="w")
        self.entry_cliente_cidade = ctk.CTkEntry(self.frame_cliente, placeholder_text="Cidade", width=150)
        self.entry_cliente_cidade.grid(row=4, column=3, padx=15, pady=5, sticky="ew")
        
        ctk.CTkLabel(self.frame_cliente, text="UF:", font=("Arial", 11, "bold"), text_color="white").grid(row=5, column=0, padx=15, pady=5, sticky="w")
        self.entry_cliente_uf = ctk.CTkEntry(self.frame_cliente, placeholder_text="UF", width=60)
        self.entry_cliente_uf.grid(row=5, column=1, padx=15, pady=5, sticky="ew")
        
        ctk.CTkLabel(self.frame_cliente, text="CEP:", font=("Arial", 11, "bold"), text_color="white").grid(row=5, column=2, padx=15, pady=5, sticky="w")
        self.entry_cliente_cep = ctk.CTkEntry(self.frame_cliente, placeholder_text="00000-000", width=120)
        self.entry_cliente_cep.grid(row=5, column=3, padx=15, pady=5, sticky="ew")
        
        # --- Itens da Nota ---
        self.frame_itens = ctk.CTkFrame(self.frame_preparacao, fg_color="#1e293b", corner_radius=10)
        self.frame_itens.grid(row=6, column=0, sticky="ew", padx=10, pady=5)
        self.frame_itens.grid_columnconfigure(0, weight=1)
        
        ctk.CTkLabel(
            self.frame_itens,
            text="📦 Itens da Nota (Produtos/Serviços)",
            font=("Arial", 13, "bold"),
            text_color="white"
        ).grid(row=0, column=0, padx=15, pady=(10, 5), sticky="w")
        
        # Treeview de itens
        frame_itens_grid = ctk.CTkFrame(self.frame_itens, fg_color="transparent")
        frame_itens_grid.grid(row=1, column=0, sticky="ew", padx=15, pady=(0, 10))
        frame_itens_grid.grid_columnconfigure(0, weight=1)
        
        style = ttk.Style()
        style.configure("Itens.Treeview",
            background="#1e293b",
            foreground="#e2e8f0",
            fieldbackground="#1e293b",
            borderwidth=0,
            rowheight=28,
            font=("Segoe UI", 9))
        style.configure("Itens.Treeview.Heading",
            background="#0f172a",
            foreground="#94a3b8",
            font=("Segoe UI", 9, "bold"),
            borderwidth=1)
        
        colunas_itens = ("descricao", "quantidade", "unidade", "valor_unit", "valor_total", "tipo_item")
        self.tree_itens = ttk.Treeview(
            frame_itens_grid,
            columns=colunas_itens,
            show="headings",
            style="Itens.Treeview",
            selectmode="browse",
            height=6
        )
        
        self.tree_itens.heading("descricao", text="Descrição")
        self.tree_itens.heading("quantidade", text="Qtd")
        self.tree_itens.heading("unidade", text="Unid")
        self.tree_itens.heading("valor_unit", text="Vl. Unit.")
        self.tree_itens.heading("valor_total", text="Vl. Total")
        self.tree_itens.heading("tipo_item", text="Tipo")
        
        self.tree_itens.column("descricao", width=300)
        self.tree_itens.column("quantidade", width=60, anchor="center")
        self.tree_itens.column("unidade", width=60, anchor="center")
        self.tree_itens.column("valor_unit", width=100, anchor="e")
        self.tree_itens.column("valor_total", width=100, anchor="e")
        self.tree_itens.column("tipo_item", width=80, anchor="center")
        
        vsb_itens = ttk.Scrollbar(frame_itens_grid, orient="vertical", command=self.tree_itens.yview)
        self.tree_itens.configure(yscrollcommand=vsb_itens.set)
        
        self.tree_itens.grid(row=0, column=0, sticky="nsew")
        vsb_itens.grid(row=0, column=1, sticky="ns")
        
        frame_itens_grid.grid_columnconfigure(0, weight=1)
        
        # Totais
        self.frame_totais = ctk.CTkFrame(self.frame_itens, fg_color="transparent")
        self.frame_totais.grid(row=2, column=0, sticky="ew", padx=15, pady=(0, 10))
        self.frame_totais.grid_columnconfigure((0, 1, 2), weight=1)
        
        self.lbl_total_produtos = ctk.CTkLabel(self.frame_totais, text="Produtos: R$ 0,00", font=("Arial", 11, "bold"), text_color="#3b82f6")
        self.lbl_total_produtos.grid(row=0, column=0, padx=10, pady=5, sticky="w")
        
        self.lbl_total_servicos = ctk.CTkLabel(self.frame_totais, text="Serviços: R$ 0,00", font=("Arial", 11, "bold"), text_color="#ec4899")
        self.lbl_total_servicos.grid(row=0, column=1, padx=10, pady=5, sticky="w")
        
        self.lbl_total_geral = ctk.CTkLabel(self.frame_totais, text="TOTAL: R$ 0,00", font=("Arial", 14, "bold"), text_color="orange")
        self.lbl_total_geral.grid(row=0, column=2, padx=10, pady=5, sticky="e")
        
        # --- Pendências / Validação ---
        self.frame_pendencias = ctk.CTkFrame(self.frame_preparacao, fg_color="#1e293b", corner_radius=10)
        self.frame_pendencias.grid(row=7, column=0, sticky="ew", padx=10, pady=5)
        self.frame_pendencias.grid_columnconfigure(0, weight=1)
        
        ctk.CTkLabel(
            self.frame_pendencias,
            text="⚠ Pendências para Emissão",
            font=("Arial", 13, "bold"),
            text_color="#f59e0b"
        ).grid(row=0, column=0, padx=15, pady=(10, 5), sticky="w")
        
        self.lbl_pendencias = ctk.CTkLabel(
            self.frame_pendencias,
            text="Carregando validações...",
            font=("Arial", 10),
            text_color="#9ca3af",
            justify="left"
        )
        self.lbl_pendencias.grid(row=1, column=0, padx=15, pady=(0, 10), sticky="w")
        
        # --- Botão EMITIR NOTA FISCAL ---
        self.btn_emitir_nota = ctk.CTkButton(
            self.frame_preparacao,
            text="📤 EMITIR NOTA FISCAL",
            command=self._emitir_nota_fiscal_preparada,
            fg_color="#16a085",
            hover_color="#138d75",
            font=("Arial", 16, "bold"),
            height=50,
            width=300
        )
        self.btn_emitir_nota.grid(row=8, column=0, padx=10, pady=20, sticky="ew")
        
        # Botão cancelar preparação
        self.btn_cancelar_prep = ctk.CTkButton(
            self.frame_preparacao,
            text="❌ Cancelar Preparação",
            command=self._cancelar_preparacao,
            fg_color="#ef4444",
            hover_color="#dc2626",
            font=("Arial", 12),
            height=40
        )
        self.btn_cancelar_prep.grid(row=9, column=0, padx=10, pady=(0, 20), sticky="ew")

    def _preparar_nova_nota_da_operacao(self, operacao: Dict[str, Any]):
        """Prepara os dados da nova nota a partir de uma operação (PDV/OS)."""
        self.preparando_nova_nota = True
        self.dados_preparacao = operacao.copy()
        
        # Mudar para tab Nova Nota
        self.tabview.set("📝 Nova Nota")
        
        # Preencher formulário
        self._atualizar_formulario_preparacao()
        
        # Validar pendências
        self._validar_pendencias_preparacao()

    def _atualizar_formulario_preparacao(self):
        """Atualiza o formulário de preparação com os dados carregados."""
        if not self.dados_preparacao:
            return
        
        d = self.dados_preparacao
        
        # Origem
        origem_tipo = d.get("origem_tipo", "Desconhecida")
        origem_id = d.get("origem_id", "")
        self.lbl_origem_tipo.configure(text=f"Tipo: {origem_tipo}")
        self.lbl_origem_id.configure(text=f"ID: {origem_id}")
        
        # Mostrar botão voltar se tiver referência
        if origem_id:
            self.btn_voltar_origem.grid()
        
        # Estabelecimento - selecionar o padrão ou o da operação
        estab_id = d.get("estabelecimento_id", 0)
        if estab_id:
            for i, e in enumerate(self.estabelecimentos_cache):
                if e["id"] == estab_id:
                    self.cmb_estab_emissor.set(f"{e['codigo']} - {e['nome_fantasia'] or e['razao_social']}")
                    break
        elif self.estabelecimentos_cache:
            self.cmb_estab_emissor.set(self.cmb_estab_emissor._values[0])
        
        # Modalidade
        modalidade = d.get("modalidade_fiscal", "nfe")
        if modalidade == "nfse":
            self.cmb_modalidade.set("NFS-e")
        elif modalidade == "nfce":
            self.cmb_modalidade.set("NFC-e (65)")
        else:
            self.cmb_modalidade.set("NF-e (55)")
        
        # Cliente
        cliente = d.get("cliente", {})
        if cliente:
            self.entry_cliente_nome.delete(0, "end")
            self.entry_cliente_nome.insert(0, str(cliente.get("nome", "")))
            
            self.entry_cliente_cnpj.delete(0, "end")
            self.entry_cliente_cnpj.insert(0, str(cliente.get("cpf_cnpj", "")))
            
            endereco_partes = [
                str(cliente.get("rua", "")),
                str(cliente.get("numero", "")),
                str(cliente.get("complemento", ""))
            ]
            self.entry_cliente_endereco.delete(0, "end")
            self.entry_cliente_endereco.insert(0, ", ".join([p for p in endereco_partes if p]))
            
            self.entry_cliente_bairro.delete(0, "end")
            self.entry_cliente_bairro.insert(0, str(cliente.get("bairro", "")))
            
            self.entry_cliente_cidade.delete(0, "end")
            self.entry_cliente_cidade.insert(0, str(cliente.get("cidade", "")))
            
            self.entry_cliente_uf.delete(0, "end")
            self.entry_cliente_uf.insert(0, str(cliente.get("estado", "")))
            
            self.entry_cliente_cep.delete(0, "end")
            self.entry_cliente_cep.insert(0, str(cliente.get("cep", "")))
        
        # Itens
        self.tree_itens.delete(*self.tree_itens.get_children())
        itens = d.get("itens", [])
        total_produtos = 0.0
        total_servicos = 0.0
        
        for item in itens:
            desc = str(item.get("descricao") or item.get("produto") or "")
            qtd = float(item.get("quantidade") or item.get("qtd") or 0)
            unid = str(item.get("unidade") or "UN")
            vl_unit = float(item.get("valor_unitario") or item.get("preco") or 0)
            vl_total = qtd * vl_unit
            tipo = "Produto" if str(item.get("tipo") or "").lower() in ("produto", "mercadoria", "p") else "Serviço"
            
            if tipo == "Produto":
                total_produtos += vl_total
            else:
                total_servicos += vl_total
            
            self.tree_itens.insert("", "end", values=(
                desc[:80], f"{qtd:.2f}", unid, f"R$ {vl_unit:.2f}".replace(".", ","), 
                f"R$ {vl_total:.2f}".replace(".", ","), tipo
            ))
        
        total_geral = total_produtos + total_servicos
        self.lbl_total_produtos.configure(text=f"Produtos: R$ {total_produtos:.2f}".replace(".", ","))
        self.lbl_total_servicos.configure(text=f"Serviços: R$ {total_servicos:.2f}".replace(".", ","))
        self.lbl_total_geral.configure(text=f"TOTAL: R$ {total_geral:.2f}".replace(".", ","))

    def _on_estab_emissor_change(self, *args):
        """Callback quando muda estabelecimento emissor."""
        self._validar_pendencias_preparacao()

    def _on_modalidade_change(self, *args):
        """Callback quando muda modalidade fiscal."""
        self._validar_pendencias_preparacao()

    def _abrir_busca_cliente(self):
        """Abre busca de cliente para corrigir dados."""
        # Buscar cliente por nome/CPF atual
        nome = self.entry_cliente_nome.get().strip()
        cnpj = self.entry_cliente_cnpj.get().strip()
        
        if not nome and not cnpj:
            messagebox.showwarning("Aviso", "Informe pelo menos o nome ou CPF/CNPJ para buscar.", parent=self)
            return
        
        # Tentar buscar por CPF/CNPJ primeiro
        cliente = None
        if cnpj:
            # Normalizar CPF/CNPJ
            cnpj_limpo = "".join(ch for ch in cnpj if ch.isdigit())
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT * FROM clientes WHERE REPLACE(REPLACE(REPLACE(cpf_cnpj, '.', ''), '-', ''), '/', '') = ?",
                    (cnpj_limpo,)
                )
                row = cursor.fetchone()
                if row:
                    colunas = [desc[0] for desc in cursor.description]
                    cliente = dict(zip(colunas, row))
        
        # Se não achou, buscar por nome
        if not cliente and nome:
            cliente = obter_cliente_por_nome_telefone(nome, "")
        
        if cliente:
            # Preencher formulário
            self.entry_cliente_nome.delete(0, "end")
            self.entry_cliente_nome.insert(0, str(cliente.get("nome", "")))
            
            self.entry_cliente_cnpj.delete(0, "end")
            self.entry_cliente_cnpj.insert(0, str(cliente.get("cpf_cnpj", "")))
            
            endereco_partes = [
                str(cliente.get("rua", "")),
                str(cliente.get("numero", "")),
                str(cliente.get("complemento", ""))
            ]
            self.entry_cliente_endereco.delete(0, "end")
            self.entry_cliente_endereco.insert(0, ", ".join([p for p in endereco_partes if p]))
            
            self.entry_cliente_bairro.delete(0, "end")
            self.entry_cliente_bairro.insert(0, str(cliente.get("bairro", "")))
            
            self.entry_cliente_cidade.delete(0, "end")
            self.entry_cliente_cidade.insert(0, str(cliente.get("cidade", "")))
            
            self.entry_cliente_uf.delete(0, "end")
            self.entry_cliente_uf.insert(0, str(cliente.get("estado", "")))
            
            self.entry_cliente_cep.delete(0, "end")
            self.entry_cliente_cep.insert(0, str(cliente.get("cep", "")))
            
            messagebox.showinfo("Sucesso", "Dados do cliente atualizados!", parent=self)
            self._validar_pendencias_preparacao()
        else:
            messagebox.showwarning("Não encontrado", "Cliente não encontrado no cadastro.\nVerifique o nome/CPF ou cadastre o cliente primeiro.", parent=self)

    def _validar_pendencias_preparacao(self):
        """Valida pendências para emissão e atualiza UI."""
        if not self.dados_preparacao:
            self.lbl_pendencias.configure(text="Nenhuma operação carregada.", text_color="#ef4444")
            self.btn_emitir_nota.configure(state="disabled")
            return
        
        # Coletar dados do formulário
        cliente = {
            "nome": self.entry_cliente_nome.get().strip(),
            "cpf_cnpj": self.entry_cliente_cnpj.get().strip(),
            "cep": self.entry_cliente_cep.get().strip(),
            "rua": self.entry_cliente_endereco.get().split(",")[0].strip() if self.entry_cliente_endereco.get() else "",
            "numero": self.entry_cliente_endereco.get().split(",")[1].strip() if "," in self.entry_cliente_endereco.get() else "",
            "bairro": self.entry_cliente_bairro.get().strip(),
            "cidade": self.entry_cliente_cidade.get().strip(),
            "estado": self.entry_cliente_uf.get().strip(),
        }
        
        itens = []
        for item_id in self.tree_itens.get_children():
            vals = self.tree_itens.item(item_id)["values"]
            if vals:
                itens.append({
                    "descricao": vals[0],
                    "quantidade": float(str(vals[1]).replace(",", ".")),
                    "unidade": vals[2],
                    "valor_unitario": float(str(vals[3]).replace("R$ ", "").replace(",", ".")),
                    "tipo": "produto" if vals[5] == "Produto" else "servico",
                })
        
        modalidade = self.cmb_modalidade.get().lower()
        if "nfe" in modalidade and "nfce" not in modalidade:
            tipo_doc = "nfe"
        elif "nfce" in modalidade:
            tipo_doc = "nfce"
        else:
            tipo_doc = "nfse"
        
        # Validar
        faltantes = validar_pre_emissao_nota(
            cliente=cliente,
            itens=itens,
            tipo_documento=tipo_doc,
        )
        
        if faltantes:
            msg = formatar_mensagem_bloqueio_emissao(faltantes, tipo_documento=tipo_doc)
            self.lbl_pendencias.configure(text=msg, text_color="#ef4444")
            self.btn_emitir_nota.configure(state="disabled")
        else:
            self.lbl_pendencias.configure(text="✅ Todos os dados estão válidos para emissão.", text_color="#22c55e")
            self.btn_emitir_nota.configure(state="normal")

    def _emitir_nota_fiscal_preparada(self):
        """Executa a emissão da nota fiscal preparada."""
        if not self.dados_preparacao:
            messagebox.showwarning("Aviso", "Nenhuma operação carregada.", parent=self)
            return
        
        # Revalidar antes de emitir
        self._validar_pendencias_preparacao()
        if self.btn_emitir_nota.cget("state") == "disabled":
            return
        
        # Confirmar emissão
        if not messagebox.askyesno(
            "Confirmar Emissão",
            "Confirma a emissão da nota fiscal com os dados apresentados?\n\n"
            "A nota será transmitida para a SEFAZ/Prefeitura.",
            parent=self
        ):
            return
        
        # Coletar dados finais
        cliente = {
            "nome": self.entry_cliente_nome.get().strip(),
            "cpf_cnpj": self.entry_cliente_cnpj.get().strip(),
            "cep": self.entry_cliente_cep.get().strip(),
            "rua": self.entry_cliente_endereco.get().split(",")[0].strip() if self.entry_cliente_endereco.get() else "",
            "numero": self.entry_cliente_endereco.get().split(",")[1].strip() if "," in self.entry_cliente_endereco.get() else "",
            "bairro": self.entry_cliente_bairro.get().strip(),
            "cidade": self.entry_cliente_cidade.get().strip(),
            "estado": self.entry_cliente_uf.get().strip(),
        }
        
        itens = []
        for item_id in self.tree_itens.get_children():
            vals = self.tree_itens.item(item_id)["values"]
            if vals:
                itens.append({
                    "descricao": vals[0],
                    "quantidade": float(str(vals[1]).replace(",", ".")),
                    "unidade": vals[2],
                    "valor_unitario": float(str(vals[3]).replace("R$ ", "").replace(",", ".")),
                    "tipo": "produto" if vals[5] == "Produto" else "servico",
                })
        
        # Estabelecimento
        estab_idx = self.cmb_estab_emissor._values.index(self.cmb_estab_emissor.get()) if self.cmb_estab_emissor.get() in self.cmb_estab_emissor._values else -1
        estab_id = self.estabelecimentos_cache[estab_idx]["id"] if estab_idx >= 0 else 1
        
        modalidade = self.cmb_modalidade.get().lower()
        if "nfe" in modalidade and "nfce" not in modalidade:
            fiscal_tipo = "nfe"
        elif "nfce" in modalidade:
            fiscal_tipo = "nfce"
        else:
            fiscal_tipo = "nfse"
        
        # Montar venda
        venda = {
            "sale_id": self.dados_preparacao.get("origem_id", 0),
            "date": datetime.now().strftime("%d/%m/%Y %H:%M"),
            "total": sum(float(str(v[3]).replace("R$ ", "").replace(",", ".")) * float(str(v[1]).replace(",", ".")) for v in [self.tree_itens.item(i)["values"] for i in self.tree_itens.get_children()] if v),
            "payment_method": self.dados_preparacao.get("payment_method", "A DEFINIR"),
            "items": itens,
            "fiscal_tipo": fiscal_tipo,
            "cliente": cliente,
            "estabelecimento_id": estab_id,
            "origem_tipo": self.dados_preparacao.get("origem_tipo"),
            "origem_id": self.dados_preparacao.get("origem_id"),
            "idempotencia_id": f"{self.dados_preparacao.get('origem_tipo', 'OP')}_{self.dados_preparacao.get('origem_id', 0)}",
        }
        
        # Desabilitar botão durante emissão
        self.btn_emitir_nota.configure(state="disabled", text="⏳ Emitindo...")
        self.lbl_status_sidebar.configure(text="Emitindo nota fiscal...")
        self.update_idletasks()
        
        def worker():
            try:
                retorno = tentar_enviar_venda(venda)
                self.after(0, lambda: self._pos_emissao_preparada(retorno, venda))
            except Exception as e:
                self.after(0, lambda: self._erro_emissao_preparada(str(e)))
        
        threading.Thread(target=worker, daemon=True).start()

    def _pos_emissao_preparada(self, retorno: Dict[str, Any], venda: Dict[str, Any]):
        """Processa resultado da emissão."""
        self.btn_emitir_nota.configure(state="normal", text="📤 EMITIR NOTA FISCAL")
        
        if isinstance(retorno, dict) and retorno.get("ok"):
            protocolo = str(retorno.get("nProt") or retorno.get("protocolo") or "").strip()
            chave = str(retorno.get("chave") or "").strip()
            messagebox.showinfo(
                "Sucesso",
                f"Nota autorizada com sucesso!\n\nProtocolo: {protocolo}\nChave: {chave}",
                parent=self
            )
            # Voltar para lista e recarregar
            self.preparando_nova_nota = False
            self.dados_preparacao = None
            self.tabview.set("📋 Lista de Notas")
            self._carregar_notas()
        else:
            msg = str((retorno or {}).get("mensagem") or "")
            motivo = str((retorno or {}).get("motivo") or "retorno_fiscal_indisponivel")
            corpo = msg or f"A autorização não foi comprovada. Motivo: {motivo}"
            messagebox.showwarning("Aviso", corpo, parent=self)
        
        self.lbl_status_sidebar.configure(text="Pronto")

    def _erro_emissao_preparada(self, erro: str):
        """Trata erro na emissão."""
        self.btn_emitir_nota.configure(state="normal", text="📤 EMITIR NOTA FISCAL")
        messagebox.showerror("Erro", f"Falha ao emitir nota fiscal:\n{erro}", parent=self)
        self.lbl_status_sidebar.configure(text="Erro na emissão")

    def _cancelar_preparacao(self):
        """Cancela a preparação e volta para lista."""
        if messagebox.askyesno("Cancelar", "Deseja cancelar a preparação da nota?\nOs dados preenchidos serão perdidos.", parent=self):
            self.preparando_nova_nota = False
            self.dados_preparacao = None
            self.tabview.set("📋 Lista de Notas")
            self._carregar_notas()

    def _voltar_operacao_origem(self):
        """Tenta voltar para a operação de origem (PDV/OS)."""
        if not self.dados_preparacao:
            return
        
        origem_tipo = self.dados_preparacao.get("origem_tipo", "")
        origem_id = self.dados_preparacao.get("origem_id", 0)
        
        messagebox.showinfo(
            "Voltar à Operação",
            f"Use o menu do sistema para retornar à {origem_tipo} #{origem_id}.\n\n"
            "A Central permanecerá aberta para consultas.",
            parent=self
        )

    def _criar_painel_detalhes(self):
        """Cria o painel de detalhes da nota selecionada."""
        # Título
        ctk.CTkLabel(
            self.frame_detalhes,
            text="📄 Detalhes da Nota Selecionada",
            font=("Arial", 13, "bold"),
            text_color="orange"
        ).grid(row=0, column=0, columnspan=4, padx=15, pady=(10, 5), sticky="w")

        # Grid de detalhes
        labels = [
            ("Chave de Acesso:", "lbl_det_chave"),
            ("Protocolo:", "lbl_det_protocolo"),
            ("Recibo:", "lbl_det_nrec"),
            ("Data Emissão:", "lbl_det_emissao"),
            ("Data Autorização:", "lbl_det_autorizacao"),
            ("Cliente:", "lbl_det_cliente"),
            ("CNPJ/CPF:", "lbl_det_cnpj"),
            ("Valor Total:", "lbl_det_valor"),
            ("Valor Serviços:", "lbl_det_valor_serv"),
            ("Valor Produtos:", "lbl_det_valor_prod"),
            ("Situação:", "lbl_det_situacao"),
            ("Motivo:", "lbl_det_motivo"),
            ("Lote:", "lbl_det_lote"),
            ("Idempotência:", "lbl_det_idempotencia"),
            ("XML Path:", "lbl_det_xml"),
            ("PDF Path:", "lbl_det_pdf"),
        ]

        self.detalhes_labels = {}
        for i, (texto, attr) in enumerate(labels):
            row = (i // 2) + 1
            col = (i % 2) * 2
            
            ctk.CTkLabel(
                self.frame_detalhes,
                text=texto,
                font=("Arial", 9, "bold"),
                text_color="#94a3b8"
            ).grid(row=row, column=col, padx=(15, 5), pady=2, sticky="w")
            
            lbl = ctk.CTkLabel(
                self.frame_detalhes,
                text="-",
                font=("Arial", 9),
                text_color="#e2e8f0",
                wraplength=300,
                justify="left"
            )
            lbl.grid(row=row, column=col+1, padx=(0, 15), pady=2, sticky="w")
            self.detalhes_labels[attr] = lbl

    def _on_filtro_change(self, *args):
        """Callback quando algum filtro muda - debounce."""
        if hasattr(self, "_filtro_timer"):
            self.after_cancel(self._filtro_timer)
        self._filtro_timer = self.after(500, self._carregar_notas)

    def _aplicar_filtros_iniciais(self):
        """Aplica filtros padrão (último mês)."""
        hoje = datetime.now()
        mes_passado = hoje - timedelta(days=30)
        self.entry_data_ini.insert(0, mes_passado.strftime("%d/%m/%Y"))
        self.entry_data_fim.insert(0, hoje.strftime("%d/%m/%Y"))

    def _limpar_filtros(self):
        """Limpa todos os filtros."""
        self.cmb_estabelecimento.set(self.cmb_estabelecimento._values[0] if self.cmb_estabelecimento._values else "")
        self.cmb_tipo_documento.set("Todos")
        self.cmb_situacao.set("Todas")
        self.entry_data_ini.delete(0, "end")
        self.entry_data_fim.delete(0, "end")
        self.entry_busca.delete(0, "end")
        self.entry_serie.delete(0, "end")
        self.entry_numero.delete(0, "end")
        self._carregar_notas()

    def _obter_filtros(self) -> Dict[str, Any]:
        """Coleta os filtros atuais da UI."""
        estab_idx = self.cmb_estabelecimento._values.index(self.cmb_estabelecimento.get()) if self.cmb_estabelecimento.get() in self.cmb_estabelecimento._values else -1
        estab_id = self.estabelecimentos_cache[estab_idx]["id"] if estab_idx >= 0 else 0

        tipo_doc = self.cmb_tipo_documento.get()
        modelo = 0
        if "NF-e" in tipo_doc:
            modelo = 55
        elif "NFC-e" in tipo_doc:
            modelo = 65
        elif "NFS-e" in tipo_doc:
            modelo = 0

        situacao = self.cmb_situacao.get()
        if situacao == "Todas":
            situacao = ""

        data_ini = self.entry_data_ini.get().strip()
        data_fim = self.entry_data_fim.get().strip()
        busca = self.entry_busca.get().strip()
        serie = self.entry_serie.get().strip()
        numero = self.entry_numero.get().strip()

        # Converter datas DD/MM/AAAA para AAAA-MM-DD
        def converter_data(d):
            try:
                return datetime.strptime(d, "%d/%m/%Y").strftime("%Y-%m-%d")
            except:
                return ""

        return {
            "estabelecimento_id": estab_id,
            "modelo": modelo,
            "situacao": situacao,
            "data_inicio": converter_data(data_ini),
            "data_fim": converter_data(data_fim),
            "cliente": busca,
            "numero": int(numero) if numero.isdigit() else 0,
        }

    def _carregar_notas(self):
        """Carrega notas fiscais do banco aplicando filtros."""
        if self._carregando:
            return
        
        self._carregando = True
        self.lbl_status_sidebar.configure(text="Carregando...")

        def worker():
            try:
                filtros = self._obter_filtros()
                notas = _listar_notas_fiscais(
                    estabelecimento_id=filtros["estabelecimento_id"],
                    modelo=filtros["modelo"],
                    situacao=filtros["situacao"],
                    data_inicio=filtros["data_inicio"],
                    data_fim=filtros["data_fim"],
                    cliente=filtros["cliente"],
                    numero=filtros["numero"],
                    limite=500
                )
                self.after(0, lambda: self._atualizar_grid(notas))
            except Exception as e:
                self.after(0, lambda erro=e: self._erro_carregar(str(erro)))
            finally:
                self._carregando = False

        threading.Thread(target=worker, daemon=True).start()

    def _atualizar_grid(self, notas: List[Dict[str, Any]]):
        """Atualiza o grid com as notas carregadas."""
        self.notas_cache = notas
        
        # Limpar tree
        for item in self.tree.get_children():
            self.tree.delete(item)

        # Preencher
        for nota in notas:
            # Formatar valores
            chave = nota.get("chave_acesso", "")[:44]
            data_emissao = nota.get("data_emissao", "")
            if data_emissao:
                try:
                    data_emissao = datetime.strptime(data_emissao[:10], "%Y-%m-%d").strftime("%d/%m/%Y")
                except:
                    pass
            
            cliente = nota.get("cliente_nome", "")[:40]
            valor = f"R$ {nota.get('valor_total', 0):.2f}".replace(".", ",")
            situacao = nota.get("situacao", "")
            protocolo = nota.get("nprotocolo", "") or "-"
            
            # Nome do estabelecimento
            estab_nome = ""
            for e in self.estabelecimentos_cache:
                if e["id"] == nota.get("estabelecimento_id"):
                    estab_nome = f"{e['codigo']} - {e['nome_fantasia'] or e['razao_social']}"
                    break

            tipo_doc = nota.get("tipo_documento", "")
            modelo = nota.get("modelo", 0)
            serie = nota.get("serie", 0)
            numero = nota.get("numero", 0)

            item_id = self.tree.insert("", "end", values=(
                tipo_doc, modelo, serie, numero, chave, data_emissao,
                cliente, valor, situacao, protocolo, estab_nome
            ), tags=(situacao.lower(),))

        self.lbl_total_notas.configure(text=f"{len(notas)} nota(s)")
        self.lbl_status_sidebar.configure(text=f"Carregadas {len(notas)} notas")
        
        # Ocultar detalhes se nada selecionado
        self.frame_detalhes.grid_remove()
        self.nota_selecionada = None

    def _erro_carregar(self, erro: str):
        self.lbl_status_sidebar.configure(text=f"Erro: {erro}")
        messagebox.showerror("Erro", f"Falha ao carregar notas:\n{erro}")

    def _on_nota_selecionada(self, event):
        """Quando uma nota é selecionada no grid."""
        selection = self.tree.selection()
        if not selection:
            self.frame_detalhes.grid_remove()
            self.nota_selecionada = None
            return

        item = self.tree.item(selection[0])
        values = item["values"]
        if not values:
            return

        # Encontrar nota completa no cache
        numero = values[3]
        serie = values[2]
        modelo = values[1]
        estab_nome = values[10]
        
        estab_id = 0
        for e in self.estabelecimentos_cache:
            if f"{e['codigo']} - {e['nome_fantasia'] or e['razao_social']}" == estab_nome:
                estab_id = e["id"]
                break

        nota = _buscar_nota_por_chave_ou_numero(estab_id, numero=numero, serie=serie, modelo=modelo)
        if nota:
            self.nota_selecionada = nota
            self._mostrar_detalhes(nota)
            self.frame_detalhes.grid()

    def _mostrar_detalhes(self, nota: Dict[str, Any]):
        """Preenche o painel de detalhes."""
        self.detalhes_labels["lbl_det_chave"].configure(text=nota.get("chave_acesso", "-") or "-")
        self.detalhes_labels["lbl_det_protocolo"].configure(text=nota.get("nprotocolo", "-") or "-")
        self.detalhes_labels["lbl_det_nrec"].configure(text=nota.get("nrec", "-") or "-")
        self.detalhes_labels["lbl_det_emissao"].configure(text=nota.get("data_emissao", "-") or "-")
        self.detalhes_labels["lbl_det_autorizacao"].configure(text=nota.get("data_autorizacao", "-") or "-")
        self.detalhes_labels["lbl_det_cliente"].configure(text=nota.get("cliente_nome", "-") or "-")
        self.detalhes_labels["lbl_det_cnpj"].configure(text=nota.get("cliente_cnpj_cpf", "-") or "-")
        self.detalhes_labels["lbl_det_valor"].configure(text=f"R$ {nota.get('valor_total', 0):.2f}".replace(".", ","))
        self.detalhes_labels["lbl_det_valor_serv"].configure(text=f"R$ {nota.get('valor_servicos', 0):.2f}".replace(".", ","))
        self.detalhes_labels["lbl_det_valor_prod"].configure(text=f"R$ {nota.get('valor_produtos', 0):.2f}".replace(".", ","))
        
        situacao = nota.get("situacao", "-")
        self.detalhes_labels["lbl_det_situacao"].configure(text=situacao)
        # Colorir situação
        cores = {
            "autorizada": "#22c55e",
            "pendente": "#f59e0b",
            "rejeitada": "#ef4444",
            "cancelada": "#6b7280",
            "erro_cancelamento": "#f97316",
            "inutilizada": "#6366f1"
        }
        self.detalhes_labels["lbl_det_situacao"].configure(text_color=cores.get(situacao.lower(), "#e2e8f0"))
        
        self.detalhes_labels["lbl_det_motivo"].configure(text=nota.get("xmotivo", "-") or "-")
        self.detalhes_labels["lbl_det_lote"].configure(text=str(nota.get("lote", "-")) or "-")
        self.detalhes_labels["lbl_det_idempotencia"].configure(text=nota.get("idempotencia_id", "-") or "-")
        self.detalhes_labels["lbl_det_xml"].configure(text=nota.get("xml_autorizado_path", "-") or "-")
        self.detalhes_labels["lbl_det_pdf"].configure(text=nota.get("pdf_path", "-") or "-")

    # ========== AÇÕES PRINCIPAIS ==========

    def _consultar_nota_selecionada(self):
        """Consulta a nota selecionada na SEFAZ/Prefeitura."""
        if not self.nota_selecionada:
            messagebox.showwarning("Aviso", "Selecione uma nota primeiro.")
            return

        nota = self.nota_selecionada
        chave = nota.get("chave_acesso") or f"{nota.get('modelo')}{nota.get('serie'):03d}{nota.get('numero'):09d}"
        
        if not chave:
            messagebox.showwarning("Aviso", "Nota sem chave de acesso ou número para consulta.")
            return

        self.lbl_status_sidebar.configure(text="Consultando SEFAZ/Prefeitura...")
        self.update_idletasks()

        def worker():
            try:
                resultado = consultar_nota_fiscal(chave)
                self.after(0, lambda: self._pos_consulta(resultado, nota["id"]))
            except Exception as e:
                self.after(0, lambda: messagebox.showerror("Erro", f"Falha na consulta:\n{e}"))
                self.after(0, lambda: self.lbl_status_sidebar.configure(text="Erro na consulta"))

        threading.Thread(target=worker, daemon=True).start()

    def _pos_consulta(self, resultado: Dict[str, Any], nota_id: int):
        """Processa resultado da consulta."""
        if resultado.get("ok"):
            messagebox.showinfo("Sucesso", f"Consulta realizada!\nStatus: {resultado.get('status', 'N/A')}\nMotivo: {resultado.get('xMotivo', 'N/A')}")
            self._carregar_notas()
        else:
            messagebox.showerror("Erro", f"Falha na consulta:\n{resultado.get('motivo', 'Desconhecido')}")
        self.lbl_status_sidebar.configure(text="Pronto")

    def _ver_xml_nota(self):
        """Abre o XML da nota selecionada."""
        if not self.nota_selecionada:
            messagebox.showwarning("Aviso", "Selecione uma nota primeiro.")
            return

        nota = self.nota_selecionada
        xml_path = nota.get("xml_autorizado_path") or nota.get("xml_path", "")
        
        if not xml_path or not os.path.exists(xml_path):
            # Tentar buscar do banco
            conteudo = nota.get("xml_autorizado_path", "")  # campo truncado no banco
            if not conteudo or len(conteudo) < 100:
                messagebox.showwarning("Aviso", "XML não encontrado localmente.\nUse 'Consultar SEFAZ' para baixar.")
                return
            
            # Salvar temp e abrir
            with tempfile.NamedTemporaryFile(mode="w", suffix=".xml", delete=False, encoding="utf-8") as f:
                f.write(conteudo)
                xml_path = f.name

        try:
            if os.name == "nt":
                os.startfile(xml_path)
            else:
                import subprocess
                subprocess.run(["xdg-open", xml_path])
        except Exception as e:
            messagebox.showerror("Erro", f"Não foi possível abrir o XML:\n{e}")

    def _ver_pdf_nota(self):
        """Abre o PDF/DANFE da nota selecionada."""
        if not self.nota_selecionada:
            messagebox.showwarning("Aviso", "Selecione uma nota primeiro.")
            return

        nota = self.nota_selecionada
        pdf_path = nota.get("pdf_path", "")
        
        if not pdf_path or not os.path.exists(pdf_path):
            # Tentar gerar via ACBr se for NFS-e
            if nota.get("modelo") == 0:  # NFS-e
                self._gerar_pdf_nfse(nota)
            else:
                messagebox.showwarning("Aviso", "PDF não encontrado localmente.")
            return

        try:
            if os.name == "nt":
                os.startfile(pdf_path)
            else:
                import subprocess
                subprocess.run(["xdg-open", pdf_path])
        except Exception as e:
            messagebox.showerror("Erro", f"Não foi possível abrir o PDF:\n{e}")

    def _gerar_pdf_nfse(self, nota: Dict[str, Any]):
        """Gera PDF da NFS-e via ACBr."""
        # Precisa da venda original - buscar pelo sale_id/idempotencia
        idempotencia = nota.get("idempotencia_id", "")
        if not idempotencia:
            messagebox.showwarning("Aviso", "Não há dados da venda para gerar PDF.")
            return

        messagebox.showinfo("Info", "Geração de PDF de NFS-e requer a venda original.\nUse a tela de emissão para reimprimir.")

    def _cancelar_nota_selecionada(self):
        """Cancela a nota selecionada."""
        if not self.nota_selecionada:
            messagebox.showwarning("Aviso", "Selecione uma nota primeiro.")
            return

        nota = self.nota_selecionada
        
        if nota.get("situacao") in ("cancelada", "inutilizada"):
            messagebox.showwarning("Aviso", "Esta nota já está cancelada/inutilizada.")
            return

        if nota.get("situacao") != "autorizada":
            if not messagebox.askyesno("Confirmar", "Nota não está autorizada. Deseja tentar cancelar mesmo assim?"):
                return

        # Solicitar justificativa
        justificativa = simpledialog.askstring(
            "Cancelar Nota Fiscal",
            f"Cancelar {nota.get('tipo_documento')} nº {nota.get('serie')}/{nota.get('numero')}?\n\nInforme a justificativa (mín. 15 caracteres):",
            parent=self
        )
        
        if not justificativa or len(justificativa.strip()) < 15:
            messagebox.showwarning("Aviso", "Justificativa deve ter pelo menos 15 caracteres.")
            return

        chave = nota.get("chave_acesso", "")
        if not chave:
            messagebox.showerror("Erro", "Nota sem chave de acesso para cancelamento.")
            return

        self.lbl_status_sidebar.configure(text="Cancelando nota...")
        self.update_idletasks()

        def worker():
            try:
                from configuracao_fiscal import obter_emissor_fiscal, carregar_configuracao_fiscal
                cfg = carregar_configuracao_fiscal()
                emissor = obter_emissor_fiscal(cfg)
                
                if hasattr(emissor, "cancelar_nota"):
                    resultado = emissor.cancelar_nota(chave, justificativa.strip())
                else:
                    resultado = {"ok": False, "motivo": "Emissor não suporta cancelamento"}
                
                self.after(0, lambda: self._pos_cancelamento(resultado, nota["id"], justificativa))
            except Exception as e:
                self.after(0, lambda: messagebox.showerror("Erro", f"Falha no cancelamento:\n{e}"))
                self.after(0, lambda: self.lbl_status_sidebar.configure(text="Erro no cancelamento"))

        threading.Thread(target=worker, daemon=True).start()

    def _pos_cancelamento(self, resultado: Dict[str, Any], nota_id: int, justificativa: str):
        """Processa resultado do cancelamento."""
        if resultado.get("ok"):
            messagebox.showinfo("Sucesso", "Nota cancelada com sucesso!")
            self._carregar_notas()
        else:
            messagebox.showerror("Erro", f"Falha no cancelamento:\n{resultado.get('motivo', 'Desconhecido')}")
        self.lbl_status_sidebar.configure(text="Pronto")

    def _ver_historico_nota(self):
        """Mostra histórico da nota selecionada."""
        if not self.nota_selecionada:
            messagebox.showwarning("Aviso", "Selecione uma nota primeiro.")
            return

        nota = self.nota_selecionada
        
        try:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """SELECT acao, detalhe, resposta_bruta, usuario, ip, criado_em
                       FROM historico_notas_fiscais
                       WHERE nota_fiscal_id = ?
                       ORDER BY criado_em DESC""",
                    (nota["id"],)
                )
                historico = cursor.fetchall()
        except Exception as e:
            messagebox.showerror("Erro", f"Falha ao carregar histórico:\n{e}")
            return

        # Janela de histórico
        win = ctk.CTkToplevel(self)
        win.title(f"Histórico - {nota.get('tipo_documento')} {nota.get('serie')}/{nota.get('numero')}")
        win.geometry("800x500")
        win.transient(self)
        win.grab_set()

        # Tree do histórico
        cols = ("acao", "detalhe", "data", "usuario")
        tree_hist = ttk.Treeview(win, columns=cols, show="headings", style="Custom.Treeview")
        tree_hist.heading("acao", text="Ação")
        tree_hist.heading("detalhe", text="Detalhe")
        tree_hist.heading("data", text="Data/Hora")
        tree_hist.heading("usuario", text="Usuário")
        tree_hist.column("acao", width=120)
        tree_hist.column("detalhe", width=350)
        tree_hist.column("data", width=150)
        tree_hist.column("usuario", width=100)

        vsb = ttk.Scrollbar(win, orient="vertical", command=tree_hist.yview)
        tree_hist.configure(yscrollcommand=vsb.set)
        tree_hist.pack(side="left", fill="both", expand=True, padx=10, pady=10)
        vsb.pack(side="left", fill="y", pady=10)

        for h in historico:
            tree_hist.insert("", "end", values=(h[0], h[1], h[5], h[3]))

        # Botão ver resposta bruta
        def ver_resposta_bruta():
            sel = tree_hist.selection()
            if not sel:
                return
            item = tree_hist.item(sel[0])
            idx = tree_hist.index(sel[0])
            if idx < len(historico):
                resposta = historico[idx][2]
                self._mostrar_resposta_bruta(resposta)

        ctk.CTkButton(
            win,
            text="📋 Ver Resposta Bruta",
            command=ver_resposta_bruta,
            fg_color="#3b82f6"
        ).pack(side="bottom", pady=10)

    def _mostrar_resposta_bruta(self, resposta: str):
        """Mostra resposta bruta em janela modal."""
        win = ctk.CTkToplevel(self)
        win.title("Resposta Bruta (XML/JSON)")
        win.geometry("700x500")
        win.transient(self)
        win.grab_set()

        txt = ctk.CTkTextbox(win, font=("Consolas", 9))
        txt.pack(fill="both", expand=True, padx=10, pady=10)
        txt.insert("1.0", resposta)
        txt.configure(state="disabled")

        ctk.CTkButton(win, text="Fechar", command=win.destroy).pack(pady=10)

    def _ver_detalhes_nota(self):
        """Abre detalhes completos da nota (duplo clique)."""
        if self.nota_selecionada:
            self._ver_historico_nota()

    def _exportar_csv(self):
        """Exporta notas filtradas para CSV."""
        if not self.notas_cache:
            messagebox.showinfo("Info", "Nenhuma nota para exportar.")
            return

        arquivo = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV", "*.csv"), ("Todos", "*.*")],
            title="Exportar Notas Fiscais"
        )
        if not arquivo:
            return

        try:
            import csv
            with open(arquivo, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.writer(f, delimiter=";")
                writer.writerow([
                    "Tipo", "Modelo", "Série", "Número", "Chave", "Emissão",
                    "Cliente", "CNPJ/CPF", "Valor Total", "Valor Serviços",
                    "Valor Produtos", "Situação", "Protocolo", "Recibo",
                    "Motivo", "Lote", "Idempotência", "Estabelecimento"
                ])
                for n in self.notas_cache:
                    writer.writerow([
                        n.get("tipo_documento", ""), n.get("modelo", ""), n.get("serie", ""),
                        n.get("numero", ""), n.get("chave_acesso", ""), n.get("data_emissao", ""),
                        n.get("cliente_nome", ""), n.get("cliente_cnpj_cpf", ""),
                        f"{n.get('valor_total', 0):.2f}", f"{n.get('valor_servicos', 0):.2f}",
                        f"{n.get('valor_produtos', 0):.2f}", n.get("situacao", ""),
                        n.get("nprotocolo", ""), n.get("nrec", ""), n.get("xmotivo", ""),
                        n.get("lote", ""), n.get("idempotencia_id", ""),
                        next((e["codigo"] for e in self.estabelecimentos_cache if e["id"] == n.get("estabelecimento_id")), "")
                    ])
            messagebox.showinfo("Sucesso", f"Exportado para:\n{arquivo}")
        except Exception as e:
            messagebox.showerror("Erro", f"Falha ao exportar:\n{e}")

    def _on_close(self):
        CentralNotasFiscais._instancia_ativa = None
        self.destroy()


def abrir_central_notas_fiscais(master=None, usuario="", role="ADMIN", operacao_origem=None):
    """Função de entrada para abrir a Central de Notas Fiscais.
    
    Garante instância única: se já houver uma Central aberta, traz para frente
    e passa os dados da operação (se houver) para preparação de nova nota.
    
    Requer licença ativa e válida (não trial, não expirada, não inativa).
    """
    # Verificar licença antes de abrir (regra única herdada da Central Logística)
    try:
        from core.logistica.acesso import exigir_licenca_fiscal, LicencaFiscalInativa

        exigir_licenca_fiscal()
    except LicencaFiscalInativa as exc:
        messagebox.showwarning(
            "RECURSO BLOQUEADO",
            str(exc),
            parent=master
        )
        return None
    except Exception as e:
        import logging
        logging.getLogger("oficina").exception("Erro ao verificar licença para Central de Notas: %s", e)
        messagebox.showerror(
            "Erro de Licença",
            f"Erro ao verificar licença: {e}",
            parent=master
        )
        return None
    
    # Verificar se já existe instância ativa
    instancia_existente = CentralNotasFiscais.obter_instancia_ativa()
    if instancia_existente:
        # Trazer para frente e dar foco
        instancia_existente.lift()
        instancia_existente.focus_force()
        instancia_existente.attributes("-topmost", True)
        instancia_existente.after(100, lambda: instancia_existente.attributes("-topmost", False))
        
        # Se veio nova operação, preparar nova nota
        if operacao_origem:
            instancia_existente.after(200, lambda: instancia_existente._preparar_nova_nota_da_operacao(operacao_origem))
            # Garantir que a tab "Nova Nota" seja selecionada
            instancia_existente.after(250, lambda: instancia_existente.tabview.set("📝 Nova Nota"))
        
        return instancia_existente
    
    # Criar nova instância
    app = CentralNotasFiscais(master, usuario, role, operacao_origem)
    app.focus_set()
    return app


if __name__ == "__main__":
    # Teste standalone
    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("blue")
    root = ctk.CTk()
    root.withdraw()
    abrir_central_notas_fiscais(root, "admin", "ADMIN")
    root.mainloop()