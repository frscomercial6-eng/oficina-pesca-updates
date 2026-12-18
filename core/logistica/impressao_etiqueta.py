# -*- coding: utf-8 -*-
"""Recuperação, cache local, visualização e impressão de etiquetas de frete.

Baixa o arquivo real fornecido pelo provedor (via ``tracking_url``) e o
armazena em cache local para reimpressão offline. Não trata payload ou
resumo de etiqueta como arquivo de etiqueta: somente o binário baixado
do provedor é considerado o arquivo da etiqueta.

Suporta PDF (magic bytes %PDF), ZPL (texto começando com ^XA) e imagens
comuns (PNG/JPEG) por detecção de cabecalho e extensao da URL.
"""

from __future__ import annotations

import hashlib
import mimetypes
import os
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from time import sleep as _dormir
from pathlib import Path
from typing import Any

import config
from config import get_logger

logger = get_logger()

_DIRETORIO_CACHE: str | None = None
_FORMATOS_SUPORTADOS = frozenset({"pdf", "zpl", "png", "jpg", "jpeg"})

_MAGIC_PDF = b"%PDF"
_MAGIC_ZPL = b"^XA"
_MAGIC_PNG = b"\x89PNG\r\n\x1a\n"
_MAGIC_JPEG = b"\xff\xd8\xff"


class ErroImpressaoEtiqueta(RuntimeError):
    """Erro geral de recuperacao/impressao de etiqueta."""


class ErroDownloadEtiqueta(ErroImpressaoEtiqueta):
    """Falha ao baixar o arquivo da etiqueta do provedor."""


class ErroArquivoInvalido(ErroImpressaoEtiqueta):
    """O arquivo baixado nao e um formato de etiqueta reconhecido."""


def _diretorio_cache() -> str:
    global _DIRETORIO_CACHE
    if _DIRETORIO_CACHE is None:
        base = os.environ.get(
            "OFP_LOGISTICA_ETIQUETA_CACHE_DIR",
            str(Path(tempfile.gettempdir()) / "frs_logistica_etiquetas"),
        )
        caminho = Path(base)
        try:
            caminho.mkdir(parents=True, exist_ok=True)
        except OSError:
            caminho = Path(tempfile.gettempdir())
        _DIRETORIO_CACHE = str(caminho)
    return _DIRETORIO_CACHE


def _reset_diretorio_cache() -> None:
    """Reset o diretorio de cache em cache (uso em testes)."""
    global _DIRETORIO_CACHE
    _DIRETORIO_CACHE = None


def _detectar_formato(conteudo: bytes, url: str = "") -> str:
    """Detecta o formato do arquivo de etiqueta pelo cabecalho binario."""
    if conteudo.startswith(_MAGIC_PDF):
        return "pdf"
    if conteudo.startswith(_MAGIC_ZPL):
        return "zpl"
    if conteudo.startswith(_MAGIC_PNG):
        return "png"
    if conteudo.startswith(_MAGIC_JPEG):
        return "jpeg"
    cabeca = conteudo[:512].lstrip().lower()
    if (
        cabeca.startswith(b"<!doctype")
        or cabeca.startswith(b"<html")
        or cabeca.startswith(b"<head")
        or cabeca.startswith(b"<body")
        or cabeca.startswith(b"<?xml")
    ):
        raise ErroArquivoInvalido(
            "Conteudo HTML/XML recebido no lugar da etiqueta; download recusado."
        )
    if url:
        extensao = Path(url).suffix.lower().lstrip(".")
        if extensao in _FORMATOS_SUPORTADOS:
            return extensao
    mime, _ = mimetypes.guess_type(url)
    if mime == "application/pdf":
        return "pdf"
    if mime in ("image/png", "image/jpeg"):
        return mime.split("/")[-1]
    raise ErroArquivoInvalido(
        "Formato de arquivo de etiqueta nao reconhecido. "
        "Cabecalhos esperados: PDF (%%PDF), ZPL (^XA), PNG, JPEG."
    )


