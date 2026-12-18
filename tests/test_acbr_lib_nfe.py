from __future__ import annotations

import ctypes
import hashlib
import json
from pathlib import Path

import configuracao_fiscal as fiscal
from core.fiscal.acbr_layout import resolver_pastas_fiscais
from core.fiscal.acbr_lib_nfe import ACBrLibNFe


class FakeFunction:
    def __init__(self, callback):
        self.callback = callback
        self.argtypes = None
        self.restype = None

    def __call__(self, *args):
        return self.callback(*args)


class FakeLibrary:
    def __init__(self, retorno_envio=0, resposta=""):
        self.chamadas = []
        self.retorno_envio = retorno_envio
        self.resposta = resposta
        self.NFE_Inicializar = FakeFunction(lambda *a: self._call("inicializar", *a))
        self.NFE_Finalizar = FakeFunction(lambda *a: self._call("finalizar", *a))
        self.NFE_CarregarINI = FakeFunction(lambda *a: self._call("carregar", *a))
        self.NFE_Assinar = FakeFunction(lambda *a: self._call("assinar", *a))
        self.NFE_Validar = FakeFunction(lambda *a: self._call("validar", *a))
        self.NFE_ObterXml = FakeFunction(self._obter_xml)
        self.NFE_ConfigGravarValor = FakeFunction(lambda *a: (self.chamadas.append(("config", *a)), 0)[1])
        self.NFE_ConfigGravar = FakeFunction(lambda *a: (self.chamadas.append(("gravar_config", *a)), 0)[1])
        self.configuracoes = {}
        self.NFE_ConfigGravarValor = FakeFunction(self._gravar_configuracao)
        self.NFE_CarregarXML = FakeFunction(lambda caminho: (self.chamadas.append(("carregar_xml", caminho.decode())), 0)[1])
        self.NFE_ImprimirPDF = FakeFunction(lambda: (self.chamadas.append("imprimir_pdf"), 0)[1])
        self.resposta_cancelamento = "[CANCELAMENTO] CStat=135 XMotivo=Evento registrado e vinculado NProt=123456789012345 XML=<procEventoNFe/>"
        self.resposta_inutilizacao = ""
        self.NFE_Cancelar = FakeFunction(self._cancelar)
        self.NFE_Inutilizar = FakeFunction(self._inutilizar)
        self.resposta_recibo = ""
        self.NFE_ConsultarRecibo = FakeFunction(self._consultar_recibo)
        self.NFE_Enviar = FakeFunction(self._enviar)

    def _call(self, nome, *args):
        self.chamadas.append(nome)
        return 0

    def _gravar_configuracao(self, secao, chave, valor):
        self.chamadas.append(("config", secao, chave, valor))
        self.configuracoes[(secao.decode(), chave.decode())] = valor.decode()
        return 0

    def _cancelar(self, chave, justificativa, cnpj, lote, buffer, tamanho):
        self.chamadas.append(("cancelar", chave.decode(), justificativa.decode(), cnpj.decode(), lote))
        dados = self.resposta_cancelamento.encode("utf-8")
        ctypes.memmove(buffer, dados, min(len(dados), ctypes.sizeof(buffer) - 1))
        ctypes.cast(tamanho, ctypes.POINTER(ctypes.c_int))[0] = len(dados)
        return 0

    def _inutilizar(self, cnpj, justificativa, ano, modelo, serie, n_inicial, n_final, buffer, tamanho):
        self.chamadas.append(("inutilizar", cnpj.decode(), justificativa.decode(), ano, modelo, serie, n_inicial, n_final, "BUFFER", ctypes.cast(tamanho, ctypes.POINTER(ctypes.c_int))[0]))
        dados = self.resposta_inutilizacao.encode("utf-8")
        ctypes.memmove(buffer, dados, min(len(dados), ctypes.sizeof(buffer) - 1))
        ctypes.cast(tamanho, ctypes.POINTER(ctypes.c_int))[0] = len(dados)
        return 0

    def _obter_xml(self, indice, buffer, tamanho):
        self.chamadas.append(("obter_xml", indice))
        dados = b'<?xml version="1.0"?><NFe><infNFe Id="NFeSINTETICA"/></NFe>'
        ctypes.memmove(buffer, dados, len(dados))
        ctypes.cast(tamanho, ctypes.POINTER(ctypes.c_int))[0] = len(dados)
        return 0

    def _consultar_recibo(self, recibo, buffer, tamanho):
        self.chamadas.append(("consultar_recibo", recibo.decode()))
        dados = self.resposta_recibo.encode("utf-8")
        ctypes.memmove(buffer, dados, min(len(dados), ctypes.sizeof(buffer) - 1))
        ctypes.cast(tamanho, ctypes.POINTER(ctypes.c_int))[0] = len(dados)
        return 0

    def _enviar(self, lote, imprimir, sincrono, zipado, buffer, tamanho):
        self.chamadas.append(("enviar", lote, imprimir, sincrono, zipado))
        dados = self.resposta.encode("utf-8")
        ctypes.memmove(buffer, dados, min(len(dados), ctypes.sizeof(buffer) - 1))
        ctypes.cast(tamanho, ctypes.POINTER(ctypes.c_int))[0] = len(dados)
        return self.retorno_envio


