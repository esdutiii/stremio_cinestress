import hashlib
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote, urlparse

import requests

from core.rate_limit import bloquear_fuente, esta_bloqueado_fuente, hasta_de_aviso, huella_de

# Fuentes extra tipo Bambi: se consultan los addons de Stremio con la clave de
# AllDebrid en la URL, así solo devuelven lo que ya está en caché del debrid.
MAX_POR_FUENTE = 6
MAX_TOTAL = 18
# Con 4K activo dejamos más margen: hay menos enlaces cacheados por título.
MAX_POR_FUENTE_4K = 10
MAX_TOTAL_4K = 30
DESCARTAR_SIN_CALIDAD = False
CACHE_TTL = 600
CACHE_TTL_VACIO = 60
CACHE_VERSION = 5
IMDB_CACHE_TTL = 86400
REQUEST_TIMEOUT = 15

# Calidades que entiende el selector: 4K, 1080p, 720p y SD (576p o menos).
CALIDADES_VALIDAS = (2160, 1080, 720, 480)
CALIDADES_POR_DEFECTO = frozenset({1080, 720, 480})

TORRENTIO_BASE = "https://torrentio.strem.fun"
PEERFLIX_BASE = "https://addon.peerflix.mov"
PELIS_HOST = "pelis-addon.com"
CINEMETA_BASE = "https://v3-cinemeta.strem.io"

FUENTES = {
    "torrentio": ("Torrentio", TORRENTIO_BASE),
    "peerflix": ("Peerflix", PEERFLIX_BASE),
    "pelis": ("PeLis", ""),
}

# Peerflix agrega webs internacionales: exigimos audio en castellano.
FUENTES_CASTELLANO = {"Peerflix"}

# Torrentio ya se limita a webs en castellano: solo quitamos lo marcado como latino.
FUENTES_SIN_LATINO = {"Torrentio"}

# Torrentio agrega muchas webs internacionales: lo limitamos a las dos de castellano.
# Peerflix se configura igual que en su web: castellano, sin 3D y solo cacheados.
CONFIG_FUENTE = {
    "torrentio": "providers=mejortorrent,wolfmax4k|language=spanish",
    "peerflix": "language=es-ES|qualityfilter=threed|debridoptions=nodownloadlinks",
}

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

# Marcadores de error que devuelven los addons cuando la clave del debrid no vale.
_ERROR_RX = re.compile(
    r"invalid\s+alldebrid|invalid\s+api\s*key|apikey|api\s+key|not\s+cached|"
    r"no\s+cacheado|debrid\s+error|torrent\s+not\s+cached|expired|blocked|"
    r"failed_access",
    re.IGNORECASE,
)

_RESOLUCIONES = (
    (2160, re.compile(r"(?<!\d)(?:2160p?|4k|uhd)(?!\d)", re.IGNORECASE)),
    (1080, re.compile(r"(?<!\d)(?:1080p?|fhd)(?!\d)", re.IGNORECASE)),
    (720, re.compile(r"(?<!\d)720p?(?!\d)", re.IGNORECASE)),
    (576, re.compile(r"(?<!\d)576p?(?!\d)", re.IGNORECASE)),
    (480, re.compile(r"(?<!\d)480p?(?!\d)", re.IGNORECASE)),
    (360, re.compile(r"(?<!\d)360p?(?!\d)", re.IGNORECASE)),
)

_SIZE_RX = re.compile(r"([\d.,]+)\s*(tb|gib|gb|mib|mb)\b", re.IGNORECASE)
_CASTELLANO_RX = re.compile(
    r"🇪🇸|castellano|espa[ñn]ol|spanish|es-en|es/en|(?<![a-z])\[?esp\]?(?![a-z])",
    re.IGNORECASE,
)
_LATINO_RX = re.compile(r"latino|🇲🇽|🇦🇷|🇨🇱|🇨🇴", re.IGNORECASE)
_PELIS_URL_RX = re.compile(r"^https://pelis-addon\.com/([A-Za-z0-9_-]{8,64})(?:/manifest\.json)?/?$")
_PELIS_IDIOMA_RX = re.compile(r"🔊\s*([^\n]+)")
_SERIE_RX = re.compile(r"(?i)(?<![a-z0-9])s\d{1,2}(?:e\d{1,3})?(?![a-z0-9])")
_SEEDERS_RX = (
    re.compile(r"👤\s*(\d+)"),
    re.compile(r"👥\s*(\d+)"),
    re.compile(r"seeders?\s*[:=]?\s*(\d+)", re.IGNORECASE),
    re.compile(r"semillas?\s*[:=]?\s*(\d+)", re.IGNORECASE),
)

