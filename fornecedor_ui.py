# -*- coding: utf-8 -*-
"""Interface gráfica para cadastro e gestão de fornecedores."""

from __future__ import annotations

import customtkinter as ctk
import tkinter as tk
from tkinter import ttk, messagebox
from datetime import datetime

from config import get_db_connection, get_logger
from core.fornecedores.migration import garantir_estrutura_fornecedores
from core.fornecedores.repository import (
    criar_fornecedor,
    obter_fornecedor,
    listar_fornecedores,
    atualizar_fornecedor,
    inativar_fornecedor,
    buscar_fornecedores,
    adicionar_vinculo,
    atualizar_vinculo,
    remover_vinculo,
    obter_fornecedores_do_produto,
    obter_produtos_do_fornecedor,
    definir_preferencial,
)
from core.fornecedores.service import validar_dados_fornecedor, formatar_cnpj_cpf
from core.i18n import t

logger = get_logger()


def _rotulos_situacao() -> dict:
    """Rótulos traduzidos de situação; o código gravado segue 'ativo'/'inativo'."""
    return {
        "ativo": t("forn_situacao_ativo", default="Ativo"),
        "inativo": t("forn_situacao_inativo", default="Inativo"),
    }


def _codigo_situacao(rotulo_atual: str, rotulos: dict) -> str:
    for codigo, rotulo in rotulos.items():
        if rotulo == rotulo_atual:
            return codigo
    texto = str(rotulo_atual or "").strip().lower()
    return texto if texto in ("ativo", "inativo") else "ativo"


# ---------------------------------------------------------------------------
#  Tela principal — Gestão de Fornecedores
# ---------------------------------------------------------------------------

