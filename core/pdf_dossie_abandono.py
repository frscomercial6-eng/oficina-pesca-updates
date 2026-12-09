# -*- coding: utf-8 -*-
"""Geração do PDF único do dossiê de acompanhamento de abandono (180 dias efetivos).

Parte 1: reproduz a O.S. original completa (cabeçalho oficial igual ao orçamento,
logo à esquerda, nome e dados da oficina, linha divisória, identificação da O.S.,
equipamentos e valores) carregando os dados do banco por id da O.S.

Parte 2: dossiê de acompanhamento com histórico cronológico, comunicações,
prorrogações, decisões, responsáveis e anexos.

Não adiciona dependência externa: usa reportlab (já presente no projeto).
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Any

from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader

from config import CAMINHO_BANCO, get_db_connection, get_logger
from core.acompanhamento_os_service import (
    obter_acompanhamento_os,
    calcular_dias_efetivos,
    listar_anexos_abandono,
    MARCO_TIPOS,
    MARCO_AVISO_75,
    MARCO_ALERTA_90,
    MARCO_LEMBRETE_105,
    MARCO_AVALIACAO_120,
    MARCO_LEMBRETE_135,
    MARCO_LEMBRETE_150,
    MARCO_LEMBRETE_165,
    MARCO_DESTINACAO_180,
)
from core.os_repository import obter_historico_os

logger = get_logger(__name__)

MARGEM = 50
LARGURA, ALTURA = A4


def _quebrar_texto(c, texto, fonte, tamanho, largura_max):
    """Divide texto em linhas que cabem em largura_max (aproximação por caractere)."""
    palavras = str(texto).split()
    linhas = []
    atual = ""
    for palavra in palavras:
        teste = (atual + " " + palavra).strip()
        largura = c.stringWidth(teste, fonte, tamanho)
        if largura <= largura_max or not atual:
            atual = teste
        else:
            linhas.append(atual)
            atual = palavra
    if atual:
        linhas.append(atual)
    return linhas


def _resolver_logo_absoluta(caminho_logo, padroes=None):
    bruto = str(caminho_logo or "").strip().strip('"')
    base_dir = os.path.dirname(os.path.abspath(__file__))
    base_dir = os.path.dirname(base_dir)  # raiz do projeto
    candidatos = []
    if bruto:
        if os.path.isabs(bruto):
            candidatos.append(os.path.abspath(bruto))
        else:
            candidatos.extend(
                [
                    os.path.abspath(bruto),
                    os.path.abspath(os.path.join(base_dir, bruto)),
                    os.path.abspath(os.path.join(base_dir, "assets", bruto)),
                    os.path.abspath(os.path.join(base_dir, "static", bruto)),
                ]
            )
        nome_arquivo = os.path.basename(bruto)
        if nome_arquivo:
            candidatos.extend(
                [
                    os.path.abspath(os.path.join(base_dir, nome_arquivo)),
                    os.path.abspath(os.path.join(base_dir, "assets", nome_arquivo)),
                    os.path.abspath(os.path.join(base_dir, "static", nome_arquivo)),
                ]
            )
    for nome_padrao in (padroes or ["LOGO.bmp", "logo.png", "logo.jpg", "logo.jpeg", "logo.webp"]):
        candidatos.extend(
            [
                os.path.abspath(os.path.join(base_dir, nome_padrao)),
                os.path.abspath(os.path.join(base_dir, "assets", nome_padrao)),
                os.path.abspath(os.path.join(base_dir, "static", nome_padrao)),
            ]
        )
    for cand in candidatos:
        if cand and os.path.exists(cand):
            return cand
    return ""


def _obter_dados_oficina():
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT COALESCE(nome_oficina,''), COALESCE(endereco_oficina,''),
                       COALESCE(telefone_oficina,''), COALESCE(logo_path,'')
                FROM dados_oficina WHERE id = 1
                """
            )
            row = cursor.fetchone()
            if row:
                return {"nome": row[0], "endereco": row[1], "telefone": row[2], "logo": row[3]}
    except Exception:
        logger.exception("Falha ao ler dados da oficina.")
    return {"nome": "OFICINA DE PESCA", "endereco": "", "telefone": "", "logo": ""}


