# -*- coding: utf-8 -*-
import os
import sys
import sqlite3
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

import pdv
from core.logistica.acesso import LicencaLogisticaInativa


def _isolar_preflight_fiscal_pdv(monkeypatch):
    from configuracao_fiscal import ConfiguracaoFiscal

    monkeypatch.setattr(
        pdv,
        "carregar_configuracao_fiscal",
        lambda: ConfiguracaoFiscal(parametros_gerais={}),
    )
    monkeypatch.setattr(pdv, "validar_pre_emissao_nota", lambda **_kwargs: [])
    monkeypatch.setattr(pdv, "obter_cliente_por_id", lambda _cliente_id: None)
    monkeypatch.setattr(
        pdv, "obter_cliente_por_nome_telefone", lambda *_args: None
    )


def test_retorno_fiscal_so_confirma_autorizacao_sefaz_com_protocolo():
    assert pdv._retorno_nfe_autorizada({"ok": True, "status": "monitor_ok"}) is False
    assert pdv._retorno_nfe_autorizada({"ok": True, "cStat": "103", "nRec": "123"}) is False
    assert pdv._retorno_nfe_autorizada({"ok": True, "cStat": "100"}) is False
    assert pdv._retorno_nfe_autorizada({"ok": True, "cStat": "100", "nProt": "123"}) is True
    assert pdv._retorno_nfe_autorizada(
        {"ok": True, "monitor": {"resposta": "[NFE28] CStat=150 XMotivo=Autorizado NProt=456"}}
    ) is True


class FakePDV:
    _total_itens = pdv.FrmPDV._total_itens
    _total_desconto = pdv.FrmPDV._total_desconto
    _total_liquido = pdv.FrmPDV._total_liquido

    def __init__(self, frete=0):
        self._carrinho = [
            {"total_item": 100},
            {"total_item": 50},
        ]
        self.ent_desconto = type("E", (), {"get": lambda self: "10"})()
        self._frete_cobrado = frete


def test_total_liquido_soma_frete():
    assert FakePDV(frete=0)._total_liquido() == 140
    assert FakePDV(frete=20)._total_liquido() == 160


def test_frete_negativo_nao_e_aplicado():
    objeto = FakePDV(frete=-5)
    assert objeto._total_liquido() == 140


class Campo:
    def __init__(self, valor="0"):
        self.valor = valor

    def get(self):
        return self.valor

    def delete(self, *_args):
        self.valor = ""

    def insert(self, _inicio, valor):
        self.valor = str(valor)


def _fake_pdv():
    objeto = SimpleNamespace(
        _frete_envio_id=None,
        _frete_cotacao=None,
        _frete_modalidade="RETIRADA",
        _frete_cobrado=0,
        _frete_operation_id=None,
        _operacao_venda_id="draft-pdv-ui",
        _frete_claim_owner="owner-pdv-ui",
        _frete_claim_token="",
        _frete_claim_version=0,
        _carrinho=[],
        _pagamentos=[],
        _metodo_pagamento="DINHEIRO",
        _orcamento_vinculado={"cliente": "Cliente PDV"},
        _frete_cliente=None,
        _frete_destinatario=None,
        ent_frete=Campo(),
        ent_desconto=Campo(),
        _atualizar_resumo=Mock(),
    )
    objeto._cotar_frete_pdv = pdv.FrmPDV._cotar_frete_pdv.__get__(objeto)
    objeto._contratar_frete_pdv = pdv.FrmPDV._contratar_frete_pdv.__get__(
        objeto
    )
    objeto._snapshot_rascunho_pdv = (
        pdv.FrmPDV._snapshot_rascunho_pdv.__get__(objeto)
    )
    objeto._recuperar_frete_pdv = (
        pdv.FrmPDV._recuperar_frete_pdv.__get__(objeto)
    )
    objeto._rotulo_cliente_destinatario_frete = (
        pdv.FrmPDV._rotulo_cliente_destinatario_frete.__get__(objeto)
    )
    objeto._destinatario_de_cliente_pdv = (
        pdv.FrmPDV._destinatario_de_cliente_pdv.__get__(objeto)
    )
    objeto._abrir_cliente_frete_pdv = (
        pdv.FrmPDV._abrir_cliente_frete_pdv.__get__(objeto)
    )
    objeto._formatar_endereco_destinatario = (
        pdv.FrmPDV._formatar_endereco_destinatario.__get__(objeto)
    )
    return objeto


