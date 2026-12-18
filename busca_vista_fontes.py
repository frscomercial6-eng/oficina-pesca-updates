"""Descoberta limitada de documentos em índices técnicos públicos."""
from __future__ import annotations

import concurrent.futures
import heapq
import html
import itertools
import logging
import re
import threading
import time
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from urllib.parse import unquote, urljoin, urlparse

import busca_vista_catalogo as catalogo

logger = logging.getLogger(__name__)


_FONTES_GRUPO_JOGA = (
    ("Grupo Jogá", "https://www.grupojoga.com.br/"),
    ("Grupo Jogá", "https://www.grupojoga.com.br/sitemap.xml"),
    ("Jogá", "https://jogaoficial.grupojoga.com.br/"),
    ("Saint", "https://saintoficial.grupojoga.com.br/"),
    ("Saint", "https://www.saintoficial.com.br/"),
    ("Juninho Pesca (loja independente)", "https://www.juninhopesca.com.br/categoria/pesca/carretilhas-e-protetores"),
)

FONTES_INICIAIS = {
    "DAIWA": (
        ("Daiwa USA", "https://daiwa.us/pages/parts-diagram-owners-manuals"),
        ("Daiwa USA", "https://daiwa.us/pages/light-tackle-spin-reel-schematics"),
        ("Daiwa USA", "https://daiwa.us/pages/saltwater-spinning-reel-schematics"),
        ("Daiwa USA", "https://daiwa.us/pages/fly-reel-schematics"),
        ("Daiwa USA", "https://daiwa.us/pages/spincast-reel-schematics"),
        ("Daiwa USA", "https://daiwa.us/pages/old-schematics"),
    ),
    "KASTKING": (("KastKing", "https://kastking.com/pages/manuals-schematics"),),
    "MARURI": (
        ("Maruri", "https://marurifishing.com.py/catalogos"),
        ("Maruri Brasil", "https://maruri.com.br/acessorios/pecas"),
        ("Maruri Brasil", "https://maruri.com.br/carretilhas"),
        ("Maruri Peças Carretilha", "https://marurifishing.com.py/categoria/pecas-carretilha"),
        ("Maruri Manutenção Molinetes", "https://marurifishing.com.py/categoria/manutencao"),
    ),
    "ALBATROZ": (
        ("Albatroz Fishing", "https://www.albatrozfishing.com.br/categoria-produtos/carretilhas/"),
        ("Albatroz Fishing", "https://www.albatrozfishing.com.br/categoria-produtos/molinete/"),
        ("Albatroz Fishing For Seven", "https://www.albatrozfishing.com.br/categoria-produtos/carretilha-for-seven/"),
        ("Albatroz Fishing For Seven", "https://www.albatrozfishing.com.br/categoria-produtos/molinete-for-seven/"),
    ),
    "PENN": (("Penn", "https://www.pennfishing.com/pages/schematics"),),
    "OKUMA": (
        ("Okuma Brasil", "https://www.okumafishing.com.br/assistencia-tecnica"),
        ("Okuma", "https://www.okumafishing.com/Templates/att/"),
    ),
    "ABU GARCIA": (
        ("Abu Garcia", "https://www.abugarcia.com/pages/performance-parts"),
        ("Abu Garcia Australia", "https://abugarcia-fishing.com.au/abu-garcia-reel-schematics/"),
    ),
    "SHIMANO": (
        ("Shimano", "https://fishshop.shimano.com/collections/all-parts"),
        ("Shimano", "https://fishshop.shimano.com/collections/spinning-reels-parts"),
    ),
    "JOGA": _FONTES_GRUPO_JOGA + (("Jogá (endereço histórico)", "https://joga.com.br/manuais/"),),
    "JOGÁ": _FONTES_GRUPO_JOGA + (("Jogá (endereço histórico)", "https://joga.com.br/manuais/"),),
    "SAINT PLUS": _FONTES_GRUPO_JOGA + (("Jogá / Saint Plus (endereço histórico)", "https://joga.com.br/manuais/"),),
    "SAINT": _FONTES_GRUPO_JOGA + (("Jogá / Saint Plus (endereço histórico)", "https://joga.com.br/manuais/"),),
}
_CACHE_PAGINAS = {}
_CACHE_LOCK = threading.Lock()
_VALIDADE_CACHE = 300.0
_LIMITE_CACHE = 24


def limpar_cache_fontes():
    with _CACHE_LOCK:
        _CACHE_PAGINAS.clear()


def _obter_pagina(url, buscar_html):
    with _CACHE_LOCK:
        entrada = _CACHE_PAGINAS.get(url)
        if entrada and time.monotonic() - entrada[0] < _VALIDADE_CACHE:
            return entrada[1]
    pagina = buscar_html(url)
    visivel = re.sub(r"<(script|style|noscript)\b[^>]*>.*?</\1>", " ", pagina, flags=re.I | re.S)
    visivel = html.unescape(re.sub(r"<[^>]*>", " ", visivel))
    if (not pagina or not re.search(r"<(?:html|a|urlset|sitemapindex)\b", pagina, re.I)
            or re.search(r"captcha|verify you are human|unusual traffic|robot check|sign in to continue", visivel, re.I)):
        raise ValueError("Página vazia ou exige verificação/login")
    with _CACHE_LOCK:
        if len(_CACHE_PAGINAS) >= _LIMITE_CACHE:
            _CACHE_PAGINAS.pop(next(iter(_CACHE_PAGINAS)))
        _CACHE_PAGINAS[url] = (time.monotonic(), pagina)
    return pagina


