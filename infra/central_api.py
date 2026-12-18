from __future__ import annotations

import base64
import hmac
import hashlib
import json
import os
import re
import threading
import time
from collections import defaultdict, deque
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from passlib.context import CryptContext
from pydantic import BaseModel, Field

from infra.central_auth import (
    CentralAuthentication,
    CentralAuthenticationError,
)
from infra.central_queue_service import CentralQueueConflict, CentralQueueService
from infra.identity_provisioning import (
    IdentityProvisioningError,
    get_identity_provisioning_service,
)
from infra.central_oauth import (
    GerenciadorOAuth,
    OAuthConfigurationError,
    OAuthError,
    OAuthProviderError,
    PROVIDERS_VALIDOS,
)
from infra.supabase_client import get_supabase_admin_client_cached


router = APIRouter(prefix="/v1/central", tags=["FRS Central"])
bearer = HTTPBearer(auto_error=False)
password_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
_RATE_WINDOWS: dict[str, deque[float]] = defaultdict(deque)
_RATE_WINDOWS_LOCK = threading.Lock()
_RATE_WINDOW_SECONDS = 60.0
_RATE_MAX_REQUESTS = 60
_RATE_DISTRIBUTED_ENABLED = os.getenv("OFP_CENTRAL_RATE_LIMIT_DISTRIBUTED", "").strip().lower() in {"1", "true", "yes", "on"}


