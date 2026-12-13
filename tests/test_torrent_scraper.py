import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.torrent_scraper import (
    AlmacenTorrents,
    ejecutar_scraping,
    es_postgres_url,
    normalizar_postgres_url,
    parsear_ficha_sinsitio,
    parsear_ficha_wolftorrent,
    parsear_listado_sinsitio,
    parsear_listado_wolftorrent,
)


def test_parsear_listado_sinsitio_extrae_tarjetas_y_paginacion():
    html = """
    <html><body>
      <div class="shortstory">
        <a class="short-images-link" href="https://www.sinsitio.site/estrenos/19619-haz-tu-pedido-aqu.html" title="Haz Tu Pedido Aquí">
          <img src="/uploads/posts/2025-03/thumbs/_you-tube.png"/>
        </a>
      </div>
      <div class="shortstory radius-3">
        <div class="short-images">
          <a class="short-images-link" href="https://www.sinsitio.site/estrenos/38254-la-odisea-2026-micro4k.html" title="La Odisea (2026) Micro4K">
            <img src="/uploads/posts/2026-11/medium/laodissea2026.jpg"/>
          </a>
        </div>
      </div>
      <div class="navigation">
        <a href="https://www.sinsitio.site/estrenos/page/2/">2</a>
        <a href="https://www.sinsitio.site/estrenos/page/14/">14</a>
      </div>
    </body></html>
    """

    items, max_pagina = parsear_listado_sinsitio(html, seccion="estrenos", tipo_defecto="pelicula")

    assert max_pagina == 14
    assert len(items) == 1
    assert items[0]["fuente"] == "sinsitio"
    assert items[0]["slug_id"] == "38254"
    assert items[0]["titulo"] == "La Odisea (2026) Micro4K"
    assert items[0]["anio"] == "2026"
    assert items[0]["tipo"] == "pelicula"
    assert items[0]["caratula"] == "https://www.sinsitio.site/uploads/posts/2026-11/medium/laodissea2026.jpg"


def test_parsear_ficha_sinsitio_extrae_campos_y_descargas():
    html = """
    <html><body>
      <h1>Jimpa BDrip XviD Castellano</h1>
      <div class="fstory-content margin-b40">
        <img src="/uploads/posts/2026-12/thumbs/jimpa.jpg"/>
        <p>Título original: Jimpa Año: 2025 Duración: 113 min. País: Australia
        Dirección: Sophie Hyde Reparto: Olivia Colman, John Lithgow
        Género: Drama Sinopsis: Hannah lleva a su hija a Ámsterdam para visitar a Jim.</p>
        <a href="https://www.sinsitio.site/index.php?do=download&amp;id=75787">🎬 Jimpa Bdrip Hd 1080p 2.59 GB</a>
        <a href="https://www.sinsitio.site/index.php?do=download&amp;id=75814">🎬 Jimpa Bdrip Xvid Castellano 1.32 GB</a>
      </div>
    </body></html>
    """

    ficha = parsear_ficha_sinsitio(html, "https://www.sinsitio.site/dvdrip-bdrip/38835-jimpa.html")

    assert ficha["titulo"] == "Jimpa BDrip XviD Castellano"
    assert ficha["titulo_original"] == "Jimpa"
    assert ficha["anio"] == "2025"
    assert ficha["duracion"] == "113 min."
    assert ficha["pais"] == "Australia"
    assert ficha["direccion"] == "Sophie Hyde"
    assert "Olivia Colman" in ficha["reparto"]
    assert ficha["genero"] == "Drama"
    assert "Ámsterdam" in ficha["sinopsis"]
    assert ficha["caratula"] == "https://www.sinsitio.site/uploads/posts/2026-12/thumbs/jimpa.jpg"
    assert len(ficha["descargas"]) == 2
    assert ficha["descargas"][0]["tipo_enlace"] == "torrent_download"
    assert ficha["descargas"][0]["calidad"] == "1080p"
    assert ficha["descargas"][1]["tamano"] == "1.32 GB"


def test_parsear_ficha_sinsitio_sin_dos_puntos():
    html = """
    <html><body>
      <h1>Hope BD-Rip hd 1080p</h1>
      <div class="fstory-content margin-b40">
        <p>Título original<br/>&nbsp;&nbsp;Hope<br/>Año<br/>&nbsp;&nbsp;2026<br/>
        Duración<br/>&nbsp;&nbsp;158 min.<br/>País<br/>&nbsp;&nbsp;Corea del Sur<br/>
        Género<br/>&nbsp;&nbsp;Acción. Thriller<br/>
        Sinopsis<br/>&nbsp;&nbsp;Un ser monstruoso devasta un pueblo.</p>
        <a href="https://www.sinsitio.site/index.php?do=download&amp;id=74617">🎬 Hope 1080p 3.12 GB</a>
      </div>
    </body></html>
    """

    ficha = parsear_ficha_sinsitio(html, "https://www.sinsitio.site/estrenos/38266-hope.html")

    assert ficha["titulo_original"] == "Hope"
    assert ficha["anio"] == "2026"
    assert ficha["duracion"] == "158 min."
    assert ficha["pais"] == "Corea del Sur"
    assert ficha["genero"] == "Acción. Thriller"
    assert ficha["sinopsis"] == "Un ser monstruoso devasta un pueblo."
    assert len(ficha["descargas"]) == 1


