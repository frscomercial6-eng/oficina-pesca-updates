# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import ctypes
import re
import configparser
import secrets
import base64
from datetime import datetime
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from adaptador_acbr import consultar_status_acbr_monitor
from config import CAMINHO_BANCO, get_db_connection
from core.fiscal.acbr_lib_nfse import ACBrLibNFSe


def _base_runtime_dir() -> str:
    if os.environ.get("OFP_BASE_RUNTIME_DIR", "").strip():
        return os.environ.get("OFP_BASE_RUNTIME_DIR", "").strip()
    return os.path.dirname(CAMINHO_BANCO)


def _diretorio_config_fiscal() -> str:
    return os.path.join(_base_runtime_dir(), "config_fiscal")


def _arquivo_config_fiscal_json() -> str:
    return os.path.join(_diretorio_config_fiscal(), "config_fiscal.json")


def _arquivo_setup_monitor_txt() -> str:
    return os.path.join(_diretorio_config_fiscal(), "acbr_monitor_setup.txt")


def _arquivo_log_erros_fiscais() -> str:
    pasta_logs = os.path.join(_base_runtime_dir(), "logs")
    os.makedirs(pasta_logs, exist_ok=True)
    return os.path.join(pasta_logs, "erros_fiscais.log")


def _registrar_erro_fiscal(contexto: str, retorno_bruto: dict[str, Any]) -> None:
    try:
        # Logs fiscais guardam apenas códigos técnicos. Respostas integrais,
        # payloads e erros de bibliotecas podem conter dados do emitente/cliente.
        seguro = {
            chave: retorno_bruto[chave]
            for chave in ("modo", "status", "sale_id", "cStat", "codigo")
            if chave in retorno_bruto
        }
        linha = {
            "data_hora": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "contexto": str(contexto or "fiscal"),
            "retorno": seguro,
        }
        with open(_arquivo_log_erros_fiscais(), "a", encoding="utf-8") as f:
            f.write(json.dumps(linha, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _extrair_motivo_bruto(retorno: dict[str, Any]) -> str:
    monitor = retorno.get("monitor") if isinstance(retorno.get("monitor"), dict) else {}
    acbr_call = retorno.get("acbr_call") if isinstance(retorno.get("acbr_call"), dict) else {}

    candidatos = [
        str(retorno.get("motivo") or "").strip(),
        str(retorno.get("erro") or "").strip(),
        str(monitor.get("resposta") or "").strip(),
        str(monitor.get("motivo") or "").strip(),
        str(acbr_call.get("erro") or "").strip(),
        str(acbr_call.get("motivo") or "").strip(),
    ]
    for item in candidatos:
        if item:
            return item
    return "falha_na_comunicacao_fiscal"


def _limpar_codigo_tecnico(motivo_bruto: str) -> str:
    txt = str(motivo_bruto or "").strip()
    if not txt:
        return ""
    txt = re.sub(r"\berro\s*\d+\b[:\-\s]*", "", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\brejei[cç][aã]o\s*\d+\b[:\-\s]*", "", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt


def _mensagem_amigavel_erro_fiscal(retorno: dict[str, Any]) -> str:
    motivo_bruto = _extrair_motivo_bruto(retorno)
    motivo_legivel = _limpar_codigo_tecnico(motivo_bruto) or "detalhes técnicos indisponíveis"
    motivo_low = motivo_bruto.lower()

    if any(chave in motivo_low for chave in ["timeout", "time out", "sem_resposta", "sem resposta", "indispon", "fora do ar", "statusservico"]):
        return (
            "Atenção: A SEFAZ está temporariamente fora do ar. "
            "Verifique sua internet ou tente novamente mais tarde"
        )

    if "rejei" in motivo_low:
        return f"Atenção: Nota rejeitada. O motivo é: {motivo_legivel}"

    if any(chave in motivo_low for chave in ["certificado", "a1", "pfx", "p12"]):
        return (
            "Atenção: Não foi possível validar o certificado digital. "
            "Confirme o certificado A1 e tente novamente"
        )

    return f"Atenção: Não foi possível concluir a operação fiscal. Motivo: {motivo_legivel}"


def _normalizar_retorno_fiscal(contexto: str, retorno: dict[str, Any]) -> dict[str, Any]:
    saida = dict(retorno or {})
    if bool(saida.get("ok")):
        return saida

    msg = str(saida.get("mensagem") or "").strip() or _mensagem_amigavel_erro_fiscal(saida)
    saida["mensagem"] = msg
    _registrar_erro_fiscal(contexto, retorno)
    return saida


def _garantir_arquivo_ini_acbr(caminho_ini: str, cfg: dict[str, Any]) -> None:
    if os.path.exists(caminho_ini):
        return
    conteudo = (
        "[ACBrMonitor]\n"
        f"PastaMonitor={cfg.get('acbr_monitor_path', '')}\n"
        f"ArquivoENT={cfg.get('acbr_entrada', '')}\n"
        f"ArquivoSAI={cfg.get('acbr_saida', '')}\n\n"
        "[Fiscal]\n"
        f"Modalidade={cfg.get('modalidade_fiscal', 'nfe')}\n"
        f"CNPJ={cfg.get('emitente_cnpj', '')}\n"
        f"IE={cfg.get('emitente_ie', '')}\n"
        f"CertificadoA1={cfg.get('acbr_certificado_a1_path', '')}\n"
    )
    with open(caminho_ini, "w", encoding="utf-8") as f:
        f.write(conteudo)


def _garantir_arquivo_setup_txt(cfg: dict[str, Any]) -> None:
    caminho = _arquivo_setup_monitor_txt()
    conteudo = (
        "CONFIGURACAO PADRAO ACBrMonitor\n"
        "================================\n"
        f"Pasta monitor: {cfg.get('acbr_monitor_path', '')}\n"
        f"ENT (entrada): {cfg.get('acbr_entrada', '')}\n"
        f"SAI (saida): {cfg.get('acbr_saida', '')}\n"
        f"INI ACBr: {cfg.get('acbr_ini', '')}\n"
        f"Modalidade fiscal: {cfg.get('modalidade_fiscal', 'nfe')}\n"
    )
    with open(caminho, "w", encoding="utf-8") as f:
        f.write(conteudo)


def _garantir_estrutura_fiscal(parametros: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = dict(parametros or {})
    base = _diretorio_config_fiscal()
    pasta_acbr = str(cfg.get("acbr_path") or os.path.join(base, "acbr")).strip()
    pasta_monitor = str(cfg.get("acbr_monitor_path") or os.path.join(base, "acbr_monitor")).strip()
    pasta_dados_fiscais = str(cfg.get("acbr_storage_path") or os.path.join(_base_runtime_dir(), "fiscais")).strip()

    os.makedirs(base, exist_ok=True)
    os.makedirs(pasta_acbr, exist_ok=True)
    os.makedirs(pasta_dados_fiscais, exist_ok=True)

    cfg["provedor"] = str(cfg.get("provedor") or "acbr").strip().lower()
    cfg["acbr_modo"] = str(cfg.get("acbr_modo") or "monitor").strip().lower()
    cfg["modalidade_fiscal"] = str(cfg.get("modalidade_fiscal") or "nfe").strip().lower()
    cfg["acbr_path"] = pasta_acbr
    cfg["acbr_storage_path"] = pasta_dados_fiscais
    cfg["acbr_ini"] = str(cfg.get("acbr_ini") or os.path.join(base, "acbrlib.ini")).strip()
    cfg["acbr_certificado_a1_path"] = str(
        cfg.get("acbr_certificado_a1_path") or cfg.get("certificado_a1_path") or ""
    ).strip()
    cfg["certificado_a1_path"] = str(cfg.get("acbr_certificado_a1_path") or "").strip()
    cfg["emitente_cnpj"] = str(cfg.get("emitente_cnpj") or "").strip()
    cfg["emitente_ie"] = str(cfg.get("emitente_ie") or "").strip()
    cfg["acbr_token"] = str(cfg.get("acbr_token") or "").strip()
    ambiente = str(cfg.get("ambiente") or "homologacao").strip().lower()
    if ambiente not in {"homologacao", "producao"}:
        ambiente = "homologacao"
    cfg["ambiente"] = ambiente
    if not str(cfg.get("acbr_crypt_key") or "").strip():
        cfg["acbr_crypt_key"] = secrets.token_urlsafe(32)
    if cfg["acbr_modo"] == "monitor":
        os.makedirs(pasta_monitor, exist_ok=True)
        cfg["acbr_monitor_path"] = pasta_monitor
        cfg["acbr_entrada"] = str(cfg.get("acbr_entrada") or os.path.join(pasta_monitor, "ENT.txt")).strip()
        cfg["acbr_saida"] = str(cfg.get("acbr_saida") or os.path.join(pasta_monitor, "SAI.txt")).strip()
        _garantir_arquivo_ini_acbr(cfg["acbr_ini"], cfg)
        _garantir_arquivo_setup_txt(cfg)
    elif cfg["acbr_modo"] == "lib":
        os.makedirs(os.path.dirname(cfg["acbr_ini"]), exist_ok=True)
        parser = configparser.ConfigParser()
        parser.optionxform = str
        if os.path.isfile(cfg["acbr_ini"]):
            parser.read(cfg["acbr_ini"], encoding="utf-8")
        if not parser.has_section("DFe"):
            parser.add_section("DFe")
        parser.set("DFe", "ArquivoPFX", cfg["acbr_certificado_a1_path"])
        if not parser.has_section("NFe"):
            parser.add_section("NFe")
        parser.set("NFe", "Ambiente", "1" if ambiente == "homologacao" else "0")
        parser.set("NFe", "ModeloDF", "0")
        parser.set("NFe", "SalvarArq", "1")
        pastas = os.path.join(pasta_dados_fiscais, "xml")
        parser.set("NFe", "PathSalvar", pastas)
        parser.set("NFe", "PathNFe", os.path.join(pastas, "autorizados"))
        parser.set("NFe", "SalvarEvento", "1")
        parser.set("NFe", "PathEvento", os.path.join(pastas, "eventos"))
        parser.set("NFe", "PathInu", os.path.join(pastas, "inutilizacoes"))
        if not parser.has_section("DANFE"):
            parser.add_section("DANFE")
        parser.set("DANFE", "PathPDF", os.path.join(pasta_dados_fiscais, "danfe"))
        with open(cfg["acbr_ini"], "w", encoding="utf-8") as arquivo:
            parser.write(arquivo)
    return cfg


def _carregar_json_config_fiscal() -> dict[str, Any]:
    caminho = _arquivo_config_fiscal_json()
    if not os.path.exists(caminho):
        return {}
    try:
        with open(caminho, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _salvar_json_config_fiscal(payload: dict[str, Any]) -> None:
    os.makedirs(_diretorio_config_fiscal(), exist_ok=True)
    caminho = _arquivo_config_fiscal_json()
    with open(caminho, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def combinar_parametros_fiscais(parametros_db: dict[str, Any], parametros_json: dict[str, Any]) -> dict[str, Any]:
    """Banco é fonte de verdade; JSON complementa apenas chaves antigas ausentes."""
    resultado = dict(parametros_json or {})
    resultado.update(parametros_db or {})
    return resultado


def inicializar_motor_fiscal(configuracao: ConfiguracaoFiscal | None = None) -> ConfiguracaoFiscal:
    cfg = configuracao or carregar_configuracao_fiscal()
    params = dict(cfg.parametros_gerais) if isinstance(cfg.parametros_gerais, dict) else {}
    params["ambiente"] = str(cfg.ambiente or params.get("ambiente") or "homologacao").strip().lower()
    cfg.parametros_gerais = _garantir_estrutura_fiscal(params)
    return cfg


def verificar_status_motor_fiscal(configuracao: ConfiguracaoFiscal | None = None) -> dict[str, Any]:
    cfg = inicializar_motor_fiscal(configuracao or carregar_configuracao_fiscal())
    params = cfg.parametros_gerais if isinstance(cfg.parametros_gerais, dict) else {}
    provedor = str(params.get("provedor") or "acbr").strip().lower()
    if provedor != "acbr":
        return {
            "ok": True,
            "mensagem": "Provedor fiscal não usa ACBrMonitor.",
            "provedor": provedor,
            "monitor": None,
        }

    modo = str(params.get("acbr_modo") or "monitor").strip().lower()
    if modo == "lib":
        emissor = EmissorFiscalACBr(cfg)
        dlls = emissor._bibliotecas_disponiveis()
        config_ini = str(params.get("acbr_ini") or "").strip()
        disponivel = bool(dlls) and bool(config_ini) and os.path.isfile(config_ini)
        return {
            "ok": disponivel,
            "mensagem": (
                "Biblioteca e configuração ACBrLibNFe localizadas."
                if disponivel
                else "Biblioteca ou configuração ACBrLibNFe compatível não encontrada."
            ),
            "provedor": provedor,
            "modo": "lib",
            "dlls": dlls,
            "monitor": None,
        }

    monitor = consultar_status_acbr_monitor(params)
    ok = bool(monitor.get("ok"))
    return {
        "ok": ok,
        "mensagem": (
            "Motor fiscal detectado e ativo."
            if ok
            else "Motor fiscal não detectado. Isso não bloqueia o uso básico do sistema."
        ),
        "provedor": provedor,
        "monitor": monitor,
        "parametros": params,
    }


# =====================================================================
# MULTI-ESTABELECIMENTO & PERSISTÊNCIA DE NOTAS FISCAIS
# =====================================================================

def _carregar_estabelecimento_padrao() -> dict[str, Any]:
    """Carrega o estabelecimento padrão (id=1) ou o primeiro ativo."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT id, codigo, razao_social, nome_fantasia, cnpj, ie, im, cnae, crt,
                   regime_tributario, endereco_logradouro, endereco_numero, endereco_complemento,
                   endereco_bairro, endereco_cep, endereco_cidade, endereco_uf, endereco_cmun,
                   telefone, email, certificado_a1_path, certificado_senha_dpapi, ambiente,
                   acbr_path, acbr_storage_path, acbr_ini, acbr_crypt_key, acbr_modo,
                   acbr_token, modalidade_fiscal, nfe_serie, nfe_proximo_numero,
                   nfce_serie, nfce_proximo_numero, nfce_csc_id, nfce_csc_token,
                   nfse_prestador_inscricao_municipal, nfse_codigo_ibge,
                   nfse_item_lista_servico, nfse_codigo_servico, nfse_aliquota_iss,
                   nfse_regime_tributario, nfse_provedor, nfse_homologacao_url,
                   nfse_producao_url, nfse_serie, nfse_proximo_numero,
                   transmissao_homologacao_autorizada, ativo
            FROM estabelecimentos_fiscais
            WHERE id = 1 OR (ativo = 1 AND id = (SELECT MIN(id) FROM estabelecimentos_fiscais WHERE ativo = 1))
            ORDER BY id LIMIT 1
            """
        )
        row = cursor.fetchone()
        if not row:
            return {}
        colunas = [desc[0] for desc in cursor.description]
        return dict(zip(colunas, row))


def _salvar_estabelecimento_fiscal(estabelecimento: dict[str, Any]) -> int:
    """Salva ou atualiza um estabelecimento fiscal. Retorna o ID."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        agora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        estab_id = estabelecimento.get("id")
        if estab_id:
            cursor.execute(
                """
                UPDATE estabelecimentos_fiscais SET
                    codigo=?, razao_social=?, nome_fantasia=?, cnpj=?, ie=?, im=?, cnae=?, crt=?,
                    regime_tributario=?, endereco_logradouro=?, endereco_numero=?, endereco_complemento=?,
                    endereco_bairro=?, endereco_cep=?, endereco_cidade=?, endereco_uf=?, endereco_cmun=?,
                    telefone=?, email=?, certificado_a1_path=?, certificado_senha_dpapi=?, ambiente=?,
                    acbr_path=?, acbr_storage_path=?, acbr_ini=?, acbr_crypt_key=?, acbr_modo=?,
                    acbr_token=?, modalidade_fiscal=?, nfe_serie=?, nfe_proximo_numero=?,
                    nfce_serie=?, nfce_proximo_numero=?, nfce_csc_id=?, nfce_csc_token=?,
                    nfse_prestador_inscricao_municipal=?, nfse_codigo_ibge=?,
                    nfse_item_lista_servico=?, nfse_codigo_servico=?, nfse_aliquota_iss=?,
                    nfse_regime_tributario=?, nfse_provedor=?, nfse_homologacao_url=?,
                    nfse_producao_url=?, nfse_serie=?, nfse_proximo_numero=?,
                    transmissao_homologacao_autorizada=?, ativo=?, atualizado_em=?
                WHERE id=?
                """, (
                    estabelecimento.get("codigo"), estabelecimento.get("razao_social"),
                    estabelecimento.get("nome_fantasia"), estabelecimento.get("cnpj"),
                    estabelecimento.get("ie"), estabelecimento.get("im"), estabelecimento.get("cnae"),
                    estabelecimento.get("crt"), estabelecimento.get("regime_tributario"),
                    estabelecimento.get("endereco_logradouro"), estabelecimento.get("endereco_numero"),
                    estabelecimento.get("endereco_complemento"), estabelecimento.get("endereco_bairro"),
                    estabelecimento.get("endereco_cep"), estabelecimento.get("endereco_cidade"),
                    estabelecimento.get("endereco_uf"), estabelecimento.get("endereco_cmun"),
                    estabelecimento.get("telefone"), estabelecimento.get("email"),
                    estabelecimento.get("certificado_a1_path"), estabelecimento.get("certificado_senha_dpapi"),
                    estabelecimento.get("ambiente"), estabelecimento.get("acbr_path"),
                    estabelecimento.get("acbr_storage_path"), estabelecimento.get("acbr_ini"),
                    estabelecimento.get("acbr_crypt_key"), estabelecimento.get("acbr_modo"),
                    estabelecimento.get("acbr_token"), estabelecimento.get("modalidade_fiscal"),
                    estabelecimento.get("nfe_serie"), estabelecimento.get("nfe_proximo_numero"),
                    estabelecimento.get("nfce_serie"), estabelecimento.get("nfce_proximo_numero"),
                    estabelecimento.get("nfce_csc_id"), estabelecimento.get("nfce_csc_token"),
                    estabelecimento.get("nfse_prestador_inscricao_municipal"),
                    estabelecimento.get("nfse_codigo_ibge"), estabelecimento.get("nfse_item_lista_servico"),
                    estabelecimento.get("nfse_codigo_servico"), estabelecimento.get("nfse_aliquota_iss"),
                    estabelecimento.get("nfse_regime_tributario"), estabelecimento.get("nfse_provedor"),
                    estabelecimento.get("nfse_homologacao_url"), estabelecimento.get("nfse_producao_url"),
                    estabelecimento.get("nfse_serie"), estabelecimento.get("nfse_proximo_numero"),
                    estabelecimento.get("transmissao_homologacao_autorizada"),
                    estabelecimento.get("ativo", 1), agora, estab_id
                )
            )
        else:
            cursor.execute(
                """
                INSERT INTO estabelecimentos_fiscais (
                    codigo, razao_social, nome_fantasia, cnpj, ie, im, cnae, crt,
                    regime_tributario, endereco_logradouro, endereco_numero, endereco_complemento,
                    endereco_bairro, endereco_cep, endereco_cidade, endereco_uf, endereco_cmun,
                    telefone, email, certificado_a1_path, certificado_senha_dpapi, ambiente,
                    acbr_path, acbr_storage_path, acbr_ini, acbr_crypt_key, acbr_modo,
                    acbr_token, modalidade_fiscal, nfe_serie, nfe_proximo_numero,
                    nfce_serie, nfce_proximo_numero, nfce_csc_id, nfce_csc_token,
                    nfse_prestador_inscricao_municipal, nfse_codigo_ibge,
                    nfse_item_lista_servico, nfse_codigo_servico, nfse_aliquota_iss,
                    nfse_regime_tributario, nfse_provedor, nfse_homologacao_url,
                    nfse_producao_url, nfse_serie, nfse_proximo_numero,
                    transmissao_homologacao_autorizada, ativo, criado_em, atualizado_em
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    estabelecimento.get("codigo"), estabelecimento.get("razao_social"),
                    estabelecimento.get("nome_fantasia"), estabelecimento.get("cnpj"),
                    estabelecimento.get("ie"), estabelecimento.get("im"), estabelecimento.get("cnae"),
                    estabelecimento.get("crt"), estabelecimento.get("regime_tributario"),
                    estabelecimento.get("endereco_logradouro"), estabelecimento.get("endereco_numero"),
                    estabelecimento.get("endereco_complemento"), estabelecimento.get("endereco_bairro"),
                    estabelecimento.get("endereco_cep"), estabelecimento.get("endereco_cidade"),
                    estabelecimento.get("endereco_uf"), estabelecimento.get("endereco_cmun"),
                    estabelecimento.get("telefone"), estabelecimento.get("email"),
                    estabelecimento.get("certificado_a1_path"), estabelecimento.get("certificado_senha_dpapi"),
                    estabelecimento.get("ambiente"), estabelecimento.get("acbr_path"),
                    estabelecimento.get("acbr_storage_path"), estabelecimento.get("acbr_ini"),
                    estabelecimento.get("acbr_crypt_key"), estabelecimento.get("acbr_modo"),
                    estabelecimento.get("acbr_token"), estabelecimento.get("modalidade_fiscal"),
                    estabelecimento.get("nfe_serie"), estabelecimento.get("nfe_proximo_numero"),
                    estabelecimento.get("nfce_serie"), estabelecimento.get("nfce_proximo_numero"),
                    estabelecimento.get("nfce_csc_id"), estabelecimento.get("nfce_csc_token"),
                    estabelecimento.get("nfse_prestador_inscricao_municipal"),
                    estabelecimento.get("nfse_codigo_ibge"), estabelecimento.get("nfse_item_lista_servico"),
                    estabelecimento.get("nfse_codigo_servico"), estabelecimento.get("nfse_aliquota_iss"),
                    estabelecimento.get("nfse_regime_tributario"), estabelecimento.get("nfse_provedor"),
                    estabelecimento.get("nfse_homologacao_url"), estabelecimento.get("nfse_producao_url"),
                    estabelecimento.get("nfse_serie"), estabelecimento.get("nfse_proximo_numero"),
                    estabelecimento.get("transmissao_homologacao_autorizada", 0),
                    estabelecimento.get("ativo", 1), agora, agora
                )
            )
            estab_id = cursor.lastrowid
        conn.commit()
        return estab_id


def _persistir_nota_fiscal(
    estabelecimento_id: int,
    tipo_documento: str,
    modelo: int,
    serie: int,
    numero: int,
    venda: dict[str, Any],
    retorno_emissao: dict[str, Any],
    xml_conteudo: str = "",
    xml_autorizado_conteudo: str = "",
    danfe_path: str = "",
    pdf_path: str = "",
) -> int:
    """Persiste uma nota fiscal na tabela unificada. Retorna o ID da nota."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        agora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        data_emissao = str(venda.get("date") or agora)
        cliente = venda.get("cliente") or venda.get("destinatario_fiscal") or {}
        cliente_nome = str(cliente.get("nome") or cliente.get("razao_social") or "")
        cliente_cnpj_cpf = str(cliente.get("cpf_cnpj") or cliente.get("document") or "")
        total = float(venda.get("total") or 0)
        valor_servicos = float(venda.get("valor_servicos") or 0)
        valor_produtos = total - valor_servicos if total > valor_servicos else 0
        situacao = str(retorno_emissao.get("status") or "pendente")
        cstat = str(retorno_emissao.get("cStat") or "")
        xmotivo = str(retorno_emissao.get("xMotivo") or retorno_emissao.get("motivo") or "")
        nprotocolo = str(retorno_emissao.get("nProt") or retorno_emissao.get("protocolo") or "")
        nrec = str(retorno_emissao.get("nRec") or "")
        chave_acesso = str(retorno_emissao.get("chave") or "")
        lote = int(venda.get("lote") or retorno_emissao.get("lote") or 1)
        idempotencia_id = str(venda.get("idempotencia_id") or venda.get("sale_id") or "")
        observacao = str(retorno_emissao.get("mensagem") or "")

        cursor.execute(
            """
            INSERT INTO notas_fiscais (
                estabelecimento_id, tipo_documento, modelo, serie, numero,
                chave_acesso, data_emissao, data_autorizacao,
                cliente_nome, cliente_cnpj_cpf, valor_total, valor_servicos, valor_produtos,
                situacao, cstat, xmotivo, nprotocolo, nrec,
                xml_path, xml_autorizado_path, danfe_path, pdf_path,
                lote, idempotencia_id, observacao, criado_em, atualizado_em
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                estabelecimento_id, tipo_documento, modelo, serie, numero,
                chave_acesso, data_emissao, retorno_emissao.get("data_autorizacao") or "",
                cliente_nome, cliente_cnpj_cpf, total, valor_servicos, valor_produtos,
                situacao, cstat, xmotivo, nprotocolo, nrec,
                xml_conteudo[:500] if xml_conteudo else "", xml_autorizado_conteudo[:500] if xml_autorizado_conteudo else "",
                danfe_path, pdf_path,
                lote, idempotencia_id, observacao, agora, agora
            )
        )
        nota_id = cursor.lastrowid

        # Salvar XML completo em arquivo se houver conteúdo
        if xml_autorizado_conteudo or xml_conteudo:
            try:
                pasta_xml = os.path.join(_base_runtime_dir(), "xml", "autorizados")
                os.makedirs(pasta_xml, exist_ok=True)
                nome_arquivo = f"{tipo_documento}_{modelo}_{serie}_{numero}_{chave_acesso[:10] if chave_acesso else nota_id}.xml"
                caminho_xml = os.path.join(pasta_xml, nome_arquivo)
                conteudo_salvar = xml_autorizado_conteudo or xml_conteudo
                with open(caminho_xml, "w", encoding="utf-8") as f:
                    f.write(conteudo_salvar)
                cursor.execute(
                    "UPDATE notas_fiscais SET xml_autorizado_path = ? WHERE id = ?",
                    (caminho_xml, nota_id)
                )
                conn.commit()
            except Exception:
                pass

        return nota_id


def _registrar_historico_nota(
    nota_fiscal_id: int,
    acao: str,
    detalhe: str = "",
    resposta_bruta: str = "",
    usuario: str = "",
    ip: str = "",
) -> None:
    """Registra uma operação no histórico da nota fiscal."""
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO historico_notas_fiscais (
                    nota_fiscal_id, acao, detalhe, resposta_bruta, usuario, ip, criado_em
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (
                    nota_fiscal_id, acao, detalhe, resposta_bruta, usuario, ip,
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                )
            )
            conn.commit()
    except Exception:
        pass


def _atualizar_nota_fiscal_apos_autorizacao(
    nota_id: int,
    retorno: dict[str, Any],
    xml_autorizado: str = "",
    pdf_path: str = "",
) -> None:
    """Atualiza a nota fiscal após autorização/consulta."""
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            situacao = str(retorno.get("status") or "pendente")
            cstat = str(retorno.get("cStat") or "")
            xmotivo = str(retorno.get("xMotivo") or retorno.get("motivo") or "")
            nprotocolo = str(retorno.get("nProt") or retorno.get("protocolo") or "")
            nrec = str(retorno.get("nRec") or "")
            chave_acesso = str(retorno.get("chave") or "")
            data_autorizacao = retorno.get("data_autorizacao") or datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            cursor.execute(
                """
                UPDATE notas_fiscais SET
                    situacao = ?, cstat = ?, xmotivo = ?, nprotocolo = ?, nrec = ?,
                    chave_acesso = COALESCE(NULLIF(?, ''), chave_acesso),
                    data_autorizacao = ?, xml_autorizado_path = ?,
                    pdf_path = COALESCE(NULLIF(?, ''), pdf_path),
                    atualizado_em = ?
                WHERE id = ?
                """, (
                    situacao, cstat, xmotivo, nprotocolo, nrec, chave_acesso,
                    data_autorizacao, xml_autorizado[:500] if xml_autorizado else "",
                    pdf_path, datetime.now().strftime("%Y-%m-%d %H:%M:%S"), nota_id
                )
            )
            conn.commit()

            if xml_autorizado:
                _registrar_historico_nota(nota_id, "autorizacao", "Nota autorizada pela SEFAZ/Prefeitura", str(retorno))
            elif situacao == "rejeitada":
                _registrar_historico_nota(nota_id, "rejeicao", f"Nota rejeitada: {xmotivo}", str(retorno))
    except Exception:
        pass


def _atualizar_nota_fiscal_cancelamento(nota_id: int, retorno: dict[str, Any], justificativa: str = "") -> None:
    """Atualiza a nota fiscal após cancelamento."""
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            situacao = "cancelada" if retorno.get("ok") else "erro_cancelamento"
            cursor.execute(
                """
                UPDATE notas_fiscais SET
                    situacao = ?, xmotivo = COALESCE(NULLIF(?, ''), xmotivo),
                    atualizado_em = ?
                WHERE id = ?
                """, (
                    situacao, justificativa or retorno.get("xMotivo") or retorno.get("motivo") or "",
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S"), nota_id
                )
            )
            conn.commit()
            _registrar_historico_nota(nota_id, "cancelamento", f"Cancelamento: {justificativa}", str(retorno))
    except Exception:
        pass


def _buscar_nota_por_chave_ou_numero(
    estabelecimento_id: int,
    chave: str = "",
    numero: int = 0,
    serie: int = 0,
    modelo: int = 0
) -> dict[str, Any] | None:
    """Busca uma nota fiscal por chave de acesso ou número/serie/modelo."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        if chave:
            cursor.execute(
                "SELECT * FROM notas_fiscais WHERE estabelecimento_id = ? AND chave_acesso = ? ORDER BY id DESC LIMIT 1",
                (estabelecimento_id, chave)
            )
        elif numero and serie and modelo:
            cursor.execute(
                "SELECT * FROM notas_fiscais WHERE estabelecimento_id = ? AND modelo = ? AND serie = ? AND numero = ? ORDER BY id DESC LIMIT 1",
                (estabelecimento_id, modelo, serie, numero)
            )
        else:
            return None
        row = cursor.fetchone()
        if not row:
            return None
        colunas = [desc[0] for desc in cursor.description]
        return dict(zip(colunas, row))


def _listar_notas_fiscais(
    estabelecimento_id: int = 0,
    tipo_documento: str = "",
    modelo: int = 0,
    situacao: str = "",
    data_inicio: str = "",
    data_fim: str = "",
    cliente: str = "",
    numero: int = 0,
    limite: int = 200,
    offset: int = 0
) -> list[dict[str, Any]]:
    """Lista notas fiscais com filtros."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        where = ["1=1"]
        params = []
        if estabelecimento_id:
            where.append("estabelecimento_id = ?")
            params.append(estabelecimento_id)
        if tipo_documento:
            where.append("tipo_documento = ?")
            params.append(tipo_documento)
        if modelo:
            where.append("modelo = ?")
            params.append(modelo)
        if situacao:
            where.append("situacao = ?")
            params.append(situacao)
        if data_inicio:
            where.append("date(data_emissao) >= date(?)")
            params.append(data_inicio)
        if data_fim:
            where.append("date(data_emissao) <= date(?)")
            params.append(data_fim)
        if cliente:
            where.append("(cliente_nome LIKE ? OR cliente_cnpj_cpf LIKE ?)")
            params.append(f"%{cliente}%")
            params.append(f"%{cliente}%")
        if numero:
            where.append("numero = ?")
            params.append(numero)

        sql = f"""
            SELECT * FROM notas_fiscais
            WHERE {' AND '.join(where)}
            ORDER BY data_emissao DESC, id DESC
            LIMIT ? OFFSET ?
        """
        params.extend([limite, offset])
        cursor.execute(sql, params)
        rows = cursor.fetchall()
        colunas = [desc[0] for desc in cursor.description]
        return [dict(zip(colunas, row)) for row in rows]


def _obter_estabelecimento_ativo_para_venda(venda: dict[str, Any]) -> dict[str, Any]:
    """Obtém o estabelecimento fiscal ativo para uma venda."""
    # Primeiro tenta pela configuração global (compatibilidade)
    cfg = carregar_configuracao_fiscal()
    params = cfg.parametros_gerais if isinstance(cfg.parametros_gerais, dict) else {}
    
    # Se a venda tem estabelecimento_id, usa esse
    estab_id = venda.get("estabelecimento_id") or params.get("estabelecimento_id_ativo")
    if estab_id:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM estabelecimentos_fiscais WHERE id = ? AND ativo = 1", (estab_id,))
            row = cursor.fetchone()
            if row:
                colunas = [desc[0] for desc in cursor.description]
                return dict(zip(colunas, row))
    
    # Fallback: primeiro estabelecimento ativo
    return _carregar_estabelecimento_padrao()


def _converter_estabelecimento_para_params(estabelecimento: dict[str, Any]) -> dict[str, Any]:
    """Converte um registro de estabelecimento para o formato de parâmetros usado pelo ACBr."""
    if not estabelecimento:
        return {}
    return {
        "estabelecimento_id": estabelecimento.get("id"),
        "emitente_cnpj": estabelecimento.get("cnpj", ""),
        "emitente_ie": estabelecimento.get("ie", ""),
        "emitente_im": estabelecimento.get("im", ""),
        "emitente_razao_social": estabelecimento.get("razao_social", ""),
        "emitente_nome_fantasia": estabelecimento.get("nome_fantasia", ""),
        "emitente_crt": estabelecimento.get("crt", 1),
        "emitente_regime_tributario": estabelecimento.get("regime_tributario", ""),
        "emitente_logradouro": estabelecimento.get("endereco_logradouro", ""),
        "emitente_numero": estabelecimento.get("endereco_numero", ""),
        "emitente_complemento": estabelecimento.get("endereco_complemento", ""),
        "emitente_bairro": estabelecimento.get("endereco_bairro", ""),
        "emitente_cep": estabelecimento.get("endereco_cep", ""),
        "emitente_cidade": estabelecimento.get("endereco_cidade", ""),
        "emitente_uf": estabelecimento.get("endereco_uf", ""),
        "emitente_cmun": estabelecimento.get("endereco_cmun", ""),
        "emitente_telefone": estabelecimento.get("telefone", ""),
        "emitente_email": estabelecimento.get("email", ""),
        "acbr_certificado_a1_path": estabelecimento.get("certificado_a1_path", ""),
        "certificado_a1_path": estabelecimento.get("certificado_a1_path", ""),
        "acbr_certificado_senha_dpapi": estabelecimento.get("certificado_senha_dpapi", ""),
        "ambiente": estabelecimento.get("ambiente", "homologacao"),
        "acbr_path": estabelecimento.get("acbr_path", ""),
        "acbr_storage_path": estabelecimento.get("acbr_storage_path", ""),
        "acbr_ini": estabelecimento.get("acbr_ini", ""),
        "acbr_crypt_key": estabelecimento.get("acbr_crypt_key", ""),
        "acbr_modo": estabelecimento.get("acbr_modo", "lib"),
        "acbr_token": estabelecimento.get("acbr_token", ""),
        "modalidade_fiscal": estabelecimento.get("modalidade_fiscal", "nfe"),
        "acbr_serie_nfe": estabelecimento.get("nfe_serie", 1),
        "acbr_proximo_numero_nfe": estabelecimento.get("nfe_proximo_numero", 1),
        "acbr_serie_nfce": estabelecimento.get("nfce_serie", 1),
        "acbr_proximo_numero_nfce": estabelecimento.get("nfce_proximo_numero", 1),
        "nfce_csc_id": estabelecimento.get("nfce_csc_id", ""),
        "nfce_csc_token": estabelecimento.get("nfce_csc_token", ""),
        "prestador_inscricao_municipal": estabelecimento.get("nfse_prestador_inscricao_municipal", ""),
        "prestador_cnpj": estabelecimento.get("cnpj", ""),
        "prestador_razao_social": estabelecimento.get("razao_social", ""),
        "prestador_municipio": estabelecimento.get("endereco_cidade", ""),
        "prestador_uf": estabelecimento.get("endereco_uf", ""),
        "prestador_cep": estabelecimento.get("endereco_cep", ""),
        "prestador_logradouro": estabelecimento.get("endereco_logradouro", ""),
        "prestador_numero": estabelecimento.get("endereco_numero", ""),
        "prestador_bairro": estabelecimento.get("endereco_bairro", ""),
        "codigo_ibge": estabelecimento.get("nfse_codigo_ibge", ""),
        "item_lista_servico": estabelecimento.get("nfse_item_lista_servico", ""),
        "codigo_servico": estabelecimento.get("nfse_codigo_servico", ""),
        "aliquota_iss": estabelecimento.get("nfse_aliquota_iss", ""),
        "regime_tributario": estabelecimento.get("nfse_regime_tributario", ""),
        "nfse_provedor": estabelecimento.get("nfse_provedor", ""),
        "nfse_homologacao_url": estabelecimento.get("nfse_homologacao_url", ""),
        "nfse_producao_url": estabelecimento.get("nfse_producao_url", ""),
        "nfse_serie": estabelecimento.get("nfse_serie", 1),
        "nfse_proximo_numero": estabelecimento.get("nfse_proximo_numero", 1),
        "acbr_transmissao_homologacao_autorizada": bool(estabelecimento.get("transmissao_homologacao_autorizada", 0)),
    }


def _normalizar_ncm(valor: Any) -> str:
    return "".join(ch for ch in str(valor or "") if ch.isdigit())


@dataclass
class ConfiguracaoFiscal:
    api_key_plugnotas: str = ""
    api_key_focusnfe: str = ""
    ambiente: str = "homologacao"
    parametros_gerais: dict[str, Any] | None = None

    def to_db(self) -> tuple[str, str, str, str]:
        parametros = self.parametros_gerais if isinstance(self.parametros_gerais, dict) else {}
        return (
            str(self.api_key_plugnotas or "").strip(),
            str(self.api_key_focusnfe or "").strip(),
            str(self.ambiente or "homologacao").strip().lower(),
            json.dumps(parametros, ensure_ascii=False),
        )


class InterfaceEmissorFiscal(ABC):
    @abstractmethod
    def enviar_venda(self, venda: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def cancelar_nota(self, referencia: str) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def inutilizar_nota(self, referencia: str) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def consultar_status(self, referencia: str) -> dict[str, Any]:
        raise NotImplementedError


class EmissorFiscalStandalone(InterfaceEmissorFiscal):
    def enviar_venda(self, venda: dict[str, Any]) -> dict[str, Any]:
        return {
            "ok": True,
            "modo": "standalone",
            "status": "ignorado",
            "motivo": "configuracao_fiscal_incompleta_ou_sem_adaptador",
            "sale_id": venda.get("sale_id"),
        }

    def cancelar_nota(self, referencia: str) -> dict[str, Any]:
        return {
            "ok": True,
            "modo": "standalone",
            "status": "ignorado",
            "motivo": "adaptador_fiscal_nao_configurado",
            "referencia": referencia,
        }

    def inutilizar_nota(self, referencia: str) -> dict[str, Any]:
        return {
            "ok": True,
            "modo": "standalone",
            "status": "ignorado",
            "motivo": "adaptador_fiscal_nao_configurado",
            "referencia": referencia,
        }

    def consultar_status(self, referencia: str) -> dict[str, Any]:
        return {
            "ok": True,
            "modo": "standalone",
            "status": "indisponivel",
            "motivo": "adaptador_fiscal_nao_configurado",
            "referencia": referencia,
        }


class EmissorFiscalACBr(InterfaceEmissorFiscal):
    _DLL_POR_ARQUITETURA = {8: "ACBrNFe64.dll", 4: "ACBrNFe32.dll"}

    def __init__(self, configuracao: ConfiguracaoFiscal):
        self.configuracao = configuracao

    def _resolver_pasta_acbr(self) -> str:
        parametros = self.configuracao.parametros_gerais if isinstance(self.configuracao.parametros_gerais, dict) else {}
        pasta = str(parametros.get("acbr_path") or "").strip()
        if pasta:
            return pasta
        return os.path.join(os.path.dirname(CAMINHO_BANCO), "acbr")

    def _bibliotecas_disponiveis(self) -> list[str]:
        pasta = self._resolver_pasta_acbr()
        if not os.path.isdir(pasta):
            return []
        try:
            esperado = self._DLL_POR_ARQUITETURA.get(ctypes.sizeof(ctypes.c_void_p))
            return [nome for nome in os.listdir(pasta) if esperado and nome.lower() == esperado.lower()]
        except Exception:
            return []

    def _status_monitor(self) -> dict[str, Any]:
        parametros = self.configuracao.parametros_gerais if isinstance(self.configuracao.parametros_gerais, dict) else {}
        retorno = consultar_status_acbr_monitor(parametros)
        return {
            "ok": bool(retorno.get("ok")),
            "modo": "acbr_monitor",
            "acbr_path": self._resolver_pasta_acbr(),
            "monitor": retorno,
        }

    def _resolver_dll(self, dlls: list[str]) -> str:
        pasta = self._resolver_pasta_acbr()
        return os.path.join(pasta, dlls[0]) if dlls else ""

    def _chamada_real_acbr(self, dll_path: str) -> dict[str, Any]:
        if os.name != "nt":
            return {
                "ok": False,
                "motivo": "acbr_suportado_apenas_windows",
                "dll_path": dll_path,
            }

        try:
            lib = ctypes.WinDLL(dll_path)
        except Exception as exc:
            return {
                "ok": False,
                "motivo": "falha_carregar_dll",
                "dll_path": dll_path,
                "erro": str(exc),
            }

        retorno: dict[str, Any] = {
            "ok": True,
            "dll_path": dll_path,
            "funcao_inicializar_encontrada": hasattr(lib, "NFE_Inicializar"),
            "funcao_finalizar_encontrada": hasattr(lib, "NFE_Finalizar"),
        }

        if not hasattr(lib, "NFE_Inicializar"):
            retorno["ok"] = False
            retorno["motivo"] = "funcao_nfe_inicializar_nao_encontrada"
            return retorno

        parametros = self.configuracao.parametros_gerais if isinstance(self.configuracao.parametros_gerais, dict) else {}
        ini_path = str(parametros.get("acbr_ini") or "").strip()
        crypt_key = str(parametros.get("acbr_crypt_key") or "").strip()

        inicializar = lib.NFE_Inicializar
        inicializar.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
        inicializar.restype = ctypes.c_int

        ret_init = int(
            inicializar(
                ini_path.encode("utf-8") if ini_path else b"",
                crypt_key.encode("utf-8") if crypt_key else b"",
            )
        )
        retorno["ret_inicializar"] = ret_init

        if hasattr(lib, "NFE_Finalizar"):
            finalizar = lib.NFE_Finalizar
            finalizar.argtypes = []
            finalizar.restype = ctypes.c_int
            retorno["ret_finalizar"] = int(finalizar())

        retorno["ok"] = ret_init == 0
        if ret_init != 0:
            retorno["motivo"] = "nfe_inicializar_retorno_nao_zero"
        return retorno

    def enviar_venda(self, venda: dict[str, Any]) -> dict[str, Any]:
        parametros = self.configuracao.parametros_gerais if isinstance(self.configuracao.parametros_gerais, dict) else {}
        sale_id = venda.get("sale_id") if isinstance(venda, dict) else None
        modo = str(parametros.get("acbr_modo") or "monitor").strip().lower()
        if modo != "lib":
            return {
                "ok": False,
                "modo": "acbr_monitor",
                "status": "integracao_pendente",
                "motivo": "acbr_monitor_nao_emite_nesta_integracao",
                "sale_id": sale_id,
            }

        ambiente = str(self.configuracao.ambiente or "").strip().lower()
        if ambiente not in {"homologacao", "homologação"}:
            return {
                "ok": False,
                "modo": "acbr_lib",
                "status": "bloqueada",
                "motivo": "ambiente_producao_bloqueado_nesta_etapa",
                "sale_id": sale_id,
            }

        if not bool(parametros.get("acbr_transmissao_homologacao_autorizada", False)):
            return {
                "ok": False,
                "modo": "acbr_lib",
                "status": "bloqueada",
                "motivo": "transmissao_homologacao_nao_autorizada_na_configuracao",
                "sale_id": sale_id,
            }

        arquivo_ini = str((venda or {}).get("acbr_documento_ini") or "").strip()
        lote = (venda or {}).get("acbr_lote")
        modo_envio = (venda or {}).get("acbr_sincrono")
        try:
            sale_id_numero = int(sale_id or 0)
        except (TypeError, ValueError):
            sale_id_numero = 0
        if not arquivo_ini or lote in (None, "") or not isinstance(modo_envio, bool) or sale_id_numero <= 0:
            return {
                "ok": False,
                "modo": "acbr_lib",
                "status": "pendente",
                "motivo": "documento_fiscal_ou_configuracao_ausente",
                "sale_id": sale_id,
            }

        dlls = self._bibliotecas_disponiveis()
        if not dlls:
            return {
                "ok": False,
                "modo": "acbr_lib",
                "status": "indisponivel",
                "motivo": "dll_acbr_nfe_compativel_ausente",
                "sale_id": sale_id,
            }

        certificado = str(parametros.get("acbr_certificado_a1_path") or "").strip()
        senha_protegida = str(parametros.get("acbr_certificado_senha_dpapi") or "").strip()
        if not certificado or not senha_protegida:
            return {
                "ok": False,
                "modo": "acbr_lib",
                "status": "bloqueada",
                "motivo": "certificado_a1_ou_senha_protegida_ausente",
                "sale_id": sale_id,
            }
        try:
            from core.fiscal.seguranca import revelar_senha_certificado, validar_certificado_a1

            senha_certificado = revelar_senha_certificado(senha_protegida)
            validacao_certificado = validar_certificado_a1(certificado, senha_certificado, str(parametros.get("emitente_cnpj") or ""))
        except Exception:
            validacao_certificado = {"ok": False, "motivo": "senha_certificado_protegida_invalida"}
            senha_certificado = ""
        if not validacao_certificado.get("ok"):
            return {
                "ok": False,
                "modo": "acbr_lib",
                "status": "bloqueada",
                "motivo": str(validacao_certificado.get("motivo") or "certificado_a1_invalido"),
                "sale_id": sale_id,
            }

        from core.fiscal.acbr_lib_nfe import ACBrLibNFe

        adaptador = ACBrLibNFe(
            self._resolver_dll(dlls),
            str(parametros.get("acbr_ini") or ""),
            str(parametros.get("acbr_crypt_key") or ""),
            state_dir=os.path.join(_base_runtime_dir(), "fiscais", "estado"),
        )
        retorno = adaptador.emitir_ini(
            arquivo_ini,
            lote,
            sincrono=modo_envio,
            idempotencia_id=f"nfe:{sale_id_numero}",
            certificado_a1=certificado,
            senha_certificado=senha_certificado,
        )
        retorno.update({"modo": "acbr_lib", "sale_id": sale_id})
        return retorno

    def cancelar_nota(self, referencia: str) -> dict[str, Any]:
        try:
            pedido = json.loads(str(referencia or ""))
        except (TypeError, ValueError):
            return {"ok": False, "modo": "acbr_lib", "status": "bloqueada", "motivo": "pedido_cancelamento_invalido"}
        if not isinstance(pedido, dict):
            return {"ok": False, "modo": "acbr_lib", "status": "bloqueada", "motivo": "pedido_cancelamento_invalido"}
        parametros = self.configuracao.parametros_gerais if isinstance(self.configuracao.parametros_gerais, dict) else {}
        if str(parametros.get("acbr_modo") or "").strip().lower() != "lib":
            return {"ok": False, "modo": "acbr_lib", "status": "bloqueada", "motivo": "acbr_lib_nao_configurada"}
        if str(self.configuracao.ambiente or "").strip().lower() not in {"homologacao", "homologa\u00e7\u00e3o"}:
            return {"ok": False, "modo": "acbr_lib", "status": "bloqueada", "motivo": "ambiente_producao_bloqueado_nesta_etapa"}
        if not bool(parametros.get("acbr_transmissao_homologacao_autorizada", False)):
            return {"ok": False, "modo": "acbr_lib", "status": "bloqueada", "motivo": "transmissao_homologacao_nao_autorizada_na_configuracao"}
        dlls = self._bibliotecas_disponiveis()
        if not dlls or not os.path.isfile(str(parametros.get("acbr_ini") or "")):
            return {"ok": False, "modo": "acbr_lib", "status": "indisponivel", "motivo": "dll_ou_configuracao_acbr_ausente"}
        certificado = str(parametros.get("acbr_certificado_a1_path") or "").strip()
        senha_protegida = str(parametros.get("acbr_certificado_senha_dpapi") or "").strip()
        if not certificado or not senha_protegida:
            return {"ok": False, "modo": "acbr_lib", "status": "bloqueada", "motivo": "certificado_a1_ou_senha_protegida_ausente"}
        try:
            from core.fiscal.seguranca import revelar_senha_certificado, validar_certificado_a1

            senha = revelar_senha_certificado(senha_protegida)
            validacao = validar_certificado_a1(certificado, senha, str(parametros.get("emitente_cnpj") or ""))
        except Exception:
            validacao = {"ok": False, "motivo": "senha_certificado_protegida_invalida"}
            senha = ""
        if not validacao.get("ok"):
            return {"ok": False, "modo": "acbr_lib", "status": "bloqueada", "motivo": str(validacao.get("motivo") or "certificado_a1_invalido")}
        try:
            sale_id = int(pedido.get("sale_id") or 0)
        except (TypeError, ValueError):
            sale_id = 0
        if sale_id <= 0:
            return {"ok": False, "modo": "acbr_lib", "status": "bloqueada", "motivo": "venda_nao_identificada"}
        from core.fiscal.acbr_lib_nfe import ACBrLibNFe

        adaptador = ACBrLibNFe(
            self._resolver_dll(dlls), str(parametros.get("acbr_ini") or ""),
            str(parametros.get("acbr_crypt_key") or ""),
            state_dir=os.path.join(_base_runtime_dir(), "fiscais", "estado"),
        )
        retorno = adaptador.cancelar_nfe(
            str(pedido.get("chave") or ""), str(pedido.get("nProt") or ""),
            str(pedido.get("justificativa") or ""), str(parametros.get("emitente_cnpj") or ""),
            pedido.get("lote"), sale_id=sale_id,
        )
        retorno.update({"modo": "acbr_lib", "sale_id": sale_id})
        return retorno

    def inutilizar_nota(self, referencia: str) -> dict[str, Any]:
        try:
            pedido = json.loads(str(referencia or ""))
        except (TypeError, ValueError):
            return {"ok": False, "modo": "acbr_lib", "status": "bloqueada", "motivo": "pedido_inutilizacao_invalido"}
        if not isinstance(pedido, dict):
            return {"ok": False, "modo": "acbr_lib", "status": "bloqueada", "motivo": "pedido_inutilizacao_invalido"}
        parametros = self.configuracao.parametros_gerais if isinstance(self.configuracao.parametros_gerais, dict) else {}
        if str(parametros.get("acbr_modo") or "").strip().lower() != "lib":
            return {"ok": False, "modo": "acbr_lib", "status": "bloqueada", "motivo": "acbr_lib_nao_configurada"}
        if str(self.configuracao.ambiente or "").strip().lower() not in {"homologacao", "homologa\u00e7\u00e3o"}:
            return {"ok": False, "modo": "acbr_lib", "status": "bloqueada", "motivo": "ambiente_producao_bloqueado_nesta_etapa"}
        if not bool(parametros.get("acbr_transmissao_homologacao_autorizada", False)):
            return {"ok": False, "modo": "acbr_lib", "status": "bloqueada", "motivo": "transmissao_homologacao_nao_autorizada_na_configuracao"}
        dlls = self._bibliotecas_disponiveis()
        if not dlls or not os.path.isfile(str(parametros.get("acbr_ini") or "")):
            return {"ok": False, "modo": "acbr_lib", "status": "indisponivel", "motivo": "dll_ou_configuracao_acbr_ausente"}
        certificado = str(parametros.get("acbr_certificado_a1_path") or "").strip()
        senha_protegida = str(parametros.get("acbr_certificado_senha_dpapi") or "").strip()
        if not certificado or not senha_protegida:
            return {"ok": False, "modo": "acbr_lib", "status": "bloqueada", "motivo": "certificado_a1_ou_senha_protegida_ausente"}
        try:
            from core.fiscal.seguranca import revelar_senha_certificado, validar_certificado_a1

            senha = revelar_senha_certificado(senha_protegida)
            validacao = validar_certificado_a1(certificado, senha, str(parametros.get("emitente_cnpj") or ""))
        except Exception:
            validacao = {"ok": False, "motivo": "senha_certificado_protegida_invalida"}
            senha = ""
        if not validacao.get("ok"):
            return {"ok": False, "modo": "acbr_lib", "status": "bloqueada", "motivo": str(validacao.get("motivo") or "certificado_a1_invalido")}
        from core.fiscal.acbr_lib_nfe import ACBrLibNFe

        adaptador = ACBrLibNFe(
            self._resolver_dll(dlls), str(parametros.get("acbr_ini") or ""),
            str(parametros.get("acbr_crypt_key") or ""),
            state_dir=os.path.join(_base_runtime_dir(), "fiscais", "estado"),
        )
        retorno = adaptador.inutilizar_nfe(
            cnpj_emitente=str(parametros.get("emitente_cnpj") or ""),
            justificativa=str(pedido.get("justificativa") or ""),
            ano=int(pedido.get("ano") or 0),
            modelo=int(pedido.get("modelo") or 1),
            serie=int(pedido.get("serie") or 1),
            numero_inicial=int(pedido.get("numero_inicial") or 0),
            numero_final=int(pedido.get("numero_final") or 0),
            lote=int(pedido.get("lote") or 1),
        )
        retorno.update({"modo": "acbr_lib"})
        return retorno

    def gerar_danfe_pdf(self, venda: dict[str, Any], pasta_saida: str | None = None) -> dict[str, Any]:
        parametros = self.configuracao.parametros_gerais if isinstance(self.configuracao.parametros_gerais, dict) else {}
        if str(parametros.get("acbr_modo") or "").strip().lower() != "lib":
            return {"ok": False, "modo": "acbr_lib", "status": "bloqueada", "motivo": "danfe_exige_acbr_lib"}
        try:
            sale_id = int((venda or {}).get("sale_id") or 0)
        except (TypeError, ValueError):
            sale_id = 0
        if sale_id <= 0:
            return {"ok": False, "modo": "acbr_lib", "status": "bloqueada", "motivo": "venda_nao_identificada"}
        dlls = self._bibliotecas_disponiveis()
        if not dlls or not os.path.isfile(str(parametros.get("acbr_ini") or "")):
            return {"ok": False, "modo": "acbr_lib", "status": "indisponivel", "motivo": "dll_ou_configuracao_acbr_ausente"}
        from core.fiscal.acbr_lib_nfe import ACBrLibNFe

        adaptador = ACBrLibNFe(
            self._resolver_dll(dlls), str(parametros.get("acbr_ini") or ""),
            str(parametros.get("acbr_crypt_key") or ""),
            state_dir=os.path.join(_base_runtime_dir(), "fiscais", "estado"),
        )
        retorno = adaptador.gerar_danfe_pdf(
            str((venda or {}).get("arquivo_xml") or ""), str((venda or {}).get("nProt") or ""),
            sale_id=sale_id, pasta_saida=pasta_saida,
        )
        retorno.update({"modo": "acbr_lib", "sale_id": sale_id})
        if retorno.get("ok"):
            retorno["mensagem"] = "DANFE gerado pela ACBrLib a partir do XML autorizado."
        return retorno

    def _carregar_estados_locais(self) -> list[dict[str, Any]]:
        """Lê todos os arquivos de estado fiscal locais para consulta offline."""
        estados: list[dict[str, Any]] = []
        state_dir = Path(os.path.join(_base_runtime_dir(), "fiscais", "estado"))
        if not state_dir.is_dir():
            return estados
        for arquivo in state_dir.glob("*.json"):
            try:
                estado = json.loads(arquivo.read_text(encoding="utf-8"))
                if isinstance(estado, dict):
                    estado["_arquivo"] = str(arquivo)
                    estados.append(estado)
            except (OSError, ValueError):
                continue
        return estados

    def _buscar_nrec_por_referencia(self, referencia: str) -> str | None:
        """Busca o nRec de uma nota fiscal local a partir de uma referência.

        A referência pode ser um nRec, nProt, sale_id ou chave de acesso.
        Não há função da DLL para consultar diretamente por chave de acesso;
        recuperamos o nRec do estado local e depois consultamos via NFE_ConsultarRecibo.
        """
        ref = str(referencia or "").strip()
        if not ref:
            return None
        for estado in self._carregar_estados_locais():
            nrec = str(estado.get("nRec") or "").strip()
            nprot = str(estado.get("nProt") or "").strip()
            sale_id = str(estado.get("sale_id") or "").strip()
            if ref in {nrec, nprot, sale_id} and nrec:
                return nrec
            arquivo_xml = str(estado.get("arquivo_xml") or "").strip()
            if arquivo_xml:
                try:
                    xml_texto = Path(arquivo_xml).read_text(encoding="utf-8")
                    import xml.etree.ElementTree as ET

                    raiz = ET.fromstring(xml_texto)
                    for elemento in raiz.iter():
                        if elemento.tag.rsplit("}", 1)[-1] == "infNFe":
                            identificador = str(elemento.attrib.get("Id") or "")
                            chave = identificador.removeprefix("NFe")
                            if len(chave) == 44 and chave == ref:
                                return nrec
                            break
                except (OSError, ValueError, ET.ParseError):
                    continue
        return None

    def consultar_status(self, referencia: str) -> dict[str, Any]:
        """Consulta a situação de uma nota fiscal pela ACBrLibNFe.

        Usa NFE_ConsultarRecibo com o nRec recuperado do estado local,
        já que a DLL disponível não expõe consulta direta por chave de acesso.
        """
        parametros = self.configuracao.parametros_gerais if isinstance(self.configuracao.parametros_gerais, dict) else {}
        if str(parametros.get("acbr_modo") or "").strip().lower() != "lib":
            return {
                "ok": False,
                "modo": "acbr_lib",
                "status": "bloqueada",
                "motivo": "consulta_exige_acbr_lib",
                "referencia": referencia,
            }
        dlls = self._bibliotecas_disponiveis()
        if not dlls or not os.path.isfile(str(parametros.get("acbr_ini") or "")):
            return {
                "ok": False,
                "modo": "acbr_lib",
                "status": "indisponivel",
                "motivo": "dll_ou_configuracao_acbr_ausente",
                "referencia": referencia,
            }
        nrec = self._buscar_nrec_por_referencia(referencia)
        if not nrec:
            return {
                "ok": False,
                "modo": "acbr_lib",
                "status": "bloqueada",
                "motivo": "referencia_nao_encontrada_localmente",
                "referencia": referencia,
            }
        try:
            from core.fiscal.acbr_lib_nfe import ACBrLibNFe

            adaptador = ACBrLibNFe(
                self._resolver_dll(dlls),
                str(parametros.get("acbr_ini") or ""),
                str(parametros.get("acbr_crypt_key") or ""),
                state_dir=os.path.join(_base_runtime_dir(), "fiscais", "estado"),
            )
            retorno = adaptador.consultar_recibo(nrec)
            retorno.update({"modo": "acbr_lib", "referencia": referencia, "nRec": nrec})
            return retorno
        except Exception as exc:
            return {
                "ok": False,
                "modo": "acbr_lib",
                "status": "erro",
                "motivo": str(exc),
                "referencia": referencia,
            }


def enriquecer_venda_com_ncm(venda: dict[str, Any]) -> dict[str, Any]:
    venda_saida = dict(venda or {})
    itens = [dict(item) for item in list(venda_saida.get("items") or [])]
    produto_ids = [int(item.get("produto_id") or 0) for item in itens if int(item.get("produto_id") or 0) > 0]

    mapa_ncm: dict[int, str] = {}
    if produto_ids:
        placeholders = ",".join("?" for _ in produto_ids)
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                f"SELECT id, COALESCE(ncm, '') FROM produtos WHERE id IN ({placeholders})",
                tuple(produto_ids),
            )
            mapa_ncm = {int(row[0]): _normalizar_ncm(row[1]) for row in cursor.fetchall()}

    itens_saida = []
    for item in itens:
        pid = int(item.get("produto_id") or 0)
        ncm_item = _normalizar_ncm(item.get("ncm") or mapa_ncm.get(pid, ""))
        item["ncm"] = ncm_item
        itens_saida.append(item)

    venda_saida["items"] = itens_saida
    return venda_saida


def montar_payload_nota_fiscal(venda: dict[str, Any]) -> dict[str, Any]:
    venda_fiscal = enriquecer_venda_com_ncm(venda)
    itens_payload = []

    for item in list(venda_fiscal.get("items") or []):
        ncm = _normalizar_ncm(item.get("ncm"))
        if len(ncm) != 8:
            raise ValueError(f"NCM obrigatório e inválido para o item: {item.get('nome_produto') or item.get('produto_id')}")
        itens_payload.append(
            {
                "produto_id": int(item.get("produto_id") or 0),
                "nome_produto": str(item.get("nome_produto") or "").strip(),
                "quantidade": int(item.get("quantidade") or 0),
                "preco_unitario": float(item.get("preco_unitario") or 0),
                "total_item": float(item.get("total_item") or 0),
                "ncm": ncm,
            }
        )

    return {
        "fiscal_tipo": str(venda_fiscal.get("fiscal_tipo") or "nfe").strip().lower(),
        "sale_id": venda_fiscal.get("sale_id"),
        "date": venda_fiscal.get("date"),
        "total": float(venda_fiscal.get("total") or 0),
        "payment_method": venda_fiscal.get("payment_method"),
        "items": itens_payload,
    }


def validar_prerequisitos_documento_nfe(venda: dict[str, Any], parametros: dict[str, Any]) -> list[str]:
    """Lista campos de origem pendentes; nunca completa dados fiscais por suposição."""
    faltantes: list[str] = []
    params = parametros if isinstance(parametros, dict) else {}
    for chave, rotulo in (
        ("emitente_razao_social", "Razão social do emitente (Dados da Oficina)"),
        ("emitente_crt", "CRT/regime tributário do emitente (contador/configuração fiscal)"),
        ("emitente_uf", "UF do emitente (Dados da Oficina)"),
        ("emitente_cmun", "Código IBGE do município do emitente (Dados da Oficina)"),
        ("emitente_logradouro", "Logradouro do emitente (Dados da Oficina)"),
        ("emitente_numero", "Número do endereço do emitente (Dados da Oficina)"),
        ("emitente_bairro", "Bairro do emitente (Dados da Oficina)"),
        ("emitente_cep", "CEP do emitente (Dados da Oficina)"),
        ("acbr_serie_nfe", "Série fiscal da NF-e (configuração fiscal aprovada)"),
        ("acbr_proximo_numero_nfe", "Próximo número fiscal reservado (controle fiscal)"),
    ):
        if not str(params.get(chave) or "").strip():
            faltantes.append(rotulo)

    destinatario = venda.get("destinatario_fiscal") if isinstance(venda.get("destinatario_fiscal"), dict) else {}
    for chave, rotulo in (
        ("cpf_cnpj", "CPF/CNPJ do destinatário (cadastro do cliente)"),
        ("cep", "CEP do destinatário (cadastro do cliente)"),
        ("rua", "Logradouro do destinatário (cadastro do cliente)"),
        ("numero", "Número do endereço do destinatário (cadastro do cliente)"),
        ("cidade", "Município do destinatário (cadastro do cliente)"),
        ("estado", "UF do destinatário (cadastro do cliente)"),
        ("codigo_municipio", "Código IBGE do município do destinatário (cadastro do cliente)"),
    ):
        if not str(destinatario.get(chave) or "").strip():
            faltantes.append(rotulo)

    itens = list(venda.get("items") or [])
    if not itens:
        faltantes.append("Itens da venda (PDV)")
    for indice, item in enumerate(itens, start=1):
        nome = str(item.get("nome_produto") or f"Item {indice}")
        fiscal = item.get("tributacao") if isinstance(item.get("tributacao"), dict) else {}
        for chave, rotulo in (("ncm", "NCM"), ("cfop", "CFOP"), ("unidade", "unidade comercial"), ("origem", "origem da mercadoria"), ("pis_cst", "CST de PIS"), ("cofins_cst", "CST de COFINS")):
            valor = item.get(chave) if chave in item else fiscal.get(chave)
            if not str(valor or "").strip():
                faltantes.append(f"{rotulo} do produto {nome} (cadastro fiscal do produto)")
        if not str(fiscal.get("csosn") or fiscal.get("cst") or "").strip():
            faltantes.append(f"CSOSN ou CST de ICMS do produto {nome} (contador/configuração fiscal)")
    if not str(venda.get("fiscal_numero") or "").strip():
        faltantes.append("Número oficial do documento (controle fiscal; não usar o ID da venda)")
    if not str(venda.get("fiscal_natureza_operacao") or "").strip():
        faltantes.append("Natureza da operação (configuração fiscal aprovada)")
    return faltantes


def _provedor_fiscal(configuracao: ConfiguracaoFiscal) -> str:
    parametros = configuracao.parametros_gerais if isinstance(configuracao.parametros_gerais, dict) else {}
    provedor = str(parametros.get("provedor") or "").strip().lower()
    return provedor


def _tabela_configuracao_fiscal_existe() -> bool:
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'configuracao_fiscal' LIMIT 1"
        )
        return cursor.fetchone() is not None


def _garantir_tabela_configuracao_fiscal() -> None:
    """Garante apenas a tabela fiscal; não migra nem altera o cadastro de produtos."""
    with get_db_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS configuracao_fiscal (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                api_key_plugnotas TEXT,
                api_key_focusnfe TEXT,
                ambiente TEXT DEFAULT 'homologacao',
                parametros_gerais TEXT
            )
            """
        )
        conn.execute(
            "INSERT OR IGNORE INTO configuracao_fiscal "
            "(id, api_key_plugnotas, api_key_focusnfe, ambiente, parametros_gerais) "
            "VALUES (1, '', '', 'homologacao', '{}')"
        )
        conn.commit()


def carregar_configuracao_fiscal() -> ConfiguracaoFiscal:
    row = ("", "", "homologacao", "{}")
    if _tabela_configuracao_fiscal_existe():
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT
                    COALESCE(api_key_plugnotas, ''),
                    COALESCE(api_key_focusnfe, ''),
                    COALESCE(ambiente, 'homologacao'),
                    COALESCE(parametros_gerais, '{}')
                FROM configuracao_fiscal
                WHERE id = 1
                """
            )
            row = cursor.fetchone() or row

    try:
        parametros_db = json.loads(str(row[3] or "{}").strip() or "{}")
        if not isinstance(parametros_db, dict):
            parametros_db = {}
    except Exception:
        parametros_db = {}

    parametros_json = _carregar_json_config_fiscal()
    # O banco é a fonte de verdade. JSON só completa chaves ainda ausentes,
    # preservando instalações antigas sem permitir que uma cópia obsoleta
    # sobrescreva uma alteração salva pela tela.
    parametros = combinar_parametros_fiscais(parametros_db, parametros_json)

    cfg = ConfiguracaoFiscal(
        api_key_plugnotas=str(row[0] or "").strip(),
        api_key_focusnfe=str(row[1] or "").strip(),
        ambiente=str(row[2] or "homologacao").strip().lower() or "homologacao",
        parametros_gerais=parametros,
    )
    cfg.parametros_gerais["ambiente"] = cfg.ambiente
    return inicializar_motor_fiscal(cfg)


def salvar_configuracao_fiscal(configuracao: ConfiguracaoFiscal) -> None:
    configuracao = inicializar_motor_fiscal(configuracao)
    _garantir_tabela_configuracao_fiscal()
    api_plug, api_focus, ambiente, parametros = configuracao.to_db()

    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            UPDATE configuracao_fiscal
            SET api_key_plugnotas = ?,
                api_key_focusnfe = ?,
                ambiente = ?,
                parametros_gerais = ?
            WHERE id = 1
            """,
            (api_plug, api_focus, ambiente, parametros),
        )
        conn.commit()

    try:
        payload_json = {
            "api_key_plugnotas": str(configuracao.api_key_plugnotas or "").strip(),
            "api_key_focusnfe": str(configuracao.api_key_focusnfe or "").strip(),
            "ambiente": str(configuracao.ambiente or "homologacao").strip().lower(),
        }
        payload_json.update(configuracao.parametros_gerais if isinstance(configuracao.parametros_gerais, dict) else {})
        _salvar_json_config_fiscal(payload_json)
    except Exception:
        pass


def _caminho_dll_acbr_existe(configuracao: ConfiguracaoFiscal) -> bool:
    parametros = configuracao.parametros_gerais if isinstance(configuracao.parametros_gerais, dict) else {}
    pasta = str(parametros.get("acbr_path") or "").strip()
    if not pasta:
        pasta = os.path.join(os.path.dirname(CAMINHO_BANCO), "acbr")
    dll_esperada = "ACBrNFe64.dll" if ctypes.sizeof(ctypes.c_void_p) == 8 else "ACBrNFe32.dll"
    return os.path.isfile(os.path.join(pasta, dll_esperada))


def _caminho_ini_acbr_existe(configuracao: ConfiguracaoFiscal) -> bool:
    parametros = configuracao.parametros_gerais if isinstance(configuracao.parametros_gerais, dict) else {}
    ini = str(parametros.get("acbr_ini") or "").strip()
    if not ini:
        pasta = str(parametros.get("acbr_path") or "").strip()
        if not pasta:
            pasta = os.path.join(os.path.dirname(CAMINHO_BANCO), "acbr")
        ini = os.path.join(pasta, "acbrlib.ini")
    return os.path.isfile(ini)


def configuracao_fiscal_esta_pronta(configuracao: ConfiguracaoFiscal | None = None) -> bool:
    cfg = configuracao or carregar_configuracao_fiscal()
    ambiente_ok = str(cfg.ambiente or "").strip().lower() in {"homologacao", "producao", "produção"}
    provedor = _provedor_fiscal(cfg)
    if provedor == "acbr":
        # ACBr nao exige chave de API externa (PlugNotas/FocusNFe).
        # Prontidao valida ambiente e presença da DLL/configuracao ACBr.
        return ambiente_ok and _caminho_dll_acbr_existe(cfg) and _caminho_ini_acbr_existe(cfg)
    tem_api = bool(cfg.api_key_plugnotas or cfg.api_key_focusnfe)
    return tem_api and ambiente_ok


def obter_emissor_fiscal(configuracao: ConfiguracaoFiscal | None = None) -> InterfaceEmissorFiscal:
    cfg = inicializar_motor_fiscal(configuracao or carregar_configuracao_fiscal())
    if _provedor_fiscal(cfg) == "acbr":
        return EmissorFiscalACBr(cfg)

    if not configuracao_fiscal_esta_pronta(cfg):
        return EmissorFiscalStandalone()

    # Interface preparada para PlugNotas/FocusNFe.
    # Integracao ativa sera plugada depois via adaptadores concretos.
    return EmissorFiscalStandalone()


def _resultado_motor_inativo() -> dict[str, Any]:
    return {
        "ok": False,
        "modo": "acbr_monitor",
        "status": "bloqueado_motor_fiscal",
        "motivo": "motor_fiscal_inativo",
        "mensagem": "Motor fiscal não detectado. Verifique se o ACBrMonitor está aberto",
    }


def _gate_motor_fiscal() -> dict[str, Any]:
    status = verificar_status_motor_fiscal()
    if bool(status.get("ok")):
        return {"ok": True, "status": status}
    retorno = _resultado_motor_inativo()
    retorno["monitor"] = status.get("monitor")
    return retorno


def tentar_enviar_venda(venda: dict[str, Any]) -> dict[str, Any]:
    try:
        if not isinstance(venda, dict):
            return _normalizar_retorno_fiscal(
                "emitir_nota",
                {"ok": False, "modo": "standalone", "status": "erro", "motivo": "venda_invalida"},
            )
        fiscal_tipo = str(venda.get("fiscal_tipo") or "nfe").strip().lower()
        if fiscal_tipo == "nfse":
            return _emitir_nota_fiscal_nfse(venda)
        gate = _gate_motor_fiscal()
        if not bool(gate.get("ok")):
            bloqueio = dict(gate)
            bloqueio["sale_id"] = venda.get("sale_id")
            return _normalizar_retorno_fiscal("emitir_nota", bloqueio)
        cfg = carregar_configuracao_fiscal()
        emissor = obter_emissor_fiscal(cfg)
        retorno = emissor.enviar_venda(venda)
        
        # Persistir nota fiscal se emitida com sucesso
        if isinstance(retorno, dict) and retorno.get("ok"):
            try:
                estab = _obter_estabelecimento_ativo_para_venda(venda)
                estab_id = estab.get("id", 1)
                params = estab if estab else cfg.parametros_gerais
                modelo = 55 if fiscal_tipo == "nfe" else 65
                serie = int(params.get("acbr_serie_nfe") or params.get("nfe_serie") or 1)
                numero = int(params.get("acbr_proximo_numero_nfe") or params.get("nfe_proximo_numero") or 1)
                tipo_doc = "NF-e" if modelo == 55 else "NFC-e"
                nota_id = _persistir_nota_fiscal(
                    estabelecimento_id=estab_id,
                    tipo_documento=tipo_doc,
                    modelo=modelo,
                    serie=serie,
                    numero=numero,
                    venda=venda,
                    retorno_emissao=retorno,
                    xml_conteudo=venda.get("acbr_documento_ini", ""),
                    xml_autorizado_conteudo=retorno.get("arquivo_xml", ""),
                )
                retorno["nota_fiscal_id"] = nota_id
                _registrar_historico_nota(nota_id, "emissao", f"{tipo_doc} emitida", str(retorno))
            except Exception:
                pass
        
        return _normalizar_retorno_fiscal("emitir_nota", retorno if isinstance(retorno, dict) else {"ok": False, "motivo": "retorno_fiscal_invalido"})
    except Exception as exc:
        retorno_erro = {
            "ok": False,
            "modo": "standalone",
            "status": "erro",
            "motivo": str(exc),
            "sale_id": venda.get("sale_id") if isinstance(venda, dict) else None,
        }
        return _normalizar_retorno_fiscal("emitir_nota", retorno_erro)


def consultar_nota_fiscal(referencia: str) -> dict[str, Any]:
    ref = str(referencia or "").strip()
    if not ref:
        return {
            "ok": False,
            "modo": "standalone",
            "status": "erro",
            "motivo": "referencia_vazia",
            "mensagem": "Informe uma referência de nota para consulta.",
        }
    try:
        cfg = carregar_configuracao_fiscal()
        fiscal_tipo = str((cfg.parametros_gerais or {}).get("modalidade_fiscal") or "nfe").strip().lower()
        if fiscal_tipo == "nfse":
            return _consultar_nota_fiscal_nfse(ref, cfg)
        gate = _gate_motor_fiscal()
        if not bool(gate.get("ok")):
            bloqueio = dict(gate)
            bloqueio["referencia"] = ref
            return _normalizar_retorno_fiscal("consultar_nota", bloqueio)
        emissor = obter_emissor_fiscal(cfg)
        retorno = emissor.consultar_status(ref)
        if isinstance(retorno, dict):
            retorno.setdefault("referencia", ref)
        retorno = retorno if isinstance(retorno, dict) else {"ok": False, "motivo": "retorno_fiscal_invalido", "referencia": ref}
        
        # Persistir/atualizar nota fiscal após consulta
        if isinstance(retorno, dict) and retorno.get("ok"):
            try:
                estab = _carregar_estabelecimento_padrao()
                estab_id = estab.get("id", 1)
                nota = _buscar_nota_por_chave_ou_numero(estab_id, chave=ref)
                if nota:
                    _atualizar_nota_fiscal_apos_autorizacao(
                        nota["id"], retorno,
                        xml_autorizado=retorno.get("arquivo_xml", ""),
                        pdf_path=retorno.get("arquivo_pdf", "")
                    )
                    retorno["nota_fiscal_id"] = nota["id"]
            except Exception:
                pass
        
        return _normalizar_retorno_fiscal("consultar_nota", retorno)
    except Exception as exc:
        retorno_erro = {
            "ok": False,
            "modo": "standalone",
            "status": "erro",
            "motivo": str(exc),
            "referencia": ref,
        }
        return _normalizar_retorno_fiscal("consultar_nota", retorno_erro)


def imprimir_danfe_fiscal(venda: dict[str, Any], pasta_saida: str | None = None) -> dict[str, Any]:
    if not isinstance(venda, dict):
        venda = {}
    fiscal_tipo = str(venda.get("fiscal_tipo") or "nfe").strip().lower()
    if fiscal_tipo == "nfse":
        return _gerar_danfse_nfse(venda, pasta_saida=pasta_saida)
    try:
        cfg = carregar_configuracao_fiscal()
        emissor = obter_emissor_fiscal(cfg)
        if not isinstance(emissor, EmissorFiscalACBr):
            retorno = {
                "ok": False, "modo": "acbr_lib", "status": "bloqueada",
                "motivo": "geracao_danfe_real_exige_acbr_lib",
                "sale_id": venda.get("sale_id"),
                "mensagem": "DANFE s? pode ser gerado pela ACBrLib usando XML autorizado.",
            }
            return _normalizar_retorno_fiscal("imprimir_danfe", retorno)
        retorno = emissor.gerar_danfe_pdf(dict(venda or {}), pasta_saida=pasta_saida)
        return _normalizar_retorno_fiscal("imprimir_danfe", retorno)
    except Exception as exc:
        retorno_erro = {
            "ok": False,
            "modo": "acbr_lib",
            "status": "erro",
            "motivo": str(exc),
            "sale_id": venda.get("sale_id") if isinstance(venda, dict) else None,
            "mensagem": "Falha ao gerar DANFE pela ACBrLib.",
        }
        return _normalizar_retorno_fiscal("imprimir_danfe", retorno_erro)

def inutilizar_numero_fiscal(referencia: str) -> dict[str, Any]:
    ref = str(referencia or "").strip()
    if not ref:
        return {
            "ok": False,
            "modo": "standalone",
            "status": "erro",
            "motivo": "referencia_vazia",
            "mensagem": "Informe os dados de inutilizacao da numeracao.",
        }
    try:
        gate = _gate_motor_fiscal()
        if not bool(gate.get("ok")):
            bloqueio = dict(gate)
            bloqueio["referencia"] = ref
            return _normalizar_retorno_fiscal("inutilizar_numero", bloqueio)
        cfg = carregar_configuracao_fiscal()
        emissor = obter_emissor_fiscal(cfg)
        retorno = emissor.inutilizar_nota(ref)
        if isinstance(retorno, dict):
            retorno.setdefault("referencia", ref)
        retorno = retorno if isinstance(retorno, dict) else {"ok": False, "motivo": "retorno_fiscal_invalido", "referencia": ref}
        
        # Persistir inutilização
        if isinstance(retorno, dict) and retorno.get("ok"):
            try:
                estab = _carregar_estabelecimento_padrao()
                estab_id = estab.get("id", 1)
                # Buscar notas que podem ter sido inutilizadas
                notas = _listar_notas_fiscais(estabelecimento_id=estab_id, situacao="pendente", limite=100)
                for nota in notas:
                    _atualizar_nota_fiscal_cancelamento(nota["id"], retorno, f"Inutilização de numeração: {ref}")
                    _registrar_historico_nota(nota["id"], "inutilizacao", f"Numeração inutilizada: {ref}", str(retorno))
            except Exception:
                pass
        
        return _normalizar_retorno_fiscal("inutilizar_numero", retorno)
    except Exception as exc:
        retorno_erro = {
            "ok": False,
            "modo": "standalone",
            "status": "erro",
            "motivo": str(exc),
            "referencia": ref,
        }
        return _normalizar_retorno_fiscal("inutilizar_numero", retorno_erro)


def _caminho_dll_nfse(cfg: ConfiguracaoFiscal) -> str:
    parametros = cfg.parametros_gerais if isinstance(cfg.parametros_gerais, dict) else {}
    pasta = str(parametros.get("acbr_path") or "").strip()
    if not pasta:
        pasta = os.path.join(os.path.dirname(CAMINHO_BANCO), "acbr")
    dll_esperada = "ACBrNFSe64.dll" if ctypes.sizeof(ctypes.c_void_p) == 8 else "ACBrNFSe32.dll"
    return os.path.join(pasta, dll_esperada)


def _emissor_nfse_inicializado(cfg: ConfiguracaoFiscal) -> tuple[Optional[ACBrLibNFSe], Optional[dict[str, Any]]]:
    dll_path = _caminho_dll_nfse(cfg)
    config_ini = ""
    parametros = cfg.parametros_gerais if isinstance(cfg.parametros_gerais, dict) else {}
    config_ini = str(parametros.get("acbr_ini") or "").strip()
    if not config_ini:
        config_ini = os.path.join(os.path.dirname(dll_path), "acbrlib.ini")
    crypt_key = str(parametros.get("acbr_crypt_key") or "")
    if not os.path.isfile(dll_path):
        return None, {"ok": False, "modo": "acbr_lib_nfse", "status": "erro", "motivo": "dll_nfse_nao_encontrada", "caminho": dll_path}
    if not os.path.isfile(config_ini):
        return None, {"ok": False, "modo": "acbr_lib_nfse", "status": "erro", "motivo": "config_ini_nfse_nao_encontrada", "caminho": config_ini}
    emissor = ACBrLibNFSe(dll_path=dll_path, config_path=config_ini, crypt_key=crypt_key)
    resultado = emissor.inicializar()
    if not resultado.get("ok"):
        return None, {"ok": False, "modo": "acbr_lib_nfse", "status": "erro", "motivo": "nfse_inicializar_falhou", "codigo": resultado.get("codigo"), "erro": resultado.get("motivo")}
    return emissor, None


def _somente_digitos_nfse(valor: Any) -> str:
    return "".join(c for c in str(valor or "") if c.isdigit())


def _montar_ini_nfse(venda: dict[str, Any], cliente: dict[str, Any], cfg: ConfiguracaoFiscal) -> str:
    """Monta conteúdo INI no padrão ACBrNFSeX para emissão de NFS-e (RPS).

    Os nomes de campo seguem o layout base da ACBrLibNFSeX
    (ACBrNFSeX.GravarIni.pas). Alguns provedores municipais podem exigir
    campos adicionais ou nomes diferentes; esses devem ser preenchidos na
    configuracao fiscal da oficina antes da emissao.
    """
    parametros = cfg.parametros_gerais if isinstance(cfg.parametros_gerais, dict) else {}
    sale_id = str(venda.get("sale_id") or "")
    data_emissao = str(venda.get("date") or "")
    total = float(venda.get("total") or 0.0)
    itens = venda.get("items") or []

    prestador_cnpj = _somente_digitos_nfse(parametros.get("prestador_cnpj") or "")
    prestador_im = str(parametros.get("prestador_inscricao_municipal") or "")
    prestador_razao = str(parametros.get("prestador_razao_social") or "")
    prestador_cidade = str(parametros.get("prestador_municipio") or "")
    prestador_uf = str(parametros.get("prestador_uf") or "")
    prestador_cep = str(parametros.get("prestador_cep") or "")
    prestador_logradouro = str(parametros.get("prestador_logradouro") or "")
    prestador_numero = str(parametros.get("prestador_numero") or "")
    prestador_bairro = str(parametros.get("prestador_bairro") or "")
    codigo_ibge = _somente_digitos_nfse(parametros.get("codigo_ibge") or "")
    codigo_servico = str(parametros.get("codigo_servico") or "")
    item_lista_servico = str(parametros.get("item_lista_servico") or "")
    aliquota_iss = str(parametros.get("aliquota_iss") or "")
    regime_tributario = str(parametros.get("regime_tributario") or "")

    tomador_cnpj = _somente_digitos_nfse(cliente.get("cpf_cnpj") or "")
    tomador_im = str(cliente.get("inscricao_municipal") or cliente.get("im") or "")
    tomador_nome = str(cliente.get("nome") or cliente.get("razao_social") or "")
    tomador_cidade = str(cliente.get("cidade") or "")
    tomador_uf = str(cliente.get("estado") or cliente.get("uf") or "")
    tomador_cep = str(cliente.get("cep") or "")
    tomador_logradouro = str(cliente.get("rua") or cliente.get("logradouro") or "")
    tomador_numero = str(cliente.get("numero") or "")
    tomador_bairro = str(cliente.get("bairro") or "")

    linhas: list[str] = []
    secao = "IdentificacaoRps"
    linhas.append(f"[{secao}]")
    linhas.append("TipoXML=RPS")
    if sale_id:
        linhas.append(f"Numero={sale_id}")
    linhas.append("Serie=1")
    if data_emissao:
        linhas.append(f"DataEmissaoRPS={data_emissao}")
        linhas.append(f"Competencia={data_emissao}")
    linhas.append("NaturezaOperacao=1")
    linhas.append("OptanteSN=N")
    linhas.append("RegimeEspecialTributacao=N")
    linhas.append("")

    secao = "Prestador"
    linhas.append(f"[{secao}]")
    if prestador_cnpj:
        linhas.append(f"CNPJCPF={prestador_cnpj}")
    if prestador_im:
        linhas.append(f"InscricaoMunicipal={prestador_im}")
    if prestador_razao:
        linhas.append(f"RazaoSocial={prestador_razao}")
    if prestador_cidade:
        linhas.append(f"xMunicipio={prestador_cidade}")
    if prestador_uf:
        linhas.append(f"UF={prestador_uf}")
    if prestador_cep:
        linhas.append(f"CEP={prestador_cep}")
    if prestador_logradouro:
        linhas.append(f"Logradouro={prestador_logradouro}")
    if prestador_numero:
        linhas.append(f"Numero={prestador_numero}")
    if prestador_bairro:
        linhas.append(f"Bairro={prestador_bairro}")
    if codigo_ibge:
        linhas.append(f"CodigoMunicipio={codigo_ibge}")
    linhas.append("")

    secao = "Tomador"
    linhas.append(f"[{secao}]")
    if tomador_cnpj:
        linhas.append(f"CNPJCPF={tomador_cnpj}")
    if tomador_im:
        linhas.append(f"InscricaoMunicipal={tomador_im}")
    if tomador_nome:
        linhas.append(f"RazaoSocial={tomador_nome}")
    if tomador_cidade:
        linhas.append(f"xMunicipio={tomador_cidade}")
    if tomador_uf:
        linhas.append(f"UF={tomador_uf}")
    if tomador_cep:
        linhas.append(f"CEP={tomador_cep}")
    if tomador_logradouro:
        linhas.append(f"Logradouro={tomador_logradouro}")
    if tomador_numero:
        linhas.append(f"Numero={tomador_numero}")
    if tomador_bairro:
        linhas.append(f"Bairro={tomador_bairro}")
    linhas.append("")

    secao = "Itens001"
    linhas.append(f"[{secao}]")
    descricao = str(itens[0].get("nome_produto") or "Serviço prestado") if itens else "Serviço prestado"
    linhas.append(f"Descricao={descricao}")
    if item_lista_servico:
        linhas.append(f"ItemListaServico={item_lista_servico}")
    if codigo_servico:
        linhas.append(f"CodServico={codigo_servico}")
    linhas.append("Quantidade=1")
    linhas.append(f"ValorUnitario={total:.2f}")
    linhas.append(f"ValorServicos={total:.2f}")
    if aliquota_iss:
        linhas.append(f"Aliquota={aliquota_iss}")
        linhas.append(f"ValorIss={float(aliquota_iss) * total / 100.0:.2f}")
        linhas.append(f"BaseCalculo={total:.2f}")
    else:
        linhas.append("Aliquota=0")
        linhas.append("ValorIss=0")
        linhas.append("BaseCalculo=0")
    linhas.append("Tributavel=1")
    linhas.append("")

    secao = "IdentificacaoNFSe"
    linhas.append(f"[{secao}]")
    linhas.append("TipoXML=NFSE")
    if sale_id:
        linhas.append(f"Numero={sale_id}")
    linhas.append("")

    return "\n".join(linhas) + "\n"


def _interpretar_retorno_nfse(resposta: str, codigo: int) -> dict[str, Any]:
    campos = _campos_resposta(resposta)
    cstat = campos.get("cstat", "")
    numero = campos.get("numero", "")
    protocolo = campos.get("nprot", "")
    chave = campos.get("chave") or campos.get("chave_nfse") or campos.get("chaveacesso") or ""
    autorizado = bool(cstat) and codigo == 0
    status = (
        "autorizada"
        if autorizado and cstat in {"100", "150"} and protocolo
        else ("pendente" if cstat in {"103", "104", "105"} else ("rejeitada" if cstat and campos.get("xmotivo") else "indeterminada"))
    )
    return {
        "ok": status == "autorizada",
        "status": status,
        "codigo": codigo,
        "cStat": cstat,
        "xMotivo": campos.get("xmotivo", ""),
        "nProt": protocolo,
        "numero": numero,
        "chave": chave,
        "resposta": resposta,
    }


def _emitir_nota_fiscal_nfse(venda: dict[str, Any]) -> dict[str, Any]:
    cfg = carregar_configuracao_fiscal()
    emissor, erro = _emissor_nfse_inicializado(cfg)
    if erro:
        return erro
    try:
        cliente = venda.get("cliente") or {}
        ini_conteudo = _montar_ini_nfse(venda, cliente, cfg)
        codigo_carga = emissor.carregar_ini(ini_conteudo)
        if codigo_carga != 0:
            _, ultimo = emissor.ultimo_retorno()
            return {
                "ok": False,
                "modo": "acbr_lib_nfse",
                "status": "erro",
                "motivo": "nfse_carregar_ini_falhou",
                "codigo": codigo_carga,
                "resposta": ultimo,
                "sale_id": venda.get("sale_id"),
            }
        modo_envio = int(str((cfg.parametros_gerais or {}).get("nfse_modo_envio") or "0"))
        imprimir = bool(str((cfg.parametros_gerais or {}).get("nfse_imprimir") or "false").strip().lower() in {"1", "true", "sim", "yes"})
        idempotencia = str(venda.get("sale_id") or "")
        retorno_emitir = emissor.emitir(
            lote=sale_id_para_lote(venda.get("sale_id")),
            modo_envio=modo_envio,
            imprimir=imprimir,
            idempotencia_id=idempotencia,
        )
        interpretado = _interpretar_retorno_nfse(retorno_emitir.get("resposta", ""), int(retorno_emitir.get("codigo") or -1))
        interpretado["sale_id"] = venda.get("sale_id")
        interpretado["modo"] = "acbr_lib_nfse"
        # Arquivo XML/INI gerado, quando disponível
        codigo_xml, xml_texto = emissor.obter_xml(0)
        if codigo_xml == 0 and xml_texto:
            interpretado["arquivo_xml_conteudo"] = xml_texto
            interpretado["chave"] = interpretado.get("chave") or _chave_acesso_xml(xml_texto)
        
        # Persistir nota fiscal NFSe
        if interpretado.get("ok"):
            try:
                estab = _obter_estabelecimento_ativo_para_venda(venda)
                estab_id = estab.get("id", 1)
                params_estab = _converter_estabelecimento_para_params(estab)
                serie = int(params_estab.get("nfse_serie") or 1)
                numero = int(interpretado.get("numero") or params_estab.get("nfse_proximo_numero") or 1)
                nota_id = _persistir_nota_fiscal(
                    estabelecimento_id=estab_id,
                    tipo_documento="NFS-e",
                    modelo=0,
                    serie=serie,
                    numero=numero,
                    venda=venda,
                    retorno_emissao=interpretado,
                    xml_conteudo=ini_conteudo,
                    xml_autorizado_conteudo=interpretado.get("arquivo_xml_conteudo", ""),
                )
                interpretado["nota_fiscal_id"] = nota_id
                _registrar_historico_nota(nota_id, "emissao", "NFS-e emitida", str(interpretado))
            except Exception:
                pass
        
        return interpretado
    finally:
        emissor.finalizar()


def sale_id_para_lote(sale_id: Any) -> str:
    return str(sale_id or "1")


def _consultar_nota_fiscal_nfse(referencia: str, cfg: ConfiguracaoFiscal) -> dict[str, Any]:
    emissor, erro = _emissor_nfse_inicializado(cfg)
    if erro:
        return erro
    try:
        # NFSe suporta consulta direta por chave de acesso.
        if len(_somente_digitos_nfse(referencia)) >= 30:
            retorno = emissor.consultar_nfse_por_chave(str(referencia))
        else:
            retorno = emissor.consultar_nfse_por_numero(str(referencia))
        interpretado = _interpretar_retorno_nfse(retorno.get("resposta", ""), int(retorno.get("codigo") or -1))
        interpretado["referencia"] = referencia
        interpretado["modo"] = "acbr_lib_nfse"
        
        # Persistir/atualizar nota fiscal após consulta
        if interpretado.get("ok"):
            try:
                estab = _carregar_estabelecimento_padrao()
                estab_id = estab.get("id", 1)
                nota = _buscar_nota_por_chave_ou_numero(estab_id, chave=referencia)
                if nota:
                    _atualizar_nota_fiscal_apos_autorizacao(
                        nota["id"], interpretado,
                        xml_autorizado=interpretado.get("arquivo_xml_conteudo", ""),
                        pdf_path=interpretado.get("arquivo_pdf", "")
                    )
                    interpretado["nota_fiscal_id"] = nota["id"]
            except Exception:
                pass
        
        return interpretado
    finally:
        emissor.finalizar()


def _gerar_danfse_nfse(venda: dict[str, Any], pasta_saida: str | None = None) -> dict[str, Any]:
    cfg = carregar_configuracao_fiscal()
    emissor, erro = _emissor_nfse_inicializado(cfg)
    if erro:
        return erro
    try:
        cliente = venda.get("cliente") or {}
        ini_conteudo = _montar_ini_nfse(venda, cliente, cfg)
        codigo_carga = emissor.carregar_ini(ini_conteudo)
        if codigo_carga != 0:
            _, ultimo = emissor.ultimo_retorno()
            return {
                "ok": False,
                "modo": "acbr_lib_nfse",
                "status": "erro",
                "motivo": "nfse_carregar_ini_para_danfse_falhou",
                "codigo": codigo_carga,
                "resposta": ultimo,
                "sale_id": venda.get("sale_id"),
            }
        codigo_salvar, pdf_base64 = emissor.salvar_pdf()
        if codigo_salvar != 0:
            _, ultimo = emissor.ultimo_retorno()
            return {
                "ok": False,
                "modo": "acbr_lib_nfse",
                "status": "erro",
                "motivo": "nfse_gerar_pdf_falhou",
                "codigo": codigo_salvar,
                "resposta": ultimo,
                "sale_id": venda.get("sale_id"),
            }
        caminho = ""
        if pdf_base64 and pasta_saida:
            import base64

            pasta = Path(pasta_saida)
            pasta.mkdir(parents=True, exist_ok=True)
            nome_arquivo = f"nfs-e_{venda.get('sale_id') or 'sem_id'}.pdf"
            caminho = str(pasta / nome_arquivo)
            with open(caminho, "wb") as arquivo:
                arquivo.write(base64.b64decode(pdf_base64))
        
        # Persistir PDF na nota fiscal
        try:
            estab = _obter_estabelecimento_ativo_para_venda(venda)
            estab_id = estab.get("id", 1)
            nota = _buscar_nota_por_chave_ou_numero(
                estab_id, 
                numero=venda.get("numero", 0), 
                serie=venda.get("serie", 0), 
                modelo=0
            )
            if nota:
                with get_db_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute(
                        "UPDATE notas_fiscais SET pdf_path = ?, atualizado_em = ? WHERE id = ?",
                        (caminho, datetime.now().strftime("%Y-%m-%d %H:%M:%S"), nota["id"])
                    )
                    conn.commit()
                _registrar_historico_nota(nota["id"], "pdf", f"DANFSe gerado: {caminho}", "")
        except Exception:
            pass
        
        return {
            "ok": True,
            "modo": "acbr_lib_nfse",
            "status": "gerado",
            "arquivo": caminho,
            "conteudo_pdf_base64": pdf_base64,
            "sale_id": venda.get("sale_id"),
        }
    finally:
        emissor.finalizar()
    """Prepara o payload futuro de IBS/CBS sem interferir na emissão atual."""
    from reforma_tributaria import montar_mapeamento_xml_futuro

    return montar_mapeamento_xml_futuro(produto, quantidade=quantidade, total_item=total_item)
