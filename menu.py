# -*- coding: utf-8 -*-
import re
APK_DOWNLOAD_URL = "https://github.com/frs-oficinadepesca/oficinadepesca/releases/latest/download/OficinaPesca.apk"

# O botão deve ser criado dentro de um método de classe, por exemplo, no __init__ de um Frame/Janela:
# Exemplo:
# class FrmMenu(ctk.CTkFrame):
#     def __init__(self, ...):
#         ...
#         ctk.CTkButton(self, text="📱 Baixar App Celular (APK)", fg_color="#27ae60", font=("Arial", 13, "bold"), command=lambda: webbrowser.open(APK_DOWNLOAD_URL)).pack(pady=(0, 10))
import tela_os
import rede_validacao
import firebase_admin
from firebase_admin import credentials
import customtkinter as ctk
import sqlite3
import os
import math
import sys
import shutil
import zipfile
import webbrowser
import socket
import json
import threading
import queue
import time
import configparser
import traceback

import config
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog, filedialog
from datetime import datetime, timedelta
from urllib.parse import quote_plus, urlsplit, urlunsplit
from urllib.request import Request, urlopen
from util_recibo import concluir_entrega_os, obter_valor_pendente_os, salvar_recibo_com_dialogo
from core.financeiro.calculos import parse_monetario
from version_info import VERSION
from config import (
    CAMINHO_BANCO,
    APP_VERSION,
    obter_firebase_web_config,
)

# Importação do PIL para garantir que Image e ImageTk estejam definidos
try:
    from PIL import Image, ImageTk
except ImportError:
    Image = None
    ImageTk = None

# --- Funções auxiliares para resolver caminhos de recursos em ambiente PyInstaller ---
def _base_runtime_dir() -> str:
    return os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))

def _resource_base_dir() -> str:
    return getattr(sys, "_MEIPASS", _base_runtime_dir())

def _resolver_recurso(*partes: str) -> str:
    return os.path.join(_resource_base_dir(), *partes)


def _resolver_recurso_existente(*partes: str) -> str:
    if len(partes) == 1 and os.path.isabs(str(partes[0])):
        return str(partes[0])

    candidatos = [
        os.path.join(_base_runtime_dir(), *partes),
        os.path.join(_resource_base_dir(), *partes),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), *partes),
        os.path.join(DIRETORIO_RECURSOS, *partes),
        os.path.join(os.getcwd(), *partes),
    ]
    for caminho in candidatos:
        try:
            if os.path.exists(caminho):
                return caminho
        except Exception:
            continue
    return candidatos[0]
# --- Fim das funções auxiliares ---

from config import (
    inicializar_banco,
    get_db_connection,
    hash_password,
    validate_password,
    DIRETORIO_RECURSOS,
    get_logger,
    SERVIDOR_URL,
    obter_email_backup_nuvem,
    salvar_email_backup_nuvem,
    enviar_backup_nuvem,
    iniciar_sincronizacao_automatica_nuvem,
    dados_oficina_sao_padrao,
    obter_status_licenca,
    obter_status_trial,
    obter_status_acesso_centralizado,
    obter_tipo_licenca,
    obter_chave_instalacao,
    obter_chave_instalacao_frs,
    ativar_licenca,
    agendar_sincronizacao_email_oficina_central,
    diagnosticar_chave_licenca,
    obter_modo_operacao,
    URL_APP_CELULAR_PUBLICA,
    WHATSAPP_ADMIN_DESTINO,
    obter_info_nova_versao,
    sincronizar_dados_da_nuvem,
    conectar_google_drive_usuario,
    google_drive_usuario_conectado,
    garantir_banco_no_drive_usuario,
    enviar_backup_banco_para_drive_usuario,
    listar_backups_banco_drive_usuario,
    iniciar_sincronizacao_hibrida_nuvem,
    renovar_token_acesso_drive_se_necessario,
    eh_versao_mais_nova,
    executar_atualizacao,
    bloqueio_loop_update_ativo,
    listar_os_rejeitados_abandono_dashboard,
    obter_firebase_web_config,
)
from reforma_tributaria import garantir_estrutura_reforma_tributaria
from core.modulos import obter_modulos_habilitados
from core.licenca import obter_info_licenca_visual
from core.sincronizacao import checar_status_firebase
from core.i18n import set_default_locale, t  # noqa: E402
from shutdown_utils import fechar_sistema
from status_os import STATUS_AGUARDANDO_ORCAMENTO, STATUS_ORCAMENTO
from configuracao_fiscal import ConfiguracaoFiscal, carregar_configuracao_fiscal, salvar_configuracao_fiscal, inicializar_motor_fiscal, verificar_status_motor_fiscal
from core.fiscal.seguranca import validar_certificado_a1
from fornecedor_ui import FrmFornecedores, FrmFornecedoresProduto
from core.fornecedores.migration import garantir_estrutura_fornecedores
from core.acompanhamento_os_service import MARCO_AVISO_75, MARCO_ALERTA_90, obter_acompanhamentos_ativos, obter_acompanhamentos_finalizados, calcular_dias_efetivos
from core.ncm_assistente import buscar_ncm

logger = get_logger(__name__)
STATUS_ORCAMENTO_SQL = f"('{STATUS_ORCAMENTO}')"
STATUS_AGUARDANDO_ORCAMENTO_SQL = f"('{STATUS_AGUARDANDO_ORCAMENTO}')"


def _patch_ctklabel_destroy_safely():
    """Workaround global para bug de _font ausente no destroy de CTkLabel."""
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
                # Evita cascata de erro durante fechamento de janela parcialmente inicializada.
                try:
                    tk.Label.destroy(widget)
                except Exception:
                    pass

        ctk.CTkLabel.destroy = safe_destroy
        ctk.CTkLabel._ofp_safe_destroy_patched = True
    except Exception:
        pass


_patch_ctklabel_destroy_safely()

try:
    from PIL import Image, ImageTk
except Exception:
    Image = None
    ImageTk = None

