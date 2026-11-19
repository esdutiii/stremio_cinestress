import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.extra_sources import (
    MAX_POR_FUENTE,
    calidad_de,
    deduplicar,
    es_castellano,
    get_extra_streams,
    hash_de_url,
    normalizar_pelis_url,
    parse_pelis_streams,
    parse_streams,
    recortar_por_fuente,
    url_de_fuente,
)


def _hash(n: int) -> str:
    return f"{n:040x}"


def _stream(name: str, title: str, n: int, base: str = "https://torrentio.strem.fun") -> dict:
    return {
        "name": name,
        "title": title,
        "url": f"{base}/resolve/alldebrid/token/{_hash(n)}/0",
    }


def _hit(n: int, calidad: int, seeders: int, source: str = "Torrentio") -> dict:
    return {
        "source": source,
        "hash": _hash(n),
        "name": f"{source} {calidad}p",
        "title": f"Release {n}\n👤 {seeders} 💾 2.00 GB",
        "url": f"https://torrentio.strem.fun/resolve/alldebrid/token/{_hash(n)}/0",
        "quality": calidad,
        "seeders": seeders,
        "size": 2 * 1024 ** 3,
    }


def test_calidad_detecta_4k_y_resoluciones_menores():
    assert calidad_de("Matrix 2160p HDR") == 2160
    assert calidad_de("Matrix 4K UHDremux") == 2160
    assert calidad_de("Matrix 1080p") == 1080
    assert calidad_de("Matrix 1080 px") == 1080
    assert calidad_de("Matrix 720p") == 720
    assert calidad_de("Matrix") == 0


def test_solo_cacheado_y_sin_4k():
    payload = {
        "streams": [
            _stream("[AD+] Torrentio\n4k DV", "Matrix 2160p HDR\n👤 450 💾 18.45 GB", 1),
            _stream("[AD download] Torrentio\n1080p", "Matrix 1080p\n👤 20 💾 8.00 GB", 2),
            _stream("[AD+] Torrentio\n1080p", "Matrix 1080p\n👤 12 💾 4.00 GB", 3),
            _stream("[AD+] Torrentio\n720p", "Matrix 720p\n👤 8 💾 2.00 GB", 4),
            _stream("Torrentio\n1080p", "Matrix 1080p sin marca", 5),
        ]
    }

    hits = parse_streams(payload, "Torrentio")

    assert len(hits) == 2
    assert all(hit["quality"] <= 1080 for hit in hits)
    assert {hit["quality"] for hit in hits} == {1080, 720}


def test_descarta_errores_del_addon():
    payload = {
        "streams": [
            {
                "name": "Torrentio\nAD error",
                "title": "Invalid AllDebrid ApiKey!",
                "url": "https://torrentio.strem.fun/videos/failed_access_v3.mp4",
            },
            _stream("[AD+] Torrentio", "Torrent not cached\n👤 0", 6),
            _stream("[AD+] Torrentio\n1080p", "Matrix 1080p\n👤 15 💾 3.00 GB", 7),
        ]
    }

    hits = parse_streams(payload, "Torrentio")

    assert len(hits) == 1
    assert hits[0]["hash"] == _hash(7)


def test_hash_sale_de_la_url_de_resolve():
    url = f"https://addon.peerflix.mov/resolve/alldebrid/token/{_hash(42)}/4"
    assert hash_de_url(url) == _hash(42)
    assert hash_de_url("https://torrentio.strem.fun/videos/failed_access_v3.mp4") == ""


def test_deduplica_por_hash_y_conserva_la_mejor():
    hits = [_hit(1, 720, 100), _hit(1, 1080, 5), _hit(2, 1080, 30)]

    unicos = deduplicar(hits)

    assert len(unicos) == 2
    mejor = next(hit for hit in unicos if hit["hash"] == _hash(1))
    assert mejor["quality"] == 1080


