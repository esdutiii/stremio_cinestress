"""Scraper de wolftorrent.com para las filas del catálogo de Stremio.

Rastreamos las secciones públicas de la web, extraemos los títulos que acaba de
añadir y los emparejamos con el catálogo real de Stremio (TMDB y Cinemeta) para
que al pulsarlos se abra la ficha con carátula y sinopsis, y se puedan pedir
los enlaces del addon con el identificador tt...
"""

import os
import re
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import requests

# Cargamos el .env de la carpeta del proyecto para tener la clave de TMDB,
# igual que hacemos con el resto de variables del addon.
_env_file = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"
)
if os.path.isfile(_env_file):
    with open(_env_file, "r", encoding="utf-8") as _f:
        for _line in _f:
            _line = _line.strip()
            if _line and not _line.startswith("#") and "=" in _line:
                _k, _v = _line.split("=", 1)
                os.environ.setdefault(_k.strip(), _v.strip().strip('"').strip("'"))

WOLFTORRENT_BASE = "https://wolftorrent.com"
# Proxy de lectura por si Cloudflare bloquea la IP del servidor: devuelve el
# HTML original de la pagina, asi que el parser sigue siendo el mismo.
PROXY_BASE = "https://r.jina.ai/https://wolftorrent.com"
TMDB_BASE = "https://api.themoviedb.org/3"
CINEMETA_BASE = "https://v3-cinemeta.strem.io"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

# La lista de la web cambia pocas veces y el emparejamiento con TMDB es caro,
# así que guardamos ambas cosas en memoria un buen rato.
TTL_LISTA = 1800
TTL_BUSQUEDA = 900
TTL_RESOLUCION = 86400
TTL_FALLO = 600
TIMEOUT = 15
TIMEOUT_PROXY = 30
MAX_TITULOS = 40
TRABAJADORES = 6

# Filas que van a anunciar en el manifiesto de Stremio. El identificador de
# cada una coincide con el de la URL /catalog/<tipo>/<id>.json.
CATALOGOS = {
    "wolftorrent-estrenos-peliculas": {
        "nombre": "WolfTorrent - Estrenos (Películas)",
        "tipo": "movie",
        "ruta": "/ultimos",
        "slugs": {"pelicula"},
        "ttl": TTL_LISTA,
    },
    "wolftorrent-estrenos-series": {
        "nombre": "WolfTorrent - Estrenos (Series)",
        "tipo": "series",
        "ruta": "/ultimos",
        "slugs": {"serie", "animacion", "documental", "telenovela"},
        "ttl": TTL_LISTA,
    },
    "wolftorrent-peliculas": {
        "nombre": "WolfTorrent - Películas",
        "tipo": "movie",
        "ruta": "/peliculas",
        "slugs": {"pelicula"},
        "ttl": 7200,
    },
    "wolftorrent-series": {
        "nombre": "WolfTorrent - Series",
        "tipo": "series",
        "ruta": "/series",
        "slugs": {"serie"},
        "ttl": 7200,
    },
    "wolftorrent-documentales": {
        "nombre": "WolfTorrent - Documentales",
        "tipo": "series",
        "ruta": "/documentales",
        "slugs": {"documental"},
        "ttl": 7200,
    },
    "wolftorrent-animaciones": {
        "nombre": "WolfTorrent - Animaciones",
        "tipo": "series",
        "ruta": "/animaciones",
        "slugs": {"animacion"},
        "ttl": 7200,
    },
}

# Puntuamos el título, el resumen y el año por separado: el resumen en
# castellano de la web es lo que desempata los títulos que se llaman igual.
PESO_TITULO = 0.45
PESO_RESUMEN = 0.40
PESO_ANIO = 0.15
UMBRAL_TITULO = 0.50
UMBRAL_PUNTUACION = 0.35
# Sin TMDB no hay resumen con el que desempatar, así que exigimos más parecido.
UMBRAL_CINEMETA = 0.70

_cache_listas: dict[str, tuple[float, int, list[dict]]] = {}
_cache_busquedas: dict[str, tuple[float, list[dict]]] = {}
_cache_resoluciones: dict[str, tuple[float, dict | None]] = {}
_LOCK = threading.Lock()


