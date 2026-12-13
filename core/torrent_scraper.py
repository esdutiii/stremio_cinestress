"""Scraper de catálogo y descargas para wolftorrent.com y sinsitio.site.

Extraemos listados por secciones y fichas completas (metadatos, sinopsis,
carátula y enlaces de descarga) usando únicamente librería estándar + requests,
con almacenamiento unificado en SQLite local o PostgreSQL (Neon).
"""

from datetime import datetime, timezone
from html.parser import HTMLParser
import os
import re
import sqlite3
import time
from typing import Any
from urllib.parse import urljoin, urlparse

import requests

try:
    import psycopg2
    import psycopg2.extras

    POSTGRES_AVAILABLE = True
except ImportError:
    POSTGRES_AVAILABLE = False

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

REQUEST_TIMEOUT = 15
DEFAULT_DELAY = 0.4

SINSITIO_BASE = "https://www.sinsitio.site"
WOLFTORRENT_BASE = "https://wolftorrent.com"

# Definimos las secciones públicas de cada web y su tipo de contenido por defecto.
SINSITIO_SECCIONES: dict[str, tuple[str, str]] = {
    "lastnews": ("/index.php?do=lastnews", "mixto"),
    "estrenos": ("/estrenos/", "pelicula"),
    "dvdrip-bdrip": ("/dvdrip-bdrip/", "pelicula"),
    "bluray": ("/bluray/", "pelicula"),
    "series": ("/series/", "serie"),
    "series-mkv": ("/series-mkv/", "serie"),
    "documentales": ("/documentales/", "documental"),
    "cine-clasico": ("/cine-clsico-de-todos-los-tiempos/", "pelicula"),
    "audiolatino": ("/audiolatino/", "pelicula"),
    "musica": ("/musica/", "musica"),
}

WOLFTORRENT_SECCIONES: dict[str, tuple[str, str]] = {
    "ultimos": ("/ultimos", "mixto"),
    "peliculas": ("/peliculas", "pelicula"),
    "series": ("/series", "serie"),
    "documentales": ("/documentales", "documental"),
    "animaciones": ("/animaciones", "animacion"),
}

_VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)

_TAMANO_RX = re.compile(r"(\d+(?:[.,]\d+)?\s*(?:TB|GiB|GB|MiB|MB))\b", re.IGNORECASE)
_CALIDAD_PATRONES = (
    ("2160p", re.compile(r"(?<!\d)(?:2160p?|4k|uhd|micro4k)(?!\d)", re.IGNORECASE)),
    ("1080p", re.compile(r"(?<!\d)(?:1080p?|fhd)(?!\d)", re.IGNORECASE)),
    ("720p", re.compile(r"(?<!\d)720p?(?!\d)", re.IGNORECASE)),
    ("BDrip", re.compile(r"\bbd-?rip\b", re.IGNORECASE)),
    ("Web-DL", re.compile(r"\bweb-?dl(?:rip)?\b", re.IGNORECASE)),
    ("HDTV", re.compile(r"\bhdtv(?:rip)?\b", re.IGNORECASE)),
    ("DVDrip", re.compile(r"\bdvd-?rip\b", re.IGNORECASE)),
    ("SD", re.compile(r"(?<!\d)(?:576p?|480p?|360p?)(?!\d)|\bxvid\b", re.IGNORECASE)),
)
_ANIO_RX = re.compile(r"\b(19\d{2}|20\d{2})\b")

# Campos estructurados que suelen aparecer en la ficha de SinSitio.
_FICHA_CAMPOS = (
    ("titulo_original", "Título original"),
    ("anio", "Año"),
    ("duracion", "Duración"),
    ("pais", "País"),
    ("direccion", "Dirección"),
    ("guion", "Guion"),
    ("reparto", "Reparto"),
    ("musica", "Música"),
    ("fotografia", "Fotografía"),
    ("companias", "Compañías"),
    ("genero", "Género"),
    ("sinopsis", "Sinopsis"),
)
_CAMPOS_ALTERNATIVA = "|".join(re.escape(etiqueta) for _, etiqueta in _FICHA_CAMPOS)
_CAMPOS_ETIQUETAS = {etiqueta.lower(): clave for clave, etiqueta in _FICHA_CAMPOS}
_CAMPO_LINEA_RX = re.compile(
    rf"^({_CAMPOS_ALTERNATIVA})\s*(?::\s*(.*))?$",
    re.IGNORECASE,
)
_CAMPO_INLINE_RX = re.compile(
    rf"({_CAMPOS_ALTERNATIVA})\s*:\s*(.*?)(?=(?:\s+(?:{_CAMPOS_ALTERNATIVA})\s*:)|🎬|$)",
    re.IGNORECASE,
)


