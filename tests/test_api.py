import os
import sys
import json
import base64

# Añadimos la ruta de stremio
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api.index import app

def test_api_endpoints():
    client = app.test_client()
    
    print("1. Probando GET /manifest.json ...")
    res = client.get("/manifest.json")
    assert res.status_code == 200, f"Error en manifest: {res.status_code}"
    data = res.get_json()
    resource_names = [r if isinstance(r, str) else r.get("name") for r in data["resources"]]
    assert "stream" in resource_names
    assert "meta" in resource_names
    assert "movie" in data["types"]
    print("   Manifest base valido con recursos stream y meta.")

    print("2. Probando GET /meta/movie/tmdb:335977.json ...")
    res_meta = client.get("/meta/movie/tmdb:335977.json")
    assert res_meta.status_code == 200
    meta_data = res_meta.get_json().get("meta")
    assert meta_data is not None and "name" in meta_data
    assert "id" in meta_data and meta_data["id"] == "tmdb:335977"
    print(f"   Metadatos devueltos correctamente: {meta_data['name']}")

    print("3. Probando GET / con pagina de configuracion ...")
    res = client.get("/")
    assert res.status_code == 200
    assert "CineStress" in res.get_data(as_text=True)
    print("   Pagina de configuracion cargada correctamente.")

    print("3. Probando GET /stream/movie/tmdb:335977.json (Indiana Jones) ...")
    res = client.get("/stream/movie/tmdb:335977.json")
    assert res.status_code == 200
    stream_data = res.get_json()
    streams = stream_data.get("streams", [])
    print(f"   Streams devueltos para pelicula: {len(streams)}")
    assert len(streams) > 0, "Deberia devolver streams para la pelicula"
    first = streams[0]
    assert "url" in first
    assert "/playback/" in first["url"]
    assert "Alldebrid" in first["title"] or "CineStress" in first["name"]
    print(f"   Ejemplo de stream: {first['name']}")

    # Probamos el endpoint /playback con el token generado
    token = first["url"].split("/playback/")[1]
    res_playback = client.get(f"/playback/{token}")
    # Con credenciales vacías o ficticias de test debe responder 502 Bad Gateway con mensaje explicativo
    assert res_playback.status_code in [302, 502]
    print(f"   Endpoint /playback respondio correctamente (status: {res_playback.status_code}).")

    print("4. Probando GET /stream/series/tmdb:1413:2:10.json (Serie T2E10) ...")
    res = client.get("/stream/series/tmdb:1413:2:10.json")
    assert res.status_code == 200
    series_streams = res.get_json().get("streams", [])
    print(f"   Streams devueltos para serie: {len(series_streams)}")
    assert len(series_streams) > 0, "Deberia devolver streams para la serie"
    print(f"   Ejemplo stream serie: {series_streams[0]['name']}")

    print("5. Probando GET /<config>/manifest.json con configuracion personalizada ...")
    cfg = {"provider": "alldebrid", "ad_key": "clave_prueba"}
    cfg_b64 = base64.urlsafe_b64encode(json.dumps(cfg).encode("utf-8")).decode("utf-8").rstrip("=")
    res = client.get(f"/{cfg_b64}/manifest.json")
    assert res.status_code == 200
    custom_manifest = res.get_json()
    assert "Alldebrid" in custom_manifest["name"]
    print("   Manifiesto con configuracion personalizada verificado.")

    print("6. Probando endpoint /health ...")
    res = client.get("/health")
    assert res.status_code == 200
    print("   Health check OK.")

    print("7. Probando endpoint /api/encrypt-config y flujo con token cifrado AES-EAX ...")
    res_enc = client.post("/api/encrypt-config", json={"ad_key": "mi_api_key_secreta_alldebrid"})
    assert res_enc.status_code == 200
    enc_data = res_enc.get_json()
    assert "token" in enc_data and len(enc_data["token"]) > 20
    encrypted_token = enc_data["token"]
    # Comprobamos que el manifiesto se obtiene correctamente con el token cifrado
    res_custom = client.get(f"/{encrypted_token}/manifest.json")
    assert res_custom.status_code == 200
    assert "Alldebrid" in res_custom.get_json()["name"]
    print("8. Probando comportamiento sin API key (servidor sin variables de entorno)...")
    old_key = os.environ.pop("ALLDEBRID_API_KEY", None)
    try:
        # Manifiesto base sin credenciales debe exigir configuracion
        res_no_key = client.get("/manifest.json")
        assert res_no_key.status_code == 200
        assert res_no_key.get_json()["behaviorHints"]["configurationRequired"] is True

        # Endpoint de stream debe devolver aviso de configuracion requerida
        res_stream_no_key = client.get("/stream/movie/tmdb:335977.json")
        assert res_stream_no_key.status_code == 200
        stream_items = res_stream_no_key.get_json().get("streams", [])
        assert len(stream_items) == 1 and "Configuración Requerida" in stream_items[0]["name"]

        # Endpoint de playback sin clave debe devolver 401
        res_pb_no_key = client.get("/playback/token_ficticio")
        # El descifrado de token ficticio devuelve 403, y si fuera token valido sin clave devuelve 401
        assert res_pb_no_key.status_code in [401, 403]
        print("   Proteccion y aviso de configuracion requerida verificados con exito.")
    finally:
        if old_key:
            os.environ["ALLDEBRID_API_KEY"] = old_key

    print("Todas las pruebas de la API superadas exitosamente!")

