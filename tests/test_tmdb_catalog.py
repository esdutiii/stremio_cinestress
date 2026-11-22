import json
import os
import sys

# Añadimos la raíz de stremio para importar los scripts
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts.merge_tmdb_catalog import clasificar, merge_lista, normalizar


def test_clasificar_novedades_por_genero_y_tipo():
    assert clasificar({"genre_ids": [16], "original_language": "ja"}, "series") == "anime"
    assert clasificar({"genre_ids": [16], "original_language": "en"}, "movie") == "dibujos"
    assert clasificar({"genre_ids": [99]}, "movie") == "documentales"
    assert clasificar({"genre_ids": [10402]}, "movie") == "musica"
    assert clasificar({"genre_ids": [18], "first_air_date": "1994-01-01"}, "series") == "retro"
    assert clasificar({"genre_ids": [18], "release_date": "2025-01-01"}, "movie") == "peliculas"
    assert clasificar({"genre_ids": [18], "first_air_date": "2025-01-01"}, "series") == "series"


def test_normalizar_item_de_tmdb():
    item = {
        "id": 603,
        "title": "Matrix",
        "overview": "Un hacker descubre la verdad.",
        "poster_path": "/poster.jpg",
        "backdrop_path": "/backdrop.jpg",
        "genre_ids": [28, 878],
        "release_date": "1999-03-31",
        "vote_average": 8.2,
    }

    data = normalizar(item, "movie", "Película", {28: "Acción", 878: "Ciencia ficción"})

    assert data["tmdb"] == 603
    assert data["title"] == "Matrix"
    assert data["poster"] == "https://image.tmdb.org/t/p/w500/poster.jpg"
    assert data["backdrop"] == "https://image.tmdb.org/t/p/original/backdrop.jpg"
    assert data["genres"] == ["Acción", "Ciencia ficción"]
    assert data["year"] == "1999"
    assert data["rating"] == "8.2"
    assert data["type"] == "movie"


def test_merge_lista_pone_lo_nuevo_arriba_y_no_duplica():
    existentes = [{
        "tmdb": 1,
        "type": "series",
        "title": "Serie antigua",
        "has_extra_sources": True,
        "extra_sources_count": 3,
    }]
    nuevos = [
        {"tmdb": 2, "type": "series", "title": "Serie nueva"},
        {"tmdb": 1, "type": "series", "title": "Duplicada"},
    ]

    combinados = merge_lista(existentes, nuevos, limite=10)

    assert [item["tmdb"] for item in combinados] == [2, 1]
    assert len(combinados) == 2
    assert combinados[1]["has_extra_sources"] is True
    assert combinados[1]["extra_sources_count"] == 3


def test_main_mezcla_tmdb_con_el_catalogo_existente(tmp_path, monkeypatch):
    import scripts.merge_tmdb_catalog as tmdb

    monkeypatch.setattr(tmdb, "DOCS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TMDB_API_KEY", "clave_de_prueba")

    (tmp_path / "novedades.json").write_text(
        json.dumps([{"tmdb": 1, "type": "series", "title": "Vieja"}]),
        encoding="utf-8",
    )
    (tmp_path / "series.json").write_text(
        json.dumps([{"tmdb": 1, "type": "series", "title": "Vieja"}]),
        encoding="utf-8",
    )
    (tmp_path / "stats.json").write_text(
        json.dumps({"movies": 10, "series": 5, "last_update": "ayer"}),
        encoding="utf-8",
    )

    pelicula = {
        "id": 100,
        "title": "Película nueva",
        "overview": "Sinopsis",
        "poster_path": "/p.jpg",
        "backdrop_path": "/b.jpg",
        "genre_ids": [18],
        "release_date": "2026-11-01",
        "vote_average": 7.5,
        "popularity": 100,
        "original_language": "es",
    }
    serie = {
        "id": 200,
        "name": "Serie nueva",
        "overview": "Sinopsis",
        "poster_path": "/s.jpg",
        "backdrop_path": "/sb.jpg",
        "genre_ids": [18],
        "first_air_date": "2026-11-01",
        "vote_average": 8.0,
        "popularity": 90,
        "original_language": "es",
    }

    def fake_tmdb_get(path, **params):
        if path in ("/genre/movie/list", "/genre/tv/list"):
            return {"genres": [{"id": 18, "name": "Drama"}]}
        if path == "/trending/movie/week":
            return {"results": [pelicula], "total_pages": 1}
        if path == "/trending/tv/week":
            return {"results": [serie], "total_pages": 1}
        return {"results": [], "total_pages": 1}

    monkeypatch.setattr(tmdb, "tmdb_get", fake_tmdb_get)

    assert tmdb.main() == 0

    novedades = json.loads((tmp_path / "novedades.json").read_text(encoding="utf-8"))
    series = json.loads((tmp_path / "series.json").read_text(encoding="utf-8"))
    peliculas = json.loads((tmp_path / "peliculas.json").read_text(encoding="utf-8"))
    stats = json.loads((tmp_path / "stats.json").read_text(encoding="utf-8"))

    assert [item["tmdb"] for item in novedades] == [100, 200, 1]
    assert [item["tmdb"] for item in series] == [200, 1]
    assert [item["tmdb"] for item in peliculas] == [100]
    assert stats["movies"] == 10
    assert stats["series"] == 5
    assert stats["last_update"] != "ayer"
    assert stats["tmdb_novedades"] == 2


