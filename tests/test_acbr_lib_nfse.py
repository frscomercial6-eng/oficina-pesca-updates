from __future__ import annotations

import ctypes

import configuracao_fiscal as fiscal
from core.fiscal.acbr_lib_nfse import ACBrLibNFSe


class FakeFunction:
    def __init__(self, callback):
        self.callback = callback
        self.argtypes = None
        self.restype = None

    def __call__(self, *args):
        return self.callback(*args)


class FakeLibraryNFSe:
    """Simula a ACBrLibNFSe para testes de unidade (sem transmissao fiscal)."""

    def __init__(self):
        self.chamadas = []
        self.handle_valor = 12345
        self.resposta_emitir = "[NFSE] CStat=100 XMotivo=NFSe autorizada Numero=987 NProt=1234567 ChaveAcesso=35261212345678000195550010000000011000000010"
        self.resposta_consulta_chave = "[NFSE] CStat=100 XMotivo=NFSe autorizada NProt=1234567 Numero=987"
        self.resposta_consulta_numero = "[NFSE] CStat=100 XMotivo=NFSe autorizada NProt=1234567 Numero=987"
        self.resposta_cancelar = "[CANCELAMENTO] CStat=135 XMotivo=Evento registrado e vinculado NProt=1234567"
        self.configuracoes = {}

        self.NFSE_Inicializar = FakeFunction(self._inicializar)
        self.NFSE_Finalizar = FakeFunction(self._finalizar)
        self.NFSE_Versao = FakeFunction(self._buffer_retorno("ACBrLibNFSe 1.0.0"))
        self.NFSE_UltimoRetorno = FakeFunction(self._buffer_retorno(""))
        self.NFSE_ConfigGravarValor = FakeFunction(self._gravar_configuracao)
        self.NFSE_ConfigGravar = FakeFunction(lambda *a: (self.chamadas.append(("gravar_config",)), 0)[1])
        self.NFSE_ObterCertificados = FakeFunction(self._buffer_retorno("cert1.pfx;cert2.pfx"))
        self.NFSE_ObterInformacoesProvedor = FakeFunction(self._buffer_retorno("Provedor=ABRASF"))
        self.NFSE_CarregarXML = FakeFunction(lambda *a: (self.chamadas.append(("carregar_xml",)), 0)[1])
        self.NFSE_CarregarINI = FakeFunction(self._carregar_ini)
        self.NFSE_CarregarLoteXML = FakeFunction(lambda *a: (self.chamadas.append(("carregar_lote_xml",)), 0)[1])
        self.NFSE_ObterXml = FakeFunction(self._obter_xml)
        self.NFSE_ObterIni = FakeFunction(self._obter_ini)
        self.NFSE_GravarXml = FakeFunction(lambda *a: (self.chamadas.append(("gravar_xml",)), 0)[1])
        self.NFSE_GravarIni = FakeFunction(lambda *a: (self.chamadas.append(("gravar_ini",)), 0)[1])
        self.NFSE_LimparLista = FakeFunction(lambda *a: (self.chamadas.append(("limpar_lista",)), 0)[1])
        self.NFSE_Emitir = FakeFunction(self._emitir)
        self.NFSE_Cancelar = FakeFunction(self._cancelar)
        self.NFSE_ConsultarSituacao = FakeFunction(self._consultar_situacao)
        self.NFSE_ConsultarNFSePorChave = FakeFunction(self._consultar_por_chave)
        self.NFSE_ConsultarNFSePorNumero = FakeFunction(self._consultar_por_numero)
        self.NFSE_ConsultarNFSePorRps = FakeFunction(self._consultar_por_rps)
        self.NFSE_ObterDANFSE = FakeFunction(self._obter_danfse)
        self.NFSE_SalvarPDF = FakeFunction(self._salvar_pdf)
        self.NFSE_ImprimirPDF = FakeFunction(lambda *a: (self.chamadas.append(("imprimir_pdf",)), 0)[1])
        self.NFSE_EnviarEmail = FakeFunction(lambda *a: (self.chamadas.append(("enviar_email",)), 0)[1])

    def _inicializar(self, handle_ptr, config, crypt_key):
        self.chamadas.append(("inicializar", config.decode(), crypt_key.decode()))
        contents = ctypes.cast(handle_ptr, ctypes.POINTER(ctypes.c_void_p))
        contents[0] = self.handle_valor
        return 0

    def _finalizar(self, handle):
        self.chamadas.append(("finalizar", handle))
        return 0

    def _gravar_configuracao(self, handle, secao, chave, valor):
        self.chamadas.append(("config", secao.decode(), chave.decode(), valor.decode()))
        self.configuracoes[(secao.decode(), chave.decode())] = valor.decode()
        return 0

    def _buffer_retorno(self, texto):
        def func(handle, buffer, tamanho):
            dados = texto.encode("utf-8")
            ctypes.memmove(buffer, dados, min(len(dados), ctypes.sizeof(buffer) - 1))
            ctypes.cast(tamanho, ctypes.POINTER(ctypes.c_int))[0] = len(dados)
            return 0
        return func

    def _carregar_ini(self, handle, conteudo_ini):
        self.chamadas.append(("carregar_ini", conteudo_ini.decode()))
        return 0

    def _obter_xml(self, handle, indice, buffer, tamanho):
        self.chamadas.append(("obter_xml", indice))
        dados = b'<?xml version="1.0"?><NFse><infNFe Id="NFe35261212345678000195550010000000011000000010"/></NFse>'
        ctypes.memmove(buffer, dados, len(dados))
        ctypes.cast(tamanho, ctypes.POINTER(ctypes.c_int))[0] = len(dados)
        return 0

    def _obter_ini(self, handle, indice, buffer, tamanho):
        self.chamadas.append(("obter_ini", indice))
        dados = b"[IdentificacaoRps]\nNumero=1\n"
        ctypes.memmove(buffer, dados, len(dados))
        ctypes.cast(tamanho, ctypes.POINTER(ctypes.c_int))[0] = len(dados)
        return 0

    def _emitir(self, handle, lote, modo_envio, imprimir, buffer, tamanho):
        self.chamadas.append(("emitir", lote.decode(), modo_envio, imprimir))
        dados = self.resposta_emitir.encode("utf-8")
        ctypes.memmove(buffer, dados, min(len(dados), ctypes.sizeof(buffer) - 1))
        ctypes.cast(tamanho, ctypes.POINTER(ctypes.c_int))[0] = len(dados)
        return 0

    def _cancelar(self, handle, inf_cancelamento, buffer, tamanho):
        self.chamadas.append(("cancelar", inf_cancelamento.decode()))
        dados = self.resposta_cancelar.encode("utf-8")
        ctypes.memmove(buffer, dados, min(len(dados), ctypes.sizeof(buffer) - 1))
        ctypes.cast(tamanho, ctypes.POINTER(ctypes.c_int))[0] = len(dados)
        return 0

    def _consultar_situacao(self, handle, protocolo, numero_lote, buffer, tamanho):
        self.chamadas.append(("consultar_situacao", protocolo.decode(), numero_lote.decode()))
        dados = self.resposta_consulta_chave.encode("utf-8")
        ctypes.memmove(buffer, dados, min(len(dados), ctypes.sizeof(buffer) - 1))
        ctypes.cast(tamanho, ctypes.POINTER(ctypes.c_int))[0] = len(dados)
        return 0

    def _consultar_por_chave(self, handle, chave_nfse, buffer, tamanho):
        self.chamadas.append(("consultar_por_chave", chave_nfse.decode()))
        dados = self.resposta_consulta_chave.encode("utf-8")
        ctypes.memmove(buffer, dados, min(len(dados), ctypes.sizeof(buffer) - 1))
        ctypes.cast(tamanho, ctypes.POINTER(ctypes.c_int))[0] = len(dados)
        return 0

    def _consultar_por_numero(self, handle, numero, pagina, buffer, tamanho):
        self.chamadas.append(("consultar_por_numero", numero.decode(), pagina))
        dados = self.resposta_consulta_numero.encode("utf-8")
        ctypes.memmove(buffer, dados, min(len(dados), ctypes.sizeof(buffer) - 1))
        ctypes.cast(tamanho, ctypes.POINTER(ctypes.c_int))[0] = len(dados)
        return 0

    def _consultar_por_rps(self, handle, numero_rps, serie, tipo, codigo_verificacao, buffer, tamanho):
        self.chamadas.append(("consultar_por_rps", numero_rps.decode(), serie.decode(), tipo.decode(), codigo_verificacao.decode()))
        dados = self.resposta_consulta_numero.encode("utf-8")
        ctypes.memmove(buffer, dados, min(len(dados), ctypes.sizeof(buffer) - 1))
        ctypes.cast(tamanho, ctypes.POINTER(ctypes.c_int))[0] = len(dados)
        return 0

    def _obter_danfse(self, handle, chave_nfse, buffer, tamanho):
        self.chamadas.append(("obter_danfse", chave_nfse.decode()))
        dados = b"%PDF-1.4 PDF sintetico"
        ctypes.memmove(buffer, dados, min(len(dados), ctypes.sizeof(buffer) - 1))
        ctypes.cast(tamanho, ctypes.POINTER(ctypes.c_int))[0] = len(dados)
        return 0

    def _salvar_pdf(self, handle, buffer, tamanho):
        self.chamadas.append(("salvar_pdf",))
        import base64

        pdf_bytes = b"%PDF-1.4 PDF sintetico"
        dados = base64.b64encode(pdf_bytes)
        ctypes.memmove(buffer, dados, min(len(dados), ctypes.sizeof(buffer) - 1))
        ctypes.cast(tamanho, ctypes.POINTER(ctypes.c_int))[0] = len(dados)
        return 0


