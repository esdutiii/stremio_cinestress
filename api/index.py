import os
import sys
import json
import base64
from flask import Flask, jsonify, request, redirect, Response, render_template_string

# Añadimos la raíz del proyecto al sys.path para importaciones relativas
current_dir = os.path.dirname(os.path.abspath(__file__))
parent_dir = os.path.dirname(current_dir)
if parent_dir not in sys.path:
    sys.path.insert(0, parent_dir)

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from core.database import get_movie_links, get_series_links, get_movie_title
from core.crypto import decrypt_link, encrypt_playback_token, decrypt_playback_token
from core.id_mapper import get_tmdb_id
from core.resolvers import resolve_stream_url
from core.catalog_search import search_catalog

app = Flask(__name__)

# Definimos el manifiesto base oficial de Stremio
ADDON_MANIFEST = {
    "id": "org.cinestress.1fichier",
    "version": "1.0.2",
    "name": "CineStress (AllDebrid)",
    "description": "Películas y series procedentes de la BBDD de CineStress/Kodi, resueltas en streaming mediante AllDebrid.",
    "resources": [
        {
            "name": "stream",
            "types": ["movie", "series"],
            "idPrefixes": ["tt", "tmdb:"]
        }
    ],
    "types": ["movie", "series"],
    "catalogs": [],
    "idPrefixes": ["tt", "tmdb:"],
    "behaviorHints": {
        "configurable": True,
        "configurationRequired": False
    }
}

def parse_config(config_str: str | None) -> dict:
    # Decodificamos la configuración que Stremio envía en la URL
    if not config_str:
        return {}

    # 1. Intentamos descifrar como token seguro cifrado por el servidor (AES-EAX)
    try:
        decrypted_json = decrypt_playback_token(config_str)
        if decrypted_json:
            parsed = json.loads(decrypted_json)
            if isinstance(parsed, dict):
                return parsed
    except Exception:
        pass

    # 2. Si no viene cifrado, probamos decodificación base64 urlsafe tradicional
    try:
        padded = config_str + "=" * ((4 - len(config_str) % 4) % 4)
        raw_json = base64.urlsafe_b64decode(padded).decode("utf-8")
        return json.loads(raw_json)
    except Exception:
        pass

    # 3. Si viene en formato clave=valor separado por comas
    cfg = {}
    parts = config_str.split(",")
    for p in parts:
        if "=" in p:
            k, v = p.split("=", 1)
            cfg[k.strip()] = v.strip()
    return cfg

@app.route("/api/encrypt-config", methods=["POST"])
def encrypt_config_endpoint():
    # Cifra la configuración del usuario para que su API key no viaje en texto plano en la URL
    try:
        data = request.get_json(silent=True) or {}
        ad_key = data.get("ad_key", "").strip()
        if not ad_key:
            return jsonify({"token": ""})
        
        cfg_payload = json.dumps({"provider": "alldebrid", "ad_key": ad_key})
        encrypted_token = encrypt_playback_token(cfg_payload)
        return jsonify({"token": encrypted_token})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

def get_effective_credentials(user_cfg: dict) -> tuple[str, dict]:
    # Determinamos el proveedor y las credenciales combinando la URL y las variables de entorno
    provider = user_cfg.get("provider") or os.environ.get("DEBRID_PROVIDER", "alldebrid")
    credentials = {
        "1fichier_key": user_cfg.get("1fichier_key") or os.environ.get("ONEFICHIER_API_KEY", ""),
        "ad_key": user_cfg.get("ad_key") or os.environ.get("ALLDEBRID_API_KEY", ""),
        "api_key": user_cfg.get("api_key") or ""
    }
    return provider, credentials

def get_request_base_url() -> str:
    # Obtenemos la URL base respetando proxies y túneles (HTTPS)
    proto = request.headers.get("X-Forwarded-Proto", request.scheme)
    host = request.headers.get("X-Forwarded-Host", request.host)
    return f"{proto}://{host}".rstrip("/")

def add_security_headers(response: Response) -> Response:
    # Añadimos cabeceras CORS y de seguridad HTTP (Hardening)
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = "*"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response

@app.after_request
def after_request(response: Response):
    return add_security_headers(response)

@app.route("/")
@app.route("/configure")
def configure_page():
    # Servimos la interfaz gráfica de configuración
    static_file = os.path.join(parent_dir, "static", "index.html")
    if os.path.isfile(static_file):
        with open(static_file, "r", encoding="utf-8") as f:
            return f.read()
    return "<h3>Addon CineStress activo. Visita /manifest.json para instalarlo.</h3>"

