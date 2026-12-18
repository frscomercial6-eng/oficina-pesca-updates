# -*- coding: utf-8 -*-
# -*- coding: utf-8 -*-
import json
import os
import tempfile
from datetime import datetime
from tkinter import filedialog

from fpdf import FPDF

from config import CAMINHO_BANCO, get_db_connection, enviar_arquivo_para_drive_usuario
from core.financeiro.repository import obter_total_recebido_os, registrar_recebimentos_os


TERMO_GARANTIA = (
    "TERMO DE GARANTIA: Fica assegurada a garantia de 90 (noventa) dias sobre os "
    "serviços executados e peças substituídas, contados a partir desta data de entrega, "
    "conforme o Código de Defesa do Consumidor."
)
MENSAGEM_ENTREGA = "MENSAGEM: Obrigado pela confiança! Sua carretilha está pronta para a próxima fisgada."


class ReciboPDF(FPDF):
    def header(self):
        pass

    def footer(self):
        pass


def _valor_float(valor):
    try:
        return float(valor or 0)
    except Exception:
        return 0.0


def _normalizar_id_os(dados_os):
    if isinstance(dados_os, dict):
        return int(dados_os.get("id") or dados_os.get("os_id") or 0)
    return int(dados_os[0]) if dados_os else 0


def _obter_dados_os(cursor, os_id):
    cursor.execute(
        """
        SELECT id, COALESCE(cliente,''), COALESCE(equipamento,''), COALESCE(defeito,''),
               COALESCE(valor_total,0), COALESCE(saldo,0), COALESCE(itens_detalhes,''),
               COALESCE(data,''), COALESCE(status,''), COALESCE(status_entrega,''),
               COALESCE(data_entrega,'')
        FROM orcamentos_aguardo
        WHERE id = ?
        """,
        (os_id,),
    )
    row = cursor.fetchone()
    if not row:
        raise ValueError(f"O.S. {os_id} nao encontrada para gerar recibo.")
    return row


def _obter_dados_oficina(cursor):
    cursor.execute(
        """
        SELECT COALESCE(nome_oficina,''), COALESCE(endereco_oficina,''), COALESCE(telefone_oficina,'')
        FROM dados_oficina
        WHERE id = 1
        """
    )
    row = cursor.fetchone() or ("", "", "")
    return row[0] or "OFICINA DE PESCA", row[1] or "", row[2] or ""


def _inserir_financeiro_entrega(cursor, os_id, cliente, pagamentos, valor_esperado, data_entrega):
    registrar_recebimentos_os(
        cursor,
        os_id,
        cliente,
        pagamentos,
        valor_esperado,
        "ENTREGA",
        data_entrega,
    )


def concluir_entrega_os(dados_os, pagamentos_entrega=None):
    """Confirma a entrega e grava os recebimentos em uma única transação."""
    os_id = _normalizar_id_os(dados_os)
    if os_id <= 0:
        raise ValueError("Identificador de O.S. invalido para confirmar a entrega.")

    data_entrega = datetime.now().strftime("%d/%m/%Y")
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        row = _obter_dados_os(cursor, os_id)
        os_id, cliente, _equipamento, _defeito, valor_total, _saldo, _itens, _data, status, status_entrega, _data_entrega_col = row
        status = str(status or "").strip().upper()
        status_entrega = str(status_entrega or "").strip().upper()
        if status == "EXCLUIDO":
            raise ValueError(f"A O.S. {os_id} esta arquivada e nao pode ser entregue.")
        if status == "ENTREGUE" or status_entrega == "ENTREGUE":
            cursor.execute(
                """
                UPDATE orcamentos_aguardo
                SET status = 'ENTREGUE',
                    status_entrega = 'ENTREGUE',
                    data_entrega = COALESCE(NULLIF(data_entrega, ''), ?)
                WHERE id = ?
                """,
                (data_entrega, os_id),
            )
            conn.commit()
            return False
        if status != "FINALIZADO":
            raise ValueError("Somente uma O.S. finalizada e aguardando retirada pode ser entregue.")

        recebido_centavos = obter_total_recebido_os(cursor, os_id)
        total_centavos = int(round(_valor_float(valor_total) * 100))
        pendente_centavos = max(0, total_centavos - recebido_centavos)
        pagamentos_entrega = list(pagamentos_entrega or [])
        if pendente_centavos:
            if not pagamentos_entrega:
                raise ValueError("Informe as formas e os valores recebidos antes de confirmar a entrega.")
            _inserir_financeiro_entrega(
                cursor,
                os_id,
                cliente,
                pagamentos_entrega,
                pendente_centavos / 100,
                data_entrega,
            )
        elif pagamentos_entrega:
            raise ValueError("A O.S. nao possui saldo pendente para receber.")

        from core.acompanhamento_os_service import registrar_saida_custodia

        registrar_saida_custodia(
            int(os_id),
            usuario="",
            cursor=cursor,
            detalhes="Saida fisica da custodia registrada na entrega da O.S.",
        )

        cursor.execute(
            """
            UPDATE orcamentos_aguardo
            SET status = 'ENTREGUE',
                status_entrega = 'ENTREGUE',
                data_entrega = ?,
                data_finalizacao = COALESCE(NULLIF(data_finalizacao, ''), ?)
            WHERE id = ? AND UPPER(COALESCE(status, '')) = 'FINALIZADO'
            """,
            (data_entrega, data_entrega, os_id),
        )
        if cursor.rowcount != 1:
            raise RuntimeError(f"Nao foi possivel atualizar o status da O.S. {os_id}.")
        conn.commit()
        return True


