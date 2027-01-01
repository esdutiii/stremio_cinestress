from datetime import datetime, timezone
import os
import sys
import time
from typing import Any

current_dir = os.path.dirname(os.path.abspath(__file__))
parent_dir = os.path.dirname(current_dir)
if parent_dir not in sys.path:
    sys.path.insert(0, parent_dir)

from core.database import get_connection
from core.nebula import (
    NEBULA_INDEX_ID,
    descargar_indice_nebula,
    descargar_objeto,
    obtener_clave_remota,
)

try:
    import psycopg2
    from psycopg2.extras import execute_batch

    POSTGRES_AVAILABLE = True
except ImportError:
    POSTGRES_AVAILABLE = False


def load_env_file() -> None:
    """Cargamos las variables del archivo .env si existe en stremio."""
    env_file = os.path.join(parent_dir, ".env")
    if os.path.isfile(env_file):
        with open(env_file, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _is_postgres(database_url: str | None) -> bool:
    return bool(database_url and POSTGRES_AVAILABLE)


def init_nebula_tables(conn: Any, is_pg: bool) -> None:
    """Creamos las tablas de Nebula y sus índices si aún no existen."""
    cur = conn.cursor()
    cur.execute(
        "CREATE TABLE IF NOT EXISTS nebula_state ("
        "key TEXT PRIMARY KEY, value TEXT, updated_at TEXT)"
    )
    cur.execute(
        "CREATE TABLE IF NOT EXISTS nebula_segments ("
        "name TEXT PRIMARY KEY, hash TEXT, table_name TEXT, applied_at TEXT)"
    )
    cur.execute(
        "CREATE TABLE IF NOT EXISTS nebula_deltas ("
        "q INTEGER PRIMARY KEY, name TEXT, hash TEXT, applied_at TEXT)"
    )
    cur.execute(
        "CREATE TABLE IF NOT EXISTS nebula_titles ("
        "id INTEGER PRIMARY KEY, media_type TEXT, tmdb INTEGER, "
        "imdb_id TEXT, title TEXT, year INTEGER, "
        "overview TEXT, poster TEXT, backdrop TEXT, category TEXT, "
        "genres TEXT, release_date TEXT, rating TEXT, updated TEXT)"
    )
    extra_cols = [
        ("overview", "TEXT"),
        ("poster", "TEXT"),
        ("backdrop", "TEXT"),
        ("category", "TEXT"),
        ("genres", "TEXT"),
        ("release_date", "TEXT"),
        ("rating", "TEXT"),
        ("updated", "TEXT"),
    ]
    if is_pg:
        for col, ctype in extra_cols:
            cur.execute(f"ALTER TABLE nebula_titles ADD COLUMN IF NOT EXISTS {col} {ctype}")
    else:
        cur.execute("PRAGMA table_info(nebula_titles)")
        existentes = {r[1] if not hasattr(r, "keys") else r["name"] for r in cur.fetchall()}
        for col, ctype in extra_cols:
            if col not in existentes:
                cur.execute(f"ALTER TABLE nebula_titles ADD COLUMN {col} {ctype}")

    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_nebula_titles_tmdb ON nebula_titles(tmdb)"
    )
    cur.execute(
        "CREATE TABLE IF NOT EXISTS nebula_movie_links ("
        "id INTEGER PRIMARY KEY, tmdb INTEGER, url TEXT, "
        "calidad TEXT, audio TEXT, info TEXT, key_hex TEXT, nonce_hex TEXT, file_size BIGINT)"
    )
    link_cols = [("key_hex", "TEXT"), ("nonce_hex", "TEXT"), ("file_size", "BIGINT")]
    if is_pg:
        for col, ctype in link_cols:
            cur.execute(f"ALTER TABLE nebula_movie_links ADD COLUMN IF NOT EXISTS {col} {ctype}")
    else:
        cur.execute("PRAGMA table_info(nebula_movie_links)")
        existentes_m = {r[1] if not hasattr(r, "keys") else r["name"] for r in cur.fetchall()}
        for col, ctype in link_cols:
            if col not in existentes_m:
                cur.execute(f"ALTER TABLE nebula_movie_links ADD COLUMN {col} {ctype}")
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_nebula_movie_tmdb ON nebula_movie_links(tmdb)"
    )
    cur.execute(
        "CREATE TABLE IF NOT EXISTS nebula_episode_links ("
        "id INTEGER PRIMARY KEY, tmdb INTEGER, temporada INTEGER, "
        "episodio INTEGER, url TEXT, calidad TEXT, audio TEXT, info TEXT, "
        "key_hex TEXT, nonce_hex TEXT, file_size BIGINT)"
    )
    if is_pg:
        for col, ctype in link_cols:
            cur.execute(f"ALTER TABLE nebula_episode_links ADD COLUMN IF NOT EXISTS {col} {ctype}")
    else:
        cur.execute("PRAGMA table_info(nebula_episode_links)")
        existentes_e = {r[1] if not hasattr(r, "keys") else r["name"] for r in cur.fetchall()}
        for col, ctype in link_cols:
            if col not in existentes_e:
                cur.execute(f"ALTER TABLE nebula_episode_links ADD COLUMN {col} {ctype}")
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_nebula_episode_lookup "
        "ON nebula_episode_links(tmdb, temporada, episodio)"
    )
    conn.commit()


