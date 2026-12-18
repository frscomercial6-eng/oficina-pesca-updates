"""Testes do cache/worker da validação assíncrona de licença.

Não usa rede nem PowerShell: a coleta de identidade é substituída por uma
identidade fixa em todos os testes.
"""

from __future__ import annotations

import base64
import os
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import config
import licensing.license_verifier as verifier
from licensing._produto import LICENSE_KEY_ID, LICENSE_SCHEMA, PRODUCT
from licensing.async_validation import LicenseValidationService
from licensing.formats import encode_envelope, signature_message
from licensing.machine_identity import MachineIdentity
from licensing.storage import LicenseStorage


def _license_text(private_key, storage, identity, expires_at, plano="PERMANENTE"):
    now = datetime.now(timezone.utc)
    payload = {
        "license_id": str(uuid.uuid4()),
        "product": PRODUCT,
        "customer_id": "teste-assincrono",
        "installation_id": storage.get_or_create_installation_id(),
        "machine_binding": identity.as_dict(),
        "edition": "standard",
        "features": [],
        "issued_at": now.isoformat(),
        "not_before": (now - timedelta(minutes=1)).isoformat(),
        "expires_at": expires_at,
        "issuer": "local-test",
        "plano": plano,
    }
    assinatura = base64.b64encode(
        private_key.sign(signature_message(LICENSE_SCHEMA, LICENSE_KEY_ID, payload))
    ).decode("ascii")
    return encode_envelope(
        {
            "schema": LICENSE_SCHEMA,
            "key_id": LICENSE_KEY_ID,
            "payload": payload,
            "signature": assinatura,
        }
    )


def _identidade():
    return MachineIdentity(
        component_hashes={
            "machine_guid": "guid-teste",
            "smbios_uuid": "uuid-teste",
            "node_identity": "node-teste",
        },
        required_components=("machine_guid", "smbios_uuid", "node_identity"),
        minimum_matches=2,
    )


def _preparar(tmp_path, monkeypatch, identidade, expires_at):
    storage_root = tmp_path / "licensing"
    storage = LicenseStorage(storage_root)
    private_key = Ed25519PrivateKey.generate()
    chave = _license_text(private_key, storage, identidade, expires_at)
    storage.save_license(chave)

    monkeypatch.setattr(config, "_caminho_dados_licenca", lambda: str(storage_root))
    monkeypatch.setattr(
        verifier,
        "get_public_key",
        lambda _key_id, _trusted=None: private_key.public_key(),
    )
    monkeypatch.setattr(
        verifier,
        "collect_machine_identity",
        lambda *_args, **_kwargs: identidade,
    )
    return storage, private_key, chave


def _aguardar(service, timeout=3.0):
    fim = time.monotonic() + timeout
    while time.monotonic() < fim:
        status = service.get_status()
        if status is not None:
            return status
        time.sleep(0.02)
    return None


def test_async_validar_licenca_valida_e_cachear(tmp_path, monkeypatch):
    identidade = _identidade()
    _preparar(
        tmp_path,
        monkeypatch,
        identidade,
        "9999-12-31T23:59:59+00:00",
    )
    service = LicenseValidationService()

    inicio = time.monotonic()
    service.submit_status()
    status = _aguardar(service)
    assert status is not None and status.valid
    assert status.tipo == "PERMANENTE"
    assert time.monotonic() - inicio < 3.0

    chamadas = {"n": 0}
    original = verifier.collect_machine_identity

    def contadora(*args, **kwargs):
        chamadas["n"] += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(verifier, "collect_machine_identity", contadora)
    service.submit_status()
    assert service.get_status() is not None
    assert chamadas["n"] == 0, "cache positivo não deve revalidar"


