import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.wolftorrent import (
    CATALOGOS,
    _anio_encaja,
    _candidato_cinemeta,
    _descripcion,
    _limpiar_titulo,
    _meta,
    _normalizar,
    _poster_de,
    _puntuar,
    _similitud,
    _similitud_de_titulo,
    _similitud_sin_articulos,
    _tarjetas,
    obtener_fila,
)


HTML_TARJETA = """
<article class="wolf-card">
<a class="wolf-card-poster" href="/pelicula/sm2nrb" tabindex="-1" aria-hidden="true">
<img src="https://images.weserv.nl/?url=x" data-original="/caratulas/peliculas/abc/Perfectos.webp"
 width="120" height="165" alt="Perfectos mentirosos" loading="lazy" decoding="async">
</a>
<div class="wolf-card-content">
<h3 class="wolf-card-title"><a class="wolf-card-main" href="/pelicula/sm2nrb"
 aria-label="Ver ficha: Perfectos mentirosos">Perfectos mentirosos</a></h3>
<p class="wolf-card-meta"><span>2026</span><span>Drama</span><span>Romance</span></p>
<p class="wolf-card-summary">Bienvenidos a Tagus, donde el poder y los secretos mortales se esconden.</p>
<p class="wolf-card-date" data-wolf-age><span data-wolf-age-label>Anadido</span>
<time data-wolf-age-date datetime="2026-11-22T15:47:36Z">22/11/2026</time></p>
</div>
<ul class="wolf-card-files">
<li class="wolf-card-file">
<a class="wolf-card-format" href="/pelicula/sm2nrb"><strong>HDRip</strong></a>
<span class="wolf-card-size">1,25 GB</span>
</li>
<li class="wolf-card-file">
<a class="wolf-card-format" href="/pelicula/smy2g7"><strong>BluRay-1080p</strong></a>
<span class="wolf-card-size">5,36 GB</span>
</li>
</ul>
</article>
<article class="wolf-card">
<a class="wolf-card-poster" href="/serie/bzss3s" tabindex="-1" aria-hidden="true">
<img src="https://images.weserv.nl/?url=y" data-original="/caratulas/series/def/Yellowjackets.webp"
 width="120" height="165" alt="Yellowjackets" loading="lazy" decoding="async">
</a>
<div class="wolf-card-content">
<h3 class="wolf-card-title"><a class="wolf-card-main" href="/serie/bzss3s"
 aria-label="Ver ficha: Yellowjackets - 4a Temporada [1080p]">Yellowjackets - 4ª Temporada [1080p]</a></h3>
<p class="wolf-card-summary">Despues de un accidente de avion, lasmembers de un equipo sobreviven.</p>
<p class="wolf-card-date" data-wolf-age><span data-wolf-age-label>Anadido</span>
<time data-wolf-age-date datetime="2026-11-22T15:55:52Z">22/11/2026</time></p>
</div>
</article>
"""


def test_limpiar_titulo_quita_calidad_y_temporada():
    assert _limpiar_titulo("Perfectos mentirosos") == "Perfectos mentirosos"
    assert _limpiar_titulo("Yellowjackets - 4ª Temporada [1080p]") == "Yellowjackets"
    assert _limpiar_titulo("The Librarians - 2ª Temporada [720p]") == "The Librarians"
    assert _limpiar_titulo("Matrix 1080p") == "Matrix 1080p"


def test_normalizar_ignora_tildes_y_signos():
    assert _normalizar("El Marqués del SEPE") == "el marques del sepe"
    assert _normalizar("Génesis") == "genesis"


def test_similitud_detecta_titulos_equivalentes():
    assert _similitud("Perfectos mentirosos", "Perfectos mentirosos") == 1.0
    assert _similitud("Perfectos mentirosos", "Perfect Liars") < 0.3
    assert _similitud("", "algo") == 0.0


def test_tarjetas_leen_titulo_resumen_anio_y_formatos():
    tarjetas = _tarjetas(HTML_TARJETA)

    assert len(tarjetas) == 2

    pelicula = tarjetas[0]
    assert pelicula["slug"] == "pelicula"
    assert pelicula["codigo"] == "sm2nrb"
    assert pelicula["titulo"] == "Perfectos mentirosos"
    assert pelicula["anio"] == "2026"
    assert "Tagus" in pelicula["resumen"]
    assert pelicula["formatos"] == ["HDRip", "BluRay-1080p"]
    assert pelicula["url"] == "https://wolftorrent.com/pelicula/sm2nrb"
    assert pelicula["fecha"] == "2026-11-22T15:47:36Z"

    serie = tarjetas[1]
    assert serie["slug"] == "serie"
    assert serie["titulo"] == "Yellowjackets - 4ª Temporada [1080p]"
    # las series no traen año en la tarjeta
    assert serie["anio"] == ""
    assert serie["formatos"] == []


