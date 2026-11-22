import os
import time
from typing import Any
from urllib.parse import urlparse

from core.crypto import decrypt_link
from core.database import (
    get_all_series_links,
    get_connection,
    get_movie_links,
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

# Si la cola falla, esperamos un minuto antes de volver a intentarlo.
_KEEPALIVE_RETRY_SECS = 60
_keepalive_reintento = 0.0

# Tamaño de lote para no enviar miles de parámetros en una sola consulta.
_CHUNK_URLS = 400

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
    # Consultamos la cola compartida para saber qué enlaces ha verificado AllDebrid.
    global _keepalive_reintento
    if not urls:
        return {}

    ahora = time.time()
    if ahora < _keepalive_reintento:
        return {}

    database_url = (
        os.environ.get("KEEPALIVE_DATABASE_URL", "")
        or os.environ.get("DATABASE_URL", "")
    ).strip()
    if not database_url:
        return {}

    conn = None
    try:
        conn = get_connection(database_url)
        cur = conn.cursor()
        marca = "%s" if database_url.startswith(("postgres://", "postgresql://")) else "?"
        estados: dict[str, str] = {}

        # Consultamos por lotes para que una serie larga no supere el límite de parámetros.
        for inicio in range(0, len(urls), _CHUNK_URLS):
            lote = urls[inicio:inicio + _CHUNK_URLS]
            placeholders = ",".join([marca] * len(lote))
            cur.execute(
                f"SELECT url, estado FROM keepalive_queue WHERE url IN ({placeholders})",
                tuple(lote),
            )
            for row in cur.fetchall():
                estados[row["url"]] = row["estado"]
        return estados
    except Exception as exc:
        # La cola es opcional: si falla, servimos los enlaces sin marcar y reintentamos luego.
        print(f"[BBDD] Keepalive no disponible: {type(exc).__name__}")
        _keepalive_reintento = ahora + _KEEPALIVE_RETRY_SECS
        return {}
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
    if not tmdb_id or not _bbdd_disponible():
        return []

    if item_type == "series":
        if season is None or episode is None:
            return []
        links = get_series_links(int(tmdb_id), int(season), int(episode))
    else:
        links = get_movie_links(int(tmdb_id))

    candidatos: list[dict[str, Any]] = []
    vistos: set[str] = set()

    for index, link in enumerate(links or []):
        cifrado = link.get("link") or ""
        try:
            url = decrypt_link(cifrado).strip()
        except Exception:
            continue
        if not es_enlace_1fichier(url) or url in vistos:
            continue

        calidad = (link.get("calidad") or "1080p").strip()
        rank = rango_calidad(calidad)
        if not incluir_4k and rank >= 999:
            continue

        vistos.add(url)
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
        candidato["estado"] = estados.get(candidato["url"])
    return candidatos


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
            c["rank"],
            _estado_score(c.get("estado")),
            _audio_score(c.get("audio", "")),
            c["index"],
        )
    )
    return salida[: max(1, int(limit))]


def get_series_availability(tmdb_id: int) -> dict[str, dict[str, dict[str, int]]]:
    # Resume por episodio cuántos enlaces están ok, pendientes, muertos o sin comprobar.
    if not tmdb_id or not _bbdd_disponible():
        return {}

    ahora = time.time()
    guardado = _AVAILABILITY_CACHE.get(int(tmdb_id))
    if guardado and ahora - guardado[0] < _AVAILABILITY_TTL:
        return guardado[1]

    links = get_all_series_links(int(tmdb_id))
    episodios: dict[tuple[int, int], set[str]] = {}

    for link in links or []:
        try:
            url = decrypt_link(link.get("link") or "").strip()
        except Exception:
            continue
        if not es_enlace_1fichier(url):
            continue
        clave = (int(link.get("temporada") or 1), int(link.get("episodio") or 1))
        episodios.setdefault(clave, set()).add(url)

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
