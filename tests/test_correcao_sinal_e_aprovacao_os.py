# -*- coding: utf-8 -*-
"""Testes de validação para as correções do Sinal Manual e Aprovação da O.S."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
import uuid
import sqlite3

import config
import tela_os
import gestao_os
from core import os_service, os_repository


class FakeWidget:
    def __init__(self, *_args, **kwargs):
        self.text = kwargs.get("text", "")
        self.command = kwargs.get("command")
        self.state = kwargs.get("state", "normal")
        self.fg_color = kwargs.get("fg_color")
        self.hover_color = kwargs.get("hover_color")

    def pack(self, **_kwargs):
        return None

    def pack_forget(self):
        return None

    def grid(self, **_kwargs):
        return None

    def grid_columnconfigure(self, *_args, **_kwargs):
        return None

    def configure(self, **kwargs):
        for k, v in kwargs.items():
            setattr(self, k, v)

    def bind(self, *_args, **_kwargs):
        return None


class FakeEntry(FakeWidget):
    def __init__(self, *_args, **kwargs):
        super().__init__(**kwargs)
        self.value = "0,00"
        self.bindings = {}
        if hasattr(FakeDialog.current, "entries"):
            FakeDialog.current.entries.append(self)

    def insert(self, _index, value):
        self.value = str(value)

    def delete(self, *_args):
        self.value = ""

    def get(self):
        return self.value

    def bind(self, event, callback):
        self.bindings[event] = callback


class FakeButton(FakeWidget):
    def __init__(self, *_args, **kwargs):
        super().__init__(**kwargs)
        if hasattr(FakeDialog.current, "buttons"):
            FakeDialog.current.buttons.append(self)


class FakeLabel(FakeWidget):
    def __init__(self, *_args, **kwargs):
        super().__init__(**kwargs)
        if hasattr(FakeDialog.current, "labels"):
            FakeDialog.current.labels.append(self)


class FakeDialog(FakeWidget):
    current = None

    def __init__(self, *_args, **kwargs):
        super().__init__(**kwargs)
        self.entries = []
        self.buttons = []
        self.labels = []
        FakeDialog.current = self

    def title(self, *_args):
        pass

    def geometry(self, *_args):
        pass

    def resizable(self, *_args):
        pass

    def attributes(self, *_args):
        pass

    def configure(self, **_kwargs):
        pass

    def grab_set(self):
        pass

    def focus_force(self):
        pass

    def lift(self):
        pass

    def destroy(self):
        pass

    def wait_window(self):
        pass


class TestCorrecaoSinalEAprovacaoOS(unittest.TestCase):

    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute(
            """
            CREATE TABLE orcamentos_aguardo (
                id INTEGER PRIMARY KEY, cliente TEXT, telefone_cliente_whatsapp TEXT,
                equipamento TEXT, defeito TEXT, resumo_equipamento_defeito TEXT,
                valor_total REAL, sinal REAL, saldo REAL, status TEXT, data TEXT,
                itens_detalhes TEXT, dados_adicionais TEXT, status_entrega TEXT DEFAULT 'PENDENTE',
                data_finalizacao TEXT, manutencao_preventiva TEXT
            );
            """
        )
        self.conn.execute(
            """
            CREATE TABLE fluxo_caixa (
                id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT, descricao TEXT,
                tipo TEXT, valor REAL, categoria TEXT, metodo_pagamento TEXT
            );
            """
        )
        self.conn.execute("CREATE TABLE configuracoes (chave TEXT PRIMARY KEY, valor TEXT);")

    def tearDown(self):
        self.conn.close()

    def conexao_teste(self):
        return self.conn

    def test_sinal_manual_preservacao_e_regras(self):
        """Total R$ 150,00, sinal manual R$ 50,00 e saldo restante R$ 100,00.
        Selecionar Pix, Dinheiro ou Cartão não altera esses valores.
        """
        instancia = SimpleNamespace(sinal_manual_val=0.0)

        with patch.multiple(
            tela_os.ctk,
            CTkToplevel=FakeDialog,
            CTkFrame=FakeWidget,
            CTkLabel=FakeLabel,
            CTkButton=FakeButton,
            CTkEntry=FakeEntry,
        ):
            # Chamada com Total = 150.00
            def simular_interacao(dialogo):
                btn_manual = next(b for b in dialogo.buttons if b.text == "Sinal manual")
                btn_manual.command()

                # entries[0] é PIX
                dialogo.entries[0].value = "50,00"
                dialogo.entries[0].bindings["<KeyRelease>"](None)

                # Verifica se sinal_manual_val foi atualizado para 50.0
                self.assertEqual(instancia.sinal_manual_val, 50.0)

                # Procura o label de saldo restante
                lbl_saldo = next(l for l in dialogo.labels if l.text.startswith("Saldo restante:"))
                self.assertIn("100,00", lbl_saldo.text)

                # Simula alternar para DINHEIRO mantendo sinal manual
                dialogo.entries[0].value = "0,00"
                dialogo.entries[1].value = "50,00"
                dialogo.entries[1].bindings["<KeyRelease>"](None)
                self.assertEqual(instancia.sinal_manual_val, 50.0)
                self.assertIn("100,00", lbl_saldo.text)

                # Simula alternar para CARTAO mantendo sinal manual
                dialogo.entries[1].value = "0,00"
                dialogo.entries[2].value = "50,00"
                dialogo.entries[2].bindings["<KeyRelease>"](None)
                self.assertEqual(instancia.sinal_manual_val, 50.0)
                self.assertIn("100,00", lbl_saldo.text)

                # Volta para PIX e confirma
                dialogo.entries[2].value = "0,00"
                dialogo.entries[0].value = "50,00"
                dialogo.entries[0].bindings["<KeyRelease>"](None)

                btn_confirmar = next(b for b in dialogo.buttons if b.text == tela_os.t("btn_confirmar"))
                self.assertEqual(btn_confirmar.state, "normal")
                btn_confirmar.command()

            with patch.object(FakeDialog, "wait_window", simular_interacao):
                escolha = tela_os.FrmOS._selecionar_pagamento_simples(
                    instancia, 150.0, saldo_devido=150.0
                )

            self.assertIsNotNone(escolha)
            self.assertEqual(escolha["pagamentos"], [("PIX", 50.0)])
            self.assertEqual(escolha["metodo"], "PIX")
            self.assertEqual(instancia.sinal_manual_val, 50.0)

    def test_montar_payload_os_com_sinal_manual_efetivo(self):
        """Garante que o sinal manual de R$ 50,00 e saldo de R$ 100,00 chegam ao payload."""
        equipamentos = [
            {"equipamento": "CARRETILHA TESTE", "defeito": "REVISAO", "itens": [["Peca", 1, "150.00", "150.00", "ATIVO"]]}
        ]
        payload = os_service.montar_payload_os(
            os_id=601,
            cliente="CLIENTE TESTE",
            telefone="11999999999",
            endereco="Rua Teste, 123",
            equipamentos=equipamentos,
            status="APROVADO",
            forma_pagamento="manual",
            sinal_efetivo=50.0,
            metodo_pagamento="PIX",
        )
        self.assertEqual(payload["total"], 150.0)
        self.assertEqual(payload["sinal"], 50.0)
        self.assertEqual(payload["saldo"], 100.0)
        self.assertEqual(payload["metodo_pagamento"], "PIX")

    def test_aprovacao_os_sem_name_error_dados(self):
        """Testa o fluxo de aprovação e geração de PDF garantindo que NameError: 'dados' não ocorre."""
        # 1. Em gestao_os.py -> aprovar_os
        gestao = SimpleNamespace(
            dados_os=[602, "Cliente", "11999999999", "Carretilha", "Defeito", "Resumo", 150.0, "APROVADO"],
            master=SimpleNamespace(),
        )
        with patch.object(gestao_os.tela_os, "FrmOS") as MockFrmOS:
            mock_janela = Mock()
            MockFrmOS.return_value = mock_janela
            gestao_os.FrmGestaoOrcamentos.aprovar_os(gestao)
            mock_janela.gerar_documento_pdf.assert_called_once_with("ORDEM DE SERVIÇO", dados_os=gestao.dados_os)

        # 2. Em tela_os.py -> gerar_pdf_fiel não pode lançar NameError com dados_os dict ou None
        janela_os = SimpleNamespace(
            num_oc=602,
            tipo_documento="ORDEM DE SERVIÇO",
            logo_oficina="",
            logo_patrocinador="",
            nome_oficina="OFICINA",
            telefone_oficina="1123030407",
            endereco_oficina="ENDERECO",
            _salvar_equipamento_ativo=Mock(),
            os_equipamentos=[],
            txt_cliente=Mock(get=Mock(return_value="CLIENTE")),
            txt_fone=Mock(get=Mock(return_value="11999999999")),
            txt_end_cliente=Mock(get=Mock(return_value="ENDERECO")),
            txt_equip=Mock(get=Mock(return_value="CARRETILHA")),
            txt_defeito=Mock(get=Mock(return_value="DEFEITO")),
            txt_obs=Mock(get=Mock(return_value="")),
            txt_prazo=Mock(get=Mock(return_value="7 dias")),
            ent_opcional=Mock(get=Mock(return_value="0")),
            ent_frete=Mock(get=Mock(return_value="0")),
            ent_desc=Mock(get=Mock(return_value="0")),
            check_capa=Mock(get=Mock(return_value="NÃO")),
            check_linha=Mock(get=Mock(return_value="NÃO")),
            check_manivela=Mock(get=Mock(return_value="SIM")),
            check_caixa=Mock(get=Mock(return_value="NÃO")),
            tab=Mock(get_children=Mock(return_value=[])),
            _parse_valor=lambda val, default=0.0: float(val or default),
            _normalizar_status_item=lambda st: str(st or "ATIVO").upper(),
            _normalizar_forma_pagamento=lambda f: str(f or "50%_sinal"),
            sinal_manual_val=50.0,
            _ultimos_dados_salvos={"total": 150.0, "sinal": 50.0, "saldo": 100.0, "metodo_pagamento": "PIX"},
        )

        with patch("tela_os.canvas.Canvas") as MockCanvas, \
             patch("tela_os.get_db_connection", self.conexao_teste):
            mock_canvas_inst = Mock()
            mock_canvas_inst.stringWidth.return_value = 50.0
            MockCanvas.return_value = mock_canvas_inst
            # Executa sem exceção:
            tela_os.FrmOS.gerar_pdf_fiel(
                janela_os,
                "caminho_fake.pdf",
                tipo_documento="ORDEM DE SERVIÇO",
                condicao_pagamento="manual",
                dados_os={"total": 150.0, "sinal": 50.0, "saldo": 100.0, "metodo_pagamento": "PIX"},
            )

    def test_dialogo_confirmacao_aprovacao_toggle_personalizado_callback(self):
        """Garante que o callback _toggle_personalizado aceita 3 argumentos do trace_add do Tkinter."""
        janela_os = SimpleNamespace(num_oc=701)

        class FakeVar:
            def __init__(self, value="6_meses"):
                self.val = value
                self.callbacks = []

            def get(self):
                return self.val

            def set(self, v):
                self.val = v
                for cb in self.callbacks:
                    # O trace_add do Tkinter envia 3 argumentos: (var_name, index, mode)
                    cb("PY_VAR0", "", "w")

            def trace_add(self, mode, callback):
                self.callbacks.append(callback)

        class FakeRadio(FakeWidget):
            def __init__(self, *_args, **kwargs):
                super().__init__(**kwargs)
                self.variable = kwargs.get("variable")
                self.value = kwargs.get("value")
                if hasattr(FakeDialog.current, "buttons"):
                    FakeDialog.current.buttons.append(self)

        with patch.multiple(
            tela_os.ctk,
            CTkToplevel=FakeDialog,
            CTkFrame=FakeWidget,
            CTkLabel=FakeLabel,
            CTkButton=FakeButton,
            CTkEntry=FakeEntry,
            CTkRadioButton=FakeRadio,
            StringVar=FakeVar,
        ):
            def simular(dialogo):
                # Encontra o botão Personalizado e simula a troca de valor do StringVar
                radio_pers = next(r for r in dialogo.buttons if getattr(r, "value", None) == "personalizado")
                # Altera o StringVar disparando o trace_add com 3 argumentos
                radio_pers.variable.set("personalizado")
                # Fecha o diálogo
                dialogo.destroy()

            with patch.object(FakeDialog, "wait_window", simular):
                res = tela_os.FrmOS._dialogo_confirmacao_aprovacao(janela_os)
                # Não deve ter lançado TypeError ao acionar o trace_add com 3 argumentos
                self.assertIsNone(res)

    def test_botao_permanente_whatsapp_removido(self):
        """Garante que o botão permanente de WhatsApp foi removido da barra de botões."""
        import inspect
        src = inspect.getsource(gestao_os.FrmGestaoOrcamentos.__init__)
        self.assertNotIn("btn_whatsapp_pronto", src)
        self.assertNotIn("mensagem_pronta_retirada", src)

    def test_finalizacao_os_pergunta_mensagem_confirmada_e_recusada(self):
        """Ao finalizar a O.S., pergunta se deseja preparar a mensagem.
        Se confirmado, abre a mensagem pronta para revisão.
        Se recusado, mantém a O.S. finalizada normalmente.
        """
        # Insere O.S. no banco de teste
        self.conn.execute(
            """
            INSERT INTO orcamentos_aguardo
            (id, cliente, telefone_cliente_whatsapp, equipamento, defeito, valor_total, sinal, saldo, status, data)
            VALUES (801, 'João da Silva', '11988887777', 'Molinete', 'Barulho', 100.0, 50.0, 50.0, 'EM ANDAMENTO', '18/11/2026')
            """
        )

        instancia = SimpleNamespace(
            dados_os=[801, "João da Silva", "11988887777", "Molinete", "Barulho", "", 100.0, "EM ANDAMENTO"],
            master=SimpleNamespace(),
            buscar_os=Mock(),
            _notificar_dashboard=Mock(),
            mensagem_pronta_retirada=Mock(),
            tab=Mock(
                selection=Mock(return_value=["item_1"]),
                item=Mock(return_value=[801, "João da Silva", "Molinete", "Barulho", "100.00", "50.00", "50.00", "EM ANDAMENTO", "18/11/2026"]),
            ),
        )

        class FakeVarFinalizado:
            def __init__(self, value="FINALIZADO"):
                self.val = "FINALIZADO"
            def get(self):
                return "FINALIZADO"
            def set(self, v):
                self.val = v

        # 1. Teste de Recusa (askyesno = False)
        instancia.mensagem_pronta_retirada.reset_mock()
        with patch("gestao_os.get_db_connection", self.conexao_teste), \
             patch("core.os_repository.garantir_colunas_orcamentos_aguardo"):

            # Executa alterar_status_os
            with patch.multiple(
                gestao_os.ctk,
                CTkToplevel=FakeDialog,
                CTkFrame=FakeWidget,
                CTkLabel=FakeLabel,
                CTkButton=FakeButton,
                CTkOptionMenu=FakeWidget,
                StringVar=FakeVarFinalizado,
            ), patch("gestao_os.messagebox.askyesno", return_value=False) as mock_ask_recusa:
                gestao_os.FrmGestaoOrcamentos.alterar_status_orcamento(instancia)
                btn_aplicar = next(b for b in FakeDialog.current.buttons if getattr(b, "text", "") == gestao_os.t("ui_aplicar_status"))
                btn_aplicar.command()

            # Verifica se perguntou
            self.assertTrue(mock_ask_recusa.called)
            # Como recusou, mensagem_pronta_retirada NÃO deve ter sido chamada
            instancia.mensagem_pronta_retirada.assert_not_called()

            # Mas a O.S. FOI FINALIZADA no banco
            cur = self.conn.cursor()
            cur.execute("SELECT status, data_finalizacao FROM orcamentos_aguardo WHERE id = 801")
            row = cur.fetchone()
            self.assertEqual(row[0], "FINALIZADO")
            self.assertIsNotNone(row[1])

        # 2. Teste de Confirmação (askyesno = True)
        self.conn.execute("UPDATE orcamentos_aguardo SET status = 'EM ANDAMENTO' WHERE id = 801")
        instancia.mensagem_pronta_retirada.reset_mock()
        with patch("gestao_os.get_db_connection", self.conexao_teste), \
             patch("core.os_repository.garantir_colunas_orcamentos_aguardo"):

            with patch.multiple(
                gestao_os.ctk,
                CTkToplevel=FakeDialog,
                CTkFrame=FakeWidget,
                CTkLabel=FakeLabel,
                CTkButton=FakeButton,
                CTkOptionMenu=FakeWidget,
                StringVar=FakeVarFinalizado,
            ), patch("gestao_os.messagebox.askyesno", return_value=True) as mock_ask_conf:
                gestao_os.FrmGestaoOrcamentos.alterar_status_orcamento(instancia)
                btn_aplicar = next(b for b in FakeDialog.current.buttons if getattr(b, "text", "") == gestao_os.t("ui_aplicar_status"))
                btn_aplicar.command()

            self.assertTrue(mock_ask_conf.called)
            # Como confirmou, mensagem_pronta_retirada DEVE ser chamada
            instancia.mensagem_pronta_retirada.assert_called_once_with(os_id=801, cliente="João da Silva")

    def test_conteudo_mensagem_pronta_retirada(self):
        """Verifica a montagem da mensagem: 'Olá, pescador, [cliente]!', O.S., data/hora e nome da oficina."""
        self.conn.execute(
            """
            INSERT INTO orcamentos_aguardo
            (id, cliente, telefone_cliente_whatsapp, equipamento, defeito, valor_total, sinal, saldo, status, data, data_finalizacao, manutencao_preventiva)
            VALUES (802, 'Carlos Silva', '11977776666', 'Vara', 'Passador', 120.0, 60.0, 60.0, 'FINALIZADO', '18/11/2026', '18/11/2026', '{"manutencao": {"data_hora_finalizacao": "2026-11-18 10:30:00"}}')
            """
        )

        instancia = SimpleNamespace(
            dados_os=[802, "Carlos Silva", "11977776666", "Vara", "Passador", "", 120.0, "FINALIZADO"],
            master=SimpleNamespace(),
        )

        class FakeTextbox(FakeWidget):
            def __init__(self, *_args, **kwargs):
                super().__init__(**kwargs)
                self.text_content = ""

            def insert(self, _index, value):
                self.text_content = str(value)

        with patch("gestao_os.get_db_connection", self.conexao_teste), \
             patch("dados_oficina.obter_dados_oficina", return_value={"nome_oficina": "Oficina do Pescador FRS"}), \
             patch.multiple(
                 gestao_os.ctk,
                 CTkToplevel=FakeDialog,
                 CTkFrame=FakeWidget,
                 CTkLabel=FakeLabel,
                 CTkButton=FakeButton,
                 CTkTextbox=FakeTextbox,
             ):
            captura_msg = {}
            def simular_revisao(janela):
                # Procura a caixa de texto
                txt = next(w for w in FakeDialog.current.labels if isinstance(w, FakeTextbox) or hasattr(w, "text_content"))
                captura_msg["texto"] = txt.text_content
                janela.destroy()

            # Armazena o widget textbox no diálogo
            old_tb_init = FakeTextbox.__init__
            def tb_init(self, *a, **kw):
                old_tb_init(self, *a, **kw)
                FakeDialog.current.labels.append(self)
            with patch.object(FakeTextbox, "__init__", tb_init), \
                 patch.object(FakeDialog, "wait_window", simular_revisao):
                gestao_os.FrmGestaoOrcamentos.mensagem_pronta_retirada(instancia, os_id=802, cliente="Carlos Silva")

            texto = captura_msg.get("texto", "")
            self.assertIn("Olá, pescador, Carlos Silva!", texto)
            self.assertIn("Ordem de Serviço nº 802", texto)
            self.assertIn("finalizada no dia 18/11/2026 às 10:30:00", texto)
            self.assertIn("Seu equipamento está pronto e aguardando sua retirada.", texto)
            self.assertIn("Oficina do Pescador FRS", texto)


if __name__ == "__main__":
    unittest.main()