def _carregar_os_por_id(os_id: int) -> dict[str, Any] | None:
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, cliente, telefone_cliente_whatsapp, equipamento, defeito,
                       valor_total, sinal, saldo, status, data, itens_detalhes,
                       dados_adicionais, status_entrega, data_finalizacao, data_entrega,
                       resumo_equipamento_defeito
                FROM orcamentos_aguardo WHERE id = ?
                """,
                (int(os_id),),
            )
            row = cursor.fetchone()
            if not row:
                return None
            colunas = [d[0] for d in cursor.description]
            dados = dict(zip(colunas, row))
            try:
                dados["dados_adicionais"] = json.loads(dados.get("dados_adicionais") or "{}")
            except Exception:
                dados["dados_adicionais"] = {}
            try:
                dados["itens_detalhes"] = json.loads(dados.get("itens_detalhes") or "[]")
            except Exception:
                dados["itens_detalhes"] = []
            return dados
    except Exception:
        logger.exception("Falha ao carregar O.S. %s para dossiê.", os_id)
        return None


def _desenhar_cabecalho_oficina(c, dados_oficina):
    """Cabeçalho oficial igual ao orçamento: logo à esquerda, dados da oficina,
    linha divisória e identificação ORDEM DE SERVIÇO."""
    logo_path = _resolver_logo_absoluta(dados_oficina.get("logo"))
    if logo_path and os.path.exists(logo_path):
        try:
            c.drawImage(logo_path, MARGEM, ALTURA - 88, width=145, height=72,
                        preserveAspectRatio=True, mask='auto')
        except Exception:
            logger.exception("Falha ao desenhar logotipo no dossiê.")

    c.setFont("Helvetica-Bold", 11)
    c.drawString(MARGEM, ALTURA - 102, (dados_oficina.get("nome") or "OFICINA").upper())
    c.setFont("Helvetica", 10)
    c.drawString(MARGEM, ALTURA - 117, dados_oficina.get("telefone") or "")
    c.drawString(MARGEM, ALTURA - 132, (dados_oficina.get("endereco") or "").upper())

    c.setLineWidth(1.2)
    c.setStrokeColorRGB(0, 0, 0)
    c.line(MARGEM, ALTURA - 166, LARGURA - MARGEM, ALTURA - 166)


def _desenhar_rodape_pagina(c, numero_pagina, os_id):
    c.setFont("Helvetica", 8)
    c.setFillColorRGB(0.4, 0.4, 0.4)
    c.drawString(MARGEM, 30, f"O.S. {os_id} - Dossiê de Acompanhamento de Abandono")
    c.drawRightString(LARGURA - MARGEM, 30, f"Página {numero_pagina}")


def _desenhar_parte1_os_original(c, os_id: int, dados_oficina):
    """Parte 1: reproduz a O.S. original completa."""
    os_dados = _carregar_os_por_id(os_id)
    if not os_dados:
        c.setFont("Helvetica", 10)
        c.drawString(MARGEM, ALTURA - 200, f"O.S. {os_id} não encontrada.")
        return

    _desenhar_cabecalho_oficina(c, dados_oficina)

    # Número da O.S. à direita (igual ao gerar_pdf_fiel)
    c.setFont("Helvetica-Bold", 24)
    c.drawRightString(LARGURA - MARGEM, ALTURA - 148, str(os_dados.get("id") or os_id))
    c.setFont("Helvetica-Oblique", 8.8)
    c.drawRightString(LARGURA - MARGEM, ALTURA - 178, "ORDEM DE SERVIÇO")

    # Linha divisória abaixo do cabeçalho
    c.setLineWidth(1)
    c.setStrokeColorRGB(0, 0, 0)
    c.line(MARGEM, ALTURA - 190, LARGURA - MARGEM, ALTURA - 190)

    y = ALTURA - 210
    c.setFont("Helvetica-Bold", 10)
    c.drawString(MARGEM, y, f"DATA: {os_dados.get('data') or '—'}")
    y -= 16
    c.drawString(MARGEM, y, f"CLIENTE: {os_dados.get('cliente') or '—'}")
    y -= 16
    c.drawString(MARGEM, y, f"TELEFONE/WHATSAPP: {os_dados.get('telefone_cliente_whatsapp') or '—'}")
    y -= 16
    c.drawString(MARGEM, y, f"EQUIPAMENTO: {os_dados.get('equipamento') or '—'}")
    y -= 16
    c.drawString(MARGEM, y, f"DEFEITO: {os_dados.get('defeito') or '—'}")
    y -= 16
    c.drawString(MARGEM, y, f"STATUS: {os_dados.get('status') or '—'}")
    y -= 16
    c.drawString(MARGEM, y, f"DATA FINALIZAÇÃO: {os_dados.get('data_finalizacao') or '—'}")
    y -= 16
    c.drawString(MARGEM, y, f"DATA ENTREGA: {os_dados.get('data_entrega') or '—'}")
    y -= 22
    c.line(MARGEM, y, LARGURA - MARGEM, y)
    y -= 14

    # Equipamentos (todos vinculados à mesma O.S.)
    c.setFont("Helvetica-Bold", 10)
    c.drawString(MARGEM, y, "EQUIPAMENTOS VINCULADOS À O.S.:")
    y -= 16

    dados_ad = os_dados.get("dados_adicionais") or {}
    equipamentos = dados_ad.get("equipamentos") if isinstance(dados_ad, dict) else None
    if not isinstance(equipamentos, list) or not equipamentos:
        # Fallback: equipamento único nas colunas da tabela
        equipamentos = [{"equipamento": os_dados.get("equipamento"), "defeito": os_dados.get("defeito"),
                         "itens": os_dados.get("itens_detalhes") or []}]

    total_geral = 0.0
    for idx, eq in enumerate(equipamentos, start=1):
        if y < 120:
            c.showPage()
            _desenhar_cabecalho_oficina(c, dados_oficina)
            c.setFont("Helvetica-Bold", 10)
            c.drawRightString(LARGURA - MARGEM, ALTURA - 148, str(os_dados.get("id") or os_id))
            y = ALTURA - 200
        equip_nome = str(eq.get("equipamento") or "").strip()
        equip_defeito = str(eq.get("defeito") or "").strip()
        c.setFont("Helvetica-Bold", 9)
        c.drawString(MARGEM, y, f"{idx}. {equip_nome}")
        if equip_defeito:
            c.drawString(MARGEM + 10, y - 12, f"Defeito: {equip_defeito}")
        y -= 26
        itens = eq.get("itens") if isinstance(eq, dict) else None
        if isinstance(itens, list) and itens:
            c.setFont("Helvetica", 8.5)
            for it in itens:
                if y < 100:
                    c.showPage()
                    _desenhar_cabecalho_oficina(c, dados_oficina)
                    y = ALTURA - 200
                try:
                    desc = str(it[0]) if len(it) > 0 else ""
                    qtd = float(it[1]) if len(it) > 1 else 0
                    unit = float(it[2]) if len(it) > 2 else 0
                    total = float(it[3]) if len(it) > 3 else qtd * unit
                except Exception:
                    desc, qtd, unit, total = str(it), 0, 0, 0
                c.drawString(MARGEM + 20, y, f"- {desc}  x{qtd}  R$ {unit:.2f}  = R$ {total:.2f}")
                total_geral += total
                y -= 12
        y -= 8

    y -= 6
    c.setFont("Helvetica-Bold", 10)
    c.drawString(MARGEM, y, f"VALOR TOTAL DA O.S.: R$ {float(os_dados.get('valor_total') or 0):.2f}")
    y -= 14
    c.drawString(MARGEM, y, f"SINAL: R$ {float(os_dados.get('sinal') or 0):.2f}")
    y -= 14
    c.drawString(MARGEM, y, f"SALDO: R$ {float(os_dados.get('saldo') or 0):.2f}")


def _desenhar_parte2_dossie(c, os_id: int,
                            encerramento_antecipado: bool = False,
                            destino_decisao: str | None = None,
                            data_encerramento: str | None = None,
                            justificativa: str | None = None,
                            autorizacao_data_hora: str | None = None,
                            autorizacao_responsavel: str | None = None):
    """Parte 2: dossiê de acompanhamento com histórico cronológico."""
    c.showPage()
    acompanhamento = obter_acompanhamento_os(os_id) or {}
    dias_efetivos = calcular_dias_efetivos(os_id)

    c.setFont("Helvetica-Bold", 15)
    c.drawString(MARGEM, ALTURA - 70, "DOSSIÊ DE ACOMPANHAMENTO — ABANDONO")
    c.setLineWidth(1)
    c.line(MARGEM, ALTURA - 80, LARGURA - MARGEM, ALTURA - 80)

    y = ALTURA - 110
    c.setFont("Helvetica-Bold", 10)
    c.drawString(MARGEM, y, f"Nº da O.S.: {os_id}")
    y -= 16
    c.drawString(MARGEM, y, f"Cliente: {acompanhamento.get('cliente') or '—'}")
    y -= 16
    c.drawString(MARGEM, y, f"Entrada física (início da custódia): {acompanhamento.get('data_entrada_fisica') or '—'}")
    y -= 16
    c.drawString(MARGEM, y, f"Dias efetivos acumulados: {dias_efetivos:.2f}")
    y -= 16
    c.drawString(MARGEM, y, f"Etapa: {acompanhamento.get('etapa') or '—'}")
    y -= 16
    c.drawString(MARGEM, y, f"Situação de custódia: {acompanhamento.get('situacao_custodia') or '—'}")
    y -= 16
    c.drawString(MARGEM, y, f"Encerramento administrativo: {acompanhamento.get('data_encerramento_administrativo') or '—'}")
    y -= 16
    c.drawString(MARGEM, y, f"Decisão de destinação: {acompanhamento.get('destino_decisao') or '—'}")
    y -= 22
    c.line(MARGEM, y, LARGURA - MARGEM, y)
    y -= 14

    # Encerramento antecipado por autorização expressa do cliente
    if encerramento_antecipado:
        c.setFont("Helvetica-Bold", 11)
        c.setFillColorRGB(0.2, 0.4, 0.2)
        c.drawString(MARGEM, y, "ENCERRAMENTO ANTECIPADO POR MANIFESTAÇÃO E AUTORIZAÇÃO EXPRESSA DO CLIENTE.")
        c.setFillColorRGB(0, 0, 0)
        y -= 18
        c.setFont("Helvetica", 9)
        c.drawString(MARGEM, y, f"Data e hora do encerramento: {data_encerramento or '—'}")
        y -= 14
        c.drawString(MARGEM, y, f"Destinação registrada: {destino_decisao or '—'}")
        y -= 14
        if justificativa:
            c.drawString(MARGEM, y, f"Justificativa: {justificativa}")
            y -= 14
        if autorizacao_data_hora:
            c.drawString(MARGEM, y, f"Autorização registrada em: {autorizacao_data_hora}")
            y -= 14
        if autorizacao_responsavel:
            c.drawString(MARGEM, y, f"Autorizado por: {autorizacao_responsavel}")
            y -= 14
        c.drawString(MARGEM, y, "Este encerramento ocorreu porque o cliente resolveu expressamente a situação do equipamento.")
        y -= 14
        c.drawString(MARGEM, y, "Não declara cumprimento do prazo de 180 dias efetivos.")
        y -= 14
        c.drawString(MARGEM, y, "Não se trata de conclusão administrativa por abandono.")
        y -= 22
        c.line(MARGEM, y, LARGURA - MARGEM, y)
        y -= 14

    # Marcos do acompanhamento
    c.setFont("Helvetica-Bold", 10)
    c.drawString(MARGEM, y, "MARCOS DO ACOMPANHAMENTO:")
    y -= 16
    c.setFont("Helvetica", 9)
    marcos_ordenados = [
        (MARCO_AVISO_75, MARCO_TIPOS[MARCO_AVISO_75]),
        (MARCO_ALERTA_90, MARCO_TIPOS[MARCO_ALERTA_90]),
        (MARCO_LEMBRETE_105, MARCO_TIPOS[MARCO_LEMBRETE_105]),
        (MARCO_AVALIACAO_120, MARCO_TIPOS[MARCO_AVALIACAO_120]),
        (MARCO_LEMBRETE_135, MARCO_TIPOS[MARCO_LEMBRETE_135]),
        (MARCO_LEMBRETE_150, MARCO_TIPOS[MARCO_LEMBRETE_150]),
        (MARCO_LEMBRETE_165, MARCO_TIPOS[MARCO_LEMBRETE_165]),
        (MARCO_DESTINACAO_180, MARCO_TIPOS[MARCO_DESTINACAO_180]),
    ]
    for limite, tipo in marcos_ordenados:
        if y < 100:
            c.showPage()
            y = ALTURA - 100
        atingido = "Sim" if dias_efetivos >= limite else "Não"
        c.drawString(MARGEM, y, f"{tipo}: marco de {limite} dias efetivos - atingido: {atingido}")
        y -= 14
    y -= 14

    # Prorrogações
    c.setFont("Helvetica-Bold", 10)
    c.drawString(MARGEM, y, "PRORROGAÇÕES CONCEDIDAS:")
    y -= 16
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT contato_data_hora, justificativa, prazo_concedido_dias_corridos,
                       data_inicio_pausa, data_fim_pausa, data_limite,
                       dias_efetivos_no_inicio_da_pausa, responsavel, situacao
                FROM prorrogacao_os WHERE os_id = ? ORDER BY id
                """,
                (int(os_id),),
            )
            rows = cursor.fetchall()
    except Exception:
        logger.exception("Falha ao ler prorrogações da O.S. %s.", os_id)
        rows = []
    if not rows:
        c.setFont("Helvetica", 9)
        c.drawString(MARGEM, y, "Nenhuma prorrogação registrada.")
        y -= 16
    else:
        c.setFont("Helvetica", 9)
        for r in rows:
            if y < 100:
                c.showPage()
                y = ALTURA - 100
            (contato, just, prazo, inicio, fim, limite, dias_inicio, resp, situ) = r
            c.drawString(MARGEM, y, f"- Contato: {contato or '—'} | Prazo: {prazo or 0} dias corridos")
            y -= 13
            c.drawString(MARGEM + 15, y, f"  Início pausa: {inicio or '—'} | Fim pausa: {fim or '—'} | Limite: {limite or '—'}")
            y -= 13
            c.drawString(MARGEM + 15, y, f"  Justificativa: {just or '—'} | Responsável: {resp or '—'} | Situação: {situ or '—'}")
            y -= 16
    y -= 10

    # Notificações / comunicações
    c.setFont("Helvetica-Bold", 10)
    c.drawString(MARGEM, y, "COMUNICAÇÕES E TENTATIVAS DE NOTIFICAÇÃO:")
    y -= 16
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT tipo_evento, canal, destinatario, data_planejada, data_tentativa,
                       resultado, responsavel, resposta_cliente, tentativa_numero
                FROM notificacao_os WHERE os_id = ? ORDER BY id
                """,
                (int(os_id),),
            )
            nrows = cursor.fetchall()
    except Exception:
        logger.exception("Falha ao ler notificações da O.S. %s.", os_id)
        nrows = []
    if not nrows:
        c.setFont("Helvetica", 9)
        c.drawString(MARGEM, y, "Nenhuma comunicação registrada.")
        y -= 16
    else:
        c.setFont("Helvetica", 9)
        for r in nrows:
            if y < 100:
                c.showPage()
                y = ALTURA - 100
            (tipo, canal, dest, planejada, tentativa, resultado, resp, resposta, num) = r
            c.drawString(MARGEM, y, f"- {tipo or '—'} | Canal: {canal or '—'} | Resultado: {resultado or '—'}")
            y -= 13
            c.drawString(MARGEM + 15, y, f"  Planejada: {planejada or '—'} | Tentativa: {tentativa or '—'} | Responsável: {resp or '—'}")
            y -= 13
            c.drawString(MARGEM + 15, y, f"  Destinatário: {dest or '—'} | Resposta: {resposta or '—'}")
            y -= 16
    y -= 10

    # Destinação
    c.setFont("Helvetica-Bold", 10)
    c.drawString(MARGEM, y, "DESTINAÇÃO:")
    y -= 16
    c.setFont("Helvetica", 9)
    c.drawString(MARGEM, y, f"Decisão: {acompanhamento.get('destino_decisao') or 'Não definida'}")
    y -= 14
    c.drawString(MARGEM, y, f"Execução confirmada: {'Sim' if acompanhamento.get('destino_executada') else 'Não'}")
    y -= 14
    c.drawString(MARGEM, y, f"Caminho do PDF salvo: {acompanhamento.get('caminho_pdf_dossie') or '—'}")
    y -= 22

    # Cronologia de acontecimentos (historico_os) com anexos vinculados
    c.setFont("Helvetica-Bold", 10)
    c.drawString(MARGEM, y, "CRONOLOGIA DE ACONTECIMENTOS:")
    y -= 16

    try:
        historico = obter_historico_os(os_id) or []
    except Exception:
        logger.exception("Falha ao carregar histórico da O.S. %s.", os_id)
        historico = []
    try:
        anexos = listar_anexos_abandono(os_id) or []
    except Exception:
        logger.exception("Falha ao carregar anexos da O.S. %s.", os_id)
        anexos = []

    anexos_por_evento = {}
    for a in anexos:
        hid = a.get("historico_id")
        if hid is not None:
            anexos_por_evento.setdefault(int(hid), []).append(a)

    historico.sort(key=lambda h: str(h.get("data_hora") or ""))

    if not historico:
        c.setFont("Helvetica", 9)
        c.drawString(MARGEM, y, "Nenhum acontecimento registrado.")
        y -= 16
    else:
        c.setFont("Helvetica", 9)
        for h in historico:
            if y < 120:
                c.showPage()
                y = ALTURA - 100
            data_hora = str(h.get("data_hora") or "—")
            acao = str(h.get("acao") or "—")
            usuario = str(h.get("usuario") or "—")
            c.drawString(MARGEM, y, f"- {data_hora} | {acao} | {usuario}")
            y -= 13
            detalhes = str(h.get("detalhes") or "—")
            for linha in _quebrar_texto(c, detalhes, "Helvetica", 8, LARGURA - 2 * MARGEM - 25):
                if y < 100:
                    c.showPage()
                    y = ALTURA - 100
                c.drawString(MARGEM + 15, y, linha)
                y -= 12
            hid = h.get("id")
            if hid is not None:
                eventos_anexos = anexos_por_evento.get(int(hid), [])
                for a in eventos_anexos:
                    if y < 100:
                        c.showPage()
                        y = ALTURA - 100
                    nome = str(a.get("nome_arquivo") or "—")
                    tipo = str(a.get("tipo") or "documento")
                    data_reg = str(a.get("data_registro") or "—")[:16]
                    c.drawString(MARGEM + 15, y, f"  Anexo: {nome} ({tipo}) | {data_reg}")
                    y -= 13
                    caminho = a.get("caminho_arquivo")
                    if caminho and os.path.isfile(caminho):
                        ext = os.path.splitext(caminho)[1].lower()
                        if ext in (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp"):
                            try:
                                img_w, img_h = 90, 65
                                if y < img_h + 40:
                                    c.showPage()
                                    y = ALTURA - 100
                                c.drawImage(caminho, MARGEM + 15, y - img_h,
                                           width=img_w, height=img_h,
                                           preserveAspectRatio=True, mask='auto')
                                y -= img_h + 12
                            except Exception:
                                logger.exception("Falha ao inserir imagem %s no PDF.", caminho)
                                c.drawString(MARGEM + 30, y, f"  [Imagem não pôde ser inserida: {nome}]")
                                y -= 12
            y -= 8
    y -= 10

    c.line(MARGEM, y, LARGURA - MARGEM, y)
    y -= 14
    c.setFont("Helvetica-Oblique", 8)
    c.drawString(MARGEM, y, "O PDF não substitui os registros originais. Preservar vínculo com a O.S. de origem e todo o histórico.")


def gerar_pdf_dossie_abandono(os_id: int, caminho_pdf: str,
                              encerramento_antecipado: bool = False,
                              destino_decisao: str | None = None,
                              data_encerramento: str | None = None,
                              justificativa: str | None = None,
                              autorizacao_data_hora: str | None = None,
                              autorizacao_responsavel: str | None = None) -> str:
    """Gera o PDF único do dossiê (O.S. original + dossiê de acompanhamento).

    Retorna o caminho do arquivo gerado. Levanta exceção em caso de falha.
    """
    caminho_pdf = os.path.abspath(str(caminho_pdf))
    diretorio = os.path.dirname(caminho_pdf)
    if diretorio and not os.path.isdir(diretorio):
        os.makedirs(diretorio, exist_ok=True)

    dados_oficina = _obter_dados_oficina()

    c = canvas.Canvas(caminho_pdf, pagesize=A4)
    try:
        _desenhar_parte1_os_original(c, int(os_id), dados_oficina)
        _desenhar_parte2_dossie(
            c, int(os_id),
            encerramento_antecipado=encerramento_antecipado,
            destino_decisao=destino_decisao,
            data_encerramento=data_encerramento,
            justificativa=justificativa,
            autorizacao_data_hora=autorizacao_data_hora,
            autorizacao_responsavel=autorizacao_responsavel,
        )
        c.save()
    except Exception:
        c.save()  # tenta finalizar para não deixar arquivo corrompido
        logger.exception("Falha ao gerar PDF do dossiê da O.S. %s.", os_id)
        raise

    if not os.path.isfile(caminho_pdf) or os.path.getsize(caminho_pdf) == 0:
        raise OSError(f"O PDF do dossiê não foi gravado corretamente: {caminho_pdf}")

    # Valida cabeçalho PDF
    with open(caminho_pdf, "rb") as f:
        if f.read(5) != b"%PDF-":
            raise OSError("O arquivo gerado não possui cabeçalho PDF válido.")

    logger.info("PDF do dossiê da O.S. %s gerado em %s.", os_id, caminho_pdf)
    return caminho_pdf
