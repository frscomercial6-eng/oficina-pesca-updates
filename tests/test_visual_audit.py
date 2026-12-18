import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run(tmp_path, code, *, visual="1", extra_env=None):
    env = os.environ.copy()
    env.update({
        "TEMP": str(tmp_path),
        "TMP": str(tmp_path),
        "APPDATA": str(tmp_path / "parent_appdata"),
        "LOCALAPPDATA": str(tmp_path / "parent_localappdata"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONIOENCODING": "utf-8",
    })
    for key in list(env):
        if key.startswith(("GOOGLE_", "FIREBASE_", "SUPABASE_", "OFP_")):
            env.pop(key, None)
    if visual is not None:
        env["OFP_VISUAL_AUDIT"] = visual
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, env=env,
        capture_output=True, text=True, encoding="utf-8", timeout=60,
    )


def test_visual_mode_requires_exact_activation_value(tmp_path):
    for flag in (None, "0", "true"):
        resultado = _run(
            tmp_path,
            "import rede_validacao as r; assert r.iniciar_auditoria_visual() is False; assert not r.auditoria_visual_ativa()",
            visual=flag,
            extra_env={"OFP_VALIDACAO_ISOLADA": "1"},
        )
        assert resultado.returncode == 0, resultado.stderr


def test_visual_paths_are_confined_and_external_database_is_rejected(tmp_path):
    resultado = _run(tmp_path, """
import os
import abrir_sistema
raiz = abrir_sistema._preparar_ambiente_visual()
assert raiz == (__import__('pathlib').Path(os.environ['OFP_VISUAL_AUDIT_TEMP_BASE']).resolve() / 'FRS_Oficina_Visual_Audit').resolve()
import rede_validacao as r
assert r.iniciar_auditoria_visual()
import config
for path in (config.CAMINHO_BANCO, config.CAMINHO_LOG, config.ARQUIVO_ESTADO_UPDATE):
    assert os.path.commonpath((os.path.realpath(path), os.path.realpath(raiz))) == os.path.realpath(raiz), path
assert os.path.realpath(os.environ['APPDATA']).startswith(os.path.realpath(raiz))
assert os.path.realpath(os.environ['LOCALAPPDATA']).startswith(os.path.realpath(raiz))
for key in ('TEMP', 'TMP', 'USERPROFILE', 'HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    assert os.path.realpath(os.environ[key]).startswith(os.path.realpath(raiz)), key
""")
    assert resultado.returncode == 0, resultado.stderr

    recusado = _run(tmp_path, """
import os, abrir_sistema
abrir_sistema._preparar_ambiente_visual()
os.environ['OFP_DB_PATH'] = os.path.join(os.path.dirname(os.environ['TEMP']), 'outside.db')
import rede_validacao as r
try: r.iniciar_auditoria_visual()
except RuntimeError: pass
else: raise AssertionError('caminho externo aceito')
assert not r.auditoria_visual_ativa()
""")
    assert recusado.returncode == 0, recusado.stderr


def test_visual_mode_does_not_load_project_credentials_or_restore_backups(tmp_path):
    resultado = _run(tmp_path, """
import os, abrir_sistema
os.environ['OFP_FAKE_SECRET'] = 'must-be-removed'
os.environ['GOOGLE_APPLICATION_CREDENTIALS'] = 'must-be-removed'
abrir_sistema._preparar_ambiente_visual()
assert 'OFP_FAKE_SECRET' not in os.environ
assert 'GOOGLE_APPLICATION_CREDENTIALS' not in os.environ
import rede_validacao as r
r.iniciar_auditoria_visual()
import config
assert not config._CFG.sections()
assert not config._ler_cfg().sections()
assert config._resolver_licenca_secret() == ''
assert config._token_google_drive_usuario_paths() == []
assert config._client_secret_google_path() == ''
assert config._extrair_licenca_de_arquivo()[0] == ''
from unittest.mock import patch
with patch.object(config.os.path, 'isdir', side_effect=AssertionError('backup path inspected')):
    restauracao = config._restaurar_banco_por_backup_se_necessario()
assert restauracao[0] is False
assert 'desativada' in restauracao[1]
""")
    assert resultado.returncode == 0, resultado.stderr
    assert "must-be-removed" not in resultado.stdout + resultado.stderr