def _adaptador_nfse(tmp_path, monkeypatch, lib):
    monkeypatch.setattr("core.fiscal.acbr_lib_nfse.os.name", "nt")
    ini_config = tmp_path / "acbrlib.ini"
    ini_config.write_text("[Principal]\n", encoding="utf-8")
    return ACBrLibNFSe(
        "ACBrNFSe64.dll",
        ini_config,
        loader=lambda _p: lib,
        state_dir=tmp_path / "fiscais" / "estado",
    )


def _tem_chamada(lib, nome):
    return any(
        (isinstance(c, tuple) and c[0] == nome) or c == nome
        for c in lib.chamadas
    )


def test_nfse_inicializar_e_finalizar_retorna_manipulador(tmp_path, monkeypatch):
    lib = FakeLibraryNFSe()
    emissor = _adaptador_nfse(tmp_path, monkeypatch, lib)
    resultado = emissor.inicializar()
    assert resultado["ok"] is True
    assert resultado["handle"] == 12345
    assert _tem_chamada(lib, "inicializar")
    emissor.finalizar()
    assert _tem_chamada(lib, "finalizar")


def test_nfse_carregar_ini_e_emitir_autorizada(tmp_path, monkeypatch):
    lib = FakeLibraryNFSe()
    emissor = _adaptador_nfse(tmp_path, monkeypatch, lib)
    emissor.inicializar()
    try:
        codigo = emissor.carregar_ini("[IdentificacaoRps]\nNumero=1\n")
        assert codigo == 0
        retorno = emissor.emitir(lote="1", modo_envio=0, imprimir=False, idempotencia_id="nfse:1")
        assert retorno["ok"] is True
        assert retorno["status"] == "autorizada"
        assert retorno["cStat"] == "100"
        assert retorno["numero"] == "987"
        assert "35261212345678000195550010000000011000000010" in retorno.get("chave", "")
        assert _tem_chamada(lib, "emitir")
    finally:
        emissor.finalizar()


