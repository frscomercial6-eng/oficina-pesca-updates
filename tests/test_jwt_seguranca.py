import os

# Ambiente de teste: explicitamente desenvolvimento para permitir importacao
# do modulo api.main sem JWT_SECRET_KEY na maquina do desenvolvedor.
os.environ.setdefault("APP_ENV", "development")

import subprocess
import sys

import pytest
from jose import jwt

from api.main import SECRET_KEY, ALGORITHM, verify_token
from fastapi.security import HTTPAuthorizationCredentials


def _import_api_com_env(**variaveis):
    """Importa api.main em subprocesso isolado com as variaveis informadas."""
    env = {k: v for k, v in os.environ.items() if k not in ("APP_ENV", "JWT_SECRET_KEY", "RENDER", "RENDER_EXTERNAL_URL")}
    env.update(variaveis)
    codigo = "import api.main; print(api.main.SECRET_KEY)"
    return subprocess.run(
        [sys.executable, "-c", codigo],
        capture_output=True,
        text=True,
        env=env,
    )


def test_app_env_ausente_fora_do_render_bloqueia_sem_jwt_secret():
    """Sem APP_ENV e fora do Render: trata como producao e bloqueia sem JWT_SECRET_KEY."""
    resultado = _import_api_com_env()
    assert resultado.returncode != 0
    assert "JWT_SECRET_KEY" in resultado.stderr


def test_app_env_ausente_no_render_bloqueia_sem_jwt_secret():
    """Sem APP_ENV mas no Render (RENDER definido): trata como producao e bloqueia."""
    resultado = _import_api_com_env(RENDER="1")
    assert resultado.returncode != 0
    assert "JWT_SECRET_KEY" in resultado.stderr


def test_app_env_ausente_render_external_url_bloqueia_sem_jwt_secret():
    """Sem APP_ENV mas RENDER_EXTERNAL_URL definido: trata como producao e bloqueia."""
    resultado = _import_api_com_env(RENDER_EXTERNAL_URL="https://app.onrender.com")
    assert resultado.returncode != 0
    assert "JWT_SECRET_KEY" in resultado.stderr


def test_app_env_development_explicito_permite_fallback_dev_secret():
    """APP_ENV=development explicito permite segredo de desenvolvimento."""
    resultado = _import_api_com_env(APP_ENV="development")
    assert resultado.returncode == 0
    assert "dev-secret-key" in resultado.stdout


def test_app_env_dev_explicito_permite_fallback_dev_secret():
    """APP_ENV=dev explicito permite segredo de desenvolvimento."""
    resultado = _import_api_com_env(APP_ENV="dev")
    assert resultado.returncode == 0
    assert "dev-secret-key" in resultado.stdout


def test_app_env_testing_explicito_permite_fallback_dev_secret():
    """APP_ENV=testing explicito permite segredo de desenvolvimento."""
    resultado = _import_api_com_env(APP_ENV="testing")
    assert resultado.returncode == 0
    assert "dev-secret-key" in resultado.stdout


def test_app_env_producao_sem_jwt_secret_bloqueia():
    """APP_ENV=production sem JWT_SECRET_KEY bloqueia inicializacao."""
    resultado = _import_api_com_env(APP_ENV="production")
    assert resultado.returncode != 0
    assert "JWT_SECRET_KEY" in resultado.stderr


def test_app_env_producao_com_jwt_secret_permite():
    """APP_ENV=production com JWT_SECRET_KEY permite inicializacao."""
    resultado = _import_api_com_env(
        APP_ENV="production", JWT_SECRET_KEY="segredo-teste-producao-123"
    )
    assert resultado.returncode == 0
    assert "segredo-teste-producao-123" in resultado.stdout


def test_token_assinado_com_outro_segredo_eh_rejeitado():
    """Token assinado com segredo diferente deve ser rejeitado por verify_token."""
    outro_segredo = "outro-segredo-qualquer"
    token_invalido = jwt.encode({"sub": "usuario-teste"}, outro_segredo, algorithm=ALGORITHM)
    credenciais = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token_invalido)

    with pytest.raises(Exception) as exc:
        verify_token(credenciais)

    assert exc.value.status_code == 401


def test_token_sem_credenciais_eh_rejeitado():
    """Ausencia de credenciais deve ser rejeitada com 401."""
    with pytest.raises(Exception) as exc:
        verify_token(None)

    assert exc.value.status_code == 401


def test_token_valido_com_senha_atual_eh_aceito():
    """Token assinado com SECRET_KEY atual deve ser aceito por verify_token."""
    token_valido = jwt.encode({"sub": "usuario-teste"}, SECRET_KEY, algorithm=ALGORITHM)
    credenciais = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token_valido)

    payload = verify_token(credenciais)
    assert payload.get("sub") == "usuario-teste"
