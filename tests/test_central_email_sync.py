from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import config


class FakeCentralClient:
    def __init__(self, error=None):
        self.error = error
        self.emails = []

    def synchronize_office_email(self, email):
        if self.error:
            raise self.error
        self.emails.append(email)
        return {"ok": True}


@contextmanager
def connection(path):
    conn = sqlite3.connect(path)
    try:
        yield conn
    finally:
        conn.close()


def setup_sync_db(path):
    with connection(path) as conn:
        conn.execute(
            "CREATE TABLE configuracoes (chave TEXT PRIMARY KEY, valor TEXT)"
        )
        conn.commit()


def test_oauth_email_is_persisted_from_google_account(monkeypatch):
    captured = []
    monkeypatch.setattr(
        config,
        "_obter_credenciais_google_drive_usuario",
        lambda **_kwargs: (object(), "OK"),
    )
    monkeypatch.setattr(config, "google_build", object())
    monkeypatch.setattr(
        config,
        "_servico_drive_com_timeout",
        lambda *_args, **_kwargs: SimpleNamespace(
            about=lambda: SimpleNamespace(
                get=lambda **_kwargs: SimpleNamespace(
                    execute=lambda: {
                        "user": {"emailAddress": "OAuth.Account@Example.com"}
                    }
                )
            )
        ),
    )
    monkeypatch.setattr(
        config,
        "salvar_email_backup_nuvem",
        lambda email: (captured.append(email) is None, "ok"),
    )
    monkeypatch.setattr(
        config,
        "agendar_sincronizacao_email_oficina_central",
        lambda: None,
    )

    ok, _msg, email = config.conectar_google_drive_usuario(
        login_hint="valor-digitado@exemplo.test"
    )

    assert ok is True
    assert email == "oauth.account@example.com"
    assert captured == ["oauth.account@example.com"]


def test_sync_is_pending_without_email_before_calling_central(monkeypatch):
    client = FakeCentralClient()
    monkeypatch.setattr(config, "obter_email_backup_nuvem", lambda: "")

    result = config.sincronizar_email_oficina_central(
        central_client=client
    )

    assert result == {
        "ok": False,
        "pendente": True,
        "motivo": "EMAIL_NAO_CADASTRADO",
    }
    assert client.emails == []


def test_sync_waits_for_existing_local_license(monkeypatch, tmp_path):
    setup_sync_db(tmp_path / "oficina.db")

    @contextmanager
    def get_connection():
        with connection(tmp_path / "oficina.db") as conn:
            yield conn

    client = FakeCentralClient()
    monkeypatch.setattr(
        config,
        "obter_email_backup_nuvem",
        lambda: "oficina@example.com",
    )
    monkeypatch.setattr(
        config,
        "obter_status_licenca",
        lambda: (False, "Licença inativa", "", ""),
    )
    monkeypatch.setattr(config, "get_db_connection", get_connection)

    result = config.sincronizar_email_oficina_central(
        central_client=client
    )

    assert result["motivo"] == "LICENCA_LOCAL_INATIVA"
    assert client.emails == []


def test_sync_is_idempotent_and_retries_after_outage(monkeypatch, tmp_path):
    setup_sync_db(tmp_path / "oficina.db")

    @contextmanager
    def get_connection():
        with connection(tmp_path / "oficina.db") as conn:
            yield conn

    monkeypatch.setattr(
        config,
        "obter_email_backup_nuvem",
        lambda: "oficina@example.com",
    )
    monkeypatch.setattr(
        config,
        "obter_status_licenca",
        lambda: (True, "Licença válida", "oficina", "PERMANENTE"),
    )
    monkeypatch.setattr(config, "get_db_connection", get_connection)

    unavailable = FakeCentralClient(RuntimeError("offline"))
    pending = config.sincronizar_email_oficina_central(
        central_client=unavailable
    )
    assert pending["pendente"] is True
    assert pending["motivo"] == "CENTRAL_INDISPONIVEL"

    connected = FakeCentralClient()
    completed = config.sincronizar_email_oficina_central(
        central_client=connected
    )
    repeated = config.sincronizar_email_oficina_central(
        central_client=connected
    )

    assert completed["motivo"] == "SINCRONIZADO"
    assert repeated["motivo"] == "JA_SINCRONIZADO"
    assert connected.emails == ["oficina@example.com"]

    with connection(tmp_path / "oficina.db") as conn:
        values = dict(
            conn.execute(
                "SELECT chave, valor FROM configuracoes"
            ).fetchall()
        )
    assert values[config._CENTRAL_EMAIL_SINCRONIZADO] == (
        "oficina@example.com"
    )
    assert values[config._CENTRAL_EMAIL_PENDENTE] == ""


def test_login_and_office_settings_reuse_same_sync_entrypoint():
    root = Path(__file__).resolve().parents[1]
    login_source = (root / "login.py").read_text(encoding="utf-8")
    menu_source = (root / "menu.py").read_text(encoding="utf-8")

    assert "agendar_sincronizacao_email_oficina_central()" in login_source
    assert "agendar_sincronizacao_email_oficina_central()" in menu_source
    assert 'self.ent_email.insert(0, email_oauth)' in menu_source
    assert "sincronizar_email_oficina_central" not in login_source.split(
        "from config import (", 1
    )[0]


def test_desktop_central_credentials_are_loaded_from_local_config(
    monkeypatch, tmp_path
):
    setup_sync_db(tmp_path / "oficina.db")
    @contextmanager
    def get_connection():
        with connection(tmp_path / "oficina.db") as conn:
            yield conn

    class Cfg:
        def __init__(self):
            self.central = {}

        def get(self, section, option, fallback=""):
            return self.central.get(option, fallback)

        def has_section(self, section):
            return section == "central"

        def add_section(self, section):
            return None

        def set(self, section, option, value):
            self.central[option] = str(value)

        def write(self, handle):
            handle.write("[central]\n")
            for option, value in self.central.items():
                handle.write(f"{option}={value}\n")

    cfg = Cfg()
    monkeypatch.setattr(config, "DIRETORIO_DADOS", str(tmp_path))
    monkeypatch.setattr(config, "_ler_cfg", lambda: cfg)
    monkeypatch.setattr(config, "_CFG", cfg)
    monkeypatch.setattr(config, "obter_chave_instalacao", lambda: "OFP-INST-LOCAL")
    monkeypatch.setattr(config, "get_db_connection", get_connection)

    ok, _msg = config.salvar_configuracao_central_desktop(
        base_url="https://central.example.test",
        identificador_publico="inst-publica",
        credencial_instalacao="credencial-administrativa-recebida",
        session_version=1,
    )
    resolved = config.obter_configuracao_central_desktop()

    assert ok is True
    assert resolved["installation_public_id"] == "inst-publica"
    assert resolved["installation_credential"] == (
        "credencial-administrativa-recebida"
    )
    assert resolved["device_fingerprint"] == "OFP-INST-LOCAL"
    assert (tmp_path / "central_identity.json").exists()

    rejected, _msg = config.salvar_configuracao_central_desktop(
        base_url="http://localhost.evil.example",
        identificador_publico="inst-publica",
        credencial_instalacao="credencial",
    )
    assert rejected is False
    assert "installation_credential" not in cfg.central
