from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any


class CentralClientError(RuntimeError):
    def __init__(self, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable


class CentralClient:
    def __init__(self, base_url: str, token: str = "") -> None:
        self.base_url = str(base_url or "").strip().rstrip("/")
        self.token = str(token or "").strip()
        if not self.base_url:
            raise CentralClientError("URL do backend central não configurada.")

    @classmethod
    def from_environment(cls) -> "CentralClient":
        from config import obter_configuracao_central_desktop

        return cls(obter_configuracao_central_desktop().get("base_url", ""))

    def authenticate_installation(self) -> str:
        from config import obter_configuracao_central_desktop

        config = obter_configuracao_central_desktop()
        response = self._request(
            "POST",
            "/v1/central/auth/instalacao",
            {
                "identificador_publico": config.get(
                    "installation_public_id", ""
                ),
                "credencial_instalacao": config.get(
                    "installation_credential", ""
                ),
                "identificacao_tecnica": config.get(
                    "device_fingerprint", ""
                ),
                "versao_sessao": int(config.get("session_version", 1)),
            },
            authenticated=False,
        )
        self.token = str(response.get("access_token") or "").strip()
        if not self.token:
            raise CentralClientError(
                "Backend não devolveu token de instalação."
            )
        return self.token

    def claim_apk_request(self) -> dict[str, Any] | None:
        response = self._request(
            "POST",
            "/v1/central/desktop/solicitacoes/claim",
        )
        item = response.get("item")
        return dict(item) if isinstance(item, dict) else None

    def synchronize_office_email(self, email: str) -> dict[str, Any]:
        return self._request(
            "POST",
            "/v1/central/desktop/oficina/email",
            {"email": str(email or "").strip().lower()},
        )

    def ack_apk_request(
        self,
        request_id: str,
        *,
        os_id: int,
        claim_id: str,
        fencing_version: int,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/v1/central/desktop/solicitacoes/{request_id}/ack",
            {
                "os_id": int(os_id),
                "claim_id": claim_id,
                "fencing_version": int(fencing_version),
            },
        )

    def claim_logistics_event(self) -> dict[str, Any] | None:
        response = self._request(
            "POST",
            "/v1/central/desktop/logistica/claim",
        )
        item = response.get("item")
        return dict(item) if isinstance(item, dict) else None

    def ack_logistics_event(
        self,
        event_id: str,
        *,
        claim_id: str,
        fencing_version: int,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/v1/central/desktop/logistica/{event_id}/ack",
            {
                "claim_id": claim_id,
                "fencing_version": int(fencing_version),
            },
        )

    def oauth_autorizar(self, provider: str) -> dict[str, Any]:
        """URL de autorizacao OAuth gerada na Central para esta instalacao."""
        response = self._request(
            "GET", f"/v1/central/oauth/{provider}/autorizar"
        )
        if not str(response.get("authorization_url") or "").strip():
            raise CentralClientError(
                "Central não devolveu a URL de autorização OAuth."
            )
        return response

    def oauth_conexoes(self) -> list[dict[str, Any]]:
        """Conexoes OAuth da oficina autenticada (sem tokens)."""
        response = self._request("GET", "/v1/central/oauth/conexoes")
        linhas = response.get("conexoes")
        if not isinstance(linhas, list):
            return []
        return [dict(linha) for linha in linhas if isinstance(linha, dict)]

    def oauth_token_acesso(self, provider: str) -> str:
        """Access token OAuth válido da oficina (renovado na Central se preciso)."""
        response = self._request(
            "GET", f"/v1/central/oauth/{provider}/token"
        )
        return str(response.get("access_token") or "").strip()

    def oauth_revogar(self, provider: str) -> dict[str, Any]:
        """Revoga a conexao do provedor para a oficina autenticada."""
        return self._request("DELETE", f"/v1/central/oauth/{provider}")

    def _request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        authenticated: bool = True,
    ) -> dict[str, Any]:
        for attempt in range(2):
            if authenticated and not self.token:
                self.authenticate_installation()
            data = None
            headers = {"Accept": "application/json"}
            if body is not None:
                data = json.dumps(body, ensure_ascii=False).encode("utf-8")
                headers["Content-Type"] = "application/json"
            if authenticated:
                headers["Authorization"] = f"Bearer {self.token}"
            request = urllib.request.Request(
                f"{self.base_url}{path}",
                data=data,
                method=method,
                headers=headers,
            )
            try:
                with urllib.request.urlopen(request, timeout=20) as response:
                    raw = response.read().decode("utf-8")
                break
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="replace")
                if authenticated and exc.code == 401 and attempt == 0:
                    self.token = ""
                    continue
                raise CentralClientError(
                    f"Backend central respondeu HTTP {exc.code}: {detail[:500]}",
                    retryable=exc.code >= 500 or exc.code in {408, 429},
                ) from exc
            except Exception as exc:
                raise CentralClientError("Backend central indisponível.") from exc
        try:
            parsed = json.loads(raw) if raw else {}
        except json.JSONDecodeError as exc:
            raise CentralClientError("Resposta central inválida.") from exc
        if not isinstance(parsed, dict):
            raise CentralClientError("Resposta central deve ser um objeto.")
        return parsed