def test_nfse_emitir_rejeitada(tmp_path, monkeypatch):
    lib = FakeLibraryNFSe()
    lib.resposta_emitir = "[NFSE] CStat=539 XMotivo=Duplicidade de NFSe"
    emissor = _adaptador_nfse(tmp_path, monkeypatch, lib)
    emissor.inicializar()
    try:
        emissor.carregar_ini("[IdentificacaoRps]\nNumero=1\n")
        retorno = emissor.emitir(lote="1", modo_envio=0, imprimir=False, idempotencia_id="nfse:2")
        assert retorno["ok"] is False
        assert retorno["status"] == "rejeitada"
        assert retorno["cStat"] == "539"
    finally:
        emissor.finalizar()


def test_nfse_consultar_por_chave(tmp_path, monkeypatch):
    lib = FakeLibraryNFSe()
    emissor = _adaptador_nfse(tmp_path, monkeypatch, lib)
    emissor.inicializar()
    try:
        retorno = emissor.consultar_nfse_por_chave("35261212345678000195550010000000011000000010")
        assert retorno["ok"] is True
        assert retorno["status"] == "autorizada"
        assert _tem_chamada(lib, "consultar_por_chave")
    finally:
        emissor.finalizar()


def test_nfse_consultar_por_numero(tmp_path, monkeypatch):
    lib = FakeLibraryNFSe()
    emissor = _adaptador_nfse(tmp_path, monkeypatch, lib)
    emissor.inicializar()
    try:
        retorno = emissor.consultar_nfse_por_numero("987")
        assert retorno["ok"] is True
        assert retorno["status"] == "autorizada"
        assert _tem_chamada(lib, "consultar_por_numero")
    finally:
        emissor.finalizar()


