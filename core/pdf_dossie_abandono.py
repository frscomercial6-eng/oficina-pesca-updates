# -*- coding: utf-8 -*-
"""Geração do PDF único do dossiê de acompanhamento de abandono (180 dias efetivos).

Parte 1: reproduz a O.S. original completa (cabeçalho oficial igual ao orçamento,
logo à esquerda, nome e dados da oficina, linha divisória, identificação da O.S.,
equipamentos e valores) carregando os dados do banco por id da O.S.

Parte 2: dossiê de acompanhamento com histórico cronológico, comunicações,
prorrogações, decisões, responsáveis e anexos.

Não adiciona dependência externa: usa reportlab e pypdf (já presentes no projeto).
Anexos PDF são incorporados ao final (com página-título); anexos .txt são
inseridos inline; demais formatos são apenas identificados, preservando o
original. A paginação é contínua ("Página X de Y") em todo o arquivo final.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import tempfile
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
    listar_ciclos_acompanhamento,
    listar_notificacoes_abandono,
    listar_periodos_ausencia,
    listar_prorrogacoes_abandono,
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


def _idioma_dossie(idioma=None):
    """Resolve o locale dos textos do dossiê (pt_BR/en_US/es_UY)."""
    nome = str(idioma or "").strip()
    if not nome:
        try:
            from core.i18n import get_current_locale

            nome = get_current_locale()
        except Exception:
            nome = "pt_BR"
    chave = nome.replace("-", "_").lower()
    if chave.startswith("en"):
        return "en_US"
    if chave.startswith("es"):
        return "es_UY"
    return "pt_BR"


# Textos gerados pelo sistema no dossiê (dados originais e registros
# históricos são preservados como estão; apenas estes textos de interface
# do documento são traduzidos).
_TEXTOS_DOSSIE = {
    "pt_BR": {
        "rodape_titulo": "O.S. {os_id} - Dossiê de Acompanhamento de Abandono",
        "pagina_de": "Página {a} de {b}",
        "pagina_simples": "Página {a}",
        "os_nao_encontrada": "O.S. {os_id} não encontrada.",
        "ordem_servico": "ORDEM DE SERVIÇO",
        "rotulo_data": "DATA: {valor}",
        "rotulo_cliente": "CLIENTE: {valor}",
        "rotulo_telefone": "TELEFONE/WHATSAPP: {valor}",
        "rotulo_equipamento": "EQUIPAMENTO: {valor}",
        "rotulo_defeito": "DEFEITO: {valor}",
        "rotulo_status": "STATUS: {valor}",
        "rotulo_data_finalizacao": "DATA FINALIZAÇÃO: {valor}",
        "rotulo_data_entrega": "DATA ENTREGA: {valor}",
        "equipamentos_vinculados": "EQUIPAMENTOS VINCULADOS À O.S.:",
        "defeito_item": "Defeito: {valor}",
        "valor_total": "VALOR TOTAL DA O.S.: R$ {valor}",
        "sinal": "SINAL: R$ {valor}",
        "saldo": "SALDO: R$ {valor}",
        "dossie_rotulo": "DOSSIÊ DE ABANDONO",
        "dossie_titulo": "DOSSIÊ DE ACOMPANHAMENTO — ABANDONO",
        "num_os": "Nº da O.S.: {valor}",
        "p2_cliente": "Cliente: {valor}",
        "p2_disponibilidade": "Disponibilidade para retirada (início da contagem): {valor}",
        "p2_origem": "Origem do acompanhamento: {valor}",
        "p2_dias": "Dias efetivos acumulados: {valor}",
        "p2_etapa": "Etapa: {valor}",
        "p2_custodia": "Situação de custódia: {valor}",
        "p2_encerramento": "Encerramento administrativo: {valor}",
        "p2_decisao": "Decisão de destinação: {valor}",
        "enc_ant_titulo": "ENCERRAMENTO ANTECIPADO POR MANIFESTAÇÃO E AUTORIZAÇÃO EXPRESSA DO CLIENTE.",
        "enc_ant_data": "Data e hora do encerramento: {valor}",
        "enc_ant_destino": "Destinação registrada: {valor}",
        "enc_ant_justificativa": "Justificativa: {valor}",
        "enc_ant_autorizacao_em": "Autorização registrada em: {valor}",
        "enc_ant_autorizado_por": "Autorizado por: {valor}",
        "enc_ant_nota1": "Este encerramento ocorreu porque o cliente resolveu expressamente a situação do equipamento.",
        "enc_ant_nota2": "Não declara cumprimento do prazo de 180 dias efetivos.",
        "enc_ant_nota3": "Não se trata de conclusão administrativa por abandono.",
        "marcos_titulo": "MARCOS DO ACOMPANHAMENTO:",
        "marco_linha": "{tipo}: marco de {limite} dias efetivos - atingido: {atingido}",
        "sim": "Sim",
        "nao": "Não",
        "prorrog_titulo": "PRORROGAÇÕES CONCEDIDAS:",
        "prorrog_nenhuma": "Nenhuma prorrogação registrada.",
        "prorrog_contato": "- Contato: {contato} | Prazo: {prazo} dias corridos",
        "prorrog_pausa": "  Início pausa: {inicio} | Fim pausa: {fim} | Limite: {limite}",
        "prorrog_just": "  Justificativa: {just} | Responsável: {resp} | Situação: {situ}",
        "comunic_titulo": "COMUNICAÇÕES E TENTATIVAS DE NOTIFICAÇÃO:",
        "comunic_nenhuma": "Nenhuma comunicação registrada.",
        "comunic_linha1": "- {tipo} | Canal: {canal} | Resultado: {resultado}",
        "comunic_linha2": "  Planejada: {planejada} | Tentativa: {tentativa} | Responsável: {resp}",
        "comunic_linha3": "  Destinatário: {dest} | Resposta: {resposta}",
        "dest_titulo": "DESTINAÇÃO:",
        "dest_decisao": "Decisão: {valor}",
        "dest_nao_definida": "Não definida",
        "dest_execucao": "Execução confirmada: {valor}",
        "dest_pdf": "Caminho do PDF salvo: {valor}",
        "cronologia_titulo": "CRONOLOGIA DE ACONTECIMENTOS:",
        "cronologia_nenhum": "Nenhum acontecimento registrado.",
        "anexo_linha": "  Anexo: {nome} ({tipo}) | {data}",
        "tipo_documento_padrao": "documento",
        "imagem_falha": "  [Imagem não pôde ser inserida: {nome}]",
        "txt_conteudo_titulo": "  Conteúdo do anexo de texto: {nome}",
        "pdf_incorporado_evento": "  Anexo PDF incorporado ao final deste dossiê: {nome}",
        "original_preservado": "  Original preservado em: {caminho}",
        "formato_nao_incorporado_evento": "  [Formato não incorporado ao PDF: {nome} - original preservado em: {caminho}]",
        "anexos_adicionais_titulo": "ANEXOS ADICIONAIS:",
        "pdf_incorporado_adicional": "  Anexo PDF incorporado ao final deste dossiê. Original preservado em: {caminho}",
        "formato_nao_incorporado_adicional": "  [Formato não incorporado ao PDF - original preservado em: {caminho}]",
        "nota_final": "O PDF não substitui os registros originais. Preservar vínculo com a O.S. de origem e todo o histórico.",
        "anexo_pdf_titulo": "ANEXO PDF: {nome}",
        "anexo_pdf_original": "O.S. {os_id} - Original preservado em: {caminho}",
        "anexo_nao_incorporado_titulo": "ANEXO NÃO INCORPORADO: {nome}",
        "anexo_nao_incorporado_detalhe": "Este anexo não pôde ser incorporado ao PDF (arquivo corrompido ou protegido). O original permanece preservado em: {caminho}",
        "erro_pdf_nao_gravado": "O PDF do dossiê não foi gravado corretamente: {caminho}",
        "erro_pdf_cabecalho": "O arquivo gerado não possui cabeçalho PDF válido.",
        "ciclo_atual_linha": "Ciclo atual: {numero} de {total}",
        "ciclo_titulo": "CICLO {numero} DE ACOMPANHAMENTO",
        "ciclo_atual_rotulo": "(ciclo atual)",
        "ciclo_anterior_rotulo": "(ciclo anterior)",
        "ciclo_inicio": "Início do ciclo: {valor}",
        "ciclo_encerramento": "Encerramento do ciclo: {valor}",
        "ciclo_encerramento_pendente": "Encerramento do ciclo: em andamento",
        "ciclo_motivo": "Motivo do encerramento: {valor}",
        "ciclo_origem": "Origem do ciclo: {valor}",
        "ciclo_dias_linha": "Dias efetivos do ciclo: {valor}",
        "periodos_titulo": "PERÍODOS DE AUSÊNCIA DE RETORNO:",
        "periodo_linha": "- Marco de {marco} dias | Início: {inicio} | Fim: {fim} | Situação: {situacao}",
        "periodo_nenhum": "Nenhum período de ausência registrado neste ciclo.",
        "sem_ciclo_titulo": "REGISTROS SEM CICLO DEFINIDO (legados):",
        "ciclo_documento_anterior": "Documento de ciclo anterior",
        "anexo_ciclo_detalhe": "Ciclo {numero} ({inicio} a {fim})",
    },
    "en_US": {
        "rodape_titulo": "W.O. {os_id} - Abandonment Tracking Dossier",
        "pagina_de": "Page {a} of {b}",
        "pagina_simples": "Page {a}",
        "os_nao_encontrada": "W.O. {os_id} not found.",
        "ordem_servico": "WORK ORDER",
        "rotulo_data": "DATE: {valor}",
        "rotulo_cliente": "CUSTOMER: {valor}",
        "rotulo_telefone": "PHONE/WHATSAPP: {valor}",
        "rotulo_equipamento": "EQUIPMENT: {valor}",
        "rotulo_defeito": "DEFECT: {valor}",
        "rotulo_status": "STATUS: {valor}",
        "rotulo_data_finalizacao": "COMPLETION DATE: {valor}",
        "rotulo_data_entrega": "DELIVERY DATE: {valor}",
        "equipamentos_vinculados": "EQUIPMENT LINKED TO THE W.O.:",
        "defeito_item": "Defect: {valor}",
        "valor_total": "TOTAL W.O. VALUE: BRL {valor}",
        "sinal": "DOWN PAYMENT: BRL {valor}",
        "saldo": "BALANCE: BRL {valor}",
        "dossie_rotulo": "ABANDONMENT DOSSIER",
        "dossie_titulo": "ABANDONMENT TRACKING DOSSIER",
        "num_os": "W.O. No.: {valor}",
        "p2_cliente": "Customer: {valor}",
        "p2_disponibilidade": "Available for pickup (counting start): {valor}",
        "p2_origem": "Tracking origin: {valor}",
        "p2_dias": "Accumulated effective days: {valor}",
        "p2_etapa": "Stage: {valor}",
        "p2_custodia": "Custody status: {valor}",
        "p2_encerramento": "Administrative closure: {valor}",
        "p2_decisao": "Destination decision: {valor}",
        "enc_ant_titulo": "EARLY CLOSURE UNDER THE CUSTOMER'S EXPRESS MANIFESTATION AND AUTHORIZATION.",
        "enc_ant_data": "Closure date and time: {valor}",
        "enc_ant_destino": "Recorded destination: {valor}",
        "enc_ant_justificativa": "Reason: {valor}",
        "enc_ant_autorizacao_em": "Authorization recorded at: {valor}",
        "enc_ant_autorizado_por": "Authorized by: {valor}",
        "enc_ant_nota1": "This closure occurred because the customer expressly settled the equipment situation.",
        "enc_ant_nota2": "It does not declare fulfillment of the 180 effective-day deadline.",
        "enc_ant_nota3": "It is not an administrative abandonment conclusion.",
        "marcos_titulo": "TRACKING MILESTONES:",
        "marco_linha": "{tipo}: {limite}-effective-day milestone - reached: {atingido}",
        "sim": "Yes",
        "nao": "No",
        "prorrog_titulo": "EXTENSIONS GRANTED:",
        "prorrog_nenhuma": "No extension recorded.",
        "prorrog_contato": "- Contact: {contato} | Deadline: {prazo} calendar days",
        "prorrog_pausa": "  Pause start: {inicio} | Pause end: {fim} | Limit: {limite}",
        "prorrog_just": "  Reason: {just} | Responsible: {resp} | Status: {situ}",
        "comunic_titulo": "MESSAGES AND NOTIFICATION ATTEMPTS:",
        "comunic_nenhuma": "No message recorded.",
        "comunic_linha1": "- {tipo} | Channel: {canal} | Result: {resultado}",
        "comunic_linha2": "  Planned: {planejada} | Attempt: {tentativa} | Responsible: {resp}",
        "comunic_linha3": "  Recipient: {dest} | Reply: {resposta}",
        "dest_titulo": "DESTINATION:",
        "dest_decisao": "Decision: {valor}",
        "dest_nao_definida": "Not defined",
        "dest_execucao": "Execution confirmed: {valor}",
        "dest_pdf": "Saved PDF path: {valor}",
        "cronologia_titulo": "CHRONOLOGY OF EVENTS:",
        "cronologia_nenhum": "No event recorded.",
        "anexo_linha": "  Attachment: {nome} ({tipo}) | {data}",
        "tipo_documento_padrao": "document",
        "imagem_falha": "  [Image could not be inserted: {nome}]",
        "txt_conteudo_titulo": "  Text attachment content: {nome}",
        "pdf_incorporado_evento": "  PDF attachment incorporated at the end of this dossier: {nome}",
        "original_preservado": "  Original preserved at: {caminho}",
        "formato_nao_incorporado_evento": "  [Format not incorporated into the PDF: {nome} - original preserved at: {caminho}]",
        "anexos_adicionais_titulo": "ADDITIONAL ATTACHMENTS:",
        "pdf_incorporado_adicional": "  PDF attachment incorporated at the end of this dossier. Original preserved at: {caminho}",
        "formato_nao_incorporado_adicional": "  [Format not incorporated into the PDF - original preserved at: {caminho}]",
        "nota_final": "This PDF does not replace the original records. Preserve the link to the source W.O. and the full history.",
        "anexo_pdf_titulo": "PDF ATTACHMENT: {nome}",
        "anexo_pdf_original": "W.O. {os_id} - Original preserved at: {caminho}",
        "anexo_nao_incorporado_titulo": "ATTACHMENT NOT INCORPORATED: {nome}",
        "anexo_nao_incorporado_detalhe": "This attachment could not be incorporated into the PDF (corrupt or protected file). The original remains preserved at: {caminho}",
        "erro_pdf_nao_gravado": "The dossier PDF was not written correctly: {caminho}",
        "erro_pdf_cabecalho": "The generated file does not have a valid PDF header.",
        "ciclo_atual_linha": "Current cycle: {numero} of {total}",
        "ciclo_titulo": "TRACKING CYCLE {numero}",
        "ciclo_atual_rotulo": "(current cycle)",
        "ciclo_anterior_rotulo": "(previous cycle)",
        "ciclo_inicio": "Cycle start: {valor}",
        "ciclo_encerramento": "Cycle closure: {valor}",
        "ciclo_encerramento_pendente": "Cycle closure: in progress",
        "ciclo_motivo": "Closure reason: {valor}",
        "ciclo_origem": "Cycle origin: {valor}",
        "ciclo_dias_linha": "Cycle effective days: {valor}",
        "periodos_titulo": "PERIODS OF ABSENCE FROM PICKUP:",
        "periodo_linha": "- {marco}-day milestone | Start: {inicio} | End: {fim} | Status: {situacao}",
        "periodo_nenhum": "No absence period recorded in this cycle.",
        "sem_ciclo_titulo": "RECORDS WITHOUT A DEFINED CYCLE (legacy):",
        "ciclo_documento_anterior": "Document from a previous cycle",
        "anexo_ciclo_detalhe": "Cycle {numero} ({inicio} to {fim})",
    },
    "es_UY": {
        "rodape_titulo": "O.S. {os_id} - Expediente de Seguimiento de Abandono",
        "pagina_de": "Página {a} de {b}",
        "pagina_simples": "Página {a}",
        "os_nao_encontrada": "O.S. {os_id} no encontrada.",
        "ordem_servico": "ORDEN DE SERVICIO",
        "rotulo_data": "FECHA: {valor}",
        "rotulo_cliente": "CLIENTE: {valor}",
        "rotulo_telefone": "TELÉFONO/WHATSAPP: {valor}",
        "rotulo_equipamento": "EQUIPO: {valor}",
        "rotulo_defeito": "DEFECTO: {valor}",
        "rotulo_status": "ESTADO: {valor}",
        "rotulo_data_finalizacao": "FECHA DE FINALIZACIÓN: {valor}",
        "rotulo_data_entrega": "FECHA DE ENTREGA: {valor}",
        "equipamentos_vinculados": "EQUIPOS VINCULADOS A LA O.S.:",
        "defeito_item": "Defecto: {valor}",
        "valor_total": "VALOR TOTAL DE LA O.S.: BRL {valor}",
        "sinal": "SEÑA: BRL {valor}",
        "saldo": "SALDO: BRL {valor}",
        "dossie_rotulo": "EXPEDIENTE DE ABANDONO",
        "dossie_titulo": "EXPEDIENTE DE SEGUIMIENTO — ABANDONO",
        "num_os": "N.º de O.S.: {valor}",
        "p2_cliente": "Cliente: {valor}",
        "p2_disponibilidade": "Disponible para retiro (inicio del conteo): {valor}",
        "p2_origem": "Origen del seguimiento: {valor}",
        "p2_dias": "Días efectivos acumulados: {valor}",
        "p2_etapa": "Etapa: {valor}",
        "p2_custodia": "Situación de custodia: {valor}",
        "p2_encerramento": "Cierre administrativo: {valor}",
        "p2_decisao": "Decisión de destino: {valor}",
        "enc_ant_titulo": "CIERRE ANTICIPADO POR MANIFESTACIÓN Y AUTORIZACIÓN EXPRESA DEL CLIENTE.",
        "enc_ant_data": "Fecha y hora del cierre: {valor}",
        "enc_ant_destino": "Destino registrado: {valor}",
        "enc_ant_justificativa": "Justificación: {valor}",
        "enc_ant_autorizacao_em": "Autorización registrada el: {valor}",
        "enc_ant_autorizado_por": "Autorizado por: {valor}",
        "enc_ant_nota1": "Este cierre ocurrió porque el cliente resolvió expresamente la situación del equipo.",
        "enc_ant_nota2": "No declara el cumplimiento del plazo de 180 días efectivos.",
        "enc_ant_nota3": "No se trata de una conclusión administrativa por abandono.",
        "marcos_titulo": "HITOS DEL SEGUIMIENTO:",
        "marco_linha": "{tipo}: hito de {limite} días efectivos - alcanzado: {atingido}",
        "sim": "Sí",
        "nao": "No",
        "prorrog_titulo": "PRÓRROGAS CONCEDIDAS:",
        "prorrog_nenhuma": "Ninguna prórroga registrada.",
        "prorrog_contato": "- Contacto: {contato} | Plazo: {prazo} días corridos",
        "prorrog_pausa": "  Inicio pausa: {inicio} | Fin pausa: {fim} | Límite: {limite}",
        "prorrog_just": "  Justificación: {just} | Responsable: {resp} | Situación: {situ}",
        "comunic_titulo": "COMUNICACIONES E INTENTOS DE NOTIFICACIÓN:",
        "comunic_nenhuma": "Ninguna comunicación registrada.",
        "comunic_linha1": "- {tipo} | Canal: {canal} | Resultado: {resultado}",
        "comunic_linha2": "  Planificada: {planejada} | Intento: {tentativa} | Responsable: {resp}",
        "comunic_linha3": "  Destinatario: {dest} | Respuesta: {resposta}",
        "dest_titulo": "DESTINO:",
        "dest_decisao": "Decisión: {valor}",
        "dest_nao_definida": "No definida",
        "dest_execucao": "Ejecución confirmada: {valor}",
        "dest_pdf": "Ruta del PDF guardado: {valor}",
        "cronologia_titulo": "CRONOLOGÍA DE ACONTECIMIENTOS:",
        "cronologia_nenhum": "Ningún acontecimiento registrado.",
        "anexo_linha": "  Adjunto: {nome} ({tipo}) | {data}",
        "tipo_documento_padrao": "documento",
        "imagem_falha": "  [Imagen no pudo ser insertada: {nome}]",
        "txt_conteudo_titulo": "  Contenido del adjunto de texto: {nome}",
        "pdf_incorporado_evento": "  Adjunto PDF incorporado al final de este expediente: {nome}",
        "original_preservado": "  Original preservado en: {caminho}",
        "formato_nao_incorporado_evento": "  [Formato no incorporado al PDF: {nome} - original preservado en: {caminho}]",
        "anexos_adicionais_titulo": "ADJUNTOS ADICIONALES:",
        "pdf_incorporado_adicional": "  Adjunto PDF incorporado al final de este expediente. Original preservado en: {caminho}",
        "formato_nao_incorporado_adicional": "  [Formato no incorporado al PDF - original preservado en: {caminho}]",
        "nota_final": "Este PDF no reemplaza los registros originales. Preservar el vínculo con la O.S. de origen y todo el historial.",
        "anexo_pdf_titulo": "ADJUNTO PDF: {nome}",
        "anexo_pdf_original": "O.S. {os_id} - Original preservado en: {caminho}",
        "anexo_nao_incorporado_titulo": "ADJUNTO NO INCORPORADO: {nome}",
        "anexo_nao_incorporado_detalhe": "Este adjunto no pudo ser incorporado al PDF (archivo dañado o protegido). El original permanece preservado en: {caminho}",
        "erro_pdf_nao_gravado": "El PDF del expediente no fue grabado correctamente: {caminho}",
        "erro_pdf_cabecalho": "El archivo generado no tiene un encabezado PDF válido.",
        "ciclo_atual_linha": "Ciclo actual: {numero} de {total}",
        "ciclo_titulo": "CICLO {numero} DE SEGUIMIENTO",
        "ciclo_atual_rotulo": "(ciclo actual)",
        "ciclo_anterior_rotulo": "(ciclo anterior)",
        "ciclo_inicio": "Inicio del ciclo: {valor}",
        "ciclo_encerramento": "Cierre del ciclo: {valor}",
        "ciclo_encerramento_pendente": "Cierre del ciclo: en curso",
        "ciclo_motivo": "Motivo del cierre: {valor}",
        "ciclo_origem": "Origen del ciclo: {valor}",
        "ciclo_dias_linha": "Días efectivos del ciclo: {valor}",
        "periodos_titulo": "PERÍODOS DE AUSENCIA DE RETIRO:",
        "periodo_linha": "- Hito de {marco} días | Inicio: {inicio} | Fin: {fim} | Situación: {situacao}",
        "periodo_nenhum": "Ningún período de ausencia registrado en este ciclo.",
        "sem_ciclo_titulo": "REGISTROS SIN CICLO DEFINIDO (legados):",
        "ciclo_documento_anterior": "Documento de un ciclo anterior",
        "anexo_ciclo_detalhe": "Ciclo {numero} ({inicio} a {fim})",
    },
}

_TEXTOS_DOSSIE_ATUAL = _TEXTOS_DOSSIE["pt_BR"]


def _tx(chave, **fmt):
    """Texto do dossiê na língua atual, com formatação opcional."""
    texto = _TEXTOS_DOSSIE_ATUAL.get(chave) or _TEXTOS_DOSSIE["pt_BR"].get(chave) or chave
    if fmt:
        return texto.format(**fmt)
    return texto


def _fmt_data_hora(valor: str | None) -> str:
    """Formata data/hora ISO para exibicao no dossie (vazio vira hifen)."""
    if not valor:
        return "—"
    return str(valor)[:16].replace("T", " ")


def _parse_dt_dossie(valor: str | None):
    """Converte ISO/`YYYY-MM-DD HH:MM:SS` para datetime tz-aware local."""
    if not valor:
        return None
    try:
        dt = datetime.fromisoformat(str(valor).strip())
    except Exception:
        return None
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt


def _desenhar_cabecalho_parte2(c, dados_oficina, os_id):
    """Cabeçalho completo da Parte 2 (logo/nome à esquerda, número à direita)."""
    _desenhar_cabecalho_oficina(c, dados_oficina)
    c.setFont("Helvetica-Bold", 24)
    c.drawRightString(LARGURA - MARGEM, ALTURA - 148, str(os_id))
    c.setFont("Helvetica-Oblique", 8.8)
    c.drawRightString(LARGURA - MARGEM, ALTURA - 178, _tx("dossie_rotulo"))
    c.setLineWidth(1)
    c.setStrokeColorRGB(0, 0, 0)
    c.line(MARGEM, ALTURA - 190, LARGURA - MARGEM, ALTURA - 190)
    c.setFont("Helvetica", 9)


def _desenhar_rodape_pagina(c, numero_pagina, os_id, total_paginas=None):
    c.setFont("Helvetica", 8)
    c.setFillColorRGB(0.4, 0.4, 0.4)
    c.drawString(MARGEM, 30, _tx("rodape_titulo", os_id=os_id))
    if total_paginas:
        c.drawRightString(LARGURA - MARGEM, 30, _tx("pagina_de", a=numero_pagina, b=total_paginas))
    else:
        c.drawRightString(LARGURA - MARGEM, 30, _tx("pagina_simples", a=numero_pagina))


def _desenhar_parte1_os_original(c, os_id: int, dados_oficina):
    """Parte 1: reproduz a O.S. original completa."""
    os_dados = _carregar_os_por_id(os_id)
    if not os_dados:
        c.setFont("Helvetica", 10)
        c.drawString(MARGEM, ALTURA - 200, _tx("os_nao_encontrada", os_id=os_id))
        return

    _desenhar_cabecalho_oficina(c, dados_oficina)

    # Número da O.S. à direita (igual ao gerar_pdf_fiel)
    c.setFont("Helvetica-Bold", 24)
    c.drawRightString(LARGURA - MARGEM, ALTURA - 148, str(os_dados.get("id") or os_id))
    c.setFont("Helvetica-Oblique", 8.8)
    c.drawRightString(LARGURA - MARGEM, ALTURA - 178, _tx("ordem_servico"))

    # Linha divisória abaixo do cabeçalho
    c.setLineWidth(1)
    c.setStrokeColorRGB(0, 0, 0)
    c.line(MARGEM, ALTURA - 190, LARGURA - MARGEM, ALTURA - 190)

    y = ALTURA - 210
    c.setFont("Helvetica-Bold", 10)
    c.drawString(MARGEM, y, _tx("rotulo_data", valor=os_dados.get('data') or '—'))
    y -= 16
    c.drawString(MARGEM, y, _tx("rotulo_cliente", valor=os_dados.get('cliente') or '—'))
    y -= 16
    c.drawString(MARGEM, y, _tx("rotulo_telefone", valor=os_dados.get('telefone_cliente_whatsapp') or '—'))
    y -= 16
    c.drawString(MARGEM, y, _tx("rotulo_equipamento", valor=os_dados.get('equipamento') or '—'))
    y -= 16
    c.drawString(MARGEM, y, _tx("rotulo_defeito", valor=os_dados.get('defeito') or '—'))
    y -= 16
    c.drawString(MARGEM, y, _tx("rotulo_status", valor=os_dados.get('status') or '—'))
    y -= 16
    c.drawString(MARGEM, y, _tx("rotulo_data_finalizacao", valor=os_dados.get('data_finalizacao') or '—'))
    y -= 16
    c.drawString(MARGEM, y, _tx("rotulo_data_entrega", valor=os_dados.get('data_entrega') or '—'))
    y -= 22
    c.line(MARGEM, y, LARGURA - MARGEM, y)
    y -= 14

    # Equipamentos (todos vinculados à mesma O.S.)
    c.setFont("Helvetica-Bold", 10)
    c.drawString(MARGEM, y, _tx("equipamentos_vinculados"))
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
            c.drawString(MARGEM + 10, y - 12, _tx("defeito_item", valor=equip_defeito))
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
                _moeda = "R$" if _TEXTOS_DOSSIE_ATUAL is _TEXTOS_DOSSIE["pt_BR"] else "BRL"
                c.drawString(MARGEM + 20, y, f"- {desc}  x{qtd}  {_moeda} {unit:.2f}  = {_moeda} {total:.2f}")
                total_geral += total
                y -= 12
        y -= 8

    y -= 6
    c.setFont("Helvetica-Bold", 10)
    c.drawString(MARGEM, y, _tx("valor_total", valor=f"{float(os_dados.get('valor_total') or 0):.2f}"))
    y -= 14
    c.drawString(MARGEM, y, _tx("sinal", valor=f"{float(os_dados.get('sinal') or 0):.2f}"))
    y -= 14
    c.drawString(MARGEM, y, _tx("saldo", valor=f"{float(os_dados.get('saldo') or 0):.2f}"))


def _desenhar_parte2_dossie(c, os_id: int,
                            encerramento_antecipado: bool = False,
                            destino_decisao: str | None = None,
                            data_encerramento: str | None = None,
                            justificativa: str | None = None,
                            autorizacao_data_hora: str | None = None,
                            autorizacao_responsavel: str | None = None,
                            dados_oficina=None):
    """Parte 2: dossiê de acompanhamento com histórico cronológico."""
    c.showPage()
    acompanhamento = obter_acompanhamento_os(os_id) or {}
    dias_efetivos = calcular_dias_efetivos(os_id)
    try:
        _ciclos_pdf = listar_ciclos_acompanhamento(int(os_id)) or []
    except Exception:
        logger.exception("Falha ao listar ciclos da O.S. %s.", os_id)
        _ciclos_pdf = []
    if _ciclos_pdf:
        _numero_ciclo_atual_pdf = int(_ciclos_pdf[-1].get("numero_ciclo") or 1)
    else:
        _numero_ciclo_atual_pdf = int(acompanhamento.get("numero_ciclo_atual") or 1)
    if dados_oficina is None:
        dados_oficina = _obter_dados_oficina()

    _desenhar_cabecalho_parte2(c, dados_oficina, os_id)

    c.setFont("Helvetica-Bold", 15)
    c.drawString(MARGEM, ALTURA - 215, _tx("dossie_titulo"))
    c.setLineWidth(1)
    c.line(MARGEM, ALTURA - 225, LARGURA - MARGEM, ALTURA - 225)

    y = ALTURA - 255
    c.setFont("Helvetica-Bold", 10)
    c.drawString(MARGEM, y, _tx("num_os", valor=os_id))
    y -= 16
    c.drawString(MARGEM, y, _tx("p2_cliente", valor=acompanhamento.get('cliente') or '—'))
    y -= 16
    c.drawString(MARGEM, y, _tx("p2_disponibilidade", valor=acompanhamento.get('data_entrada_fisica') or '—'))
    y -= 16
    c.drawString(MARGEM, y, _tx("p2_origem", valor=acompanhamento.get('origem_ciclo') or '—'))
    y -= 16
    c.drawString(MARGEM, y, _tx("p2_dias", valor=f"{dias_efetivos:.2f}"))
    y -= 16
    c.drawString(MARGEM, y, _tx("p2_etapa", valor=acompanhamento.get('etapa') or '—'))
    y -= 16
    c.drawString(MARGEM, y, _tx("p2_custodia", valor=acompanhamento.get('situacao_custodia') or '—'))
    y -= 16
    c.drawString(MARGEM, y, _tx("p2_encerramento", valor=acompanhamento.get('data_encerramento_administrativo') or '—'))
    y -= 16
    c.drawString(MARGEM, y, _tx("p2_decisao", valor=acompanhamento.get('destino_decisao') or '—'))
    y -= 16
    c.drawString(MARGEM, y, _tx("ciclo_atual_linha", numero=_numero_ciclo_atual_pdf, total=max(1, len(_ciclos_pdf))))
    y -= 22
    c.line(MARGEM, y, LARGURA - MARGEM, y)
    y -= 14

    # Encerramento antecipado por autorização expressa do cliente
    if encerramento_antecipado:
        c.setFont("Helvetica-Bold", 11)
        c.setFillColorRGB(0.2, 0.4, 0.2)
        c.drawString(MARGEM, y, _tx("enc_ant_titulo"))
        c.setFillColorRGB(0, 0, 0)
        y -= 18
        c.setFont("Helvetica", 9)
        c.drawString(MARGEM, y, _tx("enc_ant_data", valor=data_encerramento or '—'))
        y -= 14
        c.drawString(MARGEM, y, _tx("enc_ant_destino", valor=destino_decisao or '—'))
        y -= 14
        if justificativa:
            c.drawString(MARGEM, y, _tx("enc_ant_justificativa", valor=justificativa))
            y -= 14
        if autorizacao_data_hora:
            c.drawString(MARGEM, y, _tx("enc_ant_autorizacao_em", valor=autorizacao_data_hora))
            y -= 14
        if autorizacao_responsavel:
            c.drawString(MARGEM, y, _tx("enc_ant_autorizado_por", valor=autorizacao_responsavel))
            y -= 14
        c.drawString(MARGEM, y, _tx("enc_ant_nota1"))
        y -= 14
        c.drawString(MARGEM, y, _tx("enc_ant_nota2"))
        y -= 14
        c.drawString(MARGEM, y, _tx("enc_ant_nota3"))
        y -= 22
        c.line(MARGEM, y, LARGURA - MARGEM, y)
        y -= 14

    # Marcos do acompanhamento
    c.setFont("Helvetica-Bold", 10)
    c.drawString(MARGEM, y, _tx("marcos_titulo"))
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
            _desenhar_cabecalho_parte2(c, dados_oficina, os_id)
            y = ALTURA - 255
        atingido = _tx("sim") if dias_efetivos >= limite else _tx("nao")
        c.drawString(MARGEM, y, _tx("marco_linha", tipo=tipo, limite=limite, atingido=atingido))
        y -= 14
    y -= 14

    # ------------------------------------------------------------------
    # Fase 6R: histórico separado por ciclo de acompanhamento.
    # Cada ciclo tem secao propria (inicio/encerramento/prorrogacoes/
    # comunicacoes/periodos de ausencia/cronologia/destinacao/anexos);
    # registros legados sem ciclo definido vao para secao final propria,
    # sem serem apresentados como pertencentes ao ciclo atual.
    # ------------------------------------------------------------------
    def _chave_ciclo_pdf(_ciclo):
        return int(_ciclo["id"]) if _ciclo and _ciclo.get("id") is not None else 0

    _mapa_ciclos_pdf = {_chave_ciclo_pdf(_c): _c for _c in _ciclos_pdf}
    if acompanhamento.get("ciclo_atual_id") is not None:
        _chave_atual_pdf = int(acompanhamento["ciclo_atual_id"])
    elif _ciclos_pdf:
        _chave_atual_pdf = _chave_ciclo_pdf(_ciclos_pdf[-1])
    else:
        _chave_atual_pdf = None

    def _atribuir_ciclo_pdf(ciclo_id_val, data_ref):
        if ciclo_id_val is not None and int(ciclo_id_val) in _mapa_ciclos_pdf:
            return int(ciclo_id_val)
        _dt_ref = _parse_dt_dossie(data_ref)
        if _dt_ref is not None:
            # Fase 6T: itera ciclos do mais recente para o mais antigo
            # para que fronteira compartilhada vá ao ciclo mais recente.
            for _c in sorted(_ciclos_pdf, key=lambda x: (x.get("data_inicio") or ""), reverse=True):
                _ini = _parse_dt_dossie(_c.get("data_inicio"))
                _fim = _parse_dt_dossie(_c.get("data_encerramento"))
                if _ini is not None and _dt_ref < _ini:
                    continue
                if _fim is not None and _dt_ref > _fim:
                    continue
                return _chave_ciclo_pdf(_c)
        if len(_ciclos_pdf) == 1:
            return _chave_ciclo_pdf(_ciclos_pdf[0])
        return None

    def _agrupar_por_ciclo_pdf(registros, campo_data):
        _grupos = {_chave_ciclo_pdf(_c): [] for _c in _ciclos_pdf}
        _grupos[None] = []
        for _reg in registros or []:
            _ch = _atribuir_ciclo_pdf(_reg.get("ciclo_id"), _reg.get(campo_data))
            _grupos.setdefault(_ch, []).append(_reg)
        return _grupos

    def _carregar_todos_pdf(funcao, _rotulo):
        try:
            return funcao(os_id, incluir_todos_ciclos=True) or []
        except Exception:
            logger.exception("Falha ao carregar %s da O.S. %s.", _rotulo, os_id)
            return []

    _prorrogacoes_todas = _carregar_todos_pdf(listar_prorrogacoes_abandono, "prorrogações")
    _notificacoes_todas = _carregar_todos_pdf(listar_notificacoes_abandono, "notificações")
    _periodos_todos = _carregar_todos_pdf(listar_periodos_ausencia, "períodos de ausência")
    _anexos_todos = _carregar_todos_pdf(listar_anexos_abandono, "anexos")
    _grupos_prorrog_pdf = _agrupar_por_ciclo_pdf(_prorrogacoes_todas, "contato_data_hora")
    _grupos_comunic_pdf = _agrupar_por_ciclo_pdf(_notificacoes_todas, "data_planejada")
    _grupos_periodos_pdf = _agrupar_por_ciclo_pdf(_periodos_todos, "periodo_inicio")
    _grupos_anexos_pdf = _agrupar_por_ciclo_pdf(_anexos_todos, "data_registro")

    try:
        _historico_todo = obter_historico_os(os_id) or []
    except Exception:
        logger.exception("Falha ao carregar histórico da O.S. %s.", os_id)
        _historico_todo = []
    _historico_todo = sorted(_historico_todo, key=lambda h: str(h.get("data_hora") or ""))
    _grupos_historico_pdf = _agrupar_por_ciclo_pdf(_historico_todo, "data_hora")

    _anexos_por_evento_pdf = {}
    for _a in _anexos_todos:
        _hid = _a.get("historico_id")
        if _hid is not None:
            _anexos_por_evento_pdf.setdefault(int(_hid), []).append(_a)

    def _pagina_se_preciso_pdf(y_atual, minimo=100):
        if y_atual < minimo:
            c.showPage()
            _desenhar_cabecalho_parte2(c, dados_oficina, os_id)
            return ALTURA - 255
        return y_atual

    def _titulo_secao_pdf(texto, y_atual):
        y_atual = _pagina_se_preciso_pdf(y_atual, minimo=110)
        c.setFont("Helvetica-Bold", 10)
        c.drawString(MARGEM, y_atual, texto)
        return y_atual - 16

    def _desenhar_eventos_pdf(eventos, y_atual):
        if not eventos:
            c.setFont("Helvetica", 9)
            c.drawString(MARGEM, y_atual, _tx("cronologia_nenhum"))
            return y_atual - 16
        c.setFont("Helvetica", 9)
        for _h in eventos:
            y_atual = _pagina_se_preciso_pdf(y_atual, minimo=120)
            _data_hora = str(_h.get("data_hora") or "—")
            _acao = str(_h.get("acao") or "—")
            _usuario_ev = str(_h.get("usuario") or "—")
            c.drawString(MARGEM, y_atual, f"- {_data_hora} | {_acao} | {_usuario_ev}")
            y_atual -= 13
            _detalhes = str(_h.get("detalhes") or "—")
            for _linha_det in _quebrar_texto(c, _detalhes, "Helvetica", 8, LARGURA - 2 * MARGEM - 25):
                y_atual = _pagina_se_preciso_pdf(y_atual)
                c.drawString(MARGEM + 15, y_atual, _linha_det)
                y_atual -= 12
            _hid_ev = _h.get("id")
            if _hid_ev is not None:
                for _a in _anexos_por_evento_pdf.get(int(_hid_ev), []):
                    y_atual = _pagina_se_preciso_pdf(y_atual)
                    _nome = str(_a.get("nome_arquivo") or "—")
                    _tipo = str(_a.get("tipo") or _tx("tipo_documento_padrao"))
                    _data_reg = str(_a.get("data_registro") or "—")[:16]
                    c.drawString(MARGEM + 15, y_atual, _tx("anexo_linha", nome=_nome, tipo=_tipo, data=_data_reg))
                    y_atual -= 13
                    _caminho = _a.get("caminho_arquivo")
                    if _caminho and os.path.isfile(_caminho):
                        _ext = os.path.splitext(_caminho)[1].lower()
                        if _ext in (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp"):
                            try:
                                _img_w, _img_h = 90, 65
                                if y_atual < _img_h + 40:
                                    c.showPage()
                                    _desenhar_cabecalho_parte2(c, dados_oficina, os_id)
                                    y_atual = ALTURA - 255
                                c.drawImage(_caminho, MARGEM + 15, y_atual - _img_h,
                                            width=_img_w, height=_img_h,
                                            preserveAspectRatio=True, mask='auto')
                                y_atual -= _img_h + 12
                            except Exception:
                                logger.exception("Falha ao inserir imagem %s no PDF.", _caminho)
                                c.drawString(MARGEM + 30, y_atual, _tx("imagem_falha", nome=_nome))
                                y_atual -= 12
                        elif _ext == ".txt":
                            try:
                                with open(_caminho, "r", encoding="utf-8", errors="replace") as _ftxt:
                                    _linhas_txt = _ftxt.read().splitlines()
                            except Exception:
                                logger.exception("Falha ao ler anexo txt %s.", _caminho)
                                _linhas_txt = []
                            c.setFont("Helvetica", 8)
                            c.drawString(MARGEM + 30, y_atual, _tx("txt_conteudo_titulo", nome=_nome))
                            y_atual -= 12
                            for _linha_bruta in _linhas_txt:
                                for _linha_txt in _quebrar_texto(c, _linha_bruta, "Helvetica", 8, LARGURA - 2 * MARGEM - 40) or [""]:
                                    y_atual = _pagina_se_preciso_pdf(y_atual)
                                    c.setFont("Helvetica", 8)
                                    c.drawString(MARGEM + 30, y_atual, _linha_txt)
                                    y_atual -= 12
                            y_atual -= 4
                        elif _ext == ".pdf":
                            c.setFont("Helvetica", 8)
                            c.drawString(MARGEM + 30, y_atual, _tx("pdf_incorporado_evento", nome=_nome))
                            y_atual -= 12
                            c.drawString(MARGEM + 30, y_atual, _tx("original_preservado", caminho=_caminho))
                            y_atual -= 13
                        else:
                            c.setFont("Helvetica", 8)
                            c.drawString(MARGEM + 30, y_atual, _tx("formato_nao_incorporado_evento", nome=_nome, caminho=_caminho))
                            y_atual -= 13
            y_atual -= 8
        return y_atual

    def _desenhar_anexo_sem_evento_pdf(_a, y_atual):
        _nome_anexo = str(_a.get("nome_arquivo") or "—")
        _tipo_anexo = str(_a.get("tipo") or _tx("tipo_documento_padrao"))
        _data_anexo = str(_a.get("data_registro") or "—")[:16]
        c.setFont("Helvetica", 9)
        c.drawString(MARGEM, y_atual, f"- {_nome_anexo} ({_tipo_anexo}) | {_data_anexo}")
        y_atual -= 13
        _caminho_anexo = _a.get("caminho_arquivo")
        if _caminho_anexo and os.path.isfile(_caminho_anexo):
            _ext_anexo = os.path.splitext(_caminho_anexo)[1].lower()
            if _ext_anexo == ".txt":
                try:
                    with open(_caminho_anexo, "r", encoding="utf-8", errors="replace") as _ftxt:
                        _linhas_txt = _ftxt.read().splitlines()
                except Exception:
                    logger.exception("Falha ao ler anexo txt %s.", _caminho_anexo)
                    _linhas_txt = []
                c.setFont("Helvetica", 8)
                for _linha_bruta in _linhas_txt:
                    for _linha_txt in _quebrar_texto(c, _linha_bruta, "Helvetica", 8, LARGURA - 2 * MARGEM - 40) or [""]:
                        y_atual = _pagina_se_preciso_pdf(y_atual)
                        c.setFont("Helvetica", 8)
                        c.drawString(MARGEM + 15, y_atual, _linha_txt)
                        y_atual -= 12
                c.setFont("Helvetica", 9)
            elif _ext_anexo == ".pdf":
                c.setFont("Helvetica", 8)
                c.drawString(MARGEM + 15, y_atual, _tx("pdf_incorporado_adicional", caminho=_caminho_anexo))
                y_atual -= 13
                c.setFont("Helvetica", 9)
            elif _ext_anexo in (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp"):
                try:
                    _img_w, _img_h = 90, 65
                    if y_atual < _img_h + 40:
                        c.showPage()
                        _desenhar_cabecalho_parte2(c, dados_oficina, os_id)
                        y_atual = ALTURA - 255
                    c.drawImage(_caminho_anexo, MARGEM + 15, y_atual - _img_h,
                                width=_img_w, height=_img_h,
                                preserveAspectRatio=True, mask='auto')
                    y_atual -= _img_h + 12
                except Exception:
                    logger.exception("Falha ao inserir imagem %s no PDF.", _caminho_anexo)
                    c.drawString(MARGEM + 15, y_atual, _tx("imagem_falha", nome=_nome_anexo))
                    y_atual -= 12
            else:
                c.setFont("Helvetica", 8)
                c.drawString(MARGEM + 15, y_atual, _tx("formato_nao_incorporado_adicional", caminho=_caminho_anexo))
                y_atual -= 13
                c.setFont("Helvetica", 9)
        return y_atual

    _itens_pdf = [(_c, _chave_ciclo_pdf(_c), "ciclo") for _c in _ciclos_pdf]
    if not _itens_pdf:
        _itens_pdf = [(None, None, "legado")]
    elif (
        _grupos_prorrog_pdf.get(None) or _grupos_comunic_pdf.get(None)
        or _grupos_periodos_pdf.get(None) or _grupos_historico_pdf.get(None)
        or [a for a in _grupos_anexos_pdf.get(None, []) if a.get("historico_id") is None]
    ):
        _itens_pdf.append((None, None, "sem_ciclo"))

    for _ciclo, _chave, _modo in _itens_pdf:
        _mostrar_vazias = _modo != "sem_ciclo"
        if _modo == "ciclo":
            _numero_ciclo = int(_ciclo.get("numero_ciclo") or 1)
            _rotulo_modo = _tx("ciclo_atual_rotulo") if _chave == _chave_atual_pdf else _tx("ciclo_anterior_rotulo")
            y = _pagina_se_preciso_pdf(y, minimo=170)
            c.setFont("Helvetica-Bold", 11)
            c.drawString(MARGEM, y, f"{_tx('ciclo_titulo', numero=_numero_ciclo)} {_rotulo_modo}")
            y -= 18
            c.setFont("Helvetica", 9)
            c.drawString(MARGEM, y, _tx("ciclo_inicio", valor=_fmt_data_hora(_ciclo.get("data_inicio"))))
            y -= 14
            if _ciclo.get("data_encerramento"):
                c.drawString(MARGEM, y, _tx("ciclo_encerramento", valor=_fmt_data_hora(_ciclo.get("data_encerramento"))))
            else:
                c.drawString(MARGEM, y, _tx("ciclo_encerramento_pendente"))
            y -= 14
            if _ciclo.get("motivo_encerramento"):
                c.drawString(MARGEM, y, _tx("ciclo_motivo", valor=_ciclo.get("motivo_encerramento")))
                y -= 14
            if _ciclo.get("origem_ciclo"):
                c.drawString(MARGEM, y, _tx("ciclo_origem", valor=_ciclo.get("origem_ciclo")))
                y -= 14
            if _ciclo.get("dias_efetivos_final") is not None:
                _dias_ciclo_txt = f"{float(_ciclo.get('dias_efetivos_final') or 0):.2f}"
            elif _chave == _chave_atual_pdf:
                _dias_ciclo_txt = f"{dias_efetivos:.2f}"
            else:
                _dias_ciclo_txt = "—"
            c.drawString(MARGEM, y, _tx("ciclo_dias_linha", valor=_dias_ciclo_txt))
            y -= 20
        elif _modo == "sem_ciclo":
            y -= 10
            y = _titulo_secao_pdf(_tx("sem_ciclo_titulo"), y)

        # Prorrogações do ciclo
        _rows_prorrog = sorted(
            _grupos_prorrog_pdf.get(_chave, []), key=lambda r: int(r.get("id") or 0)
        )
        if _rows_prorrog or _mostrar_vazias:
            y = _titulo_secao_pdf(_tx("prorrog_titulo"), y)
            if not _rows_prorrog:
                c.setFont("Helvetica", 9)
                c.drawString(MARGEM, y, _tx("prorrog_nenhuma"))
                y -= 16
            else:
                c.setFont("Helvetica", 9)
                for _r in _rows_prorrog:
                    y = _pagina_se_preciso_pdf(y)
                    c.drawString(MARGEM, y, _tx("prorrog_contato", contato=_r.get("contato_data_hora") or '—', prazo=_r.get("prazo_concedido_dias_corridos") or 0))
                    y -= 13
                    c.drawString(MARGEM + 15, y, _tx("prorrog_pausa", inicio=_r.get("data_inicio_pausa") or '—', fim=_r.get("data_fim_pausa") or '—', limite=_r.get("data_limite") or '—'))
                    y -= 13
                    c.drawString(MARGEM + 15, y, _tx("prorrog_just", just=_r.get("justificativa") or '—', resp=_r.get("responsavel") or '—', situ=_r.get("situacao") or '—'))
                    y -= 16
            y -= 10

        # Comunicações/notificações do ciclo
        _rows_comunic = sorted(
            _grupos_comunic_pdf.get(_chave, []), key=lambda r: int(r.get("id") or 0)
        )
        if _rows_comunic or _mostrar_vazias:
            y = _titulo_secao_pdf(_tx("comunic_titulo"), y)
            if not _rows_comunic:
                c.setFont("Helvetica", 9)
                c.drawString(MARGEM, y, _tx("comunic_nenhuma"))
                y -= 16
            else:
                c.setFont("Helvetica", 9)
                for _r in _rows_comunic:
                    y = _pagina_se_preciso_pdf(y)
                    c.drawString(MARGEM, y, _tx("comunic_linha1", tipo=_r.get("tipo_evento") or '—', canal=_r.get("canal") or '—', resultado=_r.get("resultado") or '—'))
                    y -= 13
                    c.drawString(MARGEM + 15, y, _tx("comunic_linha2", planejada=_r.get("data_planejada") or '—', tentativa=_r.get("data_tentativa") or '—', resp=_r.get("responsavel") or '—'))
                    y -= 13
                    c.drawString(MARGEM + 15, y, _tx("comunic_linha3", dest=_r.get("destinatario") or '—', resposta=_r.get("resposta_cliente") or '—'))
                    y -= 16
            y -= 10

        # Períodos de ausência do ciclo
        _rows_periodos = sorted(
            _grupos_periodos_pdf.get(_chave, []),
            key=lambda r: (int(r.get("marco_dias") or 0), str(r.get("periodo_inicio") or ""), int(r.get("id") or 0)),
        )
        if _rows_periodos or _mostrar_vazias:
            y = _titulo_secao_pdf(_tx("periodos_titulo"), y)
            if not _rows_periodos:
                c.setFont("Helvetica", 9)
                c.drawString(MARGEM, y, _tx("periodo_nenhum"))
                y -= 16
            else:
                c.setFont("Helvetica", 9)
                for _r in _rows_periodos:
                    y = _pagina_se_preciso_pdf(y)
                    c.drawString(MARGEM, y, _tx(
                        "periodo_linha",
                        marco=_r.get("marco_dias") or 0,
                        inicio=_fmt_data_hora(_r.get("periodo_inicio")),
                        fim=_fmt_data_hora(_r.get("periodo_fim")),
                        situacao=_r.get("situacao") or '—',
                    ))
                    y -= 14
            y -= 10

        # Cronologia do ciclo
        _eventos_ciclo = _grupos_historico_pdf.get(_chave, [])
        if _eventos_ciclo or _mostrar_vazias:
            y = _titulo_secao_pdf(_tx("cronologia_titulo"), y)
            y = _desenhar_eventos_pdf(_eventos_ciclo, y)
            y -= 10

        # Destinação (ciclo atual ou legado global)
        if _modo != "sem_ciclo":
            y = _titulo_secao_pdf(_tx("dest_titulo"), y)
            c.setFont("Helvetica", 9)
            if _ciclo is not None and _chave != _chave_atual_pdf:
                _decisao_ciclo = _ciclo.get("destino_decisao") or _tx("dest_nao_definida")
                _execucao_ciclo = _tx("nao")
                _pdf_ciclo = '—'
            else:
                _decisao_ciclo = acompanhamento.get('destino_decisao') or _tx("dest_nao_definida")
                _execucao_ciclo = _tx("sim") if acompanhamento.get('destino_executada') else _tx("nao")
                _pdf_ciclo = acompanhamento.get('caminho_pdf_dossie') or '—'
            c.drawString(MARGEM, y, _tx("dest_decisao", valor=_decisao_ciclo))
            y -= 14
            c.drawString(MARGEM, y, _tx("dest_execucao", valor=_execucao_ciclo))
            y -= 14
            c.drawString(MARGEM, y, _tx("dest_pdf", valor=_pdf_ciclo))
            y -= 22

        # Anexos sem vínculo a evento, do ciclo
        _anexos_sem_evento_ciclo = sorted(
            [a for a in _grupos_anexos_pdf.get(_chave, []) if a.get("historico_id") is None],
            key=lambda x: (str(x.get("data_registro") or ""), int(x.get("id") or 0)),
        )
        if _anexos_sem_evento_ciclo:
            y = _titulo_secao_pdf(_tx("anexos_adicionais_titulo"), y)
            for _a in _anexos_sem_evento_ciclo:
                y = _pagina_se_preciso_pdf(y, minimo=120)
                y = _desenhar_anexo_sem_evento_pdf(_a, y)
            y -= 8
        y -= 10

    c.line(MARGEM, y, LARGURA - MARGEM, y)
    y -= 14
    c.setFont("Helvetica-Oblique", 8)
    c.drawString(MARGEM, y, _tx("nota_final"))


def _pagina_titulo_pdf_bytes(titulo: str, detalhe: str) -> bytes:
    """Gera uma página-título simples (A4) para identificar um anexo PDF."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    y = ALTURA - 120
    c.setFont("Helvetica-Bold", 13)
    for linha in _quebrar_texto(c, titulo, "Helvetica-Bold", 13, LARGURA - 2 * MARGEM):
        c.drawString(MARGEM, y, linha)
        y -= 18
    y -= 8
    c.setFont("Helvetica", 9)
    for linha in _quebrar_texto(c, detalhe, "Helvetica", 9, LARGURA - 2 * MARGEM):
        if y < 100:
            c.showPage()
            y = ALTURA - 100
            c.setFont("Helvetica", 9)
        c.drawString(MARGEM, y, linha)
        y -= 14
    c.save()
    return buf.getvalue()


