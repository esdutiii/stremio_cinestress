import os
import sqlite3
from typing import Any

# Intentamos importar psycopg2 de manera opcional para entornos con PostgreSQL
try:
    import psycopg2
    import psycopg2.extras
    POSTGRES_AVAILABLE = True
except ImportError:
    POSTGRES_AVAILABLE = False

# Cargamos variables de .env si existe en la carpeta raíz de stremio
_env_file = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")
if os.path.isfile(_env_file):
    with open(_env_file, "r", encoding="utf-8") as _f:
        for _line in _f:
            _line = _line.strip()
            if _line and not _line.startswith("#") and "=" in _line:
                _k, _v = _line.split("=", 1)
                os.environ.setdefault(_k.strip(), _v.strip().strip('"').strip("'"))

from core.downloader import download_and_extract_moria

def get_db_path() -> str:
    # Determinamos la ubicación adecuada de moria.cm3 según el entorno
    env_path = os.environ.get("SQLITE_DB_PATH")
    if env_path and os.path.exists(env_path):
        return env_path

    # Directorio stremio/data local
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    local_data_path = os.path.join(base_dir, "data", "moria.cm3")
    if os.path.isfile(local_data_path):
        return local_data_path

    # Directorio temporal de Vercel /tmp
    tmp_path = "/tmp/moria.cm3"
    if os.path.isfile(tmp_path):
        return tmp_path

    # Si estamos en Vercel o entorno sin BBDD local, descargamos en /tmp
    if os.path.exists("/tmp"):
        download_and_extract_moria(tmp_path)
        if os.path.isfile(tmp_path):
            return tmp_path

    # Si no existe localmente, intentamos descargar en local_data_path
    download_and_extract_moria(local_data_path)
    return local_data_path

