import os
import sys
import json
import base64
import time
from collections import defaultdict
from flask import Flask, jsonify, request, redirect, Response, render_template_string, send_from_directory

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

from core.database import get_movie_links, get_series_links, get_movie_title, get_series_structure, get_movie_meta, get_series_meta
from core.crypto import decrypt_link, encrypt_playback_token, decrypt_playback_token
from core.id_mapper import get_tmdb_id
from core.resolvers import resolve_stream_url
from core.extra_sources import get_extra_streams, es_url_permitida
from core.catalog_search import search_catalog, format_poster, format_backdrop

app = Flask(__name__, static_folder=os.path.join(parent_dir, "static"), static_url_path="/static")

# Definimos el manifiesto base oficial de Stremio
ADDON_MANIFEST = {
    "id": "org.cinestress.1fichier",
    "version": "1.1.0",
    "name": "CineStress (AllDebrid)",
    "description": "Películas y series procedentes de la BBDD de CineStress/Kodi, resueltas en streaming mediante AllDebrid.",
    "resources": [
        {
            "name": "stream",
            "types": ["movie", "series"],
            "idPrefixes": ["tt", "tmdb:"]
        },
        {
            "name": "meta",
            "types": ["movie", "series"],
            "idPrefixes": ["tmdb:"]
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
        
        cfg_payload = json.dumps({
            "provider": "alldebrid",
            "ad_key": ad_key,
            "extras": {
                "torrentio": bool((data.get("extras") or {}).get("torrentio")),
                "peerflix": bool((data.get("extras") or {}).get("peerflix")),
            },
        })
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

def get_enabled_extra_sources(user_cfg: dict) -> list[str]:
    # Las fuentes extra se activan desde la web; sin ese ajuste no se consulta nada.
    extras = user_cfg.get("extras")
    if not isinstance(extras, dict):
        return []
    return [nombre for nombre in ("torrentio", "peerflix") if extras.get(nombre) is True]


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
    provider_eff, credentials = get_effective_credentials(user_cfg)
    
    # Verificamos si se cuenta con credenciales activas
    has_key = bool(credentials.get("ad_key"))
    manifest["behaviorHints"] = {
        "configurable": True,
        "configurationRequired": not has_key
    }
    if not has_key:
        manifest["description"] = "⚠️ Configuración requerida: Introduce tu API Key de AllDebrid en la web del complemento para activar el streaming."
    elif get_enabled_extra_sources(user_cfg):
        manifest["description"] = "Películas y series de CineStress resueltas con AllDebrid, más fuentes extra de Torrentio y Peerflix en caché (1080p o inferior)."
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

    links = get_movie_links(tmdb_id) or []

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

    # Las fuentes extra van siempre después de las de CineStress
    extra_sources = get_enabled_extra_sources(user_cfg)
    if extra_sources:
        meta = get_movie_meta(tmdb_id) or {}
        streams.extend(build_extra_streams(
            tmdb_id=tmdb_id,
            item_type="movie",
            request_id=clean_id,
            title=meta.get("titulo") or get_movie_title(tmdb_id) or "",
            year=str(meta.get("fecha") or "")[:4],
            season=None,
            episode=None,
            ad_key=credentials["ad_key"],
            sources=extra_sources,
            host_url=host_url,
            config=config,
        ))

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

    links = get_series_links(tmdb_id, season, episode) or []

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

    # Las fuentes extra van siempre después de las de CineStress
    extra_sources = get_enabled_extra_sources(user_cfg)
    if extra_sources:
        meta = get_series_meta(tmdb_id) or {}
        streams.extend(build_extra_streams(
            tmdb_id=tmdb_id,
            item_type="series",
            request_id=series_id,
            title=meta.get("titulo") or "",
            year=str(meta.get("fecha") or "")[:4],
            season=season,
            episode=episode,
            ad_key=credentials["ad_key"],
            sources=extra_sources,
            host_url=host_url,
            config=config,
        ))

    return jsonify({"streams": streams})

@app.route("/meta/<item_type>/<path:id_str>")
@app.route("/<config>/meta/<item_type>/<path:id_str>")
def meta_endpoint(item_type, id_str, config=None):
    from urllib.parse import unquote
    # Servimos los metadatos oficiales para que Stremio renderice la ficha sin depender de otros addons
    clean_id = unquote(id_str).replace(".json", "")
    tmdb_id = get_tmdb_id(clean_id, item_type=item_type)
    if not tmdb_id:
        return jsonify({"meta": None})

    if item_type == "movie":
        data = get_movie_meta(tmdb_id)
        if not data:
            return jsonify({"meta": None})

        poster_url = format_poster(data.get("poster") or "")
        backdrop_url = format_backdrop(data.get("fondo") or "")
        genres = [g.strip() for g in (data.get("genero") or "").split(",") if g.strip()]

        meta_obj = {
            "id": f"tmdb:{tmdb_id}",
            "type": "movie",
            "name": data.get("titulo") or "Película",
            "poster": poster_url,
            "background": backdrop_url,
            "description": data.get("plot") or "",
            "releaseInfo": str(data.get("fecha") or ""),
            "imdbRating": str(data.get("rating") or ""),
            "genres": genres
        }
        return jsonify({"meta": meta_obj})

    elif item_type == "series":
        data = get_series_meta(tmdb_id)
        if not data:
            return jsonify({"meta": None})

        poster_url = format_poster(data.get("poster") or "")
        backdrop_url = format_backdrop(data.get("fondo") or "")
        genres = [g.strip() for g in (data.get("genero") or "").split(",") if g.strip()]
        structure = get_series_structure(tmdb_id)

        videos = []
        for s in sorted(structure.keys()):
            for e in sorted(structure[s]):
                videos.append({
                    "id": f"tmdb:{tmdb_id}:{s}:{e}",
                    "title": f"T{s}xE{e:02d}",
                    "season": s,
                    "episode": e
                })

        meta_obj = {
            "id": f"tmdb:{tmdb_id}",
            "type": "series",
            "name": data.get("titulo") or "Serie",
            "poster": poster_url,
            "background": backdrop_url,
            "description": data.get("plot") or "",
            "releaseInfo": str(data.get("fecha") or ""),
            "imdbRating": str(data.get("rating") or ""),
            "genres": genres,
            "videos": videos
        }
        return jsonify({"meta": meta_obj})

    return jsonify({"meta": None})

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

# Control de frecuencia en memoria para peticiones de búsqueda
_search_rate_limits = defaultdict(list)

def is_search_rate_limited(client_ip: str, max_reqs: int = 30, window_secs: int = 60) -> bool:
    # Comprobamos si la IP supera el límite de peticiones en la ventana temporal
    now = time.time()
    valid_times = [t for t in _search_rate_limits[client_ip] if now - t < window_secs]
    if len(valid_times) >= max_reqs:
        return True
    valid_times.append(now)
    _search_rate_limits[client_ip] = valid_times
    return False

@app.route("/api/search")
def catalog_search_endpoint():
    # Endpoint de búsqueda seguro para el catálogo web con control de frecuencia
    client_ip = request.headers.get("X-Forwarded-For", request.remote_addr or "127.0.0.1").split(",")[0].strip()
    if is_search_rate_limited(client_ip, max_reqs=30, window_secs=60):
        return jsonify({"error": "Demasiadas peticiones. Por favor, espera un momento antes de volver a buscar."}), 429

    q = request.args.get("q", "").strip()
    item_type = request.args.get("type", "all").strip()
    try:
        limit = min(int(request.args.get("limit", 30)), 60)
    except ValueError:
        limit = 30

    if not q or len(q) < 2:
        return jsonify([])

    try:
        # Buscamos metadatos limpios sin adjuntar enlaces debrid en la respuesta pública
        results = search_catalog(query=q, item_type=item_type, limit=limit, include_links=False)
        return jsonify(results)
    except Exception as e:
        print(f"[Catalog Search Error] {e}")
        return jsonify({"error": str(e)}), 500

@app.route("/api/media-options")
def media_options_endpoint():
    # Devolvemos las opciones de temporadas y capítulos o calidades sin exponer URLs directas
    tmdb_str = request.args.get("tmdb", "").strip()
    item_type = request.args.get("type", "movie").strip()
    try:
        tmdb_id = int(tmdb_str)
    except ValueError:
        return jsonify({"error": "ID de TMDB no válido"}), 400

    if item_type == "series":
        structure = get_series_structure(tmdb_id)
        return jsonify({"type": "series", "structure": structure})
    else:
        links = get_movie_links(tmdb_id)
        options = []
        for idx, it in enumerate(links):
            options.append({
                "index": idx,
                "calidad": it.get("calidad") or "1080p",
                "audio": it.get("audio") or "Castellano",
                "info": it.get("info") or ""
            })
        return jsonify({"type": "movie", "options": options})

@app.route("/api/download", methods=["POST"])
def direct_download_endpoint():
    # Resuelve la descarga directa con AllDebrid sin exponer credenciales en URL/query string
    payload = request.get_json(silent=True) or request.form or {}
    
    # Extraemos la API key exclusivamente desde el body o cabecera Authorization
    ad_key = payload.get("ad_key", "").strip() if isinstance(payload, dict) else ""
    if not ad_key:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.lower().startswith("bearer "):
            ad_key = auth_header[7:].strip()
        elif auth_header:
            ad_key = auth_header.strip()

    if not ad_key:
        return Response("Se requiere tu API Key de AllDebrid en el cuerpo de la petición.", status=401, mimetype="text/plain")

    tmdb_val = payload.get("tmdb")
    item_type = str(payload.get("type", "movie")).strip()
    try:
        tmdb_id = int(tmdb_val)
    except (ValueError, TypeError):
        return Response("ID de TMDB no válido.", status=400, mimetype="text/plain")

    if item_type == "series":
        try:
            season = int(payload.get("season", 1))
            episode = int(payload.get("episode", 1))
        except (ValueError, TypeError):
            return Response("Temporada o episodio no válido.", status=400, mimetype="text/plain")

        links = get_series_links(tmdb_id, season, episode)
        if not links:
            return Response(f"No se encontraron enlaces para la temporada {season} episodio {episode}.", status=404, mimetype="text/plain")

        # Asignamos prioridades: 1080p > HD/720p > SD, y descartamos estrictamente enlaces 4K / UHD / DV
        def quality_rank(calidad: str) -> int:
            c = (calidad or "").lower().strip()
            if "1080" in c:
                return 1 if "3d" not in c else 2
            if any(k in c for k in ["4k", "2160", "uhd", "dv"]):
                return 999  # Excluimos 4K completamente
            if "720" in c or "hd" in c:
                return 3
            return 4  # SD u otras calidades estándar inferiores

        candidate_links = [it for it in links if quality_rank(it.get("calidad", "")) < 999]
        candidate_links.sort(key=lambda it: quality_rank(it.get("calidad", "")))

        if not candidate_links:
            return Response(f"No hay enlaces compatibles (sin 4K) disponibles para la temporada {season} episodio {episode}.", status=404, mimetype="text/plain")

        # Rotamos secuencialmente por cada espejo disponible hasta que uno resuelva correctamente
        stream_url = None
        last_error = None
        for idx, candidate in enumerate(candidate_links):
            raw = candidate.get("link")
            if not raw:
                continue
            decrypted = decrypt_link(raw)
            if not decrypted or "1fichier" not in decrypted:
                last_error = "No se pudo descifrar el enlace o no pertenece a 1fichier"
                print(f"[Download Series] Espejo #{idx+1}/{len(candidate_links)} ({candidate.get('calidad')}) no válido al descifrar, rotamos al siguiente...")
                continue

            cal = candidate.get("calidad") or "1080p"
            print(f"[Download Series] Probando enlace #{idx+1}/{len(candidate_links)} ({cal}) para T{season}xE{episode}...")
            result = resolve_stream_url(decrypted, "alldebrid", {"ad_key": ad_key})
            if result.get("success") and result.get("stream_url"):
                stream_url = result["stream_url"]
                print(f"[Download Series OK] Espejo #{idx+1} ({cal}) resuelto con éxito: {stream_url[:100]}...")
                break
            else:
                last_error = result.get("error", "Error al resolver con AllDebrid")
                print(f"[Download Series Fail] Espejo #{idx+1} ({cal}) no disponible ({last_error}), rotamos al siguiente...")

        if not stream_url:
            return Response(f"No se pudo descargar el capítulo tras probar {len(candidate_links)} enlaces disponibles (último error: {last_error}).", status=502, mimetype="text/plain")

        if request.headers.get("Accept") == "application/json":
            return jsonify({"success": True, "stream_url": stream_url})

        resp = redirect(stream_url, code=303)
        resp.headers["Access-Control-Allow-Origin"] = "*"
        resp.headers["Location"] = stream_url
        return resp

    else:
        links = get_movie_links(tmdb_id)
        if not links:
            return Response("No se encontraron enlaces para esta película.", status=404, mimetype="text/plain")

        raw_link = None
        try:
            link_idx = int(payload.get("index", 0))
            if 0 <= link_idx < len(links):
                raw_link = links[link_idx]["link"]
            elif links:
                raw_link = links[0]["link"]
        except (ValueError, TypeError):
            if links:
                raw_link = links[0]["link"]

        if not raw_link:
            return Response("No se encontraron enlaces para esta película.", status=404, mimetype="text/plain")

        decrypted_url = decrypt_link(raw_link)
        if not decrypted_url or "1fichier" not in decrypted_url:
            return Response("No se pudo descifrar el enlace original.", status=502, mimetype="text/plain")

        # Desrestringimos el enlace directamente con AllDebrid
        result = resolve_stream_url(decrypted_url, "alldebrid", {"ad_key": ad_key})
        if result.get("success") and result.get("stream_url"):
            stream_url = result["stream_url"]
            print(f"[Download OK] Redirigiendo descarga directa a: {stream_url[:100]}...")

            # Si el cliente solicita explícitamente JSON, devolvemos la URL en formato JSON
            if request.headers.get("Accept") == "application/json":
                return jsonify({"success": True, "stream_url": stream_url})

            # Para formularios estándar de Safari/navegador usamos 303 See Other
            resp = redirect(stream_url, code=303)
            resp.headers["Access-Control-Allow-Origin"] = "*"
            resp.headers["Location"] = stream_url
            return resp

        error_msg = result.get("error", "No se pudo desrestringir el enlace.")
        return Response(f"Error al generar descarga en AllDebrid: {error_msg}", status=502, mimetype="text/plain")

if __name__ == "__main__":
    # Ejecución local de prueba
    port = int(os.environ.get("PORT", 7000))
    print(f"Iniciando addon de Stremio en http://localhost:{port} ...")
    app.run(host="0.0.0.0", port=port, debug=False)
