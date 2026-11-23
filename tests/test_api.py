import os
import sys
import json

# Añadimos la ruta de stremio
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api.index import app
from core.crypto import encrypt_playback_token, decrypt_playback_token


def _config_token(extras=None, calidades=None) -> str:
    config = {"provider": "alldebrid", "ad_key": "clave_prueba"}
    if extras is not None:
        config["extras"] = extras
    if calidades is not None:
        config["calidades"] = calidades
    return encrypt_playback_token(json.dumps(config))


def test_el_manifiesto_no_se_cachea():
    # Stremio guarda el manifiesto que descarga del addon: si no cambia, sigue
    # mostrando las filas de antes. Por eso le decimos que no lo guarde.
    res = app.test_client().get("/manifest.json")

    cache = res.headers.get("Cache-Control", "")
    assert "no-store" in cache
    assert "no-cache" in cache


def test_las_filas_se_pueden_cachear_un_rato():
    res = app.test_client().get("/catalog/movie/wolftorrent-peliculas.json")

    assert "max-age=60" in res.headers.get("Cache-Control", "")


def test_manifest_expone_streams_y_las_filas_de_wolftorrent():
    client = app.test_client()
    res = client.get("/manifest.json")

    assert res.status_code == 200
    manifest = res.get_json()
    assert [recurso["name"] for recurso in manifest["resources"]] == ["stream", "catalog"]
    assert manifest["idPrefixes"] == ["tt"]
    assert manifest["version"] == "1.8.0"

    # Las filas del catálogo de wolftorrent, con su tipo y su identificador.
    catalogs = manifest["catalogs"]
    assert catalogs, "el manifiesto debe anunciar las filas de wolftorrent"
    for catalogo in catalogs:
        assert catalogo["type"] in ("movie", "series")
        assert catalogo["id"].startswith("wolftorrent-")
        assert catalogo["name"]

    assert any(c["id"] == "wolftorrent-estrenos-peliculas" for c in catalogs)
    assert any(c["id"] == "wolftorrent-estrenos-series" for c in catalogs)
    assert any(c["id"] == "wolftorrent-peliculas" for c in catalogs)


def test_el_addon_no_expone_metadatos_ni_playback():
    client = app.test_client()

    # El catálogo y los metadatos los sigue aportando Cinemeta.
    assert client.get("/meta/movie/tmdb:335977.json").status_code == 404
    assert client.get("/playback/token_ficticio").status_code == 404


def test_media_options_sin_bbdd_devuelve_503(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)

    res = app.test_client().get("/api/media-options?tmdb=603&type=movie")

    assert res.status_code == 503
    assert "BBDD" in res.get_json()["error"]


