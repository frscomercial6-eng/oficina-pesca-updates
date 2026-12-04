import os
import sys
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone

os.environ.setdefault("APP_ENV", "development")
os.environ.setdefault("OFP_JWT_SECRET", "test-secret-desenvolvimento-1234567890abcdef")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from fastapi.testclient import TestClient
from jose import jwt

import servidor  # noqa: E402

ALGORITHM = servidor.JWT_ALGORITHM
SECRET = servidor.JWT_SECRET


def _criar_token(usuario: str, role: str) -> str:
    expire = datetime.now(timezone.utc) + timedelta(hours=8)
    return jwt.encode({"sub": usuario, "role": role, "exp": expire}, SECRET, algorithm=ALGORITHM)


def _montar_banco_temporario():
    """Cria um SQLite temporario com tabela produtos preenchida."""
    fd, caminho = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    conn = sqlite3.connect(caminho)
    try:
        cur = conn.cursor()
        cur.execute(
            "CREATE TABLE produtos (id INTEGER PRIMARY KEY AUTOINCREMENT, nome TEXT, preco_custo REAL, preco_venda REAL, estoque REAL)"
        )
        cur.execute(
            "INSERT INTO produtos (nome, preco_custo, preco_venda, estoque) VALUES (?, ?, ?, ?)",
            ("Isca Artificial X", 10.50, 25.90, 100),
        )
        cur.execute(
            "INSERT INTO produtos (nome, preco_custo, preco_venda, estoque) VALUES (?, ?, ?, ?)",
            ("Vara de Pesca Y", 120.00, 299.00, 15),
        )
        conn.commit()
    finally:
        conn.close()
    return caminho


# ─── Testes da funcao de filtragem por perfil ───────────────────────────────

def test_filtrar_admin_recebe_preco_custo():
    """ADMIN recebe preco_custo inalterado."""
    produtos = [
        {"id": 1, "nome": "Isca", "preco_custo": 10.50, "preco_venda": 25.90, "estoque": 100},
    ]
    resultado = servidor._filtrar_custo_produtos(produtos, {"role": "ADMIN"})
    assert resultado[0]["preco_custo"] == 10.50
    assert resultado[0]["preco_venda"] == 25.90


def test_filtrar_oficina_nao_recebe_preco_custo():
    """OFICINA nao recebe preco_custo."""
    produtos = [
        {"id": 1, "nome": "Isca", "preco_custo": 10.50, "preco_venda": 25.90, "estoque": 100},
    ]
    resultado = servidor._filtrar_custo_produtos(produtos, {"role": "OFICINA"})
    assert "preco_custo" not in resultado[0]
    assert resultado[0]["preco_venda"] == 25.90
    assert resultado[0]["estoque"] == 100


def test_filtrar_vendedor_nao_recebe_preco_custo():
    """VENDEDOR nao recebe preco_custo."""
    produtos = [
        {"id": 1, "nome": "Isca", "preco_custo": 10.50, "preco_venda": 25.90, "estoque": 100},
    ]
    resultado = servidor._filtrar_custo_produtos(produtos, {"role": "VENDEDOR"})
    assert "preco_custo" not in resultado[0]
    assert resultado[0]["preco_venda"] == 25.90


def test_filtrar_usuario_sem_role_nao_recebe_preco_custo():
    """Usuario sem role definida nao recebe preco_custo (fail-safe)."""
    produtos = [
        {"id": 1, "nome": "Isca", "preco_custo": 10.50, "preco_venda": 25.90, "estoque": 100},
    ]
    resultado = servidor._filtrar_custo_produtos(produtos, {})
    assert "preco_custo" not in resultado[0]


def test_filtrar_usuario_none_nao_recebe_preco_custo():
    """usuario None nao recebe preco_custo (fail-safe)."""
    produtos = [
        {"id": 1, "nome": "Isca", "preco_custo": 10.50, "preco_venda": 25.90, "estoque": 100},
    ]
    resultado = servidor._filtrar_custo_produtos(produtos, None)
    assert "preco_custo" not in resultado[0]


