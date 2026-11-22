import hashlib
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone

from core.database import get_connection

# Límites de entrada del addon: títulos distintos por ventana y castigos graduados.
LIMITE_ITEMS = 60
VENTANA_SEGUNDOS = 600
CASTIGOS = (30 * 60, 2 * 3600, 24 * 3600)

# Aviso que devuelve PeLis cuando bloquea una configuración.
_AVISO_RX = None
_HASTA_RX = None

_MEM_EVENTOS: dict[tuple[str, int], set[str]] = {}
_MEM_BLOQUEOS: dict[str, dict] = {}
_MEM_LOCK = threading.Lock()

_TABLAS_LISTAS = False
_PG_DESHABILITADO_HASTA = 0.0
_LIMPIEZA_CADA = 200
_LLAMADAS = 0


def _entero_env(nombre: str, defecto: int) -> int:
    try:
        return max(1, int(os.environ.get(nombre, defecto)))
    except (TypeError, ValueError):
        return defecto


def huella_de(texto: str) -> str:
    # Guardamos solo una huella: ni la clave de AllDebrid ni el uid de PeLis en claro.
    return hashlib.sha256((texto or "").encode("utf-8")).hexdigest()[:16]


def clave_de_cliente(ad_key: str, ip: str = "") -> str:
    # El cupo va con la cuenta de debrid; sin clave caemos a la IP.
    if (ad_key or "").strip():
        return f"ad:{huella_de(ad_key.strip())}"
    return f"ip:{huella_de((ip or 'sin-ip').strip())}"


def _conexion():
    # Usamos PostgreSQL si está configurado; si falla, no reintentamos en 5 minutos.
    global _PG_DESHABILITADO_HASTA
    url = (os.environ.get("DATABASE_URL") or "").strip()
    if not url.startswith(("postgres://", "postgresql://")):
        return None
    ahora = time.time()
    if ahora < _PG_DESHABILITADO_HASTA:
        return None
    try:
        return get_connection(url)
    except Exception:
        _PG_DESHABILITADO_HASTA = ahora + 300
        return None


def _asegurar_tablas(cur):
    # Creamos las tablas la primera vez que se usa el limitador en este proceso.
    global _TABLAS_LISTAS
    if _TABLAS_LISTAS:
        return
    cur.execute(
        "CREATE TABLE IF NOT EXISTS rate_eventos ("
        " clave TEXT NOT NULL,"
        " ventana BIGINT NOT NULL,"
        " item TEXT NOT NULL,"
        " PRIMARY KEY (clave, ventana, item))"
    )
    cur.execute(
        "CREATE TABLE IF NOT EXISTS rate_bloqueos ("
        " clave TEXT PRIMARY KEY,"
        " hasta BIGINT NOT NULL,"
        " motivo TEXT,"
        " strikes INTEGER NOT NULL DEFAULT 1,"
        " ultima BIGINT NOT NULL DEFAULT 0)"
    )
    _TABLAS_LISTAS = True