def test_nfse_cancelar(tmp_path, monkeypatch):
    lib = FakeLibraryNFSe()
    emissor = _adaptador_nfse(tmp_path, monkeypatch, lib)
    emissor.inicializar()
    try:
        retorno = emissor.cancelar("987|Motivo|1234567")
        assert retorno["ok"] is True
        assert retorno["status"] == "cancelada"
        assert retorno["cStat"] == "135"
        assert _tem_chamada(lib, "cancelar")
    finally:
        emissor.finalizar()


def test_nfse_obter_danfse(tmp_path, monkeypatch):
    lib = FakeLibraryNFSe()
    emissor = _adaptador_nfse(tmp_path, monkeypatch, lib)
    emissor.inicializar()
    try:
        codigo, texto = emissor.obter_danfse("35261212345678000195550010000000011000000010")
        assert codigo == 0
        assert "PDF" in texto
        assert _tem_chamada(lib, "obter_danfse")
    finally:
        emissor.finalizar()


def test_nfse_salvar_pdf_retorna_base64(tmp_path, monkeypatch):
    lib = FakeLibraryNFSe()
    emissor = _adaptador_nfse(tmp_path, monkeypatch, lib)
    emissor.inicializar()
    try:
        codigo, texto = emissor.salvar_pdf()
        assert codigo == 0
        import base64

        base64.b64decode(texto)
        assert _tem_chamada(lib, "salvar_pdf")
    finally:
        emissor.finalizar()


def test_nfse_configuracao_gravar_valor_persiste(tmp_path, monkeypatch):
    lib = FakeLibraryNFSe()
    emissor = _adaptador_nfse(tmp_path, monkeypatch, lib)
    emissor.inicializar()
    try:
        codigo = emissor.configuracao_gravar_valor("DFe", "ArquivoPFX", "cert.pfx")
        assert codigo == 0
        assert lib.configuracoes[("DFe", "ArquivoPFX")] == "cert.pfx"
        assert _tem_chamada(lib, "config")
    finally:
        emissor.finalizar()


def test_nfse_obter_certificados(tmp_path, monkeypatch):
    lib = FakeLibraryNFSe()
    emissor = _adaptador_nfse(tmp_path, monkeypatch, lib)
    emissor.inicializar()
    try:
        codigo, texto = emissor.obter_certificados()
        assert codigo == 0
        assert "cert1.pfx" in texto
    finally:
        emissor.finalizar()


def test_nfse_nao_inicializada_bloqueia_operacoes(tmp_path, monkeypatch):
    emissor = _adaptador_nfse(tmp_path, monkeypatch, FakeLibraryNFSe())
    retorno = emissor.emitir(lote="1", modo_envio=0, imprimir=False, idempotencia_id="nfse:nao-init")
    assert retorno["ok"] is False
    assert retorno["motivo"] == "nfse_nao_inicializada"