class _Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.anchor = None
        self.product = ""
        self.in_product = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "li":
            self.product = ""
        if tag == "span" and "product_text" in attrs.get("class", "").split():
            self.in_product = True
            self.product = ""
        if tag == "a" and attrs.get("href"):
            self.anchor = [attrs["href"], []]
        if tag == "img":
            if self.anchor:
                self.anchor[1].append(attrs.get("alt", ""))
            if attrs.get("src"):
                self.links.append((attrs["src"], attrs.get("alt", "")))

    def handle_data(self, data):
        if self.in_product:
            self.product += data
        if self.anchor:
            self.anchor[1].append(data)

    def handle_endtag(self, tag):
        if tag == "span" and self.in_product:
            self.in_product = False
        if tag == "a" and self.anchor:
            href, fragments = self.anchor
            titulo = re.sub(r"\s+", " ", " ".join(fragments)).strip()
            if self.product and catalogo._norm(titulo) in {"download pdf", "baixar", "download"}:
                titulo = re.sub(r"\s+", " ", self.product).strip()
            self.links.append((href, titulo))
            self.anchor = None


def _tokens(texto):
    texto = catalogo._norm(texto)
    palavras = re.sub(r"(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])", " ", texto).split()
    romanos = {"i": "1", "ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6"}
    return [romanos.get(palavra, palavra) for palavra in palavras]


def _corresponde(modelo, nome):
    procurados = _tokens(modelo)
    palavras = _tokens(nome)
    if not procurados:
        return False
    indice = 0
    for palavra in palavras:
        if indice < len(procurados) and palavra == procurados[indice]:
            indice += 1
    return indice == len(procurados)


def ler_indice(html, pagina, fonte, fabricante, modelo, dominios_permitidos=None):
    if re.search(r"<(?:urlset|sitemapindex)\b", html, re.I):
        if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", html, re.I):
            raise ValueError("Mapa do site contém declaração XML não permitida.")
        raiz = ET.fromstring(html)
        links = [(elemento.text or "", "") for elemento in raiz.iter()
                 if elemento.tag.split("}")[-1] == "loc"]
    else:
        parser = _Links()
        parser.feed(html)
        links = parser.links
    documentos, paginas = [], []
    host = urlparse(pagina).hostname
    dominios = set(dominios_permitidos or ()) | {host, "cdn.shopify.com"}
    for href, titulo in links:
        url = urljoin(pagina, href)
        partes = urlparse(url)
        if partes.scheme != "https" or not partes.hostname:
            continue
        caminho = unquote(partes.path)
        extensao = caminho.rsplit(".", 1)[-1].lower() if "." in caminho else ""
        nome_arquivo = re.sub(r"\.[^.]+$", "", caminho.rsplit("/", 1)[-1]).replace("_", " ")
        nome = titulo
        if not nome or nome.lower().endswith(".pdf") or catalogo._norm(nome) in {"download", "download pdf", "baixar"}:
            nome = nome_arquivo
        if extensao in {"pdf", "jpg", "jpeg", "png", "svg"}:
            if partes.hostname not in dominios:
                continue
            if extensao != "pdf" and not re.search(r"schematic|diagram|exploded|vista.explodida", nome + " " + caminho, re.I):
                continue
            if not _corresponde(modelo, nome):
                continue
            documentos.append({
                "fabricante": fabricante, "familia": modelo, "nome": nome,
                "codigo": catalogo.codigo_da_variacao(nome), "pdf_url": url,
                "fonte": fonte, "origem_url": pagina, "verificado": False,
                "tipo_documento": "pdf" if extensao == "pdf" else ("svg" if extensao == "svg" else "imagem"),
                "identificacao_exata": _tokens(nome) == _tokens(modelo) == _tokens(nome_arquivo),
            })
        elif (partes.hostname in dominios and partes.hostname != "cdn.shopify.com"
              and not partes.fragment and (not partes.query or re.fullmatch(r"page=\d+", partes.query, re.I))):
            caminho_norm = catalogo._norm(unquote(partes.path))
            produto = bool(re.search(r"(?:^|/)(?:p|produto|product|products)/", partes.path, re.I))
            indice = bool(re.search(
                r"schematic|diagram|manual|catalog|pecas|parts|carretilha|molinete|reel|categor|sitemap",
                caminho_norm, re.I,
            ))
            if (partes.path != urlparse(pagina).path or partes.query) and (
                    (produto and (_corresponde(modelo, caminho_norm) or _corresponde(modelo, titulo)))
                    or (indice and not produto)):
                paginas.append(url)
    paginas = list(dict.fromkeys(paginas))
    paginas.sort(key=lambda url: (
        not _corresponde(modelo, unquote(urlparse(url).path)),
        not bool(re.search(r"schematic|diagram|manual|explod", url, re.I)),
    ))
    return documentos, paginas


def _maruri_slug(modelo: str) -> str:
    """Converte nome do modelo para slug usado nas URLs da Maruri.

    Ex.: 'MONTANA' -> 'montana'
         'BLACK PIRA BG 400' -> 'black-pira-bg-400'
         'KAWANA 6 BG' -> 'kawana-6-bg'
    """
    s = modelo.lower().strip()
    # Substituir espaços e underscores por hífens
    s = re.sub(r"[\s_]+", "-", s)
    # Remover caracteres não alfanuméricos exceto hífen
    s = re.sub(r"[^a-z0-9\-]", "", s)
    # Colapsar múltiplos hífens
    s = re.sub(r"-+", "-", s)
    return s.strip("-")