def _montar_pdf_final(caminho_principal_tmp: str, caminho_pdf: str, os_id: int) -> None:
    """Monta o PDF final: corpo principal + PDFs anexados + paginação contínua.

    Cada anexo PDF é precedido de página-título e incorporado ao final do
    dossiê. Se a incorporação falhar (arquivo corrompido/protegido), insere
    página de identificação com a limitação, preservando o original.
    Ao final, carimba em todas as páginas o rodapé com ``Página X de Y``
    contínuo (incluindo as páginas anexadas).
    """
    try:
        from pypdf import PdfReader, PdfWriter
    except Exception:
        logger.exception("pypdf indisponível; dossiê será gravado sem incorporação de anexos PDF.")
        shutil.copy2(caminho_principal_tmp, caminho_pdf)
        return

    writer = PdfWriter()
    leitor_principal = PdfReader(caminho_principal_tmp)
    for pagina in leitor_principal.pages:
        writer.add_page(pagina)

    try:
        anexos = listar_anexos_abandono(int(os_id), incluir_todos_ciclos=True) or []
    except Exception:
        logger.exception("Falha ao carregar anexos para incorporação ao dossiê da O.S. %s.", os_id)
        anexos = []
    # Fase 6R: anexos de todos os ciclos sao incorporados, identificados
    # como pertencentes ao seu ciclo (anterior ou atual) na pagina-titulo.
    _mapa_ciclos_montar: dict[int, dict[str, Any]] = {}
    _ciclo_atual_montar: int | None = None
    try:
        for _ciclo_m in listar_ciclos_acompanhamento(int(os_id)) or []:
            if _ciclo_m.get("id") is not None:
                _mapa_ciclos_montar[int(_ciclo_m["id"])] = _ciclo_m
        _acomp_montar = obter_acompanhamento_os(int(os_id)) or {}
        if _acomp_montar.get("ciclo_atual_id") is not None:
            _ciclo_atual_montar = int(_acomp_montar["ciclo_atual_id"])
    except Exception:
        logger.exception("Falha ao carregar ciclos para identificacao de anexos da O.S. %s.", os_id)
    anexos_ordenados = sorted(
        anexos, key=lambda a: (str(a.get("data_registro") or ""), int(a.get("id") or 0))
    )

    for anexo in anexos_ordenados:
        caminho_anexo = str(anexo.get("caminho_arquivo") or "")
        if not caminho_anexo.lower().endswith(".pdf") or not os.path.isfile(caminho_anexo):
            continue
        nome_anexo = str(anexo.get("nome_arquivo") or os.path.basename(caminho_anexo))
        _detalhe_titulo = _tx("anexo_pdf_original", os_id=os_id, caminho=caminho_anexo)
        _cid_anexo = anexo.get("ciclo_id")
        _ciclo_anexo = _mapa_ciclos_montar.get(int(_cid_anexo)) if _cid_anexo is not None else None
        if _ciclo_anexo is not None:
            _rotulo_ciclo = _tx(
                "anexo_ciclo_detalhe",
                numero=int(_ciclo_anexo.get("numero_ciclo") or 1),
                inicio=_fmt_data_hora(str(_ciclo_anexo.get("data_inicio") or "")),
                fim=_fmt_data_hora(str(_ciclo_anexo.get("data_encerramento") or "")),
            )
            _detalhe_titulo = f"{_detalhe_titulo} | {_rotulo_ciclo}"
            if _ciclo_atual_montar is not None and int(_cid_anexo) != _ciclo_atual_montar:
                _detalhe_titulo = f"{_tx('ciclo_documento_anterior')} | {_detalhe_titulo}"
        titulo_bytes = _pagina_titulo_pdf_bytes(
            _tx("anexo_pdf_titulo", nome=nome_anexo),
            _detalhe_titulo,
        )
        writer.add_page(PdfReader(io.BytesIO(titulo_bytes)).pages[0])
        try:
            leitor_anexo = PdfReader(caminho_anexo)
            if getattr(leitor_anexo, "is_encrypted", False):
                leitor_anexo.decrypt("")
            for pagina in leitor_anexo.pages:
                writer.add_page(pagina)
        except Exception:
            logger.exception(
                "Não foi possível incorporar o anexo PDF %s ao dossiê da O.S. %s; original preservado.",
                caminho_anexo,
                os_id,
            )
            aviso_bytes = _pagina_titulo_pdf_bytes(
                _tx("anexo_nao_incorporado_titulo", nome=nome_anexo),
                _tx("anexo_nao_incorporado_detalhe", caminho=caminho_anexo),
            )
            writer.add_page(PdfReader(io.BytesIO(aviso_bytes)).pages[0])

    total_paginas = len(writer.pages)
    for indice, pagina in enumerate(writer.pages, start=1):
        largura_pagina = float(pagina.mediabox.width or LARGURA)
        altura_pagina = float(pagina.mediabox.height or ALTURA)
        buf = io.BytesIO()
        overlay = canvas.Canvas(buf, pagesize=(largura_pagina, altura_pagina))
        overlay.setFont("Helvetica", 8)
        overlay.setFillColorRGB(0.4, 0.4, 0.4)
        overlay.drawString(MARGEM, 30, _tx("rodape_titulo", os_id=os_id))
        overlay.drawRightString(largura_pagina - MARGEM, 30, _tx("pagina_de", a=indice, b=total_paginas))
        overlay.save()
        pagina.merge_page(PdfReader(io.BytesIO(buf.getvalue())).pages[0])

    with open(caminho_pdf, "wb") as fh_saida:
        writer.write(fh_saida)


