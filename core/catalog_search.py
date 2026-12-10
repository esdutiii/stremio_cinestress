import os
import json
import hashlib
import base64
import requests
from typing import Any

from core.crypto import decrypt_link
from core.database import get_connection
from core.id_mapper import get_tmdb_id

# Configuramos el cifrado AES-GCM con soporte para cryptography y pycryptodome
try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    HAS_CRYPTOGRAPHY = True
except ImportError:
    AESGCM = None
    HAS_CRYPTOGRAPHY = False
    try:
        from Cryptodome.Cipher import AES as PyCryptoAES
    except ImportError:
        try:
            from Crypto.Cipher import AES as PyCryptoAES
        except ImportError:
            PyCryptoAES = None

# Clave para cifrado del catálogo (solo si está configurada explícitamente en el entorno)
CATALOG_PASSWORD = os.environ.get("CATALOG_PASSWORD", "")
AES_KEY = hashlib.sha256(CATALOG_PASSWORD.encode("utf-8")).digest() if CATALOG_PASSWORD else None
CIPHER_GCM = AESGCM(AES_KEY) if (HAS_CRYPTOGRAPHY and AESGCM and AES_KEY) else None

def encrypt_links_payload(links_list: list) -> str:
    # Ciframos la lista de enlaces solo si existe clave configurada en el servidor
    if not links_list or not AES_KEY:
        return ""
    plaintext = json.dumps(links_list, ensure_ascii=False).encode("utf-8")
    iv = os.urandom(12)
    if CIPHER_GCM:
        ciphertext = CIPHER_GCM.encrypt(iv, plaintext, None)
    elif PyCryptoAES:
        cipher = PyCryptoAES.new(AES_KEY, PyCryptoAES.MODE_GCM, nonce=iv)
        ct, tag = cipher.encrypt_and_digest(plaintext)
        ciphertext = ct + tag
    else:
        return ""
    return base64.b64encode(iv + ciphertext).decode("ascii")

def format_poster(path: str) -> str:
    # Aseguramos la URL del póster en CDN de TMDB
    if not path:
        return ""
    if path.startswith("http"):
        return path
    clean_path = path.lstrip("/")
    return f"https://image.tmdb.org/t/p/w500/{clean_path}"

def format_backdrop(path: str) -> str:
    # Formateamos el fondo en alta resolución
    if not path:
        return ""
    if path.startswith("http"):
        return path
    clean_path = path.lstrip("/")
    return f"https://image.tmdb.org/t/p/original/{clean_path}"

def clean_genres(genero_str: str) -> list[str]:
    # Limpiamos los géneros separados por almohadilla o barra
    if not genero_str:
        return []
    return [g.strip() for g in genero_str.replace("/", "#").split("#") if g.strip()]

def clean_year(fecha_str: Any) -> str:
    # Obtenemos los 4 dígitos del año
    if not fecha_str:
        return ""
    return str(fecha_str)[:4]

def normalize_category(cat: str, item_type: str = "movie") -> str:
    # Normalizamos el nombre de categoría
    if not cat:
        return "Película" if item_type == "movie" else "Serie"
    c = cat.lower()
    if "pel" in c:
        return "Película"
    if "mús" in c or "mus" in c or "ms" in c:
        return "Música"
    if "docu" in c:
        return "Documental"
    if "dibuj" in c:
        return "Dibujos"
    if "anim" in c:
        return "Anime"
    if "retro" in c:
        return "Retro"
    if "novel" in c:
        return "Telenovela"
    if "realit" in c:
        return "Reality"
    if "general" in c:
        return "Serie"
    return cat

