# -*- coding: utf-8 -*-
# -*- coding: utf-8 -*-
import customtkinter as ctk
import sqlite3
import json
import os
import requests
import threading
import webbrowser
from tkinter import messagebox, ttk
from datetime import datetime
from version_info import VERSION
from config import CAMINHO_BANCO, inicializar_banco, get_db_connection, get_logger
from core.i18n import t

logger = get_logger(__name__)
inicializar_banco()


def buscar_clientes(termo: str) -> list[dict]:
    """Busca clientes por nome, telefone ou CPF/CNPJ (normalizado). Retorna lista de dicionarios."""
    if not termo or not termo.strip():
        return []
    termo = termo.strip()
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("PRAGMA table_info(clientes)")
            cols = {str(row[1] or "").lower() for row in cursor.fetchall()}
            select_cols = ["id", "nome", "telefone", "email", "cpf_cnpj", "cpf_cnpj_normalizado",
                           "cep", "rua", "numero", "bairro", "cidade", "estado", "data_cadastro"]
            available = [c for c in select_cols if c in cols]
            if not available:
                available = ["*"]
            where_parts = []
            params = []
            if "nome" in cols:
                where_parts.append("UPPER(nome) LIKE UPPER(?)")
                params.append(f"%{termo}%")
            if "telefone" in cols:
                where_parts.append("telefone LIKE ?")
                params.append(f"%{termo}%")
            digitos = "".join(ch for ch in termo if ch.isdigit())
            if digitos and "cpf_cnpj_normalizado" in cols:
                where_parts.append("cpf_cnpj_normalizado = ?")
                params.append(digitos)
            elif digitos and "cpf_cnpj" in cols:
                where_parts.append("cpf_cnpj LIKE ?")
                params.append(f"%{digitos}%")
            where_sql = " OR ".join(where_parts) if where_parts else "1=1"
            cursor.execute(
                f"SELECT {', '.join(available)} FROM clientes WHERE {where_sql} ORDER BY nome LIMIT 50",
                params,
            )
            colunas = [d[0] for d in cursor.description]
            return [dict(zip(colunas, row)) for row in cursor.fetchall()]
    except Exception:
        logger.exception("Falha ao buscar clientes com termo: %s", termo)
        return []


def carregar_cliente_para_selecao(cliente_id: int) -> dict | None:
    """Carrega um cliente pelo ID para preenchimento de formulário de PDV/logística."""
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("PRAGMA table_info(clientes)")
            cols = {str(row[1] or "").lower() for row in cursor.fetchall()}
            select_cols = ["id", "nome", "telefone", "email", "cpf_cnpj", "cpf_cnpj_normalizado",
                           "cep", "rua", "numero", "bairro", "cidade", "estado", "data_cadastro"]
            available = [c for c in select_cols if c in cols]
            cursor.execute(
                f"SELECT {', '.join(available)} FROM clientes WHERE id = ?",
                (int(cliente_id),),
            )
            row = cursor.fetchone()
            if not row:
                return None
            colunas = [d[0] for d in cursor.description]
            return dict(zip(colunas, row))
    except Exception:
        logger.exception("Falha ao carregar cliente id=%s", cliente_id)
        return None


def _payload_retorno_ao_salvar(dados: dict, retornar_cliente_completo: bool):
    """Contrato do callback ``ao_salvar`` de FrmClientes.

    Apenas fluxos que pedem o registro completo (PDV/logistica, via
    ``retornar_cliente_completo=True``) recebem o dicionario. Telas de
    cadastro/OS recebem somente o nome, nunca a representacao do dict.
    """
    if retornar_cliente_completo:
        return dados
    return str((dados or {}).get("nome") or "")


