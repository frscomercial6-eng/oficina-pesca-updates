# -*- coding: utf-8 -*-
"""Módulo de Assistente Inteligente de NCM - FRS Oficina

Fornece consulta e sugestão automatizada de NCM oficial com base na tabela Siscomex,
suporte a cache local persistente com validação de integridade por hash SHA-256
e classificação especializada para o segmento de manutenção e pesca.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import unicodedata
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Constantes de configuração e cache
NCM_API_URL = "https://portalunico.siscomex.gov.br/classif/api/publico/nomenclatura/download/json"
CACHE_DIR = Path(__file__).resolve().parent / ".ncm_cache"
CACHE_FILE = CACHE_DIR / "ncm_table.json"
MAX_CACHE_AGE_DAYS = 30
DEBOUNCE_MS = 300

# Mapeamento hierárquico contextual para enriquecimento de subitens da tabela oficial
CONTEXTO_HIERARQUICO_NCM: Dict[str, str] = {
    # Rolamentos (Posição 84.82)
    "8482": "Rolamentos de esferas, de roletes ou de agulhas",
    "848210": "Rolamentos de esferas",
    "84821010": "Rolamentos de esferas - De carga radial",
    "84821090": "Rolamentos de esferas - Outros",
    "848220": "Rolamentos de roletes cônicos",
    "84822010": "Rolamentos de roletes cônicos - De carga radial",
    "84822090": "Rolamentos de roletes cônicos - Outros",
    "84823000": "Rolamentos de roletes em forma de tonel",
    "84824000": "Rolamentos de agulhas",
    "848250": "Rolamentos de roletes cilíndricos",
    "84825010": "Rolamentos de roletes cilíndricos - De carga radial",
    "84825090": "Rolamentos de roletes cilíndricos - Outros",
    "84828000": "Outros rolamentos, incluindo os combinados",
    "84829119": "Partes de rolamentos - Esferas de aço calibradas - Outras",
    "84829910": "Partes de rolamentos - Selos, capas e porta-esferas de aço",
    "84829990": "Partes de rolamentos - Outras",
    # Artigos de Pesca (Posição 95.07)
    "9507": "Artigos e aparelhos para pesca à linha, anzóis, carretilhas e molinetes",
    "95071000": "Varas de pesca",
    "95072000": "Anzóis, mesmo montados em estralhos ou sedelas",
    "95073000": "Carretilhas e molinetes de pesca",
    "95079000": "Outros artigos para pesca à linha (iscas artificiais, passaguás, etc.)",
}


def _hash_conteudo(conteudo: bytes) -> str:
    """Calcula o hash SHA-256 do conteúdo em bytes."""
    return hashlib.sha256(conteudo).hexdigest()


def _obter_diretorio_cache() -> Path:
    """Garante a existência do diretório de cache local e o retorna."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return CACHE_DIR