_CACHE: dict[tuple, tuple[float, list[dict], float]] = {}
_IMDB_CACHE: dict[tuple, tuple[float, str | None]] = {}
_LOCK = threading.Lock()


def calidad_de(texto: str) -> int:
    # Sacamos la resolución del nombre o del título del stream; 0 si no la dice.
    for valor, patron in _RESOLUCIONES:
        if patron.search(texto or ""):
            return valor
    return 0


def normalizar_calidades(calidades=None) -> frozenset[int]:
    # Convertimos lo que llega de la configuración en un conjunto de calidades válidas.
    if calidades is None:
        return CALIDADES_POR_DEFECTO
    if isinstance(calidades, (str, int)):
        calidades = [calidades]
    valores = set()
    for valor in calidades:
        try:
            numero = int(str(valor).strip())
        except (TypeError, ValueError):
            continue
        if numero in CALIDADES_VALIDAS:
            valores.add(numero)
    return frozenset(valores) or CALIDADES_POR_DEFECTO


def cubo_de_calidad(calidad: int) -> int:
    # Agrupamos 576p, 480p y 360p como SD y dejamos el resto en su tramo.
    if calidad >= 2000:
        return 2160
    if calidad >= 1000:
        return 1080
    if calidad >= 700:
        return 720
    return 480


def calidad_permitida(calidad: int, calidades=None) -> bool:
    # Las fuentes sin resolución declarada solo pasan si el usuario admite 1080p.
    permitidas = normalizar_calidades(calidades)
    if not calidad:
        return 1080 in permitidas
    return cubo_de_calidad(calidad) in permitidas


def tamano_en_bytes(texto: str) -> int:
    # Convertimos el tamaño que muestran los addons a bytes para poder ordenar.
    match = _SIZE_RX.search(texto or "")
    if not match:
        return 0
    try:
        valor = float(match.group(1).replace(",", "."))
    except ValueError:
        return 0
    unidad = match.group(2).lower()
    multiplicador = {
        "tb": 1024 ** 4,
        "gib": 1024 ** 3,
        "gb": 1024 ** 3,
        "mib": 1024 ** 2,
        "mb": 1024 ** 2,
    }.get(unidad, 0)
    return int(valor * multiplicador)


def seeders_de(texto: str) -> int:
    # Los addons no tienen un campo de seeds: lo leemos del texto del título.
    for patron in _SEEDERS_RX:
        match = patron.search(texto or "")
        if match:
            return int(match.group(1))
    return 0


def hash_de_url(url: str) -> str:
    # En modo debrid la URL es /resolve/alldebrid/<token>/<hash>/...: el hash va en la ruta.
    match = re.search(r"/([a-fA-F0-9]{40})(?:/|$)", url or "")
    return match.group(1).lower() if match else ""


def es_episodio(texto: str, season: int, episode: int) -> bool:
    # Comprobamos que el stream apunta al episodio pedido y no a otro capítulo del pack.
    texto = texto or ""
    patrones = (
        rf"(?i)s0*{season}[\W_]?e0*{episode}(?!\d)",
        rf"(?i)(?<!\d){season}[x.]0*{episode}(?!\d)",
        rf"(?i)season\s*0*{season}\s*episode\s*0*{episode}",
    )
    if any(re.search(patron, texto) for patron in patrones):
        return True

    # Las webs españolas numeran como "Cap.101" (T1E01) o "Cap.1109" (T11E09).
    for match in re.finditer(r"(?i)cap\.?\s*(\d{3,4})(?:\s*[-_]\s*(\d{3,4}))?", texto):
        for grupo in match.groups():
            if grupo:
                if int(grupo[:-2]) == season and int(grupo[-2:]) == episode:
                    return True
    return False


