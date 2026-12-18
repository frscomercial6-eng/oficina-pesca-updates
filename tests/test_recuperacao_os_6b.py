# -*- coding: utf-8 -*-
"""Testes da recuperacao 6B: sinal manual ao lado de 100% na entrega e sidebar."""

import sqlite3
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import MethodType, SimpleNamespace
from unittest.mock import patch

import tela_os
import util_recibo
from core import os_repository, os_service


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
            FakeLabel.current_labels.append(self)


class FakeDialog(FakeWidget):
    current = None

    def __init__(self, *_args, **kwargs):
        super().__init__(**kwargs)
        FakeLabel.current_labels = []
        self.entries = []
        self.buttons = []
        self.labels = FakeLabel.current_labels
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


def _executar_dialogo(instancia, interacao, total=350.0, saldo=350.0):
    with patch.multiple(
        tela_os.ctk,
        CTkToplevel=FakeDialog,
        CTkFrame=FakeWidget,
        CTkLabel=FakeLabel,
        CTkButton=FakeButton,
        CTkEntry=FakeEntry,
    ):
        with patch.object(FakeDialog, "wait_window", interacao):
            return tela_os.FrmOS._selecionar_pagamento_simples(
                instancia, total, saldo_devido=saldo
            )


def _btn_confirmar(dialogo):
    return next(b for b in dialogo.buttons if b.text == tela_os.t("btn_confirmar"))


class TestSinalManual6B(unittest.TestCase):
    def test_manual_pix_50_cartao_100_total_350(self):
        instancia = SimpleNamespace(sinal_manual_val=0.0)

        def simular(dialogo):
            btn_entrega = next(
                b for b in dialogo.buttons if b.text == tela_os.t("ui_100_na_entrega")
            )
            btn_manual = next(b for b in dialogo.buttons if b.text == "Sinal manual")
            self.assertIsNotNone(btn_entrega)
            btn_manual.command()

            dialogo.entries[0].value = "50,00"
            dialogo.entries[0].bindings["<KeyRelease>"](None)
            dialogo.entries[2].value = "100,00"
            dialogo.entries[2].bindings["<KeyRelease>"](None)

            lbl_saldo = next(
                l for l in dialogo.labels if l.text.startswith("Saldo restante:")
            )
            self.assertIn("200,00", lbl_saldo.text)
            btn_confirmar = _btn_confirmar(dialogo)
            self.assertEqual(btn_confirmar.state, "normal")
            btn_confirmar.command()

        escolha = _executar_dialogo(instancia, simular)
        self.assertIsNotNone(escolha)
        self.assertEqual(escolha["condicao"], "manual")
        self.assertEqual(
            escolha["pagamentos"], [("PIX", 50.0), ("CARTÃO", 100.0)]
        )
        self.assertEqual(escolha["metodo"], "MISTO")
        self.assertTrue(escolha.get("operation_id"))
        self.assertEqual(instancia.sinal_manual_val, 150.0)

    def test_manual_correcao_remocao_antes_de_confirmar(self):
        instancia = SimpleNamespace(sinal_manual_val=0.0)

        def simular(dialogo):
            next(b for b in dialogo.buttons if b.text == "Sinal manual").command()
            dialogo.entries[0].value = "50,00"
            dialogo.entries[0].bindings["<KeyRelease>"](None)
            # Remocao da parcela PIX (zerar) e correcao para DINHEIRO+CARTAO.
            dialogo.entries[0].value = "0,00"
            dialogo.entries[0].bindings["<KeyRelease>"](None)
            dialogo.entries[1].value = "30,00"
            dialogo.entries[1].bindings["<KeyRelease>"](None)
            dialogo.entries[2].value = "100,00"
            dialogo.entries[2].bindings["<KeyRelease>"](None)

            lbl_saldo = next(
                l for l in dialogo.labels if l.text.startswith("Saldo restante:")
            )
            self.assertIn("220,00", lbl_saldo.text)
            btn_confirmar = _btn_confirmar(dialogo)
            self.assertEqual(btn_confirmar.state, "normal")
            btn_confirmar.command()

        escolha = _executar_dialogo(instancia, simular)
        self.assertEqual(
            escolha["pagamentos"], [("DINHEIRO", 30.0), ("CARTÃO", 100.0)]
        )
        self.assertEqual(instancia.sinal_manual_val, 130.0)

    def test_manual_acima_do_saldo_nao_confirma(self):
        instancia = SimpleNamespace(sinal_manual_val=0.0)

        def simular(dialogo):
            next(b for b in dialogo.buttons if b.text == "Sinal manual").command()
            dialogo.entries[0].value = "400,00"
            dialogo.entries[0].bindings["<KeyRelease>"](None)
            self.assertEqual(_btn_confirmar(dialogo).state, "disabled")
            next(b for b in dialogo.buttons if b.text == tela_os.t("btn_cancelar")).command()

        escolha = _executar_dialogo(instancia, simular)
        self.assertIsNone(escolha)

    def test_normalizar_manual_e_entrega(self):
        fake = SimpleNamespace(
            var_pagamento=SimpleNamespace(get=lambda: "50%_sinal")
        )
        normalizar = MethodType(tela_os.FrmOS._normalizar_forma_pagamento, fake)
        self.assertEqual(normalizar("manual"), "manual")
        self.assertEqual(normalizar("SINAL MANUAL"), "manual")
        self.assertEqual(normalizar("100% na entrega"), "100%_entrega")
        self.assertEqual(normalizar("100%_total"), "100%_total")


