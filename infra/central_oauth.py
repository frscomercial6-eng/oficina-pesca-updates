# -*- coding: utf-8 -*-
"""Gerenciador OAuth multi-oficina para Melhor Envio e SuperFrete.

Armazena access_token e refresh_token criptografados por oficina no Supabase,
suportando renovacao automática de tokens expirados (Melhor Envio).
SuperFrete nao utiliza refresh_token e seus tokens nao expiram.
"""

from __future__ import annotations

import base64
import hashlib
import os
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode

from cryptography.fernet import Fernet, InvalidToken

from infra.supabase_client import get_supabase_admin_client_cached

PROVIDERS_VALIDOS = ("melhor_envio", "superfrete")


def _hash_state(valor: str | None) -> str:
    """Retorna SHA-256 do estado para rastreamento sem expor o valor."""
    if not valor:
        return "vazio"
    return hashlib.sha256(str(valor).encode("utf-8")).hexdigest()[:16]

_MELHOR_ENVIO_SCOPES = (
    "shipping-calculate",
    "shipping-checkout",
    "shipping-generate",
    "shipping-print",
    "shipping-tracking",
)

_DEFAULT_AMBIENTES_OAUTH = {
    "melhor_envio": {
        "sandbox": {
            "authorize": "https://sandbox.melhorenvio.com.br/oauth/authorize",
            "token": "https://sandbox.melhorenvio.com.br/oauth/token",
        },
        "producao": {
            "authorize": "https://melhorenvio.com.br/oauth/authorize",
            "token": "https://melhorenvio.com.br/oauth/token",
        },
    },
    "superfrete": {
        "sandbox": {
            "authorize": "https://sandbox.superfrete.com/#/auth/authorize",
            "token": "https://sandbox.superfrete.com/api/v0/oauth/token",
        },
        "producao": {
            "authorize": "https://web.superfrete.com/#/auth/authorize",
            "token": "https://api.superfrete.com/api/v0/oauth/token",
        },
    },
}


class OAuthError(RuntimeError):
    """Erro na gerenciacao de conexoes OAuth."""


class OAuthConfigurationError(OAuthError):
    """Configuracao OAuth ausente ou incompativel."""


class OAuthProviderError(OAuthError):
    """Provedor OAuth indisponivel ou resposta externa invalida."""


def _decodificar_base64_urlsafe_strito(valor: str) -> bytes:
    """Decodifica string base64 url-safe com validacao estrita do alfabeto.

    Rejeita caracteres fora do alfabeto URL-safe (A-Z, a-z, 0-9, -, _)
    e padding invalido.
    """
    urlsafe_alfabeto = set(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_="
    )
    if not valor or any(c not in urlsafe_alfabeto for c in valor):
        raise ValueError("Caractere fora do alfabeto base64 url-safe.")
    padding_needed = (4 - len(valor) % 4) % 4
    valor_com_padding = valor + "=" * padding_needed
    return base64.b64decode(valor_com_padding, altchars=b"-_", validate=True)