def _limpiar(cur, ahora: int, ventana: int) -> None:
    # Borramos ventanas viejas y bloqueos caducados para no crecer sin límite.
    cur.execute("DELETE FROM rate_eventos WHERE ventana < %s", (ahora // ventana - 6,))
    cur.execute("DELETE FROM rate_bloqueos WHERE hasta < %s AND ultima < %s", (ahora, ahora - 7 * 86400))


def _bloqueo_pg(clave: str) -> dict | None:
    conn = _conexion()
    if conn is None:
        return None
    try:
        cur = conn.cursor()
        _asegurar_tablas(cur)
        cur.execute("SELECT hasta, motivo, strikes FROM rate_bloqueos WHERE clave = %s", (clave,))
        fila = cur.fetchone()
        conn.commit()
        if not fila:
            return None
        return {"hasta": int(fila["hasta"]), "motivo": fila["motivo"], "strikes": int(fila["strikes"])}
    except Exception:
        conn.rollback()
        return None
    finally:
        conn.close()


def _bloqueo_mem(clave: str) -> dict | None:
    with _MEM_LOCK:
        guardado = _MEM_BLOQUEOS.get(clave)
        return dict(guardado) if guardado else None


def _bloqueo(clave: str) -> dict | None:
    return _bloqueo_pg(clave) or _bloqueo_mem(clave) or None


def _registrar_pg(clave: str, ventana_id: int, item: str) -> int | None:
    conn = _conexion()
    if conn is None:
        return None
    try:
        cur = conn.cursor()
        _asegurar_tablas(cur)
        cur.execute(
            "INSERT INTO rate_eventos (clave, ventana, item) VALUES (%s, %s, %s)"
            " ON CONFLICT DO NOTHING",
            (clave, ventana_id, item),
        )
        cur.execute(
            "SELECT COUNT(*) AS total FROM rate_eventos WHERE clave = %s AND ventana = %s",
            (clave, ventana_id),
        )
        total = int(cur.fetchone()["total"])
        conn.commit()
        return total
    except Exception:
        conn.rollback()
        return None
    finally:
        conn.close()


def _registrar_mem(clave: str, ventana_id: int, item: str) -> int:
    with _MEM_LOCK:
        if len(_MEM_EVENTOS) > 2000:
            _MEM_EVENTOS.clear()
        _MEM_EVENTOS.setdefault((clave, ventana_id), set()).add(item)
        return len(_MEM_EVENTOS[(clave, ventana_id)])


def _registrar(clave: str, ventana_id: int, item: str) -> int:
    total = _registrar_pg(clave, ventana_id, item)
    if total is None:
        total = _registrar_mem(clave, ventana_id, item)
    return total


def _guardar_bloqueo(clave: str, hasta: int, motivo: str, strikes: int, ultima: int) -> None:
    conn = _conexion()
    if conn is not None:
        try:
            cur = conn.cursor()
            _asegurar_tablas(cur)
            cur.execute(
                "INSERT INTO rate_bloqueos (clave, hasta, motivo, strikes, ultima)"
                " VALUES (%s, %s, %s, %s, %s)"
                " ON CONFLICT (clave) DO UPDATE SET"
                " hasta = EXCLUDED.hasta, motivo = EXCLUDED.motivo,"
                " strikes = EXCLUDED.strikes, ultima = EXCLUDED.ultima",
                (clave, hasta, motivo, strikes, ultima),
            )
            conn.commit()
            return
        except Exception:
            conn.rollback()
        finally:
            conn.close()

    with _MEM_LOCK:
        _MEM_BLOQUEOS[clave] = {
            "hasta": hasta,
            "motivo": motivo,
            "strikes": strikes,
            "ultima": ultima,
        }


def _infringir(clave: str, motivo: str) -> dict:
    # Cada reincidencia dentro de 24 h sube el castigo: 30 min, 2 h y 24 h.
    ahora = int(time.time())
    anterior = _bloqueo(clave) or {}
    strikes = 1
    if anterior and anterior.get("hasta", 0) > 0 and ahora - anterior.get("ultima", 0) <= 86400:
        strikes = min(int(anterior.get("strikes", 1)) + 1, len(CASTIGOS))
    castigo = CASTIGOS[strikes - 1]
    hasta = ahora + castigo
    _guardar_bloqueo(clave, hasta, motivo, strikes, ahora)
    return {"hasta": hasta, "motivo": motivo, "strikes": strikes}


def permitir(cliente: str, item: str) -> dict:
    # Cuenta títulos distintos por ventana y devuelve el estado del cupo.
    if os.environ.get("RATE_LIMIT_ENABLED", "1").strip() in ("0", "false", "no"):
        return {"ok": True, "hasta": None, "restantes": None, "motivo": None}

    global _LLAMADAS
    limite = _entero_env("RATE_LIMIT_ITEMS", LIMITE_ITEMS)
    ventana = _entero_env("RATE_LIMIT_WINDOW", VENTANA_SEGUNDOS)
    ahora = int(time.time())

    vigente = _bloqueo(cliente)
    if vigente and vigente["hasta"] > ahora:
        return {
            "ok": False,
            "hasta": vigente["hasta"],
            "restantes": 0,
            "motivo": vigente.get("motivo") or "límite de títulos",
        }

    total = _registrar(cliente, ahora // ventana, item)
    if total > limite:
        nuevo = _infringir(cliente, f"más de {limite} títulos en {ventana // 60} min")
        return {"ok": False, "hasta": nuevo["hasta"], "restantes": 0, "motivo": nuevo["motivo"]}

    _LLAMADAS += 1
    if _LLAMADAS % _LIMPIEZA_CADA == 0:
        conn = _conexion()
        if conn is not None:
            try:
                cur = conn.cursor()
                _asegurar_tablas(cur)
                _limpiar(cur, ahora, ventana)
                conn.commit()
            except Exception:
                conn.rollback()
            finally:
                conn.close()

    return {"ok": True, "hasta": None, "restantes": max(0, limite - total), "motivo": None}


def esta_bloqueado_fuente(fuente: str) -> dict | None:
    # Estado de bloqueo de una fuente externa (por ejemplo, la configuración de PeLis).
    ahora = int(time.time())
    guardado = _bloqueo(fuente)
    if guardado and guardado["hasta"] > ahora:
        return guardado
    return None


def bloquear_fuente(fuente: str, hasta: int, motivo: str = "bloqueo de la fuente") -> None:
    # Guardamos el aviso del addon externo sin tocar los strikes del usuario.
    anterior = _bloqueo(fuente) or {}
    _guardar_bloqueo(
        fuente,
        int(hasta),
        motivo,
        int(anterior.get("strikes", 1)),
        int(anterior.get("ultima", 0)),
    )


def _zona_horaria():
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo("Europe/Madrid")
    except Exception:
        # Sin base de datos de zonas horarias usamos CET, que es lo que aplica en invierno.
        return timezone(timedelta(hours=1))


def hasta_de_aviso(texto: str, ahora: float | None = None) -> int | None:
    # Leemos "hasta el 23/11 a las 23:26"; si no hay fecha, suponemos 24 h.
    global _AVISO_RX, _HASTA_RX
    if _AVISO_RX is None:
        _AVISO_RX = re.compile(r"demasiadas peticiones|queda bloqueado|bloqueado para", re.IGNORECASE)
        _HASTA_RX = re.compile(
            r"hasta\s+el\s+(\d{1,2})/(\d{1,2})\s+a\s+las\s+(\d{1,2}):(\d{2})",
            re.IGNORECASE,
        )
    texto = texto or ""
    if not _AVISO_RX.search(texto):
        return None

    referencia = time.time() if ahora is None else ahora
    match = _HASTA_RX.search(texto)
    if not match:
        return int(referencia + 86400)

    dia, mes, hora, minuto = (int(valor) for valor in match.groups())
    zona = _zona_horaria()
    try:
        fecha = datetime(datetime.now(zona).year, mes, dia, hora, minuto, tzinfo=zona)
    except ValueError:
        return int(referencia + 86400)
    if fecha.timestamp() < referencia - 86400:
        try:
            fecha = fecha.replace(year=fecha.year + 1)
        except ValueError:
            return int(referencia + 86400)
    return int(fecha.timestamp())


def reiniciar_para_pruebas() -> None:
    # Vaciamos el estado en memoria para que las pruebas no dependan del orden.
    global _LLAMADAS, _TABLAS_LISTAS
    with _MEM_LOCK:
        _MEM_EVENTOS.clear()
        _MEM_BLOQUEOS.clear()
    _LLAMADAS = 0
    _TABLAS_LISTAS = False