def test_puntuar_usa_el_resumen_para_desempatar():
    consulta = "Génesis"
    homonimia = _puntuar(consulta, "", "", "Genesis", "Genesis", "", "")
    buena = _puntuar(
        consulta,
        "Gènesi narra como el restaurante El Bulli se convierte en el mejor del mundo",
        "",
        "Génesis",
        "Gènesi",
        "El Bulli, de los hermanos Adria, es el mejor restaurante del mundo",
        "",
    )

    assert buena > homonimia


def test_poster_de_tmdb_gana_y_la_web_es_el_respaldo():
    from_tmdb = _poster_de({"poster": "/abc.jpg"}, {"caratula": "/caratulas/x.webp"})
    assert from_tmdb == "https://image.tmdb.org/t/p/w500/abc.jpg"

    de_cinemeta = _poster_de({"poster": "https://metahub/img"}, {"caratula": "/caratulas/x.webp"})
    assert de_cinemeta == "https://metahub/img"

    de_la_web = _poster_de({}, {"caratula": "/caratulas/peliculas/x.webp"})
    assert "images.weserv.nl" in de_la_web
    assert "output=jpg" in de_la_web

    assert _poster_de({}, {"caratula": ""}) == ""


def test_descripcion_une_resumen_y_formatos():
    tarjeta = {
        "resumen": "Bienvenidos a Tagus.",
        "anio": "2026",
        "formatos": ["HDRip", "BluRay-1080p"],
    }

    texto = _descripcion(tarjeta, {})

    assert "Bienvenidos a Tagus." in texto
    assert "Año 2026" in texto
    assert "HDRip" in texto


def test_meta_monta_la_ficha_para_stremio():
    tarjeta = {
        "titulo": "Perfectos mentirosos",
        "resumen": "Bienvenidos a Tagus.",
        "anio": "2026",
        "formatos": ["HDRip"],
        "caratula": "/caratulas/x.webp",
    }
    candidato = {
        "imdb_id": "tt18351090",
        "nombre": "Perfectos mentirosos",
        "anio": "2026",
        "poster": "/abc.jpg",
    }

    meta = _meta(tarjeta, candidato, "movie")

    assert meta["id"] == "tt18351090"
    assert meta["type"] == "movie"
    assert meta["name"] == "Perfectos mentirosos"
    assert meta["releaseInfo"] == "2026"
    assert meta["poster"].startswith("https://image.tmdb.org/")
    assert "Tagus" in meta["description"]


def test_similitud_ignora_los_articulos():
    # "Los altruistas" y "The Altruists" son el mismo titulo
    assert _similitud_sin_articulos("Los altruistas", "The Altruists") == 1.0
    # "del" y "of" tambien sobran
    assert _similitud_sin_articulos("El Marques del SEPE", "The Marques of SEPE") > 0.6
    # pero no da lo mismo cualquier cosa
    assert _similitud_sin_articulos("Los altruistas", "The Vampire Diaries") < 0.5


def test_similitud_de_titulo_acepta_las_traducciones():
    assert _similitud_de_titulo("Los altruistas", "The Altruists") == 1.0
    assert _similitud_de_titulo("Perfectos mentirosos", "Perfect Liars") < 0.5


def test_anio_encaja_respeta_el_ano_de_la_tarjeta():
    assert _anio_encaja("2026", "2026", "")
    assert not _anio_encaja("1995", "2026", "")
    # sin ano en la tarjeta usamos el de subida como pista
    assert _anio_encaja("2026", "", "2026")
    assert not _anio_encaja("1995", "", "2026")


def test_los_catalogos_declaran_tipo_y_ruta():
    for identificador, definicion in CATALOGOS.items():
        assert definicion["tipo"] in ("movie", "series"), identificador
        assert definicion["ruta"].startswith("/"), identificador
        assert definicion["slugs"], identificador
        assert definicion["ttl"] > 0, identificador


