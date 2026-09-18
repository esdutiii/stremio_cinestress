import re

# Definimos la lista blanca de tablas permitidas en la base de datos (todas las secciones)
ALLOWED_TABLES = {
    "pelis",
    "series",
    "enlaces_pelis",
    "enlaces_series",
    "colecciones_pelis",
    "menus",
    "keys",
    "version",
    "applied_updates"
}

# Palabras clave y comandos peligrosos que jamás permitiremos ejecutar
DANGEROUS_KEYWORDS = [
    r"\bDROP\b",
    r"\bALTER\b",
    r"\bTRUNCATE\b",
    r"\bDELETE\b",
    r"\bCREATE\s+(USER|ROLE|DATABASE|TABLE)\b",
    r"\bGRANT\b",
    r"\bREVOKE\b",
    r"\bATTACH\b",
    r"\bDETACH\b",
    r"\bPRAGMA\b",
    r"\bEXEC\b",
    r"\bVACUUM\b",
    r";\s*--"
]

DANGEROUS_REGEX = re.compile("|".join(DANGEROUS_KEYWORDS), re.IGNORECASE)

class SQLSecurityException(Exception):
    # Excepción personalizada para intentos de inyección o sentencias no autorizadas
    pass

def sanitize_and_validate_statements(sql_text: str) -> list[str]:
    # Validamos que el texto SQL contenga únicamente inserciones seguras sobre tablas permitidas
    if not sql_text or not sql_text.strip():
        return []

    # Comprobamos que el archivo no supere un límite prudencial (ej. 50 MB)
    if len(sql_text) > 50 * 1024 * 1024:
        raise SQLSecurityException("El archivo SQL supera el tamaño máximo permitido de 50 MB.")

    valid_statements = []
    # Separamos las sentencias por punto y coma
    raw_statements = sql_text.split(";")

    for raw in raw_statements:
        stmt = raw.strip()
        if not stmt:
            continue

        # Comprobamos si contiene alguna palabra clave destructiva
        if DANGEROUS_REGEX.search(stmt):
            raise SQLSecurityException(f"Sentencia SQL bloqueada por contener comandos peligrosos: {stmt[:60]}...")

        # Normalizamos espacios para inspeccionar la estructura de la sentencia
        normalized = " ".join(stmt.split())
        match = re.match(r"^INSERT\s+(OR\s+(REPLACE|IGNORE)\s+)?INTO\s+([a-zA-Z0-9_]+)", normalized, re.IGNORECASE)
        
        if not match:
            # Si no es un INSERT INTO legítimo, lo rechazamos
            raise SQLSecurityException(f"Operación SQL no autorizada (solo permitimos INSERT): {stmt[:60]}...")

        table_name = match.group(3).lower()
        if table_name not in ALLOWED_TABLES:
            raise SQLSecurityException(f"Tabla no autorizada en la actualización: '{table_name}'")

        valid_statements.append(stmt + ";")

    return valid_statements
