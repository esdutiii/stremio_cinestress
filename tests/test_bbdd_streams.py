import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import bbdd_streams


def test_solo_acepta_1fichier_oficial():
    assert bbdd_streams.es_enlace_1fichier("https://1fichier.com/?abc")
    assert bbdd_streams.es_enlace_1fichier("https://www.1fichier.com/?abc")

    assert not bbdd_streams.es_enlace_1fichier("http://1fichier.com/?abc")
    assert not bbdd_streams.es_enlace_1fichier("https://evil.test/1fichier.com")
    assert not bbdd_streams.es_enlace_1fichier("https://1fichier.com.evil.test/?abc")


def test_descarta_4k_y_muertos_y_prioriza_1080p(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://usuario:clave@localhost/pruebas")
    monkeypatch.setattr(
        bbdd_streams,
        "get_movie_links",
        lambda tmdb: [
            {"link": "cuatro_k", "calidad": "4K", "audio": "esp", "info": ""},
            {"link": "full_hd", "calidad": "1080p", "audio": "esp", "info": "2 GB"},
            {"link": "setecientos", "calidad": "720p", "audio": "esp", "info": ""},
            {"link": "muerto", "calidad": "1080p", "audio": "esp", "info": ""},
        ],
    )
    urls = {
        "cuatro_k": "https://1fichier.com/?4k",
        "full_hd": "https://1fichier.com/?1080",
        "setecientos": "https://1fichier.com/?720",
        "muerto": "https://1fichier.com/?dead",
    }
    monkeypatch.setattr(bbdd_streams, "decrypt_link", lambda link: urls[link])
    monkeypatch.setattr(
        bbdd_streams,
        "_estados_keepalive",
        lambda urls: {"https://1fichier.com/?dead": "muerto"},
    )

    salida = bbdd_streams.get_bbdd_streams(tmdb_id=603, item_type="movie")

    assert [item["url"] for item in salida] == [
        "https://1fichier.com/?1080",
        "https://1fichier.com/?720",
    ]


def test_sin_database_url_no_consulta_la_bbdd(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)

    assert bbdd_streams.get_bbdd_streams(tmdb_id=603, item_type="movie") == []


def test_bbdd_4k_solo_si_se_pide(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://usuario:clave@localhost/pruebas")
    monkeypatch.setattr(
        bbdd_streams,
        "get_movie_links",
        lambda tmdb: [
            {"link": "cuatro_k", "calidad": "4K", "audio": "Castellano", "info": ""},
            {"link": "full_hd", "calidad": "1080p", "audio": "Castellano", "info": ""},
            {"link": "setecientos", "calidad": "720p", "audio": "Castellano", "info": ""},
        ],
    )
    urls = {
        "cuatro_k": "https://1fichier.com/?4k",
        "full_hd": "https://1fichier.com/?1080",
        "setecientos": "https://1fichier.com/?720",
    }
    monkeypatch.setattr(bbdd_streams, "decrypt_link", lambda link: urls[link])
    monkeypatch.setattr(bbdd_streams, "_estados_keepalive", lambda urls: {})

    sin_4k = bbdd_streams.get_bbdd_streams(
        tmdb_id=603, item_type="movie", calidades=[1080, 720]
    )
    con_4k = bbdd_streams.get_bbdd_streams(
        tmdb_id=603, item_type="movie", calidades=[2160, 1080]
    )

    assert "https://1fichier.com/?4k" not in [item["url"] for item in sin_4k]
    assert con_4k[0]["url"] == "https://1fichier.com/?4k"


def test_bbdd_respeta_el_filtro_de_calidades(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://usuario:clave@localhost/pruebas")
    monkeypatch.setattr(
        bbdd_streams,
        "get_movie_links",
        lambda tmdb: [
            {"link": "full_hd", "calidad": "1080p", "audio": "Castellano", "info": ""},
            {"link": "setecientos", "calidad": "720p", "audio": "Castellano", "info": ""},
            {"link": "sd", "calidad": "480p", "audio": "Castellano", "info": ""},
        ],
    )
    urls = {
        "full_hd": "https://1fichier.com/?1080",
        "setecientos": "https://1fichier.com/?720",
        "sd": "https://1fichier.com/?480",
    }
    monkeypatch.setattr(bbdd_streams, "decrypt_link", lambda link: urls[link])
    monkeypatch.setattr(bbdd_streams, "_estados_keepalive", lambda urls: {})

    solo_hd = bbdd_streams.get_bbdd_streams(
        tmdb_id=603, item_type="movie", calidades=[1080]
    )

    assert [item["url"] for item in solo_hd] == ["https://1fichier.com/?1080"]


def test_bbdd_links_oculta_muertos_y_pone_los_verificados_primero(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://usuario:clave@localhost/pruebas")
    monkeypatch.setattr(
        bbdd_streams,
        "get_movie_links",
        lambda tmdb: [
            {"link": "setecientos", "calidad": "720p", "audio": "esp", "info": ""},
            {"link": "full_hd", "calidad": "1080p", "audio": "esp", "info": ""},
            {"link": "cuatro_k", "calidad": "4K", "audio": "esp", "info": ""},
            {"link": "muerto", "calidad": "1080p", "audio": "esp", "info": ""},
        ],
    )
    urls = {
        "setecientos": "https://1fichier.com/?720",
        "full_hd": "https://1fichier.com/?1080",
        "cuatro_k": "https://1fichier.com/?4k",
        "muerto": "https://1fichier.com/?dead",
    }
    monkeypatch.setattr(bbdd_streams, "decrypt_link", lambda link: urls[link])
    monkeypatch.setattr(
        bbdd_streams,
        "_estados_keepalive",
        lambda urls: {
            "https://1fichier.com/?720": "ok",
            "https://1fichier.com/?1080": "pendiente",
            "https://1fichier.com/?dead": "muerto",
        },
    )

    salida = bbdd_streams.get_bbdd_links(tmdb_id=603, item_type="movie")

    assert [item["url"] for item in salida] == [
        "https://1fichier.com/?720",
        "https://1fichier.com/?1080",
        "https://1fichier.com/?4k",
    ]


def test_disponibilidad_de_serie_agrega_estados_por_episodio(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://usuario:clave@localhost/pruebas")
    monkeypatch.setattr(
        bbdd_streams,
        "get_all_series_links",
        lambda tmdb: [
            {"link": "a", "temporada": 1, "episodio": 1},
            {"link": "b", "temporada": 1, "episodio": 1},
            {"link": "c", "temporada": 1, "episodio": 2},
        ],
    )
    urls = {
        "a": "https://1fichier.com/?a",
        "b": "https://1fichier.com/?b",
        "c": "https://1fichier.com/?c",
    }
    monkeypatch.setattr(bbdd_streams, "decrypt_link", lambda link: urls[link])
    monkeypatch.setattr(
        bbdd_streams,
        "_estados_keepalive",
        lambda urls: {
            "https://1fichier.com/?a": "ok",
            "https://1fichier.com/?b": "pendiente",
        },
    )
    bbdd_streams._AVAILABILITY_CACHE.clear()

    data = bbdd_streams.get_series_availability(1399)

    assert data["1"]["1"] == {
        "ok": 1,
        "procesando": 0,
        "pendiente": 1,
        "muerto": 0,
        "desconocido": 0,
        "total": 2,
    }
    assert data["1"]["2"]["desconocido"] == 1
