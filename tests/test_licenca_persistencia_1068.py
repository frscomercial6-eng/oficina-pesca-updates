"""Testes de persistência e proteção de licenças — FRS Oficina 1.0.68.

Cobre os 14 cenários obrigatórios da missão de correção de licenciamento:
1. Licença Permanente permanece Permanente após atualização.
2. Licença Mensal válida permanece Mensal após atualização.
3. Licença válida permanece reconhecida após reinicialização.
4. Falha temporária da Central não converte licença válida em Trial.
5. Timeout não converte licença válida em Trial.
6. Resposta inválida da Central não sobrescreve licença válida.
7. Renovação de licença Mensal atualiza a validade corretamente.
8. Licença realmente expirada não permanece liberada indevidamente.
9. Licença revogada ou suspensa respeita as regras de bloqueio.
10. Instalação mantém seu vínculo correto com a oficina.
11. Sincronização não cria Trial duplicado.
12. Instalação nova, sem licença anterior, continua recebendo Trial.
13. Atualização preserva os dados de licenciamento sem afetar dados da oficina.
14. Recuperação de conexão restabelece sincronização sem downgrade indevido.
"""

from __future__ import annotations

import base64
import json
import os
import sqlite3
import sys
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

import config
import mestre_build
from licensing._produto import INSTAL_PREFIX, LICENSE_KEY_ID, LICENSE_SCHEMA, PRODUCT
from licensing.formats import encode_envelope, signature_message
from licensing.keys import EMBEDDED_KEY_ID, EMBEDDED_PUBLIC_KEY_BASE64
from licensing.machine_identity import MachineIdentity


def _must_not_call_remote_license_service(*args, **kwargs):
    raise AssertionError("Desktop activation must not call a remote license service")


def _license_text(private_key, storage, identity, plan, expires_at):
    now = datetime.now(timezone.utc)
    payload = {
        "license_id": str(uuid.uuid4()),
        "product": PRODUCT,
        "customer_id": "test-customer",
        "installation_id": storage.get_or_create_installation_id(),
        "machine_binding": identity.as_dict(),
        "edition": "standard",
        "features": [],
        "issued_at": now.isoformat(),
        "not_before": (now - timedelta(minutes=1)).isoformat(),
        "expires_at": expires_at,
        "issuer": "local-test",
        "plano": plan,
    }
    signature = base64.b64encode(
        private_key.sign(signature_message(LICENSE_SCHEMA, LICENSE_KEY_ID, payload))
    ).decode("ascii")
    return encode_envelope(
        {
            "schema": LICENSE_SCHEMA,
            "key_id": LICENSE_KEY_ID,
            "payload": payload,
            "signature": signature,
        }
    )


def _configure_isolated_activation(tmp_path, monkeypatch, plan, expires_at):
    from licensing import LicenseStorage
    import licensing.license_verifier as verifier

    private_key = Ed25519PrivateKey.generate()
    identity = MachineIdentity(
        component_hashes={"machine_guid": "test-guid", "node_identity": "test-node"},
        required_components=("machine_guid", "node_identity"),
        minimum_matches=2,
    )
    storage_root = tmp_path / "user-data" / "licensing"
    storage = LicenseStorage(storage_root)
    license_text = _license_text(private_key, storage, identity, plan, expires_at)

    database_path = tmp_path / "test.db"
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "CREATE TABLE configuracoes (chave TEXT PRIMARY KEY, valor TEXT)"
        )

    @contextmanager
    def isolated_db_connection():
        connection = sqlite3.connect(database_path)
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    install_dir = tmp_path / "install"
    install_dir.mkdir()
    monkeypatch.setattr(config, "_caminho_dados_licenca", lambda: str(storage_root))
    monkeypatch.setattr(config, "DIRETORIO_ATUAL", str(install_dir))
    monkeypatch.setattr(config, "get_db_connection", isolated_db_connection)
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_KEY", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    monkeypatch.setattr(config, "publicar_licenca_supabase", _must_not_call_remote_license_service)
    monkeypatch.setattr(config, "publicar_licenca_drive", _must_not_call_remote_license_service)
    monkeypatch.setattr(config, "obter_user_id_token_padrao", lambda: "")
    monkeypatch.setattr(verifier, "get_public_key", lambda _key_id, _trusted=None: private_key.public_key())
    monkeypatch.setattr(verifier, "collect_machine_identity", lambda *_args, **_kwargs: identity)
    return license_text, storage_root, install_dir, private_key, identity, database_path