def test_cotar_pdv_preserva_estado_e_nao_contrata(monkeypatch):
    import core.logistica.frete as frete

    objeto = _fake_pdv()
    cotacao_antiga = {"provider": "superfrete", "valor_cotado": 20}
    objeto._frete_cotacao = cotacao_antiga
    objeto._frete_cobrado = 22
    objeto._frete_modalidade = "TRANSPORTADORA"
    objeto._frete_envio_id = 99
    cotacoes = [{"provider": "melhor_envio", "valor_cotado": 30}]
    contratar = Mock(side_effect=AssertionError("cotação não pode contratar"))
    monkeypatch.setattr(frete, "cotar_fretes", Mock(return_value=cotacoes))
    monkeypatch.setattr(frete, "criar_etiqueta", contratar)

    retorno = objeto._cotar_frete_pdv({"origem_cep": "1", "destino_cep": "2"})

    assert retorno == cotacoes
    assert objeto._frete_envio_id == 99
    assert objeto._frete_cotacao is cotacao_antiga
    assert objeto._frete_cobrado == 22
    assert objeto._frete_modalidade == "TRANSPORTADORA"
    contratar.assert_not_called()


def test_contratar_pdv_somente_mutaciona_apos_persistir(monkeypatch):
    import core.logistica.pdv_integration as integracao

    objeto = _fake_pdv()
    cotacao = {
        "provider": "superfrete",
        "provider_quote_id": "quote-1",
        "transportadora": "Transportadora",
        "servico": "SEDEX",
        "valor_cotado": 20,
        "prazo_dias": 2,
        "service_id": 2,
    }
    contratar = Mock(
        return_value={
            "provider_shipment_id": "envio-externo",
            "codigo_rastreio": "BR123",
            "status_envio": "CONTRATADO",
            "envio_id": 44,
            "operation_id": "pdv-operacao-1",
            "payload": {
                "draft_operation_id": "draft-pdv-ui",
                "draft_context_hash": "hash-draft",
                "draft_context": {"draft_operation_id": "draft-pdv-ui"},
            },
        }
    )
    monkeypatch.setattr(integracao, "contratar_frete_pdv", contratar)

    resultado = objeto._contratar_frete_pdv(
        cotacao,
        [
            {
                "peso_kg": 0.5,
                "altura_cm": 10,
                "largura_cm": 20,
                "comprimento_cm": 30,
            }
        ],
        "07000000",
        "12345678",
        25,
    )

    contratar.assert_called_once()
    assert resultado["envio_id"] == 44
    assert objeto._frete_envio_id == 44
    assert objeto._frete_operation_id == "pdv-operacao-1"
    assert objeto._frete_cotacao["valor_cobrado_cliente"] == 25
    assert objeto._frete_modalidade == "TRANSPORTADORA"
    assert objeto._frete_cobrado == 25
    assert objeto.ent_frete.get() == "25.00"
    objeto._atualizar_resumo.assert_called_once()


def test_contratar_pdv_falha_sem_mudar_estado(monkeypatch):
    import core.logistica.pdv_integration as integracao

    objeto = _fake_pdv()
    monkeypatch.setattr(
        integracao,
        "contratar_frete_pdv",
        Mock(side_effect=RuntimeError("falha")),
    )

    with __import__("pytest").raises(RuntimeError, match="falha"):
        objeto._contratar_frete_pdv(
            {"provider": "superfrete", "service_id": 2},
            [
                {
                    "peso_kg": 1,
                    "altura_cm": 1,
                    "largura_cm": 1,
                    "comprimento_cm": 1,
                }
            ],
            "07000000",
            "12345678",
            20,
        )

    assert objeto._frete_envio_id is None
    assert objeto._frete_cotacao is None
    assert objeto._frete_operation_id is None
    assert objeto._frete_cobrado == 0