def _adaptador(tmp_path, monkeypatch, lib):
    monkeypatch.setattr("core.fiscal.acbr_lib_nfe.os.name", "nt")
    ini_config = tmp_path / "acbrlib.ini"
    ini_doc = tmp_path / "documento.ini"
    ini_config.write_text("[Principal]\n", encoding="utf-8")
    ini_doc.write_text("[Identificacao]\n", encoding="utf-8")
    return ACBrLibNFe(
        "ACBrNFe64.dll",
        ini_config,
        loader=lambda _p: lib,
        state_dir=tmp_path / "fiscais" / "estado",
    ), ini_doc


def _nota_autorizada_local(adaptador, sale_id=52):
    chave = "35261212345678000195550010000000011000000010"
    protocolo = "123456789012345"
    cnpj = "12345678000195"
    pasta = adaptador.state_dir.parent / "xml" / "autorizados"
    pasta.mkdir(parents=True, exist_ok=True)
    xml = pasta / f"{chave}.xml"
    xml.write_text(
        f'<NFe><infNFe Id="NFe{chave}"><emit><CNPJ>{cnpj}</CNPJ></emit></infNFe></NFe>',
        encoding="utf-8",
    )
    adaptador.state_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(f"nfe:{sale_id}".encode()).hexdigest()
    (adaptador.state_dir / f"{digest}.json").write_text(
        json.dumps({"estado": "autorizada", "sale_id": sale_id, "nProt": protocolo, "arquivo_xml": str(xml)}),
        encoding="utf-8",
    )
    return chave, protocolo, cnpj, xml


def test_emissao_fiscal_exige_autorizacao_sefaz_e_fecha_biblioteca(tmp_path, monkeypatch):
    resposta = (
        "[ENVIO] CStat=103 XMotivo=Lote recebido com sucesso NRec=123\n"
        "[NFE1] CStat=100 XMotivo=Autorizado o uso da NF-e NProt=987654"
    )
    lib = FakeLibrary(resposta=resposta)
    adaptador, ini_doc = _adaptador(tmp_path, monkeypatch, lib)

    retorno = adaptador.emitir_ini(ini_doc, lote=7, sincrono=True, idempotencia_id="nfe:7")

    assert retorno["ok"] is True
    assert retorno["status"] == "autorizada"
    assert retorno["cStat"] == "100"
    assert retorno["xMotivo"] == "Autorizado o uso da NF-e"
    assert retorno["nProt"] == "987654"
    assert lib.chamadas == [
        "inicializar", "carregar", "assinar", "validar", ("obter_xml", 0),
        ("enviar", 7, False, True, False), "finalizar"
    ]
    autorizados = list((tmp_path / "fiscais" / "xml" / "autorizados").glob("*.xml"))
    protocolos = list((tmp_path / "fiscais" / "protocolos").glob("*.json"))
    assert len(autorizados) == len(protocolos) == 1


