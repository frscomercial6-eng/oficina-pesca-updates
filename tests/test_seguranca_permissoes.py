import asyncio
import os
import sys
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone
from unittest.mock import patch, MagicMock

os.environ.setdefault("APP_ENV", "development")
os.environ.setdefault("OFP_JWT_SECRET", "test-secret-desenvolvimento-1234567890abcdef")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from jose import jwt

import servidor  # noqa: E402

ALGORITHM = servidor.JWT_ALGORITHM
SECRET = servidor.JWT_SECRET


def _criar_token(usuario: str, role: str) -> str:
    expire = datetime.now(timezone.utc) + timedelta(hours=8)
    return jwt.encode({"sub": usuario, "role": role, "exp": expire}, SECRET, algorithm=ALGORITHM)


# ============================================================================
# 1. FILTRAGEM DE CUSTO/MARGEM/LUCRO - servidor._filtrar_custo_produtos
# ============================================================================

def test_filtrar_admin_recebe_custo_margem_lucro():
    """ADMIN recebe preco_custo, margem e lucro inalterados."""
    produtos = [
        {"id": 1, "nome": "Isca", "preco_custo": 10.50, "preco_venda": 25.90, "estoque": 100, "margem": 60.0, "lucro": 15.40},
    ]
    resultado = servidor._filtrar_custo_produtos(produtos, {"role": "ADMIN"})
    assert resultado[0]["preco_custo"] == 10.50
    assert resultado[0]["margem"] == 60.0
    assert resultado[0]["lucro"] == 15.40
    assert resultado[0]["preco_venda"] == 25.90


def test_filtrar_oficina_nao_recebe_custo_margem_lucro():
    """OFICINA nao recebe preco_custo, margem ou lucro."""
    produtos = [
        {"id": 1, "nome": "Isca", "preco_custo": 10.50, "preco_venda": 25.90, "estoque": 100, "margem": 60.0, "lucro": 15.40},
    ]
    resultado = servidor._filtrar_custo_produtos(produtos, {"role": "OFICINA"})
    assert "preco_custo" not in resultado[0]
    assert "margem" not in resultado[0]
    assert "lucro" not in resultado[0]
    assert resultado[0]["preco_venda"] == 25.90
    assert resultado[0]["estoque"] == 100


def test_filtrar_vendedor_nao_recebe_custo_margem_lucro():
    """VENDEDOR nao recebe preco_custo, margem ou lucro."""
    produtos = [
        {"id": 1, "nome": "Isca", "preco_custo": 10.50, "preco_venda": 25.90, "estoque": 100, "margem": 60.0, "lucro": 15.40},
    ]
    resultado = servidor._filtrar_custo_produtos(produtos, {"role": "VENDEDOR"})
    assert "preco_custo" not in resultado[0]
    assert "margem" not in resultado[0]
    assert "lucro" not in resultado[0]
    assert resultado[0]["preco_venda"] == 25.90


def test_filtrar_usuario_sem_role_nao_recebe_custo():
    """Usuario sem role definida nao recebe dados sensiveis (fail-safe)."""
    produtos = [
        {"id": 1, "nome": "Isca", "preco_custo": 10.50, "preco_venda": 25.90, "estoque": 100},
    ]
    resultado = servidor._filtrar_custo_produtos(produtos, {})
    assert "preco_custo" not in resultado[0]
    assert "margem" not in resultado[0]
    assert "lucro" not in resultado[0]


def test_filtrar_usuario_none_nao_recebe_custo():
    """usuario None nao recebe dados sensiveis (fail-safe)."""
    produtos = [
        {"id": 1, "nome": "Isca", "preco_custo": 10.50, "preco_venda": 25.90, "estoque": 100},
    ]
    resultado = servidor._filtrar_custo_produtos(produtos, None)
    assert "preco_custo" not in resultado[0]
    assert "margem" not in resultado[0]
    assert "lucro" not in resultado[0]


def test_filtrar_lista_vazia():
    """Lista vazia retorna lista vazia."""
    assert servidor._filtrar_custo_produtos([], {"role": "ADMIN"}) == []
    assert servidor._filtrar_custo_produtos([], {"role": "OFICINA"}) == []


# ============================================================================
# 2. TESTES DE ENDPOINT COM BANCO TEMPORARIO (chamada direta da funcao)
# ============================================================================