def _maruri_urls_produto(modelo: str) -> list[str]:
    """Gera URLs possíveis de página de produto Maruri para o modelo.

    Tenta tanto a versão carretilha quanto molinete.
    """
    slug = _maruri_slug(modelo)
    if not slug:
        return []
    base = "https://marurifishing.com.py/produto/"
    return [
        f"{base}pecas-carretilha-{slug}",
        f"{base}pecas-mol-{slug}",
        f"{base}pecas-{slug}",  # fallback genérico
    ]


# ============================================================================
# MARURI CATÁLOGO DINÂMICO OFICIAL
# ============================================================================

_MARURI_CATALOGO_CACHE = {}
_MARURI_CATALOGO_CACHE_LOCK = threading.Lock()
_MARURI_CATALOGO_TTL = 3600.0  # 1 hora

# Padrões de acessórios/itens não-equipamento para filtrar
_MARURI_ACESSORIOS_PADROES = (
    r"lubrificante", r"kit\s+lubri", r"\b[oó]leo\b", r"graxa",
    r"manivela", r"passador", r"rolamento", r"anti.reverso",
    r"protetor", r"capinha", r"capa\s+de", r"pano\s+para",
    r"garra", r"traxx", r"vara\s+telesc", r"kit\s+garra",
    r"ferramenta", r"chave", r"alicate", r"suporte",
    r"joker\s+mini",  # Joker Mini é acessório/peça, não equipamento completo
    r"^rolamento", r"^kit\s", r"^pano\s", r"^manivelas",
)

# Padrões que indicam equipamento completo (carretilha ou molinete)
_MARURI_EQUIPAMENTO_PADROES = (
    r"^pe[cç]as\s+(?:carretilha|molinete|mol\.)",
    r"^pe[cç]as\s+[a-z]+",  # Peças MODELO
)


def _maruri_eh_acessorio(nome: str) -> bool:
    """Verifica se o nome corresponde a um acessório/peça avulsa, não equipamento completo."""
    nome_lower = nome.lower()
    for padrao in _MARURI_ACESSORIOS_PADROES:
        if re.search(padrao, nome_lower):
            return True
    return False


def _maruri_classificar_tipo(nome: str, url: str) -> str:
    """Classifica o equipamento como 'carretilha' ou 'molinete' baseado no nome e URL."""
    nome_lower = nome.lower()
    url_lower = url.lower()

    # Verificar pela URL primeiro (mais confiável)
    if "pecas-carretilha-" in url_lower or "/pecas-carretilha" in url_lower:
        return "carretilha"
    if "pecas-mol-" in url_lower or "pecas-molinete-" in url_lower or "/pecas-mol" in url_lower:
        return "molinete"

    # Verificar pelo nome
    if re.search(r"\bcarretilha\b", nome_lower):
        return "carretilha"
    if re.search(r"\bmolinete\b|\bmol\.\b", nome_lower):
        return "molinete"

    # Fallback: se contém "PEÇAS CARRETILHA" no nome original
    if "PEÇAS CARRETILHA" in nome.upper() or "PECAS CARRETILHA" in nome.upper():
        return "carretilha"
    if "PEÇAS MOLINETE" in nome.upper() or "PEÇAS MOL." in nome.upper():
        return "molinete"

    return "desconhecido"


def _maruri_extrair_nome_limpo(nome_bruto: str) -> str:
    """Limpa o nome do produto removendo prefixos como 'PEÇAS CARRETILHA', 'PEÇAS MOLINETE', etc."""
    nome = nome_bruto.strip()

    # Remover prefixos comuns
    prefixos = (
        "PEÇAS CARRETILHA ", "PECAS CARRETILHA ",
        "PEÇAS MOLINETE ", "PECAS MOLINETE ",
        "PEÇAS MOL. ", "PECAS MOL. ",
        "Peças Carretilha ", "Peças Molinete ", "Peças Mol. ",
        "Peças carretilha ", "Peças molinete ", "Peças mol. ",
    )
    for prefixo in prefixos:
        if nome.upper().startswith(prefixo.upper()):
            nome = nome[len(prefixo):]
            break

    return nome.strip()