def test_series_download_rotation_and_1080p_filtering():
    # Comprobamos la prioridad 1080p, la exclusión total de 4K y el fallback a calidades inferiores
    from unittest.mock import patch
    client = app.test_client()

    def mock_decrypt(link):
        return f"https://1fichier.com/?{link}"

    # Caso 1: Se ignoran estrictamente enlaces 4K y se prioriza 1080p
    mock_links_with_4k = [
        {"link": "cifrado_4k", "calidad": "4K HDR10", "audio": "Castellano"},
        {"link": "cifrado_1080", "calidad": "1080p", "audio": "Castellano"},
        {"link": "cifrado_hd", "calidad": "HD", "audio": "Castellano"}
    ]
    resolved_urls = []
    def mock_resolve_record(url, provider, creds):
        resolved_urls.append(url)
        return {"success": True, "stream_url": f"https://alldebrid.com/dl/{url.split('?')[-1]}.mkv"}

    with patch("api.index.get_series_links", return_value=mock_links_with_4k), \
         patch("api.index.decrypt_link", side_effect=mock_decrypt), \
         patch("api.index.resolve_stream_url", side_effect=mock_resolve_record):
        res = client.post("/api/download", data={
            "tmdb": 1413, "type": "series", "season": 1, "episode": 1, "ad_key": "test_key"
        }, headers={"Accept": "application/json"})
        assert res.status_code == 200
        # Comprobamos que el enlace 4K NUNCA fue probado ni resuelto
        assert any("cifrado_1080" in u for u in resolved_urls)
        assert not any("cifrado_4k" in u for u in resolved_urls)

    # Caso 2: Sin 1080p disponible -> Fallback a HD/720p sin tocar 4K
    mock_links_no_1080 = [
        {"link": "cifrado_4k_dv", "calidad": "4K DV", "audio": "Castellano"},
        {"link": "cifrado_hd", "calidad": "HD", "audio": "Castellano"},
        {"link": "cifrado_sd", "calidad": "SD", "audio": "Castellano"}
    ]
    resolved_fallback = []
    def mock_resolve_fallback(url, provider, creds):
        resolved_fallback.append(url)
        return {"success": True, "stream_url": f"https://alldebrid.com/dl/{url.split('?')[-1]}.mkv"}

    with patch("api.index.get_series_links", return_value=mock_links_no_1080), \
         patch("api.index.decrypt_link", side_effect=mock_decrypt), \
         patch("api.index.resolve_stream_url", side_effect=mock_resolve_fallback):
        res_fb = client.post("/api/download", data={
            "tmdb": 1413, "type": "series", "season": 1, "episode": 1, "ad_key": "test_key"
        }, headers={"Accept": "application/json"})
        assert res_fb.status_code == 200
        # Debe haber resuelto HD (sin tocar el 4K DV)
        assert any("cifrado_hd" in u for u in resolved_fallback)
        assert not any("cifrado_4k" in u for u in resolved_fallback)

    # Caso 3: Primer espejo 1080p caído -> Rota automáticamente al segundo espejo 1080p
    mock_links_rotation = [
        {"link": "cifrado_1080_caido", "calidad": "1080p", "audio": "Castellano"},
        {"link": "cifrado_1080_valido", "calidad": "1080p", "audio": "Castellano"}
    ]
    def mock_resolve_rotation(url, provider, creds):
        if "caido" in url:
            return {"error": "El enlace ha sido eliminado o está caído"}
        return {"success": True, "stream_url": "https://alldebrid.com/dl/episodio_1080p.mkv"}

    with patch("api.index.get_series_links", return_value=mock_links_rotation), \
         patch("api.index.decrypt_link", side_effect=mock_decrypt), \
         patch("api.index.resolve_stream_url", side_effect=mock_resolve_rotation):
        res_rot = client.post("/api/download", data={
            "tmdb": 1413, "type": "series", "season": 1, "episode": 1, "ad_key": "test_key"
        }, headers={"Accept": "application/json"})
        assert res_rot.status_code == 200
        assert res_rot.get_json()["stream_url"] == "https://alldebrid.com/dl/episodio_1080p.mkv"

    # Caso 4: Solo enlaces 4K existentes -> Debe rechazar con 404 descriptivo
    mock_only_4k = [
        {"link": "cifrado_4k_1", "calidad": "4K", "audio": "Castellano"},
        {"link": "cifrado_4k_2", "calidad": "DV HDR10", "audio": "Castellano"}
    ]
    with patch("api.index.get_series_links", return_value=mock_only_4k):
        res_4k = client.post("/api/download", data={
            "tmdb": 1413, "type": "series", "season": 1, "episode": 1, "ad_key": "test_key"
        })
        assert res_4k.status_code == 404
        assert "No hay enlaces compatibles (sin 4K)" in res_4k.get_data(as_text=True)

    print("Pruebas de rotación, fallback y exclusión 4K superadas exitosamente!")

if __name__ == "__main__":
    test_api_endpoints()
    test_series_download_rotation_and_1080p_filtering()