def test_contratar_pdv_bloqueia_envio_duplicado(monkeypatch):
    import core.logistica.pdv_integration as integracao

    objeto = _fake_pdv()
    objeto._frete_envio_id = 77
    criar = Mock()
    monkeypatch.setattr(integracao, "contratar_frete_pdv", criar)

    with __import__("pytest").raises(ValueError, match="já possui frete"):
        objeto._contratar_frete_pdv(
            {"provider": "superfrete"},
            [
                {
                    "peso_kg": 1,
                    "altura_cm": 1,
                    "largura_cm": 1,
                    "comprimento_cm": 1,
                }
            ],
            "07000000",
            "12345678",
            20,
        )
    criar.assert_not_called()
    assert objeto._frete_envio_id == 77


def test_layout_frete_pdv_espelha_os_sem_seletor_modalidade():
    caminho = Path(__file__).parents[1] / "pdv.py"
    texto = caminho.read_text(encoding="utf-8")
    inicio = texto.index("    def _abrir_frete(self):")
    fim = texto.index("    def _cotar_frete_pdv", inicio)
    metodo = texto[inicio:fim]

    assert 'win.geometry("660x640")' in metodo
    assert "columns=(\"provider\", \"transportadora\", \"servico\", \"valor\", \"prazo\")" in metodo
    assert '"Custo estimado"' in metodo
    assert 'text="COTAR"' in metodo
    assert 'text="CONTRATAR"' in metodo
    assert 'text="CANCELAR"' in metodo
    assert 'text="CADASTRAR CLIENTE"' in metodo
    assert 'tree.bind("<<TreeviewSelect>>", selecionar_cotacao)' in metodo
    assert "CTkSegmentedButton" not in metodo
    assert "RETIRADA" not in metodo
    assert "ENTREGA_PROPRIA" not in metodo
    assert "Usar frete" not in metodo
    assert "self._reset_frete()" not in metodo
    restante = texto[fim:]
    assert "CADASTRAR CLIENTE" not in restante


def test_cotar_pdv_propaga_bloqueio_de_licenca(monkeypatch):
    import core.logistica.frete as frete

    objeto = _fake_pdv()
    monkeypatch.setattr(
        frete,
        "cotar_fretes",
        Mock(side_effect=LicencaLogisticaInativa()),
    )
    with __import__("pytest").raises(LicencaLogisticaInativa):
        objeto._cotar_frete_pdv({})


def test_janela_com_carrinho_nao_adota_rascunho_recuperado(monkeypatch):
    import core.logistica.pdv_integration as integracao

    objeto = _fake_pdv()
    objeto._carrinho = [{"produto_id": 9, "nome_produto": "Outro"}]
    objeto._estado_frete_pdv_recuperado = Mock(
        return_value={
            "operation_id": "pdv-logistica-antiga",
            "payload": {
                "draft_operation_id": "draft-antigo",
                "draft_context_hash": "hash",
                "draft_snapshot": {
                    "draft_operation_id": "draft-antigo",
                    "items": [],
                },
            },
            "operacao": {"draft_context_hash": "hash"},
            "envio": {"id": 9, "valor_cobrado_cliente": 20},
        }
    )
    liberar = Mock()
    monkeypatch.setattr(
        integracao, "liberar_rascunho_pdv_reivindicado", liberar
    )

    objeto._recuperar_frete_pdv()

    assert objeto._operacao_venda_id == "draft-pdv-ui"
    assert objeto._frete_operation_id is None
    liberar.assert_called_once_with("draft-antigo")


