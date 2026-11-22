import os
import sys
import time
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import rate_limit


@pytest.fixture(autouse=True)
def _solo_memoria(monkeypatch):
    # Las pruebas no deben tocar la base de datos real ni dejar el entorno cambiado.
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(rate_limit, "_conexion", lambda: None)
    rate_limit.reiniciar_para_pruebas()
    yield
    rate_limit.reiniciar_para_pruebas()


def test_cuenta_titulos_distintos_y_no_los_reintentos():
    for numero in range(rate_limit.LIMITE_ITEMS):
        assert rate_limit.permitir("ad:abc", f"movie:{numero}")["ok"]

    # Repetir el mismo título no gasta cupo.
    assert rate_limit.permitir("ad:abc", "movie:1")["ok"]

    bloqueado = rate_limit.permitir("ad:abc", "movie:nuevo")
    assert not bloqueado["ok"]
    assert bloqueado["hasta"] > int(time.time())
    assert "títulos" in bloqueado["motivo"]


def test_el_cupo_es_por_cuenta_y_no_por_dispositivo():
    for numero in range(rate_limit.LIMITE_ITEMS):
        rate_limit.permitir("ad:uno", f"movie:{numero}")

    otro = rate_limit.permitir("ad:dos", "movie:1")

    assert otro["ok"]


def test_castigo_graduado_por_reincidencia(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_ITEMS", "1")
    ahora = [1_700_000_000]
    monkeypatch.setattr(rate_limit.time, "time", lambda: ahora[0])

    assert rate_limit.permitir("ad:x", "movie:1")["ok"]
    primero = rate_limit.permitir("ad:x", "movie:2")
    assert not primero["ok"]
    assert primero["hasta"] - ahora[0] == rate_limit.CASTIGOS[0]

    ahora[0] += rate_limit.CASTIGOS[0] + 1
    assert rate_limit.permitir("ad:x", "movie:3")["ok"]
    segundo = rate_limit.permitir("ad:x", "movie:4")

    assert not segundo["ok"]
    assert segundo["hasta"] - ahora[0] == rate_limit.CASTIGOS[1]


def test_el_bloqueo_caduca(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_ITEMS", "1")
    ahora = [1_700_000_000]
    monkeypatch.setattr(rate_limit.time, "time", lambda: ahora[0])

    rate_limit.permitir("ad:y", "movie:1")
    assert not rate_limit.permitir("ad:y", "movie:2")["ok"]

    ahora[0] += rate_limit.CASTIGOS[0] + 1
    assert rate_limit.permitir("ad:y", "movie:3")["ok"]


def test_clave_de_cliente_no_expone_la_clave():
    clave = rate_limit.clave_de_cliente("clave-secreta", "1.2.3.4")

    assert clave.startswith("ad:")
    assert "clave-secreta" not in clave
    assert rate_limit.clave_de_cliente("", "1.2.3.4").startswith("ip:")


def test_hasta_de_aviso_lee_la_fecha_de_pelis():
    texto = (
        "Demasiadas peticiones: más de 60 títulos o episodios en 10 minutos. "
        "El addon queda bloqueado para esta configuración 24 horas, hasta el 23/11 a las 23:26."
    )

    hasta = rate_limit.hasta_de_aviso(texto)

    assert hasta is not None
    fecha = datetime.fromtimestamp(hasta, rate_limit._zona_horaria())
    assert (fecha.month, fecha.day, fecha.hour, fecha.minute) == (11, 23, 23, 26)


def test_hasta_de_aviso_sin_fecha_supone_24_horas():
    ahora = 1_700_000_000

    hasta = rate_limit.hasta_de_aviso("Demasiadas peticiones", ahora=ahora)

    assert hasta == ahora + 86400
    assert rate_limit.hasta_de_aviso("Todo correcto", ahora=ahora) is None


def test_bloqueo_de_fuente_por_uid():
    hasta = int(time.time()) + 3600

    rate_limit.bloquear_fuente("pelis:abc", hasta, "aviso de PeLis")

    guardado = rate_limit.esta_bloqueado_fuente("pelis:abc")
    assert guardado["hasta"] == hasta
    assert rate_limit.esta_bloqueado_fuente("pelis:otro") is None


def test_se_puede_desactivar_por_entorno(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "0")

    for numero in range(rate_limit.LIMITE_ITEMS + 5):
        assert rate_limit.permitir("ad:z", f"movie:{numero}")["ok"]