def test_async_licenca_expirada_e_negativa(tmp_path, monkeypatch):
    identidade = _identidade()
    _preparar(
        tmp_path,
        monkeypatch,
        identidade,
        (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
    )
    service = LicenseValidationService()
    service.submit_status()
    status = _aguardar(service)
    assert status is not None
    assert not status.valid
    assert status.tipo == "INATIVA"


def test_async_machine_divergente_bloqueia(tmp_path, monkeypatch):
    identidade_correta = _identidade()
    storage, _private, _chave = _preparar(
        tmp_path,
        monkeypatch,
        identidade_correta,
        "9999-12-31T23:59:59+00:00",
    )
    outra = MachineIdentity(
        component_hashes={
            "machine_guid": "guid-outra",
            "smbios_uuid": "uuid-outra",
            "node_identity": "node-outra",
        },
        required_components=("machine_guid", "smbios_uuid", "node_identity"),
        minimum_matches=2,
    )
    monkeypatch.setattr(verifier, "collect_machine_identity", lambda *_a, **_k: outra)
    service = LicenseValidationService()
    service.submit_status()
    status = _aguardar(service)
    assert status is not None and not status.valid


def test_async_chave_nova_revalida(tmp_path, monkeypatch):
    identidade = _identidade()
    storage, private_key, _chave = _preparar(
        tmp_path,
        monkeypatch,
        identidade,
        "9999-12-31T23:59:59+00:00",
    )
    service = LicenseValidationService()
    service.submit_status()
    assert _aguardar(service) is not None

    # Substitui a licença por outra válida da mesma máquina.
    nova = _license_text(private_key, storage, identidade, "9999-12-31T23:59:59+00:00")
    storage.save_license(nova)
    service.submit_status()
    status = _aguardar(service)
    assert status is not None and status.valid


def test_rapido_usa_cache_assincrono(tmp_path, monkeypatch):
    import licensing.async_validation as async_validation

    identidade = _identidade()
    _preparar(
        tmp_path,
        monkeypatch,
        identidade,
        "9999-12-31T23:59:59+00:00",
    )
    service = LicenseValidationService()
    service.submit_status()
    assert _aguardar(service) is not None

    original = async_validation._INSTANCE
    monkeypatch.setattr(async_validation, "_INSTANCE", service)
    try:
        resultado = config.obter_status_acesso_centralizado_rapido()
    finally:
        monkeypatch.setattr(async_validation, "_INSTANCE", original)

    assert resultado.get("licenca_ativa") is True
    assert resultado.get("tipo") == "PERMANENTE"


def test_contador_licenca_atualiza_assincrono(monkeypatch):
    import menu
    import licensing.async_validation as async_validation

    class FakeLabel:
        def __init__(self):
            self.kwargs = {}

        def configure(self, **kwargs):
            self.kwargs.update(kwargs)

    class FakeService:
        def __init__(self):
            self.submissoes = 0
            self.status = None

        def submit_status(self):
            self.submissoes += 1

        def get_status(self):
            if self.submissoes <= 1:
                return None
            return async_validation.LicenseSnapshot(
                valid=True,
                tipo="PERMANENTE",
                cliente="Teste",
                validade="PERMANENTE",
                mensagem="",
                checked_at=datetime.now(timezone.utc),
            )

    class FakeMenu:
        def __init__(self):
            self.lbl_contador_licenca = FakeLabel()
            self._contador_licenca_agendado = False
            self._contador_licenca_tentativas = 0
            self.agendados = []

        def winfo_exists(self):
            return True

        def after(self, ms, func, *args):
            if ms == 0:
                func(*args)
            else:
                self.agendados.append((ms, func))
            return None

    service = FakeService()
    monkeypatch.setattr(
        async_validation,
        "get_license_status_service",
        lambda: service,
    )
    fake = FakeMenu()
    fake._atualizar_contador_licenca = lambda: menu.FrmMenu._atualizar_contador_licenca(fake)
    menu.FrmMenu._atualizar_contador_licenca(fake)

    texto = fake.lbl_contador_licenca.kwargs.get("text", "")
    assert "carregando" in texto.lower() or "verificando" in texto.lower()
    assert fake._contador_licenca_agendado is False
    assert service.submissoes == 1

    fake._contador_licenca_agendado = False
    menu.FrmMenu._atualizar_contador_licenca(fake)
    assert "Permanente" in fake.lbl_contador_licenca.kwargs.get("text", "")
    assert fake.lbl_contador_licenca.kwargs.get("text_color") == "#2ecc71"
    assert fake._contador_licenca_agendado is False