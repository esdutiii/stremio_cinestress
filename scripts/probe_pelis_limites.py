import argparse
import os
import sys
import time

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    # Evitamos los acentos rotos en la consola de Windows.
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from core.extra_sources import aviso_de_bloqueo
from core.rate_limit import huella_de

BASE = "https://pelis-addon.com"
USER_AGENT = "CineStress-probe/1.0"
# Un par de títulos conocidos de cada catálogo para no gastar cupo.
MUESTRAS = ("tmdb:1368337", "tmdb:1595124", "tmdb:1568060")


def normalizar(valor: str) -> str:
    # Aceptamos la URL del manifiesto o solo el uid.
    valor = (valor or "").strip()
    if valor.startswith("https://pelis-addon.com/"):
        resto = valor.split("https://pelis-addon.com/", 1)[1]
        return resto.split("/", 1)[0]
    return valor.split("/", 1)[0]


def comprobar(uid: str, media_id: str) -> dict:
    url = f"{BASE}/{uid}/stream/movie/{media_id}.json"
    try:
        res = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=15)
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__}
    try:
        payload = res.json()
    except ValueError:
        return {"ok": False, "error": f"HTTP {res.status_code} sin JSON"}

    texto, hasta = aviso_de_bloqueo(payload)
    return {
        "ok": res.ok,
        "status": res.status_code,
        "streams": len(payload.get("streams") or []),
        "bloqueado": bool(hasta),
        "hasta": hasta,
        "detalle": texto.split("\n", 1)[0][:90] if texto else "",
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Comprueba si el bloqueo de PeLis es por configuración (uid) o por IP."
    )
    parser.add_argument("--uid1", default=os.environ.get("PELIS_UID_1", ""), help="UID o URL del manifest bloqueado")
    parser.add_argument("--uid2", default=os.environ.get("PELIS_UID_2", ""), help="UID o URL de otra configuración")
    parser.add_argument("--items", type=int, default=1, help="Títulos a probar por configuración (1-3)")
    parser.add_argument("--interval", type=float, default=10.0, help="Segundos entre peticiones")
    args = parser.parse_args()

    uid1 = normalizar(args.uid1)
    uid2 = normalizar(args.uid2)
    if not uid1:
        print("Falta --uid1 (o PELIS_UID_1).")
        return 2

    items = MUESTRAS[: max(1, min(args.items, len(MUESTRAS)))]
    resultados = {}

    for etiqueta, uid in (("uid1", uid1), ("uid2", uid2)):
        if not uid:
            continue
        resultados[etiqueta] = []
        for media_id in items:
            datos = comprobar(uid, media_id)
            resultados[etiqueta].append(datos)
            print(
                f"{etiqueta} ({huella_de(uid)}) {media_id}: "
                f"streams={datos.get('streams')} bloqueado={datos.get('bloqueado')} "
                f"{datos.get('detalle') or datos.get('error') or ''}"
            )
            time.sleep(args.interval)

    def bloqueado(etiqueta: str) -> bool:
        return any(d.get("bloqueado") for d in resultados.get(etiqueta, []))

    print()
    if "uid2" not in resultados:
        if bloqueado("uid1"):
            print("uid1 está bloqueado. Pasa un segundo uid para saber si el límite es por IP.")
        else:
            print("uid1 responde con normalidad: no hay bloqueo activo que analizar.")
        return 0

    if bloqueado("uid1") and not bloqueado("uid2"):
        print("Veredicto: el bloqueo es por configuración (uid), no por IP.")
    elif bloqueado("uid1") and bloqueado("uid2"):
        print("Veredicto: ambas configuraciones bloqueadas desde la misma IP. Puede haber límite por IP.")
    elif not bloqueado("uid1") and bloqueado("uid2"):
        print("Veredicto: uid2 bloqueado y uid1 no. El límite va por configuración.")
    else:
        print("Veredicto: ninguna bloqueada ahora mismo; repite la prueba con una bloqueada.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