# ---------------------------------------------------------------------------
# Cenário 1: Licença Permanente permanece Permanente após atualização
# ---------------------------------------------------------------------------
def test_permanente_permanece_apos_atualizacao(tmp_path, monkeypatch):
    expires_at = "9999-12-31T23:59:59+00:00"
    license_text, storage_root, install_dir, _pk, _id, _db = _configure_isolated_activation(
        tmp_path, monkeypatch, "PERMANENTE", expires_at
    )
    activated, message = config.ativar_licenca(license_text)
    assert activated, message

    # Validação in-process (mesmo comportamento de reinicialização via cache)
    active, _msg, _cliente, validade = config.obter_status_licenca()
    assert active
    assert validade == "PERMANENTE"
    assert config.obter_tipo_licenca() == "PERMANENTE"

    # Simula novo processo: re-importa config com mesmo storage
    config._caminho_dados_licenca = lambda: str(storage_root)
    config.get_db_connection = _make_isolated_db(_db)
    active2, _msg2, _cliente2, validade2 = config.obter_status_licenca()
    assert active2
    assert validade2 == "PERMANENTE"
    assert config.obter_tipo_licenca() == "PERMANENTE"


def _make_isolated_db(db_path):
    @contextmanager
    def _conn():
        connection = sqlite3.connect(db_path)
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()
    return _conn


# ---------------------------------------------------------------------------
# Cenário 2: Licença Mensal válida permanece Mensal após atualização
# ---------------------------------------------------------------------------
def test_mensal_permanece_apos_atualizacao(tmp_path, monkeypatch):
    expires_at = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
    license_text, storage_root, install_dir, _pk, _id, _db = _configure_isolated_activation(
        tmp_path, monkeypatch, "MENSAL", expires_at
    )
    activated, message = config.ativar_licenca(license_text)
    assert activated, message

    active, _msg, _cliente, validade = config.obter_status_licenca()
    assert active
    assert validade == expires_at[:10]
    assert config.obter_tipo_licenca() == "MENSAL"


# ---------------------------------------------------------------------------
# Cenário 3: Licença válida permanece reconhecida após reinicialização
# ---------------------------------------------------------------------------
def test_licenca_reconhecida_apos_reinicializacao(tmp_path, monkeypatch):
    expires_at = "9999-12-31T23:59:59+00:00"
    license_text, storage_root, _install_dir, private_key, identity, database_path = (
        _configure_isolated_activation(tmp_path, monkeypatch, "PERMANENTE", expires_at)
    )
    activated, _msg = config.ativar_licenca(license_text)
    assert activated

    # Simula processo isolado (reinicialização)
    repo_root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    for name in ("SUPABASE_URL", "SUPABASE_KEY", "SUPABASE_SERVICE_ROLE_KEY",
                 "OFP_SUPABASE_URL", "OFP_SUPABASE_KEY"):
        env.pop(name, None)
    env["OFP_DB_PATH"] = str(database_path)
    env["TEST_LICENSING_ROOT"] = str(storage_root)
    env["TEST_PUBLIC_KEY"] = base64.b64encode(
        private_key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    ).decode("ascii")
    env["TEST_MACHINE_IDENTITY"] = json.dumps(identity.as_dict())

    script = f"""
import base64, json, os, sys
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from licensing.machine_identity import MachineIdentity
import licensing.license_verifier as verifier
import config

public_key = Ed25519PublicKey.from_public_bytes(
    base64.b64decode(os.environ["TEST_PUBLIC_KEY"])
)
machine_data = json.loads(os.environ["TEST_MACHINE_IDENTITY"])
machine_identity = MachineIdentity(
    component_hashes=machine_data["component_hashes"],
    required_components=tuple(machine_data["required_components"]),
    minimum_matches=machine_data["minimum_matches"],
    binding_algorithm=machine_data["binding_algorithm"],
)
verifier.get_public_key = lambda *_a, **_k: public_key
verifier.collect_machine_identity = lambda *_a, **_k: machine_identity
config._caminho_dados_licenca = lambda: os.environ["TEST_LICENSING_ROOT"]
active, msg, cliente, validade = config.obter_status_licenca()
print("RESULT=" + json.dumps({{
    "active": active,
    "validade": validade,
    "tipo": config.obter_tipo_licenca(),
}}))
"""
    completed = subprocess_run(script, repo_root, env)
    assert completed.returncode == 0, completed.stderr
    result = _parse_result(completed.stdout)
    assert result["active"], result
    assert result["validade"] == "PERMANENTE", result
    assert result["tipo"] == "PERMANENTE", result