def _nome_arquivo_seguro(provider: str, provider_shipment_id: str, formato: str) -> str:
    """Gera nome de arquivo deterministico para cache local."""
    chave = f"{provider}:{provider_shipment_id}:{formato}"
    digest = hashlib.sha256(chave.encode("utf-8")).hexdigest()[:16]
    return f"etiqueta_{provider}_{provider_shipment_id}_{digest}.{formato}"


def _hosts_confiaveis(provider: str) -> set[str]:
    """Hosts oficiais configurados para o provedor (sandbox e produção)."""
    provedor = str(provider or "").strip().lower()
    try:
        from core.logistica.credentials import _AMBIENTES

        urls = _AMBIENTES.get(provedor, {}).values()
    except Exception:
        return set()
    hosts = set()
    for url in urls:
        host = urllib.parse.urlparse(str(url)).hostname
        if host:
            hosts.add(host.lower())
    return hosts


def _url_confiavel(provider: str, url: str) -> bool:
    """True somente para HTTPS no host do provedor ou subdomínio dele."""
    parsed = urllib.parse.urlparse(str(url or ""))
    if parsed.scheme != "https" or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    return any(host == c or host.endswith("." + c) for c in _hosts_confiaveis(provider))


def _token_download(provider: str, oficina_id: str) -> str:
    """Credencial da remessa: central (oficina_id) ou token local do provedor."""
    provedor = str(provider or "").strip().lower()
    if oficina_id:
        try:
            from infra.central_oauth import GerenciadorOAuth

            return (
                GerenciadorOAuth().obter_token_acesso(str(oficina_id), provedor) or ""
            )
        except Exception:
            return ""
    try:
        from core.logistica.credentials import obter_token

        return obter_token(provedor) or ""
    except Exception:
        return ""