@app.route("/manifest.json")
@app.route("/<config>/manifest.json")
def manifest_endpoint(config=None):
    # Devolvemos el manifiesto del addon para que Stremio lo reconozca
    manifest = ADDON_MANIFEST.copy()
    user_cfg = parse_config(config)
    provider_eff, credentials = get_effective_credentials(user_cfg)
    
    # Verificamos si se cuenta con credenciales activas
    has_key = bool(credentials.get("ad_key"))
    manifest["behaviorHints"] = {
        "configurable": True,
        "configurationRequired": not has_key
    }
    if not has_key:
        manifest["description"] = "⚠️ Configuración requerida: Introduce tu API Key de AllDebrid en la web del complemento para activar el streaming."
    else:
        manifest["description"] = "Películas y series de CineStress resueltas en streaming mediante tu cuenta privada de AllDebrid."

    manifest["name"] = f"CineStress ({provider_eff.capitalize()})"
    return jsonify(manifest)

@app.route("/stream/movie/<path:id_str>")
@app.route("/<config>/stream/movie/<path:id_str>")
def movie_stream_endpoint(id_str, config=None):
    from urllib.parse import unquote
    # Atendemos la petición de streams para una película
    clean_id = unquote(id_str).replace(".json", "")
    tmdb_id = get_tmdb_id(clean_id, item_type="movie")
    if not tmdb_id:
        return jsonify({"streams": []})

    links = get_movie_links(tmdb_id)
    if not links:
        return jsonify({"streams": []})

    host_url = get_request_base_url()
    user_cfg = parse_config(config)
    provider_eff, credentials = get_effective_credentials(user_cfg)
    provider_name = provider_eff.capitalize()

    # Si no hay credenciales configuradas, informamos al usuario para que configure su clave
    if not credentials.get("ad_key"):
        return jsonify({
            "streams": [{
                "name": "CineStress [Configuración Requerida]",
                "title": "⚠️ No has configurado tu API Key de AllDebrid.\nAccede a la web del addon e instala tu URL personalizada.",
                "externalUrl": host_url
            }]
        })

    streams = []
    for i, item in enumerate(links):
        decrypted_url = decrypt_link(item["link"])
        if not decrypted_url or "1fichier" not in decrypted_url:
            continue

        # Embebemos la URL cifrada y autenticada en el token del servidor
        token = encrypt_playback_token(decrypted_url)
        if config:
            playback_url = f"{host_url}/{config}/playback/{token}"
        else:
            playback_url = f"{host_url}/playback/{token}"

        calidad = item["calidad"] or "1080p"
        audio = item["audio"] or "Castellano"
        info = item["info"] or ""
        desc_parts = [p for p in [audio, info] if p]
        details = " | ".join(desc_parts)

        streams.append({
            "name": f"CineStress [{calidad}]",
            "title": f"🎬 Servidor {i+1} ({calidad})\n🔊 Audio: {details}\n⚡ Reproducción directa vía {provider_name}",
            "url": playback_url,
            "behaviorHints": {
                "notWebReady": True
            }
        })

    return jsonify({"streams": streams})

@app.route("/stream/series/<path:id_str>")
@app.route("/<config>/stream/series/<path:id_str>")
def series_stream_endpoint(id_str, config=None):
    from urllib.parse import unquote
    # Atendemos la petición de streams para series (formato id:temporada:episodio)
    clean_id = unquote(id_str).replace(".json", "")
    parts = clean_id.rsplit(":", 2)
    if len(parts) < 3:
        return jsonify({"streams": []})

    series_id = parts[0]
    try:
        season = int(parts[1])
        episode = int(parts[2])
    except ValueError:
        return jsonify({"streams": []})

    tmdb_id = get_tmdb_id(series_id, item_type="series")
    if not tmdb_id:
        return jsonify({"streams": []})

    links = get_series_links(tmdb_id, season, episode)
    if not links:
        return jsonify({"streams": []})

    host_url = get_request_base_url()
    user_cfg = parse_config(config)
    provider_eff, credentials = get_effective_credentials(user_cfg)
    provider_name = provider_eff.capitalize()

    # Si no hay credenciales configuradas, informamos al usuario para que configure su clave
    if not credentials.get("ad_key"):
        return jsonify({
            "streams": [{
                "name": "CineStress [Configuración Requerida]",
                "title": "⚠️ No has configurado tu API Key de AllDebrid.\nAccede a la web del addon e instala tu URL personalizada.",
                "externalUrl": host_url
            }]
        })

    streams = []
    for i, item in enumerate(links):
        decrypted_url = decrypt_link(item["link"])
        if not decrypted_url or "1fichier" not in decrypted_url:
            continue

        # Embebemos la URL cifrada y autenticada en el token del servidor
        token = encrypt_playback_token(decrypted_url)
        if config:
            playback_url = f"{host_url}/{config}/playback/{token}"
        else:
            playback_url = f"{host_url}/playback/{token}"

        calidad = item["calidad"] or "1080p"
        audio = item["audio"] or "Castellano"
        info = item["info"] or ""
        desc_parts = [p for p in [audio, info] if p]
        details = " | ".join(desc_parts)

        streams.append({
            "name": f"CineStress [{calidad}]",
            "title": f"📺 T{season}xE{episode} - Servidor {i+1} ({calidad})\n🔊 Audio: {details}\n⚡ Reproducción directa vía {provider_name}",
            "url": playback_url,
            "behaviorHints": {
                "notWebReady": True
            }
        })

    return jsonify({"streams": streams})