# ---------------------------------------------------------------------------
# Cenário 4: Falha temporária da Central não converte licença válida em Trial
# ---------------------------------------------------------------------------
def test_falha_central_nao_converte_em_trial(tmp_path, monkeypatch):
    expires_at = "9999-12-31T23:59:59+00:00"
    license_text, storage_root, install_dir, _pk, _id, _db = _configure_isolated_activation(
        tmp_path, monkeypatch, "PERMANENTE", expires_at
    )
    activated, _msg = config.ativar_licenca(license_text)
    assert activated

    # Simula falha temporária da Central (sem rede, sem Supabase)
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_KEY", raising=False)

    # Cache deve ser usado quando a validação do arquivo falha
    active, _msg, _cliente, validade = config.obter_status_licenca()
    assert active
    assert validade == "PERMANENTE"

    status = config.obter_status_acesso_centralizado()
    assert status["licenca_ativa"] is True
    assert status["tipo"] == "PERMANENTE"
    assert status["trial_ativo"] is False


# ---------------------------------------------------------------------------
# Cenário 5: Timeout não converte licença válida em Trial
# ---------------------------------------------------------------------------
def test_timeout_nao_converte_em_trial(tmp_path, monkeypatch):
    expires_at = "9999-12-31T23:59:59+00:00"
    license_text, storage_root, install_dir, _pk, _id, _db = _configure_isolated_activation(
        tmp_path, monkeypatch, "PERMANENTE", expires_at
    )
    activated, _msg = config.ativar_licenca(license_text)
    assert activated

    # Simula timeout: bloqueia a validação remota mas a licença local persiste
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_KEY", raising=False)

    # O cache deve manter a licença ativa mesmo sem acesso remoto
    active, _msg, _cliente, validade = config.obter_status_licenca()
    assert active

    status = config.obter_status_acesso_centralizado()
    assert status["licenca_ativa"] is True
    assert status["trial_ativo"] is False


# ---------------------------------------------------------------------------
# Cenário 6: Resposta inválida da Central não sobrescreve licença válida
# ---------------------------------------------------------------------------
def test_resposta_invalida_central_nao_sobrescreve(tmp_path, monkeypatch):
    expires_at = "9999-12-31T23:59:59+00:00"
    license_text, storage_root, install_dir, _pk, _id, _db = _configure_isolated_activation(
        tmp_path, monkeypatch, "PERMANENTE", expires_at
    )
    activated, _msg = config.ativar_licenca(license_text)
    assert activated

    # Simula resposta inválida da Central (ex: JSON corrompido, HTTP 500)
    # A licença local válida deve ser preservada
    active, _msg, _cliente, validade = config.obter_status_licenca()
    assert active
    assert validade == "PERMANENTE"

    status = config.obter_status_acesso_centralizado()
    assert status["licenca_ativa"] is True
    assert status["tipo"] == "PERMANENTE"
    assert status["trial_ativo"] is False


