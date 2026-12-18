from __future__ import annotations

import configparser
import json
from pathlib import Path

import configuracao_fiscal as fiscal
from core.fiscal.seguranca import (
    proteger_senha_certificado,
    revelar_senha_certificado,
    validar_certificado_a1,
)


def test_parametros_do_banco_sao_fonte_de_verdade_e_json_completa_chaves_antigas():
    resultado = fiscal.combinar_parametros_fiscais(
        {"emitente_cnpj": "db", "ambiente": "homologacao"},
        {"emitente_cnpj": "json-obsoleto", "acbr_path": "legado"},
    )

    assert resultado == {
        "emitente_cnpj": "db",
        "ambiente": "homologacao",
        "acbr_path": "legado",
    }


def test_acbrlib_ini_recebe_ambiente_e_diretorios_configurados(monkeypatch, tmp_path):
    monkeypatch.setattr(fiscal, "_diretorio_config_fiscal", lambda: str(tmp_path / "config_fiscal"))
    monkeypatch.setattr(fiscal, "_base_runtime_dir", lambda: str(tmp_path / "runtime"))
    cfg = fiscal._garantir_estrutura_fiscal(
        {
            "provedor": "acbr",
            "acbr_modo": "lib",
            "ambiente": "homologacao",
            "acbr_path": str(tmp_path / "dlls"),
            "acbr_storage_path": str(tmp_path / "fiscal-data"),
            "acbr_certificado_a1_path": str(tmp_path / "emitente.pfx"),
        }
    )

    parser = configparser.ConfigParser()
    parser.read(cfg["acbr_ini"], encoding="utf-8")
    assert parser["DFe"]["ArquivoPFX"] == str(tmp_path / "emitente.pfx")
    assert parser["NFe"]["Ambiente"] == "1"
    assert parser["NFe"]["PathNFe"] == str(tmp_path / "fiscal-data" / "xml" / "autorizados")
    assert parser["NFe"]["SalvarEvento"] == "1"
    assert parser["NFe"]["PathEvento"] == str(tmp_path / "fiscal-data" / "xml" / "eventos")
    assert parser["NFe"]["PathInu"] == str(tmp_path / "fiscal-data" / "xml" / "inutilizacoes")
    assert not parser.has_section("ACBrMonitor")
    assert cfg["acbr_crypt_key"]


def test_senha_a1_e_protegida_com_dpapi_e_nao_aceita_texto_aberto():
    protegido = proteger_senha_certificado("segredo-sintetico")

    assert protegido.startswith("dpapi:")
    assert "segredo-sintetico" not in protegido
    assert revelar_senha_certificado(protegido) == "segredo-sintetico"

    try:
        revelar_senha_certificado("segredo-sintetico")
    except ValueError as exc:
        assert "DPAPI" in str(exc)
    else:
        raise AssertionError("Senha em texto aberto foi aceita")


def test_validacao_local_do_certificado_informa_arquivo_ausente(tmp_path):
    retorno = validar_certificado_a1(str(tmp_path / "nao-existe.pfx"), "senha-sintetica")

    assert retorno["ok"] is False
    assert retorno["motivo"] == "certificado_ausente"


def test_pre_requisitos_nfe_apontam_origem_dos_dados_fiscais_ausentes():
    faltantes = fiscal.validar_prerequisitos_documento_nfe(
        {
            "sale_id": 41,
            "items": [{"produto_id": 9, "nome_produto": "Item sintético"}],
        },
        {},
    )

    assert "Razão social do emitente (Dados da Oficina)" in faltantes
    assert "CFOP do produto Item sintético (cadastro fiscal do produto)" in faltantes
    assert "CSOSN ou CST de ICMS do produto Item sintético (contador/configuração fiscal)" in faltantes
    assert "Número oficial do documento (controle fiscal; não usar o ID da venda)" in faltantes