def _get_state(conn: Any, key: str, is_pg: bool) -> str | None:
    cur = conn.cursor()
    ph = "%s" if is_pg else "?"
    cur.execute(f"SELECT value FROM nebula_state WHERE key = {ph} LIMIT 1", (key,))
    row = cur.fetchone()
    if not row:
        return None
    return row["value"] if isinstance(row, dict) or hasattr(row, "keys") else row[0]


def _set_state(conn: Any, key: str, value: str, is_pg: bool) -> None:
    cur = conn.cursor()
    ph = "%s" if is_pg else "?"
    if is_pg:
        cur.execute(
            f"INSERT INTO nebula_state (key, value, updated_at) "
            f"VALUES ({ph}, {ph}, CURRENT_TIMESTAMP) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = CURRENT_TIMESTAMP",
            (key, value),
        )
    else:
        cur.execute(
            f"INSERT OR REPLACE INTO nebula_state (key, value, updated_at) "
            f"VALUES ({ph}, {ph}, CURRENT_TIMESTAMP)",
            (key, value),
        )
    conn.commit()


def _to_int(val: Any) -> int | None:
    if val is None or val == "":
        return None
    try:
        return int(str(val).strip())
    except (TypeError, ValueError):
        return None


def _map_row(cols: list[str], row: list[Any]) -> dict[str, Any]:
    return {col: (row[idx] if idx < len(row) else None) for idx, col in enumerate(cols)}