def es_castellano(texto: str) -> bool:
    # Exigimos una marca clara de castellano; si solo dice "latino", lo descartamos.
    if _LATINO_RX.search(texto or "") and not re.search(r"castellano|🇪🇸", texto or "", re.IGNORECASE):
        return False
    return bool(_CASTELLANO_RX.search(texto or ""))


def es_latino(texto: str) -> bool:
    # Fuentes que ya son de webs castellanas: solo descartamos lo marcado como latino.
    texto = texto or ""
    if not _LATINO_RX.search(texto):
        return False
    return not re.search(r"castellano|🇪🇸", texto, re.IGNORECASE)


def normalizar_pelis_url(url: str) -> str:
    # Aceptamos solo manifiestos de PeLis y nos quedamos con la base del usuario.
    match = _PELIS_URL_RX.match((url or "").strip())
    return f"https://{PELIS_HOST}/{match.group(1)}" if match else ""


def es_idioma_castellano(texto: str) -> bool:
    # En PeLis el primer idioma de la descripción manda; "puede ser latino" se descarta.
    match = _PELIS_IDIOMA_RX.search(texto or "")
    if not match:
        return False
    idioma = match.group(1).split(" - ")[0].strip().lower()
    if "latino" in idioma:
        return False
    return idioma.startswith("español") or idioma.startswith("espanol") or idioma.startswith("castellano")


def parse_pelis_streams(payload: dict, source: str = "PeLis", calidades=None) -> list[dict]:
    # PeLis devuelve enlaces /play/ ya resueltos, con calidad, idioma y filename.
    hits = []
    for raw in (payload or {}).get("streams") or []:
        url = (raw.get("url") or "").strip()
        if not url.startswith(f"https://{PELIS_HOST}/"):
            continue
        name = raw.get("name") or ""
        if "⚡" not in name:
            continue
        descripcion = raw.get("description") or ""
        filename = (raw.get("behaviorHints") or {}).get("filename") or ""
        if not es_idioma_castellano(descripcion):
            continue
        calidad = calidad_de(f"{name} {filename}")
        if not calidad_permitida(calidad, calidades):
            continue
        if calidad == 0 and DESCARTAR_SIN_CALIDAD:
            continue
        hits.append(
            {
                "source": source,
                "hash": "",
                "dedupe_key": filename or f"{name}|{descripcion}",
                "name": name.strip(),
                "title": descripcion.strip(),
                "url": url,
                "quality": calidad,
                "seeders": 0,
                "size": tamano_en_bytes(descripcion),
            }
        )
    return hits


def es_error(name: str, title: str, url: str) -> bool:
    # Descartamos los avisos que los addons devuelven como si fueran una fuente.
    texto = f"{name or ''} {title or ''}".strip()
    if "/videos/" in (url or "") and "error" in texto.lower():
        return True
    return bool(_ERROR_RX.search(texto))


def aviso_de_bloqueo(payload: dict) -> tuple[str, int]:
    # PeLis devuelve un pseudo-stream "Error" cuando bloquea la configuración.
    for raw in (payload or {}).get("streams") or []:
        texto = f"{raw.get('name') or ''} {raw.get('description') or ''}".strip()
        hasta = hasta_de_aviso(texto)
        if hasta:
            return texto, hasta
    return "", 0


def esta_cacheado(name: str, title: str) -> bool:
    # Con la clave del debrid en la URL, Torrentio y Peerflix marcan lo cacheado
    # con [AD+] o ⚡; todo lo demás ([AD download]) habría que descargarlo antes.
    texto = f"{name or ''} {title or ''}"
    return "[ad+]" in texto.lower() or "⚡" in texto


