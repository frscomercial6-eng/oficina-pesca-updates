"""Adaptador de baixo nível da ACBrLibNFSe (Notas Fiscais de Serviço Eletrônica).

Este módulo implementa as declarações ctypes verificadas contra os exports
oficiais da biblioteca ACBrLibNFSe (C:\\ACBr-Fontes\\Projetos\\ACBrLib\\Fontes\\NFSe\\ACBrLibNFSe.lpr
e as linguagens de binding C#/Java).

A ACBrLibNFSe possui duas variantes:
- ST (Single Thread): estado global, sem handle. Assinaturas sem parâmetro libHandle.
- MT (Multi Thread): baseado em handle retornado por NFSE_Inicializar.

O modo é selecionado explicitamente via parâmetro `thread_model` ('st' ou 'mt').
Não há detecção automática insegura baseada apenas no nome da DLL.

Nenhuma transmissão fiscal real é feita aqui; o módulo apenas expõe a ABI.
A validade da resposta (autorizada/rejeitada/pendente) deve ser interpretada
pela camada de domínio.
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
from typing import Any, Callable, Optional


_BUFFER_SIZE = 64 * 1024

# Nome oficial da DLL x64, conforme binding Java (LibraryLoader.getLibraryName):
#   Windows 64 bits -> "ACBrNFSe64"
_DLL_X64 = "ACBrNFSe64.dll"
_DLL_X86 = "ACBrNFSe32.dll"


class ThreadModel:
    """Modelo de thread da ACBrLibNFSe."""
    ST = "st"  # Single Thread - estado global, sem handle
    MT = "mt"  # Multi Thread - baseado em handle


def _somente_digitos(valor: Any) -> str:
    return "".join(caractere for caractere in str(valor or "") if caractere.isdigit())


def _chave_acesso_xml(texto_xml: str) -> str:
    try:
        raiz = ET.fromstring(texto_xml)
    except ET.ParseError:
        return ""
    for elemento in raiz.iter():
        if elemento.tag.rsplit("}", 1)[-1] == "infNFe":
            identificador = str(elemento.attrib.get("Id") or "")
            chave = identificador.removeprefix("NFe")
            return chave if len(chave) == 44 and chave.isdigit() else ""
    return ""


def _campos_resposta(texto: str) -> dict[str, str]:
    """Extrai cStat, xMotivo, nProt, nRec de uma resposta textual da ACBrLib."""
    linhas = str(texto or "").splitlines()
    linhas_nfse = [linha for linha in linhas if re.search(r"\[NFSE[^\]]*\]", linha, re.I)]
    candidatos = linhas_nfse or linhas
    campos: dict[str, str] = {}
    for linha in candidatos:
        marcadores = list(re.finditer(r"\b([A-Za-z][A-Za-z0-9]*)\s*=\s*", linha))
        for indice, marcador in enumerate(marcadores):
            chave = marcador.group(1).lower()
            if chave not in {"cstat", "xmotivo", "nprot", "nrec", "numero", "codigo", "chaveacesso", "chave_nfse"}:
                continue
            fim = (
                marcadores[indice + 1].start()
                if indice + 1 < len(marcadores)
                else len(linha)
            )
            valor = linha[marcador.end() : fim].strip().strip('"\'')
            campos[chave] = valor
    return campos


class ACBrLibNFSe:
    """Executa a sequência oficial ACBrLibNFSe suportando ST e MT."""

    def __init__(
        self,
        dll_path: str | os.PathLike[str],
        config_path: str | os.PathLike[str] = "acbrlib.ini",
        crypt_key: str = "",
        *,
        thread_model: str = ThreadModel.MT,
        loader: Callable[[str], Any] | None = None,
        state_dir: str | os.PathLike[str] | None = None,
    ):
        """
        Inicializa o adaptador ACBrLibNFSe.

        Args:
            dll_path: Caminho para ACBrNFSe64.dll (ou 32 bits)
            config_path: Caminho do arquivo INI de configuração.
                         Padrão: 'acbrlib.ini' (nome aceito pela ACBrLibNFSe).
                         ACBrLibNFSe só aceita nomes de arquivo específicos ('acbrlib.ini' ou 'test_local.ini').
                         Caminhos absolutos falham com erro -3 (ErrConfigLer).
            crypt_key: Chave de criptografia opcional
            thread_model: 'st' (Single Thread, estado global) ou 'mt' (Multi Thread, handle)
            loader: Função para carregar a DLL (padrão: ctypes.WinDLL)
            state_dir: Diretório para arquivos de estado
        """
        self.dll_path = str(Path(dll_path).resolve())
        # ACBrLibNFSe só aceita nomes de arquivo específicos para configuração:
        # 'acbrlib.ini' (padrão) ou 'test_local.ini'. Outros nomes falham com erro -5.
        # Caminhos absolutos falham com erro -3 (ErrConfigLer).
        # Usamos sempre o nome do arquivo (sem caminho) para garantir compatibilidade.
        config_path_str = str(config_path)
        config_path_obj = Path(config_path_str)
        
        if config_path_obj.is_dir():
            # Se for diretório, usa 'acbrlib.ini' dentro dele
            self.config_path = "acbrlib.ini"
        elif config_path_obj.is_absolute():
            # Se for caminho absoluto, usa apenas o nome do arquivo
            self.config_path = config_path_obj.name
            # Se não for um nome aceito, força 'acbrlib.ini'
            if self.config_path not in ("acbrlib.ini", "test_local.ini"):
                self.config_path = "acbrlib.ini"
        else:
            # Já é relativo - valida se é nome aceito
            if config_path_obj.name not in ("acbrlib.ini", "test_local.ini"):
                self.config_path = "acbrlib.ini"
            else:
                self.config_path = config_path_str
            
        self.crypt_key = str(crypt_key or "")
        self._loader = loader or ctypes.WinDLL
        self.state_dir = (
            Path(state_dir).resolve() if state_dir else Path(self.config_path).parent / "fiscais" / "estado"
        )
        self._thread_model = thread_model.lower()
        if self._thread_model not in (ThreadModel.ST, ThreadModel.MT):
            raise ValueError(f"thread_model deve ser '{ThreadModel.ST}' ou '{ThreadModel.MT}', recebido: {thread_model}")

        self._handle: Optional[ctypes.c_void_p] = None
        self._inicializada = False
        self._lib = None
        self._finalizar = None

    # ------------------------------------------------------------------ init

    @staticmethod
    def _bind(func: Any, argtypes: list[Any]) -> Any:
        func.argtypes = argtypes
        func.restype = ctypes.c_int
        return func

    @staticmethod
    def _texto(value: str) -> bytes:
        return value.encode("utf-8")

    def _get_inicializar_signature(self) -> tuple[list, list]:
        """Retorna (argtypes_inicializar, argtypes_finalizar) para o thread_model atual."""
        if self._thread_model == ThreadModel.MT:
            # MT: NFSE_Inicializar(var libHandle: PLibHandle; const eArqConfig, eChaveCrypt: PAnsiChar): Integer
            #     NFSE_Finalizar(libHandle: PLibHandle): Integer
            return (
                [ctypes.POINTER(ctypes.c_void_p), ctypes.c_char_p, ctypes.c_char_p],
                [ctypes.c_void_p],
            )
        else:
            # ST: NFSE_Inicializar(const eArqConfig, eChaveCrypt: PAnsiChar): Integer
            #     NFSE_Finalizar(): Integer
            return (
                [ctypes.c_char_p, ctypes.c_char_p],
                [],
            )

    def _get_common_signature(self, num_extra_params: int) -> list:
        """Retorna argtypes para funções comuns (com ou sem handle)."""
        if self._thread_model == ThreadModel.MT:
            # MT: handle + num_extra_params
            return [ctypes.c_void_p] + [ctypes.c_char_p] * num_extra_params
        else:
            # ST: apenas num_extra_params
            return [ctypes.c_char_p] * num_extra_params

    def _get_buffer_signature(self, num_extra_params: int) -> list:
        """Retorna argtypes para funções que retornam buffer (com ou sem handle)."""
        if self._thread_model == ThreadModel.MT:
            # MT: handle + num_extra_params + buffer + size_ptr
            return [ctypes.c_void_p] + [ctypes.c_char_p] * num_extra_params + [ctypes.c_char_p, ctypes.POINTER(ctypes.c_int)]
        else:
            # ST: num_extra_params + buffer + size_ptr
            return [ctypes.c_char_p] * num_extra_params + [ctypes.c_char_p, ctypes.POINTER(ctypes.c_int)]

    def _ensure_config_file(self) -> None:
        """Garante que o arquivo de configuração existe com conteúdo mínimo.
        
        ACBrLibNFSe requer um arquivo INI válido para inicialização.
        Se o arquivo não existir, cria um com configuração mínima.
        """
        config_file = Path(self.config_path)
        if config_file.exists():
            return
        
        # Cria diretório se necessário
        config_file.parent.mkdir(parents=True, exist_ok=True)
        
        # Conteúdo mínimo para inicialização bem-sucedida
        # Baseado na estrutura esperada por ACBrNFSeXConfiguracoes
        conteudo_minimo = (
            "[NFSe]\n"
            "Ambiente=2\n"           # 2 = Homologação
            "SalvarArq=1\n"
            "PathGer=.\n"
            "PathNFSe=.\n"
            "PathRps=.\n"
            "PathCan=.\n"
            "LayoutNFSe=0\n"         # lnfsProvedor
            "Assinaturas=0\n"        # taConfigProvedor
            "FormatoDiscriminacao=0\n"  # fdNenhum
            "\n"
            "[DANFSe]\n"
            "PathPDF=.\n"
            "\n"
            "[Principal]\n"
            "Versao=1.0\n"
        )
        config_file.write_text(conteudo_minimo, encoding="utf-8")

    def inicializar(self) -> dict[str, Any]:
        """Chama NFSE_Inicializar e armazena o manipulador (handle) se MT."""
        if self._inicializada:
            if self._thread_model == ThreadModel.MT and self._handle is not None:
                return {"ok": True, "handle": self._handle.value}
            elif self._thread_model == ThreadModel.ST:
                return {"ok": True, "handle": 0}
        if os.name != "nt":
            return {"ok": False, "motivo": "acbr_suportado_apenas_windows"}
        
        # Garante que o arquivo de configuração existe
        self._ensure_config_file()
        
        try:
            self._lib = self._loader(self.dll_path)
        except OSError as exc:
            return {"ok": False, "motivo": "dll_nao_carregada", "erro": str(exc)}

        init_argtypes, fin_argtypes = self._get_inicializar_signature()
        inicializar = self._bind(self._lib.NFSE_Inicializar, init_argtypes)
        self._finalizar = self._bind(self._lib.NFSE_Finalizar, fin_argtypes)

        if self._thread_model == ThreadModel.MT:
            handle = ctypes.c_void_p()
            codigo = int(
                inicializar(
                    ctypes.byref(handle),
                    self._texto(self.config_path),
                    self._texto(self.crypt_key),
                )
            )
            if codigo != 0 or not handle.value:
                try:
                    self._finalizar(handle)
                except Exception:
                    pass
                return {
                    "ok": False,
                    "motivo": "nfse_inicializar_falhou",
                    "codigo": codigo,
                }
            self._handle = handle
        else:
            # ST: sem handle
            codigo = int(
                inicializar(
                    self._texto(self.config_path),
                    self._texto(self.crypt_key),
                )
            )
            if codigo != 0:
                try:
                    self._finalizar()
                except Exception:
                    pass
                return {
                    "ok": False,
                    "motivo": "nfse_inicializar_falhou",
                    "codigo": codigo,
                }
            self._handle = ctypes.c_void_p(0)  # placeholder para ST

        self._inicializada = True
        return {"ok": True, "handle": self._handle.value if self._thread_model == ThreadModel.MT else 0}

    def finalizar(self) -> None:
        """Chama NFSE_Finalizar e libera o manipulador."""
        if not self._inicializada:
            return
        try:
            if self._thread_model == ThreadModel.MT and self._handle is not None:
                self._finalizar(self._handle)
            elif self._thread_model == ThreadModel.ST:
                self._finalizar()
        except Exception:
            pass
        self._inicializada = False
        self._handle = None
        self._lib = None
        self._finalizar = None

    # ------------------------------------------------------------------ helpers

    def _requer_inicializacao(self) -> dict[str, Any] | None:
        if not self._inicializada:
            return {
                "ok": False,
                "status": "erro",
                "motivo": "nfse_nao_inicializada",
            }
        if self._thread_model == ThreadModel.MT and self._handle is None:
            return {
                "ok": False,
                "status": "erro",
                "motivo": "nfse_nao_inicializada",
            }
        return None

    def _chamada_simples(self, func: Any, argtypes: list[Any], args: tuple) -> int:
        bound = self._bind(func, argtypes)
        return int(bound(*args))

    def _chamada_buffer(
        self,
        func: Any,
        argtypes: list[Any],
        args: tuple,
    ) -> tuple[int, str]:
        bound = self._bind(func, argtypes)
        buffer = ctypes.create_string_buffer(_BUFFER_SIZE)
        tamanho = ctypes.c_int(_BUFFER_SIZE)
        codigo = int(bound(*args, buffer, ctypes.byref(tamanho)))
        texto = buffer.value.decode("utf-8", errors="replace").strip()
        return codigo, texto

    def _call_simple(self, func_name: str, *extra_args) -> int:
        """Chama função simples (retorna int) com assinatura correta para ST/MT."""
        inicializacao = self._requer_inicializacao()
        if inicializacao is not None:
            return -1
        func = getattr(self._lib, func_name)
        num_extra = len(extra_args)
        if self._thread_model == ThreadModel.MT:
            argtypes = [ctypes.c_void_p] + [ctypes.c_char_p] * num_extra
            args = (self._handle,) + tuple(self._texto(str(a)) for a in extra_args)
        else:
            argtypes = [ctypes.c_char_p] * num_extra
            args = tuple(self._texto(str(a)) for a in extra_args)
        bound = self._bind(func, argtypes)
        return int(bound(*args))

    def _call_buffer(self, func_name: str, *extra_args) -> tuple[int, str]:
        """Chama função com buffer de retorno com assinatura correta para ST/MT."""
        inicializacao = self._requer_inicializacao()
        if inicializacao is not None:
            return -1, ""
        func = getattr(self._lib, func_name)
        num_extra = len(extra_args)
        if self._thread_model == ThreadModel.MT:
            argtypes = [ctypes.c_void_p] + [ctypes.c_char_p] * num_extra + [ctypes.c_char_p, ctypes.POINTER(ctypes.c_int)]
            args = (self._handle,) + tuple(self._texto(str(a)) for a in extra_args)
        else:
            argtypes = [ctypes.c_char_p] * num_extra + [ctypes.c_char_p, ctypes.POINTER(ctypes.c_int)]
            args = tuple(self._texto(str(a)) for a in extra_args)
        return self._chamada_buffer(func, argtypes, args)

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
        dados_retorno = retorno if isinstance(retorno, dict) else {}
        payload = {
            "id_hash": chave_hash,
            "estado": estado,
            "atualizado_em": datetime.now(timezone.utc).isoformat(),
            "cStat": str(dados_retorno.get("cStat") or ""),
            "nProt": str(dados_retorno.get("nProt") or ""),
            "nRec": str(dados_retorno.get("nRec") or ""),
            "numero": str(dados_retorno.get("numero") or ""),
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

    # ------------------------------------------------------------------ config

    def configuracao_gravar_valor(self, secao: str, chave: str, valor: str) -> int:
        """Grava um valor de configuração (NFSE_ConfigGravarValor)."""
        return self._call_simple("NFSE_ConfigGravarValor", secao, chave, valor)

    def configuracao_gravar(self) -> int:
        """Grava o arquivo de configuração (NFSE_ConfigGravar)."""
        return self._call_simple("NFSE_ConfigGravar", self.config_path)

    def configuracao_ler(self, arquivo_ini: str | None = None) -> int:
        """Lê o arquivo de configuração (NFSE_ConfigLer)."""
        caminho = arquivo_ini or self.config_path
        return self._call_simple("NFSE_ConfigLer", caminho)

    def configuracao_ler_valor(self, secao: str, chave: str) -> tuple[int, str]:
        """Lê um valor de configuração (NFSE_ConfigLerValor)."""
        return self._call_buffer("NFSE_ConfigLerValor", secao, chave)

    def obter_certificados(self) -> tuple[int, str]:
        return self._call_buffer("NFSE_ObterCertificados")

    def obter_informacoes_provedor(self) -> tuple[int, str]:
        return self._call_buffer("NFSE_ObterInformacoesProvedor")

    def versao(self) -> tuple[int, str]:
        return self._call_buffer("NFSE_Versao")

    def ultimo_retorno(self) -> tuple[int, str]:
        return self._call_buffer("NFSE_UltimoRetorno")

    # ------------------------------------------------------------------ documentos

    def carregar_xml(self, conteudo_xml: str) -> int:
        return self._call_simple("NFSE_CarregarXML", conteudo_xml)

    def carregar_ini(self, conteudo_ini: str) -> int:
        return self._call_simple("NFSE_CarregarINI", conteudo_ini)

    def carregar_lote_xml(self, conteudo_xml: str) -> int:
        return self._call_simple("NFSE_CarregarLoteXML", conteudo_xml)

    def obter_xml(self, indice: int = 0) -> tuple[int, str]:
        inicializacao = self._requer_inicializacao()
        if inicializacao is not None:
            return -1, ""
        func = self._lib.NFSE_ObterXml
        if self._thread_model == ThreadModel.MT:
            argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_char_p, ctypes.POINTER(ctypes.c_int)]
            args = (self._handle, int(indice))
        else:
            argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.POINTER(ctypes.c_int)]
            args = (int(indice),)
        return self._chamada_buffer(func, argtypes, args)

    def obter_ini(self, indice: int = 0) -> tuple[int, str]:
        inicializacao = self._requer_inicializacao()
        if inicializacao is not None:
            return -1, ""
        func = self._lib.NFSE_ObterIni
        if self._thread_model == ThreadModel.MT:
            argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_char_p, ctypes.POINTER(ctypes.c_int)]
            args = (self._handle, int(indice))
        else:
            argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.POINTER(ctypes.c_int)]
            args = (int(indice),)
        return self._chamada_buffer(func, argtypes, args)

    def limpar_lista(self) -> int:
        return self._call_simple("NFSE_LimparLista")

    # ------------------------------------------------------------------ emissao

    def emitir(
        self,
        lote: str,
        modo_envio: int,
        imprimir: bool,
        idempotencia_id: str = "",
    ) -> dict[str, Any]:
        """Emite NFSe/RPS carregados."""
        inicializacao = self._requer_inicializacao()
        if inicializacao is not None:
            return inicializacao
        chave_idempotencia = str(idempotencia_id or "").strip()
        try:
            caminho_estado = self._registrar_tentativa(chave_idempotencia, "enviando")
        except FileExistsError:
            return {"ok": False, "status": "duplicidade_bloqueada", "motivo": "solicitacao_fiscal_ja_reivindicada"}

        func = self._lib.NFSE_Emitir
        if self._thread_model == ThreadModel.MT:
            argtypes = [
                ctypes.c_void_p,
                ctypes.c_char_p,
                ctypes.c_int,
                ctypes.c_bool,
                ctypes.c_char_p,
                ctypes.POINTER(ctypes.c_int),
            ]
            args = (self._handle, self._texto(str(lote)), int(modo_envio), bool(imprimir))
        else:
            argtypes = [
                ctypes.c_char_p,
                ctypes.c_int,
                ctypes.c_bool,
                ctypes.c_char_p,
                ctypes.POINTER(ctypes.c_int),
            ]
            args = (self._texto(str(lote)), int(modo_envio), bool(imprimir))

        bound = self._bind(func, argtypes)
        buffer = ctypes.create_string_buffer(_BUFFER_SIZE)
        tamanho = ctypes.c_int(_BUFFER_SIZE)
        codigo = int(bound(*args, buffer, ctypes.byref(tamanho)))
        resposta = buffer.value.decode("utf-8", errors="replace").strip()
        campos = _campos_resposta(resposta)
        cstat = campos.get("cstat", "")
        numero = campos.get("numero", "")
        protocolo = campos.get("nprot", "")
        autorizado = bool(cstat) and codigo == 0
        status = (
            "autorizada"
            if autorizado and cstat in {"100", "150"} and protocolo
            else ("pendente" if cstat in {"103", "104", "105"} else ("rejeitada" if cstat and campos.get("xmotivo") else "indeterminada"))
        )
        resultado = {
            "ok": status == "autorizada",
            "status": status,
            "codigo": codigo,
            "cStat": cstat,
            "xMotivo": campos.get("xmotivo", ""),
            "nProt": protocolo,
            "numero": numero,
            "chave": campos.get("chaveacesso") or campos.get("chave_nfse") or "",
            "resposta": resposta,
        }
        try:
            self._registrar_tentativa(chave_idempotencia, estado=status, retorno=resultado)
        except Exception:
            pass
        return resultado

    def cancelar(self, inf_cancelamento: str) -> dict[str, Any]:
        """Cancela uma NFSe junto ao provedor."""
        inicializacao = self._requer_inicializacao()
        if inicializacao is not None:
            return inicializacao
        func = self._lib.NFSE_Cancelar
        if self._thread_model == ThreadModel.MT:
            argtypes = [
                ctypes.c_void_p,
                ctypes.c_char_p,
                ctypes.c_char_p,
                ctypes.POINTER(ctypes.c_int),
            ]
            args = (self._handle, self._texto(str(inf_cancelamento)))
        else:
            argtypes = [
                ctypes.c_char_p,
                ctypes.c_char_p,
                ctypes.POINTER(ctypes.c_int),
            ]
            args = (self._texto(str(inf_cancelamento)),)

        bound = self._bind(func, argtypes)
        buffer = ctypes.create_string_buffer(_BUFFER_SIZE)
        tamanho = ctypes.c_int(_BUFFER_SIZE)
        codigo = int(bound(*args, buffer, ctypes.byref(tamanho)))
        resposta = buffer.value.decode("utf-8", errors="replace").strip()
        campos = _campos_resposta(resposta)
        cstat = campos.get("cstat", "")
        status = (
            "cancelada"
            if codigo == 0 and cstat in {"101", "135", "155"} and campos.get("nprot")
            else ("rejeitada" if cstat and campos.get("xmotivo") else "indeterminada")
        )
        return {
            "ok": status == "cancelada",
            "status": status,
            "codigo": codigo,
            "cStat": cstat,
            "xMotivo": campos.get("xmotivo", ""),
            "nProt": campos.get("nprot", ""),
            "resposta": resposta,
        }

    # ------------------------------------------------------------------ consultas

    def consultar_situacao(self, protocolo: str, numero_lote: str = "") -> dict[str, Any]:
        """Consulta a situacao de um lote (NFSE_ConsultarSituacao)."""
        inicializacao = self._requer_inicializacao()
        if inicializacao is not None:
            return inicializacao
        func = self._lib.NFSE_ConsultarSituacao
        if self._thread_model == ThreadModel.MT:
            argtypes = [
                ctypes.c_void_p,
                ctypes.c_char_p,
                ctypes.c_char_p,
                ctypes.c_char_p,
                ctypes.POINTER(ctypes.c_int),
            ]
            args = (self._handle, self._texto(str(protocolo)), self._texto(str(numero_lote)))
        else:
            argtypes = [
                ctypes.c_char_p,
                ctypes.c_char_p,
                ctypes.c_char_p,
                ctypes.POINTER(ctypes.c_int),
            ]
            args = (self._texto(str(protocolo)), self._texto(str(numero_lote)))

        bound = self._bind(func, argtypes)
        buffer = ctypes.create_string_buffer(_BUFFER_SIZE)
        tamanho = ctypes.c_int(_BUFFER_SIZE)
        codigo = int(bound(*args, buffer, ctypes.byref(tamanho)))
        resposta = buffer.value.decode("utf-8", errors="replace").strip()
        campos = _campos_resposta(resposta)
        cstat = campos.get("cstat", "")
        status = (
            "autorizada"
            if codigo == 0 and cstat in {"100", "150"} and campos.get("nprot")
            else ("pendente" if cstat in {"103", "104", "105"} else ("rejeitada" if cstat and campos.get("xmotivo") else "indeterminada"))
        )
        return {
            "ok": status == "autorizada",
            "status": status,
            "codigo": codigo,
            "cStat": cstat,
            "xMotivo": campos.get("xmotivo", ""),
            "nProt": campos.get("nprot", ""),
            "resposta": resposta,
        }

    def consultar_nfse_por_chave(self, chave_nfse: str) -> dict[str, Any]:
        """Consulta NFSe diretamente pela chave de acesso (NFSE_ConsultarNFSePorChave)."""
        inicializacao = self._requer_inicializacao()
        if inicializacao is not None:
            return inicializacao
        func = self._lib.NFSE_ConsultarNFSePorChave
        if self._thread_model == ThreadModel.MT:
            argtypes = [
                ctypes.c_void_p,
                ctypes.c_char_p,
                ctypes.c_char_p,
                ctypes.POINTER(ctypes.c_int),
            ]
            args = (self._handle, self._texto(str(chave_nfse)))
        else:
            argtypes = [
                ctypes.c_char_p,
                ctypes.c_char_p,
                ctypes.POINTER(ctypes.c_int),
            ]
            args = (self._texto(str(chave_nfse)),)

        bound = self._bind(func, argtypes)
        buffer = ctypes.create_string_buffer(_BUFFER_SIZE)
        tamanho = ctypes.c_int(_BUFFER_SIZE)
        codigo = int(bound(*args, buffer, ctypes.byref(tamanho)))
        resposta = buffer.value.decode("utf-8", errors="replace").strip()
        campos = _campos_resposta(resposta)
        cstat = campos.get("cstat", "")
        status = (
            "autorizada"
            if codigo == 0 and cstat in {"100", "150"} and campos.get("nprot")
            else ("pendente" if cstat in {"103", "104", "105"} else ("rejeitada" if cstat and campos.get("xmotivo") else "indeterminada"))
        )
        return {
            "ok": status == "autorizada",
            "status": status,
            "codigo": codigo,
            "cStat": cstat,
            "xMotivo": campos.get("xmotivo", ""),
            "nProt": campos.get("nprot", ""),
            "resposta": resposta,
        }

    def consultar_nfse_por_rps(
        self,
        numero_rps: str,
        serie: str = "",
        tipo: str = "",
        codigo_verificacao: str = "",
    ) -> dict[str, Any]:
        inicializacao = self._requer_inicializacao()
        if inicializacao is not None:
            return inicializacao
        func = self._lib.NFSE_ConsultarNFSePorRps
        if self._thread_model == ThreadModel.MT:
            argtypes = [
                ctypes.c_void_p,
                ctypes.c_char_p,
                ctypes.c_char_p,
                ctypes.c_char_p,
                ctypes.c_char_p,
                ctypes.c_char_p,
                ctypes.POINTER(ctypes.c_int),
            ]
            args = (
                self._handle,
                self._texto(str(numero_rps)),
                self._texto(str(serie)),
                self._texto(str(tipo)),
                self._texto(str(codigo_verificacao)),
            )
        else:
            argtypes = [
                ctypes.c_char_p,
                ctypes.c_char_p,
                ctypes.c_char_p,
                ctypes.c_char_p,
                ctypes.c_char_p,
                ctypes.POINTER(ctypes.c_int),
            ]
            args = (
                self._texto(str(numero_rps)),
                self._texto(str(serie)),
                self._texto(str(tipo)),
                self._texto(str(codigo_verificacao)),
            )

        bound = self._bind(func, argtypes)
        buffer = ctypes.create_string_buffer(_BUFFER_SIZE)
        tamanho = ctypes.c_int(_BUFFER_SIZE)
        codigo = int(bound(*args, buffer, ctypes.byref(tamanho)))
        resposta = buffer.value.decode("utf-8", errors="replace").strip()
        campos = _campos_resposta(resposta)
        cstat = campos.get("cstat", "")
        status = (
            "autorizada"
            if codigo == 0 and cstat in {"100", "150"} and campos.get("nprot")
            else ("pendente" if cstat in {"103", "104", "105"} else ("rejeitada" if cstat and campos.get("xmotivo") else "indeterminada"))
        )
        return {
            "ok": status == "autorizada",
            "status": status,
            "codigo": codigo,
            "cStat": cstat,
            "xMotivo": campos.get("xmotivo", ""),
            "nProt": campos.get("nprot", ""),
            "resposta": resposta,
        }

    def consultar_nfse_por_numero(self, numero: str, pagina: int = 1) -> dict[str, Any]:
        inicializacao = self._requer_inicializacao()
        if inicializacao is not None:
            return inicializacao
        func = self._lib.NFSE_ConsultarNFSePorNumero
        if self._thread_model == ThreadModel.MT:
            argtypes = [
                ctypes.c_void_p,
                ctypes.c_char_p,
                ctypes.c_int,
                ctypes.c_char_p,
                ctypes.POINTER(ctypes.c_int),
            ]
            args = (self._handle, self._texto(str(numero)), int(pagina))
        else:
            argtypes = [
                ctypes.c_char_p,
                ctypes.c_int,
                ctypes.c_char_p,
                ctypes.POINTER(ctypes.c_int),
            ]
            args = (self._texto(str(numero)), int(pagina))

        bound = self._bind(func, argtypes)
        buffer = ctypes.create_string_buffer(_BUFFER_SIZE)
        tamanho = ctypes.c_int(_BUFFER_SIZE)
        codigo = int(bound(*args, buffer, ctypes.byref(tamanho)))
        resposta = buffer.value.decode("utf-8", errors="replace").strip()
        campos = _campos_resposta(resposta)
        cstat = campos.get("cstat", "")
        status = (
            "autorizada"
            if codigo == 0 and cstat in {"100", "150"} and campos.get("nprot")
            else ("pendente" if cstat in {"103", "104", "105"} else ("rejeitada" if cstat and campos.get("xmotivo") else "indeterminada"))
        )
        return {
            "ok": status == "autorizada",
            "status": status,
            "codigo": codigo,
            "cStat": cstat,
            "xMotivo": campos.get("xmotivo", ""),
            "nProt": campos.get("nprot", ""),
            "resposta": resposta,
        }

    # ------------------------------------------------------------------ documentos auxiliares

    def obter_danfse(self, chave_nfse: str) -> tuple[int, str]:
        """Obtém o DANFSe de uma NFSe (NFSE_ObterDANFSE)."""
        inicializacao = self._requer_inicializacao()
        if inicializacao is not None:
            return -1, ""
        func = self._lib.NFSE_ObterDANFSE
        if self._thread_model == ThreadModel.MT:
            argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.POINTER(ctypes.c_int)]
            args = (self._handle, self._texto(str(chave_nfse)))
        else:
            argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.POINTER(ctypes.c_int)]
            args = (self._texto(str(chave_nfse)),)

        bound = self._bind(func, argtypes)
        buffer = ctypes.create_string_buffer(_BUFFER_SIZE)
        tamanho = ctypes.c_int(_BUFFER_SIZE)
        codigo = int(bound(*args, buffer, ctypes.byref(tamanho)))
        texto = buffer.value.decode("utf-8", errors="replace").strip()
        return codigo, texto

    def salvar_pdf(self) -> tuple[int, str]:
        """Gera o PDF da NFSe em base64 (NFSE_SalvarPDF)."""
        return self._call_buffer("NFSE_SalvarPDF")

    def imprimir_pdf(self) -> int:
        return self._call_simple("NFSE_ImprimirPDF")

    def enviar_email(
        self,
        para: str,
        xml_nfse: str,
        envia_pdf: bool,
        assunto: str = "",
        cc: str = "",
        anexos: str = "",
        mensagem: str = "",
    ) -> int:
        inicializacao = self._requer_inicializacao()
        if inicializacao is not None:
            return -1
        func = self._lib.NFSE_EnviarEmail
        if self._thread_model == ThreadModel.MT:
            argtypes = [
                ctypes.c_void_p,
                ctypes.c_char_p,
                ctypes.c_char_p,
                ctypes.c_bool,
                ctypes.c_char_p,
                ctypes.c_char_p,
                ctypes.c_char_p,
                ctypes.c_char_p,
            ]
            args = (
                self._handle,
                self._texto(str(para)),
                self._texto(str(xml_nfse)),
                bool(envia_pdf),
                self._texto(str(assunto)),
                self._texto(str(cc)),
                self._texto(str(anexos)),
                self._texto(str(mensagem)),
            )
        else:
            argtypes = [
                ctypes.c_char_p,
                ctypes.c_char_p,
                ctypes.c_bool,
                ctypes.c_char_p,
                ctypes.c_char_p,
                ctypes.c_char_p,
                ctypes.c_char_p,
            ]
            args = (
                self._texto(str(para)),
                self._texto(str(xml_nfse)),
                bool(envia_pdf),
                self._texto(str(assunto)),
                self._texto(str(cc)),
                self._texto(str(anexos)),
                self._texto(str(mensagem)),
            )
        bound = self._bind(func, argtypes)
        return int(bound(*args))

    # ------------------------------------------------------------------ contexto

    def __enter__(self) -> "ACBrLibNFSe":
        resultado = self.inicializar()
        if not resultado.get("ok"):
            raise RuntimeError(f"NFSE_Inicializar falhou: {resultado.get('motivo')} (codigo {resultado.get('codigo')})")
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.finalizar()