def _maruri_parsear_categoria(html: str, categoria_tipo: str) -> list[dict]:
    """Extrai produtos de uma página de categoria Maruri.

    Args:
        html: HTML da página da categoria
        categoria_tipo: 'carretilha' ou 'manutencao' (para contexto)

    Returns:
        Lista de dicionários com: nome, url, tipo, categoria_origem
    """
    from html.parser import HTMLParser
    from urllib.parse import urljoin

    class MaruriCategoriaParser(HTMLParser):
        def __init__(self, base_url):
            super().__init__(convert_charrefs=True)
            self.base_url = base_url
            self.links = []  # URLs de produtos encontrados

        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if tag == "a" and attrs.get("href"):
                href = attrs["href"]
                if "/produto/" in href:
                    resolved = urljoin(self.base_url, href)
                    self.links.append(resolved)

    # Parsear HTML para extrair todas as URLs de produtos
    parser = MaruriCategoriaParser("https://marurifishing.com.py/")
    parser.feed(html)

    # Processar cada URL: extrair nome do slug da URL
    produtos = []
    seen_urls = set()

    for link_url in parser.links:
        # Pular URLs duplicadas
        if link_url in seen_urls:
            continue
        seen_urls.add(link_url)

        # Extrair nome do slug da URL
        # URLs seguem padrão: /produto/pecas-carretilha-{modelo} ou /produto/pecas-mol-{modelo} etc.
        slug = link_url.rsplit("/", 1)[-1]
        # Remover prefixos conhecidos
        url_lower = link_url.lower()
        for prefixo in ("pecas-carretilha-", "pecas-mol-", "pecas-molinete-", "pecas-para-molinete-", "pecas-"):
            if slug.startswith(prefixo):
                slug = slug[len(prefixo):]
                break

        # Converter slug para nome legível com capitalização correta
        nome_limpo = _maruri_slug_para_nome(slug)

        # Filtrar acessórios conhecidos pelos slugs
        slug_lower = slug.lower()
        if _maruri_eh_acessorio_slug(slug_lower):
            continue

        # Classificar tipo baseado na URL
        tipo = "desconhecido"
        if "pecas-carretilha-" in url_lower:
            tipo = "carretilha"
        elif "pecas-mol-" in url_lower or "pecas-molinete-" in url_lower:
            tipo = "molinete"
        elif "pecas-para-molinete-" in url_lower:
            tipo = "molinete"

        # Correção: "pecas-para-molinete-steel-steel" está na categoria carretilha mas é molinete
        if "para-molinete" in slug_lower:
            tipo = "molinete"

        # Fallback pela categoria
        if tipo == "desconhecido":
            if categoria_tipo == "carretilha":
                tipo = "carretilha"
            elif categoria_tipo == "manutencao":
                tipo = "molinete"

        # Validação: nome mínimo
        if len(nome_limpo) < 3:
            continue

        # Filtrar molinetes que apareceram na categoria de carretilhas
        if categoria_tipo == "carretilha" and tipo == "molinete":
            continue

        # Filtrar "Para Molinete Steel Steel" da categoria carretilhas (já pego acima mas por segurança)
        if categoria_tipo == "carretilha" and "para-molinete" in slug_lower:
            continue

        produtos.append({
            "nome_original": nome_limpo,
            "nome": nome_limpo,
            "url": link_url,
            "tipo": tipo,
            "categoria_origem": categoria_tipo,
        })

    return produtos


def _maruri_slug_para_nome(slug: str) -> str:
    """Converte slug da URL Maruri para nome legível com capitalização correta.

    Regras:
    - Palavras comuns em minúsculo: 'e', 'ou', 'de', 'da', 'do', 'para', 'com'
    - Siglas técnicas em maiúsculo: BG, L/V, SS, etc.
    - Casos especiais conhecidos
    """
    # Casos especiais conhecidos
    casos_especiais = {
        "black-pira-bg-400": "Black Pira BG 400",
        "brahva-7000": "Brahva 7000",
        "nexus-l-e-v": "Nexus L/V",
        "joker-2000-e-3000": "Joker 2000 e 3000",
        "joker-ss": "Joker SS",
        "lite-e-aventador": "Lite e Aventador",
    }
    slug_lower = slug.lower()
    if slug_lower in casos_especiais:
        return casos_especiais[slug_lower]

    # Converter slug para nome base
    nome = slug.replace("-", " ").replace("_", " ")

    # Tratar "l v" -> "L/V" antes de split
    nome = re.sub(r"\bl\s+v\b", "L/V", nome, flags=re.IGNORECASE)
    # Tratar "l/v" já presente
    nome = re.sub(r"\bl\s*/\s*v\b", "L/V", nome, flags=re.IGNORECASE)

    palavras = nome.split()

    # Palavras que ficam em minúsculo
    minusculas = {"e", "ou", "de", "da", "do", "para", "com", "em", "no", "na"}
    # Siglas que ficam em maiúsculo
    maiusculas = {"bg", "l/v", "ss", "dc", "hg", "xg", "pg", "mg", "sg", "dh", "sp", "sw", "ah", "rb", "lb"}

    resultado = []
    for palavra in palavras:
        palavra_lower = palavra.lower()
        if palavra_lower in maiusculas:
            resultado.append(palavra_lower.upper())
        elif palavra_lower in minusculas:
            resultado.append(palavra_lower)
        else:
            # Capitalizar primeira letra, resto minúsculo
            resultado.append(palavra.capitalize())

    return " ".join(resultado)


def _maruri_eh_acessorio_slug(slug: str) -> bool:
    """Verifica se o slug da URL corresponde a um acessório/peça avulsa."""
    acessorios_slugs = {
        "rolamento-anti-reverso-infinito-universal-para-carretilha-perfil-baixo-com-10-pinos-o-eixo-oco-dele",
        "kit-lubrificante-okuma-oleo-10g-graxa-30g-promocao-9-60",
        "passador-beg",
        "kit-garra-6000-vara-traxx-tx-s602m-1-161670",
        "manivelas-para-molinetes-diversos",
        "pano-para-vara-telescopica",
        "protetor-de-carretilha-okuma",
        "joker-mini",  # Joker Mini aparece como molinete mas é peça/acessório
    }
    # Verificação exata ou por prefixo
    if slug in acessorios_slugs:
        return True
    # Padrões genéricos
    for padrao in ("lubrificante", "oleo", "graxa", "manivela", "passador",
                   "rolamento", "anti-reverso", "protetor", "capinha", "pano-para",
                   "garra", "traxx", "vara-telesc", "kit-garra", "ferramenta"):
        if padrao in slug:
            return True
    return False