def resolve_tmdb_candidates_from_cinemeta(query: str) -> list[int]:
    # Consultamos Cinemeta para obtener posibles IDs de TMDB si el usuario busca por título original en inglés
    tmdb_ids = []
    seen = set()
    headers = {"User-Agent": "CineStress/1.0"}
    for ctype in ["series", "movie"]:
        try:
            url = f"https://v3-cinemeta.strem.io/catalog/{ctype}/top/search={requests.utils.quote(query)}.json"
            res = requests.get(url, headers=headers, timeout=2.5)
            if res.ok:
                metas = res.json().get("metas", [])
                for m in metas[:3]:
                    mid = m.get("moviedb_id")
                    tid = int(mid) if mid else None
                    if not tid:
                        imdb_id = m.get("imdb_id")
                        if imdb_id:
                            tid = get_tmdb_id(imdb_id, ctype)
                    if tid and tid not in seen:
                        seen.add(tid)
                        tmdb_ids.append(tid)
        except Exception:
            continue
    return tmdb_ids

def attach_links_to_results(conn, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # Buscamos y adjuntamos los enlaces cifrados correspondientes
    if not items:
        return items

    cur = conn.cursor()
    movie_tmdbs = [it["tmdb"] for it in items if it.get("type") == "movie" and it.get("tmdb")]
    series_tmdbs = [it["tmdb"] for it in items if it.get("type") == "series" and it.get("tmdb")]
    links_by_tmdb = {}

    if movie_tmdbs:
        cur.execute("""
            SELECT tmdb, link, calidad, audio, info 
            FROM enlaces_pelis 
            WHERE tmdb = ANY(%s)
        """, (movie_tmdbs,))
        for r in cur.fetchall():
            t = r["tmdb"]
            if t not in links_by_tmdb:
                links_by_tmdb[t] = []
            try:
                dec_url = decrypt_link(r["link"])
            except Exception:
                dec_url = ""
            links_by_tmdb[t].append({
                "q": r.get("calidad") or "1080p",
                "a": r.get("audio") or "Castellano",
                "i": r.get("info") or "",
                "u": dec_url
            })

    if series_tmdbs:
        cur.execute("""
            SELECT tmdb, temporada, episodio, link, calidad, audio, info 
            FROM enlaces_series 
            WHERE tmdb = ANY(%s)
            ORDER BY temporada ASC, episodio ASC
        """, (series_tmdbs,))
        for r in cur.fetchall():
            t = r["tmdb"]
            if t not in links_by_tmdb:
                links_by_tmdb[t] = []
            try:
                dec_url = decrypt_link(r["link"])
            except Exception:
                dec_url = ""
            links_by_tmdb[t].append({
                "s": r.get("temporada") or 1,
                "e": r.get("episodio") or 1,
                "q": r.get("calidad") or "1080p",
                "a": r.get("audio") or "Castellano",
                "i": r.get("info") or "",
                "u": dec_url
            })

    for it in items:
        t = it.get("tmdb")
        it["links_enc"] = encrypt_links_payload(links_by_tmdb.get(t, []))

    return items

def search_catalog(query: str, item_type: str = "all", limit: int = 30, include_links: bool = False) -> list[dict[str, Any]]:
    # Realizamos la búsqueda en películas y/o series en la base de datos de Neon
    query = (query or "").strip()
    if len(query) < 2:
        return []

    # Buscamos posibles equivalencias de títulos en Cinemeta (ej. Lost -> Perdidos)
    extra_tmdbs = resolve_tmdb_candidates_from_cinemeta(query)
    top_tmdb = extra_tmdbs[0] if extra_tmdbs else 0

    conn = get_connection()
    try:
        cur = conn.cursor()
        pattern = f"%{query}%"
        exact_pattern = query

        search_movies = item_type in ["all", "movie", "peliculas"]
        search_series = item_type in ["all", "series"]

        movie_rows = []
        series_rows = []

        # Consulta SQL para películas si corresponde
        if search_movies:
            cur.execute("""
                SELECT tmdb, titulo, plot, poster, fondo, categoria, genero, updated, fecha, rating, 'movie' as type,
                       (CASE 
                           WHEN titulo ILIKE %s THEN 0
                           WHEN tmdb = %s THEN 0
                           WHEN tmdb = ANY(%s) THEN 1
                           WHEN titulo ILIKE %s THEN 2
                           ELSE 3
                        END) as priority
                FROM pelis
                WHERE (titulo ILIKE %s OR tmdb = ANY(%s))
                  AND poster IS NOT NULL AND poster != ''
                ORDER BY priority ASC, updated DESC
                LIMIT %s
            """, (exact_pattern, top_tmdb, extra_tmdbs, f"{exact_pattern}%", pattern, extra_tmdbs, limit))
            movie_rows = cur.fetchall()

        # Consulta SQL para series si corresponde
        if search_series:
            cur.execute("""
                SELECT tmdb, titulo, plot, poster, fondo, categoria, genero, updated, fecha, rating, 'series' as type,
                       (CASE 
                           WHEN titulo ILIKE %s THEN 0
                           WHEN tmdb = %s THEN 0
                           WHEN tmdb = ANY(%s) THEN 1
                           WHEN titulo ILIKE %s THEN 2
                           ELSE 3
                        END) as priority
                FROM series
                WHERE (titulo ILIKE %s OR tmdb = ANY(%s))
                  AND poster IS NOT NULL AND poster != ''
                ORDER BY priority ASC, updated DESC
                LIMIT %s
            """, (exact_pattern, top_tmdb, extra_tmdbs, f"{exact_pattern}%", pattern, extra_tmdbs, limit))
            series_rows = cur.fetchall()

        nebula_rows = []
        nebula_types = []
        if search_movies:
            nebula_types.append("movie")
        if search_series:
            nebula_types.append("series")

        if nebula_types:
            try:
                cur.execute("""
                    SELECT tmdb, title as titulo, overview as plot, poster, backdrop as fondo,
                           category as categoria, genres as genero, updated, release_date as fecha,
                           rating, media_type as type,
                           (CASE
                               WHEN title ILIKE %s THEN 0
                               WHEN tmdb = %s THEN 0
                               WHEN tmdb = ANY(%s) THEN 1
                               WHEN title ILIKE %s THEN 2
                               ELSE 3
                            END) as priority
                    FROM nebula_titles
                    WHERE media_type = ANY(%s)
                      AND tmdb IS NOT NULL
                      AND (title ILIKE %s OR tmdb = ANY(%s))
                      AND poster IS NOT NULL AND poster != ''
                    ORDER BY priority ASC, updated DESC
                    LIMIT %s
                """, (exact_pattern, top_tmdb, extra_tmdbs, f"{exact_pattern}%", nebula_types, pattern, extra_tmdbs, limit))
                nebula_rows = cur.fetchall()
            except Exception:
                nebula_rows = []

        # Combinamos los resultados respetando la prioridad y evitando duplicados por (type, tmdb)
        combined_rows = list(movie_rows) + list(series_rows) + list(nebula_rows)
        combined_rows.sort(key=lambda r: (r.get("priority", 3), str(r.get("updated") or "")), reverse=False)

        deduped_rows = []
        vistos = set()
        for r in combined_rows:
            clave = (r.get("type", "movie"), r.get("tmdb"))
            if clave in vistos:
                continue
            vistos.add(clave)
            deduped_rows.append(r)

        # Limitamos la lista final
        selected_rows = deduped_rows[:limit]

        # Formateamos los registros
        items = []
        for r in selected_rows:
            itype = r.get("type", "movie")
            items.append({
                "tmdb": r.get("tmdb"),
                "title": r.get("titulo") or "Sin título",
                "plot": r.get("plot") or "Sin sinopsis disponible.",
                "poster": format_poster(r.get("poster")),
                "backdrop": format_backdrop(r.get("fondo")),
                "category": normalize_category(r.get("categoria"), itype),
                "genres": clean_genres(r.get("genero")),
                "year": clean_year(r.get("fecha")),
                "rating": str(r.get("rating") or "0")[:3],
                "updated": str(r.get("updated") or ""),
                "type": itype
            })

        # Solo adjuntamos enlaces si se solicita explícitamente y existe clave de cifrado configurada
        if include_links and AES_KEY:
            return attach_links_to_results(conn, items)
        return items
    finally:
        conn.close()
