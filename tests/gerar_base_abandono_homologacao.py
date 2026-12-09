# -*- coding: utf-8 -*-
"""Gera uma base de dados ISOLADA para homologação do módulo de abandono.

NÃO toca no banco de produção. Usa a variável de ambiente OFP_DB_PATH para
apontar o SQLite para um arquivo exclusivo, e cria o schema via
config.inicializar_banco().

Cenários reproduzidos (dias efetivos determinísticos via
marco_inicio_ultimo_periodo = NULL e dias_efetivos_acumulados = <valor exato>):

  OS_TESTE_01  -> 74  dias efetivos (antes do marco 75)
  OS_TESTE_02  -> 75  dias efetivos (alcança AVISO_75)
  OS_TESTE_03  -> 90  dias efetivos (alcança ALERTA_90)
  OS_TESTE_04  -> 105 dias efetivos
  OS_TESTE_05  -> 120 dias efetivos
  OS_TESTE_06  -> 135 dias efetivos
  OS_TESTE_07  -> 150 dias efetivos
  OS_TESTE_08  -> 165 dias efetivos
  OS_TESTE_09  -> 180 dias efetivos, aguardando decisão de destinação
               (NÃO encerrado administrativamente)
  OS_TESTE_10  -> prorrogação ativa de 30 dias (contagem pausada em 60 dias)
  OS_TESTE_11  -> prorrogação vencida, contagem retomada (acumulado 80)
  OS_TESTE_12  -> duas prorrogações sucessivas
  OS_TESTE_13  -> encerrada administrativamente, dossiê PDF gravado
  OS_TESTE_14  -> vários equipamentos na mesma O.S. (acompanhamento único)

Uso:
    set OFP_DB_PATH=<caminho do banco isolado>
    python tests/gerar_base_abandono_homologacao.py

Ou defina OFP_DB_PATH dentro deste script (variável CAMINHO_BANCO_ISOLADO).
"""

from __future__ import annotations

import os
import sys
import sqlite3
from datetime import datetime, timedelta, timezone

# ---------------------------------------------------------------------------
# 1. Aponta para um banco ISOLADO ANTES de importar config / serviço.
#    Isso garante que get_db_connection() e inicializar_banco() usem o
#    arquivo de teste e nunca o banco de produção.
# ---------------------------------------------------------------------------
PASTA_ISOLADA = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "_isolado"
)
os.makedirs(PASTA_ISOLADA, exist_ok=True)
CAMINHO_BANCO_ISOLADO = os.path.join(PASTA_ISOLADA, "banco_teste_abandono.db")

os.environ["OFP_DB_PATH"] = CAMINHO_BANCO_ISOLADO

# Garante que a raiz do projeto esteja no path (script está em tests/).
RAIZ_PROJETO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if RAIZ_PROJETO not in sys.path:
    sys.path.insert(0, RAIZ_PROJETO)

# Remove módulos já carregados para forçar recarga com o novo OFP_DB_PATH.
for mod in ("config", "core.acompanhamento_os_service", "core.os_repository"):
    sys.modules.pop(mod, None)

import config  # noqa: E402  (get_db_connection lerá OFP_DB_PATH)
from core.acompanhamento_os_service import (  # noqa: E402
    criar_acompanhamento_os,
    registrar_prorrogacao,
    encerrar_prorrogacao,
    encerrar_acompanhamento_administrativo,
)  # noqa: F841  (importações oficiais; usadas indiretamente)

# Re-import limpo das funções necessárias
from config import get_db_connection, inicializar_banco  # noqa: E402
from core.os_repository import (  # noqa: E402
    registrar_historico_os,
    obter_status_os,
)

AGORA = datetime.now().astimezone()


def iso(dt: datetime) -> str:
    return dt.isoformat()


def agora_iso() -> str:
    return iso(AGORA)


# ---------------------------------------------------------------------------
# 2. Cria o schema completo no banco isolado.
# ---------------------------------------------------------------------------
if os.path.exists(CAMINHO_BANCO_ISOLADO):
    os.remove(CAMINHO_BANCO_ISOLADO)

inicializar_banco()
print(f"[OK] Banco isolado criado: {CAMINHO_BANCO_ISOLADO}")