def test_visual_network_policy_blocks_sockets_processes_and_allowlist_exceptions(tmp_path):
    resultado = _run(tmp_path, """
import os, sys, socket, abrir_sistema
abrir_sistema._preparar_ambiente_visual()
import rede_validacao as r
r.iniciar_auditoria_visual()
def denied(event, *args):
    try: sys.audit(event, *args)
    except PermissionError: return
    raise AssertionError(event + ' was allowed')
for event, args in (
 ('socket.connect', (None, ('127.0.0.1', 9))),
 ('socket.getaddrinfo', ('example.test', 443, 0, 0, 0)),
 ('socket.sendto', (None, ('127.0.0.1', 9))),
 ('socket.bind', (None, ('127.0.0.1', 9))),
 ('socket.listen', (None, 5)),
 ('subprocess.Popen', ('cmd', ['cmd'], None, None)),
 ('os.startfile', ('https://example.test', None)),
): denied(event, *args)
try: socket.getaddrinfo('example.test', 443)
except PermissionError: pass
else: raise AssertionError('DNS call was not rejected')
s = socket.socket()
try:
    try: s.bind(('127.0.0.1', 0))
    except PermissionError: pass
    else: raise AssertionError('socket bind was not rejected')
finally: s.close()
@r.rede_tecnica
def technical_allowlist(): sys.audit('socket.connect', None, ('127.0.0.1', 9))
try: technical_allowlist()
except PermissionError: pass
else: raise AssertionError('rede_tecnica bypassed strict mode')
@r.navegador_usuario
def browser_allowlist(): sys.audit('os.startfile', 'https://example.test', None)
try: browser_allowlist()
except PermissionError: pass
else: raise AssertionError('browser allowlist bypassed strict mode')
assert r.eventos_rede_visual_bloqueados() >= 7
""")
    assert resultado.returncode == 0, resultado.stderr


def test_visual_policy_blocks_external_file_writes_and_credential_reads(tmp_path):
    resultado = _run(tmp_path, """
import os, pathlib, abrir_sistema
import sqlite3
outside_secret = pathlib.Path(os.environ['TEMP']) / 'config.cfg'
outside_secret.write_text('sensitive test value', encoding='utf-8')
outside_db = pathlib.Path(os.environ['TEMP']) / 'realistic-looking.db'
sqlite3.connect(outside_db).close()
abrir_sistema._preparar_ambiente_visual()
import rede_validacao as r
r.iniciar_auditoria_visual()
for op in (lambda: open(outside_secret, 'r', encoding='utf-8').read(),
           lambda: open(outside_db, 'rb').read(),
           lambda: open(outside_secret.with_name('forbidden.txt'), 'w', encoding='utf-8').write('x'),
           lambda: outside_secret.with_name('forbidden_dir').mkdir(),
           lambda: sqlite3.connect(outside_db)):
    try: op()
    except PermissionError: pass
    else: raise AssertionError('filesystem boundary was bypassed')
assert not outside_secret.with_name('forbidden.txt').exists()
assert not outside_secret.with_name('forbidden_dir').exists()
assert 'open.credential_read' in r.detalhes_eventos_rede_visual_bloqueados()
assert 'open.database_read' in r.detalhes_eventos_rede_visual_bloqueados()
assert 'open.write' in r.detalhes_eventos_rede_visual_bloqueados()
assert 'sqlite3.connect' in r.detalhes_eventos_rede_visual_bloqueados()
""")
    assert resultado.returncode == 0, resultado.stderr


def test_visual_initialization_disables_sync_listeners_updates_logs_and_license(tmp_path):
    resultado = _run(tmp_path, """
import os, abrir_sistema
abrir_sistema._preparar_ambiente_visual()
import rede_validacao as r
r.iniciar_auditoria_visual()
import config
assert config._inicializar_firebase_admin()[0] is False
assert config.iniciar_listener_firebase_realtime()[0] is False
assert config.iniciar_sincronizacao_hibrida_nuvem()[0] is False
assert config.iniciar_sincronizacao_automatica_nuvem()[0] is False
assert config.enviar_log_automatico_quinzenal()[0] is False
assert config.obter_info_nova_versao().get('erro')
assert config.validar_licenca_remota('https://example.test', 'fake')[0] is False
assert config.publicar_licenca_supabase('fake')[0] is False
assert config.sincronizar_licenca_supabase_pendente().get('ok') is False
assert config.reapontar_historico_licenca_supabase('a@example.test', 'b@example.test', 'fake', confirmar=True)[0] is False
assert config.sincronizar_licenca_com_supabase('a@example.test', 'PERMANENTE')[0] is False
assert config.obter_status_licenca()[0] is False
assert config.obter_status_acesso_centralizado()['tipo'] == 'AUDITORIA VISUAL'
assert not config._FIREBASE_LISTENER_STARTED
assert all(event in {'open.write', 'open.credential_read', 'open.database_read', 'socket.bind', 'sqlite3.connect'} for event in r.detalhes_eventos_rede_visual_bloqueados()), r.detalhes_eventos_rede_visual_bloqueados()
""")
    assert resultado.returncode == 0, resultado.stderr