def test_busca_cliente_reutiliza_tabela_oficial(tmp_path, monkeypatch):
    import clientes

    banco = tmp_path / "clientes-pdv.db"
    with sqlite3.connect(banco) as conn:
        conn.execute(
            """
            CREATE TABLE clientes (
                id INTEGER PRIMARY KEY, nome TEXT, telefone TEXT, email TEXT,
                cpf_cnpj TEXT, cep TEXT, rua TEXT, numero TEXT, bairro TEXT,
                cidade TEXT, estado TEXT
            )
            """
        )
        conn.execute(
            "INSERT INTO clientes VALUES "
            "(1, 'Ana Costa', '11999998888', '', '12345678900', "
            "'01000000', 'Rua A', '10', 'Centro', 'SP', 'SP')"
        )

    @contextmanager
    def abrir():
        conn = sqlite3.connect(banco)
        try:
            yield conn
        finally:
            conn.close()

    monkeypatch.setattr(clientes, "get_db_connection", abrir)

    assert clientes.buscar_clientes("ana")[0]["id"] == 1
    assert clientes.buscar_clientes("999998888")[0]["id"] == 1
    assert clientes.buscar_clientes("12345678900")[0]["id"] == 1
    assert clientes.carregar_cliente_para_selecao(1)["cpf_cnpj"] == (
        "12345678900"
    )


def test_selecao_cliente_pdv_preenche_comprador_e_destinatario(monkeypatch):
    import clientes

    objeto = _fake_pdv()
    captura = {}

    class Lista:
        def __init__(
            self, _parent, on_cliente_escolhido, modo_pdv_logistica
        ):
            captura["callback"] = on_cliente_escolhido
            captura["modo"] = modo_pdv_logistica

    monkeypatch.setattr(clientes, "JanelaListaClientes", Lista)
    label = SimpleNamespace(configure=Mock())
    ent_destino = Campo()

    objeto._abrir_cliente_frete_pdv(SimpleNamespace(), label, ent_destino)
    captura["callback"](
        {
            "id": 7,
            "nome": "Cliente Oficial",
            "telefone": "11999999999",
            "cpf_cnpj": "12345678900",
            "cep": "12345-678",
            "rua": "Rua A",
            "numero": "10",
            "bairro": "Centro",
            "cidade": "São Paulo",
            "estado": "SP",
        }
    )

    assert captura["modo"] is True
    assert objeto._frete_cliente["id"] == 7
    assert objeto._orcamento_vinculado["cliente_id"] == 7
    assert objeto._orcamento_vinculado["cliente"] == "Cliente Oficial"
    assert objeto._frete_destinatario["nome"] == "Cliente Oficial"
    assert ent_destino.get() == "12345-678"


def test_comprador_e_destinatario_podem_ser_diferentes():
    objeto = _fake_pdv()
    objeto._frete_cliente = {"id": 7, "nome": "Comprador"}
    objeto._frete_destinatario = {
        "cliente_id": None,
        "nome": "Terceiro Destinatário",
        "cep": "99999-999",
    }

    assert objeto._frete_cliente["nome"] == "Comprador"
    assert objeto._frete_destinatario["nome"] == "Terceiro Destinatário"
    assert "Comprador" in objeto._rotulo_cliente_destinatario_frete()
    assert "Terceiro Destinatário" in objeto._rotulo_cliente_destinatario_frete()


def test_lista_pdv_reutiliza_formulario_oficial_para_novo_cliente(monkeypatch):
    import clientes

    objeto = SimpleNamespace(
        modo_pdv_logistica=True,
        ent_busca=Campo("Novo"),
        on_cliente_escolhido=Mock(),
        destroy=Mock(),
    )
    captura = {}

    class Formulario:
        def __init__(self, _parent, **kwargs):
            captura.update(kwargs)

    monkeypatch.setattr(clientes, "FrmClientes", Formulario)
    clientes.JanelaListaClientes._cadastrar_cliente_para_pdv(objeto)
    assert captura["nome_inicial"] == "Novo"
    assert captura["retornar_cliente_completo"] is True

    dados = {"id": 9, "nome": "Novo Cliente"}
    captura["ao_salvar"](dados)
    objeto.on_cliente_escolhido.assert_called_once_with(dados)
    objeto.destroy.assert_called_once()