def test_retorno_de_lote_recebido_sem_autorizacao_fica_pendente(tmp_path, monkeypatch):
    lib = FakeLibrary(resposta="[ENVIO] CStat=103 XMotivo=Lote recebido NRec=123")
    adaptador, ini_doc = _adaptador(tmp_path, monkeypatch, lib)

    retorno = adaptador.emitir_ini(ini_doc, lote=1, sincrono=False, idempotencia_id="nfe:1")

    assert retorno["ok"] is False
    assert retorno["status"] == "pendente"
    assert retorno["nRec"] == "123"


def test_rejeicao_nao_e_marcada_como_emitida(tmp_path, monkeypatch):
    lib = FakeLibrary(resposta="[NFE1] CStat=539 XMotivo=Duplicidade de NF-e")
    adaptador, ini_doc = _adaptador(tmp_path, monkeypatch, lib)

    retorno = adaptador.emitir_ini(ini_doc, lote=1, sincrono=True, idempotencia_id="nfe:1")

    assert retorno["ok"] is False
    assert retorno["status"] == "rejeitada"
    assert retorno["cStat"] == "539"


def test_retorno_zero_da_funcao_sem_resposta_sefaz_nao_autoriza(tmp_path, monkeypatch):
    lib = FakeLibrary(resposta="")
    adaptador, ini_doc = _adaptador(tmp_path, monkeypatch, lib)

    retorno = adaptador.emitir_ini(ini_doc, lote=1, sincrono=True, idempotencia_id="nfe:1")

    assert retorno["ok"] is False
    assert retorno["status"] == "indeterminada"


def test_senha_a1_e_entregue_a_config_acbr_sem_armazenar_no_estado(tmp_path, monkeypatch):
    resposta = "[NFE1] CStat=100 XMotivo=Autorizado o uso da NF-e NProt=987"
    lib = FakeLibrary(resposta=resposta)
    adaptador, ini_doc = _adaptador(tmp_path, monkeypatch, lib)
    senha = "senha-sintetica-nao-real"

    retorno = adaptador.emitir_ini(
        ini_doc,
        lote=1,
        sincrono=True,
        idempotencia_id="nfe:config-senha",
        certificado_a1="certificado-sintetico.pfx",
        senha_certificado=senha,
    )

    assert retorno["status"] == "autorizada"
    configuracoes = [chamada for chamada in lib.chamadas if isinstance(chamada, tuple) and chamada[0] == "config"]
    assert [(item[1].decode(), item[2].decode()) for item in configuracoes] == [
        ("DFe", "ArquivoPFX"), ("DFe", "Senha")
    ]
    assert any(chamada[0] == "gravar_config" for chamada in lib.chamadas if isinstance(chamada, tuple))
    estado = next((tmp_path / "fiscais" / "estado").glob("*.json")).read_text(encoding="utf-8")
    assert senha not in estado


def test_erro_ao_carregar_ini_impede_assinatura_validacao_e_envio(tmp_path, monkeypatch):
    lib = FakeLibrary()
    lib.NFE_CarregarINI = FakeFunction(lambda *a: (lib.chamadas.append("carregar"), -10)[1])
    adaptador, ini_doc = _adaptador(tmp_path, monkeypatch, lib)

    retorno = adaptador.emitir_ini(ini_doc, lote=1, sincrono=True, idempotencia_id="nfe:1")

    assert retorno["ok"] is False
    assert retorno["status"] == "erro"
    assert lib.chamadas == ["inicializar", "carregar", "finalizar"]


def test_ini_ausente_bloqueia_sem_carregar_biblioteca(tmp_path, monkeypatch):
    chamadas = []
    monkeypatch.setattr("core.fiscal.acbr_lib_nfe.os.name", "nt")
    adaptador = ACBrLibNFe("ACBrNFe64.dll", tmp_path / "acbrlib.ini", loader=lambda _p: chamadas.append(_p))

    retorno = adaptador.emitir_ini(
        tmp_path / "ausente.ini", lote=1, sincrono=True, idempotencia_id="nfe:1"
    )

    assert retorno == {"ok": False, "status": "bloqueada", "motivo": "ini_fiscal_ausente"}
    assert chamadas == []