def obter_valor_pendente_os(os_id, valor_total):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        recebido_centavos = obter_total_recebido_os(cursor, int(os_id))
    total_centavos = int(round(_valor_float(valor_total) * 100))
    return max(0, total_centavos - recebido_centavos) / 100


def salvar_recibo_com_dialogo(parent, dados_os):
    os_id = _normalizar_id_os(dados_os)
    caminho_pdf = filedialog.asksaveasfilename(
        parent=parent,
        title="Salvar recibo",
        initialdir=os.path.dirname(CAMINHO_BANCO),
        initialfile=f"Recibo_OS_{os_id:05d}.pdf",
        defaultextension=".pdf",
        filetypes=[("Arquivo PDF", "*.pdf")],
    )
    if not caminho_pdf:
        return None
    return gerar_recibo_entrega(dados_os, caminho_pdf)


def _montar_descricao_servicos(defeito, itens_detalhes):
    texto = (defeito or "").strip()
    itens_txt = ""
    if itens_detalhes:
        try:
            import json

            itens = json.loads(itens_detalhes)
            partes = []
            for item in itens:
                if not isinstance(item, (list, tuple)) or not item:
                    continue
                desc = str(item[0] or "").strip()
                qtd = str(item[1] or "1").strip() if len(item) > 1 else "1"
                if desc:
                    partes.append(f"{qtd}x {desc}" if qtd and qtd != "1" else desc)
            itens_txt = " / ".join(partes)
        except Exception:
            itens_txt = ""

    if texto and itens_txt:
        return f"{texto} | {itens_txt}"
    return texto or itens_txt or "Servicos executados conforme ordem de servico."


def _obter_proxima_revisao_recibo(cursor, os_id):
    """Retorna a proxima revisao preventiva persistida (historico ou coluna legada)."""
    mp_base = {}
    try:
        cursor.execute(
            """
            SELECT manutencao_preventiva FROM historico_os
            WHERE os_id=? AND UPPER(COALESCE(acao, '')) IN ('FINALIZACAO', 'APROVACAO')
              AND COALESCE(manutencao_preventiva, '') <> ''
            ORDER BY id DESC LIMIT 1
            """,
            (int(os_id),),
        )
        row_hist = cursor.fetchone()
        if row_hist and row_hist[0]:
            mp_hist = json.loads(row_hist[0]) if isinstance(row_hist[0], str) else row_hist[0]
            if isinstance(mp_hist, dict):
                mp_base = mp_hist
    except Exception:
        pass
    if not mp_base:
        try:
            cursor.execute(
                "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id = ?",
                (int(os_id),),
            )
            row_col = cursor.fetchone()
            if row_col and row_col[0]:
                mp_col = json.loads(row_col[0]) if isinstance(row_col[0], str) else row_col[0]
                if isinstance(mp_col, dict):
                    mp_base = mp_col
        except Exception:
            pass
    manutencao = mp_base.get("manutencao") if isinstance(mp_base.get("manutencao"), dict) else {}
    return str(manutencao.get("proxima_revisao", "") or "").strip()