def _maruri_obter_catalogo_categoria(url: str, buscar_html, tipo_categoria: str) -> list[dict]:
    """Obtém catálogo de uma categoria Maruri com cache."""
    global _MARURI_CATALOGO_CACHE

    with _MARURI_CATALOGO_CACHE_LOCK:
        entrada = _MARURI_CATALOGO_CACHE.get(url)
        if entrada and time.monotonic() - entrada["timestamp"] < _MARURI_CATALOGO_TTL:
            return entrada["produtos"]

    try:
        html = buscar_html(url)
        if not html:
            # Retornar cache antigo se existir, mesmo expirado
            with _MARURI_CATALOGO_CACHE_LOCK:
                entrada = _MARURI_CATALOGO_CACHE.get(url)
                if entrada:
                    return entrada["produtos"]
            return []

        produtos = _maruri_parsear_categoria(html, tipo_categoria)

        with _MARURI_CATALOGO_CACHE_LOCK:
            _MARURI_CATALOGO_CACHE[url] = {
                "timestamp": time.monotonic(),
                "produtos": produtos
            }

        return produtos
    except Exception:
        # Em caso de erro, retornar cache antigo se existir
        with _MARURI_CATALOGO_CACHE_LOCK:
            entrada = _MARURI_CATALOGO_CACHE.get(url)
            if entrada:
                return entrada["produtos"]
        return []


def maruri_obter_catalogo_completo(buscar_html) -> list[dict]:
    """Obtém catálogo completo Maruri (carretilhas + molinetes).

    Returns:
        Lista combinada de todos os produtos válidos.
    """
    urls_categorias = {
        "carretilha": "https://marurifishing.com.py/categoria/pecas-carretilha",
        "manutencao": "https://marurifishing.com.py/categoria/manutencao",
    }

    todos_produtos = []
    for tipo, url in urls_categorias.items():
        produtos = _maruri_obter_catalogo_categoria(url, buscar_html, tipo)
        todos_produtos.extend(produtos)

    return todos_produtos


def maruri_buscar_no_catalogo(modelo: str, buscar_html) -> list[dict]:
    """Busca um modelo específico no catálogo dinâmico Maruri.

    Returns:
        Lista de produtos que correspondem ao modelo (pode ser vazia).
    """
    catalogo_lista = maruri_obter_catalogo_completo(buscar_html)
    modelo_norm = catalogo._norm(modelo)

    resultados = []
    for prod in catalogo_lista:
        nome_norm = prod["nome"].lower()
        # Correspondência flexível
        if modelo_norm in nome_norm or nome_norm in modelo_norm:
            resultados.append(prod)
        # Também tentar correspondência por tokens
        elif _corresponde(modelo, prod["nome"]):
            resultados.append(prod)

    return resultados


# ============================================================================
# ALBATROZ FISHING CATÁLOGO DINÂMICO OFICIAL
# ============================================================================

_ALBATROZ_CATALOGO_CACHE = {}
_ALBATROZ_CATALOGO_CACHE_LOCK = threading.Lock()
_ALBATROZ_CATALOGO_TTL = 3600.0  # 1 hora

# Padrões de acessórios/itens não-equipamento para filtrar
_ALBATROZ_ACESSORIOS_PADROES = (
    r"lubrificante", r"kit\s+lubri", r"\b[oó]leo\b", r"graxa",
    r"manivela", r"passador", r"rolamento", r"anti.reverso",
    r"protetor", r"capinha", r"capa\s+de", r"pano\s+para",
    r"garra", r"traxx", r"vara\s+telesc", r"kit\s+garra",
    r"ferramenta", r"chave", r"alicate", r"suporte",
    r"alicate", r"balan[çc]a", r"pegador", r"sinalizador", r"boia",
    r"porta.varas", r"suporte.de.vara",
)

# URLs das categorias oficiais (atualizadas conforme estrutura atual do site)
_ALBATROZ_CATEGORIAS = {
    # For Seven
    "carretilha_for_seven": "https://www.albatrozfishing.com.br/categoria-produtos/carretilha-for-seven/",
    "molinete_for_seven": "https://www.albatrozfishing.com.br/categoria-produtos/molinete-for-seven/",
    # Carretilhas gerais
    "perfil_alto": "https://www.albatrozfishing.com.br/categoria-produtos/perfil-alto/",
    "perfil_baixo": "https://www.albatrozfishing.com.br/categoria-produtos/perfil-baixo/",
    # Molinetes gerais
    "spin_reel": "https://www.albatrozfishing.com.br/categoria-produtos/spin-reel/",
    "surf_cast": "https://www.albatrozfishing.com.br/categoria-produtos/surf-cast/",
    "ultralight": "https://www.albatrozfishing.com.br/categoria-produtos/ultralight/",
}


def _albatroz_eh_acessorio(nome: str) -> bool:
    """Verifica se o nome corresponde a um acessório/peça avulsa, não equipamento completo."""
    nome_lower = nome.lower()
    for padrao in _ALBATROZ_ACESSORIOS_PADROES:
        if re.search(padrao, nome_lower):
            return True
    return False


def _albatroz_classificar_tipo(nome: str, url: str, categoria_origem: str) -> str:
    """Classifica o equipamento como 'carretilha' ou 'molinete' baseado na categoria de origem e URL."""
    # A categoria de origem é a mais confiável
    if categoria_origem in ("carretilha", "carretilha_for_seven"):
        return "carretilha"
    if categoria_origem in ("molinete", "molinete_for_seven"):
        return "molinete"

    # Fallback pela URL
    url_lower = url.lower()
    if "carretilha" in url_lower:
        return "carretilha"
    if "molinete" in url_lower:
        return "molinete"

    return "desconhecido"