def _cfg_acbr(tmp_path, monkeypatch, **extra):
    monkeypatch.setattr(fiscal, "CAMINHO_BANCO", str(tmp_path / "oficina.db"))
    import os as _os

    base = dict(
        api_key_plugnotas="",
        api_key_focusnfe="",
        ambiente="homologacao",
        parametros_gerais={"provedor": "acbr"},
    )
    base["parametros_gerais"].update(extra)
    return fiscal.ConfiguracaoFiscal(**base)


def test_configuracao_fiscal_esta_pronta_acbr_sem_api_key(tmp_path, monkeypatch):
    cfg = _cfg_acbr(
        tmp_path, monkeypatch,
        acbr_path=str(tmp_path / "acbr"),
        acbr_ini=str(tmp_path / "acbr" / "acbrlib.ini"),
    )
    import os as _os

    _os.makedirs(str(tmp_path / "acbr"), exist_ok=True)
    (tmp_path / "acbr" / "ACBrNFe64.dll").write_text("dll ficticia", encoding="utf-8")
    (tmp_path / "acbr" / "acbrlib.ini").write_text("[Principal]\n", encoding="utf-8")
    assert fiscal.configuracao_fiscal_esta_pronta(cfg) is True


def test_configuracao_fiscal_esta_pronta_acbr_sem_dll_retorna_falso(tmp_path, monkeypatch):
    cfg = _cfg_acbr(
        tmp_path, monkeypatch,
        acbr_path=str(tmp_path / "acbr"),
        acbr_ini=str(tmp_path / "acbr" / "acbrlib.ini"),
    )
    import os as _os

    _os.makedirs(str(tmp_path / "acbr"), exist_ok=True)
    (tmp_path / "acbr" / "acbrlib.ini").write_text("[Principal]\n", encoding="utf-8")
    assert fiscal.configuracao_fiscal_esta_pronta(cfg) is False


def test_configuracao_fiscal_esta_pronta_plugnotas_exige_api(tmp_path, monkeypatch):
    cfg = _cfg_acbr(tmp_path, monkeypatch, provedor="plugnotas")
    assert fiscal.configuracao_fiscal_esta_pronta(cfg) is False


def test_montar_ini_nfse_contem_secoes_esperadas(tmp_path, monkeypatch):
    cfg = _cfg_acbr(
        tmp_path, monkeypatch,
        prestador_cnpj="12.345.678/0001-95",
        prestador_inscricao_municipal="12345",
        prestador_razao_social="Oficina Teste",
        prestador_municipio="Sao Paulo",
        prestador_uf="SP",
        prestador_cep="01001-000",
        prestador_logradouro="Rua Teste",
        prestador_numero="100",
        prestador_bairro="Centro",
        codigo_ibge="3550308",
        codigo_servico="1234",
        item_lista_servico="5.01",
        aliquota_iss="5",
    )
    venda = {
        "sale_id": "OS-001",
        "date": "2026-12-17",
        "total": 500.0,
        "items": [{"nome_produto": "Revisao de motor", "quantidade": 1, "preco_unitario": 500.0, "total_item": 500.0}],
        "fiscal_tipo": "nfse",
    }
    cliente = {
        "nome": "CLIENTE TESTE",
        "cpf_cnpj": "98.765.432/0001-10",
        "cidade": "Rio",
        "estado": "RJ",
        "cep": "20000-000",
        "rua": "Rua X",
        "numero": "50",
        "bairro": "Copacabana",
    }
    ini = fiscal._montar_ini_nfse(venda, cliente, cfg)
    assert "[IdentificacaoRps]" in ini
    assert "[Prestador]" in ini
    assert "[Tomador]" in ini
    assert "[Itens001]" in ini
    assert "[IdentificacaoNFSe]" in ini
    assert "CNPJCPF=12345678000195" in ini
    assert "RazaoSocial=Oficina Teste" in ini
    assert "Revisao de motor" in ini