def _obter_chave_criptografia() -> bytes:
    """Retorna a chave Fernet configurada.

    Aceita os seguintes formatos da variavel OFP_CENTRAL_OAUTH_ENCRYPTION_KEY:
    - String base64 url-safe valida de 32 bytes (formato nativo do Fernet).
    - String hexadecimal de 64 caracteres (32 bytes brutos).
    - String base64 url-safe duplamente codificada (uma camada eh removida).

    Falha explicitamente se a variavel estiver ausente, invalida ou em
    formato ambíguo. Nao gera chave temporaria em memoria.
    """
    chave_env = os.getenv("OFP_CENTRAL_OAUTH_ENCRYPTION_KEY")
    if chave_env is None or chave_env == "":
        raise OAuthConfigurationError(
            "OFP_CENTRAL_OAUTH_ENCRYPTION_KEY nao configurada. "
            "Defina a variavel antes de usar o gerenciador OAuth."
        )

    # 1. Tentar como base64 url-safe direto (formato nativo Fernet).
    try:
        decodido = _decodificar_base64_urlsafe_strito(chave_env)
        if len(decodido) == 32:
            return base64.urlsafe_b64encode(decodido)
    except Exception:
        pass

    # 2. Tentar como hexadecimal (64 caracteres = 32 bytes).
    try:
        if len(chave_env) == 64 and all(c in "0123456789abcdefABCDEF" for c in chave_env):
            decodido = bytes.fromhex(chave_env)
            if len(decodido) == 32:
                return base64.urlsafe_b64encode(decodido)
    except ValueError:
        pass

    # 3. Tentar remover uma camada de base64 duplamente codificada.
    try:
        primeira_camada = _decodificar_base64_urlsafe_strito(
            chave_env
        ).decode("ascii")
        decodido = _decodificar_base64_urlsafe_strito(primeira_camada)
        if len(decodido) == 32:
            return primeira_camada.encode("ascii")
    except Exception:
        pass

    raise OAuthConfigurationError(
        "OFP_CENTRAL_OAUTH_ENCRYPTION_KEY invalida: esperado chave Fernet "
        "base64 url-safe de 32 bytes, hex de 64 caracteres ou base64 "
        "duplamente codificado."
    )


def _fernet() -> Fernet:
    return Fernet(_obter_chave_criptografia())


def _criptografar(texto: str) -> str:
    return _fernet().encrypt(texto.encode("utf-8")).decode("utf-8")