def test_fila_ignora_catalogos_desconocidos():
    assert obtener_fila("no-existe") == []


def test_si_la_web_bloquea_la_ip_usamos_el_proxy(monkeypatch):
    # Cloudflare puede bloquear la IP del servidor: en ese caso leemos la
    # misma pagina a traves del proxy y el parser sigue igual.
    from core import wolftorrent

    HTML = "<article class=\"wolf-card\">" \
           "<a class=\"wolf-card-poster\" href=\"/pelicula/sm2nrb\">" \
           "<img data-original=\"/caratulas/x.webp\">" \
           "<h3 class=\"wolf-card-title\"><a class=\"wolf-card-main\" href=\"/pelicula/sm2nrb\">" \
           "Perfectos mentirosos</a></h3>" \
           "<p class=\"wolf-card-meta\"><span>2026</span></p>" \
           "<p class=\"wolf-card-summary\">Bienvenidos a Tagus.</p>" \
           "<time data-wolf-age-date datetime=\"2026-11-22T15:47:36Z\">22/11/2026</time>" \
           "</article>"

    monkeypatch.setattr(
        wolftorrent,
        "_descargar_directo",
        lambda ruta: (_ for _ in ()).throw(RuntimeError("403 Forbidden")),
    )
    usadas = []

    def proxy(ruta):
        usadas.append(ruta)
        return HTML

    monkeypatch.setattr(wolftorrent, "_descargar_via_proxy", proxy)
    monkeypatch.setattr(wolftorrent, "limpiar_cache", lambda: None)
    monkeypatch.setattr(
        wolftorrent,
        "_resolucion",
        lambda titulo, resumen, anio, tipo, anio_pista="": {
            "imdb_id": "tt18351090",
            "nombre": "Perfectos mentirosos",
            "anio": "2026",
            "poster": "/abc.jpg",
        },
    )

    metas = wolftorrent.obtener_fila("wolftorrent-peliculas")

    assert len(metas) == 1
    assert metas[0]["id"] == "tt18351090"
    assert usadas, "deberiamos haber consultado el proxy"


def test_si_tambien_falla_el_proxy_avisa(monkeypatch):
    from core import wolftorrent

    monkeypatch.setattr(
        wolftorrent,
        "_descargar_directo",
        lambda ruta: (_ for _ in ()).throw(RuntimeError("403 Forbidden")),
    )
    monkeypatch.setattr(
        wolftorrent,
        "_descargar_via_proxy",
        lambda ruta: "<html>sin tarjetas</html>",
    )
    monkeypatch.setattr(wolftorrent, "limpiar_cache", lambda: None)

    try:
        wolftorrent._descargar("/peliculas")
    except RuntimeError as exc:
        assert "tarjetas" in str(exc)
    else:
        raise AssertionError("deberia lanzar un error si no hay tarjetas")


def test_cinemeta_acepta_titulo_traducido_si_la_busqueda_es_especifica(monkeypatch):
    # Sin TMDB, "Los altruistas" solo se parece a "The Altruists". Pero cuando
    # Cinemeta devuelve un unico resultado, su top-1 es el que buscamos.
    from core import wolftorrent

    monkeypatch.setattr(
        wolftorrent,
        "_buscar_cinemeta",
        lambda consulta, tipo: [
            {"id": "tt36786185", "name": "The Altruists", "releaseInfo": "2026-", "poster": ""}
        ],
    )

    candidato = wolftorrent._candidato_cinemeta("Los altruistas", "2026", "series")

    assert candidato is not None
    assert candidato["imdb_id"] == "tt36786185"


def test_cinemeta_descarta_cuando_la_busqueda_es_ambigua(monkeypatch):
    # Con muchos resultados no sabemos cual es: mejor no mostrar nada que
    # mostrar el titulo equivocado.
    from core import wolftorrent

    monkeypatch.setattr(
        wolftorrent,
        "_buscar_cinemeta",
        lambda consulta, tipo: [
            {"id": "tt0112159", "name": "Neon Genesis Evangelion", "releaseInfo": "1995", "poster": ""},
            {"id": "tt11737102", "name": "Genesis", "releaseInfo": "2021", "poster": ""},
            {"id": "tt28790069", "name": "Genesis", "releaseInfo": "2021", "poster": ""},
        ],
    )

    assert wolftorrent._candidato_cinemeta("Genesis", "", "series") is None