def test_formulario_oficial_atualiza_cliente_duplicado_por_documento(
    tmp_path, monkeypatch
):
    import clientes

    banco = tmp_path / "clientes-duplicidade.db"
    with sqlite3.connect(banco) as conn:
        conn.execute(
            """
            CREATE TABLE clientes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nome TEXT, telefone TEXT, email TEXT, cpf_cnpj TEXT,
                cpf_cnpj_normalizado TEXT, cep TEXT, rua TEXT, numero TEXT,
                bairro TEXT, cidade TEXT, estado TEXT, data_cadastro TEXT
            )
            """
        )
        conn.execute(
            """
            INSERT INTO clientes
            (nome, telefone, email, cpf_cnpj, cpf_cnpj_normalizado)
            VALUES ('CLIENTE EXISTENTE', '11999999999', '',
                    '123.456.789-00', '12345678900')
            """
        )

    @contextmanager
    def abrir():
        conn = sqlite3.connect(banco)
        try:
            yield conn
        finally:
            conn.close()

    monkeypatch.setattr(clientes, "get_db_connection", abrir)
    monkeypatch.setattr(clientes.messagebox, "showinfo", Mock())
    monkeypatch.setattr(clientes.messagebox, "showerror", Mock())
    formulario = SimpleNamespace(
        cliente_id=None,
        retornar_cliente_completo=True,
        ao_salvar=Mock(),
        destroy=Mock(),
        txt_nome=Campo("CLIENTE EXISTENTE"),
        txt_fone=Campo("11999999999"),
        txt_email=Campo("novo@example.test"),
        txt_cpf_cnpj=Campo("123.456.789-00"),
        txt_cep=Campo("12345-678"),
        txt_rua=Campo("RUA NOVA"),
        txt_num=Campo("10"),
        txt_bairro=Campo("CENTRO"),
        txt_cidade=Campo("SÃO PAULO"),
        txt_estado=Campo("SP"),
        _garantir_schema_identificador=Mock(),
        _normalizar_cpf_cnpj=lambda valor: "".join(
            ch for ch in valor if ch.isdigit()
        ),
    )

    clientes.FrmClientes.salvar_cliente(formulario)

    with sqlite3.connect(banco) as conn:
        linhas = conn.execute(
            "SELECT id, nome, email, cep FROM clientes"
        ).fetchall()
    assert len(linhas) == 1
    assert linhas[0][2:] == ("novo@example.test", "12345-678")
    dados_callback = formulario.ao_salvar.call_args.args[0]
    assert dados_callback["id"] == linhas[0][0]
    assert dados_callback["email"] == "novo@example.test"


def test_formulario_oficial_nao_duplica_nome_e_telefone_sem_documento(
    tmp_path, monkeypatch
):
    import clientes

    banco = tmp_path / "clientes-sem-doc.db"
    with sqlite3.connect(banco) as conn:
        conn.execute(
            """
            CREATE TABLE clientes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nome TEXT, telefone TEXT, email TEXT, cpf_cnpj TEXT,
                cpf_cnpj_normalizado TEXT, cep TEXT, rua TEXT, numero TEXT,
                bairro TEXT, cidade TEXT, estado TEXT, data_cadastro TEXT
            )
            """
        )
        conn.execute(
            """
            INSERT INTO clientes
            (nome, telefone, email, cpf_cnpj, cpf_cnpj_normalizado)
            VALUES ('CLIENTE SEM DOC', '11999999999', '', '', '')
            """
        )

    @contextmanager
    def abrir():
        conn = sqlite3.connect(banco)
        try:
            yield conn
        finally:
            conn.close()

    monkeypatch.setattr(clientes, "get_db_connection", abrir)
    monkeypatch.setattr(clientes.messagebox, "showinfo", Mock())
    monkeypatch.setattr(clientes.messagebox, "showwarning", Mock())
    monkeypatch.setattr(clientes.messagebox, "showerror", Mock())
    formulario = SimpleNamespace(
        cliente_id=None,
        retornar_cliente_completo=True,
        ao_salvar=Mock(),
        destroy=Mock(),
        txt_nome=Campo("CLIENTE SEM DOC"),
        txt_fone=Campo("11999999999"),
        txt_email=Campo(""),
        txt_cpf_cnpj=Campo(""),
        txt_cep=Campo("12345-678"),
        txt_rua=Campo("RUA X"),
        txt_num=Campo("5"),
        txt_bairro=Campo("CENTRO"),
        txt_cidade=Campo("SÃO PAULO"),
        txt_estado=Campo("SP"),
        _garantir_schema_identificador=Mock(),
        _normalizar_cpf_cnpj=lambda _valor: "",
    )

    clientes.FrmClientes.salvar_cliente(formulario)

    with sqlite3.connect(banco) as conn:
        linhas = conn.execute(
            "SELECT id, cep FROM clientes"
        ).fetchall()
    assert linhas == [(1, "12345-678")]
    assert formulario.ao_salvar.call_args.args[0]["id"] == 1