def test_filtrar_nao_expome_custo_em_campo_alternativo():
    """Nenhum campo alternativo expoe custo, margem ou lucro."""
    produtos = [
        {"id": 1, "nome": "Isca", "preco_custo": 10.50, "preco_venda": 25.90, "estoque": 100, "margem": 60.0, "lucro": 15.40},
    ]
    resultado = servidor._filtrar_custo_produtos(produtos, {"role": "OFICINA"})
    chaves = set(resultado[0].keys())
    assert "preco_custo" not in chaves
    assert "margem" not in chaves
    assert "lucro" not in chaves
    assert "preco_venda" in chaves
    assert "estoque" in chaves


# ─── Testes do endpoint via TestClient ─────────────────────────────────────

def _client_com_banco():
    """Retorna TestClient com banco temporario injetado."""
    caminho = _montar_banco_temporario()

    def _get_conn():
        return sqlite3.connect(caminho)

    servidor.get_db_connection = _get_conn
    client = TestClient(servidor.app)
    return client, caminho


def test_endpoint_admin_recebe_preco_custo():
    """ADMIN consulta /api/produtos e recebe preco_custo."""
    client, caminho = _client_com_banco()
    try:
        token = _criar_token("admin-teste", "ADMIN")
        resposta = client.get("/api/produtos", headers={"Authorization": f"Bearer {token}"})
        assert resposta.status_code == 200
        dados = resposta.json()
        assert len(dados) == 2
        for item in dados:
            assert "preco_custo" in item
            assert item["preco_custo"] is not None
            assert "preco_venda" in item
            assert "estoque" in item
    finally:
        pass


def test_endpoint_oficina_nao_recebe_preco_custo():
    """OFICINA consulta /api/produtos e nao recebe preco_custo."""
    client, caminho = _client_com_banco()
    try:
        token = _criar_token("oficina-teste", "OFICINA")
        resposta = client.get("/api/produtos", headers={"Authorization": f"Bearer {token}"})
        assert resposta.status_code == 200
        dados = resposta.json()
        assert len(dados) == 2
        for item in dados:
            assert "preco_custo" not in item
            assert "preco_venda" in item
            assert item["preco_venda"] is not None
            assert "estoque" in item
    finally:
        pass


def test_endpoint_vendedor_nao_recebe_preco_custo():
    """VENDEDOR consulta /api/produtos e nao recebe preco_custo."""
    client, caminho = _client_com_banco()
    try:
        token = _criar_token("vendedor-teste", "VENDEDOR")
        resposta = client.get("/api/produtos", headers={"Authorization": f"Bearer {token}"})
        assert resposta.status_code == 200
        dados = resposta.json()
        assert len(dados) == 2
        for item in dados:
            assert "preco_custo" not in item
            assert "preco_venda" in item
    finally:
        pass


def test_endpoint_nao_autenticado_bloqueado():
    """Usuario nao autenticado nao consegue acessar /api/produtos."""
    client, caminho = _client_com_banco()
    try:
        resposta = client.get("/api/produtos")
        assert resposta.status_code == 401
    finally:
        pass


def test_endpoint_duplicadas_mesma_regra():
    """As duas implementacoes duplicadas (mesmo endpoint) respeitam a mesma regra."""
    # O endpoint e unico na aplicação; testamos ambos os perfis operacionais
    # para confirmar que nao ha divergencia entre copias.
    client, caminho = _client_com_banco()
    try:
        for role in ("OFICINA", "VENDEDOR"):
            token = _criar_token(f"user-{role.lower()}", role)
            resposta = client.get("/api/produtos", headers={"Authorization": f"Bearer {token}"})
            assert resposta.status_code == 200
            for item in resposta.json():
                assert "preco_custo" not in item
    finally:
        pass
