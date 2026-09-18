import base64
import re
from urllib import parse

try:
    from Cryptodome.Cipher import AES
except ImportError:
    from Crypto.Cipher import AES

# Clave e IV base para los enlaces de 1fichier del addon Moria / CineStress
P3_KEY_B64 = b'hTh8uRnL5bX8PZC6Tc3t46nVDFfBpB6Tjw3qazQThpexpg8bLdimevNHj5vJR0nP'

def decrypt_link(encrypted_link: str) -> str:
    # Decodificamos la clave e IV principales
    key_iv = base64.b64decode(P3_KEY_B64)
    iv = key_iv[:16]
    key = key_iv[16:]
    
    # Creamos el descifrador en modo OFB
    cipher = AES.new(key, AES.MODE_OFB, iv)
    
    # Decodificamos el enlace cifrado en base64 urlsafe y aplicamos el descifrado
    raw_ciphertext = base64.urlsafe_b64decode(encrypted_link)
    decrypted_bytes = cipher.decrypt(raw_ciphertext)
    
    # Devolvemos la URL legible
    return decrypted_bytes.decode('utf-8', errors='ignore')

def decode_p3_base64(value: str) -> bytes:
    # Decodificamos el formato base64 invertido por mitades usado en las actualizaciones
    if not isinstance(value, bytes):
        value = parse.unquote(value).encode()
    else:
        value = parse.unquote(value)
        
    value = re.sub(rb'\?', b'', value)
    pad_needed = len(value) % 4
    padding = b''
    if pad_needed:
        padding = b'=' * (4 - pad_needed)
        
    half_index = int((len(value) + len(padding)) / 4)
    reordered = value[:half_index][::-1] + value[half_index:][::-1]
    return base64.b64decode(reordered + padding)

# Clave derivada para proteger tokens de reproducción en memoria del servidor
import os
import hashlib

_DEFAULT_SALT = b"cinestress_token_hardening_salt_2026"
_SERVER_SECRET = (os.environ.get("SERVER_SECRET_KEY") or os.environ.get("DATABASE_URL") or "cinestress_default_secret_key").encode("utf-8")
_DERIVED_KEY = hashlib.sha256(_SERVER_SECRET + _DEFAULT_SALT).digest()

def encrypt_playback_token(raw_url: str) -> str:
    # Ciframos el token usando AES-EAX autenticado para evitar exposición de URLs en texto plano
    cipher = AES.new(_DERIVED_KEY, AES.MODE_EAX)
    ciphertext, tag = cipher.encrypt_and_digest(raw_url.encode("utf-8"))
    payload = cipher.nonce + tag + ciphertext
    return base64.urlsafe_b64encode(payload).decode("utf-8").rstrip("=")

def decrypt_playback_token(token: str) -> str | None:
    # Desciframos y validamos la autenticidad del token
    try:
        padded = token + "=" * ((4 - len(token) % 4) % 4)
        raw_bytes = base64.urlsafe_b64decode(padded)
        if len(raw_bytes) < 32:
            # Compatibilidad con tokens antiguos
            try:
                decoded = raw_bytes.decode("utf-8")
                if "1fichier.com" in decoded:
                    return decoded
            except Exception:
                pass
            return None

        nonce = raw_bytes[:16]
        tag = raw_bytes[16:32]
        ciphertext = raw_bytes[32:]

        cipher = AES.new(_DERIVED_KEY, AES.MODE_EAX, nonce=nonce)
        decrypted = cipher.decrypt_and_verify(ciphertext, tag)
        return decrypted.decode("utf-8")
    except Exception:
        # Fallback de compatibilidad si el token antiguo era base64 simple
        try:
            padded = token + "=" * ((4 - len(token) % 4) % 4)
            plain = base64.urlsafe_b64decode(padded).decode("utf-8")
            if "1fichier.com" in plain:
                return plain
        except Exception:
            pass
        return None
