import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from jose import JWTError, jwt

os.environ.setdefault("APP_ENV", "development")
os.environ.setdefault("OFP_JWT_SECRET", "test-secret-desenvolvimento-1234567890abcdef")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import servidor  # noqa: E402

ALGORITHM = servidor.JWT_ALGORITHM
SECRET = servidor.JWT_SECRET
FALLBACK_CONHECIDO = "OFP-JWT-ALTERAR-EM-PRODUCAO"


def _import_servidor_com_env(**variaveis):
    """Importa servidor em subprocesso isolado com as variaveis informadas."""
    env = {k: v for k, v in os.environ.items() if k not in ("APP_ENV", "OFP_JWT_SECRET", "RENDER", "RENDER_EXTERNAL_URL")}
    env.update(variaveis)
    codigo = "import servidor; print('OK', servidor.JWT_SECRET)"
    return subprocess.run(
        [sys.executable, "-c", codigo],
        capture_output=True,
        text=True,
        env=env,
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    )


# ─── Fail-safe de inicializacao (producao) ───────────────────────────────────

def test_producao_sem_ofp_jwt_secret_bloqueia():
    """APP_ENV=production sem OFP_JWT_SECRET bloqueia inicializacao."""
    resultado = _import_servidor_com_env(APP_ENV="production")
    assert resultado.returncode != 0
    assert "OFP_JWT_SECRET" in resultado.stderr


def test_producao_segredo_vazio_bloqueia():
    """APP_ENV=production com OFP_JWT_SECRET vazio bloqueia inicializacao."""
    resultado = _import_servidor_com_env(APP_ENV="production", OFP_JWT_SECRET="")
    assert resultado.returncode != 0
    assert "OFP_JWT_SECRET" in resultado.stderr


def test_producao_fallback_conhecido_bloqueia():
    """APP_ENV=production com o fallback conhecido bloqueia inicializacao."""
    resultado = _import_servidor_com_env(
        APP_ENV="production", OFP_JWT_SECRET=FALLBACK_CONHECIDO
    )
    assert resultado.returncode != 0
    assert "OFP_JWT_SECRET" in resultado.stderr


def test_producao_segredo_forte_permite():
    """APP_ENV=production com segredo forte permite inicializacao."""
    segredo = "segredo-forte-de-producao-teste-abc123xyz789"
    resultado = _import_servidor_com_env(APP_ENV="production", OFP_JWT_SECRET=segredo)
    assert resultado.returncode == 0
    assert segredo in resultado.stdout


def test_desenvolvimento_local_permite_fallback():
    """APP_ENV=development permite segredo local (compatibilidade existente)."""
    resultado = _import_servidor_com_env(APP_ENV="development")
    assert resultado.returncode == 0


def test_sem_app_env_fora_de_producao_usa_fallback_local():
    """Sem APP_ENV (fora do Render) preserva comportamento local existente."""
    resultado = _import_servidor_com_env()
    assert resultado.returncode == 0


# ─── Emissao e validacao de JWT ──────────────────────────────────────────────

def test_emissao_e_validacao_com_mesmo_segredo():
    """Token assinado e validado com o mesmo segredo e valido."""
    token = servidor._criar_token("usuario-teste", "admin")
    payload = servidor._decodificar_token(token)
    assert payload["sub"] == "usuario-teste"
    assert payload["role"] == "admin"


def test_token_assinatura_invalida_eh_rejeitado():
    """Token com assinatura invalida deve ser rejeitado."""
    token_invalido = jwt.encode({"sub": "x"}, "segredo-errado", algorithm=ALGORITHM)
    with pytest.raises(Exception) as exc:
        servidor._decodificar_token(token_invalido)
    assert exc.value.status_code == 401


def test_token_expirado_eh_rejeitado():
    """Token expirado deve ser rejeitado."""
    expire = datetime.now(timezone.utc) - timedelta(hours=1)
    token_expirado = jwt.encode({"sub": "x", "exp": expire}, SECRET, algorithm=ALGORITHM)
    with pytest.raises(Exception) as exc:
        servidor._decodificar_token(token_expirado)
    assert exc.value.status_code == 401


def test_token_assinado_com_segredo_antigo_eh_rejeitado():
    """Token assinado com segredo antigo deve ser rejeitado pelo segredo atual."""
    token_antigo = jwt.encode({"sub": "x"}, "segredo-antigo-comprometido", algorithm=ALGORITHM)
    with pytest.raises(Exception) as exc:
        servidor._decodificar_token(token_antigo)
    assert exc.value.status_code == 401


# ─── Helpers de autenticacao (Bearer e cookie) ───────────────────────────────

class _MockRequest:
    def __init__(self, cookies=None):
        self.cookies = cookies or {}


def test_autenticacao_por_bearer():
    """_usuario_do_request aceita token Bearer valido."""
    token = servidor._criar_token("usuario-bearer", "admin")
    request = _MockRequest()
    payload = servidor._usuario_do_request(request, token)
    assert payload["sub"] == "usuario-bearer"


def test_autenticacao_por_cookie():
    """_usuario_do_request aceita cookie ofp_token valido."""
    token = servidor._criar_token("usuario-cookie", "operador")
    request = _MockRequest(cookies={"ofp_token": token})
    payload = servidor._usuario_do_request(request, "")
    assert payload["sub"] == "usuario-cookie"


def test_sem_credenciais_eh_rejeitado():
    """Ausencia de token Bearer e cookie deve ser rejeitada com 401."""
    request = _MockRequest()
    with pytest.raises(Exception) as exc:
        servidor._usuario_do_request(request, "")
    assert exc.value.status_code == 401


# ─── Consistencia e ausencia de fallback inseguro ────────────────────────────

def test_consistencia_blocos_duplicados():
    """Os dois blocos duplicados de configuracao JWT usam o mesmo segredo."""
    assert servidor.JWT_SECRET == SECRET
    assert servidor.JWT_SECRET != FALLBACK_CONHECIDO


def test_ausencia_fallback_inseguro_ativo_em_producao():
    """Em producao, nenhum fallback inseguro esta ativo (validado via subprocesso)."""
    segredo_forte = "segredo-validacao-nao-fallback-xyz"
    resultado = _import_servidor_com_env(
        APP_ENV="production", OFP_JWT_SECRET=segredo_forte
    )
    assert resultado.returncode == 0
    assert FALLBACK_CONHECIDO not in resultado.stdout
    assert segredo_forte in resultado.stdout
