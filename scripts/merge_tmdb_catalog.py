import json
import os
import sys
from datetime import datetime, timedelta, timezone

import requests

# Añadimos la raíz del proyecto para poder reutilizar rutas si hiciera falta
current_dir = os.path.dirname(os.path.abspath(__file__))
parent_dir = os.path.dirname(current_dir)
DOCS_DATA_DIR = os.path.join(parent_dir, "docs", "data")

TMDB_API = "https://api.themoviedb.org/3"
IDIOMA = os.environ.get("TMDB_LANGUAGE", "es-ES")
REGION = os.environ.get("TMDB_REGION", "ES")
MAX_SECCION = int(os.environ.get("CATALOG_MAX_ITEMS", "200"))
MAX_NOVEDADES = int(os.environ.get("CATALOG_NOVEDADES_MAX", "150"))
AHORA = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

# Datos que calcula scripts/check_extra_sources.py y debemos conservar al mezclar
CAMPOS_EXTRA = (
    "has_extra_sources",
    "extra_sources_count",
    "extra_sources",
    "extra_sources_checked",
    "extra_sources_checked_at",
)

# Cada sección tiene su etiqueta visible en la web
CATEGORIAS = {
    "peliculas": "Película",
    "series": "Serie",
    "anime": "Anime",
    "dibujos": "Dibujos",
    "documentales": "Documental",
    "musica": "Música",
    "retro": "Retro",
}

API_KEY = ""


