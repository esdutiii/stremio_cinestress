import base64
import hashlib
import hmac
import json
import os
import sqlite3
import struct
import sys
import zlib

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api import index as api_index
from core import bbdd_streams, database, nebula
from scripts import generate_catalog, sync_nebula


def _seal_raw(key: bytes, plaintext: bytes) -> bytes:
    enc = hmac.new(key, b"nbx/enc", hashlib.sha256).digest()[:16]
    mac = hmac.new(key, b"nbx/mac", hashlib.sha256).digest()
    iv = b"\x01" * 16
    encryptor = Cipher(algorithms.AES(enc), modes.CTR(iv)).encryptor()
    ct = encryptor.update(plaintext) + encryptor.finalize()
    tag = hmac.new(mac, iv + ct, hashlib.sha256).digest()[:16]
    return iv + ct + tag


def _seal_json(key: bytes, obj) -> bytes:
    comp = zlib.compress(json.dumps(obj).encode("utf-8"))
    payload = struct.pack(">I", len(comp)) + comp + b"\x00\x00"
    return _seal_raw(key, payload)


def test_extraer_clave_de_texto():
    msg = "Estado del día 👉\nClave de hoy\nhurq-wgw3-qrrc-ajlp-ame7\nDisfrutad!"
    assert nebula.extraer_clave_de_texto(msg) == "HURQ-WGW3-QRRC-AJLP-AME7"
    assert nebula.extraer_clave_de_texto("Sin clave aquí") is None


def test_sobres_y_firma_ed25519_y_ranura(monkeypatch):
    clave_dia = "HURQ-WGW3-QRRC-AJLP-AME7"
    clave_norm = nebula.normalizar_clave(clave_dia)
    assert clave_norm == b"HURQWGW3QRRCAJLPAME7"

    ranura = hmac.new(clave_norm, b"nbx/slot-id", hashlib.sha256).digest()[:6].hex()
    kr = hmac.new(clave_norm, b"nbx/slot-key", hashlib.sha256).digest()
    data_key = b"K" * 32

    indice_b = {"schema": [], "seg": [], "dl": []}
    p_obj = {
        "b": base64.b64encode(_seal_json(data_key, indice_b)).decode("ascii"),
        "w": {ranura: base64.b64encode(_seal_raw(kr, data_key)).decode("ascii")},
    }
    p_raw = json.dumps(p_obj).encode("utf-8")

    priv = Ed25519PrivateKey.generate()
    pub_bytes = priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    fake_id = hashlib.sha256(pub_bytes).hexdigest()[:16]
    monkeypatch.setattr(nebula, "NEBULA_INDEX_ID", fake_id)

    idx_json = {
        "k": base64.b64encode(pub_bytes).decode("ascii"),
        "p": base64.b64encode(p_raw).decode("ascii"),
        "s": base64.b64encode(priv.sign(p_raw)).decode("ascii"),
    }

    p_dec = nebula.verificar_y_decodificar_indice(idx_json)
    assert nebula.obtener_clave_datos(p_dec, clave_dia) == data_key
    assert nebula.abrir_sobre_json(data_key, base64.b64decode(p_dec["b"])) == indice_b

    # Comprobamos que una etiqueta alterada falla al abrir el sobre.
    corrupto = bytearray(_seal_raw(kr, data_key))
    corrupto[-1] ^= 0xFF
    with pytest.raises(ValueError):
        nebula.abrir_sobre_bruto(kr, bytes(corrupto))


def test_obtener_clave_telegram_filtra_chat(monkeypatch):
    class FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "ok": True,
                "result": [
                    {
                        "channel_post": {
                            "chat": {"id": -100111, "username": "otro_canal"},
                            "text": "AAAA-BBBB-CCCC-DDDD-EEEE",
                        }
                    },
                    {
                        "channel_post": {
                            "chat": {"id": -100999, "username": "nebula_privado"},
                            "text": "Clave de hoy: HURQ-WGW3-QRRC-AJLP-AME7",
                        }
                    },
                ],
            }

    monkeypatch.setattr(nebula.requests, "get", lambda *a, **kw: FakeResp())
    clave = nebula.obtener_clave_telegram(bot_token="123:abc", chat_id="-100999")
    assert clave == "HURQ-WGW3-QRRC-AJLP-AME7"


