"""Pastas locais e independentes de computador para artefatos fiscais."""

from __future__ import annotations

import os
from pathlib import Path


_PASTAS = (
    "entrada",
    "respostas",
    "xml/gerados",
    "xml/autorizados",
    "xml/rejeitados",
    "xml/pendentes",
    "protocolos",
    "danfe",
    "logs",
    "estado",
)


def resolver_pastas_fiscais(diretorio_base: str | os.PathLike[str]) -> dict[str, Path]:
    """Cria e retorna pastas relativas à instalação/diretório escolhido pelo FRS.

    A função não grava dados de venda, credenciais ou documentos. É apropriada
    para ser chamada apenas após o usuário configurar a integração fiscal.
    """
    base = Path(diretorio_base).expanduser().resolve() / "fiscais"
    resultado: dict[str, Path] = {"raiz": base}
    for nome in _PASTAS:
        caminho = base / nome
        caminho.mkdir(parents=True, exist_ok=True)
        resultado[nome.replace("/", "_")] = caminho
    return resultado