def baixar_etiqueta(
    tracking_url: str,
    provider: str,
    provider_shipment_id: str,
    *,
    timeout: int = 30,
    oficina_id: str = "",
) -> dict[str, Any]:
    """Baixa o arquivo real da etiqueta do provedor e armazena em cache local.

    Retorna dict com:
      - caminho: caminho absoluto do arquivo local
      - formato: pdf | zpl | png | jpeg
      - tamanho: tamanho em bytes
      - provider, provider_shipment_id, tracking_url

    Nao considera payload/resumo como arquivo de etiqueta.
    """
    if not tracking_url:
        raise ErroDownloadEtiqueta("URL de rastreamento/etiqueta nao informada.")
    if not provider or not provider_shipment_id:
        raise ErroDownloadEtiqueta("Provedor e identificador do envio sao obrigatorios.")

    headers = {
        "User-Agent": "OficinaPesca FRS Logistica (etiqueta)",
        "Accept": "*/*",
    }
    # Authorization somente para host confiável (HTTPS) do próprio provedor:
    # nunca encaminhar token para domínios de terceiros nem presumir que
    # toda URL de etiqueta exige autenticação.
    if _url_confiavel(str(provider), str(tracking_url)):
        token = _token_download(str(provider), str(oficina_id or ""))
        if token:
            headers["Authorization"] = f"Bearer {token}"
    def _espera_retry_after_download(valor) -> float | None:
        if valor is None:
            return None
        texto = str(valor).strip()
        if not texto:
            return None
        try:
            return max(0.0, min(float(texto), 10.0))
        except ValueError:
            pass
        try:
            instante = parsedate_to_datetime(texto)
        except (TypeError, ValueError):
            return None
        if instante is None:
            return None
        if instante.tzinfo is None:
            instante = instante.replace(tzinfo=timezone.utc)
        delta = (instante - datetime.now(timezone.utc)).total_seconds()
        return max(0.0, min(delta, 10.0))

    # Download é leitura segura: retry limitado apenas para falhas
    # temporárias (429/5xx/rede), nunca para 401/403/404 nem após sucesso.
    conteudo = b""
    status = 0
    content_type = ""
    tentativa = 0
    espera_total = 0.0
    while True:
        tentativa += 1
        requisicao = urllib.request.Request(
            tracking_url,
            headers=dict(headers),
        )
        try:
            with urllib.request.urlopen(requisicao, timeout=timeout) as resposta:
                conteudo = resposta.read()
                status = resposta.status
                content_type = resposta.headers.get("Content-Type", "")
            break
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise ErroDownloadEtiqueta(
                    f"Download da etiqueta recusado (HTTP {exc.code}): "
                    "verifique a credencial ou reconecte o provedor."
                ) from exc
            if exc.code == 404:
                raise ErroDownloadEtiqueta(
                    "Etiqueta ainda não liberada ou URL expirada (HTTP 404): "
                    "confirme a contratação/pagamento no provedor e tente novamente."
                ) from exc
            retentavel = exc.code in (429, 500, 502, 503, 504)
            if retentavel and tentativa < 3:
                cab = getattr(exc, "headers", None)
                espera = _espera_retry_after_download(
                    cab.get("Retry-After") if cab is not None else None
                )
                if espera is None:
                    espera = min(0.5 * (2 ** (tentativa - 1)), 4.0)
                if espera_total + espera <= 10.0:
                    espera_total += espera
                    _dormir(espera)
                    continue
            raise ErroDownloadEtiqueta(
                f"Provedor rejeitou download da etiqueta (HTTP {exc.code})."
            ) from exc
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            if tentativa < 3:
                espera = min(0.5 * (2 ** (tentativa - 1)), 4.0)
                if espera_total + espera <= 10.0:
                    espera_total += espera
                    _dormir(espera)
                    continue
            raise ErroDownloadEtiqueta(
                f"Falha de rede ao baixar etiqueta: {exc}"
            ) from exc
        except ErroDownloadEtiqueta:
            raise
        except Exception as exc:
            raise ErroDownloadEtiqueta(
                f"Falha inesperada ao baixar etiqueta: {exc}"
            ) from exc

    if status != 200 or not conteudo:
        raise ErroDownloadEtiqueta(
            f"Resposta invalida do provedor (HTTP {status}, {len(conteudo)} bytes)."
        )

    try:
        formato = _detectar_formato(conteudo, tracking_url)
    except ErroArquivoInvalido:
        # Tenta confiar no Content-Type quando o cabecalho nao e reconhecível;
        # HTML (página de erro) nunca é aceito como etiqueta.
        ct = (content_type or "").lower()
        if "html" in ct:
            raise ErroArquivoInvalido(
                "Conteudo HTML recebido no lugar da etiqueta; download recusado."
            ) from None
        if "pdf" in ct:
            formato = "pdf"
        elif "png" in ct:
            formato = "png"
        elif "jpeg" in ct or "jpg" in ct:
            formato = "jpeg"
        elif "zpl" in ct or ct.strip().startswith("text/plain"):
            formato = "zpl"
        else:
            raise

    assinaturas = {
        "pdf": _MAGIC_PDF,
        "png": _MAGIC_PNG,
        "jpg": _MAGIC_JPEG,
        "jpeg": _MAGIC_JPEG,
    }
    if formato == "zpl":
        assinatura_valida = conteudo.lstrip().startswith(_MAGIC_ZPL)
    elif formato in assinaturas:
        assinatura_valida = conteudo.startswith(assinaturas[formato])
    else:
        assinatura_valida = False
    if not assinatura_valida:
        raise ErroArquivoInvalido(
            "Arquivo baixado nao corresponde ao formato de etiqueta declarado; "
            "download recusado."
        )

    nome_arquivo = _nome_arquivo_seguro(provider, provider_shipment_id, formato)
    caminho = Path(_diretorio_cache()) / nome_arquivo
    try:
        caminho.write_bytes(conteudo)
    except OSError as exc:
        raise ErroImpressaoEtiqueta(
            f"Falha ao gravar etiqueta em cache local: {exc}"
        ) from exc

    return {
        "caminho": str(caminho),
        "formato": formato,
        "tamanho": len(conteudo),
        "provider": str(provider).strip().lower(),
        "provider_shipment_id": str(provider_shipment_id),
        "tracking_url": tracking_url,
    }


