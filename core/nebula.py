import base64
import hashlib
import hmac
import json
import os
import re
import struct
import time
import zlib
from typing import Any

import requests
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

NEBULA_BASE_URLS = (
    "https://gitlab.com/NebulaCommunity/nebula2027/-/raw/main/",
)
NEBULA_INDEX_ID = "5e3201201b3f6408"
NEBULA_KEY_URLS = (
    "https://gitlab.com/NebulaCommunity/nebula-kodi-addon/-/raw/keys/key.json",
)
REQUEST_TIMEOUT = 20

# Patrón de la clave diaria publicada en Telegram (ej. HURQ-WGW3-QRRC-AJLP-AME7).
_CLAVE_RX = re.compile(r"\b([A-Z0-9]{4}(?:-[A-Z0-9]{4}){4})\b", re.IGNORECASE)


def normalizar_clave(clave: str) -> bytes:
    """Quitamos guiones y espacios y convertimos la clave diaria a mayúsculas."""
    limpia = re.sub(r"[\s-]+", "", (clave or "").strip()).upper()
    if not limpia:
        raise ValueError("La clave diaria de Nebula está vacía.")
    return limpia.encode("ascii")


def extraer_clave_de_texto(texto: str) -> str | None:
    """Extraemos la última clave con formato XXXX-XXXX-XXXX-XXXX-XXXX de un texto."""
    if not texto:
        return None
    coincidencias = _CLAVE_RX.findall(texto)
    if not coincidencias:
        return None
    return coincidencias[-1].upper()


def abrir_sobre_bruto(clave: bytes, blob: bytes) -> bytes:
    """Verificamos la etiqueta HMAC-SHA256 y desciframos el sobre con AES-128-CTR."""
    if len(blob) < 32:
        raise ValueError("Sobre Nebula demasiado corto.")

    enc = hmac.new(clave, b"nbx/enc", hashlib.sha256).digest()[:16]
    mac = hmac.new(clave, b"nbx/mac", hashlib.sha256).digest()

    iv = blob[:16]
    cifrado = blob[16:-16]
    etiqueta = blob[-16:]

    etiqueta_esperada = hmac.new(mac, iv + cifrado, hashlib.sha256).digest()[:16]
    if not hmac.compare_digest(etiqueta, etiqueta_esperada):
        raise ValueError("Etiqueta HMAC inválida al abrir sobre Nebula.")

    descifrador = Cipher(algorithms.AES(enc), modes.CTR(iv)).decryptor()
    return descifrador.update(cifrado) + descifrador.finalize()


def abrir_sobre_json(clave: bytes, blob: bytes) -> Any:
    """Abrimos un sobre comprimido con longitud de 4 bytes + zlib + JSON."""
    plano = abrir_sobre_bruto(clave, blob)
    if len(plano) < 4:
        raise ValueError("Contenido descifrado demasiado corto.")
    longitud = struct.unpack(">I", plano[:4])[0]
    if 4 + longitud > len(plano):
        raise ValueError("Longitud de carga útil inválida en sobre Nebula.")
    datos_comprimidos = plano[4 : 4 + longitud]
    return json.loads(zlib.decompress(datos_comprimidos).decode("utf-8"))


def verificar_y_decodificar_indice(idx_json: dict[str, Any]) -> dict[str, Any]:
    """Comprobamos sha256(k) y la firma Ed25519 de p antes de confiar en el índice."""
    k_bytes = base64.b64decode(idx_json["k"])
    if not hashlib.sha256(k_bytes).hexdigest().startswith(NEBULA_INDEX_ID):
        raise ValueError("La clave pública del índice Nebula no coincide con el ID esperado.")

    p_raw = base64.b64decode(idx_json["p"])
    firma = base64.b64decode(idx_json["s"])
    pub = Ed25519PublicKey.from_public_bytes(k_bytes)
    pub.verify(firma, p_raw)
    return json.loads(p_raw.decode("utf-8"))


def obtener_clave_datos(p: dict[str, Any], clave_dia: str) -> bytes:
    """Derivamos ranura y kr de la clave diaria y abrimos w[ranura]."""
    clave_bytes = normalizar_clave(clave_dia)
    ranura = hmac.new(clave_bytes, b"nbx/slot-id", hashlib.sha256).digest()[:6].hex()
    kr = hmac.new(clave_bytes, b"nbx/slot-key", hashlib.sha256).digest()

    ranuras = p.get("w") or {}
    if ranura not in ranuras:
        raise KeyError(f"La clave del día no corresponde a ninguna ranura activa ({ranura}).")

    sobre_clave = base64.b64decode(ranuras[ranura])
    return abrir_sobre_bruto(kr, sobre_clave)


