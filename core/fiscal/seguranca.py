"""Proteção local da senha A1 e validação offline de certificados PFX."""

from __future__ import annotations

import base64
import ctypes
import os
from ctypes import wintypes
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]


def _dpapi(acao: str, valor: bytes) -> bytes:
    if os.name != "nt":
        raise OSError("Proteção DPAPI disponível somente no Windows.")
    buffer = ctypes.create_string_buffer(valor, len(valor))
    entrada = _DataBlob(len(valor), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte)))
    saida = _DataBlob()
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    crypt32.CryptProtectData.argtypes = [ctypes.POINTER(_DataBlob), wintypes.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob)]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    crypt32.CryptUnprotectData.argtypes = [ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob)]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    if acao == "proteger":
        ok = crypt32.CryptProtectData(ctypes.byref(entrada), None, None, None, None, 0, ctypes.byref(saida))
    else:
        ok = crypt32.CryptUnprotectData(ctypes.byref(entrada), None, None, None, None, 0, ctypes.byref(saida))
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(saida.pbData, saida.cbData)
    finally:
        kernel32.LocalFree(saida.pbData)


def proteger_senha_certificado(senha: str) -> str:
    texto = str(senha or "")
    if not texto:
        return ""
    return "dpapi:" + base64.b64encode(_dpapi("proteger", texto.encode("utf-8"))).decode("ascii")


def revelar_senha_certificado(valor_protegido: str) -> str:
    valor = str(valor_protegido or "")
    if not valor:
        return ""
    if not valor.startswith("dpapi:"):
        raise ValueError("A senha do certificado não está protegida por DPAPI.")
    bruto = base64.b64decode(valor[6:], validate=True)
    return _dpapi("revelar", bruto).decode("utf-8")


def validar_certificado_a1(caminho: str, senha: str, cnpj_emitente: str = "") -> dict[str, Any]:
    arquivo = Path(str(caminho or "").strip())
    if not arquivo.is_file():
        return {"ok": False, "motivo": "certificado_ausente", "mensagem": "Arquivo A1 não encontrado."}
    try:
        from cryptography.hazmat.primitives.serialization.pkcs12 import load_key_and_certificates

        _chave, certificado, _cadeia = load_key_and_certificates(arquivo.read_bytes(), str(senha or "").encode("utf-8"))
        if certificado is None:
            raise ValueError("O arquivo não contém certificado pessoal.")
        inicio = getattr(certificado, "not_valid_before_utc", None) or certificado.not_valid_before.replace(tzinfo=timezone.utc)
        fim = getattr(certificado, "not_valid_after_utc", None) or certificado.not_valid_after.replace(tzinfo=timezone.utc)
        agora = datetime.now(timezone.utc)
        if agora < inicio:
            return {"ok": False, "motivo": "certificado_ainda_nao_valido", "mensagem": "O certificado ainda não está válido."}
        if agora > fim:
            return {"ok": False, "motivo": "certificado_expirado", "mensagem": "O certificado A1 está expirado."}

        cnpj_esperado = "".join(ch for ch in str(cnpj_emitente or "") if ch.isdigit())
        cnpj_certificado = ""
        try:
            from cryptography.x509.oid import NameOID

            serial = certificado.subject.get_attributes_for_oid(NameOID.SERIAL_NUMBER)
            digitos = "".join(ch for ch in (serial[0].value if serial else "") if ch.isdigit())
            if len(digitos) == 14:
                cnpj_certificado = digitos
        except Exception:
            pass
        if cnpj_esperado and cnpj_certificado and cnpj_esperado != cnpj_certificado:
            return {"ok": False, "motivo": "certificado_cnpj_divergente", "mensagem": "O CNPJ do certificado difere do emitente configurado."}
        return {
            "ok": True,
            "motivo": "certificado_valido",
            "validade_ate": fim.isoformat(),
            "cnpj_verificado": bool(cnpj_certificado),
        }
    except ImportError:
        return {"ok": False, "motivo": "dependencia_cryptography_ausente", "mensagem": "A validação local requer cryptography."}
    except Exception:
        return {"ok": False, "motivo": "certificado_invalido_ou_senha_incorreta", "mensagem": "Não foi possível ler o A1; confira o arquivo e a senha."}