class FrmFornecedores(ctk.CTkToplevel):
    """Janela dedicada de cadastro e consulta de fornecedores."""

    def __init__(self, master):
        super().__init__(master)
        self.role = getattr(master, "role", "VENDEDOR")
        self.eh_admin = (self.role == "ADMIN")
        self.title(t("forn_titulo_gestao", default="Gestão de Fornecedores"))
        self.geometry("1100x650")
        self.minsize(860, 520)
        self._aplicar_maximizacao()
        self.after(120, self._aplicar_maximizacao)

        self.update()
        self.attributes("-topmost", True)
        self.focus_force()
        self.after(300, lambda: self.attributes("-topmost", False))
        self.grab_set()

        self._fornecedor_em_edicao = None

        # --- Título ---
        ctk.CTkLabel(
            self, text=t("forn_titulo_gestao", default="Gestão de Fornecedores"),
            font=("Arial", 22, "bold"),
        ).pack(pady=(15, 5))

        # --- Barra de busca e botões ---
        f_busca = ctk.CTkFrame(self)
        f_busca.pack(pady=(0, 8), padx=20, fill="x")

        self.ent_busca = ctk.CTkEntry(
            f_busca, placeholder_text=t("forn_buscar_placeholder", default="Buscar por razão social, fantasia ou CNPJ/CPF…"),
            width=300,
        )
        self.ent_busca.pack(side="left", padx=(8, 4), pady=7)
        self.ent_busca.bind("<Return>", lambda _e: self.carregar_dados())

        ctk.CTkButton(f_busca, text="🔍", fg_color="#2980b9", width=38,
                       command=self.carregar_dados).pack(side="left", padx=(0, 12), pady=7)

        ctk.CTkButton(f_busca, text=t("btn_novo", default="Novo"), fg_color="#27ae60", width=90,
                       command=self._limpar_formulario).pack(side="left", padx=4, pady=7)
        ctk.CTkButton(f_busca, text=t("btn_salvar", default="Salvar"), fg_color="green", width=90,
                       command=self.salvar_fornecedor).pack(side="left", padx=4, pady=7)
        ctk.CTkButton(f_busca, text=t("btn_editar", default="Editar"), fg_color="#2980b9", width=90,
                       command=self.editar_fornecedor).pack(side="left", padx=4, pady=7)
        ctk.CTkButton(f_busca, text=t("forn_btn_inativar", default="Inativar"), fg_color="#e74c3c", width=90,
                       command=self.inativar_fornecedor_selecionado).pack(side="left", padx=4, pady=7)
        ctk.CTkButton(f_busca, text=t("btn_produtos", default="Produtos"), fg_color="#8e44ad", width=90,
                       command=self._ver_produtos_fornecedor).pack(side="left", padx=4, pady=7)

        # --- Formulário ---
        f_form = ctk.CTkFrame(self)
        f_form.pack(pady=(0, 8), padx=20, fill="x")

        # Linha 1
        self.ent_razao = ctk.CTkEntry(f_form, placeholder_text=t("forn_col_razao_social", default="Razão Social") + " *", width=350)
        self.ent_razao.grid(row=0, column=0, padx=5, pady=4, sticky="ew")
        self.ent_fantasia = ctk.CTkEntry(f_form, placeholder_text=t("forn_col_nome_fantasia", default="Nome Fantasia"), width=250)
        self.ent_fantasia.grid(row=0, column=1, padx=5, pady=4, sticky="ew")
        self.ent_cnpj = ctk.CTkEntry(f_form, placeholder_text=t("forn_lbl_cnpj_cpf", default="CNPJ ou CPF:").rstrip(":"), width=170)
        self.ent_cnpj.grid(row=0, column=2, padx=5, pady=4, sticky="ew")

        # Linha 2
        self.ent_contato = ctk.CTkEntry(f_form, placeholder_text=t("forn_col_contato", default="Contato"), width=200)
        self.ent_contato.grid(row=1, column=0, padx=5, pady=4, sticky="ew")
        self.ent_telefone = ctk.CTkEntry(f_form, placeholder_text=t("forn_col_telefone", default="Telefone"), width=150)
        self.ent_telefone.grid(row=1, column=1, padx=5, pady=4, sticky="ew")
        self.ent_whatsapp = ctk.CTkEntry(f_form, placeholder_text=t("forn_col_whatsapp", default="WhatsApp"), width=150)
        self.ent_whatsapp.grid(row=1, column=2, padx=5, pady=4, sticky="ew")

        # Linha 3
        self.ent_email = ctk.CTkEntry(f_form, placeholder_text=t("forn_col_email", default="E-mail"), width=250)
        self.ent_email.grid(row=2, column=0, padx=5, pady=4, sticky="ew")
        self.ent_endereco = ctk.CTkEntry(f_form, placeholder_text=t("forn_lbl_endereco", default="Endereço:").rstrip(":"), width=350)
        self.ent_endereco.grid(row=2, column=1, columnspan=2, padx=5, pady=4, sticky="ew")

        # Linha 4
        self.ent_obs = ctk.CTkEntry(f_form, placeholder_text=t("forn_lbl_observacoes", default="Observações:").rstrip(":"), width=500)
        self.ent_obs.grid(row=3, column=0, columnspan=2, padx=5, pady=4, sticky="ew")
        self._rotulos_situacao = _rotulos_situacao()
        self.var_situacao = ctk.StringVar(value=self._rotulos_situacao["ativo"])
        self.opt_situacao = ctk.CTkOptionMenu(
            f_form, values=list(self._rotulos_situacao.values()), variable=self.var_situacao, width=120,
        )
        self.opt_situacao.grid(row=3, column=2, padx=5, pady=4)

        for c in range(3):
            f_form.grid_columnconfigure(c, weight=1)

        # --- Tabela ---
        f_tabela = ctk.CTkFrame(self)
        f_tabela.pack(pady=(0, 10), padx=20, fill="both", expand=True)

        colunas = ("id", "razao_social", "nome_fantasia", "cnpj_cpf", "contato",
                    "telefone", "whatsapp", "email", "situacao")
        self.tabela = ttk.Treeview(f_tabela, columns=colunas, show="headings")

        headings = {
            "id": t("forn_col_id", default="ID"),
            "razao_social": t("forn_col_razao_social", default="Razão Social"),
            "nome_fantasia": t("forn_col_nome_fantasia", default="Fantasia"),
            "cnpj_cpf": t("forn_col_cnpj_cpf", default="CNPJ/CPF"),
            "contato": t("forn_col_contato", default="Contato"),
            "telefone": t("forn_col_telefone", default="Telefone"),
            "whatsapp": t("forn_col_whatsapp", default="WhatsApp"),
            "email": t("forn_col_email", default="E-mail"),
            "situacao": t("forn_col_situacao", default="Situação"),
        }
        widths = {
            "id": 40, "razao_social": 220, "nome_fantasia": 160, "cnpj_cpf": 140,
            "contato": 130, "telefone": 110, "whatsapp": 110, "email": 170, "situacao": 70,
        }
        for col in colunas:
            self.tabela.heading(col, text=headings[col])
            self.tabela.column(col, width=widths.get(col, 100), stretch=(col == "razao_social"))

        scrollbar = ttk.Scrollbar(f_tabela, orient="vertical", command=self.tabela.yview)
        self.tabela.configure(yscrollcommand=scrollbar.set)
        self.tabela.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        self.tabela.bind("<Double-1>", lambda _e: self.editar_fornecedor())

        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.carregar_dados()

    # --- Métodos auxiliares ---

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

    def _limpar_formulario(self):
        self._fornecedor_em_edicao = None
        for ent in [self.ent_razao, self.ent_fantasia, self.ent_cnpj, self.ent_contato,
                     self.ent_telefone, self.ent_whatsapp, self.ent_email, self.ent_endereco,
                     self.ent_obs]:
            ent.delete(0, "end")
        self.var_situacao.set(self._rotulos_situacao["ativo"])
        self.tabela.selection_remove(*self.tabela.selection())

    def _coletar_dados_formulario(self) -> dict:
        return {
            "razao_social": self.ent_razao.get().strip(),
            "nome_fantasia": self.ent_fantasia.get().strip(),
            "cnpj_cpf": self.ent_cnpj.get().strip(),
            "contato": self.ent_contato.get().strip(),
            "telefone": self.ent_telefone.get().strip(),
            "whatsapp": self.ent_whatsapp.get().strip(),
            "email": self.ent_email.get().strip(),
            "endereco": self.ent_endereco.get().strip(),
            "observacoes": self.ent_obs.get().strip(),
            "situacao": _codigo_situacao(self.var_situacao.get(), getattr(self, "_rotulos_situacao", _rotulos_situacao())),
        }

    # --- Ações ---

    def carregar_dados(self):
        for item in self.tabela.get_children():
            self.tabela.delete(item)
        try:
            termo = self.ent_busca.get().strip()
            if termo:
                dados = buscar_fornecedores(termo)
            else:
                dados = listar_fornecedores()
            for f in dados:
                rotulos = getattr(self, "_rotulos_situacao", _rotulos_situacao())
                self.tabela.insert("", "end", values=(
                    f["id"], f.get("razao_social", ""), f.get("nome_fantasia", ""),
                    formatar_cnpj_cpf(f.get("cnpj_cpf", "") or ""),
                    f.get("contato", ""), f.get("telefone", ""),
                    f.get("whatsapp", ""), f.get("email", ""),
                    rotulos.get(f.get("situacao", ""), f.get("situacao", "")),
                ))
        except Exception as e:
            logger.exception("Erro ao carregar fornecedores: %s", e)

    def salvar_fornecedor(self):
        dados = self._coletar_dados_formulario()
        ok, msg = validar_dados_fornecedor(dados)
        if not ok:
            messagebox.showwarning(t("forn_tit_validacao", default="Validação"), msg, parent=self)
            return
        try:
            garantir_estrutura_fornecedores()
            if self._fornecedor_em_edicao is not None:
                atualizar_fornecedor(self._fornecedor_em_edicao, dados)
                messagebox.showinfo(t("estoque_tit_sucesso", default="Sucesso"), t("forn_msg_salvo_edicao", default="Fornecedor atualizado com sucesso!"), parent=self)
            else:
                criar_fornecedor(dados)
                messagebox.showinfo(t("estoque_tit_sucesso", default="Sucesso"), t("forn_msg_salvo_novo", default="Fornecedor cadastrado com sucesso!"), parent=self)
            self._limpar_formulario()
            self.carregar_dados()
        except Exception as e:
            messagebox.showerror(t("estoque_tit_erro", default="Erro"), t("forn_msg_erro_salvar", default="Erro ao salvar fornecedor: {erro}").format(erro=e), parent=self)

    def editar_fornecedor(self):
        sel = self.tabela.selection()
        if not sel:
            messagebox.showwarning(t("btn_editar", default="Editar"), t("forn_msg_selecione_fornecedor_tabela", default="Selecione um fornecedor na tabela."), parent=self)
            return
        forn_id = self.tabela.item(sel[0], "values")[0]
        try:
            dados = obter_fornecedor(int(forn_id))
            if not dados:
                messagebox.showwarning(t("btn_editar", default="Editar"), t("forn_msg_fornecedor_nao_encontrado", default="Fornecedor não encontrado."), parent=self)
                return
            self._limpar_formulario()
            self._fornecedor_em_edicao = int(forn_id)
            mapa = {
                "ent_razao": "razao_social", "ent_fantasia": "nome_fantasia",
                "ent_cnpj": "cnpj_cpf", "ent_contato": "contato",
                "ent_telefone": "telefone", "ent_whatsapp": "whatsapp",
                "ent_email": "email", "ent_endereco": "endereco",
                "ent_obs": "observacoes",
            }
            for attr, col in mapa.items():
                campo = getattr(self, attr)
                valor = dados.get(col)
                if valor:
                    campo.insert(0, str(valor))
            rotulos = getattr(self, "_rotulos_situacao", _rotulos_situacao())
            self.var_situacao.set(rotulos.get(dados.get("situacao", "ativo"), rotulos["ativo"]))
        except Exception as e:
            messagebox.showerror(t("estoque_tit_erro", default="Erro"), t("forn_msg_erro_carregar", default="Erro ao carregar fornecedor: {erro}").format(erro=e), parent=self)

    def inativar_fornecedor_selecionado(self):
        sel = self.tabela.selection()
        if not sel:
            messagebox.showwarning(t("forn_btn_inativar", default="Inativar"), t("forn_msg_selecione_fornecedor_tabela", default="Selecione um fornecedor na tabela."), parent=self)
            return
        forn_id = self.tabela.item(sel[0], "values")[0]
        if messagebox.askyesno(t("estoque_tit_confirmar", default="Confirmar"), t("forn_msg_inativar_confirmar", default="Deseja inativar este fornecedor?"), parent=self):
            try:
                inativar_fornecedor(int(forn_id))
                self.carregar_dados()
                messagebox.showinfo(t("estoque_tit_sucesso", default="Sucesso"), t("forn_msg_inativado", default="Fornecedor inativado."), parent=self)
            except Exception as e:
                messagebox.showerror(t("estoque_tit_erro", default="Erro"), t("forn_msg_erro_generico", default="Erro: {erro}").format(erro=e), parent=self)

    def _ver_produtos_fornecedor(self):
        sel = self.tabela.selection()
        if not sel:
            messagebox.showwarning(t("btn_produtos", default="Produtos"), t("forn_msg_selecione_fornecedor_tabela", default="Selecione um fornecedor na tabela."), parent=self)
            return
        forn_id = int(self.tabela.item(sel[0], "values")[0])
        razao = self.tabela.item(sel[0], "values")[1]
        try:
            produtos = obter_produtos_do_fornecedor(forn_id)
            if not produtos:
                messagebox.showinfo(t("btn_produtos", default="Produtos"), t("forn_msg_nenhum_produto_vinculado", default="Nenhum produto vinculado a \"{razao}\".").format(razao=razao), parent=self)
                return
            lbl_nome = t("forn_col_nome", default="Nome")
            lbl_custo = t("forn_col_custo", default="Custo")
            lbl_venda = t("forn_col_venda", default="Venda")
            lbl_cod = t("forn_col_codigo_catalogo", default="Cód.Cat.")
            lbl_pref = t("forn_col_preferencial", default="Pref.")
            if self.eh_admin:
                linhas = [f"{lbl_nome:<30} {lbl_custo:>10} {lbl_venda:>10} {lbl_cod:<15} {lbl_pref}"]
                linhas.append("-" * 80)
                for p in produtos:
                    pref = "★" if p.get("preferencial") else ""
                    linhas.append(
                        f"{str(p.get('nome',''))[:30]:<30} "
                        f"{p.get('preco_custo',0):>10.2f} "
                        f"{p.get('preco_venda',0):>10.2f} "
                        f"{str(p.get('codigo_catalogo',''))[:15]:<15} {pref}"
                    )
            else:
                linhas = [f"{lbl_nome:<30} {lbl_venda:>10} {lbl_cod:<15} {lbl_pref}"]
                linhas.append("-" * 70)
                for p in produtos:
                    pref = "★" if p.get("preferencial") else ""
                    linhas.append(
                        f"{str(p.get('nome',''))[:30]:<30} "
                        f"{p.get('preco_venda',0):>10.2f} "
                        f"{str(p.get('codigo_catalogo',''))[:15]:<15} {pref}"
                    )
            messagebox.showinfo(t("forn_msg_produtos_de", default="Produtos de {razao}").format(razao=razao), "\n".join(linhas), parent=self)
        except Exception as e:
            messagebox.showerror(t("estoque_tit_erro", default="Erro"), t("forn_msg_erro_generico", default="Erro: {erro}").format(erro=e), parent=self)