def test_parsear_listado_y_ficha_wolftorrent():
    html_lista = """
    <html><body>
      <article class="wolf-card">
        <a class="wolf-card-poster" href="/pelicula/sm2nrb">
          <img data-original="/caratulas/x.webp"/>
        </a>
        <h3 class="wolf-card-title">
          <a class="wolf-card-main" href="/pelicula/sm2nrb">Perfectos mentirosos</a>
        </h3>
        <p class="wolf-card-meta"><span>2026</span></p>
        <p class="wolf-card-summary">Bienvenidos a Tagus.</p>
        <time data-wolf-age-date datetime="2026-11-22T15:47:36Z">22/11/2026</time>
      </article>
      <a href="/peliculas?page=3">3</a>
    </body></html>
    """
    items, max_pag = parsear_listado_wolftorrent(html_lista, seccion="peliculas", tipo_defecto="pelicula")
    assert max_pag == 3
    assert len(items) == 1
    assert items[0]["fuente"] == "wolftorrent"
    assert items[0]["url"] == "https://wolftorrent.com/pelicula/sm2nrb"
    assert items[0]["caratula"] == "https://wolftorrent.com/caratulas/x.webp"
    assert items[0]["anio"] == "2026"
    assert items[0]["sinopsis"] == "Bienvenidos a Tagus."

    html_ficha = """
    <html>
      <head>
        <meta property="og:title" content="Perfectos mentirosos (2026)"/>
        <meta property="og:image" content="/caratulas/full.webp"/>
        <meta name="description" content="Resumen completo."/>
      </head>
      <body>
        <h1>Perfectos mentirosos (2026)</h1>
        <a href="/download/perfectos-1080p.torrent">Descargar Torrent 1080p 2.1 GB</a>
        <a href="magnet:?xt=urn:btih:ABCDEF123456">Magnet 720p</a>
      </body>
    </html>
    """
    ficha = parsear_ficha_wolftorrent(html_ficha, "https://wolftorrent.com/pelicula/sm2nrb")
    assert ficha["titulo"] == "Perfectos mentirosos (2026)"
    assert ficha["caratula"] == "https://wolftorrent.com/caratulas/full.webp"
    assert len(ficha["descargas"]) == 2
    assert ficha["descargas"][0]["tipo_enlace"] == "torrent_file"
    assert ficha["descargas"][0]["calidad"] == "1080p"
    assert ficha["descargas"][1]["tipo_enlace"] == "magnet"


def test_almacen_sqlite_upsert_evita_duplicados(tmp_path):
    db_file = str(tmp_path / "torrents.db")
    almacen = AlmacenTorrents(db_file)

    item = {
        "fuente": "sinsitio",
        "url": "https://www.sinsitio.site/estrenos/100-prueba.html",
        "slug_id": "100",
        "tipo": "pelicula",
        "categoria": "estrenos",
        "titulo": "Película de prueba",
        "anio": "2026",
    }
    descargas = [
        {
            "etiqueta": "Prueba 1080p 2 GB",
            "url": "https://www.sinsitio.site/index.php?do=download&id=1",
            "tipo_enlace": "torrent_download",
            "calidad": "1080p",
            "tamano": "2 GB",
        }
    ]

    id1 = almacen.guardar_item(item, descargas)
    id2 = almacen.guardar_item({**item, "sinopsis": "Sinopsis añadida"}, descargas)
    stats = almacen.obtener_estadisticas()
    almacen.close()

    assert id1 == id2
    assert stats["total_contenido"] == 1
    assert stats["total_descargas"] == 1
    assert stats["por_fuente"] == {"sinsitio": 1}


def test_ejecutar_scraping_tolera_fallo_de_una_fuente(tmp_path):
    class RespuestaFalsa:
        def __init__(self, text):
            self.text = text

        def raise_for_status(self):
            return None

    class SesionFalsa:
        def get(self, url, timeout=15):
            if "wolftorrent.com" in url:
                raise TimeoutError("timeout simulado")
            if url.endswith("/estrenos/"):
                return RespuestaFalsa(
                    '<div class="shortstory"><a class="short-images-link" '
                    'href="https://www.sinsitio.site/estrenos/200-demo.html" title="Demo 2026">'
                    '<img src="/uploads/posts/demo.jpg"/></a></div>'
                )
            return RespuestaFalsa(
                '<html><body><h1>Demo 2026</h1><div class="fstory-content">'
                '<p>Año: 2026 Sinopsis: Historia demo.</p>'
                '<a href="https://www.sinsitio.site/index.php?do=download&id=99">Demo 1080p 1.5 GB</a>'
                '</div></body></html>'
            )

    almacen = AlmacenTorrents(str(tmp_path / "mixto.db"))
    resumen = ejecutar_scraping(
        almacen=almacen,
        fuentes=["sinsitio", "wolftorrent"],
        secciones_sinsitio=["estrenos"],
        secciones_wolftorrent=["ultimos"],
        paginas=1,
        pausa=0,
        session=SesionFalsa(),
    )
    stats = almacen.obtener_estadisticas()
    almacen.close()

    assert resumen["por_fuente"]["sinsitio"] == 1
    assert resumen["por_fuente"]["wolftorrent"] == 0
    assert resumen["descargas_guardadas"] == 1
    assert len(resumen["errores"]) == 1
    assert stats["total_contenido"] == 1


def test_normalizacion_urls_neon():
    url_neon = "postgresql://user:pass@ep-demo.neon.tech/neondb?sslmode=require&channel_binding=require"
    assert es_postgres_url(url_neon) is True
    assert es_postgres_url("data/scraper_torrents.db") is False
    limpia = normalizar_postgres_url(url_neon)
    assert "channel_binding" not in limpia
    assert "sslmode=require" in limpia
