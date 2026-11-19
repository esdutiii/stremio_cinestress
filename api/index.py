import os
import sys
import json
import base64
from flask import Flask, jsonify, request, redirect, Response, send_from_directory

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

from core.crypto import encrypt_playback_token, decrypt_playback_token
from core.extra_sources import get_extra_streams, es_url_permitida, normalizar_pelis_url

app = Flask(__name__, static_folder=os.path.join(parent_dir, "static"), static_url_path="/static")

# Definimos el manifiesto base oficial de Stremio
ADDON_MANIFEST = {
    "id": "org.cinestress.1fichier",
    "version": "1.3.0",
    "name": "CineStress (AllDebrid)",
    "description": "Fuentes extra de Torrentio y Peerflix en caché de AllDebrid, de 1080p o inferior.",
    "resources": [
        {
            "name": "stream",
            "types": ["movie", "series"],
            "idPrefixes": ["tt"]
        }
    ],
    "types": ["movie", "series"],
    "catalogs": [],
    "idPrefixes": ["tt"],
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
        
        pelis_url = normalizar_pelis_url(data.get("pelis_url", ""))
        if data.get("pelis_url") and not pelis_url:
            return jsonify({"error": "La URL de PeLis no es válida."}), 400

        cfg_payload = {
            "provider": "alldebrid",
            "ad_key": ad_key,
            "extras": {
                "torrentio": bool((data.get("extras") or {}).get("torrentio")),
                "peerflix": bool((data.get("extras") or {}).get("peerflix")),
            },
        }
        if pelis_url:
            cfg_payload["pelis_url"] = pelis_url
            cfg_payload["extras"]["pelis"] = bool((data.get("extras") or {}).get("pelis"))
        encrypted_token = encrypt_playback_token(json.dumps(cfg_payload))
        return jsonify({"token": encrypted_token})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

def get_effective_credentials(user_cfg: dict) -> tuple[str, dict]:
    # Solo trabajamos con AllDebrid: la clave del usuario manda sobre la del servidor
    credentials = {
        "ad_key": user_cfg.get("ad_key") or os.environ.get("ALLDEBRID_API_KEY", ""),
    }
    return "alldebrid", credentials

def get_enabled_extra_sources(user_cfg: dict) -> list[str]:
    # Si el token es antiguo y no trae ajuste, activamos Torrentio y Peerflix por defecto.
    extras = user_cfg.get("extras")
    if not isinstance(extras, dict):
        return ["torrentio", "peerflix"]
    fuentes = [nombre for nombre in ("torrentio", "peerflix") if extras.get(nombre) is True]
    if extras.get("pelis") is True and user_cfg.get("pelis_url"):
        fuentes.append("pelis")
    return fuentes


def build_extra_streams(
    *,
    tmdb_id: int,
    item_type: str,
    request_id: str,
    title: str,
    year: str,
    season: int | None,
    episode: int | None,
    ad_key: str,
    sources: list[str],
    host_url: str,
    config: str | None,
    pelis_url: str = "",
) -> list[dict]:
    # Consultamos los addons extra y envolvemos sus enlaces para no exponerlos en la URL.
    try:
        hits = get_extra_streams(
            tmdb_id=tmdb_id,
            item_type=item_type,
            request_id=request_id,
            title=title,
            year=year,
            season=season,
            episode=episode,
            ad_key=ad_key,
            sources=sources,
            pelis_url=pelis_url,
        )
    except Exception as exc:
        print(f"[Extras] No se pudieron obtener: {type(exc).__name__}")
        return []

    streams = []
    base = f"{host_url}/{config}" if config else host_url
    for hit in hits:
        token = encrypt_playback_token(json.dumps({"u": hit["url"]}))
        etiqueta = f"{hit['quality']}p" if hit.get("quality") else "HD"
        streams.append({
            "name": f"{hit['source']} [{etiqueta}]",
            "title": f"{hit.get('title') or ''}\n⚡ En caché · vía {hit['source']}",
            "url": f"{base}/ext/{token}",
            "behaviorHints": {
                "notWebReady": True
            }
        })
    return streams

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

@app.route("/favicon.ico")
def favicon():
    # Servimos el favicon directamente si el navegador lo solicita en la raíz
    return send_from_directory(os.path.join(parent_dir, "static"), "favicon.ico", mimetype="image/vnd.microsoft.icon")

@app.route("/manifest.json")
@app.route("/<config>/manifest.json")
def manifest_endpoint(config=None):
    # Devolvemos el manifiesto del addon para que Stremio lo reconozca
    manifest = ADDON_MANIFEST.copy()
    user_cfg = parse_config(config)
    _, credentials = get_effective_credentials(user_cfg)
    
    # Verificamos si se cuenta con credenciales activas
    has_key = bool(credentials.get("ad_key"))
    manifest["behaviorHints"] = {
        "configurable": True,
        "configurationRequired": not has_key
    }
    if not has_key:
        manifest["description"] = "⚠️ Configuración requerida: Introduce tu API Key de AllDebrid en la web del complemento para activar las fuentes extra."
    elif get_enabled_extra_sources(user_cfg):
        nombres = {"torrentio": "Torrentio", "peerflix": "Peerflix", "pelis": "PeLis"}
        activas = [nombres[f] for f in get_enabled_extra_sources(user_cfg) if f in nombres]
        manifest["description"] = f"Fuentes extra de {', '.join(activas)} en caché de AllDebrid, de 1080p o inferior."
    else:
        manifest["description"] = "Fuentes extra en caché de AllDebrid. Activa Torrentio, Peerflix o PeLis en la web del complemento."

    manifest["name"] = "CineStress Extras (AllDebrid)"
    return jsonify(manifest)

def extra_streams_response(item_id: str, item_type: str, season: int | None, episode: int | None, config: str | None):
    # Solo servimos fuentes extra: los metadatos y el catálogo los aporta Cinemeta.
    host_url = get_request_base_url()
    user_cfg = parse_config(config)
    _, credentials = get_effective_credentials(user_cfg)

    if not credentials.get("ad_key"):
        return jsonify({
            "streams": [{
                "name": "CineStress [Configuración Requerida]",
                "title": "⚠️ No has configurado tu API Key de AllDebrid.\nAccede a la web del addon e instala tu URL personalizada.",
                "externalUrl": host_url
            }]
        })

    sources = get_enabled_extra_sources(user_cfg)
    if not sources:
        return jsonify({"streams": []})

    streams = build_extra_streams(
        tmdb_id=0,
        item_type=item_type,
        request_id=item_id,
        title="",
        year="",
        season=season,
        episode=episode,
        ad_key=credentials["ad_key"],
        sources=sources,
        host_url=host_url,
        config=config,
        pelis_url=user_cfg.get("pelis_url", ""),
    )
    return jsonify({"streams": streams})

@app.route("/stream/movie/<path:id_str>")
@app.route("/<config>/stream/movie/<path:id_str>")
def movie_stream_endpoint(id_str, config=None):
    from urllib.parse import unquote
    # Atendemos la petición de streams para una película
    clean_id = unquote(id_str).replace(".json", "")
    return extra_streams_response(clean_id, "movie", None, None, config)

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

    return extra_streams_response(series_id, "series", season, episode, config)

@app.route("/ext/<token>")
@app.route("/<config>/ext/<token>")
def ext_endpoint(token, config=None):
    # Redirigimos a la fuente extra sin enseñar su enlace en el stream de Stremio
    try:
        raw = decrypt_playback_token(token)
        if not raw:
            return Response("Token de fuente extra inválido.", status=403, mimetype="text/plain")
        data = json.loads(raw)
        target = data.get("u") if isinstance(data, dict) else None
        if not target or not es_url_permitida(target):
            return Response("Fuente extra no permitida.", status=403, mimetype="text/plain")
        resp = redirect(target, code=302)
        resp.headers["Access-Control-Allow-Origin"] = "*"
        resp.headers["Location"] = target
        return resp
    except Exception as exc:
        print(f"[Extras] Error en /ext: {type(exc).__name__}")
        return Response("Error al abrir la fuente extra.", status=500, mimetype="text/plain")

@app.route("/debug/config")
def debug_config():
    # Protegemos el diagnóstico: solo accesible con la clave secreta ADMIN_SECRET
    admin_secret = os.environ.get("ADMIN_SECRET")
    auth_header = request.headers.get("Authorization", "")
    secret_param = request.args.get("secret", "")
    is_authorized = bool(admin_secret and (auth_header == f"Bearer {admin_secret}" or secret_param == admin_secret))
    
    if not is_authorized:
        return jsonify({"error": "Endpoint de diagnóstico deshabilitado en producción por seguridad."}), 403

    provider = "alldebrid"
    ad_key = os.environ.get("ALLDEBRID_API_KEY", "")

    def mask(key):
        if not key:
            return "❌ NO CONFIGURADA"
        return f"✅ configurada ({key[:4]}...{key[-4:]})"

    return jsonify({
        "provider": provider,
        "alldebrid_key": mask(ad_key),
        "fuentes_extra": "torrentio, peerflix",
    })

@app.route("/health")
def health_endpoint():
    return jsonify({"status": "ok", "service": "CineStress Stremio Addon"})

if __name__ == "__main__":
    # Ejecución local de prueba
    port = int(os.environ.get("PORT", 7000))
    print(f"Iniciando addon de Stremio en http://localhost:{port} ...")
    app.run(host="0.0.0.0", port=port, debug=False)