# ---------------------------------------------------------------------------
#  Tela de vínculos fornecedores ↔ produto (aberta a partir de FrmProdutos)
# ---------------------------------------------------------------------------

class FrmFornecedoresProduto(ctk.CTkToplevel):
    """Gerencia os fornecedores vinculados a um produto específico."""

    def __init__(self, master, produto_id: int, produto_nome: str = "", role: str = "VENDEDOR"):
        super().__init__(master)
        self.produto_id = produto_id
        self.produto_nome = produto_nome or t("forn_produto_padrao", default="Produto #{id}").format(id=produto_id)
        self.role = (role or "VENDEDOR").upper()
        self.eh_admin = (self.role == "ADMIN")
        self.title(t("forn_prod_titulo", default="Fornecedores — {nome}").format(nome=self.produto_nome))
        self.geometry("920x540")
        self.minsize(780, 480)
        self.resizable(True, True)

        self.update_idletasks()
        x = (self.winfo_screenwidth() // 2) - 460
        y = (self.winfo_screenheight() // 2) - 270
        self.geometry(f"+{x}+{y}")

        self.lift()
        self.focus_force()
        self.grab_set()

        ctk.CTkLabel(
            self, text=t("forn_prod_cabecalho", default="Fornecedores vinculados: {nome}").format(nome=self.produto_nome),
            font=("Arial", 16, "bold"),
        ).pack(pady=(12, 6))

        # --- Tabela de vínculos ---
        f_tabela = ctk.CTkFrame(self)
        f_tabela.pack(pady=(0, 8), padx=14, fill="both", expand=True)

        if self.eh_admin:
            colunas = ("forn_id", "preferencial", "razao_social", "cnpj_cpf", "codigo_catalogo",
                        "preco_compra", "data_compra")
        else:
            colunas = ("forn_id", "preferencial", "razao_social", "cnpj_cpf", "codigo_catalogo",
                        "data_compra")
        self.tabela = ttk.Treeview(f_tabela, columns=colunas, show="headings", height=8)
        headings = {
            "forn_id": t("forn_col_id", default="ID"),
            "preferencial": t("forn_col_preferencial", default="Pref."),
            "razao_social": t("forn_col_razao_social", default="Razão Social"),
            "cnpj_cpf": t("forn_col_cnpj_cpf", default="CNPJ/CPF"),
            "codigo_catalogo": t("forn_col_codigo_catalogo", default="Cód. Catálogo"),
            "data_compra": t("forn_col_data_compra", default="Data Compra"),
        }
        if self.eh_admin:
            headings["preco_compra"] = t("forn_col_preco_compra", default="Preço Compra")
        widths = {
            "forn_id": 40, "preferencial": 55, "razao_social": 220, "cnpj_cpf": 130,
            "codigo_catalogo": 120, "data_compra": 100,
        }
        if self.eh_admin:
            widths["preco_compra"] = 100
        for col in colunas:
            self.tabela.heading(col, text=headings[col])
            self.tabela.column(col, width=widths.get(col, 80), anchor="center" if col in ("forn_id", "preferencial") else "w")
        self.tabela.pack(side="left", fill="both", expand=True)

        scrollbar = ttk.Scrollbar(f_tabela, orient="vertical", command=self.tabela.yview)
        self.tabela.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")

        # --- Painel de Seleção / Cadastro e Associação ---
        f_vinc = ctk.CTkFrame(self)
        f_vinc.pack(pady=(0, 8), padx=14, fill="x")

        # Linha 1: Seleção do Fornecedor por Nome/CNPJ ou botão Novo
        ctk.CTkLabel(f_vinc, text=t("forn_selecionar_fornecedor", default="Selecionar Fornecedor:")).grid(row=0, column=0, padx=5, pady=5, sticky="w")
        self.combo_fornecedor = ttk.Combobox(f_vinc, width=42, state="readonly")
        self.combo_fornecedor.grid(row=0, column=1, columnspan=2, padx=5, pady=5, sticky="w")
        self._mapa_fornecedores = {}
        self._carregar_lista_combo_fornecedores()

        ctk.CTkButton(f_vinc, text=t("forn_btn_novo_fornecedor", default="➕ Novo Fornecedor"), fg_color="#27ae60", width=160,
                       command=self._cadastrar_novo_fornecedor_e_vincular).grid(row=0, column=3, padx=5, pady=5)

        # Linha 2: Detalhes do vínculo comercial interno
        ctk.CTkLabel(f_vinc, text=t("forn_lbl_codigo_catalogo", default="Cód. Catálogo:")).grid(row=1, column=0, padx=5, pady=5, sticky="w")
        self.ent_cod_cat = ctk.CTkEntry(f_vinc, width=140, placeholder_text="Ex: ROL-95ZZ")
        self.ent_cod_cat.grid(row=1, column=1, padx=5, pady=5, sticky="w")

        ctk.CTkLabel(f_vinc, text=t("forn_lbl_ultimo_preco", default="Último Preço Compra:")).grid(row=1, column=2, padx=5, pady=5, sticky="e")
        self.ent_preco = ctk.CTkEntry(f_vinc, width=90, placeholder_text="R$ 0,00")
        self.ent_preco.grid(row=1, column=3, padx=5, pady=5, sticky="w")

        ctk.CTkLabel(f_vinc, text=t("forn_lbl_data_compra", default="Data Compra:")).grid(row=1, column=4, padx=5, pady=5, sticky="e")
        self.ent_data = ctk.CTkEntry(f_vinc, width=100)
        self.ent_data.grid(row=1, column=5, padx=5, pady=5, sticky="w")
        self.ent_data.insert(0, datetime.now().strftime("%d/%m/%Y"))

        # --- Botões de Ação ---
        f_btns = ctk.CTkFrame(self)
        f_btns.pack(pady=(0, 12), padx=14, fill="x")

        ctk.CTkButton(f_btns, text=t("forn_btn_vincular", default="Vincular Selecionado"), fg_color="#2980b9", width=150,
                       command=self._vincular).pack(side="left", padx=4)
        ctk.CTkButton(f_btns, text=t("forn_btn_preferencial", default="Definir Preferencial ★"), fg_color="#f39c12", width=170,
                       command=self._marcar_preferencial).pack(side="left", padx=4)
        ctk.CTkButton(f_btns, text=t("forn_btn_desvincular", default="Desvincular"), fg_color="#e74c3c", width=110,
                       command=self._desvincular).pack(side="left", padx=4)
        ctk.CTkButton(f_btns, text=t("forn_btn_gestao_geral", default="Gestão Geral Fornecedores"), fg_color="#8e44ad", width=190,
                       command=self._abrir_gestao_geral).pack(side="left", padx=4)
        ctk.CTkButton(f_btns, text=t("btn_fechar", default="Fechar"), fg_color="#7f8c8d", width=80,
                       command=self.destroy).pack(side="right", padx=4)

        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.carregar_dados()

    def _carregar_lista_combo_fornecedores(self):
        """Carrega fornecedores ativos no Combobox pelo Nome/CNPJ."""
        try:
            fornecedores = listar_fornecedores(situacao="ativo")
            itens = []
            self._mapa_fornecedores = {}
            for f in fornecedores:
                doc = f" ({formatar_cnpj_cpf(f['cnpj_cpf'])})" if f.get("cnpj_cpf") else ""
                label = f"{f['razao_social']}{doc}"
                itens.append(label)
                self._mapa_fornecedores[label] = f["id"]
            self.combo_fornecedor["values"] = itens
            if itens:
                self.combo_fornecedor.current(0)
            else:
                self.combo_fornecedor.set("")
        except Exception as e:
            logger.exception("Erro ao carregar lista de fornecedores: %s", e)

    def _abrir_gestao_geral(self):
        janela = FrmFornecedores(self)
        # Ao fechar a tela geral, recarrega a lista do combobox
        def _ao_fechar():
            self._carregar_lista_combo_fornecedores()
            self.carregar_dados()
            janela.destroy()
        janela.protocol("WM_DELETE_WINDOW", _ao_fechar)

    def _preco_informado(self) -> float:
        """Preço de compra informado; não-admin não enxerga custo (regra 9b6de772)."""
        if not self.eh_admin:
            return 0.0
        preco_txt = self.ent_preco.get().replace(",", ".").strip()
        return float(preco_txt) if preco_txt else 0.0

    def _cadastrar_novo_fornecedor_e_vincular(self):
        """Abre modal rápida para cadastrar um novo fornecedor e vincular diretamente a este produto."""
        dialog = ctk.CTkToplevel(self)
        dialog.title(t("forn_novo_titulo", default="Novo Fornecedor para Vínculo Imediato"))
        dialog.geometry("560x620")
        dialog.minsize(560, 620)
        dialog.resizable(True, True)
        dialog.lift()
        dialog.focus_force()
        dialog.grab_set()

        ctk.CTkLabel(dialog, text=t("forn_novo_cabecalho", default="Cadastrar Fornecedor e Vincular"), font=("Arial", 16, "bold")).pack(pady=10)

        f_inputs = ctk.CTkFrame(dialog)
        f_inputs.pack(fill="both", expand=True, padx=15, pady=5)

        ctk.CTkLabel(f_inputs, text=t("forn_lbl_razao_social", default="Razão Social *:")).grid(row=0, column=0, sticky="w", padx=5, pady=4)
        ent_razao = ctk.CTkEntry(f_inputs, width=340)
        ent_razao.grid(row=0, column=1, padx=5, pady=4, sticky="ew")

        ctk.CTkLabel(f_inputs, text=t("forn_lbl_nome_fantasia", default="Nome Fantasia:")).grid(row=1, column=0, sticky="w", padx=5, pady=4)
        ent_fantasia = ctk.CTkEntry(f_inputs, width=340)
        ent_fantasia.grid(row=1, column=1, padx=5, pady=4, sticky="ew")

        ctk.CTkLabel(f_inputs, text=t("forn_lbl_cnpj_cpf", default="CNPJ ou CPF:")).grid(row=2, column=0, sticky="w", padx=5, pady=4)
        ent_cnpj = ctk.CTkEntry(f_inputs, width=340)
        ent_cnpj.grid(row=2, column=1, padx=5, pady=4, sticky="ew")

        ctk.CTkLabel(f_inputs, text=t("forn_lbl_contato", default="Contato:")).grid(row=3, column=0, sticky="w", padx=5, pady=4)
        ent_contato = ctk.CTkEntry(f_inputs, width=340)
        ent_contato.grid(row=3, column=1, padx=5, pady=4, sticky="ew")

        ctk.CTkLabel(f_inputs, text=t("forn_lbl_telefone_whatsapp", default="Telefone/WhatsApp:")).grid(row=4, column=0, sticky="w", padx=5, pady=4)
        ent_tel = ctk.CTkEntry(f_inputs, width=340)
        ent_tel.grid(row=4, column=1, padx=5, pady=4, sticky="ew")

        ctk.CTkLabel(f_inputs, text=t("forn_lbl_email", default="E-mail:")).grid(row=5, column=0, sticky="w", padx=5, pady=4)
        ent_email = ctk.CTkEntry(f_inputs, width=340)
        ent_email.grid(row=5, column=1, padx=5, pady=4, sticky="ew")

        ctk.CTkLabel(f_inputs, text=t("forn_lbl_endereco", default="Endereço:")).grid(row=6, column=0, sticky="w", padx=5, pady=4)
        ent_endereco = ctk.CTkEntry(f_inputs, width=340)
        ent_endereco.grid(row=6, column=1, padx=5, pady=4, sticky="ew")

        ctk.CTkLabel(f_inputs, text=t("forn_lbl_observacoes", default="Observações:")).grid(row=7, column=0, sticky="w", padx=5, pady=4)
        ent_obs = ctk.CTkEntry(f_inputs, width=340)
        ent_obs.grid(row=7, column=1, padx=5, pady=4, sticky="ew")

        ctk.CTkLabel(f_inputs, text=t("forn_lbl_situacao", default="Situação:")).grid(row=8, column=0, sticky="w", padx=5, pady=4)
        rotulos_situacao = _rotulos_situacao()
        var_situacao = ctk.StringVar(value=rotulos_situacao["ativo"])
        ctk.CTkOptionMenu(
            f_inputs, values=list(rotulos_situacao.values()), variable=var_situacao, width=160,
        ).grid(row=8, column=1, padx=5, pady=4, sticky="w")

        f_inputs.grid_columnconfigure(1, weight=1)

        def salvar_e_vincular():
            dados = {
                "razao_social": ent_razao.get().strip(),
                "nome_fantasia": ent_fantasia.get().strip(),
                "cnpj_cpf": ent_cnpj.get().strip(),
                "contato": ent_contato.get().strip(),
                "telefone": ent_tel.get().strip(),
                "whatsapp": ent_tel.get().strip(),
                "email": ent_email.get().strip(),
                "endereco": ent_endereco.get().strip(),
                "observacoes": ent_obs.get().strip(),
                "situacao": _codigo_situacao(var_situacao.get(), rotulos_situacao),
            }
            ok, msg = validar_dados_fornecedor(dados)
            if not ok:
                messagebox.showwarning(t("forn_tit_validacao", default="Validação"), msg, parent=dialog)
                return
            try:
                preco = self._preco_informado()
            except ValueError:
                messagebox.showwarning(t("forn_tit_validacao", default="Validação"), t("forn_msg_preco_invalido", default="Informe um preço de compra válido (ex.: 10,50)."), parent=dialog)
                return
            try:
                garantir_estrutura_fornecedores()
                novo_id = criar_fornecedor(dados)
                adicionar_vinculo(
                    produto_id=self.produto_id,
                    fornecedor_id=novo_id,
                    codigo_catalogo=self.ent_cod_cat.get().strip(),
                    preco_compra=preco,
                    data_compra=self.ent_data.get().strip(),
                )
                self._carregar_lista_combo_fornecedores()
                self.carregar_dados()
                dialog.destroy()
                messagebox.showinfo(t("estoque_tit_sucesso", default="Sucesso"), t("forn_msg_cadastrado_vinculado", default="Fornecedor cadastrado e vinculado com sucesso!"), parent=self)
            except Exception as exc:
                messagebox.showerror(t("estoque_tit_erro", default="Erro"), t("forn_msg_erro_cadastrar_vincular", default="Erro ao cadastrar e vincular: {erro}").format(erro=exc), parent=dialog)

        f_botoes = ctk.CTkFrame(dialog, fg_color="transparent")
        f_botoes.pack(fill="x", padx=15, pady=10)
        ctk.CTkButton(f_botoes, text=t("forn_btn_salvar_vincular", default="Salvar e Vincular"), fg_color="#27ae60", width=170, command=salvar_e_vincular).pack(side="left", padx=5)
        ctk.CTkButton(f_botoes, text=t("btn_cancelar", default="Cancelar"), fg_color="#7f8c8d", width=100, command=dialog.destroy).pack(side="right", padx=5)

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

    def carregar_dados(self):
        for item in self.tabela.get_children():
            self.tabela.delete(item)
        try:
            vinculados = obter_fornecedores_do_produto(self.produto_id)
            for f in vinculados:
                pref = f"★ {t('forn_pref_sim', default='SIM')}" if f.get("preferencial") else ""
                if self.eh_admin:
                    valores = (
                        f["id"],
                        pref,
                        f.get("razao_social", ""),
                        formatar_cnpj_cpf(f.get("cnpj_cpf", "") or ""),
                        f.get("codigo_catalogo", ""),
                        f"{f.get('preco_compra', 0):.2f}" if f.get("preco_compra") else "",
                        f.get("data_compra", ""),
                    )
                else:
                    valores = (
                        f["id"],
                        pref,
                        f.get("razao_social", ""),
                        formatar_cnpj_cpf(f.get("cnpj_cpf", "") or ""),
                        f.get("codigo_catalogo", ""),
                        f.get("data_compra", ""),
                    )
                self.tabela.insert("", "end", values=valores)
        except Exception as e:
            logger.exception("Erro ao carregar fornecedores do produto: %s", e)

    def _vincular(self):
        selecionado = self.combo_fornecedor.get().strip()
        if not selecionado or selecionado not in self._mapa_fornecedores:
            messagebox.showwarning(t("forn_tit_vincular", default="Vincular"), t("forn_msg_selecione_fornecedor", default="Selecione um fornecedor na lista."), parent=self)
            return

        forn_id = self._mapa_fornecedores[selecionado]
        try:
            preco = self._preco_informado()
        except ValueError:
            messagebox.showwarning(t("forn_tit_validacao", default="Validação"), t("forn_msg_preco_invalido", default="Informe um preço de compra válido (ex.: 10,50)."), parent=self)
            return
        try:
            garantir_estrutura_fornecedores()
            adicionar_vinculo(
                produto_id=self.produto_id,
                fornecedor_id=forn_id,
                codigo_catalogo=self.ent_cod_cat.get().strip(),
                preco_compra=preco,
                data_compra=self.ent_data.get().strip(),
            )
            self.carregar_dados()
            messagebox.showinfo(t("estoque_tit_sucesso", default="Sucesso"), t("forn_msg_vinculado_sucesso", default="Fornecedor vinculado com sucesso!"), parent=self)
        except Exception as e:
            if "UNIQUE" in str(e).upper() or "PRIMARY" in str(e).upper():
                messagebox.showwarning(t("forn_tit_vincular", default="Vincular"), t("forn_msg_ja_vinculado", default="Este fornecedor já está vinculado ao produto."), parent=self)
            else:
                messagebox.showerror(t("estoque_tit_erro", default="Erro"), t("forn_msg_erro_vincular", default="Erro ao vincular: {erro}").format(erro=e), parent=self)

    def _desvincular(self):
        sel = self.tabela.selection()
        if not sel:
            messagebox.showwarning(t("forn_btn_desvincular", default="Desvincular"), t("forn_msg_selecione_fornecedor_tabela", default="Selecione um fornecedor na tabela."), parent=self)
            return
        forn_id = int(self.tabela.item(sel[0], "values")[0])
        razao = self.tabela.item(sel[0], "values")[2]
        if messagebox.askyesno(t("estoque_tit_confirmar", default="Confirmar"), t("forn_msg_desvincular_confirmar", default="Desvincular \"{razao}\" deste produto?").format(razao=razao), parent=self):
            try:
                remover_vinculo(self.produto_id, forn_id)
                self.carregar_dados()
            except Exception as e:
                messagebox.showerror(t("estoque_tit_erro", default="Erro"), t("forn_msg_erro_generico", default="Erro: {erro}").format(erro=e), parent=self)

    def _marcar_preferencial(self):
        sel = self.tabela.selection()
        if not sel:
            messagebox.showwarning(t("forn_tit_preferencial", default="Preferencial"), t("forn_msg_preferencial_selecione", default="Selecione um fornecedor na tabela para marcar como preferencial."), parent=self)
            return
        forn_id = int(self.tabela.item(sel[0], "values")[0])
        razao = self.tabela.item(sel[0], "values")[2]
        try:
            definir_preferencial(self.produto_id, forn_id)
            self.carregar_dados()
            messagebox.showinfo(t("estoque_tit_sucesso", default="Sucesso"), t("forn_msg_preferencial_definido", default="\"{razao}\" definido como fornecedor preferencial!").format(razao=razao), parent=self)
        except Exception as e:
            messagebox.showerror(t("estoque_tit_erro", default="Erro"), t("forn_msg_erro_generico", default="Erro: {erro}").format(erro=e), parent=self)
