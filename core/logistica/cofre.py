# -*- coding: utf-8 -*-
"""Cofre local de credenciais de logística protegido pelo Windows (DPAPI).

Guarda tokens locais (SuperFrete/Melhor Envio quando não há OAuth central)
cifrados com a chave DPAPI do usuário atual, separados por provedor,
ambiente e escopo (oficina/instalação). Nenhum segredo fica em texto puro:
sem DPAPI disponível, as operações falham explicitamente em vez de gravar
texto puro em qualquer arquivo.
"""

from __future__ import annotations

import ctypes
import hashlib
import os
from pathlib import Path


class CofreIndisponivel(RuntimeError):
    """DPAPI/plataforma indisponível: nunca gravar segredo em texto puro."""


_CRYPTPROTECT_UI_FORBIDDEN = 0x01


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_ulong), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _blob_de_bytes(dados: bytes) -> _DataBlob:
    buffer = ctypes.create_string_buffer(dados, len(dados))
    return _DataBlob(len(dados), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))


def _bytes_de_blob(blob: _DataBlob) -> bytes:
    return ctypes.string_at(blob.pbData, blob.cbData)


def _liberar(blob: _DataBlob) -> None:
    try:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(blob.pbData, ctypes.c_void_p))
    except Exception:
        pass


def _crypt32():
    if not hasattr(ctypes, "windll"):
        raise CofreIndisponivel("DPAPI indisponível nesta plataforma.")
    return ctypes.windll.crypt32


def proteger(dados: bytes) -> bytes:
    """Cifra com DPAPI do usuário atual."""
    crypt32 = _crypt32()
    blob_in = _blob_de_bytes(dados)
    blob_out = _DataBlob()
    ok = crypt32.CryptProtectData(
        ctypes.byref(blob_in),
        None,
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(blob_out),
    )
    if not ok:
        raise CofreIndisponivel("Falha ao proteger a credencial (DPAPI).")
    try:
        return _bytes_de_blob(blob_out)
    finally:
        _liberar(blob_out)


def desproteger(dados: bytes) -> bytes:
    """Decifra um blob gerado por :func:`proteger` neste usuário/máquina."""
    crypt32 = _crypt32()
    blob_in = _blob_de_bytes(dados)
    blob_out = _DataBlob()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(blob_in),
        None,
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(blob_out),
    )
    if not ok:
        raise CofreIndisponivel("Falha ao recuperar a credencial (DPAPI).")
    try:
        return _bytes_de_blob(blob_out)
    finally:
        _liberar(blob_out)


def diretorio_cofre() -> Path:
    env = str(os.environ.get("OFP_LOGISTICA_COFFRE_DIR", "") or "").strip()
    if env:
        base = Path(env)
    else:
        try:
            import config

            base = Path(config.DIRETORIO_DADOS) / "cofre-logistica"
        except Exception:
            base = Path.home() / ".frs-oficina" / "cofre-logistica"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _caminho_arquivo(provider: str, ambiente: str, escopo: str) -> Path:
    chave = f"{str(provider or '').strip().lower()}|{str(ambiente or '').strip().lower()}|{str(escopo or 'local').strip()}"
    digest = hashlib.sha256(chave.encode("utf-8")).hexdigest()[:24]
    return diretorio_cofre() / f"cred_{digest}.bin"


def salvar_token(provider: str, ambiente: str, escopo: str, token: str) -> None:
    """Grava o token cifrado por DPAPI, substituindo o anterior do mesmo escopo."""
    valor = str(token or "").strip()
    if not valor:
        raise ValueError("Token vazio não pode ser salvo no cofre.")
    protegido = proteger(valor.encode("utf-8"))
    destino = _caminho_arquivo(provider, ambiente, escopo)
    temporario = destino.with_suffix(".tmp")
    temporario.write_bytes(protegido)
    temporario.replace(destino)


def obter_token(provider: str, ambiente: str, escopo: str) -> str:
    """Recupera o token do cofre; vazio quando ausente ou ilegível."""
    caminho = _caminho_arquivo(provider, ambiente, escopo)
    if not caminho.exists():
        return ""
    try:
        return desproteger(caminho.read_bytes()).decode("utf-8")
    except CofreIndisponivel:
        raise
    except Exception:
        return ""


def apagar_token(provider: str, ambiente: str, escopo: str) -> bool:
    """Remove a credencial salva; True quando havia algo para apagar."""
    caminho = _caminho_arquivo(provider, ambiente, escopo)
    if not caminho.exists():
        return False
    caminho.unlink()
    return True


def credencial_salva(provider: str, ambiente: str, escopo: str) -> bool:
    return _caminho_arquivo(provider, ambiente, escopo).exists()