def test_recorta_seis_por_fuente():
    hits = [_hit(n, 1080, n, "Torrentio") for n in range(1, 11)]
    hits += [_hit(n, 720, n, "Peerflix") for n in range(11, 21)]

    salida = recortar_por_fuente(hits, ["torrentio", "peerflix"])

    assert len([hit for hit in salida if hit["source"] == "Torrentio"]) == MAX_POR_FUENTE
    assert len([hit for hit in salida if hit["source"] == "Peerflix"]) == MAX_POR_FUENTE
    assert len(salida) == MAX_POR_FUENTE * 2


def test_sin_clave_o_sin_fuentes_no_consulta_nada():
    assert get_extra_streams(tmdb_id=603, item_type="movie", ad_key="", sources=["torrentio"]) == []
    assert get_extra_streams(tmdb_id=603, item_type="movie", ad_key="clave", sources=[]) == []


def test_series_descarta_packs_y_otros_episodios():
    payload = {
        "streams": [
            _stream("[AD+] Torrentio\n1080p", "Breaking.Bad.S01E02.1080p", 8),
            _stream("[AD+] Torrentio\n1080p", "Breaking.Bad.S01.COMPLETE.1080p", 9),
            _stream("[AD+] Torrentio\n1080p", "Breaking Bad 1x03 1080p", 10),
        ]
    }

    segundo = parse_streams(payload, "Torrentio", season=1, episode=2)
    tercero = parse_streams(payload, "Torrentio", season=1, episode=3)

    assert [hit["hash"] for hit in segundo] == [_hash(8)]
    assert [hit["hash"] for hit in tercero] == [_hash(10)]


def test_series_acepta_pack_con_archivo_elegido():
    pack = _stream("[AD+] Torrentio\n1080p", "Breaking.Bad.S01.COMPLETE.1080p", 11)
    pack["behaviorHints"] = {"filename": "Breaking.Bad.S01E04.1080p.mkv"}

    hits = parse_streams({"streams": [pack]}, "Torrentio", season=1, episode=4)

    assert [hit["hash"] for hit in hits] == [_hash(11)]


def test_series_reconoce_formato_capitulo_espanol():
    from core.extra_sources import es_episodio

    assert es_episodio("Tierra de mafiosos [HDTV 1080p][Cap.101]", 1, 1)
    assert es_episodio("Tierra de mafiosos [HDTV 1080p][Cap.1109]", 11, 9)
    assert not es_episodio("Tierra de mafiosos [HDTV 1080p][Cap.101]", 10, 1)
    assert es_episodio("Tierra de mafiosos 1X1 HDTV XviD Castellano", 1, 1)
    assert not es_episodio("Breaking.Bad.S01.COMPLETE.1080p", 1, 1)


def test_torrentio_solo_consulta_webs_en_castellano():
    url = url_de_fuente("torrentio", "movie", "tt0133093", "clave")

    assert "providers=mejortorrent,wolfmax4k" in url
    assert "language=spanish" in url
    assert "alldebrid=clave" in url
    assert url.endswith("/stream/movie/tt0133093.json")


def test_peerflix_no_lleva_filtro_de_proveedores():
    url = url_de_fuente("peerflix", "movie", "tt0133093", "clave")

    assert "providers=" not in url
    assert "language=es-ES" in url
    assert "qualityfilter=4k,remux4k,micro4k,threed" in url
    assert "debridoptions=nodownloadlinks" in url
    assert "alldebrid=clave" in url


def test_castellano_detecta_audio_español():
    assert es_castellano("Dune [BDRemux][Castellano AC3 5.1]")
    assert es_castellano("Oppenheimer (2023) [Bluray 1080p][Esp]")
    assert es_castellano("Matrix (1999).avi\n🇪🇸\n👤 1")
    assert not es_castellano("The.Shawshank.Redemption.1994.1080p.BluRay")
    assert not es_castellano("Pelicula [1080p][Español Latino]")


