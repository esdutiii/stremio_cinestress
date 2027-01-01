import os
import time
from typing import Any
from urllib.parse import urlparse

from core.crypto import decrypt_link
from core.database import (
    get_all_nebula_series_links,
    get_all_series_links,
    get_connection,
    get_movie_links,
    get_nebula_episode_links,
    get_nebula_movie_links,
    get_series_links,
)
from core.extra_sources import normalizar_calidades

# Límite de enlaces de la BBDD que devolvemos por película o episodio.
MAX_BBDD_STREAMS = 6

# Hosts válidos para los enlaces de 1fichier de la BBDD.
_HOSTS_1FICHIER = {"1fichier.com", "www.1fichier.com"}

# Estados de la cola de keepalive: los verificados van primero y los muertos se descartan.
_ESTADO_RANK = {
    "ok": 0,
    "procesando": 1,
    "pendiente": 2,
    None: 3,
}

# Los mirrors nuevos viven en la tabla 'subidas' (BBDD de keepalive), no en el catálogo.
_MIRROR_RETRY_SECS = 60
_mirror_reintento = 0.0

# La disponibilidad de una serie se cachea unos minutos para no repetir el cálculo.
_AVAILABILITY_TTL = 300
_AVAILABILITY_CACHE: dict[int, tuple[float, dict]] = {}


def es_enlace_1fichier(url: str) -> bool:
    # Solo aceptamos enlaces https del host oficial de 1fichier.
    try:
        partes = urlparse(url or "")
    except Exception:
        return False
    return partes.scheme == "https" and (partes.hostname or "").lower() in _HOSTS_1FICHIER


def normalizar_url_1fichier(url: str) -> str:
    """Normalizamos un enlace de 1fichier a https://1fichier.com/?<id> para deduplicar variantes."""
    limpia = (url or "").strip()
    if not limpia:
        return ""
    try:
        partes = urlparse(limpia)
    except Exception:
        return limpia
    host = (partes.hostname or "").lower()
    if host not in _HOSTS_1FICHIER:
        return limpia
    # Conservamos exactamente el ID de archivo (sensible a mayúsculas) y descartamos parámetros extra.
    query = (partes.query or "").strip()
    if query:
        file_id = query.split("&", 1)[0].strip()
        if file_id:
            return f"https://1fichier.com/?{file_id}"
    return f"https://1fichier.com{partes.path.rstrip('/')}"