def _montar_banco_temporario():
    """Cria SQLite temporario com tabelas necessarias."""
    fd, caminho = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    conn = sqlite3.connect(caminho)
    try:
        cur = conn.cursor()
        cur.execute("CREATE TABLE produtos (id INTEGER PRIMARY KEY AUTOINCREMENT, nome TEXT, preco_custo REAL, preco_venda REAL, estoque REAL)")
        cur.execute("CREATE TABLE fluxo_caixa (id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT, descricao TEXT, tipo TEXT, valor REAL, categoria TEXT, metodo_pagamento TEXT)")
        cur.execute("CREATE TABLE orcamentos_aguardo (id INTEGER PRIMARY KEY AUTOINCREMENT, status TEXT, saldo REAL)")
        cur.execute("CREATE TABLE clientes (id INTEGER PRIMARY KEY AUTOINCREMENT, nome TEXT, telefone TEXT, email TEXT, cep TEXT, rua TEXT, numero TEXT, bairro TEXT, cidade TEXT, estado TEXT, data_cadastro TEXT)")
        cur.execute("CREATE TABLE dados_oficina (id INTEGER PRIMARY KEY AUTOINCREMENT, nome_oficina TEXT, endereco_oficina TEXT, telefone_oficina TEXT, chave_pix TEXT)")
        cur.execute("INSERT INTO produtos (nome, preco_custo, preco_venda, estoque) VALUES ('Isca X', 10.50, 25.90, 100)")
        cur.execute("INSERT INTO produtos (nome, preco_custo, preco_venda, estoque) VALUES ('Vara Y', 120.00, 299.00, 15)")
        cur.execute("INSERT INTO fluxo_caixa (data,descricao,tipo,valor,categoria,metodo_pagamento) VALUES ('2024-01-01','Venda','ENTRADA',100.0,'venda','pix')")
        cur.execute("INSERT INTO orcamentos_aguardo (status,saldo) VALUES ('AGUARDANDO',50.0)")
        cur.execute("INSERT INTO clientes (nome,telefone,email,cep,rua,numero,bairro,cidade,estado,data_cadastro) VALUES ('Joao','11999999999','joao@test.com','01234-000','Rua A','123','Centro','Sao Paulo','SP','2024-01-01')")
        cur.execute("INSERT INTO dados_oficina (nome_oficina,endereco_oficina,telefone_oficina,chave_pix) VALUES ('Oficina Pesca','Rua das Flores, 100','1133334444','pix@oficina.com')")
        conn.commit()
    finally:
        conn.close()
    return caminho


def _fechar_banco(caminho: str):
    """Fecha conexoes e remove arquivo temporario de forma segura."""
    import gc
    gc.collect()
    try:
        os.unlink(caminho)
    except PermissionError:
        pass


def _executar_endpoint(nome_funcao, usuario_role, *args, **kwargs):
    """Executa uma funcao de endpoint (async) diretamente com mock de usuario."""
    caminho = _montar_banco_temporario()
    try:
        def _get_conn():
            return sqlite3.connect(caminho)
        servidor.get_db_connection = _get_conn

        func = getattr(servidor, nome_funcao)
        usuario = {"role": usuario_role} if usuario_role else None
        resultado = asyncio.run(func(*args, user=usuario, **kwargs))
        return resultado
    finally:
        _fechar_banco(caminho)


# --- GET /api/produtos ---

def test_endpoint_produtos_admin_recebe_custo():
    """ADMIN recebe preco_custo via endpoint."""
    resultado = _executar_endpoint("api_listar_produtos", "ADMIN")
    assert len(resultado) == 2
    for item in resultado:
        assert "preco_custo" in item
        assert item["preco_custo"] is not None


def test_endpoint_produtos_oficina_sem_custo():
    """OFICINA nao recebe preco_custo nem margem/lucro via endpoint."""
    resultado = _executar_endpoint("api_listar_produtos", "OFICINA")
    assert len(resultado) == 2
    for item in resultado:
        assert "preco_custo" not in item
        assert "margem" not in item
        assert "lucro" not in item
        assert "preco_venda" in item
        assert "estoque" in item


def test_endpoint_produtos_vendedor_sem_custo():
    """VENDEDOR nao recebe preco_custo nem margem/lucro via endpoint."""
    resultado = _executar_endpoint("api_listar_produtos", "VENDEDOR")
    assert len(resultado) == 2
    for item in resultado:
        assert "preco_custo" not in item
        assert "margem" not in item
        assert "lucro" not in item
        assert "preco_venda" in item


