#!/usr/bin/env python3
"""Remote upload de enlaces Nebula sin cifrar a cuentas propias de 1fichier."""

import argparse
import os
import sys
import time
from typing import Any
from urllib.parse import urlparse

import requests

current_dir = os.path.dirname(os.path.abspath(__file__))
parent_dir = os.path.dirname(current_dir)
if parent_dir not in sys.path:
    sys.path.insert(0, parent_dir)

from core.database import get_connection
from scripts.sync_nebula import load_env_file

API_1FICHIER = "https://api.1fichier.com/v1"
LIMITE_CUENTA_DEFECTO = 4_900_000_000_000
_HOSTS_1FICHIER = {"1fichier.com", "www.1fichier.com"}


def _es_1fichier(url: str) -> bool:
    try:
        partes = urlparse((url or "").strip())
    except Exception:
        return False
    return partes.scheme == "https" and (partes.hostname or "").lower() in _HOSTS_1FICHIER


def _limpiar_url(url: str) -> str:
    """Quitamos el fragmento #... antes de enviar el enlace a 1fichier."""
    return (url or "").strip().split("#", 1)[0]


def _headers(api_key: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": "CineStress-NebulaMirror/1.0",
    }


def cargar_claves_1fichier() -> list[tuple[str, str]]:
    """Cargamos todas las variables FICHIER_API_KEY_* ordenadas."""
    claves: list[tuple[str, str]] = []
    for k, v in sorted(os.environ.items()):
        if k.startswith("FICHIER_API_KEY") and (v or "").strip():
            claves.append((k, v.strip()))
    if not claves and (os.environ.get("ONEFICHIER_API_KEY") or "").strip():
        claves.append(("ONEFICHIER_API_KEY", os.environ["ONEFICHIER_API_KEY"].strip()))
    return claves