def gerar_pdf_dossie_abandono(os_id: int, caminho_pdf: str,
                              encerramento_antecipado: bool = False,
                              destino_decisao: str | None = None,
                              data_encerramento: str | None = None,
                              justificativa: str | None = None,
                              autorizacao_data_hora: str | None = None,
                              autorizacao_responsavel: str | None = None,
                              idioma: str | None = None) -> str:
    """Gera o PDF único do dossiê (O.S. original + dossiê de acompanhamento).

    Retorna o caminho do arquivo gerado. Levanta exceção em caso de falha.
    """
    global _TEXTOS_DOSSIE_ATUAL
    _TEXTOS_DOSSIE_ATUAL = _TEXTOS_DOSSIE[_idioma_dossie(idioma)]
    caminho_pdf = os.path.abspath(str(caminho_pdf))
    diretorio = os.path.dirname(caminho_pdf)
    if diretorio and not os.path.isdir(diretorio):
        os.makedirs(diretorio, exist_ok=True)

    dados_oficina = _obter_dados_oficina()

    fd_tmp, caminho_tmp = tempfile.mkstemp(prefix=f"dossie_os_{int(os_id)}_", suffix=".pdf")
    os.close(fd_tmp)
    try:
        c = canvas.Canvas(caminho_tmp, pagesize=A4)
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
                dados_oficina=dados_oficina,
            )
            c.save()
        except Exception:
            try:
                c.save()  # tenta finalizar para não deixar arquivo corrompido
            except Exception:
                pass
            logger.exception("Falha ao gerar PDF do dossiê da O.S. %s.", os_id)
            raise

        _montar_pdf_final(caminho_tmp, caminho_pdf, int(os_id))
    finally:
        try:
            os.remove(caminho_tmp)
        except OSError:
            pass

    if not os.path.isfile(caminho_pdf) or os.path.getsize(caminho_pdf) == 0:
        raise OSError(_tx("erro_pdf_nao_gravado", caminho=caminho_pdf))

    # Valida cabeçalho PDF
    with open(caminho_pdf, "rb") as f:
        if f.read(5) != b"%PDF-":
            raise OSError(_tx("erro_pdf_cabecalho"))

    logger.info("PDF do dossiê da O.S. %s gerado em %s.", os_id, caminho_pdf)
    return caminho_pdf
