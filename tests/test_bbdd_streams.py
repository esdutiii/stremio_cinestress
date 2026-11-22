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