class FrmClientes(ctk.CTkToplevel):
    def __init__(self, master, nome_inicial="", ao_salvar=None, cliente_id=None, dados_cliente=None, retornar_cliente_completo=False):
        super().__init__(master)
        self.ao_salvar = ao_salvar
        self.cliente_id = cliente_id
        self.retornar_cliente_completo = retornar_cliente_completo
        self.title(f"{t('titulo_ficha_cadastro')} v{VERSION}")
        self.geometry("860x860")
        self.minsize(840, 820)
        self._aplicar_maximizacao()
        self.after(120, self._aplicar_maximizacao)

        self.lift()
        self.focus_force()
        self.grab_set()
        self.configure(fg_color="#161b22")

        self.scroll = ctk.CTkScrollableFrame(self, fg_color="#161b22")
        self.scroll.pack(pady=10, padx=10, fill="both", expand=True)

        self.f_header = ctk.CTkFrame(self.scroll, fg_color="#1f2a38", corner_radius=20)
        self.f_header.pack(pady=15, padx=20, fill="x")
        ctk.CTkLabel(self.f_header, text=f"🎣 {t('titulo_cadastro_pescador')}", font=("Arial", 24, "bold"), text_color="orange").pack(side="left", padx=20, pady=20)
        ctk.CTkButton(self.f_header, text=f"🗂️ {t('btn_ver_lista_historico')}", fg_color="#2980b9", width=180,
                      command=self.abrir_lista_completa).pack(side="right", padx=20, pady=20)

        self.f_dados = ctk.CTkFrame(self.scroll, fg_color="#1f2a38", corner_radius=20)
        self.f_dados.pack(pady=10, padx=20, fill="x")
        self.f_dados.grid_columnconfigure(0, weight=1)
        self.f_dados.grid_columnconfigure(1, weight=1)

        self.txt_nome = self.criar_campo(t('label_nome_completo'), 0, 0)
        self.txt_fone = self.criar_campo(t('label_telefone_whatsapp'), 1, 0)
        self.txt_email = self.criar_campo(t('label_email'), 2, 0)

        # Campo de CEP com busca automática ao perder o foco
        lbl_cep = ctk.CTkLabel(self.f_dados, text=t('label_cep'), font=("Arial", 12, "bold"), text_color="#ecf0f1")
        lbl_cep.grid(row=6, column=0, padx=20, pady=(20, 5), sticky="w")
        self.txt_cep = ctk.CTkEntry(self.f_dados, width=200)
        self.txt_cep.grid(row=7, column=0, padx=20, pady=(0, 10), sticky="ew")
        self.txt_cep.bind("<FocusOut>", self.buscar_cep)

        # CPF/CNPJ separado do CEP e tratado como identificador único de cliente.
        lbl_cpf = ctk.CTkLabel(self.f_dados, text=t('label_cpf_cnpj'), font=("Arial", 12, "bold"), text_color="#ecf0f1")
        lbl_cpf.grid(row=8, column=0, padx=20, pady=(4, 5), sticky="w")
        self.txt_cpf_cnpj = ctk.CTkEntry(self.f_dados, width=320)
        self.txt_cpf_cnpj.grid(row=9, column=0, padx=20, pady=(0, 10), sticky="ew")

        self.txt_rua = self.criar_campo(t('label_logradouro'), 0, 1)
        self.txt_num = self.criar_campo(t('label_numero'), 1, 1)
        self.txt_bairro = self.criar_campo(t('label_bairro'), 2, 1)
        self.txt_cidade = self.criar_campo(t('label_cidade'), 3, 1)
        self.txt_estado = self.criar_campo(t('label_estado'), 4, 1)

        if nome_inicial:
            self.txt_nome.insert(0, nome_inicial.upper())
            self.txt_fone.focus_set()

        if dados_cliente:
            self._preencher_dados_cliente(dados_cliente)

        botoes_frame = ctk.CTkFrame(self.scroll, fg_color="#1f2a38")
        botoes_frame.pack(pady=20, padx=20, fill="x")
        texto_salvar = f"💾 {t('btn_atualizar_cadastro')}" if self.cliente_id else f"💾 {t('btn_salvar_cadastro')}"
        ctk.CTkButton(botoes_frame, text=texto_salvar, fg_color="#27ae60", height=50, font=("Arial", 18, "bold"), command=self.salvar_cliente).pack(side="left", expand=True, fill="x", padx=(0,10))
        ctk.CTkButton(botoes_frame, text=f"🧹 {t('btn_limpar').upper()}", fg_color="#7f8c8d", height=50, font=("Arial", 18, "bold"), command=self.limpar_campos).pack(side="left", expand=True, fill="x", padx=(10,0))

        # --- HISTÓRICO DE SERVIÇOS / ÚLTIMAS O.S. ---
        self._adicionar_secao_historico_servicos()

    def _adicionar_secao_historico_servicos(self):
        """Adiciona seção compacta de histórico de serviços do cliente."""
        f_hist = ctk.CTkFrame(self.scroll, fg_color="#1f2a38", corner_radius=12)
        f_hist.pack(pady=(10, 20), padx=20, fill="x")
        f_hist.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            f_hist,
            text="📋 Histórico de serviços / Últimas O.S.",
            font=("Arial", 14, "bold"),
            text_color="orange"
        ).grid(row=0, column=0, padx=15, pady=(12, 8), sticky="w")

        # Treeview compacto para histórico
        colunas = ("os_id", "data_conclusao", "status")
        self.tree_historico = ttk.Treeview(
            f_hist,
            columns=colunas,
            show="headings",
            height=6
        )
        self.tree_historico.heading("os_id", text="O.S.")
        self.tree_historico.heading("data_conclusao", text="Data conclusão")
        self.tree_historico.heading("status", text="Status")
        
        self.tree_historico.column("os_id", width=80, anchor="center")
        self.tree_historico.column("data_conclusao", width=150, anchor="center")
        self.tree_historico.column("status", width=150, anchor="center")
        
        self.tree_historico.grid(row=1, column=0, padx=15, pady=(0, 12), sticky="ew")
        self.tree_historico.bind("<Double-1>", self._abrir_detalhes_os_do_historico)

        # Scrollbar
        scroll_hist = ttk.Scrollbar(f_hist, orient="vertical", command=self.tree_historico.yview)
        self.tree_historico.configure(yscroll=scroll_hist.set)
        scroll_hist.grid(row=1, column=1, pady=(0, 12), sticky="ns")

        # Carregar histórico se cliente já existe
        if self.cliente_id:
            self._carregar_historico_servicos()

    def _carregar_historico_servicos(self):
        """Carrega o histórico de serviços do cliente na treeview."""
        for item in self.tree_historico.get_children():
            self.tree_historico.delete(item)
        
        if not self.cliente_id:
            return
            
        try:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                # Buscar O.S. do cliente sem limitação arbitrária de registros
                cursor.execute(
                    """
                    SELECT id, data_finalizacao, status, status_entrega
                    FROM orcamentos_aguardo
                    WHERE UPPER(cliente) = (
                        SELECT UPPER(nome) FROM clientes WHERE id = ?
                    )
                    ORDER BY id DESC
                    """,
                    (self.cliente_id,)
                )
                rows = cursor.fetchall()
                
                for row in rows:
                    os_id, data_finalizacao, status, status_entrega = row
                    # Usar data_finalizacao ou data como fallback
                    data_exibicao = data_finalizacao or "—"
                    status_exibicao = status or "—"
                    if status_entrega and status_entrega.strip():
                        status_exibicao += f" / {status_entrega}"
                    
                    self.tree_historico.insert("", "end", values=(os_id, data_exibicao, status_exibicao))
        except Exception as e:
            logger.exception("Erro ao carregar histórico de serviços: %s", e)

    def _abrir_detalhes_os_do_historico(self, event=None):
        """Abre tela de detalhes da O.S. selecionada no histórico."""
        selecao = self.tree_historico.selection()
        if not selecao:
            return
        valores = self.tree_historico.item(selecao[0], "values")
        if not valores:
            return
        os_id = int(valores[0])
        _abrir_janela_detalhes_os(self, os_id)

    def _abrir_tela_detalhes_os(self, os_id: int):
        """Abre janela independente com todos os detalhes da O.S. (delegado para função compartilhada)."""
        _abrir_janela_detalhes_os(self, os_id)

    def limpar_campos(self):
        for campo in [
            self.txt_nome, self.txt_fone, self.txt_email, self.txt_cep, self.txt_cpf_cnpj,
            self.txt_rua, self.txt_num, self.txt_bairro, self.txt_cidade, self.txt_estado
        ]:
            campo.delete(0, 'end')
        self.txt_nome.focus_set()

    def _normalizar_cpf_cnpj(self, valor: str) -> str:
        bruto = str(valor or "").strip()
        return "".join(ch for ch in bruto.upper() if ch.isalnum())

    def _garantir_schema_identificador(self):
        try:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("PRAGMA table_info(clientes)")
                cols = {str(row[1] or "").lower() for row in cursor.fetchall()}
                if "cpf_cnpj_normalizado" not in cols:
                    cursor.execute("ALTER TABLE clientes ADD COLUMN cpf_cnpj_normalizado TEXT")
                cursor.execute(
                    """
                    CREATE UNIQUE INDEX IF NOT EXISTS idx_clientes_cpf_cnpj_unico
                    ON clientes(cpf_cnpj_normalizado)
                    WHERE cpf_cnpj_normalizado IS NOT NULL AND cpf_cnpj_normalizado <> ''
                    """
                )
                conn.commit()
        except Exception:
            pass

    def criar_campo(self, label, linha, coluna):
        lbl = ctk.CTkLabel(self.f_dados, text=label, font=("Arial", 12, "bold"), text_color="#ecf0f1")
        lbl.grid(row=linha*2, column=coluna, padx=20, pady=(20, 5), sticky="w")
        ent = ctk.CTkEntry(self.f_dados, width=320)
        ent.grid(row=linha*2 + 1, column=coluna, padx=20, pady=(0, 10), sticky="ew")
        return ent

    def _preencher_dados_cliente(self, dados_cliente):
        _id = dados_cliente[0] if len(dados_cliente) > 0 else None
        nome = dados_cliente[1] if len(dados_cliente) > 1 else ""
        telefone = dados_cliente[2] if len(dados_cliente) > 2 else ""
        email = dados_cliente[3] if len(dados_cliente) > 3 else ""
        cpf_cnpj = dados_cliente[4] if len(dados_cliente) > 4 else ""
        cep = dados_cliente[5] if len(dados_cliente) > 5 else ""
        rua = dados_cliente[6] if len(dados_cliente) > 6 else ""
        numero = dados_cliente[7] if len(dados_cliente) > 7 else ""
        bairro = dados_cliente[8] if len(dados_cliente) > 8 else ""
        cidade = dados_cliente[9] if len(dados_cliente) > 9 else ""
        estado = dados_cliente[10] if len(dados_cliente) > 10 else ""
        self.txt_nome.delete(0, 'end'); self.txt_nome.insert(0, str(nome or "").upper())
        self.txt_fone.delete(0, 'end'); self.txt_fone.insert(0, str(telefone or ""))
        self.txt_email.delete(0, 'end'); self.txt_email.insert(0, str(email or ""))
        self.txt_cpf_cnpj.delete(0, 'end'); self.txt_cpf_cnpj.insert(0, str(cpf_cnpj or ""))
        self.txt_cep.delete(0, 'end'); self.txt_cep.insert(0, str(cep or ""))
        self.txt_rua.delete(0, 'end'); self.txt_rua.insert(0, str(rua or "").upper())
        self.txt_num.delete(0, 'end'); self.txt_num.insert(0, str(numero or ""))
        self.txt_bairro.delete(0, 'end'); self.txt_bairro.insert(0, str(bairro or "").upper())
        self.txt_cidade.delete(0, 'end'); self.txt_cidade.insert(0, str(cidade or "").upper())
        self.txt_estado.delete(0, 'end'); self.txt_estado.insert(0, str(estado or "").upper())

    def buscar_cep(self, event=None):
        import urllib.request
        import json
        cep = self.txt_cep.get().replace("-", "").replace(".", "").strip()
        if len(cep) == 8:
            def _thread_task():
                try:
                    url = f"https://viacep.com.br/ws/{cep}/json/"
                    with urllib.request.urlopen(url, timeout=5) as response:
                        data = response.read()
                        retorno = json.loads(data.decode("utf-8"))
                    if "erro" not in retorno:
                        def _atualizar_ui():
                            self.txt_rua.delete(0, 'end')
                            self.txt_rua.insert(0, retorno.get('logradouro', '').upper())
                            self.txt_bairro.delete(0, 'end')
                            self.txt_bairro.insert(0, retorno.get('bairro', '').upper())
                            self.txt_cidade.delete(0, 'end')
                            self.txt_cidade.insert(0, retorno.get('localidade', '').upper())
                            self.txt_estado.delete(0, 'end')
                            self.txt_estado.insert(0, retorno.get('uf', '').upper())
                            self.txt_num.focus_set()
                        self.after(0, _atualizar_ui)
                    else:
                        self.after(0, lambda: messagebox.showwarning(t('msg_titulo_cep'), t('msg_cep_nao_encontrado'), parent=self))
                except Exception:
                    self.after(0, lambda: messagebox.showerror(t('msg_titulo_conexao'), t('msg_falha_consultar_cep'), parent=self))
            threading.Thread(target=_thread_task, daemon=True).start()

    def salvar_cliente(self):
        nome = self.txt_nome.get().upper().strip() or "CLIENTE NÃO INFORMADO"
        telefone = self.txt_fone.get().strip()
        cpf_cnpj_bruto = self.txt_cpf_cnpj.get().strip()
        cpf_cnpj_norm = self._normalizar_cpf_cnpj(cpf_cnpj_bruto)

        self._garantir_schema_identificador()

        dados = {
            "nome": nome,
            "telefone": telefone,
            "email": self.txt_email.get().strip(),
            "cpf_cnpj": cpf_cnpj_bruto,
            "cpf_cnpj_normalizado": cpf_cnpj_norm,
            "cep": self.txt_cep.get().strip(),
            "rua": self.txt_rua.get().strip().upper(),
            "numero": self.txt_num.get().strip(),
            "bairro": self.txt_bairro.get().strip().upper(),
            "cidade": self.txt_cidade.get().strip().upper(),
            "estado": self.txt_estado.get().strip().upper(),
        }

        try:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                id_por_doc = None
                if cpf_cnpj_norm:
                    cursor.execute(
                        "SELECT id FROM clientes WHERE cpf_cnpj_normalizado = ? LIMIT 1",
                        (cpf_cnpj_norm,),
                    )
                    row_doc = cursor.fetchone()
                    id_por_doc = int(row_doc[0]) if row_doc and row_doc[0] is not None else None

                id_por_nome_fone = None
                if not cpf_cnpj_norm and nome and telefone:
                    cursor.execute(
                        "SELECT id FROM clientes WHERE UPPER(nome) = ? AND telefone = ? LIMIT 1",
                        (nome, telefone),
                    )
                    row_nf = cursor.fetchone()
                    id_por_nome_fone = int(row_nf[0]) if row_nf and row_nf[0] is not None else None

                if self.cliente_id and id_por_doc and id_por_doc != int(self.cliente_id):
                    messagebox.showwarning(
                        t('msg_titulo_cpf_cnpj_duplicado'),
                        t('msg_cpf_cnpj_duplicado'),
                        parent=self,
                    )
                    return

                alvo_id = int(self.cliente_id) if self.cliente_id else (id_por_doc or id_por_nome_fone)

                if alvo_id:
                    cursor.execute(
                        """
                        UPDATE clientes
                        SET nome = ?, telefone = ?, email = ?, cpf_cnpj = ?, cpf_cnpj_normalizado = ?, cep = ?, rua = ?, numero = ?, bairro = ?, cidade = ?, estado = ?
                        WHERE id = ?
                        """,
                        (
                            dados["nome"],
                            dados["telefone"],
                            dados["email"],
                            dados["cpf_cnpj"],
                            dados["cpf_cnpj_normalizado"],
                            dados["cep"],
                            dados["rua"],
                            dados["numero"],
                            dados["bairro"],
                            dados["cidade"],
                            dados["estado"],
                            alvo_id,
                        ),
                    )
                else:
                    cursor.execute(
                        """INSERT INTO clientes (nome, telefone, email, cpf_cnpj, cpf_cnpj_normalizado, cep, rua, numero, bairro, cidade, estado, data_cadastro)
                          VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            dados["nome"], dados["telefone"], dados["email"],
                            dados["cpf_cnpj"], dados["cpf_cnpj_normalizado"],
                            dados["cep"], dados["rua"], dados["numero"],
                            dados["bairro"], dados["cidade"], dados["estado"],
                            datetime.now().strftime("%Y-%m-%d"),
                        ),
                    )
                    cursor.execute("SELECT last_insert_rowid()")
                    alvo_id = int(cursor.fetchone()[0])
                conn.commit()

            dados["id"] = alvo_id
            if callable(self.ao_salvar):
                self.ao_salvar(_payload_retorno_ao_salvar(dados, self.retornar_cliente_completo))
            if alvo_id:
                messagebox.showinfo(t('msg_titulo_sucesso'), t('msg_cadastro_atualizado_sucesso'), parent=self)
            else:
                messagebox.showinfo(t('msg_titulo_sucesso'), t('msg_pescador_cadastrado_sucesso'), parent=self)
            self.destroy()
        except Exception as e:
            messagebox.showerror(t('msg_titulo_erro'), t('msg_erro_ao_salvar').format(erro=e), parent=self)

    def abrir_lista_completa(self):
        JanelaListaClientes(self.master)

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


def _itens_formatados(itens_json, simples=False):
    """Formata itens_detalhes (lista de listas/dicts) em linhas legíveis.

    Com simples=True, exibe apenas descrição (com tradução MO/M.O) e quantidade.
    Retorna [] quando não há itens válidos. Nunca devolve o JSON cru.
    """
    if not itens_json:
        return []
    try:
        itens_data = json.loads(itens_json)
    except Exception:
        return []
    if not isinstance(itens_data, list):
        return []
    linhas = []
    for item in itens_data:
        if isinstance(item, (list, tuple)) and len(item) >= 4:
            desc = str(item[0])
            qtd = str(item[1])
            valor_unit = str(item[2])
            valor_total_item = str(item[3])
            status_item = str(item[4]) if len(item) > 4 else "ATIVO"
        elif isinstance(item, dict):
            desc = str(item.get("descricao", item.get("item", "")))
            qtd = str(item.get("quantidade", item.get("qtd", 1)))
            valor_unit = str(item.get("valor_unitario", item.get("unitario", 0)))
            valor_total_item = str(item.get("valor_total", item.get("total", 0)))
            status_item = str(item.get("status", "ATIVO"))
        else:
            continue
        if not desc and not qtd:
            continue
        chave_desc = desc.strip().upper().rstrip(".")
        desc_exibicao = "Mão de Obra" if chave_desc in ("MO", "M.O") else desc
        if simples:
            linhas.append(f"{desc_exibicao}\nQuantidade: {qtd}")
            continue
        try:
            unit_fmt = float(str(valor_unit or 0).replace(",", "."))
            total_fmt = float(str(valor_total_item or 0).replace(",", "."))
        except Exception:
            unit_fmt = total_fmt = 0.0
        status_norm = str(status_item or "").strip().upper()
        if status_norm in ("REPROVADO", "REPROVADA"):
            icone = "⛔"
        elif status_norm in ("AGUARDANDO", "PENDENTE", "ABERTO"):
            icone = "🛠️"
        else:
            icone = "🔧"
        linhas.append(
            f"{icone} {desc_exibicao}\n"
            f"    Qtd: {qtd}    Unit: R$ {unit_fmt:.2f}    "
            f"Total: R$ {total_fmt:.2f}    "
            f"Status: {status_norm or 'ATIVO'}"
        )
    return linhas


def _observacoes_texto(dados_adicionais_json):
    """Interpreta dados_adicionais e devolve apenas observações legítimas.

    Nunca devolve o JSON cru. Sem observações válidas, retorna
    'Nenhuma observação registrada.'.
    """
    try:
        dados = json.loads(dados_adicionais_json or "{}")
    except Exception:
        return "Nenhuma observação registrada."
    if not isinstance(dados, dict):
        return "Nenhuma observação registrada."
    linhas = []
    equipamentos = dados.get("equipamentos", [])
    if isinstance(equipamentos, list):
        for eq in equipamentos:
            if isinstance(eq, dict) and eq.get("obs"):
                linhas.append(f"Obs: {eq['obs']}")
    for chave in ("observacoes", "observacao", "obs_geral", "notas", "obs"):
        if dados.get(chave):
            linhas.append(f"{chave}: {dados[chave]}")
    vistas = []
    for linha in linhas:
        if linha not in vistas:
            vistas.append(linha)
    return "\n".join(vistas) if vistas else "Nenhuma observação registrada."


def _mes_ano_br(bruto):
    """Converte uma data para 'mm/aaaa' (mês/ano da próxima revisão)."""
    if not bruto:
        return ""
    bruto = str(bruto).strip()
    from datetime import datetime as _dt
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M:%S"):
        try:
            _dt_obj = _dt.strptime(bruto, fmt)
            return f"{_dt_obj.month:02d}/{_dt_obj.year}"
        except Exception:
            continue
    return ""


def _manutencao_preventiva_texto(manutencao_info, mp_situacao="", registros_contato=None):
    """Texto da seção Manutenção Preventiva, reaproveitando dados/calculos existentes.

    A seção sempre é exibida; se nao ha configuracao, retorna a mensagem
    indicada. Nao altera a regra de contagem (que comeca em FINALIZADO).
    """
    registros_contato = registros_contato or []
    configurada = bool(
        manutencao_info
        and (
            manutencao_info.get("tipo_intervalo")
            or manutencao_info.get("data_hora_finalizacao")
            or manutencao_info.get("proxima_revisao")
        )
    )
    if not configurada:
        texto = "Manutenção preventiva não configurada para esta O.S."
        if registros_contato:
            texto += "\n\n" + "\n".join(f"• {reg}" for reg in registros_contato[:10])
        return texto

    linhas = ["Situação da manutenção preventiva: Configurada"]
    tipo = manutencao_info.get("tipo_intervalo") or ""
    if tipo:
        tipo_label = {
            "6_meses": "6 meses",
            "12_meses": "12 meses",
            "personalizado": "Personalizado",
        }.get(tipo, tipo)
        linhas.append(f"Intervalo configurado: {tipo_label}")
        if tipo == "personalizado" and manutencao_info.get("meses"):
            linhas.append(f"Quantidade de meses (personalizado): {manutencao_info.get('meses')}")
    if manutencao_info.get("data_hora_finalizacao"):
        linhas.append(f"Data de finalização (início da contagem): {manutencao_info['data_hora_finalizacao']}")
    if manutencao_info.get("proxima_revisao"):
        linhas.append(f"Próxima data prevista: {manutencao_info['proxima_revisao']}")
        mes_ano = _mes_ano_br(manutencao_info.get("proxima_revisao"))
        if mes_ano:
            linhas.append(f"Mês/ano da próxima revisão: {mes_ano}")
    linhas.append(f"Situação do prazo: {mp_situacao or '—'}")
    if registros_contato:
        linhas.append("Histórico de contatos e alertas:")
        for reg in registros_contato[:10]:
            linhas.append(f"• {reg}")
    return "\n".join(linhas)


def _abrir_janela_detalhes_os(parent_widget, os_id: int):
    """Abre janela independente com todos os detalhes da O.S. (compartilhada entre FrmClientes e JanelaListaClientes).

    Exibe as seções: 3.1 identificação, 3.2 equipamentos/defeitos, 3.3 aprovação/progresso,
    3.4 serviços/peças/mão de obra, 3.5 financeiro/pagamentos, 3.6 manutenção preventiva,
    3.7 entrega/retirada, 3.8 observações limpas.
    """
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, cliente, telefone_cliente_whatsapp, equipamento, defeito,
                       valor_total, sinal, saldo, status, data, data_finalizacao,
                       itens_detalhes, dados_adicionais, status_entrega, data_entrega,
                       manutencao_preventiva
                FROM orcamentos_aguardo
                WHERE id = ?
                """,
                (os_id,)
            )
            row = cursor.fetchone()
    except Exception as e:
        logger.exception("Erro ao buscar detalhes da O.S.: %s", e)
        messagebox.showerror("Erro", f"Erro ao buscar O.S.: {e}", parent=parent_widget)
        return

    if not row:
        messagebox.showwarning("O.S. não encontrada", f"O.S. {os_id} não encontrada.", parent=parent_widget)
        return

    # Extrair desconto dos dados_adicionais
    desconto_valor = 0.0
    try:
        import json
        dados_adicionais = json.loads(row[12] or "{}")
        if isinstance(dados_adicionais, dict):
            desconto_valor = float(dados_adicionais.get("desconto", 0) or 0)
    except Exception:
        pass

    # Extrair manutenção preventiva (coluna orcamentos_aguardo)
    manutencao_info = None
    try:
        if row[15]:
            mp_data = json.loads(row[15])
            if isinstance(mp_data, dict):
                manutencao = mp_data.get("manutencao", {})
                if isinstance(manutencao, dict):
                    manutencao_info = {
                        "tipo_intervalo": manutencao.get("tipo_intervalo", ""),
                        "meses": manutencao.get("meses"),
                        "data_hora_finalizacao": manutencao.get("data_hora_finalizacao", ""),
                        "proxima_revisao": manutencao.get("proxima_revisao", ""),
                    }
    except Exception:
        pass

    # Historico de eventos: aprovacao/reprovacao real (tabela historico_os)
    historico_os_rows = []
    data_aprovacao = ""
    canal_aprovacao = ""
    data_reprovacao = ""
    motivo_reprovacao = ""
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT acao, data_hora, detalhes, manutencao_preventiva
                FROM historico_os
                WHERE os_id = ?
                ORDER BY data_hora ASC, id ASC
                """,
                (os_id,)
            )
            historico_os_rows = cursor.fetchall()
    except Exception as e:
        logger.exception("Erro ao carregar historico da O.S. %s: %s", os_id, e)
        historico_os_rows = []

    for acao, data_hora, detalhes, mp_json in historico_os_rows:
        acao_norm = str(acao or "").strip().upper()
        if acao_norm == "APROVACAO":
            if not data_aprovacao:
                data_aprovacao = str(data_hora or "")
            if mp_json:
                try:
                    mp_parsed = json.loads(mp_json)
                    if isinstance(mp_parsed, dict):
                        ap = mp_parsed.get("aprovacao") or {}
                        if isinstance(ap, dict):
                            if not canal_aprovacao:
                                canal_aprovacao = str(ap.get("canal", "") or "")
                            if not data_aprovacao:
                                data_aprovacao = str(ap.get("data_hora", "") or "")
                except Exception:
                    pass
        elif acao_norm == "REPROVACAO":
            if not data_reprovacao:
                data_reprovacao = str(data_hora or "")
            if not motivo_reprovacao:
                motivo_reprovacao = str(detalhes or "")

    # Fallback: acompanhamento_orcamento tem data_aprovacao/data_reprovacao
    if not data_aprovacao or not data_reprovacao:
        try:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT data_aprovacao, data_reprovacao, situacao_ciclo FROM acompanhamento_orcamento WHERE orcamento_id = ?",
                    (os_id,)
                )
                acomp_row = cursor.fetchone()
            if acomp_row:
                if not data_aprovacao:
                    data_aprovacao = str(acomp_row[0] or "")
                if not data_reprovacao:
                    data_reprovacao = str(acomp_row[1] or "")
        except Exception:
            pass

    # Pagamentos individuais (fluxo_caixa) relacionados a esta O.S.
    pagamentos_os = []
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT data, descricao, valor, metodo_pagamento
                FROM fluxo_caixa
                WHERE UPPER(COALESCE(tipo, '')) = 'ENTRADA'
                  AND UPPER(COALESCE(categoria, '')) IN ('ORDEM DE SERVICO', 'ORDEM DE SERVIÇO')
                  AND (descricao LIKE ? OR descricao LIKE ? OR descricao LIKE ?)
                ORDER BY id ASC
                """,
                (
                    f"O.S. {int(os_id)} - %",
                    f"SINAL O.S. {int(os_id)} - %",
                    f"ENTREGA O.S. {int(os_id)} - %",
                )
            )
            pagamentos_os = cursor.fetchall()
    except Exception as e:
        logger.exception("Erro ao carregar pagamentos da O.S. %s: %s", os_id, e)
        pagamentos_os = []

    total_pago_os = sum(float(p[2] or 0) for p in pagamentos_os if float(p[2] or 0) > 0)

    # Historico de contato/alerta/notificacao da manutencao preventiva (historico_os)
    historico_mp_rows = []
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT acao, data_hora, detalhes
                FROM historico_os
                WHERE os_id = ?
                  AND UPPER(COALESCE(acao, '')) IN ('CONTATO', 'NOTIFICACAO', 'COMUNICACAO', 'PRORROGACAO', 'ALERTA')
                ORDER BY data_hora ASC, id ASC
                """,
                (os_id,)
            )
            historico_mp_rows = cursor.fetchall()
    except Exception as e:
        logger.exception("Erro ao carregar historico MP da O.S. %s: %s", os_id, e)
        historico_mp_rows = []

    # Calculo de situacao/alertas da manutencao (apenas exibicao, sem alterar regra)
    mp_situacao = ""
    mp_alerta_15 = ""
    mp_alerta_5 = ""
    try:
        if manutencao_info and manutencao_info.get("proxima_revisao"):
            from datetime import datetime as _dt
            _bruto = str(manutencao_info.get("proxima_revisao") or "").strip()
            _data_prevista = None
            for _fmt in ("%d/%m/%Y", "%Y-%m-%d", "%Y-%m-%d %H:%M:%S"):
                try:
                    _data_prevista = _dt.strptime(_bruto, _fmt)
                    break
                except Exception:
                    continue
            if _data_prevista:
                _dias_restantes = (_data_prevista - _dt.now()).days
                if _dias_restantes < 0:
                    mp_situacao = f"VENCIDA (há {-_dias_restantes} dia(s))"
                elif _dias_restantes <= 5:
                    mp_situacao = f"ALERTA 5 DIAS ({_dias_restantes} dia(s) restantes)"
                elif _dias_restantes <= 15:
                    mp_situacao = f"ALERTA 15 DIAS ({_dias_restantes} dia(s) restantes)"
                else:
                    mp_situacao = f"PRÓXIMA ({_dias_restantes} dia(s) restantes)"
    except Exception:
        pass

    # Registro de contato e mensagem preparada a partir do historico_os
    registros_contato = []
    for acao, data_hora, detalhes in historico_mp_rows:
        acao_norm = str(acao or "").strip().upper()
        if acao_norm in ("CONTATO", "PRORROGACAO"):
            registros_contato.append(f"{data_hora or '—'} | {acao_norm} | {detalhes or ''}")
        elif acao_norm in ("NOTIFICACAO", "COMUNICACAO", "ALERTA"):
            registros_contato.append(f"{data_hora or '—'} | {acao_norm} | {detalhes or ''}")

    # Criar janela de detalhes
    win = ctk.CTkToplevel(parent_widget)
    win.title(f"Detalhes da O.S. {os_id}")
    win.geometry("800x850")
    win.resizable(True, True)
    win.grab_set()
    win.focus_force()
    win.configure(fg_color="#161b22")

    scroll = ctk.CTkScrollableFrame(win, fg_color="#161b22")
    scroll.pack(fill="both", expand=True, padx=10, pady=10)
    scroll.grid_columnconfigure(0, weight=1)

    # Seção 3.1 - Identificação e Status (cabeçalho)
    f_header = ctk.CTkFrame(scroll, fg_color="#1f2a38", corner_radius=12)
    f_header.grid(row=0, column=0, sticky="ew", pady=(0, 10), padx=10)
    f_header.grid_columnconfigure(1, weight=1)

    ctk.CTkLabel(f_header, text=f"📋 O.S. {os_id}", font=("Arial", 20, "bold"), text_color="orange").grid(row=0, column=0, columnspan=2, pady=(15, 5))

    status_texto = str(row[8] or "").strip().upper()
    status_cor = "#27ae60" if status_texto == "FINALIZADO" else ("#e74c3c" if status_texto in ("REPROVADO", "REPROVADA") else "#f39c12")
    ctk.CTkLabel(f_header, text=f"Status: {status_texto}", font=("Arial", 14, "bold"), text_color=status_cor).grid(row=1, column=0, columnspan=2, pady=(0, 10))

    dados_grid = [
        ("Cliente", row[1] or "—"),
        ("Telefone/WhatsApp", row[2] or "—"),
        ("Equipamento(s)", row[3] or "—"),
        ("Defeito(s)", row[4] or "—"),
        ("Data abertura", row[9] or "—"),
        ("Data conclusão", row[10] or "—"),
        ("Status entrega", row[13] or "—"),
        ("Data entrega", row[14] or "—"),
    ]

    for i, (label, valor) in enumerate(dados_grid):
        r = 2 + i
        ctk.CTkLabel(f_header, text=f"{label}:", font=("Arial", 12, "bold"), text_color="#ecf0f1").grid(row=r, column=0, padx=15, pady=3, sticky="w")
        ctk.CTkLabel(f_header, text=str(valor), font=("Arial", 12), text_color="white", wraplength=600, justify="left").grid(row=r, column=1, padx=15, pady=3, sticky="w")

    # Seção 3.3 - Aprovação / Reprovação / Progresso (dados reais de historico_os e acompanhamento_orcamento)
    f_aprov = ctk.CTkFrame(scroll, fg_color="#1f2a38", corner_radius=12)
    f_aprov.grid(row=1, column=0, sticky="ew", pady=(0, 10), padx=10)
    f_aprov.grid_columnconfigure(1, weight=1)

    ctk.CTkLabel(f_aprov, text="✅ Aprovação, Reprovação e Progresso", font=("Arial", 14, "bold"), text_color="orange").grid(row=0, column=0, columnspan=2, pady=(10, 5), sticky="w")

    aprova_grid = [
        ("Status atual", status_texto or "—"),
        ("Situação da execução", status_texto if status_texto in ("EM ANDAMENTO", "FINALIZADO", "FINALIZADA") else ("APROVADO" if status_texto == "APROVADO" else ("REPROVADO" if status_texto in ("REPROVADO", "REPROVADA") else "—"))),
        ("Data de aprovação", data_aprovacao or "—"),
        ("Canal da aprovação", canal_aprovacao or "—"),
        ("Data de reprovação", data_reprovacao or "—"),
        ("Motivo da reprovação", motivo_reprovacao or "—"),
        ("Data de conclusão", row[10] or "—"),
        ("Situação da entrega", row[13] or "—"),
        ("Data de entrega", row[14] or "—"),
    ]

    for i, (label, valor) in enumerate(aprova_grid):
        r = 1 + i
        ctk.CTkLabel(f_aprov, text=f"{label}:", font=("Arial", 12, "bold"), text_color="#ecf0f1").grid(row=r, column=0, padx=15, pady=3, sticky="w")
        ctk.CTkLabel(f_aprov, text=str(valor), font=("Arial", 12), text_color="white", wraplength=600, justify="left").grid(row=r, column=1, padx=15, pady=3, sticky="w")

    ctk.CTkLabel(f_aprov, text="").grid(row=10, column=0, pady=5)

    # Seção 3.5 - Valores financeiros + pagamentos individuais
    f_valores = ctk.CTkFrame(scroll, fg_color="#1f2a38", corner_radius=12)
    f_valores.grid(row=2, column=0, sticky="ew", pady=(0, 10), padx=10)
    f_valores.grid_columnconfigure(1, weight=1)

    ctk.CTkLabel(f_valores, text="💰 Valores e Pagamentos", font=("Arial", 14, "bold"), text_color="orange").grid(row=0, column=0, columnspan=2, pady=(10, 5))

    valores_grid = [
        ("Valor total", f"R$ {float(row[5] or 0):.2f}"),
        ("Sinal/Entrada", f"R$ {float(row[6] or 0):.2f}"),
        ("Desconto", f"R$ {desconto_valor:.2f}"),
        ("Saldo pendente", f"R$ {float(row[7] or 0):.2f}"),
        ("Total efetivamente pago (fluxo_caixa)", f"R$ {total_pago_os:.2f}"),
    ]

    for i, (label, valor) in enumerate(valores_grid):
        r = 1 + i
        ctk.CTkLabel(f_valores, text=f"{label}:", font=("Arial", 12, "bold"), text_color="#ecf0f1").grid(row=r, column=0, padx=15, pady=3, sticky="w")
        ctk.CTkLabel(f_valores, text=valor, font=("Arial", 12, "bold"), text_color="#27ae60" if "Saldo" not in label and "Desconto" not in label else "#e74c3c").grid(row=r, column=1, padx=15, pady=3, sticky="w")

    # Pagamentos individuais registrados no fluxo_caixa
    if pagamentos_os:
        ctk.CTkLabel(f_valores, text="Pagamentos individuais:", font=("Arial", 12, "bold"), text_color="#ecf0f1").grid(row=6, column=0, columnspan=2, padx=15, pady=(12, 4), sticky="w")
        for pi, (p_data, p_desc, p_valor, p_metodo) in enumerate(pagamentos_os):
            p_txt = f"  • {p_data or '—'} | R$ {float(p_valor or 0):.2f} | {p_metodo or '—'} | {str(p_desc or '')}"
            ctk.CTkLabel(f_valores, text=p_txt, font=("Arial", 10), text_color="#ecf0f1", wraplength=700, justify="left").grid(row=7+pi, column=0, columnspan=2, padx=15, pady=1, sticky="w")
        ctk.CTkLabel(f_valores, text="").grid(row=7+len(pagamentos_os), column=0, pady=5)
    else:
        ctk.CTkLabel(f_valores, text="Nenhum pagamento individual registrado no fluxo_caixa.", font=("Arial", 11, "italic"), text_color="#f39c12").grid(row=6, column=0, columnspan=2, padx=15, pady=(12, 5))

    # Itens começam na linha 3; Manutenção Preventiva é exibida depois das observações.
    itens_start_row = 3

    # Seção 3.4 - Itens / Serviços / Peças / Mão de obra
    f_itens = ctk.CTkFrame(scroll, fg_color="#1f2a38", corner_radius=12)
    f_itens.grid(row=itens_start_row, column=0, sticky="ew", pady=(0, 10), padx=10)
    f_itens.grid_columnconfigure(0, weight=1)

    ctk.CTkLabel(f_itens, text="🛠️ Serviços, peças e mão de obra", font=("Arial", 14, "bold"), text_color="orange").grid(row=0, column=0, padx=15, pady=(10, 5), sticky="w")

    itens_texto = row[11] or "—"
    itens_formatados = _itens_formatados(itens_texto, simples=True)
    if itens_formatados:
        for idx, txt in enumerate(itens_formatados):
            ctk.CTkLabel(f_itens, text=txt, font=("Arial", 11), text_color="#ecf0f1", wraplength=700, justify="left").grid(row=idx + 1, column=0, padx=15, pady=4, sticky="w")
    else:
        ctk.CTkLabel(f_itens, text="Nenhum item registrado.", font=("Arial", 11, "italic"), text_color="#f39c12", wraplength=700, justify="left").grid(row=1, column=0, padx=15, pady=5, sticky="w")

    ctk.CTkLabel(f_itens, text="").grid(row=100, column=0, pady=5)

    # Seção 3.8 - Observações limpas (dados_adicionais interpretado, não JSON cru)
    f_obs = ctk.CTkFrame(scroll, fg_color="#1f2a38", corner_radius=12)
    f_obs.grid(row=itens_start_row + 1, column=0, sticky="ew", pady=(0, 10), padx=10)
    f_obs.grid_columnconfigure(0, weight=1)
    ctk.CTkLabel(f_obs, text="📝 Observações / Dados adicionais", font=("Arial", 14, "bold"), text_color="orange").grid(row=0, column=0, padx=15, pady=(10, 5), sticky="w")

    texto_obs = _observacoes_texto(row[12])

    ctk.CTkLabel(f_obs, text=texto_obs, font=("Arial", 11), text_color="#ecf0f1", wraplength=700, justify="left").grid(row=1, column=0, padx=15, pady=(0, 10), sticky="w")

    # Seção 3.9 - Manutenção Preventiva (sempre exibida, imediatamente após observações)
    f_mp = ctk.CTkFrame(scroll, fg_color="#1f2a38", corner_radius=12)
    f_mp.grid(row=itens_start_row + 2, column=0, sticky="ew", pady=(0, 10), padx=10)
    f_mp.grid_columnconfigure(1, weight=1)
    ctk.CTkLabel(f_mp, text="🔧 Manutenção Preventiva", font=("Arial", 14, "bold"), text_color="orange").grid(row=0, column=0, columnspan=2, pady=(10, 5), sticky="w")
    texto_mp = _manutencao_preventiva_texto(manutencao_info, mp_situacao, registros_contato)
    ctk.CTkLabel(f_mp, text=texto_mp, font=("Arial", 11), text_color="#ecf0f1", wraplength=700, justify="left").grid(row=1, column=0, padx=15, pady=(0, 10), sticky="w")

    # Botão fechar
    ctk.CTkButton(scroll, text="Fechar", fg_color="#475569", height=40, font=("Arial", 13, "bold"), command=win.destroy).grid(row=itens_start_row + 3, column=0, pady=15)

    win.protocol("WM_DELETE_WINDOW", win.destroy)


# --- CLASSE DA LISTA COM HISTÓRICO ---
class JanelaListaClientes(ctk.CTkToplevel):
    def __init__(self, master, on_cliente_escolhido=None):
        super().__init__(master)
        self.on_cliente_escolhido = on_cliente_escolhido
        self.title(t('titulo_consulta_clientes'))
        self.geometry("1250x750")
        self.lift(); self.focus_force(); self.grab_set()
        self._aplicar_maximizacao()
        self.after(120, self._aplicar_maximizacao)
        
        ctk.CTkLabel(self, text=f"🔎 {t('titulo_consulta_clientes_label')}", font=("Arial", 20, "bold"), text_color="orange").pack(pady=15)

        topo_busca = ctk.CTkFrame(self, fg_color="#1f2a38")
        topo_busca.pack(fill="x", padx=20, pady=5)

        self.ent_busca = ctk.CTkEntry(topo_busca, placeholder_text=f"🔍 {t('placeholder_buscar_nome')}", width=500, height=35)
        self.ent_busca.pack(side="left", pady=5)
        self.ent_busca.bind("<KeyRelease>", lambda e: self.carregar_dados())
        ctk.CTkButton(topo_busca, text=t('btn_editar'), width=120, fg_color="#2980b9", command=self.editar_cliente_selecionado).pack(side="left", padx=(10, 6), pady=5)
        ctk.CTkButton(topo_busca, text=t('btn_excluir'), width=120, fg_color="#c0392b", hover_color="#e74c3c", command=self.excluir_cliente_selecionado).pack(side="left", padx=(0, 6), pady=5)
        ctk.CTkButton(topo_busca, text=t("btn_cadastrar_novo_cliente", default="Cadastrar novo cliente"), width=160, fg_color="#16a34a", command=lambda: JanelaListaClientes._cadastrar_cliente_para_pdv(self)).pack(side="left", padx=(0, 6), pady=5)
        ctk.CTkButton(topo_busca, text="📄 Ver Dossiê de Abandono", width=170, fg_color="#8e44ad", hover_color="#7d3c98", command=self.abrir_dossie_historico).pack(side="left", padx=(0, 6), pady=5)

        self.f_tab = ctk.CTkFrame(self)
        self.f_tab.pack(fill="both", expand=True, padx=20, pady=10)

        colunas = ("id", "nome", "whatsapp", "endereco", "bairro", "cidade")
        self.tabela = ttk.Treeview(self.f_tab, columns=colunas, show="headings")
        
        self.tabela.heading("id", text=t('col_id')); self.tabela.column("id", width=40)
        self.tabela.heading("nome", text=t('col_nome')); self.tabela.column("nome", width=250)
        self.tabela.heading("whatsapp", text=t('col_whatsapp')); self.tabela.column("whatsapp", width=120)
        self.tabela.heading("endereco", text=t('col_endereco')); self.tabela.column("endereco", width=250)
        self.tabela.heading("bairro", text=t('label_bairro').rstrip(':')); self.tabela.column("bairro", width=150)
        self.tabela.heading("cidade", text=t('label_cidade').rstrip(':')); self.tabela.column("cidade", width=120)

        self.tabela.pack(side="left", fill="both", expand=True)
        scrol = ttk.Scrollbar(self.f_tab, orient="vertical", command=self.tabela.yview)
        self.tabela.configure(yscroll=scrol.set); scrol.pack(side="right", fill="y")

        self.tabela.bind("<<TreeviewSelect>>", self.carregar_historico_selecionado)
        self.tabela.bind("<Double-1>", self.selecionar_cliente_duplo_clique)

        self.f_hist = ctk.CTkFrame(self, fg_color="#2c3e50")
        self.f_hist.pack(fill="x", padx=20, pady=(0, 20))
        self.f_hist.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            self.f_hist,
            text="📋 Histórico de serviços / Últimas O.S.",
            font=("Arial", 14, "bold"),
            text_color="orange"
        ).grid(row=0, column=0, padx=15, pady=(12, 8), sticky="w")

        # Treeview compacto para histórico
        colunas = ("os_id", "data_conclusao", "status")
        self.tree_historico = ttk.Treeview(
            self.f_hist,
            columns=colunas,
            show="headings",
            height=6
        )
        self.tree_historico.heading("os_id", text="O.S.")
        self.tree_historico.heading("data_conclusao", text="Data conclusão")
        self.tree_historico.heading("status", text="Status")
        
        self.tree_historico.column("os_id", width=80, anchor="center")
        self.tree_historico.column("data_conclusao", width=150, anchor="center")
        self.tree_historico.column("status", width=150, anchor="center")
        
        self.tree_historico.grid(row=1, column=0, padx=15, pady=(0, 12), sticky="ew")
        self.tree_historico.bind("<Double-1>", self._abrir_detalhes_os_do_historico)

        # Scrollbar
        scroll_hist = ttk.Scrollbar(self.f_hist, orient="vertical", command=self.tree_historico.yview)
        self.tree_historico.configure(yscroll=scroll_hist.set)
        scroll_hist.grid(row=1, column=1, pady=(0, 12), sticky="ns")

        self.carregar_dados()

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

    def carregar_dados(self):
        for i in self.tabela.get_children(): self.tabela.delete(i)
        busca = f"%{self.ent_busca.get().upper()}%"
        try:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""SELECT id, nome, COALESCE(telefone, ''), (COALESCE(rua, '') || ', ' || COALESCE(numero, '')), COALESCE(bairro, ''), COALESCE(cidade, '') 
                                  FROM clientes WHERE UPPER(nome) LIKE ? ORDER BY nome""", (busca,))
                for linha in cursor.fetchall():
                    self.tabela.insert("", "end", values=linha)
        except Exception as e:
            logger.exception("Erro ao carregar lista de clientes: %s", e)

    def _obter_cliente_selecionado(self):
        selecao = self.tabela.selection()
        if not selecao:
            return None
        valores = self.tabela.item(selecao[0], "values")
        if not valores:
            return None
        return {
            "id": int(valores[0]),
            "nome": str(valores[1] or ""),
            "whatsapp": str(valores[2] or ""),
            "endereco": str(valores[3] or ""),
        }

    def editar_cliente_selecionado(self):
        cliente = self._obter_cliente_selecionado()
        if not cliente:
            messagebox.showwarning(t('msg_titulo_clientes'), t('msg_selecione_cliente_editar'), parent=self)
            return
        try:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    SELECT id, nome, telefone, email, COALESCE(cpf_cnpj, ''), cep, rua, numero, bairro, cidade, estado
                    FROM clientes WHERE id = ?
                    """,
                    (cliente["id"],),
                )
                dados = cursor.fetchone()
            if not dados:
                messagebox.showwarning(t('msg_titulo_clientes'), t('msg_cliente_nao_encontrado'), parent=self)
                return

            def _apos_atualizar(_nome):
                self.carregar_dados()

            FrmClientes(self, ao_salvar=_apos_atualizar, cliente_id=cliente["id"], dados_cliente=dados)
        except Exception as e:
            messagebox.showerror(t('msg_titulo_clientes'), t('msg_erro_editar_cliente').format(erro=e), parent=self)

    def excluir_cliente_selecionado(self):
        cliente = self._obter_cliente_selecionado()
        if not cliente:
            messagebox.showwarning(t('msg_titulo_clientes'), t('msg_selecione_cliente_excluir'), parent=self)
            return
        if not messagebox.askyesno(t('msg_titulo_excluir_cliente'), t('msg_confirmar_excluir_cliente').format(nome=cliente['nome']), parent=self):
            return
        try:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("DELETE FROM clientes WHERE id = ?", (cliente["id"],))
                conn.commit()
            self.carregar_dados()
        except Exception as e:
            messagebox.showerror(t('msg_titulo_clientes'), t('msg_erro_excluir_cliente').format(erro=e), parent=self)

    def selecionar_cliente_duplo_clique(self, _event=None):
        cliente = self._obter_cliente_selecionado()
        if not cliente:
            return
        if callable(self.on_cliente_escolhido):
            self.on_cliente_escolhido(cliente)
        self.destroy()

    def carregar_historico_selecionado(self, event):
        selecao = self.tabela.selection()
        if not selecao: return
        nome_cliente = self.tabela.item(selecao[0], "values")[1]
        for item in self.tree_historico.get_children():
            self.tree_historico.delete(item)
        try:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                # Buscar O.S. do cliente sem limitação arbitrária de 20 registros
                cursor.execute(
                    """
                    SELECT id, data_finalizacao, status, status_entrega
                    FROM orcamentos_aguardo
                    WHERE UPPER(cliente) = UPPER(?)
                    ORDER BY id DESC
                    """,
                    (nome_cliente,)
                )
                rows = cursor.fetchall()
                
                for row in rows:
                    os_id, data_finalizacao, status, status_entrega = row
                    data_exibicao = data_finalizacao or "—"
                    status_exibicao = status or "—"
                    if status_entrega and status_entrega.strip():
                        status_exibicao += f" / {status_entrega}"
                    
                    self.tree_historico.insert("", "end", values=(os_id, data_exibicao, status_exibicao))
        except Exception as e:
            logger.exception("Erro ao buscar histórico do cliente: %s", e)

    def _abrir_detalhes_os_do_historico(self, event=None):
        """Abre tela de detalhes da O.S. selecionada no histórico (delegado para função compartilhada)."""
        selecao = self.tree_historico.selection()
        if not selecao:
            return
        valores = self.tree_historico.item(selecao[0], "values")
        if not valores:
            return
        os_id = int(valores[0])
        _abrir_janela_detalhes_os(self, os_id)

    def _abrir_tela_detalhes_os(self, os_id: int):
        """Abre janela independente com todos os detalhes da O.S. (delegado para função compartilhada)."""
        _abrir_janela_detalhes_os(self, os_id)

    def abrir_dossie_historico(self, _event=None):
        """Duplo clique no histórico: abre o dossiê de abandono do cliente, se houver."""
        cliente = self._obter_cliente_selecionado()
        if not cliente:
            return
        try:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                try:
                    cursor.execute(
                        """
                        SELECT a.os_id, COALESCE(a.caminho_pdf_dossie, '')
                        FROM acompanhamento_os a
                        WHERE UPPER(COALESCE(a.cliente, '')) = UPPER(?)
                        ORDER BY a.os_id DESC
                        """,
                        (cliente["nome"],),
                    )
                    rows = cursor.fetchall()
                except Exception:
                    rows = []
            for os_id_dossie, caminho_dossie in rows:
                caminho_dossie = str(caminho_dossie or "").strip()
                if caminho_dossie and os.path.isfile(caminho_dossie):
                    try:
                        webbrowser.open(caminho_dossie)
                    except Exception:
                        logger.exception("Erro ao abrir dossiê %s", caminho_dossie)
                    return
            if rows:
                messagebox.showinfo(
                    t('titulo_consulta_clientes'),
                    t('cliente_historico_dossie_sem_pdf', default="A O.S. {os_id} está em acompanhamento de abandono, mas ainda não há dossiê gerado. Abra o Acompanhamento de Abandono para gerá-lo.").format(os_id=rows[0][0]),
                    parent=self,
                )
            else:
                messagebox.showinfo(
                    t('titulo_consulta_clientes'),
                    t('cliente_historico_dossie_sem_dossie', default="Nenhum dossiê de abandono encontrado para este cliente."),
                    parent=self,
                )
        except Exception as e:
            logger.exception("Erro ao abrir dossiê do histórico do cliente: %s", e)
            messagebox.showwarning(
                t('titulo_consulta_clientes'),
                t('cliente_historico_dossie_erro', default="Não foi possível abrir o dossiê: {erro}").format(erro=e),
                parent=self,
            )

    @staticmethod
    def _cadastrar_cliente_para_pdv(objeto):
        """Abre o formulario oficial de cliente para cadastro rápido no PDV/logistica."""
        def _ao_salvar(dados):
            if callable(getattr(objeto, "on_cliente_escolhido", None)):
                objeto.on_cliente_escolhido(dados)
            if callable(getattr(objeto, "destroy", None)):
                objeto.destroy()

        try:
            nome_inicial = getattr(getattr(objeto, "ent_busca", None), "get", lambda: "")()
            FrmClientes(
                None,
                nome_inicial=nome_inicial,
                ao_salvar=_ao_salvar,
                retornar_cliente_completo=True,
            )
        except Exception:
            logger.exception("Falha ao abrir cadastro rapido de cliente para PDV")


if __name__ == "__main__":
    root = ctk.CTk()
    root.withdraw()
    app = FrmClientes(root)
    app.mainloop()