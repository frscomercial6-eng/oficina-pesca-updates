# -*- coding: utf-8 -*-
# -*- coding: utf-8 -*-
import customtkinter as ctk
import os
import json
import re
import webbrowser
from urllib.parse import quote
from tkinter import messagebox, ttk
from datetime import datetime
from config import CAMINHO_BANCO, inicializar_banco, get_db_connection, enviar_registro_os_central_silencioso, get_logger
from util_recibo import salvar_recibo_com_dialogo
from status_os import normalizar_status_orcamento, is_status_aguardando_orcamento, is_status_orcamento
from core.gestao_os_service import (
    arquivar_orcamento_gestao,
    carregar_dados_orcamento,
    listar_orcamentos_gestao,
    mudar_status_orcamento,
)
from core.i18n import t  # NOVO: import do sistema de i18n

import tela_os

caminho_banco = CAMINHO_BANCO
logger = get_logger()


def _garantir_colunas_entrega():
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("PRAGMA table_info(orcamentos_aguardo)")
            cols = {row[1] for row in cursor.fetchall()}
            if "status_entrega" not in cols:
                cursor.execute("ALTER TABLE orcamentos_aguardo ADD COLUMN status_entrega TEXT")
            if "data_finalizacao" not in cols:
                cursor.execute("ALTER TABLE orcamentos_aguardo ADD COLUMN data_finalizacao TEXT")
            if "data_entrega" not in cols:
                cursor.execute("ALTER TABLE orcamentos_aguardo ADD COLUMN data_entrega TEXT")
            conn.commit()
    except Exception:
        pass