def test_sync_nebula_segmentos_y_deltas(tmp_path, monkeypatch):
    db_file = tmp_path / "nebula_test.sqlite"
    db_file.touch()
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_file))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL_DIRECT", raising=False)

    schema = [
        {"name": "rb_titles", "cols": ["id", "media_type", "tmdb_id", "imdb_id", "title", "year"]},
        {"name": "rb_movie_links", "cols": ["id", "tmdb_id", "url", "quality", "audio", "info"]},
        {"name": "rb_episode_links", "cols": ["id", "tmdb_id", "season", "episode", "url", "quality", "audio", "info"]},
    ]
    indice_b = {
        "schema": schema,
        "seg": [
            {"t": 1, "n": "seg_m1", "h": "h1"},
            {"t": 2, "n": "seg_e1", "h": "h2"},
        ],
        "dl": [
            {"t": 1, "q": 10, "n": "dl_10", "h": "hd10"},
        ],
    }
    objetos = {
        "seg_m1": {
            "t": 1,
            "r": [
                [1, "603", "https://1fichier.com/?matrix1080", "1080p", "esp", "x264"],
                [2, "603", "https://1fichier.com/?matrix_borrar", "720p", "esp", ""],
            ],
        },
        "seg_e1": {
            "t": 2,
            "r": [
                [10, "1396", 1, 1, "https://1fichier.com/?bb_s1e1", "1080p", "esp", ""],
            ],
        },
        "dl_10": {
            "q": 10,
            "u": [[1, [[3, "603", "https://1fichier.com/?matrix_nuevo", "1080p", "esp", "REMUX"]]]],
            "d": [[1, [2]]],
        },
    }

    monkeypatch.setattr(sync_nebula, "descargar_indice_nebula", lambda k: (b"k" * 32, indice_b))
    monkeypatch.setattr(sync_nebula, "descargar_objeto", lambda n, k: objetos[n])

    res1 = sync_nebula.sync_nebula(explicit_key="HURQ-WGW3-QRRC-AJLP-AME7")
    assert res1 == {"segments_synced": 2, "rows_upserted": 3, "deltas_applied": 1}

    # Una segunda pasada con los mismos hashes no descarga ni aplica nada de nuevo.
    res2 = sync_nebula.sync_nebula(explicit_key="HURQ-WGW3-QRRC-AJLP-AME7")
    assert res2 == {"segments_synced": 0, "rows_upserted": 0, "deltas_applied": 0}

    conn = sqlite3.connect(db_file)
    urls_pelis = [r[0] for r in conn.execute("SELECT url FROM nebula_movie_links ORDER BY id").fetchall()]
    urls_series = [r[0] for r in conn.execute("SELECT url FROM nebula_episode_links ORDER BY id").fetchall()]
    conn.close()

    assert urls_pelis == [
        "https://1fichier.com/?matrix1080",
        "https://1fichier.com/?matrix_nuevo",
    ]
    assert urls_series == ["https://1fichier.com/?bb_s1e1"]


def test_bbdd_streams_integra_nebula_y_deduplica(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://usuario:clave@localhost/pruebas")
    monkeypatch.setattr(
        bbdd_streams,
        "get_movie_links",
        lambda tmdb: [{"link": "enc_1", "calidad": "1080p", "audio": "esp", "info": "Original"}],
    )
    monkeypatch.setattr(bbdd_streams, "decrypt_link", lambda link: "https://1fichier.com/?comun")
    monkeypatch.setattr(bbdd_streams, "_estados_keepalive", lambda urls: {})
    monkeypatch.setattr(
        bbdd_streams,
        "get_nebula_movie_links",
        lambda tmdb: [
            {"url": "https://1fichier.com/?comun", "calidad": "1080p", "audio": "esp", "info": "Duplicado"},
            {"url": "https://1fichier.com/?nebula_extra", "calidad": "720p", "audio": "esp", "info": "AAC"},
        ],
    )

    salida = bbdd_streams.get_bbdd_streams(tmdb_id=603, item_type="movie")
    assert [item["url"] for item in salida] == [
        "https://1fichier.com/?comun",
        "https://1fichier.com/?nebula_extra",
    ]
    assert salida[1]["info"] == "Nebula · AAC"


def test_webhook_telegram_nebula(monkeypatch):
    guardados = {}
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "secreto-super-seguro")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "-100999")
    monkeypatch.setattr(api_index, "save_nebula_state", lambda k, v: guardados.update({k: v}))

    client = api_index.app.test_client()
    r_bad = client.post(
        "/api/telegram/nebula-webhook",
        json={"channel_post": {"chat": {"id": -100999}, "text": "HURQ-WGW3-QRRC-AJLP-AME7"}},
        headers={"X-Telegram-Bot-Api-Secret-Token": "incorrecto"},
    )
    assert r_bad.status_code == 403

    r_ok = client.post(
        "/api/telegram/nebula-webhook",
        json={"channel_post": {"chat": {"id": -100999}, "text": "Clave: HURQ-WGW3-QRRC-AJLP-AME7"}},
        headers={"X-Telegram-Bot-Api-Secret-Token": "secreto-super-seguro"},
    )
    assert r_ok.status_code == 200
    assert r_ok.get_json() == {"ok": True, "saved": True}
    assert guardados == {"last_key": "HURQ-WGW3-QRRC-AJLP-AME7"}


