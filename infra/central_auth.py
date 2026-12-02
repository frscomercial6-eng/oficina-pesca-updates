from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from jose import JWTError, jwt

from infra.identity_provisioning import (
    IdentityProvisioningService,
    ProtectedIdentity,
)


_ALGORITHM = "HS256"
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class CentralAuthenticationError(PermissionError):
    """Credenciais centrais ausentes, inválidas ou revogadas."""


@dataclass(frozen=True)
class CentralPrincipal:
    subject: str
    kind: str
    oficina_id: str
    instalacao_id: str = ""
    dispositivo_id: str = ""
    versao_sessao: int = 0
    role: str = ""


class CentralAuthentication:
    def __init__(
        self,
        identity_service: IdentityProvisioningService,
        *,
        secret: str | None = None,
        access_minutes: int = 15,
    ) -> None:
        self._identity = identity_service
        self._client = identity_service._client
        self._secret = str(
            secret if secret is not None else os.getenv("OFP_CENTRAL_JWT_SECRET", "")
        ).strip()
        if not self._secret:
            raise CentralAuthenticationError(
                "OFP_CENTRAL_JWT_SECRET não configurado no backend."
            )
        self._access_minutes = max(5, min(int(access_minutes), 60))

    def authenticate_installation(
        self,
        *,
        identificador_publico: str,
        credencial_instalacao: str,
        identificacao_tecnica: str,
        versao_sessao: int,
    ) -> dict[str, str]:
        protected = self._identity.autenticar_primeiro_dispositivo(
            identificador_publico=identificador_publico,
            credencial_instalacao=credencial_instalacao,
            identificacao_tecnica=identificacao_tecnica,
            versao_sessao=versao_sessao,
        )
        principal = CentralPrincipal(
            subject=f"instalacao:{protected.instalacao_id}",
            kind="INSTALACAO",
            oficina_id=protected.oficina_id,
            instalacao_id=protected.instalacao_id,
            dispositivo_id=protected.dispositivo_id,
            versao_sessao=protected.versao_sessao,
        )
        self._touch_installation(protected)
        return {"access_token": self._encode(principal), "token_type": "bearer"}

    def authenticate_apk_user(
        self,
        *,
        email: str,
        senha_hash_checker: Any,
        oficina_id: str | None = None,
    ) -> dict[str, Any]:
        normalized = str(email or "").strip().lower()
        if not _EMAIL_RE.fullmatch(normalized):
            raise CentralAuthenticationError("E-mail inválido.")
        user = self._first(
            "usuarios",
            email=normalized,
        )
        if (
            not user
            or user.get("ativo") is False
            or not senha_hash_checker(str(user.get("senha_hash") or ""))
        ):
            raise CentralAuthenticationError("Credenciais inválidas.")

        links = self._all(
            "oficina_usuarios",
            usuario_id=str(user.get("id") or ""),
            status="ATIVO",
        )
        if not links:
            raise CentralAuthenticationError("Usuário sem oficina vinculada.")
        selected_office = str(oficina_id or "").strip()
        if selected_office:
            link = next(
                (
                    item
                    for item in links
                    if str(item.get("oficina_id") or "") == selected_office
                ),
                None,
            )
            if link is None:
                raise CentralAuthenticationError(
                    "Usuário não pertence à oficina solicitada."
                )
        elif len(links) == 1:
            link = links[0]
        else:
            raise CentralAuthenticationError(
                "Selecione uma oficina vinculada."
            )

        principal = CentralPrincipal(
            subject=f"usuario:{user['id']}",
            kind="USUARIO_APK",
            oficina_id=str(link["oficina_id"]),
            role=str(link.get("perfil") or "OPERADOR").upper(),
        )
        return {
            "access_token": self._encode(principal),
            "token_type": "bearer",
            "oficina_id": principal.oficina_id,
        }

    def require_installation(self, token: str) -> ProtectedIdentity:
        principal = self._decode(token)
        if principal.kind != "INSTALACAO":
            raise CentralAuthenticationError("Token de instalação obrigatório.")
        installation = self._first("instalacoes", id=principal.instalacao_id)
        if not installation or str(installation.get("status") or "") != "ATIVA":
            raise CentralAuthenticationError("Instalação não ativa.")
        if str(installation.get("oficina_id") or "") != principal.oficina_id:
            raise CentralAuthenticationError("Vínculo de oficina inválido.")
        office = self._first("oficinas", id=principal.oficina_id)
        if (
            not office
            or office.get("excluido_em")
            or str(office.get("status") or "") != "ATIVA"
        ):
            raise CentralAuthenticationError("Oficina não ativa.")
        device = self._first(
            "dispositivos",
            id=principal.dispositivo_id,
            instalacao_id=principal.instalacao_id,
            status="ATIVO",
        )
        if not device:
            raise CentralAuthenticationError("Dispositivo revogado.")
        try:
            if int(device.get("versao_sessao") or 0) != principal.versao_sessao:
                raise CentralAuthenticationError("Sessão revogada.")
        except (TypeError, ValueError) as exc:
            raise CentralAuthenticationError(
                "Versão de sessão inválida."
            ) from exc
        return ProtectedIdentity(
            oficina_id=principal.oficina_id,
            instalacao_id=principal.instalacao_id,
            dispositivo_id=principal.dispositivo_id,
            versao_sessao=principal.versao_sessao,
        )

    def require_apk_user(self, token: str) -> CentralPrincipal:
        principal = self._decode(token)
        if principal.kind != "USUARIO_APK":
            raise CentralAuthenticationError("Token de usuário obrigatório.")
        user_id = principal.subject.removeprefix("usuario:")
        link = self._first(
            "oficina_usuarios",
            usuario_id=user_id,
            oficina_id=principal.oficina_id,
            status="ATIVO",
        )
        if not link:
            raise CentralAuthenticationError("Vínculo de oficina revogado.")
        principal = CentralPrincipal(
            subject=principal.subject,
            kind=principal.kind,
            oficina_id=principal.oficina_id,
            role=str(link.get("perfil") or principal.role).upper(),
        )
        return principal

    def _touch_installation(self, identity: ProtectedIdentity) -> None:
        now = datetime.now(timezone.utc).isoformat()
        try:
            (
                self._client.table("instalacoes")
                .update({"ultimo_contato_em": now})
                .eq("id", identity.instalacao_id)
                .execute()
            )
            (
                self._client.table("dispositivos")
                .update({"ultimo_acesso_em": now})
                .eq("id", identity.dispositivo_id)
                .execute()
            )
        except Exception as exc:
            raise CentralAuthenticationError(
                "Não foi possível registrar o acesso da instalação."
            ) from exc

    def _encode(self, principal: CentralPrincipal) -> str:
        now = datetime.now(timezone.utc)
        payload = {
            "sub": principal.subject,
            "kind": principal.kind,
            "oficina_id": principal.oficina_id,
            "instalacao_id": principal.instalacao_id,
            "dispositivo_id": principal.dispositivo_id,
            "versao_sessao": principal.versao_sessao,
            "role": principal.role,
            "iat": now,
            "exp": now + timedelta(minutes=self._access_minutes),
            "jti": str(uuid4()),
        }
        return jwt.encode(payload, self._secret, algorithm=_ALGORITHM)

    def _decode(self, token: str) -> CentralPrincipal:
        try:
            payload = jwt.decode(
                str(token or "").strip(),
                self._secret,
                algorithms=[_ALGORITHM],
            )
        except JWTError as exc:
            raise CentralAuthenticationError("Token central inválido.") from exc
        required = ("sub", "kind", "oficina_id")
        if any(not str(payload.get(field) or "").strip() for field in required):
            raise CentralAuthenticationError("Token central incompleto.")
        return CentralPrincipal(
            subject=str(payload.get("sub")),
            kind=str(payload.get("kind")),
            oficina_id=str(payload.get("oficina_id")),
            instalacao_id=str(payload.get("instalacao_id") or ""),
            dispositivo_id=str(payload.get("dispositivo_id") or ""),
            versao_sessao=int(payload.get("versao_sessao") or 0),
            role=str(payload.get("role") or ""),
        )

    def _first(self, table: str, **filters: Any) -> dict[str, Any] | None:
        query = self._client.table(table).select("*")
        for field, value in filters.items():
            query = query.eq(field, value)
        response = query.limit(1).execute()
        rows = list(getattr(response, "data", None) or [])
        return dict(rows[0]) if rows else None

    def _all(self, table: str, **filters: Any) -> list[dict[str, Any]]:
        query = self._client.table(table).select("*")
        for field, value in filters.items():
            query = query.eq(field, value)
        response = query.execute()
        return [dict(row) for row in (getattr(response, "data", None) or [])]