def parse_streams(
    payload: dict,
    source: str,
    season: int | None = None,
    episode: int | None = None,
    calidades=None,
) -> list[dict]:
    # Convertimos la respuesta de un addon en fuentes ya filtradas y ordenables.
    hits = []
    for raw in (payload or {}).get("streams") or []:
        name = raw.get("name") or ""
        title = raw.get("title") or ""
        url = raw.get("url") or ""
        filename = (raw.get("behaviorHints") or {}).get("filename") or ""
        if es_error(name, title, url) or not esta_cacheado(name, title):
            continue
        if not url.startswith("http"):
            continue
        texto_idioma = f"{name} {title} {filename}"
        if source in FUENTES_CASTELLANO and not es_castellano(texto_idioma):
            continue
        if source in FUENTES_SIN_LATINO and es_latino(texto_idioma):
            continue
        # Torrentio elige el archivo dentro del pack y lo deja en behaviorHints.filename.
        if season is not None and episode is not None and not es_episodio(texto_idioma, season, episode):
            continue
        # Una película no debe recibir capítulos sueltos o packs de una serie con el mismo nombre.
        if season is None and _SERIE_RX.search(texto_idioma):
            continue
        # La calidad se lee del nombre y de la primera línea; el tracker puede llamarse "Wolfmax4k".
        primera_linea = title.split("\n", 1)[0]
        calidad = calidad_de(f"{name} {primera_linea} {filename}")
        if not calidad_permitida(calidad, calidades):
            continue
        if calidad == 0 and DESCARTAR_SIN_CALIDAD:
            continue
        info_hash = hash_de_url(url) or (raw.get("infoHash") or "").lower()
        if len(info_hash) != 40:
            continue
        hits.append(
            {
                "source": source,
                "hash": info_hash,
                "dedupe_key": info_hash,
                "name": name.strip(),
                "title": title.strip(),
                "url": url,
                "quality": calidad,
                "seeders": seeders_de(title),
                "size": tamano_en_bytes(title),
            }
        )
    return hits


def _peso(hit: dict) -> tuple[int, int, int]:
    return (hit.get("quality") or 0, hit.get("seeders") or 0, hit.get("size") or 0)


def deduplicar(hits: list[dict]) -> list[dict]:
    # Un mismo torrent puede salir en varias fuentes: nos quedamos con la mejor copia.
    mejores: dict[str, dict] = {}
    for hit in hits:
        clave = hit.get("dedupe_key") or hit.get("hash") or ""
        anterior = mejores.get(clave)
        if anterior is None or _peso(hit) > _peso(anterior):
            mejores[clave] = hit
    return list(mejores.values())


def clasificar(hits: list[dict]) -> list[dict]:
    # De mejor a peor: calidad, seeds y tamaño. Lo que no dice resolución va al final.
    return sorted(
        hits,
        key=lambda h: (-(h.get("quality") or 0), -(h.get("seeders") or 0), -(h.get("size") or 0), h.get("title", "")),
    )


def url_de_fuente(source: str, media: str, stream_id: str, ad_key: str) -> str:
    # Montamos la URL del addon con su configuración y la clave del debrid.
    base = FUENTES[source][1]
    extra = CONFIG_FUENTE.get(source, "")
    config = f"{extra}|alldebrid={quote(ad_key, safe='')}" if extra else f"alldebrid={quote(ad_key, safe='')}"
    return f"{base}/{config}/stream/{media}/{stream_id}.json"