def test_finalizacao_ui_exige_escolha_impressao_sem_auto_imprimir(tmp_path, monkeypatch):
    import customtkinter as ctk
    from unittest.mock import patch

    banco = tmp_path / "pdv_pos_venda.db"
    with sqlite3.connect(banco) as conn:
        conn.executescript(
            """
            CREATE TABLE produtos (id INTEGER PRIMARY KEY, nome TEXT, preco_venda REAL, estoque INTEGER);
            CREATE TABLE fluxo_caixa (id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT, descricao TEXT, tipo TEXT, valor REAL, categoria TEXT, metodo_pagamento TEXT);
            INSERT INTO produtos VALUES (1, 'Vara Pesca', 100.0, 10);
            """
        )

    @contextmanager
    def abrir():
        conn = sqlite3.connect(banco)
        try:
            yield conn
        finally:
            conn.close()

    monkeypatch.setattr(pdv, "get_db_connection", abrir)
    monkeypatch.setattr(pdv, "CAMINHO_BANCO", str(banco))
    monkeypatch.setattr(pdv, "obter_dados_oficina", lambda: {"nome_oficina": "Oficina Teste"})
    _isolar_preflight_fiscal_pdv(monkeypatch)

    root = ctk.CTk()
    root.withdraw()
    try:
        with patch.object(pdv.FrmPDV, "_aplicar_maximizacao"):
            janela = pdv.FrmPDV(root)
            root.update()
            impressoes = []
            notas = []
            monkeypatch.setattr(janela, "_imprimir_cupom_background", lambda venda: impressoes.append(venda))
            monkeypatch.setattr(janela, "_emitir_nota_fiscal_venda", lambda venda: notas.append(venda))
            monkeypatch.setattr(pdv.messagebox, "showinfo", lambda *a, **k: None)

            janela._adicionar_item_no_carrinho((1, "Vara Pesca", 100.0, 10), 1)
            janela._finalizar_venda()
            root.update()

            assert impressoes == []
            assert notas == []
            assert janela._ultima_venda["sale_id"] == 1
            assert not hasattr(janela, "btn_imprimir_cupom")
            assert not hasattr(janela, "btn_emitir_nota")

            modal = next(w for w in janela.winfo_children() if isinstance(w, ctk.CTkToplevel))
            botoes = [
                w
                for f in modal.winfo_children()
                if isinstance(f, ctk.CTkFrame)
                for w in f.winfo_children()
                if isinstance(w, ctk.CTkButton)
            ]
            textos = [b.cget("text") for b in botoes]
            btn_emitir_nota = next(b for b in botoes if "EMITIR NOTA FISCAL" in b.cget("text"))
            # Botão deve estar sempre habilitado para permitir abrir Central e corrigir pendências
            assert btn_emitir_nota.cget("state") == "normal"
            btn_emitir_nota.invoke()
            root.update()
            assert notas == []
            assert any("EMITIR NOTA FISCAL" in t for t in textos)
            assert any("CUPOM NÃO FISCAL" in t for t in textos)
            assert any("NÃO IMPRIMIR" in t for t in textos)

            btn_nao_imprimir = next(b for b in botoes if "NÃO IMPRIMIR" in b.cget("text"))
            btn_nao_imprimir.invoke()
            root.update()
            assert impressoes == []
            assert notas == []
            janela.destroy()
    finally:
        root.destroy()