def executar(sql, params=()):
    with get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(sql, params)
        conn.commit()
        return cur


def registrar_evento(os_id, acao, detalhes):
    """Registra evento no histórico usando cursor ativo (contorna o bug de
    get_db_connection() ser um gerador quando chamado sem cursor)."""
    with get_db_connection() as conn:
        cur = conn.cursor()
        registrar_historico_os(
            os_id=int(os_id),
            status_novo=obter_status_os(int(os_id)) or "",
            acao=acao,
            usuario="teste_homologacao",
            status_anterior=None,
            detalhes=detalhes,
            dados_adicionais=None,
            manutencao_preventiva=None,
            cursor=cur,
        )
        conn.commit()


def inserir_cliente(cliente_id, nome, telefone):
    executar(
        """
        INSERT OR IGNORE INTO clientes
        (id, nome, telefone, email, cpf_cnpj, cep, rua, numero, bairro,
         cidade, estado, data_cadastro)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            cliente_id,
            nome,
            telefone,
            "",
            f"TESTE-{cliente_id}",
            "00000-000",
            "Rua Teste",
            "000",
            "Bairro Teste",
            "Cidade Teste",
            "TT",
            agora_iso(),
        ),
    )


def inserir_os(os_id, cliente, telefone, equipamento, defeito, status="FINALIZADO"):
    """Insere um registro em orcamentos_aguardo (a O.S. em si)."""
    executar(
        """
        INSERT OR IGNORE INTO orcamentos_aguardo
        (id, cliente, telefone_cliente_whatsapp, equipamento, defeito,
         valor_total, sinal, saldo, status, data, itens_detalhes,
         dados_adicionais, status_entrega, data_finalizacao, data_entrega)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            os_id,
            cliente,
            telefone,
            equipamento,
            defeito,
            0.0,
            0.0,
            0.0,
            status,
            agora_iso(),
            "[]",
            None,
            "ENTREGUE",
            agora_iso(),
            agora_iso(),
        ),
    )