def test_modo_envio_nao_definido_bloqueia_transmissao(tmp_path, monkeypatch):
    chamadas = []
    monkeypatch.setattr("core.fiscal.acbr_lib_nfe.os.name", "nt")
    ini_config = tmp_path / "acbrlib.ini"
    ini_doc = tmp_path / "documento.ini"
    ini_config.write_text("[Principal]\n", encoding="utf-8")
    ini_doc.write_text("[Identificacao]\n", encoding="utf-8")
    adaptador = ACBrLibNFe(
        "ACBrNFe64.dll", ini_config, loader=lambda _p: chamadas.append(_p), state_dir=tmp_path / "estado"
    )

    retorno = adaptador.emitir_ini(ini_doc, lote=1, idempotencia_id="nfe:1")

    assert retorno == {"ok": False, "status": "bloqueada", "motivo": "modo_envio_nao_configurado"}
    assert chamadas == []


def test_mesma_venda_nao_e_enviada_mais_de_uma_vez(tmp_path, monkeypatch):
    lib = FakeLibrary(resposta="[NFE1] CStat=100 XMotivo=Autorizado o uso da NF-e NProt=987")
    adaptador, ini_doc = _adaptador(tmp_path, monkeypatch, lib)

    primeiro = adaptador.emitir_ini(ini_doc, lote=1, sincrono=True, idempotencia_id="nfe:venda-10")
    segundo = adaptador.emitir_ini(ini_doc, lote=1, sincrono=True, idempotencia_id="nfe:venda-10")

    assert primeiro["status"] == "autorizada"
    assert segundo["ok"] is False
    assert segundo["status"] == "duplicidade_bloqueada"
    assert sum(1 for chamada in lib.chamadas if isinstance(chamada, tuple) and chamada[0] == "enviar") == 1
    arquivos_estado = list((tmp_path / "fiscais" / "estado").glob("*.json"))
    assert len(arquivos_estado) == 1
    assert "venda-10" not in arquivos_estado[0].read_text(encoding="utf-8")


def test_consulta_recibo_exige_protocolo_sefaz_para_autorizar(tmp_path, monkeypatch):
    lib = FakeLibrary()
    lib.resposta_recibo = "[NFE1] CStat=100 XMotivo=Autorizado NProt=987654"
    adaptador, _ini_doc = _adaptador(tmp_path, monkeypatch, lib)

    retorno = adaptador.consultar_recibo("123456789012345")

    assert retorno["ok"] is True
    assert retorno["status"] == "autorizada"
    assert retorno["nProt"] == "987654"
    assert not any(isinstance(chamada, tuple) and chamada[0] == "enviar" for chamada in lib.chamadas)


def test_timeout_na_consulta_de_recibo_permanece_indeterminado(tmp_path, monkeypatch):
    lib = FakeLibrary()
    lib.NFE_ConsultarRecibo = FakeFunction(lambda *_args: -19)
    adaptador, _ini_doc = _adaptador(tmp_path, monkeypatch, lib)

    retorno = adaptador.consultar_recibo("123456789012345")

    assert retorno["ok"] is False
    assert retorno["status"] == "indeterminada"


def test_pastas_fiscais_sao_relativas_e_separadas(tmp_path):
    pastas = resolver_pastas_fiscais(tmp_path)

    assert pastas["entrada"] == (tmp_path / "fiscais" / "entrada").resolve()
    assert pastas["respostas"].is_dir()
    assert pastas["xml_gerados"].is_dir()
    assert pastas["xml_autorizados"].is_dir()
    assert pastas["xml_rejeitados"].is_dir()
    assert pastas["xml_pendentes"].is_dir()
    assert pastas["protocolos"].is_dir()
    assert pastas["danfe"].is_dir()
    assert pastas["logs"].is_dir()
    assert pastas["estado"].is_dir()