def _albatroz_slug_para_nome(slug: str) -> str:
    """Converte slug da URL Albatroz para nome legível com capitalização correta."""
    # Casos especiais conhecidos
    casos_especiais = {
        "baluartte-alu": "Baluartte Alu",
        "baluartte-competition": "Baluartte Competition",
        "baluartte-grafite": "Baluartte Grafite",
        "canario-aluminio": "Canario Aluminio",
        "canario-grafite": "Canario Grafite",
        "bravus-9000": "Bravus 9000",
        "bravus-9000-competition": "Bravus 9000 Competition",
        "carretilha-aquila-duo-4": "Carretilha Aquila Duo 4",
        "carretilha-aquila-duo-9": "Carretilha Aquila Duo 9",
        "carretilha-s22": "Carretilha S22",
        "krait-kg": "Krait KG",
        "eva-8": "EVA 8",
        "vektar": "Vektar",
    }
    slug_lower = slug.lower()
    if slug_lower in casos_especiais:
        return casos_especiais[slug_lower]

    # Converter slug para nome base
    nome = slug.replace("-", " ").replace("_", " ")
    palavras = nome.split()

    # Palavras que ficam em minúsculo
    minusculas = {"e", "ou", "de", "da", "do", "para", "com", "em", "no", "na"}
    # Siglas que ficam em maiúsculo
    maiusculas = {"kg", "s22", "f84", "for", "seven", "alu"}

    resultado = []
    for palavra in palavras:
        palavra_lower = palavra.lower()
        if palavra_lower in maiusculas:
            resultado.append(palavra_lower.upper())
        elif palavra_lower in minusculas:
            resultado.append(palavra_lower)
        else:
            # Capitalizar primeira letra, resto minúsculo
            resultado.append(palavra.capitalize())

    return " ".join(resultado)


def _albatroz_parsear_categoria(html: str, categoria_tipo: str) -> list[dict]:
    """Extrai produtos de uma página de categoria Albatroz.

    Args:
        html: HTML da página da categoria
        categoria_tipo: 'carretilha', 'molinete', 'carretilha_for_seven', 'molinete_for_seven'

    Returns:
        Lista de dicionários com: nome, url, tipo, categoria_origem
    """
    from html.parser import HTMLParser
    from urllib.parse import urljoin

    class AlbatrozCategoriaParser(HTMLParser):
        def __init__(self, base_url):
            super().__init__(convert_charrefs=True)
            self.base_url = base_url
            self.links = []

        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if tag == "a" and attrs.get("href"):
                href = attrs["href"]
                if "/produto/" in href:
                    resolved = urljoin(self.base_url, href)
                    self.links.append(resolved)

    # Parsear HTML para extrair todas as URLs de produtos
    parser = AlbatrozCategoriaParser("https://www.albatrozfishing.com.br/")
    parser.feed(html)

    # Processar cada URL: extrair nome do slug da URL
    produtos = []
    seen_urls = set()

    for link_url in parser.links:
        # Pular URLs duplicadas
        if link_url in seen_urls:
            continue
        seen_urls.add(link_url)

        # Extrair slug da URL (padrão: /produto/{slug}/)
        slug = link_url.rstrip("/").rsplit("/", 1)[-1]

        # Converter slug para nome legível
        nome_limpo = _albatroz_slug_para_nome(slug)

        # Filtrar acessórios conhecidos
        if _albatroz_eh_acessorio(nome_limpo):
            continue

        # Classificar tipo
        tipo = _albatroz_classificar_tipo(nome_limpo, link_url, categoria_tipo)

        # Validação: nome mínimo
        if len(nome_limpo) < 3:
            continue

        produtos.append({
            "nome": nome_limpo,
            "url": link_url,
            "tipo": tipo,
            "categoria_origem": categoria_tipo,
        })

    return produtos