class FrmGestaoOrcamentos(ctk.CTkToplevel):
    def __init__(self, master, on_os_update_callback=None):
        super().__init__(master)
        inicializar_banco()
        _garantir_colunas_entrega()
        self.title("CONSULTA DE O.S.")
        self.geometry("980x620")
        self.minsize(900, 580)
        self.on_os_update_callback = on_os_update_callback # Callback para notificar o dashboard
        self.configure(fg_color="#161b22")
        self.grab_set()
        self.focus_force()
        self._aplicar_maximizacao()
        self.after(120, self._aplicar_maximizacao)

        header = ctk.CTkFrame(self, fg_color="#1f2a38", corner_radius=20)
        header.pack(fill="x", padx=20, pady=(20, 10))
        ctk.CTkLabel(header, text=t("ui_consulta_de_o_s"), font=("Arial", 22, "bold"), text_color="orange").pack(side="left", padx=20, pady=20)
        ctk.CTkButton(header, text=t("btn_atualizar"), fg_color="#2980b9", width=120, command=self.buscar_os).pack(side="right", padx=20, pady=20)

        f_busca = ctk.CTkFrame(self, fg_color="#1f2a38", corner_radius=20)
        f_busca.pack(pady=10, padx=20, fill="x")
        self.ent_busca = ctk.CTkEntry(f_busca, placeholder_text=t("ui_buscar_por_n_da_o_s_nome_do_cliente_ou_whatsapp"), width=300)
        self.ent_busca.pack(side="left", padx=(20, 10), pady=10, fill="x", expand=True)
        ctk.CTkButton(f_busca, text=t("ui_pesquisar"), fg_color="#2980b9", width=120, command=self.buscar_os).pack(side="left", padx=(0, 20), pady=10)
        self.ent_busca.bind("<Return>", lambda _e: self.buscar_os())
        self.ent_busca.bind("<KeyRelease>", lambda _e: self.buscar_os())

        # --- BOTÕES DE AÇÃO (movidos para cima) ---
        self.f_botoes = ctk.CTkFrame(self, fg_color="#1f2a38", corner_radius=20)
        self.f_botoes.pack(pady=(0, 6), padx=20, fill="x")
        ctk.CTkButton(
            self.f_botoes, text=t("ui_alterar_status"), fg_color="#7d4e00", hover_color="#a86500",
            width=180, command=self.alterar_status_orcamento
        ).pack(side="left", padx=(20, 10), pady=10)
        ctk.CTkButton(
            self.f_botoes, text=t("ui_abrir_o_s"), fg_color="#2980b9", width=140,
            command=self.abrir_orcamento_selecionado
        ).pack(side="left", padx=(0, 10), pady=10)
        ctk.CTkButton(
            self.f_botoes, text=t("btn_excluir"), fg_color="#c0392b", hover_color="#922b21",
            width=130, command=self.excluir_os_selecionada
        ).pack(side="left", padx=(0, 10), pady=10)
        self.lbl_info = ctk.CTkLabel(self.f_botoes, text=t("ui_selecione_um_or_amento"), justify="left",
                                     font=("Arial", 12), text_color="#bdc3c7")
        self.lbl_info.pack(side="left", padx=15, pady=10)

        tabela_frame = ctk.CTkFrame(self, fg_color="#1f2a38", corner_radius=20)
        tabela_frame.pack(pady=(0, 10), padx=20, fill="both", expand=True)

        style = ttk.Style()
        style.configure("Treeview", rowheight=28, font=("Arial", 10))
        style.configure("Treeview.Heading", font=("Arial", 10, "bold"))

        self.tab = ttk.Treeview(
            tabela_frame,
            columns=("id", "id_cliente", "whatsapp", "equipamento", "defeito", "valor_total", "sinal", "saldo", "status", "data", "descricao"),
            show="headings",
            height=12
        )
        self.tab.heading("id", text=t("ui_n_oc"))
        self.tab.heading("id_cliente", text=t("ui_id_nome"))
        self.tab.heading("whatsapp", text=t("msg_titulo_whatsapp"))
        self.tab.heading("equipamento", text=t("ui_equipamento"))
        self.tab.heading("defeito", text=t("ui_defeito"))
        self.tab.heading("valor_total", text=t("ui_valortotal"))
        self.tab.heading("sinal", text=t("ui_sinal"))
        self.tab.heading("saldo", text=t("ui_saldo"))
        self.tab.heading("status", text=t("ui_status"))
        self.tab.heading("data", text=t("col_data"))
        self.tab.heading("descricao", text=t("ui_pe_as_servi_os"))

        self.tab.column("id", width=60, anchor="center")
        self.tab.column("id_cliente", width=150, anchor="w")
        self.tab.column("whatsapp", width=120, anchor="w")
        self.tab.column("equipamento", width=140)
        self.tab.column("defeito", width=140)
        self.tab.column("valor_total", width=90, anchor="e")
        self.tab.column("sinal", width=90, anchor="e")
        self.tab.column("saldo", width=90, anchor="e")
        self.tab.column("status", width=110, anchor="center")
        self.tab.column("data", width=95, anchor="center")
        self.tab.column("descricao", width=240)
        self.tab.pack(fill="both", expand=True, padx=15, pady=15)

        self.tab.tag_configure("st_amarelo", background="#3a2e00", foreground="#FFD700")
        self.tab.tag_configure("st_verde", background="#003a10", foreground="#00e676")
        self.tab.tag_configure("st_vermelho", background="#3a0000", foreground="#ff6b6b")
        self.tab.tag_configure("st_padrao", background="#1a2a3a", foreground="#ecf0f1")

        self.tab.bind("<<TreeviewSelect>>", self.selecionar_orcamento)
        self.tab.bind("<Double-1>", self.gerar_recibo_duplo_clique)

        self.dados_os = None
        self.dados_os_precarregados = None
        self.buscar_os()

    def _extrair_campos_os(self, registro):
        if not registro:
            return None
        try:
            cliente = str(registro[1] or "").strip().upper()
            equipamento = str(registro[2] or "").strip().upper()
            defeito = str(registro[3] or "").strip().upper()
            status = normalizar_status_orcamento(registro[7] or "ORÇAMENTO")
            dados_adicionais = {}
            if len(registro) > 10 and registro[10]:
                try:
                    dados_adicionais = json.loads(registro[10])
                except Exception:
                    dados_adicionais = {}

            equipamentos = dados_adicionais.get("equipamentos") if isinstance(dados_adicionais, dict) else None
            if isinstance(equipamentos, list) and equipamentos:
                primeiro = equipamentos[0] if isinstance(equipamentos[0], dict) else {}
                equipamento = str(primeiro.get("equipamento") or equipamento).strip().upper()
                defeito = str(primeiro.get("defeito") or defeito).strip().upper()

            return {
                "id": int(registro[0]),
                "cliente": cliente,
                "equipamento": equipamento,
                "defeito": defeito,
                "status": status,
            }
        except Exception:
            return None

    def _notificar_dashboard(self):
        try:
            if callable(self.on_os_update_callback):
                self.on_os_update_callback()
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

    def _formatar_itens(self, itens_json):
        """Formata o JSON de itens como: M.O / 1x ROLAMENTO"""
        if not itens_json:
            return ""
        try:
            import json
            itens = json.loads(itens_json)
            partes = []
            for it in itens:
                if len(it) >= 2:
                    descricao = str(it[0])
                    qtd = str(it[1])
                    partes.append(f"{qtd}x {descricao}" if qtd != "1" else descricao)
            resultado = " / ".join(partes)
            return resultado[:80] + "..." if len(resultado) > 80 else resultado
        except Exception:
            return ""

    def alterar_status_orcamento(self):
        selecao = self.tab.selection()
        if not selecao:
            messagebox.showwarning("Aviso", "Selecione um orçamento na lista.", parent=self)
            return
        item = self.tab.item(selecao[0], "values")
        num_os = item[0]

        dialogo = ctk.CTkToplevel(self)
        dialogo.title("ALTERAR STATUS")
        dialogo.geometry("340x220")
        dialogo.resizable(False, False)
        dialogo.configure(fg_color="#161b22")
        dialogo.grab_set()
        dialogo.focus_force()

        ctk.CTkLabel(dialogo, text=f"Orçamento Nº {num_os}", font=("Arial", 14, "bold"),
                     text_color="orange").pack(pady=(18, 6))
        ctk.CTkLabel(dialogo, text=t("ui_selecione_o_novo_status"), font=("Arial", 12),
                     text_color="#ecf0f1").pack(pady=(0, 12))

        def aplicar(novo_status):
            try:
                status_final = normalizar_status_orcamento(novo_status)
                if str(status_final).upper() == "FINALIZADO":
                    from core.os_repository import garantir_colunas_orcamentos_aguardo, registrar_historico_os
                    garantir_colunas_orcamentos_aguardo()
                    with get_db_connection() as conn:
                        cursor = conn.cursor()
                        data_hora_finalizacao = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                        data_finalizacao_hoje = datetime.now().strftime("%d/%m/%Y")
                        cursor.execute(
                            "SELECT status, data_finalizacao FROM orcamentos_aguardo WHERE id = ?",
                            (int(num_os),),
                        )
                        row_atual = cursor.fetchone() or ("", "")
                        status_anterior_finalizacao = str(row_atual[0] or "")
                        data_finalizacao = str(row_atual[1] or "").strip() or data_finalizacao_hoje

                        mp_base = {}
                        try:
                            cursor.execute(
                                """
                                SELECT manutencao_preventiva FROM historico_os
                                WHERE os_id=? AND UPPER(COALESCE(acao, '')) IN ('APROVACAO', 'FINALIZACAO')
                                  AND COALESCE(manutencao_preventiva, '') <> ''
                                ORDER BY id DESC LIMIT 1
                                """,
                                (int(num_os),),
                            )
                            row_mp_hist = cursor.fetchone()
                            if row_mp_hist and row_mp_hist[0]:
                                mp_hist = json.loads(row_mp_hist[0]) if isinstance(row_mp_hist[0], str) else row_mp_hist[0]
                                if isinstance(mp_hist, dict):
                                    mp_base = mp_hist
                        except Exception:
                            pass
                        if not mp_base:
                            try:
                                cursor.execute(
                                    "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id = ?",
                                    (int(num_os),),
                                )
                                row_mp_col = cursor.fetchone()
                                if row_mp_col and row_mp_col[0]:
                                    mp_col = json.loads(row_mp_col[0]) if isinstance(row_mp_col[0], str) else row_mp_col[0]
                                    if isinstance(mp_col, dict):
                                        mp_base = mp_col
                            except Exception:
                                pass

                        manutencao_atual = mp_base.get("manutencao") if isinstance(mp_base.get("manutencao"), dict) else {}
                        ja_finalizada_mp = bool(str(manutencao_atual.get("data_hora_finalizacao") or "").strip())
                        mp_finalizacao = dict(mp_base)
                        if not isinstance(mp_finalizacao.get("manutencao"), dict):
                            mp_finalizacao["manutencao"] = {}
                        if not ja_finalizada_mp:
                            mp_finalizacao["manutencao"]["data_hora_finalizacao"] = data_hora_finalizacao
                            try:
                                from core.os_service import calcular_proxima_revisao_mp
                                mp_finalizacao["manutencao"]["proxima_revisao"] = calcular_proxima_revisao_mp(
                                    str(mp_finalizacao["manutencao"].get("tipo_intervalo", "") or ""),
                                    mp_finalizacao["manutencao"].get("meses"),
                                    data_finalizacao,
                                )
                            except Exception:
                                pass

                        cursor.execute(
                            """
                            UPDATE orcamentos_aguardo
                            SET status = ?,
                                data_finalizacao = ?,
                                status_entrega = COALESCE(NULLIF(status_entrega, ''), 'PENDENTE')
                            WHERE id = ?
                            """,
                            (status_final, data_finalizacao, num_os),
                        )
                        if not ja_finalizada_mp:
                            try:
                                usuario_candidato = getattr(getattr(self, "master", None), "usuario", "") or ""
                                registrar_historico_os(
                                    os_id=int(num_os),
                                    status_novo="FINALIZADO",
                                    acao="FINALIZACAO",
                                    usuario=str(usuario_candidato) if isinstance(usuario_candidato, str) else "",
                                    status_anterior=status_anterior_finalizacao,
                                    detalhes="O.S. finalizada aguardando retirada",
                                    manutencao_preventiva=json.dumps(mp_finalizacao, ensure_ascii=False),
                                    cursor=cursor,
                                )
                            except Exception:
                                pass

                        # Atualizar/criar alerta de manutenção preventiva
                        try:
                            from core.os_service import _atualizar_ou_criar_alerta_manutencao
                            _proxima_rev = mp_finalizacao.get("manutencao", {}).get("proxima_revisao", "")
                            if _proxima_rev:
                                _equip = item[0] if isinstance(item, (list, tuple)) and len(item) > 0 else ""
                                _atualizar_ou_criar_alerta_manutencao(
                                    os_id=int(num_os),
                                    cliente=str(item[1] if len(item) > 1 else ""),
                                    equipamento=str(_equip or "") if isinstance(_equip, str) else str(_equip.get("equipamento", "") if isinstance(_equip, dict) else ""),
                                    proxima_revisao=_proxima_rev,
                                )
                        except Exception:
                            pass

                        # Fase 6K: FINALIZADO sem retirada inicia o acompanhamento
                        # de abandono na mesma TX/cursor (idempotente). Aprovacao,
                        # emissao ou execucao nao passam por este gatilho.
                        _row_acc = None
                        try:
                            cursor.execute(
                                "SELECT cliente, telefone_cliente_whatsapp, status_entrega, data_entrega FROM orcamentos_aguardo WHERE id = ?",
                                (int(num_os),),
                            )
                            _row_acc = cursor.fetchone()
                        except Exception:
                            try:
                                cursor.execute(
                                    "SELECT cliente, telefone_cliente_whatsapp FROM orcamentos_aguardo WHERE id = ?",
                                    (int(num_os),),
                                )
                                _row_base = cursor.fetchone()
                                if _row_base:
                                    _row_acc = (_row_base[0], _row_base[1], "", "")
                            except Exception:
                                _row_acc = None
                        _status_entrega_fin = str(_row_acc[2] or "").strip().upper() if _row_acc else ""
                        _data_entrega_fin = str(_row_acc[3] or "").strip() if _row_acc else ""
                        if _row_acc and _status_entrega_fin not in ("ENTREGUE", "DEVOLVIDA") and not _data_entrega_fin:
                            from core.acompanhamento_os_service import (
                                criar_acompanhamento_os_a_partir_orcamento,
                                garantir_tabelas_acompanhamento,
                            )

                            garantir_tabelas_acompanhamento(cursor)
                            criar_acompanhamento_os_a_partir_orcamento(
                                os_id=int(num_os),
                                cliente=str(_row_acc[0] or (item[1] if len(item) > 1 else "") or ""),
                                telefone=str(_row_acc[1] or ""),
                                origem_ciclo="OS_FINALIZADA",
                                orcamento_id=int(num_os),
                                documento_tipo="OS",
                                usuario=str(getattr(getattr(self, "master", None), "usuario", "") or ""),
                                cursor=cursor,
                            )
                        conn.commit()

                    quer_mensagem = messagebox.askyesno(
                        t("msg_titulo_mensagem_retirada", default="Mensagem de retirada"),
                        t("msg_pergunta_preparar_retirada", default="Deseja preparar a mensagem de retirada para o cliente?"),
                        parent=dialogo,
                    )
                    if quer_mensagem:
                        cliente_nome = str(item[1] or "")
                        self.mensagem_pronta_retirada(os_id=int(num_os), cliente=cliente_nome)
                elif str(status_final).upper() == "APROVADO":
                    # Fase 6P: aprovacao somente pelo fluxo oficial da tela de
                    # O.S. (financeiro + ciclos na mesma transacao); o caminho
                    # generico nao pode contornar essas regras.
                    messagebox.showwarning(
                        t("msg_titulo_atencao", default="Atenção"),
                        t(
                            "gestao_aprovacao_fluxo_oficial",
                            default="A aprovação deve ser feita na tela da O.S.: ela lança o financeiro e encerra/reverte os ciclos de acompanhamento na mesma transação. Abra a O.S. para aprovar com segurança.",
                        ),
                        parent=dialogo,
                    )
                    return
                else:
                    mudar_status_orcamento(int(num_os), status_final)
                try:
                    enviar_registro_os_central_silencioso(
                        {
                            "id": int(num_os),
                            "status": str(status_final).upper(),
                            "data": datetime.now().strftime("%d/%m/%Y"),
                        },
                        operacao="status",
                    )
                except Exception:
                    pass
                dialogo.destroy()
                self.buscar_os()
                self._notificar_dashboard()
            except Exception as e:
                messagebox.showerror("Erro", f"Erro ao alterar status: {e}", parent=dialogo)

        f_btns = ctk.CTkFrame(dialogo, fg_color="#161b22")
        f_btns.pack(padx=14, fill="x")

        opcoes_status = ["ORÇAMENTO", "AGUARDANDO ORÇAMENTO", "EM ANDAMENTO", "FINALIZADO", "APROVADO", "REPROVADO"]
        status_var = ctk.StringVar(value="ORÇAMENTO")

        seletor_status = ctk.CTkOptionMenu(
            f_btns,
            values=opcoes_status,
            variable=status_var,
            width=240,
            fg_color="#7d4e00",
            button_color="#a86500",
            button_hover_color="#c07a00",
            dropdown_fg_color="#1f2a38",
        )
        seletor_status.pack(pady=(4, 10))

        ctk.CTkButton(
            f_btns,
            text=t("ui_aplicar_status"),
            width=240,
            fg_color="#1a6b30",
            hover_color="#27ae60",
            command=lambda: aplicar(status_var.get()),
        ).pack(pady=(0, 8))

    def mensagem_pronta_retirada(self, os_id=None, cliente=None):
        """Prepara e exibe a mensagem pronta de retirada para o cliente."""
        try:
            from dados_oficina import obter_dados_oficina
        except Exception:
            obter_dados_oficina = None

        dados_oficina_nome = ""
        if obter_dados_oficina is not None:
            try:
                dados = obter_dados_oficina() or {}
                dados_oficina_nome = str(dados.get("nome_oficina", ""))
            except Exception:
                dados_oficina_nome = ""

        data_hora_finalizacao = ""
        data_finalizacao = ""
        telefone_cliente = ""
        proxima_revisao = ""
        try:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT data_finalizacao, telefone_cliente_whatsapp FROM orcamentos_aguardo WHERE id = ?",
                    (int(os_id),),
                )
                row = cursor.fetchone()
                if row:
                    data_finalizacao = str(row[0] or "")
                    telefone_cliente = str(row[1] or "")
                mp_mensagem = {}
                try:
                    cursor.execute(
                        """
                        SELECT manutencao_preventiva FROM historico_os
                        WHERE os_id=? AND UPPER(COALESCE(acao, '')) IN ('FINALIZACAO', 'APROVACAO')
                          AND COALESCE(manutencao_preventiva, '') <> ''
                        ORDER BY id DESC LIMIT 1
                        """,
                        (int(os_id),),
                    )
                    row_mp_hist = cursor.fetchone()
                    if row_mp_hist and row_mp_hist[0]:
                        mp_hist = json.loads(row_mp_hist[0]) if isinstance(row_mp_hist[0], str) else row_mp_hist[0]
                        if isinstance(mp_hist, dict):
                            mp_mensagem = mp_hist
                except Exception:
                    pass
                if not mp_mensagem:
                    try:
                        cursor.execute(
                            "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id = ?",
                            (int(os_id),),
                        )
                        row_mp_col = cursor.fetchone()
                        if row_mp_col and row_mp_col[0]:
                            mp_col = json.loads(row_mp_col[0]) if isinstance(row_mp_col[0], str) else row_mp_col[0]
                            if isinstance(mp_col, dict):
                                mp_mensagem = mp_col
                    except Exception:
                        pass
                manutencao_msg = mp_mensagem.get("manutencao") if isinstance(mp_mensagem.get("manutencao"), dict) else {}
                if manutencao_msg:
                    data_hora_finalizacao = str(manutencao_msg.get("data_hora_finalizacao", "") or "")
                    proxima_revisao = str(manutencao_msg.get("proxima_revisao", "") or "")
                    if not proxima_revisao and data_finalizacao:
                        try:
                            from core.os_service import calcular_proxima_revisao_mp
                            proxima_revisao = calcular_proxima_revisao_mp(
                                str(manutencao_msg.get("tipo_intervalo", "") or ""),
                                manutencao_msg.get("meses"),
                                data_finalizacao,
                            ) or ""
                        except Exception:
                            pass
                if not data_hora_finalizacao and data_finalizacao:
                    data_hora_finalizacao = data_finalizacao
        except Exception:
            pass

        # Converte data ISO (YYYY-MM-DD HH:MM:SS) para formato brasileiro (DD/MM/YYYY à HH:MM:SS)
        if data_hora_finalizacao:
            try:
                from datetime import datetime
                dt = datetime.strptime(data_hora_finalizacao, "%Y-%m-%d %H:%M:%S")
                data_hora_finalizacao = dt.strftime("%d/%m/%Y às %H:%M:%S")
            except Exception:
                try:
                    from datetime import datetime
                    dt = datetime.strptime(data_hora_finalizacao, "%d/%m/%Y")
                    data_hora_finalizacao = dt.strftime("%d/%m/%Y às 00:00:00")
                except Exception:
                    pass

        nome_cliente = str(cliente or "—")
        texto = (
            f"Olá, pescador, {nome_cliente}!\n\n"
            f"Sua Ordem de Serviço nº {int(os_id)} foi finalizada.\n"
        )
        if data_hora_finalizacao:
            texto += f"finalizada no dia {data_hora_finalizacao}\n"
        if proxima_revisao:
            texto += f"Próxima revisão preventiva: {proxima_revisao}\n"
        texto += (
            "\nSeu equipamento está pronto e aguardando sua retirada.\n\n"
            f"{dados_oficina_nome}"
        )

        dialogo = ctk.CTkToplevel(self)
        dialogo.title(t("ui_mensagem_retirada_titulo", default="Mensagem de Retirada"))
        dialogo.geometry("500x400")
        dialogo.resizable(False, False)
        dialogo.configure(fg_color="#161b22")
        dialogo.grab_set()
        dialogo.focus_force()
        dialogo.lift()

        ctk.CTkLabel(
            dialogo,
            text=t("ui_mensagem_retirada_label", default="Revise a mensagem abaixo:"),
            font=("Arial", 12, "bold"),
            text_color="#ecf0f1",
        ).pack(pady=(15, 5), padx=20)

        texto_widget = ctk.CTkTextbox(dialogo, width=450, height=250)
        texto_widget.pack(padx=20, pady=(0, 10), fill="both", expand=True)
        texto_widget.insert("0.0", texto)

        def _texto_atual_retirada():
            try:
                return texto_widget.get("1.0", "end-1c").strip() or texto
            except Exception:
                return texto

        def _abrir_whatsapp_retirada():
            mensagem = _texto_atual_retirada()
            digitos = re.sub(r"\D", "", str(telefone_cliente or ""))
            if digitos and len(digitos) in (10, 11):
                digitos = f"55{digitos}"
            link = f"https://wa.me/{digitos}?text={quote(mensagem)}" if digitos else f"https://wa.me/?text={quote(mensagem)}"
            try:
                webbrowser.open(link)
            except Exception:
                messagebox.showwarning(t("msg_titulo_whatsapp"), t("msg_whatsapp_nao_aberto"), parent=dialogo)

        def _copiar_mensagem_retirada():
            try:
                dialogo.clipboard_clear()
                dialogo.clipboard_append(_texto_atual_retirada())
                messagebox.showinfo(
                    t("msg_titulo_mensagem_retirada", default="Mensagem de retirada"),
                    t("msg_mensagem_copiada", default="Mensagem copiada."),
                    parent=dialogo,
                )
            except Exception:
                pass

        f_btns = ctk.CTkFrame(dialogo, fg_color="#161b22")
        f_btns.pack(pady=(0, 15))
        ctk.CTkButton(
            f_btns,
            text=t("ui_btn_whatsapp", default="WhatsApp"),
            fg_color="#128c7e",
            hover_color="#0e6b5f",
            command=_abrir_whatsapp_retirada,
            width=120,
        ).pack(side="left", padx=4)
        ctk.CTkButton(
            f_btns,
            text=t("ui_btn_copiar_mensagem", default="Copiar mensagem"),
            fg_color="#2471a3",
            hover_color="#1a5276",
            command=_copiar_mensagem_retirada,
            width=140,
        ).pack(side="left", padx=4)
        ctk.CTkButton(
            f_btns,
            text=t("btn_fechar", default="Fechar"),
            fg_color="#c0392b",
            hover_color="#e74c3c",
            command=dialogo.destroy,
            width=120,
        ).pack(side="left", padx=4)

        dialogo.wait_window()

    def buscar_os(self):
        termo_bruto = self.ent_busca.get().strip()
        termo = termo_bruto.upper()
        for item in self.tab.get_children():
            self.tab.delete(item)

        self.dados_os = None

        try:
            rows = listar_orcamentos_gestao()
            if termo:
                termo_digitos = re.sub(r"\D", "", termo_bruto)
                rows = [
                    row for row in rows
                    if str(row[0]).startswith(termo_digitos) or termo in str(row[2]).upper() or termo_digitos in re.sub(r"\D", "", str(row[11] or ""))
                ]

            for row in rows:
                try:
                    id_orc, id_cli, nome_cli, equipamento, defeito, total, sinal, saldo, status, data, itens_json, telefone_cli, dados_adicionais = row
                except ValueError:
                    logger.warning("Linha de O.S. com formato inesperado ignorada: %s", row[:4])
                    continue
                id_nome = f"{id_cli} - {nome_cli}" if id_cli else str(nome_cli or "")
                descricao_fmt = self._formatar_itens(itens_json)
                telefone = str(telefone_cli or "").strip()
                if not telefone and dados_adicionais:
                    try:
                        json_adicional = json.loads(dados_adicionais)
                        telefone = str(json_adicional.get("cliente_telefone", "") or "").strip()
                    except Exception:
                        telefone = ""
                status_norm = normalizar_status_orcamento(status)
                status_upper = (status_norm or "").upper()
                if is_status_orcamento(status_upper) or is_status_aguardando_orcamento(status_upper) or status_upper == "EM ANDAMENTO":
                    tag = "st_amarelo"
                elif status_upper in ("FINALIZADO", "APROVADO"):
                    tag = "st_verde"
                elif status_upper == "REPROVADO":
                    tag = "st_vermelho"
                else:
                    tag = "st_padrao"
                self.tab.insert(
                    "",
                    "end",
                    values=(
                        id_orc,
                        id_nome,
                        telefone,
                        equipamento or "",
                        defeito or "",
                        f"R$ {float(total or 0):.2f}",
                        f"R$ {float(sinal or 0):.2f}",
                        f"R$ {float(saldo or 0):.2f}",
                        status_norm or "",
                        data or "-",
                        descricao_fmt,
                    ),
                    tags=(tag,)
                )

            if rows:
                self.lbl_info.configure(text=f"{len(rows)} O.S.(s) encontrada(s). Filtro dinâmico por nº, cliente e WhatsApp ativo.")
            else:
                self.lbl_info.configure(text=t("ui_nenhuma_o_s_encontrada_para_o_filtro_informado"))
        except Exception as e:
            self.lbl_info.configure(text=f"Erro ao consultar orçamentos: {e}")

    def gerar_recibo_duplo_clique(self, event=None):
        if event is not None:
            self.selecionar_orcamento()

        if not self.dados_os:
            messagebox.showwarning("Aviso", "Selecione um orçamento na lista.", parent=self)
            return

        num_os = int(self.dados_os[0])
        status_atual = str(self.dados_os[7] or "").upper().strip()
        if status_atual in ("FINALIZADO", "REPROVADO", "REPROVADA"):
            abrir_recibos = getattr(self.master, "gerar_recibo_menu_lateral", None)
            if callable(abrir_recibos):
                abrir_recibos()
                return
            messagebox.showwarning(
                "Recibo",
                "Use a tela de Recibos para confirmar o recebimento e a entrega antes de salvar o PDF.",
                parent=self,
            )
            return
        if status_atual != "ENTREGUE":
            messagebox.showwarning(
                "Recibo",
                "Confirme a finalização técnica e a entrega antes de gerar o recibo.",
                parent=self,
            )
            return

        confirmar = messagebox.askyesno(
            "Gerar recibo",
            f"Gerar recibo de entrega da O.S. {num_os}?\n\n"
            "A entrega já está concluída; esta ação somente salva uma cópia do recibo.",
            parent=self,
        )
        if not confirmar:
            return

        try:
            caminho_pdf = salvar_recibo_com_dialogo(self, self.dados_os)
            if caminho_pdf:
                messagebox.showinfo("Recibo", f"Recibo salvo em:\n{caminho_pdf}", parent=self)
        except Exception as e:
            messagebox.showerror("Recibo", f"Erro ao gerar recibo: {e}", parent=self)

    def excluir_os_selecionada(self):
        selecao = self.tab.selection()
        if not selecao:
            messagebox.showwarning("Atenção", "Selecione uma O.S. para excluir.", parent=self)
            return

        item = self.tab.item(selecao[0], "values")
        os_id = int(item[0])
        cliente = str(item[1] or "")
        if not messagebox.askyesno(
            "Arquivar O.S.",
            f"Arquivar a O.S. {os_id} ({cliente})?\n\n"
            "A O.S. sairá da lista operacional. Os dados e lançamentos financeiros vinculados serão preservados no histórico.",
            parent=self,
        ):
            return

        try:
            movimentos_preservados = arquivar_orcamento_gestao(
                os_id,
                usuario=getattr(self.master, "usuario", ""),
            )
            self.buscar_os()
            self._notificar_dashboard()
            messagebox.showinfo(
                "O.S. arquivada",
                f"A O.S. {os_id} foi arquivada. "
                f"{movimentos_preservados} registro(s) financeiro(s) vinculado(s) foram preservados.",
                parent=self,
            )
        except Exception as exc:
            messagebox.showerror("Erro", f"Não foi possível arquivar a O.S. {os_id}: {exc}", parent=self)

    def selecionar_orcamento(self, event=None):
        selecao = self.tab.selection()
        if not selecao:
            self.dados_os = None
            self.dados_os_precarregados = None
            return

        item = self.tab.item(selecao[0], "values")
        num_os = item[0]

        try:
            reg = carregar_dados_orcamento(int(num_os))
            if reg:
                self.dados_os = (
                    reg["id"], reg["cliente"], reg["equipamento"], reg["defeito"], reg["valor_total"],
                    reg["sinal"], reg["saldo"], reg["status"], reg["data"], reg["resumo_equipamento_defeito"],
                    json.dumps(reg["dados_adicionais"]),
                )
                self.dados_os_precarregados = self._extrair_campos_os(self.dados_os)
            else:
                self.dados_os = None
                self.dados_os_precarregados = None

            if hasattr(self.master, "_ultima_os_contexto"):
                self.master._ultima_os_contexto = self.dados_os

            if not self.dados_os:
                self.lbl_info.configure(text=t("ui_n_o_foi_poss_vel_carregar_os_detalhes_do_or_amento_seleciona"))
                return

            status = (self.dados_os[7] or "").upper()
            dados_auto = self.dados_os_precarregados or {}
            modelo_auto = str(dados_auto.get("equipamento") or self.dados_os[2] or "")
            defeito_auto = str(dados_auto.get("defeito") or self.dados_os[3] or "")
            resumo = (
                f"Nº {self.dados_os[0]}  |  {self.dados_os[1] or ''}  |  "
                f"{modelo_auto} / {defeito_auto}  |  R$ {float(self.dados_os[4] or 0):.2f}  |  {status or '-'}"
            )
            self.lbl_info.configure(text=resumo)
        except Exception as e:
            self.lbl_info.configure(text=f"Erro ao carregar detalhes: {e}")

    def abrir_orcamento_selecionado(self, event=None):
        if event is not None:
            self.selecionar_orcamento()

        if not self.dados_os:
            messagebox.showwarning("Aviso", "Selecione um orçamento na lista.", parent=self)
            return

        try:
            try:
                self.grab_release()
            except Exception:
                pass
            self.destroy()
            janela = tela_os.FrmOS(
                self.master,
                id_orc=self.dados_os[0],
                on_save_callback=self.on_os_update_callback,
                dados_precarregados=self.dados_os_precarregados,
            )
            if hasattr(self.master, "_janela_os_atual"):
                self.master._janela_os_atual = janela
            if hasattr(self.master, "_janela_gestao_os"):
                self.master._janela_gestao_os = None
            if hasattr(self.master, "_ultima_os_contexto"):
                self.master._ultima_os_contexto = self.dados_os
            janela.focus_force()
        except Exception as e:
            messagebox.showerror("Erro", f"Não foi possível abrir o orçamento: {e}", parent=self.master)

    def aprovar_os(self):
        if not self.dados_os:
            messagebox.showwarning("Aviso", "Selecione um orçamento na lista.", parent=self)
            return
        try:
            num_os = self.dados_os[0]
            status_atual = (self.dados_os[7] or "").upper()
            janela = tela_os.FrmOS(self.master, id_orc=num_os)
            janela.focus_force()
            if status_atual == "APROVADO":
                janela.gerar_documento_pdf("ORDEM DE SERVIÇO", dados_os=self.dados_os)
            else:
                messagebox.showinfo(
                    "Aprovação",
                    f"O orçamento {num_os} foi aberto na tela de O.S.\nA aprovação e o lançamento no financeiro devem ser feitos por lá.",
                    parent=self
                )
        except Exception as e:
            messagebox.showerror("Erro", f"Erro ao abrir aprovação: {e}")

    def reprovar_os(self):
        if not self.dados_os:
            messagebox.showwarning("Aviso", "Selecione um orçamento na lista.", parent=self)
            return
        # Fase 6P: reprovar por aqui executa as regras oficiais transacionais
        # (historico REPROVACAO + acompanhamento de abandono + ciclo), sem
        # UPDATE direto de status que contornaria o fluxo oficial.
        try:
            mudar_status_orcamento(int(self.dados_os[0]), "REPROVADO")
        except Exception as exc:
            messagebox.showerror(
                t("msg_titulo_erro", default="Erro"),
                t(
                    "gestao_reprovar_erro",
                    default="Não foi possível reprovar o orçamento: {erro}",
                ).format(erro=exc),
                parent=self,
            )
            return
        messagebox.showwarning("Aviso", "Orçamento marcado como REPROVADO.")
        self.buscar_os()
        self._notificar_dashboard()