@app.route("/playback/<token>")
@app.route("/<config>/playback/<token>")
def playback_endpoint(token, config=None):
    # Endpoint invocado por el reproductor de vídeo de Stremio al pulsar Play
    try:
        # Desciframos y validamos la autenticidad del token
        raw_url = decrypt_playback_token(token)
        if not raw_url:
            return Response("Token de reproducción inválido o manipulado.", status=403, mimetype="text/plain")

        # Obtenemos las credenciales: si el usuario configuró su propia clave en la URL, la usamos; si no, las del servidor
        user_cfg = parse_config(config) if config else {}
        provider, credentials = get_effective_credentials(user_cfg)

        if not credentials.get("ad_key"):
            return Response("API Key de AllDebrid no configurada. Introduce tu clave en la web del complemento para generar tu manifiesto privado.", status=401, mimetype="text/plain")

        print(f"[Playback] Provider: {provider} (personalizado: {'sí' if config else 'no (servidor)'}) | URL: {raw_url[:80]}...")
        print(f"[Playback] Credenciales disponibles: 1f={'si' if credentials['1fichier_key'] else 'no'}, ad={'si' if credentials['ad_key'] else 'no'}")

        # Desrestringimos el enlace con el proveedor configurado
        result = resolve_stream_url(raw_url, provider, credentials)
        if result.get("success") and result.get("stream_url"):
            # Redirigimos el reproductor a la URL de streaming directa (HTTP 302)
            stream_url = result["stream_url"]
            print(f"[Playback OK] Redirigiendo a: {stream_url[:100]}...")
            resp = redirect(stream_url, code=302)
            resp.headers["Access-Control-Allow-Origin"] = "*"
            resp.headers["Access-Control-Allow-Headers"] = "*"
            resp.headers["Location"] = stream_url
            return resp

        error_msg = result.get("error", "No se pudo desrestringir el enlace.")
        print(f"[Playback Error] Proveedor: {provider} - {error_msg}")
        resp = Response(f"Error al resolver vídeo: {error_msg}", status=502, mimetype="text/plain")
        resp.headers["Access-Control-Allow-Origin"] = "*"
        return resp
    except Exception as e:
        print(f"[Playback Exception] {e}")
        resp = Response(f"Error interno en playback: {str(e)}", status=500, mimetype="text/plain")
        resp.headers["Access-Control-Allow-Origin"] = "*"
        return resp

@app.route("/debug/config")
def debug_config():
    # Protegemos el diagnóstico: solo accesible con la clave secreta ADMIN_SECRET
    admin_secret = os.environ.get("ADMIN_SECRET")
    auth_header = request.headers.get("Authorization", "")
    secret_param = request.args.get("secret", "")
    is_authorized = bool(admin_secret and (auth_header == f"Bearer {admin_secret}" or secret_param == admin_secret))
    
    if not is_authorized:
        return jsonify({"error": "Endpoint de diagnóstico deshabilitado en producción por seguridad."}), 403

    provider = os.environ.get("DEBRID_PROVIDER", "(no configurado)")
    ad_key = os.environ.get("ALLDEBRID_API_KEY", "")
    of_key = os.environ.get("ONEFICHIER_API_KEY", "")
    db_url = os.environ.get("DATABASE_URL", "")

    def mask(key):
        if not key:
            return "❌ NO CONFIGURADA"
        return f"✅ configurada ({key[:4]}...{key[-4:]})"

    return jsonify({
        "provider": provider,
        "alldebrid_key": mask(ad_key),
        "onefichier_key": mask(of_key),
        "database": "✅ configurada" if db_url else "❌ NO CONFIGURADA"
    })

@app.route("/health")
def health_endpoint():
    return jsonify({"status": "ok", "service": "CineStress Stremio Addon"})

@app.route("/api/search")
def catalog_search_endpoint():
    # Endpoint de búsqueda para el catálogo web conectado a Neon PostgreSQL
    q = request.args.get("q", "").strip()
    item_type = request.args.get("type", "all").strip()
    try:
        limit = min(int(request.args.get("limit", 30)), 60)
    except ValueError:
        limit = 30

    if not q or len(q) < 2:
        return jsonify([])

    try:
        results = search_catalog(query=q, item_type=item_type, limit=limit)
        return jsonify(results)
    except Exception as e:
        print(f"[Catalog Search Error] {e}")
        return jsonify({"error": str(e)}), 500

if __name__ == "__main__":
    # Ejecución local de prueba
    port = int(os.environ.get("PORT", 7000))
    print(f"Iniciando addon de Stremio en http://localhost:{port} ...")
    app.run(host="0.0.0.0", port=port, debug=False)