def get_connection(database_url: str | None = None):
    # Conectamos a PostgreSQL si se ha definido DATABASE_URL (o la URL indicada)
    database_url = database_url or os.environ.get("DATABASE_URL")
    if database_url and POSTGRES_AVAILABLE:
        cleaned_url = database_url.strip().strip('"').strip("'")
        cleaned_url = cleaned_url.replace("&channel_binding=require", "").replace("channel_binding=require&", "").replace("channel_binding=require", "").strip()
        return psycopg2.connect(cleaned_url, cursor_factory=psycopg2.extras.RealDictCursor)

    # De lo contrario conectamos a SQLite
    db_file = get_db_path()
    conn = sqlite3.connect(db_file, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn

def get_movie_links(tmdb_id: int) -> list[dict[str, Any]]:
    # Obtenemos los enlaces disponibles para una película a partir de su ID de TMDB
    conn = get_connection()
    cursor = conn.cursor()
    database_url = os.environ.get("DATABASE_URL")
    
    # Adaptamos el placeholder según sea PostgreSQL (%s) o SQLite (?)
    placeholder = "%s" if database_url and POSTGRES_AVAILABLE else "?"
    query = f"SELECT link, calidad, audio, info FROM enlaces_pelis WHERE tmdb = {placeholder}"
    
    try:
        cursor.execute(query, (tmdb_id,))
        rows = cursor.fetchall()
        results = []
        for r in rows:
            results.append({
                "link": r["link"],
                "calidad": r["calidad"] or "1080p",
                "audio": r["audio"] or "",
                "info": r["info"] or ""
            })
        return results
    finally:
        conn.close()

def get_series_links(tmdb_id: int, season: int, episode: int) -> list[dict[str, Any]]:
    # Obtenemos los enlaces para el capítulo específico de una serie
    conn = get_connection()
    cursor = conn.cursor()
    database_url = os.environ.get("DATABASE_URL")
    
    placeholder = "%s" if database_url and POSTGRES_AVAILABLE else "?"
    query = (
        f"SELECT link, calidad, audio, info FROM enlaces_series "
        f"WHERE tmdb = {placeholder} AND temporada = {placeholder} AND episodio = {placeholder}"
    )
    
    try:
        cursor.execute(query, (tmdb_id, season, episode))
        rows = cursor.fetchall()
        results = []
        for r in rows:
            results.append({
                "link": r["link"],
                "calidad": r["calidad"] or "1080p",
                "audio": r["audio"] or "",
                "info": r["info"] or ""
            })
        return results
    finally:
        conn.close()

def get_all_series_links(tmdb_id: int) -> list[dict[str, Any]]:
    # Obtenemos todos los enlaces de una serie para calcular qué episodios están vivos.
    conn = get_connection()
    cursor = conn.cursor()
    database_url = os.environ.get("DATABASE_URL")

    placeholder = "%s" if database_url and POSTGRES_AVAILABLE else "?"
    query = (
        f"SELECT link, temporada, episodio, calidad, audio, info FROM enlaces_series "
        f"WHERE tmdb = {placeholder} ORDER BY temporada ASC, episodio ASC"
    )

    try:
        cursor.execute(query, (tmdb_id,))
        rows = cursor.fetchall()
        return [
            {
                "link": r["link"],
                "temporada": r["temporada"],
                "episodio": r["episodio"],
                "calidad": r["calidad"] or "1080p",
                "audio": r["audio"] or "",
                "info": r["info"] or "",
            }
            for r in rows
        ]
    finally:
        conn.close()


def get_movie_title(tmdb_id: int) -> str:
    # Obtenemos el título de la película para enriquecer el nombre del stream
    conn = get_connection()
    cursor = conn.cursor()
    database_url = os.environ.get("DATABASE_URL")
    placeholder = "%s" if database_url and POSTGRES_AVAILABLE else "?"
    query = f"SELECT titulo FROM pelis WHERE tmdb = {placeholder} LIMIT 1"
    
    try:
        cursor.execute(query, (tmdb_id,))
        row = cursor.fetchone()
        return row["titulo"] if row else ""
    except Exception:
        return ""
    finally:
        conn.close()

def get_series_structure(tmdb_id: int) -> dict[int, list[int]]:
    # Obtenemos la relación de temporadas y episodios disponibles para una serie
    conn = get_connection()
    cursor = conn.cursor()
    database_url = os.environ.get("DATABASE_URL")
    placeholder = "%s" if database_url and POSTGRES_AVAILABLE else "?"
    query = f"SELECT DISTINCT temporada, episodio FROM enlaces_series WHERE tmdb = {placeholder} ORDER BY temporada ASC, episodio ASC"
    
    structure: dict[int, list[int]] = {}
    try:
        try:
            cursor.execute(query, (tmdb_id,))
            rows = cursor.fetchall()
        except Exception:
            rows = []

        try:
            cursor.execute(
                f"SELECT DISTINCT temporada, episodio FROM nebula_episode_links "
                f"WHERE tmdb = {placeholder} ORDER BY temporada ASC, episodio ASC",
                (tmdb_id,),
            )
            nebula_rows = cursor.fetchall()
        except Exception:
            nebula_rows = []

        for r in list(rows) + list(nebula_rows):
            s = int(r["temporada"] or 1)
            e = int(r["episodio"] or 1)
            if s not in structure:
                structure[s] = []
            if e not in structure[s]:
                structure[s].append(e)

        for s in structure:
            structure[s].sort()
        return dict(sorted(structure.items()))
    except Exception:
        return {}
    finally:
        conn.close()

def get_movie_meta(tmdb_id: int) -> dict[str, Any] | None:
    # Obtenemos los metadatos de una película para el recurso meta de Stremio
    conn = get_connection()
    cursor = conn.cursor()
    database_url = os.environ.get("DATABASE_URL")
    placeholder = "%s" if database_url and POSTGRES_AVAILABLE else "?"
    query = (
        f"SELECT tmdb, titulo, plot, poster, fondo, fecha, rating, genero "
        f"FROM pelis WHERE tmdb = {placeholder} LIMIT 1"
    )
    try:
        cursor.execute(query, (tmdb_id,))
        row = cursor.fetchone()
        if not row:
            return None
        return dict(row)
    except Exception:
        return None
    finally:
        conn.close()

def get_series_meta(tmdb_id: int) -> dict[str, Any] | None:
    # Obtenemos los metadatos de una serie para el recurso meta de Stremio
    conn = get_connection()
    cursor = conn.cursor()
    database_url = os.environ.get("DATABASE_URL")
    placeholder = "%s" if database_url and POSTGRES_AVAILABLE else "?"
    query = (
        f"SELECT tmdb, titulo, plot, poster, fondo, fecha, rating, genero "
        f"FROM series WHERE tmdb = {placeholder} LIMIT 1"
    )
    try:
        cursor.execute(query, (tmdb_id,))
        row = cursor.fetchone()
        if not row:
            return None
        return dict(row)
    except Exception:
        return None
    finally:
        conn.close()


def _is_postgres() -> bool:
    return bool(os.environ.get("DATABASE_URL") and POSTGRES_AVAILABLE)


def get_nebula_movie_links(tmdb_id: int) -> list[dict[str, Any]]:
    """Obtenemos los enlaces de Nebula para una película por su ID de TMDB."""
    conn = None
    try:
        conn = get_connection()
        cursor = conn.cursor()
        placeholder = "%s" if _is_postgres() else "?"
        try:
            cursor.execute(
                f"SELECT url, calidad, audio, info, key_hex, nonce_hex FROM nebula_movie_links "
                f"WHERE tmdb = {placeholder}",
                (int(tmdb_id),),
            )
            con_claves = True
        except Exception:
            if _is_postgres():
                conn.rollback()
            cursor.execute(
                f"SELECT url, calidad, audio, info FROM nebula_movie_links "
                f"WHERE tmdb = {placeholder}",
                (int(tmdb_id),),
            )
            con_claves = False
        return [
            {
                "url": r["url"],
                "calidad": r["calidad"] or "1080p",
                "audio": r["audio"] or "",
                "info": r["info"] or "",
                "key_hex": (r["key_hex"] or "") if con_claves else "",
                "nonce_hex": (r["nonce_hex"] or "") if con_claves else "",
            }
            for r in cursor.fetchall()
        ]
    except Exception:
        return []
    finally:
        if conn is not None:
            conn.close()


def get_nebula_episode_links(tmdb_id: int, season: int, episode: int) -> list[dict[str, Any]]:
    """Obtenemos los enlaces de Nebula para un episodio concreto de una serie."""
    conn = None
    try:
        conn = get_connection()
        cursor = conn.cursor()
        placeholder = "%s" if _is_postgres() else "?"
        try:
            cursor.execute(
                f"SELECT url, calidad, audio, info, key_hex, nonce_hex FROM nebula_episode_links "
                f"WHERE tmdb = {placeholder} AND temporada = {placeholder} AND episodio = {placeholder}",
                (int(tmdb_id), int(season), int(episode)),
            )
            con_claves = True
        except Exception:
            if _is_postgres():
                conn.rollback()
            cursor.execute(
                f"SELECT url, calidad, audio, info FROM nebula_episode_links "
                f"WHERE tmdb = {placeholder} AND temporada = {placeholder} AND episodio = {placeholder}",
                (int(tmdb_id), int(season), int(episode)),
            )
            con_claves = False
        return [
            {
                "url": r["url"],
                "calidad": r["calidad"] or "1080p",
                "audio": r["audio"] or "",
                "info": r["info"] or "",
                "key_hex": (r["key_hex"] or "") if con_claves else "",
                "nonce_hex": (r["nonce_hex"] or "") if con_claves else "",
            }
            for r in cursor.fetchall()
        ]
    except Exception:
        return []
    finally:
        if conn is not None:
            conn.close()


def get_all_nebula_series_links(tmdb_id: int) -> list[dict[str, Any]]:
    """Obtenemos todos los enlaces de Nebula de una serie para calcular disponibilidad."""
    conn = None
    try:
        conn = get_connection()
        cursor = conn.cursor()
        placeholder = "%s" if _is_postgres() else "?"
        query = (
            f"SELECT url, temporada, episodio, calidad, audio, info FROM nebula_episode_links "
            f"WHERE tmdb = {placeholder} ORDER BY temporada ASC, episodio ASC"
        )
        cursor.execute(query, (int(tmdb_id),))
        return [
            {
                "url": r["url"],
                "temporada": r["temporada"],
                "episodio": r["episodio"],
                "calidad": r["calidad"] or "1080p",
                "audio": r["audio"] or "",
                "info": r["info"] or "",
            }
            for r in cursor.fetchall()
        ]
    except Exception:
        return []
    finally:
        if conn is not None:
            conn.close()


def save_nebula_state(key: str, value: str) -> None:
    """Guardamos un valor de estado de Nebula en la tabla nebula_state."""
    conn = get_connection()
    cursor = conn.cursor()
    is_pg = _is_postgres()
    placeholder = "%s" if is_pg else "?"
    try:
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS nebula_state ("
            "key TEXT PRIMARY KEY, value TEXT, updated_at TEXT)"
        )
        if is_pg:
            cursor.execute(
                f"INSERT INTO nebula_state (key, value, updated_at) "
                f"VALUES ({placeholder}, {placeholder}, CURRENT_TIMESTAMP) "
                "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = CURRENT_TIMESTAMP",
                (key, value),
            )
        else:
            cursor.execute(
                f"INSERT OR REPLACE INTO nebula_state (key, value, updated_at) "
                f"VALUES ({placeholder}, {placeholder}, CURRENT_TIMESTAMP)",
                (key, value),
            )
        conn.commit()
    finally:
        conn.close()


def get_nebula_state(key: str) -> str | None:
    """Leemos un valor guardado en nebula_state si existe."""
    conn = get_connection()
    cursor = conn.cursor()
    placeholder = "%s" if _is_postgres() else "?"
    try:
        cursor.execute(
            f"SELECT value FROM nebula_state WHERE key = {placeholder} LIMIT 1",
            (key,),
        )
        row = cursor.fetchone()
        return row["value"] if row else None
    except Exception:
        return None
    finally:
        conn.close()