# 2º: CRIA A FUNÇÃO
def verificar_e_criar_tabelas():
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS produtos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    nome TEXT NOT NULL,
                    preco_custo REAL DEFAULT 0,
                    preco_venda REAL DEFAULT 0,
                    estoque INTEGER DEFAULT 0,
                    ncm VARCHAR(8),
                    compatibilidade TEXT,
                    quantidade_minima INTEGER DEFAULT 3
                )
            """)
            garantir_estrutura_reforma_tributaria(cursor)
            # Não altera schema existente do cliente em runtime.
            # Apenas garante criação inicial quando não há tabela.
            conn.commit()
        logger.info("Tabelas verificadas e prontas.")
    except Exception as e:
        logger.exception("Erro ao criar tabelas de produtos: %s", e)

# 3º: CHAMA A FUNÇÃO
verificar_e_criar_tabelas()


def _obter_info_licenca_visual(role: str = "") -> tuple[str, str]:
    """Retorna texto e cor padronizados para exibição de licença na UI."""
    return obter_info_licenca_visual(role=role)

# 4º: SEGUE O RESTO DO CÓDIGO (CLASSES, ETC)
# class FrmProdutos(ctk.CTkToplevel):
# ...
class FrmProdutos(ctk.CTkToplevel):
    def __init__(self, master):
        super().__init__(master)
        self.title("Estoque e Margem de Lucro")
        self.geometry("1100x700") 
        self._aplicar_maximizacao()
        self.after(120, self._aplicar_maximizacao)
        
        self.update()
        self.attributes('-topmost', True)
        self.focus_force()
        self.after(300, lambda: self.attributes('-topmost', False))
        self.grab_set()

        ctk.CTkLabel(self, text=t("ui_gest_o_de_estoque_e_margem"), font=("Arial", 22, "bold")).pack(pady=15)

        f_busca = ctk.CTkFrame(self)
        f_busca.pack(pady=(0, 8), padx=20, fill="x")
        self.ent_busca_estoque = ctk.CTkEntry(
            f_busca,
            placeholder_text=t("ui_buscar_por_nome_ncm_ou_compatibilidade"),
            width=420,
        )
        self.ent_busca_estoque.pack(side="left", padx=(8, 8), pady=8, fill="x", expand=True)
        self.ent_busca_estoque.bind("<Return>", lambda _e: self.carregar_dados())
        ctk.CTkButton(
            f_busca,
            text=t("ui_buscar"),
            fg_color="#2980b9",
            width=120,
            command=self.carregar_dados,
        ).pack(side="left", padx=(0, 8), pady=8)
        
        # --- CAMPOS DE ENTRADA ---
        f_inputs = ctk.CTkFrame(self)
        f_inputs.pack(pady=10, padx=20, fill="x")

        self.ent_nome = ctk.CTkEntry(f_inputs, placeholder_text=t("ui_nome_do_produto"), width=250)
        self.ent_nome.grid(row=0, column=0, padx=5, pady=5)
        self.ent_nome.bind("<FocusOut>", self._on_nome_focus_out)

        self.ent_compat = ctk.CTkEntry(f_inputs, placeholder_text=t("ui_compatibilidade_1"), width=170)
        self.ent_compat.grid(row=0, column=1, padx=5, pady=5)

        self.ent_ncm = ctk.CTkEntry(f_inputs, placeholder_text=t("ui_ncm_8_d_gitos"), width=130)
        self.ent_ncm.grid(row=0, column=2, padx=5, pady=5)

        self.ent_custo = ctk.CTkEntry(f_inputs, placeholder_text=t("ui_r_custo_1"), width=90)
        self.ent_custo.grid(row=0, column=3, padx=5, pady=5)

        # NOVO CAMPO: % Margem
        self.ent_margem = ctk.CTkEntry(f_inputs, placeholder_text=t("ui_margem"), width=90)
        self.ent_margem.grid(row=0, column=4, padx=5, pady=5)
        # Ao digitar na margem, ele pode calcular a venda automaticamente
        self.ent_margem.bind("<KeyRelease>", self.calcular_venda_por_margem)

        self.ent_venda = ctk.CTkEntry(f_inputs, placeholder_text=t("ui_r_venda_1"), width=90)
        self.ent_venda.grid(row=0, column=5, padx=5, pady=5)

        self.ent_qtd = ctk.CTkEntry(f_inputs, placeholder_text=t("ui_qtd_1"), width=60)
        self.ent_qtd.grid(row=0, column=6, padx=5, pady=5)

        self.ent_qtd_min = ctk.CTkEntry(f_inputs, placeholder_text=t("ui_qtd_min_3"), width=90)
        self.ent_qtd_min.grid(row=0, column=7, padx=5, pady=5)
        self.ent_qtd_min.insert(0, "3")

        self.btn_reforma = ctk.CTkButton(
            f_inputs,
            text=t("ui_ibs_cbs"),
            fg_color="#566573",
            width=100,
            command=self._alternar_painel_reforma_tributaria,
        )
        self.btn_reforma.grid(row=0, column=8, padx=5)

        # BOTÕES
        ctk.CTkButton(f_inputs, text=t("btn_salvar"), fg_color="green", width=100, command=self.salvar_produto).grid(row=0, column=9, padx=5)
        ctk.CTkButton(f_inputs, text=t("btn_excluir"), fg_color="red", width=100, command=self.excluir_produto).grid(row=0, column=10, padx=5)
        ctk.CTkButton(f_inputs, text=t("btn_editar"), fg_color="#2980b9", width=100, command=self.editar_produto).grid(row=0, column=11, padx=5)
        ctk.CTkButton(f_inputs, text=t("btn_fornecedores"), fg_color="#8e44ad", width=110, command=self.abrir_fornecedores_produto).grid(row=0, column=12, padx=5)

        self.frame_reforma = ctk.CTkFrame(self, fg_color="#1f2a38", corner_radius=16)
        self.frame_reforma.pack(fill="x", padx=20, pady=(0, 8))
        self._reforma_visivel = False
        self.frame_reforma.pack_forget()

        ctk.CTkLabel(
            self.frame_reforma,
            text=t("ui_reforma_tribut_ria_latente_campos_opcionais_para_ibs_cbs"),
            font=("Arial", 12, "bold"),
            text_color="#f1c40f",
        ).grid(row=0, column=0, columnspan=6, sticky="w", padx=12, pady=(12, 4))

        self.ent_aliquota_ibs = ctk.CTkEntry(self.frame_reforma, placeholder_text=t("ui_aliquota_ibs"), width=130)
        self.ent_aliquota_ibs.grid(row=1, column=0, padx=8, pady=8)
        self.ent_aliquota_cbs = ctk.CTkEntry(self.frame_reforma, placeholder_text=t("ui_aliquota_cbs"), width=130)
        self.ent_aliquota_cbs.grid(row=1, column=1, padx=8, pady=8)
        self.ent_valor_ibs = ctk.CTkEntry(self.frame_reforma, placeholder_text=t("ui_valor_ibs"), width=130)
        self.ent_valor_ibs.grid(row=1, column=2, padx=8, pady=8)
        self.ent_valor_cbs = ctk.CTkEntry(self.frame_reforma, placeholder_text=t("ui_valor_cbs"), width=130)
        self.ent_valor_cbs.grid(row=1, column=3, padx=8, pady=8)
        self.ent_reforma_json = ctk.CTkEntry(self.frame_reforma, placeholder_text=t("ui_json_futuro_opcional"), width=360)
        self.ent_reforma_json.grid(row=1, column=4, padx=8, pady=8, columnspan=2, sticky="ew")

        # --- TABELA ---
        self.tabela = ttk.Treeview(
            self,
            columns=("id", "nome", "custo", "venda", "margem", "qtd", "ncm", "compat", "qtd_min"),
            show="headings",
        )
        self.tabela.heading("id", text=t("col_id"))
        self.tabela.heading("nome", text=t("ui_produto_1"))
        self.tabela.heading("custo", text=t("ui_r_custo"))
        self.tabela.heading("venda", text=t("ui_r_venda"))
        self.tabela.heading("margem", text=t("ui_lucro"))
        self.tabela.heading("qtd", text=t("ui_qtd"))
        self.tabela.heading("ncm", text=t("ui_ncm"))
        self.tabela.heading("compat", text=t("ui_compatibilidade"))
        self.tabela.heading("qtd_min", text=t("ui_qtd_min"))
        
        self.tabela.column("id", width=40)
        self.tabela.column("nome", width=250)
        self.tabela.column("margem", width=100, anchor="center")
        self.tabela.column("ncm", width=110, anchor="center")
        self.tabela.column("compat", width=220)
        self.tabela.column("qtd_min", width=90, anchor="center")
        if str(getattr(self, "role", "VENDEDOR")).upper() != "ADMIN":
            self.tabela.column("custo", width=0, stretch=False)
            self.tabela.column("margem", width=0, stretch=False)
        self.tabela.pack(pady=20, padx=20, fill="both", expand=True)

        self.tabela.bind("<Double-1>", self.selecionar_produto)
        self.carregar_dados()

        self.protocol("WM_DELETE_WINDOW", self.destroy)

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

    def _aplicar_maximizacao(self):
        try:
            self.state("zoomed")
            return
        except Exception:
            pass
        try:
            self.attributes("-zoomed", True)
            return
        except Exception:
            pass
        try:
            w = self.winfo_screenwidth()
            h = self.winfo_screenheight()
            self.geometry(f"{w}x{h}+0+0")
        except Exception:
            pass

    def calcular_venda_por_margem(self, event):
        """Calcula o preço de venda automaticamente se digitar a margem"""
        try:
            custo = float(self.ent_custo.get().replace(",", "."))
            margem = float(self.ent_margem.get().replace(",", "."))
            if custo > 0:
                venda = custo + (custo * (margem / 100))
                self.ent_venda.delete(0, 'end')
                self.ent_venda.insert(0, f"{venda:.2f}")
        except (ValueError, TypeError):
            # Durante digitação parcial, apenas ignora valores inválidos temporários.
            return

    def editar_produto(self):
        selecao = self.tabela.selection()
        if not selecao:
            messagebox.showwarning("Atenção", "Selecione um produto na tabela para editar.", parent=self)
            return
        item = self.tabela.item(selecao[0], "values")
        if not item:
            return
        produto_id = int(item[0])

        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT nome, preco_custo, preco_venda, estoque, ncm, compatibilidade, "
                "quantidade_minima, aliquota_ibs, aliquota_cbs, valor_ibs, valor_cbs, reforma_tributaria_json "
                "FROM produtos WHERE id = ?",
                (produto_id,),
            )
            row = cursor.fetchone()
            if not row:
                messagebox.showwarning("Atenção", "Produto não encontrado.", parent=self)
                return
            (nome, preco_custo, preco_venda, estoque, ncm, compatibilidade,
             qtd_min, aliq_ibs, aliq_cbs, val_ibs, val_cbs, reforma_json) = row

        self._produto_em_edicao = produto_id
        self.ent_nome.delete(0, "end")
        self.ent_nome.insert(0, str(nome or ""))
        self.ent_compat.delete(0, "end")
        self.ent_compat.insert(0, str(compatibilidade or ""))
        self.ent_ncm.delete(0, "end")
        self.ent_ncm.insert(0, str(ncm or ""))
        self.ent_custo.delete(0, "end")
        self.ent_custo.insert(0, f"{float(preco_custo or 0):.2f}")
        self.ent_venda.delete(0, "end")
        self.ent_venda.insert(0, f"{float(preco_venda or 0):.2f}")
        self.ent_qtd.delete(0, "end")
        self.ent_qtd.insert(0, str(estoque or 0))
        self.ent_qtd_min.delete(0, "end")
        self.ent_qtd_min.insert(0, str(qtd_min or 3))
        if hasattr(self, "ent_aliquota_ibs"):
            self.ent_aliquota_ibs.delete(0, "end")
            self.ent_aliquota_ibs.insert(0, f"{float(aliq_ibs or 0):.2f}")
        if hasattr(self, "ent_aliquota_cbs"):
            self.ent_aliquota_cbs.delete(0, "end")
            self.ent_aliquota_cbs.insert(0, f"{float(aliq_cbs or 0):.2f}")
        if hasattr(self, "ent_valor_ibs"):
            self.ent_valor_ibs.delete(0, "end")
            self.ent_valor_ibs.insert(0, f"{float(val_ibs or 0):.2f}")
        if hasattr(self, "ent_valor_cbs"):
            self.ent_valor_cbs.delete(0, "end")
            self.ent_valor_cbs.insert(0, f"{float(val_cbs or 0):.2f}")
        if hasattr(self, "ent_reforma_json"):
            self.ent_reforma_json.delete(0, "end")
            self.ent_reforma_json.insert(0, str(reforma_json or "{}"))

    def _colunas_produtos(self, cursor):
        cursor.execute("PRAGMA table_info(produtos)")
        return {str(row[1] or "").lower() for row in cursor.fetchall()}

    def _alternar_painel_reforma_tributaria(self):
        self._reforma_visivel = not getattr(self, "_reforma_visivel", False)
        if self._reforma_visivel:
            self.frame_reforma.pack(fill="x", padx=20, pady=(0, 8))
        else:
            self.frame_reforma.pack_forget()

    def salvar_produto(self):
        # 1. Pega o nome e remove espaços extras
        nome = self.ent_nome.get().upper().strip()
        
        if not nome:
            messagebox.showwarning("Atenção", "O nome do produto é obrigatório!")
            return

        try:
            # 2. Limpa os valores (troca vírgula por ponto e ignora espaços)
            custo_txt = self.ent_custo.get().replace(",", ".").strip()
            margem_txt = self.ent_margem.get().replace(",", ".").strip()
            venda_txt = self.ent_venda.get().replace(",", ".").strip()
            qtd_txt = self.ent_qtd.get().strip()
            ncm = "".join(ch for ch in self.ent_ncm.get().strip() if ch.isdigit())[:8]
            compat = self.ent_compat.get().strip().upper()
            qtd_min_txt = self.ent_qtd_min.get().strip()
            aliquota_ibs_txt = self.ent_aliquota_ibs.get().strip().replace(",", ".") if hasattr(self, "ent_aliquota_ibs") else ""
            aliquota_cbs_txt = self.ent_aliquota_cbs.get().strip().replace(",", ".") if hasattr(self, "ent_aliquota_cbs") else ""
            valor_ibs_txt = self.ent_valor_ibs.get().strip().replace(",", ".") if hasattr(self, "ent_valor_ibs") else ""
            valor_cbs_txt = self.ent_valor_cbs.get().strip().replace(",", ".") if hasattr(self, "ent_valor_cbs") else ""
            reforma_json = self.ent_reforma_json.get().strip() if hasattr(self, "ent_reforma_json") else ""

            # 3. Se o campo estiver vazio, vira 0.0 (evita o erro de valor inválido)
            c = float(custo_txt) if custo_txt else 0.0
            m = float(margem_txt) if margem_txt else 0.0
            v = float(venda_txt) if venda_txt else 0.0
            q = int(qtd_txt) if qtd_txt else 0
            q_min = int(qtd_min_txt) if qtd_min_txt else 3
            aliq_ibs = float(aliquota_ibs_txt) if aliquota_ibs_txt else 0.0
            aliq_cbs = float(aliquota_cbs_txt) if aliquota_cbs_txt else 0.0
            val_ibs = float(valor_ibs_txt) if valor_ibs_txt else 0.0
            val_cbs = float(valor_cbs_txt) if valor_cbs_txt else 0.0

            # 4. Lógica: Se você digitou a Margem mas não a Venda, ele calcula agora
            if v == 0 and m > 0 and c > 0:
                v = c + (c * (m / 100))

            # 5. Salva no Banco de Dados (UPDATE se em edição, INSERT caso contrário)
            produto_em_edicao = getattr(self, "_produto_em_edicao", None)
            with get_db_connection() as conn:
                cursor = conn.cursor()
                garantir_estrutura_reforma_tributaria(cursor)
                colunas = self._colunas_produtos(cursor)

                campos = ["nome", "preco_custo", "preco_venda", "estoque"]
                valores = [nome, c, v, q]

                if "ncm" in colunas:
                    campos.append("ncm")
                    valores.append(ncm)
                if "compatibilidade" in colunas:
                    campos.append("compatibilidade")
                    valores.append(compat)
                if "quantidade_minima" in colunas:
                    campos.append("quantidade_minima")
                    valores.append(q_min)
                if "aliquota_ibs" in colunas:
                    campos.append("aliquota_ibs")
                    valores.append(aliq_ibs)
                if "aliquota_cbs" in colunas:
                    campos.append("aliquota_cbs")
                    valores.append(aliq_cbs)
                if "valor_ibs" in colunas:
                    campos.append("valor_ibs")
                    valores.append(val_ibs)
                if "valor_cbs" in colunas:
                    campos.append("valor_cbs")
                    valores.append(val_cbs)
                if "reforma_tributaria_json" in colunas:
                    campos.append("reforma_tributaria_json")
                    valores.append(reforma_json or "{}")

                if produto_em_edicao:
                    set_clause = ", ".join(f"{campo} = ?" for campo in campos)
                    cursor.execute(
                        f"UPDATE produtos SET {set_clause} WHERE id = ?",
                        (*valores, int(produto_em_edicao)),
                    )
                else:
                    placeholders = ", ".join(["?"] * len(campos))
                    cursor.execute(
                        f"INSERT INTO produtos ({', '.join(campos)}) VALUES ({placeholders})",
                        valores,
                    )
                conn.commit()
                self._produto_em_edicao = None
            
            # 6. Atualiza a lista e limpa os campos
            self.carregar_dados()
            for e in [self.ent_nome, self.ent_compat, self.ent_ncm, self.ent_custo, self.ent_margem, self.ent_venda, self.ent_qtd, self.ent_qtd_min, self.ent_aliquota_ibs, self.ent_aliquota_cbs, self.ent_valor_ibs, self.ent_valor_cbs, self.ent_reforma_json]:
                e.delete(0, 'end')
            self.ent_qtd_min.insert(0, "3")
            if getattr(self, "_reforma_visivel", False):
                self._alternar_painel_reforma_tributaria()
            
            messagebox.showinfo("Sucesso", "Produto guardado com sucesso!")

        except ValueError:
            messagebox.showerror("Erro", "Nos campos de Custo, Margem, Venda e Qtd, use apenas números!")
        except Exception as e:
            messagebox.showerror("Erro", f"Erro inesperado: {e}")

    def carregar_dados(self):
        for i in self.tabela.get_children(): self.tabela.delete(i)
        try:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                colunas = self._colunas_produtos(cursor)
                tem_ncm = "ncm" in colunas
                tem_compat = "compatibilidade" in colunas
                tem_qmin = "quantidade_minima" in colunas

                select_ncm = "COALESCE(ncm,'')" if tem_ncm else "''"
                select_compat = "COALESCE(compatibilidade,'')" if tem_compat else "''"
                select_qmin = "COALESCE(quantidade_minima, 3)" if tem_qmin else "3"

                termo = ""
                if hasattr(self, "ent_busca_estoque"):
                    termo = str(self.ent_busca_estoque.get() or "").strip().upper()
                if termo:
                    like = f"%{termo}%"
                    filtros = ["UPPER(COALESCE(nome, '')) LIKE ?"]
                    params = [like]
                    if tem_ncm:
                        filtros.append("UPPER(COALESCE(ncm, '')) LIKE ?")
                        params.append(like)
                    if tem_compat:
                        filtros.append("UPPER(COALESCE(compatibilidade, '')) LIKE ?")
                        params.append(like)

                    cursor.execute(
                        f"""
                        SELECT id, nome, preco_custo, preco_venda, estoque,
                               {select_ncm},
                               {select_compat}, {select_qmin}
                        FROM produtos
                        WHERE {' OR '.join(filtros)}
                        ORDER BY nome
                        """,
                        tuple(params),
                    )
                else:
                    cursor.execute(
                        f"""
                        SELECT id, nome, preco_custo, preco_venda, estoque,
                               {select_ncm},
                               {select_compat}, {select_qmin}
                        FROM produtos
                        ORDER BY nome
                        """
                    )
                for linha in cursor.fetchall():
                    id_p, nome, custo, venda, qtd, ncm, compat, qtd_min = linha
                    margem = ((venda - custo) / custo * 100) if custo > 0 else 0
                    if str(getattr(self, "role", "VENDEDOR")).upper() == "ADMIN":
                        valores = (id_p, nome, f"{custo:.2f}", f"{venda:.2f}", f"{margem:.1f}%", qtd, ncm, compat, qtd_min)
                    else:
                        valores = (id_p, nome, "", f"{venda:.2f}", "", qtd, ncm, compat, qtd_min)
                    self.tabela.insert(
                        "",
                        "end",
                        values=valores,
                    )
        except Exception as e:
            logger.exception("Erro ao carregar produtos: %s", e)

    def excluir_produto(self):
        sel = self.tabela.selection()
        if not sel: return
        if messagebox.askyesno("Confirmar", "Excluir produto?"):
            id_p = self.tabela.item(sel[0], "values")[0]
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("DELETE FROM produtos WHERE id = ?", (id_p,))
                conn.commit()
            self.carregar_dados()

    def selecionar_produto(self, event):
        selecao = self.tabela.selection()
        if not selecao: return
        item = self.tabela.item(selecao[0], "values")
        if hasattr(self.master, "adicionar_item_ao_orcamento"):
            # Fechamento seguro antes de interagir com a master
            self.update_idletasks()
            self.after(200, lambda: self.destroy())
            # item[1] é o nome, item[3] é o preço de venda
            self.master.adicionar_item_ao_orcamento(item[1], float(item[3]))

    def _buscar_ncm_em_segundo_produto(self, nome: str):
        """Busca sugestões de NCM para o nome do produto."""
        return buscar_ncm(nome, permitir_multiplo=True, modo="inteligente")

    def _on_nome_focus_out(self, event=None):
        """Ao sair do campo nome, sugere NCM automaticamente se houver correspondência única confiável."""
        nome = str(self.ent_nome.get() or "").strip()
        ncm_atual = str(self.ent_ncm.get() or "").strip()

        if not nome:
            return

        # Se NCM já preenchido manualmente, preserva
        if ncm_atual:
            return

        resultados = self._buscar_ncm_em_segundo_produto(nome)

        if not resultados:
            return

        # Filtra resultados com confiança suficiente (>= 0.8)
        bons = [r for r in resultados if r.get("confianca", 0) >= 0.8]

        if len(bons) == 1:
            # Correspondência única confiável: preenche automaticamente sem confirmação
            self.ent_ncm.delete(0, "end")
            self.ent_ncm.insert(0, bons[0]["codigo"])
        else:
            # Múltiplas opções ou baixa confiança: apresenta alternativas ao operador
            alternativas = "\n".join(
                f"{r.get('codigo_formatado', r.get('codigo', ''))} - {r.get('descricao', '')}"
                for r in resultados[:5]
            )
            messagebox.showinfo(
                t("msg_titulo_alternativas_ncm", default="Alternativas de NCM"),
                t(
                    "msg_ncm_multiplas_opcoes",
                    default="Foram encontradas múltiplas opções de NCM para '{nome}':\n\n{alternativas}\n\nSelecione a mais adequada manualmente.",
                ).format(nome=nome, alternativas=alternativas),
                parent=self,
            )

    def abrir_fornecedores_produto(self):
        selecao = self.tabela.selection()
        if not selecao:
            messagebox.showwarning("Fornecedores", "Selecione um produto na tabela.", parent=self)
            return
        item = self.tabela.item(selecao[0], "values")
        produto_id = int(item[0])
        produto_nome = item[1]
        role = str(getattr(self.master, "role", getattr(self, "role", "VENDEDOR"))).upper()
        FrmFornecedoresProduto(self, produto_id=produto_id, produto_nome=produto_nome, role=role)


class FrmCadastroUsuarios(ctk.CTkToplevel):
    def __init__(self, master):
        super().__init__(master)
        self.title("Cadastro de Usuários")
        self.geometry("430x500")
        self.resizable(False, False)

        self.update_idletasks()
        x = (self.winfo_screenwidth() // 2) - (430 // 2)
        y = (self.winfo_screenheight() // 2) - (500 // 2)
        self.geometry(f"+{x}+{y}")

        self.lift()
        self.focus_force()
        self.grab_set()

        self.protocol("WM_DELETE_WINDOW", self.destroy)
        form = ctk.CTkFrame(self)
        form.pack(fill="both", expand=True, padx=20, pady=10)

        self.ent_usuario = ctk.CTkEntry(form, placeholder_text=t("ui_usu_rio"), width=320, height=40)
        self.ent_usuario.pack(pady=(20, 10))

        self.ent_senha = ctk.CTkEntry(form, placeholder_text=t("ui_senha"), show="*", width=320, height=40)
        self.ent_senha.pack(pady=10)

        self.ent_confirma = ctk.CTkEntry(form, placeholder_text=t("ui_confirmar_senha"), show="*", width=320, height=40)
        self.ent_confirma.pack(pady=10)

        self.role_var = ctk.StringVar(value="VENDEDOR")
        self.opt_role = ctk.CTkOptionMenu(form, values=["VENDEDOR", "OFICINA", "ADMIN"], variable=self.role_var, width=320)
        self.opt_role.pack(pady=10)

        ctk.CTkLabel(
            form,
            text=t("ui_somente_usu_rios_admin_podem_acessar_esta_tela"),
            text_color="#95a5a6"
        ).pack(pady=(0, 10))

        self.lbl_status = ctk.CTkLabel(form, text="", text_color="red")
        self.lbl_status.pack(pady=(0, 10))

        ctk.CTkButton(form, text=t("ui_salvar_usu_rio"), fg_color="#27ae60", command=self.salvar_usuario, width=320, height=42).pack(pady=(5, 20))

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

    def salvar_usuario(self):
        usuario = self.ent_usuario.get().strip()
        senha = self.ent_senha.get().strip()
        confirma = self.ent_confirma.get().strip()
        role = self.role_var.get().strip().upper() or "VENDEDOR"

        if not usuario or not senha or not confirma:
            self.lbl_status.configure(text=t("ui_preencha_todos_os_campos"), text_color="red")
            return

        if senha != confirma:
            self.lbl_status.configure(text=t("ui_as_senhas_n_o_coincidem"), text_color="red")
            return

        senha_ok, msg = validate_password(senha)
        if not senha_ok:
            self.lbl_status.configure(text=msg, text_color="red")
            return

        try:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT INTO usuarios (usuario, senha, role) VALUES (?, ?, ?)",
                    (usuario, hash_password(senha), role)
                )
                conn.commit()

            messagebox.showinfo("Sucesso", f"Usuário '{usuario}' criado com perfil {role}.", parent=self)
            
            # Fechamento seguro para evitar erro 'can't delete Tcl command'
            self.destroy()
        except sqlite3.IntegrityError:
            self.lbl_status.configure(text=t("ui_usu_rio_j_existe"), text_color="red")
        except Exception as e:
            self.lbl_status.configure(text=f"Erro ao salvar: {e}", text_color="red")

# =================================================================
# RELATÓRIO DE DESEMPENHO (ADMIN)
# =================================================================
class FrmRelatorioDesempenho(ctk.CTkToplevel):
    def __init__(self, master):
        super().__init__(master)
        self.title("RELATÓRIO DE DESEMPENHO")
        self.geometry("560x720")
        self.resizable(False, True)
        self.configure(fg_color="#0d1117")
        
        self.update()
        self.attributes('-topmost', True)
        self.focus_force()
        self.after(300, lambda: self.attributes('-topmost', False))
        self.update()
        self.grab_set()
        self._aplicar_maximizacao()
        self.after(120, self._aplicar_maximizacao)

        hoje = datetime.now()
        inicio_mes = hoje.replace(day=1)

        # --- Header ---
        header = ctk.CTkFrame(self, fg_color="#1f2a38", corner_radius=15)
        header.pack(fill="x", padx=20, pady=(20, 5))
        ctk.CTkLabel(
            header, text=t("ui_relat_rio_de_desempenho"),
            font=("Arial", 20, "bold"), text_color="orange"
        ).pack(pady=(15, 8))

        f_periodo = ctk.CTkFrame(header, fg_color="#1f2a38")
        f_periodo.pack(pady=(0, 14))
        ctk.CTkLabel(f_periodo, text=t("label_de"), font=("Arial", 12), text_color="#bdc3c7").pack(side="left", padx=(10, 4))
        self.ent_inicio = ctk.CTkEntry(f_periodo, width=105, placeholder_text="01/04/2026")
        self.ent_inicio.insert(0, inicio_mes.strftime("%d/%m/%Y"))
        self.ent_inicio.pack(side="left", padx=4)
        ctk.CTkLabel(f_periodo, text="à", font=("Arial", 12), text_color="#bdc3c7").pack(side="left", padx=4)
        self.ent_fim = ctk.CTkEntry(f_periodo, width=105, placeholder_text="30/04/2026")
        self.ent_fim.insert(0, hoje.strftime("%d/%m/%Y"))
        self.ent_fim.pack(side="left", padx=4)
        ctk.CTkButton(
            f_periodo, text=t("ui_atualizar_1"), fg_color="#2980b9", hover_color="#3498db",
            width=120, command=self.carregar_dados
        ).pack(side="left", padx=(10, 5))

        # --- Área de conteúdo ---
        self.scroll = ctk.CTkScrollableFrame(self, fg_color="#0d1117", corner_radius=0)
        self.scroll.pack(fill="both", expand=True, padx=12, pady=8)

        self.carregar_dados()

        self.protocol("WM_DELETE_WINDOW", self.destroy)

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

    def _aplicar_maximizacao(self):
        try:
            self.state("zoomed")
            return
        except Exception:
            pass
        try:
            self.attributes("-zoomed", True)
            return
        except Exception:
            pass
        try:
            w = self.winfo_screenwidth()
            h = self.winfo_screenheight()
            self.geometry(f"{w}x{h}+0+0")
        except Exception:
            pass

    def _parse_data(self, texto):
        try:
            return datetime.strptime(texto.strip(), "%d/%m/%Y").date()
        except Exception:
            return None

    def _secao_titulo(self, texto):
        f = ctk.CTkFrame(self.scroll, fg_color="#1f2a38", corner_radius=10)
        f.pack(fill="x", padx=5, pady=(12, 2))
        ctk.CTkLabel(
            f, text=texto, font=("Arial", 13, "bold"), text_color="orange"
        ).pack(pady=8, padx=15, anchor="w")

    def _card_linha(self, label, valor, cor_valor="#ecf0f1", negrito=False):
        f = ctk.CTkFrame(self.scroll, fg_color="#161f2c", corner_radius=8)
        f.pack(fill="x", padx=5, pady=2)
        ctk.CTkLabel(
            f, text=label, font=("Arial", 12), text_color="#bdc3c7", anchor="w"
        ).pack(side="left", padx=15, pady=9)
        fnt = ("Arial", 12, "bold") if negrito else ("Arial", 12)
        ctk.CTkLabel(
            f, text=valor, font=fnt, text_color=cor_valor, anchor="e"
        ).pack(side="right", padx=15, pady=9)

    def _separador(self):
        f = ctk.CTkFrame(self.scroll, fg_color="#2c3e50", height=2, corner_radius=0)
        f.pack(fill="x", padx=20, pady=4)

    def carregar_dados(self):
        for w in self.scroll.winfo_children():
            w.destroy()

        dt_inicio = self._parse_data(self.ent_inicio.get())
        dt_fim = self._parse_data(self.ent_fim.get())

        if not dt_inicio or not dt_fim:
            ctk.CTkLabel(
                self.scroll, text=t("ui_datas_inv_lidas_use_dd_mm_aaaa"),
                text_color="#ff6b6b", font=("Arial", 12)
            ).pack(pady=20)
            return

        d_ini = dt_inicio.strftime("%Y-%m-%d")
        d_fim = dt_fim.strftime("%Y-%m-%d")

        # Helper para converter data dd/mm/yyyy → yyyy-mm-dd no SQLite
        fmt_data = "date(substr({col},7,4)||'-'||substr({col},4,2)||'-'||substr({col},1,2))"
        data_orc = fmt_data.format(col="data")
        data_cx  = fmt_data.format(col="data")

        try:
            with get_db_connection() as conn:
                cur = conn.cursor()

                # --- OPERACIONAL ---
                cur.execute(
                    f"SELECT COUNT(*) FROM orcamentos_aguardo WHERE {data_orc} BETWEEN ? AND ?",
                    (d_ini, d_fim)
                )
                total_criados = cur.fetchone()[0]

                cur.execute(
                    "SELECT COUNT(*) FROM orcamentos_aguardo WHERE UPPER(status) = 'APROVADO'"
                )
                bancada = cur.fetchone()[0]

                cur.execute(
                    f"SELECT COUNT(*) FROM orcamentos_aguardo WHERE UPPER(COALESCE(status,'')) IN {STATUS_ORCAMENTO_SQL}"
                )
                aguardando = cur.fetchone()[0]

                cur.execute(
                    f"""SELECT COUNT(*) FROM orcamentos_aguardo
                        WHERE UPPER(status) = 'FINALIZADO'
                        AND {data_orc} BETWEEN ? AND ?""",
                    (d_ini, d_fim)
                )
                finalizados = cur.fetchone()[0]

                cur.execute(
                    f"""SELECT COUNT(*) FROM orcamentos_aguardo
                        WHERE UPPER(status) = 'REPROVADO'
                        AND {data_orc} BETWEEN ? AND ?""",
                    (d_ini, d_fim)
                )
                reprovados = cur.fetchone()[0]

                # --- FINANCEIRO ---
                cur.execute(
                    f"""SELECT COALESCE(SUM(valor), 0) FROM fluxo_caixa
                        WHERE UPPER(tipo) = 'ENTRADA'
                        AND {data_cx} BETWEEN ? AND ?""",
                    (d_ini, d_fim)
                )
                total_entradas = float(cur.fetchone()[0] or 0)

                cur.execute(
                    f"""SELECT COALESCE(SUM(valor), 0) FROM fluxo_caixa
                        WHERE UPPER(tipo) IN ('SAÍDA','SAIDA')
                        AND {data_cx} BETWEEN ? AND ?""",
                    (d_ini, d_fim)
                )
                total_saidas = float(cur.fetchone()[0] or 0)

                lucro = total_entradas - total_saidas

                # --- SALDO A RECEBER ---
                cur.execute(
                    "SELECT COALESCE(SUM(saldo), 0) FROM orcamentos_aguardo WHERE UPPER(status) = 'APROVADO'"
                )
                saldo_receber = float(cur.fetchone()[0] or 0)

        except Exception as e:
            ctk.CTkLabel(
                self.scroll, text=f"Erro ao carregar dados:\n{e}",
                text_color="#ff6b6b", wraplength=500
            ).pack(pady=20, padx=20)
            return

        # --- Título do período ---
        ctk.CTkLabel(
            self.scroll,
            text=f"📅  {dt_inicio.strftime('%d/%m/%Y')}  à  {dt_fim.strftime('%d/%m/%Y')}",
            font=("Arial", 13, "bold"), text_color="#64b5f6"
        ).pack(pady=(6, 2), anchor="w", padx=12)

        # --- OPERACIONAL ---
        self._secao_titulo("--- OPERACIONAL ---")
        self._card_linha(
            "Total de Serviços Criados:", str(total_criados),
            "#64b5f6" if total_criados > 0 else "#ecf0f1"
        )
        self._card_linha(
            "Serviços Pendentes (Bancada):", str(bancada),
            "#FFD700" if bancada > 0 else "#ecf0f1"
        )
        self._card_linha(
            "Orçamentos aguardando Aprovação:", str(aguardando),
            "#FFD700" if aguardando > 0 else "#ecf0f1"
        )
        self._card_linha(
            "Finalizados no Período:", str(finalizados),
            "#00e676" if finalizados > 0 else "#ecf0f1"
        )
        self._card_linha(
            "Reprovados no Período:", str(reprovados),
            "#ff6b6b" if reprovados > 0 else "#ecf0f1"
        )

        # --- FINANCEIRO ---
        self._secao_titulo("--- FINANCEIRO (CAIXA) ---")
        self._card_linha(
            "TOTAL DE ENTRADAS:", f"R$ {total_entradas:.2f}",
            "#00e676" if total_entradas > 0 else "#ecf0f1", negrito=True
        )
        self._card_linha(
            "TOTAL DE SAÍDAS (DESPESAS):", f"R$ {total_saidas:.2f}",
            "#ff6b6b" if total_saidas > 0 else "#ecf0f1", negrito=True
        )
        self._separador()
        cor_lucro = "#00e676" if lucro > 0 else ("#ff6b6b" if lucro < 0 else "#ecf0f1")
        self._card_linha("LUCRO REAL (CAIXA):", f"R$ {lucro:.2f}", cor_lucro, negrito=True)

        # --- PREVISÃO ---
        self._secao_titulo("--- PREVISÃO DE RECEBIMENTO ---")
        self._card_linha(
            "SALDO A RECEBER (OS ABERTAS):", f"R$ {saldo_receber:.2f}",
            "#FFD700" if saldo_receber > 0 else "#ecf0f1", negrito=True
        )


class FrmDadosOficina(ctk.CTkToplevel):
    def _revert_withdraw_after_windows_set_titlebar_color(self):
        """Workaround para callback interno do CustomTkinter em alguns ambientes Windows/Python 3.14."""
        try:
            if self.winfo_exists():
                self.deiconify()
        except Exception:
            pass

    def inicializar_firebase(self):
        """
        Inicializa o Firebase Admin SDK com as credenciais e URL do Realtime Database.
        """
        import os
        try:
            cred_path = _resolver_recurso('google-services.json') # Padronizado para google-services.json
            db_url = str((obter_firebase_web_config() or {}).get('databaseURL') or '').strip()
            if not db_url:
                return
            if not firebase_admin._apps:
                cred = credentials.Certificate(cred_path)
                firebase_admin.initialize_app(cred, {
                    'databaseURL': db_url
                })
        except Exception as e:
            print(f"Erro ao inicializar Firebase: {e}")
            # Não interrompe o fluxo caso falhe

    def __init__(self, master):
        self._timers_dados = set()
        super().__init__(master)
        self._encerrando_aplicacao = False
        self._backup_cancelamento = None
        self._backup_thread = None
        self._backup_fila = queue.Queue()
        self._backup_prazo = 0.0
        self._backup_expirou = False
        self._backup_somente_conectar = False
        self._restauro_cancelamento = None
        self._restauro_thread = None
        self._restauro_fechar = False
        self._status_motor_fiscal_ativo = None
        self.title("Dados da Oficina")
        self.geometry("980x760")
        self.resizable(True, True)
        self.grab_set()
        self.update()
        self.attributes('-topmost', True) #
        self.focus_force()
        self.after(300, lambda: self.attributes('-topmost', False))
        self.janela_dados_oficina_aberta = True # Flag para controle de duplicidade
        ctk.CTkLabel(self, text=t("ui_dados_da_oficina"), font=("Arial", 22, "bold"), text_color="orange").pack(pady=(16, 6))

        container = ctk.CTkScrollableFrame(self, fg_color="#1f2a38", corner_radius=12)
        self.update_idletasks()
        container.pack(fill="both", expand=True, padx=16, pady=(0, 10))

        form = container
        form.grid_columnconfigure(0, weight=1)
        form.grid_columnconfigure(1, weight=1)

        linha = 0

        def _lbl(txt):
            nonlocal linha
            ctk.CTkLabel(form, text=txt, anchor="w", text_color="orange", font=("Arial", 12, "bold")).grid(
                row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(6, 2)
            )
            linha += 1

        def _entry(attr, placeholder):
            nonlocal linha
            ent = ctk.CTkEntry(
                form,
                placeholder_text=placeholder,
                height=34,
                fg_color="#f8fafc",
                border_width=2,
                border_color="#1d4ed8",
                text_color="#0f1720",
                placeholder_text_color="#64748b",
            )
            ent.grid(row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 6))
            setattr(self, attr, ent)
            linha += 1

        _lbl("Nome da oficina")
        _entry("ent_nome", "Nome da oficina")
        _lbl("CNPJ da oficina")
        _entry("ent_cnpj", "00.000.000/0000-00")
        _lbl("Endereço da oficina")
        _entry("ent_endereco", "Endereço da oficina")
        _lbl("Telefone")
        _entry("ent_telefone", "Telefone")
        _lbl("Chave PIX")
        _entry("ent_pix", "Chave PIX")

        _lbl("Logo da oficina (usado no PDF)")
        f_logo = ctk.CTkFrame(form, fg_color="transparent")
        f_logo.grid(row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 6))
        f_logo.grid_columnconfigure(0, weight=1)
        self.ent_logo = ctk.CTkEntry(
            f_logo,
            placeholder_text=t("ui_caminho_do_logo_da_oficina"),
            height=34,
            fg_color="#f8fafc",
            border_width=2,
            border_color="#1d4ed8",
            text_color="#0f1720",
            placeholder_text_color="#64748b",
        )
        self.ent_logo.grid(row=0, column=0, sticky="ew")
        ctk.CTkButton(f_logo, text=t("ui_escolher"), width=90, fg_color="#2980b9", command=self.escolher_logo).grid(row=0, column=1, padx=(8, 0))
        linha += 1

        _lbl("Imagem do patrocinador (direita)")
        f_logo_dir = ctk.CTkFrame(form, fg_color="transparent")
        f_logo_dir.grid(row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 6))
        f_logo_dir.grid_columnconfigure(0, weight=1)
        self.ent_logo_dir = ctk.CTkEntry(
            f_logo_dir,
            placeholder_text=t("ui_caminho_da_imagem_do_patrocinador_direita"),
            height=34,
            fg_color="#f8fafc",
            border_width=2,
            border_color="#1d4ed8",
            text_color="#0f1720",
            placeholder_text_color="#64748b",
        )
        self.ent_logo_dir.grid(row=0, column=0, sticky="ew")
        ctk.CTkButton(f_logo_dir, text=t("ui_escolher"), width=90, fg_color="#8e44ad", command=self.escolher_logo_direita).grid(row=0, column=1, padx=(8, 0))
        linha += 1

        ctk.CTkFrame(form, height=2, fg_color="#2e4a6a").grid(row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(10, 6))
        linha += 1
        ctk.CTkLabel(form, text=t("ui_backup_na_nuvem"), anchor="w", text_color="#3498db", font=("Arial", 13, "bold")).grid(
            row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 2)
        )
        linha += 1
        ctk.CTkLabel(form, text=t("ui_e_mail_para_backup_na_nuvem"), anchor="w", text_color="#aab4be", font=("Arial", 11)).grid(
            row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 2)
        )
        linha += 1
        self.ent_email = ctk.CTkEntry(
            form,
            placeholder_text=t("ui_exemplo_gmail_com"),
            height=34,
            fg_color="#f8fafc",
            border_width=2,
            border_color="#1d4ed8",
            text_color="#0f1720",
            placeholder_text_color="#64748b",
        )
        self.ent_email.grid(row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 6))
        linha += 1

        self.btn_google = ctk.CTkButton(
            form,
            text=t("ui_entrar_no_google_drive"),
            width=200,
            fg_color="#1a73e8",
            hover_color="#1558b0",
            command=self.conectar_google_drive_oficial,
        )
        self.btn_google.grid(row=linha, column=0, sticky="w", padx=10, pady=(0, 8))
        linha += 1

        f_drive_actions = ctk.CTkFrame(form, fg_color="transparent")
        f_drive_actions.grid(row=linha, column=0, columnspan=2, sticky="w", padx=10, pady=(0, 8))
        self.btn_backup_drive = ctk.CTkButton(
            f_drive_actions,
            text=t("ui_backup_para_o_drive"),
            width=200,
            fg_color="#27ae60",
            hover_color="#1f8d4d",
            command=self.backup_para_drive_manual,
        )
        self.btn_backup_drive.grid(row=0, column=0, padx=(0, 8))
        self.btn_restaurar_drive = ctk.CTkButton(
            f_drive_actions,
            text=t("ui_restaurar_do_drive"),
            width=200,
            fg_color="#d68910",
            hover_color="#b9770e",
            command=self.restaurar_do_drive_manual,
        )
        self.btn_restaurar_drive.grid(row=0, column=1)
        self.btn_cancelar_backup = ctk.CTkButton(
            f_drive_actions, text="Cancelar backup", width=140,
            command=self._cancelar_backup_drive, state="disabled",
        )
        self.btn_cancelar_backup.grid(row=0, column=2, padx=(8, 0))
        self.btn_autorizar_backup = ctk.CTkButton(
            f_drive_actions, text="Autorizar Google", width=140,
            command=self._autorizar_backup_drive, state="disabled",
        )
        self.btn_autorizar_backup.grid(row=0, column=3, padx=(8, 0))
        linha += 1
        self.lbl_status_backup = ctk.CTkLabel(form, text="", anchor="w", text_color="#cbd5e1")
        self.lbl_status_backup.grid(row=linha, column=0, columnspan=2, sticky="ew", padx=10)
        linha += 1

        ctk.CTkFrame(form, height=2, fg_color="#2e4a6a").grid(row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(8, 6))
        linha += 1
        ctk.CTkLabel(form, text=t("ui_configura_o_fiscal_acbr"), anchor="w", text_color="#64b5f6", font=("Arial", 13, "bold")).grid(
            row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 2)
        )
        linha += 1

        ctk.CTkButton(
            form,
            text=t("ui_configurar_acbr"),
            width=220,
            fg_color="#1f6aa5",
            hover_color="#1a5a8b",
            font=("Arial", 12, "bold"),
            command=self.abrir_configuracao_instalacao_acbr,
        ).grid(row=linha, column=0, sticky="w", padx=10, pady=(0, 8))
        linha += 1

        ctk.CTkLabel(form, text=t("ui_modalidade_fiscal"), anchor="w", text_color="#aab4be", font=("Arial", 11)).grid(
            row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 2)
        )
        linha += 1
        self.var_modalidade_fiscal = ctk.StringVar(value="NF-e (Venda)")
        self.opt_modalidade_fiscal = ctk.CTkOptionMenu(
            form,
            values=["NF-e (Venda)", "NFS-e (Serviço)"],
            variable=self.var_modalidade_fiscal,
            height=34,
            fg_color="#1f6aa5",
            button_color="#1a5a8b",
            button_hover_color="#174a71",
            dropdown_fg_color="#1f2a38",
        )
        self.opt_modalidade_fiscal.grid(row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 6))
        linha += 1

        ctk.CTkLabel(form, text=t("ui_cnpj_emitente_nf_e"), anchor="w", text_color="#aab4be", font=("Arial", 11)).grid(
            row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 2)
        )
        linha += 1
        self.ent_fiscal_cnpj = ctk.CTkEntry(
            form,
            placeholder_text="00.000.000/0000-00",
            height=34,
            fg_color="#f8fafc",
            border_width=2,
            border_color="#1d4ed8",
            text_color="#0f1720",
            placeholder_text_color="#64748b",
        )
        self.ent_fiscal_cnpj.grid(row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 6))
        linha += 1

        ctk.CTkLabel(form, text=t("ui_ie_inscri_o_estadual"), anchor="w", text_color="#aab4be", font=("Arial", 11)).grid(
            row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 2)
        )
        linha += 1
        self.ent_fiscal_ie = ctk.CTkEntry(
            form,
            placeholder_text=t("ui_inscri_o_estadual"),
            height=34,
            fg_color="#f8fafc",
            border_width=2,
            border_color="#1d4ed8",
            text_color="#0f1720",
            placeholder_text_color="#64748b",
        )
        self.ent_fiscal_ie.grid(row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 6))
        linha += 1

        ctk.CTkLabel(form, text=t("ui_token_fiscal"), anchor="w", text_color="#aab4be", font=("Arial", 11)).grid(
            row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 2)
        )
        linha += 1
        self.ent_fiscal_token = ctk.CTkEntry(
            form,
            placeholder_text=t("ui_token_csc_do_emissor"),
            height=34,
            fg_color="#f8fafc",
            border_width=2,
            border_color="#1d4ed8",
            text_color="#0f1720",
            placeholder_text_color="#64748b",
        )
        self.ent_fiscal_token.grid(row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 6))
        linha += 1

        ctk.CTkLabel(form, text=t("ui_caminho_do_certificado_a1"), anchor="w", text_color="#aab4be", font=("Arial", 11)).grid(
            row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 2)
        )
        linha += 1
        f_cert_a1 = ctk.CTkFrame(form, fg_color="transparent")
        f_cert_a1.grid(row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 6))
        f_cert_a1.grid_columnconfigure(0, weight=1)
        self.ent_fiscal_cert_a1 = ctk.CTkEntry(
            f_cert_a1,
            placeholder_text=t("ui_caminho_do_certificado_a1_pfx_p12"),
            height=34,
            fg_color="#f8fafc",
            border_width=2,
            border_color="#1d4ed8",
            text_color="#0f1720",
            placeholder_text_color="#64748b",
        )
        self.ent_fiscal_cert_a1.grid(row=0, column=0, sticky="ew")
        ctk.CTkButton(
            f_cert_a1,
            text=t("ui_escolher"),
            width=90,
            fg_color="#2980b9",
            command=self.escolher_certificado_a1,
        ).grid(row=0, column=1, padx=(8, 0))
        ctk.CTkButton(
            f_cert_a1,
            text="Validar",
            width=82,
            command=self.validar_certificado_a1_ui,
        ).grid(row=0, column=2, padx=(8, 0))
        linha += 1

        ctk.CTkLabel(form, text="Senha do certificado A1 (protegida neste Windows)", anchor="w", text_color="#aab4be", font=("Arial", 11)).grid(
            row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 2)
        )
        linha += 1
        f_senha_fiscal = ctk.CTkFrame(form, fg_color="transparent")
        f_senha_fiscal.grid(row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 6))
        f_senha_fiscal.grid_columnconfigure(0, weight=1)
        self.ent_fiscal_senha = ctk.CTkEntry(
            f_senha_fiscal,
            placeholder_text="Vazio mantém a senha protegida já salva",
            show="*",
            height=34,
            fg_color="#f8fafc",
            text_color="#0f1720",
        )
        self.ent_fiscal_senha.grid(row=0, column=0, sticky="ew")
        ctk.CTkButton(
            f_senha_fiscal,
            text="Limpar senha salva",
            width=130,
            command=self.limpar_senha_certificado_a1,
        ).grid(row=0, column=1, padx=(8, 0))
        linha += 1

        ctk.CTkLabel(form, text="Ambiente de emissão", anchor="w", text_color="#aab4be", font=("Arial", 11)).grid(
            row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 2)
        )
        linha += 1
        self.var_ambiente_fiscal = ctk.StringVar(value="Homologação")
        self.opt_ambiente_fiscal = ctk.CTkOptionMenu(
            form,
            values=["Homologação", "Produção (bloqueada)"],
            variable=self.var_ambiente_fiscal,
            height=34,
            fg_color="#1f6aa5",
        )
        self.opt_ambiente_fiscal.grid(row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 6))
        linha += 1
        self.var_transmissao_homologacao = tk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            form,
            text="Permitir transmissão fiscal em homologação (sem produção)",
            variable=self.var_transmissao_homologacao,
            text_color="#fbbf24",
        ).grid(row=linha, column=0, columnspan=2, sticky="w", padx=10, pady=(0, 8))
        linha += 1

        for atributo, rotulo, chave, comando in (
            ("ent_acbr_dll_dir", "Pasta da ACBrLibNFe", "acbr_path", self.escolher_pasta_acbr_lib),
            ("ent_diretorio_fiscal", "Diretório local de XML e documentos fiscais", "acbr_storage_path", self.escolher_diretorio_fiscal),
        ):
            ctk.CTkLabel(form, text=rotulo, anchor="w", text_color="#aab4be", font=("Arial", 11)).grid(
                row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 2)
            )
            linha += 1
            campo = ctk.CTkFrame(form, fg_color="transparent")
            campo.grid(row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 6))
            campo.grid_columnconfigure(0, weight=1)
            entrada = ctk.CTkEntry(campo, height=34, fg_color="#f8fafc", text_color="#0f1720")
            entrada.grid(row=0, column=0, sticky="ew")
            setattr(self, atributo, entrada)
            ctk.CTkButton(campo, text="Escolher", width=90, command=comando).grid(row=0, column=1, padx=(8, 0))
            linha += 1

        ctk.CTkLabel(form, text=t("ui_configura_o_de_rede_da_oficina"), anchor="w", text_color="#aab4be", font=("Arial", 11)).grid(
            row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 2)
        )
        linha += 1
        f_rede = ctk.CTkFrame(form, fg_color="transparent")
        f_rede.grid(row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 10))
        f_rede.grid_columnconfigure(1, weight=1)
        self.btn_localizar_rede = ctk.CTkButton(
            f_rede,
            text=t("ui_localizar_oficina_na_rede"),
            width=280,
            height=34,
            fg_color="#1f6aa5",
            hover_color="#1a5a8b",
            command=self.localizar_oficina_rede_cfg,
        )
        self.btn_localizar_rede.grid(row=0, column=0, padx=(0, 8), pady=0)
        self.lbl_rede = ctk.CTkLabel(f_rede, text="", anchor="w", text_color="#94a3b8", font=("Arial", 10))
        self.lbl_rede.grid(row=0, column=1, sticky="ew")
        linha += 1

        ctk.CTkFrame(form, height=2, fg_color="#2e4a6a").grid(row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(4, 6))
        linha += 1
        ctk.CTkLabel(form, text=t("ui_informa_es_do_sistema"), anchor="w", text_color="#95a5a6", font=("Arial", 13, "bold")).grid(
            row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 2)
        )
        linha += 1
        self.lbl_versao = ctk.CTkLabel(form, text=t("ui_vers_o_carregando"), anchor="w", text_color="#7f8c8d", font=("Arial", 11))
        self.lbl_versao.grid(row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 2))
        linha += 1

        self.ent_tipo_licenca_info = ctk.CTkEntry(
            form,
            height=34,
            fg_color="#d1d5db",
            border_width=1,
            border_color="#9ca3af",
            text_color="#374151",
        )
        self.ent_tipo_licenca_info.grid(row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 6))
        self.ent_tipo_licenca_info.insert(0, "Tipo de licença: carregando...")
        self.ent_tipo_licenca_info.configure(state="readonly")
        linha += 1

        ctk.CTkButton(
            form,
            text=t("ui_ativar_licen_a"),
            fg_color="#34495e",
            hover_color="#3c5a71",
            width=220,
            font=("Arial", 12, "bold"),
            command=self.abrir_tela_ativacao_licenca,
        ).grid(row=linha, column=0, sticky="w", padx=10, pady=(0, 8))
        linha += 1

        ctk.CTkButton(form, text=t("ui_salvar_dados"), fg_color="#27ae60", width=220, font=("Arial", 13, "bold"), command=self.salvar).grid(
            row=linha, column=0, sticky="w", padx=10, pady=(0, 10)
        )
        linha += 1

        ctk.CTkFrame(form, height=2, fg_color="#2e4a6a").grid(row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(2, 6))
        linha += 1
        ctk.CTkLabel(form, text=t("ui_recuperacao_de_backup"), anchor="w", text_color="#f1c40f", font=("Arial", 13, "bold")).grid(
            row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 2)
        )
        linha += 1
        ctk.CTkLabel(form, text=t("ui_use_esta_opcao_apos_reinstalacao_para_restaurar_um_arquivo_d"), anchor="w", text_color="#aab4be", font=("Arial", 11)).grid(
            row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 6)
        )
        linha += 1
        ctk.CTkButton(form, text=t("ui_restaurar_backup_agora"), fg_color="#d68910", hover_color="#b9770e", width=260, font=("Arial", 12, "bold"), command=self.restaurar_backup_manual).grid(
            row=linha, column=0, sticky="w", padx=10, pady=(0, 10)
        )
        linha += 1

        ctk.CTkFrame(form, height=2, fg_color="#2e4a6a").grid(row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(2, 6))
        linha += 1
        ctk.CTkLabel(form, text=t("ui_servidor_para_cliente"), anchor="w", text_color="#64b5f6", font=("Arial", 13, "bold")).grid(
            row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 2)
        )
        linha += 1
        ctk.CTkLabel(form, text=t("ui_gera_um_pacote_para_o_cliente_clicar_e_instalar_o_servidor_l"), anchor="w", text_color="#aab4be", font=("Arial", 11)).grid(
            row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 6)
        )
        linha += 1

        f_servidor = ctk.CTkFrame(form, fg_color="transparent")
        f_servidor.grid(row=linha, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 8))
        f_servidor.grid_columnconfigure(1, weight=1)
        ctk.CTkButton(
            f_servidor,
            text=t("ui_gerar_instalador_do_servidor"),
            fg_color="#2980b9",
            hover_color="#3498db",
            width=320,
            height=36,
            font=("Arial", 12, "bold"),
            command=self.gerar_instalador_servidor,
        ).grid(row=0, column=0, padx=(0, 8), pady=0)
        ctk.CTkLabel(
            f_servidor,
            text=t("ui_gera_um_pacote_para_o_cliente_instalar_o_servidor_local_com_"),
            anchor="w",
            justify="left",
            text_color="#aab4be",
            font=("Arial", 10),
        ).grid(row=0, column=1, sticky="ew")

        self._inicializar_status_fiscal_em_background()

        # Adia a carga de dados para garantir estabilidade da renderização
        self.after(250, self.carregar)
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def _inicializar_status_fiscal_em_background(self):
        def _worker_fiscal():
            ativo = False
            try:
                inicializar_motor_fiscal(carregar_configuracao_fiscal())
                status_motor = verificar_status_motor_fiscal()
                ativo = bool(status_motor.get("ok"))
            except Exception as exc:
                logger.info("ACBrMonitor indisponível na tela Dados da Oficina: %s", exc)
                ativo = False

            def _aplicar_status():
                if not self.winfo_exists():
                    return
                self._status_motor_fiscal_ativo = ativo

            try:
                self.after(0, _aplicar_status)
            except Exception:
                pass

        threading.Thread(target=_worker_fiscal, daemon=True, name="ofp-dados-oficina-fiscal").start()

    def after(self, ms, func=None, *args):
        if func is None:
            return super().after(ms)

        holder = {"id": None}

        def executar():
            identificador = holder["id"]
            if identificador is not None:
                self._timers_dados.discard(identificador)
            func(*args)

        identificador = super().after(ms, executar)
        holder["id"] = identificador
        self._timers_dados.add(identificador)
        return identificador

    def after_cancel(self, identificador):
        self._timers_dados.discard(identificador)
        return super().after_cancel(identificador)

    def destroy(self):
        if self._restauro_cancelamento is not None:
            self._restauro_fechar = True
            self._restauro_cancelamento.set()
            self.lbl_status_backup.configure(text="Cancelando restauração; aguardando término seguro...")
            return
        self._encerrando_aplicacao = True
        if self._backup_cancelamento is not None:
            self._backup_cancelamento.set()
        try:
            for after_id in tuple(self._timers_dados):
                try:
                    self.after_cancel(after_id)
                except Exception:
                    pass
        except Exception:
            pass

        try:
            self.grab_release()
        except Exception:
            pass

        try:
            # Workaround: normaliza _font ausente em labels do CustomTkinter antes do destroy.
            def _patch_font_attr(widget):
                try:
                    if widget.__class__.__name__ == "CTkLabel" and not hasattr(widget, "_font"):
                        setattr(widget, "_font", None)
                except Exception:
                    pass
                try:
                    for ch in widget.winfo_children():
                        _patch_font_attr(ch)
                except Exception:
                    pass

            _patch_font_attr(self)

            if self.winfo_exists():
                super().destroy()
        except Exception as exc:
            logger.warning("Falha ao fechar Dados da Oficina: %s", exc)

    def _aplicar_maximizacao(self):
        try:
            self.state("zoomed")
            return
        except Exception:
            pass
        try:
            self.attributes("-zoomed", True)
            return
        except Exception:
            pass
        try:
            w = self.winfo_screenwidth()
            h = self.winfo_screenheight()
            self.geometry(f"{w}x{h}+0+0")
        except Exception:
            pass

    def carregar(self):
        """Carrega os dados da oficina com tratamento de erros robusto e logs de terminal."""
        def _thread_db():
            try:
                with get_db_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute(
                        "SELECT nome_oficina, endereco_oficina, telefone_oficina, chave_pix, logo_path, logo_patrocinador_path, cnpj_oficina FROM dados_oficina WHERE id = 1"
                    )
                    row = cursor.fetchone()
                
                email_atual = obter_email_backup_nuvem()
                cfg_fiscal = carregar_configuracao_fiscal()
                
                # Retorna para a Main Thread para atualizar a UI
                self.after(0, lambda: self.winfo_exists() and _atualizar_ui(row, email_atual, cfg_fiscal))
            except Exception as e:
                logger.exception("Erro na busca de dados em background: %s", e)

        def _atualizar_ui(row, email_atual, cfg_fiscal):
            if getattr(self, "_encerrando_aplicacao", False) or not self.winfo_exists():
                return
            try:
                if not hasattr(self, 'ent_nome') or self.ent_nome is None:
                    return

                if row:
                    self.ent_nome.delete(0, 'end'); self.ent_nome.insert(0, str(row[0] or ""))
                    self.ent_endereco.delete(0, 'end'); self.ent_endereco.insert(0, str(row[1] or ""))
                    self.ent_telefone.delete(0, 'end'); self.ent_telefone.insert(0, str(row[2] or ""))
                    self.ent_pix.delete(0, 'end'); self.ent_pix.insert(0, str(row[3] or ""))
                    self.ent_logo.delete(0, 'end'); self.ent_logo.insert(0, str(row[4] or ""))
                    self.ent_logo_dir.delete(0, 'end'); self.ent_logo_dir.insert(0, str(row[5] or ""))
                    if len(row) > 6:
                        self.ent_cnpj.delete(0, 'end'); self.ent_cnpj.insert(0, str(row[6] or ""))

                params_fiscal = cfg_fiscal.parametros_gerais if isinstance(cfg_fiscal.parametros_gerais, dict) else {}
                modalidade_fiscal = str(params_fiscal.get("modalidade_fiscal") or "nfe").strip().lower()
                cnpj_fiscal = str(params_fiscal.get("emitente_cnpj") or (row[6] if row and len(row) > 6 else "")).strip()
                ie_fiscal = str(params_fiscal.get("emitente_ie") or "").strip()
                token_fiscal = str(params_fiscal.get("acbr_token") or "").strip()
                cert_a1 = str(params_fiscal.get("acbr_certificado_a1_path") or params_fiscal.get("certificado_a1_path") or "").strip()
                ambiente_fiscal = str(cfg_fiscal.ambiente or "homologacao").strip().lower()
                self.var_modalidade_fiscal.set("NFS-e (Serviço)" if modalidade_fiscal == "nfse" else "NF-e (Venda)")
                self.ent_fiscal_cnpj.delete(0, 'end'); self.ent_fiscal_cnpj.insert(0, cnpj_fiscal)
                self.ent_fiscal_ie.delete(0, 'end'); self.ent_fiscal_ie.insert(0, ie_fiscal)
                self.ent_fiscal_token.delete(0, 'end'); self.ent_fiscal_token.insert(0, token_fiscal)
                self.ent_fiscal_cert_a1.delete(0, 'end'); self.ent_fiscal_cert_a1.insert(0, cert_a1)
                self.var_ambiente_fiscal.set("Produção (bloqueada)" if ambiente_fiscal in {"producao", "produção"} else "Homologação")
                self.var_transmissao_homologacao.set(bool(params_fiscal.get("acbr_transmissao_homologacao_autorizada", False)))
                self.ent_fiscal_senha.delete(0, "end")
                self._senha_certificado_salva = bool(params_fiscal.get("acbr_certificado_senha_dpapi"))
                self._limpar_senha_certificado = False
                self.ent_acbr_dll_dir.delete(0, "end"); self.ent_acbr_dll_dir.insert(0, str(params_fiscal.get("acbr_path") or ""))
                self.ent_diretorio_fiscal.delete(0, "end"); self.ent_diretorio_fiscal.insert(0, str(params_fiscal.get("acbr_storage_path") or ""))

                if email_atual:
                    self.ent_email.delete(0, 'end'); self.ent_email.insert(0, str(email_atual))
                
                if self.winfo_exists():
                    self._configurar_labels_info()
            except Exception as e:
                logger.exception("Erro ao popular UI da tela Dados da Oficina: %s", e)

        threading.Thread(target=_thread_db, daemon=True).start()

    def _configurar_labels_info(self):
        """Configura labels de versão e licença de forma segura."""
        try:
            if not hasattr(self, 'lbl_versao'):
                return
            self.lbl_versao.configure(text=f"Versão do sistema: {APP_VERSION}")

            if hasattr(self, 'ent_tipo_licenca_info'):
                tipo = str(obter_tipo_licenca() or "INATIVA").strip().upper()
                if tipo == "PERMANENTE":
                    tipo_txt = "Permanente"
                elif tipo == "TRIAL":
                    tipo_txt = "Trial"
                elif tipo in {"MENSAL", "ATIVA", "TOKEN"}:
                    tipo_txt = "Mensal"
                else:
                    tipo_txt = "Inativa"

                self.ent_tipo_licenca_info.configure(state="normal")
                self.ent_tipo_licenca_info.delete(0, "end")
                self.ent_tipo_licenca_info.insert(0, f"Tipo de licença: {tipo_txt}")
                self.ent_tipo_licenca_info.configure(state="readonly")
        except Exception as lic_err:
            logger.warning("Erro ao configurar labels de licença: %s", lic_err)

    def abrir_tela_ativacao_licenca(self):
        dialog = ctk.CTkToplevel(self)
        dialog.title("Ativar Licença")
        dialog.geometry("500x285")
        dialog.resizable(False, False)
        dialog.grab_set()
        dialog.focus_force()

        chave_inst = str(obter_chave_instalacao_frs() or "").strip()
        ctk.CTkLabel(dialog, text=t("ui_chave_de_instala_o_deste_pc"), text_color="#bdc3c7").pack(pady=(16, 4))

        frame_chave = ctk.CTkFrame(dialog, fg_color="#1f2a38")
        frame_chave.pack(pady=(0, 12), padx=12, fill="x")

        def _obter_numero_whatsapp_admin_local() -> str:
            numero = "".join(ch for ch in str(WHATSAPP_ADMIN_DESTINO or "") if ch.isdigit())
            if numero and not numero.startswith("55"):
                numero = "55" + numero
            return numero

        def _copiar_chave_instalacao():
            try:
                dialog.clipboard_clear()
                dialog.clipboard_append(chave_inst)
            except Exception as exc:
                messagebox.showerror(
                    "Erro",
                    f"Não foi possível copiar a chave de instalação: {exc}",
                    parent=dialog,
                )
                return

            btn_copiar.configure(text=t("ui_copiado"))
            dialog.after(1500, lambda: btn_copiar.configure(text=t("ui_copiar_chave")))

            enviar = messagebox.askyesno(
                "Chave de instalação copiada",
                "Chave de instalação copiada. Deseja enviar para a FRS Solutions pelo WhatsApp?",
                parent=dialog,
            )
            if not enviar:
                return

            numero = _obter_numero_whatsapp_admin_local()
            if not numero:
                messagebox.showwarning(
                    "WhatsApp",
                    "Número do administrador não configurado em config.cfg (app.whatsapp_admin). "
                    "A chave permanece copiada na área de transferência.",
                    parent=dialog,
                )
                return

            texto = (
                "Olá, FRS Solutions! Preciso ativar minha FRS Oficina de Pesca. "
                f"Segue minha chave de instalação: {chave_inst}"
            )
            link = f"https://wa.me/{numero}?text={quote_plus(texto)}"

            try:
                abriu = bool(webbrowser.open(link, new=2))
                if abriu:
                    return
            except Exception as e:
                logger.info("Falha ao abrir WhatsApp com webbrowser: %s", e)

            try:
                if hasattr(os, "startfile"):
                    os.startfile(link)  # type: ignore[attr-defined]
                    return
            except Exception as e:
                logger.info("Falha ao abrir WhatsApp com os.startfile: %s", e)

            messagebox.showwarning(
                "WhatsApp",
                "Não foi possível abrir o WhatsApp automaticamente. "
                "A chave permanece copiada na área de transferência.",
                parent=dialog,
            )

        btn_copiar = ctk.CTkButton(
            frame_chave,
            text=t("ui_copiar_chave"),
            command=_copiar_chave_instalacao,
            width=130,
            height=30,
            fg_color="#2980b9",
            hover_color="#3498db",
        )
        btn_copiar.pack(side="right", padx=(0, 8), pady=8)

        ctk.CTkLabel(dialog, text=t("ui_contra_senha_de_ativa_o"), text_color="#bdc3c7").pack(pady=(2, 4))
        entry_chave = ctk.CTkEntry(dialog, width=420, height=40, placeholder_text=t("ui_cole_aqui_a_chave_enviada_pelo_suporte"))
        entry_chave.pack(pady=(0, 10))

        def _confirmar():
            chave = entry_chave.get().strip()
            if not chave:
                messagebox.showwarning("Ativação", "Informe a contra-senha de ativação.", parent=dialog)
                return

            btn_confirmar.configure(state="disabled", text=t("ui_ativando"))
            ok, msg = ativar_licenca(chave)
            if ok:
                self._configurar_labels_info()
                messagebox.showinfo("Ativação", "Licença ativada com sucesso.", parent=dialog)
                dialog.destroy()
                return

            try:
                diag = diagnosticar_chave_licenca(chave)
                detalhe = str(diag.get("motivo") or "").strip()
                if detalhe:
                    msg = f"{msg}\n\nDiagnóstico: {detalhe}"
            except Exception:
                pass

            btn_confirmar.configure(state="normal", text=t("ui_ativar_agora"))
            messagebox.showerror("Ativação", msg, parent=dialog)

        btn_confirmar = ctk.CTkButton(
            dialog,
            text=t("ui_ativar_agora"),
            command=_confirmar,
            width=320,
            height=36,
            fg_color="#27ae60",
            hover_color="#2ecc71",
        )
        btn_confirmar.pack(pady=(4, 8))
        entry_chave.bind("<Return>", lambda _e: _confirmar())

    def escolher_logo(self):
        caminho = filedialog.askopenfilename(
            parent=self,
            title="Selecionar logo da oficina",
            filetypes=[("Imagens", "*.png;*.jpg;*.jpeg;*.webp;*.bmp")],
        )
        if caminho:
            self.ent_logo.delete(0, "end")
            self.ent_logo.insert(0, caminho)

    def escolher_logo_direita(self):
        caminho = filedialog.askopenfilename(
            parent=self,
            title="Selecionar imagem do patrocinador",
            filetypes=[("Imagens", "*.png;*.jpg;*.jpeg;*.webp")]
        )
        if caminho:
            self.ent_logo_dir.delete(0, "end")
            self.ent_logo_dir.insert(0, caminho)

    def escolher_certificado_a1(self):
        caminho = filedialog.askopenfilename(
            parent=self,
            title="Selecionar certificado A1",
            filetypes=[("Certificado A1", "*.pfx;*.p12"), ("Todos os arquivos", "*.*")],
        )
        if caminho:
            self.ent_fiscal_cert_a1.delete(0, "end")
            self.ent_fiscal_cert_a1.insert(0, caminho)

    def escolher_pasta_acbr_lib(self):
        caminho = filedialog.askdirectory(parent=self, title="Selecionar pasta da ACBrLibNFe")
        if caminho:
            self.ent_acbr_dll_dir.delete(0, "end"); self.ent_acbr_dll_dir.insert(0, caminho)

    def escolher_diretorio_fiscal(self):
        caminho = filedialog.askdirectory(parent=self, title="Selecionar diretório fiscal")
        if caminho:
            self.ent_diretorio_fiscal.delete(0, "end"); self.ent_diretorio_fiscal.insert(0, caminho)

    def limpar_senha_certificado_a1(self):
        self._limpar_senha_certificado = True
        self.ent_fiscal_senha.delete(0, "end")

    def validar_certificado_a1_ui(self):
        caminho = self.ent_fiscal_cert_a1.get().strip()
        senha = self.ent_fiscal_senha.get()
        if not senha:
            cfg = carregar_configuracao_fiscal()
            protegido = (cfg.parametros_gerais or {}).get("acbr_certificado_senha_dpapi", "")
            if protegido:
                from core.fiscal.seguranca import revelar_senha_certificado

                senha = revelar_senha_certificado(protegido)
        resultado = validar_certificado_a1(caminho, senha, self.ent_fiscal_cnpj.get().strip())
        if resultado.get("ok"):
            messagebox.showinfo("Certificado A1", "Certificado legÃ­vel e dentro da validade.", parent=self)
        else:
            messagebox.showwarning("Certificado A1", resultado.get("mensagem") or resultado.get("motivo"), parent=self)
        return resultado

    def abrir_configuracao_instalacao_acbr(self):
        base_dir = os.path.dirname(os.path.abspath(__file__))
        candidatos_setup = [
            os.path.join(base_dir, "instala", "ACBrMonitorPLUS-DEMO-1.4.0.467-x86-I.exe"),
            os.path.join(base_dir, "config_fiscal", "acbr_monitor", "ACBrMonitorPLUS-DEMO-1.4.0.467-x86-I.exe"),
        ]

        for instalador in candidatos_setup:
            if not os.path.exists(instalador):
                continue
            try:
                if hasattr(os, "startfile"):
                    os.startfile(instalador)  # type: ignore[attr-defined]
                else:
                    webbrowser.open(instalador)
                return
            except Exception as exc:
                messagebox.showerror("ACBr", f"Não foi possível abrir o instalador do ACBr: {exc}", parent=self)
                return

        pasta_config = os.path.join(base_dir, "config_fiscal")
        if os.path.isdir(pasta_config):
            try:
                if hasattr(os, "startfile"):
                    os.startfile(pasta_config)  # type: ignore[attr-defined]
                else:
                    webbrowser.open(pasta_config)
                return
            except Exception as exc:
                messagebox.showerror("ACBr", f"Não foi possível abrir a pasta de configuração fiscal: {exc}", parent=self)
                return

        messagebox.showwarning(
            "ACBr",
            "Não foi localizado instalador ou pasta de configuração do ACBr nesta instalação.",
            parent=self,
        )

    def _descobrir_oficina_udp_cfg(self, timeout_total=5.0):
        payload = json.dumps({
            "type": "OFP_DISCOVER_REQUEST",
            "app": "oficina_pesca",
            "source": "menu_dados_oficina",
        }).encode("utf-8")
        fim = datetime.now().timestamp() + timeout_total
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.settimeout(0.9)
            sock.bind(("", 0))
            while datetime.now().timestamp() < fim:
                try:
                    sock.sendto(payload, ("255.255.255.255", 42111))
                except Exception:
                    pass
                try:
                    resposta, addr = sock.recvfrom(4096)
                    data = json.loads(resposta.decode("utf-8", errors="ignore"))
                    tipo = str(data.get("type", "")).strip().upper()
                    if tipo not in ("OFP_DISCOVER_RESPONSE", "OFP_DISCOVERY"):
                        continue
                    host = str(data.get("host", "")).strip() or str(addr[0]).strip()
                    port = int(data.get("port", 8000) or 8000)
                    if host and port > 0:
                        return f"http://{host}:{port}"
                except socket.timeout:
                    continue
                except Exception:
                    continue
        return ""

    def _salvar_servidor_url_cfg_menu(self, url_base: str):
        caminhos = [
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.cfg"),
            os.path.join(os.getcwd(), "config.cfg"),
        ]
        caminho_cfg = ""
        for caminho in caminhos:
            if os.path.exists(caminho):
                caminho_cfg = caminho
                break
        if not caminho_cfg:
            caminho_cfg = caminhos[0]

        parser = configparser.ConfigParser()
        if os.path.exists(caminho_cfg):
            parser.read(caminho_cfg, encoding="utf-8")
        if not parser.has_section("app"):
            parser.add_section("app")
        parser.set("app", "servidor_url", url_base)
        with open(caminho_cfg, "w", encoding="utf-8") as arquivo_cfg:
            parser.write(arquivo_cfg)
        return caminho_cfg

    def localizar_oficina_rede_cfg(self):
        self.btn_localizar_rede.configure(state="disabled", text=t("ui_localizando"))
        self.lbl_rede.configure(text=t("ui_buscando_servidor_na_rede_local"), text_color="#f1c40f")

        def worker():
            url = ""
            erro = ""
            try:
                url = self._descobrir_oficina_udp_cfg(timeout_total=5.0)
            except Exception as exc:
                erro = str(exc)

            def finalizar():
                self.btn_localizar_rede.configure(state="normal", text=t("ui_localizar_oficina_na_rede"))
                if not url:
                    self.lbl_rede.configure(text=t("ui_oficina_n_o_localizada_na_rede"), text_color="#e74c3c")
                    msg = "Não foi possível localizar a oficina automaticamente na rede."
                    if erro:
                        msg += f"\n\nDetalhe: {erro}"
                    messagebox.showwarning("Rede Local", msg, parent=self)
                    return
                try:
                    caminho = self._salvar_servidor_url_cfg_menu(url)
                    self.lbl_rede.configure(text=f"Oficina localizada: {url}", text_color="#2ecc71")
                    messagebox.showinfo("Rede Local", f"Oficina localizada com sucesso!\n\nServidor: {url}\nConfig salvo em: {caminho}", parent=self)
                except Exception as exc:
                    self.lbl_rede.configure(text=t("ui_servidor_encontrado_mas_falha_ao_salvar"), text_color="#f39c12")
                    messagebox.showwarning("Rede Local", f"Servidor encontrado: {url}\nFalha ao salvar config: {exc}", parent=self)

            self.after(0, finalizar)

        threading.Thread(target=worker, daemon=True).start()

    def _abrir_url_externa(self, url: str, titulo: str):
        try:
            abriu = bool(webbrowser.open(url, new=2))
            if abriu:
                messagebox.showinfo(
                    "Nuvem",
                    f"Abrindo {titulo} no navegador.\n\nFaça login e finalize a configuracao na nuvem.",
                    parent=self,
                )
                return
        except Exception:
            pass

        try:
            self.clipboard_clear()
            self.clipboard_append(url)
        except Exception:
            pass
        messagebox.showwarning(
            "Nuvem",
            "Nao foi possivel abrir o navegador automaticamente.\n\n"
            "O link foi copiado para a area de transferencia.",
            parent=self,
        )


    def conectar_google_drive_oficial(self):
        self._iniciar_operacao_drive(somente_conectar=True)

    def backup_para_drive_manual(self):
        self._iniciar_operacao_drive(somente_conectar=False)

    def _iniciar_operacao_drive(self, somente_conectar):
        if self._restauro_cancelamento is not None:
            return
        if self._backup_cancelamento is not None:
            return
        self._backup_cancelamento = threading.Event()
        self._backup_fila = queue.Queue()
        self._backup_prazo = time.monotonic() + 120
        self._backup_expirou = False
        self._backup_somente_conectar = somente_conectar
        self.btn_backup_drive.configure(state="disabled")
        self.btn_restaurar_drive.configure(state="disabled")
        self.btn_google.configure(state="disabled")
        self.btn_cancelar_backup.configure(state="normal")
        self.btn_autorizar_backup.configure(state="disabled")
        texto = "Aguardando autorização Google..." if somente_conectar else "Verificando autorização e preparando backup..."
        self.lbl_status_backup.configure(text=texto)
        self._iniciar_worker_backup(autenticar=somente_conectar, somente_conectar=somente_conectar)
        self.after(100, self._acompanhar_backup_drive)

    def _iniciar_worker_backup(self, autenticar, somente_conectar=False):
        cancelar = self._backup_cancelamento
        resultados = self._backup_fila
        email = self.ent_email.get().strip() if autenticar else ""

        def executar():
            try:
                if autenticar:
                    ok, msg, email_oauth = conectar_google_drive_usuario(
                        login_hint=email, timeout=15, cancelar=cancelar
                    )
                    if not ok:
                        resultados.put(("conexao" if somente_conectar else "fim", False, msg))
                        return
                    resultados.put(("email_sucesso", True, email_oauth))
                    if somente_conectar:
                        resultados.put(("conexao", True, msg))
                        return
                creds, msg = config._obter_credenciais_google_drive_usuario(
                    interativo=False, timeout=15, cancelar=cancelar
                )
                if not creds:
                    requer_auth = "não autenticado no Google Drive" in msg or "É necessário autorizar novamente" in msg
                    resultados.put(("autorizacao" if requer_auth else "fim", False, msg))
                    return
                ok, msg = enviar_backup_banco_para_drive_usuario(
                    timeout=15, cancelar=cancelar, credenciais=creds
                )
                resultados.put(("fim", ok, msg))
            except Exception as exc:
                logger.exception("Falha na operação de backup do Google Drive")
                resultados.put(("fim", False, config._mensagem_erro_backup_drive(exc)))

        self._backup_thread = threading.Thread(target=executar, daemon=True, name="ofp-backup-drive")
        self._backup_thread.start()

    def _cancelar_backup_drive(self):
        if self._restauro_cancelamento is not None:
            self._restauro_cancelamento.set()
            self.btn_cancelar_backup.configure(state="disabled")
            self.lbl_status_backup.configure(text="Cancelamento solicitado; aguardando término seguro...")
            return
        if self._backup_cancelamento is not None:
            self._backup_cancelamento.set()
            self.btn_cancelar_backup.configure(state="disabled")
            self.btn_autorizar_backup.configure(state="disabled")
            self.lbl_status_backup.configure(
                text=("Cancelamento solicitado; aguardando término da conexão."
                      if self._backup_somente_conectar else
                      "Cancelamento solicitado. Uma transferência já iniciada pode concluir no Drive.")
            )

    def _autorizar_backup_drive(self):
        if self._backup_cancelamento is None or self._backup_cancelamento.is_set():
            return
        self.btn_autorizar_backup.configure(state="disabled")
        self.lbl_status_backup.configure(text="Aguardando autorização Google (até 60 segundos)...")
        self._iniciar_worker_backup(autenticar=True)

    def _acompanhar_backup_drive(self):
        if self._encerrando_aplicacao:
            return
        if time.monotonic() >= self._backup_prazo and not self._backup_cancelamento.is_set():
            self._backup_expirou = True
            self._cancelar_backup_drive()
            self.lbl_status_backup.configure(text="Tempo total excedido; aguardando término da conexão.")
        try:
            etapa, ok, msg = self._backup_fila.get_nowait()
        except queue.Empty:
            if self._backup_cancelamento.is_set() and not self._backup_thread.is_alive():
                texto = "Tempo total excedido." if self._backup_expirou else "Cancelado."
                if not self._backup_somente_conectar:
                    texto += " Confira no Drive se uma transferência já iniciada foi concluída."
                self._finalizar_backup_drive(texto)
                return
            self.after(100, self._acompanhar_backup_drive)
            return
        if self._backup_cancelamento.is_set():
            texto = "Tempo total excedido." if self._backup_expirou else "Cancelado."
            if not self._backup_somente_conectar:
                texto += " Confira no Drive se uma transferência já iniciada foi concluída."
            self._finalizar_backup_drive(texto)
            return
        if etapa == "autorizacao":
            self.lbl_status_backup.configure(text=f"{msg} Clique em Autorizar Google ou cancele.")
            self.btn_autorizar_backup.configure(state="normal")
            self.after(100, self._acompanhar_backup_drive)
            return
        if etapa == "conexao":
            self._finalizar_backup_drive("Google Drive conectado." if ok else "Falha na conexão Google Drive.")
            if ok:
                try:
                    agendar_sincronizacao_email_oficina_central()
                except Exception:
                    pass
                messagebox.showinfo(
                    "Google Drive",
                    f"{msg}\n\nA sincronização automática permanece desativada por segurança; use o backup manual.",
                    parent=self,
                )
            else:
                messagebox.showwarning("Google Drive", msg or "Falha na conexão.", parent=self)
            return
        if etapa == "email_sucesso":
            self.ent_email.insert(0, msg)
            self.after(100, self._acompanhar_backup_drive)
            return
        self._finalizar_backup_drive("Backup concluído." if ok else "Falha ao executar backup.")
        if ok:
            messagebox.showinfo("Backup no Drive", f"Backup concluído com sucesso.\n\n{msg}", parent=self)
        else:
            messagebox.showwarning("Backup no Drive", msg or "Falha ao enviar backup para o Drive.", parent=self)

    def _finalizar_backup_drive(self, texto):
        self._backup_cancelamento = None
        self._backup_thread = None
        self.btn_backup_drive.configure(state="normal")
        self.btn_restaurar_drive.configure(state="normal")
        self.btn_google.configure(state="normal")
        self.btn_cancelar_backup.configure(state="disabled")
        self.btn_autorizar_backup.configure(state="disabled")
        self.lbl_status_backup.configure(text=texto)

    def _selecionar_backup_drive(self, backups: list[dict]) -> dict | None:
        if not backups:
            return None

        dialog = ctk.CTkToplevel(self)
        dialog.title("Selecionar backup do Drive")
        dialog.geometry("760x420")
        dialog.resizable(True, True)
        dialog.grab_set()

        ctk.CTkLabel(
            dialog,
            text=t("ui_selecione_um_arquivo_db_da_nuvem"),
            font=("Arial", 14, "bold"),
            text_color="orange",
        ).pack(anchor="w", padx=16, pady=(12, 8))

        opcoes: list[str] = []
        mapa: dict[str, dict] = {}
        for item in backups:
            nome = str(item.get("name") or "backup.db")
            mod = str(item.get("modified") or "-")
            tam = str(item.get("size") or "0")
            rotulo = f"{nome}  |  {mod}  |  {tam} bytes"
            opcoes.append(rotulo)
            mapa[rotulo] = item

        selecionado = {"item": backups[0]}
        var = tk.StringVar(value=opcoes[0])

        lbl_info = ctk.CTkLabel(dialog, text="", anchor="w", justify="left", text_color="#aab4be", font=("Arial", 11))
        lbl_info.pack(fill="x", padx=16, pady=(0, 8))

        def _atualizar_info(chave: str):
            item = mapa.get(chave, backups[0])
            selecionado["item"] = item
            lbl_info.configure(
                text=(
                    f"Arquivo: {item.get('name', '-') }\n"
                    f"Alterado: {item.get('modified', '-') }\n"
                    f"Tamanho: {item.get('size', '0')} bytes"
                )
            )

        combo = ctk.CTkOptionMenu(dialog, values=opcoes, variable=var, command=_atualizar_info)
        combo.pack(fill="x", padx=16, pady=(0, 10))
        _atualizar_info(opcoes[0])

        retorno = {"value": None}

        def _confirmar():
            retorno["value"] = selecionado.get("item")
            dialog.destroy()

        def _cancelar():
            retorno["value"] = None
            dialog.destroy()

        botoes = ctk.CTkFrame(dialog, fg_color="transparent")
        botoes.pack(anchor="e", padx=16, pady=(8, 12))
        ctk.CTkButton(botoes, text=t("btn_cancelar"), fg_color="#7f8c8d", width=120, command=_cancelar).grid(row=0, column=0, padx=(0, 8))
        ctk.CTkButton(botoes, text=t("ui_restaurar"), fg_color="#d68910", hover_color="#b9770e", width=120, command=_confirmar).grid(row=0, column=1)

        self.wait_window(dialog)
        return retorno["value"]

    def restaurar_do_drive_manual(self):
        if self._restauro_cancelamento is not None or self._backup_cancelamento is not None:
            return
        self._restauro_cancelamento = threading.Event()
        self._restauro_fila = queue.Queue()
        self._restauro_prazo = time.monotonic() + 120
        self._restauro_expirou = False
        self.btn_backup_drive.configure(state="disabled")
        self.btn_restaurar_drive.configure(state="disabled")
        self.btn_google.configure(state="disabled")
        self.btn_cancelar_backup.configure(state="normal", text="Cancelar")
        self.lbl_status_backup.configure(text="Consultando backups; restauração bloqueada por segurança.")
        self._iniciar_worker_restauro("listar")
        self.after(100, self._acompanhar_restauro)

    def _iniciar_worker_restauro(self, etapa):
        cancelar = self._restauro_cancelamento
        resultados = self._restauro_fila
        email = self.ent_email.get().strip()

        def executar():
            try:
                if etapa == "listar":
                    ok, dados, msg = listar_backups_banco_drive_usuario(
                        limit=80, timeout=15, cancelar=cancelar
                    )
                elif etapa == "autorizar":
                    ok, msg, _ = conectar_google_drive_usuario(
                        login_hint=email, timeout=15, cancelar=cancelar
                    )
                    dados = None
                resultados.put((etapa, ok, dados, msg))
            except Exception as exc:
                logger.exception("Falha na restauração do Google Drive")
                resultados.put((etapa, False, None, f"Falha na restauração: {exc}"))

        self._restauro_thread = threading.Thread(target=executar, daemon=True, name="ofp-restauro-drive")
        self._restauro_thread.start()

    def _acompanhar_restauro(self):
        if self._encerrando_aplicacao:
            return
        if time.monotonic() >= self._restauro_prazo and not self._restauro_cancelamento.is_set():
            self._restauro_expirou = True
            self._cancelar_backup_drive()
        try:
            etapa, ok, dados, msg = self._restauro_fila.get_nowait()
        except queue.Empty:
            self.after(100, self._acompanhar_restauro)
            return
        if self._restauro_cancelamento.is_set():
            texto = "Tempo total excedido." if self._restauro_expirou else "Restauração cancelada."
            fechar = self._restauro_fechar
            self._finalizar_restauro(texto)
            if not ok and msg and "cancelad" not in msg.lower():
                messagebox.showwarning("Restaurar do Drive", msg, parent=self)
            if fechar:
                self.destroy()
            return
        if not ok:
            requer_auth = etapa == "listar" and (
                "não autenticado no Google Drive" in msg or "É necessário autorizar novamente" in msg
            )
            if requer_auth and messagebox.askyesno("Google Drive", f"{msg}\n\nAutorizar agora?", parent=self):
                self.lbl_status_backup.configure(text="Aguardando autorização Google...")
                self._iniciar_worker_restauro("autorizar")
                self.after(100, self._acompanhar_restauro)
                return
            self._finalizar_restauro("Falha na restauração.")
            messagebox.showwarning("Restaurar do Drive", msg, parent=self)
            return
        if etapa == "autorizar":
            self._iniciar_worker_restauro("listar")
            self.after(100, self._acompanhar_restauro)
            return
        if not dados:
            self._finalizar_restauro("Nenhum backup encontrado.")
            messagebox.showinfo("Restaurar do Drive", "Nenhum arquivo .db encontrado na pasta Oficina_Backup.", parent=self)
            return
        escolhido = self._selecionar_backup_drive(dados)
        if self._restauro_cancelamento.is_set():
            fechar = self._restauro_fechar
            self._finalizar_restauro("Restauração cancelada.")
            if fechar:
                self.destroy()
            return
        if not escolhido:
            self._finalizar_restauro("Restauração cancelada.")
            return
        self._finalizar_restauro("Restauração indisponível por segurança.")
        messagebox.showwarning(
            "Restaurar do Drive",
            "A restauração está temporariamente bloqueada: ainda não foi comprovado que "
            "outros processos e tarefas da aplicação permaneçam inativos durante a troca. "
            "Nenhum banco foi alterado.",
            parent=self,
        )

    def _finalizar_restauro(self, texto):
        self._restauro_cancelamento = None
        self._restauro_thread = None
        self.btn_backup_drive.configure(state="normal")
        self.btn_restaurar_drive.configure(state="normal")
        self.btn_google.configure(state="normal")
        self.btn_cancelar_backup.configure(state="disabled", text="Cancelar backup")
        self.lbl_status_backup.configure(text=texto)

    def salvar(self):
        nome = self.ent_nome.get().strip()
        endereco = self.ent_endereco.get().strip()
        telefone = self.ent_telefone.get().strip()
        pix = self.ent_pix.get().strip()
        logo = self.ent_logo.get().strip()
        logo_dir = self.ent_logo_dir.get().strip()
        cnpj = self.ent_cnpj.get().strip()
        email_nuvem = self.ent_email.get().strip().lower()
        cnpj_fiscal = self.ent_fiscal_cnpj.get().strip() or cnpj
        ie_fiscal = self.ent_fiscal_ie.get().strip()
        token_fiscal = self.ent_fiscal_token.get().strip()
        cert_a1_fiscal = self.ent_fiscal_cert_a1.get().strip()
        modalidade_fiscal = "nfse" if "NFS-e" in str(self.var_modalidade_fiscal.get()) else "nfe"
        ambiente_fiscal = "producao" if str(self.var_ambiente_fiscal.get()).lower().startswith("produÃ§Ã£o") else "homologacao"
        senha_certificado = self.ent_fiscal_senha.get()
        pasta_acbr_lib = self.ent_acbr_dll_dir.get().strip()
        diretorio_fiscal = self.ent_diretorio_fiscal.get().strip()

        if not nome:
            messagebox.showwarning("Atenção", "Informe o nome da oficina.", parent=self)
            return

        try:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    INSERT OR REPLACE INTO dados_oficina
                        (id, nome_oficina, endereco_oficina, telefone_oficina, chave_pix, logo_path, logo_patrocinador_path, cnpj_oficina)
                    VALUES
                        (1, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (nome, endereco, telefone, pix, logo, logo_dir, cnpj)
                )
                conn.commit()
        except Exception as e:
            messagebox.showerror("Erro", f"Não foi possível salvar dados da oficina: {e}", parent=self)
            return

        try:
            cfg_atual = carregar_configuracao_fiscal()
            parametros = dict(cfg_atual.parametros_gerais or {}) if isinstance(cfg_atual.parametros_gerais, dict) else {}
            parametros.update(
                {
                    "provedor": "acbr",
                    "acbr_modo": "lib",
                    "emitente_cnpj": cnpj_fiscal,
                    "emitente_ie": ie_fiscal,
                    "acbr_token": token_fiscal,
                    "modalidade_fiscal": modalidade_fiscal,
                    "acbr_certificado_a1_path": cert_a1_fiscal,
                    "certificado_a1_path": cert_a1_fiscal,
                    "ambiente": ambiente_fiscal,
                    "acbr_path": pasta_acbr_lib,
                    "acbr_storage_path": diretorio_fiscal,
                    "acbr_transmissao_homologacao_autorizada": bool(self.var_transmissao_homologacao.get()),
                }
            )
            if getattr(self, "_limpar_senha_certificado", False):
                parametros.pop("acbr_certificado_senha_dpapi", None)
            elif senha_certificado:
                from core.fiscal.seguranca import proteger_senha_certificado

                parametros["acbr_certificado_senha_dpapi"] = proteger_senha_certificado(senha_certificado)
            parametros.pop("acbr_certificado_senha", None)
            salvar_configuracao_fiscal(
                ConfiguracaoFiscal(
                    api_key_plugnotas=str(cfg_atual.api_key_plugnotas or "").strip(),
                    api_key_focusnfe=str(cfg_atual.api_key_focusnfe or "").strip(),
                    ambiente=ambiente_fiscal,
                    parametros_gerais=parametros,
                )
            )
        except Exception as e:
            messagebox.showwarning(
                "Configuração Fiscal",
                f"Dados da oficina salvos, mas houve falha ao salvar configuração fiscal: {e}",
                parent=self,
            )

        # Inicializa o Firebase após salvar localmente
        self.inicializar_firebase()

        # salvar email backup se informado
        if email_nuvem:
            ok, msg = salvar_email_backup_nuvem(email_nuvem)
            if not ok:
                messagebox.showwarning("E-mail Nuvem", f"Dados salvos, mas não foi possível salvar e-mail: {msg}", parent=self)

        messagebox.showinfo("Sucesso", "Dados da oficina atualizados com sucesso.", parent=self)
        
        # Fechamento seguro para evitar erro 'can't delete Tcl command'
        self.destroy()
    def restaurar_backup_manual(self):
        caminho_backup = filedialog.askopenfilename(
            parent=self,
            title="Selecionar backup para restaurar",
            filetypes=[("Banco SQLite", "*.db;*.sqlite;*.sqlite3"), ("Todos os arquivos", "*.*")],
        )
        if not caminho_backup:
            return

        if not os.path.exists(caminho_backup):
            messagebox.showwarning("Backup", "Arquivo de backup nao encontrado.", parent=self)
            return

        confirmar = messagebox.askyesno(
            "Confirmar restauracao",
            "Isso vai substituir o banco atual pelos dados do backup selecionado.\n\nDeseja continuar?",
            parent=self,
        )
        if not confirmar:
            return

        try:
            # Valida se o arquivo selecionado parece um banco SQLite utilizavel.
            with sqlite3.connect(caminho_backup, timeout=5) as conn_teste:
                cur = conn_teste.cursor()
                cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
                tabelas = {str(r[0] or "").strip().lower() for r in cur.fetchall()}

            obrigatorias = {"usuarios", "clientes", "orcamentos_aguardo", "fluxo_caixa", "dados_oficina"}
            if not (tabelas & obrigatorias):
                messagebox.showerror(
                    "Backup",
                    "O arquivo selecionado nao parece ser um banco valido da Oficina de Pesca.",
                    parent=self,
                )
                return

            pasta_backup_local = os.path.join(os.path.dirname(CAMINHO_BANCO), "backup_db")
            os.makedirs(pasta_backup_local, exist_ok=True)

            if os.path.exists(CAMINHO_BANCO):
                carimbo = datetime.now().strftime("%Y%m%d_%H%M%S")
                copia_seguranca = os.path.join(pasta_backup_local, f"pre_restore_{carimbo}.db")
                shutil.copy2(CAMINHO_BANCO, copia_seguranca)

            shutil.copy2(caminho_backup, CAMINHO_BANCO)
            inicializar_banco()

            reiniciar = messagebox.askyesno(
                "Backup restaurado",
                "Backup restaurado com sucesso.\n\nDeseja fechar o sistema agora para reabrir com os dados restaurados?",
                parent=self,
            )
            if reiniciar:
                encerrar = getattr(self.master, "_encerrar_aplicacao", None)
                if callable(encerrar):
                    encerrar()
                    return
                messagebox.showwarning("Encerramento", "Não foi possível acionar o encerramento centralizado.", parent=self)
        except Exception as e:
            messagebox.showerror("Backup", f"Nao foi possivel restaurar o backup: {e}", parent=self)

    def gerar_instalador_servidor(self):
        try:
            base_dir = os.path.dirname(os.path.abspath(__file__))
            pasta_saida = os.path.join(base_dir, "PACOTE_SERVIDOR_CLIENTE")
            zip_saida = os.path.join(base_dir, "PACOTE_SERVIDOR_CLIENTE.zip")

            if os.path.exists(pasta_saida):
                shutil.rmtree(pasta_saida, ignore_errors=True)
            os.makedirs(pasta_saida, exist_ok=True)

            arquivos_base = ["servidor.py", "config.py", "config.cfg", "iniciar_servidor.bat"]
            for nome in arquivos_base:
                origem = os.path.join(base_dir, nome)
                if os.path.exists(origem):
                    shutil.copy2(origem, os.path.join(pasta_saida, nome))

            for nome_pasta in ["templates", "static"]:
                origem = os.path.join(base_dir, nome_pasta)
                destino = os.path.join(pasta_saida, nome_pasta)
                if os.path.isdir(origem):
                    shutil.copytree(origem, destino, dirs_exist_ok=True)

            instalador_bat = os.path.join(pasta_saida, "INSTALAR_SERVIDOR_CLIENTE.bat")
            with open(instalador_bat, "w", encoding="utf-8") as f:
                f.write(
                    "@echo off\n"
                    "title Instalador Servidor Oficina de Pesca\n"
                    "cd /d %~dp0\n"
                    "echo =============================================\n"
                    "echo  INSTALADOR SERVIDOR - OFICINA DE PESCA\n"
                    "echo =============================================\n"
                    "echo.\n"
                    "where py >nul 2>nul\n"
                    "if %errorlevel% neq 0 (\n"
                    "  where python >nul 2>nul\n"
                    ")\n"
                    "if %errorlevel% neq 0 (\n"
                    "  echo Python nao encontrado. Instale Python 3.10+ e tente novamente.\n"
                    "  pause\n"
                    "  exit /b 1\n"
                    ")\n"
                    "if not exist venv (\n"
                    "  py -3 -m venv venv >nul 2>nul || python -m venv venv\n"
                    ")\n"
                    "call venv\\Scripts\\activate.bat\n"
                    "python -m pip install --upgrade pip\n"
                    "pip install fastapi uvicorn jinja2 python-multipart\n"
                    "echo.\n"
                    "echo Servidor instalado com sucesso.\n"
                    "echo Para iniciar, use INICIAR_SERVIDOR_CLIENTE.bat\n"
                    "pause\n"
                )

            iniciar_bat = os.path.join(pasta_saida, "INICIAR_SERVIDOR_CLIENTE.bat")
            with open(iniciar_bat, "w", encoding="utf-8") as f:
                f.write(
                    "@echo off\n"
                    "title Servidor Oficina de Pesca\n"
                    "cd /d %~dp0\n"
                    "if not exist venv\\Scripts\\activate.bat (\n"
                    "  echo Execute primeiro: INSTALAR_SERVIDOR_CLIENTE.bat\n"
                    "  pause\n"
                    "  exit /b 1\n"
                    ")\n"
                    "call venv\\Scripts\\activate.bat\n"
                    "python servidor.py\n"
                    "pause\n"
                )

            readme = os.path.join(pasta_saida, "LEIA_ME_SERVIDOR.txt")
            with open(readme, "w", encoding="utf-8") as f:
                f.write(
                    "SERVIDOR OFICINA DE PESCA - CLIENTE\n"
                    "\n"
                    "1) Execute INSTALAR_SERVIDOR_CLIENTE.bat\n"
                    "2) Depois execute INICIAR_SERVIDOR_CLIENTE.bat\n"
                    "3) No celular, use o endereco IP mostrado na tela\n"
                )

            if os.path.exists(zip_saida):
                os.remove(zip_saida)

            with zipfile.ZipFile(zip_saida, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for raiz, _dirs, arquivos in os.walk(pasta_saida):
                    for arquivo in arquivos:
                        caminho = os.path.join(raiz, arquivo)
                        rel = os.path.relpath(caminho, pasta_saida)
                        zf.write(caminho, rel)

            # Abre a pasta automaticamente no Explorer
            try:
                os.startfile(pasta_saida)
            except Exception:
                pass

            # Janela de instruções de entrega ao cliente
            self._janela_instrucoes_servidor(pasta_saida, zip_saida)

        except Exception as e:
            messagebox.showerror("Erro", f"Nao foi possivel gerar pacote do servidor: {e}", parent=self)

    def _janela_instrucoes_servidor(self, pasta_saida, zip_saida):
        win = ctk.CTkToplevel(self)
        win.title("Como entregar o Servidor ao Cliente")
        win.geometry("620x560")
        win.resizable(False, False)
        win.grab_set()
        win.focus_force()
        win.configure(fg_color="#0d1117")

        ctk.CTkLabel(win, text=t("ui_pacote_do_servidor_gerado"),
                     font=("Arial", 17, "bold"), text_color="#2ecc71").pack(pady=(20, 4))
        ctk.CTkLabel(win, text=t("ui_escolha_a_op_o_de_entrega_mais_adequada_para_o_cliente"),
                     font=("Arial", 12), text_color="#bdc3c7").pack(pady=(0, 12))

        # ── Opção 1: Instalador (recomendado) ───────────────────────────
        card1 = ctk.CTkFrame(win, fg_color="#1a2a1a", corner_radius=12, border_width=2, border_color="#2ecc71")
        card1.pack(fill="x", padx=20, pady=(0, 10))
        f1h = ctk.CTkFrame(card1, fg_color="#1a2a1a")
        f1h.pack(fill="x", padx=14, pady=(12, 0))
        ctk.CTkLabel(f1h, text=t("ui_op_o_1_zip_recomendado"),
                     font=("Arial", 13, "bold"), text_color="#2ecc71").pack(side="left")
        ctk.CTkLabel(f1h, text=t("ui_mais_f_cil_para_o_cliente"),
                     font=("Arial", 11), text_color="#7fba00").pack(side="left", padx=6)
        ctk.CTkLabel(card1,
                     text=(
                         "1. Envie o arquivo  PACOTE_SERVIDOR_CLIENTE.zip  por WhatsApp ou e-mail.\n"
                         "2. O cliente descompacta o ZIP em qualquer pasta.\n"
                         "3. Clica duas vezes em  INSTALAR_SERVIDOR_CLIENTE.bat  (só uma vez).\n"
                         "4. Depois clica em  INICIAR_SERVIDOR_CLIENTE.bat  para ligar o servidor.\n"
                         "5. No celular, acessa pelo endereço IP que aparecer na tela."
                     ),
                     font=("Arial", 11), text_color="#b2d9b2", justify="left", wraplength=560).pack(
            padx=14, pady=(4, 12), anchor="w")
        ctk.CTkButton(card1, text=t("ui_copiar_caminho_do_zip"),
                      fg_color="#1a6b30", hover_color="#27ae60", width=230,
                      command=lambda: (win.clipboard_clear(), win.clipboard_append(zip_saida),
                                       messagebox.showinfo("Copiado", "Caminho do ZIP copiado!", parent=win))
                      ).pack(pady=(0, 12))

        # ── Opção 2: Terminal (avançado) ─────────────────────────────────
        card2 = ctk.CTkFrame(win, fg_color="#1a1a2a", corner_radius=12, border_width=2, border_color="#3498db")
        card2.pack(fill="x", padx=20, pady=(0, 10))
        f2h = ctk.CTkFrame(card2, fg_color="#1a1a2a")
        f2h.pack(fill="x", padx=14, pady=(12, 0))
        ctk.CTkLabel(f2h, text=t("ui_op_o_2_terminal_para_t_cnicos"),
                     font=("Arial", 13, "bold"), text_color="#3498db").pack(side="left")
        ctk.CTkLabel(f2h, text=t("ui_requer_python"),
                     font=("Arial", 11), text_color="#f39c12").pack(side="left", padx=6)
        ctk.CTkLabel(card2,
                     text=(
                         "1. O cliente precisa ter Python 3.10+ instalado.\n"
                         "2. Abra o terminal (Prompt de Comando / PowerShell).\n"
                         "3. Navegue até a pasta do servidor:\n"
                         f"   cd \"{pasta_saida}\"\n"
                         "4. Instale as dependências:\n"
                         "   pip install fastapi uvicorn jinja2 python-multipart\n"
                         "5. Inicie o servidor:\n"
                         "   python servidor.py"
                     ),
                     font=("Consolas", 10), text_color="#a0c4ff", justify="left", wraplength=560).pack(
            padx=14, pady=(4, 8), anchor="w")
        ctk.CTkButton(card2, text=t("ui_copiar_comando_pip_install"),
                      fg_color="#1a3a6b", hover_color="#2980b9", width=260,
                      command=lambda: (win.clipboard_clear(),
                                       win.clipboard_append("pip install fastapi uvicorn jinja2 python-multipart"),
                                       messagebox.showinfo("Copiado", "Comando copiado!", parent=win))
                      ).pack(pady=(0, 12))

        ctk.CTkButton(win, text=t("ui_fechar_1"), fg_color="#7f8c8d", hover_color="#95a5a6",
                      width=140, command=win.destroy).pack(pady=(6, 16))


class FrmBaixaRecibo(ctk.CTkToplevel):
    def __init__(self, master):
        super().__init__(master)
        self.title("Baixa de O.S. Finalizadas")
        self.geometry("1100x680")
        self.minsize(920, 560)
        self.configure(fg_color="#161b22")
        self.update()
        self.attributes('-topmost', True)
        self.focus_force()
        self.after(300, lambda: self.attributes('-topmost', False))
        self.grab_set()
        self._dados_por_item = {}
        self._aplicar_maximizacao()
        self.after(120, self._aplicar_maximizacao)

        header = ctk.CTkFrame(self, fg_color="#1f2a38", corner_radius=18)
        header.pack(fill="x", padx=18, pady=(18, 10))
        ctk.CTkLabel(
            header,
            text=t("ui_baixa_de_o_s_finalizadas"),
            font=("Arial", 22, "bold"),
            text_color="orange",
        ).pack(side="left", padx=18, pady=18)
        ctk.CTkButton(
            header,
            text=t("ui_dar_baixa_gerar_recibo"),
            fg_color="#8e6b3b",
            hover_color="#a87c45",
            width=220,
            command=self.gerar_recibo_selecionado,
        ).pack(side="right", padx=(0, 10), pady=18)
        ctk.CTkButton(
            header,
            text=t("ui_fechar_1"),
            fg_color="#7f8c8d",
            width=120,
            command=self.destroy,
        ).pack(side="right", padx=(0, 10), pady=18)
        ctk.CTkButton(
            header,
            text=t("btn_atualizar"),
            fg_color="#2980b9",
            width=130,
            command=self.carregar_os_finalizadas,
        ).pack(side="right", padx=(0, 18), pady=18)

        info = ctk.CTkFrame(self, fg_color="#1f2a38", corner_radius=18)
        info.pack(fill="x", padx=18, pady=(0, 10))
        ctk.CTkLabel(
            info,
            text=t("ui_selecione_uma_o_s_finalizada_para_dar_baixa_gerar_o_recibo_e"),
            font=("Arial", 12),
            text_color="#d5d8dc",
        ).pack(anchor="w", padx=16, pady=(12, 8))
        self.lbl_info_recibo = ctk.CTkLabel(info, text="", font=("Arial", 11), text_color="#95a5a6")
        self.lbl_info_recibo.pack(anchor="w", padx=16, pady=(0, 12))

        tabela_frame = ctk.CTkFrame(self, fg_color="#1f2a38", corner_radius=18)
        tabela_frame.pack(fill="both", expand=True, padx=18, pady=(0, 18))

        style = ttk.Style()
        style.configure("Treeview", rowheight=28, font=("Arial", 10))
        style.configure("Treeview.Heading", font=("Arial", 10, "bold"))

        self.tab_recibos = ttk.Treeview(
            tabela_frame,
            columns=("id", "cliente", "equipamento", "data", "valor_total", "saldo", "status"),
            show="headings",
            height=14,
        )
        self.tab_recibos.heading("id", text=t("ui_n_o_s"))
        self.tab_recibos.heading("cliente", text=t("ui_cliente_1"))
        self.tab_recibos.heading("equipamento", text=t("ui_equipamento_1"))
        self.tab_recibos.heading("data", text=t("ui_data_1"))
        self.tab_recibos.heading("valor_total", text=t("ui_valor_total"))
        self.tab_recibos.heading("saldo", text=t("ui_saldo_1"))
        self.tab_recibos.heading("status", text=t("ui_status_1"))
        self.tab_recibos.column("id", width=80, anchor="center")
        self.tab_recibos.column("cliente", width=240)
        self.tab_recibos.column("equipamento", width=210)
        self.tab_recibos.column("data", width=110, anchor="center")
        self.tab_recibos.column("valor_total", width=120, anchor="e")
        self.tab_recibos.column("saldo", width=120, anchor="e")
        self.tab_recibos.column("status", width=110, anchor="center")
        self.tab_recibos.pack(fill="both", expand=True, padx=16, pady=16)
        self.tab_recibos.bind("<<TreeviewSelect>>", self._selecionar_os)
        self.tab_recibos.bind("<Double-1>", self.gerar_recibo_selecionado)

        self.carregar_os_finalizadas() #
        self.protocol("WM_DELETE_WINDOW", self.destroy)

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

    def _aplicar_maximizacao(self):
        try:
            self.state("zoomed")
            return
        except Exception:
            pass
        try:
            self.attributes("-zoomed", True)
            return
        except Exception:
            pass
        try:
            w = self.winfo_screenwidth()
            h = self.winfo_screenheight()
            self.geometry(f"{w}x{h}+0+0")
        except Exception:
            pass

    def carregar_os_finalizadas(self):
        self._dados_por_item.clear()
        for item in self.tab_recibos.get_children():
            self.tab_recibos.delete(item)

        try:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    SELECT id, cliente, equipamento, defeito, valor_total, sinal, saldo, status, data
                    FROM orcamentos_aguardo
                    WHERE UPPER(COALESCE(status, '')) = 'FINALIZADO'
                      AND UPPER(COALESCE(status_entrega, '')) <> 'ENTREGUE'
                    ORDER BY id DESC
                    """
                )
                rows = cursor.fetchall()

            for row in rows:
                os_id, cliente, equipamento, _defeito, valor_total, _sinal, saldo, status, data = row
                item_id = self.tab_recibos.insert(
                    "",
                    "end",
                    values=(
                        os_id,
                        cliente or "",
                        equipamento or "",
                        data or "-",
                        f"R$ {float(valor_total or 0):.2f}",
                        f"R$ {float(saldo or 0):.2f}",
                        status or "",
                    ),
                )
                self._dados_por_item[item_id] = row

            if rows:
                self.lbl_info_recibo.configure(text=f"{len(rows)} O.S. finalizada(s) pronta(s) para baixa.")
            else:
                self.lbl_info_recibo.configure(text=t("ui_nenhuma_o_s_finalizada_pendente_de_baixa"))
        except Exception as exc:
            self.lbl_info_recibo.configure(text=f"Erro ao carregar O.S. finalizadas: {exc}")

    def _selecionar_os(self, _event=None):
        selecao = self.tab_recibos.selection()
        if not selecao:
            return None
        dados = self._dados_por_item.get(selecao[0])
        if dados:
            self.lbl_info_recibo.configure(
                text=f"O.S. {dados[0]} | {dados[1] or ''} | {dados[2] or ''} | R$ {float(dados[4] or 0):.2f}"
            )
        return dados

    def _atualizar_apos_entrega(self):
        master = self.master
        janela_gestao = getattr(master, "_janela_gestao_os", None)
        janela_viva = getattr(master, "_janela_viva", None)
        if callable(janela_viva) and janela_viva(janela_gestao):
            janela_gestao.buscar_os()
        if hasattr(master, "_ultima_os_contexto"):
            master._ultima_os_contexto = None
        atualizar_dashboard = getattr(master, "_atualizar_dashboard_modular", None)
        if callable(atualizar_dashboard):
            atualizar_dashboard()
        self.carregar_os_finalizadas()

    def _perguntar_pagamentos(self, valor_pendente):
        dialogo = ctk.CTkToplevel(self)
        dialogo.title("Recebimento da O.S.")
        dialogo.geometry("440x340")
        dialogo.resizable(False, False)
        dialogo.configure(fg_color="#161b22")
        dialogo.grab_set()
        dialogo.focus_force()
        resultado = {"pagamentos": None}
        esperado_centavos = int(round(float(valor_pendente) * 100))

        ctk.CTkLabel(
            dialogo,
            text=f"Saldo a receber: R$ {float(valor_pendente):.2f}".replace(".", ","),
            font=("Arial", 15, "bold"),
            text_color="orange",
        ).pack(pady=(18, 8))
        ctk.CTkLabel(
            dialogo,
            text="Informe o valor efetivamente recebido em cada forma.",
            text_color="#ecf0f1",
        ).pack(pady=(0, 10))

        frame = ctk.CTkFrame(dialogo, fg_color="#1f2a38")
        frame.pack(fill="x", padx=20, pady=8)
        entradas = {}
        for linha, metodo in enumerate(("PIX", "DINHEIRO", "CARTÃO")):
            ctk.CTkLabel(frame, text=metodo, width=120, anchor="w").grid(
                row=linha, column=0, padx=12, pady=7, sticky="w"
            )
            entrada = ctk.CTkEntry(frame, width=170, placeholder_text="0,00")
            entrada.insert(0, "0,00")
            entrada.grid(row=linha, column=1, padx=12, pady=7, sticky="ew")
            entradas[metodo] = entrada
        frame.grid_columnconfigure(1, weight=1)

        botoes = ctk.CTkFrame(dialogo, fg_color="#161b22")
        botoes.pack(fill="x", padx=20, pady=(12, 16))

        def parcelas():
            resultado_parcelas = []
            for metodo, entrada in entradas.items():
                texto = entrada.get().strip()
                if not texto:
                    continue
                valor = parse_monetario(texto, default=float("nan"))
                if not math.isfinite(valor) or valor < 0:
                    return None
                if valor > 0:
                    resultado_parcelas.append((metodo, valor))
            return resultado_parcelas

        def atualizar_confirmacao(_event=None):
            valores = parcelas()
            if valores is None:
                btn_confirmar.configure(state="disabled")
                return
            total_centavos = sum(
                int(round(valor * 100)) for _, valor in valores
            )
            btn_confirmar.configure(
                state="normal" if total_centavos == esperado_centavos else "disabled"
            )

        def confirmar():
            resultado["pagamentos"] = parcelas()
            dialogo.destroy()

        btn_confirmar = ctk.CTkButton(
            botoes,
            text=t("btn_confirmar"),
            fg_color="#27ae60",
            state="disabled",
            command=confirmar,
        )
        btn_confirmar.pack(side="left", padx=(0, 8), fill="x", expand=True)
        ctk.CTkButton(
            botoes,
            text=t("btn_cancelar"),
            fg_color="#7f8c8d",
            command=dialogo.destroy,
        ).pack(side="left", fill="x", expand=True)
        for entrada in entradas.values():
            entrada.bind("<KeyRelease>", atualizar_confirmacao)

        entradas["PIX"].delete(0, "end")
        entradas["PIX"].insert(0, f"{float(valor_pendente):.2f}".replace(".", ","))
        atualizar_confirmacao()
        dialogo.wait_window()
        return resultado["pagamentos"]

    def gerar_recibo_selecionado(self, _event=None):
        dados_os = self._selecionar_os()
        if not dados_os:
            messagebox.showwarning("Recibo", "Selecione uma O.S. finalizada para dar baixa.", parent=self)
            return

        num_os = int(dados_os[0])
        confirmar = messagebox.askyesno(
            "Confirmar entrega",
            f"Confirma o recebimento e a entrega da O.S. {num_os}?\n\n"
            "A baixa financeira sera concluida antes da opcao de salvar o recibo.",
            parent=self,
        )
        if not confirmar:
            return

        try:
            valor_pendente = obter_valor_pendente_os(num_os, dados_os[4])
            pagamentos = self._perguntar_pagamentos(valor_pendente) if valor_pendente else []
            if pagamentos is None:
                return

            nova_entrega = concluir_entrega_os(dados_os, pagamentos_entrega=pagamentos)
            self._atualizar_apos_entrega()
        except Exception as exc:
            messagebox.showerror(
                "Entrega",
                f"Nao foi possivel concluir a entrega e a baixa financeira da O.S. {num_os}: {exc}",
                parent=self,
            )
            return

        try:
            caminho_pdf = salvar_recibo_com_dialogo(self, dados_os)
        except Exception as exc:
            messagebox.showwarning(
                "Entrega concluida",
                f"O recebimento e a entrega da O.S. {num_os} foram concluidos. "
                f"O recibo nao foi salvo devido a um erro: {exc}",
                parent=self,
            )
            return

        prefixo = (
            f"A O.S. {num_os} ja estava entregue; nenhum recebimento duplicado foi criado."
            if not nova_entrega
            else f"O recebimento e a entrega da O.S. {num_os} foram concluidos."
        )
        if caminho_pdf:
            messagebox.showinfo(
                "Entrega concluida",
                f"{prefixo}\n\nRecibo salvo em:\n{caminho_pdf}",
                parent=self,
            )
        else:
            messagebox.showinfo(
                "Entrega concluida",
                f"{prefixo}\nO salvamento do recibo foi cancelado; a baixa financeira permanece concluida.",
                parent=self,
            )