def test_finalizacao_pdv_vincula_frete_e_reseta_estado(tmp_path, monkeypatch):
    import config
    import core.logistica.pdv_integration as integracao
    from core.logistica.migration import garantir_estrutura_logistica
    from core.logistica.repository import listar_envios, listar_operacoes_logisticas
    import customtkinter as ctk
    from unittest.mock import patch

    banco = tmp_path / "pdv_frete_final.db"

    @contextmanager
    def abrir():
        conn = sqlite3.connect(banco)
        try:
            yield conn
        finally:
            conn.close()

    with abrir() as conn:
        conn.executescript(
            """
            CREATE TABLE configuracoes (chave TEXT PRIMARY KEY, valor TEXT);
            CREATE TABLE produtos (id INTEGER PRIMARY KEY, nome TEXT, preco_venda REAL, estoque INTEGER);
            CREATE TABLE fluxo_caixa (id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT, descricao TEXT, tipo TEXT, valor REAL, categoria TEXT, metodo_pagamento TEXT);
            INSERT INTO produtos VALUES (1, 'Carretilha Pro', 200.0, 5);
            """
        )
    monkeypatch.setattr(config, "get_db_connection", abrir)
    monkeypatch.setattr(pdv, "get_db_connection", abrir)
    monkeypatch.setattr(pdv, "CAMINHO_BANCO", str(banco))
    _isolar_preflight_fiscal_pdv(monkeypatch)
    monkeypatch.setattr(integracao, "pode_acessar_logistica", lambda _role: True)
    monkeypatch.setattr(integracao, "credencial_disponivel", lambda _provider: True)
    integracao._RASCUNHOS_REIVINDICADOS.clear()
    garantir_estrutura_logistica()

    root = ctk.CTk()
    root.withdraw()
    try:
        with patch.object(pdv.FrmPDV, "_aplicar_maximizacao"):
            janela = pdv.FrmPDV(root)
            janela.role = "ADMIN"
            root.update()
            janela._adicionar_item_no_carrinho((1, "Carretilha Pro", 200.0, 5), 1)
            janela._orcamento_vinculado = {
                "cliente_id": 1,
                "cliente": "Cliente Frete",
                "cliente_endereco": "Rua Teste, 10, 12345678",
            }
            janela._frete_cliente = {"id": 1, "nome": "Cliente Frete"}
            janela._frete_destinatario = {
                "cliente_id": 1,
                "nome": "Cliente Frete",
                "telefone": "11999999999",
                "cpf_cnpj": "12345678900",
                "cep": "12345678",
                "rua": "Rua Teste",
                "numero": "10",
                "bairro": "Centro",
                "cidade": "São Paulo",
                "estado": "SP",
            }
            monkeypatch.setattr(
                integracao,
                "criar_etiqueta",
                lambda _envio: {
                    "provider": "superfrete",
                    "provider_shipment_id": "ship-pdv-99",
                    "transportadora": "Correios",
                    "servico": "SEDEX",
                    "codigo_rastreio": "BR999",
                    "tracking_url": "https://track.test/99",
                    "valor_cotado": 25.0,
                    "valor_cobrado_cliente": 30.0,
                    "custo_real_transportadora": 25.0,
                    "status_envio": "CONTRATADO",
                },
            )
            janela._contratar_frete_pdv(
                {"provider": "superfrete", "transportadora": "Correios", "servico": "SEDEX", "valor_cotado": 25.0, "prazo_dias": 2, "service_id": 2},
                [{"peso_kg": 0.5, "altura_cm": 10, "largura_cm": 20, "comprimento_cm": 30}],
                "07000-000",
                "12345-678",
                30.0,
            )
            assert janela._total_liquido() == 230.0
            monkeypatch.setattr(janela, "_exibir_opcoes_pos_venda", lambda _v: None)

            janela._finalizar_venda()

            with sqlite3.connect(banco) as conn:
                venda_row = conn.execute(
                    "SELECT id, total, frete, frete_modalidade, frete_envio_id FROM pdv_vendas"
                ).fetchone()
            assert venda_row == (1, 230.0, 30.0, "TRANSPORTADORA", 1)
            operacao = listar_operacoes_logisticas(source_type="PDV")[0]
            envio = listar_envios(source_type="PDV")[0]
            assert operacao["source_id"] == 1
            assert envio["source_id"] == 1
            assert janela._frete_envio_id is None
            assert janela._frete_cobrado == 0.0
            assert janela._frete_modalidade == "RETIRADA"
            assert janela.ent_frete.get() == "0"
            janela.destroy()
    finally:
        root.destroy()