def test_monitor_ativo_nao_e_confundido_com_nota_emitida(monkeypatch, tmp_path):
    cfg = fiscal.ConfiguracaoFiscal(
        parametros_gerais={"provedor": "acbr", "acbr_modo": "monitor", "acbr_path": str(tmp_path)}
    )
    emissor = fiscal.EmissorFiscalACBr(cfg)
    monkeypatch.setattr(emissor, "_status_monitor", lambda: {"ok": True, "monitor": {"resposta": "ok"}})

    retorno = emissor.enviar_venda({"sale_id": 55})

    assert retorno["ok"] is False
    assert retorno["status"] == "integracao_pendente"


def test_emissor_lib_encaminha_ini_lote_e_certificado_protegido_para_adaptador(monkeypatch, tmp_path):
    nome_dll = fiscal.EmissorFiscalACBr._DLL_POR_ARQUITETURA[ctypes.sizeof(ctypes.c_void_p)]
    (tmp_path / nome_dll).write_bytes(b"DLL sintetica; nao carregada")
    (tmp_path / "documento.ini").write_text("[Identificacao]\n", encoding="utf-8")
    cfg = fiscal.ConfiguracaoFiscal(
        parametros_gerais={
            "provedor": "acbr",
            "acbr_modo": "lib",
            "acbr_path": str(tmp_path),
            "acbr_ini": str(tmp_path / "acbrlib.ini"),
            "acbr_certificado_a1_path": str(tmp_path / "cert.pfx"),
            "acbr_certificado_senha_dpapi": "dpapi:sintetico",
            "emitente_cnpj": "12345678000195",
            "acbr_transmissao_homologacao_autorizada": True,
        }
    )
    emissor = fiscal.EmissorFiscalACBr(cfg)
    chamada = {}

    class AdaptadorFake:
        def __init__(self, dll, config, crypt_key, *, state_dir):
            chamada["construtor"] = (Path(dll).name, config, crypt_key, Path(state_dir))

        def emitir_ini(self, arquivo, lote, *, sincrono, idempotencia_id, certificado_a1, senha_certificado):
            chamada["emissao"] = (
                Path(arquivo).name, lote, sincrono, idempotencia_id,
                Path(certificado_a1).name, senha_certificado,
            )
            return {"ok": False, "status": "pendente", "nRec": "123"}

    monkeypatch.setattr("core.fiscal.acbr_lib_nfe.ACBrLibNFe", AdaptadorFake)
    monkeypatch.setattr("core.fiscal.seguranca.revelar_senha_certificado", lambda _valor: "senha-sintetica")
    monkeypatch.setattr("core.fiscal.seguranca.validar_certificado_a1", lambda *_args: {"ok": True})

    retorno = emissor.enviar_venda(
        {
            "sale_id": 99,
            "acbr_documento_ini": str(tmp_path / "documento.ini"),
            "acbr_lote": 4,
            "acbr_sincrono": True,
        }
    )

    assert retorno["status"] == "pendente"
    assert retorno["ok"] is False
    assert retorno["sale_id"] == 99
    assert chamada["construtor"][0] == nome_dll
    assert chamada["emissao"] == ("documento.ini", 4, True, "nfe:99", "cert.pfx", "senha-sintetica")


def test_emissor_bloqueia_producao_nesta_etapa(tmp_path):
    cfg = fiscal.ConfiguracaoFiscal(
        ambiente="producao",
        parametros_gerais={"provedor": "acbr", "acbr_modo": "lib", "acbr_path": str(tmp_path)},
    )

    retorno = fiscal.EmissorFiscalACBr(cfg).enviar_venda({"sale_id": 100})

    assert retorno["ok"] is False
    assert retorno["status"] == "bloqueada"
    assert retorno["motivo"] == "ambiente_producao_bloqueado_nesta_etapa"