def _albatroz_obter_catalogo_categoria(url: str, buscar_html, tipo_categoria: str, deadline: float, resultados_compartilhados: list = None, lock: threading.Lock = None, status_compartilhado: list = None) -> tuple[list[dict], str]:
    """Obtém catálogo de uma categoria Albatroz com cache e paginação completa.

    Args:
        url: URL base da categoria
        buscar_html: função para buscar HTML
        tipo_categoria: tipo da categoria
        deadline: timestamp absoluto (time.monotonic()) quando deve parar
        resultados_compartilhados: lista mutável para acumular produtos em tempo real
        lock: lock para sincronizar acesso aos resultados compartilhados
        status_compartilhado: lista para acumular status das categorias

    Returns:
        Tupla (lista_produtos, status) onde status é 'ok', 'timeout', 'erro', 'vazio'
    """
    global _ALBATROZ_CATALOGO_CACHE
    inicio = time.monotonic()
    paginas_consultadas = 0

    with _ALBATROZ_CATALOGO_CACHE_LOCK:
        entrada = _ALBATROZ_CATALOGO_CACHE.get(url)
        if entrada and time.monotonic() - entrada["timestamp"] < _ALBATROZ_CATALOGO_TTL:
            logger.info(f"Albatroz cache hit: {url} ({len(entrada['produtos'])} produtos)")
            return entrada["produtos"], "ok"

    try:
        import urllib.error
        todos_produtos = []
        page = 1

        while True:
            # Verificar deadline absoluto
            if time.monotonic() >= deadline:
                logger.warning(f"Albatroz deadline atingido categoria {tipo_categoria}: {paginas_consultadas} páginas consultadas, {len(todos_produtos)} produtos")
                break

            page_url = url if page == 1 else f"{url.rstrip('/')}/page/{page}/"
            try:
                html = buscar_html(page_url)
            except urllib.error.HTTPError as e:
                if e.code == 404 and page > 1:
                    # Fim normal de paginação: categoria tem apenas {page - 1} página(s)
                    break
                # Primeira página 404 ou outro código HTTP: propagar como erro
                raise
            if not html:
                break

            paginas_consultadas += 1
            produtos = _albatroz_parsear_categoria(html, tipo_categoria)
            if not produtos:
                break

            todos_produtos.extend(produtos)

            # Atualizar resultados compartilhados em tempo real
            if resultados_compartilhados is not None and lock is not None:
                with lock:
                    for p in produtos:
                        if p["url"] not in {r["url"] for r in resultados_compartilhados}:
                            resultados_compartilhados.append(p)

            page += 1

        # Filtrar duplicatas por URL (mantendo a primeira ocorrência)
        seen = set()
        produtos_unicos = []
        for p in todos_produtos:
            if p["url"] not in seen:
                seen.add(p["url"])
                produtos_unicos.append(p)

        # Determinar status
        if time.monotonic() >= deadline:
            status = "timeout"
        elif not produtos_unicos:
            status = "vazio"
        else:
            status = "ok"

        with _ALBATROZ_CATALOGO_CACHE_LOCK:
            _ALBATROZ_CATALOGO_CACHE[url] = {
                "timestamp": time.monotonic(),
                "produtos": produtos_unicos
            }

        # Atualizar status compartilhado
        if status_compartilhado is not None and lock is not None:
            with lock:
                status_compartilhado.append(f"{tipo_categoria}={status}")

        logger.info(f"Albatroz categoria {tipo_categoria}: {paginas_consultadas} páginas, {len(produtos_unicos)} produtos, status={status}")
        return produtos_unicos, status
    except Exception as e:
        logger.warning(f"Albatroz erro categoria {tipo_categoria}: {type(e).__name__}: {e}")

        # Filtrar duplicatas dos produtos parciais coletados
        seen = set()
        produtos_unicos = []
        for p in todos_produtos:
            if p["url"] not in seen:
                seen.add(p["url"])
                produtos_unicos.append(p)

        # Determinar status baseado no tipo de excecao
        is_timeout = isinstance(e, TimeoutError) or (
            isinstance(e, urllib.error.URLError) and
            ("timeout" in str(e).lower() or "timed out" in str(e).lower())
        )
        status = "timeout" if is_timeout else "erro"

        # Transferir produtos parciais para resultados_compartilhados se houver
        if produtos_unicos and resultados_compartilhados is not None and lock is not None:
            with lock:
                for p in produtos_unicos:
                    if p["url"] not in {r["url"] for r in resultados_compartilhados}:
                        resultados_compartilhados.append(p)

        # Atualizar status compartilhado
        if status_compartilhado is not None and lock is not None:
            with lock:
                status_compartilhado.append(f"{tipo_categoria}={status}")

        # Atualizar cache com produtos parciais se houver
        if produtos_unicos:
            with _ALBATROZ_CATALOGO_CACHE_LOCK:
                _ALBATROZ_CATALOGO_CACHE[url] = {
                    "timestamp": time.monotonic(),
                    "produtos": produtos_unicos
                }
            logger.info(f"Albatroz categoria {tipo_categoria} parcial: {len(produtos_unicos)} produtos preservados, status={status}")
            return produtos_unicos, status

        # Sem produtos parciais: tentar fallback de cache
        with _ALBATROZ_CATALOGO_CACHE_LOCK:
            entrada = _ALBATROZ_CATALOGO_CACHE.get(url)
            if entrada:
                logger.info(f"Albatroz fallback cache: {url} ({len(entrada['produtos'])} produtos)")
                return entrada["produtos"], status
        return [], status


def albatroz_obter_catalogo_completo(buscar_html, timeout_total: float = 45.0, resultados_compartilhados: list = None, lock: threading.Lock = None, status_compartilhado: list = None) -> tuple[list[dict], list[str]]:
    """Obtém catálogo completo Albatroz (todas as categorias).

    Args:
        buscar_html: função para buscar HTML
        timeout_total: tempo máximo total em segundos
        resultados_compartilhados: lista mutável para acumular produtos em tempo real
        lock: lock para sincronizar acesso
        status_compartilhado: lista para acumular status das categorias

    Returns:
        Tupla (produtos_combinados, status_por_categoria)
    """
    deadline = time.monotonic() + timeout_total
    todos_produtos = []
    status_categorias = []

    for tipo, url in _ALBATROZ_CATEGORIAS.items():
        # Verificar deadline global
        if time.monotonic() >= deadline:
            logger.warning(f"Albatroz deadline global antes de {tipo}")
            if status_compartilhado is not None and lock is not None:
                with lock:
                    status_compartilhado.append(f"{tipo}=timeout_global")
            break

        # Usar deadline absoluto (não dividir tempo)
        produtos, status = _albatroz_obter_catalogo_categoria(url, buscar_html, tipo, deadline, resultados_compartilhados, lock, status_compartilhado)
        if status_compartilhado is None:
            status_categorias.append(f"{tipo}={status}")
        todos_produtos.extend(produtos)

    # Filtrar duplicatas finais (um produto pode aparecer em múltiplas categorias)
    seen = set()
    produtos_unicos = []
    for p in todos_produtos:
        if p["url"] not in seen:
            seen.add(p["url"])
            produtos_unicos.append(p)

    logger.info(f"Albatroz catálogo completo: {len(produtos_unicos)} produtos únicos, status={status_categorias if status_compartilhado is None else status_compartilhado}")
    return produtos_unicos, status_categorias if status_compartilhado is None else status_compartilhado