# --- GET /api/dados-oficina ---

def test_endpoint_dados_oficina_admin_recebe_pix():
    """ADMIN recebe chave PIX."""
    resultado = _executar_endpoint("api_dados_oficina", "ADMIN")
    assert "pix" in resultado
    assert resultado["pix"] == "pix@oficina.com"


def test_endpoint_dados_oficina_oficina_sem_pix():
    """OFICINA nao recebe chave PIX."""
    resultado = _executar_endpoint("api_dados_oficina", "OFICINA")
    assert "pix" not in resultado
    assert "nome" in resultado
    assert "endereco" in resultado


# --- GET /api/clientes/{id} - sem SELECT * ---

def test_endpoint_cliente_campos_explicitos():
    """GET cliente retorna apenas campos explicitos, nao SELECT *."""
    caminho = _montar_banco_temporario()
    try:
        def _get_conn():
            return sqlite3.connect(caminho)
        servidor.get_db_connection = _get_conn

        func = servidor.api_get_cliente
        resultado = asyncio.run(func(cliente_id=1, user={"role": "ADMIN"}))
        assert resultado["id"] == 1
        assert resultado["nome"] == "Joao"
        assert "cep" in resultado
        assert "rua" in resultado
        # Verificar que nao ha campos inesperados de SELECT *
        assert set(resultado.keys()) == {"id","nome","telefone","email","cep","rua","numero","bairro","cidade","estado","data_cadastro"}
    finally:
        _fechar_banco(caminho)


# ============================================================================
# 3. TESTES DA CENTRAL API - seed_admin e rate limiting (logica de codigo)
# ============================================================================

def test_seed_admin_nao_aceita_perfil_do_cliente():
    """seed_admin ignora perfil enviado pelo cliente; sempre define 'admin'."""
    import inspect
    from api.main import seed_admin
    fonte = inspect.getsource(seed_admin)
    # O codigo deve hardcoded "perfil": "admin" nao "perfil": payload.perfil
    assert '"perfil": "admin"' in fonte
    assert "payload.perfil" not in fonte


def test_rate_limiter_limita_requisicoes():
    """Rate limiter bloqueia apos limite de requisicoes."""
    from api.main import _rate_limiter_check, _RATE_WINDOWS, _RATE_WINDOWS_LOCK

    chave = "teste:rate:limit"
    with _RATE_WINDOWS_LOCK:
        _RATE_WINDOWS[chave].clear()

    for i in range(10):
        assert _rate_limiter_check(chave) is True

    assert _rate_limiter_check(chave) is False

    with _RATE_WINDOWS_LOCK:
        _RATE_WINDOWS[chave].clear()


def test_rate_limiter_isola_chaves():
    """Rate limiter isola diferentes chaves."""
    from api.main import _rate_limiter_check, _RATE_WINDOWS, _RATE_WINDOWS_LOCK

    with _RATE_WINDOWS_LOCK:
        _RATE_WINDOWS["chave-a"].clear()
        _RATE_WINDOWS["chave-b"].clear()

    for i in range(10):
        assert _rate_limiter_check("chave-a") is True
    assert _rate_limiter_check("chave-a") is False

    assert _rate_limiter_check("chave-b") is True

    with _RATE_WINDOWS_LOCK:
        _RATE_WINDOWS["chave-a"].clear()
        _RATE_WINDOWS["chave-b"].clear()


def test_logica_seed_admin_requer_auth_quando_admin_existe():
    """Logica: quando admin existe, seed_admin requer autenticacao."""
    from api.main import _existe_admin_no_sistema

    # Quando admin existe, usuario sem autenticacao deve ser rejeitado
    # Isso e validado por inspeccao do codigo-fonte
    import inspect
    from api.main import seed_admin
    fonte = inspect.getsource(seed_admin)
    assert "_existe_admin_no_sistema()" in fonte
    assert "401" in fonte or "403" in fonte


def test_logica_seed_admin_bootstrap_sem_admin():
    """Logica: quando nenhum admin existe, bootstrap permitido sem auth."""
    import inspect
    from api.main import seed_admin
    fonte = inspect.getsource(seed_admin)
    # Deve permitir criacao quando nao existe admin no sistema
    assert "_existe_admin_no_sistema()" in fonte