class _MiniNode:
    """Nodo ligero para recorrer árboles HTML sin dependencias externas."""

    def __init__(self, tag: str, attrs: dict[str, str] | None = None):
        self.tag = tag
        self.attrs = attrs or {}
        self.children: list[_MiniNode] = []
        self._nodes: list[str | _MiniNode] = []
        self.classes = frozenset((self.attrs.get("class") or "").split())

    def add_child(self, child: "_MiniNode") -> None:
        self.children.append(child)
        self._nodes.append(child)

    def add_text(self, data: str) -> None:
        if data:
            self._nodes.append(data)

    def text(self, sep: str = " ") -> str:
        """Concatenamos el texto propio y el de los descendientes."""
        partes: list[str] = []
        self._collect_text(partes)
        unido = sep.join(partes)
        return re.sub(r"\s+", " ", unido).strip()

    def _collect_text(self, partes: list[str], preserve_lines: bool = False) -> None:
        es_bloque = self.tag in ("br", "p", "div", "li", "tr", "h1", "h2", "h3")
        if preserve_lines and es_bloque:
            partes.append("\n")
        for item in self._nodes:
            if isinstance(item, str):
                limpio = re.sub(r"[ \t\r\n]+", " ", item.replace("\xa0", " ")).strip()
                if limpio:
                    partes.append(limpio)
            else:
                item._collect_text(partes, preserve_lines=preserve_lines)
        if preserve_lines and self.tag in ("p", "div", "li", "tr", "h1", "h2", "h3"):
            partes.append("\n")

    def lines(self) -> list[str]:
        """Devolvemos líneas de texto conservando saltos de <br> y bloques."""
        partes: list[str] = []
        self._collect_text(partes, preserve_lines=True)
        lineas: list[str] = []
        actual: list[str] = []
        for trozo in partes:
            if trozo == "\n":
                texto = re.sub(r"\s+", " ", " ".join(actual)).strip()
                if texto:
                    lineas.append(texto)
                actual = []
            else:
                actual.append(trozo)
        texto = re.sub(r"\s+", " ", " ".join(actual)).strip()
        if texto:
            lineas.append(texto)
        return lineas

    def find_all(
        self,
        tag: str | None = None,
        class_: str | None = None,
    ) -> list["_MiniNode"]:
        """Buscamos todos los descendientes que coincidan con etiqueta o clase."""
        resultados: list[_MiniNode] = []
        for child in self.children:
            coincide_tag = tag is None or child.tag == tag
            coincide_cls = class_ is None or class_ in child.classes
            if coincide_tag and coincide_cls:
                resultados.append(child)
            resultados.extend(child.find_all(tag=tag, class_=class_))
        return resultados

    def find_first(
        self,
        tag: str | None = None,
        class_: str | None = None,
    ) -> "_MiniNode | None":
        """Devolvemos el primer descendiente que coincida o None."""
        for child in self.children:
            coincide_tag = tag is None or child.tag == tag
            coincide_cls = class_ is None or class_ in child.classes
            if coincide_tag and coincide_cls:
                return child
            encontrado = child.find_first(tag=tag, class_=class_)
            if encontrado is not None:
                return encontrado
        return None