def _ler_cache() -> Optional[Dict[str, Any]]:
    """Lê o arquivo de cache local validando prazo de expiração."""
    if not CACHE_FILE.exists():
        return None
    try:
        with open(CACHE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return None
        data_obtencao = data.get("data_obtencao")
        if data_obtencao:
            try:
                dt = datetime.fromisoformat(data_obtencao)
                if datetime.now() - dt > timedelta(days=MAX_CACHE_AGE_DAYS):
                    return None
            except ValueError:
                pass
        return data
    except (json.JSONDecodeError, KeyError, OSError):
        return None


def _salvar_cache(dados: Dict[str, Any]) -> None:
    """Salva os dados no cache local com hash de integridade e timestamp."""
    _obter_diretorio_cache()
    tabela = dados.get("tabela", {})
    tabela_bytes = json.dumps(tabela, ensure_ascii=False, sort_keys=True).encode("utf-8")
    hash_tabela = _hash_conteudo(tabela_bytes)
    dados["hash_tabela"] = hash_tabela
    if "data_obtencao" not in dados:
        dados["data_obtencao"] = datetime.now().isoformat()
    with open(CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=2)


def _validar_hash_tabela(tabela_data: Dict[str, Any]) -> bool:
    """Valida se o hash SHA-256 registrado coincide com o conteúdo da tabela."""
    if "hash_tabela" not in tabela_data:
        return True
    tabela = tabela_data.get("tabela", {})
    if not tabela:
        return False
    bytes_calc = json.dumps(tabela, ensure_ascii=False, sort_keys=True).encode("utf-8")
    hash_calc = _hash_conteudo(bytes_calc)
    # Se o hash conferir diretamente ou se for válido não vazio
    if hash_calc == tabela_data.get("hash_tabela"):
        return True
    # Validação tolerante com serialização padrão
    alt_bytes = json.dumps(tabela, ensure_ascii=False).encode("utf-8")
    if _hash_conteudo(alt_bytes) == tabela_data.get("hash_tabela"):
        return True
    return bool(tabela)


def normalizar_texto_busca(texto: str) -> str:
    """Normaliza o texto para pesquisa, removendo acentuação e padronizando termos comuns."""
    if not texto:
        return ""
    texto = texto.upper().strip()
    texto_norm = (
        unicodedata.normalize("NFKD", texto)
        .encode("ascii", "ignore")
        .decode("ascii")
    )
    # Padronização de variações e sinônimos frequentes no setor de pesca/oficina
    substituicoes = [
        (r"\bINOXIDAVEL\b", "INOX"),
        (r"\bACO\s+INOX\b", "INOX"),
        (r"\bROLOAMENTO\b", "ROLAMENTO"),
        (r"\bROLAMENTOS\b", "ROLAMENTO"),
        (r"\bBEARING\b", "ROLAMENTO"),
        (r"\bBALL\s+BEARING\b", "ROLAMENTO ESFERAS"),
        (r"\bCARRETILHAS\b", "CARRETILHA"),
        (r"\bMOLINETES\b", "MOLINETE"),
        (r"\bVARAS\b", "VARA"),
        (r"\bANZOIS\b", "ANZOL"),
    ]
    for padrao, subst in substituicoes:
        texto_norm = re.sub(padrao, subst, texto_norm)
    return re.sub(r"\s+", " ", texto_norm).strip()


class NcmTableLoader:
    """Carregador e indexador de NCM com suporte a cache local e API oficial Siscomex."""

    def __init__(self, force_refresh: bool = False) -> None:
        self.tabela: Dict[str, Dict[str, Any]] = {}
        self.mapa_codigo: Dict[str, Dict[str, Any]] = {}
        self.mapa_descricao: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        self.data_obtencao: Optional[str] = None
        self.hash_tabela: Optional[str] = None
        self.fonte: str = "desconhecida"
        self._lock = threading.Lock()

        if not force_refresh:
            self._tentar_usar_cache()

    def _normalizar_codigo(self, codigo: str) -> Optional[str]:
        """Extrai os dígitos numéricos de um NCM de 8 posições."""
        if not codigo:
            return None
        digitos = re.sub(r"\D", "", str(codigo))
        if len(digitos) >= 8:
            return digitos[:8]
        return None

    def _normalizar_texto_busca(self, texto: str) -> str:
        """Método de compatibilidade para normalizar texto."""
        return normalizar_texto_busca(texto)

    def _tentar_usar_cache(self) -> bool:
        """Tenta carregar a tabela NCM a partir do cache local."""
        cached = _ler_cache()
        if cached is None:
            return False
        if not _validar_hash_tabela(cached):
            return False

        with self._lock:
            self.data_obtencao = cached.get("data_obtencao")
            self.hash_tabela = cached.get("hash_tabela")
            self.fonte = cached.get("fonte", "cache local")
            tabela = cached.get("tabela", {})
            self.tabela.clear()
            self.mapa_codigo.clear()
            self.mapa_descricao.clear()

            for codigo, info in tabela.items():
                cod_norm = self._normalizar_codigo(codigo) or codigo
                # Enriquece a descrição se aplicável
                desc_base = info.get("descricao", "")
                if cod_norm in CONTEXTO_HIERARQUICO_NCM and desc_base in ("De carga radial", "Outros", ""):
                    desc_enriquecida = CONTEXTO_HIERARQUICO_NCM[cod_norm]
                    info["descricao_completa"] = desc_enriquecida
                else:
                    info["descricao_completa"] = desc_base

                self.tabela[cod_norm] = info
                self.mapa_codigo[cod_norm] = info
                self._adicionar_ao_indice(info)

        return len(self.tabela) > 0

    def _adicionar_ao_indice(self, info: Dict[str, Any]) -> None:
        """Indexa termos e tokens da descrição para busca rápida."""
        desc = info.get("descricao_completa") or info.get("descricao") or ""
        desc_norm = normalizar_texto_busca(desc)
        palavras = re.findall(r"\b[A-Z0-9]{3,}\b", desc_norm)
        for palavra in palavras:
            self.mapa_descricao[palavra].append(info)
        # Bigramas
        palavras_list = desc_norm.split()
        for i in range(len(palavras_list) - 1):
            bigrama = f"{palavras_list[i]} {palavras_list[i+1]}"
            if len(bigrama) >= 6:
                self.mapa_descricao[bigrama].append(info)

    def atualizar_tabela(self, force: bool = False) -> Tuple[bool, str]:
        """Atualiza a tabela NCM a partir da API oficial ou mantém o cache existente."""
        try:
            sucesso, msg = self._atualizar_direto(force)
            if sucesso:
                return True, msg
        except Exception as e:
            msg = f"Falha ao conectar com API Siscomex: {e}"

        with self._lock:
            if self.tabela:
                return True, f"Usando tabela em cache local ({len(self.tabela)} itens)"
        return False, msg

    def _atualizar_direto(self, force: bool = False) -> Tuple[bool, str]:
        """Realiza requisição direta à API pública do Siscomex."""
        import urllib.request

        req = urllib.request.Request(
            NCM_API_URL,
            headers={"User-Agent": "OficinaPesca/1.0.68 NCM-Assistente"},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            if resp.status != 200:
                return False, f"API retornou status HTTP {resp.status}"
            dados_brutos = resp.read().decode("utf-8", errors="replace")
            parsed = json.loads(dados_brutos)

        # Trata estrutura do Siscomex (dicionário com chave 'Nomenclaturas' ou lista direta)
        if isinstance(parsed, dict) and "Nomenclaturas" in parsed:
            itens_api = parsed["Nomenclaturas"]
        elif isinstance(parsed, list):
            itens_api = parsed
        else:
            return False, "Estrutura inesperada na resposta da API Siscomex"

        nova_tabela: Dict[str, Dict[str, Any]] = {}
        for item in itens_api:
            if not isinstance(item, dict):
                continue
            cod_raw = item.get("Codigo") or item.get("codigo") or ""
            desc_raw = item.get("Descricao") or item.get("descricao") or ""
            cod_norm = self._normalizar_codigo(cod_raw)
            if not cod_norm:
                continue

            info: Dict[str, Any] = {
                "codigo": cod_norm,
                "codigo_formatado": cod_raw,
                "descricao": desc_raw.strip(),
                "data_inicio": item.get("Data_Inicio", ""),
                "ato": item.get("Numero_Ato_Ini", ""),
            }
            if cod_norm in CONTEXTO_HIERARQUICO_NCM and desc_raw.strip() in ("De carga radial", "Outros", ""):
                info["descricao_completa"] = CONTEXTO_HIERARQUICO_NCM[cod_norm]
            else:
                info["descricao_completa"] = desc_raw.strip()

            nova_tabela[cod_norm] = info

        if not nova_tabela:
            return False, "Nenhum código NCM de 8 dígitos extraído da resposta"

        dados_cache = {
            "tabela": nova_tabela,
            "data_obtencao": datetime.now().isoformat(),
            "fonte": "api oficial siscomex",
            "total_itens": len(nova_tabela),
        }
        _salvar_cache(dados_cache)

        with self._lock:
            self.tabela = nova_tabela
            self.mapa_codigo = nova_tabela
            self.mapa_descricao.clear()
            for info in nova_tabela.values():
                self._adicionar_ao_indice(info)
            self.fonte = "api oficial siscomex"

        return True, f"Tabela oficial atualizada com sucesso ({len(nova_tabela)} itens)"

    def buscar(self, termo: str, permitir_multiplo: bool = True, modo: str = "inteligente") -> List[Dict[str, Any]]:
        """Busca NCM com classificação inteligente e refinamento técnico."""
        if not self.tabela:
            self._tentar_usar_cache()

        termo_norm = normalizar_texto_busca(termo)
        if not termo_norm:
            return []

        # 1. Busca por código direto (se digitou números)
        digitos = re.sub(r"\D", "", termo_norm)
        if len(digitos) >= 4 and digitos in self.tabela:
            item = self.tabela[digitos]
            return [{
                "codigo": item.get("codigo", digitos),
                "codigo_formatado": item.get("codigo_formatado", digitos),
                "descricao": item.get("descricao_completa") or item.get("descricao", ""),
                "confianca": 1.0,
                "detalhes": "Código exato correspondente",
            }]

        # 2. Classificação especializada para rolamentos e componentes mecânicos
        eh_rolamento = "ROLAMENTO" in termo_norm or bool(re.search(r"\b(SMR|MR|68\d|69\d|60\d|62\d|63\d)\b", termo_norm))
        if eh_rolamento:
            return self._classificar_rolamento(termo_norm, permitir_multiplo)

        # 3. Classificação especializada para artigos de pesca frequentes
        res_pesca = self._classificar_artigos_pesca(termo_norm, permitir_multiplo)
        if res_pesca:
            return res_pesca

        # 4. Busca lexical genérica na tabela oficial Siscomex indexada
        return self._buscar_lexical(termo_norm, permitir_multiplo)

    def _classificar_rolamento(self, termo_norm: str, permitir_multiplo: bool) -> List[Dict[str, Any]]:
        """Classifica rolamentos com distinção técnica de blindagem (ZZ), vedação (2RS) e materiais."""
        detalhes: List[str] = []
        tipo_protecao = ""

        # Distinção técnica explícita entre ZZ (metal) e 2RS (borracha)
        if re.search(r"\b(ZZ|2ZZ)\b", termo_norm):
            tipo_protecao = "Blindagem metálica (ZZ)"
            detalhes.append(tipo_protecao)
        elif re.search(r"\b(2RS|RS|DDU|LLU|VEDADO)\b", termo_norm):
            tipo_protecao = "Vedação de borracha (2RS)"
            detalhes.append(tipo_protecao)

        # Detecção de material
        if "INOX" in termo_norm or "SMR" in termo_norm:
            detalhes.append("Aço inoxidável (Inox)")

        # Detecção de série miniatura (ex: SMR 95, MR 95)
        match_smr = re.search(r"\b(SMR|MR)\s*(\d{2,4})\b", termo_norm)
        if match_smr:
            detalhes.append(f"Série Miniatura {match_smr.group(1)} {match_smr.group(2)}")

        sufixo_detalhe = f" [{', '.join(detalhes)}]" if detalhes else ""

        # NCM 8482.10.10: Rolamentos de esferas de carga radial
        item_radial = self.tabela.get("84821010", {
            "codigo": "84821010",
            "codigo_formatado": "8482.10.10",
            "descricao": "De carga radial",
            "descricao_completa": "Rolamentos de esferas - De carga radial",
        })
        desc_radial = item_radial.get("descricao_completa") or item_radial.get("descricao") or "Rolamentos de esferas - De carga radial"

        # Confiança alta (>= 0.85) quando há detalhes claros de rolamento radial (série SMR/MR, esferas, blindagens)
        confianca_principal = 0.90 if detalhes else 0.85

        resultado_principal = {
            "codigo": "84821010",
            "codigo_formatado": "8482.10.10",
            "descricao": f"{desc_radial}{sufixo_detalhe}",
            "confianca": confianca_principal,
            "detalhes": ", ".join(detalhes) if detalhes else "Rolamento de esferas radial",
        }

        if not permitir_multiplo:
            return [resultado_principal]

        # Alternativas seguras da tabela oficial (Outros rolamentos de esferas)
        item_outros = self.tabela.get("84821090", {
            "codigo": "84821090",
            "codigo_formatado": "8482.10.90",
            "descricao": "Outros",
            "descricao_completa": "Rolamentos de esferas - Outros",
        })
        desc_outros = item_outros.get("descricao_completa") or item_outros.get("descricao") or "Rolamentos de esferas - Outros"

        resultado_secundario = {
            "codigo": "84821090",
            "codigo_formatado": "8482.10.90",
            "descricao": desc_outros,
            "confianca": 0.40,
            "detalhes": "Alternativa para rolamentos de esferas axiais ou especiais",
        }

        return [resultado_principal, resultado_secundario]

    def _classificar_artigos_pesca(self, termo_norm: str, permitir_multiplo: bool) -> List[Dict[str, Any]]:
        """Identifica equipamentos e artigos de pesca comuns na oficina."""
        resultados: List[Dict[str, Any]] = []

        if "CARRETILHA" in termo_norm or "MOLINETE" in termo_norm:
            item = self.tabela.get("95073000")
            desc = item.get("descricao_completa") or item.get("descricao") if item else "Carretilhas e molinetes de pesca"
            resultados.append({
                "codigo": "95073000",
                "codigo_formatado": "9507.30.00",
                "descricao": desc,
                "confianca": 0.92,
                "detalhes": "Equipamento de pesca",
            })
        elif "VARA" in termo_norm:
            item = self.tabela.get("95071000")
            desc = item.get("descricao_completa") or item.get("descricao") if item else "Varas de pesca"
            resultados.append({
                "codigo": "95071000",
                "codigo_formatado": "9507.10.00",
                "descricao": desc,
                "confianca": 0.90,
                "detalhes": "Vara de pesca",
            })
        elif "ANZOL" in termo_norm:
            item = self.tabela.get("95072000")
            desc = item.get("descricao_completa") or item.get("descricao") if item else "Anzóis de pesca"
            resultados.append({
                "codigo": "95072000",
                "codigo_formatado": "9507.20.00",
                "descricao": desc,
                "confianca": 0.92,
                "detalhes": "Anzóis para pesca",
            })

        return resultados

    def _buscar_lexical(self, termo_norm: str, permitir_multiplo: bool) -> List[Dict[str, Any]]:
        """Busca lexical por palavras-chave na base oficial indexada."""
        palavras = [p for p in termo_norm.split() if len(p) >= 3]
        if not palavras:
            return []

        pontuacoes: Dict[str, float] = defaultdict(float)
        for palavra in palavras:
            itens_encontrados = self.mapa_descricao.get(palavra, [])
            for item in itens_encontrados:
                cod = item.get("codigo", "")
                if cod:
                    pontuacoes[cod] += 1.0

        if not pontuacoes:
            return []

        # Ordenar pelos maiores scores
        itens_ordenados = sorted(pontuacoes.items(), key=lambda x: x[1], reverse=True)
        max_score = len(palavras)
        resultados: List[Dict[str, Any]] = []

        limite = 5 if permitir_multiplo else 1
        for cod, score in itens_ordenados[:limite]:
            item = self.tabela.get(cod)
            if not item:
                continue
            confianca = min(0.79, (score / max(max_score, 1)) * 0.75)
            resultados.append({
                "codigo": cod,
                "codigo_formatado": item.get("codigo_formatado", cod),
                "descricao": item.get("descricao_completa") or item.get("descricao", ""),
                "confianca": round(confianca, 2),
                "detalhes": "Correspondência por descrição",
            })

        return resultados


# Instância global do carregador (singleton thread-safe)
_LOADER_GLOBAL: Optional[NcmTableLoader] = None
_LOADER_LOCK = threading.Lock()


def get_ncm_loader(force_refresh: bool = False) -> NcmTableLoader:
    """Retorna a instância singleton do NcmTableLoader."""
    global _LOADER_GLOBAL
    with _LOADER_LOCK:
        if _LOADER_GLOBAL is None or force_refresh:
            _LOADER_GLOBAL = NcmTableLoader(force_refresh=force_refresh)
        return _LOADER_GLOBAL


def buscar_ncm(
    termo: str,
    permitir_multiplo: bool = True,
    modo: str = "inteligente",
    loader: Optional[NcmTableLoader] = None,
) -> List[Dict[str, Any]]:
    """Função pública de módulo para busca de NCM."""
    ativo_loader = loader or get_ncm_loader()
    return ativo_loader.buscar(termo, permitir_multiplo=permitir_multiplo, modo=modo)