def deduplicar_enlaces(candidatos: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Eliminamos duplicados por URL canónica conservando el candidato con mejor prioridad."""
    por_clave: dict[str, dict[str, Any]] = {}
    orden: list[str] = []

    def _prioridad(c: dict[str, Any]) -> tuple:
        return (
            0 if c.get("mirror") else 1,
            _estado_score(c.get("estado")),
            c.get("rank", 999),
            _audio_score(c.get("audio", "")),
            0 if c.get("info") else 1,
            c.get("index", 999999),
        )

    for candidato in candidatos:
        clave = normalizar_url_1fichier(candidato.get("url") or "")
        if not clave:
            continue
        existente = por_clave.get(clave)
        if existente is None:
            por_clave[clave] = candidato
            orden.append(clave)
        elif _prioridad(candidato) < _prioridad(existente):
            por_clave[clave] = candidato

    return [por_clave[clave] for clave in orden]


def rango_calidad(calidad: str) -> int:
    # Priorizamos 1080p; el 4K se filtra aparte con el selector de calidades.
    c = (calidad or "").lower().strip()
    if "1080" in c:
        return 1 if "3d" not in c else 2
    if any(k in c for k in ("4k", "2160", "uhd", "dv")):
        return 999
    if "720" in c or "hd" in c:
        return 3
    return 4


def cubo_calidad(calidad: str) -> int:
    # Traducimos la etiqueta de la BBDD al tramo del selector (4K/1080p/720p/SD).
    c = (calidad or "").lower().strip()
    if "1080" in c:
        return 1080
    if any(k in c for k in ("4k", "2160", "uhd", "dv")):
        return 2160
    if "720" in c or "hd" in c:
        return 720
    if not c:
        return 1080
    return 480


def _audio_score(audio: str) -> int:
    # Preferimos los enlaces que incluyen español/castellano.
    a = (audio or "").lower()
    return 0 if ("esp" in a or "cast" in a) else 1


def _estado_score(estado: str | None) -> int:
    return _ESTADO_RANK.get(estado, 3)


def _estados_keepalive(urls: list[str]) -> dict[str, str]:
    # La cola compartida de keepalive ya no existe: la BBDD guarda ahora solo las
    # subidas (tabla 'subidas'). Los enlaces del catálogo se sirven sin marcar.
    return {}


def _mirror_db() -> str:
    return (os.environ.get("KEEPALIVE_DATABASE_URL") or "").strip()


def _mirror_links(*, tmdb_id: int, item_type: str, season: int | None = None,
                  episode: int | None = None) -> list[dict[str, Any]]:
    # Los mirrors resubidos se guardan en la tabla 'subidas' (BBDD de keepalive).
    global _mirror_reintento
    if not tmdb_id:
        return []
    database_url = _mirror_db()
    if not database_url:
        return []

    ahora = time.time()
    if ahora < _mirror_reintento:
        return []

    conn = None
    try:
        conn = get_connection(database_url)
        cur = conn.cursor()
        if item_type == "series":
            if season is None or episode is None:
                return []
            cur.execute(
                "SELECT url, calidad, audio FROM subidas "
                "WHERE estado = 'o' AND tipo = 'series' AND tmdb = %s "
                "AND temporada = %s AND episodio = %s",
                (int(tmdb_id), int(season), int(episode)),
            )
        else:
            cur.execute(
                "SELECT url, calidad, audio FROM subidas "
                "WHERE estado = 'o' AND tipo = 'movie' AND tmdb = %s",
                (int(tmdb_id),),
            )
        salida: list[dict[str, Any]] = []
        for fila in cur.fetchall():
            url = (fila["url"] or "").strip()
            if not es_enlace_1fichier(url):
                continue
            calidad = (fila["calidad"] or "1080p").strip()
            salida.append(
                {
                    "url": url,
                    "calidad": calidad,
                    "audio": (fila["audio"] or "").strip(),
                    "info": "Palante",
                    "rank": rango_calidad(calidad),
                    "index": -1,
                    "estado": "ok",
                    "mirror": True,
                }
            )
        return salida
    except Exception as exc:
        print(f"[BBDD] Mirrors no disponibles: {type(exc).__name__}")
        _mirror_reintento = ahora + _MIRROR_RETRY_SECS
        return []
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _mirror_episodes(tmdb_id: int) -> list[tuple[int, int, str]]:
    # Para el resumen de disponibilidad de series: episodios que existen solo como mirror.
    database_url = _mirror_db()
    if not tmdb_id or not database_url:
        return []
    conn = None
    try:
        conn = get_connection(database_url)
        cur = conn.cursor()
        cur.execute(
            "SELECT temporada, episodio, url FROM subidas "
            "WHERE estado = 'o' AND tipo = 'series' AND tmdb = %s",
            (int(tmdb_id),),
        )
        salida = []
        for fila in cur.fetchall():
            url = (fila["url"] or "").strip()
            if es_enlace_1fichier(url):
                salida.append((int(fila["temporada"] or 1), int(fila["episodio"] or 1), url))
        return salida
    except Exception:
        return []
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _bbdd_disponible() -> bool:
    # Sin conexión al catálogo no intentamos descargar la BBDD local de Kodi.
    return bool((os.environ.get("DATABASE_URL", "") or "").strip())


def _candidatos_bbdd(
    *,
    tmdb_id: int,
    item_type: str,
    season: int | None = None,
    episode: int | None = None,
    incluir_4k: bool = True,
) -> list[dict[str, Any]]:
    # Descifra los enlaces y les añade el estado de la cola de keepalive.
    if not tmdb_id:
        return []

    links: list[dict[str, Any]] = []
    if _bbdd_disponible():
        if item_type == "series":
            if season is None or episode is None:
                return []
            links = get_series_links(int(tmdb_id), int(season), int(episode))
        else:
            links = get_movie_links(int(tmdb_id))
    elif item_type == "series" and (season is None or episode is None):
        return []

    candidatos: list[dict[str, Any]] = []
    vistos: set[str] = set()

    for index, link in enumerate(links or []):
        cifrado = link.get("link") or ""
        try:
            url = decrypt_link(cifrado).strip()
        except Exception:
            continue
        clave_url = normalizar_url_1fichier(url)
        if not es_enlace_1fichier(url) or clave_url in vistos:
            continue

        calidad = (link.get("calidad") or "1080p").strip()
        rank = rango_calidad(calidad)
        if not incluir_4k and rank >= 999:
            continue

        vistos.add(clave_url)
        candidatos.append(
            {
                "url": url,
                "calidad": calidad,
                "audio": (link.get("audio") or "").strip(),
                "info": (link.get("info") or "").strip(),
                "rank": rank,
                "index": index,
            }
        )

    estados = _estados_keepalive([c["url"] for c in candidatos])
    for candidato in candidatos:
        # Los mirrors ya vienen verificados de la tabla 'subidas'; no los pisamos con la cola.
        if candidato.get("mirror"):
            continue
        candidato["estado"] = estados.get(candidato["url"])

    for mirror in _mirror_links(
        tmdb_id=tmdb_id,
        item_type=item_type,
        season=season,
        episode=episode,
    ):
        clave_url = normalizar_url_1fichier(mirror["url"])
        if clave_url in vistos:
            continue
        vistos.add(clave_url)
        candidatos.append(mirror)

    if _bbdd_disponible():
        if item_type == "series":
            nebula_links = get_nebula_episode_links(int(tmdb_id), int(season), int(episode))
        else:
            nebula_links = get_nebula_movie_links(int(tmdb_id))

        base_idx = len(candidatos)
        for offset, link in enumerate(nebula_links or []):
            url = (link.get("url") or "").strip()
            clave_url = normalizar_url_1fichier(url)
            if not es_enlace_1fichier(url) or clave_url in vistos:
                continue
            calidad = (link.get("calidad") or "1080p").strip()
            rank = rango_calidad(calidad)
            if not incluir_4k and rank >= 999:
                continue
            vistos.add(clave_url)
            info = (link.get("info") or "").strip()
            candidatos.append(
                {
                    "url": url,
                    "calidad": calidad,
                    "audio": (link.get("audio") or "").strip(),
                    "info": f"Nebula · {info}" if info else "Nebula",
                    "rank": rank,
                    "index": base_idx + offset,
                    "estado": None,
                    "key_hex": (link.get("key_hex") or "").strip(),
                    "nonce_hex": (link.get("nonce_hex") or "").strip(),
                }
            )

    return deduplicar_enlaces(candidatos)


def get_bbdd_links(
    *,
    tmdb_id: int,
    item_type: str,
    season: int | None = None,
    episode: int | None = None,
    incluir_muertos: bool = False,
    solo_verificados: bool = False,
) -> list[dict[str, Any]]:
    # Opciones completas para el catálogo: verificadas primero y sin enlaces muertos.
    candidatos = _candidatos_bbdd(
        tmdb_id=tmdb_id,
        item_type=item_type,
        season=season,
        episode=episode,
        incluir_4k=True,
    )

    salida: list[dict[str, Any]] = []
    for candidato in candidatos:
        estado = candidato.get("estado")
        if estado == "muerto" and not incluir_muertos:
            continue
        if solo_verificados and estado != "ok":
            continue
        salida.append(candidato)

    salida.sort(
        key=lambda c: (
            0 if c.get("mirror") else 1,
            _estado_score(c.get("estado")),
            c["rank"],
            _audio_score(c.get("audio", "")),
            c["index"],
        )
    )
    return salida


def get_bbdd_streams(
    *,
    tmdb_id: int,
    item_type: str,
    season: int | None = None,
    episode: int | None = None,
    limit: int = MAX_BBDD_STREAMS,
    calidades=None,
) -> list[dict[str, Any]]:
    # Versión para Stremio: sin muertos y ordenada según las calidades elegidas.
    permitidas = None if calidades is None else normalizar_calidades(calidades)
    incluir_4k = permitidas is not None and 2160 in permitidas

    candidatos = _candidatos_bbdd(
        tmdb_id=tmdb_id,
        item_type=item_type,
        season=season,
        episode=episode,
        incluir_4k=incluir_4k,
    )

    if permitidas is not None:
        candidatos = [c for c in candidatos if cubo_calidad(c["calidad"]) in permitidas]

    salida = [c for c in candidatos if c.get("estado") != "muerto"]
    if incluir_4k:
        # Con 4K permitido pasa al primer puesto; sin él _candidatos_bbdd ya lo descartó.
        for candidato in salida:
            if candidato["rank"] >= 999:
                candidato["rank"] = 0
    salida.sort(
        key=lambda c: (
            0 if c.get("mirror") else 1,
            c["rank"],
            _estado_score(c.get("estado")),
            _audio_score(c.get("audio", "")),
            c["index"],
        )
    )
    return salida[: max(1, int(limit))]


def get_series_availability(tmdb_id: int) -> dict[str, dict[str, dict[str, int]]]:
    # Resume por episodio cuántos enlaces están ok, pendientes, muertos o sin comprobar.
    if not tmdb_id:
        return {}

    ahora = time.time()
    guardado = _AVAILABILITY_CACHE.get(int(tmdb_id))
    if guardado and ahora - guardado[0] < _AVAILABILITY_TTL:
        return guardado[1]

    links = get_all_series_links(int(tmdb_id)) if _bbdd_disponible() else []
    episodios: dict[tuple[int, int], set[str]] = {}

    for link in links or []:
        try:
            url = decrypt_link(link.get("link") or "").strip()
        except Exception:
            continue
        if not es_enlace_1fichier(url):
            continue
        clave = (int(link.get("temporada") or 1), int(link.get("episodio") or 1))
        episodios.setdefault(clave, set()).add(normalizar_url_1fichier(url))

    for link in get_all_nebula_series_links(int(tmdb_id)) if _bbdd_disponible() else []:
        url = (link.get("url") or "").strip()
        if not es_enlace_1fichier(url):
            continue
        clave = (int(link.get("temporada") or 1), int(link.get("episodio") or 1))
        episodios.setdefault(clave, set()).add(normalizar_url_1fichier(url))

    mirrors: set[str] = set()
    for season, episode, url in _mirror_episodes(int(tmdb_id)):
        url_norm = normalizar_url_1fichier(url)
        episodios.setdefault((season, episode), set()).add(url_norm)
        mirrors.add(url_norm)

    estados = _estados_keepalive(sorted({u for urls in episodios.values() for u in urls}))

    salida: dict[str, dict[str, dict[str, int]]] = {}
    for (season, episode), urls in episodios.items():
        conteo = {
            "ok": 0,
            "procesando": 0,
            "pendiente": 0,
            "muerto": 0,
            "desconocido": 0,
            "total": len(urls),
        }
        for url in urls:
            if url in mirrors:
                conteo["ok"] += 1
                continue
            estado = estados.get(url)
            if estado in conteo:
                conteo[estado] += 1
            else:
                conteo["desconocido"] += 1

        salida.setdefault(str(season), {})[str(episode)] = conteo

    # Mantenemos la caché acotada para que un uso intensivo no crezca sin límite.
    if len(_AVAILABILITY_CACHE) >= 200:
        _AVAILABILITY_CACHE.clear()
    _AVAILABILITY_CACHE[int(tmdb_id)] = (ahora, salida)
    return salida