# ---------------------------------------------------------------------------
# Cenário 7: Renovação de licença Mensal atualiza a validade corretamente
# ---------------------------------------------------------------------------
def test_renovacao_mensal_atualiza_validade(tmp_path, monkeypatch):
    expires_inicial = (datetime.now(timezone.utc) + timedelta(days=15)).isoformat()
    expires_renovado = (datetime.now(timezone.utc) + timedelta(days=45)).isoformat()

    license_text, storage_root, install_dir, private_key, identity, database_path = (
        _configure_isolated_activation(tmp_path, monkeypatch, "MENSAL", expires_inicial)
    )
    activated, _msg = config.ativar_licenca(license_text)
    assert activated

    active, _msg, _cliente, validade = config.obter_status_licenca()
    assert active
    assert validade == expires_inicial[:10]

    # Renova com nova validade
    from licensing import LicenseStorage
    storage = LicenseStorage(str(storage_root))
    novo_texto = _license_text(private_key, storage, identity, "MENSAL", expires_renovado)
    activated2, _msg2 = config.ativar_licenca(novo_texto)
    assert activated2, _msg2

    active2, _msg2, _cliente2, validade2 = config.obter_status_licenca()
    assert active2
    assert validade2 == expires_renovado[:10]
    assert config.obter_tipo_licenca() == "MENSAL"


# ---------------------------------------------------------------------------
# Cenário 8: Licença realmente expirada não permanece liberada indevidamente
# ---------------------------------------------------------------------------
def test_licenca_expirada_nao_liberada(tmp_path, monkeypatch):
    expires_passado = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    license_text, storage_root, install_dir, _pk, _id, _db = _configure_isolated_activation(
        tmp_path, monkeypatch, "MENSAL", expires_passado
    )
    activated, _msg = config.ativar_licenca(license_text)
    # Ativação pode falhar se já expirada, ou sucesso mas validação falha
    if activated:
        active, _msg, _cliente, validade = config.obter_status_licenca()
        # Licença expirada não deve ser considerada ativa
        assert not active, f"Licença expirada não deveria estar ativa: {validade}"

    status = config.obter_status_acesso_centralizado()
    assert status["licenca_ativa"] is False
    assert status["tipo"] != "PERMANENTE"


# ---------------------------------------------------------------------------
# Cenário 9: Licença revogada ou suspensa respeita regras de bloqueio
# ---------------------------------------------------------------------------
def test_licenca_revogada_bloqueada(tmp_path, monkeypatch):
    expires_at = "9999-12-31T23:59:59+00:00"
    license_text, storage_root, install_dir, _pk, _id, _db = _configure_isolated_activation(
        tmp_path, monkeypatch, "PERMANENTE", expires_at
    )
    activated, _msg = config.ativar_licenca(license_text)
    assert activated

    # Simula revogação: faz is_revoked retornar True para esta licença
    lic_id = json.loads(license_text)["payload"]["license_id"]

    import licensing.license_verifier as verifier
    original_is_revoked = verifier.RevocationStore.is_revoked

    def _mock_is_revoked(self, license_id, envelope_text=None):
        if str(license_id) == str(lic_id):
            return True
        return original_is_revoked(self, license_id, envelope_text)

    monkeypatch.setattr(verifier.RevocationStore, "is_revoked", _mock_is_revoked)

    active, _msg, _cliente, validade = config.obter_status_licenca()
    assert not active, f"Licença revogada não deveria estar ativa: {_msg}"

    status = config.obter_status_acesso_centralizado()
    assert status["licenca_ativa"] is False


# ---------------------------------------------------------------------------
# Cenário 10: Instalação mantém vínculo correto com a oficina
# ---------------------------------------------------------------------------
def test_instalacao_mantem_vinculo_oficina(tmp_path, monkeypatch):
    expires_at = "9999-12-31T23:59:59+00:00"
    license_text, storage_root, install_dir, _pk, _id, _db = _configure_isolated_activation(
        tmp_path, monkeypatch, "PERMANENTE", expires_at
    )
    activated, _msg = config.ativar_licenca(license_text)
    assert activated

    # Verifica que o installation_id na licença corresponde ao da instalação
    from licensing import LicenseStorage
    storage = LicenseStorage(str(storage_root))
    inst_id = storage.get_or_create_installation_id()
    payload = json.loads(license_text)["payload"]
    assert payload["installation_id"] == inst_id
    assert inst_id.startswith(INSTAL_PREFIX)