def _desenhar_bloco(pdf, y_top, via_titulo, dados, rotulo_data="Data de Entrega", termo=None, mensagem=None):
    (os_id, cliente, equipamento, descricao, valor_total, data_entrega, nome_oficina, endereco, telefone,
     total_recebido, saldo_restante, proxima_revisao) = dados
    margem = 10

    pdf.set_xy(margem, y_top)
    pdf.set_font("Arial", "B", 12)
    pdf.cell(190, 7, "RECIBO DE ENTREGA - OFICINA DE PESCA", 0, 1, "L")

    pdf.set_x(margem)
    pdf.set_font("Arial", "", 9)
    pdf.cell(190, 5, via_titulo, 0, 1, "R")

    pdf.set_x(margem)
    pdf.set_font("Arial", "", 10)
    pdf.multi_cell(190, 5, f"Dados da Oficina: {nome_oficina} | {endereco} | {telefone}")

    pdf.set_x(margem)
    pdf.multi_cell(190, 5, f"Dados do Cliente: {cliente}")

    pdf.set_x(margem)
    pdf.multi_cell(190, 5, f"N OS: {os_id}   {rotulo_data}: {data_entrega}")

    pdf.set_x(margem)
    pdf.multi_cell(190, 5, f"Equipamento: {equipamento}")

    pdf.set_x(margem)
    pdf.multi_cell(190, 5, f"Descricao dos Servicos: {descricao}")

    pdf.set_x(margem)
    pdf.set_font("Arial", "B", 11)
    pdf.cell(190, 8, f"Valor Total: R$ {valor_total:.2f}", 0, 1, "L")

    pdf.set_font("Arial", "", 10)
    pdf.multi_cell(190, 5, f"Total Recebido: R$ {total_recebido:.2f}")
    if saldo_restante > 0:
        pdf.set_x(margem)
        pdf.multi_cell(190, 5, f"Saldo Restante: R$ {saldo_restante:.2f}")
    if proxima_revisao:
        pdf.set_x(margem)
        pdf.multi_cell(190, 5, f"Proxima revisao preventiva: {proxima_revisao}")

    pdf.set_x(margem)
    pdf.set_font("Arial", "", 9)
    pdf.multi_cell(190, 4.5, termo or TERMO_GARANTIA)

    pdf.set_x(margem)
    pdf.multi_cell(190, 4.5, mensagem or MENSAGEM_ENTREGA)

    y_ass = y_top + 125
    pdf.set_xy(margem, y_ass)
    pdf.cell(80, 6, "_______________________________", 0, 0, "L")
    pdf.cell(30, 6, "", 0, 0)
    pdf.cell(80, 6, "_______________________________", 0, 1, "L")

    pdf.set_x(margem)
    pdf.set_font("Arial", "", 8)
    pdf.cell(80, 4, "Assinatura do Tecnico", 0, 0, "L")
    pdf.cell(30, 4, "", 0, 0)
    pdf.cell(80, 4, "Assinatura do Cliente", 0, 1, "L")