def test_verificacao_do_modo_lib_nao_chama_acbr_monitor(monkeypatch, tmp_path):
    nome_dll = fiscal.EmissorFiscalACBr._DLL_POR_ARQUITETURA[ctypes.sizeof(ctypes.c_void_p)]
    (tmp_path / nome_dll).write_bytes(b"DLL sintetica; nao carregada")
    cfg = fiscal.ConfiguracaoFiscal(
        parametros_gerais={
            "provedor": "acbr",
            "acbr_modo": "lib",
            "acbr_path": str(tmp_path),
            "acbr_ini": str(tmp_path / "acbrlib.ini"),
        }
    )
    (tmp_path / "acbrlib.ini").write_text("[Principal]\n", encoding="utf-8")
    monkeypatch.setattr(fiscal, "_garantir_estrutura_fiscal", lambda parametros: parametros)
    monkeypatch.setattr(
        fiscal,
        "consultar_status_acbr_monitor",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("não deve consultar o Monitor")),
    )

    retorno = fiscal.verificar_status_motor_fiscal(cfg)

    assert retorno["ok"] is True
    assert retorno["modo"] == "lib"
    assert retorno["monitor"] is None


def test_configuracao_lib_gera_ini_proprio_sem_iniciar_estrutura_de_monitor(monkeypatch, tmp_path):
    monkeypatch.setattr(fiscal, "_diretorio_config_fiscal", lambda: str(tmp_path / "config_fiscal"))

    configuracao = fiscal._garantir_estrutura_fiscal(
        {"provedor": "acbr", "acbr_modo": "lib", "acbr_path": str(tmp_path / "dlls")}
    )

    assert Path(configuracao["acbr_ini"]).name == "acbrlib.ini"
    assert Path(configuracao["acbr_ini"]).is_file()
    assert "[NFe]" in Path(configuracao["acbr_ini"]).read_text(encoding="utf-8")
    assert not (tmp_path / "config_fiscal" / "acbr_monitor").exists()


def test_cancelamento_exige_nota_autorizada_local_e_grava_evento(tmp_path, monkeypatch):
    lib = FakeLibrary()
    adaptador, _ini_doc = _adaptador(tmp_path, monkeypatch, lib)
    chave, protocolo, cnpj, _xml = _nota_autorizada_local(adaptador)

    retorno = adaptador.cancelar_nfe(
        chave, protocolo, "Cancelamento solicitado pelo cliente", cnpj, 1, sale_id=52
    )

    assert retorno["ok"] is True
    assert retorno["status"] == "cancelada"
    assert retorno["cStat"] == "135"
    assert retorno["nProt"] == "123456789012345"
    assert Path(retorno["arquivo_evento"]).read_text(encoding="utf-8") == "<procEventoNFe/>"
    assert any(call[0] == "cancelar" for call in lib.chamadas if isinstance(call, tuple))
    estado_evento = next((adaptador.state_dir / "eventos").glob("cancelamento_*.json"))
    assert json.loads(estado_evento.read_text(encoding="utf-8"))["status"] == "cancelada"

    repeticao = adaptador.cancelar_nfe(
        chave, protocolo, "Cancelamento solicitado pelo cliente", cnpj, 1, sale_id=52
    )
    assert repeticao["status"] == "duplicidade_bloqueada"
    assert sum(call[0] == "cancelar" for call in lib.chamadas if isinstance(call, tuple)) == 1


def test_cancelamento_bloqueia_chave_protocolo_ou_cnpj_sem_vinculo(tmp_path, monkeypatch):
    lib = FakeLibrary()
    adaptador, _ini_doc = _adaptador(tmp_path, monkeypatch, lib)
    chave, protocolo, cnpj, _xml = _nota_autorizada_local(adaptador)

    sem_xml_autorizado = adaptador.cancelar_nfe(
        "0" * 44, protocolo, "Justificativa com tamanho suficiente", cnpj, 1, sale_id=52
    )
    protocolo_divergente = adaptador.cancelar_nfe(
        chave, "999999999999999", "Justificativa com tamanho suficiente", cnpj, 1, sale_id=52
    )
    cnpj_divergente = adaptador.cancelar_nfe(
        chave, protocolo, "Justificativa com tamanho suficiente", "98765432000198", 1, sale_id=52
    )

    assert sem_xml_autorizado["motivo"] == "nota_autorizada_local_nao_comprovada"
    assert protocolo_divergente["motivo"] == "nota_autorizada_local_nao_comprovada"
    assert cnpj_divergente["motivo"] == "cnpj_nao_corresponde_ao_xml_autorizado"
    assert not any(call[0] == "cancelar" for call in lib.chamadas if isinstance(call, tuple))