def test_modal_pos_venda_dispara_cupom_e_mantem_nota_desabilitada(tmp_path, monkeypatch):
    import customtkinter as ctk
    from unittest.mock import patch

    banco = tmp_path / "pdv_escolhas.db"
    with sqlite3.connect(banco) as conn:
        conn.executescript(
            """
            CREATE TABLE produtos (id INTEGER PRIMARY KEY, nome TEXT, preco_venda REAL, estoque INTEGER);
            CREATE TABLE fluxo_caixa (id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT, descricao TEXT, tipo TEXT, valor REAL, categoria TEXT, metodo_pagamento TEXT);
            INSERT INTO produtos VALUES (1, 'Linha Nylon', 45.0, 20);
            """
        )

    @contextmanager
    def abrir():
        conn = sqlite3.connect(banco)
        try:
            yield conn
        finally:
            conn.close()

    monkeypatch.setattr(pdv, "get_db_connection", abrir)
    monkeypatch.setattr(pdv, "CAMINHO_BANCO", str(banco))
    monkeypatch.setattr(pdv, "obter_dados_oficina", lambda: {"nome_oficina": "Oficina Teste"})
    _isolar_preflight_fiscal_pdv(monkeypatch)
    monkeypatch.setattr(pdv.messagebox, "showinfo", lambda *a, **k: None)

    root = ctk.CTk()
    root.withdraw()
    try:
        with patch.object(pdv.FrmPDV, "_aplicar_maximizacao"):
            janela = pdv.FrmPDV(root)
            root.update()
            impressoes = []
            notas = []
            monkeypatch.setattr(janela, "_imprimir_cupom_background", lambda venda: impressoes.append(venda["sale_id"]))
            monkeypatch.setattr(janela, "_emitir_nota_fiscal_venda", lambda venda: notas.append(venda["sale_id"]))

            janela._adicionar_item_no_carrinho((1, "Linha Nylon", 45.0, 20), 1)
            janela._finalizar_venda()
            root.update()
            modal1 = next(w for w in janela.winfo_children() if isinstance(w, ctk.CTkToplevel))
            botoes1 = [w for f in modal1.winfo_children() if isinstance(f, ctk.CTkFrame) for w in f.winfo_children() if isinstance(w, ctk.CTkButton)]
            next(b for b in botoes1 if "CUPOM NÃO FISCAL" in b.cget("text")).invoke()
            root.update()
            assert impressoes == [1]
            assert notas == []

            janela._adicionar_item_no_carrinho((1, "Linha Nylon", 45.0, 20), 1)
            janela._finalizar_venda()
            root.update()
            modal2 = next(w for w in janela.winfo_children() if isinstance(w, ctk.CTkToplevel))
            botoes2 = [w for f in modal2.winfo_children() if isinstance(f, ctk.CTkFrame) for w in f.winfo_children() if isinstance(w, ctk.CTkButton)]
            btn_emitir_nota = next(b for b in botoes2 if "EMITIR NOTA FISCAL" in b.cget("text"))
            # Botão deve estar sempre habilitado para permitir abrir Central e corrigir pendências
            assert btn_emitir_nota.cget("state") == "normal"
            btn_emitir_nota.invoke()
            root.update()
            assert impressoes == [1]
            assert notas == []
            janela.destroy()
    finally:
        root.destroy()