class RateLimiter:
    """Rate limiter com suporte a múltiplas instâncias.

    Usa o Supabase como backend distribuído quando
    ``OFP_CENTRAL_RATE_LIMIT_DISTRIBUTED=1`` e as credenciais estão
    configuradas. Caso contrário, recorre ao controle em memória local do
    processo (fallback seguro para implantação com uma única instância).
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()

    def _now(self) -> float:
        return time.monotonic()

    def _cleanup_local(self, key: str, window: deque[float], now: float) -> None:
        while window and now - window[0] > _RATE_WINDOW_SECONDS:
            window.popleft()

    def _local_check(self, key: str) -> bool:
        now = self._now()
        max_requests = int(globals().get("_RATE_MAX_REQUESTS", _RATE_MAX_REQUESTS))
        with self._lock:
            window = _RATE_WINDOWS[key]
            self._cleanup_local(key, window, now)
            if len(window) >= max_requests:
                return False
            window.append(now)
            return True

    def _supabase_check(self, key: str) -> bool | None:
        """Retorna True (permitido), False (bloqueado) ou None (indisponível).

        A verificação é feita por função RPC no Supabase (``frs_rate_limit_check``)
        que insere o carimbo e conta a janela deslizante de forma atômica,
        evitando condições de corrida entre múltiplas instâncias.
        """
        if not _RATE_DISTRIBUTED_ENABLED:
            return None
        try:
            client = get_supabase_admin_client_cached()
            response = client.rpc(
                "frs_rate_limit_check",
                {
                    "p_key": key,
                    "p_window_seconds": int(_RATE_WINDOW_SECONDS),
                    "p_max_requests": int(_RATE_MAX_REQUESTS),
                },
            ).execute()
            data = getattr(response, "data", None)
            if isinstance(data, list):
                return bool(data[0]) if data else None
            if isinstance(data, bool):
                return data
            if data is not None:
                return bool(data)
            return None
        except Exception:
            return None

    def check(self, key: str) -> bool:
        """Retorna True se a requisição está dentro do limite, False caso contrário."""
        resultado = self._supabase_check(key)
        if resultado is not None:
            return resultado
        return self._local_check(key)


_rate_limiter = RateLimiter()


# Tabela Supabase necessária para rate limiting distribuído (apenas quando
# OFP_CENTRAL_RATE_LIMIT_DISTRIBUTED=1). Criar manualmente no projeto Supabase:
#   create table public.central_rate_limits (
#     id uuid primary key default gen_random_uuid(),
#     key text not null,
#     created_at timestamptz not null default now()
#   );
#   create index central_rate_limits_key_created_idx
#     on public.central_rate_limits (key, created_at);
#   alter table public.central_rate_limits enable row level security;
#   grant select, insert on public.central_rate_limits to service_role;
# Não é uma migração do repositório: aplicar apenas no projeto Supabase remoto
# com as credenciais do backend.

class InstallationLoginIn(BaseModel):
    identificador_publico: str
    credencial_instalacao: str
    identificacao_tecnica: str
    versao_sessao: int = Field(ge=1)


class ApkLoginIn(BaseModel):
    email: str
    senha: str
    oficina_id: str | None = None


class OficinaIn(BaseModel):
    nome: str
    documento: str | None = None
    email: str | None = None
    fuso_horario: str = "America/Sao_Paulo"


class InstalacaoIn(BaseModel):
    oficina_id: str
    identificador_publico: str | None = None
    apelido: str | None = None


class UsuarioOficinaIn(BaseModel):
    usuario_id: str
    perfil: str


class RevogarIn(BaseModel):
    motivo: str = Field(default="", max_length=500)


class ApkClienteIn(BaseModel):
    nome: str = Field(min_length=1, max_length=200)
    telefone: str = Field(default="", max_length=40)
    endereco: str = Field(default="", max_length=500)


class ApkEquipamentoIn(BaseModel):
    equipamento: str = Field(min_length=1, max_length=200)
    defeito: str = Field(min_length=1, max_length=500)
    itens: list[list[Any]] = Field(default_factory=list, max_length=50)
    opcional: float = 0
    frete: float = 0
    desconto: float = 0
    prazo: str = Field(default="7 dias úteis", max_length=80)
    obs: str = Field(default="", max_length=1000)


class ApkRequestPayloadIn(BaseModel):
    cliente: ApkClienteIn
    equipamentos: list[ApkEquipamentoIn] = Field(min_length=1, max_length=10)


class ApkRequestIn(BaseModel):
    payload: ApkRequestPayloadIn


class ApkAckIn(BaseModel):
    os_id: int = Field(gt=0)
    claim_id: str
    fencing_version: int = Field(ge=1)


class LogisticaAckIn(BaseModel):
    claim_id: str
    fencing_version: int = Field(ge=1)


class WebhookEventIn(BaseModel):
    oficina_id: str
    provider: str
    provider_event_id: str
    provider_operation_id: str | None = None
    tipo: str
    payload: dict[str, Any]


class OfficeEmailIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)


def _bearer_token(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
) -> str:
    if credentials is None or not str(credentials.credentials or "").strip():
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Token ausente.")
    return str(credentials.credentials).strip()


def _rate_limit(client_key: str, x_forwarded_for: str = Header(default="")) -> None:
    source = str(x_forwarded_for or "").split(",")[0].strip() or client_key
    if not _rate_limiter.check(source):
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Limite de requisições excedido.",
        )


def _auth() -> CentralAuthentication:
    try:
        return CentralAuthentication(get_identity_provisioning_service())
    except Exception as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Backend central não configurado.",
        ) from exc


def _queues() -> CentralQueueService:
    try:
        return CentralQueueService(get_supabase_admin_client_cached())
    except Exception as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Supabase administrativo indisponível.",
        ) from exc


def _require_admin_key(x_frs_admin_key: str = Header(default="")) -> str:
    expected = os.getenv("OFP_CENTRAL_ADMIN_API_KEY", "").strip()
    supplied = str(x_frs_admin_key or "").strip()
    if not expected or not supplied or not hmac.compare_digest(expected, supplied):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Administrador central inválido.")
    _rate_limit("admin")
    return "backend-admin"


def _map_error(exc: Exception) -> HTTPException:
    if isinstance(exc, CentralAuthenticationError):
        return HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc))
    if isinstance(exc, (IdentityProvisioningError, CentralQueueConflict, ValueError)):
        return HTTPException(status.HTTP_409_CONFLICT, str(exc))
    return HTTPException(
        status.HTTP_503_SERVICE_UNAVAILABLE,
        "Operação central temporariamente indisponível.",
    )


@router.post("/auth/instalacao")
def autenticar_instalacao(body: InstallationLoginIn) -> dict[str, str]:
    _rate_limit(f"installation:{body.identificador_publico}")
    try:
        return _auth().authenticate_installation(**body.model_dump())
    except Exception as exc:
        raise _map_error(exc) from exc


@router.post("/auth/apk")
def autenticar_apk(body: ApkLoginIn) -> dict[str, Any]:
    _rate_limit(f"apk:{body.email.strip().lower()}")
    def check_hash(stored_hash: str):
        if not stored_hash:
            return False
        try:
            return password_context.verify(body.senha, stored_hash)
        except Exception:
            return False

    try:
        return _auth().authenticate_apk_user(
            email=body.email,
            senha_hash_checker=check_hash,
            oficina_id=body.oficina_id,
        )
    except Exception as exc:
        raise _map_error(exc) from exc


@router.post("/admin/oficinas")
def criar_oficina(
    body: OficinaIn,
    actor: str = Depends(_require_admin_key),
) -> dict[str, Any]:
    try:
        service = get_identity_provisioning_service()
        return service.provisionar_oficina(**body.model_dump(), actor=actor)
    except Exception as exc:
        raise _map_error(exc) from exc


@router.post("/admin/instalacoes")
def criar_instalacao(
    body: InstalacaoIn,
    actor: str = Depends(_require_admin_key),
) -> dict[str, Any]:
    try:
        service = get_identity_provisioning_service()
        result = service.emitir_credencial_instalacao(
            **body.model_dump(),
            actor=actor,
        )
        return result
    except Exception as exc:
        raise _map_error(exc) from exc


@router.post("/admin/oficinas/{oficina_id}/usuarios")
def vincular_usuario(
    oficina_id: str,
    body: UsuarioOficinaIn,
    actor: str = Depends(_require_admin_key),
) -> dict[str, Any]:
    try:
        service = get_identity_provisioning_service()
        return service.vincular_usuario_oficina(
            oficina_id=oficina_id,
            **body.model_dump(),
            actor=actor,
        )
    except Exception as exc:
        raise _map_error(exc) from exc


@router.post("/admin/oficinas/{oficina_id}/usuarios/{usuario_id}/revogar")
def revogar_usuario(
    oficina_id: str,
    usuario_id: str,
    body: RevogarIn,
    actor: str = Depends(_require_admin_key),
) -> dict[str, Any]:
    try:
        return get_identity_provisioning_service().revogar_usuario_oficina(
            oficina_id=oficina_id,
            usuario_id=usuario_id,
            motivo=body.motivo,
            actor=actor,
        )
    except Exception as exc:
        raise _map_error(exc) from exc


@router.post("/admin/dispositivos/{dispositivo_id}/revogar")
def revogar_dispositivo(
    dispositivo_id: str,
    body: RevogarIn,
    actor: str = Depends(_require_admin_key),
) -> dict[str, Any]:
    try:
        return get_identity_provisioning_service().revogar_dispositivo(
            dispositivo_id=dispositivo_id,
            motivo=body.motivo,
            actor=actor,
        )
    except Exception as exc:
        raise _map_error(exc) from exc


@router.post("/admin/instalacoes/{instalacao_id}/revogar")
def revogar_instalacao(
    instalacao_id: str,
    body: RevogarIn,
    actor: str = Depends(_require_admin_key),
) -> dict[str, Any]:
    try:
        return get_identity_provisioning_service().revogar_instalacao(
            instalacao_id=instalacao_id,
            motivo=body.motivo,
            actor=actor,
        )
    except Exception as exc:
        raise _map_error(exc) from exc


@router.post("/apk/solicitacoes", status_code=status.HTTP_202_ACCEPTED)
def criar_solicitacao_apk(
    body: ApkRequestIn,
    idempotency_key: str = Header(alias="Idempotency-Key", min_length=16),
    token: str = Depends(_bearer_token),
) -> dict[str, Any]:
    try:
        principal = _auth().require_apk_user(token)
        usuario_id = principal.subject.removeprefix("usuario:")
        return _queues().enqueue_apk_request(
            oficina_id=principal.oficina_id,
            usuario_id=usuario_id,
            idempotency_key=idempotency_key,
            payload=body.payload.model_dump(),
        )
    except Exception as exc:
        raise _map_error(exc) from exc


@router.get("/apk/solicitacoes")
def listar_solicitacoes_apk(
    token: str = Depends(_bearer_token),
) -> list[dict[str, Any]]:
    try:
        principal = _auth().require_apk_user(token)
        usuario_id = principal.subject.removeprefix("usuario:")
        return _queues().list_apk_requests(
            oficina_id=principal.oficina_id,
            usuario_id=usuario_id,
        )
    except Exception as exc:
        raise _map_error(exc) from exc


@router.post("/desktop/solicitacoes/claim")
def claim_solicitacao(
    token: str = Depends(_bearer_token),
) -> dict[str, Any]:
    try:
        identity = _auth().require_installation(token)
        row = _queues().claim_apk_request(
            oficina_id=identity.oficina_id,
            instalacao_id=identity.instalacao_id,
        )
        return {"item": row}
    except Exception as exc:
        raise _map_error(exc) from exc


@router.post("/desktop/oficina/email")
def sincronizar_email_oficina(
    body: OfficeEmailIn,
    token: str = Depends(_bearer_token),
) -> dict[str, Any]:
    try:
        identity = _auth().require_installation(token)
        raw_email = str(body.email or "").strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", raw_email):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "E-mail inválido.")
        client = get_supabase_admin_client_cached()
        current = (
            client.table("oficinas")
            .select("id,email,status,excluido_em")
            .eq("id", identity.oficina_id)
            .limit(1)
            .execute()
        )
        rows = list(getattr(current, "data", None) or [])
        if (
            not rows
            or rows[0].get("excluido_em")
            or str(rows[0].get("status") or "") != "ATIVA"
        ):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Oficina não está ativa.",
            )
        email = raw_email
        if str(rows[0].get("email") or "").strip().lower() != email:
            updated = (
                client.table("oficinas")
                .update({"email": email})
                .eq("id", identity.oficina_id)
                .execute()
            )
            updated_rows = list(getattr(updated, "data", None) or [])
            if not updated_rows:
                raise HTTPException(
                    status.HTTP_503_SERVICE_UNAVAILABLE,
                    "Não foi possível atualizar o e-mail central.",
                )
        client.table("auditoria_central").insert(
            {
                "oficina_id": identity.oficina_id,
                "instalacao_id": identity.instalacao_id,
                "dispositivo_id": identity.dispositivo_id,
                "actor": f"instalacao:{identity.instalacao_id}",
                "acao": "email_oficina_sincronizado",
                "entidade": "oficinas",
                "entidade_id": identity.oficina_id,
                "detalhe": {},
            }
        ).execute()
        return {
            "ok": True,
            "oficina_id": identity.oficina_id,
            "instalacao_id": identity.instalacao_id,
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise _map_error(exc) from exc


@router.post("/desktop/solicitacoes/{solicitacao_id}/ack")
def ack_solicitacao(
    solicitacao_id: str,
    body: ApkAckIn,
    token: str = Depends(_bearer_token),
) -> dict[str, Any]:
    try:
        identity = _auth().require_installation(token)
        return _queues().ack_apk_request(
            request_id=solicitacao_id,
            oficina_id=identity.oficina_id,
            instalacao_id=identity.instalacao_id,
            **body.model_dump(),
        )
    except Exception as exc:
        raise _map_error(exc) from exc


@router.post("/desktop/logistica/claim")
def claim_logistica(
    token: str = Depends(_bearer_token),
) -> dict[str, Any]:
    try:
        identity = _auth().require_installation(token)
        row = _queues().claim_logistics_event(
            oficina_id=identity.oficina_id,
            instalacao_id=identity.instalacao_id,
        )
        return {"item": row}
    except Exception as exc:
        raise _map_error(exc) from exc


@router.post("/desktop/logistica/{evento_id}/ack")
def ack_logistica(
    evento_id: str,
    body: LogisticaAckIn,
    token: str = Depends(_bearer_token),
) -> dict[str, Any]:
    try:
        identity = _auth().require_installation(token)
        return _queues().ack_logistics_event(
            event_id=evento_id,
            oficina_id=identity.oficina_id,
            instalacao_id=identity.instalacao_id,
            **body.model_dump(),
        )
    except Exception as exc:
        raise _map_error(exc) from exc


class OAuthAutorizarOut(BaseModel):
    authorization_url: str
    provider: str
    oficina_id: str


@router.get("/oauth/{provider}/autorizar", response_model=OAuthAutorizarOut)
def autorizar_oauth(
    provider: str,
    oficina_id: str = "",
    token: str = Depends(_bearer_token),
) -> OAuthAutorizarOut:
    try:
        identity = _auth().require_installation(token)
    except Exception as exc:
        raise _map_error(exc) from exc
    oficina_da_identidade = str(identity.oficina_id or "").strip()
    if oficina_id and str(oficina_id) != oficina_da_identidade:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Oficina do token nao confere com a solicitada.",
        )
    if provider not in PROVIDERS_VALIDOS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Provedor nao suportado.")
    try:
        url = GerenciadorOAuth().gerar_url_autorizacao(oficina_da_identidade, provider)
    except OAuthConfigurationError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            str(exc),
        ) from exc
    except OAuthProviderError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Provedor OAuth indisponível.",
        ) from exc
    except OAuthError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Nao foi possível gerar a URL de autorizacao.",
        ) from exc
    return OAuthAutorizarOut(
        authorization_url=url,
        provider=provider,
        oficina_id=oficina_da_identidade,
    )


@router.get("/oauth/conexoes")
def listar_conexoes_oauth(
    token: str = Depends(_bearer_token),
    ambiente: str | None = None,
) -> dict[str, Any]:
    """Conexoes OAuth da oficina do bearer (sem tokens ou credenciais).

    Quando ``ambiente`` é informado, filtra apenas conexões daquele
    ambiente (útil para verificar Sandbox e Produção separadamente).
    """
    try:
        identity = _auth().require_installation(token)
    except Exception as exc:
        raise _map_error(exc) from exc
    oficina_da_identidade = str(identity.oficina_id or "").strip()
    try:
        linhas = GerenciadorOAuth().listar_conexoes(
            oficina_da_identidade, ambiente=ambiente
        ) or []
    except Exception as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Nao foi possível listar as conexoes OAuth.",
        ) from exc
    seguras = []
    for linha in linhas:
        if not isinstance(linha, dict):
            continue
        seguras.append(
            {
                "provider": str(linha.get("provider") or ""),
                "ambiente": str(linha.get("ambiente") or ""),
                "status": str(linha.get("status") or ""),
                "expires_at": linha.get("expires_at"),
                "sem_expiracao": bool(linha.get("sem_expiracao")),
                "updated_at": linha.get("updated_at"),
            }
        )
    return {"oficina_id": oficina_da_identidade, "conexoes": seguras}


@router.get("/oauth/{provider}/token")
def obter_token_oauth(
    provider: str,
    token: str = Depends(_bearer_token),
) -> dict[str, Any]:
    """Access token válido da oficina do bearer (OAuth; renovado se preciso).

    Para Melhor Envio, ``obter_token_acesso`` renova via refresh_token;
    sem refresh válido retorna 404 e o desktop deve pedir nova autorização.
    SuperFrete não expira e não usa refresh.
    """
    try:
        identity = _auth().require_installation(token)
    except Exception as exc:
        raise _map_error(exc) from exc
    if provider not in PROVIDERS_VALIDOS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Provedor nao suportado.")
    oficina_da_identidade = str(identity.oficina_id or "").strip()
    try:
        access_token = GerenciadorOAuth().obter_token_acesso(
            oficina_da_identidade, provider
        )
    except OAuthError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Nao foi possível obter o token de acesso.",
        ) from exc
    if not access_token:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Nao conectado.")
    return {"provider": provider, "access_token": access_token}


@router.get("/oauth/{provider}/callback")
def callback_oauth(
    provider: str,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    error_description: str | None = None,
) -> dict[str, Any]:
    if provider not in PROVIDERS_VALIDOS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Provedor nao suportado.")
    if error:
        return {
            "status": "erro",
            "error": error,
            "error_description": error_description or "",
            "provider": provider,
        }
    if not code and not state:
        return {
            "status": "disponivel",
            "provider": provider,
        }
    if not code or not state:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Codigo ou estado ausente na resposta do provedor.",
        )
    try:
        token = GerenciadorOAuth().trocar_codigo_por_token(provider, code, state)
    except OAuthConfigurationError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            str(exc),
        ) from exc
    except OAuthProviderError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            f"Provedor OAuth indisponível: status={getattr(exc, 'status_code', None)} body={getattr(exc, 'body', '')}",
        ) from exc
    except OAuthError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    except Exception as exc:
        import traceback
        print(f"OAUTH_CALLBACK_EXCEPTION provider={provider} exc_type={type(exc).__name__}", flush=True)
        traceback.print_exc()
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Falha ao processar callback OAuth.",
        ) from exc
    return {
        "status": "ok",
        "provider": provider,
        "access_token_obtido": bool(token.access_token),
        "refresh_token_obtido": bool(token.refresh_token),
        "expires_at": token.expires_at.isoformat() if token.expires_at else None,
        "scope": token.scope,
    }


def _revogar_oauth_pela_identidade(provider: str, oficina_id: str) -> dict[str, Any]:
    if provider not in PROVIDERS_VALIDOS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Provedor nao suportado.")
    try:
        revogado = GerenciadorOAuth().revogar_tokens(oficina_id, provider)
    except Exception as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Nao foi possível revogar os tokens OAuth.",
        ) from exc
    return {
        "status": "revogado" if revogado else "nao_encontrado",
        "provider": provider,
        "oficina_id": oficina_id,
    }


@router.delete("/oauth/{provider}")
def revogar_oauth_da_identidade(
    provider: str,
    token: str = Depends(_bearer_token),
) -> dict[str, Any]:
    """Revoga a conexao do provedor para a oficina do bearer autenticado."""
    try:
        identity = _auth().require_installation(token)
    except Exception as exc:
        raise _map_error(exc) from exc
    return _revogar_oauth_pela_identidade(
        provider, str(identity.oficina_id or "").strip()
    )


@router.delete("/oauth/{provider}/{oficina_id}")
def revogar_oauth(
    provider: str,
    oficina_id: str,
    token: str = Depends(_bearer_token),
) -> dict[str, Any]:
    try:
        identity = _auth().require_installation(token)
    except Exception as exc:
        raise _map_error(exc) from exc
    if str(identity.oficina_id) != oficina_id:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Oficina do token nao confere com a solicitada.",
        )
    return _revogar_oauth_pela_identidade(provider, oficina_id)


@router.post("/webhooks/logistica")
def receber_evento_logistico(
    body: WebhookEventIn,
    x_frs_webhook_secret: str = Header(default=""),
) -> dict[str, Any]:
    _rate_limit(f"webhook:{body.provider}:{body.provider_event_id}")
    expected = os.getenv("OFP_CENTRAL_LOGISTICA_WEBHOOK_SECRET", "").strip()
    supplied = str(x_frs_webhook_secret or "").strip()
    if not expected or not hmac.compare_digest(expected, supplied):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Webhook não autorizado.")
    try:
        return _queues().enqueue_logistics_event(
            oficina_id=body.oficina_id,
            provider=body.provider,
            provider_event_id=body.provider_event_id,
            provider_operation_id=body.provider_operation_id,
            event_type=body.tipo,
            payload=body.payload,
        )
    except Exception as exc:
        raise _map_error(exc) from exc


def _decode_provider_payload(raw: bytes) -> dict[str, Any]:
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Payload de webhook inválido.",
        ) from exc
    if not isinstance(payload, dict):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Payload de webhook deve ser um objeto.",
        )
    return payload


def _verify_webhook_signature(
    raw: bytes,
    received: str,
    secret: str,
    *,
    encoding: str,
) -> None:
    if not secret or not received:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Webhook não configurado ou assinatura ausente.",
        )
    digest = hmac.new(
        secret.encode("utf-8"),
        raw,
        hashlib.sha256,
    ).digest()
    expected = (
        base64.b64encode(digest).decode("ascii")
        if encoding == "base64"
        else digest.hex()
    )
    if not hmac.compare_digest(expected, received.strip()):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Assinatura de webhook inválida.",
        )


@router.post("/webhooks/melhor-envio/{oficina_id}")
async def receber_webhook_melhor_envio(
    oficina_id: str,
    request: Request,
    x_me_signature: str = Header(default=""),
) -> dict[str, Any]:
    raw = await request.body()
    _rate_limit(f"melhor-envio:{oficina_id}")
    _verify_webhook_signature(
        raw,
        x_me_signature,
        os.getenv("OFP_MELHOR_ENVIO_WEBHOOK_SECRET", "").strip(),
        encoding="base64",
    )
    payload = _decode_provider_payload(raw)
    data = payload.get("data")
    if not isinstance(data, dict):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Webhook Melhor Envio sem data.",
        )
    event = str(payload.get("event") or "").strip()
    order_id = str(data.get("id") or "").strip()
    if not event or not order_id:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Evento Melhor Envio incompleto.",
        )
    try:
        return _queues().enqueue_logistics_event(
            oficina_id=oficina_id,
            provider="melhor_envio",
            provider_event_id=f"{event}:{order_id}",
            provider_operation_id=order_id,
            event_type=event,
            payload={"event": event, "data": data},
        )
    except Exception as exc:
        raise _map_error(exc) from exc


@router.post("/webhooks/superfrete/{oficina_id}")
async def receber_webhook_superfrete(
    oficina_id: str,
    request: Request,
    x_me_signature: str = Header(default=""),
) -> dict[str, Any]:
    raw = await request.body()
    _rate_limit(f"superfrete:{oficina_id}")
    _verify_webhook_signature(
        raw,
        x_me_signature,
        os.getenv("OFP_SUPERFRETE_WEBHOOK_SECRET", "").strip(),
        encoding="hex",
    )
    payload = _decode_provider_payload(raw)
    data = payload.get("data")
    if not isinstance(data, dict):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Webhook SuperFrete sem data.",
        )
    event = str(payload.get("event") or "").strip()
    order_id = str(data.get("id") or "").strip()
    if not event or not order_id:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Evento SuperFrete incompleto.",
        )
    try:
        return _queues().enqueue_logistics_event(
            oficina_id=oficina_id,
            provider="superfrete",
            provider_event_id=f"{event}:{order_id}",
            provider_operation_id=order_id,
            event_type=event,
            payload={"event": event, "data": data},
        )
    except Exception as exc:
        raise _map_error(exc) from exc
