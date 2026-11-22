import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

# Añadimos la raíz de stremio para importar el motor de fuentes extra
current_dir = os.path.dirname(os.path.abspath(__file__))
parent_dir = os.path.dirname(current_dir)
if parent_dir not in sys.path:
    sys.path.insert(0, parent_dir)

from core.extra_sources import get_extra_streams, normalizar_pelis_url
from core.rate_limit import esta_bloqueado_fuente, huella_de

DOCS_DATA_DIR = os.path.join(parent_dir, "docs", "data")
SECCIONES = [
    "novedades",
    "peliculas",
    "series",
    "anime",
    "dibujos",
    "documentales",
    "musica",
    "retro",
]
MAX_POR_SECCION = int(os.environ.get("EXTRA_SOURCES_MAX_PER_SECTION", "30"))
MAX_WORKERS = int(os.environ.get("EXTRA_SOURCES_WORKERS", "3"))
PAUSA = float(os.environ.get("EXTRA_SOURCES_SLEEP", "0.2"))
# PeLis bloquea la configuración si se piden más de 60 títulos en 10 minutos.
# Vamos a 11 s por título (unas 5,5 peticiones/minuto) y con un tope por ejecución.
INTERVALO_PELIS = float(os.environ.get("EXTRA_SOURCES_PELIS_INTERVAL", "11"))
MAX_TOTAL_PELIS = int(os.environ.get("EXTRA_SOURCES_PELIS_MAX", "120"))
AHORA = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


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


def cargar_json(nombre):
    path = os.path.join(DOCS_DATA_DIR, f"{nombre}.json")
    if not os.path.isfile(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception as exc:
        print(f"[Check] No se pudo leer {nombre}.json: {type(exc).__name__}")
        return []


def guardar_json(nombre, datos):
    path = os.path.join(DOCS_DATA_DIR, f"{nombre}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=2)


def clave_de(item):
    return f"{item.get('type') or 'movie'}|{item.get('tmdb')}"


def comprobar(item, ad_key, sources, pelis_url):
    # Consultamos las fuentes extra para el título. En series comprobamos T1xE1.
    tipo = item.get("type") or "movie"
    try:
        hits = get_extra_streams(
            tmdb_id=int(item.get("tmdb")),
            item_type=tipo,
            request_id=None,
            title=item.get("title") or "",
            year=str(item.get("year") or "")[:4],
            season=1 if tipo == "series" else None,
            episode=1 if tipo == "series" else None,
            ad_key=ad_key,
            sources=sources,
            pelis_url=pelis_url,
        )
        return hits
    except Exception as exc:
        print(f"[Check] {clave_de(item)}: {type(exc).__name__}")
        return None


def repartir_objetivos(max_total=None):
    # Repartimos en round-robin por sección para que todas aporten títulos.
    colas = [
        [item for item in cargar_json(seccion)[:MAX_POR_SECCION] if item.get("tmdb")]
        for seccion in SECCIONES
    ]
    objetivos = {}
    while any(colas):
        for cola in colas:
            while cola:
                item = cola.pop(0)
                clave = clave_de(item)
                if clave in objetivos:
                    continue
                objetivos[clave] = item
                break
            if max_total and len(objetivos) >= max_total:
                return objetivos
    return objetivos


def guardar_resultado(resultados, clave, hits):
    # Guardamos el estado de un título; None significa que la consulta falló.
    if hits is None:
        return
    resultados[clave] = {
        "has_extra_sources": bool(hits),
        "extra_sources_count": len(hits),
        "extra_sources": sorted({h.get("source") for h in hits if h.get("source")}),
        "extra_sources_checked": True,
        "extra_sources_checked_at": AHORA,
    }


def main():
    cargar_env()

    ad_key = (os.environ.get("ALLDEBRID_API_KEY") or "").strip()
    if not ad_key:
        print("ALLDEBRID_API_KEY no configurada. Se mantiene el índice actual.")
        return 0

    pelis_url = normalizar_pelis_url(
        os.environ.get("PELIS_URL") or os.environ.get("PELIS_MANIFEST_URL") or ""
    )
    sources = ["torrentio", "peerflix"]
    if pelis_url:
        sources.append("pelis")
    elif os.environ.get("PELIS_URL") or os.environ.get("PELIS_MANIFEST_URL"):
        print("[Check] La URL de PeLis no es válida; se omite esa fuente.")

    if pelis_url and esta_bloqueado_fuente(huella_de(pelis_url)) is not None:
        print("[Check] La configuración de PeLis está bloqueada; se mantiene el índice anterior.")
        return 0

    objetivo_max = MAX_TOTAL_PELIS if pelis_url else None
    objetivos = repartir_objetivos(objetivo_max)

    if not objetivos:
        print("No hay títulos que comprobar.")
        return 0

    resultados = {}
    completados = 0

    if pelis_url:
        # Con PeLis vamos despacio y en serie: su cupo es de 60 títulos cada 10 minutos.
        ritmo = 60 / INTERVALO_PELIS if INTERVALO_PELIS > 0 else 0
        print(
            f"Comprobando {len(objetivos)} títulos en {', '.join(sources)} "
            f"a {ritmo:.1f}/min (tope {MAX_TOTAL_PELIS} por ejecución)..."
        )
        for completados, (clave, item) in enumerate(objetivos.items(), 1):
            inicio = time.monotonic()
            guardar_resultado(resultados, clave, comprobar(item, ad_key, sources, pelis_url))

            if completados % 10 == 0 or completados == len(objetivos):
                print(f"  {completados}/{len(objetivos)} títulos comprobados")

            if esta_bloqueado_fuente(huella_de(pelis_url)) is not None:
                print("[Check] PeLis ha bloqueado la configuración; se corta aquí para no empeorarlo.")
                break

            espera = INTERVALO_PELIS - (time.monotonic() - inicio)
            if espera > 0:
                time.sleep(espera)
    else:
        print(f"Comprobando {len(objetivos)} títulos en {', '.join(sources)}...")
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
            futuros = {
                pool.submit(comprobar, item, ad_key, sources, pelis_url): clave
                for clave, item in objetivos.items()
            }
            for futuro in as_completed(futuros):
                clave = futuros[futuro]
                hits = futuro.result()
                completados += 1
                guardar_resultado(resultados, clave, hits)

                if completados % 10 == 0 or completados == len(futuros):
                    print(f"  {completados}/{len(futuros)} títulos comprobados")

                if PAUSA:
                    time.sleep(PAUSA)

    # Aplicamos el resultado a todas las secciones, incluidas las copias duplicadas
    for seccion in SECCIONES:
        datos = cargar_json(seccion)
        cambiado = False
        for item in datos:
            clave = clave_de(item)
            if clave in resultados:
                item.update(resultados[clave])
                cambiado = True
        if cambiado:
            guardar_json(seccion, datos)

    disponibles = sum(1 for r in resultados.values() if r["has_extra_sources"])
    stats_path = os.path.join(DOCS_DATA_DIR, "stats.json")
    stats = {}
    if os.path.isfile(stats_path):
        try:
            with open(stats_path, "r", encoding="utf-8") as f:
                stats = json.load(f)
        except Exception:
            stats = {}
    stats["extra_sources_checked"] = len(resultados)
    stats["extra_sources_available"] = disponibles
    stats["extra_sources_last_check"] = AHORA
    with open(stats_path, "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=2)

    print(
        f"Comprobación terminada: {disponibles} de {len(resultados)} títulos "
        f"con fuentes extra disponibles."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
