# -*- coding: utf-8 -*-
"""
Abre diretamente o menu principal, sem passar pela autenticação do login.
Uso: python abrir_sistema.py
"""

import os
import traceback


def _preparar_ambiente_visual():
    """Confina configurações e dados de runtime ao diretório temporário visual."""
    import tempfile
    from pathlib import Path

    temp_base = Path(tempfile.gettempdir()).resolve()
    raiz = (temp_base / "FRS_Oficina_Visual_Audit").resolve()
    if not raiz.is_relative_to(temp_base):
        raise RuntimeError("Raiz visual fora da pasta temporária do sistema.")

    prefixos_sensiveis = ("GOOGLE_", "FIREBASE_", "SUPABASE_", "INFINITEPAY_")
    nomes_sensiveis = {
        "GEMINI_API_KEY",
        "FRS_APPS_SCRIPT_ENDPOINT",
        "OFP_LICENCA_SECRET",
        "OFP_VALIDACAO_ISOLADA",
        "GOOGLE_APPLICATION_CREDENTIALS",
    }
    for nome in tuple(os.environ):
        if (
            nome in nomes_sensiveis
            or nome.startswith(prefixos_sensiveis)
            or (nome.startswith("OFP_") and nome != "OFP_VISUAL_AUDIT")
        ):
            os.environ.pop(nome, None)

    pastas = {
        "APPDATA": raiz / "APPDATA",
        "LOCALAPPDATA": raiz / "LOCALAPPDATA",
        "TEMP": raiz / "TEMP",
        "TMP": raiz / "TEMP",
        "USERPROFILE": raiz / "USERPROFILE",
        "HOME": raiz / "HOME",
        "XDG_CONFIG_HOME": raiz / "XDG_CONFIG_HOME",
        "XDG_CACHE_HOME": raiz / "XDG_CACHE_HOME",
        "XDG_DATA_HOME": raiz / "XDG_DATA_HOME",
    }
    for caminho in pastas.values():
        caminho.mkdir(parents=True, exist_ok=True)

    os.environ["OFP_VISUAL_AUDIT_ROOT"] = str(raiz)
    os.environ["OFP_VISUAL_AUDIT_TEMP_BASE"] = str(temp_base)
    os.environ["OFP_DB_PATH"] = str(raiz / "oficina_visual.db")
    os.environ["OFICINA_LOCALE"] = "pt_BR"
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    import sys

    sys.dont_write_bytecode = True
    for nome, caminho in pastas.items():
        os.environ[nome] = str(caminho)
    tempfile.tempdir = str(pastas["TEMP"])
    return raiz