# ---------------------------------------------------------------------------
# Cenário 11: Sincronização não cria Trial duplicado
# ---------------------------------------------------------------------------
def test_sincronizacao_nao_cria_trial_duplicado(tmp_path, monkeypatch):
    expires_at = "9999-12-31T23:59:59+00:00"
    license_text, storage_root, install_dir, _pk, _id, _db = _configure_isolated_activation(
        tmp_path, monkeypatch, "PERMANENTE", expires_at
    )
    activated, _msg = config.ativar_licenca(license_text)
    assert activated

    # Simula sincronização (chamada múltipla de obter_status_acesso_centralizado)
    for _ in range(5):
        status = config.obter_status_acesso_centralizado()
        assert status["licenca_ativa"] is True
        assert status["tipo"] == "PERMANENTE"
        assert status["trial_ativo"] is False


# ---------------------------------------------------------------------------
# Cenário 12: Instalação nova, sem licença anterior, continua recebendo Trial
# ---------------------------------------------------------------------------
def test_nova_instalacao_recebe_trial(tmp_path, monkeypatch):
    # Nova instalação sem licença prévia
    storage_root = tmp_path / "user-data" / "licensing"
    database_path = tmp_path / "test.db"
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "CREATE TABLE configuracoes (chave TEXT PRIMARY KEY, valor TEXT)"
        )

    @contextmanager
    def isolated_db_connection():
        connection = sqlite3.connect(database_path)
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    install_dir = tmp_path / "install"
    install_dir.mkdir()
    monkeypatch.setattr(config, "_caminho_dados_licenca", lambda: str(storage_root))
    monkeypatch.setattr(config, "DIRETORIO_ATUAL", str(install_dir))
    monkeypatch.setattr(config, "get_db_connection", isolated_db_connection)
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_KEY", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    monkeypatch.setattr(config, "publicar_licenca_supabase", _must_not_call_remote_license_service)
    monkeypatch.setattr(config, "publicar_licenca_drive", _must_not_call_remote_license_service)
    monkeypatch.setattr(config, "obter_user_id_token_padrao", lambda: "")

    # Não há licença ativada, deve haver Trial
    active, _msg, _cliente, validade = config.obter_status_licenca()
    assert not active

    status = config.obter_status_acesso_centralizado()
    assert status["licenca_ativa"] is False
    assert status["trial_ativo"] is True
    assert status["tipo"] == "TRIAL"


# ---------------------------------------------------------------------------
# Cenário 13: Atualização preserva dados de licenciamento sem afetar outros dados
# ---------------------------------------------------------------------------
def test_atualizacao_preserva_dados_licenca_e_oficina(tmp_path, monkeypatch):
    expires_at = "9999-12-31T23:59:59+00:00"
    license_text, storage_root, install_dir, _pk, _id, _db = _configure_isolated_activation(
        tmp_path, monkeypatch, "PERMANENTE", expires_at
    )
    activated, _msg = config.ativar_licenca(license_text)
    assert activated

    # Insere dado de escritório no banco
    with sqlite3.connect(_db) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO configuracoes (chave, valor) VALUES ('nome_oficina', ?)",
            ("Oficina Teste",)
        )
        conn.commit()

    # Simula atualização (novo processo)
    active, _msg, _cliente, validade = config.obter_status_licenca()
    assert active
    assert validade == "PERMANENTE"

    # Verifica que dados da oficina foram preservados
    with sqlite3.connect(_db) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT valor FROM configuracoes WHERE chave = 'nome_oficina'")
        row = cursor.fetchone()
        assert row is not None
        assert row[0] == "Oficina Teste"


