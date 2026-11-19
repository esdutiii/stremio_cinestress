import os
import sys
import json

# Añadimos la ruta de stremio
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api.index import app
from core.crypto import encrypt_playback_token, decrypt_playback_token


def _config_token(extras=None) -> str:
    config = {"provider": "alldebrid", "ad_key": "clave_prueba"}
    if extras is not None:
        config["extras"] = extras
    return encrypt_playback_token(json.dumps(config))


def test_manifest_solo_expone_streams():
    client = app.test_client()
    res = client.get("/manifest.json")

    assert res.status_code == 200
    manifest = res.get_json()
    assert [recurso["name"] for recurso in manifest["resources"]] == ["stream"]
    assert manifest["idPrefixes"] == ["tt"]
    assert manifest["version"] == "1.3.0"
    assert manifest["catalogs"] == []


def test_ya_no_quedan_recursos_de_la_bbdd():
    client = app.test_client()

    assert client.get("/meta/movie/tmdb:335977.json").status_code == 404
    assert client.get("/api/search?q=matrix").status_code == 404
    assert client.get("/api/media-options?tmdb=603").status_code == 404
    assert client.post("/api/download", data={}).status_code == 404
    assert client.get("/playback/token_ficticio").status_code == 404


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
    assert config["extras"] == {"torrentio": True, "peerflix": False}


def test_stream_sin_fuentes_activas_no_consulta_nada():
    client = app.test_client()
    token = _config_token(extras={"torrentio": False, "peerflix": False})

    pelicula = client.get(f"/{token}/stream/movie/tt0133093.json").get_json()
    serie = client.get(f"/{token}/stream/series/tt0903747:1:1.json").get_json()

    assert pelicula["streams"] == []
    assert serie["streams"] == []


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


def test_health():
    res = app.test_client().get("/health")

    assert res.status_code == 200
    assert res.get_json()["status"] == "ok"