def criar_acompanhamento_teste(
    os_id, cliente, telefone, dias_efetivos, etapa="primeira",
    encerrado=False, destino=None, caminho_pdf=None, marco=None,
):
    """Cria acompanhamento com controle total dos dias efetivos.

    Quando marco is None, calcular_dias_efetivos() retorna exatamente
    dias_efetivos (acumulado), sem depender do relógio do sistema.
    """
    inserir_os(os_id, cliente, telefone, "Equipamento Teste", "Defeito teste")
    inserir_cliente(os_id, cliente, telefone)

    # Acompanhamento (usa a função oficial).
    criar_acompanhamento_os(
        os_id=int(os_id),
        cliente=cliente,
        telefone=telefone,
        data_entrada_fisica=iso(AGORA - timedelta(days=30)),
        entrada_exata=1,
        pendente_validacao=0,
        usuario="teste_homologacao",
    )

    # Ajusta dias efetivos de forma determinística.
    with get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            UPDATE acompanhamento_os
            SET dias_efetivos_acumulados = ?,
                marco_inicio_ultimo_periodo = ?,
                etapa = ?,
                data_ultima_alteracao = ?
            WHERE os_id = ?
            """,
            (
                int(dias_efetivos),
                iso(marco) if marco is not None else None,
                etapa,
                agora_iso(),
                int(os_id),
            ),
        )
        if encerrado:
            cur.execute(
                """
                UPDATE acompanhamento_os
                SET etapa = 'concluida',
                    destino_decisao = ?,
                    data_encerramento_administrativo = ?,
                    caminho_pdf_dossie = ?,
                    data_ultima_alteracao = ?
                WHERE os_id = ?
                """,
                (
                    destino or "DESTINACAO_TESTE",
                    agora_iso(),
                    caminho_pdf or r"C:\temp\dossie_teste_os.pdf",
                    agora_iso(),
                    int(os_id),
                ),
            )
        conn.commit()

    # Histórico coerente.
    registrar_evento(
        int(os_id),
        "ENTRADA_FISICA",
        "Entrada física registrada (homologação abandono).",
    )
    if encerrado:
        registrar_evento(
            int(os_id),
            "ENCERRAMENTO_ADMINISTRATIVO",
            f"Encerrado administrativamente (destino: {destino}).",
        )


# ---------------------------------------------------------------------------
# 3. Cenários de dias efetivos (marco None => acumulado exato e determinístico)
# ---------------------------------------------------------------------------
cenarios_dias = [
    (1001, "CLIENTE TESTE 01", "(11) 9000-0001", 74, "primeira", False),
    (1002, "CLIENTE TESTE 02", "(11) 9000-0002", 75, "primeira", False),
    (1003, "CLIENTE TESTE 03", "(11) 9000-0003", 90, "segunda", False),
    (1004, "CLIENTE TESTE 04", "(11) 9000-0004", 105, "segunda", False),
    (1005, "CLIENTE TESTE 05", "(11) 9000-0005", 120, "segunda", False),
    (1006, "CLIENTE TESTE 06", "(11) 9000-0006", 135, "segunda", False),
    (1007, "CLIENTE TESTE 07", "(11) 9000-0007", 150, "segunda", False),
    (1008, "CLIENTE TESTE 08", "(11) 9000-0008", 165, "segunda", False),
    (1009, "CLIENTE TESTE 09", "(11) 9000-0009", 180, "segunda", False),
]
for os_id, cliente, fone, dias, etapa, _ in cenarios_dias:
    criar_acompanhamento_teste(
        os_id=os_id,
        cliente=cliente,
        telefone=fone,
        dias_efetivos=dias,
        etapa=etapa,
        encerrado=False,
    )
print("[OK] Cenários de dias efetivos criados (74..180). OS 1009 ativa, aguardando destinação.")

# ---------------------------------------------------------------------------
# 4. Prorrogação ativa de 30 dias (OS_TESTE_10) - contagem pausada em 60 dias
# ---------------------------------------------------------------------------
os_id = 1010
criar_acompanhamento_teste(
    os_id=os_id,
    cliente="CLIENTE TESTE 10",
    telefone="(11) 9000-0010",
    dias_efetivos=60,
    etapa="segunda",
)
# Registra prorrogação ativa (usa a função oficial, que define pausa cobrindo AGORA).
prorrogacao_id = registrar_prorrogacao(
    os_id=int(os_id),
    contato_data_hora=agora_iso(),
    justificativa="Cliente solicitou mais prazo para retirada (homologação).",
    prazo_concedido_dias_corridos=30,
    responsavel="teste_homologacao",
    usuario="teste_homologacao",
)
print(f"[OK] Prorrogação ativa (30 dias) criada na OS {os_id} (id={prorrogacao_id}).")

# ---------------------------------------------------------------------------
# 5. Prorrogação vencida, contagem retomada (OS_TESTE_11) - acumulado 80 dias
# ---------------------------------------------------------------------------
os_id = 1011
criar_acompanhamento_teste(
    os_id=os_id,
    cliente="CLIENTE TESTE 11",
    telefone="(11) 9000-0011",
    dias_efetivos=80,
    etapa="segunda",
)
# Prorrogação já vencida: pausa no passado, contagem retomada em AGORA.
inicio_pausa = AGORA - timedelta(days=45)
fim_pausa = AGORA - timedelta(days=15)  # já venceu
with get_db_connection() as conn:
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO prorrogacao_os
        (os_id, contato_data_hora, justificativa, prazo_concedido_dias_corridos,
         data_inicio_pausa, data_fim_pausa, data_limite,
         dias_efetivos_no_inicio_da_pausa, responsavel, situacao)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'vencida')
        """,
        (
            int(os_id),
            iso(inicio_pausa),
            "Prorrogação de 30 dias já encerrada (homologação).",
            30,
            iso(inicio_pausa),
            iso(fim_pausa),
            iso(fim_pausa),
            80,
            "teste_homologacao",
        ),
    )
    # Retoma contagem: acumulado = 80, marco = agora.
    cur.execute(
        """
        UPDATE acompanhamento_os
        SET dias_efetivos_acumulados = 80,
            marco_inicio_ultimo_periodo = ?,
            etapa = 'segunda',
            data_ultima_alteracao = ?
        WHERE os_id = ?
        """,
        (agora_iso(), agora_iso(), int(os_id)),
    )
    conn.commit()