def _upsert_rows(
    conn: Any,
    table_name: str,
    cols: list[str],
    rows: list[list[Any]],
    is_pg: bool,
) -> int:
    """Insertamos o actualizamos filas de una tabla Nebula en bloques."""
    if not rows:
        return 0

    cur = conn.cursor()
    ph = "%s" if is_pg else "?"

    if table_name == "rb_titles":
        ahora_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        batch = []
        for raw in rows:
            item = _map_row(cols, raw)
            row_id = _to_int(item.get("id"))
            if row_id is None:
                continue
            raw_type = str(item.get("media_type") or "movie").strip().lower()
            media_type = "series" if raw_type in ("series", "tv", "show") else "movie"
            genres = str(item.get("genres") or "").replace(",", "#")
            release_date = str(item.get("release_date") or "")
            if not release_date and item.get("year"):
                release_date = str(item.get("year"))
            batch.append((
                row_id,
                media_type,
                _to_int(item.get("tmdb_id")),
                str(item.get("imdb_id") or ""),
                str(item.get("title") or ""),
                _to_int(item.get("year")),
                str(item.get("overview") or ""),
                str(item.get("poster") or ""),
                str(item.get("backdrop") or ""),
                str(item.get("category") or ""),
                genres,
                release_date,
                str(item.get("rating") or ""),
                ahora_iso,
            ))
        if not batch:
            return 0
        sql = (
            f"INSERT INTO nebula_titles (id, media_type, tmdb, imdb_id, title, year, "
            f"overview, poster, backdrop, category, genres, release_date, rating, updated) "
            f"VALUES ({ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}) "
            + (
                "ON CONFLICT (id) DO UPDATE SET media_type=EXCLUDED.media_type, "
                "tmdb=EXCLUDED.tmdb, imdb_id=EXCLUDED.imdb_id, title=EXCLUDED.title, year=EXCLUDED.year, "
                "overview=EXCLUDED.overview, poster=EXCLUDED.poster, backdrop=EXCLUDED.backdrop, "
                "category=EXCLUDED.category, genres=EXCLUDED.genres, release_date=EXCLUDED.release_date, "
                "rating=EXCLUDED.rating, updated=EXCLUDED.updated"
                if is_pg
                else ""
            )
        )
        if not is_pg:
            sql = sql.replace("INSERT INTO", "INSERT OR REPLACE INTO")
    elif table_name == "rb_movie_links":
        batch = []
        for raw in rows:
            item = _map_row(cols, raw)
            row_id = _to_int(item.get("id"))
            tmdb = _to_int(item.get("tmdb_id"))
            url = str(item.get("url") or "").strip()
            if row_id is None or not tmdb or not url:
                continue
            batch.append((
                row_id,
                tmdb,
                url,
                str(item.get("quality") or item.get("raw_quality") or "1080p").strip(),
                str(item.get("audio") or "").strip(),
                str(item.get("info") or "").strip(),
                str(item.get("key_hex") or "").strip(),
                str(item.get("nonce_hex") or "").strip(),
                _to_int(item.get("file_size")) or 0,
            ))
        if not batch:
            return 0
        sql = (
            f"INSERT INTO nebula_movie_links (id, tmdb, url, calidad, audio, info, key_hex, nonce_hex, file_size) "
            f"VALUES ({ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}) "
            + (
                "ON CONFLICT (id) DO UPDATE SET tmdb=EXCLUDED.tmdb, url=EXCLUDED.url, "
                "calidad=EXCLUDED.calidad, audio=EXCLUDED.audio, info=EXCLUDED.info, "
                "key_hex=EXCLUDED.key_hex, nonce_hex=EXCLUDED.nonce_hex, file_size=EXCLUDED.file_size"
                if is_pg
                else ""
            )
        )
        if not is_pg:
            sql = sql.replace("INSERT INTO", "INSERT OR REPLACE INTO")
    elif table_name == "rb_episode_links":
        batch = []
        for raw in rows:
            item = _map_row(cols, raw)
            row_id = _to_int(item.get("id"))
            tmdb = _to_int(item.get("tmdb_id"))
            season = _to_int(item.get("season"))
            episode = _to_int(item.get("episode"))
            url = str(item.get("url") or "").strip()
            if row_id is None or not tmdb or season is None or episode is None or not url:
                continue
            batch.append((
                row_id,
                tmdb,
                season,
                episode,
                url,
                str(item.get("quality") or item.get("raw_quality") or "1080p").strip(),
                str(item.get("audio") or "").strip(),
                str(item.get("info") or "").strip(),
                str(item.get("key_hex") or "").strip(),
                str(item.get("nonce_hex") or "").strip(),
                _to_int(item.get("file_size")) or 0,
            ))
        if not batch:
            return 0
        sql = (
            f"INSERT INTO nebula_episode_links (id, tmdb, temporada, episodio, url, calidad, audio, info, key_hex, nonce_hex, file_size) "
            f"VALUES ({ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}) "
            + (
                "ON CONFLICT (id) DO UPDATE SET tmdb=EXCLUDED.tmdb, temporada=EXCLUDED.temporada, "
                "episodio=EXCLUDED.episodio, url=EXCLUDED.url, calidad=EXCLUDED.calidad, "
                "audio=EXCLUDED.audio, info=EXCLUDED.info, "
                "key_hex=EXCLUDED.key_hex, nonce_hex=EXCLUDED.nonce_hex, file_size=EXCLUDED.file_size"
                if is_pg
                else ""
            )
        )
        if not is_pg:
            sql = sql.replace("INSERT INTO", "INSERT OR REPLACE INTO")
    else:
        return 0

    if is_pg:
        execute_batch(cur, sql, batch, page_size=500)
    else:
        cur.executemany(sql, batch)
    conn.commit()
    return len(batch)