def test_danfe_nao_emite_arquivo_texto_ou_usa_monitor_como_documento_fiscal(monkeypatch, tmp_path):
    cfg = fiscal.ConfiguracaoFiscal(
        ambiente="homologacao",
        parametros_gerais={"provedor": "acbr", "acbr_modo": "monitor"},
    )
    monkeypatch.setattr(fiscal, "carregar_configuracao_fiscal", lambda: cfg)

    retorno = fiscal.imprimir_danfe_fiscal(
        {"sale_id": 19, "arquivo_xml": "", "nProt": ""}, pasta_saida=str(tmp_path)
    )

    assert retorno["ok"] is False
    assert retorno["motivo"] == "danfe_exige_acbr_lib"
    assert list(tmp_path.iterdir()) == []


def test_cancelamento_acbr_bloqueia_producao(monkeypatch, tmp_path):
    cfg = fiscal.ConfiguracaoFiscal(
        ambiente="producao",
        parametros_gerais={
            "acbr_modo": "lib",
            "acbr_transmissao_homologacao_autorizada": True,
        },
    )
    emissor = fiscal.EmissorFiscalACBr(cfg)

    retorno = emissor.cancelar_nota(json.dumps({"sale_id": 7}))

    assert retorno["ok"] is False
    assert retorno["motivo"] == "ambiente_producao_bloqueado_nesta_etapa"


def test_cancelamento_acbr_encaminha_venda_e_dados_validados(monkeypatch, tmp_path):
    cert = tmp_path / "emitente.pfx"
    cert.write_bytes(b"certificado-sintetico")
    ini = tmp_path / "acbrlib.ini"
    ini.write_text("[Principal]\n", encoding="utf-8")
    dll = tmp_path / "ACBrNFe64.dll"
    dll.write_bytes(b"dll-sintetica-nao-carregada")
    cfg = fiscal.ConfiguracaoFiscal(
        ambiente="homologacao",
        parametros_gerais={
            "acbr_modo": "lib",
            "acbr_ini": str(ini),
            "acbr_path": str(tmp_path),
            "acbr_certificado_a1_path": str(cert),
            "acbr_certificado_senha_dpapi": "dpapi:sintetico",
            "emitente_cnpj": "12345678000195",
            "acbr_transmissao_homologacao_autorizada": True,
        },
    )
    emissor = fiscal.EmissorFiscalACBr(cfg)
    capturado = {}

    class AdaptadorFake:
        def __init__(self, *_args, **_kwargs):
            pass

        def cancelar_nfe(self, *args, **kwargs):
            capturado["pedido"] = (args, kwargs)
            return {"ok": True, "status": "cancelada", "cStat": "135", "nProt": "123456789012345"}

    monkeypatch.setattr(emissor, "_bibliotecas_disponiveis", lambda: ["ACBrNFe64.dll"])
    monkeypatch.setattr(emissor, "_resolver_dll", lambda _dlls: str(dll))
    monkeypatch.setattr("core.fiscal.seguranca.revelar_senha_certificado", lambda _valor: "senha-sintetica")
    monkeypatch.setattr("core.fiscal.seguranca.validar_certificado_a1", lambda *_args: {"ok": True})
    monkeypatch.setattr("core.fiscal.acbr_lib_nfe.ACBrLibNFe", AdaptadorFake)

    retorno = emissor.cancelar_nota(json.dumps({
        "sale_id": 81,
        "chave": "35261212345678000195550010000000011000000010",
        "nProt": "123456789012345",
        "justificativa": "Cancelamento solicitado pelo cliente",
        "lote": 1,
    }))

    assert retorno["status"] == "cancelada"
    args, kwargs = capturado["pedido"]
    assert args == (
        "35261212345678000195550010000000011000000010",
        "123456789012345",
        "Cancelamento solicitado pelo cliente",
        "12345678000195",
        1,
    )
    assert kwargs == {"sale_id": 81}