def _descargar_recurso(ruta_relativa: str, timeout: int = REQUEST_TIMEOUT, reintentos: int = 5) -> bytes:
    """Descargamos un recurso de Nebula reintentando con espera ante HTTP 429 o errores temporales."""
    ultimo_error: Exception | None = None
    cabeceras = {"User-Agent": "CineStress-NebulaSync/1.0"}
    for base in NEBULA_BASE_URLS:
        url = base + ruta_relativa.lstrip("/")
        for intento in range(reintentos):
            try:
                resp = requests.get(url, headers=cabeceras, timeout=timeout)
                if resp.status_code == 429 or 500 <= resp.status_code < 600:
                    retry_after = resp.headers.get("Retry-After", "").strip()
                    espera = float(retry_after) if retry_after.isdigit() else min(30.0, 2.0 * (2 ** intento))
                    print(f"[Nebula] HTTP {resp.status_code} en {ruta_relativa}; reintentando en {espera:.0f}s...")
                    time.sleep(espera)
                    ultimo_error = requests.HTTPError(f"{resp.status_code} for url: {url}")
                    continue
                resp.raise_for_status()
                return resp.content
            except Exception as exc:
                ultimo_error = exc
                if intento < reintentos - 1:
                    time.sleep(min(15.0, 1.5 * (2 ** intento)))
    raise RuntimeError(f"No se pudo descargar {ruta_relativa} de Nebula: {ultimo_error}")


def descargar_indice_nebula(clave_dia: str) -> tuple[bytes, dict[str, Any]]:
    """Descargamos el índice principal, verificamos su firma y abrimos el índice b."""
    idx_raw = _descargar_recurso(NEBULA_INDEX_ID)
    idx_json = json.loads(idx_raw.decode("utf-8"))
    p = verificar_y_decodificar_indice(idx_json)
    clave_datos = obtener_clave_datos(p, clave_dia)
    indice_b = abrir_sobre_json(clave_datos, base64.b64decode(p["b"]))
    return clave_datos, indice_b


def descargar_objeto(nombre: str, clave_datos: bytes) -> dict[str, Any]:
    """Descargamos y desciframos un segmento o delta o/<nombre>."""
    blob = _descargar_recurso(f"o/{nombre}")
    return abrir_sobre_json(clave_datos, blob)


def _chat_coincide(mensaje: dict[str, Any], chat_id_objetivo: str) -> bool:
    """Comprobamos si el mensaje pertenece al canal o grupo configurado."""
    if not chat_id_objetivo:
        return True
    chat = mensaje.get("chat") or {}
    id_actual = str(chat.get("id") or "").strip()
    username = str(chat.get("username") or "").strip().lstrip("@").lower()
    objetivo = chat_id_objetivo.strip()
    if objetivo.startswith("@"):
        return username == objetivo.lstrip("@").lower()
    return id_actual == objetivo


def obtener_clave_remota(
    urls: tuple[str, ...] | list[str] | None = None,
    index_id: str | None = None,
    timeout: int = REQUEST_TIMEOUT,
) -> str | None:
    """Obtenemos la clave diaria firmada desde la rama pública keys (key.json)."""
    env_url = (os.environ.get("NEBULA_KEY_URL") or "").strip()
    fuentes = list(urls) if urls is not None else ([env_url] if env_url else list(NEBULA_KEY_URLS))
    esperado = (index_id or NEBULA_INDEX_ID).strip()
    cabeceras = {"User-Agent": "CineStress-NebulaSync/1.0"}

    for url in fuentes:
        if not url:
            continue
        try:
            resp = requests.get(url, headers=cabeceras, timeout=timeout)
            resp.raise_for_status()
            data = resp.json()
            payload = verificar_y_decodificar_indice_con_id(data, esperado)
            clave = extraer_clave_de_texto(str(payload.get("c") or ""))
            if clave:
                return clave
        except Exception as exc:
            print(f"[Nebula] No se pudo leer clave remota desde {url}: {exc}")
    return None


def verificar_y_decodificar_indice_con_id(idx_json: dict[str, Any], index_id: str) -> dict[str, Any]:
    """Comprobamos sha256(k) y la firma Ed25519 de p usando un ID de índice explícito."""
    k_bytes = base64.b64decode(idx_json["k"])
    if not hashlib.sha256(k_bytes).hexdigest().startswith(index_id):
        raise ValueError("La clave pública del índice Nebula no coincide con el ID esperado.")

    p_raw = base64.b64decode(idx_json["p"])
    firma = base64.b64decode(idx_json["s"])
    pub = Ed25519PublicKey.from_public_bytes(k_bytes)
    pub.verify(firma, p_raw)
    return json.loads(p_raw.decode("utf-8"))


