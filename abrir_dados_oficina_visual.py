# -*- coding: utf-8 -*-
"""
Abrir FRS Oficina em modo de auditoria visual com a tela Dados da Oficina visivel.
Uso: python abrir_dados_oficina_visual.py
"""

import os
import sys
import traceback


def _preparar_ambiente_visual():
    import tempfile
    from pathlib import Path

    temp_base = Path(tempfile.gettempdir()).resolve()
    raiz = (temp_base / "FRS_Oficina_Visual_Audit").resolve()
    if not raiz.is_relative_to(temp_base):
        raise RuntimeError("Raiz visual fora da pasta temporaria do sistema.")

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

    os.environ["OFP_VISUAL_AUDIT"] = "1"
    os.environ["OFP_VISUAL_AUDIT_ROOT"] = str(raiz)
    os.environ["OFP_VISUAL_AUDIT_TEMP_BASE"] = str(temp_base)
    os.environ["OFP_DB_PATH"] = str(raiz / "oficina_visual.db")
    os.environ["OFICINA_LOCALE"] = "pt_BR"
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    sys.dont_write_bytecode = True
    for nome, caminho in pastas.items():
        os.environ[nome] = str(caminho)
    tempfile.tempdir = str(pastas["TEMP"])
    return raiz


def _popular_dados_visuais(config):
    import json
    from datetime import datetime

    caminho_db = os.path.realpath(config.CAMINHO_BANCO)
    raiz = os.path.realpath(os.environ["OFP_VISUAL_AUDIT_ROOT"])
    if os.path.commonpath((caminho_db, raiz)) != raiz:
        raise RuntimeError("Banco visual fora da raiz isolada.")

    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT valor FROM configuracoes WHERE chave = 'visual_audit_synthetic_v1'")
        marcador = cur.fetchone()
        if marcador:
            if str(marcador[0]) != "1":
                raise RuntimeError("Banco visual existente sem marcador sintetico.")
            return

        cur.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='orcamentos_aguardo'"
        )
        if not cur.fetchone()[0]:
            raise RuntimeError("Estrutura local do banco visual nao inicializada.")
        for tabela in ("clientes", "orcamentos_aguardo", "ordens_servico", "fluxo_caixa"):
            cur.execute(f"SELECT COUNT(*) FROM {tabela}")
            if int(cur.fetchone()[0]):
                raise RuntimeError(f"Conteudo inesperado em {tabela}.")

        agora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        itens_395 = json.dumps(
            [
                {"descricao": "Revisao ficticia", "quantidade": 1, "valor": 360.0},
                {"descricao": "Peca de demonstracao", "quantidade": 1, "valor": 35.0},
            ],
            ensure_ascii=False,
        )
        itens_250 = json.dumps(
            [{"descricao": "Manutencao ficticia", "quantidade": 1, "valor": 250.0}],
            ensure_ascii=False,
        )
        cur.executemany(
            """INSERT INTO orcamentos_aguardo
               (id, cliente, telefone_cliente_whatsapp, equipamento, defeito,
                valor_total, sinal, saldo, status, data, itens_detalhes,
                dados_adicionais, status_entrega, data_finalizacao, data_entrega)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (990001, "Cliente Ficticio A", "(11) 90000-0001",
                 "Motor de popa demo", "Falha simulada", 395.0, 180.0,
                 215.0, "APROVADO", agora, itens_395, "AUDITORIA VISUAL",
                 "PENDENTE", "Vazio", "Vazio"),
                (990002, "Cliente Ficticio B", "(11) 90000-0002",
                 "Carretilha demo", "Ruido simulado", 250.0, 70.0,
                 180.0, "FINALIZADO", agora, itens_250, "AUDITORIA VISUAL",
                 "PENDENTE", agora, "Vazio"),
            ],
        )
        cur.executemany(
            """INSERT INTO fluxo_caixa
               (data, descricao, tipo, valor, categoria, metodo_pagamento)
               VALUES (?, ?, ?, ?, ?, ?)""",
            [
                (agora, "Sinal ficticio O.S. 990001", "ENTRADA", 180.0, "OS", "PIX"),
                (agora, "Sinal ficticio O.S. 990002", "ENTRADA", 70.0, "OS", "DINHEIRO"),
            ],
        )
        cur.execute(
            "INSERT INTO configuracoes (chave, valor) "
            "VALUES ('visual_audit_synthetic_v1', '1')"
        )
        conn.commit()


def main():
    if os.environ.get("OFP_VISUAL_AUDIT") != "1":
        os.environ["OFP_VISUAL_AUDIT"] = "1"

    _preparar_ambiente_visual()

    import rede_validacao
    if not rede_validacao.iniciar_auditoria_visual():
        raise RuntimeError("Ativacao da auditoria visual nao confirmada.")

    import config
    config.inicializar_banco()
    _popular_dados_visuais(config)

    import menu

    app = menu.FrmMenu(usuario="AUDITORIA VISUAL", role="ADMIN", senha_login="")

    def _abrir_dados_oficina():
        try:
            app.abrir_dados_oficina()
        except Exception:
            traceback.print_exc()

    app.after(3000, _abrir_dados_oficina)
    app.mainloop()


if __name__ == "__main__":
    main()