def test_cancelamento_valida_justificativa_antes_de_carregar_biblioteca(tmp_path, monkeypatch):
    lib = FakeLibrary()
    adaptador, _ini_doc = _adaptador(tmp_path, monkeypatch, lib)
    chave, protocolo, cnpj, _xml = _nota_autorizada_local(adaptador)

    retorno = adaptador.cancelar_nfe(chave, protocolo, "Curta", cnpj, 1, sale_id=52)

    assert retorno["ok"] is False
    assert retorno["motivo"] == "justificativa_deve_ter_15_a_255_caracteres"
    assert lib.chamadas == []


def test_cancelamento_timeout_nao_permite_reenvio_automatico(tmp_path, monkeypatch):
    lib = FakeLibrary()
    lib.NFE_Cancelar = FakeFunction(lambda *_args: -19)
    adaptador, _ini_doc = _adaptador(tmp_path, monkeypatch, lib)
    chave, protocolo, cnpj, _xml = _nota_autorizada_local(adaptador)

    primeira = adaptador.cancelar_nfe(
        chave, protocolo, "Cancelamento solicitado pelo cliente", cnpj, 1, sale_id=52
    )
    segunda = adaptador.cancelar_nfe(
        chave, protocolo, "Cancelamento solicitado pelo cliente", cnpj, 1, sale_id=52
    )

    assert primeira["ok"] is False
    assert primeira["status"] == "indeterminada"
    assert segunda["status"] == "duplicidade_bloqueada"


def test_danfe_pdf_carrega_apenas_xml_autorizado_e_registra_venda(tmp_path, monkeypatch):
    lib = FakeLibrary()
    adaptador, _ini_doc = _adaptador(tmp_path, monkeypatch, lib)
    _chave, protocolo, _cnpj, xml = _nota_autorizada_local(adaptador, sale_id=81)

    def imprimir_pdf():
        lib.chamadas.append("imprimir_pdf")
        pasta = Path(lib.configuracoes[("DANFE", "PathPDF")])
        pasta.mkdir(parents=True, exist_ok=True)
        (pasta / "DANFE_sintetico.pdf").write_bytes(b"%PDF-1.4 sintetico")
        return 0

    lib.NFE_ImprimirPDF = FakeFunction(imprimir_pdf)
    retorno = adaptador.gerar_danfe_pdf(xml, protocolo, sale_id=81)

    assert retorno["ok"] is True
    assert retorno["status"] == "danfe_gerado"
    assert Path(retorno["arquivo"]).read_bytes().startswith(b"%PDF")
    manifesto = json.loads((Path(retorno["arquivo"]).parent / "referencia.json").read_text(encoding="utf-8"))
    assert manifesto["sale_id"] == 81
    assert manifesto["nProt"] == protocolo
    assert ("DANFE", "MostraPreview") in lib.configuracoes
    assert ("DANFE", "MostraSetup") in lib.configuracoes
    assert any(call[0] == "carregar_xml" for call in lib.chamadas if isinstance(call, tuple))


def test_danfe_bloqueia_xml_gerado_sem_autorizacao(tmp_path, monkeypatch):
    lib = FakeLibrary()
    adaptador, _ini_doc = _adaptador(tmp_path, monkeypatch, lib)
    xml = tmp_path / "nao_autorizado.xml"
    xml.write_text(
        '<NFe><infNFe Id="NFe35261212345678000195550010000000011000000010"/></NFe>',
        encoding="utf-8",
    )

    retorno = adaptador.gerar_danfe_pdf(xml, "123456789012345", sale_id=81)

    assert retorno["ok"] is False
    assert retorno["motivo"] == "danfe_exige_xml_local_autorizado"
    assert lib.chamadas == []