def albatroz_buscar_no_catalogo(modelo: str, buscar_html, timeout_total: float = 45.0, resultados_compartilhados: list = None, lock: threading.Lock = None, status_compartilhado: list = None) -> tuple[list[dict], list[str]]:
    """Busca um modelo específico no catálogo dinâmico Albatroz.

    Returns:
        Tupla (lista de produtos correspondentes, status_por_categoria)
    """
    from busca_vista_catalogo import _norm
    catalogo_lista, status_categorias = albatroz_obter_catalogo_completo(buscar_html, timeout_total, resultados_compartilhados, lock, status_compartilhado)
    modelo_norm = _norm(modelo).lower()

    resultados = []
    for prod in catalogo_lista:
        nome_norm = prod["nome"].lower()
        # Correspondência flexível
        if modelo_norm in nome_norm or nome_norm in modelo_norm:
            resultados.append(prod)
        # Também tentar correspondência por tokens (substrings significativos)
        elif all(token in nome_norm for token in modelo_norm.split() if len(token) >= 3):
            resultados.append(prod)

    return resultados, status_categorias


def catalogos_html(resultados, fabricante, modelo):
    candidatos = []
    for item in resultados:
        url = str(item.get("url") or "")
        partes = urlparse(url)
        if (partes.scheme not in {"http", "https"} or not item.get("parts")
                or partes.path.lower().endswith((".pdf", ".jpg", ".jpeg", ".png", ".svg"))
                or not _corresponde(modelo, unquote(partes.path))):
            continue
        candidatos.append({
            "fabricante": fabricante, "familia": modelo,
            "nome": item.get("display_name") or modelo,
            "codigo": "", "pdf_url": url, "fonte": item.get("source") or partes.hostname,
            "origem_url": url, "verificado": False, "tipo_documento": "html",
            "identificacao_exata": False, "parts": item["parts"],
        })
    return candidatos


def descobrir(fabricante, modelo, buscar_html, cancelado=None, prazo=15.0, max_paginas=20):
    """Percorre índices e subpáginas técnicas com prazo e número de páginas limitados."""
    if cancelado and cancelado.is_set():
        return [], "cancelado", ""
    seeds = FONTES_INICIAIS.get(fabricante, ())
    if not seeds:
        return [], "sem_resultado", ""
    deadline = time.monotonic() + prazo
    dominios = {urlparse(url).hostname for _, url in seeds}
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=6)
    pendentes, vistos, na_fila, documentos, falhas = {}, set(), set(), [], []
    fila = []
    ordem = itertools.count()
    paginas_por_host = {}
    limite_por_host = 6 if len(dominios) > 1 else max_paginas
    limite_host_atingido = False

    def enfileirar(fonte, url, inicial=False):
        if cancelado and cancelado.is_set():
            return
        if url in vistos or url in na_fila:
            return
        caminho = unquote(urlparse(url).path)
        if inicial:
            prioridade = -1
        elif _corresponde(modelo, caminho):
            prioridade = 0
        elif re.search(r"schematic|diagram|manual|explod", caminho, re.I):
            prioridade = 1
        elif re.search(r"carretilha|molinete|reel|pecas|parts", caminho, re.I):
            prioridade = 2
        else:
            prioridade = 3
        heapq.heappush(fila, (prioridade, next(ordem), fonte, url))
        na_fila.add(url)

    for fonte, url in seeds:
        enfileirar(fonte, url, inicial=True)
    try:
        while (pendentes or fila) and time.monotonic() < deadline and not (cancelado and cancelado.is_set()):
            while fila and len(pendentes) < 6 and len(vistos) < max_paginas:
                _, _, fonte, url = heapq.heappop(fila)
                na_fila.remove(url)
                host = urlparse(url).hostname
                if paginas_por_host.get(host, 0) >= limite_por_host:
                    limite_host_atingido = True
                    continue
                paginas_por_host[host] = paginas_por_host.get(host, 0) + 1
                vistos.add(url)
                pendentes[pool.submit(_obter_pagina, url, buscar_html)] = (fonte, url)
            if not pendentes:
                break
            prontos, _ = concurrent.futures.wait(
                pendentes, timeout=min(0.2, max(0, deadline - time.monotonic())),
                return_when=concurrent.futures.FIRST_COMPLETED,
            )
            for futuro in prontos:
                fonte, url = pendentes.pop(futuro)
                try:
                    html = futuro.result()
                    encontrados, links = ler_indice(html, url, fonte, fabricante, modelo, dominios)
                    documentos.extend(encontrados)
                    for link in links:
                        enfileirar(fonte, link)
                except Exception as exc:
                    codigo = getattr(exc, "code", None)
                    falhas.append(f"{fonte}: HTTP {codigo}" if codigo else f"{fonte}: {type(exc).__name__}")
        if pendentes or (fila and len(vistos) < max_paginas):
            falhas.append("Prazo do catálogo esgotado")
        if fila and len(vistos) >= max_paginas:
            falhas.append("Limite de páginas do catálogo atingido")
        if limite_host_atingido:
            falhas.append("Limite de páginas por domínio atingido")
        if cancelado and cancelado.is_set():
            return [], "cancelado", ""
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    unicos = list({item["pdf_url"]: item for item in documentos}.values())
    if falhas:
        return unicos, "incompleto", "Fontes de catálogo indisponíveis ou incompletas: " + ", ".join(sorted(set(falhas)))
    return unicos, "ok" if unicos else "sem_resultado", ""