def test_check_extra_sources_marca_disponibilidad(tmp_path, monkeypatch):
    import scripts.check_extra_sources as check

    monkeypatch.setattr(check, "DOCS_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(check, "PAUSA", 0)
    monkeypatch.setenv("ALLDEBRID_API_KEY", "clave_prueba")

    (tmp_path / "series.json").write_text(
        json.dumps([
            {"tmdb": 200, "type": "series", "title": "Con fuentes", "year": "2026"},
            {"tmdb": 300, "type": "series", "title": "Sin fuentes", "year": "2026"},
        ]),
        encoding="utf-8",
    )
    (tmp_path / "stats.json").write_text(json.dumps({"series": 2}), encoding="utf-8")

    def fake_get_extra_streams(**kwargs):
        if kwargs["tmdb_id"] == 200:
            return [{"source": "Peerflix", "url": "https://example.test"}]
        return []

    monkeypatch.setattr(check, "get_extra_streams", fake_get_extra_streams)

    assert check.main() == 0

    data = json.loads((tmp_path / "series.json").read_text(encoding="utf-8"))
    stats = json.loads((tmp_path / "stats.json").read_text(encoding="utf-8"))

    assert data[0]["has_extra_sources"] is True
    assert data[0]["extra_sources_count"] == 1
    assert data[0]["extra_sources"] == ["Peerflix"]
    assert data[1]["has_extra_sources"] is False
    assert data[1]["extra_sources_count"] == 0
    assert stats["extra_sources_checked"] == 2
    assert stats["extra_sources_available"] == 1


def test_repartir_objetivos_rota_por_secciones(monkeypatch):
    import scripts.check_extra_sources as check

    datos = {
        "novedades": [{"tmdb": 1}, {"tmdb": 2}, {"tmdb": 3}],
        "series": [{"tmdb": 4}, {"tmdb": 5}],
    }
    monkeypatch.setattr(check, "SECCIONES", ["novedades", "series"])
    monkeypatch.setattr(check, "MAX_POR_SECCION", 2)
    monkeypatch.setattr(check, "cargar_json", lambda nombre: datos.get(nombre, []))

    objetivos = check.repartir_objetivos(max_total=3)

    assert list(objetivos) == ["movie|1", "movie|4", "movie|2"]
    assert len(check.repartir_objetivos()) == 4


def test_check_extra_sources_no_llama_a_pelis_si_esta_bloqueada(tmp_path, monkeypatch):
    import scripts.check_extra_sources as check

    monkeypatch.setattr(check, "DOCS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ALLDEBRID_API_KEY", "clave_prueba")
    monkeypatch.setenv("PELIS_URL", "https://pelis-addon.com/UID_DE_PRUEBA_1234567890/manifest.json")
    monkeypatch.setattr(check, "esta_bloqueado_fuente", lambda huella: {"hasta": 9999999999})
    monkeypatch.setattr(
        check,
        "get_extra_streams",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("no debería consultar")),
    )

    assert check.main() == 0


def test_check_extra_sources_va_despacio_y_respeta_el_tope(tmp_path, monkeypatch):
    import scripts.check_extra_sources as check

    monkeypatch.setattr(check, "DOCS_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(check, "SECCIONES", ["series"])
    monkeypatch.setattr(check, "INTERVALO_PELIS", 0)
    monkeypatch.setattr(check, "MAX_TOTAL_PELIS", 2)
    monkeypatch.setattr(check, "esta_bloqueado_fuente", lambda huella: None)
    monkeypatch.setenv("ALLDEBRID_API_KEY", "clave_prueba")
    monkeypatch.setenv("PELIS_URL", "https://pelis-addon.com/UID_DE_PRUEBA_1234567890/manifest.json")

    (tmp_path / "series.json").write_text(
        json.dumps([
            {"tmdb": 1, "type": "series", "title": "Uno"},
            {"tmdb": 2, "type": "series", "title": "Dos"},
            {"tmdb": 3, "type": "series", "title": "Tres"},
        ]),
        encoding="utf-8",
    )

    llamadas = []
    monkeypatch.setattr(
        check,
        "get_extra_streams",
        lambda **kwargs: llamadas.append(kwargs["tmdb_id"]) or [],
    )

    assert check.main() == 0
    assert llamadas == [1, 2]


def test_guardar_lista_conserva_tmdb_y_fuentes_extra(tmp_path, monkeypatch):
    import scripts.generate_catalog as generate_catalog

    monkeypatch.setattr(generate_catalog, "DOCS_DATA_DIR", str(tmp_path))
    (tmp_path / "series.json").write_text(
        json.dumps([{
            "tmdb": 1,
            "type": "series",
            "title": "Antigua de TMDB",
            "has_extra_sources": True,
            "extra_sources_count": 4,
        }]),
        encoding="utf-8",
    )

    generate_catalog.guardar_lista(
        "series",
        [
            {"tmdb": 1, "type": "series", "title": "Nueva de Neon"},
            {"tmdb": 2, "type": "series", "title": "Otra de Neon"},
        ],
        limite=10,
    )

    data = json.loads((tmp_path / "series.json").read_text(encoding="utf-8"))
    assert [item["tmdb"] for item in data] == [1, 2]
    assert data[0]["title"] == "Nueva de Neon"
    assert data[0]["has_extra_sources"] is True
    assert data[0]["extra_sources_count"] == 4