def _descriptografar(token_encrypted: str) -> str:
    try:
        return _fernet().decrypt(token_encrypted.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise OAuthError("Token criptografado invalido ou chave alterada.") from exc


def _ambiente_provider(provider: str) -> str:
    env_key = {
        "melhor_envio": "OFP_MELHOR_ENVIO_AMBIENTE",
        "superfrete": "OFP_SUPERFRETE_AMBIENTE",
    }.get(provider, "")
    if not env_key:
        return "sandbox"
    ambiente_raw = os.getenv(env_key)
    if ambiente_raw is None:
        # Desktop: mesma fonte da camada de API (config.cfg [logistica]).
        try:
            import config as _config

            chave_cfg = {
                "melhor_envio": "melhor_envio_ambiente",
                "superfrete": "superfrete_ambiente",
            }.get(provider, "")
            if chave_cfg:
                ambiente_cfg = str(
                    _config._ler_cfg().get("logistica", chave_cfg, fallback="") or ""
                ).strip()
                if ambiente_cfg:
                    ambiente_raw = ambiente_cfg
        except Exception:
            pass
    ambiente = str(ambiente_raw or "sandbox").strip().lower()
    if ambiente in {"prod", "production", "producao", "produção"}:
        return "producao"
    if ambiente in {"sandbox", "homolog", "homologacao", "homologação"}:
        return "sandbox"
    raise OAuthConfigurationError(
        f"Ambiente do provedor {provider} inválido: {ambiente!r}. "
        "Use sandbox, homolog, homologacao, prod, production ou producao."
    )


def _urls_oauth(provider: str, ambiente: str | None = None) -> dict[str, str]:
    ambiente = ambiente or _ambiente_provider(provider)
    return _DEFAULT_AMBIENTES_OAUTH.get(provider, {}).get(ambiente, {})


def _client_credentials(
    provider: str, ambiente: str | None = None
) -> tuple[str, str]:
    if provider == "superfrete":
        ambiente = ambiente or _ambiente_provider(provider)
        prefixo = "OFP_SUPERFRETE_SANDBOX" if ambiente == "sandbox" else "OFP_SUPERFRETE_PRODUCAO"
        client_id = os.getenv(f"{prefixo}_CLIENT_ID", "").strip()
        client_secret = os.getenv(f"{prefixo}_CLIENT_SECRET", "").strip()
        return client_id, client_secret
    # Melhor Envio: credenciais separadas por ambiente.
    ambiente = ambiente or _ambiente_provider(provider)
    prefixo = (
        "OFP_MELHOR_ENVIO_SANDBOX"
        if ambiente == "sandbox"
        else "OFP_MELHOR_ENVIO_PRODUCAO"
    )
    client_id = os.getenv(f"{prefixo}_CLIENT_ID", "").strip()
    client_secret = os.getenv(f"{prefixo}_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        # Fallback temporario para variaveis legunas, com aviso explicito.
        # Nao usavel silenciosamente para ambiente errado.
        legado_id = os.getenv("OFP_MELHOR_ENVIO_CLIENT_ID", "").strip()
        legado_secret = os.getenv("OFP_MELHOR_ENVIO_CLIENT_SECRET", "").strip()
        if not client_id:
            client_id = legado_id
        if not client_secret:
            client_secret = legado_secret
        if client_id or client_secret:
            print(
                f"AVISO: Usando credenciais legadas OFP_MELHOR_ENVIO_CLIENT_* "
                f"para ambiente {ambiente}. Configure "
                f"OFP_MELHOR_ENVIO_{ambiente.upper()}_CLIENT_ID/SECRET.",
                flush=True,
            )
    return client_id, client_secret


def _provedor_sem_refresh_token(provider: str) -> bool:
    """SuperFrete nao emite refresh_token nem expira access_token."""
    return provider == "superfrete"


@dataclass(frozen=True)
class TokenOAuth:
    access_token: str
    refresh_token: str | None
    expires_at: datetime | None
    scope: str | None
    sem_expiracao: bool = False


class GerenciadorOAuth:
    """Gerencia o ciclo de vida OAuth por oficina e provedor."""

    def __init__(self) -> None:
        self._redirect_base = os.getenv("OFP_CENTRAL_OAUTH_REDIRECT_BASE", "").strip().rstrip("/")

    def _client(self) -> Any:
        return get_supabase_admin_client_cached()

    def _url_redirect(self, provider: str) -> str:
        if not self._redirect_base:
            raise OAuthConfigurationError(
                "OFP_CENTRAL_OAUTH_REDIRECT_BASE nao configurado."
            )
        return f"{self._redirect_base}/v1/central/oauth/{provider}/callback"

    def _gerar_state(self, oficina_id: str, provider: str) -> str:
        """Gera nonce criptograficamente aleatorio (256 bits de entropia)."""
        estado = secrets.token_urlsafe(32)
        print(
            f"OAUTH_STATE_GENERATED oficina_id={oficina_id} provider={provider} "
            f"state_sha256={_hash_state(estado)}",
            flush=True,
        )
        return estado

    def _salvar_state(
        self, state: str, oficina_id: str, provider: str, ambiente: str
    ) -> None:
        print(
            f"OAUTH_STATE_SAVED oficina_id={oficina_id} provider={provider} "
            f"ambiente={ambiente} state_sha256={_hash_state(state)}",
            flush=True,
        )
        client = self._client()
        agora = datetime.now(timezone.utc).isoformat()
        expiracao = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
        (
            client.table("central_oauth_states")
            .upsert(
                {
                    "state": state,
                    "oficina_id": oficina_id,
                    "provider": provider,
                    "ambiente": ambiente,
                    "created_at": agora,
                    "expires_at": expiracao,
                    "usado": False,
                },
                on_conflict="state",
            )
            .execute()
        )

    def _validar_e_consumir_state(
        self, state: str, provider: str, ambiente: str
    ) -> tuple[str, str, str]:
        """Reclama atomicamente um estado valido e impede repeticao."""
        print(
            f"OAUTH_CALLBACK_STATE_RECEIVED provider={provider} ambiente={ambiente} "
            f"state_sha256={_hash_state(state)}",
            flush=True,
        )
        client = self._client()
        agora = datetime.now(timezone.utc).isoformat()
        resposta = (
            client.table("central_oauth_states")
            .update({"usado": True})
            .eq("state", state)
            .eq("provider", provider)
            .eq("ambiente", ambiente)
            .eq("usado", False)
            .gt("expires_at", agora)
            .select("oficina_id, provider, ambiente, usado, expires_at")
            .execute()
        )
        rows = list(getattr(resposta, "data", None) or [])
        if not rows:
            print(
                f"OAUTH_CALLBACK_STATE_MISMATCH provider={provider} ambiente={ambiente} "
                f"state_sha256={_hash_state(state)} motivo=nao_encontrado_ou_expirado",
                flush=True,
            )
            raise OAuthError("Estado invalido, expirado ou ja utilizado.")
        row = rows[0]
        if row.get("usado") is not True:
            raise OAuthError("Estado nao foi consumido.")
        print(
            f"OAUTH_CALLBACK_STATE_CONSUMED provider={provider} ambiente={ambiente} "
            f"oficina_id={row['oficina_id']} state_sha256={_hash_state(state)}",
            flush=True,
        )
        return (
            str(row["oficina_id"]),
            str(row["provider"]),
            str(row["ambiente"]),
        )

    def _escopos_provedor(self, provider: str) -> str:
        if provider == "melhor_envio":
            return " ".join(_MELHOR_ENVIO_SCOPES)
        return ""

    def gerar_url_autorizacao(self, oficina_id: str, provider: str) -> str:
        """Gera a URL de autorizacao do provedor para uma oficina."""
        if provider not in PROVIDERS_VALIDOS:
            raise OAuthError(f"Provedor nao suportado: {provider!r}.")
        ambiente = _ambiente_provider(provider)
        client_id, _ = _client_credentials(provider, ambiente)
        if not client_id:
            raise OAuthConfigurationError(
                f"Client ID do {provider} nao configurado para {ambiente}."
            )
        urls = _urls_oauth(provider, ambiente)
        authorize_url = urls.get("authorize")
        if not authorize_url:
            raise OAuthConfigurationError(
                f"URL de autorizacao do {provider} nao configurada para {ambiente}."
            )
        estado = self._gerar_state(oficina_id, provider)
        self._salvar_state(estado, oficina_id, provider, ambiente)
        params = {
            "client_id": client_id,
            "redirect_uri": self._url_redirect(provider),
            "state": estado,
        }
        # SuperFrete (doc oficial): apenas client_id, redirect_uri e state.
        # response_type=code é o padrão dos demais provedores (Melhor Envio).
        if provider != "superfrete":
            params["response_type"] = "code"
        escopos = self._escopos_provedor(provider)
        if escopos:
            params["scope"] = escopos
        url = f"{authorize_url}?{urlencode(params)}"
        print(
            f"OAUTH_URL_BUILD oficina_id={oficina_id} provider={provider} "
            f"ambiente={ambiente} state_sha256={_hash_state(estado)} url_sha256={_hash_state(url)}",
            flush=True,
        )
        return url

    def trocar_codigo_por_token(
        self, provider: str, codigo: str, state: str
    ) -> TokenOAuth:
        """Troca o codigo de autorizacao por access_token e armazena criptografado."""
        if provider not in PROVIDERS_VALIDOS:
            raise OAuthError(f"Provedor nao suportado: {provider!r}.")
        ambiente = _ambiente_provider(provider)
        oficina_id, provider_state, ambiente_state = self._validar_e_consumir_state(
            state, provider, ambiente
        )
        if provider_state != provider or ambiente_state != ambiente:
            raise OAuthError("Provedor do estado nao confere.")
        client_id, client_secret = _client_credentials(provider, ambiente)
        if not client_secret:
            raise OAuthError(
                f"Client Secret do {provider} nao configurado para {ambiente}."
            )
        urls = _urls_oauth(provider, ambiente)
        token_url = urls.get("token")
        if not token_url:
            raise OAuthConfigurationError(
                f"URL de token do {provider} nao configurada para {ambiente}."
            )

        import httpx

        dados = {
            "grant_type": "authorization_code",
            "code": codigo,
            "redirect_uri": self._url_redirect(provider),
            "client_id": client_id,
            "client_secret": client_secret,
        }
        # Melhor Envio exige User-Agent e NÃO envia state na troca de token.
        headers = {"User-Agent": "OficinaDePesca/1.0.68 (https://oficina-pesca-updates2-4.onrender.com)"}
        try:
            resposta = httpx.post(token_url, data=dados, headers=headers, timeout=30.0)
            resposta.raise_for_status()
        except Exception as exc:
            resp = getattr(exc, "response", None)
            status_code = getattr(resp, "status_code", None)
            body = ""
            try:
                body = str(getattr(resp, "text", "") or "")[:240]
            except Exception:
                body = ""
            # Log seguro em stdout (Render captura) — sem segredos/códigos.
            try:
                print(
                    f"OAUTH_TOKEN_EXCHANGE_FAILED provider={provider} ambiente={ambiente} "
                    f"status={status_code} body={body!r}",
                    flush=True,
                )
            except Exception:
                pass
            erro = OAuthProviderError(
                f"Falha ao trocar codigo por token no ambiente {ambiente}."
            )
            erro.status_code = status_code
            erro.body = body
            raise erro from exc

        payload = resposta.json()
        access_token = str(payload.get("access_token") or "")
        refresh_token = str(payload.get("refresh_token") or "") or None
        expires_in = payload.get("expires_in")
        scope = str(payload.get("scope") or "") or None

        if not access_token:
            raise OAuthError("Provedor nao retornou access_token.")

        sem_expiracao = False
        expires_at = None
        if expires_in is not None:
            expires_in_str = str(expires_in).strip().lower()
            if expires_in_str == "never":
                # SuperFrete: token nao expira.
                sem_expiracao = True
            else:
                try:
                    expires_at = datetime.now(timezone.utc) + timedelta(
                        seconds=int(expires_in)
                    )
                except (TypeError, ValueError):
                    expires_at = None

        # SuperFrete nao emite refresh_token; ignora se vier.
        if _provedor_sem_refresh_token(provider):
            refresh_token = None

        self._armazenar_tokens(
            oficina_id,
            provider,
            ambiente,
            access_token,
            refresh_token,
            expires_at,
            scope,
            sem_expiracao,
        )
        return TokenOAuth(
            access_token=access_token,
            refresh_token=refresh_token,
            expires_at=expires_at,
            scope=scope,
            sem_expiracao=sem_expiracao,
        )

    def _armazenar_tokens(
        self,
        oficina_id: str,
        provider: str,
        ambiente: str,
        access_token: str,
        refresh_token: str | None,
        expires_at: datetime | None,
        scope: str | None,
        sem_expiracao: bool = False,
    ) -> None:
        client = self._client()
        agora = datetime.now(timezone.utc).isoformat()
        linha = {
            "oficina_id": oficina_id,
            "provider": provider,
            "ambiente": ambiente,
            "access_token_encrypted": _criptografar(access_token),
            "refresh_token_encrypted": _criptografar(refresh_token) if refresh_token else None,
            "expires_at": expires_at.isoformat() if expires_at else None,
            "scope": scope,
            "updated_at": agora,
            "status": "ativo",
            "sem_expiracao": sem_expiracao,
        }
        (
            client.table("central_oauth_connections")
            .upsert(linha, on_conflict="oficina_id,provider,ambiente")
            .execute()
        )

    def obter_token_acesso(self, oficina_id: str, provider: str) -> str | None:
        """Retorna o access_token valido, renovando se necessario (apenas Melhor Envio).

        Para SuperFrete, retorna o token armazenado nao ha renovacao.
        Se o token estiver expirado (apenas Melhor Envio) e nao houver
        refresh_token, retorna None e a conexao deve ser considerada invalida.
        """
        if provider not in PROVIDERS_VALIDOS:
            raise OAuthError(f"Provedor nao suportado: {provider!r}.")
        ambiente = _ambiente_provider(provider)
        client = self._client()
        resposta = (
            client.table("central_oauth_connections")
            .select("*")
            .eq("oficina_id", oficina_id)
            .eq("provider", provider)
            .eq("ambiente", ambiente)
            .eq("status", "ativo")
            .limit(1)
            .execute()
        )
        rows = list(getattr(resposta, "data", None) or [])
        if not rows:
            return None
        linha = rows[0]
        access_token = _descriptografar(str(linha["access_token_encrypted"]))
        sem_expiracao = linha.get("sem_expiracao") is True
        if sem_expiracao:
            # SuperFrete: token nao expira, retorna diretamente.
            return access_token
        expires_at_raw = linha.get("expires_at")
        if expires_at_raw:
            try:
                expires_at = datetime.fromisoformat(str(expires_at_raw))
                if expires_at.tzinfo is None:
                    expires_at = expires_at.replace(tzinfo=timezone.utc)
                # Renova com 60 segundos de antecedencia (apenas Melhor Envio).
                if expires_at <= datetime.now(timezone.utc) + timedelta(seconds=60):
                    return self._renovar_token_interno(
                        oficina_id, provider, ambiente, linha
                    )
            except (ValueError, TypeError):
                pass
        return access_token

    def _renovar_token_interno(
        self,
        oficina_id: str,
        provider: str,
        ambiente: str,
        linha: dict[str, Any],
    ) -> str | None:
        """Renova access_token via refresh_token (apenas Melhor Envio).

        Para SuperFrete, este metodo nunca e chamado porque sem_expiracao=True.
        """
        if _provedor_sem_refresh_token(provider):
            return None
        refresh_token_encrypted = linha.get("refresh_token_encrypted")
        if not refresh_token_encrypted:
            return None
        refresh_token = _descriptografar(str(refresh_token_encrypted))
        _, client_secret = _client_credentials(provider, ambiente)
        urls = _urls_oauth(provider, ambiente)
        token_url = urls.get("token")
        if not token_url or not client_secret:
            return None

        import httpx

        dados = {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": _client_credentials(provider, ambiente)[0],
            "client_secret": client_secret,
        }
        headers = {"User-Agent": "OficinaDePesca/1.0.68 (https://oficina-pesca-updates2-4.onrender.com)"}
        try:
            resposta = httpx.post(token_url, data=dados, headers=headers, timeout=30.0)
            if resposta.status_code >= 400:
                return None
            payload = resposta.json()
        except Exception:
            return None

        access_token = str(payload.get("access_token") or "")
        novo_refresh = str(payload.get("refresh_token") or "") or linha.get("refresh_token_encrypted")
        expires_in = payload.get("expires_in")
        scope = str(payload.get("scope") or "") or linha.get("scope")

        expires_at = None
        if expires_in is not None:
            try:
                expires_at = datetime.now(timezone.utc) + timedelta(seconds=int(expires_in))
            except (TypeError, ValueError):
                expires_at = None

        if access_token:
            self._armazenar_tokens(
                oficina_id,
                provider,
                ambiente,
                access_token,
                novo_refresh or None,
                expires_at,
                scope,
            )
            return access_token
        return None

    def marcar_invalida(self, oficina_id: str, provider: str) -> bool:
        """Marca a conexao como invalida (ex: token revogado, 401 na API).

        Nao tenta refresh. A oficina deve realizar nova autorizacao.
        """
        ambiente = _ambiente_provider(provider)
        client = self._client()
        resposta = (
            client.table("central_oauth_connections")
            .update(
                {
                    "status": "revogado",
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
            )
            .eq("oficina_id", oficina_id)
            .eq("provider", provider)
            .eq("ambiente", ambiente)
            .eq("status", "ativo")
            .execute()
        )
        rows = list(getattr(resposta, "data", None) or [])
        return len(rows) > 0

    def revogar_tokens(self, oficina_id: str, provider: str) -> bool:
        """Marca a conexao como revogada."""
        return self.marcar_invalida(oficina_id, provider)

    def listar_conexoes(
        self, oficina_id: str, ambiente: str | None = None
    ) -> list[dict[str, Any]]:
        """Lista provedores conectados para uma oficina.

        Quando ``ambiente`` é informado, filtra apenas conexões daquele
        ambiente (útil para verificar Sandbox e Produção separadamente).
        """
        client = self._client()
        query = (
            client.table("central_oauth_connections")
            .select(
                "provider, ambiente, status, created_at, updated_at, "
                "expires_at, scope, sem_expiracao"
            )
            .eq("oficina_id", oficina_id)
        )
        if ambiente:
            query = query.eq("ambiente", ambiente)
        resposta = query.execute()
        return [dict(row) for row in (getattr(resposta, "data", None) or [])]