def test_estructura_series_incluye_nebula(tmp_path, monkeypatch):
    db_file = tmp_path / "estructura.sqlite"
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE enlaces_series (tmdb INTEGER, temporada INTEGER, episodio INTEGER)")
    conn.execute("CREATE TABLE nebula_episode_links (id INTEGER PRIMARY KEY, tmdb INTEGER, temporada INTEGER, episodio INTEGER, url TEXT, calidad TEXT, audio TEXT, info TEXT)")
    conn.execute("INSERT INTO enlaces_series VALUES (1396, 1, 1)")
    conn.execute("INSERT INTO nebula_episode_links VALUES (1, 1396, 1, 2, 'https://1fichier.com/?e2', '1080p', 'esp', '')")
    conn.execute("INSERT INTO nebula_episode_links VALUES (2, 1396, 2, 1, 'https://1fichier.com/?s2e1', '1080p', 'esp', '')")
    conn.commit()
    conn.close()

    monkeypatch.setenv("SQLITE_DB_PATH", str(db_file))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL_DIRECT", raising=False)

    assert database.get_series_structure(1396) == {1: [1, 2], 2: [1]}


def test_combinar_y_deduplicar_catalogo():
    base = [
        {"tmdb": 603, "type": "movie", "title": "Matrix Base", "updated": "2026-12-01"},
        {"tmdb": 100, "type": "movie", "title": "Otra", "updated": "2026-12-02"},
    ]
    neb = [
        {"tmdb": 603, "type": "movie", "title": "Matrix Nebula", "updated": "2026-12-10"},
        {"tmdb": 999, "type": "movie", "title": "Nueva Nebula", "updated": "2026-12-11"},
    ]
    res = generate_catalog._combinar_y_deduplicar(base, neb, limit=10)
    assert [(r["tmdb"], r["title"]) for r in res] == [
        (999, "Nueva Nebula"),
        (603, "Matrix Nebula"),
        (100, "Otra"),
    ]


def test_descifrado_streaming_ctr_con_range(monkeypatch):
    key = bytes.fromhex("1873b027c6668f37d73fb340be478b31")
    nonce = bytes.fromhex("038812f87e7f571ae6e97d6cb598a8b6")
    plano_original = b"0123456789ABCDEF" * 6 + b"FINAL_DEL_VIDEO"
    cifrador = Cipher(algorithms.AES(key), modes.CTR(nonce)).encryptor()
    cifrado = cifrador.update(plano_original) + cifrador.finalize()

    assert nebula.parsear_rango_http("bytes=19-49") == (19, 49)
    assert nebula.parsear_rango_http("bytes=100-") == (100, None)
    assert nebula.parsear_rango_http("invalido") is None

    class FakeUpstream:
        status_code = 206
        headers = {"Content-Range": f"bytes 16-49/{len(cifrado)}"}

        def iter_content(self, chunk_size=262144):
            yield cifrado[16:33]
            yield cifrado[33:50]

        def close(self):
            return None

    monkeypatch.setattr(
        api_index,
        "resolve_stream_url",
        lambda url, provider, creds: {"success": True, "stream_url": "https://cdn.example/video.dat"},
    )
    monkeypatch.setattr(api_index.requests, "get", lambda *a, **kw: FakeUpstream())

    token = api_index.encrypt_playback_token(
        json.dumps({
            "u": "https://1fichier.com/?test123",
            "t": "bbdd",
            "k": key.hex(),
            "n": nonce.hex(),
        })
    )
    cfg_token = api_index.encrypt_playback_token(json.dumps({"provider": "alldebrid", "ad_key": "ad-test"}))

    client = api_index.app.test_client()
    resp = client.get(f"/{cfg_token}/dl/{token}", headers={"Range": "bytes=19-49"})
    assert resp.status_code == 206
    assert resp.headers["Content-Range"] == f"bytes 19-49/{len(cifrado)}"
    assert resp.data == plano_original[19:50]