# =================================================================
# MENU PRINCIPAL
# =================================================================
class FrmMenu(ctk.CTk):
    def __init__(self, usuario="", role="VENDEDOR", senha_login=""):
        super().__init__()
        try:
            tk._default_root = self
        except Exception:
            pass
        print(f"Log: Menu Principal carregado para usuário: {usuario}")
        self.withdraw()
        self.usuario = usuario or "USUÁRIO"
        self.role = (role or "VENDEDOR").upper()
        self._senha_login = senha_login or ""
        self._backup_nuvem_executado = False
        self._primeira_instalacao_checada = False
        self._janela_gestao_os = None
        self._janela_os_atual = None
        self._ultima_os_contexto = None
        self._encerrando_aplicacao = False
        self._aviso_motor_fiscal_inicio_exibido = False
        self.locale = set_default_locale()  # idioma 100% automático (sistema operacional)
        self.title(f"{t('titulo_sistema')} v{VERSION}")
        self.geometry("1100x750") #
        self.configure(fg_color="#0f1720")
        self._encerrando_aplicacao = False

        self.update_idletasks()
        self.geometry(f"+{(self.winfo_screenwidth() // 2) - (1100 // 2)}+{(self.winfo_screenheight() // 2) - (750 // 2)}")

        self.protocol("WM_DELETE_WINDOW", self.confirmar_saida)
        
        self._dash_mode = "COMPLETO"
        self._dashboard_auto_after_id = None
        self._dados_pendencias_dashboard = ([], [], [], [], []) #
        self._bg_pil_original = None
        self._bg_tk_image = None
        self._bg_canvas = None
        self._bg_cache_size = None
        self._dashboard_bg_after_id = None
        self._dashboard_bg_bound = False
        self.dashboard_content = None
        self._debug_fundo_dashboard_emitido = False
        self._menu_pronto_exibido = False
        self._status_fiscal_dashboard = {
            "texto": "Status Fiscal: verificando...",
            "cor": "#f1c40f",
            "ativo": None,
        }
        self._abandono_alerta_after_id = None

        # Adia a criação da UI para garantir root estável
        self.after(250, self.setup_ui)

        # Agendamentos de serviços em background (Isolados e seguros)
        self.after(2000, self._executar_check_versao_seguro) # Atrasado para estabilizar

    def _executar_check_versao_seguro(self):
        """Busca atualizações no GitHub de forma isolada após a carga inicial."""
        if self._encerrando_aplicacao: return
        if self.winfo_exists(): #
            def worker():
                try:
                    # Usa a nova função de verificação de atualização
                    info = self.verificar_atualizacao()
                    if info and self._eh_versao_mais_nova(info.get("versao", ""), APP_VERSION):
                        logger.info("Nova versao detectada via check automatico.")
                except Exception as e:
                    logger.warning(f"Falha silenciosa na checagem de versao: {e}")
            threading.Thread(target=worker, daemon=True).start()

    def destroy(self):
        try:
            try:
                for after_id in self.tk.call("after", "info"):
                    self.after_cancel(after_id)
            except Exception:
                pass

            self.withdraw()
            super().destroy()
            print("Encerrando threads e saindo...")
            sys.exit(0)
        except SystemExit:
            raise
        except Exception:
            fechar_sistema(self)

    def setup_ui(self):
        """Inicializa componentes que dependem da janela root estar totalmente pronta (fontes, botões)."""
        if self._encerrando_aplicacao: return
        
        # 1. Estrutura de Layout (Sidebar e Área de Conteúdo)
        self.frame_layout = ctk.CTkFrame(self, fg_color="#0f1720")
        self.frame_layout.pack(fill="both", expand=True)

        self.sidebar = ctk.CTkFrame(self.frame_layout, width=210, fg_color="#0d1b2a", corner_radius=0)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)

        # Elementos de Identidade Visual
        ctk.CTkLabel(self.sidebar, text="🎣", font=("Arial", 34), text_color="orange", fg_color="#0d1b2a").pack(pady=(10, 2))
        self.lbl_titulo_oficina = ctk.CTkLabel(self.sidebar, text=t("titulo_oficina"), font=("Arial", 12, "bold"), text_color="orange", fg_color="#0d1b2a", wraplength=190, justify="center")
        self.lbl_titulo_oficina.pack(padx=8, pady=(0, 2))
        self.lbl_usuario_menu = ctk.CTkLabel(self.sidebar, text=f"👤 {self.usuario.upper()}", font=("Arial", 10), text_color="#7f8c8d", fg_color="#0d1b2a")
        self.lbl_usuario_menu.pack(padx=8, pady=(0, 2))
        self.lbl_role_menu = ctk.CTkLabel(self.sidebar, text=f"({self.role})", font=("Arial", 9), text_color="#555f6a", fg_color="#0d1b2a")
        self.lbl_role_menu.pack(padx=8, pady=(0, 5))

        self.lbl_contador_licenca = ctk.CTkLabel(
            self.sidebar,
            text=t("licenca_carregando", default="Licença: carregando..."),
            font=("Arial", 9, "bold"),
            text_color="#607d8b",
            fg_color="#0d1b2a",
            wraplength=190,
            justify="center",
        )
        self.lbl_contador_licenca.pack(padx=8, pady=(0, 5))
        self._atualizar_contador_licenca()

        self._adicionar_status_nuvem()

        # Seleção manual de idioma removida: o idioma agora é detectado
        # automaticamente a partir do sistema operacional (Windows).

        ctk.CTkFrame(self.sidebar, height=1, fg_color="#1e3a5f").pack(fill="x", padx=12, pady=(0, 5))

        self.sidebar_buttons = ctk.CTkFrame(self.sidebar, fg_color="#0d1b2a")
        self.sidebar_buttons.pack(fill="x", padx=6, pady=(0, 0), anchor="n")

        self.area_conteudo = ctk.CTkFrame(self.frame_layout, fg_color="#0f1720")
        self.area_conteudo.pack(side="left", fill="both", expand=True)

        self.dashboard_frame = ctk.CTkFrame(self.area_conteudo, fg_color="#0f1720")
        self.dashboard_frame.pack(fill="both", expand=True, padx=18, pady=(10, 14))
        self.dashboard_content = ctk.CTkFrame(self.dashboard_frame, fg_color="transparent")
        self.dashboard_content.place(relx=0, rely=0, relwidth=1, relheight=1)
        self.dashboard_content.lift()
        self._configurar_fundo_dashboard()
        if not self._dashboard_bg_bound:
            self.dashboard_frame.bind("<Configure>", self._atualizar_fundo)
            self._dashboard_bg_bound = True

        # 2. Configurações Visuais
        self._aplicar_maximizacao()
        self.after(150, self._aplicar_maximizacao)
        self.after(900, self._aplicar_maximizacao)
        
        # Carrega dados após UI estar montada
        if self.winfo_exists():
            if self.role == "ADMIN":
                self.after(400, self._verificar_primeira_instalacao)
            self.after(1500, self.verificacao_ia_mensal_automatica)

        # HIERARQUIA DE BOTÕES POR PERFIL
        botoes_menu = []
        if self.role in ("ADMIN", "OFICINA"):
            botoes_menu.append((f"🧑‍🤝‍🧑  {t('menu_clientes')}", self.abrir_clientes, "#34495e"))
            botoes_menu.append((f"📋  {t('menu_nova_os')}", self.abrir_os, "#27ae60"))
            botoes_menu.append((f"🔍  {t('menu_consulta')}", self.abrir_gestao_os, "#d35400"))
            botoes_menu.append((f"🧾  {t('menu_recibos')}", self.gerar_recibo_menu_lateral, "#8e6b3b"))

        if self.role in ("ADMIN", "VENDEDOR"):
            botoes_menu.append((f"🧾  {t('menu_pdv')}", self.abrir_pdv, "#1abc9c"))
            botoes_menu.append((f"📦  {t('menu_estoque')}", self.abrir_produtos, "#e67e22"))

        if self.role == "ADMIN":
            botoes_menu.append((f"💰  {t('menu_financeiro')}", self.abrir_caixa, "#16a085"))

        botoes_menu.append((f"📱  {t('menu_app_celular', default='APPs')}", self.abrir_app_celular_sidebar, "#25D366"))

        if self.role == "ADMIN":
            botoes_menu.extend([
                (f"👤  {t('menu_novo_usuario')}", self.abrir_cadastro_usuario, "#2980b9"),
                (f"📊  {t('menu_relatorio')}", self.abrir_relatorio, "#6c3483"),
                (f"🏪  {t('menu_dados_oficina')}", self.abrir_dados_oficina, "#7f8c8d"),
                (f"⬇️  {t('menu_buscar_atualizacoes')}", self.buscar_atualizacoes, "#2c3e50"),
            ])

        for texto, comando, cor in botoes_menu:
            self.add_btn(self.sidebar_buttons, texto, comando, cor)

        # Botão Sair fixo no rodapé
        self.add_btn(self.sidebar, f"🚪  {t('menu_sair')}", self.confirmar_saida, "#c0392b", side="bottom")

        # Inicializa Dashboard Modular
        self.modulos_usuario = self._obter_modulos_usuario()
        try:
            self._criar_dashboard_modular()
        except Exception as exc_dashboard:
            logger.exception("Falha ao montar o dashboard inicial: %s", exc_dashboard)
            try:
                if self.dashboard_content is not None and self.dashboard_content.winfo_exists():
                    for _w in self.dashboard_content.winfo_children():
                        _w.destroy()
                    ctk.CTkLabel(
                        self.dashboard_content,
                        text=t("ui_dashboard"),
                        font=("Arial", 28, "bold"),
                        text_color="orange",
                    ).pack(anchor="w", pady=(0, 10))
                    ctk.CTkLabel(
                        self.dashboard_content,
                        text=t("ui_sem_pend_ncias", default="Sem pendências no momento."),
                        font=("Arial", 12),
                        text_color="#9ca3af",
                    ).pack(anchor="w")
            except Exception:
                pass
        self._iniciar_auto_refresh_dashboard()
        try:
            garantir_estrutura_fornecedores()
        except Exception as exc_fornec:
            logger.exception("Falha ao garantir estrutura de fornecedores: %s", exc_fornec)
        self.after_idle(self._mostrar_menu_pronto)

    # Seleção manual de idioma removida (métodos antigos de troca/salvamento):
    # o idioma agora é detectado automaticamente a partir do sistema operacional.

    def _reconstruir_botoes_menu(self):
        if not hasattr(self, "sidebar_buttons") or not self.sidebar_buttons.winfo_exists():
            return
        for child in self.sidebar_buttons.winfo_children():
            child.destroy()

        botoes_menu = []
        if self.role in ("ADMIN", "OFICINA"):
            botoes_menu.append((f"🧑‍🤝‍🧑  {t('menu_clientes')}", self.abrir_clientes, "#34495e"))
            botoes_menu.append((f"📋  {t('menu_nova_os')}", self.abrir_os, "#27ae60"))
            botoes_menu.append((f"🔍  {t('menu_consulta')}", self.abrir_gestao_os, "#d35400"))
            botoes_menu.append((f"🧾  {t('menu_recibos')}", self.gerar_recibo_menu_lateral, "#8e6b3b"))

        if self.role in ("ADMIN", "VENDEDOR"):
            botoes_menu.append((f"🧾  {t('menu_pdv')}", self.abrir_pdv, "#1abc9c"))
            botoes_menu.append((f"📦  {t('menu_estoque')}", self.abrir_produtos, "#e67e22"))

        if self.role == "ADMIN":
            botoes_menu.append((f"💰  {t('menu_financeiro')}", self.abrir_caixa, "#16a085"))

        botoes_menu.append((f"📱  {t('menu_app_celular', default='APPs')}", self.abrir_app_celular_sidebar, "#25D366"))

        if self.role == "ADMIN":
            botoes_menu.extend([
                (f"👤  {t('menu_novo_usuario')}", self.abrir_cadastro_usuario, "#2980b9"),
                (f"📊  {t('menu_relatorio')}", self.abrir_relatorio, "#6c3483"),
                (f"🏪  {t('menu_dados_oficina')}", self.abrir_dados_oficina, "#7f8c8d"),
                (f"⬇️  {t('menu_buscar_atualizacoes')}", self.buscar_atualizacoes, "#2c3e50"),
            ])

        for texto, comando, cor in botoes_menu:
            self.add_btn(self.sidebar_buttons, texto, comando, cor)

    def _iniciar_auto_refresh_dashboard(self):
        try:
            if self._dashboard_auto_after_id is not None:
                self.after_cancel(self._dashboard_auto_after_id)
        except Exception:
            pass
        # O dashboard já é atualizado pelos callbacks de O.S./PDV. Recriá-lo
        # periodicamente destruía todos os widgets e causava pisca-pisca.
        self._dashboard_auto_after_id = None

    def _auto_refresh_dashboard_tick(self):
        self._dashboard_auto_after_id = None

    def _adicionar_status_nuvem(self):
        if hasattr(self, "lbl_status_nuvem") and self.lbl_status_nuvem.winfo_exists():
            self._atualizar_status_nuvem()
            return

        self.lbl_status_nuvem = ctk.CTkLabel(
            self.sidebar,
            text=t("status_drive_verificando", default="APK: Verificando..."),
            text_color="#f1c40f",
            font=("Arial", 9, "bold"),
            fg_color="#0d1b2a",
        )
        self.lbl_status_nuvem.pack(padx=8, pady=(0, 2))
        self._atualizar_status_nuvem()

    def _atualizar_status_nuvem(self):
        if rede_validacao.ativo():
            self.lbl_status_nuvem.configure(text="Validação isolada: nuvem bloqueada", text_color="#f1c40f")
            return
        def _worker_nuvem():
            try:
                online = checar_status_firebase()
                status = "APK: Online" if online else "APK: Offline"
                cor = "#2ecc71" if online else "#e74c3c"
                try:
                    ok_token, msg_token = renovar_token_acesso_drive_se_necessario(force=False)
                    if ok_token:
                        logger.info("Token de acesso validado/renovado: %s", msg_token)
                    else:
                        logger.warning("Token de acesso não renovado: %s", msg_token)
                except Exception as exc_token:
                    logger.warning("Falha ao atualizar token de acesso: %s", exc_token)
            except Exception:
                status = "APK: Offline"
                cor = "#e74c3c"

            def _aplicar():
                if self.winfo_exists() and hasattr(self, "lbl_status_nuvem"):
                    self.lbl_status_nuvem.configure(text=status, text_color=cor)

            try:
                self.after(0, _aplicar)
            except Exception:
                pass

        threading.Thread(target=_worker_nuvem, daemon=True, name="ofp-status-nuvem").start()
        # Polling automático de rede removido.
    def _verificar_e_exibir_painel_pendencias(self):
        try:
            orcamentos, bancada, status_finalizados, aguardando_orcamento, aguardando_retirada = self._consultar_pendencias_login()
        except Exception as exc:
            logger.info("Falha ao consultar pendencias do login: %s", exc)
            return
        # Painel integrado ao dashboard principal (sem popup).
        self._dados_pendencias_dashboard = (orcamentos, bancada, status_finalizados, aguardando_orcamento, aguardando_retirada)
        if hasattr(self, "dashboard_frame") and self.dashboard_frame.winfo_exists():
            self._criar_dashboard_modular()


    def _obter_logo_oficina(self):
        try:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT COALESCE(logo_path, '') FROM dados_oficina WHERE id = 1")
                row = cursor.fetchone()
            caminho = (row[0] if row else "") or ""
            caminho = caminho.strip()
            if caminho and os.path.exists(caminho):
                return caminho
        except Exception:
            pass
        return ""

    def _mostrar_menu_pronto(self):
        if self._menu_pronto_exibido or not self.winfo_exists() or self._encerrando_aplicacao:
            return
        self._menu_pronto_exibido = True
        try:
            # Exibe a janela apenas após concluir montagem e dados iniciais do dashboard.
            self.update_idletasks()
            self._atualizar_fundo()
            self.deiconify()
            self.lift()
            self.focus_force()
            self.update_idletasks()
        except Exception:
            pass
        self.after(450, self._checar_motor_fiscal_na_abertura)
        self._agendar_verificacao_abandono_90d()

    def _agendar_verificacao_abandono_90d(self):
        try:
            if self._abandono_alerta_after_id is not None:
                self.after_cancel(self._abandono_alerta_after_id)
        except Exception:
            pass
        # Executa após estabilizar a UI para não conflitar com popup de primeira instalação.
        self._abandono_alerta_after_id = self.after(1800, self._verificar_abandono_90_dias_na_inicializacao)

    def _parse_data_br_flex(self, valor_data: str) -> datetime | None:
        txt = str(valor_data or "").strip()
        if not txt or txt.upper() == "VAZIO":
            return None
        formatos = [
            "%d/%m/%Y",
            "%d/%m/%Y %H:%M",
            "%d/%m/%Y %H:%M:%S",
            "%Y-%m-%d",
            "%Y-%m-%d %H:%M:%S",
        ]
        for fmt in formatos:
            try:
                return datetime.strptime(txt, fmt)
            except Exception:
                continue
        return None

    def _consultar_os_alertas_abandono(self):
        try:
            dados = listar_os_rejeitados_abandono_dashboard(
                dias_abandono_min=20,
                dias_aviso1=15,
                dias_aviso2=85,
                limite_card=20,
            )
            return dados if isinstance(dados, dict) else {}
        except Exception as exc:
            logger.info("Falha ao consultar alertas de abandono: %s", exc)
            return {}

    def _normalizar_telefone_whatsapp_alerta(self, telefone: str) -> str:
        digitos = re.sub(r"\D", "", str(telefone or ""))
        if not digitos:
            return ""
        if digitos.startswith("55") and len(digitos) >= 12:
            return digitos
        if len(digitos) in (10, 11):
            return f"55{digitos}"
        return digitos

    def _abrir_whatsapp_alerta_abandono(self, item: dict):
        cliente = str(item.get("cliente") or "Cliente").strip() or "Cliente"
        os_id = int(item.get("os_id") or 0)
        status_tipo = str(item.get("status_tipo") or "reprovado").strip().lower()
        telefone = self._normalizar_telefone_whatsapp_alerta(str(item.get("telefone") or ""))

        mensagem = (
            f"Olá {cliente}, seu equipamento referente à O.S. {os_id} está {status_tipo} sem retirada há mais de 85 dias. "
            "Conforme termo assinado, após este prazo o item está sujeito à desmontagem/venda para sucata. "
            "Favor retirar com urgência."
        )
        texto = quote_plus(mensagem)
        link = f"https://wa.me/{telefone}?text={texto}" if telefone else f"https://wa.me/?text={texto}"
        webbrowser.open(link)

    def _verificar_abandono_90_dias_na_inicializacao(self):
        self._abandono_alerta_after_id = None
        if self._encerrando_aplicacao or not self.winfo_exists():
            return

        dados = self._consultar_os_alertas_abandono()
        itens_criticos = list(dados.get("itens_aviso2") or [])
        itens_aviso = list(dados.get("itens_aviso1") or [])

        if not itens_criticos and not itens_aviso:
            return

        if itens_criticos:
            item = itens_criticos[0]
            os_id = int(item.get("os_id") or 0)
            valor = self._formatar_moeda(item.get("valor") or 0)
            dias = int(item.get("dias") or 0)

            mensagem = (
                f"Alerta Crítico: O.S. {os_id}, Valor {valor}, está há {dias} dias sem retirada. "
                "Deseja enviar mensagem de notificação via WhatsApp?"
            )
            confirmar = messagebox.askyesno("Alerta Crítico de Abandono", mensagem, parent=self)
            if confirmar:
                self._abrir_whatsapp_alerta_abandono(item)
            return

        item = itens_aviso[0]
        os_id = int(item.get("os_id") or 0)
        dias = int(item.get("dias") or 0)
        messagebox.showinfo(
            "Aviso Preventivo de Retirada",
            f"A O.S. {os_id} está há {dias} dias sem retirada. Acompanhe para evitar abandono.",
            parent=self,
        )

    def _checar_motor_fiscal_na_abertura(self):
        if self._encerrando_aplicacao or not self.winfo_exists():
            return
        self._atualizar_status_fiscal_dashboard(forcar_dashboard=True)

    def _acbr_configurado_para_uso(self) -> tuple[bool, str]:
        """Valida campos mínimos do ACBr no banco antes de considerar status ativo."""
        try:
            cfg = carregar_configuracao_fiscal()
            params = cfg.parametros_gerais if isinstance(cfg.parametros_gerais, dict) else {}

            provedor = str(params.get("provedor") or "acbr").strip().lower()
            if provedor != "acbr":
                return False, "Provedor fiscal diferente de ACBr"

            modo = str(params.get("acbr_modo") or "monitor").strip().lower()
            if modo == "lib":
                status_lib = verificar_status_motor_fiscal(cfg)
                if not status_lib.get("ok"):
                    return False, str(status_lib.get("mensagem") or "ACBrLibNFe não configurada")
            else:
                monitor_path = str(params.get("acbr_monitor_path") or "").strip()
                if not monitor_path or not os.path.isdir(monitor_path):
                    return False, "ACBrMonitor não configurado"

            cert_path = str(params.get("acbr_certificado_a1_path") or params.get("certificado_a1_path") or "").strip()
            if not cert_path or not os.path.exists(cert_path):
                return False, "Certificado A1 não configurado"

            cnpj_emitente = str(params.get("emitente_cnpj") or "").strip()
            if not cnpj_emitente:
                return False, "CNPJ fiscal não configurado"

            modalidade = str(params.get("modalidade_fiscal") or "").strip().lower()
            if modalidade not in {"nfe", "nfse"}:
                return False, "Modalidade fiscal inválida"

            return True, "ACBr configurado"
        except Exception:
            return False, "Falha ao validar configuração fiscal"

    def _obter_status_fiscal_dashboard(self) -> dict:
        try:
            acbr_ok, motivo_cfg = self._acbr_configurado_para_uso()
            if not acbr_ok:
                return {"texto": "Status Fiscal: Inativo", "cor": "#e74c3c", "ativo": False}

            status_motor = verificar_status_motor_fiscal()
            ativo = bool(status_motor.get("ok"))
            if ativo:
                return {"texto": "Status Fiscal: Ativo", "cor": "#2ecc71", "ativo": True}
            return {"texto": "Status Fiscal: Inativo", "cor": "#e74c3c", "ativo": False}
        except Exception:
            return {"texto": "Status Fiscal: Inativo", "cor": "#e74c3c", "ativo": False}

    def _abrir_configuracao_acbr_dashboard(self):
        if self.role != "ADMIN":
            messagebox.showwarning(
                "Acesso restrito",
                "Somente ADMIN pode configurar o ACBr em Dados da Oficina.",
                parent=self,
            )
            return
        self.abrir_dados_oficina()

    def _atualizar_status_fiscal_dashboard(self, forcar_dashboard: bool = False):
        def _worker_fiscal_dashboard():
            status = self._obter_status_fiscal_dashboard()

            def _aplicar():
                if self._encerrando_aplicacao or not self.winfo_exists():
                    return
                anterior = bool(self._status_fiscal_dashboard.get("ativo")) if isinstance(self._status_fiscal_dashboard, dict) else None
                self._status_fiscal_dashboard = status

                if not status.get("ativo") and not self._aviso_motor_fiscal_inicio_exibido:
                    self._aviso_motor_fiscal_inicio_exibido = True
                    logger.info("Motor fiscal inativo na abertura. Isso não bloqueia o uso básico do sistema.")

                mudou = anterior is None or anterior != bool(status.get("ativo"))
                if (forcar_dashboard or mudou) and hasattr(self, "dashboard_frame") and self.dashboard_frame.winfo_exists():
                    self._criar_dashboard_modular()

            try:
                self.after(0, _aplicar)
            except Exception:
                pass

        threading.Thread(target=_worker_fiscal_dashboard, daemon=True, name="ofp-dashboard-fiscal").start()

    def _obter_modulos_usuario(self):
        try:
            flags = obter_modulos_habilitados()
            return {
                "oficina": bool(flags.get("oficina", True)),
                "pdv": bool(flags.get("pdv", False)),
            }
        except Exception as exc:
            logger.info("Falha ao ler módulos habilitados, usando fallback: %s", exc)
            return {"oficina": True, "pdv": False}

    def _formatar_moeda(self, valor):
        return f"R$ {float(valor or 0):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

    def _obter_indicadores_oficina(self):
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT COUNT(*)
                FROM orcamentos_aguardo
                WHERE UPPER(COALESCE(status,'')) IN ('EM ANDAMENTO', 'APROVADO')
                """
            )
            total_bancada = int((cursor.fetchone() or [0])[0] or 0)

            cursor.execute(
                """
                SELECT COALESCE(SUM(saldo), 0)
                FROM orcamentos_aguardo
                WHERE UPPER(COALESCE(status,'')) NOT IN ('ENTREGUE', 'REPROVADO', 'CANCELADO', 'EXCLUIDO')
                """
            )
            total_receber_abertas = float((cursor.fetchone() or [0])[0] or 0)

            cursor.execute(
                """
                SELECT COUNT(*)
                FROM orcamentos_aguardo
                WHERE UPPER(COALESCE(status,'')) = 'AGUARDANDO ORÇAMENTO'
                """
            )
            os_pendentes = int((cursor.fetchone() or [0])[0] or 0)

            cursor.execute(
                """
                SELECT COUNT(*)
                FROM orcamentos_aguardo
                WHERE UPPER(COALESCE(status,'')) = 'FINALIZADO'
                  AND UPPER(COALESCE(status_entrega,'')) <> 'ENTREGUE'
                """
            )
            os_finalizados = int((cursor.fetchone() or [0])[0] or 0)

            cursor.execute(
                """
                SELECT COUNT(*)
                FROM orcamentos_aguardo
                WHERE UPPER(COALESCE(status,'')) = 'FINALIZADO'
                  AND UPPER(COALESCE(status_entrega,'')) <> 'ENTREGUE'
                """
            )
            os_aguardando_retirada = int((cursor.fetchone() or [0])[0] or 0)

        dados_card = listar_os_rejeitados_abandono_dashboard(
            dias_abandono_min=20,
            dias_aviso1=15,
            dias_aviso2=85,
            limite_card=8,
        )
        rejeitados_abandono_itens = list(dados_card.get("itens_card") or [])
        rejeitados_abandono_tem_aviso1 = bool(dados_card.get("tem_aviso1"))
        rejeitados_abandono_tem_aviso2 = bool(dados_card.get("tem_aviso2"))

        return {
            "bancada": total_bancada,
            "receber": total_receber_abertas,
            "pendentes": os_pendentes,
            "finalizados": os_finalizados,
            "aguardando_retirada": os_aguardando_retirada,
            "rejeitados_abandono_itens": rejeitados_abandono_itens,
            "rejeitados_abandono_tem_aviso1": rejeitados_abandono_tem_aviso1,
            "rejeitados_abandono_tem_aviso2": rejeitados_abandono_tem_aviso2,
        }

    def _obter_indicadores_pdv(self):
        hoje = datetime.now().strftime("%d/%m/%Y")
        with get_db_connection() as conn:
            cursor = conn.cursor()

            cursor.execute(
                """
                SELECT COALESCE(SUM(valor), 0)
                FROM fluxo_caixa
                WHERE UPPER(COALESCE(tipo,'')) = 'ENTRADA'
                  AND UPPER(COALESCE(categoria,'')) NOT LIKE '%ORDEM DE SERV%'
                  AND UPPER(COALESCE(descricao,'')) NOT LIKE '%O.S.%'
                """
            )
            volume_vendas = float((cursor.fetchone() or [0])[0] or 0)

            cursor.execute(
                """
                SELECT COALESCE(SUM(valor), 0)
                FROM fluxo_caixa
                WHERE UPPER(COALESCE(tipo,'')) = 'ENTRADA'
                  AND data = ?
                  AND UPPER(COALESCE(categoria,'')) NOT LIKE '%ORDEM DE SERV%'
                  AND UPPER(COALESCE(descricao,'')) NOT LIKE '%O.S.%'
                """,
                (hoje,),
            )
            vendas_dia = float((cursor.fetchone() or [0])[0] or 0)

            entradas_estoque, saidas_estoque = self._obter_movimentacao_estoque_pdv(cursor)

        return {
            "volume_vendas": volume_vendas,
            "vendas_dia": vendas_dia,
            "estoque_es": f"{entradas_estoque}/{saidas_estoque}",
        }

    def _obter_indicadores_abandono(self):
        """Indicadores de abandono: ativos, finalizados e alertas 75/90 dias."""
        try:
            ativos = obter_acompanhamentos_ativos() or []
            finalizados = obter_acompanhamentos_finalizados()

            alerta_75 = []
            alerta_90 = []
            ativos_lista = []
            for a in (ativos or []):
                try:
                    os_id = int(a.get("os_id") or 0)
                    dias = float(calcular_dias_efetivos(os_id))
                except Exception:
                    dias = 0.0
                    os_id = 0
                item = {
                    "os_id": os_id,
                    "cliente": str(a.get("cliente") or "—"),
                    "equipamento": str(a.get("equipamento") or "—"),
                    "dias_efetivos": dias,
                }
                ativos_lista.append(item)
                if dias >= MARCO_ALERTA_90:
                    alerta_90.append(a)
                elif dias >= MARCO_AVISO_75:
                    alerta_75.append(a)

            return {
                "ativos": len(ativos or []),
                "finalizados": len(finalizados or []),
                "alerta_75": alerta_75,
                "alerta_90": alerta_90,
                "ativos_lista": ativos_lista,
                "tem_alerta_75": len(alerta_75) > 0,
                "tem_alerta_90": len(alerta_90) > 0,
            }
        except Exception as exc:
            logger.info("Falha ao obter indicadores de abandono: %s", exc)
            return {
                "ativos": 0,
                "finalizados": 0,
                "alerta_75": [],
                "alerta_90": [],
                "ativos_lista": [],
                "tem_alerta_75": False,
                "tem_alerta_90": False,
            }

    def _obter_movimentacao_estoque_pdv(self, cursor):
        """Lê movimentação de estoque da tabela do PDV; fallback para fluxo_caixa."""
        candidatos = [
            "movimentacao_estoque_pdv",
            "pdv_movimentacao_estoque",
            "movimentacoes_estoque_pdv",
        ]

        try:
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
            tabelas = {str(r[0]).lower() for r in (cursor.fetchall() or [])}
        except Exception:
            tabelas = set()

        for tabela in candidatos:
            if tabela.lower() not in tabelas:
                continue
            try:
                cursor.execute(f"PRAGMA table_info({tabela})")
                colunas = {str(row[1]).lower() for row in (cursor.fetchall() or [])}

                # Suporta variações comuns de schema do PDV.
                if "tipo" in colunas:
                    cursor.execute(
                        f"SELECT COUNT(*) FROM {tabela} WHERE UPPER(COALESCE(tipo,''))='ENTRADA'"
                    )
                    entradas = int((cursor.fetchone() or [0])[0] or 0)
                    cursor.execute(
                        f"SELECT COUNT(*) FROM {tabela} WHERE UPPER(COALESCE(tipo,'')) IN ('SAIDA','SAÍDA')"
                    )
                    saidas = int((cursor.fetchone() or [0])[0] or 0)
                    return entradas, saidas

                if "movimento" in colunas:
                    cursor.execute(
                        f"SELECT COUNT(*) FROM {tabela} WHERE UPPER(COALESCE(movimento,''))='ENTRADA'"
                    )
                    entradas = int((cursor.fetchone() or [0])[0] or 0)
                    cursor.execute(
                        f"SELECT COUNT(*) FROM {tabela} WHERE UPPER(COALESCE(movimento,'')) IN ('SAIDA','SAÍDA')"
                    )
                    saidas = int((cursor.fetchone() or [0])[0] or 0)
                    return entradas, saidas
            except Exception as exc:
                logger.info("Falha ao ler movimentação no PDV (%s): %s", tabela, exc)

        # Fallback seguro: usa fluxo_caixa apenas com categorias explícitas de PDV/estoque.
        cursor.execute(
            """
            SELECT COUNT(*)
            FROM fluxo_caixa
            WHERE UPPER(COALESCE(tipo,''))='ENTRADA'
              AND (
                    UPPER(COALESCE(categoria,'')) LIKE '%ESTOQUE PDV%'
                 OR UPPER(COALESCE(categoria,'')) LIKE '%ESTOQUE BALCAO%'
                 OR UPPER(COALESCE(categoria,'')) LIKE '%ESTOQUE BALCÃO%'
              )
            """
        )
        entradas = int((cursor.fetchone() or [0])[0] or 0)

        cursor.execute(
            """
            SELECT COUNT(*)
            FROM fluxo_caixa
            WHERE UPPER(COALESCE(tipo,'')) IN ('SAIDA','SAÍDA')
              AND (
                    UPPER(COALESCE(categoria,'')) LIKE '%ESTOQUE PDV%'
                 OR UPPER(COALESCE(categoria,'')) LIKE '%ESTOQUE BALCAO%'
                 OR UPPER(COALESCE(categoria,'')) LIKE '%ESTOQUE BALCÃO%'
              )
            """
        )
        saidas = int((cursor.fetchone() or [0])[0] or 0)
        return entradas, saidas

    def _criar_card_dashboard(self, parent, titulo, valor):
        box = ctk.CTkFrame(parent, fg_color="#1b2635", border_width=1, border_color="#2b3646", corner_radius=10)
        box.pack(side="left", fill="both", expand=True, padx=5, pady=3)
        ctk.CTkLabel(box, text=str(valor), font=("Arial", 17, "bold"), text_color="#ecf0f1").pack(pady=(6, 2))
        ctk.CTkLabel(box, text=titulo, font=("Arial", 10, "bold"), text_color="#bdc3c7", wraplength=180, justify="center").pack(pady=(0, 6), padx=6)
        box.bind("<Button-1>", lambda _e: self.focus_force())

    def _criar_card_rejeitados_abandono(self, parent, itens_card, tem_aviso1=False, tem_aviso2=False):
        if tem_aviso2:
            fg = "#2a1a1a"
            bd = "#7f1d1d"
            titulo_cor = "#fca5a5"
            texto_cor = "#ef4444"
            vazio_cor = "#f87171"
        elif tem_aviso1:
            fg = "#2e2a16"
            bd = "#9a6b00"
            titulo_cor = "#fde68a"
            texto_cor = "#facc15"
            vazio_cor = "#fcd34d"
        else:
            fg = "#1f2530"
            bd = "#3b4b63"
            titulo_cor = "#93c5fd"
            texto_cor = "#bfdbfe"
            vazio_cor = "#93c5fd"

        box = ctk.CTkFrame(parent, fg_color=fg, border_width=1, border_color=bd, corner_radius=10)
        box.pack(side="left", fill="both", expand=True, padx=5, pady=3)

        ctk.CTkLabel(
            box,
            text=t("ui_rejeitados_abandono"),
            font=("Arial", 10, "bold"),
            text_color=titulo_cor,
            wraplength=180,
            justify="center",
        ).pack(pady=(6, 2), padx=6)

        linhas = []
        for item in (itens_card or []):
            try:
                os_id = int(item.get("os_id") or 0)
                dias = int(item.get("dias") or 0)
            except Exception:
                continue
            if os_id <= 0:
                continue
            linhas.append(f"OS {os_id} - {dias} dias")

        if not linhas:
            ctk.CTkLabel(box, text=t("ui_sem_o_s"), font=("Arial", 9), text_color=vazio_cor).pack(pady=(2, 6))
            return

        ctk.CTkLabel(
            box,
            text=" | ".join(linhas),
            font=("Arial", 9),
            text_color=texto_cor,
            wraplength=190,
            justify="center",
        ).pack(pady=(2, 6), padx=6)

    def _criar_card_abandono(self, parent, dados_abandono):
        """Cria card de indicadores de abandono para o dashboard."""
        ativos = dados_abandono.get("ativos", 0)
        finalizados = dados_abandono.get("finalizados", 0)
        tem_90 = dados_abandono.get("tem_alerta_90", False)
        tem_75 = dados_abandono.get("tem_alerta_75", False)

        if tem_90:
            fg = "#2a1a1a"
            bd = "#7f1d1d"
            titulo_cor = "#fca5a5"
            texto_cor = "#ef4444"
        elif tem_75:
            fg = "#2e2a16"
            bd = "#9a6b00"
            titulo_cor = "#fde68a"
            texto_cor = "#facc15"
        else:
            fg = "#2a1a1a"
            bd = "#5a2a2a"
            titulo_cor = "#fca5a5"
            texto_cor = "#e57373"

        box = ctk.CTkFrame(parent, fg_color=fg, border_width=1, border_color=bd, corner_radius=10, cursor="hand2")
        box.pack(side="left", fill="both", expand=True, padx=5, pady=3)

        def _ao_clicar_abandono(event=None):
            self._abrir_listagem_abandono_andamento()
            return "break"

        box.bind("<Button-1>", _ao_clicar_abandono)

        ctk.CTkLabel(
            box,
            text=t("ui_abandono_ativo", default="Abandono Ativo"),
            font=("Arial", 10, "bold"),
            text_color=titulo_cor,
            wraplength=180,
            justify="center",
        ).pack(pady=(6, 2), padx=6)

        ctk.CTkLabel(
            box,
            text=f"{ativos} ativos | {finalizados} encerrados",
            font=("Arial", 11, "bold"),
            text_color=texto_cor,
        ).pack(pady=(0, 6), padx=6)

        if tem_90:
            ctk.CTkLabel(
                box,
                text=t("ui_abandono_alerta_90", default="⚠ ALERTA 90+ DIAS"),
                font=("Arial", 9, "bold"),
                text_color="#ef4444",
            ).pack(pady=(0, 2), padx=6)
        elif tem_75:
            ctk.CTkLabel(
                box,
                text=t("ui_abandono_alerta_75", default="⚠ ALERTA 75+ DIAS"),
                font=("Arial", 9, "bold"),
                text_color="#facc15",
            ).pack(pady=(0, 2), padx=6)

        for _w in box.winfo_children():
            _w.bind("<Button-1>", _ao_clicar_abandono)

    def _abrir_listagem_abandono_andamento(self):
        """Abre janela de índice de O.S. em acompanhamento de abandono.

        Lista os registros ativos (sem encerramento administrativo),
        ordenados do mais próximo dos 180 dias efetivos para o mais distante,
        com classificação visual por urgência.
        """
        try:
            ativos = obter_acompanhamentos_ativos() or []
        except Exception as exc:
            messagebox.showerror(
                t("msg_titulo_erro", default="Erro"),
                f"Não foi possível listar abandonos em andamento: {exc}",
                parent=self,
            )
            return

        enriquecidos = []
        for item in ativos:
            os_id = int(item.get("os_id") or 0)
            try:
                dias = float(calcular_dias_efetivos(os_id))
            except Exception:
                dias = 0.0
            enriquecidos.append({
                **item,
                "dias_efetivos": dias,
                "dias_faltando_180": max(0, 180 - dias),
                "atingiu_180": dias >= 180,
            })

        enriquecidos.sort(key=lambda x: x["dias_faltando_180"])

        pop = ctk.CTkToplevel(self)
        pop.title(t("janela_abandono_titulo", default="Acompanhamentos de Abandono em Andamento"))
        pop.geometry("980x560")
        pop.lift()
        pop.focus_force()
        pop.grab_set()
        pop.configure(fg_color="#161b22")

        ctk.CTkLabel(
            pop,
            text=t("msg_lista_abandono_ativo", default="Acompanhamentos de abandono em andamento:"),
            font=("Arial", 13, "bold"),
            text_color="#ecf0f1",
        ).pack(pady=(15, 10), padx=20)

        if not enriquecidos:
            ctk.CTkLabel(
                pop,
                text=t("msg_sem_abandono_ativo", default="Não há acompanhamentos de abandono em andamento."),
                font=("Arial", 12),
                text_color="#bfdbfe",
            ).pack(expand=True)
            ctk.CTkButton(
                pop,
                text=t("btn_fechar", default="Fechar"),
                fg_color="#c0392b",
                hover_color="#e74c3c",
                command=pop.destroy,
                width=120,
            ).pack(pady=(0, 15))
            return

        def _abrir_os_selecionada(event=None):
            sel = tree.selection()
            if not sel:
                return
            valores = tree.item(sel[0], "values")
            if not valores:
                return
            try:
                os_id_sel = int(valores[1])
            except Exception:
                return
            pop.destroy()
            self.abrir_abandono()

        f_tab = ctk.CTkFrame(pop, fg_color="#1f2a38")
        f_tab.pack(fill="both", expand=True, padx=20, pady=(0, 10))

        colunas = ("cliente", "os_id", "dias_efetivos", "faltam_180", "classificacao")
        tree = ttk.Treeview(f_tab, columns=colunas, show="headings", height=14)
        tree.heading("cliente", text=t("label_cliente", default="Cliente"))
        tree.column("cliente", width=240)
        tree.heading("os_id", text=t("label_numero_os", default="Número O.S."))
        tree.column("os_id", width=90, anchor="center")
        tree.heading("dias_efetivos", text="Dias Efetivos")
        tree.column("dias_efetivos", width=95, anchor="center")
        tree.heading("faltam_180", text="Faltam p/ 180")
        tree.column("faltam_180", width=90, anchor="center")
        tree.heading("classificacao", text="Classificação de Urgência")
        tree.column("classificacao", width=140, anchor="center")
        tree.pack(side="left", fill="both", expand=True)

        for it in enriquecidos:
            d = it["dias_efetivos"]
            if d >= 180:
                cls = "Prazo atingido"
                cor = "#7f1d1d"
            elif d >= 150:
                cls = "Urgência"
                cor = "#ef4444"
            elif d >= 120:
                cls = "Alerta"
                cor = "#fb923c"
            elif d >= 90:
                cls = "Atenção"
                cor = "#facc15"
            else:
                cls = "Inicial"
                cor = "#94a3b8"
            tree.insert(
                "", "end",
                values=(
                    str(it.get("cliente") or "—"),
                    it["os_id"],
                    f"{d:.1f}",
                    int(it["dias_faltando_180"]),
                    cls,
                ),
                tags=(cls,),
            )
            tree.tag_configure(cls, foreground=cor)

        scrol = ttk.Scrollbar(f_tab, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scrol.set)
        scrol.pack(side="right", fill="y")

        tree.bind("<Double-1>", _abrir_os_selecionada)
        tree.bind("<Return>", _abrir_os_selecionada)

        ctk.CTkButton(
            pop,
            text=t("btn_fechar", default="Fechar"),
            fg_color="#c0392b",
            hover_color="#e74c3c",
            command=pop.destroy,
            width=120,
        ).pack(pady=(0, 15))

    def _criar_linha_cards(self, parent, cards):
        linha = ctk.CTkFrame(parent, fg_color="transparent")
        linha.pack(fill="x", pady=(0, 2))
        for titulo, valor in cards:
            self._criar_card_dashboard(linha, titulo, valor)

    def _criar_painel_pendencias_fixo(self, parent, orcamentos, bancada, status_finalizados, aguardando_orcamento):
        bloco = ctk.CTkFrame(parent, fg_color="#121a24", corner_radius=12)
        bloco.pack(fill="both", expand=True, pady=(2, 2))

        ctk.CTkLabel(
            bloco,
            text=t("ui_painel_de_pend_ncias_ltimos_15_dias"),
            font=("Arial", 12, "bold"),
            text_color="#f5f6fa",
        ).pack(anchor="w", padx=10, pady=(6, 4))

        corpo = ctk.CTkFrame(bloco, fg_color="#121a24")
        corpo.pack(fill="both", expand=True, padx=8, pady=(0, 6))
        corpo.grid_columnconfigure((0, 1, 2, 3), weight=1)

        def _linha_item(item):
            if len(item) < 3:
                return ""
            os_id = item[0]
            data = item[1]
            cliente = item[2]
            extra = f" | {item[3]}" if len(item) > 3 and item[3] else ""
            return f"OS {os_id} | {data} | {cliente}{extra}"

        cards = [
            ("AGUARDANDO ORÇAMENTO", "#f39c12", aguardando_orcamento),
            ("ORÇAMENTOS", "#f1c40f", orcamentos),
            ("NA BANCADA", "#3498db", bancada),
            ("FINALIZADOS", "#27ae60", status_finalizados),
        ]

        for col, (titulo, cor, dados) in enumerate(cards):
            card = ctk.CTkFrame(corpo, fg_color="#1a2230", border_width=2, border_color=cor, corner_radius=12)
            card.grid(row=0, column=col, sticky="nsew", padx=4, pady=2)
            ctk.CTkLabel(card, text=f"{titulo} ({len(dados)})", font=("Arial", 11, "bold"), text_color=cor).pack(anchor="w", padx=8, pady=(6, 3))
            lista = ctk.CTkScrollableFrame(card, height=96, fg_color="#0f1720")
            lista.pack(fill="both", expand=True, padx=6, pady=(0, 6))

            if not dados:
                ctk.CTkLabel(
                    lista,
                    text=t("ui_sem_pend_ncias"),
                    text_color="#9ca3af",
                    font=("Arial", 9),
                    anchor="w",
                ).pack(fill="x", padx=6, pady=6)
                continue

            for item in dados:
                try:
                    os_id = int(item[0])
                except Exception:
                    continue

                texto = _linha_item(item)
                if not texto:
                    continue

                ctk.CTkButton(
                    lista,
                    text=texto,
                    anchor="w",
                    height=24,
                    fg_color="#1f2937",
                    hover_color="#334155",
                    text_color="#e5e7eb",
                    font=("Arial", 9),
                    command=lambda oid=os_id: self._abrir_os_por_id_dashboard(oid),
                ).pack(fill="x", padx=4, pady=3)

    def _criar_dashboard_modular(self):
        if self.dashboard_content is None or not self.dashboard_content.winfo_exists():
            self.dashboard_content = ctk.CTkFrame(self.dashboard_frame, fg_color="transparent")
            self.dashboard_content.place(relx=0, rely=0, relwidth=1, relheight=1)

        for w in self.dashboard_content.winfo_children():
            w.destroy()

        parent_dash = self.dashboard_content
        parent_dash.lift()

        self.modulos_usuario = self._obter_modulos_usuario()
        tem_oficina = self.modulos_usuario.get("oficina", True)
        tem_pdv = self.modulos_usuario.get("pdv", False)
        
        # Lógica de Perfil Restrito (Dashboard)
        if self.role == "VENDEDOR":
            tem_oficina = False
            tem_pdv = True
        elif self.role == "OFICINA":
            tem_oficina = True
            tem_pdv = False

        ctk.CTkLabel(
            parent_dash,
            text=t("ui_dashboard"),
            font=("Arial", 28, "bold"),
            text_color="orange",
        ).pack(anchor="w", pady=(0, 10))

        ctk.CTkLabel(
            parent_dash,
            text=str(self._status_fiscal_dashboard.get("texto", "Status Fiscal: Inativo")),
            font=("Arial", 12, "bold"),
            text_color=str(self._status_fiscal_dashboard.get("cor", "#e74c3c")),
        ).pack(anchor="w", pady=(0, 10))

        # Sem seletor/manual: o dashboard abre pronto pelo perfil do usuário.
        if self.role == "OFICINA":
            mode = "OFICINA"
        elif self.role == "VENDEDOR":
            mode = "PDV"
        else:
            mode = "COMPLETO"

        try:
            oficina = self._obter_indicadores_oficina() if tem_oficina else {
                "bancada": 0,
                "receber": 0.0,
                "pendentes": 0,
                "finalizados": 0,
                "aguardando_retirada": 0,
                "rejeitados_abandono_itens": [],
                "rejeitados_abandono_tem_aviso1": False,
                "rejeitados_abandono_tem_aviso2": False,
                "abandono_ativos": 0,
                "abandono_finalizados": 0,
                "abandono_tem_alerta_75": False,
                "abandono_tem_alerta_90": False,
            }
            abandono = self._obter_indicadores_abandono() if tem_oficina else {
                "ativos": 0,
                "finalizados": 0,
                "tem_alerta_75": False,
                "tem_alerta_90": False,
            }
            oficina["abandono_ativos"] = abandono.get("ativos", 0)
            oficina["abandono_finalizados"] = abandono.get("finalizados", 0)
            oficina["abandono_tem_alerta_75"] = abandono.get("tem_alerta_75", False)
            oficina["abandono_tem_alerta_90"] = abandono.get("tem_alerta_90", False)
        except Exception as exc_indicadores:
            logger.info("Dashboard: falha ao obter indicadores da oficina: %s", exc_indicadores)
            oficina = {
                "bancada": 0,
                "receber": 0.0,
                "pendentes": 0,
                "finalizados": 0,
                "aguardando_retirada": 0,
                "rejeitados_abandono_itens": [],
                "rejeitados_abandono_tem_aviso1": False,
                "rejeitados_abandono_tem_aviso2": False,
                "abandono_ativos": 0,
                "abandono_finalizados": 0,
                "abandono_tem_alerta_75": False,
                "abandono_tem_alerta_90": False,
            }
        try:
            pdv = self._obter_indicadores_pdv() if tem_pdv else {"volume_vendas": 0.0, "vendas_dia": 0.0, "estoque_es": "0/0"}
        except Exception as exc_indicadores_pdv:
            logger.info("Dashboard: falha ao obter indicadores do PDV: %s", exc_indicadores_pdv)
            pdv = {}

        # Fallback de segurança: se qualquer indicador falhar, o dashboard
        # continua sendo montado (com zeros) em vez de ficar em branco.
        if not isinstance(oficina, dict) or not oficina:
            logger.info("Dashboard: indicadores da oficina indisponíveis; usando valores padrão.")
            oficina = {
                "bancada": 0,
                "receber": 0.0,
                "pendentes": 0,
                "finalizados": 0,
                "aguardando_retirada": 0,
                "rejeitados_abandono_itens": [],
                "rejeitados_abandono_tem_aviso1": False,
                "rejeitados_abandono_tem_aviso2": False,
                "abandono_ativos": 0,
                "abandono_finalizados": 0,
                "abandono_tem_alerta_75": False,
                "abandono_tem_alerta_90": False,
            }
        if not isinstance(pdv, dict) or not pdv:
            logger.info("Dashboard: indicadores do PDV indisponíveis; usando valores padrão.")
            pdv = {"volume_vendas": 0.0, "vendas_dia": 0.0, "estoque_es": "0/0"}

        if mode == "OFICINA":
            self._criar_linha_cards(
                parent_dash,
                [
                    ("OS na Bancada", oficina["bancada"]),
                    ("Total a Receber Oficina", self._formatar_moeda(oficina["receber"])),
                    ("Pendentes", oficina["pendentes"]),
                ],
            )
            linha_oficina_2 = ctk.CTkFrame(parent_dash, fg_color="transparent")
            linha_oficina_2.pack(fill="x", pady=(0, 2))
            self._criar_card_dashboard(linha_oficina_2, "Finalizados", oficina["finalizados"])
            self._criar_card_rejeitados_abandono(
                linha_oficina_2,
                oficina["rejeitados_abandono_itens"],
                oficina["rejeitados_abandono_tem_aviso1"],
                oficina["rejeitados_abandono_tem_aviso2"],
            )
            self._criar_card_abandono(
                linha_oficina_2,
                {
                    "ativos": oficina.get("abandono_ativos", 0),
                    "finalizados": oficina.get("abandono_finalizados", 0),
                    "tem_alerta_75": oficina.get("abandono_tem_alerta_75", False),
                    "tem_alerta_90": oficina.get("abandono_tem_alerta_90", False),
                },
            )
        elif mode == "PDV":
            self._criar_linha_cards(
                parent_dash,
                [
                    ("Volume de Vendas", self._formatar_moeda(pdv["volume_vendas"])),
                    ("Entradas/Saídas de Estoque", pdv["estoque_es"]),
                    ("Vendas do Dia", self._formatar_moeda(pdv["vendas_dia"])),
                ],
            )
        else: # COMPLETO (ADMIN)
            split = ctk.CTkFrame(parent_dash, fg_color="transparent")
            split.pack(fill="both", expand=True)

            col_oficina = ctk.CTkFrame(split, fg_color="transparent")
            col_oficina.pack(side="left", fill="both", expand=True, padx=(0, 6))
            ctk.CTkLabel(col_oficina, text=t("ui_oficina"), font=("Arial", 16, "bold"), text_color="#ecf0f1").pack(anchor="w", pady=(0, 6))
            self._criar_linha_cards(
                col_oficina,
                [
                    ("OS na Bancada", oficina["bancada"]),
                    ("Total a Receber Oficina", self._formatar_moeda(oficina["receber"])),
                    ("Pendentes", oficina["pendentes"]),
                ],
            )
            linha_admin_oficina_2 = ctk.CTkFrame(col_oficina, fg_color="transparent")
            linha_admin_oficina_2.pack(fill="x", pady=(0, 2))
            self._criar_card_dashboard(linha_admin_oficina_2, "Finalizados", oficina["finalizados"])
            self._criar_card_abandono(
                linha_admin_oficina_2,
                {
                    "ativos": oficina.get("abandono_ativos", 0),
                    "finalizados": oficina.get("abandono_finalizados", 0),
                    "tem_alerta_75": oficina.get("abandono_tem_alerta_75", False),
                    "tem_alerta_90": oficina.get("abandono_tem_alerta_90", False),
                },
            )

            col_pdv = ctk.CTkFrame(split, fg_color="transparent")
            col_pdv.pack(side="left", fill="both", expand=True, padx=(6, 0))
            ctk.CTkLabel(col_pdv, text=t("btn_pdv"), font=("Arial", 16, "bold"), text_color="#ecf0f1").pack(anchor="w", pady=(0, 6))
            self._criar_linha_cards(
                col_pdv,
                [
                    ("Volume de Vendas", self._formatar_moeda(pdv["volume_vendas"])),
                    ("Entradas/Saídas de Estoque", pdv["estoque_es"]),
                    ("Vendas do Dia", self._formatar_moeda(pdv["vendas_dia"])),
                ],
            )

        if self.role in ("ADMIN", "OFICINA", "VENDEDOR"):
            try:
                orcamentos, bancada, status_finalizados, aguardando_orcamento, aguardando_retirada = self._consultar_pendencias_login()
                self._dados_pendencias_dashboard = (orcamentos, bancada, status_finalizados, aguardando_orcamento, aguardando_retirada)
            except Exception as exc:
                logger.info("Falha ao montar painel fixo de pendencias: %s", exc)
                orcamentos, bancada, status_finalizados, aguardando_orcamento, aguardando_retirada = ([], [], [], [], [])

            self._criar_painel_pendencias_fixo(parent_dash, orcamentos, bancada, status_finalizados, aguardando_orcamento)

        self._atualizar_fundo()

    def _atualizar_dashboard_modular(self):
        try:
            if self.winfo_exists():
                self._criar_dashboard_modular()
        except Exception as exc:
            logger.info("Falha ao atualizar dashboard modular: %s", exc)

    def _aplicar_maximizacao(self):
        try:
            self.state("zoomed")
            return
        except Exception:
            pass

    def _janela_viva(self, janela):
        try:
            return janela is not None and bool(janela.winfo_exists())
        except Exception:
            return False

    def _carregar_os_por_id(self, os_id):
        try:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    SELECT id, cliente, equipamento, defeito, valor_total, sinal, saldo, status, data
                    FROM orcamentos_aguardo
                    WHERE id = ? AND UPPER(COALESCE(status, '')) <> 'EXCLUIDO'
                    """,
                    (int(os_id),),
                )
                return cursor.fetchone()
        except Exception:
            return None

    def _abrir_os_por_id_dashboard(self, os_id):
        try:
            os_id_int = int(os_id)
        except Exception:
            messagebox.showwarning("Dashboard", f"O.S. inválida: {os_id}", parent=self)
            return

        try:
            janela = tela_os.FrmOS(self, id_orc=os_id_int, on_save_callback=self._atualizar_dashboard_modular)
            janela.update()
            janela.attributes('-topmost', True)
            janela.focus_force()
            janela.after(250, lambda: janela.attributes('-topmost', False))
            self._janela_os_atual = janela
        except Exception as exc:
            messagebox.showerror("Dashboard", f"Não foi possível abrir a O.S. {os_id_int}: {exc}", parent=self)

    def _obter_os_contexto_atual(self):
        janelas = []

        try:
            foco = self.focus_get()
            if foco is not None:
                topo = foco.winfo_toplevel()
                if topo is not None and topo is not self:
                    janelas.append(topo)
        except Exception:
            pass

        for janela in (self._janela_gestao_os, self._janela_os_atual):
            if self._janela_viva(janela) and janela not in janelas:
                janelas.append(janela)

        for janela in janelas:
            dados_os = getattr(janela, "dados_os", None)
            if dados_os:
                return dados_os

            num_oc = getattr(janela, "num_oc", None)
            if num_oc:
                dados_carregados = self._carregar_os_por_id(num_oc)
                if dados_carregados:
                    return dados_carregados

        if self._ultima_os_contexto:
            return self._ultima_os_contexto

        return None
        try:
            self.attributes("-zoomed", True)
            return
        except Exception:
            pass
        try:
            w = self.winfo_screenwidth()
            h = self.winfo_screenheight()
            self.geometry(f"{w}x{h}+0+0")
        except Exception:
            pass

    def add_btn(self, parent, texto, cmd, cor=None, side="top"):
        btn = ctk.CTkButton(
            parent,
            text=texto,
            command=cmd,
            height=32,
            font=("Arial", 11, "bold"),
            corner_radius=8,
            fg_color=(cor or "#34495e"),
            hover_color=cor or "#34495e",
            anchor="w",
            text_color="#f5f6fa",
        )
        btn.pack(fill="x", padx=10, pady=2, side=side)

    def _consultar_pendencias_login(self):
        # Painel expõe orçamentos de qualquer idade (sem corte de 15 dias).
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, COALESCE(data,''), COALESCE(cliente,''), COALESCE(equipamento,'')
                FROM orcamentos_aguardo
                WHERE UPPER(COALESCE(status,'')) = 'ORÇAMENTO'
                ORDER BY id DESC
                """,
            )
            orcamentos = cursor.fetchall()

            cursor.execute(
                """
                SELECT id, COALESCE(data,''), COALESCE(cliente,''), COALESCE(equipamento,'')
                FROM orcamentos_aguardo
                WHERE UPPER(COALESCE(status,'')) = 'AGUARDANDO ORÇAMENTO'
                ORDER BY id DESC
                """,
            )
            aguardando_orcamento = cursor.fetchall()

            cursor.execute(
                """
                SELECT id, COALESCE(data,''), COALESCE(cliente,''), COALESCE(equipamento,'')
                FROM orcamentos_aguardo
                WHERE UPPER(COALESCE(status,'')) IN ('EM ANDAMENTO', 'APROVADO')
                ORDER BY id DESC
                """,
            )
            bancada = cursor.fetchall()

            cursor.execute(
                """
                SELECT id, COALESCE(data,''), COALESCE(cliente,''), COALESCE(equipamento,'')
                FROM orcamentos_aguardo
                WHERE UPPER(COALESCE(status,'')) = 'FINALIZADO'
                    AND UPPER(COALESCE(status_entrega,'')) <> 'ENTREGUE'
                ORDER BY id DESC
                """,
            )
            status_finalizados = cursor.fetchall()

            return orcamentos, bancada, status_finalizados, aguardando_orcamento, []

    def _exibir_popup_pendencias_login(self, orcamentos, bancada, status_finalizados):
        pop = ctk.CTkToplevel(self)
        pop.title("Painel de Pendências")
        largura = 1000
        altura = 380
        x = (pop.winfo_screenwidth() // 2) - (largura // 2)
        y = (pop.winfo_screenheight() // 2) - (altura // 2)
        pop.geometry(f"{largura}x{altura}+{x}+{y}")
        pop.resizable(False, False)
        pop.grab_set()
        pop.focus_force()
        pop.configure(fg_color="#0f1720")

        ctk.CTkLabel(
            pop,
            text=t("ui_painel_de_pend_ncias_ltimos_15_dias"),
            font=("Arial", 16, "bold"),
            text_color="#f5f6fa",
        ).pack(pady=(14, 10))

        container = ctk.CTkFrame(pop, fg_color="#0f1720")
        container.pack(fill="both", expand=True, padx=14, pady=(0, 12))
        corpo = ctk.CTkFrame(container, fg_color="#0f1720")
        corpo.pack(fill="both", expand=True)
        corpo.grid_columnconfigure((0, 1, 2), weight=1)

        def _texto_linhas(bloco):
            linhas = []
            for item in bloco:
                if len(item) >= 3:
                    os_id = item[0]
                    data = item[1]
                    cliente = item[2]
                    extra = f" | {item[3]}" if len(item) > 3 and item[3] else ""
                    linhas.append(f"OS {os_id} | {data} | {cliente}{extra}")
            return "\n".join(linhas) if linhas else "Sem pendências"

        cards = [
            ("ORÇAMENTOS", "#f1c40f", orcamentos),
            ("NA BANCADA", "#3498db", bancada),
            ("STATUS / FINALIZADOS", "#27ae60", status_finalizados),
        ]

        for col, (titulo, cor, bloco) in enumerate(cards):
            card = ctk.CTkFrame(corpo, fg_color="#1a2230", border_width=2, border_color=cor, corner_radius=12)
            card.grid(row=0, column=col, sticky="nsew", padx=6, pady=2)
            ctk.CTkLabel(card, text=f"{titulo} ({len(bloco)})", font=("Arial", 14, "bold"), text_color=cor).pack(anchor="w", padx=12, pady=(10, 4))
            txt = ctk.CTkTextbox(card, height=230, fg_color="#0f1720", text_color="#e5e7eb", font=("Arial", 11), wrap="word")
            txt.pack(fill="both", expand=True, padx=10, pady=(0, 10))
            txt.insert("1.0", _texto_linhas(bloco))
            txt.configure(state="disabled")

        ctk.CTkButton(pop, text=t("ui_fechar_1"), width=140, fg_color="#7f8c8d", command=pop.destroy).pack(pady=(0, 12))

    def _atualizar_contador_licenca(self):
        try:
            texto, cor = _obter_info_licenca_visual(role=self.role)
            self.lbl_contador_licenca.configure(text=texto, text_color=cor)
        except Exception as e:
            logger.exception("Erro ao atualizar contador de licença/trial: %s", e)
            self.lbl_contador_licenca.configure(text=t("ui_licen_a_indispon_vel"), text_color="#6b7280")
        finally: #
            if self.winfo_exists():
                self.after(60000, self._atualizar_contador_licenca)

    def _verificar_primeira_instalacao(self):
        """Abre tela de dados da oficina na primeira instalação (ADMIN)."""
        try:
            if self._primeira_instalacao_checada:
                return
            self._primeira_instalacao_checada = True
            if dados_oficina_sao_padrao():
                messagebox.showinfo(
                    "Primeira Instalação",
                    "Bem-vindo! Por favor, preencha os dados da sua oficina antes de começar.",
                    parent=self,
                )
                self.abrir_dados_oficina()
        except Exception as e:
            logger.exception("Erro ao verificar primeira instalação: %s", e)

    def _configurar_fundo_dashboard(self):
        if Image is None:
            logger.info("Dashboard fundo: PIL indisponível, carregamento ignorado.")
            return

        runtime_base = os.path.abspath(_base_runtime_dir())
        bundle_base = os.path.abspath(_resource_base_dir())
        modulo_base = os.path.abspath(os.path.dirname(os.path.abspath(__file__)))
        fundo_primario = os.path.abspath(os.path.join(os.path.dirname(__file__), "assets", "fundo_menu.jpeg"))

        caminhos = [
            fundo_primario,
            os.path.join(runtime_base, "assets", "fundo_menu.jpeg"),
            os.path.join(runtime_base, "assets", "fundo_menu.jpg"),
            os.path.join(runtime_base, "assets", "fundo_menu.png"),
            os.path.join(runtime_base, "assets", "fundomenu.png"),
            os.path.join(runtime_base, "fundo_menu.jpeg"),
            os.path.join(runtime_base, "fundo_menu.jpg"),
            os.path.join(runtime_base, "fundo_menu.png"),
            os.path.join(runtime_base, "fundomenu.png"),
            os.path.join(bundle_base, "assets", "fundo_menu.jpeg"),
            os.path.join(bundle_base, "assets", "fundo_menu.jpg"),
            os.path.join(bundle_base, "assets", "fundo_menu.png"),
            os.path.join(bundle_base, "assets", "fundomenu.png"),
            os.path.join(bundle_base, "fundo_menu.jpeg"),
            os.path.join(bundle_base, "fundo_menu.jpg"),
            os.path.join(bundle_base, "fundo_menu.png"),
            os.path.join(bundle_base, "fundomenu.png"),
            os.path.join(modulo_base, "assets", "fundo_menu.jpeg"),
            os.path.join(modulo_base, "assets", "fundo_menu.jpg"),
            os.path.join(modulo_base, "assets", "fundo_menu.png"),
            os.path.join(modulo_base, "assets", "fundomenu.png"),
            _resolver_recurso_existente("assets", "fundo_menu.jpeg"),
            _resolver_recurso_existente("assets", "fundo_menu.jpg"),
            _resolver_recurso_existente("assets", "fundo_menu.png"),
            _resolver_recurso_existente("assets", "fundomenu.png"),
            _resolver_recurso_existente("fundo_menu.jpeg"),
            _resolver_recurso_existente("fundo_menu.jpg"),
            _resolver_recurso_existente("fundo_menu.png"),
            _resolver_recurso_existente("fundomenu.png"),
        ]

        img = None
        caminho_fundo_abs = ""
        ultimo_erro = ""
        for caminho in caminhos:
            try:
                caminho_abs = os.path.abspath(caminho)
                if not os.path.exists(caminho_abs):
                    continue
                img = Image.open(caminho_abs).convert("RGB")
                caminho_fundo_abs = caminho_abs
                break
            except Exception as exc:
                ultimo_erro = str(exc)

        if img is None:
            detalhe = f" Último erro: {ultimo_erro}" if ultimo_erro else ""
            logger.error("Dashboard fundo_menu não pôde ser carregado.%s", detalhe)
            self._debug_fundo_dashboard_emitido = True
            return

        try:
            escurecedor = Image.new("RGB", img.size, (0, 0, 0))
            # Overlay forte para manter contraste elevado com cards e textos claros.
            self._bg_pil_original = Image.blend(img, escurecedor, 0.66)
            logger.info("Dashboard fundo carregado com sucesso: %s", caminho_fundo_abs)
        except Exception as exc:
            logger.info("Falha ao carregar fundo do dashboard: %s", exc)
            self._bg_pil_original = None
            self._debug_fundo_dashboard_emitido = True
            return

        if self._bg_canvas is None or not self._bg_canvas.winfo_exists():
            self._bg_canvas = tk.Canvas(
                self.dashboard_frame,
                highlightthickness=0,
                bd=0,
                bg="#0f1720",
            )
            self._bg_canvas.place(relx=0, rely=0, relwidth=1, relheight=1)

        self._bg_canvas.lower("all")
        if self.dashboard_content is not None and self.dashboard_content.winfo_exists():
            self.dashboard_content.lift()
        self._bg_cache_size = None
        self._diagnosticar_camadas_dashboard(caminho_fundo_abs)
        self._debug_fundo_dashboard_emitido = True
        self.after(80, self._atualizar_fundo)

    def _diagnosticar_camadas_dashboard(self, caminho_fundo: str):
        try:
            area_fg = self.area_conteudo.cget("fg_color") if hasattr(self, "area_conteudo") else "N/A"
            dash_fg = self.dashboard_frame.cget("fg_color") if hasattr(self, "dashboard_frame") else "N/A"
            logger.info(
                "Dashboard camada base: fundo=%s | area_conteudo.fg=%s | dashboard_frame.fg=%s",
                caminho_fundo,
                area_fg,
                dash_fg,
            )
            filhos = list(self.dashboard_frame.winfo_children()) if hasattr(self, "dashboard_frame") else []
            for idx, filho in enumerate(filhos[:12], start=1):
                try:
                    fg = filho.cget("fg_color")
                except Exception:
                    fg = "N/A"
                logger.info(
                    "Dashboard camada #%s: tipo=%s fg_color=%s",
                    idx,
                    filho.winfo_class(),
                    fg,
                )
            if filhos:
                logger.info(
                    "Dashboard possui %s componentes sobre o fundo. Componentes opacos podem ocultar parcialmente a imagem.",
                    len(filhos),
                )
        except Exception as exc:
            logger.info("Falha no diagnóstico de camadas do dashboard: %s", exc)

    def _atualizar_fundo(self, _event=None):
        if self._bg_pil_original is None or Image is None or ImageTk is None:
            return

        if self._dashboard_bg_after_id is not None:
            try:
                self.after_cancel(self._dashboard_bg_after_id)
            except Exception:
                pass
            self._dashboard_bg_after_id = None

        largura = max(self.dashboard_frame.winfo_width(), 1)
        altura = max(self.dashboard_frame.winfo_height(), 1)

        if largura < 30 or altura < 30:
            return
        
        # Cache: se já processou com esse tamanho, não processa novamente
        if hasattr(self, "_bg_cache_size") and self._bg_cache_size == (largura, altura):
            return
        self._bg_cache_size = (largura, altura)
        
        orig_largura, orig_altura = self._bg_pil_original.size

        escala = max(largura / orig_largura, altura / orig_altura)
        nova_largura = max(int(orig_largura * escala), 1)
        nova_altura = max(int(orig_altura * escala), 1)

        # Usar BILINEAR (muito mais rápido que LANCZOS, ainda com boa qualidade)
        try:
            if hasattr(Image, "Resampling"):
                resample_mode = Image.Resampling.BILINEAR
            elif hasattr(Image, "ANTIALIAS"):
                resample_mode = Image.ANTIALIAS
            else:
                resample_mode = 1  # fallback para ANTIALIAS/LANCZOS
            redimensionada = self._bg_pil_original.resize((nova_largura, nova_altura), resample_mode)
        except Exception:
            # fallback: tenta importar novamente se necessário
            from PIL import Image as PILImage
            if hasattr(PILImage, "Resampling"):
                resample_mode = PILImage.Resampling.BILINEAR
            elif hasattr(PILImage, "ANTIALIAS"):
                resample_mode = PILImage.ANTIALIAS
            else:
                resample_mode = 1
            redimensionada = self._bg_pil_original.resize((nova_largura, nova_altura), resample_mode)

        left = max((nova_largura - largura) // 2, 0)
        top = max((nova_altura - altura) // 2, 0)
        recorte = redimensionada.crop((left, top, left + largura, top + altura))

        self._bg_tk_image = ImageTk.PhotoImage(recorte)
        if hasattr(self, "_bg_canvas") and self._bg_canvas is not None:
            self._bg_canvas.delete("all")
            self._bg_canvas.create_image(0, 0, anchor="nw", image=self._bg_tk_image)
            self._bg_canvas.lower("all")
        if self.dashboard_content is not None and self.dashboard_content.winfo_exists():
            self.dashboard_content.lift()
        if hasattr(self, "sidebar") and self.sidebar is not None:
            self.sidebar.lift()

    def abrir_gestao_os(self):
        try:
            from gestao_os import FrmGestaoOrcamentos
            janela = FrmGestaoOrcamentos(self, on_os_update_callback=self._atualizar_dashboard_modular)
            self._janela_gestao_os = janela
            janela.focus_force()
        except Exception as e:
            messagebox.showerror("Erro", f"Não foi possível abrir a gestão: {e}", parent=self)

    def abrir_clientes(self):
        try:
            from clientes import FrmClientes
            FrmClientes(self)
        except Exception as e: messagebox.showerror("Erro", f"Erro: {e}", parent=self)

    def abrir_os(self):
        try:
            janela = tela_os.FrmOS(self, on_save_callback=self._atualizar_dashboard_modular)
            janela.update()
            janela.attributes('-topmost', True)
            janela.focus_force()
            janela.after(300, lambda: janela.attributes('-topmost', False))
            self._janela_os_atual = janela
        except Exception as e:
            messagebox.showerror("Erro", f"Erro: {e}", parent=self)

    def abrir_pdv(self):
        try:
            from pdv import FrmPDV
            janela = FrmPDV(self, on_os_update_callback=self._atualizar_dashboard_modular)
            janela.focus_force()
        except Exception as e:
            messagebox.showerror("Erro", f"Erro ao abrir PDV: {e}", parent=self)

    def abrir_pdv_v2(self):
        """Inicia o fluxo limpo do PDV v2 (Refatorado).
        Esta função prepara o terreno para a futura substituição do PDV atual."""
        try:
            messagebox.showinfo("PDV v2", "O fluxo do novo PDV v2 está sendo preparado. O ambiente de vendas será modernizado em breve.")
            # TODO: Instanciar a nova classe do PDV v2 aqui após a refatoração completa.
        except Exception as e:
            logger.exception("Falha ao abrir ambiente do PDV v2: %s", e)

    def buscar_atualizacoes(self):
        try:
            info_versao = obter_info_nova_versao() or {}
            versao_remota = str(info_versao.get("versao", "")).strip()
            url_download = str(
                info_versao.get("url_download")
                or info_versao.get("download")
                or info_versao.get("download_url")
                or ""
            ).strip()

            if versao_remota and not url_download:
                url_download = (
                    f"https://github.com/frscomercial6-eng/oficina-pesca-updates/"
                    f"releases/download/v{versao_remota}/Oficina_Pesca_Instalador.exe"
                )

            if versao_remota and self._eh_versao_mais_nova(versao_remota, APP_VERSION):
                if not url_download:
                    messagebox.showwarning(
                        "Atualizações",
                        f"Nova versão disponível: {versao_remota}, mas sem URL de download configurada.",
                        parent=self,
                    )
                    return

                # Mensagem ÚNICA do fluxo de atualização: confirma e avisa
                # que o sistema será encerrado antes de instalar.
                confirmar = messagebox.askokcancel(
                    "Atualização",
                    "Uma nova versão está disponível. O sistema será encerrado para aplicar a atualização.",
                    parent=self,
                )
                if not confirmar:
                    return

                self._iniciar_download_atualizacao(url_download, versao_remota)
                return

            if versao_remota:
                messagebox.showinfo(
                    "Atualizações",
                    f"Seu sistema já está atualizado.\nVersão atual: {APP_VERSION}",
                    parent=self,
                )
                return

            messagebox.showwarning(
                "Atualizações",
                "Não foi possível obter informações de versão agora. Tente novamente em instantes.",
                parent=self,
            )
        except Exception as e:
            messagebox.showerror("Atualizações", f"Erro ao buscar atualizações: {e}", parent=self)

    def _iniciar_download_atualizacao(self, url_download: str, versao_alvo: str = ""):
        alvo = str(versao_alvo or "").strip()
        if not alvo:
            try:
                info_versao = obter_info_nova_versao() or {}
                versao_remota = str(info_versao.get("versao", "")).strip()
                if versao_remota and self._eh_versao_mais_nova(versao_remota, APP_VERSION):
                    alvo = versao_remota
            except Exception:
                pass

        if bloqueio_loop_update_ativo(versao_alvo=alvo):
            messagebox.showinfo("Atualizações", "Sistema atualizado", parent=self)
            return

        def _worker_update():
            ok, msg = executar_atualizacao(
                url_download,
                app_executavel=sys.executable,
                processo_pid=os.getpid(),
                silenciosa=True,
                versao_alvo=alvo,
            )

            def _finalizar():
                if ok:
                    # Instalador disparado de forma desacoplada; o launcher
                    # aguarda este processo encerrar ANTES de executar o
                    # instalador baixado. Fecha TODO o sistema agora.
                    fechar_sistema(self)
                else:
                    msg_final = str(msg or "").strip()
                    if msg_final in {"Sistema atualizado", "Sem novas atualizações"}:
                        messagebox.showinfo("Atualizações", msg_final, parent=self)
                    else:
                        messagebox.showerror("Atualizações", msg_final or "Falha ao iniciar atualização.", parent=self)

            try:
                self.after(0, _finalizar)
            except Exception:
                _finalizar()

        threading.Thread(target=_worker_update, daemon=True, name="ofp-update-manual").start()

    def abrir_produtos(self):
        FrmProdutos(self)

    def abrir_fornecedores(self):
        try:
            FrmFornecedores(self)
        except Exception as e:
            messagebox.showerror("Erro", f"Erro ao abrir fornecedores: {e}", parent=self)

    def abrir_abandono(self):
        """Abre a tela de gerenciamento de abandono de O.S."""
        try:
            from core.acompanhamento_os_service import (
                obter_acompanhamentos_ativos,
                obter_acompanhamento_os,
                calcular_dias_efetivos,
                marcos_atingidos,
                proximo_marco_pendente,
                registrar_prorrogacao,
                encerrar_acompanhamento_administrativo,
                registrar_anexo_abandono,
                listar_anexos_abandono,
            )
            from core.pdf_dossie_abandono import gerar_pdf_dossie_abandono
            from core.os_repository import obter_historico_os
            import tempfile, os, webbrowser, datetime as _dt

            win = ctk.CTkToplevel(self)
            win.title("Acompanhamento de Abandono — O.S.")
            win.geometry("1200x700")
            win.lift()
            win.focus_force()
            win.grab_set()

            ctk.CTkLabel(win, text="Acompanhamento de Abandono — Ordens de Serviço",
                         font=("Arial", 18, "bold")).pack(pady=(15, 5))

            # --- Tabela de acompanhamentos ativos ---
            f_tab = ctk.CTkFrame(win)
            f_tab.pack(fill="both", expand=True, padx=20, pady=10)

            colunas = ("os_id", "cliente", "telefone", "entrada", "dias_efetivos", "etapa", "situacao")
            tabela = ttk.Treeview(f_tab, columns=colunas, show="headings")
            headings = {
                "os_id": "O.S.", "cliente": "Cliente", "telefone": "Telefone",
                "entrada": "Entrada Física", "dias_efetivos": "Dias Efetivos",
                "etapa": "Etapa", "situacao": "Custódia",
            }
            widths = {"os_id": 60, "cliente": 250, "telefone": 140, "entrada": 140,
                      "dias_efetivos": 90, "etapa": 100, "situacao": 120}
            for col in colunas:
                tabela.heading(col, text=headings[col])
                tabela.column(col, width=widths.get(col, 100))

            scroll = ttk.Scrollbar(f_tab, orient="vertical", command=tabela.yview)
            tabela.configure(yscrollcommand=scroll.set)
            tabela.pack(side="left", fill="both", expand=True)
            scroll.pack(side="right", fill="y")

            detalhes_var = {"os_id": None}

            def carregar():
                for i in tabela.get_children():
                    tabela.delete(i)
                try:
                    for a in obter_acompanhamentos_ativos():
                        os_id = int(a["os_id"])
                        dias = calcular_dias_efetivos(os_id)
                        tabela.insert("", "end", values=(
                            os_id,
                            a.get("cliente", ""),
                            a.get("telefone_cliente_whatsapp", ""),
                            a.get("data_entrada_fisica", "")[:10] if a.get("data_entrada_fisica") else "",
                            f"{dias:.1f}",
                            a.get("etapa", ""),
                            a.get("situacao_custodia", ""),
                        ))
                except Exception as exc:
                    messagebox.showerror("Erro", f"Falha ao carregar abandonos: {exc}", parent=win)

            def ao_selecionar(_e):
                sel = tabela.selection()
                if not sel:
                    return
                item = tabela.item(sel[0], "values")
                detalhes_var["os_id"] = int(item[0])
                carregar_detalhes(int(item[0]))

            tabela.bind("<<TreeviewSelect>>", ao_selecionar)

            # --- Painel de detalhes ---
            f_det = ctk.CTkFrame(win)
            f_det.pack(fill="x", padx=20, pady=(0, 10))

            lbl_det = ctk.CTkLabel(f_det, text="Selecione uma O.S. para ver detalhes",
                                   font=("Arial", 12))
            lbl_det.pack(pady=5)

            txt_det = ctk.CTkTextbox(f_det, height=200, width=900)
            txt_det.pack(pady=(0, 10))

            def carregar_detalhes(os_id):
                try:
                    a = obter_acompanhamento_os(os_id)
                    dias = calcular_dias_efetivos(os_id)
                    marcos = marcos_atingidos(os_id)
                    proximo = proximo_marco_pendente(os_id)
                    historico = obter_historico_os(os_id) or []
                    anexos = listar_anexos_abandono(os_id) or []

                    linhas = [
                        f"O.S.: {os_id}",
                        f"Cliente: {a.get('cliente','') if a else ''}",
                        f"Telefone: {a.get('telefone_cliente_whatsapp','') if a else ''}",
                        f"Entrada física: {a.get('data_entrada_fisica','') if a else ''}",
                        f"Dias efetivos: {dias:.1f}",
                        f"Etapa: {a.get('etapa','') if a else ''}",
                        f"Custódia: {a.get('situacao_custodia','') if a else ''}",
                        f"Destino: {a.get('destino_decisao','—') if a else ''}",
                        "",
                        "MARCOS ATINGIDOS:",
                    ]
                    for m in marcos:
                        linhas.append(f"  - {m['tipo']} ({m['marco_dias']} dias)")
                    if proximo:
                        linhas.append(f"")
                        linhas.append(f"PRÓXIMO MARCO: {proximo['tipo']} ({proximo['marco_dias']} dias)")
                    linhas.append("")
                    linhas.append("HISTÓRICO (últimos 10):")
                    for h in historico[-10:]:
                        linhas.append(f"  {h.get('data_hora','')} | {h.get('acao','')} | {h.get('usuario','')}")
                    linhas.append("")
                    linhas.append("ANEXOS:")
                    for an in anexos:
                        linhas.append(f"  - {an.get('nome_arquivo','')} ({an.get('tipo','')})")

                    txt_det.delete("1.0", "end")
                    txt_det.insert("1.0", "\n".join(linhas))
                except Exception as exc:
                    txt_det.delete("1.0", "end")
                    txt_det.insert("1.0", f"Erro ao carregar detalhes: {exc}")

            # --- Botões de ação ---
            f_btns = ctk.CTkFrame(win, fg_color="transparent")
            f_btns.pack(fill="x", padx=20, pady=(0, 15))

            def gerar_pdf():
                os_id = detalhes_var.get("os_id")
                if not os_id:
                    messagebox.showwarning("PDF", "Selecione uma O.S. na lista.", parent=win)
                    return
                try:
                    pasta = tempfile.gettempdir()
                    caminho = os.path.join(pasta, f"dossie_abandono_os_{os_id}.pdf")
                    gerar_pdf_dossie_abandono(int(os_id), caminho)
                    messagebox.showinfo("PDF", f"Dossiê gerado em:\n{caminho}", parent=win)
                    try:
                        webbrowser.open(caminho)
                    except Exception:
                        pass
                except Exception as exc:
                    messagebox.showerror("PDF", f"Falha ao gerar dossiê: {exc}", parent=win)

            def registrar_pro():
                os_id = detalhes_var.get("os_id")
                if not os_id:
                    messagebox.showwarning("Prorrogação", "Selecione uma O.S. na lista.", parent=win)
                    return
                dias_txt = simpledialog.askstring("Prorrogação", "Dias corridos de prazo:", parent=win)
                if not dias_txt:
                    return
                try:
                    dias = int(dias_txt)
                except ValueError:
                    messagebox.showerror("Prorrogação", "Informe um número válido de dias.", parent=win)
                    return
                just = simpledialog.askstring("Prorrogação", "Justificativa:", parent=win)
                if not just:
                    return
                resp = getattr(self, "usuario", "SISTEMA")
                try:
                    registrar_prorrogacao(
                        os_id=int(os_id),
                        contato_data_hora=_dt.datetime.now().isoformat(),
                        justificativa=just,
                        prazo_concedido_dias_corridos=dias,
                        responsavel=resp,
                    )
                    messagebox.showinfo("Prorrogação", "Prorrogação registrada com sucesso.", parent=win)
                    carregar()
                    carregar_detalhes(os_id)
                except Exception as exc:
                    messagebox.showerror("Prorrogação", f"Falha: {exc}", parent=win)

            ctk.CTkButton(f_btns, text="Gerar PDF do Dossiê", fg_color="#8e44ad",
                          width=150, command=gerar_pdf).pack(side="left", padx=5)
            ctk.CTkButton(f_btns, text="Registrar Prorrogação", fg_color="#f39c12",
                          width=160, command=registrar_pro).pack(side="left", padx=5)
            ctk.CTkButton(f_btns, text="Fechar", fg_color="#7f8c8d",
                          width=100, command=win.destroy).pack(side="right", padx=5)

            carregar()

        except Exception as e:
            messagebox.showerror("Erro", f"Erro ao abrir abandono: {e}", parent=self)

    def abrir_logistica(self):
        """Abre o módulo de logística (frete, cotação, transportadoras)."""
        try:
            from core.logistica.ui import FrmLogistica
            FrmLogistica(self)
        except Exception as e:
            messagebox.showerror("Erro", f"Erro ao abrir logística: {e}", parent=self)

    def abrir_caixa(self):
        try:
            from tela_financeiro import FrmFinanceiro
            FrmFinanceiro(self)
        except Exception as e: messagebox.showerror("Erro", f"Erro: {e}", parent=self)

    def gerar_recibo_menu_lateral(self):
        FrmBaixaRecibo(self)

    def _candidatos_pasta_apk(self) -> list[str]:
        base_dir = os.path.dirname(os.path.abspath(__file__))
        return [
            os.path.join(base_dir, "PACOTE_ENVIO", "apk_celular"),
            os.path.join(base_dir, "dist", "apk_celular"),
            os.path.join(base_dir, "apk_celular_distribuicao"),
            os.path.join(base_dir, "android_apk", "app", "build", "outputs", "apk", "debug"),
        ]

    def _resolver_pasta_apk_distribuicao(self) -> str:
        for pasta in self._candidatos_pasta_apk():
            if os.path.isdir(pasta):
                return pasta
        return ""

    def _resolver_arquivo_apk(self) -> str:
        base_dir = os.path.dirname(os.path.abspath(__file__))
        candidatos = [
            os.path.join(base_dir, "PACOTE_ENVIO", "apk_celular", "oficina_app_signed.apk"),
            os.path.join(base_dir, "PACOTE_ENVIO", "apk_celular", "Oficina_Pesca_Nativo.apk"),
            os.path.join(base_dir, "apk_celular_distribuicao", "oficina_app_signed.apk"),
            os.path.join(base_dir, "android_apk", "app", "build", "outputs", "apk", "debug", "app-debug.apk"),
        ]

        for dist_apk_dir in [os.path.join(base_dir, "dist", "apk_celular")]:
            if os.path.isdir(dist_apk_dir):
                for nome in sorted(os.listdir(dist_apk_dir), reverse=True):
                    if nome.lower().endswith(".apk"):
                        candidatos.append(os.path.join(dist_apk_dir, nome))

        for caminho in candidatos:
            if os.path.exists(caminho):
                return caminho
        return ""

    def abrir_app_celular_sidebar(self):
        tipo_licenca = str(obter_tipo_licenca() or "").strip().upper()
        if tipo_licenca == "TRIAL":
            messagebox.showwarning(
                "APP CELULAR",
                "Atenção: A integração com o App Celular é exclusiva para licenças Ativas. Por favor, ative sua licença para utilizar este recurso.",
                parent=self,
            )
            return

        pasta_apk = self._resolver_pasta_apk_distribuicao()
        if not pasta_apk:
            messagebox.showwarning(
                "APP CELULAR",
                "Nenhuma pasta de distribuição do APK foi encontrada ainda. Gere o build da versão atual para disponibilizar o app.",
                parent=self,
            )
            return
        self.abrir_pasta_apk_distribuicao()

    def abrir_pasta_apk_distribuicao(self):
        pasta = self._resolver_pasta_apk_distribuicao()
        if not pasta:
            messagebox.showwarning("APK", "Pasta de distribuição do APK não encontrada.", parent=self)
            return
        try:
            if hasattr(os, "startfile"):
                os.startfile(pasta)  # type: ignore[attr-defined]
            else:
                webbrowser.open(pasta)
        except Exception as exc:
            messagebox.showerror("APK", f"Não foi possível abrir a pasta do APK: {exc}", parent=self)

    def abrir_relatorio(self):
        if self.role != "ADMIN":
            messagebox.showwarning("Acesso negado", "Somente ADMIN pode acessar o relatório.", parent=self)
            return
        FrmRelatorioDesempenho(self)

    def abrir_dados_oficina(self):
        if self.role != "ADMIN":
            messagebox.showwarning("Acesso negado", "Somente ADMIN pode alterar os dados da oficina.", parent=self)
            return

        # Evita duplicidade e elimina loop de reabertura.
        for widget in self.winfo_children():
            if isinstance(widget, FrmDadosOficina) and widget.winfo_exists():
                widget.lift()
                widget.focus_force()
                return

        try:
            self.update_idletasks()
            self.after_idle(lambda: FrmDadosOficina(self))
        except Exception as e:
            logger.exception("Erro ao abrir tela de Dados da Oficina: %s", e)
            messagebox.showerror("Erro", f"Não foi possível abrir a tela de Dados da Oficina: {e}", parent=self)

    def abrir_cadastro_usuario(self):
        if self.role != "ADMIN":
            messagebox.showwarning("Acesso negado", "Somente ADMIN pode cadastrar usuários.", parent=self)
            return
        FrmCadastroUsuarios(self)

    def _parse_manifesto(self, conteudo: str) -> dict:
        """
        Analisa o conteúdo de um manifesto de versão (JSON ou TXT) e retorna um dicionário.
        Copiado de config.py para uso local.
        """
        bruto = str(conteudo or "").strip()
        if not bruto:
            return {}

        # Tenta JSON primeiro
        try:
            data_json = json.loads(bruto)
            if isinstance(data_json, dict):
                return data_json
        except Exception:
            pass

        # Formato TXT: chave=valor / chave: valor
        data_txt = {}
        for linha in bruto.splitlines():
            item = linha.strip()
            if not item or item.startswith("#"):
                continue
            if "=" in item:
                k, v = item.split("=", 1)
            elif ":" in item:
                k, v = item.split(":", 1)
            else:
                # Permite arquivo com apenas "1.2.3"
                if re.match(r"^\d+(\.\d+)+$", item):
                    data_txt.setdefault("versao", item)
                continue

            chave = str(k or "").strip().lower()
            valor = str(v or "").strip()
            if not chave:
                continue
            data_txt[chave] = valor

        if not data_txt:
            return {}

        # Normaliza aliases comuns
        versao = data_txt.get("versao") or data_txt.get("version") or data_txt.get("tag") or ""
        novidades = data_txt.get("novidades") or data_txt.get("changelog") or data_txt.get("notes") or ""
        url_download = (
            data_txt.get("url_download")
            or data_txt.get("download")
            or data_txt.get("url")
            or data_txt.get("download_url")
            or ""
        )

        saida = {
            "versao": str(versao).strip(),
            "novidades": str(novidades).strip(),
            "url_download": str(url_download).strip(),
        }
        return {k: v for k, v in saida.items() if v}

    def verificar_atualizacao(self) -> dict:
        """Retorna dados de atualização de forma resiliente, sem interromper a UI."""
        try:
            info_versao = obter_info_nova_versao() or {}
            if not isinstance(info_versao, dict):
                return {}

            versao = str(info_versao.get("versao", "")).strip()
            novidades = str(info_versao.get("novidades", "")).strip()
            url_download = str(
                info_versao.get("url_download")
                or info_versao.get("download")
                or info_versao.get("url")
                or ""
            ).strip()

            if versao and not url_download:
                url_download = (
                    f"https://github.com/frscomercial6-eng/oficina-pesca-updates/"
                    f"releases/download/v{versao}/Oficina_Pesca_Instalador.exe"
                )

            resultado = {
                "versao": versao,
                "novidades": novidades,
                "url_download": url_download,
            }
            return {k: v for k, v in resultado.items() if v}
        except Exception as e:
            logger.warning("Falha ao verificar atualizacao: %s", e)
            return {}

    def _eh_versao_mais_nova(self, versao_remota: str, versao_local: str) -> bool:
        try:
            return bool(eh_versao_mais_nova(versao_remota, versao_local))
        except Exception:
            return False

    def _detectar_ip_local(self) -> str:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                s.connect(("8.8.8.8", 80))
                ip = str(s.getsockname()[0] or "").strip()
            finally:
                s.close()
            if ip and ip != "127.0.0.1":
                return ip
        except Exception:
            pass
        return "127.0.0.1"

    def _url_web_mobile(self) -> str:
        base_publica = str(URL_APP_CELULAR_PUBLICA or "").strip()
        if base_publica:
            if "://" not in base_publica:
                base_publica = f"https://{base_publica}"
            return base_publica.rstrip("/")

        base = str(SERVIDOR_URL or "http://localhost:8000").strip()
        if not base:
            base = "http://localhost:8000"
        if "://" not in base:
            # Adiciona um aviso se o modo é rede mas o servidor_url ainda é localhost
            if obter_modo_operacao() == "rede" and ("localhost" in base or "127.0.0.1" in base):
                messagebox.showwarning(
                    "Configuração de Rede",
                    "O sistema está em modo 'rede', mas 'servidor_url' em config.cfg ainda aponta para 'localhost'. "
                    "Dispositivos externos não conseguirão se conectar. Altere para o IP da máquina servidora.",
                    parent=self)
            base = f"http://{base}"

        parts = urlsplit(base)
        scheme = parts.scheme or "http"
        host = str(parts.hostname or "").lower()
        porta = parts.port
        caminho = parts.path.rstrip("/")

        if host in {"localhost", "127.0.0.1", "0.0.0.0", "::1", ""}:
            ip_local = self._detectar_ip_local()
            host_port = f"{ip_local}:{porta}" if porta else ip_local
        else:
            host_port = parts.netloc

        return urlunsplit((scheme, host_port, caminho, "", "")).rstrip("/")

    def _servidor_mobile_online(self, url_base: str) -> bool:
        alvo = f"{url_base.rstrip('/')}/web/login"
        try:
            req = Request(alvo, method="GET", headers={"User-Agent": "OficinaPesca/1.0"})
            with urlopen(req, timeout=2) as resp:
                codigo = int(getattr(resp, "status", 0) or 0)
                return 200 <= codigo < 500
        except Exception:
            return False

    def _iniciar_servidor_mobile(self) -> bool:
        candidatos = [
            os.path.join(DIRETORIO_RECURSOS, "iniciar_servidor.bat"),
            os.path.join(os.getcwd(), "iniciar_servidor.bat"),
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "iniciar_servidor.bat"),
        ]
        for arq in candidatos:
            if not os.path.exists(arq):
                continue
            try:
                if hasattr(os, "startfile"):
                    os.startfile(arq)  # type: ignore[attr-defined]
                else:
                    webbrowser.open(arq, new=1)
                logger.info("Servidor mobile iniciado por: %s", arq)
                return True
            except Exception:
                continue
        return False

    def enviar_app_whatsapp_admin(self):
        if self.role != "ADMIN":
            messagebox.showwarning("Acesso negado", "Somente ADMIN pode compartilhar o app mobile.", parent=self)
            return

        url_app = self._url_web_mobile()
        link_login_mobile = url_app if str(url_app).lower().endswith("/app") else f"{url_app}/app"
        usa_url_publica = bool(str(URL_APP_CELULAR_PUBLICA or "").strip())

        if not usa_url_publica and obter_modo_operacao() != "rede":
            messagebox.showwarning(
                "APP Celular",
                "Para compartilhar o APP Celular fora da rede local, preencha 'url_app_celular_publica' no config.cfg.\n"
                "Atualmente, o sistema está em modo 'local' ou sem URL pública configurada.",
                parent=self)
            return

        if not usa_url_publica and not self._servidor_mobile_online(url_app):
            iniciou = self._iniciar_servidor_mobile()
            if iniciou:
                messagebox.showwarning(
                    "APP Celular",
                    "Servidor mobile estava desligado e foi iniciado agora.\n"
                    "Aguarde alguns segundos e clique novamente em APP CELULAR.",
                    parent=self,
                )
            else:
                messagebox.showwarning(
                    "APP Celular",
                    "Servidor mobile nao esta ativo.\n"
                    "Abra o atalho 'Iniciar Servidor Oficina' e tente novamente.",
                    parent=self,
                )
            return

        texto = (
            "Olá!\n\n"
            "Segue o link para acessar o sistema Oficina de Pesca pelo celular:\n"
            f"{link_login_mobile}\n\n"
            "Para instalar o aplicativo, anexe o arquivo APK que está junto nesta mensagem.\n"
            "Se precisar de ajuda para instalar, me avise!\n"
        )

        if not usa_url_publica and ("127.0.0.1" in url_app or "localhost" in url_app):
            messagebox.showwarning(
                "APP Celular",
                "Nao foi possivel detectar um IP de rede para o servidor.\n"
                "Verifique se o computador esta conectado na rede local.",
                parent=self,
            )

        caminho_apk = self._resolver_arquivo_apk()

        # Caminho da Área de Trabalho do usuário
        desktop = os.path.join(os.path.expanduser("~"), "Desktop")
        nome_destino = os.path.basename(caminho_apk) if caminho_apk else "app-oficina-pesca.apk"
        apk_destino = os.path.join(desktop, nome_destino)

        if caminho_apk and os.path.exists(caminho_apk):
            try:
                shutil.copy2(caminho_apk, apk_destino)
                self.clipboard_clear()
                self.clipboard_append(apk_destino)
                try:
                    os.startfile(desktop)
                except Exception:
                    pass
            except Exception as e:
                logger.error(f"Erro ao copiar APK para a Área de Trabalho: {e}")
            texto += (f"\nO arquivo APK foi copiado para sua Área de Trabalho como '{nome_destino}'.\n"
                      f"O caminho já está copiado para sua área de transferência.\n"
                      f"No WhatsApp, clique no clipe de anexar e selecione o arquivo na Área de Trabalho.\n")
        else:
            texto += ("\nO arquivo APK não foi encontrado.\n")

        texto_codificado = quote_plus(texto)
        link_whatsapp = f"https://api.whatsapp.com/send?text={texto_codificado}"
        link_whatsapp_reserva = f"https://wa.me/?text={texto_codificado}"
        link_whatsapp_reserva_2 = f"https://web.whatsapp.com/send?text={texto_codificado}"

        abriu = False
        try:
            abriu = bool(webbrowser.open(link_whatsapp, new=2))
        except Exception:
            abriu = False

        if not abriu:
            try:
                abriu = bool(webbrowser.open(link_whatsapp_reserva, new=2))
            except Exception:
                abriu = False

        if not abriu:
            try:
                abriu = bool(webbrowser.open(link_whatsapp_reserva_2, new=2))
            except Exception:
                abriu = False

        if not abriu and hasattr(os, "startfile"):
            try:
                os.startfile(link_whatsapp)  # type: ignore[attr-defined]
                abriu = True
            except Exception:
                abriu = False

        if abriu:
            messagebox.showinfo(
                "WhatsApp",
                "Mensagem aberta no WhatsApp com o link do app mobile.",
                parent=self,
            )
        else:
            try:
                self.clipboard_clear()
                self.clipboard_append(link_whatsapp)
            except Exception:
                pass
            messagebox.showwarning(
                "WhatsApp",
                "Não foi possível abrir automaticamente.\n\n"
                "O link foi copiado para a área de transferência.",
                parent=self,
            )

    def _montar_relatorio_ia(self) -> str:
        pontos_alerta = []
        pontos_ok = []
        sugestoes = []

        try:
            modo = obter_modo_operacao()
            pontos_ok.append(f"Modo de operacao: {modo.upper()}")

            if modo == "rede" and ("localhost" in str(SERVIDOR_URL).lower() or "127.0.0.1" in str(SERVIDOR_URL)):
                pontos_alerta.append(
                    "Modo REDE com servidor_url local. Celulares na rede nao conseguem acessar usando localhost."
                )
                sugestoes.append("Definir app.servidor_url com IP da maquina servidora (ex.: http://192.168.1.10:8000).")

            email_nuvem = (obter_email_backup_nuvem() or "").strip()
            if not email_nuvem:
                pontos_alerta.append("E-mail de backup em nuvem nao configurado.")
                sugestoes.append("Preencher o e-mail em DADOS OFICINA para habilitar backup automatico.")
            else:
                pontos_ok.append(f"E-mail de nuvem configurado: {email_nuvem}")

            if dados_oficina_sao_padrao():
                pontos_alerta.append("Dados da oficina ainda estao no padrao.")
                sugestoes.append("Preencher nome, endereco e contatos em DADOS OFICINA.")
            else:
                pontos_ok.append("Dados da oficina configurados.")

            with get_db_connection() as conn:
                cur = conn.cursor()
                cur.execute("SELECT COUNT(*) FROM usuarios WHERE UPPER(role)='ADMIN'")
                admins = int(cur.fetchone()[0] or 0)
                cur.execute("SELECT COUNT(*) FROM clientes")
                total_clientes = int(cur.fetchone()[0] or 0)
                cur.execute("SELECT COUNT(*) FROM orcamentos_aguardo")
                total_os = int(cur.fetchone()[0] or 0)

            if admins <= 1:
                pontos_alerta.append("Apenas 1 usuario ADMIN cadastrado.")
                sugestoes.append("Cadastrar um segundo ADMIN para contingencia.")
            else:
                pontos_ok.append(f"Quantidade de ADMINs: {admins}")

            pontos_ok.append(f"Clientes cadastrados: {total_clientes}")
            pontos_ok.append(f"Ordens/Orcamentos registrados: {total_os}")

            info_versao = obter_info_nova_versao() or {}
            versao_remota = str(info_versao.get("versao", "")).strip()
            if versao_remota and self._eh_versao_mais_nova(versao_remota, APP_VERSION):
                pontos_alerta.append(f"Nova versao disponivel: {versao_remota} (atual: {APP_VERSION}).")
                sugestoes.append("Planejar atualizacao para receber correcoes e melhorias.")
            else:
                pontos_ok.append("Versao atual sem alerta de atualizacao obrigatoria.")

        except Exception as e:
            pontos_alerta.append(f"Falha ao executar analise: {e}")

        linhas = [
            "ANALISE INTELIGENTE - OFICINA DE PESCA",
            "",
            "Pontos de atencao:",
        ]
        if pontos_alerta:
            linhas.extend([f"- {p}" for p in pontos_alerta])
        else:
            linhas.append("- Nenhum alerta critico encontrado.")

        linhas.append("")
        linhas.append("Pontos positivos:")
        if pontos_ok:
            linhas.extend([f"- {p}" for p in pontos_ok])
        else:
            linhas.append("- Sem dados suficientes.")

        linhas.append("")
        linhas.append("Sugestoes de melhoria:")
        if sugestoes:
            linhas.extend([f"- {s}" for s in sugestoes])
        else:
            linhas.append("- Continuar monitoramento semanal do sistema.")

        linhas.append("")
        linhas.append(f"Gerado em: {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}")
        return "\n".join(linhas)

    def _salvar_relatorio_ia_em_arquivo(self, relatorio: str, sufixo: str = "manual") -> str:
        pasta_relatorios = os.path.join(os.path.dirname(CAMINHO_BANCO), "logs", "ia_relatorios")
        os.makedirs(pasta_relatorios, exist_ok=True)
        nome_arquivo = f"analise_ia_{sufixo}.txt"
        caminho_arquivo = os.path.join(pasta_relatorios, nome_arquivo)
        with open(caminho_arquivo, "w", encoding="utf-8") as f:
            f.write(relatorio)
        return caminho_arquivo

    def verificacao_ia_mensal_automatica(self):
        if self.role != "ADMIN":
            return

        try:
            chave_mes = datetime.now().strftime("%Y-%m")
            with get_db_connection() as conn:
                cur = conn.cursor()
                cur.execute("SELECT valor FROM configuracoes WHERE chave = 'ia_relatorio_mes'")
                row = cur.fetchone()
                ultimo_mes = str(row[0] or "").strip() if row else ""

                if ultimo_mes == chave_mes:
                    return

                relatorio = self._montar_relatorio_ia()
                sufixo = f"mensal_{chave_mes.replace('-', '_')}"
                caminho_arquivo = self._salvar_relatorio_ia_em_arquivo(relatorio, sufixo=sufixo)

                cur.execute(
                    "INSERT OR REPLACE INTO configuracoes (chave, valor) VALUES ('ia_relatorio_mes', ?)",
                    (chave_mes,)
                )
                cur.execute(
                    "INSERT OR REPLACE INTO configuracoes (chave, valor) VALUES ('ia_relatorio_arquivo', ?)",
                    (caminho_arquivo,)
                )
                conn.commit()

            logger.info("Analise IA mensal gerada em arquivo: %s", caminho_arquivo)
        except Exception as e:
            logger.exception("Falha na geracao automatica do relatorio IA mensal: %s", e)

    def confirmar_saida(self):
        if messagebox.askokcancel('Sair', 'Deseja encerrar o programa?', parent=self):
            self._encerrar_aplicacao()
        else:
            self.focus_force()

    def _encerrar_aplicacao(self):
        self._encerrando_aplicacao = True
        try:
            for after_id in self.tk.call('after', 'info'):
                self.after_cancel(after_id)
        except Exception:
            pass
        try:
            self.destroy()
        except SystemExit:
            raise
        except Exception:
            fechar_sistema(self)

    def verificacao_ia_melhorias(self):
        if self.role != "ADMIN":
            messagebox.showwarning("Acesso negado", "Somente ADMIN pode executar a analise.", parent=self)
            return

        relatorio = self._montar_relatorio_ia()
        caminho_arquivo = ""
        try:
            sufixo = f"manual_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
            caminho_arquivo = self._salvar_relatorio_ia_em_arquivo(relatorio, sufixo=sufixo)
        except Exception as e:
            logger.warning("Nao foi possivel salvar relatorio IA manual em arquivo: %s", e)

        win = ctk.CTkToplevel(self)
        win.title("Analise IA de Melhorias")
        win.geometry("780x560")
        win.resizable(True, True)
        win.grab_set()
        win.focus_force()

        ctk.CTkLabel(
            win,
            text=t("ui_analise_inteligente_de_melhorias"),
            font=("Arial", 18, "bold"),
            text_color="orange",
        ).pack(pady=(14, 8))

        if caminho_arquivo:
            ctk.CTkLabel(
                win,
                text=f"Arquivo gerado: {caminho_arquivo}",
                font=("Arial", 10),
                text_color="#95a5a6",
                wraplength=740,
                justify="left",
            ).pack(pady=(0, 6), padx=14, anchor="w")

        txt = ctk.CTkTextbox(win, wrap="word")
        txt.pack(fill="both", expand=True, padx=14, pady=(0, 10))
        txt.insert("1.0", relatorio)
        txt.configure(state="disabled")

        f_btn = ctk.CTkFrame(win, fg_color="#0f1720")
        f_btn.pack(fill="x", padx=14, pady=(0, 12))

        def copiar_relatorio():
            try:
                win.clipboard_clear()
                win.clipboard_append(relatorio)
                messagebox.showinfo("Analise IA", "Relatorio copiado para a area de transferencia.", parent=win)
            except Exception as e:
                messagebox.showwarning("Analise IA", f"Nao foi possivel copiar: {e}", parent=win)

        ctk.CTkButton(f_btn, text=t("ui_copiar_relatorio"), width=150, fg_color="#2980b9", command=copiar_relatorio).pack(side="left")
        ctk.CTkButton(f_btn, text=t("ui_fechar_1"), width=120, fg_color="#7f8c8d", command=win.destroy).pack(side="right")

    def configurar_email_nuvem_admin(self) -> str:
        if self.role != "ADMIN":
            messagebox.showwarning("Acesso negado", "Somente ADMIN pode configurar o e-mail de nuvem.", parent=self)
            return ""

        email_atual = obter_email_backup_nuvem()
        email = simpledialog.askstring(
            "E-mail da nuvem do cliente",
            "Informe o e-mail para backup automático na nuvem do cliente:",
            initialvalue=email_atual,
            parent=self,
        )
        if email is None:
            return email_atual

        ok, msg = salvar_email_backup_nuvem(email)
        if ok:
            messagebox.showinfo("Nuvem", msg, parent=self)
            return email.strip().lower()
        messagebox.showerror("Nuvem", msg, parent=self)
        return ""

    def executar_sincronizacao_nuvem(self):
        messagebox.showwarning(
            "Sincronização com Google Drive",
            "A substituição do banco pela nuvem está bloqueada por segurança. "
            "Nenhum banco foi alterado.",
            parent=self,
        )

    def backup_nuvem_automatico_admin(self):
        if self.role != "ADMIN" or self._backup_nuvem_executado:
            return
        self._backup_nuvem_executado = True

        if obter_modo_operacao() != "rede":
            logger.info("Backup nuvem automático ignorado: sistema em modo local.")
            return

        email = obter_email_backup_nuvem()
        if not email:
            # E-mail não configurado — sem popup automático; usuário configura em DADOS OFICINA
            logger.info("Backup nuvem: e-mail não configurado. Acesse DADOS OFICINA para configurar.")
            return

        if not self._senha_login:
            messagebox.showwarning(
                "Nuvem",
                "Não foi possível autenticar backup automático (senha de login indisponível).",
                parent=self,
            )
            return

        ok, msg = enviar_backup_nuvem(email, self.usuario, self._senha_login)
        if ok:
            messagebox.showinfo("Nuvem", msg, parent=self)
        else:
            msg_normalizada = str(msg or "").lower()
            indisponivel = (
                "conexão recusada" in msg_normalizada
                or "conexao recusada" in msg_normalizada
                or "10061" in msg_normalizada
                or "servidor de nuvem indisponível" in msg_normalizada
            )
            if indisponivel:
                logger.info("Backup nuvem não executado agora: %s", msg)
            else:
                messagebox.showwarning("Nuvem", msg, parent=self)


def iniciar_sistema(usuario: str = "", role: str = "VENDEDOR", senha_login: str = ""):
    """Ponto de entrada do menu principal chamado pelo fluxo de login."""
    app = FrmMenu(usuario=usuario, role=role, senha_login=senha_login)
    app.mainloop()


if __name__ == "__main__":
    raise SystemExit("Fluxo direto desabilitado. Execute login.py para autenticar.")