def _normalizar(texto: str) -> str:
    # quitamos tildes y signos para comparar títulos con otra ortografía
    plano = unicodedata.normalize("NFKD", texto or "")
    sin_tildes = "".join(c for c in plano if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", sin_tildes.lower()).strip()


def _tokens(texto: str) -> set[str]:
    return set(_normalizar(texto).split())


def _similitud(uno: str, otro: str) -> float:
    # jaccard sobre las palabras: dos sinopsis en castellano se parecen mucho
    palabras_uno = _tokens(uno)
    palabras_otro = _tokens(otro)
    if not palabras_uno or not palabras_otro:
        return 0.0
    comunes = len(palabras_uno & palabras_otro)
    return comunes / len(palabras_uno | palabras_otro)


# Articulos y palabras vacias que cambian entre castellano e ingles.
_ARTICULOS = frozenset({
    "el", "la", "los", "las", "un", "una", "unos", "unas",
    "the", "a", "an", "of", "and", "or",
})


def _raiz(palabra: str) -> str:
    # quitamos la plural y las terminaciones para que "altruistas" y
    # "altruists" sean la misma palabra
    if len(palabra) > 4 and palabra.endswith("es"):
        palabra = palabra[:-2]
    elif len(palabra) > 3 and palabra.endswith("s"):
        palabra = palabra[:-1]
    if len(palabra) > 4 and palabra.endswith("a"):
        palabra = palabra[:-1]
    return palabra


def _tokens_sin_articulos(texto: str) -> set[str]:
    return {
        _raiz(t)
        for t in _tokens(texto)
        if t not in _ARTICULOS
    }


def _similitud_sin_articulos(uno: str, otro: str) -> float:
    # compara ignorando los articulos: "los altruistas" ~ "the altruists"
    palabras_uno = _tokens_sin_articulos(uno)
    palabras_otro = _tokens_sin_articulos(otro)
    if not palabras_uno or not palabras_otro:
        return 0.0
    comunes = len(palabras_uno & palabras_otro)
    return comunes / len(palabras_uno | palabras_otro)


def _limpiar_titulo(titulo: str) -> str:
    # la web añade la calidad y la temporada al final: para buscar solo vale el título
    sin_calidad = re.sub(r"\[[^\]]*\]", " ", titulo or "")
    sin_temporada = re.sub(
        r"\s*[-–]\s*(?:\d+\s*(?:ª|a)?\s*Temporada|Season\s*\d+)\s*$",
        "",
        sin_calidad,
        flags=re.IGNORECASE,
    )
    return re.sub(r"\s+", " ", sin_temporada).strip(" -–")


def _formateos(bloque: str) -> list[str]:
    # sacamos los formatos disponibles (HDRip, BluRay-1080p...) de la tarjeta
    formatos = re.findall(r'class="wolf-card-format"[^>]*>\s*<strong>([^<]+)</strong>', bloque)
    return [f.strip() for f in formatos if f.strip()]


def _tarjetas(html: str) -> list[dict]:
    # cada contenido de la web es una tarjeta wolf-card con su ficha, su
    # carátula, su resumen y su fecha de subida
    tarjetas = []
    for bloque in html.split('<article class="wolf-card"')[1:]:
        enlace = re.search(r'class="wolf-card-poster" href="/([^/]+)/([^"]+)"', bloque)
        titulo = re.search(r'class="wolf-card-main"[^>]*>([^<]+)</a>', bloque)
        if not enlace or not titulo:
            continue

        resumen = re.search(r'class="wolf-card-summary">(.*?)</p>', bloque, re.S)
        caratula = re.search(r'data-original="([^"]+)"', bloque)
        fecha = re.search(r'data-wolf-age-date datetime="([^"]+)"', bloque)
        anio = re.search(r'class="wolf-card-meta"><span>(\d{4})</span>', bloque)

        tarjetas.append({
            "slug": enlace.group(1),
            "codigo": enlace.group(2),
            "titulo": titulo.group(1).strip(),
            "resumen": re.sub(r"<[^>]+>", "", resumen.group(1)).strip() if resumen else "",
            "anio": anio.group(1) if anio else "",
            "caratula": caratula.group(1) if caratula else "",
            "fecha": fecha.group(1) if fecha else "",
            "formatos": _formateos(bloque),
            "url": f"{WOLFTORRENT_BASE}/{enlace.group(1)}/{enlace.group(2)}",
        })
    return tarjetas


def _descargar_directo(ruta: str) -> str:
    # bajamos una sección de la web con un navegador de verdad para que nos la sirvan
    respuesta = requests.get(
        f"{WOLFTORRENT_BASE}{ruta}",
        headers={"User-Agent": USER_AGENT, "Accept-Language": "es-ES,es;q=0.9"},
        timeout=TIMEOUT,
    )
    respuesta.raise_for_status()
    return respuesta.text


def _descargar_via_proxy(ruta: str) -> str:
    # Respaldo: si la IP del servidor esta bloqueada por Cloudflare, leemos la
    # misma pagina a traves de un proxy que nos devuelve el HTML original.
    respuesta = requests.get(
        f"{PROXY_BASE}{ruta}",
        headers={"x-return-format": "html", "User-Agent": USER_AGENT},
        timeout=TIMEOUT_PROXY,
    )
    respuesta.raise_for_status()
    return respuesta.text


def _descargar(ruta: str) -> str:
    # intentamos la web directa y, si falla, tiramos del proxy
    try:
        html = _descargar_directo(ruta)
        if "wolf-card" in html:
            return html
        print(f"[WolfTorrent] La web no devolvio tarjetas, probamos el proxy")
    except Exception as exc:
        print(f"[WolfTorrent] Fallo la descarga directa ({type(exc).__name__}), probamos el proxy")

    html = _descargar_via_proxy(ruta)
    if "wolf-card" not in html:
        raise RuntimeError("no se han podido leer las tarjetas de la web")
    return html


def _lista(ruta: str, slugs: set[str], ttl: int = TTL_LISTA) -> list[dict]:
    # guardamos la página entera ya descargada y filtramos por tipo al servir:
    # varias filas pueden leer la misma ruta sin pisarse entre sí
    ahora = time.time()
    with _LOCK:
        guardado = _cache_listas.get(ruta)
        if guardado and ahora - guardado[0] < guardado[1]:
            return [t for t in guardado[2] if t["slug"] in slugs]

    tarjetas = _tarjetas(_descargar(ruta))
    with _LOCK:
        # si varias filas comparten la ruta, nos quedamos con el ttl más corto
        previo = _cache_listas.get(ruta)
        caducidad = min(ttl, previo[1]) if previo else ttl
        _cache_listas[ruta] = (ahora, caducidad, tarjetas)
    return [t for t in tarjetas if t["slug"] in slugs]


def _buscar(ruta: str, consulta: str, slugs: set[str]) -> list[dict]:
    # buscamos dentro de la web con su propio buscador, guardando el resultado
    # para no repetir la descarga con la misma búsqueda
    clave = f"{ruta}?q={consulta.strip().lower()}"
    ahora = time.time()
    with _LOCK:
        guardado = _cache_busquedas.get(clave)
        if guardado and ahora - guardado[0] < TTL_BUSQUEDA:
            return [t for t in guardado[1] if t["slug"] in slugs]

    tarjetas = _tarjetas(_descargar(f"{ruta}?q={quote(consulta, safe='')}"))
    with _LOCK:
        _cache_busquedas[clave] = (ahora, tarjetas)
    return [t for t in tarjetas if t["slug"] in slugs]


def _api_key_tmdb() -> str:
    return os.environ.get("TMDB_API_KEY", "").strip()


def _buscar_tmdb(consulta: str, tipo: str) -> list[dict]:
    # buscamos en TMDB en castellano: los títulos y las sinopsis en español son
    # los que mejor encajan con lo que pone la web
    ruta = "/search/tv" if tipo == "series" else "/search/movie"
    try:
        respuesta = requests.get(
            f"{TMDB_BASE}{ruta}",
            params={
                "api_key": _api_key_tmdb(),
                "query": consulta,
                "language": "es-ES",
                "include_adult": "false",
            },
            headers={"User-Agent": USER_AGENT},
            timeout=TIMEOUT,
        )
        if not respuesta.ok:
            return []
        return respuesta.json().get("results", []) or []
    except Exception as exc:
        print(f"[WolfTorrent] TMDB no respondió ({type(exc).__name__})")
        return []


def _imdb_de_tmdb(tmdb_id: int, tipo: str) -> str:
    # el identificador tt... es el que entiende Stremio y el que espera el addon
    ruta = "/tv" if tipo == "series" else "/movie"
    try:
        respuesta = requests.get(
            f"{TMDB_BASE}{ruta}/{tmdb_id}/external_ids",
            params={"api_key": _api_key_tmdb()},
            headers={"User-Agent": USER_AGENT},
            timeout=TIMEOUT,
        )
        if not respuesta.ok:
            return ""
        return (respuesta.json() or {}).get("imdb_id") or ""
    except Exception:
        return ""


def _buscar_cinemeta(consulta: str, tipo: str) -> list[dict]:
    # Cinemeta es el respaldo cuando no hay clave de TMDB o el título no aparece
    try:
        respuesta = requests.get(
            f"{CINEMETA_BASE}/catalog/{tipo}/top/search={quote(consulta, safe='')}.json",
            headers={"User-Agent": USER_AGENT},
            timeout=TIMEOUT,
        )
        if not respuesta.ok:
            return []
        return respuesta.json().get("metas", []) or []
    except Exception as exc:
        print(f"[WolfTorrent] Cinemeta no respondió ({type(exc).__name__})")
        return []


def _puntuar(
    consulta: str,
    resumen: str,
    anio: str,
    nombre: str,
    original: str,
    overview: str,
    anio_candidato: str,
    anio_pista: str = "",
) -> float:
    # el título manda, pero el resumen en castellano desempata las homonimias
    puntuacion_titulo = max(_similitud(consulta, nombre), _similitud(consulta, original))
    puntuacion_resumen = _similitud(resumen, overview) if resumen and overview else 0.0
    if anio and anio_candidato:
        puntuacion_anio = 1.0 if anio == anio_candidato else 0.0
    elif anio_pista and anio_candidato.isdigit():
        # sin año en la tarjeta usamos el de la subida como pista suave
        puntuacion_anio = 0.5 if abs(int(anio_candidato) - int(anio_pista)) <= 1 else 0.0
    else:
        puntuacion_anio = 0.0
    return (
        PESO_TITULO * puntuacion_titulo
        + PESO_RESUMEN * puntuacion_resumen
        + PESO_ANIO * puntuacion_anio
    )


def _similitud_de_titulo(consulta: str, nombre: str) -> float:
    # Los titulos suelen venir traducidos ("Los altruistas" = "The Altruists"), asi
    # que comparamos las palabras que quedan al quitar los articulos.
    return max(_similitud(consulta, nombre), _similitud_sin_articulos(consulta, nombre))


def _candidato_tmdb(
    consulta: str,
    resumen: str,
    anio: str,
    tipo: str,
    anio_pista: str = "",
) -> dict | None:
    mejor = None
    for candidato in _buscar_tmdb(consulta, tipo)[:10]:
        nombre = candidato.get("title") or candidato.get("name") or ""
        original = candidato.get("original_title") or candidato.get("original_name") or ""
        anio_candidato = str(candidato.get("first_air_date") or candidato.get("release_date") or "")[:4]
        puntuacion = _puntuar(
            consulta,
            resumen,
            anio,
            nombre,
            original,
            candidato.get("overview") or "",
            anio_candidato,
            anio_pista,
        )
        similitud_titulo = max(_similitud(consulta, nombre), _similitud(consulta, original))
        if mejor is None or puntuacion > mejor["puntuacion"]:
            mejor = {
                "puntuacion": puntuacion,
                "similitud_titulo": similitud_titulo,
                "nombre": nombre,
                "anio": anio_candidato,
                "poster": candidato.get("poster_path") or "",
                "tmdb_id": candidato.get("id"),
            }
    if not mejor:
        return None
    if mejor["puntuacion"] < UMBRAL_PUNTUACION or mejor["similitud_titulo"] < UMBRAL_TITULO:
        return None

    imdb_id = _imdb_de_tmdb(mejor["tmdb_id"], tipo)
    if not imdb_id:
        return None

    mejor["imdb_id"] = imdb_id
    return mejor


def _anio_de_subida(fecha: str) -> str:
    # la fecha de subida nos dice de qué época es el contenido, aunque la
    # tarjeta no traiga el año (en las series no viene)
    return (fecha or "")[:4]


def _anio_encaja(anio_candidato: str, anio: str, anio_pista: str) -> bool:
    # el año de la tarjeta manda; el de subida solo sirve como pista
    if anio:
        return not anio_candidato or anio == anio_candidato
    if anio_pista and anio_candidato.isdigit():
        return abs(int(anio_candidato) - int(anio_pista)) <= 2
    return True


def _candidato_cinemeta(consulta: str, anio: str, tipo: str, anio_pista: str = "") -> dict | None:
    # Sin TMDB no hay resumen con el que desempatar. Cinemeta ordena por
    # relevancia y solo devuelve un resultado cuando la busqueda es especifica,
    # asi que en ese caso su top-1 es de fiar aunque este traducido.
    candidatos = []
    for candidato in _buscar_cinemeta(consulta, tipo)[:10]:
        nombre = candidato.get("name") or ""
        if not candidato.get("id"):
            continue
        candidatos.append({
            "similitud": _similitud_de_titulo(consulta, nombre),
            "nombre": nombre,
            "anio": str(candidato.get("releaseInfo") or "")[:4],
            "poster": candidato.get("poster") or "",
            "imdb_id": candidato.get("id") or "",
        })
    if not candidatos:
        return None

    mejor_similitud = max(c["similitud"] for c in candidatos)
    iguales = [c for c in candidatos if c["similitud"] == mejor_similitud]

    # Un solo resultado: la busqueda fue especifica y nos fiamos de el,
    # aunque el titulo este traducido.
    if len(iguales) == 1 and len(candidatos) == 1:
        mejor = iguales[0]
        if not _anio_encaja(mejor["anio"], anio, anio_pista):
            return None
        return mejor

    # Varios candidatos: solo nos quedan los que se parecen de verdad.
    parecidos = [c for c in candidatos if c["similitud"] >= UMBRAL_CINEMETA]
    if not parecidos:
        return None

    # Si siguen siendo varios, el año de la tarjeta es lo que desempata.
    if len(parecidos) > 1 and anio:
        con_anio = [c for c in parecidos if c["anio"] == anio]
        if len(con_anio) == 1:
            return con_anio[0]
        if not con_anio:
            return None
    elif len(parecidos) > 1:
        # sin año no sabemos cual es: descartamos antes de equivocar el título
        return None

    mejor = max(parecidos, key=lambda c: c["similitud"])
    if not _anio_encaja(mejor["anio"], anio, anio_pista):
        return None
    return mejor


def _resolver(
    titulo: str,
    resumen: str,
    anio: str,
    tipo: str,
    anio_pista: str = "",
) -> dict | None:
    # buscamos el título en TMDB y, si no hay clave o no aparece, en Cinemeta
    consulta = _limpiar_titulo(titulo)
    if not consulta:
        return None

    if _api_key_tmdb():
        candidato = _candidato_tmdb(consulta, resumen, anio, tipo, anio_pista)
        if candidato:
            return candidato

    return _candidato_cinemeta(consulta, anio, tipo, anio_pista)


def _resolucion(titulo: str, resumen: str, anio: str, tipo: str, anio_pista: str = "") -> dict | None:
    # el emparejamiento no cambia en horas, así que lo cacheamos por título;
    # los fallos se guardan poco tiempo por si la web o el catálogo estaban caídos
    clave = f"{tipo}|{_normalizar(_limpiar_titulo(titulo))}"
    ahora = time.time()
    with _LOCK:
        guardado = _cache_resoluciones.get(clave)
        if guardado:
            caducidad = TTL_RESOLUCION if guardado[1] else TTL_FALLO
            if ahora - guardado[0] < caducidad:
                return guardado[1]

    resultado = _resolver(titulo, resumen, anio, tipo, anio_pista)
    with _LOCK:
        _cache_resoluciones[clave] = (ahora, resultado)
    return resultado


def _poster_de(candidato: dict, tarjeta: dict) -> str:
    # preferimos la carátula de TMDB y, si no hay, la de la propia web
    poster = candidato.get("poster") or ""
    if poster:
        if poster.startswith("http"):
            return poster
        return f"https://image.tmdb.org/t/p/w500/{poster.lstrip('/')}"

    caratula = tarjeta.get("caratula") or ""
    if not caratula:
        return ""
    if not caratula.startswith("/"):
        return caratula
    origen = f"{WOLFTORRENT_BASE}{caratula}"
    return (
        "https://images.weserv.nl/?url="
        + quote(origen.replace("https://", ""), safe="")
        + "&output=jpg&w=300&h=450&fit=inside&we=1&q=85"
    )


def _descripcion(tarjeta: dict, candidato: dict) -> str:
    # juntamos la sinopsis de la web con los datos de la descarga
    partes = []
    if tarjeta["resumen"]:
        partes.append(tarjeta["resumen"])
    detalles = []
    anio = tarjeta["anio"] or candidato.get("anio")
    if anio:
        detalles.append(f"Año {anio}")
    if tarjeta["formatos"]:
        detalles.append(", ".join(tarjeta["formatos"][:4]))
    if detalles:
        partes.append(" · ".join(detalles))
    return "\n\n".join(partes)


def _meta(tarjeta: dict, candidato: dict, tipo: str) -> dict:
    # montamos la ficha corta que Stremio muestra en la fila
    meta = {
        "id": candidato["imdb_id"],
        "type": tipo,
        "name": candidato.get("nombre") or _limpiar_titulo(tarjeta["titulo"]),
        "poster": _poster_de(candidato, tarjeta),
        "description": _descripcion(tarjeta, candidato),
    }
    anio = candidato.get("anio") or tarjeta["anio"]
    if anio:
        meta["releaseInfo"] = anio
    return meta


def _emparejar(tarjetas: list[dict], tipo: str) -> list[dict]:
    # buscamos en paralelo el título de cada tarjeta y montamos las fichas
    def buscar(tarjeta: dict) -> tuple[dict, dict | None]:
        candidato = _resolucion(
            tarjeta["titulo"],
            tarjeta["resumen"],
            tarjeta["anio"],
            tipo,
            _anio_de_subida(tarjeta.get("fecha", "")),
        )
        return tarjeta, candidato

    with ThreadPoolExecutor(max_workers=TRABAJADORES) as pool:
        emparejados = list(pool.map(buscar, tarjetas))

    metas = []
    vistos = set()
    for tarjeta, candidato in emparejados:
        if not candidato:
            continue
        if candidato["imdb_id"] in vistos:
            continue
        vistos.add(candidato["imdb_id"])
        metas.append(_meta(tarjeta, candidato, tipo))
    return metas


def obtener_fila(catalogo_id: str, skip: int = 0, busqueda: str = "") -> list[dict]:
    # devolvemos las fichas de una fila del catálogo ya emparejadas con Stremio
    definicion = CATALOGOS.get(catalogo_id)
    if not definicion:
        return []

    tipo = definicion["tipo"]
    if busqueda:
        # con búsqueda usamos el buscador de la propia web
        tarjetas = _buscar("/buscar", busqueda, definicion["slugs"])
    else:
        tarjetas = _lista(definicion["ruta"], definicion["slugs"], definicion["ttl"])
    if not tarjetas:
        return []

    metas = _emparejar(tarjetas, tipo)
    return metas[skip:skip + MAX_TITULOS]


def limpiar_cache() -> None:
    # vaciamos las cachés: lo usamos en las pruebas y cuando cambia la web
    with _LOCK:
        _cache_listas.clear()
        _cache_busquedas.clear()
        _cache_resoluciones.clear()