registrar_evento(
    int(os_id),
    "PRORROGACAO_VENCIDA",
    "Prorrogação de 30 dias encerrada como vencida; contagem retomada em 80 dias.",
)
print(f"[OK] Prorrogação vencida criada na OS {os_id} (contagem retomada em 80 dias).")

# ---------------------------------------------------------------------------
# 6. Duas prorrogações sucessivas (OS_TESTE_12)
# ---------------------------------------------------------------------------
os_id = 1012
criar_acompanhamento_teste(
    os_id=os_id,
    cliente="CLIENTE TESTE 12",
    telefone="(11) 9000-0012",
    dias_efetivos=70,
    etapa="segunda",
)
# Primeira prorrogação (ativa, cobre AGORA) de 15 dias via função oficial.
p1 = registrar_prorrogacao(
    os_id=int(os_id),
    contato_data_hora=agora_iso(),
    justificativa="Primeira prorrogação concedida (homologação).",
    prazo_concedido_dias_corridos=15,
    responsavel="teste_homologacao",
    usuario="teste_homologacao",
)
# Segunda prorrogação (ativa, encadeada): começa após o vencimento da primeira
# (AGORA + 15 dias) e vai até AGORA + 45 dias (30 dias). Sem sobreposição,
# sem dupla subtração de dias. Inserida diretamente na tabela prorrogacao_os
# (documentado abaixo) porque registrar_prorrogacao() sempre usa _agora() como
# início da pausa, não permitindo datas futuras customizadas.
# Tabelas/campos utilizados:
#   prorrogacao_os: os_id, contato_data_hora, justificativa,
#                   prazo_concedido_dias_corridos, data_inicio_pausa,
#                   data_fim_pausa, data_limite,
#                   dias_efetivos_no_inicio_da_pausa, responsavel, situacao
#   acompanhamento_os: dias_efetivos_acumulados, marco_inicio_ultimo_periodo,
#                      etapa, usuario_ultima_alteracao, data_ultima_alteracao
#   historico_os: os_id, status_novo, acao, usuario, status_anterior,
#                 detalhes, dados_adicionais, manutencao_preventiva
inicio_p2 = AGORA + timedelta(days=15)
fim_p2 = AGORA + timedelta(days=45)
with get_db_connection() as conn:
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO prorrogacao_os
        (os_id, contato_data_hora, justificativa, prazo_concedido_dias_corridos,
         data_inicio_pausa, data_fim_pausa, data_limite,
         dias_efetivos_no_inicio_da_pausa, responsavel, situacao)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'ativa')
        """,
        (
            int(os_id),
            iso(inicio_p2),
            "Segunda prorrogação sucessiva concedida (homologação).",
            30,
            iso(inicio_p2),
            iso(fim_p2),
            iso(fim_p2),
            70,
            "teste_homologacao",
        ),
    )
    cur.execute(
        """
        UPDATE acompanhamento_os
        SET dias_efetivos_acumulados = 70,
            marco_inicio_ultimo_periodo = NULL,
            etapa = 'segunda',
            usuario_ultima_alteracao = ?,
            data_ultima_alteracao = ?
        WHERE os_id = ?
        """,
        ("teste_homologacao", agora_iso(), int(os_id)),
    )
    registrar_historico_os(
        os_id=int(os_id),
        status_novo=obter_status_os(int(os_id)) or "",
        acao="PRORROGACAO_REGISTRADA",
        usuario="teste_homologacao",
        status_anterior=None,
        detalhes="Segunda prorrogação sucessiva de 30 dias corridos registrada (inicia após o vencimento da primeira).",
        dados_adicionais=None,
        manutencao_preventiva=None,
        cursor=cur,
    )
    conn.commit()
print(
    f"[OK] Duas prorrogações sucessivas (encadeadas) na OS {os_id} "
    f"(primeira id={p1} via serviço; segunda via tabela prorrogacao_os)."
)

# ---------------------------------------------------------------------------
# 7. Vários equipamentos na mesma O.S. (OS_TESTE_14) - acompanhamento único
# ---------------------------------------------------------------------------
os_id = 1014
inserir_cliente(os_id, "CLIENTE TESTE 14 (VÁRIOS EQUIPAMENTOS)", "(11) 9000-0014")
equipamentos = [
    ("MOTOR DE POPA 40HP", "Não acelera"),
    ("SONAR DE BORDO", "Sem imagem"),
    ("BOMBA DE BOMBordo", "Vazando"),
]
for equip, defeito in equipamentos:
    executar(
        """
        INSERT OR IGNORE INTO orcamentos_aguardo
        (id, cliente, telefone_cliente_whatsapp, equipamento, defeito,
         valor_total, sinal, saldo, status, data, itens_detalhes,
         dados_adicionais, status_entrega, data_finalizacao, data_entrega)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            os_id,
            "CLIENTE TESTE 14 (VÁRIOS EQUIPAMENTOS)",
            "(11) 9000-0014",
            equip,
            defeito,
            0.0,
            0.0,
            0.0,
            "FINALIZADO",
            agora_iso(),
            "[]",
            None,
            "ENTREGUE",
            agora_iso(),
            agora_iso(),
        ),
    )