def _pedir(
    source: str,
    media: str,
    stream_id: str,
    ad_key: str = "",
    season: int | None = None,
    episode: int | None = None,
    pelis_url: str = "",
    calidades=None,
) -> list[dict]:
    # Consulta de una fuente concreta, con su configuración y la clave del debrid en la ruta.
    label = FUENTES[source][0]
    huella = ""
    if source == "pelis":
        huella = huella_de(pelis_url)
        bloqueo = esta_bloqueado_fuente(huella)
        if bloqueo:
            hora = time.strftime("%d/%m %H:%M", time.localtime(bloqueo["hasta"]))
            print(f"[Extras] {label}: configuración bloqueada hasta {hora}")
            return []
        url = f"{pelis_url}/stream/{media}/{stream_id}.json"
    else:
        url = url_de_fuente(source, media, stream_id, ad_key)
    try:
        res = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=REQUEST_TIMEOUT)
        if not res.ok:
            print(f"[Extras] {label}: HTTP {res.status_code}")
            return []
        payload = res.json()
    except Exception as exc:
        print(f"[Extras] {label}: fallo de red ({type(exc).__name__})")
        return []
    if source == "pelis":
        aviso, hasta = aviso_de_bloqueo(payload)
        if hasta:
            bloquear_fuente(huella, hasta, "aviso de PeLis")
            hora = time.strftime("%d/%m %H:%M", time.localtime(hasta))
            print(f"[Extras] {label}: bloqueada hasta {hora}")
            return []
        return parse_pelis_streams(payload, label, calidades)
    return parse_streams(payload, label, season=season, episode=episode, calidades=calidades)


def _imdb_desde_tmdb(tmdb_id: int, item_type: str) -> str | None:
    # Si hay clave de TMDB, la conversión es directa y fiable.
    api_key = os.environ.get("TMDB_API_KEY", "").strip()
    if not api_key:
        return None
    tipo = "tv" if item_type in ("series", "tv") else "movie"
    try:
        res = requests.get(
            f"https://api.themoviedb.org/3/{tipo}/{tmdb_id}/external_ids",
            params={"api_key": api_key},
            timeout=8,
        )
        if res.ok:
            return (res.json().get("imdb_id") or "").strip() or None
    except Exception:
        pass
    return None


def _imdb_desde_cinemeta(tmdb_id: int, item_type: str, title: str, year: str) -> str | None:
    # Sin clave de TMDB, buscamos en Cinemeta y confirmamos el moviedb_id de la ficha.
    tipo = "series" if item_type in ("series", "tv") else "movie"
    try:
        res = requests.get(
            f"{CINEMETA_BASE}/catalog/{tipo}/top/search={quote(title, safe='')}.json",
            headers={"User-Agent": USER_AGENT},
            timeout=8,
        )
        metas = (res.json().get("metas") or []) if res.ok else []
    except Exception:
        return None

    def coincide_anio(meta: dict) -> bool:
        return not year or str(meta.get("releaseInfo") or "")[:4] == str(year)[:4]

    candidatos = sorted(metas[:8], key=lambda m: 0 if coincide_anio(m) else 1)[:5]
    for meta in candidatos:
        imdb_id = (meta.get("id") or "").strip()
        if not imdb_id.startswith("tt"):
            continue
        try:
            ficha = requests.get(
                f"{CINEMETA_BASE}/meta/{tipo}/{imdb_id}.json",
                headers={"User-Agent": USER_AGENT},
                timeout=8,
            )
            detalle = (ficha.json().get("meta") or {}) if ficha.ok else {}
        except Exception:
            continue
        if str(detalle.get("moviedb_id") or "") == str(tmdb_id):
            return imdb_id
    return None


def imdb_id_for(tmdb_id: int, item_type: str, request_id: str | None, title: str | None, year: str | None) -> str | None:
    # Torrentio y Peerflix piden IMDb: reutilizamos el tt de la petición o lo resolvemos.
    request_id = (request_id or "").strip()
    if re.fullmatch(r"tt\d+", request_id):
        return request_id
    if not tmdb_id:
        return None

    clave = (item_type, int(tmdb_id))
    ahora = time.time()
    with _LOCK:
        guardado = _IMDB_CACHE.get(clave)
        if guardado and ahora - guardado[0] < IMDB_CACHE_TTL:
            return guardado[1]

    imdb_id = _imdb_desde_tmdb(int(tmdb_id), item_type)
    if not imdb_id and title:
        imdb_id = _imdb_desde_cinemeta(int(tmdb_id), item_type, title, year or "")

    with _LOCK:
        _IMDB_CACHE[clave] = (ahora, imdb_id)
    return imdb_id


