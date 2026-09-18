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
    # 2. Comprobamos que admite sentencias legítimas de actualización de Kodi
    valid_payload = """
    INSERT OR REPLACE INTO pelis (tmdb, titulo, plot) VALUES (101, 'Matrix', 'Sci-fi');
    INSERT OR REPLACE INTO enlaces_pelis (link, tmdb, calidad) VALUES ('https://1fichier.com/?test123', 101, '1080p');
    INSERT OR REPLACE INTO series (tmdb, titulo) VALUES (202, 'Dark');
    INSERT OR REPLACE INTO version (id, version) VALUES (1, '3.3.11');
    """
    statements = sanitize_and_validate_statements(valid_payload)
    assert len(statements) == 4
    assert "Matrix" in statements[0]

def test_playback_token_encryption_and_integrity():
    # 3. Comprobamos que los tokens de reproducción están autenticados y no son Base64 plano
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
    # 4. Comprobamos que /debug/config rechaza accesos no autorizados
    client = app.test_client()
    
    # Petición pública directa -> 403 Forbidden
    res = client.get("/debug/config")
    assert res.status_code == 403
    assert "error" in res.get_json()

    # Con clave incorrecta -> 403 Forbidden
    res_wrong = client.get("/debug/config?secret=clave_inventada")
    assert res_wrong.status_code == 403

def test_http_security_headers():
    # 5. Comprobamos las cabeceras HTTP de hardening
    client = app.test_client()
    res = client.get("/health")
    assert res.status_code == 200
    assert res.headers.get("X-Content-Type-Options") == "nosniff"
    assert res.headers.get("X-Frame-Options") == "DENY"
    assert res.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"

if __name__ == "__main__":
    print("Ejecutando pruebas de seguridad...")
    test_sql_validator_blocks_attacks()
    print("[OK] Validador SQL: Bloqueo de ataques verificado.")
    test_sql_validator_accepts_valid_statements()
    print("[OK] Validador SQL: Inserciones legítimas aceptadas.")
    test_playback_token_encryption_and_integrity()
    print("[OK] Cifrado de playback: Tokens cifrados y autenticados (anti-tampering).")
    test_debug_endpoint_is_protected()
    print("[OK] Endpoint debug: Acceso público bloqueado con 403.")
    test_http_security_headers()
    print("[OK] Cabeceras HTTP: Cabeceras de seguridad activas.")
    print("Todas las pruebas de seguridad han sido superadas con éxito!")