def test_obtener_clave_remota_valida_firma(monkeypatch):
    priv = Ed25519PrivateKey.generate()
    pub_bytes = priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    fake_id = hashlib.sha256(pub_bytes).hexdigest()[:16]
    payload = json.dumps({"v": 1, "c": "O7WI-ZKT3-SHJ5-T4B7-P2TV", "ts": 1798733620}).encode("utf-8")

    class FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "k": base64.b64encode(pub_bytes).decode("ascii"),
                "p": base64.b64encode(payload).decode("ascii"),
                "s": base64.b64encode(priv.sign(payload)).decode("ascii"),
            }

    monkeypatch.setattr(nebula.requests, "get", lambda *a, **kw: FakeResp())
    assert nebula.obtener_clave_remota(urls=("https://example/key.json",), index_id=fake_id) == "O7WI-ZKT3-SHJ5-T4B7-P2TV"
    # Un ID distinto debe rechazarse por huella inválida.
    assert nebula.obtener_clave_remota(urls=("https://example/key.json",), index_id="0000000000000000") is None


def test_normalizar_y_deduplicar_enlaces_1fichier():
    assert bbdd_streams.normalizar_url_1fichier("https://www.1fichier.com/?AbCdEf&af=123") == "https://1fichier.com/?AbCdEf"
    assert bbdd_streams.normalizar_url_1fichier("https://1fichier.com/?AbCdEf#frag") == "https://1fichier.com/?AbCdEf"
    assert bbdd_streams.normalizar_url_1fichier("https://1fichier.com/?abcdef") != bbdd_streams.normalizar_url_1fichier("https://1fichier.com/?AbCdEf")

    candidatos = [
        {"url": "https://www.1fichier.com/?AbCdEf&af=99", "calidad": "1080p", "audio": "esp", "info": "", "rank": 1, "estado": None, "index": 0},
        {"url": "https://1fichier.com/?AbCdEf", "calidad": "1080p", "audio": "esp", "info": "REMUX", "rank": 1, "estado": "ok", "index": 1},
        {"url": "https://1fichier.com/?OtroId", "calidad": "720p", "audio": "esp", "info": "", "rank": 3, "estado": None, "index": 2},
    ]
    res = bbdd_streams.deduplicar_enlaces(candidatos)
    assert len(res) == 2
    assert res[0]["estado"] == "ok"
    assert res[0]["info"] == "REMUX"
    assert res[1]["url"] == "https://1fichier.com/?OtroId"


def test_sync_nebula_reinicia_estado_si_cambia_index_id(tmp_path, monkeypatch):
    db_file = tmp_path / "nebula_fork.sqlite"
    db_file.touch()
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_file))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL_DIRECT", raising=False)

    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE nebula_state (key TEXT PRIMARY KEY, value TEXT, updated_at TEXT)")
    conn.execute("CREATE TABLE nebula_segments (name TEXT PRIMARY KEY, hash TEXT, table_name TEXT, applied_at TEXT)")
    conn.execute("CREATE TABLE nebula_deltas (q INTEGER PRIMARY KEY, name TEXT, hash TEXT, applied_at TEXT)")
    conn.execute("INSERT INTO nebula_state (key, value) VALUES ('schema_v2_keys', '1')")
    conn.execute("INSERT INTO nebula_state (key, value) VALUES ('index_id', 'ccaac3cf9cef6032')")
    conn.execute("INSERT INTO nebula_segments (name, hash, table_name) VALUES ('old_seg', 'old_hash', 'rb_movie_links')")
    conn.execute("INSERT INTO nebula_deltas (q, name, hash) VALUES (1, 'old_dl', 'old_h')")
    conn.commit()
    conn.close()

    monkeypatch.setattr(sync_nebula, "descargar_indice_nebula", lambda k: (b"k" * 32, {"schema": [], "seg": [], "dl": []}))
    sync_nebula.sync_nebula(explicit_key="O7WI-ZKT3-SHJ5-T4B7-P2TV")

    conn = sqlite3.connect(db_file)
    segs = conn.execute("SELECT COUNT(*) FROM nebula_segments").fetchone()[0]
    deltas = conn.execute("SELECT COUNT(*) FROM nebula_deltas").fetchone()[0]
    idx_id = conn.execute("SELECT value FROM nebula_state WHERE key='index_id'").fetchone()[0]
    conn.close()

    assert segs == 0
    assert deltas == 0
    assert idx_id == nebula.NEBULA_INDEX_ID