def caminho_etiqueta_local(
    provider: str, provider_shipment_id: str
) -> str | None:
    """Retorna o caminho do arquivo de etiqueta em cache, se existir.

    Percorre os formatos suportados para localizar o arquivo previamente
    baixado, permitindo reimpressao sem novo download.
    """
    provider_norm = str(provider or "").strip().lower()
    envio_id = str(provider_shipment_id or "").strip()
    if not provider_norm or not envio_id:
        return None
    cache_dir = Path(_diretorio_cache())
    if not cache_dir.is_dir():
        return None
    for formato in sorted(_FORMATOS_SUPORTADOS):
        for candidato in cache_dir.glob(
            f"etiqueta_{provider_norm}_{envio_id}_*.{formato}"
        ):
            return str(candidato)
    return None


def formatos_suportados() -> frozenset[str]:
    """Retorna os formatos de arquivo de etiqueta suportados."""
    return frozenset(_FORMATOS_SUPORTADOS)


def visualizar_etiqueta(caminho: str) -> None:
    """Abre o arquivo de etiqueta no visualizador padrão do sistema."""
    if not caminho or not os.path.exists(caminho):
        raise ErroImpressaoEtiqueta("Arquivo de etiqueta nao encontrado localmente.")
    try:
        if os.name == "nt":
            os.startfile(caminho)  # type: ignore[attr-defined]
        else:
            subprocess.run(["xdg-open", caminho], check=False)
    except Exception as exc:
        raise ErroImpressaoEtiqueta(
            f"Falha ao abrir visualizador da etiqueta: {exc}"
        ) from exc


def imprimir_etiqueta(
    caminho: str, *, impressora: str | None = None
) -> None:
    """Envia o arquivo de etiqueta para impressao local.

    Em Windows usa o comando de impressao do shell (impressora padrao ou
    especificada). Em outros sistemas tenta ``lp`` quando disponivel.
    """
    if not caminho or not os.path.exists(caminho):
        raise ErroImpressaoEtiqueta("Arquivo de etiqueta nao encontrado localmente.")
    formato = Path(caminho).suffix.lower().lstrip(".")
    if formato not in _FORMATOS_SUPPORTED:
        raise ErroArquivoInvalido(
            f"Formato '{formato}' nao suportado para impressao direta."
        )
    try:
        if os.name == "nt":
            parametros = []
            if impressora:
                parametros = [f'/d:"{impressora}"']
            comando = (
                f'print /d:"{impressora}" "{caminho}"'
                if impressora
                else f'print "{caminho}"'
            )
            subprocess.run(comando, shell=True, check=False)
        else:
            cmd = ["lp"]
            if impressora:
                cmd.extend(["-d", impressora])
            cmd.append(caminho)
            subprocess.run(cmd, check=False)
    except Exception as exc:
        raise ErroImpressaoEtiqueta(
            f"Falha ao enviar etiqueta para impressao: {exc}"
        ) from exc


def remover_cache_etiqueta(
    provider: str, provider_shipment_id: str
) -> int:
    """Remove todos os arquivos de cache de uma etiqueta especificada."""
    provider_norm = str(provider or "").strip().lower()
    envio_id = str(provider_shipment_id or "").strip()
    if not provider_norm or not envio_id:
        return 0
    cache_dir = Path(_diretorio_cache())
    if not cache_dir.is_dir():
        return 0
    removidos = 0
    for formato in sorted(_FORMATOS_SUPORTADOS):
        for candidato in cache_dir.glob(
            f"etiqueta_{provider_norm}_{envio_id}_*.{formato}"
        ):
            try:
                candidato.unlink()
                removidos += 1
            except OSError:
                pass
    return removidos


def listar_etiquetas_cache() -> list[dict[str, Any]]:
    """Lista todas as etiquetas em cache local (diagnostico)."""
    cache_dir = Path(_diretorio_cache())
    if not cache_dir.is_dir():
        return []
    resultado: list[dict[str, Any]] = []
    for arquivo in sorted(cache_dir.iterdir()):
        if not arquivo.is_file():
            continue
        nome = arquivo.name
        if not nome.startswith("etiqueta_"):
            continue
        partes = nome[len("etiqueta_"):].rsplit("_", 1)
        if len(partes) != 2:
            continue
        resultado.append(
            {
                "caminho": str(arquivo),
                "nome": nome,
                "tamanho": arquivo.stat().st_size,
                "formato": arquivo.suffix.lower().lstrip("."),
            }
        )
    return resultado