def test_inutilizacao_sucesso_chama_acbr_e_registra_evento(tmp_path, monkeypatch):
    lib = FakeLibrary()
    lib.resposta_inutilizacao = "[INUTILIZACAO] CStat=102 XMotivo=Numeros inutilizados NProt=555555555555555 XML=<procInutNFe/>"
    adaptador, _ini_doc = _adaptador(tmp_path, monkeypatch, lib)

    retorno = adaptador.inutilizar_nfe(
        cnpj_emitente="12345678000195",
        justificativa="Erro na numeracao da nota fiscal emitida",
        ano=2026,
        modelo=1,
        serie=1,
        numero_inicial=10,
        numero_final=20,
        lote=1,
    )

    assert retorno["ok"] is True
    assert retorno["status"] == "inutilizada"
    assert retorno["cStat"] == "102"
    assert retorno["nProt"] == "555555555555555"
    assert any(call[0] == "inutilizar" for call in lib.chamadas if isinstance(call, tuple))
    estado_evento = next((adaptador.state_dir / "eventos").glob("inutilizacao_*.json"))
    assert json.loads(estado_evento.read_text(encoding="utf-8"))["status"] == "inutilizada"


def test_inutilizacao_duplicidade_bloqueia_segunda_tentativa(tmp_path, monkeypatch):
    lib = FakeLibrary()
    lib.resposta_inutilizacao = "[INUTILIZACAO] CStat=102 XMotivo=Numeros inutilizados NProt=555555555555555 XML=<procInutNFe/>"
    adaptador, _ini_doc = _adaptador(tmp_path, monkeypatch, lib)

    primeira = adaptador.inutilizar_nfe(
        cnpj_emitente="12345678000195", justificativa="Erro na numeracao",
        ano=2026, modelo=1, serie=1, numero_inicial=10, numero_final=20, lote=1,
    )
    segunda = adaptador.inutilizar_nfe(
        cnpj_emitente="12345678000195", justificativa="Erro na numeracao",
        ano=2026, modelo=1, serie=1, numero_inicial=10, numero_final=20, lote=1,
    )

    assert primeira["ok"] is True
    assert segunda["status"] == "duplicidade_bloqueada"
    assert segunda["motivo"] == "inutilizacao_ja_tentada_ou_indeterminada"
    assert sum(call[0] == "inutilizar" for call in lib.chamadas if isinstance(call, tuple)) == 1


def test_inutilizacao_bloqueia_cnpj_invalido(tmp_path, monkeypatch):
    lib = FakeLibrary()
    adaptador, _ini_doc = _adaptador(tmp_path, monkeypatch, lib)

    retorno = adaptador.inutilizar_nfe(
        cnpj_emitente="123", justificativa="Erro na numeracao da nota fiscal emitida",
        ano=2026, modelo=1, serie=1, numero_inicial=10, numero_final=20, lote=1,
    )

    assert retorno["ok"] is False
    assert retorno["motivo"] == "cnpj_emitente_invalido"
    assert lib.chamadas == []


def test_inutilizacao_bloqueia_justificativa_curta(tmp_path, monkeypatch):
    lib = FakeLibrary()
    adaptador, _ini_doc = _adaptador(tmp_path, monkeypatch, lib)

    retorno = adaptador.inutilizacao if False else adaptador.inutilizar_nfe(
        cnpj_emitente="12345678000195", justificativa="Curta",
        ano=2026, modelo=1, serie=1, numero_inicial=10, numero_final=20, lote=1,
    )

    assert retorno["ok"] is False
    assert retorno["motivo"] == "justificativa_deve_ter_15_a_255_caracteres"
    assert lib.chamadas == []


def test_inutilizacao_bloqueia_numeracao_invalida(tmp_path, monkeypatch):
    lib = FakeLibrary()
    adaptador, _ini_doc = _adaptador(tmp_path, monkeypatch, lib)

    retorno = adaptador.inutilizar_nfe(
        cnpj_emitente="12345678000195", justificativa="Erro na numeracao da nota fiscal emitida",
        ano=2026, modelo=1, serie=1, numero_inicial=20, numero_final=10, lote=1,
    )

    assert retorno["ok"] is False
    assert retorno["motivo"] == "numeracao_invalida"
    assert lib.chamadas == []
