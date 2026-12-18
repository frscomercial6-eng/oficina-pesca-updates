"""Isolamento de rede opt-in para a validação local da DEV."""
from __future__ import annotations

import functools
import os
import subprocess
import sys
import threading
from pathlib import Path

_local = threading.local()
_ativo = False
_visual_ativo = False
_visual_eventos_bloqueados = 0
_visual_eventos_bloqueados_lista = []
_visual_raiz = ""
_base = os.path.dirname(os.path.abspath(__file__))
_banco = os.path.join(_base, "runtime_test_isolado", "20261112_1015", "oficina_v1.0.66_test.db")
_dados = os.path.join(_base, "runtime_test_isolado", "20261112_1015", "user_data")
_worker_pdf = os.path.join(_base, "busca_vista_pdf.py")


def ativo():
    return _ativo or _visual_ativo


def auditoria_visual_ativa():
    return _visual_ativo


def eventos_rede_visual_bloqueados():
    return int(_visual_eventos_bloqueados)


def detalhes_eventos_rede_visual_bloqueados():
    return tuple(_visual_eventos_bloqueados_lista)


def _caminho_dentro_raiz_visual(valor):
    if not isinstance(valor, (str, bytes, os.PathLike)):
        return True
    try:
        caminho = os.path.realpath(os.fsdecode(os.fspath(valor)))
        return os.path.commonpath((caminho, _visual_raiz)) == _visual_raiz
    except (OSError, TypeError, ValueError):
        return False


def _banco_dentro_raiz_visual(valor):
    try:
        texto = os.fsdecode(os.fspath(valor))
    except (TypeError, ValueError):
        return False
    if texto in {":memory:", "file::memory:"}:
        return True
    if texto.startswith("file:"):
        texto = texto[5:].split("?", 1)[0]
        if texto.startswith("//"):
            texto = texto[2:]
    return _caminho_dentro_raiz_visual(texto)


def _mesmo_caminho(valor, esperado):
    return bool(valor) and os.path.normcase(os.path.realpath(valor)) == os.path.normcase(os.path.realpath(esperado))


def _worker_permitido(args):
    if len(args) < 4 or args[2] is not None or args[3] is not None:
        return False
    comando = args[1]
    esperado = [sys.executable, "-u", _worker_pdf, "--worker"]
    if args[0] is not None and not _mesmo_caminho(args[0], sys.executable):
        return False
    if isinstance(comando, str):
        return comando == subprocess.list2cmdline(esperado)
    return isinstance(comando, (list, tuple)) and list(comando) == esperado


def _auditar(evento, args):
    global _visual_eventos_bloqueados
    if not _visual_ativo:
        pass
    elif evento in {
        "socket.connect", "socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr",
        "socket.sendto", "socket.sendmsg", "socket.bind", "socket.listen",
        "subprocess.Popen", "os.startfile", "os.startfile/2", "os.system",
        "os.spawn", "os.exec", "os.posix_spawn",
    }:
        _visual_eventos_bloqueados += 1
        _visual_eventos_bloqueados_lista.append(evento)
        raise PermissionError("Rede e processos externos bloqueados no modo de auditoria visual.")
    elif evento == "sqlite3.connect" and args:
        if not _banco_dentro_raiz_visual(args[0]):
            _visual_eventos_bloqueados += 1
            _visual_eventos_bloqueados_lista.append("sqlite3.connect")
            raise PermissionError("Acesso a banco fora da raiz visual bloqueado.")
    elif evento in {"shutil.copyfile", "shutil.copytree"} and len(args) >= 2:
        if not _caminho_dentro_raiz_visual(args[0]) and _caminho_dentro_raiz_visual(args[1]):
            _visual_eventos_bloqueados += 1
            _visual_eventos_bloqueados_lista.append(evento)
            raise PermissionError("Cópia de arquivo externo para a raiz visual bloqueada.")
    elif evento == "open" and args:
        caminho = args[0]
        modo = str(args[1] or "") if len(args) > 1 else ""
        flags = args[2] if len(args) > 2 and isinstance(args[2], int) else 0
        escrita = any(flag in modo for flag in ("w", "a", "x", "+")) or bool(
            flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND)
        )
        nome = os.path.basename(os.fsdecode(caminho)).lower() if isinstance(caminho, (str, bytes, os.PathLike)) else ""
        extensao_db = nome.endswith((".db", ".sqlite", ".sqlite3"))
        leitura_banco_externo = not escrita and extensao_db and not _caminho_dentro_raiz_visual(caminho)
        arquivos_credenciais = {
            ".env", ".env.local", "config.cfg", "token.json", "google-services.json",
            "firebase-service-account.json", "client_secret_desktop.json", "licenca.key",
            "licenca.json", "licencas.json", "instalar.iss",
        }
        fora_da_raiz = not _caminho_dentro_raiz_visual(caminho)
        if fora_da_raiz and (escrita or nome in arquivos_credenciais or leitura_banco_externo):
            _visual_eventos_bloqueados += 1
            tipo_bloqueio = "open.write" if escrita else "open.database_read" if leitura_banco_externo else "open.credential_read"
            _visual_eventos_bloqueados_lista.append(tipo_bloqueio)
            raise PermissionError("Acesso a arquivo externo bloqueado no modo de auditoria visual.")
    elif evento in {"os.mkdir", "os.remove", "os.rmdir", "os.rename", "os.replace", "os.chmod", "os.chown", "os.utime", "os.truncate", "os.link", "os.symlink"}:
        caminhos = args[:2] if evento in {"os.rename", "os.replace", "os.link", "os.symlink"} else args[:1]
        if any(not _caminho_dentro_raiz_visual(caminho) for caminho in caminhos):
            _visual_eventos_bloqueados += 1
            _visual_eventos_bloqueados_lista.append(evento)
            raise PermissionError("Alteração de arquivo externo bloqueada no modo de auditoria visual.")
    if evento in {"socket.connect", "socket.getaddrinfo", "socket.gethostbyname",
                  "socket.gethostbyaddr", "socket.sendto", "socket.sendmsg"}:
        if not getattr(_local, "rede_tecnica", False):
            raise PermissionError("Rede bloqueada durante a validação isolada.")
    elif evento in {"subprocess.Popen", "os.startfile", "os.startfile/2", "os.system",
                    "os.spawn", "os.exec", "os.posix_spawn"}:
        if evento == "subprocess.Popen" and _worker_permitido(args):
            return
        if not getattr(_local, "navegador_usuario", False):
            raise PermissionError("Processo externo bloqueado durante a validação isolada.")