def _delete_ids(conn: Any, table_name: str, ids: list[Any], is_pg: bool) -> int:
    """Borramos por ID los registros indicados en un delta."""
    dest = {
        "rb_titles": "nebula_titles",
        "rb_movie_links": "nebula_movie_links",
        "rb_episode_links": "nebula_episode_links",
    }.get(table_name)
    if not dest or not ids:
        return 0

    limpios = [x for x in (_to_int(i) for i in ids) if x is not None]
    if not limpios:
        return 0

    cur = conn.cursor()
    ph = "%s" if is_pg else "?"
    placeholders = ", ".join([ph] * len(limpios))
    cur.execute(f"DELETE FROM {dest} WHERE id IN ({placeholders})", tuple(limpios))
    conn.commit()
    return len(limpios)


def resolve_daily_key(conn: Any, is_pg: bool, explicit_key: str | None = None) -> str:
    """Resolvemos la clave diaria desde argumento, entorno, key.json remoto o estado guardado."""
    candidata = (explicit_key or os.environ.get("NEBULA_KEY") or "").strip()
    if candidata:
        _set_state(conn, "last_key", candidata.upper(), is_pg)
        return candidata.upper()

    clave_remota = obtener_clave_remota()
    if clave_remota:
        _set_state(conn, "last_key", clave_remota, is_pg)
        return clave_remota

    guardada = _get_state(conn, "last_key", is_pg)
    if guardada:
        return guardada

    raise RuntimeError(
        "No se encontró clave diaria de Nebula (ni NEBULA_KEY, ni key.json remoto, ni nebula_state)."
    )