def init_mirror_log(conn: Any) -> None:
    """Creamos la tabla nebula_mirror_log para reanudar sin repetir enlaces."""
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS nebula_mirror_log (
            contenido_key TEXT PRIMARY KEY,
            source_type TEXT NOT NULL,
            source_id INTEGER NOT NULL,
            source_url TEXT NOT NULL,
            target_url TEXT,
            account_label TEXT,
            status TEXT NOT NULL,
            error TEXT,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.commit()


def obtener_claves_existentes(catalog_conn: Any, keepalive_conn: Any) -> set[str]:
    """Leemos los contenido_key ya copiados en subidas o registrados en nebula_mirror_log."""
    existentes: set[str] = set()
    cur_k = keepalive_conn.cursor()
    cur_k.execute("SELECT contenido_key FROM subidas")
    for r in cur_k.fetchall():
        existentes.add(r["contenido_key"])

    cur_c = catalog_conn.cursor()
    cur_c.execute("SELECT contenido_key FROM nebula_mirror_log WHERE status = 'ok'")
    for r in cur_c.fetchall():
        existentes.add(r["contenido_key"])
    return existentes


def obtener_candidatos(
    catalog_conn: Any,
    existentes: set[str],
    tipo: str,
    limit: int,
) -> list[dict[str, Any]]:
    """Obtenemos enlaces de Nebula sin cifrar pendientes de copiar."""
    cur = catalog_conn.cursor()
    candidatos: list[dict[str, Any]] = []

    if tipo in ("movie", "all"):
        cur.execute(
            """
            SELECT DISTINCT ON (nml.tmdb)
                'movie' AS tipo,
                nml.id AS source_id,
                nml.tmdb,
                NULL::smallint AS temporada,
                NULL::smallint AS episodio,
                COALESCE(NULLIF(nt.title, ''), 'Película ' || nml.tmdb::text) AS titulo,
                NULLIF(nt.imdb_id, '') AS imdb,
                nml.url,
                COALESCE(NULLIF(nml.calidad, ''), '1080p') AS calidad,
                COALESCE(nml.audio, '') AS audio,
                COALESCE(nml.file_size, 0) AS size_bytes
            FROM nebula_movie_links nml
            LEFT JOIN nebula_titles nt ON nt.tmdb = nml.tmdb AND nt.media_type = 'movie'
            WHERE COALESCE(nml.key_hex, '') = ''
              AND COALESCE(nml.nonce_hex, '') = ''
              AND nml.url LIKE 'https://1fichier.com/%'
            ORDER BY nml.tmdb, (CASE WHEN nml.calidad ILIKE '%1080%' THEN 0 ELSE 1 END), nml.id ASC
            """
        )
        for r in cur.fetchall():
            clave = f"movie:{r['tmdb']}"
            if clave in existentes:
                continue
            item = dict(r)
            item["contenido_key"] = clave
            item["url_limpia"] = _limpiar_url(item["url"])
            candidatos.append(item)
            if len(candidatos) >= limit:
                return candidatos

    if tipo in ("series", "all"):
        cur.execute(
            """
            SELECT DISTINCT ON (nel.tmdb, nel.temporada, nel.episodio)
                'series' AS tipo,
                nel.id AS source_id,
                nel.tmdb,
                nel.temporada,
                nel.episodio,
                COALESCE(NULLIF(nt.title, ''), 'Serie ' || nel.tmdb::text) AS titulo,
                NULLIF(nt.imdb_id, '') AS imdb,
                nel.url,
                COALESCE(NULLIF(nel.calidad, ''), '1080p') AS calidad,
                COALESCE(nel.audio, '') AS audio,
                COALESCE(nel.file_size, 0) AS size_bytes
            FROM nebula_episode_links nel
            LEFT JOIN nebula_titles nt ON nt.tmdb = nel.tmdb AND nt.media_type = 'series'
            WHERE COALESCE(nel.key_hex, '') = ''
              AND COALESCE(nel.nonce_hex, '') = ''
              AND nel.url LIKE 'https://1fichier.com/%'
            ORDER BY nel.tmdb, nel.temporada, nel.episodio,
                     (CASE WHEN nel.calidad ILIKE '%1080%' THEN 0 ELSE 1 END), nel.id ASC
            """
        )
        for r in cur.fetchall():
            clave = f"series:{r['tmdb']}:{r['temporada']}:{r['episodio']}"
            if clave in existentes:
                continue
            item = dict(r)
            item["contenido_key"] = clave
            item["url_limpia"] = _limpiar_url(item["url"])
            candidatos.append(item)
            if len(candidatos) >= limit:
                return candidatos

    return candidatos


def espacio_usado_cuenta(api_key: str) -> int:
    """Consultamos el espacio usado en una cuenta de 1fichier (0 si falla la consulta)."""
    try:
        resp = requests.post(f"{API_1FICHIER}/user/info.cgi", headers=_headers(api_key), json={}, timeout=20)
        data = resp.json()
        for campo in ("cold_storage", "hot_storage", "used_storage"):
            val = data.get(campo)
            if val is not None:
                return int(val)
    except Exception:
        pass
    return 0


def elegir_cuenta(
    cuentas: list[tuple[str, str]],
    usado_por_cuenta: dict[str, int],
    tamano_bytes: int,
    limite_cuenta: int,
) -> tuple[str, str] | None:
    """Elegimos la primera cuenta que tenga margen suficiente para el archivo."""
    for nombre, clave in cuentas:
        if usado_por_cuenta.get(nombre, 0) + max(0, tamano_bytes) <= limite_cuenta:
            return nombre, clave
    return None


def remote_upload_1fichier(url_origen: str, api_key: str, timeout_min: int = 15) -> tuple[str | None, str | None]:
    """Solicitamos remote upload en 1fichier y esperamos a que termine."""
    req_resp = requests.post(
        f"{API_1FICHIER}/remote/request.cgi",
        headers=_headers(api_key),
        json={"urls": [url_origen], "folder_id": 0},
        timeout=30,
    )
    req_data = req_resp.json()
    if req_data.get("status") != "OK" or not req_data.get("id"):
        return None, str(req_data.get("message") or req_data.get("status") or "error en request.cgi")

    task_id = str(req_data["id"])
    limite = time.time() + timeout_min * 60
    while time.time() < limite:
        time.sleep(10)
        info_resp = requests.post(
            f"{API_1FICHIER}/remote/info.cgi",
            headers=_headers(api_key),
            json={"id": task_id},
            timeout=30,
        )
        info_data = info_resp.json()
        resultados = info_data.get("result") or []
        if not resultados:
            continue
        res = resultados[0]
        estado = res.get("status")
        if estado == "KO":
            return None, str(res.get("error") or "remote upload devolvió KO")
        if estado == "OK":
            nuevo = (res.get("download_link") or "").strip()
            if not _es_1fichier(nuevo) or nuevo == url_origen:
                return None, "1fichier no devolvió un enlace nuevo válido"
            return nuevo, None
    return None, f"timeout tras {timeout_min} minutos"


def guardar_en_subidas(keepalive_conn: Any, item: dict[str, Any], target_url: str, subido_por: str) -> None:
    """Registramos el nuevo mirror verificado en la tabla subidas."""
    cur = keepalive_conn.cursor()
    cur.execute(
        """
        INSERT INTO subidas (
            contenido_key, tipo, tmdb, imdb, temporada, episodio,
            titulo, url, calidad, audio, size_bytes, subido_por, estado, subido_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'o', NOW())
        ON CONFLICT (contenido_key) DO NOTHING
        """,
        (
            item["contenido_key"],
            item["tipo"],
            int(item["tmdb"]),
            item["imdb"],
            item["temporada"],
            item["episodio"],
            str(item["titulo"])[:255],
            target_url,
            str(item["calidad"])[:64],
            str(item["audio"])[:64],
            int(item["size_bytes"] or 0),
            subido_por[:64],
        ),
    )
    keepalive_conn.commit()


def registrar_log(
    catalog_conn: Any,
    item: dict[str, Any],
    status: str,
    target_url: str | None = None,
    account_label: str | None = None,
    error: str | None = None,
) -> None:
    """Actualizamos nebula_mirror_log con el resultado del remote upload."""
    cur = catalog_conn.cursor()
    cur.execute(
        """
        INSERT INTO nebula_mirror_log (
            contenido_key, source_type, source_id, source_url,
            target_url, account_label, status, error, updated_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
        ON CONFLICT (contenido_key) DO UPDATE SET
            target_url = EXCLUDED.target_url,
            account_label = EXCLUDED.account_label,
            status = EXCLUDED.status,
            error = EXCLUDED.error,
            updated_at = CURRENT_TIMESTAMP
        """,
        (
            item["contenido_key"],
            item["tipo"],
            int(item["source_id"]),
            item["url_limpia"],
            target_url,
            account_label,
            status,
            (error or "")[:500] if error else None,
        ),
    )
    catalog_conn.commit()


def main() -> None:
    parser = argparse.ArgumentParser(description="Remote upload de enlaces Nebula sin cifrar a 1fichier.")
    parser.add_argument("--tipo", choices=("movie", "series", "all"), default="all")
    parser.add_argument("--limit", type=int, default=10, help="Máximo de contenidos a procesar en esta pasada.")
    parser.add_argument("--timeout-min", type=int, default=15, help="Timeout por archivo en minutos.")
    parser.add_argument("--dry-run", action="store_true", help="Solo muestra candidatos sin llamar a 1fichier.")
    parser.add_argument("--cuenta", default="nebula-remote", help="Etiqueta guardada en subidas.subido_por.")
    parser.add_argument("--max-bytes-cuenta", type=int, default=LIMITE_CUENTA_DEFECTO)
    args = parser.parse_args()

    load_env_file()
    catalog_url = os.environ.get("DATABASE_URL_DIRECT") or os.environ.get("DATABASE_URL")
    keepalive_url = os.environ.get("KEEPALIVE_DATABASE_URL")
    if not catalog_url or not keepalive_url:
        print("Error: faltan DATABASE_URL o KEEPALIVE_DATABASE_URL en el entorno/.env.")
        sys.exit(1)

    cuentas = cargar_claves_1fichier()
    if not cuentas and not args.dry_run:
        print("Error: no se encontraron variables FICHIER_API_KEY_* en el entorno/.env.")
        sys.exit(1)

    catalog_conn = get_connection(catalog_url)
    keepalive_conn = get_connection(keepalive_url)
    try:
        init_mirror_log(catalog_conn)
        existentes = obtener_claves_existentes(catalog_conn, keepalive_conn)
        candidatos = obtener_candidatos(catalog_conn, existentes, args.tipo, max(1, args.limit))
        print(f"[Mirror Nebula] Candidatos sin cifrar pendientes: {len(candidatos)} (cuentas={len(cuentas)}).")

        if args.dry_run:
            for item in candidatos:
                print(f"  DRY-RUN {item['contenido_key']} · {item['titulo']} · {item['calidad']} · {item['url_limpia']}")
            return

        usado = {nombre: espacio_usado_cuenta(clave) for nombre, clave in cuentas}
        ok = 0
        fail = 0
        for item in candidatos:
            elegida = elegir_cuenta(cuentas, usado, int(item["size_bytes"] or 0), args.max_bytes_cuenta)
            if not elegida:
                print("[Mirror Nebula] Ninguna cuenta de 1fichier tiene margen disponible.")
                break
            nombre_cta, api_key = elegida
            print(f"[Mirror Nebula] Remote upload {item['contenido_key']} ({item['titulo']}) -> {nombre_cta}...")
            try:
                nuevo_url, err = remote_upload_1fichier(item["url_limpia"], api_key, timeout_min=args.timeout_min)
            except Exception as exc:
                nuevo_url, err = None, f"{type(exc).__name__}: {exc}"

            if nuevo_url:
                guardar_en_subidas(keepalive_conn, item, nuevo_url, f"{args.cuenta}:{nombre_cta}")
                registrar_log(catalog_conn, item, "ok", target_url=nuevo_url, account_label=nombre_cta)
                usado[nombre_cta] = usado.get(nombre_cta, 0) + int(item["size_bytes"] or 0)
                ok += 1
                print(f"  OK -> {nuevo_url}")
            else:
                registrar_log(catalog_conn, item, "error", account_label=nombre_cta, error=err)
                fail += 1
                print(f"  ERROR -> {err}")

        print(f"[Mirror Nebula] Terminado: {ok} copiados, {fail} con error.")
    finally:
        catalog_conn.close()
        keepalive_conn.close()


if __name__ == "__main__":
    main()
