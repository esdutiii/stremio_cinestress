import os
import sys
import io
import base64
import zipfile
import sqlite3
import requests

# Añadimos la raíz de stremio al sys.path
current_dir = os.path.dirname(os.path.abspath(__file__))
parent_dir = os.path.dirname(current_dir)
if parent_dir not in sys.path:
    sys.path.insert(0, parent_dir)

from core.crypto import decode_p3_base64
from core.database import get_db_path

try:
    import psycopg2
    from psycopg2.extras import execute_batch
    POSTGRES_AVAILABLE = True
except ImportError:
    POSTGRES_AVAILABLE = False

GITHUB_REPO_URL = "https://api.github.com/repos/Maniac2017/Mipal2025/contents"
RAW_BASE_URL = "https://raw.githubusercontent.com/Maniac2017/Mipal2025/main"
ZIP_HEADER_B64 = b'UEsDBBQAAAAIAKJchVngR+RlsfTRAQBwSwUMAAAAc2V0dGluZ3MueG1s'

def load_env_file():
    # Cargamos variables del archivo .env si existe en el directorio de stremio
    env_file = os.path.join(parent_dir, ".env")
    if os.path.isfile(env_file):
        with open(env_file, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

def clean_db_url(url):
    # Limpiamos espacios, comillas y parámetros incompatibles de libpq
    if not url:
        return ""
    u = url.strip().strip('"').strip("'")
    u = u.replace("&channel_binding=require", "").replace("channel_binding=require&", "").replace("channel_binding=require", "")
    return u.strip()

def init_tracking_table(conn, is_postgres=False):
    # Creamos la tabla applied_updates si no existe para registrar actualizaciones ya procesadas
    cur = conn.cursor()
    if is_postgres:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS applied_updates (
                filename TEXT PRIMARY KEY,
                applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)
    else:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS applied_updates (
                filename TEXT PRIMARY KEY,
                applied_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
        """)
    conn.commit()

def is_update_applied(conn, filename, is_postgres=False):
    # Comprobamos si un archivo o versión ya ha sido procesado
    cur = conn.cursor()
    ph = "%s" if is_postgres else "?"
    cur.execute(f"SELECT 1 FROM applied_updates WHERE filename = {ph}", (filename,))
    return cur.fetchone() is not None

def mark_update_applied(conn, filename, is_postgres=False):
    # Marcamos un archivo o identificador como aplicado
    cur = conn.cursor()
    ph = "%s" if is_postgres else "?"
    if is_postgres:
        cur.execute(f"INSERT INTO applied_updates (filename) VALUES ({ph}) ON CONFLICT DO NOTHING", (filename,))
    else:
        cur.execute(f"INSERT OR IGNORE INTO applied_updates (filename) VALUES ({ph})", (filename,))
    conn.commit()

def extract_sqlite_from_zm3(zm3_bytes):
    # Reconstruimos la cabecera zip para descomprimir el archivo settings.xml (la base de datos SQLite)
    zip_header = base64.b64decode(ZIP_HEADER_B64)
    full_zip_bytes = zip_header + zm3_bytes
    with zipfile.ZipFile(io.BytesIO(full_zip_bytes), "r") as zf:
        return zf.read("settings.xml")

def get_max_updated(cur, table_name):
    # Obtenemos la fecha máxima de actualización registrada en una tabla
    cur.execute(f"SELECT coalesce(max(updated), '1970-01-01') FROM {table_name}")
    row = cur.fetchone()
    if not row:
        return "1970-01-01"
    val = row[0] if isinstance(row, (tuple, list)) else row.get("coalesce", "1970-01-01")
    return str(val or "1970-01-01")

def sync_sqlite_to_postgres(sqlite_path, pg_conn):
    # Sincronizamos las novedades de SQLite con la base de datos PostgreSQL de Neon
    sconn = sqlite3.connect(sqlite_path)
    scur = sconn.cursor()
    pcur = pg_conn.cursor()

    # Nos aseguramos de que existan índices únicos en los enlaces para evitar duplicados
    pcur.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_enlaces_pelis_link ON enlaces_pelis(link);")
    pcur.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_enlaces_series_link ON enlaces_series(link);")
    pg_conn.commit()

    # 1. Sincronizamos series nuevas y actualizadas
    max_series_up = get_max_updated(pcur, "series")
    scur.execute("""
        SELECT tmdb, titulo, plot, poster, fondo, categoria, genero, updated, mpaa, fecha, trailer, clearlogo, rating
        FROM series
        WHERE updated > ?
    """, (max_series_up,))
    series_to_sync = scur.fetchall()

    if series_to_sync:
        print(f"  Sincronizando {len(series_to_sync)} series nuevas o actualizadas...")
        sql_series = """
            INSERT INTO series (tmdb, titulo, plot, poster, fondo, categoria, genero, updated, mpaa, fecha, trailer, clearlogo, rating)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (tmdb) DO UPDATE SET
                titulo = EXCLUDED.titulo,
                plot = EXCLUDED.plot,
                poster = EXCLUDED.poster,
                fondo = EXCLUDED.fondo,
                categoria = EXCLUDED.categoria,
                genero = EXCLUDED.genero,
                updated = EXCLUDED.updated,
                mpaa = EXCLUDED.mpaa,
                fecha = EXCLUDED.fecha,
                trailer = EXCLUDED.trailer,
                clearlogo = EXCLUDED.clearlogo,
                rating = EXCLUDED.rating;
        """
        execute_batch(pcur, sql_series, series_to_sync, page_size=1000)
        pg_conn.commit()

    # 2. Sincronizamos películas nuevas y actualizadas
    max_pelis_up = get_max_updated(pcur, "pelis")
    scur.execute("""
        SELECT tmdb, titulo, plot, poster, fondo, categoria, genero, coleccion, duration, updated, mpaa, fecha, trailer, clearlogo, rating
        FROM pelis
        WHERE updated > ?
    """, (max_pelis_up,))
    pelis_to_sync = scur.fetchall()

    if pelis_to_sync:
        print(f"  Sincronizando {len(pelis_to_sync)} películas nuevas o actualizadas...")
        sql_pelis = """
            INSERT INTO pelis (tmdb, titulo, plot, poster, fondo, categoria, genero, coleccion, duration, updated, mpaa, fecha, trailer, clearlogo, rating)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (tmdb) DO UPDATE SET
                titulo = EXCLUDED.titulo,
                plot = EXCLUDED.plot,
                poster = EXCLUDED.poster,
                fondo = EXCLUDED.fondo,
                categoria = EXCLUDED.categoria,
                genero = EXCLUDED.genero,
                coleccion = EXCLUDED.coleccion,
                duration = EXCLUDED.duration,
                updated = EXCLUDED.updated,
                mpaa = EXCLUDED.mpaa,
                fecha = EXCLUDED.fecha,
                trailer = EXCLUDED.trailer,
                clearlogo = EXCLUDED.clearlogo,
                rating = EXCLUDED.rating;
        """
        execute_batch(pcur, sql_pelis, pelis_to_sync, page_size=1000)
        pg_conn.commit()

    # 3. Sincronizamos enlaces de películas
    max_enlaces_pelis_up = get_max_updated(pcur, "enlaces_pelis")
    scur.execute("""
        SELECT link, tmdb, calidad, audio, info, updated
        FROM enlaces_pelis
        WHERE updated > ?
    """, (max_enlaces_pelis_up,))
    enlaces_pelis_to_sync = scur.fetchall()

    if enlaces_pelis_to_sync:
        print(f"  Sincronizando {len(enlaces_pelis_to_sync)} enlaces de películas...")
        sql_enlaces_pelis = """
            INSERT INTO enlaces_pelis (link, tmdb, calidad, audio, info, updated)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (link) DO UPDATE SET
                tmdb = EXCLUDED.tmdb,
                calidad = EXCLUDED.calidad,
                audio = EXCLUDED.audio,
                info = EXCLUDED.info,
                updated = EXCLUDED.updated;
        """
        execute_batch(pcur, sql_enlaces_pelis, enlaces_pelis_to_sync, page_size=1000)
        pg_conn.commit()

    # 4. Sincronizamos enlaces de series
    max_enlaces_series_up = get_max_updated(pcur, "enlaces_series")
    scur.execute("""
        SELECT link, tmdb, temporada, episodio, calidad, audio, info, updated
        FROM enlaces_series
        WHERE updated > ?
    """, (max_enlaces_series_up,))
    enlaces_series_to_sync = scur.fetchall()

    if enlaces_series_to_sync:
        print(f"  Sincronizando {len(enlaces_series_to_sync)} enlaces de series...")
        sql_enlaces_series = """
            INSERT INTO enlaces_series (link, tmdb, temporada, episodio, calidad, audio, info, updated)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (link) DO UPDATE SET
                tmdb = EXCLUDED.tmdb,
                temporada = EXCLUDED.temporada,
                episodio = EXCLUDED.episodio,
                calidad = EXCLUDED.calidad,
                audio = EXCLUDED.audio,
                info = EXCLUDED.info,
                updated = EXCLUDED.updated;
        """
        execute_batch(pcur, sql_enlaces_series, enlaces_series_to_sync, page_size=1000)
        pg_conn.commit()

    sconn.close()
    total_changes = len(series_to_sync) + len(pelis_to_sync) + len(enlaces_pelis_to_sync) + len(enlaces_series_to_sync)
    return total_changes

def apply_sql_to_postgres(pg_conn, safe_statements):
    # Adaptamos las sentencias validadas de SQLite para PostgreSQL
    cur = pg_conn.cursor()
    for stmt in safe_statements:
        stmt = stmt.strip()
        if not stmt:
            continue

        if "INSERT OR REPLACE INTO pelis" in stmt:
            pg_stmt = stmt.replace("INSERT OR REPLACE INTO pelis", "INSERT INTO pelis")
            pg_stmt += " ON CONFLICT (tmdb) DO UPDATE SET titulo=EXCLUDED.titulo, plot=EXCLUDED.plot, poster=EXCLUDED.poster, rating=EXCLUDED.rating;"
        elif "INSERT OR REPLACE INTO series" in stmt:
            pg_stmt = stmt.replace("INSERT OR REPLACE INTO series", "INSERT INTO series")
            pg_stmt += " ON CONFLICT (tmdb) DO UPDATE SET titulo=EXCLUDED.titulo, plot=EXCLUDED.plot, poster=EXCLUDED.poster, rating=EXCLUDED.rating;"
        elif "INSERT OR REPLACE INTO version" in stmt:
            pg_stmt = stmt.replace("INSERT OR REPLACE INTO version", "INSERT INTO version") + " ON CONFLICT DO NOTHING;"
        else:
            pg_stmt = stmt.replace("INSERT OR REPLACE INTO", "INSERT INTO")
            if not pg_stmt.endswith(";"):
                pg_stmt += ";"

        try:
            cur.execute(pg_stmt)
            pg_conn.commit()
        except Exception:
            pg_conn.rollback()
            continue

def sync():
    load_env_file()
    database_url = clean_db_url(os.environ.get("DATABASE_URL"))
    is_postgres = bool(database_url and POSTGRES_AVAILABLE)

    if is_postgres:
        print(f"Modo: Sincronización con PostgreSQL ({database_url.split('@')[-1]})")
        conn = psycopg2.connect(database_url)
    else:
        db_path = get_db_path()
        print(f"Modo: Sincronización con SQLite ({db_path})")
        conn = sqlite3.connect(db_path)

    init_tracking_table(conn, is_postgres)

    print("Consultando repositorio oficial de Kodi en GitHub (Maniac2017/Mipal2025)...")
    headers = {"User-Agent": "CineStress-Sync/1.0"}
    gh_token = os.environ.get("GITHUB_TOKEN")
    if gh_token:
        headers["Authorization"] = f"Bearer {gh_token}"

    try:
        res = requests.get(GITHUB_REPO_URL, headers=headers, timeout=30)
        res.raise_for_status()
        items = res.json()
    except Exception as e:
        print(f"Error accediendo a GitHub: {e}")
        conn.close()
        return

    # 1. Buscamos el paquete base comprimido .zm3 (ej. moria_3_3_11.zm3)
    zm3_item = next((it for it in items if it.get("name", "").endswith(".zm3")), None)
    applied_changes = 0

    if zm3_item:
        zm3_name = zm3_item["name"]
        zm3_sha = zm3_item.get("sha", "")
        tracking_key = f"{zm3_name}:{zm3_sha}"

        if is_update_applied(conn, tracking_key, is_postgres):
            print(f"- Base de datos {zm3_name} (sha: {zm3_sha[:8]}): ya sincronizada previamente.")
        else:
            print(f"Nueva versión de base de datos detectada en {zm3_name} (sha: {zm3_sha[:8]}). Descargando...")
            try:
                download_url = zm3_item.get("download_url") or f"{RAW_BASE_URL}/{zm3_name}"
                dl_res = requests.get(download_url, timeout=120)
                dl_res.raise_for_status()
                sqlite_bytes = extract_sqlite_from_zm3(dl_res.content)

                temp_sqlite = os.path.join(parent_dir, "data", f"temp_{zm3_name}.db")
                os.makedirs(os.path.dirname(temp_sqlite), exist_ok=True)
                with open(temp_sqlite, "wb") as f:
                    f.write(sqlite_bytes)

                if is_postgres:
                    print(f"Procesando cambios de SQLite hacia PostgreSQL...")
                    changes = sync_sqlite_to_postgres(temp_sqlite, conn)
                    applied_changes += changes
                    print(f"Sincronización de base completa: {changes} registros actualizados.")
                else:
                    target_db = get_db_path()
                    os.makedirs(os.path.dirname(target_db), exist_ok=True)
                    with open(target_db, "wb") as f:
                        f.write(sqlite_bytes)
                    print(f"Base de datos SQLite local actualizada con éxito.")
                    applied_changes += 1

                mark_update_applied(conn, tracking_key, is_postgres)

                if os.path.isfile(temp_sqlite):
                    try:
                        os.remove(temp_sqlite)
                    except Exception:
                        pass
            except Exception as err:
                print(f"Error procesando base de datos {zm3_name}: {err}")

    # 2. Buscamos y aplicamos archivos incrementales .up1, .up2, etc. si existen
    up_files = [it.get("name", "") for it in items if ".up" in it.get("name", "")]
    up_files.sort()

    for up_name in up_files:
        if is_update_applied(conn, up_name, is_postgres):
            print(f"- {up_name}: ya aplicado previamente.")
            continue

        print(f"Descargando y aplicando {up_name}...")
        try:
            url = f"{RAW_BASE_URL}/{up_name}"
            up_res = requests.get(url, timeout=30)
            if not up_res.ok:
                print(f"  Error descargando {up_name}: status {up_res.status_code}")
                continue

            sql_text = decode_p3_base64(up_res.text).decode("utf-8", errors="ignore")
            from core.sql_validator import sanitize_and_validate_statements
            safe_statements = sanitize_and_validate_statements(sql_text)

            if is_postgres:
                apply_sql_to_postgres(conn, safe_statements)
            else:
                cur = conn.cursor()
                for stmt in safe_statements:
                    cur.execute(stmt)
                conn.commit()

            mark_update_applied(conn, up_name, is_postgres)
            print(f"  [OK] {up_name} validado y aplicado con éxito ({len(safe_statements)} sentencias).")
            applied_changes += 1
        except Exception as err:
            print(f"  [ERROR] Error aplicando {up_name}: {err}")

    conn.close()
    if applied_changes == 0:
        print("La base de datos ya estaba completamente al día.")
    else:
        print(f"Sincronización finalizada exitosamente: se registraron cambios en la base de datos.")

if __name__ == "__main__":
    sync()