def sync_nebula(explicit_key: str | None = None, database_url: str | None = None) -> dict[str, int]:
    """Sincronizamos segmentos nuevos y deltas pendientes de Nebula con la BBDD."""
    db_url = database_url or os.environ.get("DATABASE_URL_DIRECT") or os.environ.get("DATABASE_URL")
    is_pg = _is_postgres(db_url)
    conn = get_connection(db_url)
    try:
        init_nebula_tables(conn, is_pg)
        # Si cambia el esquema o la huella del fork de Nebula, reiniciamos el estado de sincronización.
        if (
            _get_state(conn, "schema_v2_keys", is_pg) != "1"
            or _get_state(conn, "index_id", is_pg) != NEBULA_INDEX_ID
        ):
            cur_reset = conn.cursor()
            cur_reset.execute("DELETE FROM nebula_segments")
            cur_reset.execute("DELETE FROM nebula_deltas")
            conn.commit()
            _set_state(conn, "schema_v2_keys", "1", is_pg)
            _set_state(conn, "index_id", NEBULA_INDEX_ID, is_pg)

        clave_dia = resolve_daily_key(conn, is_pg, explicit_key=explicit_key)
        clave_datos, indice_b = descargar_indice_nebula(clave_dia)

        schema = indice_b.get("schema") or []
        cur = conn.cursor()
        cur.execute("SELECT name, hash FROM nebula_segments")
        conocidos = {
            (r["name"] if hasattr(r, "keys") else r[0]): (r["hash"] if hasattr(r, "keys") else r[1])
            for r in cur.fetchall()
        }

        cur.execute("SELECT q FROM nebula_deltas")
        deltas_aplicados = {
            int(r["q"] if hasattr(r, "keys") else r[0]) for r in cur.fetchall()
        }

        _SYNC_TABLES = {"rb_titles", "rb_movie_links", "rb_episode_links"}
        pendientes = [
            seg for seg in (indice_b.get("seg") or [])
            if conocidos.get(seg["n"]) != seg["h"]
            and ("t" not in seg or schema[int(seg["t"])]["name"] in _SYNC_TABLES)
        ]
        print(
            f"[Nebula] Índice {NEBULA_INDEX_ID}: {len(pendientes)} segmentos pendientes "
            f"(filtrados de {len(indice_b.get('seg') or [])} totales).",
            flush=True,
        )

        ph = "%s" if is_pg else "?"
        seg_nuevos = 0
        filas_seg = 0
        for idx_seg, seg in enumerate(pendientes, 1):
            nombre = seg["n"]
            hash_seg = seg["h"]

            obj = descargar_objeto(nombre, clave_datos)
            time.sleep(0.5)
            t_idx = int(obj["t"])
            table_def = schema[t_idx]
            filas = _upsert_rows(conn, table_def["name"], table_def["cols"], obj.get("r") or [], is_pg)
            filas_seg += filas
            seg_nuevos += 1
            print(
                f"[Nebula] Segmento {idx_seg}/{len(pendientes)} ({table_def['name']}): {filas} filas.",
                flush=True,
            )

            if is_pg:
                cur.execute(
                    f"INSERT INTO nebula_segments (name, hash, table_name, applied_at) "
                    f"VALUES ({ph}, {ph}, {ph}, CURRENT_TIMESTAMP) "
                    "ON CONFLICT (name) DO UPDATE SET hash=EXCLUDED.hash, "
                    "table_name=EXCLUDED.table_name, applied_at=CURRENT_TIMESTAMP",
                    (nombre, hash_seg, table_def["name"]),
                )
            else:
                cur.execute(
                    f"INSERT OR REPLACE INTO nebula_segments (name, hash, table_name, applied_at) "
                    f"VALUES ({ph}, {ph}, {ph}, CURRENT_TIMESTAMP)",
                    (nombre, hash_seg, table_def["name"]),
                )
            conn.commit()

        deltas_nuevos = 0
        for dl in sorted(indice_b.get("dl") or [], key=lambda d: int(d["q"])):
            q_num = int(dl["q"])
            if q_num in deltas_aplicados:
                continue

            obj = descargar_objeto(dl["n"], clave_datos)
            time.sleep(0.5)
            default_t = int(dl.get("t", 0))

            for grupo in obj.get("u") or []:
                if isinstance(grupo, (list, tuple)) and len(grupo) == 2 and isinstance(grupo[1], list):
                    t_idx = int(grupo[0])
                    rows = grupo[1]
                else:
                    t_idx = default_t
                    rows = [grupo]
                table_def = schema[t_idx]
                _upsert_rows(conn, table_def["name"], table_def["cols"], rows, is_pg)

            raw_d = obj.get("d") or []
            if raw_d and isinstance(raw_d[0], (list, tuple)) and len(raw_d[0]) == 2 and isinstance(raw_d[0][1], list):
                for grupo in raw_d:
                    t_idx = int(grupo[0])
                    _delete_ids(conn, schema[t_idx]["name"], grupo[1], is_pg)
            elif raw_d:
                _delete_ids(conn, schema[default_t]["name"], raw_d, is_pg)

            if is_pg:
                cur.execute(
                    f"INSERT INTO nebula_deltas (q, name, hash, applied_at) "
                    f"VALUES ({ph}, {ph}, {ph}, CURRENT_TIMESTAMP) ON CONFLICT (q) DO NOTHING",
                    (q_num, dl["n"], dl["h"]),
                )
            else:
                cur.execute(
                    f"INSERT OR IGNORE INTO nebula_deltas (q, name, hash, applied_at) "
                    f"VALUES ({ph}, {ph}, {ph}, CURRENT_TIMESTAMP)",
                    (q_num, dl["n"], dl["h"]),
                )
            conn.commit()
            deltas_nuevos += 1

        return {
            "segments_synced": seg_nuevos,
            "rows_upserted": filas_seg,
            "deltas_applied": deltas_nuevos,
        }
    finally:
        conn.close()


if __name__ == "__main__":
    load_env_file()
    arg_key = sys.argv[1] if len(sys.argv) > 1 else None
    resumen = sync_nebula(explicit_key=arg_key)
    print(f"[Nebula] Sincronización completada: {resumen}")
