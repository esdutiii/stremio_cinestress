import os
import sys
import json
import hashlib
import base64
import psycopg2
import psycopg2.extras
# Importamos módulo criptográfico para AES-GCM con fallback seguro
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

# Añadimos la raíz del proyecto para importar módulos del core
current_dir = os.path.dirname(os.path.abspath(__file__))
parent_dir = os.path.dirname(current_dir)
if parent_dir not in sys.path:
    sys.path.insert(0, parent_dir)

from core.crypto import decrypt_link

# Intentamos cargar el archivo .env si existe localmente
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

DATABASE_URL = clean_db_url(os.environ.get("DATABASE_URL_DIRECT") or os.environ.get("DATABASE_URL"))
DOCS_DATA_DIR = os.path.join(parent_dir, "docs", "data")

# Límites de las listas: conservamos el catálogo de Neon y las novedades de TMDB
MAX_SECCION = 200
MAX_NOVEDADES = 150

# Datos que calcula scripts/check_extra_sources.py y debemos conservar al regenerar
CAMPOS_EXTRA = (
    "has_extra_sources",
    "extra_sources_count",
    "extra_sources",
    "extra_sources_checked",
    "extra_sources_checked_at",
)

def format_poster(path):
    # Aseguramos que la URL del poster apunte a la CDN pública de TMDB
    if not path:
        return ""
    if path.startswith("http"):
        return path
    clean_path = path.lstrip("/")
    return f"https://image.tmdb.org/t/p/w500/{clean_path}"

def format_backdrop(path):
    # Formateamos la imagen de fondo en alta resolución
    if not path:
        return ""
    if path.startswith("http"):
        return path
    clean_path = path.lstrip("/")
    return f"https://image.tmdb.org/t/p/original/{clean_path}"

def clean_genres(genero_str):
    # Limpiamos los géneros separados por almohadilla
    if not genero_str:
        return []
    parts = [g.strip() for g in genero_str.replace("/", "#").split("#") if g.strip()]
    return parts

def clean_year(fecha_str):
    # Extraemos el año de la fecha
    if not fecha_str:
        return ""
    return str(fecha_str)[:4]

def normalize_category(cat, item_type="movie"):
    # Normalizamos las categorías para corregir posibles caracteres de codificación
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

def guardar_lista(nombre, items, limite=MAX_SECCION):
    # Escribimos la sección conservando las novedades de TMDB que ya estuvieran guardadas
    path = os.path.join(DOCS_DATA_DIR, f"{nombre}.json")
    existentes = []
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            existentes = data if isinstance(data, list) else []
        except Exception:
            existentes = []

    existentes_por_clave = {
        f"{item.get('type') or 'movie'}|{item.get('tmdb')}": item
        for item in existentes
        if item.get("tmdb")
    }

    vistos = set()
    salida = []
    for item in list(items) + list(existentes):
        tmdb = item.get("tmdb")
        tipo = item.get("type") or "movie"
        if not tmdb:
            continue
        clave = f"{tipo}|{tmdb}"
        if clave in vistos:
            continue

        # Conservamos la última comprobación de fuentes extra del título
        anterior = existentes_por_clave.get(clave)
        if anterior:
            for campo in CAMPOS_EXTRA:
                if campo in anterior:
                    item[campo] = anterior[campo]

        vistos.add(clave)
        salida.append(item)
        if len(salida) >= limite:
            break

    with open(path, "w", encoding="utf-8") as f:
        json.dump(salida, f, ensure_ascii=False, indent=2)


def process_rows(rows, default_type="movie"):
    # Procesamos los registros de la base de datos a un formato JSON limpio y ligero
    items = []
    for r in rows:
        item_type = r.get("type", default_type)
        items.append({
            "tmdb": r.get("tmdb"),
            "title": r.get("titulo") or "Sin título",
            "plot": r.get("plot") or "Sin sinopsis disponible.",
            "poster": format_poster(r.get("poster")),
            "backdrop": format_backdrop(r.get("fondo")),
            "category": normalize_category(r.get("categoria"), item_type),
            "genres": clean_genres(r.get("genero")),
            "year": clean_year(r.get("fecha")),
            "rating": str(r.get("rating") or "0")[:3],
            "updated": str(r.get("updated") or ""),
            "type": item_type
        })
    return items