def _popular_dados_visuais(config):
    """Insere registros fictícios em um banco isolado e identificado."""
    import json
    from datetime import datetime

    caminho_db = os.path.realpath(config.CAMINHO_BANCO)
    raiz = os.path.realpath(os.environ["OFP_VISUAL_AUDIT_ROOT"])
    if os.path.commonpath((caminho_db, raiz)) != raiz:
        raise RuntimeError("O banco visual foi resolvido fora da raiz isolada.")

    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT valor FROM configuracoes "
            "WHERE chave = 'visual_audit_synthetic_v1'"
        )
        marcador = cur.fetchone()
        if marcador:
            if str(marcador[0]) != "1":
                raise RuntimeError(
                    "Banco visual existente não reconhecido; não será carregado."
                )
            cur.execute(
                "SELECT id, cliente, valor_total, sinal, saldo, status, "
                "dados_adicionais FROM orcamentos_aguardo ORDER BY id"
            )
            ordens = cur.fetchall()
            esperado = [
                (990001, "Cliente Fictício A", 395.0, 180.0, 215.0,
                 "APROVADO", "AUDITORIA VISUAL"),
                (990002, "Cliente Fictício B", 250.0, 70.0, 180.0,
                 "FINALIZADO", "AUDITORIA VISUAL"),
            ]
            if ordens != esperado:
                raise RuntimeError(
                    "Banco visual alterado ou com dados não reconhecidos; recusado."
                )
            for tabela, quantidade in (
                ("clientes", 0), ("ordens_servico", 0), ("fluxo_caixa", 2)
            ):
                cur.execute(f"SELECT COUNT(*) FROM {tabela}")
                if int(cur.fetchone()[0]) != quantidade:
                    raise RuntimeError(
                        "Banco visual contém registros adicionais; recusado."
                    )
            cur.execute(
                "SELECT descricao, tipo, valor, categoria, metodo_pagamento "
                "FROM fluxo_caixa ORDER BY id"
            )
            recebimentos = cur.fetchall()
            esperado_recebimentos = [
                ("Sinal fictício O.S. 990001", "ENTRADA", 180.0, "OS", "PIX"),
                ("Sinal fictício O.S. 990002", "ENTRADA", 70.0, "OS", "DINHEIRO"),
            ]
            if recebimentos != esperado_recebimentos:
                raise RuntimeError(
                    "Histórico financeiro visual alterado; banco recusado."
                )
            return

        cur.execute(
            "SELECT COUNT(*) FROM sqlite_master "
            "WHERE type='table' AND name='orcamentos_aguardo'"
        )
        if not cur.fetchone()[0]:
            raise RuntimeError("Estrutura local do banco visual não foi inicializada.")
        for tabela in ("clientes", "orcamentos_aguardo", "ordens_servico", "fluxo_caixa"):
            cur.execute(f"SELECT COUNT(*) FROM {tabela}")
            if int(cur.fetchone()[0]):
                raise RuntimeError(
                    "Banco visual contém conteúdo inesperado; não será reaproveitado."
                )

        agora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        itens_395 = json.dumps(
            [
                {"descricao": "Revisão fictícia", "quantidade": 1, "valor": 360.0},
                {"descricao": "Peça de demonstração", "quantidade": 1, "valor": 35.0},
            ],
            ensure_ascii=False,
        )
        itens_250 = json.dumps(
            [{"descricao": "Manutenção fictícia", "quantidade": 1, "valor": 250.0}],
            ensure_ascii=False,
        )
        cur.executemany(
            """INSERT INTO orcamentos_aguardo
               (id, cliente, telefone_cliente_whatsapp, equipamento, defeito,
                valor_total, sinal, saldo, status, data, itens_detalhes,
                dados_adicionais, status_entrega, data_finalizacao, data_entrega)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (990001, "Cliente Fictício A", "(11) 90000-0001",
                 "Motor de popa demo", "Falha simulada", 395.0, 180.0,
                 215.0, "APROVADO", agora, itens_395, "AUDITORIA VISUAL",
                 "PENDENTE", "Vazio", "Vazio"),
                (990002, "Cliente Fictício B", "(11) 90000-0002",
                 "Carretilha demo", "Ruído simulado", 250.0, 70.0,
                 180.0, "FINALIZADO", agora, itens_250, "AUDITORIA VISUAL",
                 "PENDENTE", agora, "Vazio"),
            ],
        )
        cur.executemany(
            """INSERT INTO fluxo_caixa
               (data, descricao, tipo, valor, categoria, metodo_pagamento)
               VALUES (?, ?, ?, ?, ?, ?)""",
            [
                (agora, "Sinal fictício O.S. 990001", "ENTRADA", 180.0, "OS", "PIX"),
                (agora, "Sinal fictício O.S. 990002", "ENTRADA", 70.0, "OS", "DINHEIRO"),
            ],
        )
        cur.execute(
            "INSERT INTO configuracoes (chave, valor) "
            "VALUES ('visual_audit_synthetic_v1', '1')"
        )
        conn.commit()


def _abrir_visual():
    _preparar_ambiente_visual()
    import rede_validacao

    if not rede_validacao.iniciar_auditoria_visual():
        raise RuntimeError("Ativação explícita da auditoria visual não confirmada.")
    caminho_db = os.environ["OFP_DB_PATH"]
    if os.path.exists(caminho_db):
        import sqlite3

        uri = "file:" + caminho_db.replace("\\", "/") + "?mode=ro"
        with sqlite3.connect(uri, uri=True) as check:
            try:
                marcador = check.execute(
                    "SELECT valor FROM configuracoes "
                    "WHERE chave='visual_audit_synthetic_v1'"
                ).fetchone()
            except sqlite3.Error as exc:
                raise RuntimeError(
                    "Banco existente sem marcador sintético; recusado."
                ) from exc
        if not marcador or str(marcador[0]) != "1":
            raise RuntimeError(
                "Banco existente não reconhecido como visual sintético; recusado."
            )
    import config

    config.inicializar_banco()
    _popular_dados_visuais(config)
    import menu

    menu.iniciar_sistema(usuario="AUDITORIA VISUAL", role="ADMIN", senha_login="")


def main():
    if os.environ.get("OFP_VISUAL_AUDIT") == "1":
        try:
            _abrir_visual()
        except Exception as exc:
            raiz = os.environ.get("OFP_VISUAL_AUDIT_ROOT", "<raiz não preparada>")
            print(f"Erro ao abrir modo de auditoria visual em {raiz}: {exc}")
            traceback.print_exc()
            raise
        return

    try:
        import rede_validacao
        rede_validacao.iniciar_se_solicitado()
        import config
        config.inicializar_banco()

        import menu
        # Perfil ADMIN para liberar todos os modulos durante homologacao.
        menu.iniciar_sistema(usuario="HOMOLOG", role="ADMIN", senha_login="")
    except Exception as exc:
        print(f"Erro ao abrir menu direto: {exc}")
        traceback.print_exc()
        raise


if __name__ == "__main__":
    main()