def test_normal_mode_remains_inactive_and_decorators_run_normally(tmp_path):
    resultado = _run(tmp_path, """
import rede_validacao as r
assert not r.auditoria_visual_ativa()
assert not r.ativo()
called = []
@r.navegador_usuario
def local_action(): called.append(True); return 42
assert local_action() == 42 and called == [True]
""", visual=None)
    assert resultado.returncode == 0, resultado.stderr


def test_menu_import_is_safe_and_does_not_start_application_or_network(tmp_path):
    resultado = _run(tmp_path, """
import os, abrir_sistema
abrir_sistema._preparar_ambiente_visual()
import rede_validacao as r
r.iniciar_auditoria_visual()
import config
import menu
assert r.auditoria_visual_ativa()
assert menu.FrmMenu
assert all(event in {'subprocess.Popen', 'open.write', 'open.credential_read', 'open.database_read', 'socket.bind', 'sqlite3.connect'} for event in r.detalhes_eventos_rede_visual_bloqueados()), r.detalhes_eventos_rede_visual_bloqueados()
print('menu-import-ok')
""")
    assert resultado.returncode == 0, resultado.stdout + resultado.stderr
    assert "menu-import-ok" in resultado.stdout


def test_launcher_initializes_synthetic_database_then_calls_menu_without_gui(tmp_path):
    resultado = _run(tmp_path, """
import os, sys, types
captured = {}
stub = types.ModuleType('menu')
stub.iniciar_sistema = lambda **kwargs: captured.update(kwargs)
sys.modules['menu'] = stub
import abrir_sistema
abrir_sistema.main()
assert captured == {'usuario': 'AUDITORIA VISUAL', 'role': 'ADMIN', 'senha_login': ''}, captured
import config, rede_validacao
assert rede_validacao.auditoria_visual_ativa()
with config.get_db_connection() as conn:
    assert conn.execute('SELECT COUNT(*) FROM orcamentos_aguardo WHERE id IN (990001, 990002)').fetchone()[0] == 2
    assert conn.execute('SELECT COUNT(*) FROM fluxo_caixa').fetchone()[0] == 2
assert os.path.isfile(config.CAMINHO_BANCO)
""")
    assert resultado.returncode == 0, resultado.stderr


def test_synthetic_database_contains_only_fictional_visual_records(tmp_path):
    resultado = _run(tmp_path, """
import os, abrir_sistema
abrir_sistema._preparar_ambiente_visual()
import rede_validacao as r
r.iniciar_auditoria_visual()
import config
assert config.CAMINHO_BANCO == os.environ['OFP_DB_PATH']
config.inicializar_banco()
abrir_sistema._popular_dados_visuais(config)
with config.get_db_connection() as conn:
    rows = conn.execute('SELECT id, valor_total, sinal, saldo, cliente FROM orcamentos_aguardo ORDER BY id').fetchall()
    assert rows == [(990001, 395.0, 180.0, 215.0, 'Cliente Fictício A'), (990002, 250.0, 70.0, 180.0, 'Cliente Fictício B')], rows
    recebidos = conn.execute('SELECT SUM(valor) FROM fluxo_caixa').fetchone()[0]
    assert recebidos == 250.0, recebidos
    assert conn.execute("SELECT COUNT(*) FROM clientes").fetchone()[0] == 0
assert os.path.exists(config.CAMINHO_BANCO)
assert os.path.commonpath((os.path.realpath(config.CAMINHO_BANCO), os.path.realpath(os.environ['OFP_VISUAL_AUDIT_ROOT']))) == os.path.realpath(os.environ['OFP_VISUAL_AUDIT_ROOT'])
""")
    assert resultado.returncode == 0, resultado.stderr