def iniciar_se_solicitado():
    global _ativo
    if os.environ.get("OFP_VALIDACAO_ISOLADA") != "1":
        return
    if _ativo:
        return
    if (not _mesmo_caminho(os.environ.get("OFP_DB_PATH"), _banco)
            or not os.path.isfile(_banco)
            or not _mesmo_caminho(os.environ.get("LOCALAPPDATA"), _dados)
            or not _mesmo_caminho(os.environ.get("APPDATA"), _dados)):
        raise RuntimeError("Validação isolada exige o banco e os diretórios de teste autorizados.")
    sys.addaudithook(_auditar)
    _ativo = True


def iniciar_auditoria_visual():
    """Ativa uma política estrita e independente da validação isolada legada."""
    global _visual_ativo, _visual_raiz
    if os.environ.get("OFP_VISUAL_AUDIT") != "1":
        return False
    if _visual_ativo:
        return True

    base_temp_configurada = Path(os.environ.get("OFP_VISUAL_AUDIT_TEMP_BASE", "")).resolve()
    raiz_temp = base_temp_configurada / "FRS_Oficina_Visual_Audit"
    raiz_configurada = Path(os.environ.get("OFP_VISUAL_AUDIT_ROOT", "")).resolve()
    caminhos_esperados = {
        "OFP_DB_PATH": raiz_temp / "oficina_visual.db",
        "APPDATA": raiz_temp / "APPDATA",
        "LOCALAPPDATA": raiz_temp / "LOCALAPPDATA",
        "TEMP": raiz_temp / "TEMP",
        "TMP": raiz_temp / "TEMP",
    }
    if os.path.normcase(str(raiz_configurada)) != os.path.normcase(str(raiz_temp)):
        raise RuntimeError("Auditoria visual exige a raiz temporária autorizada.")
    for variavel, esperado in caminhos_esperados.items():
        valor = os.environ.get(variavel, "")
        if not valor or os.path.normcase(os.path.realpath(valor)) != os.path.normcase(os.path.realpath(esperado)):
            raise RuntimeError(f"Auditoria visual exige {variavel} dentro da raiz temporária.")
    if not _mesmo_caminho(os.path.dirname(os.environ["OFP_DB_PATH"]), str(raiz_temp)):
        raise RuntimeError("Banco visual fora da raiz temporária autorizada.")

    _visual_raiz = os.path.realpath(raiz_temp)
    sys.addaudithook(_auditar)
    _visual_ativo = True
    return True


def _permitir(nome):
    def decorar(funcao):
        @functools.wraps(funcao)
        def executar(*args, **kwargs):
            if _visual_ativo:
                raise PermissionError("Ação externa indisponível no modo de auditoria visual.")
            if not _ativo:
                return funcao(*args, **kwargs)
            anterior = getattr(_local, nome, False)
            setattr(_local, nome, True)
            try:
                return funcao(*args, **kwargs)
            finally:
                setattr(_local, nome, anterior)
        return executar
    return decorar


rede_tecnica = _permitir("rede_tecnica")
navegador_usuario = _permitir("navegador_usuario")
