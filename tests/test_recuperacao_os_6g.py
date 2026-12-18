# -*- coding: utf-8 -*-
"""Testes 6G: compartilhamento de orcamento/OS e mensagem de retirada."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from types import MethodType, SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import unquote

import gestao_os
import tela_os
from core.os_service import calcular_proxima_revisao_mp, enviar_registro_os_central_silencioso  # noqa: F401


SCHEMA = """
CREATE TABLE orcamentos_aguardo (
    id INTEGER PRIMARY KEY, cliente TEXT, telefone_cliente_whatsapp TEXT,
    equipamento TEXT, defeito TEXT, resumo_equipamento_defeito TEXT,
    valor_total REAL, sinal REAL, saldo REAL, status TEXT, data TEXT,
    itens_detalhes TEXT, dados_adicionais TEXT, status_entrega TEXT,
    data_finalizacao TEXT, data_entrega TEXT, manutencao_preventiva TEXT
);
CREATE TABLE fluxo_caixa (
    id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT, descricao TEXT,
    tipo TEXT, valor REAL, categoria TEXT, metodo_pagamento TEXT
);
CREATE TABLE historico_os (
    id INTEGER PRIMARY KEY AUTOINCREMENT, os_id INTEGER, status_anterior TEXT,
    status_novo TEXT, acao TEXT, usuario TEXT, data_hora TEXT,
    detalhes TEXT, dados_adicionais TEXT, manutencao_preventiva TEXT,
    documento_tipo TEXT
);
CREATE TABLE configuracoes (chave TEXT PRIMARY KEY, valor TEXT);
"""


def _equipamentos():
    return [
        {
            "equipamento": "CARRETILHA",
            "defeito": "REVISAO",
            "itens": [["Servico", 1, "1", "350.00", "ATIVO"]],
        }
    ]


class FakeWidget:
    def __init__(self, *_args, **kwargs):
        self.text = kwargs.get("text", "")
        self.command = kwargs.get("command")
        self.state = kwargs.get("state", "normal")

    def pack(self, **_kwargs):
        return None

    def grid(self, **_kwargs):
        return None

    def configure(self, **kwargs):
        for k, v in kwargs.items():
            setattr(self, k, v)


class FakeEntry(FakeWidget):
    def __init__(self, *_args, **kwargs):
        super().__init__(**kwargs)
        self.value = ""
        if hasattr(FakeDialog.current, "entries"):
            FakeDialog.current.entries.append(self)

    def insert(self, _index, value):
        self.value = str(value)

    def delete(self, *_args):
        self.value = ""

    def get(self):
        return self.value


class FakeButton(FakeWidget):
    def __init__(self, *_args, **kwargs):
        super().__init__(**kwargs)
        if isinstance(FakeDialog.current, FakeDialog):
            FakeDialog.current.buttons.append(self)


class FakeLabel(FakeWidget):
    def __init__(self, *_args, **kwargs):
        super().__init__(**kwargs)
        if isinstance(FakeDialog.current, FakeDialog):
            FakeDialog.current.labels.append(self)


class FakeTextbox(FakeWidget):
    def __init__(self, *_args, **kwargs):
        super().__init__(**kwargs)
        self.text_content = ""
        if isinstance(FakeDialog.current, FakeDialog):
            FakeDialog.current.labels.append(self)

    def insert(self, _index, value):
        self.text_content = str(value)

    def get(self, *_args):
        return self.text_content


class FakeDialog(FakeWidget):
    current = None

    def __init__(self, *_args, **kwargs):
        super().__init__(**kwargs)
        self.entries = []
        self.buttons = []
        self.labels = []
        self.clipboard = []
        FakeDialog.current = self

    def title(self, *_args):
        pass

    def geometry(self, *_args):
        pass

    def resizable(self, *_args):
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

    def clipboard_clear(self):
        self.clipboard = []

    def clipboard_append(self, valor):
        self.clipboard.append(str(valor))


class FakeVarFinalizado:
    def __init__(self, value="FINALIZADO"):
        self.val = "FINALIZADO"

    def get(self):
        return "FINALIZADO"

    def set(self, v):
        self.val = v


class Base6G(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.conn = sqlite3.connect(
            str(Path(self.tempdir.name) / "os6g.db"), isolation_level=None
        )
        self.addCleanup(self.conn.close)
        self.conn.executescript(SCHEMA)
        self.erros = []

    @contextmanager
    def conexao(self):
        yield self.conn

    def _seed(self, os_id, status, sinal=0.0, saldo=350.0, data_finalizacao=None):
        self.conn.execute(
            "INSERT INTO orcamentos_aguardo"
            " (id, cliente, telefone_cliente_whatsapp, equipamento, defeito, valor_total,"
            "  sinal, saldo, status, data, status_entrega, data_finalizacao, dados_adicionais)"
            " VALUES (?, 'CLIENTE 6G', '11988887777', 'CARRETILHA', 'REVISAO', 350, ?, ?, ?,"
            " '10/12/2026', 'PENDENTE', ?, '{}')",
            (os_id, sinal, saldo, status, data_finalizacao),
        )

    def _linha(self, os_id):
        return self.conn.execute(
            "SELECT status, sinal, saldo, data_finalizacao FROM orcamentos_aguardo WHERE id=?",
            (os_id,),
        ).fetchone()


class TestGerarPreservaStatus(Base6G):
    def _fake_tela(self, os_id, status_documento, tipo_documento):
        fake = SimpleNamespace(
            num_oc=os_id,
            _gerando_orcamento=False,
            status_documento=status_documento,
            tipo_documento=tipo_documento,
            var_pagamento=SimpleNamespace(get=lambda: "manual", set=lambda _v: None),
            os_equipamentos=_equipamentos(),
            txt_cliente=SimpleNamespace(get=lambda *a, **k: "CLIENTE 6G"),
            txt_fone=SimpleNamespace(get=lambda *a, **k: "11988887777"),
            txt_end_cliente=SimpleNamespace(get=lambda *a, **k: ""),
            txt_prazo=SimpleNamespace(get=lambda *a, **k: "7 dias"),
            nome_oficina="OFICINA",
            telefone_oficina="1123030407",
            _salvar_equipamento_ativo=lambda: None,
            _normalizar_telefone_whatsapp=lambda t: t or "",
            atualizar_total=lambda: 350.0,
            on_save_callback=None,
            _reabertura_em_andamento=False,
            sinal_manual_val=150.0,
            clipboard_clear=lambda: None,
            clipboard_append=lambda _v: None,
        )
        fake._normalizar_forma_pagamento = MethodType(
            tela_os.FrmOS._normalizar_forma_pagamento, fake
        )
        fake.atualizar_identificacao_documento = MethodType(
            tela_os.FrmOS.atualizar_identificacao_documento, fake
        )
        fake._oferecer_envio_whatsapp = MethodType(
            tela_os.FrmOS._oferecer_envio_whatsapp, fake
        )
        fake.salvar_documento = MethodType(tela_os.FrmOS.salvar_documento, fake)
        fake._normalizar_telefone_whatsapp = MethodType(
            tela_os.FrmOS._normalizar_telefone_whatsapp, fake
        )
        fake.gerar_documento_pdf = lambda tipo_documento=None, **_k: "/tmp/doc6g.pdf"
        return fake

    def _finalizar(self, fake):
        with patch.object(tela_os, "get_db_connection", self.conexao), patch.object(
            tela_os, "enviar_registro_os_central_silencioso", lambda *_a, **_k: None
        ), patch("core.os_service.enviar_registro_os_central_silencioso", lambda *_a, **_k: None), patch.object(
            tela_os.messagebox, "askyesno", return_value=False
        ), patch.object(
            tela_os.messagebox, "showerror", lambda t, m, **_k: self.erros.append((t, m))
        ):
            tela_os.FrmOS.finalizar_e_abrir_pdf(fake)

    def test_os_aprovada_nao_e_rebaixada_ao_gerar(self):
        self._seed(801, "APROVADO", sinal=150.0, saldo=200.0)
        fake = self._fake_tela(801, "APROVADO", "ORDEM DE SERVIÇO")
        self._finalizar(fake)
        self.assertEqual(self.erros, [])
        self.assertEqual(self._linha(801)[:3], ("APROVADO", 150.0, 200.0))

    def test_reprovado_continua_reprovado_ao_gerar(self):
        self._seed(802, "REPROVADO")
        fake = self._fake_tela(802, "REPROVADO", "ORÇAMENTO REPROVADO")
        self._finalizar(fake)
        self.assertEqual(self._linha(802)[0], "REPROVADO")

    def test_orcamento_novo_nao_vira_os(self):
        fake = self._fake_tela(0, "AGUARDANDO", "ORÇAMENTO")
        self._finalizar(fake)
        self.assertEqual(self.erros, [])
        # Documento novo persiste com o numero corrente da tela (0 neste fake)
        # e permanece ORÇAMENTO no banco apos a geracao.
        self.assertEqual(self._linha(0)[0], "ORÇAMENTO")


class TestOferecerCompartilhamento(Base6G):
    def _fake(self, tipo):
        capturado = {"clipboard": []}
        fake = SimpleNamespace(
            num_oc=901,
            tipo_documento=tipo,
            txt_cliente=SimpleNamespace(get=lambda *a, **k: "CLIENTE 6G"),
            txt_fone=SimpleNamespace(get=lambda *a, **k: "(11) 98888-7777"),
            txt_prazo=SimpleNamespace(get=lambda *a, **k: "7 dias"),
            nome_oficina="OFICINA",
            telefone_oficina="1123030407",
            atualizar_total=lambda: 350.0,
            clipboard_clear=lambda: capturado.update(clipboard=[]),
            clipboard_append=lambda v: capturado["clipboard"].append(str(v)),
        )
        fake._normalizar_telefone_whatsapp = MethodType(
            tela_os.FrmOS._normalizar_telefone_whatsapp, fake
        )
        return fake, capturado

    def test_os_oferece_whatsapp_sem_enviar_e_copia_mensagem(self):
        fake, capturado = self._fake("ORDEM DE SERVIÇO")
        links = []
        with patch.object(
            tela_os.messagebox, "askyesno", side_effect=[True, True]
        ) as ask, patch.object(
            tela_os.webbrowser, "open", lambda link: links.append(link) or True
        ):
            tela_os.FrmOS._oferecer_envio_whatsapp(
                fake, "/tmp/Ordem_de_Servico_901.pdf", "ORDEM DE SERVIÇO"
            )
        self.assertTrue(ask.called)
        self.assertEqual(len(links), 1)
        texto_link = unquote(links[0])
        self.assertIn("wa.me/5511988887777", links[0])
        self.assertIn("Ordem de Serviço nº 901", texto_link)
        self.assertIn("Ordem_de_Servico_901.pdf", texto_link)
        self.assertEqual(len(capturado["clipboard"]), 1)
        self.assertIn("Ordem de Serviço nº 901", capturado["clipboard"][0])
        self.assertIn("CLIENTE 6G", capturado["clipboard"][0])

    def test_orcamento_oferece_e_copia_link(self):
        fake, capturado = self._fake("ORÇAMENTO")
        links = []
        with patch.object(
            tela_os.messagebox, "askyesno", side_effect=[True, True]
        ), patch.object(
            tela_os.webbrowser, "open", lambda link: links.append(link) or True
        ):
            tela_os.FrmOS._oferecer_envio_whatsapp(
                fake, "/tmp/Orcamento_901.pdf", "ORÇAMENTO"
            )
        self.assertIn("Seu orçamento nº 901", unquote(links[0]))
        self.assertTrue(capturado["clipboard"][0].startswith("https://wa.me/"))

    def test_recusar_nao_abre_whatsapp_nem_copia(self):
        fake, capturado = self._fake("ORDEM DE SERVIÇO")
        links = []
        with patch.object(
            tela_os.messagebox, "askyesno", return_value=False
        ), patch.object(
            tela_os.webbrowser, "open", lambda link: links.append(link) or True
        ):
            tela_os.FrmOS._oferecer_envio_whatsapp(
                fake, "/tmp/x.pdf", "ORDEM DE SERVIÇO"
            )
        self.assertEqual(links, [])
        self.assertEqual(capturado["clipboard"], [])

    def test_tipo_reprovado_nao_oferece(self):
        fake, _capturado = self._fake("ORÇAMENTO REPROVADO")
        with patch.object(tela_os.messagebox, "askyesno") as ask:
            tela_os.FrmOS._oferecer_envio_whatsapp(
                fake, "/tmp/x.pdf", "ORÇAMENTO REPROVADO"
            )
        ask.assert_not_called()

    def test_aprovar_oferece_compartilhamento_apos_pdf(self):
        ofertas = []
        fake = SimpleNamespace(
            num_oc=902,
            sinal_manual_val=150.0,
            master=SimpleNamespace(usuario="tester"),
            var_pagamento=SimpleNamespace(get=lambda: "50%_sinal", set=lambda _v: None),
            _dialogo_confirmacao_aprovacao=lambda: {
                "canal": "whatsapp", "tipo_intervalo": "6_meses", "meses": 6,
            },
            _montar_manutencao_preventiva=lambda *_a, **_k: {},
            _selecionar_pagamento_simples=lambda *_a, **_k: {
                "condicao": "manual",
                "pagamentos": [("PIX", 150)],
                "metodo": "PIX",
                "operation_id": "op-6g-aprovar",
            },
            salvar_documento=lambda **_k: {"status": "APROVADO", "dados_adicionais": "{}"},
            _lancar_financeiro_pos_aprovacao=lambda *_a, **_k: None,
            gerar_documento_pdf=lambda *_a, **_k: "/tmp/os902.pdf",
            _oferecer_envio_whatsapp=lambda caminho, tipo=None: ofertas.append((caminho, tipo)),
            on_save_callback=lambda: None,
        )
        fake._normalizar_forma_pagamento = MethodType(
            tela_os.FrmOS._normalizar_forma_pagamento, fake
        )

        class _Cursor:
            # Contrato minimo de cursor para os fluxos de aprovacao/ciclo/
            # reversao (Fase 6P): nenhum acompanhamento cadastrado.
            rowcount = 0

            def execute(self, *_a, **_k):
                return None

            def fetchone(self, *_a, **_k):
                return None

            def fetchall(self, *_a, **_k):
                return []

        @contextmanager
        def conexao_fake():
            yield SimpleNamespace(cursor=_Cursor, commit=lambda: None, rollback=lambda: None)

        with patch.object(tela_os, "get_db_connection", conexao_fake), patch.object(
            tela_os, "calcular_saldo_pendente_por_recebimentos", return_value=350.0
        ), patch.object(tela_os, "registrar_historico_os"), patch.object(
            tela_os.messagebox, "showerror"
        ):
            tela_os.FrmOS.aprovar_os(fake, 350.0, "CLIENTE 6G")
        self.assertEqual(ofertas, [("/tmp/os902.pdf", "ORDEM DE SERVIÇO")])


class TestRetiradaGestao(Base6G):
    def _seed_aprovacao(self, os_id, tipo="6_meses", meses=None):
        mp = {
            "aprovacao": {"data_hora": "2026-12-10 09:00:00", "canal": "whatsapp"},
            "manutencao": {"tipo_intervalo": tipo, "meses": meses},
        }
        self.conn.execute(
            "INSERT INTO historico_os"
            " (os_id, status_novo, acao, data_hora, manutencao_preventiva)"
            " VALUES (?, 'APROVADO', 'APROVACAO', '2026-12-10 09:00:00', ?)",
            (os_id, json.dumps(mp, ensure_ascii=False)),
        )

    def _instancia(self, os_id):
        instancia = SimpleNamespace(
            master=SimpleNamespace(usuario="tester"),
            buscar_os=Mock(),
            _notificar_dashboard=Mock(),
            tab=Mock(
                selection=Mock(return_value=["item_1"]),
                item=Mock(return_value=[os_id, "CLIENTE 6G", "CARRETILHA", "REVISAO", "350.00", "150.00", "200.00", "EM ANDAMENTO", "10/12/2026"]),
            ),
        )
        instancia.mensagem_pronta_retirada = MethodType(
            gestao_os.FrmGestaoOrcamentos.mensagem_pronta_retirada, instancia
        )
        return instancia

    def _executar_alterar(self, instancia, aceitar_mensagem):
        capturado = {"erros": []}

        def simular(dialogo):
            botoes = FakeDialog.current.buttons
            aplicar = next(
                (b for b in botoes if getattr(b, "text", "") == gestao_os.t("ui_aplicar_status")),
                None,
            )
            if aplicar is not None and not capturado.get("aplicar_invocado"):
                capturado["aplicar_invocado"] = True
                aplicar.command()
                return
            textbox = next(
                (w for w in FakeDialog.current.labels if hasattr(w, "text_content")), None
            )
            if textbox is not None:
                capturado["texto"] = textbox.text_content
                capturado["botoes"] = [b.text for b in FakeDialog.current.buttons]
                capturado["dialogo"] = FakeDialog.current
                dialogo.destroy()

        links = []
        with patch("gestao_os.get_db_connection", self.conexao), patch(
            "core.os_repository.garantir_colunas_orcamentos_aguardo"
        ), patch(
            "gestao_os.messagebox.askyesno", return_value=aceitar_mensagem
        ), patch(
            "dados_oficina.obter_dados_oficina",
            return_value={"nome_oficina": "Oficina do Pescador FRS"},
        ), patch.object(gestao_os.webbrowser, "open", lambda link: links.append(link) or True), patch.object(
            gestao_os.messagebox, "showerror", lambda t, m, **_k: capturado["erros"].append((t, m))
        ), patch.multiple(
            gestao_os.ctk,
            CTkToplevel=FakeDialog,
            CTkFrame=FakeWidget,
            CTkLabel=FakeLabel,
            CTkButton=FakeButton,
            CTkTextbox=FakeTextbox,
            CTkOptionMenu=FakeWidget,
            StringVar=FakeVarFinalizado,
        ), patch.object(FakeDialog, "wait_window", simular):
            gestao_os.FrmGestaoOrcamentos.alterar_status_orcamento(instancia)
            if not capturado.get("aplicar_invocado"):
                capturado["aplicar_invocado"] = True
                btn_aplicar = next(
                    b for b in FakeDialog.current.buttons
                    if getattr(b, "text", "") == gestao_os.t("ui_aplicar_status")
                )
                btn_aplicar.command()
        capturado["links"] = links
        return capturado

    def test_finaliza_atualiza_antes_e_monta_mensagem_com_proxima(self):
        self._seed(901, "EM ANDAMENTO", sinal=150.0, saldo=200.0)
        self._seed_aprovacao(901)
        hoje = datetime.now().strftime("%d/%m/%Y")
        proxima = calcular_proxima_revisao_mp("6_meses", None, hoje)

        capturado = self._executar_alterar(self._instancia(901), True)

        self.assertEqual(self._linha(901)[0], "FINALIZADO")
        self.assertEqual(self._linha(901)[3], hoje)
        texto = capturado.get("texto", "")
        self.assertIn(f"finalizada no dia {hoje}", texto)
        self.assertIn(f"Próxima revisão preventiva: {proxima}", texto)
        self.assertIn("WhatsApp", capturado.get("botoes", []))
        self.assertIn("Copiar mensagem", capturado.get("botoes", []))

        hist = self.conn.execute(
            "SELECT manutencao_preventiva FROM historico_os WHERE os_id=901 AND acao='FINALIZACAO'"
        ).fetchall()
        self.assertEqual(len(hist), 1)
        mp = json.loads(hist[0][0])
        self.assertEqual(mp["manutencao"]["proxima_revisao"], proxima)
        self.assertTrue(mp["manutencao"]["data_hora_finalizacao"])

        # Copiar e WhatsApp funcionais a partir dos botoes do dialogo.
        dialogo = capturado["dialogo"]
        btn_copiar = next(b for b in dialogo.buttons if b.text == "Copiar mensagem")
        btn_copiar.command()
        self.assertEqual(dialogo.clipboard, [texto])
        btn_wa = next(b for b in dialogo.buttons if b.text == "WhatsApp")
        with patch.object(gestao_os.messagebox, "showwarning"), patch.object(
            gestao_os.webbrowser, "open", lambda link: capturado["links"].append(link) or True
        ):
            btn_wa.command()
        self.assertTrue(capturado["links"][0].startswith("https://wa.me/5511988887777?text="))

    def test_finalizacao_repetida_nao_duplica(self):
        self._seed(902, "EM ANDAMENTO", sinal=150.0, saldo=200.0)
        self._seed_aprovacao(902, tipo="12_meses")
        self._executar_alterar(self._instancia(902), False)
        data1 = self._linha(902)[3]

        capturado2 = self._executar_alterar(self._instancia(902), True)
        self.assertEqual(self._linha(902)[0], "FINALIZADO")
        self.assertEqual(self._linha(902)[3], data1)
        self.assertIn(f"finalizada no dia {data1}", capturado2.get("texto", ""))
        total_hist = self.conn.execute(
            "SELECT COUNT(*) FROM historico_os WHERE os_id=902 AND acao='FINALIZACAO'"
        ).fetchone()[0]
        self.assertEqual(total_hist, 1)

    def test_sem_recomendacao_sem_proxima(self):
        self._seed(903, "EM ANDAMENTO")
        self._seed_aprovacao(903, tipo="sem_recomendacao")
        capturado = self._executar_alterar(self._instancia(903), True)
        self.assertNotIn("Próxima revisão preventiva", capturado.get("texto", ""))
        mp = json.loads(
            self.conn.execute(
                "SELECT manutencao_preventiva FROM historico_os WHERE os_id=903 AND acao='FINALIZACAO'"
            ).fetchone()[0]
        )
        self.assertIsNone(mp["manutencao"]["proxima_revisao"])

    def test_recusar_mensagem_finaliza_sem_mensagem(self):
        self._seed(904, "EM ANDAMENTO")
        self._seed_aprovacao(904)
        instancia = self._instancia(904)
        mock_msg = Mock(wraps=instancia.mensagem_pronta_retirada)
        instancia.mensagem_pronta_retirada = mock_msg
        capturado = self._executar_alterar(instancia, False)
        mock_msg.assert_not_called()
        self.assertEqual(capturado.get("texto", ""), "")
        self.assertEqual(capturado.get("erros"), [])
        self.assertEqual(self._linha(904)[0], "FINALIZADO")

    def test_mensagem_legada_coluna_mp_calcula_proxima(self):
        self._seed(905, "FINALIZADO", sinal=60.0, saldo=60.0, data_finalizacao="18/11/2026")
        self.conn.execute(
            "UPDATE orcamentos_aguardo SET manutencao_preventiva=? WHERE id=905",
            (json.dumps({"manutencao": {
                "data_hora_finalizacao": "2026-11-18 10:30:00",
                "tipo_intervalo": "12_meses", "meses": None,
            }}),),
        )
        instancia = SimpleNamespace(master=SimpleNamespace())
        capturado = {}

        def simular(dialogo):
            textbox = next(
                w for w in FakeDialog.current.labels if hasattr(w, "text_content")
            )
            capturado["texto"] = textbox.text_content
            dialogo.destroy()

        with patch("gestao_os.get_db_connection", self.conexao), patch(
            "dados_oficina.obter_dados_oficina",
            return_value={"nome_oficina": "Oficina do Pescador FRS"},
        ), patch.multiple(
            gestao_os.ctk,
            CTkToplevel=FakeDialog,
            CTkFrame=FakeWidget,
            CTkLabel=FakeLabel,
            CTkButton=FakeButton,
            CTkTextbox=FakeTextbox,
        ), patch.object(FakeDialog, "wait_window", simular):
            gestao_os.FrmGestaoOrcamentos.mensagem_pronta_retirada(
                instancia, os_id=905, cliente="Carlos Silva"
            )
        self.assertIn("finalizada no dia 18/11/2026 às 10:30:00", capturado["texto"])
        self.assertIn("Próxima revisão preventiva: 18/11/2027", capturado["texto"])


if __name__ == "__main__":
    unittest.main()
