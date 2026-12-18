# -*- coding: utf-8 -*-
# -*- coding: utf-8 -*-
from typing import Optional, List, Dict, Any
import customtkinter as ctk
import tkinter as tk
import sqlite3
import math
import os
import json
import re
import concurrent.futures
import copy
import time
import queue
import unicodedata
import html
import uuid
import base64
import configparser
import traceback
import threading
import subprocess
import webbrowser
import socket
import urllib.request
try:
    import psutil
except Exception:
    psutil = None
from urllib.parse import quote, quote_plus, urljoin, urlparse, parse_qs, unquote
from tkinter import ttk, filedialog, messagebox, simpledialog
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4
from datetime import datetime
# Corrige imports ausentes para web scraping
from urllib.request import Request, urlopen
import busca_vista_catalogo
import busca_vista_fontes
import rede_validacao
import busca_vista_pdf
from busca_vista_pdf import texto_pdf_ilegivel as _texto_pdf_ilegivel, peca_parece_dado_pessoal as _peca_parece_dado_pessoal
from busca_vista_visualizador import VisualizadorPdfBuscaVista, baixar_pdf, baixar_pdf_marine, baixar_imagem
from core.financeiro.calculos import OSCalculator, formatar_monetario
from core.i18n import t
from core.os_repository import (
    garantir_colunas_orcamentos_aguardo as garantir_colunas_orcamentos_aguardo_repo,
    obter_proximo_numero_orcamento_oficial as obter_proximo_numero_orcamento_oficial_repo,
    registrar_historico_os,
    salvar_orcamento_aguardo_oficial as salvar_orcamento_aguardo_oficial_repo,
)
from core.acompanhamento_os_service import (
    criar_acompanhamento_os,
    criar_acompanhamento_os_a_partir_orcamento,
    criar_ou_obter_acompanhamento_orcamento,
    encerrar_ciclo_orcamento as encerrar_ciclo_orcamento_service,
    reverter_acompanhamento_por_aprovacao_posterior as reverter_acompanhamento_aprovacao_service,
    garantir_tabelas_acompanhamento,
)
from core.os_service import (
    _subtotal_equipamento_payload as _subtotal_equipamento_payload_service,
    salvar_os_completa as salvar_os_completa_service,
)
from status_os import normalizar_status_orcamento, STATUS_ORCAMENTO, STATUS_AGUARDANDO_ORCAMENTO
from configuracao_fiscal import tentar_enviar_venda, consultar_nota_fiscal, imprimir_danfe_fiscal, _obter_estabelecimento_ativo_para_venda
from central_notas_fiscais import abrir_central_notas_fiscais
from dados_oficina import obter_modalidade_emissao, abrir_portal_oficial
from validador_fiscal import (
    obter_cliente_por_nome_telefone,
    validar_pre_emissao_nota,
    formatar_mensagem_bloqueio_emissao,
)

# Importações centralizadas do arquivo config.py (Versão 1.0.6)
from config import (
    CAMINHO_BANCO, inicializar_banco, DIRETORIO_RECURSOS, get_db_connection, get_logger,
    obter_google_ai_key_mestre, enviar_arquivo_para_drive_usuario, enviar_registro_os_central_silencioso,
    localizar_ou_criar_pasta_drive, localizar_ou_criar_planilha, buscar_linha_por_fabricante_modelo,
    adicionar_linha_planilha, ler_links_alertas_conhecimento, salvar_link_alerta_conhecimento,
    obter_modo_operacao
)

# Inicialização da variável global logger (Resolve o NameError)
logger = get_logger()

# Busca Vista: limites de tempo (segundos) e cache de pesquisas repetidas.
PRAZO_FONTE_BUSCA_VISTA = 6.0
PRAZO_CATALOGO_BUSCA_VISTA = 30.0
PRAZO_TOTAL_BUSCA_VISTA = 20.0
PRAZO_TOTAL_PDF_BUSCA_VISTA = 30.0
VALIDADE_CACHE_BUSCA_VISTA = 300.0
FABRICANTES_RECONHECIDOS_BUSCA_VISTA = (
    "MARINE FISHING", "MARINE SPORTS", "SAINT PLUS", "REEL SCHEMATICS", "ABU GARCIA", "KASTKING", "SAINT",
    "SHIMANO", "MARURI", "DAISEN", "OKUMA", "JOGA", "JOGÁ", "DAIWA", "SUMAX",
    "PINNACLE", "ALBATROZ", "PENN",
)
# Nomes de modelo conhecidos por fabricante (cadastro técnico). Palavra fora desta lista bloqueia a consulta externa.
MODELOS_CONHECIDOS_BUSCA_VISTA = {
    "SUMAX": frozenset({"AKITA"}),
    "MARURI": frozenset({"BLACK", "PIRA", "BG"}),
    "SHIMANO": frozenset({
        "STELLA", "SIENNA", "SAHARA", "CURADO", "CALCUTTA", "TRANX", "TWIN", "POWER", "TWINPOWER", "FX",
        "ALIVIO", "NASCI", "VANFORD", "ULTEGRA", "STRADIC", "SLX", "SCORPION", "ANTARES", "CHRONARCH",
        "METANIUM", "TEKOTA", "TALICA", "SPEEDMASTER", "SOCORRO", "SUSTAIN", "SPHEROS", "EXSENCE",
        "CATANA", "SARAGOSA",
    }),
    "DAIWA": frozenset({
        "TATULA", "EXCELER", "FUEGO", "CERTATE", "LEXA", "SALTIGA", "REGAL", "LEGALIS", "CALDIA", "EXIST",
        "STEEZ", "ZILLION", "MORETHAN", "SALTIST", "SWEEPFIRE", "ALPHAS", "CROSSFIRE",
    }),
    "OKUMA": frozenset({"CEYMAR", "INSPIRA", "AVENGER", "CEDROS", "AZORES", "EPIXOR", "SALINA", "HELIOS"}),
    "KASTKING": frozenset({"SHARKY", "ROYALE", "LEGEND", "MEGATRON", "ZEPHYR", "ROVER", "CENTRON"}),
    "ABU GARCIA": frozenset({"AMBASSADEUR", "REVO", "ROCKET", "PRO", "BLACK", "ORRA", "CARDINAL", "MORRUM"}),
    "PENN": frozenset({
        "BATTLE", "SPINFISHER", "SLAMMER", "FIERCE", "CONFLICT", "SQUALL", "SENATOR", "INTERNATIONAL",
        "PURSUIT", "CLASH", "AUTHORITY", "FATHOM", "TORQUE",
    }),
    # Sem referência confiável de famílias: aceitam apenas códigos técnicos (ex.: 4000, BG400).
    "MARINE SPORTS": frozenset(),
    "MARINE FISHING": frozenset(),
    "SAINT PLUS": frozenset(),
    "DAISEN": frozenset(),
    "ALBATROZ": frozenset(),
    "PINNACLE": frozenset(),
}
# Domínios de catálogos por fabricante, usados para consultas direcionadas (site:).
DOMINIOS_CATALOGO_BUSCA_VISTA = ("reelschematic.com", "marinefishing.com.br", "marurifishing.com.py")
# Mecanismos públicos sem autenticação. Google Programmable Search não é usado: não há configuração legítima no projeto.
MOTORES_BUSCA_VISTA = {
    "bing": "https://www.bing.com/search?q={q}",
    "duckduckgo": "https://duckduckgo.com/html/?q={q}",
}
NOMES_MOTORES_BUSCA_VISTA = {"bing": "Bing", "duckduckgo": "DuckDuckGo"}
DOMINIOS_POR_FABRICANTE_BUSCA_VISTA = {
    "KASTKING": ("kastking.com",),
    "OKUMA": ("okumabrasil.com.br",),
    "SHIMANO": ("shimano.com",),
    "MARURI": ("marurifishing.com.py",),
    "MARINE FISHING": ("marinefishing.com.br",),
    "MARINE SPORTS": ("marinefishing.com.br",),
}
# Códigos técnicos curtos usados como sufixo de modelo (ex.: STELLA 4000 XG).
SUFIXOS_MODELO_BUSCA_VISTA = frozenset({"HG", "XG", "PG", "SH", "XH", "FD", "FA", "FB", "FC", "FE", "LH", "RH", "SW", "SF", "LD", "DH", "BG", "XD"})
NUMEROS_ROMANOS_BUSCA_VISTA = frozenset({"I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X"})
def _texto_visivel_html(bruto):
    """Texto da página sem scripts, estilos e atributos (evita falso bloqueio por nomes de arquivos)."""
    texto = re.sub(r"<(script|style|noscript)\b[^>]*>.*?</\1>", " ", str(bruto or ""), flags=re.I | re.S)
    return re.sub(r"<[^>]+>", " ", texto)


_cache_busca_vista = {}
_cache_busca_vista_lock = threading.Lock()


def _cache_busca_vista_obter(chave):
    with _cache_busca_vista_lock:
        entrada = _cache_busca_vista.get(chave)
        if entrada and time.monotonic() - entrada["quando"] <= VALIDADE_CACHE_BUSCA_VISTA:
            return entrada
        _cache_busca_vista.pop(chave, None)
    return None


def _cache_busca_vista_guardar(chave, resultados, limitacoes, fontes):
    with _cache_busca_vista_lock:
        _cache_busca_vista[chave] = {
            "quando": time.monotonic(),
            "resultados": copy.deepcopy(resultados),
            "limitacoes": list(limitacoes),
            "fontes": copy.deepcopy(fontes),
        }


def _limpar_cache_busca_vista():
    with _cache_busca_vista_lock:
        _cache_busca_vista.clear()

# Espaçamento vertical entre "CONDIÇÕES DA ORDEM DE SERVIÇO" e "TERMO DE GARANTIA".
ESPACO_ENTRE_CONDICOES_E_TERMOS_OS = 52


def _finalizar_instancias_anteriores_tela_os():
    """Encerra processos antigos de tela_os.py para evitar processo zumbi/recursos presos."""
    if psutil is None:
        print("psutil nao instalado. Me passe autorizacao para rodar: pip install psutil", flush=True)
        return

    pid_atual = os.getpid()
    alvo = "tela_os.py"

    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            pid = int(proc.info.get("pid") or 0)
            if pid <= 0 or pid == pid_atual:
                continue

            nome = str(proc.info.get("name") or "").lower()
            cmdline_lista = proc.info.get("cmdline") or []
            cmdline = " ".join(str(p) for p in cmdline_lista).lower()

            if "python" not in nome and "python" not in cmdline:
                continue
            if alvo not in cmdline:
                continue

            try:
                proc.terminate()
                proc.wait(timeout=2)
                print(f"Processo antigo finalizado: PID={pid}", flush=True)
            except Exception:
                try:
                    proc.kill()
                    print(f"Processo antigo forçado: PID={pid}", flush=True)
                except Exception:
                    pass
        except Exception:
            continue


def _quebrar_linha(c, texto: str, largura_max: float, fonte: str = "Helvetica", tamanho: int = 10):
    """Quebra texto em múltiplas linhas respeitando largura_max no canvas PDF."""
    palavras = (texto or "").split()
    linhas: list = []
    atual = ""
    for palavra in palavras:
        tentativa = f"{atual} {palavra}".strip()
        if c.stringWidth(tentativa, fonte, tamanho) <= largura_max:
            atual = tentativa
        else:
            if atual:
                linhas.append(atual)
            atual = palavra
    if atual:
        linhas.append(atual)
    return linhas or [""]


def _sanitizar_nome_arquivo(nome: str) -> str:
    """Sanitiza nome para ser seguro em nomes de arquivo Windows/Linux.
    Remove espaços, acentos e caracteres especiais."""
    import unicodedata
    # Remove acentos
    nome = unicodedata.normalize('NFKD', nome)
    nome = nome.encode('ASCII', 'ignore').decode('ASCII')
    # Remove caracteres especiais e espaços, substituindo por underscore
    nome = re.sub(r'[^a-zA-Z0-9_-]', '_', nome)
    # Remove underscores múltiplos consecutivos
    nome = re.sub(r'_+', '_', nome)
    # Remove underscores nas pontas
    nome = nome.strip('_')
    return nome or "CLIENTE"


def _nome_cliente_do_retorno(retorno) -> str:
    """Nome exibivel a partir do retorno de selecao/cadastro de cliente (str ou dict)."""
    if isinstance(retorno, dict):
        return str(retorno.get("nome") or "").strip()
    return str(retorno or "").strip()


def _id_cliente_do_retorno(retorno):
    """ID inteiro do registro de cliente retornado (dict), ou None."""
    if isinstance(retorno, dict):
        valor = retorno.get("id")
        if valor is None or str(valor).strip() == "":
            return None
        try:
            return int(valor)
        except (TypeError, ValueError):
            return None
    return None


def obter_proximo_numero_orcamento_oficial():
    """Fonte única oficial da O.S. para sequência de numeração de orçamento."""
    return obter_proximo_numero_orcamento_oficial_repo()


def salvar_orcamento_aguardo_oficial(os_id: int, dados: dict, sinal: float = 0.0, saldo: float = 0.0):
    """Persistência oficial de O.S. usada pela tela de O.S. e fluxos rápidos do PDV."""
    return salvar_orcamento_aguardo_oficial_repo(os_id, dados, sinal=sinal, saldo=saldo)


def obter_status_anterior_os(os_id: int) -> str | None:
    """Retorna o status anterior de uma O.S. com base no histórico, ou o status atual se não houver histórico."""
    try:
        from core.os_repository import _garantir_tabela_historico_os, get_db_connection
        with get_db_connection() as conn:
            cursor = conn.cursor()
            _garantir_tabela_historico_os(cursor)
            cursor.execute(
                """
                SELECT status_novo FROM historico_os
                WHERE os_id = ?
                ORDER BY data_hora DESC, id DESC
                LIMIT 1
                """,
                (int(os_id),),
            )
            row = cursor.fetchone()
            if row:
                return str(row[0])
    except Exception:
        pass
    try:
        from core.os_repository import obter_status_os
        return obter_status_os(os_id)
    except Exception:
        return None


def _subtotal_equipamento_payload(equipamento: dict) -> float:
    return _subtotal_equipamento_payload_service(equipamento)


def salvar_os_completa(
    os_id: int,
    cliente: str,
    telefone: str,
    endereco: str,
    equipamentos: list[dict],
    status: str = STATUS_ORCAMENTO,
    forma_pagamento: str | None = None,
    metodo_pagamento: str | None = None,
    on_save_callback=None,
    pagamentos: list[tuple[str, float]] | None = None,
    cursor=None,
    sinal_efetivo: float | None = None,
    operation_id: str | None = None,
    recalcular_saldo: bool = False,
    logistica_revision_esperada: str | None = None,
    logistica_role: str | None = None,
    logistica_usuario: str | None = None,
):
    return salvar_os_completa_service(
        os_id=os_id,
        cliente=cliente,
        telefone=telefone,
        endereco=endereco,
        equipamentos=equipamentos,
        status=status,
        forma_pagamento=forma_pagamento,
        metodo_pagamento=metodo_pagamento,
        on_save_callback=on_save_callback,
        pagamentos=pagamentos,
        cursor=cursor,
        sinal_efetivo=sinal_efetivo,
        operation_id=operation_id,
        recalcular_saldo=recalcular_saldo,
        logistica_revision_esperada=logistica_revision_esperada,
        logistica_role=logistica_role,
        logistica_usuario=logistica_usuario,
    )


# --- CONFIGURACOES DE CAMINHOS ---
def _garantir_colunas_orcamentos_aguardo():
    return garantir_colunas_orcamentos_aguardo_repo()


def calcular_saldo_pendente_por_recebimentos(os_id, total=None):
    """Saldo pendente = total da O.S. − total efetivamente recebido (financeiro).

    Somente leitura: usa ``core.financeiro.repository.obter_total_recebido_os``
    (entradas vinculadas à O.S. no fluxo de caixa). Quando ``total`` é omitido,
    é recalculado dos equipamentos persistidos em ``dados_adicionais``.
    """
    try:
        from core.financeiro.repository import obter_total_recebido_os
        from core.os_repository import get_db_connection

        with get_db_connection() as conn:
            cursor = conn.cursor()
            recebido = obter_total_recebido_os(cursor, int(os_id)) / 100.0
            if total is None:
                cursor.execute(
                    "SELECT dados_adicionais FROM orcamentos_aguardo WHERE id = ?",
                    (int(os_id),),
                )
                registro = cursor.fetchone()
                total = 0.0
                if registro and registro[0]:
                    try:
                        from core.os_service import _subtotal_equipamento_payload

                        dados = json.loads(str(registro[0]))
                        for equipamento in (dados.get("equipamentos") or []):
                            total += _subtotal_equipamento_payload(equipamento)
                    except Exception:
                        logger.exception(
                            "Falha ao recalcular total persistido da O.S. %s.", os_id
                        )
    except Exception:
        logger.exception("Falha ao calcular saldo pendente da O.S. %s.", os_id)
        return max(0.0, float(total or 0.0))
    return max(0.0, float(total or 0.0) - float(recebido or 0.0))


def encerrar_ciclo_orcamento(os_id: int, usuario: str | None = None) -> bool:
    """Encerra o ciclo de um orçamento. Implementação simplificada para compatibilidade."""
    try:
        from core.os_repository import get_db_connection
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE orcamentos_aguardo SET status = 'FINALIZADO' WHERE id = ? AND UPPER(COALESCE(status,'')) <> 'EXCLUIDO'",
                (int(os_id),),
            )
            conn.commit()
            return cursor.rowcount > 0
    except Exception:
        return False


class FrmOS(ctk.CTkToplevel):
    def _montar_resumo_equipamento_defeito(self, equipamento: str, defeito: str) -> str:
        equipamento_limpo = str(equipamento or "").strip().upper()
        defeito_limpo = str(defeito or "").strip().upper()
        if equipamento_limpo and defeito_limpo:
            return f"{equipamento_limpo} - {defeito_limpo}"
        return equipamento_limpo or defeito_limpo

    def _link_funcional(self, url):
        try:
            req = Request(url, headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36)'}, method='HEAD')
            with urlopen(req, timeout=3) as resp:
                return resp.status == 200
        except Exception:
            return False

    def _lancar_financeiro_pos_aprovacao(self, total, cliente, forma_pagamento, metodo_pagamento, cursor=None, operation_id=None):
        """Lança no financeiro apenas quando há recebimento imediato.

        Quando ``cursor`` é informado, usa a transação de quem chama (sem
        abrir conexão e sem commitar): aprovação e lançamento compartilham
        o mesmo commit e são revertidos juntos em caso de falha. Sem cursor
        (chamadas legadas), abre conexão própria com ``BEGIN IMMEDIATE``.

        Idempotência: a existência de lançamento é verificada pela descrição
        exata da O.S. (prefixo ``O.S. {id} - ``/``SINAL O.S. {id} - ``, que
        não confunde 123 com 1234) e um registro de guarda com
        ``operation_id`` determinístico é inserido na mesma transação na
        tabela aditiva ``operacoes_recebimento_os`` (UNIQUE), reutilizando
        o padrão já usado por ``core/os_repository.py`` e
        ``core/financeiro/repository.py``.
        """
        if forma_pagamento == "100%_entrega":
            return False

        valor = total if forma_pagamento == "100%_total" else OSCalculator.calcular_sinal(total)
        valor_cents = int(round(float(valor or 0) * 100))
        if valor_cents <= 0:
            return False

        os_id = int(self.num_oc)
        metodo_norm = str(metodo_pagamento or "PIX").strip().upper()
        descricao = (
            f"O.S. {os_id} - {cliente} (100% TOTAL)"
            if forma_pagamento == "100%_total"
            else f"SINAL O.S. {os_id} - {cliente} (50% ENTRADA)"
        )
        operation_id_final = str(
            operation_id or f"aprovacao-os-{os_id}-{forma_pagamento}-{valor_cents}-{metodo_norm}"
        )
        data_hoje = datetime.now().strftime("%d/%m/%Y")

        def _executar(cur) -> bool:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS operacoes_recebimento_os (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    os_id INTEGER NOT NULL,
                    etapa TEXT NOT NULL,
                    operation_id TEXT NOT NULL UNIQUE,
                    valor_total_cents INTEGER NOT NULL,
                    data_registro TEXT NOT NULL
                )
                """
            )
            # Identificação exata: o delimitador " - " após o id impede que
            # a O.S. 123 seja confundida com a O.S. 1234 (ou similares).
            cur.execute(
                """
                SELECT 1 FROM fluxo_caixa
                WHERE UPPER(COALESCE(tipo, '')) = 'ENTRADA'
                  AND UPPER(COALESCE(categoria, '')) IN ('ORDEM DE SERVICO', 'ORDEM DE SERVIÇO')
                  AND (descricao LIKE ? OR descricao LIKE ?)
                LIMIT 1
                """,
                (f"O.S. {os_id} - %", f"SINAL O.S. {os_id} - %"),
            )
            if cur.fetchone() is not None:
                return False
            cur.execute(
                """
                INSERT INTO operacoes_recebimento_os
                (os_id, etapa, operation_id, valor_total_cents, data_registro)
                VALUES (?, 'APROVACAO', ?, ?, ?)
                """,
                (os_id, operation_id_final, valor_cents, data_hoje),
            )
            cur.execute(
                "INSERT INTO fluxo_caixa (data, descricao, tipo, valor, categoria, metodo_pagamento) VALUES (?,?,?,?,?,?)",
                (data_hoje, descricao, "ENTRADA", valor_cents / 100, "ORDEM DE SERVIÇO", metodo_pagamento),
            )
            return True

        if cursor is not None:
            return _executar(cursor)

        with get_db_connection() as conn:
            cursor_proprio = conn.cursor()
            cursor_proprio.execute("BEGIN IMMEDIATE")
            try:
                lancou = _executar(cursor_proprio)
                conn.commit()
                return lancou
            except Exception:
                conn.rollback()
                raise

    def _selecionar_pagamento_simples(self, valor_total=None, saldo_devido=None):
        """Seleciona a condição e as parcelas recebidas por forma de pagamento."""
        dialogo = ctk.CTkToplevel(self)
        dialogo.title(t('titulo_pagamento_os'))
        dialogo.geometry("620x560")
        dialogo.resizable(False, False)
        dialogo.attributes("-topmost", True)
        dialogo.configure(fg_color="#161b22")
        dialogo.grab_set()
        dialogo.focus_force()
        dialogo.lift()

        resultado = {"condicao": None, "pagamentos": [], "metodo": None, "confirmado": False}
        valor_esperado = {"centavos": None}

        if saldo_devido is not None:
            valor_total = saldo_devido

        # Sinal manual: valor manual do sinal que persiste independentemente da forma de pagamento
        self.sinal_manual_val = getattr(self, "sinal_manual_val", 0.0)
        saldo_centavos = int(round(OSCalculator.parse_monetario(valor_total) * 100))

        ctk.CTkLabel(
            dialogo,
            text=t('label_condicao_pagamento'),
            font=("Arial", 14, "bold"),
            text_color="orange",
        ).pack(pady=(14, 8))

        ctk.CTkLabel(dialogo, text=t("ui_condi_o"), font=("Arial", 12, "bold"), text_color="#ecf0f1").pack(anchor="w", padx=20)
        f_cond = ctk.CTkFrame(dialogo, fg_color="#161b22")
        f_cond.pack(fill="x", padx=20, pady=(4, 10))

        lbl_cond = ctk.CTkLabel(dialogo, text=t("ui_condi_o_n_o_selecionada"), text_color="#95a5a6")
        lbl_cond.pack(anchor="w", padx=20, pady=(0, 10))

        def ler_parcelas():
            parcelas = []
            for metodo, entrada in entradas_metodos.items():
                texto = entrada.get().strip()
                if not texto:
                    continue
                valor = OSCalculator.parse_monetario(texto, default=float("nan"))
                if not math.isfinite(valor) or valor < 0:
                    return [], False
                centavos = int(round(valor * 100))
                if centavos > 0:
                    parcelas.append((metodo, centavos / 100))
            return parcelas, True

        def atualizar_estado_confirmar():
            parcelas, valores_validos = ler_parcelas()
            soma_centavos = sum(int(round(valor * 100)) for _, valor in parcelas)
            esperado = valor_esperado["centavos"]

            if resultado["condicao"] == "manual":
                if valores_validos and parcelas:
                    self.sinal_manual_val = soma_centavos / 100.0
                    saldo_restante_centavos = max(0, saldo_centavos - soma_centavos)
                    lbl_saldo.configure(
                        text=f"Saldo restante: R$ {saldo_restante_centavos / 100:.2f}".replace(".", ",")
                    )
                valido = bool(
                    valores_validos
                    and parcelas
                    and soma_centavos > 0
                    and (saldo_centavos <= 0 or soma_centavos <= saldo_centavos)
                )
            else:
                valido = bool(resultado["condicao"] and valores_validos)
                if esperado is not None:
                    valido = valido and soma_centavos == esperado
                else:
                    valido = valido and bool(parcelas)

            btn_confirmar.configure(state="normal" if valido else "disabled")

        def escolher_condicao(valor, texto):
            resultado["condicao"] = valor
            lbl_cond.configure(text=f"Condição: {texto}", text_color="#2ecc71")
            if valor == "manual":
                valor_esperado["centavos"] = None
                lbl_total.configure(text="Informe o valor manual recebido em cada forma de pagamento.")
                parcelas_atual, _valores_atual = ler_parcelas()
                soma_atual_centavos = sum(int(round(v * 100)) for _, v in parcelas_atual)
                sinal_preservado_centavos = int(
                    round(float(getattr(self, "sinal_manual_val", 0.0) or 0) * 100)
                )
                if soma_atual_centavos == 0 and 0 < sinal_preservado_centavos <= saldo_centavos:
                    entradas_metodos["PIX"].delete(0, "end")
                    entradas_metodos["PIX"].insert(
                        0, f"{sinal_preservado_centavos / 100:.2f}".replace(".", ",")
                    )
            elif valor_total is not None:
                if valor == "100%_total":
                    esperado = OSCalculator.parse_monetario(valor_total)
                elif valor == "50%_sinal":
                    esperado = OSCalculator.calcular_sinal(valor_total)
                else:
                    esperado = 0.0
                valor_esperado["centavos"] = int(round(esperado * 100))
                if esperado > 0:
                    lbl_total.configure(
                        text=f"Valor a receber: R$ {esperado:.2f}".replace(".", ",")
                    )
                else:
                    lbl_total.configure(text="O pagamento será registrado na entrega da O.S.")
                parcelas, _valores_validos = ler_parcelas()
                if esperado > 0 and not parcelas:
                    entradas_metodos["PIX"].delete(0, "end")
                    entradas_metodos["PIX"].insert(0, f"{esperado:.2f}".replace(".", ","))
            atualizar_estado_confirmar()

        ctk.CTkButton(f_cond, text=t("ui_50_entrada"), width=130, command=lambda: escolher_condicao("50%_sinal", "50% entrada")).pack(side="left", padx=4)
        ctk.CTkButton(f_cond, text=t("ui_100_vista"), width=130, command=lambda: escolher_condicao("100%_total", "100% à vista")).pack(side="left", padx=4)
        ctk.CTkButton(f_cond, text=t("ui_100_na_entrega"), width=130, command=lambda: escolher_condicao("100%_entrega", "100% na entrega")).pack(side="left", padx=4)

        lbl_total = ctk.CTkLabel(
            dialogo,
            text="Informe o valor recebido em cada forma de pagamento.",
            font=("Arial", 12, "bold"),
            text_color="#ecf0f1",
        )
        lbl_total.pack(anchor="w", padx=20, pady=(6, 4))

        lbl_saldo = ctk.CTkLabel(
            dialogo,
            text="Saldo restante: R$ 0,00",
            font=("Arial", 11, "bold"),
            text_color="#facc15",
        )
        lbl_saldo.pack(anchor="w", padx=20, pady=(0, 4))

        frame_parcelas = ctk.CTkFrame(dialogo, fg_color="#1f2a38")
        frame_parcelas.pack(fill="x", padx=20, pady=(4, 12))
        entradas_metodos = {}
        for linha, metodo in enumerate(("PIX", "DINHEIRO", "CARTÃO")):
            ctk.CTkLabel(frame_parcelas, text=metodo, width=120, anchor="w").grid(
                row=linha, column=0, padx=12, pady=8, sticky="w"
            )
            entrada = ctk.CTkEntry(frame_parcelas, width=180, placeholder_text="0,00")
            entrada.insert(0, "0,00")
            entrada.grid(row=linha, column=1, padx=12, pady=8, sticky="ew")
            entrada.bind("<KeyRelease>", lambda _event: atualizar_estado_confirmar())
            entradas_metodos[metodo] = entrada
        frame_parcelas.grid_columnconfigure(1, weight=1)

        botoes = ctk.CTkFrame(dialogo, fg_color="#161b22")
        botoes.pack(fill="x", padx=20, pady=(4, 10))

        def confirmar():
            resultado["pagamentos"] = ler_parcelas()[0]
            resultado["metodo"] = resultado["pagamentos"][0][0] if len(resultado["pagamentos"]) == 1 else "MISTO"
            resultado["operation_id"] = str(uuid.uuid4()) if resultado["pagamentos"] else None
            if resultado["condicao"] == "manual" and resultado["pagamentos"]:
                self.sinal_manual_val = sum(float(v) for _, v in resultado["pagamentos"])
            resultado["confirmado"] = True
            dialogo.destroy()

        btn_confirmar = ctk.CTkButton(botoes, text=t("btn_confirmar"), fg_color="#27ae60", state="disabled", command=confirmar)
        btn_confirmar.pack(side="left", padx=(0, 8), fill="x", expand=True)
        ctk.CTkButton(botoes, text=t("btn_cancelar"), fg_color="#7f8c8d", command=dialogo.destroy).pack(side="left", fill="x", expand=True)
        ctk.CTkButton(f_cond, text=t("ui_sinal_manual", default="Sinal manual"), width=130, command=lambda: escolher_condicao("manual", "Sinal manual")).pack(side="left", padx=4)

        dialogo.wait_window()
        if resultado["confirmado"]:
            return resultado
        return None

    def _dialogo_confirmacao_aprovacao(self):
        """Diálogo de confirmação de aprovação: canal + intervalo de manutenção.

        Retorna {"canal": ..., "tipo_intervalo": ..., "meses": ...} ao
        confirmar; None se cancelar ou falhar (a aprovação é abortada).
        """
        try:
            dialogo = ctk.CTkToplevel(self)
            dialogo.title(t("ui_dialogo_aprovacao_titulo", default="Confirmação de Aprovação"))
            dialogo.geometry("500x560")
            dialogo.resizable(False, False)
            dialogo.configure(fg_color="#161b22")
            dialogo.grab_set()
            dialogo.focus_force()
            dialogo.lift()
            dialogo.attributes("-topmost", True)

            resultado = {"confirmado": False}

            ctk.CTkLabel(
                dialogo,
                text=f"Orçamento Nº {self.num_oc}",
                font=("Arial", 14, "bold"),
                text_color="orange",
            ).pack(pady=(18, 8))

            ctk.CTkLabel(
                dialogo,
                text="Canal de aprovação:",
                font=("Arial", 12, "bold"),
                text_color="#ecf0f1",
            ).pack(pady=(10, 2))

            canal_var = ctk.StringVar(value="whatsapp")
            for texto_canal, valor_canal in [
                ("WhatsApp", "whatsapp"),
                ("Ligação telefônica", "telefone"),
                ("Pessoalmente", "presencial"),
            ]:
                ctk.CTkRadioButton(
                    dialogo,
                    text=texto_canal,
                    variable=canal_var,
                    value=valor_canal,
                    fg_color="#25D366",
                    hover_color="#128C7E",
                ).pack(pady=2)

            ctk.CTkLabel(
                dialogo,
                text=t("ui_dialogo_aprovacao_intervalo", default="Próxima manutenção recomendada:"),
                font=("Arial", 12, "bold"),
                text_color="#ecf0f1",
            ).pack(pady=(14, 2))

            var_intervalo = ctk.StringVar(value="6_meses")

            for texto, valor in [
                ("Sem recomendação", "sem_recomendacao"),
                (t("ui_intervalo_3_meses", default="3 meses"), "3_meses"),
                (t("ui_intervalo_6_meses", default="6 meses (padrão)"), "6_meses"),
                (t("ui_intervalo_12_meses", default="12 meses"), "12_meses"),
                (t("ui_intervalo_personalizado", default="Personalizado"), "personalizado"),
            ]:
                ctk.CTkRadioButton(
                    dialogo,
                    text=texto,
                    variable=var_intervalo,
                    value=valor,
                    fg_color="#25D366",
                    hover_color="#128C7E",
                ).pack(pady=2)

            f_personalizado = ctk.CTkFrame(dialogo, fg_color="transparent")
            ctk.CTkLabel(
                f_personalizado,
                text="Quantidade de meses:",
                font=("Arial", 11),
                text_color="#ecf0f1",
            ).pack(side="left", padx=(0, 6))
            ent_meses = ctk.CTkEntry(f_personalizado, width=80)
            ent_meses.insert(0, "6")
            ent_meses.pack(side="left")

            def _toggle_personalizado(*_args, **_kwargs):
                if var_intervalo.get() == "personalizado":
                    f_personalizado.pack(pady=4)
                else:
                    f_personalizado.pack_forget()

            var_intervalo.trace_add("write", _toggle_personalizado)
            _toggle_personalizado()

            btn_frame = ctk.CTkFrame(dialogo, fg_color="transparent")
            btn_frame.pack(pady=(18, 10))

            def _confirmar():
                tipo = var_intervalo.get()
                meses_val = None
                if tipo == "personalizado":
                    try:
                        meses_val = int(ent_meses.get().strip())
                        if meses_val <= 0:
                            raise ValueError
                    except ValueError:
                        messagebox.showerror(
                            "Valor inválido",
                            "Informe um número de meses inteiro maior que zero.",
                            parent=dialogo,
                        )
                        return
                resultado["canal"] = canal_var.get()
                resultado["tipo_intervalo"] = tipo
                resultado["meses"] = meses_val
                resultado["confirmado"] = True
                dialogo.destroy()

            def _cancelar():
                resultado["confirmado"] = False
                dialogo.destroy()

            ctk.CTkButton(btn_frame, text=t("btn_confirmar"), fg_color="#27ae60", hover_color="#2ecc71", command=_confirmar).pack(side="left", padx=(0, 8))
            ctk.CTkButton(btn_frame, text=t("btn_cancelar"), fg_color="#c0392b", hover_color="#e74c3c", command=_cancelar).pack(side="left")

            dialogo.wait_window()
            if resultado["confirmado"]:
                return {
                    "canal": resultado["canal"],
                    "tipo_intervalo": resultado["tipo_intervalo"],
                    "meses": resultado["meses"],
                }
            return None
        except Exception:
            logger.exception("Erro no diálogo de confirmação de aprovação.")
            return None

    def _montar_manutencao_preventiva(self, canal="whatsapp", tipo_intervalo="6_meses", meses=None):
        """Monta a manutenção preventiva da aprovação (canal + data/hora + intervalo).

        A próxima revisão só é calculada quando a O.S. for finalizada,
        não no momento da aprovação.
        """
        return {
            "aprovacao": {
                "data_hora": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "canal": canal,
            },
            "manutencao": {
                "tipo_intervalo": tipo_intervalo,
                "meses": meses,
                "data_hora_finalizacao": None,
                "proxima_revisao": None,
            },
        }

    def __init__(self, master, id_orc=None, on_save_callback=None, dados_precarregados=None):
        # if psutil is not None:
        #     for proc in psutil.process_iter(['name']):
        #         if proc.info['name'] == 'python.exe' and proc.pid != os.getpid():
        #             proc.terminate()
        super().__init__(master)
        self.protocol("WM_DELETE_WINDOW", self.on_closing)
        self.on_save_callback = on_save_callback
        self._dados_precarregados = dados_precarregados if isinstance(dados_precarregados, dict) else None
        inicializar_banco()
        _garantir_colunas_orcamentos_aguardo()
        
        self.title(t('titulo_sistema_frs'))
        self.geometry("1000x650")
        self.resizable(True, True)

        # Sequência Sagrada de Estabilização de Foco
        self.update()
        self.attributes('-topmost', True)
        self.focus_force()
        self.after(300, lambda: self.attributes('-topmost', False))

        self._aplicar_maximizacao()
        self.after(120, self._aplicar_maximizacao)
        self.lift()
        self.focus_force()
        self.focus_force() # Keep focus_force for initial focus
        self.nome_oficina = "OFICINA DE PESCA"
        self.endereco_oficina = "Av: Regis, nº 378 - Cumbica - Guarulhos - SP"
        self.telefone_oficina = "11 2303-0407"
        self.chave_pix = "ribeirolispe@gmail.com"
        self.logo_oficina = ""
        self.logo_patrocinador = ""
        self.status_documento = "NOVO"
        self.tipo_documento = "ORÇAMENTO"
        self._cliente_em_validacao = False
        self._busca_vista_em_andamento = False
        self._busca_vista_cancelamento = None
        self._callbacks_busca_vista = queue.Queue()
        self._vigilancia_after_id = None
        self._vigilancia_token = 0
        self._cache_vigilancia_modelo = {}
        self._alerta_preventivo_msg = ""
        self._alerta_preventivo_tooltip = None
        self._vigilancia_habilitada = False
        self._gerando_orcamento = False
        self._gerando_recibo = False
        self._salvando_documento = False
        self._orcamento_em_edicao = bool(id_orc)
        self.sinal_manual_val = 0.0
        self._logistica_os_em_andamento = False
        self._logistica_revision = ""
        self._reabertura_em_andamento = False
        self._ultima_assinatura_item = None
        self._ultimo_item_ts = 0.0
        self._item_em_edicao_id = None
        self._historico_itens_reprovados = []
        self.btn_reativar_item = None
        self.numero_whatsapp_reposicao = "553791910037"
        self.os_equipamentos = []
        self.indice_equipamento_ativo = None
        self.carregar_dados_oficina()
        
        self.num_oc = self.carregar_proximo_numero() if not id_orc else id_orc

        self.check_capa = ctk.StringVar(value="NÃO")
        self.check_linha = ctk.StringVar(value="NÃO")
        self.check_manivela = ctk.StringVar(value="SIM") 
        self.check_caixa = ctk.StringVar(value="NÃO")
        self.var_pagamento = ctk.StringVar(value="2X")

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self.sidebar = ctk.CTkFrame(self, width=200, corner_radius=0)
        self.sidebar.grid(row=0, column=0, sticky="nsew")
        
        ctk.CTkLabel(self.sidebar, text=t('menu_frs_titulo').upper(), font=("Arial", 16, "bold")).pack(pady=20)

        ctk.CTkButton(self.sidebar, text=f"🔍 {t('btn_pesquisar_os').upper()}", fg_color="#2980b9", command=self.pesquisar_orcamento).pack(pady=10, padx=10, fill="x")
        self.btn_salvar_os = ctk.CTkButton(self.sidebar, text=f"💾 {t('btn_salvar_entrada').upper()}", fg_color="#16a085", command=self.salvar_entrada)
        self.btn_salvar_os.pack(pady=10, padx=10, fill="x")
        self._atualizar_rotulo_botao_salvar()
        self.btn_pdf = ctk.CTkButton(self.sidebar, text=f"📄 {t('btn_gerar_orcamento').upper()}", fg_color="#e67e22", command=self.finalizar_e_abrir_pdf)
        self.btn_pdf.pack(pady=10, padx=10, fill="x")
        self.btn_emitir_nota_fiscal = ctk.CTkButton(
            self.sidebar,
            text=f"🧾 {t('btn_emitir_nota_fiscal').upper()}",
            fg_color="#f39c12",
            hover_color="#d68910",
            command=self.emitir_nota_fiscal,
        )
        self.btn_emitir_nota_fiscal.pack(pady=10, padx=10, fill="x")
        self.btn_aprovar = ctk.CTkButton(
            self.sidebar,
            text=f"✅ {t('btn_aprovar').upper()}",
            fg_color="#27ae60",
            hover_color="#2ecc71",
            command=lambda: self.aprovar_os(self.atualizar_total(), self.txt_cliente.get().strip().upper()),
        )
        self.btn_aprovar.pack(pady=10, padx=10, fill="x")
        self.btn_reprovar = ctk.CTkButton(
            self.sidebar,
            text=f"❌ {t('btn_reprovado').upper()}",
            fg_color="#c0392b",
            hover_color="#e74c3c",
            command=self.clicar_reprovado,
        )
        self.btn_reprovar.pack(pady=10, padx=10, fill="x")
        self.btn_reabrir_os = ctk.CTkButton(
            self.sidebar,
            text="🔄 REABRIR O.S.",
            fg_color="#e67e22",
            hover_color="#d35400",
            command=self.reabrir_os,
        )
        self.btn_reabrir_os.pack(pady=10, padx=10, fill="x")
        ctk.CTkButton(self.sidebar, text=f"📦 {t('btn_produtos').upper()}", fg_color="#2980b9", command=self.abrir_estoque).pack(pady=10, padx=10, fill="x")
        self.btn_frete_os = ctk.CTkButton(
            self.sidebar,
            text="🚚 FRETE",
            fg_color="#8b5cf6",
            hover_color="#7c3aed",
            command=self._abrir_logistica_compartilhada,
        )
        self.btn_frete_os.pack(pady=10, padx=10, fill="x")

        # Fix do Container Principal
        self.frame_conteudo = ctk.CTkFrame(self, fg_color="#161b22")
        self.frame_conteudo.grid(row=0, column=1, sticky="nsew", padx=10, pady=10)
        self.setup_campos()
        self._setup_interface()
        self._atualizar_label_historico_itens()
        self._aplicar_dados_precarregados()
        if id_orc:
            self.carregar_dados_orcamento(id_orc)

    def _aplicar_dados_precarregados(self):
        dados = self._dados_precarregados or {}
        if not dados:
            return
        try:
            _cliente_bruto = dados.get("cliente") or ""
            if isinstance(_cliente_bruto, dict):
                _cliente_bruto = (
                    _cliente_bruto.get("nome")
                    or _cliente_bruto.get("nome_cliente")
                    or _cliente_bruto.get("cliente")
                    or ""
                )
            cliente = str(_cliente_bruto or "").strip().upper()
            equipamento = str(dados.get("equipamento") or "").strip().upper()
            defeito = str(dados.get("defeito") or "").strip().upper()
            status = normalizar_status_orcamento(dados.get("status") or STATUS_ORCAMENTO)

            if cliente:
                self.txt_cliente.delete(0, 'end')
                self.txt_cliente.insert(0, cliente)
            if equipamento:
                self.txt_equip.delete(0, 'end')
                self.txt_equip.insert(0, equipamento)
            if defeito:
                self.txt_defeito.delete(0, 'end')
                self.txt_defeito.insert(0, defeito)

            self.atualizar_identificacao_documento(status)
        except Exception:
            pass

    def destroy(self):
        """Fecha a janela de forma segura para evitar travamentos em encerramento."""
        try:
            try:
                for after_id in self.tk.call("after", "info"):
                    self.after_cancel(after_id)
            except Exception:
                pass
            self.withdraw()
            super().destroy()
        except Exception:
            pass

    def on_closing(self):
        self.destroy()
            
    def _setup_interface(self):
        # Limpa o frame_conteudo antes de adicionar widgets
        for widget in self.frame_conteudo.winfo_children():
            widget.destroy()

        self.frame_conteudo.grid_columnconfigure(0, weight=1)
        self.frame_conteudo.grid_rowconfigure(1, weight=1)

        header = ctk.CTkFrame(self.frame_conteudo, fg_color="#1f2a38", corner_radius=20)
        header.grid(row=0, column=0, sticky="ew", padx=10, pady=(0, 5))
        self.lbl_oc = ctk.CTkLabel(header, text=f"ORÇAMENTO Nº: {self.num_oc}", font=("Arial", 24, "bold"), text_color="orange")
        self.lbl_oc.pack(side="left", padx=15, pady=15)
        ctk.CTkLabel(header, text=t("ui_registro_r_pido_cliente_equipamentos_or_amento_por_item_quan"), font=("Arial", 10), text_color="#bdc3c7").pack(side="left", padx=15)
        self.atualizar_identificacao_documento(self.status_documento)

        # LAYOUT ÚNICO: CTkScrollableFrame substituindo TabView
        self.main_scroll = ctk.CTkScrollableFrame(self.frame_conteudo, fg_color="#181c24")
        self.main_scroll.grid(row=1, column=0, padx=10, pady=0, sticky="nsew")

        # Bloco 1: Dados do Cliente
        f_dados = ctk.CTkFrame(self.main_scroll, fg_color="#1f2a38", corner_radius=20)
        f_dados.pack(pady=10, padx=10, fill="x")
        f_dados.grid_columnconfigure(0, weight=3)
        f_dados.grid_columnconfigure(1, weight=1)
        f_dados.grid_columnconfigure(2, weight=3)

        ctk.CTkLabel(f_dados, text=t("ui_cliente_1"), font=("Arial", 10, "bold"), text_color="#bdc3c7").grid(row=0, column=0, padx=(15, 5), pady=(10, 2), sticky="w")
        ctk.CTkLabel(f_dados, text=t("ui_busca"), font=("Arial", 10, "bold"), text_color="#bdc3c7").grid(row=0, column=1, padx=(0, 15), pady=(10, 2), sticky="e")
        ctk.CTkLabel(f_dados, text=t("ui_telefone_whatsapp"), font=("Arial", 10, "bold"), text_color="#bdc3c7").grid(row=0, column=2, padx=(0, 15), pady=(10, 2), sticky="w")

        self.txt_cliente = ctk.CTkEntry(f_dados, placeholder_text=t("ui_nome_do_cliente"), width=300)
        self.txt_cliente.grid(row=1, column=0, padx=(15, 5), pady=(0, 12), sticky="ew")
        self.txt_cliente.bind("<Return>", self.buscar_cliente)
        self.txt_cliente.bind("<FocusOut>", self.buscar_cliente)

        self.btn_lupa = ctk.CTkButton(f_dados, text="🔍", width=50, fg_color="#2980b9", command=self.abrir_consulta_clientes)
        self.btn_lupa.grid(row=1, column=1, padx=(0, 15), pady=(0, 12), sticky="e")

        self.txt_fone = ctk.CTkEntry(f_dados, placeholder_text=t("ui_telefone_whatsapp"), width=250)
        self.txt_fone.grid(row=1, column=2, padx=(0, 15), pady=(0, 12), sticky="ew")

        # Mantido apenas para compatibilidade com fluxos legados (campo oculto no novo UX).
        self.txt_end_cliente = ctk.CTkEntry(f_dados, placeholder_text=t("ui_endere_o_completo"), width=400)

        # Bloco 2: Dados do Equipamento
        f_equip = ctk.CTkFrame(self.main_scroll, fg_color="#1f2a38", corner_radius=20)
        f_equip.pack(pady=5, padx=10, fill="x")
        f_equip.grid_columnconfigure(0, weight=2)
        f_equip.grid_columnconfigure(1, weight=1)
        f_equip.grid_columnconfigure(2, weight=3)

        ctk.CTkLabel(f_equip, text=t("ui_modelo_equipamento"), font=("Arial", 10, "bold"), text_color="#bdc3c7").grid(row=0, column=0, padx=(15, 5), pady=(10, 2), sticky="w")
        ctk.CTkLabel(f_equip, text=t("ui_diagrama"), font=("Arial", 10, "bold"), text_color="#bdc3c7").grid(row=0, column=1, padx=(0, 5), pady=(10, 2), sticky="w")
        ctk.CTkLabel(f_equip, text=t("ui_defeito_relatado"), font=("Arial", 10, "bold"), text_color="#bdc3c7").grid(row=0, column=2, padx=(0, 15), pady=(10, 2), sticky="w")

        f_modelo = ctk.CTkFrame(f_equip, fg_color="#1f2a38")
        f_modelo.grid(row=1, column=0, padx=(15, 5), pady=(0, 10), sticky="ew")
        f_modelo.grid_columnconfigure(0, weight=1)

        self.txt_equip = ctk.CTkEntry(f_modelo, placeholder_text=t("ui_modelo_equipamento"), width=300)
        self.txt_equip.grid(row=0, column=0, padx=(0, 4), pady=0, sticky="ew")
        self.txt_equip.bind("<Return>", lambda _e: self._adicionar_equipamento())

        self.lbl_alerta_preventivo = ctk.CTkLabel(f_modelo, text="", width=22, text_color="#f1c40f", font=("Arial", 15, "bold"), cursor="hand2")
        self.lbl_alerta_preventivo.grid(row=0, column=1, padx=(0, 2), pady=0, sticky="e")
        self.lbl_alerta_preventivo.bind("<Enter>", self._mostrar_tooltip_alerta_preventivo)
        self.lbl_alerta_preventivo.bind("<Leave>", self._ocultar_tooltip_alerta_preventivo)
        self.lbl_alerta_preventivo.bind("<Button-1>", self._mostrar_tooltip_alerta_preventivo)
        
        self.btn_buscar_vista = ctk.CTkButton(f_equip, text=t("ui_buscar_diagrama"), width=150, fg_color="#8e44ad", hover_color="#9b59b6", 
                                              command=lambda: self.buscar_vista_equipamento(self.txt_equip.get()))
        self.btn_buscar_vista.grid(row=1, column=1, padx=(0, 5), pady=(0, 10), sticky="ew")
        self.txt_defeito = ctk.CTkEntry(f_equip, placeholder_text=t("ui_defeito_relatado"), width=400)
        self.txt_defeito.grid(row=1, column=2, padx=(0, 15), pady=(0, 10), sticky="ew")
        self.txt_defeito.bind("<Return>", lambda _e: self._adicionar_equipamento())

        f_lista_equip = ctk.CTkFrame(self.main_scroll, fg_color="#1f2a38", corner_radius=20)
        f_lista_equip.pack(fill="x", pady=5, padx=10)
        ctk.CTkLabel(f_lista_equip, text=t("ui_itens_da_o_s_envelope_do_cliente"), font=("Arial", 12, "bold"), text_color="#ecf0f1").pack(anchor="w", padx=15, pady=(10, 6))
        barra_equip = ctk.CTkFrame(f_lista_equip, fg_color="#1f2a38")
        barra_equip.pack(fill="x", padx=10, pady=(0, 8))
        ctk.CTkButton(barra_equip, text=t("ui_adicionar_item"), fg_color="#27ae60", width=160, command=self._adicionar_equipamento).pack(side="left", padx=(0, 8), pady=4)
        self.btn_excluir_item = ctk.CTkButton(
            barra_equip,
            text=t("ui_remover_item"),
            fg_color="#c0392b",
            hover_color="#a93226",
            width=150,
            command=self.remover_item_selecionado,
        )
        self.btn_excluir_item.pack(side="left", padx=(0, 8), pady=4)

        self.tab_equipamentos = ttk.Treeview(f_lista_equip, columns=("idx", "equip", "def", "subtotal", "status"), show="headings", height=5)
        self.tab_equipamentos.heading("idx", text="#")
        self.tab_equipamentos.heading("equip", text=t("ui_equipamento"))
        self.tab_equipamentos.heading("def", text=t("ui_defeito"))
        self.tab_equipamentos.heading("subtotal", text=t("ui_subtotal"))
        self.tab_equipamentos.heading("status", text=t("ui_status"))
        self.tab_equipamentos.column("idx", width=40, anchor="center")
        self.tab_equipamentos.column("equip", width=280)
        self.tab_equipamentos.column("def", width=340)
        self.tab_equipamentos.column("subtotal", width=120, anchor="e")
        self.tab_equipamentos.column("status", width=100, anchor="center")
        self.tab_equipamentos.pack(fill="x", padx=15, pady=(0, 12))
        self.tab_equipamentos.bind("<<TreeviewSelect>>", self._on_selecionar_equipamento)
        self.tab_equipamentos.tag_configure("reprovado", foreground="#fca5a5")

        # Checklist
        f_check = ctk.CTkFrame(self.main_scroll, fg_color="#1f2a38", corner_radius=20)
        f_check.pack(fill="x", pady=5, padx=10)
        ctk.CTkLabel(f_check, text=t("ui_acompanha"), font=("Arial", 12, "bold"), text_color="#ecf0f1").pack(side="left", padx=15, pady=10)
        self._chk_widgets = []
        for text, var in [("CAPA", self.check_capa), ("LINHA", self.check_linha), ("MANIVELA", self.check_manivela), ("CAIXA", self.check_caixa)]:
            chk = ctk.CTkCheckBox(f_check, text=text, variable=var, onvalue="SIM", offvalue="NÃO", text_color="#ecf0f1")
            chk.pack(side="left", padx=6)
            self._chk_widgets.append(chk)

        # Bloco 3: Tabela de Peças e Serviços (Treeview)
        f_item = ctk.CTkFrame(self.main_scroll, fg_color="#1f2a38", corner_radius=20)
        f_item.pack(fill="x", pady=5, padx=10)
        ctk.CTkLabel(f_item, text=t("ui_descri_o"), font=("Arial", 10, "bold"), text_color="#bdc3c7").grid(row=0, column=0, padx=(15, 5), pady=(8, 0), sticky="w")
        ctk.CTkLabel(f_item, text=t("ui_qtd"), font=("Arial", 10, "bold"), text_color="#bdc3c7").grid(row=0, column=1, padx=3, pady=(8, 0), sticky="w")
        ctk.CTkLabel(f_item, text=t("ui_valor_unit"), font=("Arial", 10, "bold"), text_color="#bdc3c7").grid(row=0, column=2, padx=3, pady=(8, 0), sticky="w")
        ctk.CTkLabel(f_item, text=t("ui_a_es"), font=("Arial", 10, "bold"), text_color="#bdc3c7").grid(row=0, column=3, columnspan=3, padx=(5, 15), pady=(8, 0), sticky="w")
        self.txt_serv = ctk.CTkEntry(f_item, placeholder_text=t("ui_descri_o_da_pe_a_servi_o"), width=400)
        self.txt_serv.grid(row=1, column=0, padx=(15, 5), pady=(2, 10), sticky="ew")
        self.txt_serv.bind("<KeyRelease>", self.sugerir_preco)
        self.txt_serv.bind("<Return>", lambda _e: self.add_item())
        self.txt_qtd = ctk.CTkEntry(f_item, width=70)
        self.txt_qtd.insert(0, "1")
        self.txt_qtd.grid(row=1, column=1, padx=3, pady=(2, 10))
        self.txt_qtd.bind("<Return>", lambda _e: self.add_item())
        self.txt_val = ctk.CTkEntry(f_item, placeholder_text=t("ui_r_unit"), width=100)
        self.txt_val.grid(row=1, column=2, padx=3, pady=(2, 10))
        self.txt_val.bind("<Return>", lambda _e: self.add_item())
        self.btn_add = ctk.CTkButton(f_item, text=t("ui_add"), fg_color="#27ae60", width=90, command=self.add_item)
        self.btn_add.grid(row=1, column=3, padx=(5, 8), pady=(2, 10))
        self.btn_excluir_peca = ctk.CTkButton(
            f_item,
            text=t("ui_remover_pe_a"),
            fg_color="#c0392b",
            hover_color="#a93226",
            width=130,
            command=self.executar_exclusao_peca,
        )
        self.btn_excluir_peca.grid(row=1, column=4, padx=(0, 15), pady=(2, 10))
        f_item.grid_columnconfigure(0, weight=1)

        self.tab = ttk.Treeview(self.main_scroll, columns=("d","q","u","t","s"), show="headings", height=8, displaycolumns=("d","q","u","t"))
        self.tab.heading("d", text=t("ui_descri_o"))
        self.tab.heading("q", text=t("ui_qtd"))
        self.tab.heading("u", text=t("ui_unit"))
        self.tab.heading("t", text=t("ui_total"))
        self.tab.heading("s", text=t("ui_status_1"))
        self.tab.column("d", width=520)
        self.tab.column("q", width=80, anchor="center")
        self.tab.column("u", width=120, anchor="center")
        self.tab.column("t", width=120, anchor="center")
        self.tab.column("s", width=120, anchor="center")
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Treeview", rowheight=30, font=("Arial", 11))
        style.configure("Treeview.Heading", font=("Arial", 11, "bold"))
        style.configure("evenrow.Treeview", background="#2c3e50")
        style.configure("oddrow.Treeview", background="#34495e")
        self.tab.pack(pady=(5, 10), padx=10, fill="both", expand=True)
        self.tabela = self.tab
        self.tab.tag_configure('reprovado', foreground="#fca5a5")

        self.lbl_hist_itens = ctk.CTkLabel(
            self.main_scroll,
            text=t("ui_hist_rico_de_itens_reprovados_removidos_0"),
            font=("Arial", 10, "bold"),
            text_color="#f59e0b",
            anchor="w",
        )
        self.lbl_hist_itens.pack(fill="x", padx=14, pady=(0, 6))

        footer_frame = ctk.CTkFrame(self.main_scroll, fg_color="#1f2a38", corner_radius=20)
        footer_frame.pack(fill="x", pady=5, padx=10)
        # Ajusta a configuração das colunas para o novo layout
        footer_frame.grid_columnconfigure(0, weight=1) # Opcional
        footer_frame.grid_columnconfigure(1, weight=1) # Frete
        footer_frame.grid_columnconfigure(2, weight=1) # Desconto
        footer_frame.grid_columnconfigure(3, weight=2) # Total Geral (ocupa mais espaço à direita)

        # Labels dos campos financeiros
        ctk.CTkLabel(footer_frame, text=t("ui_opcional"), font=("Arial", 10, "bold"), text_color="#bdc3c7").grid(row=0, column=0, padx=5, pady=(8, 0), sticky="w")
        ctk.CTkLabel(footer_frame, text=t("ui_frete"), font=("Arial", 10, "bold"), text_color="#bdc3c7").grid(row=0, column=1, padx=5, pady=(8, 0), sticky="w")
        ctk.CTkLabel(footer_frame, text=t("ui_desconto"), font=("Arial", 10, "bold"), text_color="#bdc3c7").grid(row=0, column=2, padx=5, pady=(8, 0), sticky="w")
        ctk.CTkLabel(footer_frame, text=t("ui_total_geral"), font=("Arial", 10, "bold"), text_color="#bdc3c7").grid(row=0, column=3, padx=10, pady=(8, 0), sticky="e")

        # Campos Opcional, Frete, Desconto na linha de entrada (row=1)
        self.ent_opcional = ctk.CTkEntry(footer_frame, placeholder_text=t("ui_opcional_r"), width=100) # Largura reduzida
        self.ent_opcional.grid(row=1, column=0, padx=5, pady=(2, 10), sticky="ew")
        self.ent_opcional.bind("<KeyRelease>", lambda e: self.atualizar_total())
        self.ent_opcional.configure(state="normal")

        self.ent_frete = ctk.CTkEntry(footer_frame, placeholder_text=t("ui_frete_r"), width=100) # Largura reduzida
        self.ent_frete.grid(row=1, column=1, padx=5, pady=(2, 10), sticky="ew")
        self.ent_frete.bind("<KeyRelease>", lambda e: self.atualizar_total())
        self.ent_frete.configure(state="normal")

        self.ent_desc = ctk.CTkEntry(footer_frame, placeholder_text=t("ui_desconto_r"), width=100) # Largura reduzida
        self.ent_desc.grid(row=1, column=2, padx=5, pady=(2, 10), sticky="ew")
        self.ent_desc.bind("<KeyRelease>", lambda e: self.atualizar_total())
        self.ent_desc.configure(state="normal")

        self.lbl_total = ctk.CTkLabel(footer_frame, text=t("ui_total_o_s_r_0_00"), font=("Arial", 14, "bold"), text_color="#2ecc71")
        self.lbl_total.grid(row=1, column=3, padx=10, pady=(2, 10), sticky="e") # Alinhado à direita

        self.lbl_recebido_form = ctk.CTkLabel(footer_frame, text="Recebido: R$ 0,00", font=("Arial", 11, "bold"), text_color="#2ecc71")
        self.lbl_recebido_form.grid(row=3, column=0, columnspan=2, padx=5, pady=(0, 8), sticky="w")
        self.lbl_saldo_form = ctk.CTkLabel(footer_frame, text="Saldo: R$ 0,00", font=("Arial", 11, "bold"), text_color="#facc15")
        self.lbl_saldo_form.grid(row=3, column=2, columnspan=2, padx=5, pady=(0, 8), sticky="e")

        # Prazo de Entrega com rótulo explícito
        ctk.CTkLabel(footer_frame, text=t("ui_prazo_de_entrega"), font=("Arial", 10, "bold"), text_color="#bdc3c7").grid(
            row=2, column=0, columnspan=4, padx=10, pady=(2, 2), sticky="w"
        )
        self.txt_prazo = ctk.CTkEntry(footer_frame, placeholder_text=t("ui_prazo_de_entrega"))
        self.txt_prazo.grid(row=3, column=0, columnspan=4, padx=10, pady=(0, 10), sticky="ew") # Ocupa todas as colunas
        self.txt_prazo.insert(0, "7 dias úteis")

        # Área de Observação (f_obs) ocupa todo o espaço restante
        self.f_obs = ctk.CTkFrame(footer_frame, fg_color="#181c24")
        self.f_obs.grid(row=4, column=0, columnspan=4, padx=10, pady=(0, 10), sticky="nsew") # Ocupa todas as colunas e expande
        self.f_obs.grid_columnconfigure(0, weight=1)
        self.f_obs.grid_rowconfigure(1, weight=1) # Faz o txt_obs expandir verticalmente

        self.lbl_obs = ctk.CTkLabel(
            self.f_obs,
            text=t("ui_observa_o"),
            font=("Arial", 10),
            text_color="#bdc3c7",
        )
        self.lbl_obs.grid(row=0, column=0, padx=(2, 0), pady=(2, 2), sticky="w")

        self.txt_obs = ctk.CTkTextbox(self.f_obs, height=80, wrap="word") # Aumenta a altura inicial
        self.txt_obs.grid(row=1, column=0, padx=0, pady=0, sticky="nsew") # Expande em todas as direções

        # Status da busca de diagrama em uma nova linha
        self.lbl_status_busca_diagrama = ctk.CTkLabel(
            footer_frame,
            text="",
            font=("Arial", 10),
            text_color="#95a5a6",
            anchor="w",
            justify="left",
        )
        self.lbl_status_busca_diagrama.grid(row=5, column=0, columnspan=4, padx=10, pady=(0, 8), sticky="ew") # Ocupa todas as colunas
        self.main_scroll._parent_canvas.yview_moveto(0) # Inicia no topo

        # Lista de todos os campos editáveis para controle de travamento
        self._campos_bloqueio = [
            self.txt_cliente, self.txt_fone, self.txt_end_cliente,
            self.txt_equip, self.txt_defeito,
            self.txt_serv, self.txt_qtd, self.txt_val,
            self.ent_opcional, self.ent_frete, self.ent_desc,
            self.txt_prazo, self.txt_obs,
        ]
        self.after(100, self._processar_callbacks_busca_vista)

    def atualizar_identificacao_documento(self, status):
        """Atualiza a identidade visual do documento (Orçamento vs O.S.) e o título com base no status."""
        status_up = str(status or "AGUARDANDO").upper()
        self.status_documento = status_up
        
        # Lógica para determinar se o documento é um Orçamento ou uma O.S.
        if status_up in ("APROVADO", "FINALIZADO", "ENTREGUE", "EM ANDAMENTO"):
            self.tipo_documento = "ORDEM DE SERVIÇO"
            cor = "#2ecc71"  # Verde para O.S.
            prefixo = "O.S. Nº"
        elif status_up == "REPROVADO":
            self.tipo_documento = "ORÇAMENTO REPROVADO"
            cor = "#c0392b"  # Vermelho para Reprovado
            prefixo = "ORÇ. Nº"
        else:
            self.tipo_documento = "ORÇAMENTO"
            cor = "orange"   # Laranja padrão para orçamentos novos/aguardando
            prefixo = "ORÇAMENTO Nº"

        # Atualiza o label do número do documento e o botão de geração de PDF
        if hasattr(self, 'lbl_oc'):
            self.lbl_oc.configure(text=f"{prefixo}: {self.num_oc}", text_color=cor)
        
        if hasattr(self, 'btn_pdf'):
            self.btn_pdf.configure(text=f"📄 GERAR {self.tipo_documento}")

    def _aplicar_maximizacao(self):
        try:
            self.state("zoomed") #
        except Exception: #
            pass #
        try: #
            self.attributes("-zoomed", True)
            return
        except Exception:
            pass
        try:
            w = self.winfo_screenwidth()
            h = self.winfo_screenheight()
            self.geometry(f"{w}x{h}+0+0")
        except Exception:
            pass

    def carregar_proximo_numero(self):
        return obter_proximo_numero_orcamento_oficial()

    def _parse_valor(self, valor, default=0.0):
        """Converte valores monetários aceitando vírgula ou ponto."""
        return OSCalculator.parse_monetario(valor, default=default)

    def carregar_dados_oficina(self):
        try:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    SELECT nome_oficina, endereco_oficina, telefone_oficina, chave_pix, logo_path, logo_patrocinador_path
                    FROM dados_oficina
                    WHERE id = 1
                    """
                )
                res = cursor.fetchone()
            if res:
                self.nome_oficina = res[0] or self.nome_oficina
                self.endereco_oficina = res[1] or self.endereco_oficina
                self.telefone_oficina = res[2] or self.telefone_oficina
                self.chave_pix = res[3] or self.chave_pix
                self.logo_oficina = res[4] or self.logo_oficina
                self.logo_patrocinador = (res[5] or self.logo_patrocinador) if len(res) > 5 else self.logo_patrocinador
        except Exception as e:
            logger.exception("Erro ao carregar dados da oficina: %s", e)

    def abrir_config_oficina(self):
        janela = ctk.CTkToplevel(self)
        janela.title("DADOS DA OFICINA")
        janela.geometry("620x500")
        janela.resizable(False, False)
        janela.grab_set()
        janela.focus_force()

        ctk.CTkLabel(janela, text=t("ui_configurar_layout_da_oficina"), font=("Arial", 20, "bold"), text_color="orange").pack(pady=(20, 12))

        form = ctk.CTkFrame(janela)
        form.pack(fill="both", expand=True, padx=20, pady=10)

        ent_nome = ctk.CTkEntry(form, placeholder_text=t("ui_nome_da_oficina"))
        ent_nome.pack(fill="x", padx=15, pady=(15, 8))
        ent_nome.insert(0, self.nome_oficina)

        ent_endereco = ctk.CTkEntry(form, placeholder_text=t("ui_endere_o"))
        ent_endereco.pack(fill="x", padx=15, pady=8)
        ent_endereco.insert(0, self.endereco_oficina)

        ent_fone = ctk.CTkEntry(form, placeholder_text=t("ui_telefone"))
        ent_fone.pack(fill="x", padx=15, pady=8)
        ent_fone.insert(0, self.telefone_oficina)

        ent_pix = ctk.CTkEntry(form, placeholder_text=t("ui_chave_pix"))
        ent_pix.pack(fill="x", padx=15, pady=8)
        ent_pix.insert(0, self.chave_pix)

        logo_var = ctk.StringVar(value=self.logo_oficina)
        f_logo = ctk.CTkFrame(form, fg_color="#1f2a38")
        f_logo.pack(fill="x", padx=15, pady=(8, 4))
        ent_logo = ctk.CTkEntry(f_logo, textvariable=logo_var)
        ent_logo.pack(side="left", fill="x", expand=True)

        def escolher_logo():
            caminho = filedialog.askopenfilename(
                parent=janela,
                title="Selecionar imagem da oficina",
                filetypes=[("Imagens", "*.png;*.jpg;*.jpeg;*.webp")]
            )
            if caminho:
                logo_var.set(caminho)

        ctk.CTkButton(f_logo, text=t("ui_imagem"), width=90, fg_color="#2980b9", command=escolher_logo).pack(side="left", padx=(8, 0))

        def salvar():
            nome = ent_nome.get().strip()
            endereco = ent_endereco.get().strip()
            telefone = ent_fone.get().strip()
            pix = ent_pix.get().strip()
            logo = logo_var.get().strip()

            if not nome:
                messagebox.showwarning(t('msg_titulo_atencao'), t('msg_informe_nome_oficina'), parent=janela)
                return

            try:
                with get_db_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute(
                        """
                        UPDATE dados_oficina
                        SET nome_oficina = ?, endereco_oficina = ?, telefone_oficina = ?, chave_pix = ?, logo_path = ?
                        WHERE id = 1
                        """,
                        (nome, endereco, telefone, pix, logo)
                    )
                    conn.commit()

                self.nome_oficina = nome
                self.endereco_oficina = endereco
                self.telefone_oficina = telefone
                self.chave_pix = pix
                self.logo_oficina = logo

                messagebox.showinfo(t('msg_titulo_sucesso'), t('msg_dados_oficina_atualizados'), parent=janela)
                janela.destroy()
            except Exception as e:
                messagebox.showerror(t('msg_titulo_erro'), t('msg_erro_ao_salvar').format(erro=e), parent=janela)

        def _descobrir_oficina_udp(timeout_total=5.0):
            payload = json.dumps({
                "type": "OFP_DISCOVER_REQUEST",
                "app": "oficina_pesca",
                "source": "desktop_oficina_cfg",
            }).encode("utf-8")
            fim = datetime.now().timestamp() + timeout_total
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                sock.settimeout(0.9)
                sock.bind(("", 0))
                while datetime.now().timestamp() < fim:
                    try:
                        sock.sendto(payload, ("255.255.255.255", 42111))
                    except Exception:
                        pass
                    try:
                        resp, addr = sock.recvfrom(4096)
                        data = json.loads(resp.decode("utf-8", errors="ignore"))
                        tipo = str(data.get("type", "")).strip().upper()
                        if tipo not in ("OFP_DISCOVER_RESPONSE", "OFP_DISCOVERY"):
                            continue
                        host = str(data.get("host", "")).strip() or str(addr[0]).strip()
                        port = int(data.get("port", 8000) or 8000)
                        if host and port > 0:
                            return f"http://{host}:{port}"
                    except socket.timeout:
                        continue
                    except Exception:
                        continue
            return ""

        def _salvar_servidor_url_cfg(url_base: str):
            caminhos = [
                os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.cfg"),
                os.path.join(os.getcwd(), "config.cfg"),
            ]
            cfg_path = ""
            for p in caminhos:
                if os.path.exists(p):
                    cfg_path = p
                    break
            if not cfg_path:
                cfg_path = caminhos[0]

            parser = configparser.ConfigParser()
            if os.path.exists(cfg_path):
                parser.read(cfg_path, encoding="utf-8")
            if not parser.has_section("app"):
                parser.add_section("app")
            parser.set("app", "servidor_url", url_base)
            with open(cfg_path, "w", encoding="utf-8") as f:
                parser.write(f)
            return cfg_path

        def localizar_oficina_rede_cfg():
            btn_localizar.configure(state="disabled", text=t("ui_localizando"))
            lbl_rede.configure(text=t("ui_buscando_servidor_na_rede_local"), text_color="#f1c40f")

            def worker():
                url = ""
                erro = ""
                try:
                    url = _descobrir_oficina_udp(timeout_total=5.0)
                except Exception as e:
                    erro = str(e)

                def finalizar():
                    btn_localizar.configure(state="normal", text=t("ui_localizar_oficina_na_rede"))
                    if not url:
                        lbl_rede.configure(text=t("ui_oficina_n_o_localizada_na_rede"), text_color="#e74c3c")
                        msg = t('msg_rede_nao_localizada')
                        if erro:
                            msg += f"\n\nDetalhe: {erro}"
                        messagebox.showwarning(t('msg_titulo_rede_local'), msg, parent=janela)
                        return
                    try:
                        caminho = _salvar_servidor_url_cfg(url)
                        lbl_rede.configure(text=f"Oficina localizada: {url}", text_color="#2ecc71")
                        messagebox.showinfo(t('msg_titulo_rede_local'), t('msg_rede_localizada_sucesso').format(url=url, caminho=caminho), parent=janela)
                    except Exception as e:
                        lbl_rede.configure(text=t("ui_servidor_encontrado_mas_falha_ao_salvar"), text_color="#f39c12")
                        messagebox.showwarning(t('msg_titulo_rede_local'), t('msg_rede_servidor_encontrado_falha_salvar').format(url=url, erro=e), parent=janela)

                self.after(0, finalizar)

            # Modo teste síncrono: execução direta sem thread.
            worker()

        bloco_rede = ctk.CTkFrame(form, fg_color="#1f2937")
        bloco_rede.pack(fill="x", padx=15, pady=(4, 10))
        ctk.CTkLabel(
            bloco_rede,
            text=t("ui_configura_o_t_cnica_de_rede"),
            text_color="orange",
            font=("Arial", 13, "bold"),
        ).pack(anchor="w", padx=10, pady=(8, 2))
        ctk.CTkLabel(
            bloco_rede,
            text="Use 'Localizar' para configurar o IP do servidor central.",
            text_color="#94a3b8",
            font=("Arial", 11),
        ).pack(anchor="w", padx=10, pady=(0, 8))

        f_srv = ctk.CTkFrame(bloco_rede, fg_color="#1f2937")
        f_srv.pack(fill="x", padx=10, pady=5)

        btn_localizar = ctk.CTkButton(f_srv, text=t("ui_localizar_oficina_na_rede"), command=localizar_oficina_rede_cfg)
        btn_localizar.pack(side="left", padx=5)
        lbl_rede = ctk.CTkLabel(f_srv, text="")
        lbl_rede.pack(side="left", padx=5)

        ctk.CTkButton(janela, text=t("ui_salvar_dados"), fg_color="#27ae60", command=salvar).pack(pady=20)

    def _atualizar_alerta_ui(self, modelo, alerta=False):
        """Atualiza a sinalização visual de alertas preventivos (Thread Safe)."""
        def update():
            if not self.winfo_exists(): return
            if alerta:
                self.lbl_alerta_preventivo.configure(text="⚠")
            else:
                self.lbl_alerta_preventivo.configure(text="")
        self.after(0, update)

    def _normalizar_forma_pagamento(self, condicao_pagamento=None):
        """Converte entradas legadas para o padrão canônico de pagamento."""
        bruto = condicao_pagamento if condicao_pagamento is not None else self.var_pagamento.get()
        valor = str(bruto or "").strip().upper()
        if valor in ("VISTA", "100%_TOTAL", "100_TOTAL", "100%"):
            return "100%_total"
        if valor in ("100%_ENTREGA", "ENTREGA", "TOTAL_ENTREGA", "100% NA ENTREGA"):
            return "100%_entrega"
        if valor in ("MANUAL", "SINAL MANUAL"):
            return "manual"
        return "50%_sinal"

    def salvar_documento(self, status='AGUARDANDO', forma_de_pagamento=None, metodo_pagamento=None, pagamentos_recebidos=None, sinal_efetivo=None, operation_id=None, cursor=None):
        """Persiste os dados da O.S. no banco local e sincroniza remotamente."""
        inicio_salvamento = time.perf_counter()
        try:
            forma_pagamento = self._normalizar_forma_pagamento(forma_de_pagamento) if status == 'APROVADO' else None

            # Garante que alterações do item em edição sejam persistidas na estrutura em memória.
            self._salvar_equipamento_ativo()

            # Se ainda não houver item na lista, tenta aproveitar o equipamento digitado.
            if not self.os_equipamentos and self.txt_equip.get().strip():
                self.os_equipamentos.append(
                    {
                        "equipamento": self.txt_equip.get().strip().upper(),
                        "defeito": self.txt_defeito.get().strip().upper(),
                        "itens": self._coletar_itens_tabela(),
                        "opcional": float(self._parse_valor(self.ent_opcional.get())),
                        "frete": float(self._parse_valor(self.ent_frete.get())),
                        "desconto": float(self._parse_valor(self.ent_desc.get())),
                        "prazo": self.txt_prazo.get().strip() or "7 dias úteis",
                        "obs": self.txt_obs.get("1.0", "end-1c").strip(),
                    }
                )

            def _registrar_ciclo_emissao(cursor_local, dados_local):
                """Registra a emissao do orcamento (idempotente, sem iniciar contagem).

                A data de emissao original e imutavel: apenas a primeira
                emissao/aguardo cria o registro de ciclo. Aprovacao ou
                reprovacao nao passam por aqui; elas encerram o ciclo.
                """
                try:
                    _status_norm = normalizar_status_orcamento(
                        str((dados_local or {}).get("status") or status)
                    )
                    if _status_norm in (STATUS_ORCAMENTO, STATUS_AGUARDANDO_ORCAMENTO):
                        garantir_tabelas_acompanhamento(cursor_local)
                        criar_ou_obter_acompanhamento_orcamento(
                            int(self.num_oc),
                            str((dados_local or {}).get("data") or datetime.now().strftime("%d/%m/%Y")),
                            usuario=getattr(getattr(self, "master", None), "usuario", None),
                            cursor=cursor_local,
                        )
                except Exception:
                    logger.exception(
                        "Falha ao registrar ciclo de emissao do orcamento %s.", self.num_oc
                    )

            cursor_externo = cursor is not None
            if cursor is None:
                with get_db_connection() as conn:
                    cursor = conn.cursor()
                    dados = salvar_os_completa(
                        self.num_oc,
                        self.txt_cliente.get().strip().upper(),
                        self._normalizar_telefone_whatsapp(self.txt_fone.get()),
                        self.txt_end_cliente.get().strip(),
                        list(self.os_equipamentos),
                        status=status,
                        forma_pagamento=forma_pagamento,
                        metodo_pagamento=metodo_pagamento,
                        on_save_callback=None,
                        pagamentos=pagamentos_recebidos,
                        sinal_efetivo=sinal_efetivo,
                        operation_id=operation_id,
                        recalcular_saldo=bool(getattr(self, "_reabertura_em_andamento", False)),
                        cursor=cursor,
                    )
                    _registrar_ciclo_emissao(cursor, dados)
                    conn.commit()
            else:
                dados = salvar_os_completa(
                    self.num_oc,
                    self.txt_cliente.get().strip().upper(),
                    self._normalizar_telefone_whatsapp(self.txt_fone.get()),
                    self.txt_end_cliente.get().strip(),
                    list(self.os_equipamentos),
                    status=status,
                    forma_pagamento=forma_pagamento,
                    metodo_pagamento=metodo_pagamento,
                    on_save_callback=None,
                    pagamentos=pagamentos_recebidos,
                    sinal_efetivo=sinal_efetivo,
                    operation_id=operation_id,
                    recalcular_saldo=bool(getattr(self, "_reabertura_em_andamento", False)),
                    cursor=cursor,
                )
                _registrar_ciclo_emissao(cursor, dados)
            if getattr(self, "_reabertura_em_andamento", False):
                self._reabertura_em_andamento = False
            # Chama o callback do salvo somente quando esta tela gerencia a transacao.
            # Com cursor externo (ex. clicar_reprovado), quem chama dispara o callback depois do commit.
            if not cursor_externo and callable(self.on_save_callback):
                self.on_save_callback()
            
            self.atualizar_identificacao_documento(dados["status"])
            duracao = time.perf_counter() - inicio_salvamento
            if duracao >= 1.5:
                logger.warning("Salvamento da O.S. %s concluiu em %.2fs.", self.num_oc, duracao)
            else:
                logger.info("O.S. %s salva com status %s em %.2fs.", self.num_oc, dados["status"], duracao)
            return dados
        except Exception as e:
            logger.exception("Erro ao salvar O.S. %s.", getattr(self, "num_oc", "?"))
            messagebox.showerror(t('msg_titulo_erro'), t('msg_erro_ao_salvar').format(erro=e))
            return None

    def gerar_documento_pdf(self, tipo_documento=None, eh_os=False, forma_de_pagamento=None, dados_os=None):
        """Wrapper para o gerador de PDF original. Mantém o layout Reportlab intacto."""
        if eh_os:
            tipo = "ORDEM DE SERVIÇO"
            prefixo = "Ordem_de_Servico_N"
        else:
            tipo = tipo_documento or self.tipo_documento or "ORÇAMENTO"
            prefixo = "Orcamento_N"
            
        # Adiciona nome do cliente sanitizado ao filename
        cliente = self.txt_cliente.get().strip().upper()
        cliente_sanitizado = _sanitizar_nome_arquivo(cliente) if cliente else "CLIENTE"
        nome_arquivo = f"{prefixo}{self.num_oc}_{cliente_sanitizado}.pdf"
        
        self.update_idletasks()
        self.focus_force()
        self.attributes('-topmost', False)
        try:
            caminho = filedialog.asksaveasfilename(
                parent=self,
                defaultextension=".pdf",
                initialfile=nome_arquivo,
            )
        finally:
            self.attributes('-topmost', True)
            self.focus_force()

        if not caminho:
            return None

        self.gerar_pdf_fiel(caminho, tipo_documento=tipo, condicao_pagamento=forma_de_pagamento, dados_os=dados_os)
        try:
            enviar_arquivo_para_drive_usuario(caminho, pasta_remota="Oficina de Pesca - PDFs")
        except Exception:
            pass
        # os.startfile(caminho) # REMOVIDO: Para não bloquear a UI
        try:
            webbrowser.open(caminho) # Abre o PDF de forma não bloqueante
        except Exception:
            try:
                # Fallback para Windows se webbrowser falhar
                subprocess.Popen(['start', '', caminho], shell=True)
            except Exception:
                messagebox.showwarning(t('msg_titulo_pdf'), t('msg_pdf_nao_aberto'), parent=self)
        return caminho

    def _normalizar_telefone_whatsapp(self, telefone):
        """Normaliza número de cliente: adiciona +55 apenas se parecer brasileiro (10-11 dígitos).
        Números com prefixo internacional diferente são mantidos como estão.
        """
        digitos = re.sub(r"\D", "", str(telefone or ""))
        if not digitos:
            return ""
        # Já tem código de país (começa com 55 e tem 12+ dígitos)
        if digitos.startswith("55") and len(digitos) >= 12:
            return digitos
        # Parece número brasileiro sem DDI (10 = fixo com DDD, 11 = celular com DDD)
        if len(digitos) in (10, 11):
            return f"55{digitos}"
        # Número estrangeiro ou formato desconhecido — usa como está
        return digitos

    def _normalizar_telefone_fornecedor(self, telefone):
        """Normaliza número de fornecedor: sempre força prefixo Brasil (+55).
        Fornecedores são todos nacionais.
        """
        digitos = re.sub(r"\D", "", str(telefone or ""))
        if not digitos:
            return ""
        # Já tem +55
        if digitos.startswith("55") and len(digitos) >= 12:
            return digitos
        # Garante +55 independente do tamanho
        return f"55{digitos}"

    def _oferecer_envio_whatsapp(self, caminho_pdf, tipo_documento=None):
        tipo = tipo_documento or self.tipo_documento or "ORÇAMENTO"
        if tipo not in ("ORÇAMENTO", "ORDEM DE SERVIÇO"):
            return

        if not messagebox.askyesno(
            t('msg_titulo_whatsapp'),
            t('msg_pdf_gerado_whatsapp'),
            parent=self,
        ):
            return

        # Abre o documento PDF gerado para que o usuário possa anexá-lo manualmente
        # à conversa do WhatsApp. Não tenta localizar o arquivo em pasta fixa.
        try:
            if os.path.exists(caminho_pdf):
                if hasattr(os, "startfile"):
                    os.startfile(caminho_pdf)  # type: ignore[attr-defined]
                else:
                    webbrowser.open(caminho_pdf)
        except Exception:
            pass

        cliente = self.txt_cliente.get().strip().upper() or "CLIENTE"
        telefone = self._normalizar_telefone_whatsapp(self.txt_fone.get())
        nome_pdf = os.path.basename(caminho_pdf)
        prazo = self.txt_prazo.get().strip() or "A combinar"
        valor_total = self.atualizar_total()

        if tipo == "ORDEM DE SERVIÇO":
            msg = (
                f"Olá, pescador {cliente}! Tudo bem?\n\n"
                f"Sua Ordem de Serviço nº {self.num_oc} já está pronta.\n"
                f"Documento: {nome_pdf}\n\n"
                f"{self.nome_oficina}\n"
                f"Contato: {self.telefone_oficina}\n\n"
                "Já abri o WhatsApp para envio. Basta anexar o PDF e enviar."
            )
        else:
            msg = (
                f"Olá, Pescador {cliente}! Tudo bem?\n\n"
                f"Seu orçamento nº {self.num_oc} já está pronto.\n"
                f"Valor total: {formatar_monetario(valor_total)}\n"
                f"Prazo estimado: {prazo}\n"
                f"Arquivo PDF: {nome_pdf}\n\n"
                f"{self.nome_oficina}\n"
                f"Contato: {self.telefone_oficina}\n\n"
                "Já abri o WhatsApp para envio. Basta anexar o PDF e enviar."
            )
        texto = quote(msg)

        if telefone:
            link = f"https://wa.me/{telefone}?text={texto}"
        else:
            link = f"https://wa.me/?text={texto}"

        try:
            webbrowser.open(link)
        except Exception:
            try:
                self.clipboard_clear()
                self.clipboard_append(link)
            except Exception:
                pass
            messagebox.showinfo(
                t('msg_titulo_whatsapp'),
                t('msg_whatsapp_nao_aberto_copiado'),
                parent=self,
            )
            return

        copiar_link = messagebox.askyesno(
            t('msg_titulo_whatsapp'),
            t('msg_copiar_link_whatsapp'),
            parent=self,
        )
        if copiar_link:
            try:
                self.clipboard_clear()
                self.clipboard_append(msg if tipo == "ORDEM DE SERVIÇO" else link)
                messagebox.showinfo(t('msg_titulo_whatsapp'), t('msg_link_copiado'), parent=self)
            except Exception:
                pass

    def _enviar_email_orcamento(self, caminho_pdf=None):
        """Abre o PDF gerado e o cliente de e-mail para anexo manual.

        Não envia o e-mail automaticamente: apenas disponibiliza o PDF e
        abre o cliente de e-mail para que o usuário anexe e envie.
        """
        tipo = self.tipo_documento or "ORÇAMENTO"
        if tipo not in ("ORÇAMENTO", "ORDEM DE SERVIÇO"):
            return

        # Se não houver caminho informado, tenta usar o último PDF gerado.
        if not caminho_pdf:
            caminho_pdf = getattr(self, "_ultimo_caminho_pdf", None)

        # Se ainda não houver PDF, gera um novo via fluxo de salvamento.
        if not caminho_pdf:
            caminho_pdf = self.gerar_documento_pdf(tipo_documento=tipo)
            if not caminho_pdf:
                return
        else:
            # Abre o documento existente para o usuário conferir antes de anexar.
            try:
                if os.path.exists(caminho_pdf):
                    if hasattr(os, "startfile"):
                        os.startfile(caminho_pdf)  # type: ignore[attr-defined]
                    else:
                        webbrowser.open(caminho_pdf)
            except Exception:
                pass

        # Determina o destinatário: e-mail do cliente se disponível, senão pede ao usuário.
        destinatario = ""
        cliente_registro = getattr(self, "_cliente_os_registro", None) or {}
        if isinstance(cliente_registro, dict):
            destinatario = str(cliente_registro.get("email", "") or "").strip()
        if not destinatario:
            destinatario = simpledialog.askstring(
                t('msg_titulo_email'),
                t('msg_email_destinatario').format(cliente=self.txt_cliente.get().strip() or "CLIENTE"),
                parent=self,
            )
            if not destinatario:
                return

        cliente = self.txt_cliente.get().strip().upper() or "CLIENTE"
        telefone = self.txt_fone.get().strip()
        prazo = self.txt_prazo.get().strip() or "A combinar"
        valor_total = self.atualizar_total()

        if tipo == "ORDEM DE SERVIÇO":
            assunto = quote_plus(f"Ordem de Serviço nº {self.num_oc} - {cliente}")
            corpo = (
                f"Olá, {cliente}!\n\n"
                f"Sua Ordem de Serviço nº {self.num_oc} já está pronta.\n\n"
                f"Arquivo PDF: {os.path.basename(caminho_pdf)}\n\n"
                f"Anexe o arquivo a esta mensagem e envie para o cliente.\n\n"
                f"{self.nome_oficina}\n"
                f"Contato: {self.telefone_oficina}"
            )
        else:
            assunto = quote_plus(f"Orçamento nº {self.num_oc} - {cliente}")
            corpo = (
                f"Olá, {cliente}!\n\n"
                f"Seu orçamento nº {self.num_oc} já está pronto.\n"
                f"Valor total: {formatar_monetario(valor_total)}\n"
                f"Prazo estimado: {prazo}\n\n"
                f"Arquivo PDF: {os.path.basename(caminho_pdf)}\n\n"
                f"Anexe o arquivo a esta mensagem e envie para o cliente.\n\n"
                f"{self.nome_oficina}\n"
                f"Contato: {self.telefone_oficina}"
            )

        link_mailto = f"mailto:{destinatario}?subject={assunto}&body={quote_plus(corpo)}"

        try:
            abriu = bool(webbrowser.open(link_mailto, new=2))
            if abriu:
                return
        except Exception:
            pass
        try:
            if hasattr(os, "startfile"):
                os.startfile(link_mailto)  # type: ignore[attr-defined]
                return
        except Exception:
            pass
        messagebox.showinfo(
            t('msg_titulo_email'),
            t('msg_email_nao_aberto_manual').format(destinatario=destinatario),
            parent=self,
        )

    def setup_campos(self):
        """A escuta automática da área de transferência está desativada na DEV."""

    def _modo_escuta_pdf_clipboard(self):
        try:
            link = str(self.clipboard_get() or "").strip()
        except tk.TclError:
            link = ""
        except Exception as exc:
            if not getattr(self, "_modo_escuta_erro_clipboard_reportado", False):
                logger.warning("Modo Escuta: falha ao ler clipboard: %s", exc)
                self._modo_escuta_erro_clipboard_reportado = True
            self.after(10000, self._modo_escuta_pdf_clipboard)
            return

        self._modo_escuta_erro_clipboard_reportado = False
        ultimo_link = getattr(self, "_modo_escuta_ultimo_link", None)
        if link != ultimo_link:
            self._modo_escuta_ultimo_link = link
            if link.lower().endswith(".pdf") and link.lower().startswith(("http://", "https://")):
                self._salvar_pdf_silencioso(link)

        self.after(2000, self._modo_escuta_pdf_clipboard)

    def _salvar_pdf_silencioso(self, link):
        try:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("INSERT OR IGNORE INTO pdfs_salvos (link, data) VALUES (?, ?)", (link, datetime.now().isoformat()))
                conn.commit()
        except Exception as e:
            logger.info(f"Modo Escuta: erro ao salvar no banco: {e}")
        try:
            # Modo teste síncrono: execução direta sem thread.
            self._enviar_drive_silencioso(link)
        except Exception as e:
            logger.info(f"Modo Escuta: erro ao iniciar thread do Drive: {e}")

    def _enviar_drive_silencioso(self, link):
        try:
            enviar_arquivo_para_drive_usuario(link, pasta_remota="Oficina de Pesca - PDFs")
        except Exception as e:
            logger.info(f"Modo Escuta: erro ao enviar para o Drive: {e}")

    # --- BUSCA PROATIVA DE ALERTAS ---
    def _buscar_modelos(self):
        """Fallback seguro quando não há fonte de modelos configurada."""
        return []

    def listar_modelos(self):
        modelos = self._buscar_modelos()
        for modelo in modelos:
            if self._defeito_cronico_conhecido(modelo):
                self._exibir_alerta_cronico(modelo)
            else:
                # Modo teste síncrono: execução direta sem thread.
                self._minerar_defeitos_cronicos_google(modelo)

    def _minerar_defeitos_cronicos_google(self, modelo):
        try:
            # Simulação de busca Google/fóruns (substitua por scraping real ou API)
            import time
            time.sleep(2)  # Simula latência
            # Exemplo: se modelo contém "coroa", retorna defeito crônico
            if "coroa" in modelo.lower():
                defeito = "DESGASTE DE COROA"
            else:
                defeito = None
            # Aqui você pode expandir para buscar "manhas de manutenção" também
            if defeito:
                with get_db_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute("INSERT OR IGNORE INTO defeitos_cronicos (modelo, defeito) VALUES (?, ?)", (modelo, defeito)) #
                    conn.commit()
                if self.winfo_exists():
                    self.after(0, lambda: self._atualizar_alerta_ui(modelo, alerta=True)) # UI Thread Safety
        except Exception as e:
            logger.info(f"Mineração de defeitos Google: erro para modelo {modelo}: {e}")

    def _defeito_cronico_conhecido(self, modelo):
        # Consulta local/banco/cache
        try:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT defeito FROM defeitos_cronicos WHERE modelo = ?", (modelo,))
                return cursor.fetchone() is not None
        except Exception:
            return False

    def _exibir_alerta_cronico(self, modelo):
        # Exibe o triângulo ⚠️ na interface para o modelo
        try:
            # Supondo que há um método para atualizar a UI
            self._atualizar_alerta_ui(modelo, alerta=True)
        except Exception:
            pass

    def _buscar_e_salvar_defeito_cronico_ia(self, modelo):
        # Busca IA (simulação)
        defeito = self._consultar_ia_defeito_cronico(modelo)
        if defeito:
            try:
                with get_db_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute("INSERT OR IGNORE INTO defeitos_cronicos (modelo, defeito) VALUES (?, ?)", (modelo, defeito))
                    conn.commit() #
                if self.winfo_exists():
                    self.after(0, lambda: self._atualizar_alerta_ui(modelo, alerta=True)) # UI Thread Safety
            except Exception:
                pass

    def _consultar_ia_defeito_cronico(self, modelo):
        # Aqui seria chamada à IA real. Exemplo fixo:
        if "coroa" in modelo.lower():
            return "DESGASTE DE COROA"
        return None


    def carregar_dados_orcamento(self, id_orc):
        """Carrega dados do orçamento para a tela O.S. no formato legado e no modo OS por cliente."""
        try:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT cliente, telefone_cliente_whatsapp, equipamento, defeito, resumo_equipamento_defeito, valor_total, sinal, saldo, status, itens_detalhes, dados_adicionais FROM orcamentos_aguardo WHERE id=?",
                    (id_orc,)
                )
                res = cursor.fetchone()

            if not res:
                return

            self.num_oc = id_orc
            self.atualizar_identificacao_documento(res[8])
            self.txt_cliente.delete(0, 'end')
            self.txt_cliente.insert(0, str(res[0] or ""))

            dados_adicionais = {}
            if res[10]:
                try:
                    dados_adicionais = json.loads(res[10])
                except Exception:
                    dados_adicionais = {}

            self.txt_fone.delete(0, 'end')
            telefone_salvo = str(res[1] or "").strip() or str(dados_adicionais.get("cliente_telefone", ""))
            self.txt_fone.insert(0, telefone_salvo)
            self.txt_end_cliente.delete(0, 'end')
            self.txt_end_cliente.insert(0, str(dados_adicionais.get("cliente_endereco", "")))
            self._historico_itens_reprovados = list(dados_adicionais.get("historico_itens_reprovados") or [])
            self._atualizar_label_historico_itens()

            equipamentos = dados_adicionais.get("equipamentos") if isinstance(dados_adicionais, dict) else None
            equipamentos_normalizados = []

            if isinstance(equipamentos, list) and equipamentos:
                for equipamento in equipamentos:
                    if not isinstance(equipamento, dict):
                        continue
                    equipamentos_normalizados.append(
                        {
                            "equipamento": str(equipamento.get("equipamento", "")).strip().upper(),
                            "defeito": str(equipamento.get("defeito", "")).strip().upper(),
                            "itens": [
                                [
                                    str(item[0]),
                                    str(item[1]),
                                    str(item[2]),
                                    str(item[3]),
                                    self._normalizar_status_item(item[4] if len(item) > 4 else "ATIVO"),
                                ]
                                for item in (equipamento.get("itens") or [])
                                if isinstance(item, (list, tuple)) and len(item) >= 4
                            ],
                            "opcional": float(self._parse_valor(equipamento.get("opcional", 0))),
                            "frete": float(self._parse_valor(equipamento.get("frete", 0))),
                            "desconto": float(self._parse_valor(equipamento.get("desconto", 0))),
                            "prazo": str(equipamento.get("prazo", "7 dias úteis") or "7 dias úteis"),
                            "obs": str(equipamento.get("obs", "") or ""),
                        }
                    )
            else:
                itens_legado = []
                if res[9]:
                    try:
                        bruto = json.loads(str(res[9]).strip())
                        for item in bruto:
                            if isinstance(item, dict):
                                itens_legado.append([
                                    str(item.get('descricao', item.get('item', ''))),
                                    str(item.get('quantidade', item.get('qtd', 1))),
                                    str(item.get('valor_unitario', item.get('unitario', 0))),
                                    str(item.get('valor_total', item.get('total', 0))),
                                    self._normalizar_status_item(item.get('status', 'ATIVO')),
                                ])
                            elif isinstance(item, (list, tuple)) and len(item) >= 4:
                                itens_legado.append([
                                    str(item[0]), str(item[1]), str(item[2]), str(item[3]),
                                    self._normalizar_status_item(item[4] if len(item) > 4 else "ATIVO"),
                                ])
                    except Exception:
                        itens_legado = []

                equipamentos_normalizados.append(
                    {
                        "equipamento": str(res[2] or "").strip().upper(),
                        "defeito": str(res[3] or "").strip().upper(),
                        "itens": itens_legado,
                        "opcional": float(self._parse_valor(dados_adicionais.get('opcional', dados_adicionais.get('adicional', 0)))),
                        "frete": float(self._parse_valor(dados_adicionais.get('frete', 0))),
                        "desconto": float(self._parse_valor(dados_adicionais.get('desconto', 0))),
                        "prazo": str(dados_adicionais.get('prazo', '7 dias úteis') or '7 dias úteis'),
                        "obs": str(dados_adicionais.get('obs', '') or ''),
                    }
                )

            self.os_equipamentos = [eq for eq in equipamentos_normalizados if eq.get("equipamento") or eq.get("defeito") or eq.get("itens")]
            self._orcamento_em_edicao = True
            self.indice_equipamento_ativo = None
            self._atualizar_lista_equipamentos_ui()

            if self.os_equipamentos:
                self._carregar_equipamento_no_form(0)
            else:
                self._limpar_formulario_item_ativo()

            forma_salva = self._normalizar_forma_pagamento(dados_adicionais.get('forma_de_pagamento'))
            self.var_pagamento.set(forma_salva)
            self._atualizar_rotulo_botao_salvar()
            self.atualizar_total()
            _atualizar_resumo = getattr(self, "_atualizar_resumo_recebimentos_form", None)
            if callable(_atualizar_resumo):
                _atualizar_resumo()
        except Exception as e:
            messagebox.showerror(t('msg_titulo_erro'), t('msg_erro_carregar_orcamento').format(erro=e))

    def _coletar_itens_tabela(self):
        itens = []
        for item_id in self.tab.get_children():
            valores = self.tab.item(item_id).get("values", [])
            if len(valores) >= 4:
                status_item = self._normalizar_status_item(valores[4] if len(valores) > 4 else "ATIVO")
                qtd = self._parse_valor(valores[1], default=0.0)
                unit = self._parse_valor(valores[2], default=0.0)
                total = float(qtd) * float(unit)
                itens.append([str(valores[0]), str(valores[1]), str(valores[2]), f"{total:.2f}", status_item])
        return itens

    def _normalizar_status_item(self, status_item):
        status = str(status_item or "AGUARDANDO").strip().upper()
        if status in ("REPROVADO", "REPROVADA"):
            return "REPROVADO"
        return "AGUARDANDO"

    def _tags_item(self, idx, status_item):
        zebra = 'evenrow' if idx % 2 == 0 else 'oddrow'
        status = self._normalizar_status_item(status_item)
        if status == "REPROVADO":
            return (zebra, 'reprovado')
        return (zebra,)

    def _status_equipamento(self, equipamento):
        itens = list((equipamento or {}).get("itens") or [])
        for item in itens:
            if len(item) >= 5 and self._normalizar_status_item(item[4]) == "REPROVADO":
                return "REPROVADO"
        return "AGUARDANDO"

    def _aplicar_itens_tabela(self, itens):
        for item_id in self.tab.get_children():
            self.tab.delete(item_id)
        for item in itens or []:
            row_count = len(self.tab.get_children())
            status_item = self._normalizar_status_item(item[4] if len(item) > 4 else "ATIVO")
            qtd = self._parse_valor(item[1], default=0.0)
            unit = self._parse_valor(item[2], default=0.0)
            total = float(qtd) * float(unit)
            self.tab.insert("", "end", values=(item[0], item[1], f"{unit:.2f}", f"{total:.2f}", status_item), tags=self._tags_item(row_count, status_item))

    def _reaplicar_zebra_tabela_itens(self):
        for idx, item_id in enumerate(self.tab.get_children()):
            valores = self.tab.item(item_id).get("values", [])
            status_item = self._normalizar_status_item(valores[4] if len(valores) > 4 else "ATIVO")
            self.tab.item(item_id, tags=self._tags_item(idx, status_item))

    def _limpar_edicao_item(self):
        self._item_em_edicao_id = None
        if hasattr(self, "btn_add"):
            self.btn_add.configure(text=t("ui_add"), fg_color="#27ae60", hover_color="#2ecc71")
        self._atualizar_estado_botao_reativar(None)

    def _atualizar_estado_botao_reativar(self, status_item):
        botao = getattr(self, "btn_reativar_item", None)
        if botao is None:
            return
        status_norm = self._normalizar_status_item(status_item)
        if status_norm == "REPROVADO":
            botao.configure(state="normal")
            botao.grid()
            return
        botao.configure(state="disabled")
        botao.grid_remove()

    def _on_selecionar_item_tabela(self, _event=None):
        selecionado = self.tab.selection()
        if not selecionado:
            self._atualizar_estado_botao_reativar(None)
            return
        item_id = selecionado[0]
        valores = self.tab.item(item_id).get("values", [])
        if len(valores) < 3:
            return

        self._item_em_edicao_id = item_id
        self.txt_serv.delete(0, 'end')
        self.txt_serv.insert(0, str(valores[0] or ""))
        self.txt_qtd.delete(0, 'end')
        self.txt_qtd.insert(0, str(valores[1] or "1"))
        self.txt_val.delete(0, 'end')
        self.txt_val.insert(0, str(valores[2] or ""))
        status_item = self._normalizar_status_item(valores[4] if len(valores) > 4 else "ATIVO")
        self._atualizar_estado_botao_reativar(status_item)
        if status_item == "REPROVADO":
            self.btn_add.configure(text=t("ui_atualizar_reprovado"), fg_color="#7f1d1d", hover_color="#991b1b")
        else:
            self.btn_add.configure(text=t("ui_atualizar"), fg_color="#2563eb", hover_color="#3b82f6")

    def _on_duplo_clique_item_tabela(self, _event=None):
        self._on_selecionar_item_tabela(_event)
        self.txt_serv.focus_set()
        try:
            self.txt_serv.icursor('end')
        except Exception:
            pass

    def _atualizar_label_historico_itens(self):
        if hasattr(self, "lbl_hist_itens") and self.lbl_hist_itens.winfo_exists():
            self.lbl_hist_itens.configure(
                text=f"Histórico de itens reprovados/removidos: {len(self._historico_itens_reprovados or [])}"
            )

    def _registrar_item_reprovado(self, origem, valores_item, motivo):
        try:
            item = list(valores_item or [])
            if len(item) < 4:
                return
            self._historico_itens_reprovados.append(
                {
                    "os_id": int(getattr(self, "num_oc", 0) or 0),
                    "equipamento_idx": int(self.indice_equipamento_ativo or 0),
                    "origem": str(origem or "TABELA"),
                    "descricao": str(item[0]),
                    "qtd": str(item[1]),
                    "valor_unitario": str(item[2]),
                    "valor_total": str(item[3]),
                    "motivo": str(motivo or "REPROVADO"),
                    "data": datetime.now().strftime("%d/%m/%Y %H:%M"),
                }
            )
            self._atualizar_label_historico_itens()
        except Exception:
            logger.exception("Falha ao registrar histórico de item reprovado/removido.")

    def _inserir_ou_atualizar_item_tabela(self, descricao: str, qtd: int, valor_unitario: float):
        desc_norm = str(descricao or "").strip().upper()
        if not desc_norm or qtd <= 0 or valor_unitario <= 0:
            return

        assinatura = (
            int(self.indice_equipamento_ativo or 0),
            desc_norm,
            int(qtd),
            round(float(valor_unitario), 2),
        )
        agora = time.monotonic()
        if assinatura == self._ultima_assinatura_item and (agora - float(self._ultimo_item_ts or 0.0)) <= 0.45:
            return
        self._ultima_assinatura_item = assinatura
        self._ultimo_item_ts = agora

        for item_id in self.tab.get_children():
            valores = self.tab.item(item_id).get("values", [])
            if len(valores) < 4:
                continue

            status_exist = self._normalizar_status_item(valores[4] if len(valores) > 4 else "AGUARDANDO")
            if status_exist == "REPROVADO":
                continue

            desc_exist = str(valores[0]).strip().upper()
            if desc_exist != desc_norm:
                continue

            try:
                unit_exist = float(self._parse_valor(valores[2]))
            except Exception:
                unit_exist = 0.0

            if abs(unit_exist - float(valor_unitario)) > 0.0001:
                continue

            try:
                qtd_exist = int(float(str(valores[1]).replace(",", ".")))
            except Exception:
                qtd_exist = 0

            qtd_nova = max(1, qtd_exist + int(qtd))
            total_novo = qtd_nova * float(valor_unitario)
            self.tab.item(item_id, values=(desc_norm, qtd_nova, f"{valor_unitario:.2f}", f"{total_novo:.2f}", "AGUARDANDO"))
            self._reaplicar_zebra_tabela_itens()
            return

        row_count = len(self.tab.get_children())
        subtotal = int(qtd) * float(valor_unitario)
        self.tab.insert(
            "",
            "end",
            values=(desc_norm, int(qtd), f"{valor_unitario:.2f}", f"{subtotal:.2f}", "AGUARDANDO"),
            tags=self._tags_item(row_count, "AGUARDANDO"),
        )
        self._reaplicar_zebra_tabela_itens()

    def _subtotal_equipamento(self, equipamento):
        itens_ativos = []
        for item in (equipamento.get("itens") or []):
            if len(item) < 3:
                continue
            if self._normalizar_status_item(item[4] if len(item) > 4 else "AGUARDANDO") == "REPROVADO":
                continue
            qtd = self._parse_valor(item[1], default=0.0)
            unit = self._parse_valor(item[2], default=0.0)
            itens_ativos.append(float(qtd) * float(unit))
        return OSCalculator.calcular_total(
            itens=itens_ativos,
            desconto=equipamento.get("desconto", 0),
            frete=equipamento.get("frete", 0),
            adicional=equipamento.get("opcional", 0),
        )

    def _atualizar_lista_equipamentos_ui(self):
        if not hasattr(self, "tab_equipamentos"):
            return
        for item_id in self.tab_equipamentos.get_children():
            self.tab_equipamentos.delete(item_id)

        for idx, equipamento in enumerate(self.os_equipamentos, start=1):
            subtotal = self._subtotal_equipamento(equipamento)
            status = self._status_equipamento(equipamento)
            self.tab_equipamentos.insert(
                "",
                "end",
                iid=str(idx - 1),
                values=(idx, equipamento.get("equipamento", ""), equipamento.get("defeito", ""), formatar_monetario(subtotal), status),
                tags=("reprovado",) if status == "REPROVADO" else (),
            )

    def _limpar_formulario_item_ativo(self):
        self._limpar_edicao_item()
        self.txt_equip.delete(0, 'end')
        self.txt_defeito.delete(0, 'end')
        self.txt_serv.delete(0, 'end')
        self.txt_qtd.delete(0, 'end')
        self.txt_qtd.insert(0, "1")
        self.txt_val.delete(0, 'end')
        for campo in [self.ent_opcional, self.ent_frete, self.ent_desc]:
            campo.delete(0, 'end')
        self.txt_prazo.delete(0, 'end')
        self.txt_prazo.insert(0, "7 dias úteis")
        self.txt_obs.delete('1.0', 'end')
        self._aplicar_itens_tabela([])

    def _salvar_equipamento_ativo(self):
        if self.indice_equipamento_ativo is None:
            return
        if self.indice_equipamento_ativo < 0 or self.indice_equipamento_ativo >= len(self.os_equipamentos):
            return

        equipamento = self.os_equipamentos[self.indice_equipamento_ativo]
        equipamento["equipamento"] = self.txt_equip.get().strip().upper()
        equipamento["defeito"] = self.txt_defeito.get().strip().upper()
        equipamento["itens"] = self._coletar_itens_tabela()
        equipamento["opcional"] = float(self._parse_valor(self.ent_opcional.get()))
        equipamento["frete"] = float(self._parse_valor(self.ent_frete.get()))
        equipamento["desconto"] = float(self._parse_valor(self.ent_desc.get()))
        equipamento["prazo"] = self.txt_prazo.get().strip() or "7 dias úteis"
        equipamento["obs"] = self.txt_obs.get("1.0", "end-1c").strip()

    def _carregar_equipamento_no_form(self, indice):
        if indice < 0 or indice >= len(self.os_equipamentos):
            return
        self.indice_equipamento_ativo = indice
        equipamento = self.os_equipamentos[indice]

        self.txt_equip.delete(0, 'end')
        self.txt_equip.insert(0, equipamento.get("equipamento", ""))
        self.txt_defeito.delete(0, 'end')
        self.txt_defeito.insert(0, equipamento.get("defeito", ""))
        self._aplicar_itens_tabela(equipamento.get("itens") or [])

        opcional = float(self._parse_valor(equipamento.get("opcional", 0)))
        frete = float(self._parse_valor(equipamento.get("frete", 0)))
        desconto = float(self._parse_valor(equipamento.get("desconto", 0)))
        self.ent_opcional.delete(0, 'end')
        self.ent_opcional.insert(0, "" if opcional == 0 else f"{opcional:.2f}")
        self.ent_frete.delete(0, 'end')
        self.ent_frete.insert(0, "" if frete == 0 else f"{frete:.2f}")
        self.ent_desc.delete(0, 'end')
        self.ent_desc.insert(0, "" if desconto == 0 else f"{desconto:.2f}")
        self.txt_prazo.delete(0, 'end')
        self.txt_prazo.insert(0, str(equipamento.get("prazo", "7 dias úteis") or "7 dias úteis"))
        self.txt_obs.delete('1.0', 'end')
        self.txt_obs.insert('1.0', str(equipamento.get("obs", "") or ""))

        try:
            self.tab_equipamentos.selection_set(str(indice))
            self.tab_equipamentos.focus(str(indice))
        except Exception:
            pass

    def _adicionar_equipamento(self):
        equipamento = self.txt_equip.get().strip().upper()
        defeito = self.txt_defeito.get().strip().upper()
        if not equipamento or not defeito:
            messagebox.showwarning(t('msg_titulo_item_os'), t('msg_informe_modelo_defeito'), parent=self)
            return

        self._salvar_equipamento_ativo()
        self.os_equipamentos.append(
            {
                "equipamento": equipamento,
                "defeito": defeito,
                "itens": [],
                "opcional": 0.0,
                "frete": 0.0,
                "desconto": 0.0,
                "prazo": "7 dias úteis",
                "obs": "",
            }
        )
        self.indice_equipamento_ativo = None
        self._atualizar_lista_equipamentos_ui()
        self._limpar_formulario_item_ativo()
        self.txt_equip.focus_set()
        self.atualizar_total()

    def _remover_equipamento_ativo(self):
        selecao = self.tab_equipamentos.selection()
        if not selecao:
            foco = self.tab_equipamentos.focus()
            if foco:
                selecao = (foco,)
        if not selecao:
            return
        try:
            indice = int(str(selecao[0]))
        except Exception:
            valores = self.tab_equipamentos.item(selecao[0], "values")
            try:
                indice = int(valores[0]) - 1 if valores else -1
            except Exception:
                indice = -1
        if indice < 0 or indice >= len(self.os_equipamentos):
            return
        if not messagebox.askyesno(t('msg_titulo_remover_item'), t('msg_remover_equipamento_confirmar'), parent=self):
            return
        self._salvar_equipamento_ativo()
        self.os_equipamentos.pop(indice)
        self.indice_equipamento_ativo = None
        self._atualizar_lista_equipamentos_ui()
        if self.os_equipamentos:
            self._carregar_equipamento_no_form(min(indice, len(self.os_equipamentos) - 1))
        else:
            self._limpar_formulario_item_ativo()
        self._limpar_edicao_item()
        self.atualizar_total()
        if self._orcamento_em_edicao:
            try:
                self.salvar_documento(status="AGUARDANDO")
            except Exception as exc:
                logger.exception("Falha ao persistir remoção de equipamento da O.S. %s.", getattr(self, "num_oc", ""))
                messagebox.showwarning(t('msg_titulo_remover_item'), t('msg_item_removido_falha_banco').format(erro=exc), parent=self)

    def _on_selecionar_equipamento(self, _event=None):
        selecao = self.tab_equipamentos.selection()
        if not selecao:
            return
        indice = int(selecao[0])
        self._salvar_equipamento_ativo()
        self._carregar_equipamento_no_form(indice)
        self.atualizar_total()

    def _total_os_atual(self):
        total = 0.0
        for equipamento in self.os_equipamentos:
            total += self._subtotal_equipamento(equipamento)
        return total

    # --- FUNÇÃO DE SUGESTÃO DE PREÇO (Corrigida) ---
    def sugerir_preco(self, event):
        texto = self.txt_serv.get().strip()
        if len(texto) < 3: return
        try:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                # Busca no banco de dados um produto com nome parecido
                cursor.execute("SELECT preco_venda FROM produtos WHERE nome LIKE ?", (f'%{texto}%',))
                res = cursor.fetchone()
            if res:
                self.txt_val.delete(0, 'end')
                self.txt_val.insert(0, f"{res[0]:.2f}")
        except Exception as e:
            logger.exception("Erro ao sugerir preço: %s", e)

    # --- FUNÇÃO QUE A JANELA DE PRODUTOS CHAMA (Com a janelinha de quantidade) ---
    def adicionar_item_ao_orcamento(self, descricao, valor_unitario):
        if self.indice_equipamento_ativo is None:
            messagebox.showwarning(t('msg_titulo_item_os'), t('msg_selecione_equipamento_pecas'), parent=self)
            return
        # Traz a tela de OS para frente para a janelinha aparecer no lugar certo
        self.lift()
        self.focus_force()
        
        # Abre a janelinha de quantidade que você pediu
        qtd = simpledialog.askinteger("Quantidade", f"Quantos(as) '{descricao}'?", initialvalue=1, parent=self)
        
        if qtd and qtd > 0:
            self._inserir_ou_atualizar_item_tabela(descricao, int(qtd), float(valor_unitario))
            self.atualizar_total()
            
    # --- FUNÇÃO DO BOTÃO "ADD" (Para digitar manual) ---
    def add_item(self):
        try:
            if self.indice_equipamento_ativo is None:
                messagebox.showwarning(t('msg_titulo_item_os'), t('msg_selecione_equipamento_antes_pecas'), parent=self)
                return

            d = self.txt_serv.get().upper()
            q = int(self.txt_qtd.get())
            v = self._parse_valor(self.txt_val.get())
            if not d.strip() or q <= 0 or v <= 0:
                raise ValueError("Dados inválidos para item")

            produto_info = self._consultar_produto_por_nome(d)
            if produto_info:
                _, estoque_atual = produto_info
                if int(estoque_atual or 0) <= 0:
                    self._oferecer_whatsapp_sem_estoque(d)

            if self._item_em_edicao_id:
                item_id = self._item_em_edicao_id
                total_novo = int(q) * float(v)
                valores_atuais = self.tab.item(item_id).get("values", [])
                status_item = self._normalizar_status_item(valores_atuais[4] if len(valores_atuais) > 4 else "ATIVO")
                self.tab.item(item_id, values=(d, int(q), f"{float(v):.2f}", f"{float(total_novo):.2f}", status_item))
                self._reaplicar_zebra_tabela_itens()
                self._limpar_edicao_item()
                self.atualizar_total()
                self.txt_serv.delete(0, 'end')
                self.txt_qtd.delete(0, 'end')
                self.txt_qtd.insert(0, "1")
                self.txt_val.delete(0, 'end')
                self.txt_serv.focus()
                return

            self._inserir_ou_atualizar_item_tabela(d, q, v)
            self.atualizar_total()
            # Limpa os campos e volta o cursor para o nome do serviço
            self.txt_serv.delete(0, 'end')
            self.txt_val.delete(0, 'end')
            self.txt_serv.focus()
        except (ValueError, TypeError):
            messagebox.showwarning(t('msg_titulo_erro'), t('msg_preencha_descricao_qtd_valor'))

    def remover_item_selecionado(self, _event=None):
        # O botão REMOVER ITEM atua somente na tabela superior: ITENS DA O.S. (Envelope do Cliente).
        tabela_alvo = self.tab_equipamentos
        item_selecionado = tabela_alvo.selection()

        if not item_selecionado:
            foco = tabela_alvo.focus()
            if foco:
                tabela_alvo.selection_set(foco)
                item_selecionado = (foco,)

        if not item_selecionado and self.indice_equipamento_ativo is not None:
            try:
                iid_ativo = str(int(self.indice_equipamento_ativo))
                tabela_alvo.selection_set(iid_ativo)
                tabela_alvo.focus(iid_ativo)
                item_selecionado = (iid_ativo,)
            except Exception:
                item_selecionado = ()

        if not item_selecionado:
            return

        try:
            indice = int(str(item_selecionado[0]))
        except Exception:
            valores = tabela_alvo.item(item_selecionado[0], "values")
            try:
                indice = int(valores[0]) - 1 if valores else -1
            except Exception:
                indice = -1

        if indice < 0 or indice >= len(self.os_equipamentos):
            return

        if not messagebox.askyesno(t('msg_titulo_remover_item'), t('msg_remover_equipamento_confirmar'), parent=self):
            return

        self._salvar_equipamento_ativo()
        self.os_equipamentos.pop(indice)
        self.indice_equipamento_ativo = None
        self._atualizar_lista_equipamentos_ui()
        if self.os_equipamentos:
            self._carregar_equipamento_no_form(min(indice, len(self.os_equipamentos) - 1))
        else:
            self._limpar_formulario_item_ativo()
        self._limpar_edicao_item()
        self.atualizar_total()

        if self._orcamento_em_edicao:
            try:
                self.salvar_documento(status="AGUARDANDO")
            except Exception as exc:
                logger.exception("Falha ao persistir remoção de equipamento da O.S. %s.", getattr(self, "num_oc", ""))
                messagebox.showwarning(t('msg_titulo_remover_item'), t('msg_item_removido_falha_banco').format(erro=exc), parent=self)

    def executar_exclusao_item(self):
        try:
            selecao = self.tabela.selection()
            if not selecao:
                messagebox.showwarning(t('msg_titulo_remover_item'), t('msg_selecione_item_tabela_principal'), parent=self)
                return
            if not messagebox.askyesno(t('msg_titulo_remover_item'), t('msg_remover_item_selecionado_os'), parent=self):
                return
            self.tabela.delete(selecao[0])
            self._limpar_edicao_item()
            self.atualizar_total()
        except Exception as e:
            logger.exception("Erro ao excluir item da tabela principal da O.S.: %s", e)

    def executar_exclusao_peca(self):
        try:
            selecao = self.tabela.selection()
            if not selecao:
                messagebox.showwarning(t('msg_titulo_remover_peca'), t('msg_selecione_peca_tabela_principal'), parent=self)
                return
            if not messagebox.askyesno(t('msg_titulo_remover_peca'), t('msg_remover_peca_selecionada'), parent=self):
                return
            self.tabela.delete(selecao[0])
            self._limpar_edicao_item()
            self.atualizar_total()
        except Exception as e:
            logger.exception("Erro ao excluir peça/serviço da tabela principal da O.S.: %s", e)

    def marcar_item_reprovado(self):
        selecionado = self.tab.selection()
        if not selecionado:
            foco = self.tab.focus()
            if foco:
                selecionado = (foco,)
        if not selecionado:
            messagebox.showwarning(t('msg_titulo_reprovar_item'), t('msg_selecione_item_reprovar'), parent=self)
            return

        motivo = simpledialog.askstring(
            "Reprovar item",
            "Motivo da reprovação do item (opcional):",
            parent=self,
        )
        motivo_final = str(motivo or "REPROVADO PELO CLIENTE").strip().upper()

        for item_id in selecionado:
            valores = list(self.tab.item(item_id).get("values", []))
            if len(valores) < 4:
                continue
            status_atual = self._normalizar_status_item(valores[4] if len(valores) > 4 else "ATIVO")
            if status_atual != "REPROVADO":
                self._registrar_item_reprovado("REPROVAR", valores, motivo_final)
            self.tab.item(item_id, values=(valores[0], valores[1], valores[2], valores[3], "REPROVADO"))
            if item_id == self._item_em_edicao_id:
                self._limpar_edicao_item()

        self._reaplicar_zebra_tabela_itens()
        self.atualizar_total()
        try:
            self.salvar_documento(status="AGUARDANDO")
        except Exception:
            pass
        try:
            self._gerar_pdf_orcamento_reprovado_automatico(motivo=motivo_final)
        except Exception:
            logger.exception("Falha ao gerar PDF automático de orçamento reprovado.")
        messagebox.showinfo(t('msg_titulo_reprovar_item'), t('msg_item_reprovado_sucesso'), parent=self)

    def reativar_item_selecionado(self):
        selecionado = self.tab.selection()
        if not selecionado:
            foco = self.tab.focus()
            if foco:
                selecionado = (foco,)
        if not selecionado:
            messagebox.showwarning(t('msg_titulo_reativar_item'), t('msg_selecione_item_reativar'), parent=self)
            return

        alterou = False
        for item_id in selecionado:
            valores = list(self.tab.item(item_id).get("values", []))
            if len(valores) < 4:
                continue
            status_atual = self._normalizar_status_item(valores[4] if len(valores) > 4 else "ATIVO")
            if status_atual == "REPROVADO":
                self.tab.item(item_id, values=(valores[0], valores[1], valores[2], valores[3], "ATIVO"))
                alterou = True

        if not alterou:
            messagebox.showinfo(t('msg_titulo_reativar_item'), t('msg_itens_ja_ativos'), parent=self)
            return

        self._reaplicar_zebra_tabela_itens()
        self.atualizar_total()
        try:
            self.salvar_documento(status="AGUARDANDO")
        except Exception:
            pass
        messagebox.showinfo(t('msg_titulo_reativar_item'), t('msg_item_reativado_sucesso'), parent=self)

    def _consultar_produto_por_nome(self, nome_produto: str):
        nome = str(nome_produto or "").strip().upper()
        if not nome:
            return None
        try:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT id, estoque FROM produtos WHERE UPPER(nome)=? LIMIT 1",
                    (nome,),
                )
                return cursor.fetchone()
        except Exception:
            return None

    def _oferecer_whatsapp_sem_estoque(self, nome_produto: str):
        enviar = messagebox.askyesno(
            t('msg_titulo_produto_sem_estoque'),
            t('msg_produto_sem_estoque').format(produto=nome_produto),
            parent=self,
        )
        if not enviar:
            return

        arquivo_ref = self._buscar_vista_ja_baixada(nome_produto)
        texto = (
            "Olá! Solicitação de reposição de peça.\n"
            f"Produto: {nome_produto}\n"
            f"O.S.: {self.num_oc}\n"
            "Favor confirmar disponibilidade e prazo."
        )
        # Fornecedores são sempre Brasil → força +55
        numero = self._normalizar_telefone_fornecedor(self.numero_whatsapp_reposicao)
        link = f"https://wa.me/{numero}?text={quote(texto)}"

        try:
            webbrowser.open(link)
        except Exception:
            messagebox.showwarning(
                t('msg_titulo_whatsapp'),
                t('msg_whatsapp_nao_aberto'),
                parent=self,
            )
            return

        if arquivo_ref and os.path.exists(arquivo_ref):
            anexar = messagebox.askyesno(
                t('msg_titulo_anexar_arquivo'),
                t('msg_anexar_pdf_imagem'),
                parent=self,
            )
            if anexar:
                try:
                    os.startfile(os.path.dirname(arquivo_ref))
                except Exception:
                    pass

    # --- FUNÇÃO DE SOMAR TUDO ---
    def atualizar_total(self):
        try:
            self._salvar_equipamento_ativo()
            self._atualizar_lista_equipamentos_ui()
            total = self._total_os_atual()
            self.lbl_total.configure(text=f"TOTAL O.S.: {formatar_monetario(total)}")
            return total
        except Exception as e:
            logger.exception("Erro ao atualizar total: %s", e)
            return 0

    def _atualizar_resumo_recebimentos_form(self):
        """Atualiza no formulário o total recebido e o saldo real (somente leitura)."""
        lbl_recebido = getattr(self, "lbl_recebido_form", None)
        lbl_saldo = getattr(self, "lbl_saldo_form", None)
        if lbl_recebido is None or lbl_saldo is None:
            return
        try:
            total = float(self._total_os_atual() or 0.0)
            saldo = calcular_saldo_pendente_por_recebimentos(
                getattr(self, "num_oc", 0), total
            )
            recebido = max(0.0, total - saldo)
            lbl_recebido.configure(text=f"Recebido: {formatar_monetario(recebido)}")
            lbl_saldo.configure(text=f"Saldo: {formatar_monetario(saldo)}")
        except Exception:
            logger.exception("Falha ao atualizar resumo de recebimentos do formulário.")

    def _baixar_estoque_aprovacao(self):
        """Baixa estoque dos produtos conforme itens aprovados na O.S."""
        try:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                for item_id in self.tab.get_children():
                    val = self.tab.item(item_id).get('values', [])
                    if len(val) < 2:
                        continue
                    descricao = str(val[0]).strip().upper()
                    try:
                        qtd = int(float(str(val[1]).replace(",", ".")))
                    except Exception:
                        qtd = 0
                    if not descricao or qtd <= 0:
                        continue

                    cursor.execute(
                        "SELECT id, estoque FROM produtos WHERE UPPER(nome) = ? LIMIT 1",
                        (descricao,)
                    )
                    prod = cursor.fetchone()
                    if not prod:
                        continue

                    id_prod, estoque_atual = prod
                    estoque_atual = int(estoque_atual or 0)
                    novo_estoque = max(0, estoque_atual - qtd)
                    cursor.execute("UPDATE produtos SET estoque = ? WHERE id = ?", (novo_estoque, id_prod))

                conn.commit()
        except Exception:
            logger.exception("Erro ao baixar estoque após aprovação.")

    def _consultar_cliente(self, nome):
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT nome, telefone, rua, numero, bairro, cidade, estado FROM clientes WHERE UPPER(nome) = ? LIMIT 1",
                (nome,)
            )
            return cursor.fetchone()

    def _itens_para_emissao_fiscal(self):
        itens = []
        for equipamento in list(self.os_equipamentos or []):
            if not isinstance(equipamento, dict):
                continue
            for item in list(equipamento.get("itens") or []):
                if not isinstance(item, (list, tuple)) or len(item) < 4:
                    continue
                status_item = str(item[4] if len(item) > 4 else "ATIVO").strip().upper()
                if status_item == "REPROVADO":
                    continue

                descricao = str(item[0] or "").strip()
                try:
                    qtd = max(int(float(item[1] or 1)), 1)
                except Exception:
                    qtd = 1
                try:
                    unit = float(str(item[2] or 0).replace(",", "."))
                except Exception:
                    unit = 0.0
                try:
                    total = float(str(item[3] or (qtd * unit)).replace(",", "."))
                except Exception:
                    total = float(qtd * unit)

                itens.append(
                    {
                        "produto_id": 0,
                        "nome_produto": descricao,
                        "quantidade": qtd,
                        "preco_unitario": unit,
                        "total_item": total,
                    }
                )
        return itens

    def _cliente_para_emissao_fiscal(self):
        nome = str(self.txt_cliente.get() or "").strip().upper()
        telefone = str(self.txt_fone.get() or "").strip()
        cliente = obter_cliente_por_nome_telefone(nome, telefone) if nome else None
        if cliente:
            return cliente
        return {
            "nome": nome,
            "cpf_cnpj": "",
            "cep": "",
            "rua": "",
            "numero": "",
            "cidade": "",
            "estado": "",
        }

    def _construir_operacao_central_os(self) -> dict:
        """Constrói o dicionário operacao_origem para a Central Única a partir dos dados da OS."""
        # Itens
        itens_raw = self._itens_para_emissao_fiscal()
        itens = []
        for item in itens_raw:
            itens.append({
                "descricao": str(item.get("nome_produto") or "Serviço"),
                "quantidade": float(item.get("quantidade") or 1),
                "unidade": "UN",
                "valor_unitario": float(item.get("preco_unitario") or 0),
                "tipo": "servico",
            })

        # Cliente
        cliente = self._cliente_para_emissao_fiscal()

        # Estabelecimento ativo
        venda_temp = {"sale_id": int(self.num_oc or 0)}
        estab = _obter_estabelecimento_ativo_para_venda(venda_temp)
        estab_id = estab.get("id", 1)

        return {
            "origem_tipo": "OS",
            "origem_id": int(self.num_oc or 0),
            "estabelecimento_id": estab_id,
            "modalidade_fiscal": "nfse",
            "cliente": cliente,
            "itens": itens,
            "payment_method": str(self.var_pagamento.get() or "A DEFINIR"),
        }

    def emitir_nota_fiscal(self):
        # Verificar modalidade de emissão configurada
        modalidade_emissao = obter_modalidade_emissao()
        
        if modalidade_emissao == "portais":
            # SEM CERTIFICADO DIGITAL - abre o portal oficial no navegador padrão do SO
            abrir_portal_oficial(
                "https://www.nfse.gov.br/EmissorNacional",
                "Emissão NFS-e - Portal Oficial",
                "• Acesse com seu gov.br (nível prata ou ouro)\n"
                "• Preencha os dados da prestação de serviço\n"
                "• Transmita diretamente para a Prefeitura\n\n"
                "Esta modalidade não utiliza ACBr nem a Central de Notas Fiscais.\n"
                "A disponibilidade do acesso web depende da habilitação do seu CNPJ junto à Prefeitura.",
            )
            return
        
        # COM CERTIFICADO DIGITAL - Verificar licença antes de usar ACBr/Central
        try:
            from core.logistica.acesso import exigir_licenca_fiscal, LicencaFiscalInativa
            exigir_licenca_fiscal()
        except LicencaFiscalInativa as exc:
            from tkinter import messagebox
            messagebox.showwarning("RECURSO BLOQUEADO", str(exc), parent=self)
            return
        except Exception as e:
            from tkinter import messagebox
            messagebox.showerror("Erro de Licença", f"Erro ao verificar licença: {e}", parent=self)
            return
        
        # Construir dados da operação para a Central Única
        operacao = self._construir_operacao_central_os()

        # Abrir Central Única com os dados da operação
        # A Central fará a validação e mostrará pendências na área de preparação
        central = abrir_central_notas_fiscais(self, getattr(self, 'usuario', ''), getattr(self, 'role', 'ADMIN'), operacao)
        if central:
            central.focus_force()

    def consultar_nota_fiscal(self):
        referencia = str(int(self.num_oc or 0))
        retorno = consultar_nota_fiscal(referencia)
        if bool(retorno.get("ok")):
            messagebox.showinfo(t('msg_titulo_os'), t('msg_consulta_nota_sucesso').format(referencia=referencia), parent=self)
        else:
            corpo = str(retorno.get("mensagem") or retorno.get("motivo") or t('msg_falha_consulta_fiscal'))
            messagebox.showwarning(t('msg_titulo_os'), corpo, parent=self)

    def imprimir_danfe_fiscal(self):
        itens = self._itens_para_emissao_fiscal()
        cliente = self._cliente_para_emissao_fiscal()
        faltantes = validar_pre_emissao_nota(
            cliente=cliente,
            itens=itens,
            tipo_documento="nfse",
        )
        if faltantes:
            mensagem = formatar_mensagem_bloqueio_emissao(faltantes, tipo_documento="nfse")
            messagebox.showwarning(t('msg_titulo_os'), mensagem, parent=self)
            return

        venda = {
            "sale_id": int(self.num_oc or 0),
            "date": datetime.now().strftime("%d/%m/%Y %H:%M"),
            "total": float(self.atualizar_total() or 0.0),
            "payment_method": str(self.var_pagamento.get() or "A DEFINIR"),
            "items": itens,
            "fiscal_tipo": "nfse",
        }
        retorno = imprimir_danfe_fiscal(venda)
        if bool(retorno.get("ok")):
            caminho = str(retorno.get("arquivo") or "")
            messagebox.showinfo(t('msg_titulo_os'), t('msg_danfe_gerado_sucesso').format(caminho=caminho), parent=self)
            if caminho and hasattr(os, "startfile"):
                try:
                    os.startfile(caminho, "print")  # type: ignore[attr-defined]
                except Exception:
                    try:
                        os.startfile(caminho)  # type: ignore[attr-defined]
                    except Exception:
                        pass
        else:
            corpo = str(retorno.get("mensagem") or retorno.get("motivo") or t('msg_falha_gerar_danfe'))
            messagebox.showwarning(t('msg_titulo_os'), corpo, parent=self)

    def _preencher_cliente(self, dados_cliente):
        nome, telefone, rua, numero, bairro, cidade, estado = dados_cliente
        self._cliente_os_registro = {
            "nome": str(nome or ""),
            "telefone": str(telefone or ""),
            "rua": str(rua or ""),
            "numero": str(numero or ""),
            "bairro": str(bairro or ""),
            "cidade": str(cidade or ""),
            "estado": str(estado or ""),
        }
        self._cliente_os_id = None
        try:
            cli = obter_cliente_por_nome_telefone(
                str(nome or "").strip().upper(),
                str(telefone or "").strip(),
            )
            if cli:
                self._cliente_os_registro = dict(cli)
                self._cliente_os_id = _id_cliente_do_retorno(cli)
        except Exception:
            pass
        self.txt_cliente.delete(0, 'end')
        self.txt_cliente.insert(0, str(nome or ""))
        self.txt_fone.delete(0, 'end')
        self.txt_fone.insert(0, str(telefone or ""))
        end = f"{rua or ''}, {numero or ''} - {bairro or ''} - {cidade or ''}/{estado or ''}".upper()
        self.txt_end_cliente.delete(0, 'end')
        self.txt_end_cliente.insert(0, end)

    def _reaplicar_placeholders_orcamento(self):
        # Reforça placeholders após limpar campos para evitar perda visual na UI.
        mapeamento = [
            ("ent_desc", "Desconto (R$)"),
            ("ent_frete", "Frete (R$)"),
            ("ent_opcional", "Opcional (R$)"),
            ("txt_serv", "Descrição da Peça/Serviço"),
        ]
        for nome_attr, placeholder in mapeamento:
            campo = getattr(self, nome_attr, None)
            if campo is None:
                continue
            try:
                campo.configure(placeholder_text=placeholder)
            except Exception:
                pass

    def limpar_formulario_orcamento(self):
        self._cliente_os_id = None
        self._cliente_os_registro = {}
        self.txt_cliente.delete(0, 'end')
        self.txt_fone.delete(0, 'end')
        self.txt_end_cliente.delete(0, 'end')
        self.os_equipamentos = []
        self.indice_equipamento_ativo = None
        self._limpar_formulario_item_ativo()
        self._atualizar_lista_equipamentos_ui()
        # O triângulo só some ao limpar o formulário ou mudar o modelo
        self._alerta_preventivo_msg = ""
        self._atualizar_alerta_preventivo_ui("")
        self._reaplicar_placeholders_orcamento()
        self.atualizar_total()

    def _restaurar_formulario_pos_salvamento(self):
        self.limpar_formulario_orcamento()
        self.num_oc = self.carregar_proximo_numero()
        self._orcamento_em_edicao = False
        self._atualizar_rotulo_botao_salvar()
        self.atualizar_identificacao_documento("NOVO")

    def _atualizar_rotulo_botao_salvar(self):
        if not hasattr(self, 'btn_salvar_os'):
            return
        if self._orcamento_em_edicao:
            self.btn_salvar_os.configure(text=t("ui_salvar_atualizar"))
        else:
            self.btn_salvar_os.configure(text=t("ui_salvar_entrada"))

    def _alternar_estado_botao_salvar(self, salvando):
        self._salvando_documento = bool(salvando)
        if hasattr(self, 'btn_salvar_os'):
            self.btn_salvar_os.configure(
                state="disabled" if salvando else "normal",
                text=t("ui_salvando_entrada") if salvando else ("💾 SALVAR / ATUALIZAR" if self._orcamento_em_edicao else "💾 SALVAR ENTRADA"),
            )

    def _auditar_salvar_entrada(self, etapa, **dados):
        try:
            base_dir = os.path.dirname(os.path.abspath(__file__))
            logs_dir = os.path.join(base_dir, "logs")
            os.makedirs(logs_dir, exist_ok=True)
            caminho_log = os.path.join(logs_dir, "salvar_entrada_auditoria.log")
            payload = {
                "timestamp": datetime.now().isoformat(timespec="seconds"),
                "etapa": str(etapa or "").strip(),
                "os_id": int(getattr(self, "num_oc", 0) or 0),
                "cliente": self.txt_cliente.get().strip().upper() if hasattr(self, "txt_cliente") else "",
                "telefone": self._normalizar_telefone_whatsapp(self.txt_fone.get()) if hasattr(self, "txt_fone") else "",
            }
            payload.update(dados or {})
            with open(caminho_log, "a", encoding="utf-8") as f:
                f.write(json.dumps(payload, ensure_ascii=False) + "\n")
        except Exception:
            logger.exception("Falha ao registrar auditoria de Salvar Entrada.")

    def _entrada_tem_equipamento(self):
        try:
            self._salvar_equipamento_ativo()
        except Exception:
            pass

        for eq in self.os_equipamentos or []:
            if str(eq.get("equipamento", "")).strip() or str(eq.get("defeito", "")).strip():
                return True

        equipamento_digitado = self.txt_equip.get().strip() if hasattr(self, "txt_equip") else ""
        defeito_digitado = self.txt_defeito.get().strip() if hasattr(self, "txt_defeito") else ""
        return bool(equipamento_digitado or defeito_digitado)

    def _alternar_estado_botao_recibo(self, gerando):
        self._gerando_recibo = bool(gerando)
        if hasattr(self, 'btn_recibo'):
            self.btn_recibo.configure(
                state="disabled" if gerando else "normal",
                text=t("ui_gerando_recibo") if gerando else "🧾 RECIBO ENTRADA",
            )

    def _obter_diretorio_recibos(self, nome_cliente=""):
        base_dir = os.path.dirname(os.path.abspath(__file__))
        recibos_dir = os.path.join(base_dir, "Recibos")
        cliente_limpo = _sanitizar_nome_arquivo(nome_cliente or "CLIENTE")
        recibos_dir = os.path.join(recibos_dir, cliente_limpo)
        os.makedirs(recibos_dir, exist_ok=True)
        return recibos_dir

    def _obter_diretorio_orcamentos_reprovados(self, nome_cliente=""):
        base_dir = os.path.dirname(os.path.abspath(__file__))
        raiz = os.path.join(base_dir, "Orcamentos_Reprovados")
        cliente_limpo = _sanitizar_nome_arquivo(nome_cliente or "CLIENTE")
        pasta = os.path.join(raiz, cliente_limpo)
        os.makedirs(pasta, exist_ok=True)
        return pasta

    def _abrir_whatsapp_envio_pdf(self, caminho_pdf, mensagem_base=""):
        telefone = self._normalizar_telefone_whatsapp(self.txt_fone.get())
        nome_pdf = os.path.basename(caminho_pdf)
        texto_msg = (
            f"{mensagem_base}\n"
            f"Arquivo: {nome_pdf}\n"
            f"Caminho: {caminho_pdf}"
        ).strip()
        link = f"https://wa.me/{telefone}?text={quote(texto_msg)}" if telefone else f"https://wa.me/?text={quote(texto_msg)}"
        webbrowser.open(link)

    def _gerar_pdf_orcamento_reprovado_automatico(self, motivo=""):
        cliente = self.txt_cliente.get().strip().upper() or "CLIENTE"
        pasta = self._obter_diretorio_orcamentos_reprovados(cliente)
        data_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
        nome_cliente = _sanitizar_nome_arquivo(cliente)
        caminho_pdf = os.path.join(pasta, f"Orcamento_Reprovado_OS_{int(self.num_oc):05d}_{nome_cliente}_{data_tag}.pdf")

        self.gerar_pdf_fiel(caminho_pdf, tipo_documento="ORÇAMENTO REPROVADO")
        try:
            enviar_arquivo_para_drive_usuario(caminho_pdf, pasta_remota="Oficina de Pesca - PDFs")
        except Exception:
            pass

        msg = (
            f"Olá, {cliente}!\n"
            f"Registramos sua decisão para a O.S. {self.num_oc} como ORÇAMENTO REPROVADO."
        )
        if str(motivo or "").strip():
            msg += f"\nMotivo informado: {str(motivo).strip()}"

        if messagebox.askyesno(
            t('msg_titulo_orcamento_reprovado'),
            t('msg_pdf_gerado_whatsapp_caminho').format(caminho=caminho_pdf),
            parent=self,
        ):
            try:
                self._abrir_whatsapp_envio_pdf(caminho_pdf, msg)
            except Exception:
                messagebox.showwarning(t('msg_titulo_whatsapp'), t('msg_whatsapp_nao_aberto'), parent=self)

        return caminho_pdf

    def _montar_snapshot_recibo_entrada(self, dados_salvos):
        dados_base = dados_salvos or {}
        telefone_formatado = self._normalizar_telefone_whatsapp(
            dados_base.get("telefone_cliente_whatsapp") or self.txt_fone.get()
        )
        equipamento = str(dados_base.get("equipamento", "") or "").strip().upper()
        defeito = str(dados_base.get("defeito", "") or "").strip().upper()
        resumo = str(
            dados_base.get("resumo_equipamento_defeito")
            or self._montar_resumo_equipamento_defeito(equipamento, defeito)
        ).strip().upper()
        return {
            "os_id": int(self.num_oc),
            "cliente": str(dados_base.get("cliente", "") or self.txt_cliente.get().strip().upper()),
            "telefone": telefone_formatado,
            "equipamento": equipamento,
            "defeito": defeito,
            "resumo": resumo,
            "data": datetime.now().strftime("%d/%m/%Y %H:%M"),
        }

    def _gerar_pdf_recibo_entrada(self, caminho_pdf, recibo):
        c = canvas.Canvas(caminho_pdf, pagesize=A4)
        largura, altura = A4

        c.setTitle(f"Recibo_Entrada_OS_{recibo['os_id']}")
        c.setFont("Helvetica-Bold", 18)
        c.drawString(50, altura - 70, "RECIBO DE ENTRADA")

        c.setFont("Helvetica", 11)
        y = altura - 110
        linhas = [
            f"Numero da O.S.: {recibo['os_id']}",
            f"Cliente: {recibo['cliente'] or '-'}",
            f"Telefone/WhatsApp: {recibo['telefone'] or '-'}",
            f"Equipamento: {recibo['equipamento'] or '-'}",
            f"Defeito: {recibo['defeito'] or '-'}",
            f"Resumo: {recibo['resumo'] or '-'}",
            f"Gerado em: {recibo['data']}",
        ]
        for linha in linhas:
            partes = _quebrar_linha(c, linha, largura - 100, "Helvetica", 11)
            for parte in partes:
                c.drawString(50, y, parte)
                y -= 20

        y -= 10
        c.setFont("Helvetica-Oblique", 10)
        c.drawString(50, y, "Documento simples para confirmacao de entrada e envio via WhatsApp.")
        c.save()

    def _abrir_whatsapp_recibo_entrada(self, caminho_pdf, recibo):
        mensagem = (
            f"Olá, {recibo['cliente'] or 'cliente'}!\n\n"
            f"Seu recibo de entrada da O.S. {recibo['os_id']} foi gerado.\n"
            f"Resumo: {recibo['resumo'] or '-'}\n"
            f"Arquivo: {os.path.basename(caminho_pdf)}\n"
            f"Caminho: {caminho_pdf}\n\n"
            "O WhatsApp foi aberto para facilitar o envio do recibo."
        )
        telefone = recibo.get("telefone", "")
        texto = quote(mensagem)
        link = f"https://wa.me/{telefone}?text={texto}" if telefone else f"https://wa.me/?text={texto}"
        # Modo teste síncrono: execução direta sem thread.
        webbrowser.open(link)

    def gerar_recibo_entrada(self):
        cliente = self.txt_cliente.get().strip().upper()
        telefone = self.txt_fone.get().strip()
        if not cliente or not telefone:
            messagebox.showwarning(t('msg_titulo_recibo'), t('msg_informe_nome_telefone_recibo'), parent=self)
            return
        if self._gerando_recibo or self._salvando_documento:
            return

        self._alternar_estado_botao_recibo(True)
        try:
            dados_salvos = self.salvar_documento(status="AGUARDANDO")
            if not dados_salvos:
                self._alternar_estado_botao_recibo(False)
                return

            recibo = self._montar_snapshot_recibo_entrada(dados_salvos)
            nome_cliente = _sanitizar_nome_arquivo(recibo["cliente"] or "CLIENTE")
            caminho_pdf = os.path.join(
                self._obter_diretorio_recibos(recibo["cliente"]),
                f"Recibo_Entrada_OS_{recibo['os_id']}_{nome_cliente}.pdf",
            )

            def worker():
                try:
                    self._gerar_pdf_recibo_entrada(caminho_pdf, recibo)
                    logger.info("Recibo de entrada da O.S. %s gerado em %s.", recibo["os_id"], caminho_pdf)
                    if self.winfo_exists():
                        self.after(0, lambda: self._finalizar_recibo_entrada(caminho_pdf, recibo))
                except Exception as exc:
                    logger.exception("Falha ao gerar recibo de entrada da O.S. %s.", recibo["os_id"])
                    if self.winfo_exists():
                        self.after(0, lambda err=exc: self._falhar_recibo_entrada(err))

            # Modo teste síncrono: execução direta sem thread.
            worker()
        except Exception as e:
            self._alternar_estado_botao_recibo(False)
            messagebox.showerror(t('msg_titulo_recibo'), t('msg_erro_iniciar_recibo').format(erro=e), parent=self)

    def _finalizar_recibo_entrada(self, caminho_pdf, recibo):
        self._alternar_estado_botao_recibo(False)
        if messagebox.askyesno(
            t('msg_titulo_recibo'),
            t('msg_recibo_gerado_whatsapp'),
            parent=self,
        ):
            self._abrir_whatsapp_recibo_entrada(caminho_pdf, recibo)
        messagebox.showinfo(
            t('msg_titulo_recibo'),
            t('msg_recibo_gerado_caminho').format(caminho=caminho_pdf),
            parent=self,
        )

    def _falhar_recibo_entrada(self, erro):
        self._alternar_estado_botao_recibo(False)
        messagebox.showerror(t('msg_titulo_recibo'), t('msg_erro_gerar_recibo').format(erro=erro), parent=self)

    def preencher_cliente_da_consulta(self, cliente):
        if not isinstance(cliente, dict):
            return
        self._cliente_os_registro = dict(cliente)
        self._cliente_os_id = _id_cliente_do_retorno(cliente)
        self.txt_cliente.delete(0, 'end')
        self.txt_fone.delete(0, 'end')
        self.txt_end_cliente.delete(0, 'end')
        self._reaplicar_placeholders_orcamento()
        self.txt_cliente.insert(0, _nome_cliente_do_retorno(cliente))
        self.txt_fone.insert(0, str(cliente.get("whatsapp") or cliente.get("telefone") or ""))
        endereco = str(cliente.get("endereco") or "").strip()
        if not endereco and cliente.get("rua"):
            endereco = (
                f"{cliente.get('rua') or ''}, {cliente.get('numero') or ''} - "
                f"{cliente.get('bairro') or ''} - {cliente.get('cidade') or ''}/{cliente.get('estado') or ''}"
            )
        self.txt_end_cliente.insert(0, endereco.upper())
        self.txt_equip.focus_set()

    def _abrir_cadastro_cliente(self, nome):
        from clientes import FrmClientes

        def apos_salvar(retorno):
            nome_salvo = _nome_cliente_do_retorno(retorno)
            if isinstance(retorno, dict):
                self._cliente_os_registro = dict(retorno)
                self._cliente_os_id = _id_cliente_do_retorno(retorno)
            self.txt_cliente.delete(0, 'end')
            self.txt_cliente.insert(0, nome_salvo)
            self.buscar_cliente(abrir_cadastro=False)
            if getattr(self, "_cliente_os_id", None) is None and nome_salvo:
                try:
                    cli = obter_cliente_por_nome_telefone(
                        nome_salvo.strip().upper(),
                        self.txt_fone.get().strip(),
                    )
                    if cli:
                        self._cliente_os_registro = dict(cli)
                        self._cliente_os_id = _id_cliente_do_retorno(cli)
                except Exception:
                    pass

        janela = FrmClientes(self, nome_inicial=nome, ao_salvar=apos_salvar)
        janela.focus_force()

    def abrir_consulta_clientes(self):
        try:
            from clientes import JanelaListaClientes
            janela = JanelaListaClientes(self, on_cliente_escolhido=self.preencher_cliente_da_consulta)
            janela.focus_force()
        except Exception as e:
            messagebox.showerror(t('msg_titulo_clientes'), t('msg_erro_abrir_consulta_clientes').format(erro=e), parent=self)

    def buscar_cliente(self, event=None, abrir_cadastro=True):
        nome = self.txt_cliente.get().strip().upper()
        if not nome or self._cliente_em_validacao:
            return
        try:
            self._cliente_em_validacao = True
            res = self._consultar_cliente(nome)
            if res:
                self._preencher_cliente(res)
            else:
                self.txt_fone.delete(0, 'end')
                self.txt_end_cliente.delete(0, 'end')
                if abrir_cadastro and messagebox.askyesno(t('msg_titulo_cliente_nao_cadastrado'), t('msg_cliente_nao_cadastrado_perguntar').format(nome=nome), parent=self):
                    self._abrir_cadastro_cliente(nome)
        except Exception as e:
            messagebox.showerror(t('msg_titulo_erro'), t('msg_erro_generico').format(erro=e), parent=self)
        finally:
            self._cliente_em_validacao = False

    def _ocultar_tooltip_alerta_preventivo(self, _event=None):
        if self._alerta_preventivo_tooltip is not None:
            try:
                self._alerta_preventivo_tooltip.destroy()
            except Exception:
                pass
            self._alerta_preventivo_tooltip = None

    def _mostrar_tooltip_alerta_preventivo(self, _event=None):
        if not self._vigilancia_habilitada:
            return
        if not self._alerta_preventivo_msg or str(self.lbl_alerta_preventivo.cget("text") or "").strip() != "⚠":
            return

        self._ocultar_tooltip_alerta_preventivo()
        try:
            tip = ctk.CTkToplevel(self)
            tip.overrideredirect(True)
            tip.configure(fg_color="#111821")

            texto = (
                "Observação: "
                f"{self._alerta_preventivo_msg} "
                "Recomenda-se verificação preventiva."
            )
            lbl = ctk.CTkLabel(
                tip,
                text=texto,
                justify="left",
                wraplength=360,
                text_color="#f8f9fa",
                fg_color="#111821",
                corner_radius=8,
                font=("Arial", 11),
                padx=10,
                pady=8,
            )
            lbl.pack()

            x = self.lbl_alerta_preventivo.winfo_rootx() + 16
            y = self.lbl_alerta_preventivo.winfo_rooty() + 28
            tip.geometry(f"+{x}+{y}")
            self._alerta_preventivo_tooltip = tip
            self.after(5000, self._ocultar_tooltip_alerta_preventivo)
        except Exception:
            self._ocultar_tooltip_alerta_preventivo()

    def _atualizar_alerta_preventivo_ui(self, mensagem: str):
        # Independente de pop-ups, o alerta só some se limpar ou mudar o modelo
        if not self._vigilancia_habilitada:
            self._alerta_preventivo_msg = ""
            self._ocultar_tooltip_alerta_preventivo()
            self.lbl_alerta_preventivo.configure(text="")
            return
        self._alerta_preventivo_msg = str(mensagem or "").strip()
        if self._alerta_preventivo_msg:
            self.lbl_alerta_preventivo.configure(text="⚠")
        else:
            self.lbl_alerta_preventivo.configure(text="")
            self._ocultar_tooltip_alerta_preventivo()

    # --- CORREÇÃO: assinatura correta para evitar TypeError ---

    def _agendar_vigilancia_preventiva(self, _event=None):
        if not self._vigilancia_habilitada:
            return
        try:
            if self._vigilancia_after_id is not None:
                self.after_cancel(self._vigilancia_after_id)
        except Exception:
            pass

        if self.winfo_exists(): #
            self._vigilancia_after_id = self.after(700, self._iniciar_vigilancia_preventiva)

    def _iniciar_vigilancia_preventiva(self, event=None):
        if not self._vigilancia_habilitada:
            return
        equipamento = self.txt_equip.get().strip().upper()
        if len(equipamento) < 4:
            self._atualizar_alerta_preventivo_ui("")
            return

        self._vigilancia_token += 1
        token = self._vigilancia_token

        if equipamento in self._cache_vigilancia_modelo:
            self._atualizar_alerta_preventivo_ui(self._cache_vigilancia_modelo.get(equipamento, ""))
            return

        def worker():
            msg = ""
            try:
                fabricante, modelo = self._extrair_fabricante_modelo(equipamento)
                msg = self._buscar_alerta_preventivo_modelo(fabricante, modelo)
            except Exception as e:
                logger.info("Vigilância técnica: falha na busca preventiva: %s", e)

            def aplicar():
                if token != self._vigilancia_token:
                    return
                if self.winfo_exists():
                    self._cache_vigilancia_modelo[equipamento] = msg #
                    self._atualizar_alerta_preventivo_ui(msg)

            if self.winfo_exists():
                self.after(0, aplicar)

        # Modo teste síncrono: execução direta sem thread.
        worker()

    def _detectar_peca_com_desgaste(self, texto: str) -> str:
        base = str(texto or "").lower()
        mapa = [
            (("anti reverse", "anti-reverse", "one way", "one-way"), "ANTI-REVERSO"),
            (("drag", "drag washer", "friction washer"), "SISTEMA DE DRAG"),
            (("bearing", "bearings", "rolamento", "rolamentos"), "ROLAMENTO"),
            (("worm shaft", "sem-fim", "sem fim"), "EIXO SEM-FIM"),
            (("pinion", "pinhao", "engrenagem"), "PINHÃO/ENGRENAGEM"),
            (("line roller", "bail roller", "rolete"), "ROLETE DE LINHA"),
            (("handle", "manivela"), "MANIVELA"),
            (("spool", "carretel"), "CARRETEL"),
            (("level wind", "pawl"), "GUIA DE LINHA"),
        ]
        for termos, nome_peca in mapa:
            if any(t in base for t in termos):
                return nome_peca
        return "COMPONENTES INTERNOS"

    def _sintetizar_alerta_desgaste_com_ia(self, fabricante: str, modelo: str, texto_fonte: str) -> str:
        prompt = (
            "Você é um assistente técnico de manutenção. "
            f"Analise o texto abaixo sobre {fabricante} {modelo} e identifique apenas UMA peça com indício de desgaste prematuro. "
            "Responda estritamente no formato: PECA=<nome da peça>.\n\n"
            f"TEXTO: {texto_fonte[:4000]}"
        )
        resp = self._chamar_google_ai_texto(prompt, timeout=14)
        m = re.search(r"PECA\s*=\s*([^\n\r]+)", str(resp or ""), flags=re.IGNORECASE)
        if m:
            peca = re.sub(r"\s+", " ", m.group(1)).strip().upper()
            if peca:
                return peca
        return ""

    def _buscar_alerta_preventivo_modelo(self, fabricante: str, modelo: str) -> str:
        if not fabricante or not modelo:
            return ""

        alvo = f"{fabricante} {modelo}".strip()
        consultas = [
            f'"{alvo}" "common issues"',
            f'"{alvo}" "premature wear"',
            f'"{alvo}" "desgaste prematuro"',
            f'site:tackletour.com "{alvo}"',
            f'"{alvo}" recall',
        ]

        palavras_risco = (
            "common issue",
            "common issues",
            "premature wear",
            "known issue",
            "failure",
            "worn out",
            "desgaste prematuro",
            "desgaste",
            "falha recorrente",
            "recall",
        )

        links = []
        vistos = set()

        for consulta in consultas:
            try:
                url = f"https://duckduckgo.com/html/?q={quote_plus(consulta)}"
                req = Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urlopen(req, timeout=8) as resp:
                    html = resp.read().decode("utf-8", errors="ignore")
                trecho = re.sub(r"<[^>]+>", " ", html)
                trecho = re.sub(r"\s+", " ", trecho).lower()
                if any(p in trecho for p in palavras_risco):
                    peca = self._sintetizar_alerta_desgaste_com_ia(fabricante, modelo, trecho) or self._detectar_peca_com_desgaste(trecho)
                    return f"Este modelo possui histórico de desgaste prematuro em {peca}."

                for l in self._extrair_links_html(html, url):
                    n = self._normalizar_link_resultado(l)
                    if n and n not in vistos:
                        vistos.add(n)
                        links.append(n)
            except Exception:
                continue

        for link in links[:5]:
            try:
                req = Request(link, headers={"User-Agent": "Mozilla/5.0"})
                with urlopen(req, timeout=8) as resp:
                    bruto = resp.read().decode("utf-8", errors="ignore")
                texto = re.sub(r"<[^>]+>", " ", bruto)
                texto = re.sub(r"\s+", " ", texto).lower()
                if modelo.lower() not in texto and fabricante.lower() not in texto:
                    continue
                if any(p in texto for p in palavras_risco):
                    peca = self._sintetizar_alerta_desgaste_com_ia(fabricante, modelo, texto) or self._detectar_peca_com_desgaste(texto)
                    return f"Este modelo possui histórico de desgaste prematuro em {peca}."
            except Exception:
                continue

        return ""

    def _extrair_links_html(self, html: str, base_url: str) -> list[str]:
        links = []
        padrao = re.compile(r'(?:href|src)=["\']([^"\']+)["\']', re.IGNORECASE)
        for raw in padrao.findall(html or ""):
            link = (raw or "").strip()
            if not link:
                continue
            if link.startswith("//"):
                link = "https:" + link
            elif link.startswith("/"):
                link = urljoin(base_url, link)
            if not link.lower().startswith(("http://", "https://")):
                continue
            links.append(link)
        return links

    def _normalizar_link_resultado(self, link: str) -> str:
        link = (link or "").strip()
        if not link:
            return ""
        parsed = urlparse(link)
        if "duckduckgo.com" in parsed.netloc.lower() and parsed.path.startswith("/l/"):
            uddg = parse_qs(parsed.query).get("uddg", [""])[0]
            if uddg:
                return unquote(uddg)
        if parsed.netloc.lower().endswith("bing.com") and parsed.path.startswith("/ck/"):
            codificado = parse_qs(parsed.query).get("u", [""])[0]
            if codificado.startswith("a1"):
                try:
                    bruto = codificado[2:]
                    return base64.urlsafe_b64decode(bruto + "=" * (-len(bruto) % 4)).decode("utf-8")
                except Exception:
                    return ""
            return ""
        if parsed.netloc.lower().endswith(("bing.com", "duckduckgo.com", "google.com")):
            return ""
        return link

    def _pasta_download_vistas(self) -> str:
        pasta = os.path.join(os.path.dirname(CAMINHO_BANCO), "downloads_vistas")
        os.makedirs(pasta, exist_ok=True)
        return pasta

    def _buscar_vista_ja_baixada(self, equipamento: str) -> str:
        chave = re.sub(r"[^a-z0-9]+", "_", str(equipamento or "").lower()).strip("_")
        if not chave:
            return ""
        pasta = self._pasta_download_vistas()
        candidatos = []
        for nome in os.listdir(pasta):
            nome_low = nome.lower()
            if chave in re.sub(r"[^a-z0-9]+", "_", nome_low):
                caminho = os.path.join(pasta, nome)
                if os.path.isfile(caminho):
                    candidatos.append(caminho)
        if not candidatos:
            return ""
        candidatos.sort(key=lambda p: os.path.getmtime(p), reverse=True)
        return candidatos[0]

    def _ler_cfg_diagrama(self) -> configparser.ConfigParser:
        cfg = configparser.ConfigParser()
        try:
            cfg_path = os.path.join(os.path.dirname(CAMINHO_BANCO), "config.cfg")
            if os.path.exists(cfg_path):
                cfg.read(cfg_path, encoding="utf-8")
        except Exception:
            pass
        return cfg

    def _obter_google_ai_key(self) -> str:
        return str(obter_google_ai_key_mestre() or "").strip()

    def _obter_cfg_diagrama(self, chave: str, fallback: str = "") -> str:
        if chave == "gemini_api_key":
            key_env = self._obter_google_ai_key()
            if key_env:
                return key_env
        cfg = self._ler_cfg_diagrama()
        return str(cfg.get("ia_diagramas", chave, fallback=fallback)).strip()

    def _chamar_google_ai_texto(self, prompt: str, timeout: int = 18) -> str:
        api_key = self._obter_google_ai_key()
        if not api_key:
            return ""
        model_name = self._obter_cfg_diagrama("gemini_model", "gemini-1.5-flash")
        try:
            payload = {
                "contents": [
                    {
                        "parts": [
                            {"text": str(prompt or "").strip()}
                        ]
                    }
                ]
            }
            endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}"
            req = urllib.request.Request(
                endpoint,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))

            for cand in data.get("candidates", []):
                parts = cand.get("content", {}).get("parts", [])
                for p in parts:
                    txt = str(p.get("text") or "").strip()
                    if txt:
                        return txt
        except Exception:
            logger.info("Google AI: chamada de texto falhou.")
        return ""

    def _variantes_modelo(self, modelo: str) -> list[str]:
        """Grafias equivalentes do modelo (2/II, com e sem espaço) para consultas de busca."""
        base = self._normalizar_termo_tecnico(modelo, separar_alfanumerico=True).split()
        if not base:
            return []
        romanos = {"1": "I", "2": "II", "3": "III", "4": "IV", "5": "V", "6": "VI", "7": "VII", "8": "VIII", "9": "IX", "10": "X"}
        variantes = []
        if base[-1] in romanos:
            variantes.append(" ".join(base[:-1] + [romanos[base[-1]]]).upper())
        if len(base) >= 2 and base[-1].isdigit():
            variantes.append("".join(base).upper())
        arabicos = {valor: chave for chave, valor in romanos.items()}
        if base[-1].upper() in arabicos and len(base) >= 2:
            numero = arabicos[base[-1].upper()]
            variantes.append(" ".join(base[:-1] + [numero]).upper())
            variantes.append("".join(base[:-1] + [numero]).upper())
        original = " ".join(str(modelo or "").upper().split())
        return [valor for valor in dict.fromkeys(variantes) if valor and valor != original][:3]

    def _normalizar_modelo_key(self, fabricante: str, modelo: str) -> str:
        base = self._normalizar_termo_tecnico(f"{fabricante} {modelo}")
        base = re.sub(r"\s+", " ", base)
        return re.sub(r"[^a-z0-9 ]+", "", base).strip()

    def _normalizar_termo_tecnico(self, texto: str, separar_alfanumerico: bool = False) -> str:
        return busca_vista_pdf.normalizar_termo_tecnico(texto, separar_alfanumerico)

    @rede_validacao.rede_tecnica
    def _buscar_pagina_tecnica(self, url: str, timeout: float = 6.0) -> tuple[str, str]:
        req = Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; FRSTechnicalSearch/1.0)"})
        with urlopen(req, timeout=timeout) as response:
            content_type = str(response.headers.get("Content-Type") or "").lower()
            content_length = int(response.headers.get("Content-Length") or 0)
            if content_length > 2_000_000:
                raise ValueError("Página excede o limite de leitura de 2 MB.")
            body = response.read(2_000_001)
            if len(body) > 2_000_000:
                raise ValueError("Página excede o limite de leitura de 2 MB.")
            charset_match = re.search(r"charset=([\w.-]+)", content_type)
            encoding = charset_match.group(1) if charset_match else "utf-8"
            return body.decode(encoding, errors="replace"), content_type

    def _extrair_pecas_pdf_texto(self, texto: str, pagina: int) -> list[dict]:
        return busca_vista_pdf.extrair_pecas_pdf_texto(texto, pagina)

    @rede_validacao.rede_tecnica
    def _baixar_e_extrair_pdf(
        self,
        url: str,
        fabricante: str,
        modelo: str,
        cancelamento=None,
        timeout: float = 8.0,
    ) -> dict:
        resultado = {
            "status": "error",
            "pages": 0,
            "text_pages": 0,
            "parts": [],
            "manufacturer": "",
            "model": "",
            "error": "",
        }
        corpo = bytearray()
        try:
            req = Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; FRSTechnicalSearch/1.0)"})
            with urlopen(req, timeout=timeout) as response:
                content_type = str(response.headers.get("Content-Type") or "").lower()
                length_text = str(response.headers.get("Content-Length") or "").strip()
                if length_text.isdigit() and int(length_text) > 25 * 1024 * 1024:
                    raise ValueError("PDF excede o limite de 25 MB.")
                if content_type and "pdf" not in content_type and not urlparse(response.geturl()).path.lower().endswith(".pdf"):
                    raise ValueError("A fonte não retornou um arquivo PDF.")
                while True:
                    if cancelamento is not None and cancelamento.is_set():
                        resultado["status"] = "cancelled"
                        return resultado
                    bloco = response.read(64 * 1024)
                    if not bloco:
                        break
                    corpo.extend(bloco)
                    if len(corpo) > 25 * 1024 * 1024:
                        raise ValueError("PDF excede o limite de 25 MB.")
            if cancelamento is not None and cancelamento.is_set():
                resultado["status"] = "cancelled"
                return resultado
        except Exception as exc:
            logger.info("Não foi possível baixar o PDF técnico %s: %s", url, exc)
            resultado.update(status="error", error=f"{type(exc).__name__}: {exc}")
            return resultado
        try:
            return busca_vista_pdf.analisar_em_processo(bytes(corpo), url, fabricante, modelo, cancelamento)
        except InterruptedError:
            resultado["status"] = "cancelled"
            return resultado
        except Exception as exc:
            logger.exception("Falha na análise isolada do PDF técnico %s.", url)
            resultado.update(status="error", error=f"{type(exc).__name__}: {exc}")
            return resultado

    def _analisar_pdf_bytes(self, corpo, url, fabricante, modelo, cancelamento=None, resultado=None) -> dict:
        """Extrai texto e peças de um PDF já baixado (usado pela busca e pelo visualizador)."""
        return busca_vista_pdf.analisar_pdf_bytes(corpo, url, fabricante, modelo, cancelamento, resultado)

    def _extrair_pecas_pagina_tecnica(self, html_bruto: str) -> list[dict]:
        pecas = []
        vistos = set()
        for linha in re.findall(r"<tr\b[^>]*>(.*?)</tr>", html_bruto or "", re.I | re.S):
            celulas = re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", linha, re.I | re.S)
            valores = [
                re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", celula))).strip()
                for celula in celulas
            ]
            valores = [valor for valor in valores if valor]
            if len(valores) < 2:
                continue
            texto = " | ".join(valores)
            posicao = ""
            if len(valores) >= 3 and re.fullmatch(r"\d{1,3}", valores[0]) and re.search(r"\d", valores[1]):
                posicao, codigo = valores[0], valores[1]
                descricao = " | ".join(valores[2:])
            else:
                codigo = valores[0]
                descricao = " | ".join(valores[1:])
            if not re.search(r"\d", codigo) or len(codigo) > 40 or _peca_parece_dado_pessoal(codigo, descricao):
                continue
            chave = texto.casefold()
            if chave in vistos:
                continue
            vistos.add(chave)
            pecas.append({
                "codigo": codigo,
                "descricao": descricao,
                "posicao": posicao,
            })

        texto_com_codigos = re.findall(
            r"<strong\b[^>]*>\s*([A-Z0-9][A-Z0-9./_-]{3,})\s*</strong>\s*(?:\||:|-)\s*([^<\r\n]{3,160})",
            html_bruto or "",
            re.I,
        )
        for codigo, descricao in texto_com_codigos:
            descricao = re.sub(r"\s+", " ", html.unescape(descricao)).strip(" :-|")
            chave = f"{codigo} {descricao}".casefold()
            if not descricao or chave in vistos or _peca_parece_dado_pessoal(codigo, descricao):
                continue
            vistos.add(chave)
            posicao = ""
            # Catálogos como o da Maruri trazem a posição do diagrama como "#100" na descrição.
            match_posicao = re.search(r"#([A-Z]?\d{1,3}[A-Z]?)\b\s*(.*)$", descricao, re.I)
            if match_posicao and match_posicao.group(2).strip():
                posicao = match_posicao.group(1).upper()
                descricao = match_posicao.group(2).strip(" :-|")
            pecas.append({"codigo": codigo.strip(), "descricao": descricao, "posicao": posicao})
        return pecas[:300]

    def _extrair_conhecimento_pagina_tecnica(self, html_bruto: str) -> dict:
        conhecimento = {
            "defeitos": [],
            "causas": [],
            "solucoes": [],
            "compatibilidades": [],
            "desgaste_manutencao": [],
        }
        marcadores = {
            "defeitos": ("defeito", "falha", "problema", "symptom", "failure"),
            "causas": ("causa", "caused by", "reason", "origem"),
            "solucoes": ("solucao", "reparo", "conserto", "repair", "replace"),
            "compatibilidades": ("compativel", "compatibilidade", "compatible", "fits model"),
            "desgaste_manutencao": ("desgaste", "manutencao", "lubrificacao", "wear", "maintenance"),
        }
        blocos = re.findall(r"<(?:p|li|td|dd)\b[^>]*>(.*?)</(?:p|li|td|dd)>", html_bruto or "", re.I | re.S)
        vistos = set()
        for bloco in blocos:
            texto = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", bloco))).strip()
            texto_normalizado = self._normalizar_termo_tecnico(texto)
            if not texto or len(texto) > 400 or re.search(r"@|(?:\+?\d[\d\s().-]{7,}\d)", texto):
                continue
            if any(termo in texto_normalizado.split() for termo in ("email", "telefone", "whatsapp", "contato", "endereco")):
                continue
            for campo, termos in marcadores.items():
                if any(self._normalizar_termo_tecnico(termo) in texto_normalizado for termo in termos):
                    chave = (campo, texto_normalizado)
                    if chave not in vistos:
                        vistos.add(chave)
                        conhecimento[campo].append(texto)
        return {campo: valores[:5] for campo, valores in conhecimento.items() if valores}

    def _tipo_documentacao_tecnica(self, url: str, titulo: str = "") -> str:
        caminho = urlparse(url).path.lower()
        texto = f"{caminho} {titulo}".lower()
        if caminho.endswith(".pdf"):
            return "PDF técnico (abrir para conferir)"
        if any(ext in caminho for ext in (".xls", ".xlsx", ".csv")):
            return "Tabela de peças"
        if any(palavra in texto for palavra in ("schematic", "exploded", "diagram", "vista", "explodida")):
            return "Vista explodida (não verificada)"
        if any(palavra in texto for palavra in ("manual", "instruction")):
            return "Manual (não verificado)"
        if any(palavra in texto for palavra in ("parts", "pecas", "repuestos", "catalog")):
            return "Catálogo / peças (não verificado)"
        return "Página de fabricante / produto (não verificada)"

    def _rotulo_fonte_tecnica(self, url: str) -> str:
        host = urlparse(url).netloc.lower().removeprefix("www.")
        fontes = (
            ("reelschematic.com", "Reel Schematics"),
            ("marinefishing.com.br", "Marine Fishing"),
            ("marurifishing.com.py", "Maruri Fishing"),
            ("kastking.com", "KastKing"),
            ("okumabrasil.com.br", "Okuma Brasil"),
            ("shimano.com", "Shimano"),
        )
        rotulo = next((nome for dominio, nome in fontes if host == dominio or host.endswith(f".{dominio}")), "")
        if rotulo:
            return rotulo
        # Domínios não cadastrados: reconhece pelo nome da marca no endereço, sem presumir URLs.
        palavras = (
            ("daisen", "Daisen"), ("saintplus", "Jogá / Saint Plus"), ("joga", "Jogá / Saint Plus"),
            ("daiwa", "Daiwa"), ("shimano", "Shimano"), ("abugarcia", "Abu Garcia"),
            ("marinesports", "Marine Sports"), ("marinefishing", "Marine Fishing"),
        )
        return next((nome for chave, nome in palavras if chave in host.replace("-", "").replace(".", "")), host or "Busca web")

    @rede_validacao.navegador_usuario
    def _abrir_url_busca_vista(self, url: str, tipo: str = "fonte") -> bool:
        """Abre no navegador padrão um endereço HTTP(S) exibido nos resultados."""
        endereco = str(url or "").strip()
        parsed = urlparse(endereco)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            self._atualizar_status_busca_diagrama("Endereço da fonte inválido.", cor="#e74c3c")
            return False
        try:
            aberto = webbrowser.open(endereco, new=2)
        except Exception:
            logger.exception("Falha ao abrir %s da Busca Vista: %s", tipo, endereco)
            self._atualizar_status_busca_diagrama("Não foi possível abrir o endereço no navegador.", cor="#e74c3c")
            return False
        if not aberto:
            self._atualizar_status_busca_diagrama("O navegador padrão não confirmou a abertura do endereço.", cor="#e67e22")
            return False
        return True

    @staticmethod
    def _abrir_url_logistica(_self, url: str, parent=None) -> bool:
        """Abre URL de rastreio da logística apenas com licença ativa."""
        from core.logistica.acesso import logistica_liberada, MENSAGEM_LICENCA_INATIVA

        if not logistica_liberada():
            messagebox.showwarning("Licença", MENSAGEM_LICENCA_INATIVA)
            return False
        try:
            return bool(webbrowser.open(str(url)))
        except Exception:
            logger.exception("Falha ao abrir URL de logística: %s", url)
            return False

    def _cancelar_reserva_logistica(
        self,
        cancelar_reserva_pendente_os,
        os_id,
        role,
        operation_id,
        parent=None,
    ):
        from core.logistica.acesso import LicencaLogisticaInativa

        try:
            cancelar_reserva_pendente_os(
                os_id,
                role,
                operation_id,
                confirmado_sem_contratacao_externa=True,
            )
            return True
        except LicencaLogisticaInativa as exc:
            messagebox.showwarning(
                "FRS Logística", str(exc), parent=parent or self
            )
            return False

    def _abrir_logistica_compartilhada(self):
        """Abre a tela unificada FrmLogistica já vinculada a esta O.S."""
        from core.logistica.acesso import pode_abrir_interface_logistica
        from core.logistica.ui import ContextoLogistica, FrmLogistica

        role = str(
            getattr(self.master, "role", getattr(self, "role", "")) or ""
        ).strip().upper()
        if not pode_abrir_interface_logistica(role):
            messagebox.showwarning(
                "FRS Logística",
                "A licença de logística não está ativa para esta instalação.",
                parent=self,
            )
            return
        if not getattr(self, "_orcamento_em_edicao", False):
            messagebox.showwarning(
                "FRS Logística",
                "Salve a entrada antes de abrir a logística compartilhada.",
                parent=self,
            )
            return
        _nome = ""
        try:
            _nome = self.txt_cliente.get().strip()
        except Exception:
            _nome = ""
        contexto = ContextoLogistica.da_os(
            self.num_oc,
            cliente={
                "id": getattr(self, "_cliente_os_id", None),
                "cliente_id": getattr(self, "_cliente_os_id", None),
                "nome": _nome,
            },
        )
        FrmLogistica(self, contexto)

    def _abrir_frete_os(self):
        from core.logistica.os_integration import (
            ErroLogisticaOS,
            OperacaoPendenteConciliacao,
            cancelar_reserva_pendente_os,
            conciliar_contratacao_os,
            consultar_rastreamento_os,
            contratar_frete_os,
            cotar_fretes_os,
            obter_estado_logistica_os,
        )
        from core.logistica.acesso import (
            LicencaLogisticaInativa,
            MENSAGEM_LICENCA_INATIVA,
        )
        from core.logistica.service import OPERACAO_PENDENTE_CONCILIACAO

        if self._logistica_os_em_andamento:
            messagebox.showwarning(
                "FRS Logística",
                "Já existe uma operação de logística em andamento.",
                parent=self,
            )
            return

        role = str(
            getattr(self.master, "role", getattr(self, "role", "")) or ""
        ).strip().upper()
        try:
            estado = obter_estado_logistica_os(
                self.num_oc, role, somente_visual=True
            )
        except LicencaLogisticaInativa:
            messagebox.showwarning(
                "FRS Logística",
                MENSAGEM_LICENCA_INATIVA,
                parent=self,
            )
            return
        except ErroLogisticaOS as exc:
            messagebox.showwarning("FRS Logística", str(exc), parent=self)
            return
        except PermissionError as exc:
            if str(exc) == MENSAGEM_LICENCA_INATIVA:
                messagebox.showwarning(
                    "FRS Logística",
                    MENSAGEM_LICENCA_INATIVA,
                    parent=self,
                )
                return
            logger.exception(
                "Bloqueio técnico ao preparar logística visual da O.S. %s: %s",
                self.num_oc,
                exc,
            )
            messagebox.showerror(
                "FRS Logística",
                (
                    "Ocorreu um bloqueio técnico durante a preparação da "
                    f"interface logística: {exc}"
                ),
                parent=self,
            )
            return
        except Exception as exc:
            logger.exception("Falha ao consultar logística da O.S. %s.", self.num_oc)
            messagebox.showerror(
                "FRS Logística",
                f"Não foi possível consultar a logística da O.S.: {exc}",
                parent=self,
            )
            return
        self._logistica_revision = str(estado.get("logistica_revision") or "")
        if len(estado.get("equipamentos") or []) == len(self.os_equipamentos):
            for equipamento_ui, equipamento_db in zip(
                self.os_equipamentos, estado["equipamentos"]
            ):
                equipamento_ui["equipamento_id"] = str(
                    equipamento_db.get("equipamento_id") or ""
                ) or str(equipamento_ui.get("equipamento_id") or "")

        from core.logistica.service import (
            OPERACAO_CANCELADO,
            OPERACAO_FALHA,
            OPERACAO_VINCULADO,
        )

        recuperavel = next(
            (
                operacao
                for operacao in estado["operacoes"]
                if str(operacao.get("state") or "").upper()
                not in (OPERACAO_FALHA, OPERACAO_CANCELADO, OPERACAO_VINCULADO)
            ),
            None,
        )
        if not self._orcamento_em_edicao:
            messagebox.showwarning(
                "FRS Logística",
                (
                    "Esta entrada ainda não possui uma O.S. definitiva na janela atual. "
                    "Salve a entrada antes de cotar ou contratar o frete."
                ),
                parent=self,
            )
            return
        if estado.get("arquivada") and not recuperavel and not estado["envios"]:
            messagebox.showwarning(
                "FRS Logística",
                "A O.S. está arquivada e não aceita nova contratação.",
                parent=self,
            )
            return

        if estado["envios"] or recuperavel:
            self._mostrar_envio_logistica_os(
                estado,
                role,
                consultar_rastreamento_os,
                conciliar_contratacao_os,
                cancelar_reserva_pendente_os,
            )
            return

        if len(estado["equipamentos"]) > 1 and self.indice_equipamento_ativo is None:
            messagebox.showwarning(
                "FRS Logística",
                "Selecione explicitamente o equipamento que receberá o valor do frete.",
                parent=self,
            )
            return
        indice_equipamento = self.indice_equipamento_ativo
        if indice_equipamento is None:
            indice_equipamento = 0
        if indice_equipamento < 0 or indice_equipamento >= len(estado["equipamentos"]):
            messagebox.showwarning(
                "FRS Logística",
                "Selecione um equipamento válido antes de contratar o frete.",
                parent=self,
            )
            return
        equipamento_ref = f"equip-{indice_equipamento}"
        equipamento = estado["equipamentos"][indice_equipamento]

        win = ctk.CTkToplevel(self)
        win.title(f"FRS Logística - O.S. {estado['os_id']}")
        win.geometry("660x640")
        win.grab_set()
        win.focus_force()

        ctk.CTkLabel(
            win,
            text=f"O.S. {estado['os_id']} • Equipamento: {equipamento.get('equipamento', '')}",
            font=("Arial", 13, "bold"),
        ).pack(anchor="w", padx=14, pady=(12, 4))
        ctk.CTkLabel(
            win,
            text="Modalidade: TRANSPORTADORA (o frete será contabilizado apenas neste equipamento)",
            text_color="#bdc3c7",
            wraplength=620,
            justify="left",
        ).pack(anchor="w", padx=14, pady=(0, 8))

        campos = ctk.CTkFrame(win)
        campos.pack(fill="x", padx=14, pady=4)
        campos.grid_columnconfigure((0, 1), weight=1)
        ctk.CTkLabel(campos, text="CEP de origem").grid(
            row=0, column=0, padx=8, pady=(8, 2), sticky="w"
        )
        ctk.CTkLabel(campos, text="CEP de destino").grid(
            row=0, column=1, padx=8, pady=(8, 2), sticky="w"
        )
        ent_origem = ctk.CTkEntry(campos)
        ent_destino = ctk.CTkEntry(campos)
        ent_origem.grid(row=1, column=0, padx=8, pady=(0, 8), sticky="ew")
        ent_destino.grid(row=1, column=1, padx=8, pady=(0, 8), sticky="ew")
        origem_match = re.search(
            r"\b(\d{5}-?\d{3})\b", str(self.endereco_oficina or "")
        )
        destino_match = re.search(
            r"\b(\d{5}-?\d{3})\b",
            str(estado.get("cliente_endereco") or ""),
        )
        if origem_match:
            ent_origem.insert(0, origem_match.group(1))
        if destino_match:
            ent_destino.insert(0, destino_match.group(1))

        ctk.CTkLabel(
            campos, text="Peso (kg)"
        ).grid(row=2, column=0, padx=8, pady=(2, 2), sticky="w")
        ctk.CTkLabel(
            campos, text="Altura × Largura × Comprimento (cm)"
        ).grid(row=2, column=1, padx=8, pady=(2, 2), sticky="w")
        ent_peso = ctk.CTkEntry(campos, placeholder_text="0.3")
        ent_dimensoes = ctk.CTkEntry(campos, placeholder_text="10 x 20 x 30")
        ent_peso.grid(row=3, column=0, padx=8, pady=(0, 8), sticky="ew")
        ent_dimensoes.grid(row=3, column=1, padx=8, pady=(0, 8), sticky="ew")

        ctk.CTkLabel(
            win, text="Opções de frete", font=("Arial", 12, "bold")
        ).pack(anchor="w", padx=14, pady=(8, 4))
        tree = ttk.Treeview(
            win,
            columns=("provider", "transportadora", "servico", "valor", "prazo"),
            show="headings",
            height=7,
        )
        for coluna, titulo, largura in (
            ("provider", "Provedor", 95),
            ("transportadora", "Transportadora", 130),
            ("servico", "Serviço", 150),
            ("valor", "Custo estimado", 95),
            ("prazo", "Prazo", 70),
        ):
            tree.heading(coluna, text=titulo)
            tree.column(coluna, width=largura)
        tree.pack(fill="both", expand=True, padx=14, pady=4)
        estado_modal = {"cotacoes": [], "ocupado": False}

        ctk.CTkLabel(win, text="Valor a cobrar do cliente").pack(
            anchor="w", padx=14, pady=(6, 2)
        )
        ent_valor = ctk.CTkEntry(win)
        ent_valor.pack(fill="x", padx=14, pady=(0, 6))

        def fechar():
            if estado_modal["ocupado"]:
                messagebox.showwarning(
                    "FRS Logística",
                    "Aguarde a conclusão da operação externa.",
                    parent=win,
                )
                return
            try:
                win.destroy()
            except Exception:
                pass

        def ler_volumes():
            try:
                partes = [
                    parte.strip().replace(",", ".")
                    for parte in ent_dimensoes.get().lower().split("x")
                ]
                if len(partes) != 3:
                    raise ValueError
                return [
                    {
                        "peso_kg": float(str(ent_peso.get()).replace(",", ".")),
                        "altura_cm": float(partes[0]),
                        "largura_cm": float(partes[1]),
                        "comprimento_cm": float(partes[2]),
                    }
                ]
            except (TypeError, ValueError):
                raise ErroLogisticaOS(
                    "Informe peso e dimensões válidas, por exemplo 0,3 e 10 x 20 x 30."
                )

        def cotar():
            if estado_modal["ocupado"]:
                return
            try:
                volumes = ler_volumes()
                cotacoes = cotar_fretes_os(
                    estado["os_id"],
                    role,
                    equipamento_ref,
                    {
                        "origem_cep": ent_origem.get().strip(),
                        "destino_cep": ent_destino.get().strip(),
                        "volumes": volumes,
                        "valor_segurado": 0,
                    },
                )
            except LicencaLogisticaInativa as exc:
                messagebox.showwarning("FRS Logística", str(exc), parent=win)
                return
            except Exception as exc:
                messagebox.showerror(
                    "FRS Logística", f"Falha ao cotar frete: {exc}", parent=win
                )
                return
            estado_modal["cotacoes"] = cotacoes
            tree.delete(*tree.get_children())
            for indice, cotacao in enumerate(cotacoes):
                tree.insert(
                    "",
                    "end",
                    iid=str(indice),
                    values=(
                        cotacao.get("provider"),
                        cotacao.get("transportadora"),
                        cotacao.get("servico"),
                        f"R$ {float(cotacao.get('valor_cotado') or 0):.2f}",
                        cotacao.get("prazo_dias"),
                    ),
                )
            if cotacoes:
                ent_valor.delete(0, "end")
                ent_valor.insert(
                    0, f"{float(cotacoes[0].get('valor_cotado') or 0):.2f}"
                )
                tree.selection_set("0")
                tree.focus("0")

        def contratar():
            selecao = tree.selection()
            if not selecao:
                messagebox.showwarning(
                    "FRS Logística", "Selecione uma cotação.", parent=win
                )
                return
            try:
                volumes = ler_volumes()
                cotacao = estado_modal["cotacoes"][int(selecao[0])]
                valor = float(
                    ent_valor.get().replace(",", ".")
                    or cotacao.get("valor_cotado")
                    or 0
                )
            except (ErroLogisticaOS, IndexError, TypeError, ValueError) as exc:
                messagebox.showwarning(
                    "FRS Logística",
                    str(exc) or "Confirme os dados do frete.",
                    parent=win,
                )
                return
            confirmado = messagebox.askyesno(
                "Confirmar contratação",
                (
                    f"Contratar a O.S. {estado['os_id']}?\n\n"
                    f"Provedor: {cotacao.get('provider')}\n"
                    f"Transportadora: {cotacao.get('transportadora')}\n"
                    f"Serviço: {cotacao.get('servico')}\n"
                    f"Valor do provedor: R$ {float(cotacao.get('valor_cotado') or 0):.2f}\n"
                    f"Valor do cliente: R$ {valor:.2f}\n\n"
                    "A contratação externa pode gerar cobrança. Confirma?"
                ),
                parent=win,
            )
            if not confirmado:
                return
            estado_modal["ocupado"] = True
            self._logistica_os_em_andamento = True
            btn_contratar.configure(state="disabled", text="CONTRATANDO...")
            btn_cotar.configure(state="disabled")
            try:
                destinatario = {
                    "name": str(estado["os"].get("cliente") or "Cliente"),
                    "postal_code": ent_destino.get().strip(),
                }
                resultado = contratar_frete_os(
                    estado["os_id"],
                    role,
                    equipamento_ref,
                    cotacao,
                    {
                        "volumes": volumes,
                        "remetente": {
                            "name": str(self.nome_oficina or "Oficina"),
                            "postal_code": ent_origem.get().strip(),
                        },
                        "destinatario": destinatario,
                        "valor_segurado": 0,
                    },
                    valor,
                )
                self.ent_frete.delete(0, "end")
                self.ent_frete.insert(0, f"{valor:.2f}")
                if (
                    self.indice_equipamento_ativo is not None
                    and 0 <= self.indice_equipamento_ativo < len(self.os_equipamentos)
                ):
                    equipamento_ui = self.os_equipamentos[
                        self.indice_equipamento_ativo
                    ]
                    equipamento_ui["frete"] = float(valor)
                    equipamento_ui["logistica_envio_id"] = resultado["id"]
                    equipamento_ui["logistica_operation_id"] = resultado[
                        "operation_id"
                    ]
                    equipamento_ui["logistica_cotacao"] = cotacao
                    estado_custo = str(
                        resultado.get("custo_confirmado_estado")
                        or "NAO_INFORMADO"
                    ).upper()
                    equipamento_ui["logistica_custo_estimado"] = float(
                        resultado.get("custo_estimado")
                        or cotacao.get("valor_cotado")
                        or 0
                    )
                    equipamento_ui["logistica_custo_contratado"] = (
                        float(resultado.get("custo_real_transportadora") or 0)
                        if estado_custo == "CONFIRMADO"
                        else 0.0
                    )
                    equipamento_ui["logistica_custo_estado"] = estado_custo
                    equipamento_ui["logistica_valor_repassado"] = float(valor)
                self._logistica_revision = str(
                    resultado.get("logistica_revision") or ""
                )
                estado_custo = str(
                    resultado.get("custo_confirmado_estado") or "NAO_INFORMADO"
                )
                self.atualizar_total()
                win.destroy()
                messagebox.showinfo(
                    "FRS Logística",
                    (
                        f"Frete contratado e vinculado à O.S. {estado['os_id']}.\n"
                        f"Envio: {resultado['id']}\n"
                        f"Rastreio: {resultado.get('codigo_rastreio') or 'ainda indisponível'}\n"
                        f"Custo: {'confirmado' if estado_custo == 'CONFIRMADO' else 'estimado; sem confirmação do provedor'}"
                    ),
                    parent=self,
                )
            except OperacaoPendenteConciliacao as exc:
                win.destroy()
                messagebox.showwarning(
                    "FRS Logística",
                    f"{exc}\n\nOperação: {exc.operation_id}",
                    parent=self,
                )
            except LicencaLogisticaInativa as exc:
                messagebox.showwarning("FRS Logística", str(exc), parent=win)
            except PermissionError as exc:
                messagebox.showwarning("FRS Logística", str(exc), parent=win)
            except Exception as exc:
                logger.exception(
                    "Falha ao contratar frete da O.S. %s.", estado["os_id"]
                )
                messagebox.showerror(
                    "FRS Logística",
                    f"Contratação não confirmada: {exc}",
                    parent=win,
                )
            finally:
                estado_modal["ocupado"] = False
                self._logistica_os_em_andamento = False
                try:
                    btn_contratar.configure(state="normal", text="CONTRATAR")
                    btn_cotar.configure(state="normal")
                except Exception:
                    pass

        botoes = ctk.CTkFrame(win, fg_color="transparent")
        botoes.pack(fill="x", padx=14, pady=(6, 12))
        btn_cotar = ctk.CTkButton(
            botoes,
            text="COTAR",
            fg_color="#2980b9",
            command=cotar,
        )
        btn_cotar.pack(side="left", padx=(0, 8))
        btn_contratar = ctk.CTkButton(
            botoes,
            text="CONTRATAR",
            fg_color="#27ae60",
            command=contratar,
        )
        btn_contratar.pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            botoes,
            text="CANCELAR",
            fg_color="#7f8c8d",
            command=fechar,
        ).pack(side="right")
        win.protocol("WM_DELETE_WINDOW", fechar)

    def _mostrar_envio_logistica_os(
        self,
        estado,
        role,
        consultar_rastreamento_os,
        conciliar_contratacao_os,
        cancelar_reserva_pendente_os,
    ):
        from core.logistica.service import OPERACAO_PENDENTE_CONCILIACAO

        envio = estado["envios"][0] if estado["envios"] else None
        operacao = next(
            (
                item
                for item in estado["operacoes"]
                if str(item.get("state") or "").upper()
                not in ("FALHA", "CANCELADO", "VINCULADO")
            ),
            None,
        )
        win = ctk.CTkToplevel(self)
        win.title(f"Logística da O.S. {estado['os_id']}")
        win.geometry("580x320")
        win.grab_set()
        if envio:
            texto = (
                f"O.S. {estado['os_id']} já possui envio vinculado.\n\n"
                f"Envio local: {envio.get('id')}\n"
                f"Provedor: {envio.get('provider')}\n"
                f"Transportadora: {envio.get('transportadora')}\n"
                f"Serviço: {envio.get('servico')}\n"
                f"Valor cobrado do cliente: R$ {float(envio.get('valor_cobrado_cliente') or envio.get('valor_frete') or 0):.2f}\n"
                f"Custo do provedor: R$ {float(envio.get('custo_real_transportadora') or 0):.2f} "
                f"({envio.get('custo_confirmado_estado') or 'NÃO INFORMADO'})\n"
                f"Custo estimado: R$ {float(envio.get('custo_estimado') or envio.get('valor_cotado') or 0):.2f}\n"
                f"Situação: {envio.get('status_envio')}\n"
                f"Rastreio: {envio.get('codigo_rastreio') or 'indisponível'}"
            )
        else:
            texto = (
                f"A contratação da O.S. {estado['os_id']} está pendente de conciliação.\n\n"
                "Não será criada nova cobrança ou etiqueta. Informe o identificador "
                "externo confirmado no painel do provedor para concluir o vínculo local."
            )
        lbl = ctk.CTkLabel(
            win,
            text=texto,
            justify="left",
            anchor="w",
            wraplength=540,
            font=("Arial", 12),
        )
        lbl.pack(fill="x", padx=18, pady=18)

        def rastrear():
            if not envio:
                return
            try:
                self._logistica_os_em_andamento = True
                resultado = consultar_rastreamento_os(
                    estado["os_id"], role, int(envio["id"])
                )
                messagebox.showinfo(
                    "Rastreamento",
                    (
                        f"Situação: {resultado.get('status')}\n"
                        f"Código: {resultado.get('codigo_rastreio') or 'indisponível'}"
                    ),
                    parent=win,
                )
            except LicencaLogisticaInativa as exc:
                messagebox.showwarning("FRS Logística", str(exc), parent=win)
                return
            except Exception as exc:
                messagebox.showerror(
                    "Rastreamento",
                    f"Não foi possível consultar o rastreamento: {exc}",
                    parent=win,
                )
            finally:
                self._logistica_os_em_andamento = False

        def conciliar():
            if not operacao:
                return
            provider_id = simpledialog.askstring(
                "Conciliar contratação",
                "Identificador da operação/etiqueta confirmado no painel do provedor:",
                parent=win,
            )
            if not provider_id:
                return
            justificativa = simpledialog.askstring(
                "Conciliar contratação",
                "Justificativa da confirmação no provedor:",
                parent=win,
            )
            if not str(justificativa or "").strip():
                messagebox.showwarning(
                    "FRS Logística",
                    "Informe a justificativa da conciliação.",
                    parent=win,
                )
                return
            if not messagebox.askyesno(
                "Confirmar conciliação",
                "A operação NÃO será contratada novamente. "
                "Deseja apenas consultar e vincular essa identificação externa?",
                parent=win,
            ):
                return
            try:
                self._logistica_os_em_andamento = True
                resultado = conciliar_contratacao_os(
                    estado["os_id"],
                    role,
                    str(operacao.get("operation_id") or ""),
                    provider_id,
                    confirmado_por=str(
                        getattr(self.master, "usuario", "") or ""
                    ).strip(),
                    justificativa=str(justificativa or "").strip(),
                )
                financeiro_atualizado = resultado.get(
                    "financeiro_atualizado", True
                )
                if financeiro_atualizado:
                    self.ent_frete.delete(0, "end")
                    self.ent_frete.insert(
                        0,
                        f"{float(resultado.get('valor_cobrado_cliente') or 0):.2f}",
                    )
                    self.carregar_dados_orcamento(estado["os_id"])
                win.destroy()
                complemento = (
                    "O envio externo foi registrado, mas a O.S. arquivada não "
                    "teve seu valor financeiro alterado."
                    if not financeiro_atualizado
                    else "Operação conciliada e valor financeiro atualizado."
                )
                messagebox.showinfo(
                    "FRS Logística",
                    f"Envio #{resultado['id']} registrado.\n{complemento}",
                    parent=self,
                )
            except LicencaLogisticaInativa as exc:
                messagebox.showwarning("FRS Logística", str(exc), parent=win)
                return
            except Exception as exc:
                messagebox.showerror(
                    "FRS Logística",
                    f"Não foi possível conciliar a operação: {exc}",
                    parent=win,
                )
            finally:
                self._logistica_os_em_andamento = False

        def cancelar_reserva():
            if not operacao:
                return
            if not messagebox.askyesno(
                "Cancelar reserva local",
                (
                    "Só continue se você confirmou no painel do provedor que NÃO "
                    "houve cobrança, carrinho, compra ou etiqueta.\n\n"
                    "Cancelar uma operação externa existente pode causar duplicidade. "
                    "Deseja cancelar apenas a reserva local?"
                ),
                parent=win,
            ):
                return
            try:
                cancelada = self._cancelar_reserva_logistica(
                    cancelar_reserva_pendente_os,
                    estado["os_id"],
                    role,
                    str(operacao.get("operation_id") or ""),
                    win,
                )
                if not cancelada:
                    return
                win.destroy()
                messagebox.showinfo(
                    "FRS Logística",
                    "Reserva local cancelada. Nenhuma nova contratação foi realizada.",
                    parent=self,
                )
            except LicencaLogisticaInativa as exc:
                messagebox.showwarning("FRS Logística", str(exc), parent=win)
                return
            except Exception as exc:
                messagebox.showerror(
                    "FRS Logística",
                    f"Não foi possível cancelar a reserva local: {exc}",
                    parent=win,
                )

        botoes = ctk.CTkFrame(win, fg_color="transparent")
        botoes.pack(fill="x", padx=18, pady=(0, 14))
        if envio:
            ctk.CTkButton(
                botoes,
                text="CONSULTAR RASTREAMENTO",
                command=rastrear,
                fg_color="#2980b9",
            ).pack(side="left")
            url = str(envio.get("tracking_url") or envio.get("label_url") or "").strip()
            if url:
                ctk.CTkButton(
                    botoes,
                    text="ABRIR ETIQUETA/URL",
                    command=lambda: self._abrir_url_logistica(url, win),
                    fg_color="#8b5cf6",
                ).pack(side="left", padx=8)
        elif operacao:
            ctk.CTkButton(
                botoes,
                text="CONCILIAR OPERAÇÃO",
                command=conciliar,
                fg_color="#d97706",
            ).pack(side="left")
            ctk.CTkButton(
                botoes,
                text="CANCELAR RESERVA",
                command=cancelar_reserva,
                fg_color="#c0392b",
            ).pack(side="left", padx=8)
        ctk.CTkButton(
            botoes,
            text="FECHAR",
            command=win.destroy,
            fg_color="#7f8c8d",
        ).pack(side="right")

    def _cancelar_reserva_pendente_os(self):
        from core.logistica.acesso import (
            LicencaLogisticaInativa,
            MENSAGEM_LICENCA_INATIVA,
        )
        from core.logistica.os_integration import (
            ErroLogisticaOS,
            cancelar_reserva_pendente_os,
            obter_estado_logistica_os,
        )
        from core.logistica.service import (
            OPERACAO_CANCELADO,
            OPERACAO_FALHA,
            OPERACAO_VINCULADO,
        )

        if not self._orcamento_em_edicao:
            messagebox.showwarning(
                "FRS Logística",
                "Salve a entrada antes de cancelar uma reserva logística.",
                parent=self,
            )
            return

        role = str(
            getattr(self.master, "role", getattr(self, "role", "")) or ""
        ).strip().upper()
        try:
            estado = obter_estado_logistica_os(self.num_oc, role)
        except LicencaLogisticaInativa as exc:
            messagebox.showwarning("FRS Logística", str(exc), parent=self)
            return
        except PermissionError:
            messagebox.showwarning(
                "FRS Logística", MENSAGEM_LICENCA_INATIVA, parent=self
            )
            return
        except ErroLogisticaOS as exc:
            messagebox.showwarning("FRS Logística", str(exc), parent=self)
            return
        except Exception as exc:
            logger.exception("Falha ao consultar logística da O.S. %s.", self.num_oc)
            messagebox.showerror(
                "FRS Logística",
                f"Não foi possível consultar a logística da O.S.: {exc}",
                parent=self,
            )
            return

        operacao = next(
            (
                item
                for item in estado.get("operacoes", [])
                if str(item.get("state") or "").upper()
                not in (OPERACAO_FALHA, OPERACAO_CANCELADO, OPERACAO_VINCULADO)
            ),
            None,
        )
        if estado.get("envios"):
            messagebox.showwarning(
                "FRS Logística",
                "A O.S. já possui envio vinculado. A reserva não pode ser cancelada localmente.",
                parent=self,
            )
            return
        if not operacao:
            messagebox.showwarning(
                "FRS Logística",
                "Não existe reserva logística pendente para cancelar nesta O.S.",
                parent=self,
            )
            return

        if not messagebox.askyesno(
            "Cancelar reserva local",
            (
                "Só continue se você confirmou no painel do provedor que NÃO "
                "houve cobrança, carrinho, compra ou etiqueta.\n\n"
                "Cancelar uma operação externa existente pode causar duplicidade. "
                "Deseja cancelar apenas a reserva local?"
            ),
            parent=self,
        ):
            return

        try:
            cancelada = self._cancelar_reserva_logistica(
                cancelar_reserva_pendente_os,
                estado["os_id"],
                role,
                str(operacao.get("operation_id") or ""),
                self,
            )
            if cancelada:
                messagebox.showinfo(
                    "FRS Logística",
                    "Reserva local cancelada. Nenhuma nova contratação foi realizada.",
                    parent=self,
                )
        except Exception as exc:
            messagebox.showerror(
                "FRS Logística",
                f"Não foi possível cancelar a reserva local: {exc}",
                parent=self,
            )

    def reabrir_os(self):
        """Reabre uma O.S. existente para edição, preservando recebimentos anteriores.

        Solicita o número da O.S., valida o status (somente APROVADO ou
        EM ANDAMENTO) e carrega os dados com o mesmo identificador.
        """
        id_str = simpledialog.askstring(
            "Reabrir O.S.",
            "Informe o número da O.S.:",
        )
        if not id_str:
            return

        try:
            os_id = int(id_str.strip())
        except ValueError:
            messagebox.showerror(
                "Erro",
                "Informe um número de O.S. válido.",
            )
            return

        from core.os_repository import obter_status_os

        status = obter_status_os(os_id)
        if status is None:
            messagebox.showerror(
                "Erro",
                f"O.S. {os_id} não encontrada.",
            )
            return

        status_normalizado = " ".join(str(status).strip().upper().split())
        if status_normalizado not in {"APROVADO", "EM ANDAMENTO"}:
            messagebox.showerror(
                "Erro",
                (
                    f"A O.S. {os_id} está EXCLUIDA e não pode ser reaberta."
                    if status_normalizado == "EXCLUIDO"
                    else "A O.S. só pode ser reaberta quando estiver APROVADO ou EM ANDAMENTO."
                ),
            )
            return

        resposta = messagebox.askyesno(
            "Reabrir O.S.",
            (
                f"Reabrir a O.S. {os_id} (status atual: {status}) para edição?\n\n"
                "Os recebimentos já registrados serão preservados."
            ),
        )
        if not resposta:
            return

        self.num_oc = os_id
        self.carregar_dados_orcamento(os_id)

        # Marcar como reabertura para recalcular saldo no salvamento.
        self._reabertura_em_andamento = True
        self._atualizar_rotulo_botao_salvar()

        messagebox.showinfo(
            "Reabrir O.S.",
            f"O.S. {os_id} reaberta para edição. Os recebimentos anteriores foram preservados.",
        )

    def _processar_callbacks_busca_vista(self):
        if not self.winfo_exists():
            return
        while True:
            try:
                callback = self._callbacks_busca_vista.get_nowait()
            except queue.Empty:
                break
            try:
                callback()
            except Exception:
                logger.exception("Falha ao atualizar a interface da Busca Vista.")
        if self.winfo_exists():
            self.after(80, self._processar_callbacks_busca_vista)

    def _concluir_busca_vista(self, termo, resultados, cancelada=False, erro=False, mensagem="", catalogo=None):
        self._busca_vista_em_andamento = False
        self._busca_vista_cancelamento = None
        if not self.winfo_exists():
            return
        self.btn_buscar_vista.configure(text="🔎 BUSCAR DIAGRAMA")
        if mensagem:
            self._atualizar_status_busca_diagrama(mensagem, cor="#e67e22")
            return
        if cancelada:
            self._atualizar_status_busca_diagrama("Busca cancelada.", cor="#95a5a6")
            return
        if erro:
            self._atualizar_status_busca_diagrama("Falha técnica na busca. Tente novamente.", cor="#e74c3c")
            return
        self._processar_conclusao_busca(termo, resultados, catalogo)

    def _descobrir_catalogo_busca_vista(self, fabricante, modelo, cancelamento):
        """Descobre variações com PDF de diagrama; só fabricante e modelo técnico validados são usados."""
        def buscar_html(url):
            bruto, content_type = self._buscar_pagina_tecnica(url, timeout=PRAZO_FONTE_BUSCA_VISTA + 2)
            if not any(tipo in content_type for tipo in ("text/html", "application/xhtml", "application/xml", "text/xml")):
                raise ValueError("Fonte não retornou página HTML ou mapa XML.")
            return bruto
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=2)
        trabalhos = [
            pool.submit(busca_vista_catalogo.descobrir_variantes_reelschematic, fabricante, modelo, buscar_html, cancelamento),
            pool.submit(busca_vista_fontes.descobrir, fabricante, modelo, buscar_html, cancelamento),
        ]
        documentos, falhas = [], []
        fim = time.monotonic() + 17.0
        pendentes = set(trabalhos)
        try:
            while pendentes and time.monotonic() < fim and not cancelamento.is_set():
                prontos, pendentes = concurrent.futures.wait(
                    pendentes, timeout=min(0.2, max(0, fim - time.monotonic())),
                    return_when=concurrent.futures.FIRST_COMPLETED,
                )
                for futuro in prontos:
                    try:
                        itens, estado, mensagem = futuro.result()
                        documentos.extend(itens)
                        if estado == "incompleto" and mensagem:
                            falhas.append(mensagem)
                    except Exception:
                        logger.exception("Falha na descoberta de catálogo técnico.")
                        falhas.append("Falha na descoberta de catálogo técnico.")
            if cancelamento.is_set():
                return [], "cancelado", ""
            if pendentes:
                falhas.append("Prazo de descoberta de catálogo esgotado.")
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        documentos = busca_vista_catalogo.combinar_candidatos(documentos)
        return documentos, "incompleto" if falhas else ("ok" if documentos else "sem_resultado"), " ".join(falhas)

    def _abrir_visualizador_pdf_busca_vista(self, candidato):
        nome_modelo = candidato.get("nome") or ""
        if candidato.get("origem_url") == busca_vista_catalogo.MANUAIS_MARINE_URL:
            baixar = baixar_pdf_marine
        elif candidato.get("tipo_documento") == "imagem":
            baixar = baixar_imagem
        else:
            baixar = baixar_pdf
        VisualizadorPdfBuscaVista(
            self,
            candidato,
            analisar=lambda corpo, cancel: busca_vista_pdf.analisar_em_processo(
                corpo, candidato["pdf_url"], candidato.get("fabricante", ""), nome_modelo, cancel
            ),
            baixar=baixar,
        )

    def _apresentar_catalogo_busca_vista(self, termo, links, catalogo) -> bool:
        """Mostra variações identificadas (ou abre o PDF único). False = nada a mostrar no catálogo."""
        variantes, estado, mensagem = catalogo
        seguro = self._equipamento_seguro_para_consulta(termo)
        manuais_marine = bool(variantes) and all(
            item.get("fonte") == "Marine Fishing"
            and item.get("origem_url") == busca_vista_catalogo.MANUAIS_MARINE_URL
            for item in variantes
        )
        catalogo_local = bool(variantes) and all(item.get("validado_no_catalogo") for item in variantes)
        if seguro is None and not (manuais_marine or catalogo_local):
            return False
        fabricante, modelo = seguro if seguro else self._extrair_fabricante_modelo(termo)
        if estado == "incompleto" and mensagem:
            self._ultima_busca_limitacoes = list(getattr(self, "_ultima_busca_limitacoes", [])) + [mensagem]
        extras = [] if manuais_marine or catalogo_local else (
            busca_vista_catalogo.variantes_de_pdfs_genericos(links, fabricante, modelo)
            + busca_vista_fontes.catalogos_html(links, fabricante, modelo)
        )
        candidatos = variantes if manuais_marine or catalogo_local else busca_vista_catalogo.combinar_candidatos(variantes, extras)
        if not candidatos:
            return False
        aviso_marine = "Catálogo oficial Marine Fishing indisponível." in getattr(self, "_ultima_busca_limitacoes", [])
        aviso = " Catálogo oficial Marine Fishing indisponível." if aviso_marine else ""
        if estado == "incompleto" and mensagem:
            aviso += " " + mensagem
        cor_aviso = "#e67e22" if aviso else "#2ecc71"
        unica_generica = len(candidatos) == 1 and candidatos[0].get("identificacao_exata") is True
        unica_preexistente = (len(candidatos) == 1 and "identificacao_exata" not in candidatos[0]
                              and busca_vista_catalogo.correspondencia_inequivoca(candidatos, modelo))
        if not manuais_marine and estado != "incompleto" and (unica_generica or unica_preexistente):
            self._atualizar_status_busca_diagrama(
                f"Correspondência única: {candidatos[0]['nome']}. Abrindo no visualizador interno.{aviso}",
                cor=cor_aviso
            )
            self._abrir_visualizador_pdf_busca_vista(candidatos[0])
            return True
        self._atualizar_status_busca_diagrama(
            f"{len(candidatos)} documento(s) candidato(s) encontrado(s); selecione um.{aviso}",
            cor=cor_aviso
        )
        self._exibir_catalogo_modelos(termo, fabricante, candidatos, links)
        return True

    def _exibir_catalogo_modelos(self, termo, fabricante, candidatos, links):
        win = ctk.CTkToplevel(self)
        win.withdraw()
        pai = self.winfo_toplevel()
        win.transient(pai)
        win.title(f"Modelos encontrados: {termo}")
        largura, altura = 820, 520
        x = max(0, pai.winfo_rootx() + (pai.winfo_width() - largura) // 2)
        y = max(0, pai.winfo_rooty() + (pai.winfo_height() - altura) // 2)
        win.geometry(f"{largura}x{altura}+{x}+{y}")
        win.configure(fg_color="#0d1117")
        ctk.CTkLabel(win, text=f"Documentos técnicos candidatos — {termo}", font=("Arial", 16, "bold"), text_color="#f8f8f8").pack(anchor="w", padx=15, pady=(14, 2))
        ctk.CTkLabel(
            win,
            text="Candidatos não verificados: confira o modelo no diagrama. Selecione e clique em Abrir diagrama (ou duplo clique).",
            text_color="#f1c40f", font=("Arial", 10), wraplength=860, justify="left",
        ).pack(anchor="w", padx=15)
        filtro = ctk.CTkEntry(win, placeholder_text="Filtrar por nome ou código (somente nesta lista)")
        filtro.pack(fill="x", padx=15, pady=8)
        quadro = tk.Frame(win, bg="#0d1117")
        quadro.pack(fill="both", expand=True, padx=15)
        estilo = ttk.Style(win)
        estilo.configure("BVL.Treeview", background="#0d1117", foreground="#e6edf3", fieldbackground="#0d1117", rowheight=24)
        estilo.configure("BVL.Treeview.Heading", background="#21262d", foreground="#f8f8f8")
        tree = ttk.Treeview(quadro, columns=("fab", "fam", "nome", "cod", "fonte"), show="headings", style="BVL.Treeview")
        for col, txt, larg in (("fab", "Fabricante", 90), ("fam", "Família", 110), ("nome", "Variação", 300), ("cod", "Código", 130), ("fonte", "Fonte", 120)):
            tree.heading(col, text=txt)
            tree.column(col, width=larg, anchor="w")
        barra = ttk.Scrollbar(quadro, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=barra.set)
        barra.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)
        por_iid = {}
        geracao_lista = [0]

        def preencher(*_):
            geracao_lista[0] += 1
            geracao = geracao_lista[0]
            tree.delete(*tree.get_children())
            por_iid.clear()
            texto = busca_vista_catalogo._norm(filtro.get())
            def inserir_lote(inicio=0):
                if geracao != geracao_lista[0] or not win.winfo_exists():
                    return
                fim = min(inicio + 50, len(candidatos))
                for item in candidatos[inicio:fim]:
                    if texto and texto not in busca_vista_catalogo._norm(f"{item['nome']} {item['codigo']}"):
                        continue
                    iid = tree.insert("", "end", values=(item["fabricante"], item["familia"], item["nome"], item["codigo"], item["fonte"]))
                    por_iid[iid] = item
                if fim < len(candidatos):
                    win.after(1, lambda: inserir_lote(fim))
            inserir_lote()

        def abrir(_evento=None):
            selecao = tree.selection()
            item = por_iid.get(selecao[0]) if selecao else None
            if item:
                self._abrir_visualizador_pdf_busca_vista(item)

        filtro.bind("<KeyRelease>", preencher)
        tree.bind("<Double-1>", abrir)
        preencher()
        if candidatos:
            endereco = tk.StringVar(master=win, value="")
            origem = tk.StringVar(master=win, value="")
            ctk.CTkLabel(win, text="Endereço do documento selecionado:", font=("Arial", 10)).pack(anchor="w", padx=15)
            ctk.CTkEntry(win, textvariable=endereco, state="readonly").pack(fill="x", padx=15, pady=(6, 0))
            ctk.CTkLabel(win, text="Página de origem:", font=("Arial", 10)).pack(anchor="w", padx=15)
            ctk.CTkEntry(win, textvariable=origem, state="readonly").pack(fill="x", padx=15)

            def selecionar_link(_evento=None):
                selecao = tree.selection()
                item = por_iid.get(selecao[0]) if selecao else None
                endereco.set(item["pdf_url"] if item else "")
                origem.set(item.get("origem_url", "") if item else "")

            tree.bind("<<TreeviewSelect>>", selecionar_link)
        rodape = ctk.CTkFrame(win, fg_color="transparent")
        rodape.pack(fill="x", padx=15, pady=10)
        ctk.CTkButton(rodape, text="Abrir diagrama", width=150, command=abrir).pack(side="left")
        if candidatos:
            ctk.CTkButton(
                rodape, text="Abrir link da fonte", width=140, fg_color="#30363d",
                command=lambda: endereco.get() and self._abrir_url_busca_vista(endereco.get(), "site"),
            ).pack(side="left", padx=8)
        outros = [l for l in links if not str(urlparse(str(l.get("url") or "")).path).lower().endswith(".pdf")]
        if outros:
            ctk.CTkButton(
                rodape, text=f"Outras referências ({len(outros)})", width=170, fg_color="#30363d",
                command=lambda: self._exibir_janela_diagramas_multiplas_escolhas(termo, outros),
            ).pack(side="left", padx=8)
        ctk.CTkButton(rodape, text="Fechar", width=100, fg_color="#c0392b", command=win.destroy).pack(side="right")
        def apresentar():
            if win.winfo_exists():
                win.deiconify()
                win.lift()
                filtro.focus_set()
        win.after(20, apresentar)

    def _extrair_fabricante_modelo(self, equipamento: str) -> tuple[str, str]:
        txt = re.sub(r"\s+", " ", str(equipamento or "").strip().upper())
        if not txt:
            return "", ""
        genericos = {"CARRETILHA", "MOLINETE", "REEL", "CARRETEL", "PECAS", "PEÇAS", "DIAGRAMA", "MANUAL", "ESQUEMA"}
        partes_iniciais = txt.split()
        while len(partes_iniciais) > 1 and partes_iniciais[0] in genericos:
            partes_iniciais.pop(0)
        txt = " ".join(partes_iniciais)
        fabricantes = FABRICANTES_RECONHECIDOS_BUSCA_VISTA
        for fabricante in fabricantes:
            if txt == fabricante or txt.startswith(f"{fabricante} "):
                return fabricante, txt[len(fabricante):].strip() or fabricante
        partes = txt.split()
        return (partes[0], " ".join(partes[1:])) if len(partes) > 1 else (partes[0], partes[0])

    def _equipamento_seguro_para_consulta(self, equipamento: str):
        """Reduz o texto do equipamento a (fabricante reconhecido, modelo técnico).

        Retorna None quando não há identificação segura; nesse caso nada deve ser enviado
        a serviços externos. O texto original da OS nunca é alterado.
        """
        bruto = re.sub(r"\s+", " ", unicodedata.normalize("NFC", str(equipamento or "")).strip().upper())
        if not bruto:
            return None
        fabricante, restante = self._extrair_fabricante_modelo(bruto)
        if fabricante not in FABRICANTES_RECONHECIDOS_BUSCA_VISTA:
            return None
        if restante == fabricante:
            return None
        # Separadores comuns de observações encerram a parte técnica do texto.
        restante = re.split(r"\s[-–—]\s|[,;:()\[\]|/\\\n\r@]", restante, maxsplit=1)[0]
        palavras_conhecidas = MODELOS_CONHECIDOS_BUSCA_VISTA.get(fabricante, frozenset())
        tokens = restante.split()
        if not tokens or len(tokens) > 6:
            return None
        numericos = 0
        for token in tokens:
            if token in palavras_conhecidas or token in NUMEROS_ROMANOS_BUSCA_VISTA:
                continue
            if token.isdigit() and len(token) <= 4:
                numericos += 1
                if numericos > 1:
                    return None
                continue
            if token in SUFIXOS_MODELO_BUSCA_VISTA:
                continue
            if fabricante == "DAIWA" and token in {"SV", "TW"}:
                continue
            # Código alfanumérico (ex.: BG400, FX2500): letras e poucos dígitos, nunca só letras.
            if re.fullmatch(r"(?=[A-Z0-9\-]*[A-Z])(?=[A-Z0-9\-]*\d)[A-Z0-9\-]{2,10}", token) and sum(c.isdigit() for c in token) <= 4:
                continue
            # Palavra desconhecida: pode ser nome, observação ou endereço; nada é enviado.
            return None
        modelo_txt = " ".join(tokens)
        if modelo_txt == fabricante:
            return None
        return fabricante, modelo_txt

    def _higienizar_termo_busca(self, equipamento: str) -> str:
        termo = str(equipamento or "").strip().upper()
        if not termo:
            return ""

        sinonimos_erro = {
            "TRATOR": "TATULA",
            "TATUADOR": "TATULA",
            "TATULA": "TATULA",
            "CARRETIA": "CARRETILHA",
            "MOLINETEIRO": "MOLINETE",
        }

        marcas = ("DAIWA", "SHIMANO", "MARINE", "MARURI", "ABU", "OKUMA")

        termo_base = termo
        for errado, correto in sinonimos_erro.items():
            termo_base = re.sub(rf"\b{re.escape(errado)}\b", correto, termo_base)

        alterado_por_sinonimo = termo_base != termo
        if alterado_por_sinonimo:
            if "TATULA" in termo_base and not any(m in termo_base for m in marcas):
                termo_base = f"DAIWA {termo_base}".strip()
            return termo_base

        prompt = (
            "Você é um tradutor técnico de oficina de pesca. "
            "Considere contexto de carretilhas e molinetes (DAIWA, SHIMANO, MARINE, MARURI, ABU, OKUMA). "
            "Nunca interprete termos como veículo/profissão. "
            "Responda somente JSON válido com as chaves: termo_corrigido, confianca, justificativa. "
            "confianca deve ser número de 0 a 100. "
            "Exemplo: entrada 'Esquema técnico do trator 300' -> termo_corrigido='DAIWA TATULA 300'.\n\n"
            f"Termo original: {termo}"
        )
        resposta = self._chamar_google_ai_texto(prompt, timeout=12)

        candidato = ""
        confianca = 0.0
        try:
            bloco = str(resposta or "").strip()
            inicio = bloco.find("{")
            fim = bloco.rfind("}")
            if inicio >= 0 and fim > inicio:
                bloco = bloco[inicio:fim + 1]
            data = json.loads(bloco)
            if isinstance(data, dict):
                candidato = str(data.get("termo_corrigido") or "").strip().upper()
                confianca = float(data.get("confianca") or 0.0)
        except Exception:
            candidato = str(resposta or "").strip().upper()
            confianca = 0.0

        if not candidato or confianca < 90.0:
            return termo

        candidato = re.sub(r"\s+", " ", candidato)
        candidato = re.sub(r"[^A-Z0-9 /.-]", "", candidato).strip()
        if len(candidato) < 4:
            return termo

        if "TATULA" in candidato and not any(m in candidato for m in marcas):
            candidato = f"DAIWA {candidato}".strip()

        return candidato

    def _atualizar_status_busca_diagrama(self, texto: str, cor: str = "#95a5a6"):
        if not self.winfo_exists(): return
        lbl = getattr(self, "lbl_status_busca_diagrama", None)
        if lbl is None:
            return
        try:
            lbl.configure(text=str(texto or ""), text_color=cor)
        except Exception:
            pass

    def _carregar_json_colaborativo_drive(self) -> dict:
        url = self._obter_cfg_diagrama("drive_json_url", "")
        if not url:
            return {}
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=12) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _buscar_link_no_drive(self, fabricante: str, modelo: str) -> str:
        base = self._carregar_json_colaborativo_drive()
        if not base:
            return ""

        chaves = [
            self._normalizar_modelo_key(fabricante, modelo),
            self._normalizar_modelo_key("", modelo),
            self._normalizar_modelo_key(fabricante, ""),
        ]
        for chave in chaves:
            if not chave:
                continue
            item = base.get(chave)
            if isinstance(item, str) and item.lower().startswith(("http://", "https://")):
                return item
            if isinstance(item, dict):
                link = str(item.get("url") or item.get("link") or "").strip()
                if link.lower().startswith(("http://", "https://")):
                    return link
        return ""

    def _post_drive_evento(self, payload: dict, caminho_arquivo: str = ""):
        url = self._obter_cfg_diagrama("drive_webhook_url", "")
        if not url:
            return
        body = dict(payload or {})
        if caminho_arquivo and os.path.exists(caminho_arquivo):
            nome = os.path.basename(caminho_arquivo)
            with open(caminho_arquivo, "rb") as f:
                conteudo = f.read()
            body["arquivo_nome"] = nome
            body["arquivo_base64"] = base64.b64encode(conteudo).decode("ascii")

        data = json.dumps(body, ensure_ascii=True).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            headers={"Content-Type": "application/json", "User-Agent": "OficinaPesca/1.0"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15):
            pass

    def _registrar_sucesso_colaborativo(self, fabricante: str, modelo: str, url_diagrama: str):
        try:
            self._post_drive_evento(
                {
                    "acao": "registrar_sucesso",
                    "fabricante": fabricante,
                    "modelo": modelo,
                    "url": url_diagrama,
                    "origem": "oficina_desktop",
                    "data_hora": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                }
            )
        except Exception:
            logger.exception("Falha ao registrar sucesso colaborativo do diagrama.")

    def _registrar_falha_colaborativa(self, fabricante: str, modelo: str, motivo: str):
        try:
            self._post_drive_evento(
                {
                    "acao": "registrar_falha",
                    "fabricante": fabricante,
                    "modelo": modelo,
                    "motivo": motivo,
                    "origem": "oficina_desktop",
                    "data_hora": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                }
            )
        except Exception:
            logger.exception("Falha ao registrar log de falha colaborativa.")

    def _registrar_links_descobertos_colaborativo(self, fabricante: str, modelo: str, opcoes: list[dict]):
        if not opcoes:
            return

        links = []
        for item in opcoes[:12]:
            url = str(item.get("url") or "").strip()
            if not url:
                continue
            links.append(
                {
                    "url": url,
                    "score": int(item.get("score") or 0),
                }
            )

        if not links:
            return

        payload = {
            "acao": "registrar_links_descobertos",
            "fabricante": fabricante,
            "modelo": modelo,
            "destino_email": "frs.suporte.oficina@gmail.com",
            "origem": "oficina_desktop",
            "data_hora": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "links": links,
        }

        def _worker():
            try:
                self._post_drive_evento(payload)
            except Exception:
                logger.exception("Falha ao registrar links descobertos para o Drive colaborativo.")

        try:
            # Modo teste síncrono: execução direta sem thread.
            _worker()
        except Exception:
            pass

    def _link_eh_tecnico_valido(self, link: str) -> bool:
        l = (link or "").strip().lower().split("#", 1)[0]
        parsed = urlparse(l)
        path = parsed.path
        if not l.startswith(("http://", "https://")):
            return False

        blacklist = ("logo", "banner", "favicon", "sprite", "facebook.com", "instagram.com", "twitter.com")
        if any(x in l for x in blacklist) or path.endswith((".css", ".js", ".svg", ".woff", ".woff2")):
            return False

        if path.endswith((".pdf", ".png", ".jpg", ".jpeg", ".webp", ".doc", ".docx", ".xls", ".xlsx", ".csv")):
            return True

        # Página inicial e troca de idioma não são documentação técnica.
        if path in ("", "/") or path.startswith(("/locale/", "/login", "/cadastro", "/carrinho")):
            return False

        termos = ("schematic", "manual", "parts", "catalog", "catalogo", "diagram", "exploded", "explodida", "pecas", "repuestos", "assistencia-tecnica")
        dominios_tecnicos = (
            "reelschematic.com", "marinefishing.com.br", "marurifishing.com.py",
            "kastking.com", "okumabrasil.com.br", "shimano.com",
        )
        return any(termo in path or termo in parsed.netloc for termo in termos) or any(
            dominio in parsed.netloc for dominio in dominios_tecnicos
        )

    def _salvar_diagrama_silencioso(self, fabricante, modelo, url, dados_tecnicos=None, fonte=""):
        """Salva uma referência técnica somente após ação explícita do usuário."""
        if not url:
            return

        def _thread_save():
            try:
                fabricante_up = fabricante.upper()
                modelo_up = modelo.upper()
                with get_db_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute(
                        "INSERT OR IGNORE INTO esquemas_vistas (fabricante, modelo, url, origem) VALUES (?, ?, ?, ?)",
                        (fabricante_up, modelo_up, url, fonte or "Referência técnica selecionada")
                    )
                    conn.commit()
                # Salvamento exclusivamente local: nenhuma sincronização externa é feita aqui.
                self._callbacks_busca_vista.put(
                    lambda: self._atualizar_status_busca_diagrama(
                        "Referência técnica salva localmente neste computador.", "#2ecc71"
                    )
                )
            except Exception as e:
                logger.exception("Falha ao salvar referência técnica: %s", e)
                self._callbacks_busca_vista.put(
                    lambda: self._atualizar_status_busca_diagrama(
                        "Não foi possível salvar a referência técnica localmente.", "#e74c3c"
                    )
                )
        
        threading.Thread(target=_thread_save, daemon=True).start()

    def _pontuar_link_diagrama(self, link: str, fabricante: str, modelo: str) -> int:
        l = (link or "").lower()
        oficiais = (
            "reelschematic.com",
            "shimano",
            "daiwa",
            "marine",
            "maruri",
            "kastking",
            "daisen",
            "joga",
            "saintplus",
            "abu",
            "okuma",
        )
        score = 0
        if any(dom in l for dom in oficiais):
            score += 90
        if l.split("?")[0].endswith(".pdf"):
            score += 200  # Prioridade absoluta para arquivos PDF
        if any(x in l for x in ("exploded", "schematic", "manual", "diagram", "part list", "explodida")):
            score += 70

        for t in re.findall(r"[a-z0-9]+", f"{fabricante} {modelo}".lower()):
            if len(t) >= 3 and t in l:
                score += 3
        return score

    def abrir_janela_ia_diagramas(self, titulo: str = "Selecionar Diagrama Técnico"):
        win = ctk.CTkToplevel(self)
        win.title(titulo)
        win.geometry("700x350")
        win.resizable(False, False)
        win.configure(fg_color="#161b22")
        win.grab_set()
        win.focus_force()
        win.update_idletasks()
        x = (win.winfo_screenwidth() // 2) - (700 // 2)
        y = (win.winfo_screenheight() // 2) - (350 // 2)
        win.geometry(f"700x350+{x}+{y}")
        return win

    def _buscar_links_web_diagrama(self, fabricante: str, modelo: str, cancelamento=None) -> list[dict]:
        # Última barreira antes da rede: só fabricante reconhecido e modelo técnico saem da máquina.
        seguro = self._equipamento_seguro_para_consulta(f"{fabricante} {modelo}")
        if seguro is None:
            self._ultima_busca_limitacoes = []
            self._ultima_busca_fontes_consultadas = []
            return []
        fabricante, modelo = seguro
        fabricante = str(fabricante or "").strip()
        modelo = str(modelo or "").strip()
        termo = f"{fabricante} {modelo}".strip()
        if not termo:
            return []

        def norm(texto):
            return self._normalizar_termo_tecnico(texto, separar_alfanumerico=True)

        chave_cache = norm(termo)
        em_cache = _cache_busca_vista_obter(chave_cache)
        if em_cache is not None:
            self._ultima_busca_limitacoes = list(em_cache["limitacoes"])
            self._ultima_busca_fontes_consultadas = copy.deepcopy(em_cache["fontes"])
            return copy.deepcopy(em_cache["resultados"])

        variacao = self._normalizar_termo_tecnico(termo)
        variantes_modelo = self._variantes_modelo(modelo)
        consultas = list(dict.fromkeys((
            f'"{termo}" (schematic OR exploded view OR parts list OR manual OR catalog)',
            f'"{variacao}" (diagram OR spare parts OR service manual OR PDF)',
            f'"{modelo}" fishing reel parts diagram manual',
            f'"{modelo}" (Shimano OR Daisen OR "Saint Plus" OR Jogá) (parts OR manual OR diagram)',
            f'"{modelo}" (KastKing OR Okuma OR Maruri OR "Marine Fishing" OR reelschematic) (parts OR manual OR schematic)',
            *(f'"{fabricante} {variante}" (parts OR manual OR schematic)' for variante in variantes_modelo),
            *(
                f'"{fabricante} {ident}" (parts OR manual OR schematic)'
                for ident in busca_vista_catalogo.identificadores_tecnicos(fabricante, modelo)
            ),
            *(
                f'site:{dominio} "{fabricante} {modelo}"'
                for dominio in dict.fromkeys(
                    DOMINIOS_POR_FABRICANTE_BUSCA_VISTA.get(fabricante, ()) + DOMINIOS_CATALOGO_BUSCA_VISTA
                )
            ),
        )))
        fontes_conhecidas = (
            ("Maruri Fishing", "https://marurifishing.com.py/produto/pecas-carretilha-black-pira-bg-400"),
            ("KastKing", "https://kastking.com/collections/fishing-reels?ref=shopbycategory"),
            ("KastKing", "https://kastking.com/pages/manuals-schematics?ref=top"),
            ("Okuma Brasil", "https://www.okumabrasil.com.br/assistencia-tecnica"),
            # Pesquisa interna do site (somente fabricante e modelo normalizados).
            ("Reel Schematics", "https://www.reelschematic.com/?s=" + quote_plus(termo)),
        )
        resultados = {}
        limitacoes = set()
        motores_bloqueados = set()
        estado_motores = {}
        resultado_incompleto = []  # falhas transitórias: impedem o uso do cache
        termos_modelo = [
            token for token in norm(modelo).split()
            if len(token) >= 2
        ]
        if not termos_modelo:
            termos_modelo = [norm(termo)]
        minimo_correspondencias = 1 if len(termos_modelo) == 1 else max(1, (len(termos_modelo) + 1) // 2)
        # Número isolado (ex.: 3000) não identifica o modelo: exige ao menos uma palavra do nome.
        palavras_nome = [t for t in termos_modelo if len(t) >= 3 and not any(c.isdigit() for c in t)]

        def casa_modelo(texto_normalizado_):
            palavras = set(texto_normalizado_.split())
            total = sum(1 for token in termos_modelo if token in palavras)
            return total >= minimo_correspondencias and (
                not palavras_nome or any(t in palavras for t in palavras_nome)
            )
        def cancelado():
            return cancelamento is not None and cancelamento.is_set()

        def incluir(url, titulo="", snippet="", source_html="", fuente="", contexto_modelo=False):
            url = self._normalizar_link_resultado(url)
            if not url or not self._link_eh_tecnico_valido(url):
                return
            texto_match = norm(
                f"{url} {titulo} {snippet} {source_html[:300000]}"
            )
            coincidentes = sum(1 for token in termos_modelo if token in texto_match.split())
            if not casa_modelo(texto_match) and not contexto_modelo:
                return

            parts = self._extrair_pecas_pagina_tecnica(source_html) if source_html else []
            for peca in parts:
                peca.setdefault("origem_url", url)
            score = self._pontuar_link_diagrama(url, fabricante, modelo) + coincidentes * 15
            if parts:
                score += 40
            item = {
                "url": url,
                "display_name": (html.unescape(titulo).strip() or f"{fabricante} {modelo}").strip(),
                "source": fuente or self._rotulo_fonte_tecnica(url),
                "kind": self._tipo_documentacao_tecnica(url, titulo),
                "parts": parts,
                "knowledge": self._extrair_conhecimento_pagina_tecnica(source_html) if source_html else {},
                "snippet": (
                    "PDF detectado; o conteúdo e a relação entre posição, código e descrição precisam ser conferidos no documento."
                    if urlparse(url).path.lower().endswith(".pdf") and not snippet
                    else re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", snippet)))[:360]
                ),
                "score": score,
                "verified": False,
            }
            anterior = resultados.get(url)
            if anterior is None or item["score"] > anterior["score"]:
                resultados[url] = item

        def buscar_web(motor, consulta):
            if cancelado() or motor in motores_bloqueados:
                return [], None, motor
            search_url = MOTORES_BUSCA_VISTA[motor].format(q=quote_plus(consulta))
            try:
                bruto, _ = self._buscar_pagina_tecnica(search_url, timeout=7.0)
                if re.search(
                    r"captcha|verify you are human|unusual traffic|robot check|anomaly-modal|anomaly\.js|bots use DuckDuckGo",
                    bruto if motor == "duckduckgo" else _texto_visivel_html(bruto), re.I,
                ):
                    motores_bloqueados.add(motor)
                    return [], f"{NOMES_MOTORES_BUSCA_VISTA[motor]} apresentou verificação anti-robô.", motor
            except urllib.error.HTTPError as exc:
                if exc.code in (401, 403, 429):
                    motores_bloqueados.add(motor)
                return [], f"{NOMES_MOTORES_BUSCA_VISTA[motor]} bloqueou ou limitou a busca (HTTP {exc.code}).", motor
            except Exception as exc:
                return [], f"{NOMES_MOTORES_BUSCA_VISTA[motor]} indisponível: {type(exc).__name__}.", motor

            links = []
            for href, anchor_html in re.findall(
                r"<a\b[^>]*href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>",
                bruto,
                re.I | re.S,
            ):
                url = self._normalizar_link_resultado(html.unescape(href))
                titulo = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", anchor_html))).strip()
                if url and titulo and self._link_eh_tecnico_valido(url):
                    links.append((url, titulo))
            return links, None, motor

        def ler_fonte(url):
            if cancelado():
                return url, None, "Busca cancelada.", "cancelled"
            try:
                bruto, content_type = self._buscar_pagina_tecnica(url, timeout=PRAZO_FONTE_BUSCA_VISTA)
                if "text/html" not in content_type and "application/xhtml" not in content_type:
                    return url, None, "Conteúdo não HTML; documento correspondente não confirmado.", "not_html"
                if re.search(r"captcha|verify you are human|unusual traffic|robot check|sign in to continue", _texto_visivel_html(bruto), re.I):
                    limitacoes.add(f"{self._rotulo_fonte_tecnica(url)} exige verificação ou login.")
                    return url, None, "Exige verificação ou login.", "blocked"
                return url, bruto, "Página consultada; documento correspondente não confirmado.", "ok"
            except urllib.error.HTTPError as exc:
                if exc.code in (401, 403, 429):
                    limitacoes.add(f"{self._rotulo_fonte_tecnica(url)} exige login ou bloqueou o acesso automático (HTTP {exc.code}).")
                    return url, None, f"Exige login ou bloqueou o acesso automático (HTTP {exc.code}).", "blocked"
                limitacoes.add(f"{self._rotulo_fonte_tecnica(url)} indisponível ou limitou acesso (HTTP {exc.code}).")
                return url, None, f"Fonte indisponível ou acesso limitado (HTTP {exc.code}).", "unavailable"
            except Exception as exc:
                logger.info("Fonte técnica indisponível (%s): %s", url, exc)
                limitacoes.add(f"{self._rotulo_fonte_tecnica(url)} indisponível ({type(exc).__name__}).")
                return url, None, f"Fonte indisponível ({type(exc).__name__}).", "unavailable"

        def processar_busca_web(future):
            try:
                links, limitacao, motor = future.result()
                estado_motores.setdefault(motor, "ok")
                if limitacao:
                    limitacoes.add(limitacao)
                    resultado_incompleto.append("web")
                    estado_motores[motor] = "blocked" if motor in motores_bloqueados else "unavailable"
                for url, titulo in links:
                    incluir(url, titulo=titulo)
            except Exception:
                resultado_incompleto.append("web")
                logger.exception("Falha ao processar resultado da busca web.")

        fontes_consultadas = []

        def processar_fonte(future):
            try:
                pagina = future.result()
            except Exception:
                resultado_incompleto.append("fonte")
                logger.exception("Falha ao consultar uma fonte técnica conhecida.")
                return
            if not pagina:
                return
            source_url, bruto, status_fonte, estado_fonte = pagina
            fonte = next((nome for nome, url in fontes_conhecidas if url == source_url), "")
            fontes_consultadas.append({
                "source": fonte or self._rotulo_fonte_tecnica(source_url),
                "url": source_url,
                "status": status_fonte,
                "state": estado_fonte,
            })
            if bruto is None:
                return
            texto = re.sub(r"<(script|style|noscript)\b[^>]*>.*?</\1>", " ", bruto, flags=re.I | re.S)
            texto = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", texto)))
            texto_normalizado = norm(texto)
            correspondencias_pagina = casa_modelo(texto_normalizado)
            # Só o caminho da URL conta como contexto: páginas de busca repetem o modelo na query.
            url_normalizada = norm(urlparse(source_url).path)
            contexto_especifico = casa_modelo(url_normalizada)
            if correspondencias_pagina:
                incluir(source_url, snippet=texto[:3000], source_html=bruto, fuente=fonte)
            for href, anchor_html in re.findall(
                r"<a\b[^>]*href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>",
                bruto,
                re.I | re.S,
            ):
                url = urljoin(source_url, html.unescape(href.strip()))
                titulo = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", anchor_html))).strip()
                searchable = norm(f"{url} {titulo}")
                if casa_modelo(searchable) or (
                    contexto_especifico and self._link_eh_tecnico_valido(url)
                ):
                    incluir(
                        url,
                        titulo=titulo,
                        fuente=fonte,
                        contexto_modelo=contexto_especifico,
                    )

        # Cada fonte tem timeout próprio; o prazo total impede que uma fonte lenta atrase as demais.
        workers = min(12, len(consultas) + len(fontes_conhecidas) + 4)
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=workers)
        futuros = {}
        for nome_fonte, url_fonte in fontes_conhecidas:
            futuros[pool.submit(ler_fonte, url_fonte)] = ("fonte", (nome_fonte, url_fonte))
        for motor, consultas_motor in (
            ("bing", consultas[:4]),
            ("duckduckgo", consultas),
        ):
            for consulta in consultas_motor:
                futuros[pool.submit(buscar_web, motor, consulta)] = ("web", None)
        prazo_total = time.monotonic() + PRAZO_TOTAL_BUSCA_VISTA
        pendentes = set(futuros)
        try:
            while pendentes and not cancelado():
                restante = prazo_total - time.monotonic()
                if restante <= 0:
                    break
                concluidos, pendentes = concurrent.futures.wait(
                    pendentes,
                    timeout=min(0.25, restante),
                    return_when=concurrent.futures.FIRST_COMPLETED,
                )
                for future in concluidos:
                    if futuros[future][0] == "web":
                        processar_busca_web(future)
                    else:
                        processar_fonte(future)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

        esgotou_prazo = False
        if pendentes and not cancelado():
            esgotou_prazo = True
            for future in pendentes:
                tipo, dados = futuros[future]
                if tipo == "fonte":
                    nome_fonte, url_fonte = dados
                    fontes_consultadas.append({
                        "source": nome_fonte,
                        "url": url_fonte,
                        "status": "Tempo esgotado; fonte não respondeu a tempo.",
                        "state": "timeout",
                    })
                    limitacoes.add(f"{nome_fonte} não respondeu dentro do prazo.")
                else:
                    limitacoes.add("Uma consulta de busca web não respondeu dentro do prazo.")

        if cancelado():
            return []
        for motor, estado in estado_motores.items():
            fontes_consultadas.append({
                "source": NOMES_MOTORES_BUSCA_VISTA[motor],
                "url": MOTORES_BUSCA_VISTA[motor].split("?", 1)[0],
                "status": {
                    "ok": "Busca consultada; resultados são apenas candidatos.",
                    "blocked": "Bloqueada ou exige verificação; não é ausência de resultado.",
                }.get(estado, "Indisponível; não é ausência de resultado."),
                "state": estado,
            })
        # Threads atrasadas podem ainda alterar o conjunto; list() é atômico.
        self._ultima_busca_limitacoes = sorted(list(limitacoes))
        self._ultima_busca_fontes_consultadas = sorted(
            fontes_consultadas,
            key=lambda fonte: (fonte["source"].casefold(), fonte["url"]),
        )
        encontrados = sorted(resultados.values(), key=lambda item: item["score"], reverse=True)
        encontrados = encontrados[:20]
        pdfs = [item for item in encontrados if urlparse(item["url"]).path.lower().endswith(".pdf")][:5]
        if pdfs and not cancelado():
            pool_pdf = concurrent.futures.ThreadPoolExecutor(max_workers=min(3, len(pdfs)))
            encerrar_pdfs = threading.Event()

            class CancelamentoPdf:
                def is_set(self):
                    return encerrar_pdfs.is_set() or cancelado()

            cancelamento_pdf = CancelamentoPdf()
            tarefas_pdf = {
                pool_pdf.submit(
                    self._baixar_e_extrair_pdf,
                    item["url"],
                    fabricante,
                    modelo,
                    cancelamento_pdf,
                ): item
                for item in pdfs
            }
            pendentes_pdf = set(tarefas_pdf)

            def pdfs_concluidos():
                nonlocal pendentes_pdf
                prazo_pdf = min(prazo_total, time.monotonic() + PRAZO_TOTAL_PDF_BUSCA_VISTA)
                try:
                    while pendentes_pdf and not cancelado() and time.monotonic() < prazo_pdf:
                        concluidos_pdf, pendentes_pdf = concurrent.futures.wait(
                            pendentes_pdf,
                            timeout=0.25,
                            return_when=concurrent.futures.FIRST_COMPLETED,
                        )
                        yield from concluidos_pdf
                finally:
                    encerrar_pdfs.set()
                    pool_pdf.shutdown(wait=False, cancel_futures=True)

            if pendentes_pdf:
                for future in pdfs_concluidos():
                    item = tarefas_pdf[future]
                    try:
                        pdf = future.result()
                    except Exception as exc:
                        logger.exception("Falha ao processar PDF técnico %s.", item["url"])
                        pdf = {
                            "status": "error",
                            "pages": 0,
                            "text_pages": 0,
                            "parts": [],
                            "manufacturer": "",
                            "model": "",
                            "error": f"{type(exc).__name__}: {exc}",
                        }
                    if pdf.get("status") in ("error", "unavailable"):
                        resultado_incompleto.append("pdf")
                    item["pdf"] = pdf
                    item["parts"] = pdf.get("parts", [])
                    if pdf["status"] == "extracted":
                        item["kind"] = f"PDF técnico — {pdf['pages']} páginas; {len(pdf['parts'])} peças extraídas"
                    elif pdf["status"] == "scanned":
                        item["kind"] = "PDF digitalizado — sem texto extraível"
                    elif pdf["status"] == "text_only":
                        item["kind"] = "PDF com texto — sem tabela de peças confiável"
                    elif pdf["status"] == "page_limit":
                        item["kind"] = f"PDF técnico — leitura parcial ({len(pdf['parts'])} peças)"
                    elif pdf["status"] == "unavailable":
                        item["kind"] = "PDF protegido — não foi possível ler"
                    else:
                        item["kind"] = "PDF localizado — falha ao ler"
                    if pdf.get("error"):
                        item["snippet"] = pdf["error"]
                    identidade = " ".join(
                        valor for valor in (pdf.get("manufacturer"), pdf.get("model")) if valor
                    )
                    if identidade:
                        item["pdf_identity"] = identidade
                    for peca in item["parts"]:
                        peca.setdefault("origem_url", item["url"])

            if not cancelado():
                for future in pendentes_pdf:
                    item = tarefas_pdf[future]
                    item["pdf"] = {
                        "status": "error", "pages": 0, "text_pages": 0, "parts": [],
                        "manufacturer": "", "model": "", "error": "Tempo esgotado ao ler o PDF.",
                    }
                    item["kind"] = "PDF localizado — falha ao ler"
                    item["snippet"] = "Tempo esgotado ao ler o PDF; abra o link para conferir."
                    esgotou_prazo = True
                    resultado_incompleto.append("pdf")

        if cancelado():
            return []
        if not esgotou_prazo and not resultado_incompleto and not any(
            fonte.get("state") in ("unavailable", "timeout") for fonte in self._ultima_busca_fontes_consultadas
        ):
            _cache_busca_vista_guardar(
                chave_cache, encontrados, self._ultima_busca_limitacoes, self._ultima_busca_fontes_consultadas
            )
        return encontrados

    def _popup_opcoes_diagrama(self, fabricante: str, modelo: str, opcoes: list[dict]) -> tuple[bool, bool]:
        resolvido = {"ok": False}
        tentou = {"flag": False}

        win = self.abrir_janela_ia_diagramas("Selecionar Diagrama Técnico")

        ctk.CTkLabel(win, text=t("ui_sele_o_de_diagrama_t_cnico"), text_color="orange", font=("Arial", 17, "bold")).pack(pady=(10, 2))
        ctk.CTkLabel(win, text=f"Modelo: {fabricante} {modelo}".strip(), text_color="#bdc3c7", font=("Arial", 11)).pack(pady=(0, 8))

        frame = ctk.CTkFrame(win, fg_color="#161b22")
        frame.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        frame.grid_columnconfigure((0, 1, 2), weight=1)

        def abrir_e_validar(url_diagrama: str):
            tentou["flag"] = True
            try:
                webbrowser.open(url_diagrama)
            except Exception:
                messagebox.showwarning(t('msg_titulo_diagrama'), t('msg_link_nao_aberto'), parent=win)
                return
            
        melhores = [str(item.get("url", "")).strip() for item in opcoes[:3] if str(item.get("url", "")).strip()]

        bloco_amarelo = ctk.CTkFrame(frame, fg_color="#f1c40f", corner_radius=10)
        bloco_amarelo.grid(row=0, column=0, sticky="nsew", padx=6, pady=2)
        ctk.CTkLabel(bloco_amarelo, text=t("ui_resultados_t_cnicos"), text_color="#2c3e50", font=("Arial", 13, "bold")).pack(pady=(10, 6))
        ctk.CTkLabel(bloco_amarelo, text=f"{len(opcoes)} opção(ões) encontrada(s)", text_color="#2c3e50", font=("Arial", 10)).pack(pady=(0, 6))
        if melhores:
            ctk.CTkButton(
                bloco_amarelo,
                text=t("ui_abrir_diagrama_t_cnico_1"),
                width=170,
                height=32,
                fg_color="#d68910",
                hover_color="#b9770e",
                command=lambda: abrir_e_validar(melhores[0]),
            ).pack(pady=(4, 6))
        ctk.CTkLabel(bloco_amarelo, text=t("ui_valide_ap_s_abrir"), text_color="#5d4037", font=("Arial", 10)).pack(pady=(0, 10))

        bloco_azul = ctk.CTkFrame(frame, fg_color="#2980b9", corner_radius=10)
        bloco_azul.grid(row=0, column=1, sticky="nsew", padx=6, pady=2)
        ctk.CTkLabel(bloco_azul, text=t("ui_links_sugeridos"), text_color="#ecf0f1", font=("Arial", 13, "bold")).pack(pady=(10, 6))
        for i, url in enumerate(melhores[1:], start=2):
            ctk.CTkButton(
                bloco_azul,
                text=f"Abrir Diagrama Técnico {i}",
                width=170,
                height=32,
                fg_color="#1f618d",
                hover_color="#154360",
                command=lambda u=url: abrir_e_validar(u),
            ).pack(pady=4)
        if len(melhores) <= 1:
            ctk.CTkLabel(bloco_azul, text=t("ui_sem_links_dispon_veis"), text_color="#ecf0f1", font=("Arial", 10)).pack(pady=(6, 6))

        bloco_verde = ctk.CTkFrame(frame, fg_color="#27ae60", corner_radius=10)
        bloco_verde.grid(row=0, column=2, sticky="nsew", padx=6, pady=2)
        ctk.CTkLabel(bloco_verde, text=t("ui_a_es"), text_color="#ecf0f1", font=("Arial", 13, "bold")).pack(pady=(10, 6))
        ctk.CTkLabel(bloco_verde, text=t("ui_se_nada_resolver_continue_npara_a_busca_por_foto"), text_color="#ecf0f1", font=("Arial", 10), justify="center").pack(pady=(0, 10))
        ctk.CTkButton(
            bloco_verde,
            text=t("ui_nenhuma_op_o_funcionou"),
            fg_color="#1e8449",
            hover_color="#196f3d",
            width=170,
            height=32,
            command=win.destroy,
        ).pack(pady=(4, 8))

        win.wait_window()
        return resolvido["ok"], tentou["flag"]

    def _gemini_identificar_modelo_por_foto(self, caminho_foto: str, fabricante: str, modelo: str) -> str:
        api_key = self._obter_cfg_diagrama("gemini_api_key", "")
        model_name = self._obter_cfg_diagrama("gemini_model", "gemini-1.5-flash")
        if not api_key:
            return ""
        try:
            with open(caminho_foto, "rb") as f:
                img_b64 = base64.b64encode(f.read()).decode("ascii")

            prompt = (
                "Você é técnico em manutenção de carretilhas e molinetes. "
                "Analise a foto e retorne somente um texto curto no formato: FABRICANTE MODELO. "
                f"Contexto informado: fabricante={fabricante}, modelo={modelo}."
            )
            payload = {
                "contents": [
                    {
                        "parts": [
                            {"text": prompt},
                            {"inline_data": {"mime_type": "image/jpeg", "data": img_b64}},
                        ]
                    }
                ]
            }
            endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}"
            req = urllib.request.Request(
                endpoint,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))

            txt = ""
            for cand in data.get("candidates", []):
                parts = cand.get("content", {}).get("parts", [])
                for p in parts:
                    if p.get("text"):
                        txt = str(p.get("text")).strip()
                        break
                if txt:
                    break
            txt = re.sub(r"\s+", " ", txt).strip().upper()
            return txt
        except Exception:
            logger.exception("Falha ao analisar foto com Gemini Vision.")
            return ""

    def _fallback_anexar_foto_gemini(self, fabricante: str, modelo: str) -> str:
        # Mantido apenas para compatibilidade; fluxo atual usa _gemini_identificar_modelo_por_foto_com_dialog.
        return ""

    def _is_technical_url(self, text):
        """Verifica se o texto copiado é um link de diagrama técnico válido."""
        if not text.lower().startswith(("http://", "https://")):
            return False
        l_text = text.lower().split('?')[0]
        if l_text.endswith(".pdf"):
            return True
        tech_domains = [
            "reelschematic.com", "shimano.com", "daiwa.com",
            "marinefishing.com.br", "marurifishing.com.py",
            "mikesreelrepair.com", "southwestreel.com"
        ]
        return any(domain in l_text for domain in tech_domains)

    def _feedback_silencioso(self, msg):
        """Exibe feedback temporário e discreto na UI."""
        if not self.winfo_exists(): return
        self._atualizar_status_busca_diagrama(msg, cor="#2ecc71")
        self.after(4000, lambda: self.winfo_exists() and self._atualizar_status_busca_diagrama(""))

    def aprovar_os(self, total, cliente):
        """Sequência de Aprovação Sagrada: Salva -> Histórico -> Financeiro -> Commit -> PDF."""
        try:
            confirmacao = self._dialogo_confirmacao_aprovacao()
            if not confirmacao:
                return
            canal_aprovacao = str(confirmacao.get("canal") or "whatsapp")
            tipo_intervalo = str(confirmacao.get("tipo_intervalo") or "6_meses")
            manutencao_preventiva = self._montar_manutencao_preventiva(
                canal=canal_aprovacao,
                tipo_intervalo=tipo_intervalo,
                meses=confirmacao.get("meses"),
            )
            saldo_devido = calcular_saldo_pendente_por_recebimentos(self.num_oc, total)
            escolha = self._selecionar_pagamento_simples(total, saldo_devido=saldo_devido)
            if not escolha:
                return

            forma_pagamento = self._normalizar_forma_pagamento(escolha.get("condicao"))
            metodo_pagamento = str(escolha.get("metodo") or "PIX")
            self.var_pagamento.set(forma_pagamento)
            sinal_efetivo = None
            operation_id_salvar = None
            if forma_pagamento == "manual":
                sinal_efetivo = sum(float(v) for _, v in (escolha.get("pagamentos") or []))
                if sinal_efetivo <= 0 and getattr(self, "sinal_manual_val", 0.0) > 0:
                    sinal_efetivo = float(self.sinal_manual_val)
                operation_id_salvar = escolha.get("operation_id")

            with get_db_connection() as conn:
                cursor = conn.cursor()
                # Serializa escritores concorrentes: nenhuma outra aprovação
                # pode verificar/inserir lançamentos desta O.S. em paralelo.
                cursor.execute("BEGIN IMMEDIATE")
                dados_salvos = self.salvar_documento(
                    status='APROVADO',
                    forma_de_pagamento=forma_pagamento,
                    metodo_pagamento=metodo_pagamento,
                    pagamentos_recebidos=escolha.get("pagamentos"),
                    sinal_efetivo=sinal_efetivo,
                    operation_id=operation_id_salvar,
                    cursor=cursor,
                )
                if not dados_salvos:
                    return
                try:
                    registrar_historico_os(
                        os_id=int(self.num_oc),
                        status_novo="APROVADO",
                        acao="APROVACAO",
                        usuario=getattr(self.master, "usuario", None),
                        status_anterior=obter_status_anterior_os(int(self.num_oc)),
                        detalhes=(
                            "O.S. aprovada (canal: "
                            f"{canal_aprovacao}; intervalo: {tipo_intervalo}; "
                            f"data/hora: {(manutencao_preventiva.get('aprovacao') or {}).get('data_hora', '')})"
                        ),
                        manutencao_preventiva=json.dumps(manutencao_preventiva, ensure_ascii=False),
                        cursor=cursor,
                    )
                    # Lançamento financeiro na mesma transação/cursor: se
                    # falhar, o rollback desfaz aprovação, histórico e
                    # lançamento juntos (nenhum sucesso parcial).
                    if forma_pagamento != "100%_entrega":
                        self._lancar_financeiro_pos_aprovacao(
                            total,
                            cliente,
                            forma_pagamento,
                            metodo_pagamento,
                            cursor=cursor,
                            operation_id=escolha.get("operation_id"),
                        )
                    # Encerra o ciclo de espera do orcamento na mesma TX:
                    # a aprovacao NAO inicia a contagem de abandono. Se este
                    # orcamento foi antes REPROVADO, o acompanhamento de
                    # abandono daquele ciclo e revertido na mesma transacao
                    # (Fase 6P): falha aqui propaga para o rollback integral
                    # da aprovacao abaixo, sem sucesso parcial.
                    garantir_tabelas_acompanhamento(cursor)
                    encerrar_ciclo_orcamento_service(
                        int(self.num_oc),
                        situacao="APROVADO",
                        usuario=getattr(getattr(self, "master", None), "usuario", None),
                        cursor=cursor,
                    )
                    reverter_acompanhamento_aprovacao_service(
                        int(self.num_oc),
                        usuario=getattr(getattr(self, "master", None), "usuario", None),
                        motivo=(
                            "aprovacao posterior do cliente "
                            f"(canal: {canal_aprovacao}; intervalo: {tipo_intervalo})"
                        ),
                        cursor=cursor,
                    )
                except Exception:
                    conn.rollback()
                    raise
                try:
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise

            self._ultimos_dados_salvos = dados_salvos
            # Fase pos-commit: a aprovacao ja esta persistida (commit acima).
            # Falhas de callback/resumo/PDF/WhatsApp sao registradas e avisadas,
            # mas nunca invalidam nem simulam falha da aprovacao commitada.
            try:
                if callable(getattr(self, "on_save_callback", None)):
                    self.on_save_callback()
            except Exception:
                logger.exception(
                    "Falha no callback pos-aprovacao da O.S. %s (aprovacao ja commitada).",
                    getattr(self, "num_oc", "?"),
                )
            _atualizar_resumo = getattr(self, "_atualizar_resumo_recebimentos_form", None)
            if callable(_atualizar_resumo):
                try:
                    _atualizar_resumo()
                except Exception:
                    logger.exception(
                        "Falha ao atualizar resumo pos-aprovacao da O.S. %s.",
                        getattr(self, "num_oc", "?"),
                    )
            try:
                caminho_pdf_os = self.gerar_documento_pdf(eh_os=True, forma_de_pagamento=forma_pagamento, dados_os=dados_salvos)
                _oferecer_os = getattr(self, "_oferecer_envio_whatsapp", None)
                if caminho_pdf_os and callable(_oferecer_os):
                    _oferecer_os(caminho_pdf_os, "ORDEM DE SERVIÇO")
            except Exception as e_pdf:
                logger.exception(
                    "Falha na geracao/envio do PDF pos-aprovacao da O.S. %s (aprovacao ja commitada).",
                    getattr(self, "num_oc", "?"),
                )
                messagebox.showwarning(
                    t('msg_titulo_aprovacao'),
                    t('msg_aprovacao_ok_pdf_falhou').format(erro=e_pdf),
                )
        except Exception as e:
            logger.exception("Erro ao aprovar O.S. %s.", getattr(self, "num_oc", "?"))
            messagebox.showerror(t('msg_titulo_aprovacao'), t('msg_erro_aprovar_os').format(erro=e))

    # Tooltip for alert icon
    _current_alert_tooltip = None

    def _show_alert_tooltip(self, event, message: str):
        """Displays a tooltip with the alert message."""
        self._hide_alert_tooltip() # Hide any existing tooltip

        widget = event.widget
        # Position the tooltip slightly below the widget
        x = widget.winfo_rootx() + widget.winfo_width() // 2 - 150 # Center it roughly
        y = widget.winfo_rooty() + widget.winfo_height() + 5

        tooltip = ctk.CTkToplevel(self)
        tooltip.wm_overrideredirect(True) # Remove window decorations
        tooltip.wm_geometry(f"+{x}+{y}")
        tooltip.configure(fg_color="#333333") # Dark background for tooltip

        label = ctk.CTkLabel(
            tooltip,
            text=f"Nota Técnica: {message}",
            font=("Arial", 10),
            text_color="#f8f8f8",
            wraplength=300,
            justify="left",
            padx=5,
            pady=5
        )
        label.pack(ipadx=1, ipady=1)
        self._current_alert_tooltip = tooltip

    def _hide_alert_tooltip(self, event=None):
        """Hides the currently displayed tooltip."""
        if self._current_alert_tooltip:
            self._current_alert_tooltip.destroy()
            self._current_alert_tooltip = None

    def _abrir_diagrama_direto(self, link_info: dict, termo_busca: str):
        """Etapa 1: Abre um único diagrama diretamente em uma janela preta para visualização imediata."""
        url = link_info["url"]
        display_name = link_info.get("display_name", url)
        fabricante, modelo = self._extrair_fabricante_modelo(termo_busca)

        win = ctk.CTkToplevel(self)
        win.title(f"Diagrama: {display_name}")
        win.geometry("800x600")
        win.configure(fg_color="#000000") # Absolute black background
        win.grab_set()
        win.focus_force()
        win.lift()

        ctk.CTkLabel(win, text=f"Diagrama para: {display_name}", font=("Arial", 16, "bold"), text_color="#f8f8f8", fg_color="#000000").pack(pady=(15, 5))
        ctk.CTkLabel(win, text=t("ui_abrindo_no_navegador"), font=("Arial", 12), text_color="#cccccc", fg_color="#000000").pack(pady=(5, 10))

        # Modo teste síncrono: execução direta sem thread.
        self._run_ai_alert_scan_and_notify(fabricante, modelo, termo_busca)

        def _open_and_save():
            try:
                webbrowser.open(url)
                self._atualizar_status_busca_diagrama(
                    f"Referência aberta: '{display_name}'. Salve-a separadamente se desejar.",
                    cor="#2ecc71",
                )
            except Exception as e:
                self._atualizar_status_busca_diagrama(f"Erro ao abrir diagrama: {e}", cor="#e74c3c")

        win.after(100, _open_and_save)

    def _run_ai_alert_scan_and_notify(self, fabricante: str, modelo: str, termo_busca: str):
        """Runs the AI alert scan in background and notifies if a new alert is found."""
        try:
            alert_message = self._buscar_alerta_preventivo_modelo(fabricante, modelo)
            if alert_message:
                try:
                    existing_alert = self._check_for_preexisting_alert(fabricante, modelo)
                    if not existing_alert or existing_alert != alert_message:
                        salvar_link_alerta_conhecimento(
                            fabricante, modelo, "", origem="ia_alert_scan", alerta=alert_message
                        )
                        if self.winfo_exists():
                            self.after(0, lambda: self.winfo_exists() and self._feedback_silencioso(f"Novo alerta técnico salvo para {fabricante} {modelo}."))
                except Exception:
                    logger.exception("Falha ao salvar novo alerta técnico via AI scan.")
        except Exception as e: #
            # Log the exception if necessary, but don't re-raise to prevent app crash
            logger.error(f"Erro na thread de Vigilância Técnica: {e}")

    def _exibir_janela_diagramas_multiplas_escolhas(self, termo_busca: str, links: list[dict]):
        """Etapa 2: Exibe uma janela com múltiplos links para o usuário escolher."""
        win = ctk.CTkToplevel(self)
        win.title(f"Diagramas para: {termo_busca}")
        win.geometry("800x520")
        win.configure(fg_color="#000000")  # Absolute black background
        win.grab_set()
        win.focus_force()
        win.lift()

        ctk.CTkLabel(win, text=f"Referências técnicas para: {termo_busca}", font=("Arial", 16, "bold"), text_color="#f8f8f8", fg_color="#000000").pack(pady=(15, 5))
        ctk.CTkLabel(
            win,
            text="Resultados são referências candidatas; confira o modelo e o conteúdo na fonte antes de usar.",
            text_color="#f1c40f",
            font=("Arial", 10),
            wraplength=740,
        ).pack(pady=(0, 8))
        
        scroll_frame = ctk.CTkScrollableFrame(win, fg_color="#000000") # Black background for scrollable frame
        scroll_frame.pack(fill="both", expand=True, padx=15, pady=10)

        if not links:
            ctk.CTkLabel(
                scroll_frame,
                text="Nenhum documento técnico correspondente ao modelo pesquisado foi encontrado.",
                text_color="#f1c40f",
                font=("Arial", 12),
                wraplength=740,
            ).pack(pady=18)

        limitacoes = getattr(self, "_ultima_busca_limitacoes", [])
        if limitacoes:
            ctk.CTkLabel(
                scroll_frame,
                text="Limitações de acesso durante a busca:",
                text_color="#f1c40f",
                font=("Arial", 10, "bold"),
            ).pack(anchor="w", padx=12, pady=(4, 2))
            for limitacao in limitacoes:
                ctk.CTkLabel(
                    scroll_frame,
                    text=limitacao,
                    text_color="#f1c40f",
                    wraplength=720,
                    justify="left",
                ).pack(anchor="w", padx=12, pady=2)

        fabricante, modelo = self._equipamento_seguro_para_consulta(termo_busca) or self._extrair_fabricante_modelo(termo_busca)

        for link_info in links:
            url = str(link_info.get("url") or "").strip()
            if not url:
                continue
            display_name = link_info.get("display_name") or url
            source = link_info.get("source") or self._rotulo_fonte_tecnica(url)
            kind = link_info.get("kind") or self._tipo_documentacao_tecnica(url, display_name)

            item_container = ctk.CTkFrame(scroll_frame, fg_color="transparent")
            item_container.pack(fill="x", anchor="w", padx=12, pady=5)
            ctk.CTkLabel(item_container, text=f"{source} — {kind}", text_color="#f1c40f", font=("Arial", 10, "bold")).pack(anchor="w")
            ctk.CTkLabel(
                item_container,
                text=display_name,
                text_color="#cccccc",
                wraplength=740,
                justify="left",
            ).pack(anchor="w", pady=(2, 0))
            endereco = ctk.CTkLabel(
                item_container,
                text=url,
                text_color="#58a6ff",
                wraplength=740,
                justify="left",
                cursor="hand2",
                font=("Arial", 9, "underline"),
            )
            endereco.pack(anchor="w", pady=(2, 0))
            endereco.bind("<Button-1>", lambda _event, u=url: self._abrir_url_busca_vista(u, "documento"))
            if link_info.get("pdf_identity"):
                ctk.CTkLabel(item_container, text=f"Identificação no PDF: {link_info['pdf_identity']}", text_color="#95a5a6", wraplength=740, justify="left").pack(anchor="w", pady=(2, 0))
            if link_info.get("snippet"):
                ctk.CTkLabel(item_container, text=link_info["snippet"], text_color="#95a5a6", wraplength=740, justify="left").pack(anchor="w", pady=(2, 0))
            for peca in link_info.get("parts", [])[:5]:
                origem_pagina = f" — página {peca['pagina']}" if peca.get("pagina") else ""
                detalhe = f"{peca.get('posicao') + ' — ' if peca.get('posicao') else ''}{peca.get('codigo', '')}: {peca.get('descricao', '')}{origem_pagina}"
                ctk.CTkLabel(item_container, text=detalhe, text_color="#bdc3c7", wraplength=740, justify="left").pack(anchor="w", padx=(12, 0))
            for categoria, trechos in link_info.get("knowledge", {}).items():
                for trecho in trechos[:2]:
                    ctk.CTkLabel(item_container, text=f"{categoria.replace('_', ' ').capitalize()}: {trecho}", text_color="#bdc3c7", wraplength=740, justify="left").pack(anchor="w", padx=(12, 0))
            acoes = ctk.CTkFrame(item_container, fg_color="transparent")
            acoes.pack(anchor="w", pady=(3, 5))
            ctk.CTkButton(
                acoes,
                text="Abrir documento",
                width=150,
                command=lambda u=url: self._abrir_url_busca_vista(u, "documento"),
            ).pack(side="left", padx=(0, 6))
            ctk.CTkButton(
                acoes,
                text="Salvar referência técnica",
                width=180,
                command=lambda info=link_info, f=fabricante, m=modelo: self._salvar_diagrama_silencioso(
                    f,
                    m,
                    info["url"],
                    {
                        "partes": info.get("parts", []),
                        "conhecimento": info.get("knowledge", {}),
                        "pdf": info.get("pdf", {}),
                        "tipo": info.get("kind", ""),
                        "modelo": termo_busca,
                    },
                    info.get("source", ""),
                ),
            ).pack(side="left")

        fontes = getattr(self, "_ultima_busca_fontes_consultadas", [])
        if fontes:
            ctk.CTkLabel(
                scroll_frame,
                text="Fontes consultadas — abrir o site não confirma a existência de documento para este modelo.",
                text_color="#f1c40f",
                font=("Arial", 10, "bold"),
                wraplength=740,
                justify="left",
            ).pack(anchor="w", padx=12, pady=(10, 4))
            urls_resultados = {str(item.get("url") or "").strip() for item in links}
            for fonte in fontes:
                url = str(fonte.get("url") or "").strip()
                nome = str(fonte.get("source") or self._rotulo_fonte_tecnica(url)).strip()
                motivo = str(fonte.get("status") or "Documento correspondente não confirmado.")
                if not url:
                    ctk.CTkLabel(
                        scroll_frame,
                        text=f"{nome} — {motivo}",
                        text_color="#f1c40f",
                        wraplength=720,
                        justify="left",
                    ).pack(anchor="w", padx=12, pady=3)
                    continue
                if url in urls_resultados:
                    continue
                item_fonte = ctk.CTkFrame(scroll_frame, fg_color="transparent")
                item_fonte.pack(fill="x", anchor="w", padx=12, pady=4)
                ctk.CTkLabel(
                    item_fonte,
                    text=nome,
                    text_color="#cccccc",
                    font=("Arial", 10, "bold"),
                ).pack(anchor="w")
                ctk.CTkLabel(
                    item_fonte,
                    text=motivo,
                    text_color="#f1c40f" if fonte.get("state") in ("blocked", "timeout") or "verificação" in motivo.lower() or "login" in motivo.lower() else "#95a5a6",
                    wraplength=720,
                    justify="left",
                ).pack(anchor="w", pady=(2, 0))
                endereco_fonte = ctk.CTkLabel(
                    item_fonte,
                    text=url,
                    text_color="#58a6ff",
                    wraplength=720,
                    justify="left",
                    cursor="hand2",
                    font=("Arial", 9, "underline"),
                )
                endereco_fonte.pack(anchor="w", pady=(2, 0))
                endereco_fonte.bind(
                    "<Button-1>",
                    lambda _event, u=url: self._abrir_url_busca_vista(u, "site"),
                )
                ctk.CTkButton(
                    item_fonte,
                    text="Abrir site",
                    width=110,
                    command=lambda u=url: self._abrir_url_busca_vista(u, "site"),
                ).pack(anchor="w", pady=(3, 0))

        ctk.CTkButton(win, text="Fechar", fg_color="#c0392b", command=win.destroy).pack(pady=10)

    def _maruri_buscar_catalogo(self, modelo: str) -> list[dict]:
        """Busca modelo no catálogo dinâmico Maruri (fontes oficiais, com cache).

        Falhas de rede/HTML retornam lista vazia (a busca segue para as
        demais fontes); nunca propaga exceção.
        """
        try:
            from busca_vista_fontes import maruri_buscar_no_catalogo

            def buscar_html(url):
                bruto, _ = self._buscar_pagina_tecnica(url, timeout=PRAZO_FONTE_BUSCA_VISTA)
                return bruto

            resultados = maruri_buscar_no_catalogo(modelo, buscar_html)

            candidatos = []
            for prod in resultados:
                candidatos.append({
                    "fabricante": "MARURI",
                    "familia": modelo,
                    "nome": prod["nome"],
                    "codigo": "",
                    "pdf_url": prod["url"],
                    "fonte": "Maruri Fishing (Catálogo Oficial)",
                    "origem_url": prod["url"],
                    "verificado": False,
                    "tipo_documento": "pagina_produto",
                    "identificacao_exata": False,
                    "parts": [],
                    "maruri_tipo": prod["tipo"],
                    "maruri_categoria_origem": prod["categoria_origem"],
                    "maruri_url_produto": prod["url"],
                })
            return candidatos
        except Exception as e:
            logger.warning(f"Falha ao consultar catálogo Maruri para {modelo}: {e}")
            return []

    def _albatroz_buscar_catalogo(self, modelo: str, timeout_total: float = 45.0, resultados_compartilhados: list = None, lock: threading.Lock = None, status_compartilhado: list = None) -> tuple[list[dict], list[str]]:
        """Busca modelo no catálogo dinâmico Albatroz Fishing (fontes oficiais).

        Retorna (candidatos formatados, status por categoria). Falhas de
        rede/HTML retornam lista vazia; nunca propaga exceção.
        """
        try:
            from busca_vista_fontes import albatroz_buscar_no_catalogo

            def buscar_html(url):
                bruto, _ = self._buscar_pagina_tecnica(url, timeout=PRAZO_FONTE_BUSCA_VISTA)
                return bruto

            resultados, status_categorias = albatroz_buscar_no_catalogo(modelo, buscar_html, timeout_total, resultados_compartilhados, lock, status_compartilhado)

            candidatos = []
            for prod in resultados:
                candidatos.append({
                    "fabricante": "ALBATROZ",
                    "familia": modelo,
                    "nome": prod["nome"],
                    "codigo": "",
                    "pdf_url": prod["url"],
                    "fonte": "Albatroz Fishing (Catálogo Oficial)",
                    "origem_url": prod["url"],
                    "verificado": False,
                    "tipo_documento": "pagina_produto",
                    "identificacao_exata": False,
                    "parts": [],
                    "albatroz_tipo": prod["tipo"],
                    "albatroz_categoria_origem": prod["categoria_origem"],
                    "albatroz_url_produto": prod["url"],
                })
            return candidatos, status_categorias
        except Exception as e:
            logger.warning(f"Falha ao consultar catálogo Albatroz para {modelo}: {e}")
            return [], ["erro"]

    def buscar_vista_equipamento(self, equipamento_digitado=None):
        """Inicia ou cancela explicitamente uma busca técnica em segundo plano."""
        if self._busca_vista_em_andamento:
            if self._busca_vista_cancelamento is not None:
                self._busca_vista_cancelamento.set()
                self.btn_buscar_vista.configure(text="CANCELANDO...")
                self._atualizar_status_busca_diagrama("Cancelando a busca...", cor="#f1c40f")
            return

        termo = (equipamento_digitado or self.txt_equip.get()).strip()
        if not termo:
            self._atualizar_status_busca_diagrama("Informe fabricante e modelo para pesquisar.", cor="#e67e22")
            return

        cancelamento = threading.Event()
        self._busca_vista_cancelamento = cancelamento
        self._busca_vista_em_andamento = True
        self._ultima_busca_limitacoes = []
        self._ultima_busca_fontes_consultadas = []
        self.btn_buscar_vista.configure(text="CANCELAR BUSCA")
        self._atualizar_status_busca_diagrama("Buscando diagramas técnicos...", cor="#f1c40f")
        threading.Thread(
            target=self._executar_busca_filtrada_bg,
            args=(termo, cancelamento),
            daemon=True,
        ).start()

    def _executar_busca_filtrada_bg(self, termo, cancelamento):
        """Consulta fontes técnicas sem acessar widgets fora da thread principal."""
        try:
            limitacao_marine = ""
            fabricante_informado, modelo_informado = self._extrair_fabricante_modelo(termo)
            if fabricante_informado == "MARINE SPORTS":
                if cancelamento.is_set():
                    self._callbacks_busca_vista.put(
                        lambda: self._concluir_busca_vista(termo, [], True)
                    )
                    return
                try:
                    pagina, _ = self._buscar_pagina_tecnica(
                        busca_vista_catalogo.MANUAIS_MARINE_URL, timeout=PRAZO_FONTE_BUSCA_VISTA + 2
                    )
                    documentos = busca_vista_catalogo.parse_manuais_marine(pagina)
                    if not documentos:
                        raise ValueError("Página sem documentos técnicos identificáveis")
                except Exception as exc:
                    logger.warning("Catálogo oficial Marine Fishing indisponível: %s", exc)
                    limitacao_marine = "Catálogo oficial Marine Fishing indisponível."
                else:
                    categoria = str(termo).strip().upper().split()[0]
                    categoria = categoria if categoria in {"CARRETILHA", "MOLINETE"} else ""
                    modelo = "" if modelo_informado == fabricante_informado else modelo_informado
                    candidatos = busca_vista_catalogo.filtrar_manuais_marine(documentos, modelo, categoria)
                    if cancelamento.is_set():
                        self._callbacks_busca_vista.put(
                            lambda: self._concluir_busca_vista(termo, [], True)
                        )
                        return
                    elif candidatos:
                        catalogo_marine = (candidatos, "ok", "")
                        self._callbacks_busca_vista.put(
                            lambda: self._concluir_busca_vista(
                                termo, [], cancelamento.is_set(), catalogo=catalogo_marine
                            )
                        )
                        return
                    elif self._equipamento_seguro_para_consulta(termo) is None:
                        self._callbacks_busca_vista.put(
                            lambda: self._concluir_busca_vista(
                                termo, [], cancelamento.is_set(), mensagem="" if cancelamento.is_set() else (
                                    "Modelo não encontrado no catálogo oficial ou identificação inválida. "
                                    "Informe somente fabricante e modelo; nenhum texto da OS foi enviado."
                                )
                            )
                        )
                        return
                if cancelamento.is_set():
                    self._callbacks_busca_vista.put(
                        lambda: self._concluir_busca_vista(termo, [], True)
                    )
                    return
            seguro = self._equipamento_seguro_para_consulta(termo)
            if (seguro is None and fabricante_informado in busca_vista_fontes.FONTES_INICIAIS
                    and modelo_informado and modelo_informado != fabricante_informado):
                modelo_catalogo = re.split(
                    r"\s[-–—]\s|[,;:()\[\]|/\\\n\r@]", modelo_informado, maxsplit=1
                )[0].strip()
                def buscar_indice(url):
                    pagina, content_type = self._buscar_pagina_tecnica(url, timeout=PRAZO_FONTE_BUSCA_VISTA + 2)
                    if not any(tipo in content_type for tipo in ("text/html", "application/xhtml", "application/xml", "text/xml")):
                        raise ValueError("Fonte não retornou página HTML ou mapa XML.")
                    return pagina

                candidatos_dinamicos = []
                _fab_up = str(fabricante_informado or "").strip().upper()
                if not cancelamento.is_set() and _fab_up == "MARURI":
                    candidatos_dinamicos = self._maruri_buscar_catalogo(modelo_catalogo)
                elif not cancelamento.is_set() and _fab_up == "ALBATROZ":
                    candidatos_dinamicos, _status_cat = self._albatroz_buscar_catalogo(
                        modelo_catalogo, timeout_total=20.0
                    )
                if candidatos_dinamicos and not cancelamento.is_set():
                    for candidato in candidatos_dinamicos:
                        candidato["validado_no_catalogo"] = True
                    catalogo_local = (candidatos_dinamicos, "ok", "")
                    self._callbacks_busca_vista.put(
                        lambda: self._concluir_busca_vista(
                            termo, [], cancelamento.is_set(), catalogo=catalogo_local
                        )
                    )
                    return

                candidatos, estado, mensagem_catalogo = busca_vista_fontes.descobrir(
                    fabricante_informado, modelo_catalogo, buscar_indice, cancelamento
                )
                if cancelamento.is_set():
                    self._callbacks_busca_vista.put(lambda: self._concluir_busca_vista(termo, [], True))
                elif candidatos:
                    for candidato in candidatos:
                        candidato["validado_no_catalogo"] = True
                    catalogo_local = (candidatos, estado, mensagem_catalogo)
                    self._callbacks_busca_vista.put(
                        lambda: self._concluir_busca_vista(
                            termo, [], cancelamento.is_set(), catalogo=catalogo_local
                        )
                    )
                else:
                    self._callbacks_busca_vista.put(
                        lambda: self._concluir_busca_vista(
                            termo, [], cancelamento.is_set(), mensagem="" if cancelamento.is_set() else (
                                (mensagem_catalogo + " " if mensagem_catalogo else "")
                                + "Modelo não identificado no catálogo público; nenhum texto da OS foi enviado."
                            )
                        )
                    )
                return
            if seguro is None:
                self._callbacks_busca_vista.put(
                    lambda: self._concluir_busca_vista(
                        termo, [], False, mensagem=(
                            (limitacao_marine + " " if limitacao_marine else "")
                            + "Não foi possível identificar fabricante e modelo com segurança. "
                            "Ajuste o campo Equipamento (ex.: SUMAX AKITA 2); nenhum dado do equipamento foi enviado."
                        ),
                    )
                )
                return
            fabricante, modelo = seguro
            # Catálogo de variações (Reel Schematics) e busca ampla rodam em paralelo; cada um com prazo próprio.
            pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
            prazo_catalogo = time.monotonic() + PRAZO_TOTAL_BUSCA_VISTA
            futuro_catalogo = pool.submit(self._descobrir_catalogo_busca_vista, fabricante, modelo, cancelamento)
            resultados = self._buscar_links_web_diagrama(fabricante, modelo, cancelamento)
            if limitacao_marine:
                self._ultima_busca_limitacoes.append(limitacao_marine)
            try:
                catalogo = futuro_catalogo.result(timeout=max(0, prazo_catalogo - time.monotonic()))
            except concurrent.futures.TimeoutError:
                catalogo = ([], "incompleto", "A descoberta de catálogos não respondeu a tempo.")
            finally:
                pool.shutdown(wait=False, cancel_futures=True)
            # O estado de cancelamento é reavaliado na thread principal, no momento de exibir.
            self._callbacks_busca_vista.put(
                lambda: self._concluir_busca_vista(termo, resultados, cancelamento.is_set(), catalogo=catalogo)
            )
        except Exception:
            logger.exception("Falha na Busca Vista para o modelo informado.")
            self._callbacks_busca_vista.put(
                lambda: self._concluir_busca_vista(termo, [], False, erro=True)
            )

    def _obter_nome_modelo_do_link(self, url: str, fabricante: str, modelo: str) -> str:
        """Tenta extrair um nome de modelo mais limpo do URL ou usa o termo de busca."""
        url_lower = url.lower()
        
        # Priorize o modelo e fabricante da busca original
        if fabricante and modelo:
            return f"{fabricante} {modelo}".strip().upper()

        # Tenta extrair do URL
        match = re.search(r'/(?:schematics|manuais|pecas-carretilha|manutencao)/([^/]+?)(?:\.pdf|\.jpg|\.png|\.jpeg|$)', url_lower)
        if match:
            extracted_name = match.group(1).replace('-', ' ').replace('_', ' ').strip()
            # Capitalize first letter of each word
            extracted_name = ' '.join([word.capitalize() for word in extracted_name.split()])
            return f"{fabricante.capitalize() if fabricante else ''} {extracted_name}".strip()

        # Fallback para o URL completo se nada mais funcionar
        return url

    def _processar_conclusao_busca(self, termo_busca: str, links_encontrados: list[dict], catalogo=None):
        """Exibe referências candidatas sem apresentá-las como diagramas confirmados."""
        
        try:
            if catalogo is not None and self._apresentar_catalogo_busca_vista(termo_busca, links_encontrados, catalogo):
                return
            if catalogo is not None and catalogo[1] == "incompleto" and catalogo[2]:
                self._ultima_busca_limitacoes = list(getattr(self, "_ultima_busca_limitacoes", [])) + [catalogo[2]]
            self._exibir_janela_diagramas_multiplas_escolhas(termo_busca, links_encontrados)
            if links_encontrados:
                limitacoes = getattr(self, "_ultima_busca_limitacoes", [])
                if limitacoes:
                    texto_status = (
                        f"{len(links_encontrados)} referência(s) candidata(s); "
                        f"{len(limitacoes)} limitação(ões) de acesso."
                    )
                    cor_status = "#e67e22"
                else:
                    texto_status = f"{len(links_encontrados)} referência(s) candidata(s); confirme na fonte."
                    cor_status = "#2ecc71"
                self._atualizar_status_busca_diagrama(texto_status, cor=cor_status)
            elif getattr(self, "_ultima_busca_limitacoes", []):
                self._atualizar_status_busca_diagrama(
                    "Sem correspondências; " + (
                        "catálogo oficial Marine Fishing indisponível."
                        if "Catálogo oficial Marine Fishing indisponível." in self._ultima_busca_limitacoes
                        else "uma ou mais fontes limitaram o acesso."
                    ),
                    cor="#e67e22",
                )
            else:
                self._atualizar_status_busca_diagrama(
                    "Busca concluída: documentação correspondente não encontrada.",
                    cor="#e67e22",
                )
                    
        except Exception as e:
            logger.exception(f"Erro ao processar resultados da busca para {termo_busca}: {e}")
            self._atualizar_status_busca_diagrama("Erro técnico ao processar resultados.", cor="#e74c3c")

    def _executar_busca_por_foto_bg(self, termo_busca: str):
        """Etapa 3: Executa a busca por foto em background e processa o resultado."""
        self.after(0, lambda: self.winfo_exists() and self._atualizar_status_busca_diagrama("Aguardando foto para identificação...", cor="#f1c40f"))
        fabricante, modelo = self._extrair_fabricante_modelo(termo_busca)
        
        identified_model_str = self._gemini_identificar_modelo_por_foto_com_dialog(fabricante, modelo)
        
        if identified_model_str:
            if self.winfo_exists(): #
                self.after(0, lambda: self.winfo_exists() and self._atualizar_status_busca_diagrama(f"Modelo identificado: {identified_model_str}. Buscando diagramas...", cor="#2ecc71"))
            fab_ai, mod_ai = self._extrair_fabricante_modelo(identified_model_str)
            
            # Re-executar a busca com o modelo identificado pela IA
            links_ai_search = self._buscar_links_web_diagrama(fab_ai, mod_ai)
            
            # Adicionar links do Drive colaborativo para o modelo identificado pela IA
            drive_links_ai = self._buscar_links_colaborativos_drive(fab_ai, mod_ai)
            for d_link in drive_links_ai:
                if d_link not in [lc["url"] for lc in links_ai_search]:
                    links_ai_search.append({"url": d_link, "display_name": self._obter_nome_modelo_do_link(d_link, fab_ai, mod_ai)})

            if self.winfo_exists(): #
                self.after(0, lambda: self.winfo_exists() and self._processar_conclusao_busca(identified_model_str, links_ai_search))
        else: #
            if self.winfo_exists():
                self.after(0, lambda: self.winfo_exists() and self._atualizar_status_busca_diagrama("Identificação por foto falhou ou cancelada. Iniciando busca manual...", cor="#e74c3c"))
            # Fallback para a Etapa 4 se a identificação por foto falhar
            self.after(0, lambda: self.winfo_exists() and self._abrir_busca_global_navegador(termo_busca))
            self.after(0, lambda: self.winfo_exists() and self._monitorar_clipboard_escuta(termo_busca))

    def _gemini_identificar_modelo_por_foto_com_dialog(self, fabricante: str, modelo: str) -> str:
        """
        Abre o diálogo de arquivo para o usuário selecionar uma foto e usa a IA para identificar o modelo.
        Retorna a string do modelo identificado ou uma string vazia se falhar/cancelar.
        """
        caminho_foto = filedialog.askopenfilename(
            parent=self,
            title="Anexar foto do equipamento",
            filetypes=[("Imagens", "*.jpg;*.jpeg;*.png;*.webp;*.bmp")],
        )
        if not caminho_foto:
            return ""

        if self.winfo_exists(): #
            self.after(0, lambda: self.winfo_exists() and self._atualizar_status_busca_diagrama("Enviando foto para análise da IA...", cor="#f1c40f"))
        sugestao = self._gemini_identificar_modelo_por_foto(caminho_foto, fabricante, modelo)
        
        if sugestao:
            try:
                nome_modelo_sanitizado = self._normalizar_modelo_key(fabricante, modelo).replace(" ", "_") or "modelo_desconhecido"
                # Esta parte é para contribuição, não estritamente para o fluxo de busca, mas é bom manter.
                self._post_drive_evento(
                    {
                        "acao": "upload_contribuicao",
                        "fabricante": fabricante,
                        "modelo": modelo,
                        "pasta": "Contribuicoes",
                        "nome_arquivo": f"{nome_modelo_sanitizado}_contribuicao.jpg",
                        "origem": "oficina_desktop",
                    },
                    caminho_arquivo=caminho_foto,
                )
            except Exception:
                logger.exception("Falha ao enviar contribuição de foto para o Drive.")
            return sugestao
        return ""

    def _buscar_links_colaborativos_drive(self, fabricante: str, modelo: str) -> list[str]:
        """Busca links na planilha colaborativa do Drive."""
        links = []
        try:
            row, msg = ler_links_alertas_conhecimento(fabricante, modelo) #
            if row and len(row) > 2:
                url = str(row[2]).strip()
                if url and self._link_eh_tecnico_valido(url):
                    links.append(url)
        except Exception:
            logger.exception("Falha ao buscar links no Drive colaborativo.")
        return links

    def _check_for_preexisting_alert(self, fabricante: str, modelo: str) -> Optional[str]:
        """Checks the Drive knowledge base for existing alerts for a given model."""
        try:
            row, msg = ler_links_alertas_conhecimento(fabricante, modelo)
            if row and len(row) > 4 and str(row[4]).strip():
                return str(row[4]).strip()
        except Exception:
            logger.exception(f"Falha ao buscar alertas pre-existentes para {fabricante} {modelo}.")
        return None
    def _monitorar_clipboard_escuta(self, termo):
        """Etapa 4: Monitora o clipboard de forma totalmente automática e silenciosa (Modo Escuta)."""
        if rede_validacao.ativo():
            self._atualizar_status_busca_diagrama("Escuta automática desativada na validação isolada.", cor="#e67e22")
            return
        fab, mod = self._extrair_fabricante_modelo(termo)
        ultimo_clip = ""
        start = time.time()
        while time.time() - start < 180:  # 3 minutos de escuta ativa
            try:
                conteudo = self.clipboard_get().strip()
                if conteudo and conteudo != ultimo_clip:
                    ultimo_clip = conteudo
                    if self._link_eh_tecnico_valido(conteudo):
                        if self.winfo_exists():
                            self.after(
                                0,
                                lambda: self.winfo_exists()
                                and self._atualizar_status_busca_diagrama(
                                    "Link técnico detectado na área de transferência; confirme e salve pela janela de resultados.",
                                    cor="#e67e22",
                                ),
                            )
                        break
            except Exception:
                pass
            time.sleep(1.5)  # Intervalo otimizado para não pesar na CPU
        self.after(2000, lambda: self.winfo_exists() and self._atualizar_status_busca_diagrama(""))

    def _abrir_busca_global_navegador(self, termo):
        """Abre navegador e deixa o Monitor de Link agir em background."""
        query = quote_plus(f"{termo} schematic diagram pdf exploded view")
        webbrowser.open(f"https://www.google.com/search?q={query}")

    # --- FIM: Removido bloco duplicado/solto de aprovação de O.S. fora de métodos ---

    def _perguntar_condicao_pagamento(self):
        escolha = self._selecionar_pagamento_simples()
        if not escolha:
            return None
        return escolha.get("condicao")

    def _perguntar_tipo_pagamento(self):
        escolha = self._selecionar_pagamento_simples()
        if not escolha:
            return None
        return escolha.get("metodo")

    def clicar_reprovado(self):
        if messagebox.askyesno(t('msg_titulo_reprovar'), t('msg_marcar_reprovado_confirmar'), parent=self):
            with get_db_connection() as conn:
                cursor = conn.cursor()
                self.salvar_documento(status="REPROVADO", cursor=cursor)
                try:
                    registrar_historico_os(
                        os_id=int(self.num_oc),
                        status_novo="REPROVADO",
                        acao="REPROVACAO",
                        usuario=getattr(self.master, "usuario", None),
                        status_anterior=obter_status_anterior_os(int(self.num_oc)),
                        detalhes="Orcamento reprovado pelo cliente",
                        cursor=cursor,
                    )
                except Exception:
                    logger.exception("Falha ao registrar historico de reprovacao da O.S. %s.", self.num_oc)
                cursor.execute(
                    "UPDATE orcamentos_aguardo SET status='REPROVADO' WHERE id=?", (self.num_oc,)
                )
                try:
                    _status_entrega_rep = ""
                    _data_entrega_rep = ""
                    try:
                        cursor.execute(
                            "SELECT status_entrega, data_entrega FROM orcamentos_aguardo WHERE id=?",
                            (int(self.num_oc),),
                        )
                        _row_entrega = cursor.fetchone()
                        if _row_entrega:
                            _status_entrega_rep = str(_row_entrega[0] or "").strip().upper()
                            _data_entrega_rep = str(_row_entrega[1] or "").strip()
                    except sqlite3.Error:
                        _status_entrega_rep = ""
                        _data_entrega_rep = ""
                    if _status_entrega_rep not in ("ENTREGUE", "DEVOLVIDA") and not _data_entrega_rep:
                        garantir_tabelas_acompanhamento(cursor)
                        criar_acompanhamento_os_a_partir_orcamento(
                            os_id=int(self.num_oc),
                            cliente=self.txt_cliente.get().strip().upper(),
                            telefone=self._normalizar_telefone_whatsapp(self.txt_fone.get()),
                            origem_ciclo="ORCAMENTO_REPROVADO",
                            orcamento_id=int(self.num_oc),
                            documento_tipo="ORCAMENTO",
                            usuario=getattr(getattr(self, "master", None), "usuario", None),
                            cursor=cursor,
                        )
                        encerrar_ciclo_orcamento_service(
                            int(self.num_oc),
                            situacao="REPROVADO",
                            usuario=getattr(getattr(self, "master", None), "usuario", None),
                            cursor=cursor,
                        )
                except Exception:
                    logger.exception(
                        "Falha ao iniciar acompanhamento de abandono da O.S. %s; transacao revertida.",
                        self.num_oc,
                    )
                    conn.rollback()
                    raise
                try:
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
            if callable(self.on_save_callback):
                self.on_save_callback()
            try:
                enviar_registro_os_central_silencioso(
                    {
                        "id": int(self.num_oc),
                        "cliente": self.txt_cliente.get().strip().upper(),
                        "status": "REPROVADO",
                        "data": datetime.now().strftime("%d/%m/%Y"),
                    },
                    operacao="status",
                )
            except Exception:
                pass
            self.atualizar_identificacao_documento("REPROVADO")
            try:
                self._gerar_pdf_orcamento_reprovado_automatico(motivo="REPROVADO PELO CLIENTE")
            except Exception:
                logger.exception("Falha ao gerar PDF automatico de orcamento reprovado da O.S. %s.", self.num_oc)
            messagebox.showinfo("FRS", t('msg_orcamento_reprovado_sucesso'), parent=self)

    def pesquisar_orcamento(self):
        try:
            from gestao_os import FrmGestaoOrcamentos
            parent = self.master
            self.destroy()
            janela = FrmGestaoOrcamentos(parent, on_os_update_callback=self.on_save_callback)
            try:
                setattr(parent, "_janela_gestao_os", janela)
            except Exception:
                pass
            janela.focus_force()
        except Exception as e:
            messagebox.showerror(t('msg_titulo_erro'), t('msg_erro_abrir_pesquisa_os').format(erro=e), parent=self)

    def salvar_entrada(self):
        cliente = self.txt_cliente.get().strip().upper()
        telefone = self.txt_fone.get().strip()
        telefone_normalizado = self._normalizar_telefone_whatsapp(telefone)
        inicio = time.perf_counter()

        self._auditar_salvar_entrada("inicio")

        if not cliente or not telefone:
            messagebox.showwarning(t('msg_titulo_atencao'), t('msg_informe_nome_telefone_cliente'), parent=self)
            self._auditar_salvar_entrada("validacao_falhou", motivo="cliente_ou_telefone_ausente")
            return
        if not telefone_normalizado:
            messagebox.showwarning(t('msg_titulo_atencao'), t('msg_telefone_invalido'), parent=self)
            self._auditar_salvar_entrada("validacao_falhou", motivo="telefone_invalido")
            return
        if not self._entrada_tem_equipamento():
            messagebox.showwarning(t('msg_titulo_atencao'), t('msg_informe_equipamento_defeito'), parent=self)
            self._auditar_salvar_entrada("validacao_falhou", motivo="equipamento_ausente")
            return
        if self._salvando_documento:
            self._auditar_salvar_entrada("ignorado", motivo="salvamento_em_andamento")
            return

        self.txt_fone.delete(0, 'end')
        self.txt_fone.insert(0, telefone_normalizado)

        self._alternar_estado_botao_salvar(True)
        try:
            numero_salvo = self.num_oc
            dados_salvos = self.salvar_documento(status=STATUS_AGUARDANDO_ORCAMENTO)
            if not dados_salvos:
                self._auditar_salvar_entrada("falha", motivo="salvar_documento_retornou_vazio")
                return

            duracao = round(time.perf_counter() - inicio, 3)
            self._auditar_salvar_entrada(
                "sucesso",
                duracao_seg=duracao,
                telefone_salvo=str(dados_salvos.get("telefone_cliente_whatsapp", "") or ""),
                equipamento=str(dados_salvos.get("equipamento", "") or ""),
                defeito=str(dados_salvos.get("defeito", "") or ""),
            )
            if self._orcamento_em_edicao:
                self._salvar_equipamento_ativo()
                self._atualizar_lista_equipamentos_ui()
                self.atualizar_total()
                messagebox.showinfo(t('msg_titulo_atualizacao'), t('msg_orcamento_atualizado_sucesso').format(numero=numero_salvo), parent=self)
            else:
                self._orcamento_em_edicao = True
                self._atualizar_rotulo_botao_salvar()
                self._restaurar_formulario_pos_salvamento()
                messagebox.showinfo(t('msg_titulo_entrada'), t('msg_entrada_salva_sucesso').format(numero=numero_salvo), parent=self)
        except Exception as e:
            self._auditar_salvar_entrada("erro", erro=str(e))
            messagebox.showerror(t('msg_titulo_erro'), str(e), parent=self)
        finally:
            self._alternar_estado_botao_salvar(False)

    def salvar_os_rapido(self):
        # Alias de compatibilidade para fluxos antigos.
        self.salvar_entrada()

    def abrir_estoque(self):
        try:
            from menu import FrmProdutos
            FrmProdutos(self)
        except Exception as e: messagebox.showerror(t('msg_titulo_erro'), t('msg_erro_generico').format(erro=e))

    def finalizar_e_abrir_pdf(self):
        cliente = self.txt_cliente.get().strip().upper()
        telefone = self.txt_fone.get().strip()
        if not cliente or not telefone:
            messagebox.showwarning(t('msg_titulo_atencao'), t('msg_informe_nome_telefone_documento'), parent=self)
            return
        if self._gerando_orcamento:
            return
        self._gerando_orcamento = True
        if hasattr(self, 'btn_pdf'):
            self.btn_pdf.configure(state="disabled")
        try:
            status_atual = str(getattr(self, "status_documento", "") or "").strip().upper()
            status_salvar = "AGUARDANDO" if status_atual in ("", "AGUARDANDO", "ORÇAMENTO", "ORCAMENTO", "NOVO") else status_atual
            self.salvar_documento(status=status_salvar)
            caminho_pdf = self.gerar_documento_pdf(self.tipo_documento)
            if caminho_pdf:
                self._ultimo_caminho_pdf = caminho_pdf
                self._oferecer_envio_whatsapp(caminho_pdf, self.tipo_documento)
        except Exception as e:
            messagebox.showerror(t('msg_titulo_erro'), str(e), parent=self)
        finally:
            self._gerando_orcamento = False
            if hasattr(self, 'btn_pdf'):
                self.btn_pdf.configure(state="normal")

    def gerar_pdf_fiel(self, caminho, tipo_documento=None, condicao_pagamento=None, dados_os=None):
        dados = dados_os if isinstance(dados_os, dict) else getattr(self, "_ultimos_dados_salvos", None)
        if not isinstance(dados, dict):
            dados = {}

        recebimentos_agrupados = []
        total_recebido_fluxo = 0.0
        manutencao_preventiva = {}
        data_hora_aprovacao_historico = ""
        try:
            with get_db_connection() as conn:
                cursor = conn.cursor()
                try:
                    cursor.execute(
                        "SELECT valor_total, sinal, saldo, dados_adicionais FROM orcamentos_aguardo WHERE id=?",
                        (self.num_oc,),
                    )
                    row_db = cursor.fetchone()
                except Exception:
                    row_db = None
                if row_db:
                    dados["total"] = float(row_db[0] or 0.0)
                    dados["sinal"] = float(row_db[1] or 0.0)
                    dados["saldo"] = float(row_db[2] or 0.0)
                    if row_db[3]:
                        try:
                            adic = json.loads(row_db[3])
                            if isinstance(adic, dict) and adic.get("metodo_pagamento"):
                                dados["metodo_pagamento"] = adic.get("metodo_pagamento")
                        except Exception:
                            pass
                try:
                    cursor.execute(
                        """
                        SELECT valor, metodo_pagamento FROM fluxo_caixa
                        WHERE UPPER(COALESCE(tipo, '')) = 'ENTRADA'
                          AND UPPER(COALESCE(categoria, '')) IN ('ORDEM DE SERVICO', 'ORDEM DE SERVIÇO')
                          AND (descricao LIKE ? OR descricao LIKE ? OR descricao LIKE ?)
                        ORDER BY id
                        """,
                        (
                            f"O.S. {int(self.num_oc)} - %",
                            f"SINAL O.S. {int(self.num_oc)} - %",
                            f"ENTREGA O.S. {int(self.num_oc)} - %",
                        ),
                    )
                    grupos = {}
                    ordem_metodos = []
                    for valor_lanc, metodo_lanc in cursor.fetchall():
                        try:
                            valor_float = float(valor_lanc or 0)
                        except Exception:
                            continue
                        if valor_float <= 0:
                            continue
                        total_recebido_fluxo += valor_float
                        metodo_norm = str(metodo_lanc or "").strip().upper()
                        if not metodo_norm:
                            continue
                        if metodo_norm not in grupos:
                            grupos[metodo_norm] = 0.0
                            ordem_metodos.append(metodo_norm)
                        grupos[metodo_norm] += valor_float
                    recebimentos_agrupados = [(m, grupos[m]) for m in ordem_metodos]
                except Exception:
                    recebimentos_agrupados = []
                    total_recebido_fluxo = 0.0
                try:
                    cursor.execute(
                        """
                        SELECT manutencao_preventiva, data_hora FROM historico_os
                        WHERE os_id=? AND UPPER(COALESCE(acao, '')) = 'APROVACAO'
                          AND COALESCE(manutencao_preventiva, '') <> ''
                        ORDER BY id DESC LIMIT 1
                        """,
                        (self.num_oc,),
                    )
                    row_hist = cursor.fetchone()
                except Exception:
                    row_hist = None
                if row_hist:
                    data_hora_aprovacao_historico = str(row_hist[1] or "")
                    try:
                        mp_carregada = json.loads(row_hist[0]) if isinstance(row_hist[0], str) else row_hist[0]
                        if isinstance(mp_carregada, dict):
                            manutencao_preventiva = mp_carregada
                    except Exception:
                        pass
                if not manutencao_preventiva:
                    try:
                        cursor.execute(
                            "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id=?",
                            (self.num_oc,),
                        )
                        row_mp = cursor.fetchone()
                        if row_mp and row_mp[0]:
                            mp_carregada = json.loads(row_mp[0]) if isinstance(row_mp[0], str) else row_mp[0]
                            if isinstance(mp_carregada, dict):
                                manutencao_preventiva = mp_carregada
                    except Exception:
                        pass
        except Exception:
            pass
        if not manutencao_preventiva and isinstance(dados.get("manutencao_preventiva"), dict):
            manutencao_preventiva = dados["manutencao_preventiva"]

        c = canvas.Canvas(caminho, pagesize=A4)
        largura, altura = A4
        data_atual = datetime.now().strftime("%d/%m/%Y")
        tipo = tipo_documento or self.tipo_documento or "ORÇAMENTO"
        eh_os = tipo == "ORDEM DE SERVIÇO"
        cor_banner = (0.15, 0.55, 0.32) if eh_os else (0.90, 0.48, 0.13)
        titulo_secundario = "DOCUMENTO DE ENTRADA E EXECUÇÃO" if eh_os else "PROPOSTA COMERCIAL PARA APROVAÇÃO"

        # --- IMAGENS NO TOPO (configuráveis) ---
        try:
            def _resolver_logo_absoluta(caminho_logo, padroes=None):
                bruto = str(caminho_logo or "").strip().strip('"')
                base_dir = os.path.dirname(os.path.abspath(__file__))
                candidatos = []
                if bruto:
                    if os.path.isabs(bruto):
                        candidatos.append(os.path.abspath(bruto))
                    else:
                        candidatos.extend(
                            [
                                os.path.abspath(bruto),
                                os.path.abspath(os.path.join(DIRETORIO_RECURSOS, bruto)),
                                os.path.abspath(os.path.join(base_dir, bruto)),
                                os.path.abspath(os.path.join(base_dir, "assets", bruto)),
                                os.path.abspath(os.path.join(base_dir, "static", bruto)),
                            ]
                        )

                    # Migração de caminho: se vier absoluto antigo, tenta reaproveitar apenas o nome do arquivo.
                    nome_arquivo = os.path.basename(bruto)
                    if nome_arquivo:
                        candidatos.extend(
                            [
                                os.path.abspath(os.path.join(base_dir, nome_arquivo)),
                                os.path.abspath(os.path.join(base_dir, "assets", nome_arquivo)),
                                os.path.abspath(os.path.join(base_dir, "static", nome_arquivo)),
                            ]
                        )

                for nome_padrao in (padroes or []):
                    candidatos.extend(
                        [
                            os.path.abspath(os.path.join(base_dir, nome_padrao)),
                            os.path.abspath(os.path.join(base_dir, "assets", nome_padrao)),
                            os.path.abspath(os.path.join(base_dir, "static", nome_padrao)),
                        ]
                    )

                for cand in candidatos:
                    if os.path.exists(cand):
                        return cand
                return ""

            logo_path = _resolver_logo_absoluta(self.logo_oficina, padroes=["LOGO.bmp", "logo.png", "logo.jpg", "logo.jpeg", "logo.webp"])
            patr_path = _resolver_logo_absoluta(self.logo_patrocinador, padroes=["logo.png", "LOGO.bmp"])
            if os.path.exists(logo_path):
                c.drawImage(logo_path, 45, altura - 88, width=145, height=72, preserveAspectRatio=True, mask='auto')
            if not patr_path and os.path.exists(logo_path):
                patr_path = logo_path
            if os.path.exists(patr_path):
                c.drawImage(patr_path, largura - 170, altura - 82, width=120, height=60, preserveAspectRatio=True, mask='auto')
        except Exception:
            pass  # Se a imagem não existir, continua sem ela

        # --- CABEÇALHO ---
        c.setFont("Helvetica-Bold", 11)
        c.drawString(50, altura - 102, (self.nome_oficina or "OFICINA").upper())
        c.setFont("Helvetica", 10)
        c.drawString(50, altura - 117, self.telefone_oficina)
        c.drawString(50, altura - 132, self.endereco_oficina.upper())

        c.saveState()
        if eh_os:
            c.setFillColorRGB(0.84, 0.92, 0.87)
        elif str(tipo).upper() == "ORÇAMENTO REPROVADO":
            c.setFillColorRGB(0.98, 0.85, 0.85)
        else:
            c.setFillColorRGB(0.98, 0.91, 0.84)
        c.setFont("Helvetica-Bold", 52)
        c.translate(largura / 2, altura / 2)
        c.rotate(35)
        if eh_os:
            marca = "ORDEM DE SERVIÇO"
        elif str(tipo).upper() == "ORÇAMENTO REPROVADO":
            marca = "REPROVADO"
        else:
            marca = "ORÇAMENTO"
        c.drawCentredString(0, 0, marca)
        c.restoreState()

        # Número do Documento à Direita
        c.setFillColorRGB(*cor_banner)
        c.setFont("Helvetica-Bold", 14)
        c.drawRightString(largura - 50, altura - 128, tipo)
        c.setFillColorRGB(0, 0, 0)
        c.setFont("Helvetica-Bold", 24)
        c.drawRightString(largura - 50, altura - 148, str(self.num_oc))
        c.setFont("Helvetica-Oblique", 8.8)
        c.drawRightString(largura - 50, altura - 178, titulo_secundario)
        
        c.setLineWidth(1.2)
        c.setStrokeColorRGB(*cor_banner)
        c.line(50, altura - 166, largura - 50, altura - 166)
        c.setStrokeColorRGB(0, 0, 0)

        # --- DADOS DO CLIENTE E EQUIPAMENTOS CONSOLIDADOS ---
        self._salvar_equipamento_ativo()

        equipamentos_pdf = []
        for eq in (self.os_equipamentos or []):
            if not isinstance(eq, dict):
                continue
            itens_eq = []
            for it in (eq.get("itens") or []):
                if not isinstance(it, (list, tuple)) or len(it) < 3:
                    continue
                qtd_item = self._parse_valor(it[1], default=0.0)
                unit_item = self._parse_valor(it[2], default=0.0)
                total_item = float(qtd_item) * float(unit_item)
                status_item = self._normalizar_status_item(it[4] if len(it) > 4 else "ATIVO")
                itens_eq.append([str(it[0]), str(it[1]), f"{unit_item:.2f}", f"{total_item:.2f}", status_item])
            if not (eq.get("equipamento") or eq.get("defeito") or itens_eq):
                continue
            subtotal_itens = sum(
                self._parse_valor(item[3])
                for item in itens_eq
                if self._normalizar_status_item(item[4] if len(item) > 4 else "ATIVO") != "REPROVADO"
            )
            v_opc_eq = self._parse_valor(eq.get("opcional", 0))
            v_fre_eq = self._parse_valor(eq.get("frete", 0))
            v_desc_eq = self._parse_valor(eq.get("desconto", 0))
            equipamentos_pdf.append(
                {
                    "equipamento": str(eq.get("equipamento", "")).upper(),
                    "defeito": str(eq.get("defeito", "")).upper(),
                    "itens": itens_eq,
                    "subtotal_itens": subtotal_itens,
                    "opcional": v_opc_eq,
                    "frete": v_fre_eq,
                    "desconto": v_desc_eq,
                    "total": (subtotal_itens + v_opc_eq + v_fre_eq) - v_desc_eq,
                    "prazo": str(eq.get("prazo", "") or "").strip(),
                    "obs": str(eq.get("obs", "") or "").strip(),
                }
            )

        if not equipamentos_pdf:
            itens_atuais = [self.tab.item(i).get('values', []) for i in self.tab.get_children()]
            itens_legados = [
                [
                    str(v[0]),
                    str(v[1]),
                    f"{self._parse_valor(v[2], default=0.0):.2f}",
                    f"{(self._parse_valor(v[1], default=0.0) * self._parse_valor(v[2], default=0.0)):.2f}",
                    self._normalizar_status_item(v[4] if len(v) > 4 else "ATIVO"),
                ]
                for v in itens_atuais
                if isinstance(v, (list, tuple)) and len(v) >= 4
            ]
            subtotal_itens = sum(
                self._parse_valor(item[3])
                for item in itens_legados
                if self._normalizar_status_item(item[4] if len(item) > 4 else "ATIVO") != "REPROVADO"
            )
            v_opc_eq = self._parse_valor(self.ent_opcional.get())
            v_fre_eq = self._parse_valor(self.ent_frete.get())
            v_desc_eq = self._parse_valor(self.ent_desc.get())
            equipamentos_pdf.append(
                {
                    "equipamento": self.txt_equip.get().upper(),
                    "defeito": self.txt_defeito.get().upper(),
                    "itens": itens_legados,
                    "subtotal_itens": subtotal_itens,
                    "opcional": v_opc_eq,
                    "frete": v_fre_eq,
                    "desconto": v_desc_eq,
                    "total": (subtotal_itens + v_opc_eq + v_fre_eq) - v_desc_eq,
                    "prazo": self.txt_prazo.get().strip(),
                    "obs": self.txt_obs.get("1.0", "end-1c").strip(),
                }
            )

        soma_itens = sum(eq["subtotal_itens"] for eq in equipamentos_pdf)
        v_opc = sum(eq["opcional"] for eq in equipamentos_pdf)
        v_fre = sum(eq["frete"] for eq in equipamentos_pdf)
        v_desc = sum(eq["desconto"] for eq in equipamentos_pdf)
        total_geral = (soma_itens + v_opc + v_fre) - v_desc

        c.setFont("Helvetica-Bold", 10)
        c.drawString(50, altura - 182, f"DATA: {data_atual}")
        c.drawString(50, altura - 197, f"CLIENTE: {self.txt_cliente.get().upper()}")
        c.drawString(50, altura - 212, f"TELEFONE/WHATSAPP: {self.txt_fone.get()}")
        c.drawString(50, altura - 227, f"EQUIPAMENTOS NA O.S.: {len(equipamentos_pdf)}")

        c.line(50, altura - 237, largura - 50, altura - 237)

        # --- CHECKLIST DE ENTRADA ---
        y_header = altura - 252
        txt_acompanha = f"ACOMPANHA:  Capa: {self.check_capa.get()}  |  Linha: {self.check_linha.get()}  |  Manivela: {self.check_manivela.get()}  |  Caixa: {self.check_caixa.get()}"
        c.setFont("Helvetica-Bold", 9)
        c.drawString(50, y_header, txt_acompanha)
        y_header -= 10
        c.setLineWidth(1)
        c.line(50, y_header, largura - 50, y_header)

        # --- TABELA DE ITENS POR EQUIPAMENTO ---
        y = y_header - 20
        item_global = 1

        for idx_eq, eq in enumerate(equipamentos_pdf, start=1):
            if y < 170:
                c.showPage()
                y = altura - 50

            c.setFillColorRGB(0.93, 0.95, 0.98)
            c.rect(50, y - 12, largura - 100, 16, stroke=0, fill=1)
            c.setFillColorRGB(0, 0, 0)
            c.setFont("Helvetica-Bold", 10)
            c.drawString(55, y - 2, f"EQUIPAMENTO {idx_eq}: {eq['equipamento'] or '-'}")
            y -= 16

            c.setFont("Helvetica-Oblique", 9)
            defeito_linhas = _quebrar_linha(c, f"DEFEITO: {eq['defeito'] or '-'}", largura - 110, "Helvetica-Oblique", 9)
            for ln in defeito_linhas:
                c.drawString(55, y, ln)
                y -= 11

            c.setFont("Helvetica-Bold", 9)
            c.drawString(55, y, "ITEM")
            c.drawString(90, y, "DESCRIÇÃO DOS SERVIÇOS / PEÇAS")
            c.drawString(350, y, "QTD")
            c.drawString(410, y, "V. UNIT")
            c.drawRightString(largura - 55, y, "V. TOTAL")
            y -= 4
            c.line(50, y, largura - 50, y)
            y -= 14
            c.setFont("Helvetica", 9)

            if not eq["itens"]:
                c.drawString(90, y, "Sem peças/serviços lançados para este equipamento.")
                y -= 14
            else:
                for item in eq["itens"]:
                    if y < 150:
                        c.showPage()
                        y = altura - 50
                        c.setFont("Helvetica-Bold", 9)
                        c.drawString(55, y, f"EQUIPAMENTO {idx_eq} (continuação)")
                        y -= 12
                        c.drawString(55, y, "ITEM")
                        c.drawString(90, y, "DESCRIÇÃO DOS SERVIÇOS / PEÇAS")
                        c.drawString(350, y, "QTD")
                        c.drawString(410, y, "V. UNIT")
                        c.drawRightString(largura - 55, y, "V. TOTAL")
                        y -= 4
                        c.line(50, y, largura - 50, y)
                        y -= 14
                        c.setFont("Helvetica", 9)
                    desc_linhas = _quebrar_linha(c, str(item[0]), 255, "Helvetica", 9)
                    status_item = self._normalizar_status_item(item[4] if len(item) > 4 else "ATIVO")
                    c.drawString(55, y, str(item_global))
                    if status_item == "REPROVADO":
                        c.setFillColorRGB(0.74, 0.12, 0.12)
                    c.drawString(90, y, desc_linhas[0])
                    for dl in desc_linhas[1:]:
                        y -= 11
                        c.drawString(90, y, dl)
                    c.drawString(350, y, str(item[1]))
                    c.drawString(410, y, formatar_monetario(item[2]))
                    valor_total_item = self._parse_valor(item[1], default=0.0) * self._parse_valor(item[2], default=0.0)
                    if status_item == "REPROVADO":
                        c.drawRightString(largura - 55, y, "REPROVADO")
                        c.setFillColorRGB(0, 0, 0)
                    else:
                        c.drawRightString(largura - 55, y, formatar_monetario(valor_total_item))
                    c.setDash(1, 2)
                    c.setLineWidth(0.5)
                    c.line(50, y - 4, largura - 50, y - 4)
                    c.setDash([])
                    y -= 16
                    item_global += 1

            c.setFont("Helvetica-Bold", 9)
            c.drawRightString(largura - 150, y, f"SUBTOTAL EQUIP. {idx_eq}:")
            c.drawRightString(largura - 55, y, formatar_monetario(eq["total"]))
            y -= 18

        # --- RESUMO FINANCEIRO ---
        y_fin = y - 8
        if y_fin < 180:
            c.showPage()
            y_fin = altura - 100

        c.setLineWidth(1)
        c.line(largura - 250, y_fin + 15, largura - 50, y_fin + 15)

        c.setFont("Helvetica", 10)
        financeiro = [
            ("SUBTOTAL ITENS:", soma_itens),
            ("OPCIONAL:", v_opc),
            ("FRETE:", v_fre),
            ("DESCONTO:", -v_desc),
            ("TOTAL GERAL:", total_geral),
        ]

        for i, (label, valor) in enumerate(financeiro):
            c.drawRightString(largura - 150, y_fin, label)
            c.drawRightString(largura - 55, y_fin, formatar_monetario(valor))
            if i < len(financeiro) - 1:
                y_fin -= 15

        y_fin -= 20

        forma_pagamento = self._normalizar_forma_pagamento(condicao_pagamento) if eh_os else None
        prazos_unicos = [p for p in dict.fromkeys([str(eq.get("prazo", "")).strip() for eq in equipamentos_pdf]) if p]
        prazo_documento = "Conforme itens" if len(prazos_unicos) > 1 else (prazos_unicos[0] if prazos_unicos else self.txt_prazo.get().strip())

        # --- INFORMAÇÕES DE PAGAMENTO ---
        y_pag = y_fin - 40
        c.setFont("Helvetica-Bold", 10)
        if eh_os:
            c.drawString(50, y_pag, "CONDIÇÕES DA ORDEM DE SERVIÇO:")
            y_pag -= 15
            c.setFont("Helvetica", 9)

            sinal_persistido = float(dados.get("sinal", 0.0) or 0.0) if isinstance(dados, dict) else 0.0
            if sinal_persistido <= 0 and forma_pagamento == "manual" and getattr(self, "sinal_manual_val", 0.0) > 0:
                sinal_persistido = float(self.sinal_manual_val)
            tem_recebimento_persistido = sinal_persistido > 0 or total_recebido_fluxo > 0

            for metodo_lanc, valor_lanc in recebimentos_agrupados:
                c.drawString(50, y_pag, f"{metodo_lanc}: {formatar_monetario(valor_lanc)}")
                y_pag -= 15
            if recebimentos_agrupados:
                c.drawString(50, y_pag, f"TOTAL RECEBIDO: {formatar_monetario(total_recebido_fluxo)}")
                y_pag -= 15

            y_condicoes = y_pag
            if forma_pagamento == "100%_total":
                c.drawString(50, y_pag, f"VALOR TOTAL: {formatar_monetario(total_geral)}")
                y_pag -= 15
                c.drawString(50, y_pag, "STATUS: PAGO")
                y_pag -= 15
            elif forma_pagamento == "100%_entrega":
                c.drawString(50, y_pag, f"VALOR TOTAL: {formatar_monetario(total_geral)}")
                y_pag -= 15
                c.drawString(50, y_pag, "PAGAMENTO TOTAL NA ENTREGA")
                y_pag -= 15
            else:
                if tem_recebimento_persistido:
                    valor_sinal = sinal_persistido
                else:
                    valor_sinal = OSCalculator.calcular_sinal_por_forma(total_geral, forma_pagamento)
                if total_recebido_fluxo > 0:
                    saldo_restante = max(0.0, total_geral - total_recebido_fluxo)
                else:
                    saldo_restante = max(0.0, total_geral - valor_sinal)
                c.drawString(50, y_pag, f"SINAL RECEBIDO: {formatar_monetario(valor_sinal)}")
                y_pag -= 15
                c.drawString(50, y_pag, f"SALDO RESTANTE: {formatar_monetario(saldo_restante)}")
                y_pag -= 15
                if saldo_restante == 0 and total_geral > 0:
                    c.drawString(50, y_pag, "STATUS: PAGO")
                    y_pag -= 15

            c.drawRightString(largura - 50, y_condicoes, "PRAZO:")
            c.setFont("Helvetica-Bold", 10)
            c.drawRightString(largura - 50, y_condicoes - 15, prazo_documento)
            c.setFont("Helvetica", 9)
            y_pag -= 15

            aprovacao = manutencao_preventiva.get("aprovacao", {}) if isinstance(manutencao_preventiva, dict) else {}
            manutencao = manutencao_preventiva.get("manutencao", {}) if isinstance(manutencao_preventiva, dict) else {}

            if aprovacao:
                data_hora_aprovacao = str(aprovacao.get("data_hora", "") or data_hora_aprovacao_historico or "").strip()
                if data_hora_aprovacao:
                    try:
                        data_hora_aprovacao = datetime.strptime(
                            data_hora_aprovacao, "%Y-%m-%d %H:%M:%S"
                        ).strftime("%d/%m/%Y %H:%M:%S")
                    except ValueError:
                        pass
                    c.drawString(50, y_pag, f"APROVAÇÃO DO CLIENTE: {data_hora_aprovacao}")
                    y_pag -= 14
                canal_aprovacao = {
                    "whatsapp": "WhatsApp",
                    "telefone": "Telefone",
                    "presencial": "Presencialmente",
                    "presencialmente": "Presencialmente",
                }.get(str(aprovacao.get("canal", "") or "").strip().lower())
                if canal_aprovacao:
                    c.drawString(50, y_pag, f"CANAL DA APROVAÇÃO: {canal_aprovacao}")
                    y_pag -= 14

            tipo_int = str(manutencao.get("tipo_intervalo", "")) if isinstance(manutencao, dict) else ""
            if tipo_int and tipo_int != "sem_recomendacao":
                c.setFont("Helvetica-Bold", 10)
                c.drawString(50, y_pag, "MANUTENÇÃO PREVENTIVA RECOMENDADA:")
                y_pag -= 15
                c.setFont("Helvetica", 9)

                meses_int = manutencao.get("meses")
                intervalo_label = {
                    "3_meses": "Revisão recomendada em 3 meses",
                    "6_meses": "Revisão recomendada em 6 meses",
                    "12_meses": "Revisão recomendada em 12 meses",
                    "personalizado": f"Revisão recomendada em {meses_int} meses",
                }.get(tipo_int)

                if intervalo_label:
                    c.drawString(50, y_pag, intervalo_label)
                    y_pag -= 15

            y_pag -= 12
        else:
            blocos_obs = []
            for i, eq in enumerate(equipamentos_pdf, start=1):
                obs_eq = str(eq.get("obs", "")).strip()
                if obs_eq:
                    blocos_obs.append(f"Equip. {i} ({eq.get('equipamento') or '-'}): {obs_eq}")
            obs_texto = " | ".join(blocos_obs) if blocos_obs else self.txt_obs.get("1.0", "end-1c").strip()
            prazo_texto = prazo_documento
            c.setFont("Helvetica-Bold", 10)
            c.drawString(50, y_pag + 15, "OBSERVAÇÃO:")
            c.setFont("Helvetica", 9)
            obs_linhas = _quebrar_linha(c, obs_texto, largura - 230, "Helvetica", 9)
            y_obs = y_pag
            for ln in obs_linhas:
                c.drawString(50, y_obs, ln)
                y_obs -= 12
            c.drawRightString(largura - 50, y_pag + 15, "PRAZO:")
            c.setFont("Helvetica-Bold", 10)
            c.drawRightString(largura - 50, y_pag, prazo_texto)
            y_pag = min(y_obs, y_pag - 20)

        # --- TERMOS E RODAPÉ ---
        if eh_os:
            termos = [
                "1. GARANTIA: 90 dias conforme Art. 26 do CDC para serviços e peças substituídas.",
                "2. MAU USO: A garantia não cobre danos por quedas, humidade ou abertura por terceiros.",
                "3. ABANDONO: Equipamentos não retirados em 90 dias serão vendidos para custear despesas.",
                "4. PAGAMENTO: Aceitamos Cartões de Crédito/Débito (Taxas da operadora por conta do cliente)."
            ]
        else:
            termos = [
                "1. VALIDADE: Este orçamento pode ser revisto caso haja alteração de peças ou serviços necessários.",
                "2. APROVAÇÃO: A execução do serviço começa após confirmação do cliente.",
                "3. ABANDONO: Equipamentos não retirados em 90 dias serão vendidos para custear despesas.",
                "4. GARANTIA: 90 dias conforme Art. 26 do CDC após aprovação e execução do serviço.",
            ]

        altura_termos = 14 + (len(termos) * 10)
        altura_assinaturas = 56
        altura_rodape = 56
        margem_minima = 24
        espaco_necessario = altura_termos + altura_assinaturas + altura_rodape + margem_minima

        if y_pag < espaco_necessario:
            c.showPage()
            y_pag = altura - 120
            c.setFont("Helvetica-Bold", 9)
            c.drawString(50, y_pag + 14, "CONTINUAÇÃO - TERMOS E ASSINATURAS")

        y_termo = y_pag - 20
        c.setFont("Helvetica-Bold", 9)
        c.drawString(50, y_termo, "TERMO DE GARANTIA E CONDIÇÕES:" if eh_os else "TERMOS GERAIS:")
        c.setFont("Helvetica", 7.5)
        for linha in termos:
            y_termo -= 10
            c.drawString(50, y_termo, linha)

        y_ass = max(92, y_termo - 42)
        c.setLineWidth(1)
        c.line(70, y_ass, 240, y_ass)
        c.line(largura - 240, y_ass, largura - 70, y_ass)
        c.setFont("Helvetica", 8)
        c.drawCentredString(155, y_ass - 12, "ASSINATURA DO CLIENTE")
        c.drawCentredString(largura - 155, y_ass - 12, "ASSINATURA DA OFICINA")

        c.setFont("Helvetica-BoldOblique", 8)
        rodape = "ORDEM DE SERVIÇO GERADA E AUTORIZADA PARA EXECUÇÃO." if eh_os else "ORÇAMENTO SUJEITO À APROVAÇÃO DO CLIENTE."
        c.drawCentredString(largura/2, 42, rodape)
        c.drawCentredString(largura/2, 30, "OBRIGADO PELA PREFERÊNCIA! A SUA CONFIANÇA É A NOSSA MELHOR ISCA.")
        
        c.save()


if __name__ == "__main__":
    # _finalizar_instancias_anteriores_tela_os()
    inicializar_banco() # <--- Garante a criação da tabela configuracoes
    app = ctk.CTk()
    app.withdraw()
    FrmOS(app)
    print('INICIANDO INTERFACE', flush=True)
    app.mainloop()
