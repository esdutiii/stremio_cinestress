import os
import sys
import json
import base64
import re
import time
from collections import defaultdict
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

from core.catalog_search import search_catalog
from core.crypto import decrypt_link, encrypt_playback_token, decrypt_playback_token
from core.database import get_movie_links, get_series_links, get_series_structure
from core.resolvers import resolve_stream_url
from core.extra_sources import get_extra_streams, es_url_permitida, normalizar_pelis_url

app = Flask(__name__, static_folder=os.path.join(parent_dir, "static"), static_url_path="/static")

# Orígenes autorizados para llamar a la API desde el navegador.
# El catálogo estático vive en cinestress.vercel.app y la configuración en stremio-cinestress.vercel.app.
_DEFAULT_ALLOWED_ORIGINS = (
    "https://cinestress.vercel.app,"
    "https://stremio-cinestress.vercel.app,"
    "https://stremio-cinestress.onrender.com,"
    "http://localhost:7000,"
    "http://127.0.0.1:7000"
)
ALLOWED_ORIGINS = {
    origin.strip().rstrip("/")
    for origin in os.environ.get("ALLOWED_ORIGINS", _DEFAULT_ALLOWED_ORIGINS).split(",")
    if origin.strip()
}

# Definimos el manifiesto base oficial de Stremio
ADDON_MANIFEST = {
    "id": "org.cinestress.1fichier",
    "version": "1.3.1",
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
    if is_rate_limited("encrypt-config", _client_ip(), max_reqs=30, window_secs=60):
        return jsonify({"error": "Demasiadas peticiones. Espera un momento."}), 429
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
    # Restringimos CORS a los orígenes conocidos: catálogo, configuración y desarrollo local.
    origin = (request.headers.get("Origin") or "").rstrip("/")
    if origin and origin in ALLOWED_ORIGINS:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers.add("Vary", "Origin")
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
        response.headers["Access-Control-Max-Age"] = "600"

    # Cabeceras de seguridad comunes a todas las respuestas.
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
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
    if is_rate_limited("ext", _client_ip(), max_reqs=120, window_secs=60):
        return Response("Demasiadas peticiones. Espera un momento.", status=429, mimetype="text/plain")
    try:
        raw = decrypt_playback_token(token)
        if not raw:
            return Response("Token de fuente extra inválido.", status=403, mimetype="text/plain")
        data = json.loads(raw)
        target = data.get("u") if isinstance(data, dict) else None
        if not target or not es_url_permitida(target):
            return Response("Fuente extra no permitida.", status=403, mimetype="text/plain")
        resp = redirect(target, code=302)
        resp.headers["Location"] = target
        return resp
    except Exception as exc:
        print(f"[Extras] Error en /ext: {type(exc).__name__}")
        return Response("Error al abrir la fuente extra.", status=500, mimetype="text/plain")

def bbdd_configurada() -> bool:
    # Los enlaces de la BBDD solo están disponibles si el servidor tiene conexión a Neon.
    return bool(os.environ.get("DATABASE_URL", "").strip())


def respuesta_sin_bbdd():
    # Devolvemos un error claro en vez de intentar descargar la BBDD local de Kodi.
    return jsonify({"error": "La BBDD de CineStress no está configurada en el servidor."}), 503


def rango_calidad(calidad: str) -> int:
    # Priorizamos 1080p y descartamos estrictamente 4K/UHD/DV.
    c = (calidad or "").lower().strip()
    if "1080" in c:
        return 1 if "3d" not in c else 2
    if any(k in c for k in ("4k", "2160", "uhd", "dv")):
        return 999
    if "720" in c or "hd" in c:
        return 3
    return 4


def mensaje_error_alldebrid(result: dict) -> str:
    # Traducimos los bloqueos de IP de AllDebrid a una explicación útil para el usuario.
    codigo = (result.get("code") or "").upper()
    mensaje = result.get("error") or "Error al resolver con AllDebrid"

    if codigo == "NO_SERVER" or "server not allowed" in mensaje.lower():
        ip = re.search(r"\(([\d.]+)\)", mensaje)
        ip_txt = f" ({ip.group(1)})" if ip else ""
        return (
            f"AllDebrid ha bloqueado la IP del servidor{ip_txt}. "
            "No es un fallo del enlace de 1fichier: AllDebrid no permite llamadas desde servidores o VPN. "
            "Añade esa IP en https://alldebrid.com/vpn/ con tu cuenta y reinténtalo, "
            "o usa la sección 'Fuentes extra'."
        )

    if codigo == "AUTH_BLOCKED":
        return (
            "AllDebrid ha bloqueado esta API Key por IP o geolocalización. "
            "Revisa las IPs permitidas en tu cuenta de AllDebrid o usa la sección 'Fuentes extra'."
        )

    return mensaje


# Control de frecuencia en memoria por IP y tipo de endpoint.
_rate_limits = defaultdict(list)


def _client_ip() -> str:
    # Usamos la primera IP de X-Forwarded-For cuando estamos detrás de un proxy.
    forwarded = request.headers.get("X-Forwarded-For", "")
    return forwarded.split(",")[0].strip() or request.remote_addr or "127.0.0.1"


def is_rate_limited(bucket: str, client_ip: str, max_reqs: int = 30, window_secs: int = 60) -> bool:
    # Evitamos que un cliente sature la BBDD o abuse de un endpoint concreto.
    now = time.time()
    key = (bucket, client_ip)
    valid_times = [t for t in _rate_limits[key] if now - t < window_secs]
    if len(valid_times) >= max_reqs:
        return True
    valid_times.append(now)
    _rate_limits[key] = valid_times
    return False


def is_search_rate_limited(client_ip: str, max_reqs: int = 30, window_secs: int = 60) -> bool:
    # Mantenemos el nombre para las búsquedas que ya lo usaban.
    return is_rate_limited("search", client_ip, max_reqs, window_secs)


@app.route("/api/search")
def catalog_search_endpoint():
    # Búsqueda en toda la BBDD para el buscador de la web del catálogo.
    if not bbdd_configurada():
        return respuesta_sin_bbdd()

    client_ip = _client_ip()
    if is_search_rate_limited(client_ip):
        return jsonify({"error": "Demasiadas peticiones. Espera un momento antes de volver a buscar."}), 429

    query = request.args.get("q", "").strip()
    item_type = request.args.get("type", "all").strip()
    try:
        limit = min(int(request.args.get("limit", 30)), 60)
    except ValueError:
        limit = 30

    if len(query) < 2:
        return jsonify([])

    try:
        return jsonify(search_catalog(query=query, item_type=item_type, limit=limit, include_links=False))
    except Exception as exc:
        print(f"[Catalog Search] Error: {type(exc).__name__}")
        return jsonify({"error": "No se pudo consultar la BBDD del catálogo."}), 500


@app.route("/api/media-options")
def media_options_endpoint():
    # Opciones de la BBDD: calidades para películas y temporadas/capítulos para series.
    if is_rate_limited("media-options", _client_ip(), max_reqs=120, window_secs=60):
        return jsonify({"error": "Demasiadas peticiones. Espera un momento."}), 429
    if not bbdd_configurada():
        return respuesta_sin_bbdd()

    try:
        tmdb_id = int(request.args.get("tmdb", ""))
    except (ValueError, TypeError):
        return jsonify({"error": "ID de TMDB no válido"}), 400

    item_type = request.args.get("type", "movie").strip()
    try:
        if item_type == "series":
            return jsonify({"type": "series", "structure": get_series_structure(tmdb_id)})

        options = [
            {
                "index": idx,
                "calidad": link.get("calidad") or "1080p",
                "audio": link.get("audio") or "Castellano",
                "info": link.get("info") or "",
            }
            for idx, link in enumerate(get_movie_links(tmdb_id))
        ]
        return jsonify({"type": "movie", "options": options})
    except Exception as exc:
        print(f"[Media Options] Error: {type(exc).__name__}")
        return jsonify({"error": "No se pudieron consultar los enlaces de la BBDD."}), 500


@app.route("/api/download", methods=["POST"])
def direct_download_endpoint():
    # Descarga directa de los enlaces 1fichier de la BBDD, resueltos con AllDebrid.
    if is_rate_limited("download", _client_ip(), max_reqs=20, window_secs=60):
        return Response("Demasiadas peticiones. Espera un momento.", status=429, mimetype="text/plain")
    if not bbdd_configurada():
        return respuesta_sin_bbdd()

    payload = request.get_json(silent=True) or request.form or {}
    if not isinstance(payload, dict):
        payload = {}
    ad_key = (payload.get("ad_key") or "").strip()
    if not ad_key:
        auth_header = request.headers.get("Authorization", "")
        ad_key = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else auth_header.strip()
    if not ad_key:
        return Response("Se requiere tu API Key de AllDebrid.", status=401, mimetype="text/plain")

    try:
        tmdb_id = int(payload.get("tmdb"))
    except (ValueError, TypeError):
        return Response("ID de TMDB no válido.", status=400, mimetype="text/plain")

    item_type = str(payload.get("type", "movie")).strip()
    try:
        if item_type == "series":
            season = int(payload.get("season", 1))
            episode = int(payload.get("episode", 1))
            links = get_series_links(tmdb_id, season, episode)
            if not links:
                return Response(f"No hay enlaces para T{season}xE{episode}.", status=404, mimetype="text/plain")

            candidatos = [link for link in links if rango_calidad(link.get("calidad", "")) < 999]
            candidatos.sort(key=lambda link: rango_calidad(link.get("calidad", "")))
            if not candidatos:
                return Response(f"No hay enlaces compatibles para T{season}xE{episode}.", status=404, mimetype="text/plain")

            ultimo_error = None
            for link in candidatos:
                url = decrypt_link(link.get("link") or "")
                if not url or "1fichier" not in url:
                    ultimo_error = "El enlace no pertenece a 1fichier."
                    continue
                result = resolve_stream_url(url, "alldebrid", {"ad_key": ad_key})
                if result.get("success") and result.get("stream_url"):
                    return redirect(result["stream_url"], code=303)
                ultimo_error = mensaje_error_alldebrid(result)

            return Response(f"No se pudo descargar el capítulo (último error: {ultimo_error}).", status=502, mimetype="text/plain")

        links = get_movie_links(tmdb_id)
        if not links:
            return Response("No hay enlaces para esta película.", status=404, mimetype="text/plain")

        try:
            index = int(payload.get("index", 0))
        except (ValueError, TypeError):
            index = 0
        if not 0 <= index < len(links):
            index = 0

        url = decrypt_link(links[index].get("link") or "")
        if not url or "1fichier" not in url:
            return Response("No se pudo descifrar el enlace original.", status=502, mimetype="text/plain")

        result = resolve_stream_url(url, "alldebrid", {"ad_key": ad_key})
        if result.get("success") and result.get("stream_url"):
            return redirect(result["stream_url"], code=303)

        return Response(f"Error al generar la descarga en AllDebrid: {mensaje_error_alldebrid(result)}", status=502, mimetype="text/plain")
    except Exception as exc:
        print(f"[Download BBDD] Error: {type(exc).__name__}")
        return Response("No se pudo generar la descarga desde la BBDD.", status=500, mimetype="text/plain")


@app.route("/api/extra-options", methods=["POST"])
def extra_options_endpoint():
    # Opciones de las fuentes extra: Torrentio y Peerflix en caché de AllDebrid.
    if is_rate_limited("extra-options", _client_ip(), max_reqs=30, window_secs=60):
        return jsonify({"error": "Demasiadas peticiones. Espera un momento."}), 429
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        payload = {}
    ad_key = (payload.get("ad_key") or "").strip()
    if not ad_key:
        return jsonify({"error": "Se requiere tu API Key de AllDebrid."}), 401

    try:
        tmdb_id = int(payload.get("tmdb"))
    except (ValueError, TypeError):
        return jsonify({"error": "ID de TMDB no válido"}), 400

    item_type = str(payload.get("type", "movie")).strip()
    if item_type not in ("movie", "series"):
        return jsonify({"error": "Tipo de contenido no válido"}), 400

    season = episode = None
    if item_type == "series":
        try:
            season = int(payload.get("season", 1))
            episode = int(payload.get("episode", 1))
        except (ValueError, TypeError):
            return jsonify({"error": "Temporada o episodio no válido"}), 400

    try:
        hits = get_extra_streams(
            tmdb_id=tmdb_id,
            item_type=item_type,
            request_id=None,
            title=(payload.get("title") or "").strip(),
            year=str(payload.get("year") or "")[:4],
            season=season,
            episode=episode,
            ad_key=ad_key,
            sources=["torrentio", "peerflix"],
        )
    except Exception as exc:
        print(f"[Extra Options] Error: {type(exc).__name__}")
        return jsonify({"error": "No se pudieron consultar las fuentes extra."}), 502

    options = []
    for idx, hit in enumerate(hits):
        token = encrypt_playback_token(json.dumps({"u": hit["url"]}))
        options.append({
            "index": idx,
            "source": hit.get("source") or "",
            "quality": hit.get("quality") or 0,
            "title": hit.get("title") or "",
            "size": hit.get("size") or 0,
            "seeders": hit.get("seeders") or 0,
            "token": token,
        })
    return jsonify({"type": item_type, "options": options})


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