def gerar_recibo_entrega(dados_os, caminho_pdf):
    """Gera um PDF de uma O.S. cuja entrega ja foi confirmada."""
    os_id = _normalizar_id_os(dados_os)
    caminho_pdf = str(caminho_pdf or "").strip()
    if os_id <= 0 or not caminho_pdf:
        raise ValueError("Dados da O.S. invalidos para gerar recibo.")
    caminho_pdf = os.path.abspath(caminho_pdf)

    with get_db_connection() as conn:
        cursor = conn.cursor()
        row = _obter_dados_os(cursor, os_id)
        (os_id, cliente, equipamento, defeito, valor_total, _saldo, itens_detalhes, data_abertura,
         status, _status_entrega, data_entrega) = row
        if str(status or "").strip().upper() != "ENTREGUE":
            raise ValueError("Confirme a entrega da O.S. antes de gerar o recibo.")
        candidatos_data = [
            str(valor or "").strip()
            for valor in (data_entrega, data_abertura)
            if str(valor or "").strip() and str(valor or "").strip().upper() != "VAZIO"
        ]
        data_entrega_exibida = candidatos_data[0] if candidatos_data else datetime.now().strftime("%d/%m/%Y")
        valor_total_float = _valor_float(valor_total)
        total_recebido = obter_total_recebido_os(cursor, int(os_id)) / 100
        saldo_restante = max(0.0, valor_total_float - total_recebido)
        proxima_revisao = _obter_proxima_revisao_recibo(cursor, os_id)
        nome_oficina, endereco, telefone = _obter_dados_oficina(cursor)
        descricao_servicos = _montar_descricao_servicos(defeito, itens_detalhes)

        pdf = ReciboPDF(orientation="P", unit="mm", format="A4")
        pdf.set_auto_page_break(auto=False)
        pdf.add_page()

        dados_pdf = (
            int(os_id),
            str(cliente or ""),
            str(equipamento or ""),
            descricao_servicos,
            valor_total_float,
            data_entrega_exibida,
            nome_oficina,
            endereco,
            telefone,
            total_recebido,
            saldo_restante,
            proxima_revisao,
        )

        _desenhar_bloco(pdf, 10, "VIA OFICINA", dados_pdf)
        _desenhar_bloco(pdf, 148, "VIA CLIENTE", dados_pdf)

        pdf.set_draw_color(110, 110, 110)
        pdf.set_line_width(0.4)
        pdf.line(10, 148, 200, 148)

        diretorio = os.path.dirname(caminho_pdf)
        if not os.path.isdir(diretorio):
            raise FileNotFoundError(f"O diretorio escolhido nao existe: {diretorio}")

        arquivo_temporario = tempfile.NamedTemporaryFile(
            prefix=".recibo_",
            suffix=".pdf",
            dir=diretorio,
            delete=False,
        )
        caminho_temporario = arquivo_temporario.name
        arquivo_temporario.close()
        try:
            pdf.output(caminho_temporario)
            if not os.path.isfile(caminho_temporario) or os.path.getsize(caminho_temporario) == 0:
                raise OSError("O arquivo PDF nao foi gravado corretamente.")
            with open(caminho_temporario, "rb") as arquivo:
                if arquivo.read(5) != b"%PDF-":
                    raise OSError("O arquivo gerado nao possui um cabecalho PDF valido.")
            os.replace(caminho_temporario, caminho_pdf)
        finally:
            if os.path.exists(caminho_temporario):
                os.remove(caminho_temporario)

        if not os.path.isfile(caminho_pdf) or os.path.getsize(caminho_pdf) == 0:
            raise OSError(f"Nao foi possivel confirmar a gravacao do recibo: {caminho_pdf}")

    try:
        enviar_arquivo_para_drive_usuario(caminho_pdf, pasta_remota="Oficina de Pesca - PDFs")
    except Exception:
        pass

    try:
        if hasattr(os, "startfile"):
            os.startfile(caminho_pdf)  # type: ignore[attr-defined]
    except OSError:
        pass

    return caminho_pdf


def _data_reprovacao_formatada(cursor, os_id, data_abertura="", data_finalizacao=""):
    """Data real da reprovacao a partir do historico (sem inventar data)."""
    try:
        cursor.execute(
            """
            SELECT data_hora FROM historico_os
            WHERE os_id=? AND UPPER(COALESCE(acao, '')) = 'REPROVACAO'
              AND COALESCE(data_hora, '') <> ''
            ORDER BY id DESC LIMIT 1
            """,
            (int(os_id),),
        )
        row_hist = cursor.fetchone()
        if row_hist and row_hist[0]:
            bruto = str(row_hist[0]).strip()
            try:
                return datetime.strptime(bruto[:10], "%Y-%m-%d").strftime("%d/%m/%Y")
            except ValueError:
                return bruto[:10]
    except Exception:
        pass
    for candidato in (data_finalizacao, data_abertura):
        texto = str(candidato or "").strip()
        if texto and texto.upper() != "VAZIO":
            return texto
    return ""