criar_acompanhamento_teste(
    os_id=os_id,
    cliente="CLIENTE TESTE 14 (VÁRIOS EQUIPAMENTOS)",
    telefone="(11) 9000-0014",
    dias_efetivos=50,
    etapa="primeira",
)
print(f"[OK] OS {os_id} com {len(equipamentos)} equipamentos e acompanhamento único.")

# ---------------------------------------------------------------------------
# 8. O.S. encerrada administrativamente, com dossiê PDF gravado e persistido
# ---------------------------------------------------------------------------
os_id = 1015
# Cria um PDF mínimo válido fisicamente no diretório isolado (para comprovar
# que o caminho do dossiê aponta para um arquivo existente).
pdf_minimo = (
    b"%PDF-1.4\n"
    b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
    b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
    b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>\nendobj\n"
    b"xref\n0 4\n0000000000 65535 f \n"
    b"0000000009 00000 n \n0000000058 00000 n \n0000000115 00000 n \n"
    b"trailer\n<< /Size 4 /Root 1 0 R >>\nstartxref\n179\n%%EOF\n"
)
caminho_pdf_teste = os.path.join(PASTA_ISOLADA, f"dossie_teste_os_{os_id}.pdf")
with open(caminho_pdf_teste, "wb") as f:
    f.write(pdf_minimo)

inserir_cliente(os_id, "CLIENTE TESTE 15 (ENCERRADO)", "(11) 9000-0015")
inserir_os(os_id, "CLIENTE TESTE 15 (ENCERRADO)", "(11) 9000-0015", "Equipamento Teste", "Defeito teste")
criar_acompanhamento_teste(
    os_id=os_id,
    cliente="CLIENTE TESTE 15 (ENCERRADO)",
    telefone="(11) 9000-0015",
    dias_efetivos=180,
    etapa="concluida",
    encerrado=False,  # será encerrado via função oficial abaixo
)
# Encerra administrativamente via função oficial, persistindo o caminho do PDF.
encerrar_ok = encerrar_acompanhamento_administrativo(
    os_id=int(os_id),
    destino_decisao="DESTINACAO_ENCERRADA_TESTE",
    usuario="teste_homologacao",
    caminho_pdf_dossie=caminho_pdf_teste,
    destino_executada=0,
)
registrar_evento(
    int(os_id),
    "ENCERRAMENTO_ADMINISTRATIVO",
    f"Encerrado administrativamente (destino: DESTINACAO_ENCERRADA_TESTE). PDF: {caminho_pdf_teste}",
)
print(
    f"[OK] OS {os_id} encerrada administrativamente (sucesso={encerrar_ok}) "
    f"com dossiê PDF gravado em {caminho_pdf_teste}."
)

print()
print("=" * 60)
print("BASE DE TESTE GERADA COM SUCESSO")
print("=" * 60)
print(f"Caminho do banco: {CAMINHO_BANCO_ISOLADO}")
print("")
print("Para executar a aplicação com esta base:")
print(f'    set OFP_DB_PATH="{CAMINHO_BANCO_ISOLADO}"')
print("    python abrir_sistema.py")
print("")
print("O banco de produção (banco_oficina.db / oficina.db) NÃO foi modificado.")
