import os
import sys

# Añadimos la ruta de stremio para poder importar la app.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api.index import app, is_rate_limited, _rate_limits

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_cors_permite_el_catalogo():
    res = app.test_client().get(
        "/health",
        headers={"Origin": "https://cinestress.vercel.app"},
    )

    assert res.status_code == 200
    assert res.headers["Access-Control-Allow-Origin"] == "https://cinestress.vercel.app"


def test_cors_bloquea_origenes_desconocidos():
    res = app.test_client().get(
        "/health",
        headers={"Origin": "https://ejemplo-malicioso.test"},
    )

    assert res.status_code == 200
    assert "Access-Control-Allow-Origin" not in res.headers


def test_rate_limit_por_bucket():
    _rate_limits.clear()
    ip = "203.0.113.10"

    assert not is_rate_limited("prueba", ip, max_reqs=2, window_secs=60)
    assert not is_rate_limited("prueba", ip, max_reqs=2, window_secs=60)
    assert is_rate_limited("prueba", ip, max_reqs=2, window_secs=60)

    # Otro bucket no se ve afectado por el anterior.
    assert not is_rate_limited("otro", ip, max_reqs=2, window_secs=60)


def test_frontend_sin_manejadores_inline():
    # La CSP con script-src 'self' bloquea onclick/onerror inline.
    for rel in ("docs/app.js", "docs/index.html"):
        with open(os.path.join(BASE_DIR, rel), encoding="utf-8") as f:
            contenido = f.read()
        assert "onclick=" not in contenido
        assert "onerror=" not in contenido


def test_robots_bloquea_indexacion():
    with open(os.path.join(BASE_DIR, "docs", "robots.txt"), encoding="utf-8") as f:
        contenido = f.read()

    assert "Disallow: /" in contenido