class _MiniDOMParser(HTMLParser):
    """Construimos un árbol mínimo tolerante a HTML real de webs."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _MiniNode("document")
        self._stack: list[_MiniNode] = [self.root]
        self._ignorar_profundidad = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in ("script", "style", "noscript"):
            self._ignorar_profundidad += 1
            return
        if self._ignorar_profundidad > 0:
            return
        attr_dict = {k.lower(): (v or "") for k, v in attrs}
        node = _MiniNode(tag, attr_dict)
        self._stack[-1].add_child(node)
        if tag not in _VOID_TAGS:
            self._stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in ("script", "style", "noscript"):
            if self._ignorar_profundidad > 0:
                self._ignorar_profundidad -= 1
            return
        if self._ignorar_profundidad > 0:
            return
        for idx in range(len(self._stack) - 1, 0, -1):
            if self._stack[idx].tag == tag:
                del self._stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        if self._ignorar_profundidad == 0:
            self._stack[-1].add_text(data)


def parsear_html(html: str) -> _MiniNode:
    """Convertimos una cadena HTML en un árbol navegable."""
    parser = _MiniDOMParser()
    parser.feed(html or "")
    parser.close()
    return parser.root


def extraer_calidad(texto: str) -> str:
    """Detectamos la calidad principal mencionada en un texto o enlace."""
    for etiqueta, patron in _CALIDAD_PATRONES:
        if patron.search(texto or ""):
            return etiqueta
    return ""


def extraer_tamano(texto: str) -> str:
    """Extraemos el tamaño de archivo si viene indicado en el texto."""
    match = _TAMANO_RX.search(texto or "")
    return match.group(1).strip() if match else ""


def clasificar_tipo_enlace(url: str) -> str:
    """Clasificamos el enlace según su esquema o patrón de descarga."""
    lower = (url or "").lower()
    if lower.startswith("magnet:"):
        return "magnet"
    if ".torrent" in lower:
        return "torrent_file"
    if "do=download" in lower or "/download" in lower or "/descarga" in lower:
        return "torrent_download"
    return "otro"


def inferir_tipo_por_url(url: str, tipo_defecto: str = "pelicula") -> str:
    """Inferimos si un elemento es película, serie, documental o animación."""
    lower = (url or "").lower()
    if "/series" in lower or "/serie/" in lower:
        return "serie"
    if "/documental" in lower:
        return "documental"
    if "/animacion" in lower:
        return "animacion"
    if "/musica" in lower:
        return "musica"
    if "/pelicula" in lower or "/estrenos" in lower or "/bluray" in lower or "/dvdrip" in lower:
        return "pelicula"
    return tipo_defecto


def _extraer_slug_id(url: str) -> str:
    path = urlparse(url).path.strip("/")
    if not path:
        return ""
    ultimo = path.split("/")[-1]
    match_num = re.match(r"^(\d+)-", ultimo)
    if match_num:
        return match_num.group(1)
    return re.sub(r"\.html?$", "", ultimo)


def _es_enlace_descarga(href: str, texto: str = "") -> bool:
    lower = (href or "").lower()
    if not lower or lower.startswith("#") or lower.startswith("javascript:"):
        return False
    if lower.startswith("magnet:") or ".torrent" in lower or "do=download" in lower:
        return True
    if any(p in lower for p in ("/download/", "/descargar/", "/torrent/")):
        return True
    return "descargar torrent" in (texto or "").lower()


def _limpiar_etiqueta_descarga(texto: str) -> str:
    return re.sub(r"^[🎬📥⚡\s]+", "", texto or "").strip()


def _extraer_descargas_nodo(nodo: _MiniNode, base_url: str) -> list[dict[str, str]]:
    """Recogemos enlaces de descarga deduplicados dentro de un contenedor."""
    vistos: set[str] = set()
    descargas: list[dict[str, str]] = []
    for enlace in nodo.find_all("a"):
        href = (enlace.attrs.get("href") or "").strip()
        etiqueta = _limpiar_etiqueta_descarga(enlace.text())
        if not _es_enlace_descarga(href, etiqueta):
            continue
        url_abs = href if href.lower().startswith("magnet:") else urljoin(base_url, href)
        if url_abs in vistos:
            continue
        vistos.add(url_abs)
        contexto = f"{etiqueta} {url_abs}"
        descargas.append(
            {
                "etiqueta": etiqueta or url_abs,
                "url": url_abs,
                "tipo_enlace": clasificar_tipo_enlace(url_abs),
                "calidad": extraer_calidad(contexto),
                "tamano": extraer_tamano(etiqueta),
            }
        )
    return descargas


def parsear_listado_sinsitio(
    html: str,
    base_url: str = SINSITIO_BASE,
    seccion: str = "",
    tipo_defecto: str = "mixto",
) -> tuple[list[dict[str, Any]], int]:
    """Parseamos tarjetas de listado de SinSitio y el número máximo de página."""
    dom = parsear_html(html)
    items: list[dict[str, Any]] = []
    vistas: set[str] = set()

    for tarjeta in dom.find_all("div", class_="shortstory"):
        enlace = tarjeta.find_first("a", class_="short-images-link") or tarjeta.find_first("a")
        if enlace is None:
            continue
        href = (enlace.attrs.get("href") or "").strip()
        if not href or "haz-tu-pedido" in href.lower():
            continue
        url_abs = urljoin(base_url, href)
        if url_abs in vistas:
            continue
        vistas.add(url_abs)

        titulo = (enlace.attrs.get("title") or "").strip() or enlace.text()
        if not titulo:
            continue

        caratula = ""
        for img in tarjeta.find_all("img"):
            src = (img.attrs.get("src") or img.attrs.get("data-src") or "").strip()
            if src and "/uploads/fotos/" not in src:
                caratula = urljoin(base_url, src)
                break

        anio_match = _ANIO_RX.search(titulo)
        items.append(
            {
                "fuente": "sinsitio",
                "url": url_abs,
                "slug_id": _extraer_slug_id(url_abs),
                "tipo": inferir_tipo_por_url(url_abs, tipo_defecto),
                "categoria": seccion,
                "titulo": titulo,
                "anio": anio_match.group(1) if anio_match else "",
                "caratula": caratula,
            }
        )

    max_pagina = 1
    for enlace in dom.find_all("a"):
        href = enlace.attrs.get("href") or ""
        match = re.search(r"/page/(\d+)/?", href)
        if match:
            max_pagina = max(max_pagina, int(match.group(1)))

    return items, max_pagina


def _extraer_campos_ficha(contenedor: _MiniNode) -> dict[str, str]:
    """Extraemos campos tanto en formato 'Etiqueta: valor' como 'Etiqueta\\nvalor'."""
    campos: dict[str, str] = {}
    clave_actual: str | None = None
    buffer_sinopsis: list[str] = []

    for linea in contenedor.lines():
        if linea.startswith("🎬") or linea.startswith("General:") or "Todos Los Torrents De" in linea:
            if clave_actual == "sinopsis":
                break
            continue

        match = _CAMPO_LINEA_RX.match(linea)
        if match:
            # Si una misma línea trae varias etiquetas con ":", las separamos todas.
            inline_matches = list(_CAMPO_INLINE_RX.finditer(linea))
            if len(inline_matches) > 1:
                for inline in inline_matches:
                    clave_in = _CAMPOS_ETIQUETAS.get(inline.group(1).strip().lower())
                    valor_in = inline.group(2).strip()
                    if clave_in and valor_in:
                        campos[clave_in] = valor_in
                clave_actual = None
                continue

            clave_nueva = _CAMPOS_ETIQUETAS.get(match.group(1).strip().lower())
            valor_inline = (match.group(2) or "").strip()
            clave_actual = clave_nueva
            if clave_actual and valor_inline:
                if clave_actual == "sinopsis":
                    buffer_sinopsis.append(valor_inline)
                else:
                    campos[clave_actual] = valor_inline
                    clave_actual = None
            continue

        if clave_actual == "sinopsis":
            buffer_sinopsis.append(linea)
        elif clave_actual and clave_actual not in campos:
            campos[clave_actual] = linea
            clave_actual = None

    if buffer_sinopsis:
        campos["sinopsis"] = " ".join(buffer_sinopsis).strip()
    return campos


def parsear_ficha_sinsitio(html: str, url: str, base_url: str = SINSITIO_BASE) -> dict[str, Any]:
    """Extraemos metadatos completos y enlaces de descarga de una ficha de SinSitio."""
    dom = parsear_html(html)
    h1 = dom.find_first("h1")
    titulo = h1.text() if h1 else ""

    contenedor = dom.find_first("div", class_="fstory-content") or dom.find_first("body") or dom
    caratula = ""
    for img in contenedor.find_all("img"):
        src = (img.attrs.get("src") or img.attrs.get("data-src") or "").strip()
        if "/uploads/posts/" in src:
            caratula = urljoin(base_url, src)
            break

    if not caratula:
        for img in dom.find_all("img"):
            src = (img.attrs.get("src") or "").strip()
            if "/uploads/posts/" in src:
                caratula = urljoin(base_url, src)
                break

    campos = _extraer_campos_ficha(contenedor)

    anio = campos.get("anio", "")
    if anio:
        m_anio = _ANIO_RX.search(anio)
        anio = m_anio.group(1) if m_anio else anio[:4]
    elif titulo:
        m_anio = _ANIO_RX.search(titulo)
        anio = m_anio.group(1) if m_anio else ""

    sinopsis = campos.get("sinopsis", "")
    if not sinopsis:
        for meta in dom.find_all("meta"):
            if (meta.attrs.get("name") or "").lower() == "description":
                sinopsis = (meta.attrs.get("content") or "").strip()
                break

    descargas = _extraer_descargas_nodo(contenedor, base_url)
    if not descargas:
        descargas = _extraer_descargas_nodo(dom, base_url)

    return {
        "titulo": titulo,
        "titulo_original": campos.get("titulo_original", ""),
        "anio": anio,
        "duracion": campos.get("duracion", ""),
        "pais": campos.get("pais", ""),
        "direccion": campos.get("direccion", ""),
        "reparto": campos.get("reparto", ""),
        "genero": campos.get("genero", ""),
        "sinopsis": sinopsis,
        "caratula": caratula,
        "descargas": descargas,
    }


def parsear_listado_wolftorrent(
    html: str,
    base_url: str = WOLFTORRENT_BASE,
    seccion: str = "",
    tipo_defecto: str = "mixto",
) -> tuple[list[dict[str, Any]], int]:
    """Parseamos tarjetas article.wolf-card del catálogo público de WolfTorrent."""
    dom = parsear_html(html)
    items: list[dict[str, Any]] = []
    vistas: set[str] = set()

    for tarjeta in dom.find_all("article", class_="wolf-card"):
        enlace_main = tarjeta.find_first("a", class_="wolf-card-main")
        enlace_poster = tarjeta.find_first("a", class_="wolf-card-poster")
        enlace = enlace_main or enlace_poster or tarjeta.find_first("a")
        if enlace is None:
            continue

        href = (enlace.attrs.get("href") or "").strip()
        if not href:
            continue
        url_abs = urljoin(base_url, href)
        if url_abs in vistas:
            continue
        vistas.add(url_abs)

        h3 = tarjeta.find_first("h3", class_="wolf-card-title")
        titulo = (enlace_main.text() if enlace_main else "") or (h3.text() if h3 else "") or enlace.text()
        if not titulo:
            continue

        caratula = ""
        img = tarjeta.find_first("img")
        if img is not None:
            src = (img.attrs.get("data-original") or img.attrs.get("src") or "").strip()
            if src:
                caratula = urljoin(base_url, src)

        meta_el = tarjeta.find_first("p", class_="wolf-card-meta")
        meta_txt = meta_el.text() if meta_el else ""
        anio_match = _ANIO_RX.search(meta_txt) or _ANIO_RX.search(titulo)

        resumen_el = tarjeta.find_first("p", class_="wolf-card-summary")
        sinopsis = resumen_el.text() if resumen_el else ""

        fecha_el = tarjeta.find_first("time")
        fecha_pub = (fecha_el.attrs.get("datetime") or fecha_el.text()).strip() if fecha_el else ""

        items.append(
            {
                "fuente": "wolftorrent",
                "url": url_abs,
                "slug_id": _extraer_slug_id(url_abs),
                "tipo": inferir_tipo_por_url(url_abs, tipo_defecto),
                "categoria": seccion,
                "titulo": titulo,
                "anio": anio_match.group(1) if anio_match else "",
                "sinopsis": sinopsis,
                "caratula": caratula,
                "fecha_publicacion": fecha_pub,
            }
        )

    max_pagina = 1
    for enlace in dom.find_all("a"):
        href = enlace.attrs.get("href") or ""
        m_page = re.search(r"(?:/page/|[?&]page=)(\d+)", href)
        if m_page:
            max_pagina = max(max_pagina, int(m_page.group(1)))

    return items, max_pagina


def parsear_ficha_wolftorrent(html: str, url: str, base_url: str = WOLFTORRENT_BASE) -> dict[str, Any]:
    """Extraemos metadatos y enlaces de descarga de una ficha de WolfTorrent."""
    dom = parsear_html(html)
    h1 = dom.find_first("h1")
    titulo = h1.text() if h1 else ""
    sinopsis = ""
    caratula = ""

    for meta in dom.find_all("meta"):
        prop = (meta.attrs.get("property") or meta.attrs.get("name") or "").lower()
        contenido = (meta.attrs.get("content") or "").strip()
        if not contenido:
            continue
        if prop == "og:title" and not titulo:
            titulo = contenido
        elif prop in ("description", "og:description") and not sinopsis:
            sinopsis = contenido
        elif prop == "og:image" and not caratula:
            caratula = urljoin(base_url, contenido)

    if not sinopsis:
        summary = dom.find_first("p", class_="wolf-card-summary")
        if summary:
            sinopsis = summary.text()

    anio_match = _ANIO_RX.search(titulo)
    descargas = _extraer_descargas_nodo(dom, base_url)

    return {
        "titulo": titulo,
        "anio": anio_match.group(1) if anio_match else "",
        "sinopsis": sinopsis,
        "caratula": caratula,
        "descargas": descargas,
    }


def _url_pagina_sinsitio(ruta_seccion: str, pagina: int) -> str:
    if pagina <= 1:
        return urljoin(SINSITIO_BASE, ruta_seccion)
    if "do=lastnews" in ruta_seccion:
        return f"{SINSITIO_BASE}/lastnews/page/{pagina}/"
    ruta_limpia = ruta_seccion.rstrip("/")
    return f"{SINSITIO_BASE}{ruta_limpia}/page/{pagina}/"


def _url_pagina_wolftorrent(ruta_seccion: str, pagina: int) -> str:
    base_ruta = f"{WOLFTORRENT_BASE}{ruta_seccion.rstrip('/')}"
    if pagina <= 1:
        return base_ruta
    return f"{base_ruta}?page={pagina}"


def normalizar_postgres_url(url: str) -> str:
    """Limpiamos parámetros incompatibles con psycopg2 manteniendo SSL de Neon."""
    limpia = (url or "").strip().strip('"').strip("'")
    limpia = (
        limpia.replace("&channel_binding=require", "")
        .replace("channel_binding=require&", "")
        .replace("channel_binding=require", "")
        .strip()
    )
    return limpia


def es_postgres_url(destino: str) -> bool:
    """Determinamos si el destino es una cadena de conexión PostgreSQL/Neon."""
    lower = (destino or "").strip().lower()
    return lower.startswith("postgresql://") or lower.startswith("postgres://")


class AlmacenTorrents:
    """Persistencia compatible con SQLite local y PostgreSQL (Neon)."""

    def __init__(self, destino: str):
        self.destino = destino
        self.es_postgres = es_postgres_url(destino)
        if self.es_postgres:
            if not POSTGRES_AVAILABLE:
                raise RuntimeError("Falta psycopg2-binary para conectar con PostgreSQL/Neon.")
            self.conn = psycopg2.connect(normalizar_postgres_url(destino))
        else:
            carpeta = os.path.dirname(os.path.abspath(destino))
            if carpeta:
                os.makedirs(carpeta, exist_ok=True)
            self.conn = sqlite3.connect(destino)
            self.conn.execute("PRAGMA foreign_keys = ON")
        self._crear_esquema()

    def _ph(self) -> str:
        return "%s" if self.es_postgres else "?"

    def _crear_esquema(self) -> None:
        cur = self.conn.cursor()
        if self.es_postgres:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS contenido (
                    id SERIAL PRIMARY KEY,
                    fuente TEXT NOT NULL,
                    url TEXT NOT NULL,
                    slug_id TEXT DEFAULT '',
                    tipo TEXT DEFAULT '',
                    categoria TEXT DEFAULT '',
                    titulo TEXT NOT NULL,
                    titulo_original TEXT DEFAULT '',
                    anio TEXT DEFAULT '',
                    duracion TEXT DEFAULT '',
                    pais TEXT DEFAULT '',
                    genero TEXT DEFAULT '',
                    direccion TEXT DEFAULT '',
                    reparto TEXT DEFAULT '',
                    sinopsis TEXT DEFAULT '',
                    caratula TEXT DEFAULT '',
                    fecha_publicacion TEXT DEFAULT '',
                    actualizado_en TIMESTAMPTZ DEFAULT NOW(),
                    UNIQUE (fuente, url)
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS descargas (
                    id SERIAL PRIMARY KEY,
                    contenido_id INTEGER NOT NULL REFERENCES contenido(id) ON DELETE CASCADE,
                    etiqueta TEXT DEFAULT '',
                    url TEXT NOT NULL,
                    tipo_enlace TEXT DEFAULT '',
                    calidad TEXT DEFAULT '',
                    tamano TEXT DEFAULT '',
                    UNIQUE (contenido_id, url)
                )
                """
            )
        else:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS contenido (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    fuente TEXT NOT NULL,
                    url TEXT NOT NULL,
                    slug_id TEXT DEFAULT '',
                    tipo TEXT DEFAULT '',
                    categoria TEXT DEFAULT '',
                    titulo TEXT NOT NULL,
                    titulo_original TEXT DEFAULT '',
                    anio TEXT DEFAULT '',
                    duracion TEXT DEFAULT '',
                    pais TEXT DEFAULT '',
                    genero TEXT DEFAULT '',
                    direccion TEXT DEFAULT '',
                    reparto TEXT DEFAULT '',
                    sinopsis TEXT DEFAULT '',
                    caratula TEXT DEFAULT '',
                    fecha_publicacion TEXT DEFAULT '',
                    actualizado_en TEXT DEFAULT '',
                    UNIQUE (fuente, url)
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS descargas (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    contenido_id INTEGER NOT NULL REFERENCES contenido(id) ON DELETE CASCADE,
                    etiqueta TEXT DEFAULT '',
                    url TEXT NOT NULL,
                    tipo_enlace TEXT DEFAULT '',
                    calidad TEXT DEFAULT '',
                    tamano TEXT DEFAULT '',
                    UNIQUE (contenido_id, url)
                )
                """
            )
        cur.execute("CREATE INDEX IF NOT EXISTS idx_contenido_fuente_tipo ON contenido (fuente, tipo)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_contenido_titulo ON contenido (titulo)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_descargas_contenido ON descargas (contenido_id)")
        self.conn.commit()
        cur.close()

    def guardar_item(self, item: dict[str, Any], descargas: list[dict[str, str]]) -> int:
        """Insertamos o actualizamos un título y sus enlaces de descarga."""
        ph = self._ph()
        ahora = datetime.now(timezone.utc).isoformat()
        cur = self.conn.cursor()

        valores = (
            item.get("fuente", ""),
            item.get("url", ""),
            item.get("slug_id", ""),
            item.get("tipo", ""),
            item.get("categoria", ""),
            item.get("titulo", ""),
            item.get("titulo_original", ""),
            item.get("anio", ""),
            item.get("duracion", ""),
            item.get("pais", ""),
            item.get("genero", ""),
            item.get("direccion", ""),
            item.get("reparto", ""),
            item.get("sinopsis", ""),
            item.get("caratula", ""),
            item.get("fecha_publicacion", ""),
            ahora,
        )

        if self.es_postgres:
            cur.execute(
                f"""
                INSERT INTO contenido (
                    fuente, url, slug_id, tipo, categoria, titulo, titulo_original,
                    anio, duracion, pais, genero, direccion, reparto, sinopsis,
                    caratula, fecha_publicacion, actualizado_en
                )
                VALUES ({", ".join([ph] * 17)})
                ON CONFLICT (fuente, url) DO UPDATE SET
                    slug_id = CASE WHEN EXCLUDED.slug_id <> '' THEN EXCLUDED.slug_id ELSE contenido.slug_id END,
                    tipo = CASE WHEN EXCLUDED.tipo <> '' THEN EXCLUDED.tipo ELSE contenido.tipo END,
                    categoria = CASE WHEN EXCLUDED.categoria <> '' THEN EXCLUDED.categoria ELSE contenido.categoria END,
                    titulo = EXCLUDED.titulo,
                    titulo_original = CASE WHEN EXCLUDED.titulo_original <> '' THEN EXCLUDED.titulo_original ELSE contenido.titulo_original END,
                    anio = CASE WHEN EXCLUDED.anio <> '' THEN EXCLUDED.anio ELSE contenido.anio END,
                    duracion = CASE WHEN EXCLUDED.duracion <> '' THEN EXCLUDED.duracion ELSE contenido.duracion END,
                    pais = CASE WHEN EXCLUDED.pais <> '' THEN EXCLUDED.pais ELSE contenido.pais END,
                    genero = CASE WHEN EXCLUDED.genero <> '' THEN EXCLUDED.genero ELSE contenido.genero END,
                    direccion = CASE WHEN EXCLUDED.direccion <> '' THEN EXCLUDED.direccion ELSE contenido.direccion END,
                    reparto = CASE WHEN EXCLUDED.reparto <> '' THEN EXCLUDED.reparto ELSE contenido.reparto END,
                    sinopsis = CASE WHEN EXCLUDED.sinopsis <> '' THEN EXCLUDED.sinopsis ELSE contenido.sinopsis END,
                    caratula = CASE WHEN EXCLUDED.caratula <> '' THEN EXCLUDED.caratula ELSE contenido.caratula END,
                    fecha_publicacion = CASE WHEN EXCLUDED.fecha_publicacion <> '' THEN EXCLUDED.fecha_publicacion ELSE contenido.fecha_publicacion END,
                    actualizado_en = EXCLUDED.actualizado_en
                RETURNING id
                """,
                valores,
            )
            contenido_id = cur.fetchone()[0]
        else:
            cur.execute(
                f"""
                INSERT INTO contenido (
                    fuente, url, slug_id, tipo, categoria, titulo, titulo_original,
                    anio, duracion, pais, genero, direccion, reparto, sinopsis,
                    caratula, fecha_publicacion, actualizado_en
                )
                VALUES ({", ".join([ph] * 17)})
                ON CONFLICT (fuente, url) DO UPDATE SET
                    slug_id = CASE WHEN excluded.slug_id <> '' THEN excluded.slug_id ELSE contenido.slug_id END,
                    tipo = CASE WHEN excluded.tipo <> '' THEN excluded.tipo ELSE contenido.tipo END,
                    categoria = CASE WHEN excluded.categoria <> '' THEN excluded.categoria ELSE contenido.categoria END,
                    titulo = excluded.titulo,
                    titulo_original = CASE WHEN excluded.titulo_original <> '' THEN excluded.titulo_original ELSE contenido.titulo_original END,
                    anio = CASE WHEN excluded.anio <> '' THEN excluded.anio ELSE contenido.anio END,
                    duracion = CASE WHEN excluded.duracion <> '' THEN excluded.duracion ELSE contenido.duracion END,
                    pais = CASE WHEN excluded.pais <> '' THEN excluded.pais ELSE contenido.pais END,
                    genero = CASE WHEN excluded.genero <> '' THEN excluded.genero ELSE contenido.genero END,
                    direccion = CASE WHEN excluded.direccion <> '' THEN excluded.direccion ELSE contenido.direccion END,
                    reparto = CASE WHEN excluded.reparto <> '' THEN excluded.reparto ELSE contenido.reparto END,
                    sinopsis = CASE WHEN excluded.sinopsis <> '' THEN excluded.sinopsis ELSE contenido.sinopsis END,
                    caratula = CASE WHEN excluded.caratula <> '' THEN excluded.caratula ELSE contenido.caratula END,
                    fecha_publicacion = CASE WHEN excluded.fecha_publicacion <> '' THEN excluded.fecha_publicacion ELSE contenido.fecha_publicacion END,
                    actualizado_en = excluded.actualizado_en
                """,
                valores,
            )
            cur.execute(
                f"SELECT id FROM contenido WHERE fuente = {ph} AND url = {ph}",
                (item.get("fuente", ""), item.get("url", "")),
            )
            contenido_id = cur.fetchone()[0]

        for dl in descargas:
            cur.execute(
                f"""
                INSERT INTO descargas (contenido_id, etiqueta, url, tipo_enlace, calidad, tamano)
                VALUES ({", ".join([ph] * 6)})
                ON CONFLICT (contenido_id, url) DO UPDATE SET
                    etiqueta = excluded_etiqueta,
                    tipo_enlace = excluded_tipo,
                    calidad = excluded_calidad,
                    tamano = excluded_tamano
                """.replace("excluded_etiqueta", "EXCLUDED.etiqueta" if self.es_postgres else "excluded.etiqueta")
                .replace("excluded_tipo", "EXCLUDED.tipo_enlace" if self.es_postgres else "excluded.tipo_enlace")
                .replace("excluded_calidad", "EXCLUDED.calidad" if self.es_postgres else "excluded.calidad")
                .replace("excluded_tamano", "EXCLUDED.tamano" if self.es_postgres else "excluded.tamano"),
                (
                    contenido_id,
                    dl.get("etiqueta", ""),
                    dl.get("url", ""),
                    dl.get("tipo_enlace", ""),
                    dl.get("calidad", ""),
                    dl.get("tamano", ""),
                ),
            )

        self.conn.commit()
        cur.close()
        return contenido_id

    def obtener_estadisticas(self) -> dict[str, Any]:
        """Devolvemos totales por fuente y total de enlaces almacenados."""
        cur = self.conn.cursor()
        cur.execute("SELECT fuente, COUNT(*) FROM contenido GROUP BY fuente ORDER BY fuente")
        por_fuente = {fila[0]: int(fila[1]) for fila in cur.fetchall()}
        cur.execute("SELECT COUNT(*) FROM descargas")
        total_descargas = int(cur.fetchone()[0])
        cur.close()
        return {
            "por_fuente": por_fuente,
            "total_contenido": sum(por_fuente.values()),
            "total_descargas": total_descargas,
        }

    def close(self) -> None:
        self.conn.close()


def migrar_sqlite_a_postgres(sqlite_path: str, postgres_url: str) -> dict[str, int]:
    """Copiamos todo el contenido y descargas desde SQLite local a PostgreSQL/Neon."""
    if not os.path.isfile(sqlite_path):
        raise FileNotFoundError(f"No existe la base SQLite: {sqlite_path}")

    origen = sqlite3.connect(sqlite_path)
    origen.row_factory = sqlite3.Row
    destino = AlmacenTorrents(postgres_url)

    items_migrados = 0
    descargas_migradas = 0
    try:
        filas = origen.execute("SELECT * FROM contenido ORDER BY id").fetchall()
        for fila in filas:
            item = dict(fila)
            enlaces = [
                dict(dl)
                for dl in origen.execute(
                    "SELECT etiqueta, url, tipo_enlace, calidad, tamano FROM descargas WHERE contenido_id = ?",
                    (fila["id"],),
                ).fetchall()
            ]
            destino.guardar_item(item, enlaces)
            items_migrados += 1
            descargas_migradas += len(enlaces)
    finally:
        origen.close()
        destino.close()

    return {"items": items_migrados, "descargas": descargas_migradas}


def _crear_sesion_http() -> requests.Session:
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": USER_AGENT,
            "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
        }
    )
    return session


def _descargar_html(session: requests.Session, url: str, timeout: int = REQUEST_TIMEOUT) -> str:
    resp = session.get(url, timeout=timeout)
    resp.raise_for_status()
    return resp.text


def _combinar_ficha(item_base: dict[str, Any], ficha: dict[str, Any]) -> dict[str, Any]:
    """Mezclamos los datos del listado con los campos detallados de la ficha."""
    combinado = dict(item_base)
    for clave in (
        "titulo",
        "titulo_original",
        "anio",
        "duracion",
        "pais",
        "direccion",
        "reparto",
        "genero",
        "sinopsis",
        "caratula",
    ):
        valor = (ficha.get(clave) or "").strip()
        if valor:
            combinado[clave] = valor
    return combinado


def ejecutar_scraping(
    almacen: AlmacenTorrents,
    fuentes: list[str] | None = None,
    secciones_sinsitio: list[str] | None = None,
    secciones_wolftorrent: list[str] | None = None,
    paginas: int = 1,
    limite_fichas: int | None = None,
    solo_listado: bool = False,
    pausa: float = DEFAULT_DELAY,
    timeout: int = REQUEST_TIMEOUT,
    session: requests.Session | None = None,
) -> dict[str, Any]:
    """Ejecutamos el scraping completo sobre las fuentes indicadas y guardamos en BD."""
    activas = fuentes or ["sinsitio", "wolftorrent"]
    sesion = session or _crear_sesion_http()
    resumen: dict[str, Any] = {
        "procesados": 0,
        "descargas_guardadas": 0,
        "errores": [],
        "por_fuente": {},
    }

    config_fuentes = {
        "sinsitio": {
            "mapa": SINSITIO_SECCIONES,
            "seleccion": secciones_sinsitio or ["estrenos", "series", "bluray"],
            "url_fn": _url_pagina_sinsitio,
            "list_fn": parsear_listado_sinsitio,
            "ficha_fn": parsear_ficha_sinsitio,
        },
        "wolftorrent": {
            "mapa": WOLFTORRENT_SECCIONES,
            "seleccion": secciones_wolftorrent or ["ultimos", "peliculas", "series"],
            "url_fn": _url_pagina_wolftorrent,
            "list_fn": parsear_listado_wolftorrent,
            "ficha_fn": parsear_ficha_wolftorrent,
        },
    }

    for fuente in activas:
        cfg = config_fuentes.get(fuente)
        if not cfg:
            resumen["errores"].append(f"Fuente desconocida: {fuente}")
            continue

        contador_fuente = 0
        vistas_fuente: set[str] = set()

        for seccion in cfg["seleccion"]:
            definicion = cfg["mapa"].get(seccion)
            if not definicion:
                resumen["errores"].append(f"Sección desconocida en {fuente}: {seccion}")
                continue

            ruta_seccion, tipo_defecto = definicion
            for pagina in range(1, max(1, paginas) + 1):
                url_pagina = cfg["url_fn"](ruta_seccion, pagina)
                try:
                    html_lista = _descargar_html(sesion, url_pagina, timeout=timeout)
                except Exception as exc:
                    resumen["errores"].append(f"{fuente}/{seccion} p{pagina}: {type(exc).__name__}: {exc}")
                    break

                items, max_pagina = cfg["list_fn"](html_lista, seccion=seccion, tipo_defecto=tipo_defecto)
                if not items:
                    break

                for item in items:
                    if item["url"] in vistas_fuente:
                        continue
                    vistas_fuente.add(item["url"])

                    if limite_fichas is not None and contador_fuente >= limite_fichas:
                        break

                    descargas: list[dict[str, str]] = []
                    item_final = dict(item)
                    if not solo_listado:
                        if pausa > 0:
                            time.sleep(pausa)
                        try:
                            html_ficha = _descargar_html(sesion, item["url"], timeout=timeout)
                            ficha = cfg["ficha_fn"](html_ficha, item["url"])
                            item_final = _combinar_ficha(item, ficha)
                            descargas = ficha.get("descargas") or []
                        except Exception as exc:
                            resumen["errores"].append(
                                f"{fuente} ficha {item['url']}: {type(exc).__name__}: {exc}"
                            )

                    almacen.guardar_item(item_final, descargas)
                    contador_fuente += 1
                    resumen["procesados"] += 1
                    resumen["descargas_guardadas"] += len(descargas)

                if (limite_fichas is not None and contador_fuente >= limite_fichas) or pagina >= max_pagina:
                    break

            if limite_fichas is not None and contador_fuente >= limite_fichas:
                break

        resumen["por_fuente"][fuente] = contador_fuente

    return resumen