def obtener_clave_telegram(
    bot_token: str | None = None,
    chat_id: str | None = None,
    timeout: int = REQUEST_TIMEOUT,
) -> str | None:
    """Leemos la clave diaria más reciente desde Telegram Bot API (getUpdates)."""
    token = (bot_token or os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
    if not token:
        print("[Nebula/Telegram] TELEGRAM_BOT_TOKEN no está configurado.")
        return None
    objetivo = (chat_id or os.environ.get("TELEGRAM_CHAT_ID") or "").strip()

    url = f"https://api.telegram.org/bot{token}/getUpdates"
    resp = requests.get(
        url,
        params={
            "limit": 100,
            "allowed_updates": json.dumps(
                ["channel_post", "edited_channel_post", "message", "edited_message"]
            ),
        },
        timeout=timeout,
    )
    resp.raise_for_status()
    data = resp.json()
    if not data.get("ok"):
        raise RuntimeError(f"Telegram Bot API devolvió error: {data.get('description')}")

    updates = data.get("result") or []
    chats_vistos: set[str] = set()
    for update in reversed(updates):
        for campo in ("channel_post", "edited_channel_post", "message", "edited_message"):
            msg = update.get(campo)
            if not isinstance(msg, dict):
                continue
            chat = msg.get("chat") or {}
            if chat.get("id") is not None:
                chats_vistos.add(str(chat.get("id")))
            if not _chat_coincide(msg, objetivo):
                continue
            texto = msg.get("text") or msg.get("caption") or ""
            clave = extraer_clave_de_texto(texto)
            if clave:
                return clave

    print(
        f"[Nebula/Telegram] Sin clave en {len(updates)} updates "
        f"(filtro TELEGRAM_CHAT_ID={objetivo or 'ninguno'}, chats vistos={sorted(chats_vistos)})."
    )
    return None


def obtener_clave_telethon(
    api_id: str | int | None = None,
    api_hash: str | None = None,
    string_session: str | None = None,
    chat_id: str | None = None,
    topic_id: str | int | None = None,
) -> str | None:
    """Leemos la clave diaria desde un grupo o canal privado usando sesión de usuario (Telethon)."""
    aid = str(api_id or os.environ.get("TELEGRAM_API_ID") or "").strip()
    ahash = (api_hash or os.environ.get("TELEGRAM_API_HASH") or "").strip()
    sess = (string_session or os.environ.get("TELEGRAM_STRING_SESSION") or "").strip()
    objetivo = (chat_id or os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
    tema = str(topic_id or os.environ.get("TELEGRAM_TOPIC_ID") or "").strip()
    if not (aid and ahash and sess and objetivo):
        faltan = [
            nombre
            for nombre, val in (
                ("TELEGRAM_API_ID", aid),
                ("TELEGRAM_API_HASH", ahash),
                ("TELEGRAM_STRING_SESSION", sess),
                ("TELEGRAM_CHAT_ID", objetivo),
            )
            if not val
        ]
        print(f"[Nebula/Telethon] Faltan variables: {', '.join(faltan)}")
        return None

    import asyncio
    from telethon import TelegramClient
    from telethon.sessions import StringSession
    from telethon.tl.types import InputMessagesFilterPinned

    def _buscar_en_mensaje(msg_obj: Any) -> tuple[str | None, list[int]]:
        texto = getattr(msg_obj, "raw_text", None) or getattr(msg_obj, "message", None) or ""
        clave = extraer_clave_de_texto(texto)
        if clave:
            return clave, []

        enlaces_msg: list[int] = []
        markup = getattr(msg_obj, "reply_markup", None)
        for row in getattr(markup, "rows", None) or []:
            for btn in getattr(row, "buttons", None) or []:
                btxt = getattr(btn, "text", "") or ""
                burl = getattr(btn, "url", "") or ""
                clave_btn = extraer_clave_de_texto(f"{btxt} {burl}")
                if clave_btn:
                    return clave_btn, []
                m = re.search(r"t\.me/c/\d+/(\d+)", burl)
                if m:
                    enlaces_msg.append(int(m.group(1)))
        return None, enlaces_msg

    async def _leer() -> str | None:
        async with TelegramClient(StringSession(sess), int(aid), ahash) as client:
            entidad: Any = int(objetivo) if objetivo.lstrip("-").isdigit() else objetivo
            candidatos: list[tuple[float, str]] = []

            def _registrar(msg_obj: Any) -> None:
                clave, _ = _buscar_en_mensaje(msg_obj)
                if not clave:
                    return
                dt = getattr(msg_obj, "edit_date", None) or getattr(msg_obj, "date", None)
                ts = dt.timestamp() if dt is not None else 0.0
                candidatos.append((ts, clave))

            # Buscamos en el historial completo del grupo (todos los temas y mensajes editados).
            for consulta in ("Clave del catálogo", "Clave"):
                vistos = 0
                async for msg in client.iter_messages(entidad, search=consulta, limit=20):
                    vistos += 1
                    _registrar(msg)
                if candidatos:
                    candidatos.sort(key=lambda item: item[0], reverse=True)
                    return candidatos[0][1]
                print(f"[Nebula/Telethon] Sin clave en búsqueda {consulta!r} ({vistos} mensajes).")

            if tema.isdigit():
                msg_tema = await client.get_messages(entidad, ids=int(tema))
                if msg_tema is not None:
                    _registrar(msg_tema)
                    if candidatos:
                        return candidatos[0][1]

            intentos: list[dict[str, Any]] = []
            if tema.isdigit():
                intentos.append({"reply_to": int(tema), "limit": 30})
            intentos.append({"filter": InputMessagesFilterPinned(), "limit": 20})

            for kwargs in intentos:
                vistos = 0
                enlaces_pendientes: list[int] = []
                async for msg in client.iter_messages(entidad, **kwargs):
                    vistos += 1
                    clave, enlaces = _buscar_en_mensaje(msg)
                    if clave:
                        _registrar(msg)
                    enlaces_pendientes.extend(enlaces)

                if candidatos:
                    candidatos.sort(key=lambda item: item[0], reverse=True)
                    return candidatos[0][1]

                if enlaces_pendientes:
                    destinos = await client.get_messages(entidad, ids=list(dict.fromkeys(enlaces_pendientes)))
                    for dest in destinos or []:
                        if dest is not None:
                            _registrar(dest)
                    if candidatos:
                        candidatos.sort(key=lambda item: item[0], reverse=True)
                        return candidatos[0][1]

                print(
                    f"[Nebula/Telethon] Sin clave en {vistos} mensajes "
                    f"(enlaces={enlaces_pendientes[:5]}, filtro={ {k: v for k, v in kwargs.items() if k != 'filter'} })."
                )
        return None

    return asyncio.run(_leer())


def parsear_rango_http(range_header: str | None) -> tuple[int, int | None] | None:
    """Extraemos (inicio, fin) de una cabecera HTTP Range: bytes=inicio-fin."""
    if not range_header:
        return None
    m = re.match(r"^\s*bytes=(\d+)-(\d*)\s*$", range_header, re.IGNORECASE)
    if not m:
        return None
    inicio = int(m.group(1))
    fin = int(m.group(2)) if m.group(2) else None
    if fin is not None and fin < inicio:
        return None
    return inicio, fin


def crear_descifrador_ctr(key_hex: str, nonce_hex: str, offset_bytes: int = 0):
    """Creamos un descifrador AES-128-CTR posicionado en el bloque de offset_bytes."""
    key = bytes.fromhex(key_hex)
    nonce = bytes.fromhex(nonce_hex)
    if len(key) != 16 or len(nonce) != 16:
        raise ValueError("key_hex y nonce_hex deben tener exactamente 16 bytes (32 hex).")
    block_index = max(0, offset_bytes) // 16
    iv_int = (int.from_bytes(nonce, "big") + block_index) % (1 << 128)
    counter_iv = iv_int.to_bytes(16, "big")
    return Cipher(algorithms.AES(key), modes.CTR(counter_iv)).decryptor()


def iterar_stream_descifrado(
    upstream_resp: requests.Response,
    key_hex: str,
    nonce_hex: str,
    descarte_inicial: int = 0,
    offset_bloque: int = 0,
    chunk_size: int = 262144,
):
    """Desciframos en streaming un flujo .dat con AES-128-CTR descartando el desfase inicial."""
    descifrador = crear_descifrador_ctr(key_hex, nonce_hex, offset_bytes=offset_bloque)
    pendiente_descartar = max(0, descarte_inicial)
    try:
        for trozo in upstream_resp.iter_content(chunk_size=chunk_size):
            if not trozo:
                continue
            plano = descifrador.update(trozo)
            if pendiente_descartar > 0:
                if len(plano) <= pendiente_descartar:
                    pendiente_descartar -= len(plano)
                    continue
                plano = plano[pendiente_descartar:]
                pendiente_descartar = 0
            if plano:
                yield plano
        cola = descifrador.finalize()
        if cola and pendiente_descartar < len(cola):
            yield cola[pendiente_descartar:]
    finally:
        upstream_resp.close()
