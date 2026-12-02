import base64
import hashlib
import hmac

import pytest
from fastapi import HTTPException

from infra.central_api import _require_admin_key, _verify_webhook_signature, router


def test_published_router_contains_minimum_central_contract():
    paths = {route.path for route in router.routes}
    expected = {
        "/v1/central/auth/instalacao",
        "/v1/central/auth/apk",
        "/v1/central/admin/oficinas",
        "/v1/central/admin/instalacoes",
        "/v1/central/apk/solicitacoes",
        "/v1/central/desktop/solicitacoes/claim",
        "/v1/central/desktop/oficina/email",
        "/v1/central/desktop/solicitacoes/{solicitacao_id}/ack",
        "/v1/central/desktop/logistica/claim",
        "/v1/central/desktop/logistica/{evento_id}/ack",
        "/v1/central/webhooks/logistica",
        "/v1/central/webhooks/melhor-envio/{oficina_id}",
        "/v1/central/webhooks/superfrete/{oficina_id}",
    }
    assert expected.issubset(paths)


def test_legacy_license_routes_are_not_redefined_by_central_router():
    paths = {route.path for route in router.routes}
    assert "/api/licencas/status-email" not in paths
    assert "/licencas/status-email" not in paths


def test_final_servidor_app_exposes_legacy_and_central_routes():
    import servidor

    paths = servidor.app.openapi()["paths"]
    assert "/api/health" in paths
    assert "/api/licencas/status-email" in paths
    assert "/api/licencas/gerar/oficina" in paths
    assert "/v1/central/auth/instalacao" in paths


def test_bootstrap_admin_requires_backend_only_secret(monkeypatch):
    monkeypatch.delenv("OFP_CENTRAL_ADMIN_API_KEY", raising=False)
    with pytest.raises(HTTPException) as error:
        _require_admin_key("qualquer")
    assert error.value.status_code == 403

    monkeypatch.setenv("OFP_CENTRAL_ADMIN_API_KEY", "segredo-backend")
    with pytest.raises(HTTPException):
        _require_admin_key("segredo-incorreto")
    assert _require_admin_key("segredo-backend") == "backend-admin"


def test_bootstrap_admin_is_rate_limited(monkeypatch):
    import infra.central_api as central_api

    monkeypatch.setenv("OFP_CENTRAL_ADMIN_API_KEY", "segredo-backend")
    monkeypatch.setattr(central_api, "_RATE_MAX_REQUESTS", 1)
    central_api._RATE_WINDOWS.clear()
    assert central_api._require_admin_key("segredo-backend") == "backend-admin"
    with pytest.raises(HTTPException) as error:
        central_api._require_admin_key("segredo-backend")
    assert error.value.status_code == 429
    central_api._RATE_WINDOWS.clear()


@pytest.mark.parametrize(
    ("encoding", "encode"),
    [
        ("base64", lambda digest: base64.b64encode(digest).decode("ascii")),
        ("hex", lambda digest: digest.hex()),
    ],
)
def test_provider_webhook_signature_uses_exact_raw_body(encoding, encode):
    raw = b'{"event":"order.posted","data":{"id":"123"}}\n'
    secret = "segredo-do-provedor"
    signature = encode(hmac.new(secret.encode(), raw, hashlib.sha256).digest())

    _verify_webhook_signature(
        raw,
        signature,
        secret,
        encoding=encoding,
    )


def test_provider_webhook_rejects_tampered_body():
    raw = b'{"event":"order.posted"}'
    secret = "segredo-do-provedor"
    signature = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()

    with pytest.raises(HTTPException) as error:
        _verify_webhook_signature(
            raw.replace(b"posted", b"delivered"),
            signature,
            secret,
            encoding="hex",
        )
    assert error.value.status_code == 403