def registrar_devolucao_reprovada(dados_os, usuario=""):
    """Registra a devolucao fisica de O.S. REPROVADO sem alterar o status principal.

    Nao cria pagamento nem baixa financeira. Idempotente: devolucao ja
    registrada retorna False sem duplicar historico.
    """
    os_id = _normalizar_id_os(dados_os)
    if os_id <= 0:
        raise ValueError("Identificador de O.S. invalido para registrar a devolucao.")

    data_devolucao = datetime.now().strftime("%d/%m/%Y")
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        row = _obter_dados_os(cursor, os_id)
        _id, _cliente, _equip, _defeito, _valor, _saldo, _itens, _data, status, status_entrega, _data_entrega = row
        status_norm = str(status or "").strip().upper()
        if status_norm not in ("REPROVADO", "REPROVADA"):
            raise ValueError("Somente uma O.S. reprovada pelo cliente pode ter a devolucao registrada.")
        if str(status_entrega or "").strip().upper() == "DEVOLVIDA":
            conn.commit()
            return False
        try:
            cursor.execute(
                "SELECT COUNT(*) FROM historico_os WHERE os_id=? "
                "AND UPPER(COALESCE(acao, '')) = 'DEVOLUCAO_REPROVADA'",
                (os_id,),
            )
            ja_registrada = int(cursor.fetchone()[0] or 0) > 0
        except Exception:
            ja_registrada = False
        if ja_registrada:
            cursor.execute(
                "UPDATE orcamentos_aguardo SET status_entrega = 'DEVOLVIDA' WHERE id = ?",
                (os_id,),
            )
            conn.commit()
            return False

        cursor.execute(
            """
            UPDATE orcamentos_aguardo
            SET status_entrega = 'DEVOLVIDA',
                data_entrega = CASE
                    WHEN data_entrega IS NULL OR data_entrega = ''
                         OR UPPER(data_entrega) = 'VAZIO' THEN ?
                    ELSE data_entrega
                END
            WHERE id = ? AND UPPER(COALESCE(status, '')) IN ('REPROVADO', 'REPROVADA')
            """,
            (data_devolucao, os_id),
        )
        if cursor.rowcount != 1:
            raise RuntimeError(f"Nao foi possivel registrar a devolucao da O.S. {os_id}.")

        from core.acompanhamento_os_service import registrar_saida_custodia

        registrar_saida_custodia(
            int(os_id),
            usuario=str(usuario or ""),
            cursor=cursor,
            detalhes="Saida fisica da custodia registrada na devolucao de O.S. reprovada.",
        )

        from core.os_repository import registrar_historico_os

        registrar_historico_os(
            os_id=os_id,
            status_novo=status_norm,
            acao="DEVOLUCAO_REPROVADA",
            usuario=str(usuario or ""),
            status_anterior=status_norm,
            detalhes="Equipamento devolvido ao cliente apos reprovacao do servico",
            cursor=cursor,
        )
        conn.commit()
        return True