def recortar_por_fuente(
    hits: list[dict],
    activas: list[str],
    max_por_fuente: int = MAX_POR_FUENTE,
    max_total: int = MAX_TOTAL,
) -> list[dict]:
    # Agrupamos por buscador y dejamos como mucho el máximo configurado de cada uno.
    por_fuente: dict[str, list[dict]] = {}
    for hit in hits:
        por_fuente.setdefault(hit["source"], []).append(hit)

    salida: list[dict] = []
    for fuente in activas:
        etiqueta = FUENTES[fuente][0]
        salida.extend(clasificar(por_fuente.get(etiqueta, []))[:max_por_fuente])
    return salida[:max_total]


def get_extra_streams(
    *,
    tmdb_id: int,
    item_type: str,
    request_id: str | None = None,
    title: str | None = None,
    year: str | None = None,
    season: int | None = None,
    episode: int | None = None,
    ad_key: str = "",
    sources: list[str] | None = None,
    pelis_url: str = "",
    calidades=None,
) -> list[dict]:
    # Devuelve las fuentes extra ya filtradas, deduplicadas y recortadas por buscador.
    permitidas = normalizar_calidades(calidades)
    activas = [
        s for s in (sources or [])
        if s in FUENTES and (s != "pelis" or pelis_url)
    ]
    if not activas or (any(s != "pelis" for s in activas) and not ad_key):
        return []

    imdb_id = imdb_id_for(tmdb_id, item_type, request_id, title, year)
    if not imdb_id:
        return []

    media = "series" if item_type in ("series", "tv") else "movie"
    stream_id = f"{imdb_id}:{season}:{episode}" if media == "series" else imdb_id
    # La caché va por clave: los enlaces resueltos llevan el token del debrid de cada usuario.
    huella_clave = hashlib.sha256(ad_key.encode("utf-8")).hexdigest()[:16]
    huella_pelis = hashlib.sha256(pelis_url.encode("utf-8")).hexdigest()[:8]
    clave_cache = (
        CACHE_VERSION,
        media,
        stream_id,
        tuple(sorted(activas)),
        huella_clave,
        huella_pelis,
        tuple(sorted(permitidas)),
    )
    ahora = time.time()
    with _LOCK:
        guardado = _CACHE.get(clave_cache)
        if guardado and ahora - guardado[0] < guardado[2]:
            return guardado[1]

    resultados: list[dict] = []
    with ThreadPoolExecutor(max_workers=len(activas)) as pool:
        tareas = [
            pool.submit(
                _pedir,
                fuente,
                media,
                stream_id,
                ad_key,
                season,
                episode,
                pelis_url,
                permitidas,
            )
            for fuente in activas
        ]
        for tarea in tareas:
            try:
                resultados.extend(tarea.result())
            except Exception as exc:
                print(f"[Extras] Fallo al recoger una fuente: {type(exc).__name__}")

    unicos = deduplicar(resultados)
    # Con 4K activo mostramos más opciones: hay menos enlaces cacheados por título.
    con_4k = 2160 in permitidas
    salida = recortar_por_fuente(
        unicos,
        activas,
        MAX_POR_FUENTE_4K if con_4k else MAX_POR_FUENTE,
        MAX_TOTAL_4K if con_4k else MAX_TOTAL,
    )
    conteo = {FUENTES[f][0]: sum(1 for h in unicos if h["source"] == FUENTES[f][0]) for f in activas}
    print(
        "[Extras] "
        + " | ".join(f"{nombre}: {total}" for nombre, total in conteo.items())
        + f" -> {len(salida)} mostradas"
    )
    with _LOCK:
        # Una respuesta vacía puede ser un fallo puntual: la guardamos solo un minuto.
        _CACHE[clave_cache] = (ahora, salida, CACHE_TTL if salida else CACHE_TTL_VACIO)
    return salida


def es_url_permitida(url: str) -> bool:
    # Solo redirigimos a los addons que consultamos, nunca a una URL arbitraria.
    try:
        partes = urlparse(url)
    except Exception:
        return False
    return partes.scheme == "https" and partes.hostname in {
        "torrentio.strem.fun",
        "addon.peerflix.mov",
        PELIS_HOST,
    }
