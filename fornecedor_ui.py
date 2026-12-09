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

logger = get_logger()


# ---------------------------------------------------------------------------
#  Tela principal — Gestão de Fornecedores
# ---------------------------------------------------------------------------

class FrmFornecedores(ctk.CTkToplevel):
    """Janela dedicada de cadastro e consulta de fornecedores."""

    def __init__(self, master):
        super().__init__(master)
        self.role = getattr(master, "role", "VENDEDOR")
        self.eh_admin = (self.role == "ADMIN")
        self.title("Gestão de Fornecedores")
        self.geometry("1100x650")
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
            self, text="Gestão de Fornecedores",
            font=("Arial", 22, "bold"),
        ).pack(pady=(15, 5))

        # --- Barra de busca e botões ---
        f_busca = ctk.CTkFrame(self)
        f_busca.pack(pady=(0, 8), padx=20, fill="x")

        self.ent_busca = ctk.CTkEntry(
            f_busca, placeholder_text="Buscar por razão social, fantasia ou CNPJ/CPF…",
            width=300,
        )
        self.ent_busca.pack(side="left", padx=(8, 4), pady=7)
        self.ent_busca.bind("<Return>", lambda _e: self.carregar_dados())

        ctk.CTkButton(f_busca, text="🔍", fg_color="#2980b9", width=38,
                       command=self.carregar_dados).pack(side="left", padx=(0, 12), pady=7)

        ctk.CTkButton(f_busca, text="Novo", fg_color="#27ae60", width=90,
                       command=self._limpar_formulario).pack(side="left", padx=4, pady=7)
        ctk.CTkButton(f_busca, text="Salvar", fg_color="green", width=90,
                       command=self.salvar_fornecedor).pack(side="left", padx=4, pady=7)
        ctk.CTkButton(f_busca, text="Editar", fg_color="#2980b9", width=90,
                       command=self.editar_fornecedor).pack(side="left", padx=4, pady=7)
        ctk.CTkButton(f_busca, text="Inativar", fg_color="#e74c3c", width=90,
                       command=self.inativar_fornecedor_selecionado).pack(side="left", padx=4, pady=7)
        ctk.CTkButton(f_busca, text="Produtos", fg_color="#8e44ad", width=90,
                       command=self._ver_produtos_fornecedor).pack(side="left", padx=4, pady=7)

        # --- Formulário ---
        f_form = ctk.CTkFrame(self)
        f_form.pack(pady=(0, 8), padx=20, fill="x")

        # Linha 1
        self.ent_razao = ctk.CTkEntry(f_form, placeholder_text="Razão Social *", width=350)
        self.ent_razao.grid(row=0, column=0, padx=5, pady=4, sticky="ew")
        self.ent_fantasia = ctk.CTkEntry(f_form, placeholder_text="Nome Fantasia", width=250)
        self.ent_fantasia.grid(row=0, column=1, padx=5, pady=4, sticky="ew")
        self.ent_cnpj = ctk.CTkEntry(f_form, placeholder_text="CNPJ ou CPF", width=170)
        self.ent_cnpj.grid(row=0, column=2, padx=5, pady=4, sticky="ew")

        # Linha 2
        self.ent_contato = ctk.CTkEntry(f_form, placeholder_text="Nome do Contato", width=200)
        self.ent_contato.grid(row=1, column=0, padx=5, pady=4, sticky="ew")
        self.ent_telefone = ctk.CTkEntry(f_form, placeholder_text="Telefone", width=150)
        self.ent_telefone.grid(row=1, column=1, padx=5, pady=4, sticky="ew")
        self.ent_whatsapp = ctk.CTkEntry(f_form, placeholder_text="WhatsApp", width=150)
        self.ent_whatsapp.grid(row=1, column=2, padx=5, pady=4, sticky="ew")

        # Linha 3
        self.ent_email = ctk.CTkEntry(f_form, placeholder_text="E-mail", width=250)
        self.ent_email.grid(row=2, column=0, padx=5, pady=4, sticky="ew")
        self.ent_endereco = ctk.CTkEntry(f_form, placeholder_text="Endereço", width=350)
        self.ent_endereco.grid(row=2, column=1, columnspan=2, padx=5, pady=4, sticky="ew")

        # Linha 4
        self.ent_obs = ctk.CTkEntry(f_form, placeholder_text="Observações", width=500)
        self.ent_obs.grid(row=3, column=0, columnspan=2, padx=5, pady=4, sticky="ew")
        self.var_situacao = ctk.StringVar(value="ativo")
        self.opt_situacao = ctk.CTkOptionMenu(
            f_form, values=["ativo", "inativo"], variable=self.var_situacao, width=120,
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
            "id": "ID", "razao_social": "Razão Social", "nome_fantasia": "Fantasia",
            "cnpj_cpf": "CNPJ/CPF", "contato": "Contato", "telefone": "Telefone",
            "whatsapp": "WhatsApp", "email": "E-mail", "situacao": "Situação",
        }
        widths = {
            "id": 40, "razao_social": 220, "nome_fantasia": 160, "cnpj_cpf": 140,
            "contato": 130, "telefone": 110, "whatsapp": 110, "email": 170, "situacao": 70,
        }
        for col in colunas:
            self.tabela.heading(col, text=headings[col])
            self.tabela.column(col, width=widths.get(col, 100))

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
        self.var_situacao.set("ativo")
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
            "situacao": self.var_situacao.get(),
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
                self.tabela.insert("", "end", values=(
                    f["id"], f.get("razao_social", ""), f.get("nome_fantasia", ""),
                    formatar_cnpj_cpf(f.get("cnpj_cpf", "") or ""),
                    f.get("contato", ""), f.get("telefone", ""),
                    f.get("whatsapp", ""), f.get("email", ""),
                    f.get("situacao", ""),
                ))
        except Exception as e:
            logger.exception("Erro ao carregar fornecedores: %s", e)

    def salvar_fornecedor(self):
        dados = self._coletar_dados_formulario()
        ok, msg = validar_dados_fornecedor(dados)
        if not ok:
            messagebox.showwarning("Validação", msg, parent=self)
            return
        try:
            garantir_estrutura_fornecedores()
            if self._fornecedor_em_edicao is not None:
                atualizar_fornecedor(self._fornecedor_em_edicao, dados)
                messagebox.showinfo("Sucesso", "Fornecedor atualizado com sucesso!", parent=self)
            else:
                criar_fornecedor(dados)
                messagebox.showinfo("Sucesso", "Fornecedor cadastrado com sucesso!", parent=self)
            self._limpar_formulario()
            self.carregar_dados()
        except Exception as e:
            messagebox.showerror("Erro", f"Erro ao salvar fornecedor: {e}", parent=self)

    def editar_fornecedor(self):
        sel = self.tabela.selection()
        if not sel:
            messagebox.showwarning("Editar", "Selecione um fornecedor na lista.", parent=self)
            return
        forn_id = self.tabela.item(sel[0], "values")[0]
        try:
            dados = obter_fornecedor(int(forn_id))
            if not dados:
                messagebox.showwarning("Editar", "Fornecedor não encontrado.", parent=self)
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
            self.var_situacao.set(dados.get("situacao", "ativo"))
        except Exception as e:
            messagebox.showerror("Erro", f"Erro ao carregar fornecedor: {e}", parent=self)

    def inativar_fornecedor_selecionado(self):
        sel = self.tabela.selection()
        if not sel:
            messagebox.showwarning("Inativar", "Selecione um fornecedor.", parent=self)
            return
        forn_id = self.tabela.item(sel[0], "values")[0]
        if messagebox.askyesno("Confirmar", "Deseja inativar este fornecedor?", parent=self):
            try:
                inativar_fornecedor(int(forn_id))
                self.carregar_dados()
                messagebox.showinfo("Sucesso", "Fornecedor inativado.", parent=self)
            except Exception as e:
                messagebox.showerror("Erro", f"Erro: {e}", parent=self)

    def _ver_produtos_fornecedor(self):
        sel = self.tabela.selection()
        if not sel:
            messagebox.showwarning("Produtos", "Selecione um fornecedor.", parent=self)
            return
        forn_id = int(self.tabela.item(sel[0], "values")[0])
        razao = self.tabela.item(sel[0], "values")[1]
        try:
            produtos = obter_produtos_do_fornecedor(forn_id)
            if not produtos:
                messagebox.showinfo("Produtos", f"Nenhum produto vinculado a \"{razao}\".", parent=self)
                return
            if self.eh_admin:
                linhas = [f"{'Nome':<30} {'Custo':>10} {'Venda':>10} {'Cód.Cat.':<15} {'Pref.'}"]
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
                linhas = [f"{'Nome':<30} {'Venda':>10} {'Cód.Cat.':<15} {'Pref.'}"]
                linhas.append("-" * 70)
                for p in produtos:
                    pref = "★" if p.get("preferencial") else ""
                    linhas.append(
                        f"{str(p.get('nome',''))[:30]:<30} "
                        f"{p.get('preco_venda',0):>10.2f} "
                        f"{str(p.get('codigo_catalogo',''))[:15]:<15} {pref}"
                    )
            messagebox.showinfo(f"Produtos de {razao}", "\n".join(linhas), parent=self)
        except Exception as e:
            messagebox.showerror("Erro", f"Erro: {e}", parent=self)