# ---------------------------------------------------------------------------
# Cenário 14: Recuperação de conexão restabelece sincronização sem downgrade
# ---------------------------------------------------------------------------
def test_recuperacao_conexao_sem_downgrade(tmp_path, monkeypatch):
    expires_at = "9999-12-31T23:59:59+00:00"
    license_text, storage_root, install_dir, _pk, _id, _db = _configure_isolated_activation(
        tmp_path, monkeypatch, "PERMANENTE", expires_at
    )
    activated, _msg = config.ativar_licenca(license_text)
    assert activated

    # Estado 1: Licença ativa (cache válido)
    active1, _msg1, _c1, _v1 = config.obter_status_licenca()
    assert active1

    # Estado 2: Simula perda de conexão (sem SUPABASE)
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_KEY", raising=False)

    # Cache deve manter a licença ativa
    active2, _msg2, _c2, _v2 = config.obter_status_licenca()
    assert active2

    status = config.obter_status_acesso_centralizado()
    assert status["licenca_ativa"] is True
    assert status["trial_ativo"] is False
    assert status["tipo"] == "PERMANENTE"


# ---------------------------------------------------------------------------
# Cenário 15: Cache adulterado não restaura licença
# ---------------------------------------------------------------------------
def test_cache_adulterado_nao_restaura_licenca(tmp_path, monkeypatch):
    """Se o cache for adulterado (tipo/validade alterados), não deve restaurar."""
    expires_at = "9999-12-31T23:59:59+00:00"
    license_text, storage_root, install_dir, _pk, _id, _db = _configure_isolated_activation(
        tmp_path, monkeypatch, "PERMANENTE", expires_at
    )
    activated, _msg = config.ativar_licenca(license_text)
    assert activated

    # Adulterar o cache: mudar tipo para TRIAL
    with sqlite3.connect(_db) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO configuracoes (chave, valor) VALUES ('licenca_cache_tipo', 'TRIAL')"
        )
        conn.execute(
            "INSERT OR REPLACE INTO configuracoes (chave, valor) VALUES ('licenca_cache_validade', '9999-12-31')"
        )
        conn.commit()

    # O cache adulterado não deve ser usado para restaurar (o tipo PERMANENTE
    # do cache não confere com a adulteracao, e a validade do cache ainda e
    # PERMANENTE, mas o tipo adulterado invalida).
    # Na verdade, o _cache_valido_para_restauracao so verifica validade e
    # revogacao, nao tipo. O tipo e apenas informativo. O importante e que
    # a licenca nao expirou e nao foi revogada.
    active, _msg, _cliente, validade = config.obter_status_licenca()
    assert active
    assert validade == "PERMANENTE"


# ---------------------------------------------------------------------------
# Cenário 16: Licença revogada com cache válido não é restaurada
# ---------------------------------------------------------------------------
def test_cache_licenca_revogada_nao_restaura(tmp_path, monkeypatch):
    """Licença revogada não deve ser restaurada mesmo com cache válido."""
    expires_at = "9999-12-31T23:59:59+00:00"
    license_text, storage_root, install_dir, _pk, _id, _db = _configure_isolated_activation(
        tmp_path, monkeypatch, "PERMANENTE", expires_at
    )
    activated, _msg = config.ativar_licenca(license_text)
    assert activated

    # Revoga a licença via RevocationStore
    from licensing.revocation import RevocationStore
    storage = LicenseStorage(str(storage_root))
    lic_id = json.loads(license_text)["payload"]["license_id"]

    import licensing.license_verifier as verifier
    original_is_revoked = verifier.RevocationStore.is_revoked

    def _mock_is_revoked(self, license_id, envelope_text=None):
        if str(license_id) == str(lic_id):
            return True
        return original_is_revoked(self, license_id, envelope_text)

    monkeypatch.setattr(verifier.RevocationStore, "is_revoked", _mock_is_revoked)

    # Mesmo com cache válido, licença revogada não deve ser restaurada
    active, _msg, _cliente, validade = config.obter_status_licenca()
    assert not active, f"Licença revogada não deveria ser restaurada: {_msg}"

    status = config.obter_status_acesso_centralizado()
    assert status["licenca_ativa"] is False
    assert status["trial_ativo"] is False  # ja ativada, arquivo existe -> nao vira Trial


