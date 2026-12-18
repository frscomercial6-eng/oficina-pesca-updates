"""Adaptador de baixo nível, sem interface com emissão ou dados comerciais.

O chamador deve fornecer um INI fiscal completo, previamente produzido e
validado pela camada de domínio. Este módulo não calcula tributos nem cria INI.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


_BUFFER_SIZE = 64 * 1024


def _somente_digitos(valor: Any) -> str:
    return "".join(caractere for caractere in str(valor or "") if caractere.isdigit())


def _chave_acesso_xml(texto_xml: str) -> str:
    raiz = ET.fromstring(texto_xml)
    for elemento in raiz.iter():
        if elemento.tag.rsplit("}", 1)[-1] == "infNFe":
            identificador = str(elemento.attrib.get("Id") or "")
            chave = identificador.removeprefix("NFe")
            return chave if len(chave) == 44 and chave.isdigit() else ""
    return ""


def _campos_resposta(texto: str) -> dict[str, str]:
    linhas = str(texto or "").splitlines()
    linhas_nfe = [linha for linha in linhas if re.search(r"\[NFE[^\]]*\]", linha, re.I)]
    candidatos = linhas_nfe or linhas
    campos: dict[str, str] = {}
    for linha in candidatos:
        marcadores = list(re.finditer(r"\b([A-Za-z][A-Za-z0-9]*)\s*=\s*", linha))
        for indice, marcador in enumerate(marcadores):
            chave = marcador.group(1).lower()
            if chave not in {"cstat", "xmotivo", "nprot", "nrec", "numero", "codigo", "chaveacesso", "chave_nfse"}:
                continue
            fim = marcadores[indice + 1].start() if indice + 1 < len(marcadores) else len(linha)
            valor = linha[marcador.end():fim].strip().strip('"\'')
            campos[chave] = valor
    return campos


class ACBrLibNFe:
    """Executa a sequência oficial ACBrLibNFe para um INI fornecido pelo FRS."""

    def __init__(
        self,
        dll_path: str | os.PathLike[str],
        config_path: str | os.PathLike[str],
        crypt_key: str = "",
        *,
        loader: Callable[[str], Any] | None = None,
        state_dir: str | os.PathLike[str] | None = None,
    ):
        self.dll_path = str(Path(dll_path).resolve())
        self.config_path = str(Path(config_path).resolve())
        self.crypt_key = str(crypt_key or "")
        self._loader = loader or ctypes.CDLL
        self.state_dir = Path(state_dir).resolve() if state_dir else Path(self.config_path).parent / "fiscais" / "estado"

    @staticmethod
    def _bind(func: Any, argtypes: list[Any]) -> Any:
        func.argtypes = argtypes
        func.restype = ctypes.c_int
        return func

    @staticmethod
    def _texto(value: str) -> bytes:
        return value.encode("utf-8")

    def _enviar(self, lib: Any, arquivo_ini: Path, lote: int, sincrono: bool, nome_base: str) -> tuple[int, str, Path, str]:
        carregar = self._bind(lib.NFE_CarregarINI, [ctypes.c_char_p])
        assinar = self._bind(lib.NFE_Assinar, [])
        validar = self._bind(lib.NFE_Validar, [])
        enviar = self._bind(
            lib.NFE_Enviar,
            [
                ctypes.c_int,
                ctypes.c_bool,
                ctypes.c_bool,
                ctypes.c_bool,
                ctypes.c_char_p,
                ctypes.POINTER(ctypes.c_int),
            ],
        )

        etapas = (
            ("carregar_ini", lambda: carregar(self._texto(str(arquivo_ini)))),
            ("assinar", assinar),
            ("validar", validar),
        )
        for etapa, executar in etapas:
            codigo = executar()
            if int(codigo) != 0:
                raise RuntimeError(f"ACBrLib {etapa} retornou {int(codigo)}")

        obter_xml = self._bind(
            lib.NFE_ObterXml,
            [ctypes.c_int, ctypes.c_char_p, ctypes.POINTER(ctypes.c_int)],
        )
        xml_buffer = ctypes.create_string_buffer(_BUFFER_SIZE)
        xml_size = ctypes.c_int(_BUFFER_SIZE)
        codigo_xml = int(obter_xml(0, xml_buffer, ctypes.byref(xml_size)))
        xml_texto = xml_buffer.value.decode("utf-8", errors="replace").strip()
        if codigo_xml != 0 or not xml_texto.startswith("<?xml"):
            raise RuntimeError(f"ACBrLib não forneceu XML assinado antes do envio (retorno {codigo_xml})")
        chave_acesso = _chave_acesso_xml(xml_texto)
        pasta_xml = self.state_dir.parent / "xml" / "gerados"
        pasta_xml.mkdir(parents=True, exist_ok=True)
        xml_path = pasta_xml / f"{nome_base}.xml"
        temporario_xml = xml_path.with_suffix(f".{os.getpid()}.tmp")
        temporario_xml.write_text(xml_texto, encoding="utf-8")
        os.replace(temporario_xml, xml_path)

        buffer = ctypes.create_string_buffer(_BUFFER_SIZE)
        tamanho = ctypes.c_int(_BUFFER_SIZE)
        # AImprimir=False e AZipado=False; o modo de envio é uma decisão
        # explícita do chamador. O protocolo SEFAZ, não o retorno 0 da função,
        # decide se a nota está autorizada.
        codigo = int(enviar(int(lote), False, bool(sincrono), False, buffer, ctypes.byref(tamanho)))
        texto = buffer.value.decode("utf-8", errors="replace").strip()
        return codigo, texto, xml_path, chave_acesso

    def _configurar_certificado(self, lib: Any, caminho: str, senha: str) -> None:
        if not caminho and not senha:
            return
        gravar_valor = self._bind(
            lib.NFE_ConfigGravarValor,
            [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p],
        )
        for chave, valor in (("ArquivoPFX", caminho), ("Senha", senha)):
            codigo = int(gravar_valor(self._texto("DFe"), self._texto(chave), self._texto(valor)))
            if codigo != 0:
                raise RuntimeError(f"ACBrLib configuração DFe/{chave} retornou {codigo}")
        gravar = self._bind(lib.NFE_ConfigGravar, [ctypes.c_char_p])
        codigo = int(gravar(self._texto(self.config_path)))
        if codigo != 0:
            raise RuntimeError(f"ACBrLib gravar configuração retornou {codigo}")

    def _configurar_modelo(self, lib: Any, modelo: str) -> None:
        gravar_valor = self._bind(
            lib.NFE_ConfigGravarValor,
            [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p],
        )
        codigo = int(gravar_valor(self._texto("NFe"), self._texto("ModeloDF"), self._texto(modelo)))
        if codigo != 0:
            raise RuntimeError(f"ACBrLib configuracao NFe/ModeloDF retornou {codigo}")
        gravar = self._bind(lib.NFE_ConfigGravar, [ctypes.c_char_p])
        codigo = int(gravar(self._texto(self.config_path)))
        if codigo != 0:
            raise RuntimeError(f"ACBrLib gravar configuracao retornou {codigo}")

    def _registrar_tentativa(
        self,
        idempotencia_id: str,
        estado: str,
        retorno: dict[str, Any] | None = None,
    ) -> Path:
        pasta = self.state_dir
        pasta.mkdir(parents=True, exist_ok=True)
        chave_hash = hashlib.sha256(idempotencia_id.encode("utf-8")).hexdigest()
        destino = pasta / f"{chave_hash}.json"
        if estado == "enviando":
            if destino.exists():
                raise FileExistsError("idempotencia")
            dados_retorno = retorno if isinstance(retorno, dict) else {}
        else:
            dados_retorno = retorno if isinstance(retorno, dict) else {}
        payload = {
            "id_hash": chave_hash,
            "estado": estado,
            "atualizado_em": datetime.now(timezone.utc).isoformat(),
            "cStat": str(dados_retorno.get("cStat") or ""),
            "nProt": str(dados_retorno.get("nProt") or ""),
            "nRec": str(dados_retorno.get("nRec") or ""),
            "arquivo_xml": str(dados_retorno.get("arquivo_xml") or ""),
        }
        temporario = destino.with_suffix(f".{os.getpid()}.tmp")
        with open(temporario, "w", encoding="utf-8") as arquivo:
            json.dump(payload, arquivo, ensure_ascii=False)
            arquivo.flush()
            os.fsync(arquivo.fileno())
        os.replace(temporario, destino)
        return destino


        pasta = self.state_dir
        pasta.mkdir(parents=True, exist_ok=True)
        chave_hash = hashlib.sha256(idempotencia_id.encode("utf-8")).hexdigest()
        destino = pasta / f"{chave_hash}.json"
        if estado == "enviando":
            correspondencia_venda = re.fullmatch(r"nfe:(\d+)", idempotencia_id)
            payload = {
                "id_hash": chave_hash,
                "estado": estado,
                "sale_id": int(correspondencia_venda.group(1)) if correspondencia_venda else None,
                "atualizado_em": datetime.now(timezone.utc).isoformat(),
            }
            try:
                descritor = os.open(str(destino), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError as exc:
                raise FileExistsError("solicitacao_fiscal_ja_reivindicada") from exc
            with os.fdopen(descritor, "w", encoding="utf-8") as arquivo:
                json.dump(payload, arquivo, ensure_ascii=False)
                arquivo.flush()
                os.fsync(arquivo.fileno())
            return destino

        dados_retorno = retorno if isinstance(retorno, dict) else {}
        payload = {
            "id_hash": chave_hash,
            "estado": estado,
            "sale_id": int(correspondencia_venda.group(1)) if (correspondencia_venda := re.fullmatch(r"nfe:(\d+)", idempotencia_id)) else None,
            "atualizado_em": datetime.now(timezone.utc).isoformat(),
            "cStat": str(dados_retorno.get("cStat") or ""),
            "nProt": str(dados_retorno.get("nProt") or ""),
            "nRec": str(dados_retorno.get("nRec") or ""),
            "codigo": dados_retorno.get("codigo"),
            "arquivo_xml": str(dados_retorno.get("arquivo_xml") or ""),
        }
        temporario = destino.with_suffix(f".{os.getpid()}.tmp")
        with open(temporario, "w", encoding="utf-8") as arquivo:
            json.dump(payload, arquivo, ensure_ascii=False)
            arquivo.flush()
            os.fsync(arquivo.fileno())
        os.replace(temporario, destino)
        return destino

    def emitir_ini(
        self,
        arquivo_ini: str | os.PathLike[str],
        lote: int,
        *,
        sincrono: bool | None = None,
        idempotencia_id: str | None = None,
        certificado_a1: str = "",
        senha_certificado: str = "",
        modelo: str = "55",
    ) -> dict[str, Any]:
        """Emite um documento fiscal.

        ``modelo`` diferencia NF-e ("55") de NFC-e ("65") e é gravado na
        seção [NFe] como ModeloDF antes da assinatura/validação.
        """
        caminho_ini = Path(arquivo_ini).resolve()
        if not caminho_ini.is_file():
            return {"ok": False, "status": "bloqueada", "motivo": "ini_fiscal_ausente"}
        if not Path(self.config_path).is_file():
            return {"ok": False, "status": "bloqueada", "motivo": "config_acbr_ausente"}
        try:
            lote_numero = int(lote)
        except (TypeError, ValueError):
            return {"ok": False, "status": "bloqueada", "motivo": "lote_invalido"}
        if lote_numero <= 0:
            return {"ok": False, "status": "bloqueada", "motivo": "lote_invalido"}
        if not isinstance(sincrono, bool):
            return {"ok": False, "status": "bloqueada", "motivo": "modo_envio_nao_configurado"}
        chave_idempotencia = str(idempotencia_id or "").strip()
        if not chave_idempotencia:
            return {"ok": False, "status": "bloqueada", "motivo": "chave_idempotencia_ausente"}
        if os.name != "nt":
            return {"ok": False, "status": "indisponivel", "motivo": "acbr_suportado_apenas_windows"}
        modelo_normalizado = str(modelo or "55").strip()
        if modelo_normalizado not in {"55", "65"}:
            return {"ok": False, "status": "bloqueada", "motivo": "modelo_invalido"}

        try:
            caminho_estado = self._registrar_tentativa(chave_idempotencia, "enviando")
        except FileExistsError:
            return {"ok": False, "status": "duplicidade_bloqueada", "motivo": "solicitacao_fiscal_ja_reivindicada"}

        lib = None
        inicializada = False
        resultado: dict[str, Any] | None = None
        try:
            lib = self._loader(self.dll_path)
            inicializar = self._bind(lib.NFE_Inicializar, [ctypes.c_char_p, ctypes.c_char_p])
            finalizar = self._bind(lib.NFE_Finalizar, [])
            codigo_init = int(inicializar(self._texto(self.config_path), self._texto(self.crypt_key)))
            if codigo_init != 0:
                resultado = {
                    "ok": False,
                    "status": "erro",
                    "motivo": "acbr_inicializar_falhou",
                    "codigo": codigo_init,
                }
                return resultado
            inicializada = True
            self._configurar_certificado(lib, str(certificado_a1 or ""), str(senha_certificado or ""))
            if modelo_normalizado != "55":
                self._configurar_modelo(lib, modelo_normalizado)
            id_hash = hashlib.sha256(chave_idempotencia.encode("utf-8")).hexdigest()
            codigo_envio, resposta, arquivo_xml, chave_acesso = self._enviar(lib, caminho_ini, lote_numero, sincrono, id_hash)
            campos = _campos_resposta(resposta)
            cstat = campos.get("cstat", "")
            protocolo = campos.get("nprot", "")
            if cstat in {"100", "150"} and protocolo:
                status = "autorizada" if codigo_envio == 0 else "indeterminada"
            elif cstat in {"100", "150"}:
                status = "indeterminada"
            elif cstat in {"103", "105"} or (campos.get("nrec") and not protocolo):
                status = "pendente"
            elif re.search(r"(?im)^\s*\[NFE[^\]]*\]", resposta) and cstat and campos.get("xmotivo"):
                status = "rejeitada"
            else:
                status = "indeterminada"
            resultado = {
                "ok": status == "autorizada",
                "status": status,
                "codigo": codigo_envio,
                "cStat": cstat,
                "xMotivo": campos.get("xmotivo", ""),
                "nProt": protocolo,
                "nRec": campos.get("nrec", ""),
                "chave": chave_acesso,
                "modelo": modelo_normalizado,
                "resposta": resposta,
                "arquivo_xml": str(arquivo_xml),
            }
            if status == "autorizada":
                pasta_autorizados = self.state_dir.parent / "xml" / "autorizados"
                pasta_autorizados.mkdir(parents=True, exist_ok=True)
                destino_xml = pasta_autorizados / arquivo_xml.name
                os.replace(arquivo_xml, destino_xml)
                protocolo_path = self.state_dir.parent / "protocolos" / f"{id_hash}.json"
                protocolo_path.parent.mkdir(parents=True, exist_ok=True)
                tmp_protocolo = protocolo_path.with_suffix(f".{os.getpid()}.tmp")
                tmp_protocolo.write_text(
                    json.dumps({"cStat": cstat, "nProt": protocolo, "xml": str(destino_xml), "modelo": modelo_normalizado}, ensure_ascii=False),
                    encoding="utf-8",
                )
                os.replace(tmp_protocolo, protocolo_path)
                resultado["arquivo_xml"] = str(destino_xml)
                resultado["arquivo_protocolo"] = str(protocolo_path)
            elif status in {"pendente", "indeterminada"}:
                pasta_pendentes = self.state_dir.parent / "xml" / "pendentes"
                pasta_pendentes.mkdir(parents=True, exist_ok=True)
                destino_xml = pasta_pendentes / arquivo_xml.name
                os.replace(arquivo_xml, destino_xml)
                resultado["arquivo_xml"] = str(destino_xml)
            elif status == "rejeitada":
                pasta_rejeitados = self.state_dir.parent / "xml" / "rejeitados"
                pasta_rejeitados.mkdir(parents=True, exist_ok=True)
                destino_xml = pasta_rejeitados / arquivo_xml.name
                os.replace(arquivo_xml, destino_xml)
                resultado["arquivo_xml"] = str(destino_xml)
            return resultado
        except Exception as exc:
            texto_erro = str(exc)
            erro_pre_envio = any(etapa in texto_erro for etapa in ("carregar_ini", "assinar", "validar"))
            estado_erro = "indeterminada" if inicializada and not erro_pre_envio else "erro"
            resultado = {
                "ok": False,
                "status": estado_erro,
                "motivo": "falha_acbrlib",
                "erro": texto_erro,
            }
            return resultado
        finally:
            if inicializada and lib is not None:
                try:
                    lib.NFE_Finalizar()
                except Exception:
                    pass
            try:
                estado_final = str((resultado or {}).get("status") or "indeterminada")
                self._registrar_tentativa(chave_idempotencia, estado_final, resultado)
            except Exception:
                pass

    def consultar_recibo(self, recibo: str) -> dict[str, Any]:
        numero = str(recibo or "").strip()
        if not numero:
            return {"ok": False, "status": "bloqueada", "motivo": "recibo_ausente"}
        if os.name != "nt":
            return {"ok": False, "status": "indisponivel", "motivo": "acbr_suportado_apenas_windows"}
        lib = None
        inicializada = False
        try:
            lib = self._loader(self.dll_path)
            inicializar = self._bind(lib.NFE_Inicializar, [ctypes.c_char_p, ctypes.c_char_p])
            self._bind(lib.NFE_Finalizar, [])
            codigo_init = int(inicializar(self._texto(self.config_path), self._texto(self.crypt_key)))
            if codigo_init != 0:
                return {"ok": False, "status": "erro", "motivo": "acbr_inicializar_falhou", "codigo": codigo_init}
            inicializada = True
            consultar = self._bind(lib.NFE_ConsultarRecibo, [ctypes.c_char_p, ctypes.c_char_p, ctypes.POINTER(ctypes.c_int)])
            buffer = ctypes.create_string_buffer(_BUFFER_SIZE)
            tamanho = ctypes.c_int(_BUFFER_SIZE)
            codigo = int(consultar(self._texto(numero), buffer, ctypes.byref(tamanho)))
            resposta = buffer.value.decode("utf-8", errors="replace").strip()
            campos = _campos_resposta(resposta)
            cstat = campos.get("cstat", "")
            protocolo = campos.get("nprot", "")
            autorizado = cstat in {"100", "150"} and bool(protocolo) and codigo == 0
            status = "autorizada" if autorizado else ("pendente" if cstat in {"103", "104", "105"} else ("rejeitada" if cstat and campos.get("xmotivo") else "indeterminada"))
            return {
                "ok": autorizado, "status": status, "codigo": codigo, "cStat": cstat,
                "xMotivo": campos.get("xmotivo", ""), "nProt": protocolo,
                "nRec": numero, "resposta": resposta,
            }
        except Exception as exc:
            return {"ok": False, "status": "indeterminada", "motivo": "falha_consulta_recibo", "erro": str(exc)}
        finally:
            if inicializada and lib is not None:
                try:
                    lib.NFE_Finalizar()
                except Exception:
                    pass

    def recuperar_envio(self, idempotencia_id: str, recibo: str = "") -> dict[str, Any]:
        chave = str(idempotencia_id or "").strip()
        if not chave:
            return {"ok": False, "status": "bloqueada", "motivo": "chave_idempotencia_ausente"}
        digest = hashlib.sha256(chave.encode("utf-8")).hexdigest()
        arquivo_estado = self.state_dir / f"{digest}.json"
        try:
            estado = json.loads(arquivo_estado.read_text(encoding="utf-8"))
        except Exception:
            return {"ok": False, "status": "bloqueada", "motivo": "envio_anterior_nao_encontrado"}
        if estado.get("estado") not in {"pendente", "indeterminada", "enviando"}:
            return {"ok": False, "status": "bloqueada", "motivo": "estado_nao_recuperavel_sem_reenvio"}
        numero = str(recibo or estado.get("nRec") or "").strip()
        if not numero:
            return {"ok": False, "status": "indeterminada", "motivo": "recibo_ausente_nao_reenviar"}
        retorno = self.consultar_recibo(numero)
        if retorno.get("status") == "autorizada" and retorno.get("nProt"):
            arquivo_xml = Path(str(estado.get("arquivo_xml") or ""))
            if arquivo_xml.is_file():
                pasta_autorizados = self.state_dir.parent / "xml" / "autorizados"
                pasta_autorizados.mkdir(parents=True, exist_ok=True)
                destino_xml = pasta_autorizados / arquivo_xml.name
                if arquivo_xml.resolve() != destino_xml.resolve():
                    os.replace(arquivo_xml, destino_xml)
                retorno["arquivo_xml"] = str(destino_xml)
            protocolo_path = self.state_dir.parent / "protocolos" / f"{digest}.json"
            protocolo_path.parent.mkdir(parents=True, exist_ok=True)
            protocolo_path.write_text(
                json.dumps({"cStat": retorno.get("cStat"), "nProt": retorno.get("nProt"), "xml": retorno.get("arquivo_xml", "")}, ensure_ascii=False),
                encoding="utf-8",
            )
            retorno["arquivo_protocolo"] = str(protocolo_path)
            self._registrar_tentativa(chave, "autorizada", retorno)
        return retorno

    def _resolver_xml_autorizado(self, chave_acesso: str, protocolo: str, sale_id: int | None = None) -> tuple[Path | None, str]:
        pasta_autorizados = (self.state_dir.parent / "xml" / "autorizados").resolve()
        for arquivo_estado in self.state_dir.glob("*.json"):
            try:
                estado = json.loads(arquivo_estado.read_text(encoding="utf-8"))
                arquivo_xml = Path(str(estado.get("arquivo_xml") or "")).resolve()
                if (
                    estado.get("estado") != "autorizada"
                    or str(estado.get("nProt") or "") != protocolo
                    or (sale_id is not None and int(estado.get("sale_id") or 0) != sale_id)
                    or not arquivo_xml.is_file()
                    or arquivo_xml.parent != pasta_autorizados
                ):
                    continue
                raiz = ET.parse(arquivo_xml).getroot()
                chave_xml = ""
                cnpj_xml = ""
                for elemento in raiz.iter():
                    nome = elemento.tag.rsplit("}", 1)[-1]
                    if nome == "infNFe":
                        identificador = str(elemento.attrib.get("Id") or "")
                        chave_xml = identificador.removeprefix("NFe")
                    elif nome == "emit":
                        for filho in elemento:
                            if filho.tag.rsplit("}", 1)[-1] == "CNPJ":
                                cnpj_xml = _somente_digitos(filho.text)
                                break
                if chave_xml == chave_acesso:
                    return arquivo_xml, cnpj_xml
            except (OSError, ValueError, ET.ParseError, TypeError):
                continue
        return None, ""

    def cancelar_nfe(
        self,
        chave_acesso: str,
        protocolo_autorizacao: str,
        justificativa: str,
        cnpj_emitente: str,
        lote: int,
        sale_id: int,
    ) -> dict[str, Any]:
        chave = _somente_digitos(chave_acesso)
        protocolo = _somente_digitos(protocolo_autorizacao)
        cnpj = _somente_digitos(cnpj_emitente)
        justificativa = str(justificativa or "").strip()
        try:
            numero_lote = int(lote)
        except (TypeError, ValueError):
            numero_lote = 0
        if len(chave) != 44:
            return {"ok": False, "status": "bloqueada", "motivo": "chave_acesso_invalida"}
        if len(protocolo) not in {15, 17}:
            return {"ok": False, "status": "bloqueada", "motivo": "protocolo_autorizacao_invalido"}
        if not 15 <= len(justificativa) <= 255:
            return {"ok": False, "status": "bloqueada", "motivo": "justificativa_deve_ter_15_a_255_caracteres"}
        if len(cnpj) != 14 or numero_lote <= 0:
            return {"ok": False, "status": "bloqueada", "motivo": "cnpj_ou_lote_invalido"}
        try:
            venda_id = int(sale_id)
        except (TypeError, ValueError):
            venda_id = 0
        if venda_id <= 0:
            return {"ok": False, "status": "bloqueada", "motivo": "venda_nao_identificada"}
        xml_autorizado, cnpj_xml = self._resolver_xml_autorizado(chave, protocolo, venda_id)
        if xml_autorizado is None:
            return {"ok": False, "status": "bloqueada", "motivo": "nota_autorizada_local_nao_comprovada"}
        if cnpj_xml != cnpj:
            return {"ok": False, "status": "bloqueada", "motivo": "cnpj_nao_corresponde_ao_xml_autorizado"}
        if os.name != "nt":
            return {"ok": False, "status": "indisponivel", "motivo": "acbr_suportado_apenas_windows"}

        digest = hashlib.sha256(f"cancelamento:{chave}:{protocolo}".encode("ascii")).hexdigest()
        pasta_eventos = self.state_dir / "eventos"
        pasta_eventos.mkdir(parents=True, exist_ok=True)
        arquivo_evento = pasta_eventos / f"cancelamento_{digest}.json"
        arquivo_lock = pasta_eventos / f"cancelamento_{digest}.lock"
        try:
            descritor = os.open(str(arquivo_lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            return {"ok": False, "status": "duplicidade_bloqueada", "motivo": "cancelamento_em_andamento"}
        with os.fdopen(descritor, "w", encoding="ascii") as lock:
            lock.write(digest)
        try:
            tentativa = 1
            if arquivo_evento.exists():
                anterior = json.loads(arquivo_evento.read_text(encoding="utf-8"))
                if anterior.get("status") != "rejeitada":
                    return {"ok": False, "status": "duplicidade_bloqueada", "motivo": "cancelamento_ja_tentado_ou_indeterminado"}
                tentativa = int(anterior.get("tentativa") or 1) + 1
            temporario = arquivo_evento.with_suffix(f".{os.getpid()}.tmp")
            temporario.write_text(
                json.dumps({"chave_hash": hashlib.sha256(chave.encode()).hexdigest(), "status": "enviando", "tentativa": tentativa}, ensure_ascii=False),
                encoding="utf-8",
            )
            os.replace(temporario, arquivo_evento)

            lib = None
            inicializada = False
            caminho_retorno = ""
            resultado: dict[str, Any] = {"ok": False, "status": "indeterminada", "motivo": "resposta_sefaz_ausente"}
            try:
                lib = self._loader(self.dll_path)
                inicializar = self._bind(lib.NFE_Inicializar, [ctypes.c_char_p, ctypes.c_char_p])
                finalizar = self._bind(lib.NFE_Finalizar, [])
                codigo_init = int(inicializar(self._texto(self.config_path), self._texto(self.crypt_key)))
                if codigo_init != 0:
                    resultado = {"ok": False, "status": "erro", "motivo": "acbr_inicializar_falhou", "codigo": codigo_init}
                    return resultado
                inicializada = True
                cancelar = self._bind(
                    lib.NFE_Cancelar,
                    [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.POINTER(ctypes.c_int)],
                )
                buffer = ctypes.create_string_buffer(_BUFFER_SIZE)
                tamanho = ctypes.c_int(_BUFFER_SIZE)
                codigo = int(cancelar(self._texto(chave), self._texto(justificativa), self._texto(cnpj), numero_lote, buffer, ctypes.byref(tamanho)))
                resposta = buffer.value.decode("utf-8", errors="replace").strip()
                campos = _campos_resposta(resposta)
                cstat = campos.get("cstat", "")
                protocolo_evento = campos.get("nprot", "")
                if codigo == 0 and cstat in {"101", "135", "155"} and protocolo_evento:
                    status = "cancelada"
                elif cstat and campos.get("xmotivo"):
                    status = "rejeitada"
                else:
                    status = "indeterminada"
                pasta_xml_eventos = pasta_eventos / "xml"
                pasta_xml_eventos.mkdir(parents=True, exist_ok=True)
                xml_match = re.search(r"(?is)\bXML\s*=\s*(<.*)$", resposta)
                if xml_match:
                    arquivo_resposta = pasta_xml_eventos / f"{digest}_{tentativa}.xml"
                    arquivo_resposta.write_text(xml_match.group(1).strip(), encoding="utf-8")
                    caminho_retorno = str(arquivo_resposta)
                resultado = {
                    "ok": status == "cancelada", "status": status, "codigo": codigo,
                    "cStat": cstat, "nProt": protocolo_evento, "arquivo_evento": caminho_retorno,
                    "resposta": resposta,
                }
                return resultado
            except Exception as exc:
                resultado = {"ok": False, "status": "indeterminada" if inicializada else "erro", "motivo": "falha_cancelamento_acbr", "erro": str(exc)}
                return resultado
            finally:
                if inicializada and lib is not None:
                    try:
                        lib.NFE_Finalizar()
                    except Exception:
                        pass
                payload_estado = {
                    "chave_hash": hashlib.sha256(chave.encode()).hexdigest(),
                    "protocolo_hash": hashlib.sha256(protocolo.encode()).hexdigest(),
                    "sale_id": venda_id,
                    "status": str(resultado.get("status") or "indeterminada"),
                    "cStat": str(resultado.get("cStat") or ""),
                    "nProt": str(resultado.get("nProt") or ""),
                    "tentativa": tentativa,
                    "arquivo_evento": caminho_retorno,
                }
                temporario = arquivo_evento.with_suffix(f".{os.getpid()}.tmp")
                temporario.write_text(json.dumps(payload_estado, ensure_ascii=False), encoding="utf-8")
                os.replace(temporario, arquivo_evento)
        finally:
            try:
                arquivo_lock.unlink()
            except FileNotFoundError:
                pass

    def inutilizar_nfe(
        self,
        cnpj_emitente: str,
        justificativa: str,
        ano: int,
        modelo: int,
        serie: int,
        numero_inicial: int,
        numero_final: int,
        lote: int,
    ) -> dict[str, Any]:
        cnpj = _somente_digitos(cnpj_emitente)
        justificativa = str(justificativa or "").strip()
        try:
            numero_ano = int(ano)
            numero_modelo = int(modelo)
            numero_serie = int(serie)
            numero_inicial_int = int(numero_inicial)
            numero_final_int = int(numero_final)
            numero_lote = int(lote)
        except (TypeError, ValueError):
            return {"ok": False, "status": "bloqueada", "motivo": "parametros_numericos_invalidos"}
        if len(cnpj) != 14:
            return {"ok": False, "status": "bloqueada", "motivo": "cnpj_emitente_invalido"}
        if not 15 <= len(justificativa) <= 255:
            return {"ok": False, "status": "bloqueada", "motivo": "justificativa_deve_ter_15_a_255_caracteres"}
        if not 1 <= numero_ano <= 9999:
            return {"ok": False, "status": "bloqueada", "motivo": "ano_invalido"}
        if numero_inicial_int <= 0 or numero_final_int <= 0 or numero_final_int < numero_inicial_int:
            return {"ok": False, "status": "bloqueada", "motivo": "numeracao_invalida"}
        if numero_lote <= 0:
            return {"ok": False, "status": "bloqueada", "motivo": "lote_invalido"}
        if os.name != "nt":
            return {"ok": False, "status": "indisponivel", "motivo": "acbr_suportado_apenas_windows"}

        digest = hashlib.sha256(
            f"inutilizacao:{cnpj}:{numero_ano}:{numero_modelo}:{numero_serie}:{numero_inicial_int}:{numero_final_int}".encode("ascii")
        ).hexdigest()
        pasta_eventos = self.state_dir / "eventos"
        pasta_eventos.mkdir(parents=True, exist_ok=True)
        arquivo_evento = pasta_eventos / f"inutilizacao_{digest}.json"
        arquivo_lock = pasta_eventos / f"inutilizacao_{digest}.lock"
        try:
            descritor = os.open(str(arquivo_lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            return {"ok": False, "status": "duplicidade_bloqueada", "motivo": "inutilizacao_em_andamento"}
        with os.fdopen(descritor, "w", encoding="ascii") as lock:
            lock.write(digest)
        try:
            tentativa = 1
            if arquivo_evento.exists():
                anterior = json.loads(arquivo_evento.read_text(encoding="utf-8"))
                if anterior.get("status") != "rejeitada":
                    return {"ok": False, "status": "duplicidade_bloqueada", "motivo": "inutilizacao_ja_tentada_ou_indeterminada"}
                tentativa = int(anterior.get("tentativa") or 1) + 1
            temporario = arquivo_evento.with_suffix(f".{os.getpid()}.tmp")
            temporario.write_text(
                json.dumps({"chave_hash": hashlib.sha256(cnpj.encode()).hexdigest(), "status": "enviando", "tentativa": tentativa}, ensure_ascii=False),
                encoding="utf-8",
            )
            os.replace(temporario, arquivo_evento)

            lib = None
            inicializada = False
            caminho_retorno = ""
            resultado: dict[str, Any] = {"ok": False, "status": "indeterminada", "motivo": "resposta_sefaz_ausente"}
            try:
                lib = self._loader(self.dll_path)
                inicializar = self._bind(lib.NFE_Inicializar, [ctypes.c_char_p, ctypes.c_char_p])
                finalizar = self._bind(lib.NFE_Finalizar, [])
                codigo_init = int(inicializar(self._texto(self.config_path), self._texto(self.crypt_key)))
                if codigo_init != 0:
                    resultado = {"ok": False, "status": "erro", "motivo": "acbr_inicializar_falhou", "codigo": codigo_init}
                    return resultado
                inicializada = True
                inutilizar = self._bind(
                    lib.NFE_Inutilizar,
                    [
                        ctypes.c_char_p,
                        ctypes.c_char_p,
                        ctypes.c_int,
                        ctypes.c_int,
                        ctypes.c_int,
                        ctypes.c_int,
                        ctypes.c_int,
                        ctypes.c_char_p,
                        ctypes.POINTER(ctypes.c_int),
                    ],
                )
                buffer = ctypes.create_string_buffer(_BUFFER_SIZE)
                tamanho = ctypes.c_int(_BUFFER_SIZE)
                codigo = int(
                    inutilizar(
                        self._texto(cnpj),
                        self._texto(justificativa),
                        numero_ano,
                        numero_modelo,
                        numero_serie,
                        numero_inicial_int,
                        numero_final_int,
                        buffer,
                        ctypes.byref(tamanho),
                    )
                )
                resposta = buffer.value.decode("utf-8", errors="replace").strip()
                campos = _campos_resposta(resposta)
                cstat = campos.get("cstat", "")
                protocolo_evento = campos.get("nprot", "")
                if codigo == 0 and cstat in {"102", "128", "135"} and protocolo_evento:
                    status = "inutilizada"
                elif cstat and campos.get("xmotivo"):
                    status = "rejeitada"
                else:
                    status = "indeterminada"
                pasta_xml_eventos = pasta_eventos / "xml"
                pasta_xml_eventos.mkdir(parents=True, exist_ok=True)
                xml_match = re.search(r"(?is)\bXML\s*=\s*(<.*)$", resposta)
                if xml_match:
                    arquivo_resposta = pasta_xml_eventos / f"{digest}_{tentativa}.xml"
                    arquivo_resposta.write_text(xml_match.group(1).strip(), encoding="utf-8")
                    caminho_retorno = str(arquivo_resposta)
                resultado = {
                    "ok": status == "inutilizada",
                    "status": status,
                    "codigo": codigo,
                    "cStat": cstat,
                    "nProt": protocolo_evento,
                    "arquivo_evento": caminho_retorno,
                    "resposta": resposta,
                }
                return resultado
            except Exception as exc:
                resultado = {"ok": False, "status": "indeterminada" if inicializada else "erro", "motivo": "falha_inutilizacao_acbr", "erro": str(exc)}
                return resultado
            finally:
                if inicializada and lib is not None:
                    try:
                        lib.NFE_Finalizar()
                    except Exception:
                        pass
                payload_estado = {
                    "chave_hash": hashlib.sha256(cnpj.encode()).hexdigest(),
                    "status": str(resultado.get("status") or "indeterminada"),
                    "cStat": str(resultado.get("cStat") or ""),
                    "nProt": str(resultado.get("nProt") or ""),
                    "tentativa": tentativa,
                    "arquivo_evento": caminho_retorno,
                }
                temporario = arquivo_evento.with_suffix(f".{os.getpid()}.tmp")
                temporario.write_text(json.dumps(payload_estado, ensure_ascii=False), encoding="utf-8")
                os.replace(temporario, arquivo_evento)
        finally:
            try:
                arquivo_lock.unlink()
            except FileNotFoundError:
                pass

    def gerar_danfe_pdf(
        self,
        arquivo_xml: str | os.PathLike[str],
        protocolo: str,
        *,
        sale_id: int,
        pasta_saida: str | os.PathLike[str] | None = None,
    ) -> dict[str, Any]:
        xml = Path(arquivo_xml).resolve()
        protocolo = _somente_digitos(protocolo)
        try:
            conteudo_xml = xml.read_text(encoding="utf-8") if xml.is_file() else ""
            chave = _chave_acesso_xml(conteudo_xml)
        except (OSError, ET.ParseError):
            chave = ""
        if not chave or len(protocolo) not in {15, 17}:
            return {"ok": False, "status": "bloqueada", "motivo": "xml_autorizado_ou_protocolo_ausente"}
        try:
            venda_id = int(sale_id)
        except (TypeError, ValueError):
            venda_id = 0
        if venda_id <= 0:
            return {"ok": False, "status": "bloqueada", "motivo": "venda_nao_identificada"}
        autorizado, _cnpj = self._resolver_xml_autorizado(chave, protocolo, venda_id)
        if autorizado != xml:
            return {"ok": False, "status": "bloqueada", "motivo": "danfe_exige_xml_local_autorizado"}
        if os.name != "nt":
            return {"ok": False, "status": "indisponivel", "motivo": "acbr_suportado_apenas_windows"}

        identificador = hashlib.sha256(f"danfe:{venda_id}:{chave}:{protocolo}".encode("ascii")).hexdigest()
        destino_base = Path(pasta_saida).resolve() if pasta_saida else (self.state_dir.parent / "danfe").resolve()
        destino = destino_base / identificador
        destino.mkdir(parents=True, exist_ok=True)
        lib = None
        inicializada = False
        try:
            lib = self._loader(self.dll_path)
            inicializar = self._bind(lib.NFE_Inicializar, [ctypes.c_char_p, ctypes.c_char_p])
            finalizar = self._bind(lib.NFE_Finalizar, [])
            codigo_init = int(inicializar(self._texto(self.config_path), self._texto(self.crypt_key)))
            if codigo_init != 0:
                return {"ok": False, "status": "erro", "motivo": "acbr_inicializar_falhou", "codigo": codigo_init}
            inicializada = True
            gravar_valor = self._bind(lib.NFE_ConfigGravarValor, [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p])
            for nome, valor in (
                ("PathPDF", str(destino)), ("NomeDocumento", f"DANFE_{venda_id}_{chave}"),
                ("MostraSetup", "0"), ("MostraPreview", "0"), ("MostraStatus", "0"),
            ):
                codigo = int(gravar_valor(self._texto("DANFE"), self._texto(nome), self._texto(valor)))
                if codigo != 0:
                    return {"ok": False, "status": "erro", "motivo": "configuracao_danfe_falhou", "codigo": codigo}
            gravar = self._bind(lib.NFE_ConfigGravar, [ctypes.c_char_p])
            if int(gravar(self._texto(self.config_path))) != 0:
                return {"ok": False, "status": "erro", "motivo": "gravar_configuracao_danfe_falhou"}
            carregar_xml = self._bind(lib.NFE_CarregarXML, [ctypes.c_char_p])
            codigo_carregar = int(carregar_xml(self._texto(str(xml))))
            if codigo_carregar != 0:
                return {"ok": False, "status": "erro", "motivo": "carregar_xml_autorizado_falhou", "codigo": codigo_carregar}
            imprimir_pdf = self._bind(lib.NFE_ImprimirPDF, [])
            codigo_pdf = int(imprimir_pdf())
            if codigo_pdf != 0:
                return {"ok": False, "status": "erro", "motivo": "gerar_danfe_pdf_falhou", "codigo": codigo_pdf}
            arquivos_pdf = list(destino.glob("*.pdf"))
            if len(arquivos_pdf) != 1 or arquivos_pdf[0].stat().st_size == 0:
                return {"ok": False, "status": "erro", "motivo": "arquivo_danfe_pdf_nao_confirmado"}
            manifesto = destino / "referencia.json"
            manifesto.write_text(json.dumps({"sale_id": venda_id, "chave_hash": hashlib.sha256(chave.encode()).hexdigest(), "nProt": protocolo, "arquivo_pdf": str(arquivos_pdf[0])}, ensure_ascii=False), encoding="utf-8")
            return {"ok": True, "status": "danfe_gerado", "sale_id": venda_id, "nProt": protocolo, "arquivo": str(arquivos_pdf[0])}
        except Exception as exc:
            return {"ok": False, "status": "erro", "motivo": "falha_gerar_danfe", "erro": str(exc)}
        finally:
            if inicializada and lib is not None:
                try:
                    lib.NFE_Finalizar()
                except Exception:
                    pass

