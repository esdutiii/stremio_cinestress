import os
import time
from typing import Any
from urllib.parse import urlparse

from core.crypto import decrypt_link
from core.database import get_connection, get_movie_links, get_series_links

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


def es_enlace_1fichier(url: str) -> bool:
    # Solo aceptamos enlaces https del host oficial de 1fichier.
    try:
        partes = urlparse(url or "")
    except Exception:
        return False
    return partes.scheme == "https" and (partes.hostname or "").lower() in _HOSTS_1FICHIER


def rango_calidad(calidad: str) -> int:
    # Priorizamos 1080p y descartamos estrictamente 4K/UHD/DV.
    c = (calidad or "").lower().strip()
    if "1080" in c:
        return 1 if "3d" not in c else 2
    if any(k in c for k in ("4k", "2160", "uhd", "dv")):
        return 999
    if "720" in c or "hd" in c:
        return 3
    return 4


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
        placeholders = ",".join([marca] * len(urls))
        cur.execute(
            f"SELECT url, estado FROM keepalive_queue WHERE url IN ({placeholders})",
            tuple(urls),
        )
        return {row["url"]: row["estado"] for row in cur.fetchall()}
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


def get_bbdd_streams(
    *,
    tmdb_id: int,
    item_type: str,
    season: int | None = None,
    episode: int | None = None,
    limit: int = MAX_BBDD_STREAMS,
) -> list[dict[str, Any]]:
    # Devuelve los enlaces de la BBDD ya descifrados, filtrados y ordenados.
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
        if rank >= 999:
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
    salida: list[dict[str, Any]] = []
    for candidato in candidatos:
        estado = estados.get(candidato["url"])
        if estado == "muerto":
            continue
        candidato["estado"] = estado
        salida.append(candidato)

    salida.sort(
        key=lambda c: (
            c["rank"],
            _estado_score(c.get("estado")),
            _audio_score(c.get("audio", "")),
            c["index"],
        )
    )
    return salida[: max(1, int(limit))]