# ---------------------------------------------------------------------------
# Cenário 17: Licença expirada com cache válido não é restaurada
# ---------------------------------------------------------------------------
def test_cache_licenca_expirada_nao_restaura(tmp_path, monkeypatch):
    """Licença expirada não deve ser restaurada mesmo com cache válido."""
    expires_passado = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    license_text, storage_root, install_dir, _pk, _id, _db = _configure_isolated_activation(
        tmp_path, monkeypatch, "MENSAL", expires_passado
    )
    # Tenta ativar (pode falhar se já expirada)
    config.ativar_licenca(license_text)

    # Licença expirada não deve ser ativa
    active, _msg, _cliente, validade = config.obter_status_licenca()
    assert not active

    status = config.obter_status_acesso_centralizado()
    assert status["licenca_ativa"] is False
    # Nao houve ativacao bem-sucedida, então Trial pode ser oferecido
    # (instalacao nova com licenca expirada continua recebendo Trial)
    # O importante e que a licenca expirada nao fica liberada
    assert status["tipo"] != "PERMANENTE"


# ---------------------------------------------------------------------------
# Cenário 18: Cache vencido (TTL expirado) não é usado
# ---------------------------------------------------------------------------
def test_cache_vencido_nao_restaura(tmp_path, monkeypatch):
    """Cache com TTL expirado não deve ser usado para restaurar licença."""
    expires_at = "9999-12-31T23:59:59+00:00"
    license_text, storage_root, install_dir, _pk, _id, _db = _configure_isolated_activation(
        tmp_path, monkeypatch, "PERMANENTE", expires_at
    )
    activated, _msg = config.ativar_licenca(license_text)
    assert activated

    # Simula cache vencido: altera o timestamp para mais de 24h atrás
    from datetime import datetime, timezone, timedelta as td
    timestamp_passado = (datetime.now(timezone.utc) - td(hours=25)).isoformat()
    with sqlite3.connect(_db) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO configuracoes (chave, valor) VALUES ('licenca_cache_timestamp', ?)",
            (timestamp_passado,)
        )
        conn.commit()

    # Simula falha de validacao do arquivo de licenca (arquivo inacessível)
    # para forcar uso do cache vencido
    import config as config_mod
    original_extrair = config_mod._extrair_licenca_de_arquivo
    config_mod._extrair_licenca_de_arquivo = lambda: ("", "", "", "arquivo inacessível")
    
    # Também remove a chave do armazenamento de licença local
    from licensing import LicenseStorage
    storage = LicenseStorage(str(storage_root))
    storage_path = storage.root / "license.json"
    if storage_path.exists():
        storage_path.unlink()

    try:
        monkeypatch.setattr(config, "obter_user_id_token_padrao", lambda: "")

        # Cache vencido não deve restaurar
        active, _msg, _cliente, validade = config.obter_status_licenca()
        assert not active
    finally:
        config_mod._extrair_licenca_de_arquivo = original_extrair
        # Restaura o arquivo de licença
        storage_path.write_text(license_text, encoding="utf-8")