def gerar_recibo_devolucao(dados_os, caminho_pdf):
    """Gera o recibo de devolucao de O.S. reprovada (somente leitura)."""
    os_id = _normalizar_id_os(dados_os)
    caminho_pdf = str(caminho_pdf or "").strip()
    if os_id <= 0 or not caminho_pdf:
        raise ValueError("Dados da O.S. invalidos para gerar recibo de devolucao.")
    caminho_pdf = os.path.abspath(caminho_pdf)

    with get_db_connection() as conn:
        cursor = conn.cursor()
        row = _obter_dados_os(cursor, os_id)
        (os_id, cliente, equipamento, defeito, valor_total, _saldo, itens_detalhes,
         data_abertura, status, status_entrega, _data_entrega) = row
        status_norm = str(status or "").strip().upper()
        if status_norm not in ("REPROVADO", "REPROVADA"):
            raise ValueError("O recibo de devolucao e exclusivo para O.S. reprovada pelo cliente.")
        devolvida = str(status_entrega or "").strip().upper() == "DEVOLVIDA"
        if not devolvida:
            try:
                cursor.execute(
                    "SELECT COUNT(*) FROM historico_os WHERE os_id=? "
                    "AND UPPER(COALESCE(acao, '')) = 'DEVOLUCAO_REPROVADA'",
                    (int(os_id),),
                )
                devolvida = int(cursor.fetchone()[0] or 0) > 0
            except Exception:
                devolvida = False
        if not devolvida:
            raise ValueError("Registre a devolucao do equipamento antes de gerar o recibo.")

        data_finalizacao = ""
        try:
            cursor.execute(
                "SELECT COALESCE(data_finalizacao,'') FROM orcamentos_aguardo WHERE id = ?",
                (int(os_id),),
            )
            row_fin = cursor.fetchone()
            data_finalizacao = str(row_fin[0] or "") if row_fin else ""
        except Exception:
            data_finalizacao = ""
        data_reprovacao = _data_reprovacao_formatada(
            cursor, int(os_id), data_abertura=data_abertura, data_finalizacao=data_finalizacao
        )
        valor_total_float = _valor_float(valor_total)
        total_recebido = obter_total_recebido_os(cursor, int(os_id)) / 100
        saldo_restante = max(0.0, valor_total_float - total_recebido)
        proxima_revisao = _obter_proxima_revisao_recibo(cursor, os_id)
        nome_oficina, endereco, telefone = _obter_dados_oficina(cursor)
        descricao_servicos = _montar_descricao_servicos(defeito, itens_detalhes)

        data_txt = data_reprovacao or "nao registrada"
        termo_devolucao = (
            f"TERMO DE DEVOLUCAO: O servico foi reprovado pelo cliente em {data_txt} "
            "e o equipamento esta sendo devolvido nas condicoes em que foi entregue a oficina."
        )
        mensagem_devolucao = (
            "MENSAGEM: Agradecemos a preferencia. O equipamento foi devolvido "
            "conforme registrado neste recibo."
        )

        pdf = ReciboPDF(orientation="P", unit="mm", format="A4")
        pdf.set_auto_page_break(auto=False)
        pdf.add_page()

        dados_pdf = (
            int(os_id),
            str(cliente or ""),
            str(equipamento or ""),
            descricao_servicos,
            valor_total_float,
            data_reprovacao,
            nome_oficina,
            endereco,
            telefone,
            total_recebido,
            saldo_restante,
            proxima_revisao,
        )

        _desenhar_bloco(
            pdf, 10, "VIA OFICINA", dados_pdf,
            rotulo_data="Data da Reprovacao", termo=termo_devolucao, mensagem=mensagem_devolucao,
        )
        _desenhar_bloco(
            pdf, 148, "VIA CLIENTE", dados_pdf,
            rotulo_data="Data da Reprovacao", termo=termo_devolucao, mensagem=mensagem_devolucao,
        )

        pdf.set_draw_color(110, 110, 110)
        pdf.set_line_width(0.4)
        pdf.line(10, 148, 200, 148)

        diretorio = os.path.dirname(caminho_pdf)
        if not os.path.isdir(diretorio):
            raise FileNotFoundError(f"O diretorio escolhido nao existe: {diretorio}")

        arquivo_temporario = tempfile.NamedTemporaryFile(
            prefix=".recibo_dev_",
            suffix=".pdf",
            dir=diretorio,
            delete=False,
        )
        caminho_temporario = arquivo_temporario.name
        arquivo_temporario.close()
        try:
            pdf.output(caminho_temporario)
            if not os.path.isfile(caminho_temporario) or os.path.getsize(caminho_temporario) == 0:
                raise OSError("O arquivo PDF nao foi gravado corretamente.")
            with open(caminho_temporario, "rb") as arquivo:
                if arquivo.read(5) != b"%PDF-":
                    raise OSError("O arquivo gerado nao possui um cabecalho PDF valido.")
            os.replace(caminho_temporario, caminho_pdf)
        finally:
            if os.path.exists(caminho_temporario):
                os.remove(caminho_temporario)

        if not os.path.isfile(caminho_pdf) or os.path.getsize(caminho_pdf) == 0:
            raise OSError(f"Nao foi possivel confirmar a gravacao do recibo: {caminho_pdf}")

    try:
        enviar_arquivo_para_drive_usuario(caminho_pdf, pasta_remota="Oficina de Pesca - PDFs")
    except Exception:
        pass

    try:
        if hasattr(os, "startfile"):
            os.startfile(caminho_pdf)  # type: ignore[attr-defined]
    except OSError:
        pass

    return caminho_pdf


def salvar_recibo_devolucao_com_dialogo(parent, dados_os):
    os_id = _normalizar_id_os(dados_os)
    caminho_pdf = filedialog.asksaveasfilename(
        parent=parent,
        title="Salvar recibo de devolucao",
        initialdir=os.path.dirname(CAMINHO_BANCO),
        initialfile=f"Recibo_Devolucao_OS_{os_id:05d}.pdf",
        defaultextension=".pdf",
        filetypes=[("Arquivo PDF", "*.pdf")],
    )
    if not caminho_pdf:
        return None
    return gerar_recibo_devolucao(dados_os, caminho_pdf)
