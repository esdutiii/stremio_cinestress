import os
import sys
import pytest

# Añadimos la raíz de stremio
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.sql_validator import sanitize_and_validate_statements, SQLSecurityException
from core.crypto import encrypt_playback_token, decrypt_playback_token
from api.index import app

def test_sql_validator_blocks_attacks():
    # 1. Comprobamos que bloquea comandos destructivos
    dangerous_payloads = [
        "DROP TABLE pelis;",
        "TRUNCATE TABLE series;",
        "DELETE FROM pelis WHERE 1=1;",
        "ALTER TABLE pelis ADD COLUMN malicioso TEXT;",
        "CREATE USER hacker WITH PASSWORD '1234';",
        "GRANT ALL PRIVILEGES ON DATABASE neondb TO hacker;",
        "ATTACH DATABASE '/etc/passwd' AS pwn;",
        "INSERT INTO usuarios (user, pass) VALUES ('admin', 'pwned');", # Tabla no permitida
        "INSERT INTO pelis (tmdb) VALUES (1); DROP TABLE pelis; --"
    ]

    for payload in dangerous_payloads:
        try:
            sanitize_and_validate_statements(payload)
            assert False, f"El validador debió bloquear la sentencia: {payload}"
        except SQLSecurityException:
            pass # Bloqueado correctamente

def test_sql_validator_accepts_valid_statements():
    # Comprobamos que admite sentencias legítimas de actualización de contenido
    valid_payload = """
    INSERT OR REPLACE INTO pelis (tmdb, titulo, plot) VALUES (101, 'Matrix', 'Sci-fi');
    INSERT OR REPLACE INTO enlaces_pelis (link, tmdb, calidad) VALUES ('https://1fichier.com/?test123', 101, '1080p');
    INSERT OR REPLACE INTO series (tmdb, titulo) VALUES (202, 'Dark');
    INSERT OR REPLACE INTO menus (id, nombre) VALUES (1, 'Accion');
    """
    statements = sanitize_and_validate_statements(valid_payload)
    assert len(statements) == 4
    assert "Matrix" in statements[0]

def test_sql_validator_blocks_crypto_and_version_tables():
    # Comprobamos que las tablas críticas (keys, version, applied_updates) estén protegidas contra modificación
    blocked_payloads = [
        "INSERT OR REPLACE INTO keys (id, key) VALUES (1, 'llave_maliciosa');",
        "INSERT OR REPLACE INTO version (id, version) VALUES (1, '9.9.9');",
        "INSERT OR REPLACE INTO applied_updates (filename) VALUES ('update_fake.up');",
        "UPDATE keys SET key = 'compromised';"
    ]
    for payload in blocked_payloads:
        try:
            sanitize_and_validate_statements(payload)
            assert False, f"Debió bloquearse la manipulación de tabla crítica: {payload}"
        except SQLSecurityException:
            pass

def test_playback_token_encryption_and_integrity():
    # Comprobamos que los tokens de reproducción están autenticados y no son Base64 plano
    original_url = "https://1fichier.com/?securetokenxyz123"
    token = encrypt_playback_token(original_url)

    # El token no debe contener el texto plano de la URL
    assert "1fichier" not in token
    assert "securetokenxyz123" not in token

    # Descifrado correcto
    recovered = decrypt_playback_token(token)
    assert recovered == original_url

    # Manipulación de token (tampering) debe ser rechazada
    tampered = token[:-4] + "WXYZ"
    assert decrypt_playback_token(tampered) is None

def test_debug_endpoint_is_protected():
    # Comprobamos que /debug/config rechaza accesos no autorizados
    client = app.test_client()
    
    # Petición pública directa -> 403 Forbidden
    res = client.get("/debug/config")
    assert res.status_code == 403
    assert "error" in res.get_json()

    # Con clave incorrecta -> 403 Forbidden
    res_wrong = client.get("/debug/config?secret=clave_inventada")
    assert res_wrong.status_code == 403

def test_http_security_headers():
    # Comprobamos las cabeceras HTTP de hardening
    client = app.test_client()
    res = client.get("/health")
    assert res.status_code == 200
    assert res.headers.get("X-Content-Type-Options") == "nosniff"
    assert res.headers.get("X-Frame-Options") == "DENY"
    assert res.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"

def test_search_rate_limiter():
    # Comprobamos que el rate limiting en /api/search bloquee tras 30 peticiones por minuto
    from api.index import _search_rate_limits
    _search_rate_limits.clear()
    client = app.test_client()
    
    # Las primeras 30 peticiones deben procesarse con normalidad
    for _ in range(30):
        res = client.get("/api/search?q=test")
        assert res.status_code == 200
        
    # La petición 31 debe devolver 429 Too Many Requests
    res_blocked = client.get("/api/search?q=test")
    assert res_blocked.status_code == 429
    assert "Demasiadas peticiones" in res_blocked.get_json()["error"]
    _search_rate_limits.clear()

def test_catalog_no_hardcoded_passwords():
    # Comprobamos que no exista una contraseña fija por defecto
    from core.catalog_search import CATALOG_PASSWORD, search_catalog
    if "CATALOG_PASSWORD" not in os.environ:
        assert CATALOG_PASSWORD == ""
    
    # Comprobamos que la búsqueda de catálogo no exponga enlaces por defecto
    results = search_catalog("Avatar", item_type="movie")
    if results:
        first = results[0]
        assert "links_enc" not in first
        assert "enlaces" not in first

def test_media_options_and_download_endpoints_security():
    # Comprobamos validación y seguridad en endpoints de descarga para iPad
    client = app.test_client()
    
    # /api/media-options sin tmdb debe responder 400
    res = client.get("/api/media-options")
    assert res.status_code == 400
    
    # /api/download mediante GET debe ser rechazado (405) para impedir el paso de claves en query strings
    res_get = client.get("/api/download?tmdb=335977&type=movie")
    assert res_get.status_code == 405
    
    # /api/download mediante POST sin ad_key en el cuerpo debe responder 401
    res_post_no_key = client.post("/api/download", data={"tmdb": 335977, "type": "movie"})
    assert res_post_no_key.status_code == 401
    assert "Se requiere tu API Key" in res_post_no_key.get_data(as_text=True)

if __name__ == "__main__":
    print("Ejecutando pruebas de seguridad...")
    test_sql_validator_blocks_attacks()
    print("[OK] Validador SQL: Bloqueo de ataques verificado.")
    test_sql_validator_accepts_valid_statements()
    print("[OK] Validador SQL: Inserciones de contenido legítimas aceptadas.")
    test_sql_validator_blocks_crypto_and_version_tables()
    print("[OK] Validador SQL: Protección de tablas críticas (keys, version) verificada.")
    test_playback_token_encryption_and_integrity()
    print("[OK] Cifrado de playback: Tokens cifrados y autenticados (anti-tampering).")
    test_debug_endpoint_is_protected()
    print("[OK] Endpoint debug: Acceso público bloqueado con 403.")
    test_http_security_headers()
    print("[OK] Cabeceras HTTP: Cabeceras de seguridad activas.")
    test_search_rate_limiter()
    print("[OK] Rate Limiter: Protección contra abusos en /api/search verificada.")
    test_catalog_no_hardcoded_passwords()
    print("[OK] Catálogo: Eliminación de contraseñas fijas y no exposición de enlaces verificada.")
    test_media_options_and_download_endpoints_security()
    print("[OK] Descargas iPad: Protección de endpoints /api/media-options y /api/download verificada.")
    print("Todas las pruebas de seguridad han sido superadas con éxito!")