# ---------------------------------------------------------------------------
#  Tela de vínculos fornecedores ↔ produto (aberta a partir de FrmProdutos)
# ---------------------------------------------------------------------------

class FrmFornecedoresProduto(ctk.CTkToplevel):
    """Gerencia os fornecedores vinculados a um produto específico."""

    def __init__(self, master, produto_id: int, produto_nome: str = "", role: str = "VENDEDOR"):
        super().__init__(master)
        self.produto_id = produto_id
        self.produto_nome = produto_nome or f"Produto #{produto_id}"
        self.role = (role or "VENDEDOR").upper()
        self.eh_admin = (self.role == "ADMIN")
        self.title(f"Fornecedores — {self.produto_nome}")
        self.geometry("920x540")
        self.resizable(True, True)

        self.update_idletasks()
        x = (self.winfo_screenwidth() // 2) - 460
        y = (self.winfo_screenheight() // 2) - 270
        self.geometry(f"+{x}+{y}")

        self.lift()
        self.focus_force()
        self.grab_set()

        ctk.CTkLabel(
            self, text=f"Fornecedores vinculados: {self.produto_nome}",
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
            "forn_id": "ID", "preferencial": "Pref.", "razao_social": "Razão Social",
            "cnpj_cpf": "CNPJ/CPF", "codigo_catalogo": "Cód. Catálogo",
            "data_compra": "Data Compra",
        }
        if self.eh_admin:
            headings["preco_compra"] = "Preço Compra"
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
        ctk.CTkLabel(f_vinc, text="Selecionar Fornecedor:").grid(row=0, column=0, padx=5, pady=5, sticky="w")
        self.combo_fornecedor = ttk.Combobox(f_vinc, width=42, state="readonly")
        self.combo_fornecedor.grid(row=0, column=1, columnspan=2, padx=5, pady=5, sticky="w")
        self._mapa_fornecedores = {}
        self._carregar_lista_combo_fornecedores()

        ctk.CTkButton(f_vinc, text="➕ Novo Fornecedor", fg_color="#27ae60", width=140,
                       command=self._cadastrar_novo_fornecedor_e_vincular).grid(row=0, column=3, padx=5, pady=5)

        # Linha 2: Detalhes do vínculo comercial interno
        ctk.CTkLabel(f_vinc, text="Cód. Catálogo:").grid(row=1, column=0, padx=5, pady=5, sticky="w")
        self.ent_cod_cat = ctk.CTkEntry(f_vinc, width=140, placeholder_text="Ex: ROL-95ZZ")
        self.ent_cod_cat.grid(row=1, column=1, padx=5, pady=5, sticky="w")

        ctk.CTkLabel(f_vinc, text="Último Preço Compra:").grid(row=1, column=2, padx=5, pady=5, sticky="e")
        self.ent_preco = ctk.CTkEntry(f_vinc, width=90, placeholder_text="R$ 0,00")
        self.ent_preco.grid(row=1, column=3, padx=5, pady=5, sticky="w")

        ctk.CTkLabel(f_vinc, text="Data Compra:").grid(row=1, column=4, padx=5, pady=5, sticky="e")
        self.ent_data = ctk.CTkEntry(f_vinc, width=100)
        self.ent_data.grid(row=1, column=5, padx=5, pady=5, sticky="w")
        self.ent_data.insert(0, datetime.now().strftime("%d/%m/%Y"))

        # --- Botões de Ação ---
        f_btns = ctk.CTkFrame(self)
        f_btns.pack(pady=(0, 12), padx=14, fill="x")

        ctk.CTkButton(f_btns, text="Vincular Selecionado", fg_color="#2980b9", width=150,
                       command=self._vincular).pack(side="left", padx=4)
        ctk.CTkButton(f_btns, text="Definir Preferencial ★", fg_color="#f39c12", width=160,
                       command=self._marcar_preferencial).pack(side="left", padx=4)
        ctk.CTkButton(f_btns, text="Desvincular", fg_color="#e74c3c", width=110,
                       command=self._desvincular).pack(side="left", padx=4)
        ctk.CTkButton(f_btns, text="Gestão Geral Fornecedores", fg_color="#8e44ad", width=170,
                       command=self._abrir_gestao_geral).pack(side="left", padx=4)
        ctk.CTkButton(f_btns, text="Fechar", fg_color="#7f8c8d", width=80,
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

    def _cadastrar_novo_fornecedor_e_vincular(self):
        """Abre modal rápida para cadastrar um novo fornecedor e vincular diretamente a este produto."""
        dialog = ctk.CTkToplevel(self)
        dialog.title("Novo Fornecedor para Vínculo Imediato")
        dialog.geometry("520x460")
        dialog.resizable(False, False)
        dialog.lift()
        dialog.focus_force()
        dialog.grab_set()

        ctk.CTkLabel(dialog, text="Cadastrar Fornecedor e Vincular", font=("Arial", 16, "bold")).pack(pady=10)

        f_inputs = ctk.CTkFrame(dialog)
        f_inputs.pack(fill="both", expand=True, padx=15, pady=5)

        ctk.CTkLabel(f_inputs, text="Razão Social *:").grid(row=0, column=0, sticky="w", padx=5, pady=4)
        ent_razao = ctk.CTkEntry(f_inputs, width=320)
        ent_razao.grid(row=0, column=1, padx=5, pady=4)

        ctk.CTkLabel(f_inputs, text="Nome Fantasia:").grid(row=1, column=0, sticky="w", padx=5, pady=4)
        ent_fantasia = ctk.CTkEntry(f_inputs, width=320)
        ent_fantasia.grid(row=1, column=1, padx=5, pady=4)

        ctk.CTkLabel(f_inputs, text="CNPJ ou CPF:").grid(row=2, column=0, sticky="w", padx=5, pady=4)
        ent_cnpj = ctk.CTkEntry(f_inputs, width=320)
        ent_cnpj.grid(row=2, column=1, padx=5, pady=4)

        ctk.CTkLabel(f_inputs, text="Contato:").grid(row=3, column=0, sticky="w", padx=5, pady=4)
        ent_contato = ctk.CTkEntry(f_inputs, width=320)
        ent_contato.grid(row=3, column=1, padx=5, pady=4)

        ctk.CTkLabel(f_inputs, text="Telefone/WhatsApp:").grid(row=4, column=0, sticky="w", padx=5, pady=4)
        ent_tel = ctk.CTkEntry(f_inputs, width=320)
        ent_tel.grid(row=4, column=1, padx=5, pady=4)

        ctk.CTkLabel(f_inputs, text="E-mail:").grid(row=5, column=0, sticky="w", padx=5, pady=4)
        ent_email = ctk.CTkEntry(f_inputs, width=320)
        ent_email.grid(row=5, column=1, padx=5, pady=4)

        def salvar_e_vincular():
            dados = {
                "razao_social": ent_razao.get().strip(),
                "nome_fantasia": ent_fantasia.get().strip(),
                "cnpj_cpf": ent_cnpj.get().strip(),
                "contato": ent_contato.get().strip(),
                "telefone": ent_tel.get().strip(),
                "whatsapp": ent_tel.get().strip(),
                "email": ent_email.get().strip(),
                "situacao": "ativo",
            }
            ok, msg = validar_dados_fornecedor(dados)
            if not ok:
                messagebox.showwarning("Validação", msg, parent=dialog)
                return
            try:
                novo_id = criar_fornecedor(dados)
                if self.eh_admin:
                    preco_txt = self.ent_preco.get().replace(",", ".").strip()
                    preco = float(preco_txt) if preco_txt else 0.0
                else:
                    preco = 0.0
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
                messagebox.showinfo("Sucesso", "Fornecedor cadastrado e vinculado com sucesso!", parent=self)
            except Exception as exc:
                messagebox.showerror("Erro", f"Erro ao cadastrar e vincular: {exc}", parent=dialog)

        f_botoes = ctk.CTkFrame(dialog, fg_color="transparent")
        f_botoes.pack(fill="x", padx=15, pady=10)
        ctk.CTkButton(f_botoes, text="Salvar e Vincular", fg_color="#27ae60", width=160, command=salvar_e_vincular).pack(side="left", padx=5)
        ctk.CTkButton(f_botoes, text="Cancelar", fg_color="#7f8c8d", width=100, command=dialog.destroy).pack(side="right", padx=5)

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
                pref = "★ SIM" if f.get("preferencial") else ""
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
            messagebox.showwarning("Vincular", "Selecione um fornecedor na lista.", parent=self)
            return

        forn_id = self._mapa_fornecedores[selecionado]
        if self.eh_admin:
            preco_txt = self.ent_preco.get().replace(",", ".").strip()
            preco = float(preco_txt) if preco_txt else 0.0
        else:
            preco = 0.0
        try:
            adicionar_vinculo(
                produto_id=self.produto_id,
                fornecedor_id=forn_id,
                codigo_catalogo=self.ent_cod_cat.get().strip(),
                preco_compra=preco,
                data_compra=self.ent_data.get().strip(),
            )
            self.carregar_dados()
            messagebox.showinfo("Sucesso", "Fornecedor vinculado com sucesso!", parent=self)
        except Exception as e:
            if "UNIQUE" in str(e).upper() or "PRIMARY" in str(e).upper():
                messagebox.showwarning("Vincular", "Este fornecedor já está vinculado ao produto.", parent=self)
            else:
                messagebox.showerror("Erro", f"Erro ao vincular: {e}", parent=self)

    def _desvincular(self):
        sel = self.tabela.selection()
        if not sel:
            messagebox.showwarning("Desvincular", "Selecione um fornecedor na tabela.", parent=self)
            return
        forn_id = int(self.tabela.item(sel[0], "values")[0])
        razao = self.tabela.item(sel[0], "values")[2]
        if messagebox.askyesno("Confirmar", f"Desvincular \"{razao}\" deste produto?", parent=self):
            try:
                remover_vinculo(self.produto_id, forn_id)
                self.carregar_dados()
            except Exception as e:
                messagebox.showerror("Erro", f"Erro: {e}", parent=self)

    def _marcar_preferencial(self):
        sel = self.tabela.selection()
        if not sel:
            messagebox.showwarning("Preferencial", "Selecione um fornecedor na tabela para marcar como preferencial.", parent=self)
            return
        forn_id = int(self.tabela.item(sel[0], "values")[0])
        razao = self.tabela.item(sel[0], "values")[2]
        try:
            definir_preferencial(self.produto_id, forn_id)
            self.carregar_dados()
            messagebox.showinfo("Sucesso", f"\"{razao}\" definido como fornecedor preferencial!", parent=self)
        except Exception as e:
            messagebox.showerror("Erro", f"Erro: {e}", parent=self)