def test_peerflix_solo_devuelve_castellano():
    payload = {
        "streams": [
            _stream(
                "[AD+] Peerflix 1080p",
                "Dune [BDRemux 1080p][Castellano AC3 5.1]",
                21,
                base="https://addon.peerflix.mov",
            ),
            _stream(
                "[AD+] Peerflix 1080p",
                "The.Shawshank.Redemption.1994.1080p.BluRay",
                22,
                base="https://addon.peerflix.mov",
            ),
            _stream(
                "[AD+] Peerflix 1080p",
                "Pelicula [1080p][Español Latino]",
                23,
                base="https://addon.peerflix.mov",
            ),
            _stream(
                "[AD+] Peerflix 1080p",
                "Pelicula (2020).avi\n🇪🇸",
                24,
                base="https://addon.peerflix.mov",
            ),
        ]
    }

    hits = parse_streams(payload, "Peerflix")

    assert {hit["hash"] for hit in hits} == {_hash(21), _hash(24)}


def test_torrentio_no_filtra_idioma_por_su_cuenta():
    payload = {"streams": [_stream("[AD+] Torrentio 1080p", "English.Release.1080p", 25)]}

    assert len(parse_streams(payload, "Torrentio")) == 1


def test_tracker_con_4k_no_marca_la_calidad():
    payload = {
        "streams": [
            _stream(
                "[AD+] Torrentio\n1080p",
                "Tierra de mafiosos [HDTV 1080p][Cap.101]\n👤 1 💾 3.56 GB ⚙️ Wolfmax4k",
                28,
            )
        ]
    }

    hits = parse_streams(payload, "Torrentio", season=1, episode=1)

    assert hits[0]["quality"] == 1080


def test_pelicula_descarta_capitulos_de_serie():
    payload = {
        "streams": [
            _stream(
                "[AD+] Peerflix 720p",
                "MobLand.S01.WEBDL.720p.Castellano",
                26,
                base="https://addon.peerflix.mov",
            ),
            _stream(
                "[AD+] Peerflix 1080p",
                "Mob Land (2023) [1080p][Castellano]",
                27,
                base="https://addon.peerflix.mov",
            ),
        ]
    }

    hits = parse_streams(payload, "Peerflix")

    assert [hit["hash"] for hit in hits] == [_hash(27)]


def _pelis_stream(name: str, desc: str, filename: str, n: int) -> dict:
    return {
        "name": name,
        "description": desc,
        "url": f"https://pelis-addon.com/UID/play/token{n}",
        "behaviorHints": {"filename": filename},
    }


def test_normalizar_pelis_url():
    base = normalizar_pelis_url("https://pelis-addon.com/UID_DE_PRUEBA_1234567890/manifest.json")

    assert base == "https://pelis-addon.com/UID_DE_PRUEBA_1234567890"
    assert normalizar_pelis_url("https://evil.test/uid/manifest.json") == ""
    assert normalizar_pelis_url("http://pelis-addon.com/uid/manifest.json") == ""


def test_pelis_filtra_calidad_cache_idioma_y_duplicados():
    payload = {
        "streams": [
            _pelis_stream("AD ⚡ 4K Dolby Vision", "🎬 Matrix\n🔊 Español\n💾 24.58 GB", "Matrix.2160p.mkv", 1),
            _pelis_stream("AD ⏳ 1080p", "🎬 Matrix\n🔊 Español\n💾 4 GB", "Matrix.uncached.mkv", 2),
            _pelis_stream("AD ⚡ 1080p", "🎬 Matrix\n🔊 Inglés\n💾 4 GB", "Matrix.english.mkv", 3),
            _pelis_stream("AD ⚡ 1080p", "🎬 Matrix\n🔊 Español (puede ser latino)\n💾 4 GB", "Matrix.latino.mkv", 4),
            _pelis_stream("AD ⚡ 1080p", "🎬 Matrix\n🔊 Español\n💾 4.01 GB", "Matrix.1080p.spanish.mkv", 5),
            _pelis_stream("AD ⚡ 1080p", "🎬 Matrix\n🔊 Español\n💾 4.01 GB", "Matrix.1080p.spanish.mkv", 6),
        ]
    }

    hits = parse_pelis_streams(payload)
    unicos = deduplicar(hits)

    assert len(unicos) == 1
    assert unicos[0]["dedupe_key"] == "Matrix.1080p.spanish.mkv"
    assert unicos[0]["quality"] == 1080
