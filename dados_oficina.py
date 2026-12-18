# -*- coding: utf-8 -*-
"""Utilitarios para leitura dos dados institucionais da oficina.

Este modulo e utilizado pelo PDV para preencher comprovantes e XMLs.
"""

from __future__ import annotations

from config import get_db_connection


def obter_dados_oficina() -> dict:
    """Retorna dados da oficina com fallback seguro.

    Estrutura retornada:
    - nome_oficina
    - cnpj_oficina
    - endereco_oficina
    - telefone_oficina
    - chave_pix
    - logo_path
    - logo_patrocinador_path
    - modalidade_emissao: 'acbr' (COM CERTIFICADO DIGITAL) ou 'portais' (SEM CERTIFICADO DIGITAL)
    """
    dados_padrao = {
        "nome_oficina": "OFICINA DE PESCA",
        "cnpj_oficina": "",
        "endereco_oficina": "",
        "telefone_oficina": "",
        "chave_pix": "",
        "logo_path": "",
        "logo_patrocinador_path": "",
        "modalidade_emissao": "portais",
    }

    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT
                    COALESCE(nome_oficina, ''),
                    COALESCE(cnpj_oficina, ''),
                    COALESCE(endereco_oficina, ''),
                    COALESCE(telefone_oficina, ''),
                    COALESCE(chave_pix, ''),
                    COALESCE(logo_path, ''),
                    COALESCE(logo_patrocinador_path, ''),
                    COALESCE(modalidade_emissao, 'portais')
                FROM dados_oficina
                WHERE id = 1
                LIMIT 1
                """
            )
            row = cursor.fetchone()
            if not row:
                return dados_padrao

            return {
                "nome_oficina": str(row[0] or "").strip() or dados_padrao["nome_oficina"],
                "cnpj_oficina": str(row[1] or "").strip(),
                "endereco_oficina": str(row[2] or "").strip(),
                "telefone_oficina": str(row[3] or "").strip(),
                "chave_pix": str(row[4] or "").strip(),
                "logo_path": str(row[5] or "").strip(),
                "logo_patrocinador_path": str(row[6] or "").strip(),
                "modalidade_emissao": str(row[7] or "portais").strip().lower(),
            }
    except Exception:
        return dados_padrao


def obter_modalidade_emissao() -> str:
    """Retorna a modalidade de emissao fiscal configurada.
    
    Retorna:
    - 'acbr': COM CERTIFICADO DIGITAL (usa ACBr com certificado digital)
    - 'portais': SEM CERTIFICADO DIGITAL (usa portais oficiais)
    """
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COALESCE(modalidade_emissao, 'portais') FROM dados_oficina WHERE id = 1 LIMIT 1"
            )
            row = cursor.fetchone()
            if row and row[0]:
                return str(row[0]).strip().lower()
    except Exception:
        pass
    return "portais"


def _shell_execute_w(url: str) -> int:
    """Abre a URL via ShellExecuteW (associação do navegador padrão do Windows).

    Retorna o código do ShellExecute: valores > 32 indicam requisição aceita
    pelo sistema; <= 32 indicam falha.
    """
    import ctypes

    return int(ctypes.windll.shell32.ShellExecuteW(None, "open", url, None, None, 1))


def _os_startfile(url: str) -> None:
    """Fallback Windows: os.startfile (usou a associação padrão do SO)."""
    import os

    os.startfile(url)  # type: ignore[attr-defined]


def _webbrowser_open(url: str) -> bool:
    """Último fallback: módulo webbrowser do Python."""
    import webbrowser

    return bool(webbrowser.open(url, new=2))


def _abrir_navegador_externo(url: str) -> tuple[bool, str]:
    """Abre a URL no navegador padrão do Windows com detecção de aceitação.

    Ordem: ShellExecuteW (código > 32 = aceito) -> os.startfile -> webbrowser.
    Os fallbacks só rodam após falha DEFINITIVA da etapa anterior, para não
    abrir vários navegadores/abas. Retorna (ok, detalhe_tecnico). Só retorna
    True quando alguma etapa foi aceita pelo sistema.
    """
    detalhes: list[str] = []
    try:
        codigo = _shell_execute_w(url)
        if codigo > 32:
            return True, f"ShellExecuteW aceito (código {codigo})"
        detalhes.append(f"ShellExecuteW retornou {codigo} (<= 32)")
    except Exception as exc:  # type: ignore[name-defined]
        detalhes.append(f"ShellExecuteW erro: {exc}")
    try:
        _os_startfile(url)
        return True, "os.startfile aceito"
    except Exception as exc:
        detalhes.append(f"os.startfile erro: {exc}")
    try:
        if _webbrowser_open(url):
            return True, "webbrowser.open aceito"
        detalhes.append("webbrowser.open retornou False")
    except Exception as exc:
        detalhes.append(f"webbrowser.open erro: {exc}")
    return False, "; ".join(detalhes) if detalhes else "todas as tentativas falharam"


def abrir_portal_oficial(url: str, titulo: str, passo_a_passo: str, url_manual: str | None = None) -> bool:
    """Abre um portal oficial no navegador padrão do Windows, de forma confiável.

    Usa ``_abrir_navegador_externo`` (ShellExecuteW/os.startfile/webbrowser) e
    só informa sucesso após a aceitação pelo sistema. Em falha total, registra
    o motivo técnico e mostra erro honesto com o endereço para acesso manual.
    Não abre várias janelas: fallback só após falha definitiva.

    Retorna True quando a abertura foi aceita pelo sistema.
    """
    import logging
    from tkinter import messagebox

    url_manual = url_manual or url
    ok, detalhe = _abrir_navegador_externo(url)
    if ok:
        messagebox.showinfo(
            titulo,
            f"Navegador aberto:\n{url}\n\n{passo_a_passo}",
        )
        return True

    logging.getLogger("oficina").error("Falha ao abrir portal %s: %s", url, detalhe)
    messagebox.showerror(
        "Erro ao abrir portal oficial",
        "Não foi possível abrir o navegador padrão do sistema.\n\n"
        f"Motivo técnico: {detalhe}\n\n"
        f"Acesse manualmente: {url_manual}",
    )
    return False