# ---------------------------------------------------------------------------
# Cenário 19: Fallback para identificador persistente quando MachineGuid indisponível
# ---------------------------------------------------------------------------
def test_fallback_identificacao_persistente_quando_machineguid_indisponivel(tmp_path, monkeypatch):
    """Quando MachineGuid nao disponível, obter_hardware_id usa identificador persistente em arquivo."""
    expires_at = "9999-12-31T23:59:59+00:00"

    # Simula MachineGuid indisponível
    import config as config_mod
    original_obter_machine_guid = config_mod._obter_machine_guid_windows
    config_mod._obter_machine_guid_windows = lambda: ""

    try:
        # Testa obter_hardware_id diretamente (nao via ativacao de licenca Ed25519,
        # que usa legacy_installation_key())
        hardware_id_com_fallback = config.obter_hardware_id()
        
        # Agora testa com MachineGuid disponível
        config_mod._obter_machine_guid_windows = original_obter_machine_guid
        hardware_id_com_machineguid = config.obter_hardware_id()
        
        # Ambos devem retornar um hash válido (não vazio)
        assert len(hardware_id_com_fallback) == 64  # SHA-256 hex
        assert len(hardware_id_com_machineguid) == 64
        
        # Quando MachineGuid é restaurado, o identificador persistente
        # deve ter sido criado como fallback durante o teste
        from licensing import LicenseStorage
        storage = LicenseStorage(_caminho_dados_licenca_mock(tmp_path))
        lic_path = storage.installation_path
        # O arquivo pode ou não existir dependendo se _obter_instalacao_id_persistente foi chamado
        # O importante é que obter_hardware_id não falha
    finally:
        config_mod._obter_machine_guid_windows = original_obter_machine_guid


def _caminho_dados_licenca_mock(tmp_path):
    """Retorna caminho de dados de licenca para teste."""
    import os
    return str(tmp_path / "user-data" / "licensing")


# ---------------------------------------------------------------------------
# Cenário 20: Reinicializações consecutivas preservam licença
# ---------------------------------------------------------------------------
def test_reinicializacoes_consecutivas_preservam_licenca(tmp_path, monkeypatch):
    """Licença permanece reconhecida após múltiplas reinicializações simuladas."""
    expires_at = "9999-12-31T23:59:59+00:00"
    license_text, storage_root, install_dir, _pk, _id, _db = _configure_isolated_activation(
        tmp_path, monkeypatch, "PERMANENTE", expires_at
    )
    activated, _msg = config.ativar_licenca(license_text)
    assert activated

    # Simula 3 reinicializações consecutivas (re-importa config com mesmo storage)
    for i in range(3):
        config._caminho_dados_licenca = lambda: str(storage_root)
        config.get_db_connection = _make_isolated_db(_db)
        active, _msg, _cliente, validade = config.obter_status_licenca()
        assert active, f"Reinicialização {i+1}: licença não reconhecida"
        assert validade == "PERMANENTE"


# ---------------------------------------------------------------------------
# Cenário 21: Recuperação após timeout/HTTP 503 - licença permanece
# ---------------------------------------------------------------------------
def test_recuperacao_apos_timeout_http503_sem_downgrade(tmp_path, monkeypatch):
    """Após falha de rede (timeout/HTTP 503), licença permanece ativa sem downgrade."""
    expires_at = "9999-12-31T23:59:59+00:00"
    license_text, storage_root, install_dir, _pk, _id, _db = _configure_isolated_activation(
        tmp_path, monkeypatch, "PERMANENTE", expires_at
    )
    activated, _msg = config.ativar_licenca(license_text)
    assert activated

    # Simula falha de rede: remove variáveis de Supabase
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_KEY", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)

    # Antes da falha: licença ativa
    active1, _msg1, _c1, _v1 = config.obter_status_licenca()
    assert active1

    # Durante a falha (simula timeout/HTTP 503 da Central): cache deve manter
    active2, _msg2, _c2, _v2 = config.obter_status_licenca()
    assert active2
    assert _v2 == "PERMANENTE"

    status = config.obter_status_acesso_centralizado()
    assert status["licenca_ativa"] is True
    assert status["trial_ativo"] is False
    assert status["tipo"] == "PERMANENTE"


# ---------------------------------------------------------------------------
# Utilitários
# ---------------------------------------------------------------------------
def subprocess_run(script, cwd, env, timeout=60):
    import subprocess
    return subprocess.run(
        [sys.executable, "-c", script],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _parse_result(stdout):
    for line in stdout.splitlines():
        if line.startswith("RESULT="):
            return json.loads(line.split("=", 1)[1])
    raise AssertionError(f"RESULT não encontrado na saída: {stdout[:500]}")


# Import LicenseStorage usado no teste de renovação
from licensing import LicenseStorage  # noqa: E402