def generate_catalog():
    if not DATABASE_URL:
        print("Error: No se encontró la variable DATABASE_URL.")
        sys.exit(1)

    os.makedirs(DOCS_DATA_DIR, exist_ok=True)
    print("Conectando a PostgreSQL en Neon...")
    conn = psycopg2.connect(DATABASE_URL)
    conn.set_client_encoding('UTF-8')
    cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

    print("Calculando estadísticas globales por sección...")
    cur.execute("SELECT COUNT(*) as c FROM pelis WHERE categoria ILIKE '%pel%' OR categoria IS NULL OR categoria = ''")
    count_pelis = cur.fetchone()["c"]

    cur.execute("SELECT COUNT(*) as c FROM series WHERE categoria = 'General' OR categoria ILIKE '%serie%' OR categoria IS NULL OR categoria = ''")
    count_series = cur.fetchone()["c"]

    cur.execute("""
        SELECT 
            (SELECT COUNT(*) FROM pelis WHERE categoria ILIKE '%anime%') +
            (SELECT COUNT(*) FROM series WHERE categoria ILIKE '%anime%') as c
    """)
    count_anime = cur.fetchone()["c"]

    cur.execute("""
        SELECT 
            (SELECT COUNT(*) FROM pelis WHERE categoria ILIKE '%dibujo%') +
            (SELECT COUNT(*) FROM series WHERE categoria ILIKE '%dibujo%') as c
    """)
    count_dibujos = cur.fetchone()["c"]

    cur.execute("""
        SELECT 
            (SELECT COUNT(*) FROM pelis WHERE categoria ILIKE '%docu%') +
            (SELECT COUNT(*) FROM series WHERE categoria ILIKE '%docu%') as c
    """)
    count_docu = cur.fetchone()["c"]

    cur.execute("SELECT COUNT(*) as c FROM pelis WHERE categoria ILIKE '%mús%' OR categoria ILIKE '%mus%' OR categoria ILIKE '%ms%'")
    count_musica = cur.fetchone()["c"]

    cur.execute("SELECT COUNT(*) as c FROM series WHERE categoria ILIKE '%retro%' OR categoria ILIKE '%novel%' OR categoria ILIKE '%realit%'")
    count_retro = cur.fetchone()["c"]

    cur.execute("SELECT (SELECT COUNT(*) FROM enlaces_pelis) + (SELECT COUNT(*) FROM enlaces_series) as c")
    total_links = cur.fetchone()["c"]

    cur.execute("SELECT MAX(updated) as max_up FROM pelis")
    row_up = cur.fetchone()
    last_update = str(row_up["max_up"] if row_up and row_up["max_up"] else "Recientemente")

    stats = {
        "movies": count_pelis,
        "series": count_series,
        "anime": count_anime,
        "cartoons": count_dibujos,
        "documentaries": count_docu,
        "music": count_musica,
        "retro": count_retro,
        "total_links": total_links,
        "last_update": last_update
    }

    # Conservamos los campos que añaden TMDB y la comprobación de fuentes extra
    stats_path = os.path.join(DOCS_DATA_DIR, "stats.json")
    stats_previos = {}
    if os.path.isfile(stats_path):
        try:
            with open(stats_path, "r", encoding="utf-8") as f:
                stats_previos = json.load(f)
        except Exception:
            stats_previos = {}
    stats_previos.update(stats)
    with open(stats_path, "w", encoding="utf-8") as f:
        json.dump(stats_previos, f, ensure_ascii=False, indent=2)
    print("Estadísticas guardadas con éxito.")

    # 1. Novedades globales combinadas
    print("1. Generando novedades (metadatos limpios)...")
    cur.execute("""
        (SELECT tmdb, titulo, plot, poster, fondo, categoria, genero, updated, fecha, rating, 'movie' as type
         FROM pelis WHERE poster IS NOT NULL AND poster != ''
         ORDER BY updated DESC LIMIT 50)
        UNION ALL
        (SELECT tmdb, titulo, plot, poster, fondo, categoria, genero, updated, fecha, rating, 'series' as type
         FROM series WHERE poster IS NOT NULL AND poster != ''
         ORDER BY updated DESC LIMIT 50)
        ORDER BY updated DESC LIMIT 100
    """)
    novedades = process_rows(cur.fetchall())
    guardar_lista("novedades", novedades, MAX_NOVEDADES)

    # 2. Películas
    print("2. Generando películas (metadatos limpios)...")
    cur.execute("""
        SELECT tmdb, titulo, plot, poster, fondo, categoria, genero, updated, fecha, rating, 'movie' as type
        FROM pelis
        WHERE (categoria ILIKE '%pel%' OR categoria IS NULL OR categoria = '') AND poster IS NOT NULL AND poster != ''
        ORDER BY updated DESC LIMIT 100
    """)
    pelis = process_rows(cur.fetchall(), "movie")
    guardar_lista("peliculas", pelis)

    # 3. Series
    print("3. Generando series (metadatos limpios)...")
    cur.execute("""
        SELECT tmdb, titulo, plot, poster, fondo, categoria, genero, updated, fecha, rating, 'series' as type
        FROM series
        WHERE (categoria = 'General' OR categoria ILIKE '%serie%' OR categoria IS NULL OR categoria = '') AND poster IS NOT NULL AND poster != ''
        ORDER BY updated DESC LIMIT 100
    """)
    series = process_rows(cur.fetchall(), "series")
    guardar_lista("series", series)

    # 4. Anime (Películas + Series)
    print("4. Generando anime (metadatos limpios)...")
    cur.execute("""
        (SELECT tmdb, titulo, plot, poster, fondo, categoria, genero, updated, fecha, rating, 'movie' as type
         FROM pelis WHERE categoria ILIKE '%anime%' AND poster IS NOT NULL AND poster != ''
         ORDER BY updated DESC LIMIT 50)
        UNION ALL
        (SELECT tmdb, titulo, plot, poster, fondo, categoria, genero, updated, fecha, rating, 'series' as type
         FROM series WHERE categoria ILIKE '%anime%' AND poster IS NOT NULL AND poster != ''
         ORDER BY updated DESC LIMIT 50)
        ORDER BY updated DESC LIMIT 100
    """)
    anime = process_rows(cur.fetchall())
    guardar_lista("anime", anime)

    # 5. Dibujos / Animación (Películas + Series)
    print("5. Generando dibujos animados (metadatos limpios)...")
    cur.execute("""
        (SELECT tmdb, titulo, plot, poster, fondo, categoria, genero, updated, fecha, rating, 'movie' as type
         FROM pelis WHERE categoria ILIKE '%dibujo%' AND poster IS NOT NULL AND poster != ''
         ORDER BY updated DESC LIMIT 50)
        UNION ALL
        (SELECT tmdb, titulo, plot, poster, fondo, categoria, genero, updated, fecha, rating, 'series' as type
         FROM series WHERE categoria ILIKE '%dibujo%' AND poster IS NOT NULL AND poster != ''
         ORDER BY updated DESC LIMIT 50)
        ORDER BY updated DESC LIMIT 100
    """)
    dibujos = process_rows(cur.fetchall())
    guardar_lista("dibujos", dibujos)

    # 6. Documentales (Películas + Series)
    print("6. Generando documentales (metadatos limpios)...")
    cur.execute("""
        (SELECT tmdb, titulo, plot, poster, fondo, categoria, genero, updated, fecha, rating, 'movie' as type
         FROM pelis WHERE categoria ILIKE '%docu%' AND poster IS NOT NULL AND poster != ''
         ORDER BY updated DESC LIMIT 50)
        UNION ALL
        (SELECT tmdb, titulo, plot, poster, fondo, categoria, genero, updated, fecha, rating, 'series' as type
         FROM series WHERE categoria ILIKE '%docu%' AND poster IS NOT NULL AND poster != ''
         ORDER BY updated DESC LIMIT 50)
        ORDER BY updated DESC LIMIT 100
    """)
    docu = process_rows(cur.fetchall())
    guardar_lista("documentales", docu)

    # 7. Música (Conciertos / Películas musicales)
    print("7. Generando música (metadatos limpios)...")
    cur.execute("""
        SELECT tmdb, titulo, plot, poster, fondo, categoria, genero, updated, fecha, rating, 'movie' as type
        FROM pelis
        WHERE (categoria ILIKE '%mús%' OR categoria ILIKE '%mus%' OR categoria ILIKE '%ms%') AND poster IS NOT NULL AND poster != ''
        ORDER BY updated DESC LIMIT 100
    """)
    musica = process_rows(cur.fetchall(), "movie")
    guardar_lista("musica", musica)

    # 8. Retro, Reality y Telenovelas
    print("8. Generando retro y telenovelas (metadatos limpios)...")
    cur.execute("""
        SELECT tmdb, titulo, plot, poster, fondo, categoria, genero, updated, fecha, rating, 'series' as type
        FROM series
        WHERE (categoria ILIKE '%retro%' OR categoria ILIKE '%novel%' OR categoria ILIKE '%realit%') AND poster IS NOT NULL AND poster != ''
        ORDER BY updated DESC LIMIT 100
    """)
    retro = process_rows(cur.fetchall(), "series")
    guardar_lista("retro", retro)

    conn.close()
    print("¡Catálogo público generado exitosamente (metadatos limpios, 0 enlaces expuestos) en docs/data/!")

if __name__ == "__main__":
    generate_catalog()