def test_media_options_valida_el_tmdb(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://usuario:clave@localhost/pruebas")

    res = app.test_client().get("/api/media-options?tmdb=no-es-un-numero")

    assert res.status_code == 400


def test_media_options_lista_calidades_de_la_bbdd(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://usuario:clave@localhost/pruebas")
    monkeypatch.setattr(
        "api.index.get_bbdd_links",
        lambda **kwargs: [
            {
                "url": "https://1fichier.com/?abc",
                "calidad": "1080p",
                "audio": "Castellano",
                "info": "2.1 GB",
                "estado": "ok",
                "index": 2,
            }
        ],
    )

    data = app.test_client().get("/api/media-options?tmdb=603&type=movie").get_json()

    assert data["type"] == "movie"
    assert data["options"][0]["calidad"] == "1080p"
    assert data["options"][0]["audio"] == "Castellano"
    assert data["options"][0]["verificado"] is True
    assert data["options"][0]["index"] == 2
    assert data["options"][0]["token"]
    assert "1fichier.com" not in json.dumps(data)


def test_media_options_lista_temporadas_de_la_bbdd(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://usuario:clave@localhost/pruebas")
    monkeypatch.setattr("api.index.get_series_structure", lambda tmdb: {1: [1, 2], 2: [1]})
    monkeypatch.setattr(
        "api.index.get_series_availability",
        lambda tmdb: {"1": {"1": {"ok": 1, "muerto": 0, "pendiente": 0, "desconocido": 0, "total": 1}}},
    )

    data = app.test_client().get("/api/media-options?tmdb=1399&type=series").get_json()

    assert data["type"] == "series"
    assert data["structure"] == {"1": [1, 2], "2": [1]}
    assert data["availability"]["1"]["1"]["ok"] == 1


def test_descarga_sin_clave_devuelve_401(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://usuario:clave@localhost/pruebas")

    res = app.test_client().post("/api/download", data={"tmdb": 603, "type": "movie"})

    assert res.status_code == 401


def test_descarga_valida_el_tmdb(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://usuario:clave@localhost/pruebas")

    res = app.test_client().post(
        "/api/download",
        data={"tmdb": "no-es-un-numero", "type": "movie", "ad_key": "clave_prueba"},
    )

    assert res.status_code == 400


def test_descarga_con_token_resuelve_el_enlace(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://usuario:clave@localhost/pruebas")
    monkeypatch.setattr(
        "api.index.resolve_stream_url",
        lambda url, provider, credentials: {
            "success": True,
            "stream_url": "https://n3zy9n.debrid.it/dl/abc",
        },
    )
    token = encrypt_playback_token(json.dumps({"u": "https://1fichier.com/?abc", "t": "bbdd"}))

    res = app.test_client().post(
        "/api/download",
        data={"ad_key": "clave_prueba", "token": token},
    )

    assert res.status_code == 303
    assert res.headers["Location"].startswith("https://n3zy9n.debrid.it/")


def test_descarga_con_token_rechaza_hosts_no_permitidos(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://usuario:clave@localhost/pruebas")
    token = encrypt_playback_token(json.dumps({"u": "https://evil.test/archivo", "t": "bbdd"}))

    res = app.test_client().post(
        "/api/download",
        data={"ad_key": "clave_prueba", "token": token},
    )

    assert res.status_code == 400


def test_descarga_de_serie_prioriza_los_enlaces_verificados(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://usuario:clave@localhost/pruebas")
    monkeypatch.setattr(
        "api.index.get_bbdd_links",
        lambda **kwargs: [
            {"url": "https://1fichier.com/?ok", "rank": 1, "estado": "ok", "index": 0},
            {"url": "https://1fichier.com/?720", "rank": 3, "estado": None, "index": 1},
        ],
    )
    llamadas = []

    def fake_resolve(url, provider, credentials):
        llamadas.append(url)
        return {"success": True, "stream_url": "https://n3zy9n.debrid.it/dl/serie"}

    monkeypatch.setattr("api.index.resolve_stream_url", fake_resolve)

    res = app.test_client().post(
        "/api/download",
        data={
            "tmdb": 1399,
            "type": "series",
            "season": 1,
            "episode": 1,
            "ad_key": "clave_prueba",
        },
    )

    assert res.status_code == 303
    assert llamadas == ["https://1fichier.com/?ok"]


def test_error_no_server_de_alldebrid_se_explica():
    from api.index import mensaje_error_alldebrid

    msg = mensaje_error_alldebrid({
        "code": "NO_SERVER",
        "error": "Server not allowed (57.128.236.224). If you use a vpn, please allow it here",
    })

    assert "57.128.236.224" in msg
    assert "1fichier" in msg
    assert "Fuentes extra" in msg


def test_extra_options_sin_clave_devuelve_401():
    res = app.test_client().post("/api/extra-options", json={"tmdb": 603, "type": "movie"})

    assert res.status_code == 401


def test_extra_options_valida_el_tmdb():
    res = app.test_client().post(
        "/api/extra-options",
        json={"tmdb": "no-es-un-numero", "type": "movie", "ad_key": "clave_prueba"},
    )

    assert res.status_code == 400


def test_extra_options_devuelve_tokens_sin_exponer_la_url(monkeypatch):
    url = "https://torrentio.strem.fun/resolve/alldebrid/token"
    monkeypatch.setattr(
        "api.index.get_extra_streams",
        lambda **kwargs: [
            {
                "source": "Torrentio",
                "quality": 1080,
                "title": "Matrix 1080p",
                "size": 2 * 1024 ** 3,
                "seeders": 20,
                "url": url,
            }
        ],
    )

    data = app.test_client().post(
        "/api/extra-options",
        json={"tmdb": 603, "type": "movie", "ad_key": "clave_prueba", "title": "Matrix", "year": "1999"},
    ).get_json()

    assert data["type"] == "movie"
    assert len(data["options"]) == 1
    assert data["options"][0]["quality"] == 1080
    assert data["options"][0]["token"]
    assert url not in json.dumps(data)

    # El token se resuelve en /ext sin enseñar la URL de la fuente.
    res = app.test_client().get(f"/ext/{data['options'][0]['token']}")
    assert res.status_code == 302
    assert res.headers["Location"] == url


def test_pagina_de_configuracion():
    res = app.test_client().get("/")

    assert res.status_code == 200
    texto = res.get_data(as_text=True)
    assert "CineStress" in texto
    assert "Torrentio" in texto
    assert "Peerflix" in texto


def test_token_guarda_las_fuentes_elegidas():
    client = app.test_client()
    res = client.post(
        "/api/encrypt-config",
        json={"ad_key": "clave_prueba", "extras": {"torrentio": True, "peerflix": False}},
    )

    assert res.status_code == 200
    token = res.get_json()["token"]
    config = json.loads(decrypt_playback_token(token))
    assert config["extras"] == {"bbdd": True, "torrentio": True, "peerflix": False}


def test_token_guarda_las_calidades_elegidas():
    client = app.test_client()
    res = client.post(
        "/api/encrypt-config",
        json={
            "ad_key": "clave_prueba",
            "calidades": [2160, 1080, 999],
            "extras": {"torrentio": True},
        },
    )

    assert res.status_code == 200
    config = json.loads(decrypt_playback_token(res.get_json()["token"]))
    assert config["calidades"] == [1080, 2160]


def test_token_sin_calidades_cae_en_el_valor_por_defecto():
    client = app.test_client()
    res = client.post("/api/encrypt-config", json={"ad_key": "clave_prueba"})

    config = json.loads(decrypt_playback_token(res.get_json()["token"]))
    assert config["calidades"] == [480, 720, 1080]


def test_manifest_anuncia_las_calidades_elegidas():
    token = _config_token(
        extras={"torrentio": True, "peerflix": False, "bbdd": False},
        calidades=[2160, 1080],
    )

    manifest = app.test_client().get(f"/{token}/manifest.json").get_json()

    assert "4K/1080p" in manifest["description"]
    assert "castellano" in manifest["description"]


def test_stream_sin_fuentes_activas_no_consulta_nada():
    client = app.test_client()
    token = _config_token(extras={"torrentio": False, "peerflix": False, "bbdd": False})

    pelicula = client.get(f"/{token}/stream/movie/tt0133093.json").get_json()
    serie = client.get(f"/{token}/stream/series/tt0903747:1:1.json").get_json()

    assert pelicula["streams"] == []
    assert serie["streams"] == []


def test_stream_bloquea_al_superar_el_limite(monkeypatch):
    from core import rate_limit

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("RATE_LIMIT_ITEMS", "1")
    monkeypatch.setattr("api.index.get_extra_streams", lambda **kwargs: [])
    rate_limit.reiniciar_para_pruebas()

    token = _config_token(extras={"torrentio": True, "peerflix": False, "bbdd": False})
    client = app.test_client()

    primera = client.get(f"/{token}/stream/movie/tt0133093.json").get_json()
    segunda = client.get(f"/{token}/stream/movie/tt0133094.json").get_json()

    assert primera["streams"] == []
    assert segunda["streams"][0]["name"] == "CineStress [Límite]"
    assert "demasiados títulos" in segunda["streams"][0]["title"]

    rate_limit.reiniciar_para_pruebas()


def test_los_reintentos_del_mismo_titulo_no_gastan_cupo(monkeypatch):
    from core import rate_limit

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("RATE_LIMIT_ITEMS", "1")
    monkeypatch.setattr("api.index.get_extra_streams", lambda **kwargs: [])
    rate_limit.reiniciar_para_pruebas()

    token = _config_token(extras={"torrentio": True, "peerflix": False, "bbdd": False})
    client = app.test_client()

    client.get(f"/{token}/stream/movie/tt0133093.json")
    repetida = client.get(f"/{token}/stream/movie/tt0133093.json").get_json()

    assert repetida["streams"] == []

    rate_limit.reiniciar_para_pruebas()


def test_stream_incluye_bbdd_y_fuentes_extra(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://usuario:clave@localhost/pruebas")
    monkeypatch.setattr("api.index.get_tmdb_id", lambda identifier, item_type="movie": 603)
    monkeypatch.setattr(
        "api.index.get_bbdd_streams",
        lambda **kwargs: [
            {
                "url": "https://1fichier.com/?bbdd",
                "calidad": "1080p",
                "audio": "Castellano",
                "info": "2 GB",
                "estado": "ok",
            }
        ],
    )
    monkeypatch.setattr(
        "api.index.get_extra_streams",
        lambda **kwargs: [
            {
                "source": "Torrentio",
                "quality": 1080,
                "title": "Matrix 1080p",
                "size": 0,
                "seeders": 10,
                "url": "https://torrentio.strem.fun/resolve/alldebrid/token",
            }
        ],
    )

    token = _config_token(extras={"bbdd": True, "torrentio": True, "peerflix": False})
    data = app.test_client().get(f"/{token}/stream/movie/tt0133093.json").get_json()

    assert len(data["streams"]) == 2
    assert data["streams"][0]["name"].startswith("📚 BBDD")
    assert "/dl/" in data["streams"][0]["url"]
    assert "1fichier.com" not in json.dumps(data)


def test_dl_resuelve_un_enlace_de_la_bbdd(monkeypatch):
    monkeypatch.setattr(
        "api.index.resolve_stream_url",
        lambda url, provider, credentials: {
            "success": True,
            "stream_url": "https://n3zy9n.debrid.it/dl/abc",
        },
    )
    token = encrypt_playback_token(json.dumps({"u": "https://1fichier.com/?abc", "t": "bbdd"}))

    res = app.test_client().get(f"/{_config_token()}/dl/{token}")

    assert res.status_code == 302
    assert res.headers["Location"].startswith("https://n3zy9n.debrid.it/")


def test_dl_rechaza_enlaces_que_no_son_1fichier():
    token = encrypt_playback_token(json.dumps({"u": "https://evil.test/archivo", "t": "bbdd"}))

    res = app.test_client().get(f"/dl/{token}")

    assert res.status_code == 403


def test_token_guarda_el_interruptor_de_bbdd():
    res = app.test_client().post(
        "/api/encrypt-config",
        json={"ad_key": "clave_prueba", "extras": {"bbdd": False}},
    )

    config = json.loads(decrypt_playback_token(res.get_json()["token"]))
    assert config["extras"]["bbdd"] is False


def test_sin_clave_pide_configuracion(monkeypatch):
    monkeypatch.delenv("ALLDEBRID_API_KEY", raising=False)
    client = app.test_client()

    manifest = client.get("/manifest.json").get_json()
    assert manifest["behaviorHints"]["configurationRequired"] is True

    res = client.get("/stream/movie/tt0133093.json")
    streams = res.get_json()["streams"]
    assert len(streams) == 1
    assert "Configuración Requerida" in streams[0]["name"]


def test_ext_solo_redirige_a_hosts_permitidos():
    client = app.test_client()

    bueno = encrypt_playback_token(json.dumps({"u": "https://torrentio.strem.fun/resolve/alldebrid/token"}))
    res = client.get(f"/ext/{bueno}")
    assert res.status_code == 302
    assert res.headers["Location"].startswith("https://torrentio.strem.fun/")

    pelis = encrypt_playback_token(json.dumps({"u": "https://pelis-addon.com/UID/play/token"}))
    res_pelis = client.get(f"/ext/{pelis}")
    assert res_pelis.status_code == 302
    assert res_pelis.headers["Location"].startswith("https://pelis-addon.com/")

    malo = encrypt_playback_token(json.dumps({"u": "https://ejemplo-malicioso.test/video"}))
    assert client.get(f"/ext/{malo}").status_code == 403
    assert client.get("/ext/token_invalido").status_code == 403


def test_token_guarda_la_url_privada_de_pelis():
    client = app.test_client()
    url = "https://pelis-addon.com/UID_DE_PRUEBA_1234567890/manifest.json"

    res = client.post(
        "/api/encrypt-config",
        json={"ad_key": "clave_prueba", "extras": {"pelis": True}, "pelis_url": url},
    )

    assert res.status_code == 200
    config = json.loads(decrypt_playback_token(res.get_json()["token"]))
    assert config["pelis_url"] == "https://pelis-addon.com/UID_DE_PRUEBA_1234567890"
    assert config["extras"]["pelis"] is True


def test_url_de_pelis_invalida_se_rechaza():
    res = app.test_client().post(
        "/api/encrypt-config",
        json={"ad_key": "clave_prueba", "extras": {"pelis": True}, "pelis_url": "https://evil.test/uid/manifest.json"},
    )

    assert res.status_code == 400
    assert "PeLis" in res.get_json()["error"]


def test_keepalive_lease_sin_token():
    res = app.test_client().post("/api/keepalive/lease", json={"count": 5})

    assert res.status_code == 401


def test_keepalive_report_sin_token():
    res = app.test_client().post("/api/keepalive/report", json={"lease_id": "x", "worker": "w"})

    assert res.status_code == 401


def test_keepalive_stats_sin_token():
    res = app.test_client().get("/api/keepalive/stats")

    assert res.status_code == 401


def test_keepalive_token_requiere_admin():
    res = app.test_client().post("/api/keepalive/token", json={"nombre": "prueba"})

    assert res.status_code == 403


def test_health():
    res = app.test_client().get("/health")

    assert res.status_code == 200
    data = res.get_json()
    assert data["status"] == "ok"
    assert "bbdd" in data
    assert "keepalive_db" in data


def _falsas_metas(cantidad=2):
    return [
        {
            "id": f"tt1000000{i}",
            "type": "movie",
            "name": f"Pelicula {i}",
            "poster": "https://image.tmdb.org/t/p/w500/x.jpg",
            "description": "Sinopsis",
            "releaseInfo": "2026",
        }
        for i in range(cantidad)
    ]


def test_catalogo_devuelve_las_filas_de_wolftorrent(monkeypatch):
    monkeypatch.setattr("api.index.obtener_fila", lambda catalogo_id, skip=0, busqueda="": _falsas_metas())

    res = app.test_client().get("/catalog/movie/wolftorrent-peliculas.json")

    assert res.status_code == 200
    metas = res.get_json()["metas"]
    assert len(metas) == 2
    assert metas[0]["id"] == "tt10000000"
    assert metas[0]["type"] == "movie"


def test_catalogo_sirve_la_ruta_con_config(monkeypatch):
    monkeypatch.setattr("api.index.obtener_fila", lambda catalogo_id, skip=0, busqueda="": _falsas_metas(1))

    res = app.test_client().get("/config_privado/catalog/series/wolftorrent-series.json")

    assert res.status_code == 200
    assert len(res.get_json()["metas"]) == 1


def test_catalogo_rechaza_el_tipo_equivocado(monkeypatch):
    monkeypatch.setattr("api.index.obtener_fila", lambda catalogo_id, skip=0, busqueda="": _falsas_metas())

    res = app.test_client().get("/catalog/series/wolftorrent-peliculas.json")

    assert res.status_code == 200
    assert res.get_json()["metas"] == []


def test_catalogo_ignora_los_extras_desconocidos(monkeypatch):
    recibidos = {}

    def fake(catalogo_id, skip=0, busqueda=""):
        recibidos["skip"] = skip
        recibidos["busqueda"] = busqueda
        return _falsas_metas()

    monkeypatch.setattr("api.index.obtener_fila", fake)

    app.test_client().get("/catalog/movie/wolftorrent-peliculas&skip=24&search=matrix.json")

    assert recibidos["skip"] == 24
    assert recibidos["busqueda"] == "matrix"


def test_catalogo_acepta_los_extras_con_barra(monkeypatch):
    # Stremio pide las filas con los extras detrás de la barra: /id/skip=24.json
    recibidos = {}

    def fake(catalogo_id, skip=0, busqueda=""):
        recibidos["skip"] = skip
        recibidos["busqueda"] = busqueda
        return _falsas_metas()

    monkeypatch.setattr("api.index.obtener_fila", fake)

    app.test_client().get("/catalog/movie/wolftorrent-peliculas/search=matrix/skip=24.json")

    assert recibidos["skip"] == 24
    assert recibidos["busqueda"] == "matrix"


def test_catalogo_devuelve_vacio_si_falla_el_scraper(monkeypatch):
    def falla(catalogo_id, skip=0, busqueda=""):
        raise RuntimeError("sin red")

    monkeypatch.setattr("api.index.obtener_fila", falla)

    res = app.test_client().get("/catalog/movie/wolftorrent-peliculas.json")

    assert res.status_code == 200
    assert res.get_json()["metas"] == []