def cargar_env():
    # Cargamos el .env local para poder probar el script sin exportar variables
    env_file = os.path.join(parent_dir, ".env")
    if not os.path.isfile(env_file):
        return
    with open(env_file, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def tmdb_get(path, **params):
    # Llamada genérica a TMDB con la clave y el idioma configurados
    params.setdefault("api_key", API_KEY)
    params.setdefault("language", IDIOMA)
    res = requests.get(f"{TMDB_API}{path}", params=params, timeout=20)
    res.raise_for_status()
    return res.json()


def listar(path, limite, **params):
    # Pedimos páginas de 20 hasta tener suficientes resultados
    resultados = []
    page = 1
    while len(resultados) < limite:
        data = tmdb_get(path, page=page, **params)
        pagina = data.get("results") or []
        if not pagina:
            break
        resultados.extend(pagina)
        if page >= int(data.get("total_pages") or 1):
            break
        page += 1
    return resultados[:limite]


def obtener_generos():
    # Unificamos los géneros de películas y series en un único mapa
    mapa = {}
    for tipo in ("movie", "tv"):
        data = tmdb_get(f"/genre/{tipo}/list")
        for genero in data.get("genres") or []:
            mapa[genero["id"]] = genero["name"]
    return mapa


def clasificar(item, tipo):
    # Decidimos a qué pestaña pertenece cada novedad
    generos = set(item.get("genre_ids") or [])
    idioma_original = (item.get("original_language") or "").lower()
    fecha = (item.get("release_date") if tipo == "movie" else item.get("first_air_date")) or ""
    anio = fecha[:4]

    if 16 in generos:
        return "anime" if idioma_original == "ja" else "dibujos"
    if 99 in generos:
        return "documentales"
    if 10402 in generos and tipo == "movie":
        return "musica"
    if tipo == "series" and anio.isdigit() and int(anio) < 2000:
        return "retro"
    return "peliculas" if tipo == "movie" else "series"


def normalizar(item, tipo, categoria, generos):
    # Convertimos el formato de TMDB al formato que consume la web
    if tipo == "movie":
        titulo = item.get("title") or item.get("original_title") or "Sin título"
        fecha = item.get("release_date") or ""
    else:
        titulo = item.get("name") or item.get("original_name") or "Sin título"
        fecha = item.get("first_air_date") or ""

    poster = item.get("poster_path")
    backdrop = item.get("backdrop_path")

    return {
        "tmdb": item.get("id"),
        "title": titulo,
        "plot": item.get("overview") or "Sin sinopsis disponible.",
        "poster": f"https://image.tmdb.org/t/p/w500{poster}" if poster else "",
        "backdrop": f"https://image.tmdb.org/t/p/original{backdrop}" if backdrop else "",
        "category": categoria,
        "genres": [generos[g] for g in item.get("genre_ids") or [] if g in generos],
        "year": fecha[:4],
        "rating": f"{float(item.get('vote_average') or 0):.1f}",
        "updated": AHORA,
        "type": tipo,
    }


def obtener_novedades():
    # Combinamos tendencias, estrenos y series en emisión de las últimas semanas
    hoy = datetime.now(timezone.utc).date()
    desde = hoy - timedelta(days=45)
    hasta = hoy + timedelta(days=15)
    limite_fuente = 60

    fuentes = [
        ("/trending/movie/week", "movie", {}),
        ("/trending/tv/week", "series", {}),
        ("/movie/now_playing", "movie", {"region": REGION}),
        ("/tv/on_the_air", "series", {}),
        (
            "/discover/movie",
            "movie",
            {
                "sort_by": "popularity.desc",
                "primary_release_date.gte": desde.isoformat(),
                "primary_release_date.lte": hasta.isoformat(),
                "vote_count.gte": 0,
            },
        ),
        (
            "/discover/tv",
            "series",
            {
                "sort_by": "popularity.desc",
                "first_air_date.gte": desde.isoformat(),
                "first_air_date.lte": hasta.isoformat(),
                "vote_count.gte": 0,
            },
        ),
    ]

    vistos = set()
    items = []
    for path, tipo, params in fuentes:
        try:
            for item in listar(path, limite_fuente, **params):
                clave = f"{tipo}|{item.get('id')}"
                if item.get("id") and clave not in vistos:
                    vistos.add(clave)
                    items.append((item, tipo))
        except Exception as exc:
            print(f"[TMDB] No se pudo consultar {path}: {type(exc).__name__}")

    # Ordenamos por popularidad para que lo más relevante quede arriba
    items.sort(key=lambda par: float(par[0].get("popularity") or 0), reverse=True)
    return items


def cargar_json(nombre):
    # Leemos una sección existente; si no existe, empezamos vacía
    path = os.path.join(DOCS_DATA_DIR, f"{nombre}.json")
    if not os.path.isfile(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception as exc:
        print(f"[TMDB] No se pudo leer {nombre}.json: {type(exc).__name__}")
        return []


def merge_lista(existentes, nuevos, limite):
    # Añadimos lo nuevo arriba y conservamos lo anterior sin duplicados
    existentes_por_clave = {
        f"{item.get('type') or 'movie'}|{item.get('tmdb')}": item
        for item in existentes
        if item.get("tmdb")
    }

    vistos = set()
    salida = []
    for item in list(nuevos) + list(existentes):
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
    return salida


def escribir_json(nombre, datos):
    os.makedirs(DOCS_DATA_DIR, exist_ok=True)
    path = os.path.join(DOCS_DATA_DIR, f"{nombre}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=2)


def actualizar_stats(nuevas_novedades):
    # Conservamos los contadores de Neon y solo actualizamos la fecha de sincronización
    path = os.path.join(DOCS_DATA_DIR, "stats.json")
    stats = {}
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                stats = json.load(f)
        except Exception:
            stats = {}

    stats["last_update"] = AHORA
    stats["tmdb_novedades"] = nuevas_novedades
    with open(path, "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=2)


def main():
    global API_KEY

    cargar_env()
    API_KEY = (os.environ.get("TMDB_API_KEY") or "").strip()
    if not API_KEY:
        print("TMDB_API_KEY no configurada. Se mantiene el catálogo actual.")
        return 0

    print("Consultando novedades y estrenos en TMDB...")
    generos = obtener_generos()
    items = obtener_novedades()

    nuevas_por_seccion = {seccion: [] for seccion in CATEGORIAS}
    novedades = []
    vistos_novedades = set()

    for item, tipo in items:
        seccion = clasificar(item, tipo)
        normalizado = normalizar(item, tipo, CATEGORIAS[seccion], generos)
        if not normalizado["tmdb"]:
            continue

        nuevas_por_seccion[seccion].append(normalizado)
        clave = f"{tipo}|{normalizado['tmdb']}"
        if clave not in vistos_novedades:
            vistos_novedades.add(clave)
            novedades.append(normalizado)

    escribir_json(
        "novedades",
        merge_lista(cargar_json("novedades"), novedades, MAX_NOVEDADES),
    )

    for seccion, nuevos in nuevas_por_seccion.items():
        combinados = merge_lista(cargar_json(seccion), nuevos, MAX_SECCION)
        escribir_json(seccion, combinados)
        print(f"{seccion}: {len(nuevos)} nuevas, {len(combinados)} en total")

    actualizar_stats(len(novedades))
    print(f"Catálogo actualizado con TMDB ({len(novedades)} novedades).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
