"""Script CLI para scrapear wolftorrent.com y sinsitio.site en SQLite o Neon."""

import argparse
import os
import sys

current_dir = os.path.dirname(os.path.abspath(__file__))
parent_dir = os.path.dirname(current_dir)
if parent_dir not in sys.path:
    sys.path.insert(0, parent_dir)

from core.torrent_scraper import (
    DEFAULT_DELAY,
    REQUEST_TIMEOUT,
    SINSITIO_SECCIONES,
    WOLFTORRENT_SECCIONES,
    AlmacenTorrents,
    ejecutar_scraping,
    migrar_sqlite_a_postgres,
)

DEFAULT_SQLITE_PATH = os.path.join(parent_dir, "data", "scraper_torrents.db")


def _cargar_env() -> None:
    env_file = os.path.join(parent_dir, ".env")
    if not os.path.isfile(env_file):
        return
    with open(env_file, "r", encoding="utf-8") as archivo:
        for linea in archivo:
            linea = linea.strip()
            if linea and not linea.startswith("#") and "=" in linea:
                clave, valor = linea.split("=", 1)
                os.environ.setdefault(clave.strip(), valor.strip().strip('"').strip("'"))


def _separar_lista(valor: str | None) -> list[str] | None:
    if not valor:
        return None
    elementos = [trozo.strip() for trozo in valor.split(",") if trozo.strip()]
    return elementos or None


def main() -> int:
    _cargar_env()

    parser = argparse.ArgumentParser(
        description="Scraper completo de sinsitio.site y wolftorrent.com con soporte SQLite y PostgreSQL (Neon)."
    )
    parser.add_argument(
        "--fuentes",
        default="sinsitio,wolftorrent",
        help="Fuentes a scrapear separadas por coma (sinsitio,wolftorrent).",
    )
    parser.add_argument(
        "--secciones-sinsitio",
        default="estrenos,series,bluray",
        help=f"Secciones de SinSitio ({', '.join(SINSITIO_SECCIONES)}).",
    )
    parser.add_argument(
        "--secciones-wolftorrent",
        default="ultimos,peliculas,series",
        help=f"Secciones de WolfTorrent ({', '.join(WOLFTORRENT_SECCIONES)}).",
    )
    parser.add_argument(
        "--paginas",
        type=int,
        default=1,
        help="Número máximo de páginas por sección (por defecto: 1).",
    )
    parser.add_argument(
        "--limite",
        type=int,
        default=None,
        help="Máximo de fichas por fuente (útil para pruebas rápidas).",
    )
    parser.add_argument(
        "--solo-listado",
        action="store_true",
        help="Guarda solo las tarjetas del listado sin entrar en cada ficha.",
    )
    parser.add_argument(
        "--pausa",
        type=float,
        default=DEFAULT_DELAY,
        help="Segundos de espera entre fichas (por defecto: 0.4).",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=REQUEST_TIMEOUT,
        help="Timeout HTTP en segundos por petición (por defecto: 15).",
    )
    parser.add_argument(
        "--db",
        default=os.environ.get("SCRAPER_DATABASE_URL") or DEFAULT_SQLITE_PATH,
        help="Ruta SQLite o URL PostgreSQL/Neon (por defecto: SCRAPER_DATABASE_URL o data/scraper_torrents.db).",
    )
    parser.add_argument(
        "--migrate-to",
        default="",
        help="Migra un SQLite local (--db) a una URL PostgreSQL/Neon independiente y termina.",
    )
    parser.add_argument(
        "--stats",
        action="store_true",
        help="Muestra únicamente las estadísticas actuales de la base de datos.",
    )

    args = parser.parse_args()

    if args.migrate_to:
        resultado = migrar_sqlite_a_postgres(args.db, args.migrate_to)
        print(
            f"Migración completada a Neon/PostgreSQL: "
            f"{resultado['items']} fichas y {resultado['descargas']} enlaces."
        )
        return 0

    almacen = AlmacenTorrents(args.db)
    try:
        if args.stats:
            stats = almacen.obtener_estadisticas()
            print(f"Base de datos: {args.db}")
            print(f"Total fichas: {stats['total_contenido']} | Total enlaces: {stats['total_descargas']}")
            print(f"Por fuente: {stats['por_fuente']}")
            return 0

        resumen = ejecutar_scraping(
            almacen=almacen,
            fuentes=_separar_lista(args.fuentes),
            secciones_sinsitio=_separar_lista(args.secciones_sinsitio),
            secciones_wolftorrent=_separar_lista(args.secciones_wolftorrent),
            paginas=args.paginas,
            limite_fichas=args.limite,
            solo_listado=args.solo_listado,
            pausa=args.pausa,
            timeout=args.timeout,
        )
        stats = almacen.obtener_estadisticas()
    finally:
        almacen.close()

    print(
        f"Scraping finalizado: {resumen['procesados']} fichas procesadas, "
        f"{resumen['descargas_guardadas']} enlaces recogidos."
    )
    print(f"Procesados por fuente: {resumen['por_fuente']}")
    print(f"Totales en BD ({args.db}): {stats}")
    if resumen["errores"]:
        print(f"Avisos/errores ({len(resumen['errores'])}):")
        for err in resumen["errores"]:
            print(f"  - {err}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