class TestPersistenciaManual6B(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.executescript(
            """
            CREATE TABLE orcamentos_aguardo (
                id INTEGER PRIMARY KEY, cliente TEXT, telefone_cliente_whatsapp TEXT,
                equipamento TEXT, defeito TEXT, resumo_equipamento_defeito TEXT,
                valor_total REAL, sinal REAL, saldo REAL, status TEXT, data TEXT,
                itens_detalhes TEXT, dados_adicionais TEXT, status_entrega TEXT DEFAULT 'PENDENTE',
                data_entrega TEXT, data_finalizacao TEXT, manutencao_preventiva TEXT
            );
            CREATE TABLE fluxo_caixa (
                id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT, descricao TEXT,
                tipo TEXT, valor REAL, categoria TEXT, metodo_pagamento TEXT
            );
            CREATE TABLE configuracoes (chave TEXT PRIMARY KEY, valor TEXT);
            """
        )
        self.conn.commit()
        self.equipamentos = [
            {
                "equipamento": "CARRETILHA TESTE",
                "defeito": "REVISAO",
                "itens": [["Servico", 1, "1", "350.00", "ATIVO"]],
            }
        ]

    def tearDown(self):
        self.conn.close()

    @contextmanager
    def conexao_teste(self):
        yield self.conn

    def _salvar_manual(self, operation_id):
        with patch.object(
            os_repository, "get_db_connection", self.conexao_teste
        ), patch.object(
            os_service, "enviar_registro_os_central_silencioso", lambda *_a, **_k: None
        ):
            return os_service.salvar_os_completa(
                701,
                "CLIENTE 6B",
                "11999999999",
                "",
                self.equipamentos,
                status="APROVADO",
                forma_pagamento="manual",
                metodo_pagamento="MISTO",
                pagamentos=[("PIX", 50), ("CARTÃO", 100)],
                sinal_efetivo=150.0,
                operation_id=operation_id,
            )

    def test_persistencia_150_recebido_saldo_200_e_duplicidade(self):
        dados = self._salvar_manual("op-6b-1")
        self.assertEqual(dados["total"], 350.0)
        self.assertEqual(dados["sinal"], 150.0)
        self.assertEqual(dados["saldo"], 200.0)

        row = self.conn.execute(
            "SELECT sinal, saldo, status FROM orcamentos_aguardo WHERE id = 701"
        ).fetchone()
        self.assertEqual(row, (150.0, 200.0, "APROVADO"))
        linhas = self.conn.execute(
            "SELECT valor, metodo_pagamento FROM fluxo_caixa ORDER BY id"
        ).fetchall()
        self.assertEqual(linhas, [(50.0, "PIX"), (100.0, "CARTÃO")])

        # Nova tentativa (nova operacao): nao duplica financeiro nem sinal.
        self._salvar_manual("op-6b-2")
        linhas = self.conn.execute(
            "SELECT valor, metodo_pagamento FROM fluxo_caixa ORDER BY id"
        ).fetchall()
        self.assertEqual(linhas, [(50.0, "PIX"), (100.0, "CARTÃO")])
        row = self.conn.execute(
            "SELECT sinal, saldo FROM orcamentos_aguardo WHERE id = 701"
        ).fetchone()
        self.assertEqual(row, (150.0, 200.0))

        # Replay da mesma operacao: nenhum lancamento novo.
        self._salvar_manual("op-6b-1")
        total_fluxo = self.conn.execute(
            "SELECT COUNT(*), SUM(valor) FROM fluxo_caixa"
        ).fetchone()
        self.assertEqual(total_fluxo, (2, 150.0))

    def test_aprovar_os_repasa_sinal_efetivo_manual(self):
        capturado = {}

        def salvar_documento(**kwargs):
            capturado.update(kwargs)
            return {"status": "APROVADO", "dados_adicionais": "{}"}

        fake = SimpleNamespace(
            num_oc=701,
            sinal_manual_val=150.0,
            master=SimpleNamespace(usuario="tester"),
            var_pagamento=SimpleNamespace(
                get=lambda: "50%_sinal", set=lambda _v: None
            ),
            _dialogo_confirmacao_aprovacao=lambda: {
                "canal": "whatsapp",
                "tipo_intervalo": "6_meses",
                "meses": 6,
            },
            _montar_manutencao_preventiva=lambda *_a, **_k: {},
            _selecionar_pagamento_simples=lambda *_a, **_k: {
                "condicao": "manual",
                "pagamentos": [("PIX", 50), ("CARTÃO", 100)],
                "metodo": "MISTO",
                "operation_id": "op-6b-ui",
            },
            salvar_documento=salvar_documento,
            _lancar_financeiro_pos_aprovacao=lambda *_a, **_k: None,
            gerar_documento_pdf=lambda *_a, **_k: None,
            on_save_callback=lambda: None,
        )
        fake._normalizar_forma_pagamento = MethodType(
            tela_os.FrmOS._normalizar_forma_pagamento, fake
        )

        class _Cursor:
            def execute(self, *_a, **_k):
                return None

        @contextmanager
        def conexao_fake():
            yield SimpleNamespace(
                cursor=_Cursor,
                commit=lambda: None,
                rollback=lambda: None,
            )

        with patch.object(tela_os, "get_db_connection", conexao_fake), patch.object(
            tela_os,
            "calcular_saldo_pendente_por_recebimentos",
            return_value=350.0,
        ), patch.object(tela_os, "registrar_historico_os"), patch.object(
            tela_os.messagebox, "showerror"
        ):
            tela_os.FrmOS.aprovar_os(fake, 350.0, "CLIENTE 6B")

        self.assertEqual(capturado.get("forma_de_pagamento"), "manual")
        self.assertEqual(capturado.get("sinal_efetivo"), 150.0)
        self.assertEqual(capturado.get("operation_id"), "op-6b-ui")
        self.assertEqual(capturado.get("metodo_pagamento"), "MISTO")
        self.assertEqual(
            capturado.get("pagamentos_recebidos"), [("PIX", 50), ("CARTÃO", 100)]
        )


class TestSidebar6B(unittest.TestCase):
    def test_botoes_removidos_e_metodos_preservados(self):
        fonte = Path(tela_os.__file__).read_text(encoding="utf-8", errors="ignore")
        inicio = fonte.index("def __init__(self, master")
        fim = fonte.index("def _aplicar_dados_precarregados", inicio)
        sidebar = fonte[inicio:fim]

        self.assertNotIn("btn_imprimir_danfe", sidebar)
        self.assertNotIn("btn_consultar_nota", sidebar)
        self.assertNotIn("btn_recibo_entrada", sidebar)
        self.assertNotIn("self.btn_recibo", sidebar)
        self.assertIn("btn_emitir_nota_fiscal", sidebar)
        self.assertIn("btn_reabrir_os", sidebar)
        self.assertLess(sidebar.index("btn_produtos"), sidebar.index("btn_frete_os"))

        for metodo in (
            "consultar_nota_fiscal",
            "imprimir_danfe_fiscal",
            "gerar_recibo_entrada",
            "emitir_nota_fiscal",
        ):
            self.assertTrue(hasattr(tela_os.FrmOS, metodo), metodo)

    def test_botao_manual_no_frame_das_condicoes(self):
        fonte = Path(tela_os.__file__).read_text(encoding="utf-8", errors="ignore")
        inicio = fonte.index("def _selecionar_pagamento_simples")
        fim = fonte.index("def _dialogo_confirmacao_aprovacao", inicio)
        dialogo = fonte[inicio:fim]
        self.assertIn('CTkButton(f_cond, text=t("ui_sinal_manual"', dialogo)
        self.assertIn('escolher_condicao("manual", "Sinal manual")', dialogo)
        self.assertLess(
            dialogo.index("ui_100_na_entrega"),
            dialogo.index('escolher_condicao("manual"'),
        )

    def test_recibo_entrega_e_pdv_preservados(self):
        self.assertTrue(callable(util_recibo.concluir_entrega_os))
        self.assertTrue(callable(util_recibo.gerar_recibo_entrega))
        fonte_pdv = (Path(tela_os.__file__).parent / "pdv.py").read_text(
            encoding="utf-8", errors="ignore"
        )
        self.assertIn("_adicionar_pagamento_atual", fonte_pdv)
        self.assertIn("btn_adicionar_pagamento", fonte_pdv)


if __name__ == "__main__":
    unittest.main()
