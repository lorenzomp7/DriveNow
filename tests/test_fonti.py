"""Voce 81: fonti di traffico gratuite e senza chiave scelte per zona (drivenow/sources/__init__.py, drivenow/fonti.py).

Nessuna rete vera: le fonti sono sempre finte."""
import importlib

import pytest

from drivenow.cells import codice_cella, riquadro_dati
from drivenow.sources import REGISTRO, Fonte, fonti_per_riquadro

PUNTI = {
    "Torino": (45.0703, 7.6869),
    "Brescia": (45.5416, 10.2118),
    "Amburgo": (53.5503, 9.9930),
    "Monaco": (48.1372, 11.5756),
    "Helsinki": (60.1699, 24.9384),
    "Amsterdam": (52.3676, 4.9041),
}


def _nomi(citta):
    return [f.nome for f in fonti_per_riquadro(riquadro_dati(codice_cella(*PUNTI[citta])))]


def test_registro_campi_completi():
    assert REGISTRO and len({f.nome for f in REGISTRO}) == len(REGISTRO)
    for f in REGISTRO:
        assert isinstance(f, Fonte)
        importlib.import_module("drivenow.sources." + f.modulo)
        s, o, n, e = f.riquadro
        assert -90 <= s < n <= 90 and -180 <= o < e <= 180, f.nome
        assert f.licenza.strip() and f.attribuzione.strip(), f.nome
        assert f.ritmo >= 60, f.nome


def test_here_escluso_dall_elenco_automatico():
    tutto = fonti_per_riquadro((-90.0, -180.0, 90.0, 180.0))
    assert "here" not in [f.nome for f in tutto]
    assert any(f.nome == "here" and not f.automatica for f in REGISTRO)
    for chiave in ("here", "tomtom", "waze", "mobilithek"):
        assert not any(chiave in f.nome or chiave in f.modulo for f in REGISTRO if f.automatica), chiave


def test_cella_di_torino_usa_solo_torino():
    assert _nomi("Torino") == ["torino"]


def test_copertura_amburgo_monaco_helsinki_amsterdam():
    assert _nomi("Amburgo") == ["autobahn", "hamburg-polizei", "hamburg-baustellen", "hamburg-verkehrslage"]
    assert _nomi("Monaco") == ["autobahn"]
    assert _nomi("Helsinki") == ["digitraffic"]
    assert _nomi("Amsterdam") == ["ndw"]
    assert _nomi("Brescia") == []


# -- LettoreFonti: letture delle fonti per le celle attive (commit 7) ---------------------------------------------------

import json
import threading
import time
import urllib.request

from drivenow.cells import Celle, Sovraccarico
from drivenow.fonti import LettoreFonti
from drivenow.guida import Guida
from drivenow.matching import Proiezione
from drivenow.network import demo_city
from drivenow.road_events import epoch
from overpass_finto import ServerFinto
from test_guida import _post, _server

AMBURGO = (53.5503, 9.9930)
TEMPI_VERDI = lambda edge, nxt, t: ([(0.0, 99.0)], "g")
WFS_VUOTO = (b'<?xml version="1.0"?><wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs/2.0" '
             b'xmlns:gml="http://www.opengis.net/gml/3.2"/>')
RISPOSTE_VUOTE = {"geodienste.hamburg.de": WFS_VUOTO, "digitraffic": b'{"features": []}', "verkehr.autobahn.de": b"{}",
                  "opendata.ndw.nu": b"<root/>", "5t.torino.it": b'<FDT end_time="2026-11-23T10:55:00Z"/>'}


class Orologio:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t

    def avanza(self, s):
        self.t += s


class FonteFinta:
    """``scarica`` finta: risponde per sottostringa dell'URL; un valore puo' essere bytes, un'eccezione o una funzione
    ``(url, timeout)``."""

    def __init__(self, risposte=None):
        self.risposte = dict(risposte or {})
        self.url = []
        self._m = threading.Lock()

    def __call__(self, url, dati=None, headers=None, timeout=10.0, max_byte=32 << 20):
        with self._m:
            self.url.append(url)
        for chiave in sorted(self.risposte, key=len, reverse=True) + sorted(RISPOSTE_VUOTE, key=len, reverse=True):
            if chiave in url:
                r = self.risposte[chiave] if chiave in self.risposte else RISPOSTE_VUOTE[chiave]
                if isinstance(r, BaseException):
                    raise r
                return r(url, timeout) if callable(r) else r
        raise AssertionError("URL non previsto: " + url)

    def contate(self, pezzo):
        return sum(1 for u in self.url if pezzo in u)


@pytest.fixture
def chiudere():
    lista = []
    yield lista
    for s in lista:
        s.chiudi()


def _pronta(tmp_path, chiudere, lat, lon, autostrada=False, centro=True, tempi=TEMPI_VERDI):
    s = ServerFinto(centro=(lat, lon) if centro else None, autostrada=autostrada)
    chiudere.append(s)
    c = Celle(str(tmp_path / "celle"), tempi_fn=tempi, url=s.url)
    c.intervallo = 0.0
    assert c.mondo_per(lat, lon) is None
    assert c.lavora_una_volta() is True
    m = c.mondo_per(lat, lon)
    assert m is not None
    return c, m


def _meta(m, edge):
    lon, lat, _, _ = m.punti[edge]
    return lat, lon


def _pos_polizia(righe):
    """Una risposta della polizia di Amburgo: [(id, testo, lat, lon)]."""
    membri = "".join(
        f'<wfs:member><de.hh.up:hauptmeldungen_aktuell gml:id="X{i}"><de.hh.up:id>{i}</de.hh.up:id>'
        f'<de.hh.up:description>{t}</de.hh.up:description><de.hh.up:art>RoadOrCarriagewayOrLaneManagement</de.hh.up:art>'
        f'<de.hh.up:geom><gml:Point><gml:pos>{la} {lo}</gml:pos></gml:Point></de.hh.up:geom>'
        f'</de.hh.up:hauptmeldungen_aktuell></wfs:member>' for i, t, la, lo in righe)
    return ('<?xml version="1.0"?><wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs/2.0" '
            'xmlns:gml="http://www.opengis.net/gml/3.2" xmlns:de.hh.up="https://registry.gdi-de.org/id/de.hh.up">'
            + membri + '</wfs:FeatureCollection>').encode()


def _cantieri(lat, lon):
    return ('<?xml version="1.0"?><wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs/2.0" '
            'xmlns:gml="http://www.opengis.net/gml/3.2" xmlns:de.hh.up="https://registry.gdi-de.org/id/de.hh.up">'
            '<wfs:member><de.hh.up:baustelle gml:id="B1"><de.hh.up:titel>Prova</de.hh.up:titel>'
            '<de.hh.up:umfang>Die Hauptstrasse wird vollgesperrt.</de.hh.up:umfang>'
            f'<de.hh.up:geom><gml:Point><gml:pos>{lat} {lon}</gml:pos></gml:Point></de.hh.up:geom>'
            '</de.hh.up:baustelle></wfs:member></wfs:FeatureCollection>').encode()


def _lage(lat, lon, classe="stockend"):
    return ('<?xml version="1.0"?><wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs/2.0" '
            'xmlns:gml="http://www.opengis.net/gml/3.2" xmlns:de.hh.up="https://registry.gdi-de.org/id/de.hh.up">'
            f'<wfs:member><de.hh.up:verkehrslage gml:id="V1"><de.hh.up:zustandsklasse>{classe}</de.hh.up:zustandsklasse>'
            '<de.hh.up:zeitstempel_utc>2026-11-23T10:55:00</de.hh.up:zeitstempel_utc>'
            '<de.hh.up:strassenklasse>Hauptstrasse</de.hh.up:strassenklasse><de.hh.up:geom>'
            f'<gml:LineString><gml:posList>{lat} {lon - 0.0004} {lat} {lon + 0.0004}</gml:posList></gml:LineString>'
            '</de.hh.up:geom></de.hh.up:verkehrslage></wfs:member></wfs:FeatureCollection>').encode()


def test_cella_di_torino_usa_solo_torino_giro_chiede_solo_il_suo_url(tmp_path, chiudere):
    c, m = _pronta(tmp_path, chiudere, *PUNTI["Torino"], centro=False)
    fonte = FonteFinta()
    lettore = LettoreFonti(c, scarica=fonte, orologio=Orologio())
    assert lettore.giro() == 1
    assert len(fonte.url) == 1 and fonte.url[0].startswith("https://opendata.5t.torino.it/")


def test_torino_il_dato_va_alla_strada_con_lo_stesso_nome_e_il_verso_ambiguo_si_scarta(tmp_path, chiudere):
    c, m = _pronta(tmp_path, chiudere, *PUNTI["Torino"], centro=False)
    lat, lon = _meta(m, "w1000:101:102")
    punto = lambda r, la, lo, sp: (f'<FDT_data lng="{lo}" lat="{la}" Road_name="{r}" direction="positive" offset="1">'
                                   f'<speedflow flow="100" speed="{sp}"/></FDT_data>')
    xml = ('<traffic_data end_time="2026-11-23T10:55:00Z"><FDT_DATA>'
           + punto("HAUPTSTRASSE (TO)", lat, lon, 12) + punto("VIA ALTRA (TO)", lat, lon, 12) + '</FDT_DATA></traffic_data>').encode()
    fonte = FonteFinta({"5t.torino.it": xml})
    m.rete.edges["w1000:101:102"].name = "Hauptstrasse"
    m.rete.edges["w1000:103:101"].name = "Hauptstrasse"
    LettoreFonti(c, scarica=fonte, orologio=Orologio()).giro()
    # i due versi della stessa strada a meno di 20 m dal punto: il verso non e' noto, nessun dato inventato
    assert m.flotta.segments == {}
    # un solo verso
    m.rete.edges["w1000:103:101"].name = "Altro"
    lettore = LettoreFonti(c, scarica=fonte, orologio=Orologio())
    lettore.giro()
    assert set(m.flotta.segments) == {"w1000:101:102"}
    s = m.flotta.segments["w1000:101:102"]
    assert s.speed == pytest.approx(12 / 3.6) and s.free_speed == pytest.approx(50 / 3.6, abs=0.01) and s.source == "torino"


def test_cella_di_brescia_nessuna_fonte_consiglio_con_i_soli_tempi(tmp_path, chiudere):
    lat, lon = PUNTI["Brescia"]
    accesso = "w2000:201:103"
    # i tempi finti valgono solo per l'accesso del semaforo della cella
    tempi = lambda edge, nxt, t: ([(0.0, 99.0)], "g") if edge == accesso else None
    c, m = _pronta(tmp_path, chiudere, lat, lon, tempi=tempi)
    assert fonti_per_riquadro(m.riquadro_dati) == []
    fonte = FonteFinta()
    assert LettoreFonti(c, scarica=fonte, orologio=Orologio()).giro() == 0 and fonte.url == []
    g = Guida(demo_city(), None, 50, now=lambda: 1000.0, celle=c)
    code, r = g.rispondi({"p": "b1", "lat": lat, "lon": lon, "v": 8.0, "dir": 0.0, "prec": 5.0})
    assert code == 200 and r["abbinamento"] == "certo" and r["semaforo"]["nodo"] == "103"
    assert r["consiglio"]["kind"] not in ("unknown", "nessuno") and r["affidabilita"] == "certa"


def test_autobahn_solo_le_autostrade_della_cella(tmp_path, chiudere):
    c, m = _pronta(tmp_path, chiudere, *AMBURGO, autostrada=True)
    assert m.autostrade == ["A7"]
    fonte = FonteFinta()
    LettoreFonti(c, scarica=fonte, orologio=Orologio()).giro()
    auto = [u for u in fonte.url if "verkehr.autobahn.de" in u]
    assert sorted(auto) == sorted(f"https://verkehr.autobahn.de/o/autobahn/A7/services/{s}"
                                  for s in ("roadworks", "warning", "closure"))
    # una cella senza autostrade: nessuna richiesta ad Autobahn
    c2, m2 = _pronta(tmp_path / "due", chiudere, *AMBURGO, autostrada=False)
    fonte2 = FonteFinta()
    LettoreFonti(c2, scarica=fonte2, orologio=Orologio()).giro()
    assert fonte2.contate("autobahn") == 0 and fonte2.contate("hamburg") == 3


def test_una_fonte_che_non_risponde_non_blocca_il_consiglio(tmp_path, chiudere):
    c, m = _pronta(tmp_path, chiudere, *AMBURGO)
    lat, lon = _meta(m, "w1000:103:104")

    def lenta(url, timeout):
        time.sleep(min(5.0, timeout))
        raise OSError("timeout")

    fonte = FonteFinta({"wfs_verkehrsinformation": lenta, "hh_wfs_baustellen": _cantieri(lat, lon)})
    lettore = LettoreFonti(c, scarica=fonte, timeout=0.5)
    g = Guida(demo_city(), TEMPI_VERDI, 50, celle=c)
    sim, runner, srv, base = _server(g)
    try:
        lettore.avvia_thread(ogni=0.05)
        durate = []
        for i in range(5):
            t0 = time.perf_counter()
            code, r = _post(base, {"p": f"f{i}", "lat": AMBURGO[0], "lon": AMBURGO[1], "v": 8.0, "dir": 0.0, "prec": 5.0})
            durate.append(time.perf_counter() - t0)
            assert code == 200 and r["abbinamento"] == "certo"
        assert max(durate) < 0.5
        t0 = time.monotonic()
        while not any(e.source == "hamburg-baustellen" for e in m.flotta.events.values()) and time.monotonic() - t0 < 10:
            time.sleep(0.02)
    finally:
        lettore.ferma()
        srv.shutdown()
    assert any(e.source == "hamburg-baustellen" and e.blocked for e in m.flotta.events.values())
    assert not any(e.source == "hamburg-polizei" for e in m.flotta.events.values())
    assert "hamburg-polizei" in lettore._pausa and "hamburg-baustellen" not in lettore._pausa      # solo la polizia in pausa


def test_eventi_abbinati_arrivano_al_consiglio(tmp_path, chiudere):
    c, m = _pronta(tmp_path, chiudere, *AMBURGO)
    chiusa = _meta(m, "w1000:103:104")
    guasto = _meta(m, "w2000:201:103")
    # prima: nessun evento, il semaforo ha i suoi tempi
    proj = Proiezione(m.rete.geo)
    adv, _ = m.advisor.advise(["w1000:102:103"], 0, 30.0, 10.0, 1000.0, {})
    assert "yield:closure" not in adv.notes
    g = Guida(demo_city(), TEMPI_VERDI, 50, now=lambda: 1000.0, celle=c)
    lon_s, lat_s = proj.lonlat(*m.rete.point_at("w2000:201:103", 40.0)[:2])
    corpo = {"p": "e1", "lat": lat_s, "lon": lon_s, "v": 8.0, "dir": 0.0, "prec": 5.0}
    assert g.rispondi(corpo)[1]["affidabilita"] == "certa"
    polizia = _pos_polizia([(1, "Hamburg, Hauptstrasse gesperrt", *chiusa),
                            (2, "Hamburg, Nebenweg\nAmpelanlage außer Betrieb, Vorsicht", *guasto)])
    LettoreFonti(c, scarica=FonteFinta({"wfs_verkehrsinformation": polizia}), orologio=Orologio()).giro()
    adv, first = m.advisor.advise(["w1000:102:103"], 0, 30.0, 10.0, 1000.0, {})
    assert "yield:closure" in adv.notes                                    # la chiusura piu' avanti e' nel consiglio
    code, r = g.rispondi({**corpo, "p": "e2"})
    assert code == 200 and r["affidabilita"] == "nessuna" and r["consiglio"]["kind"] == "unknown"   # semaforo guasto: non usato
    assert r["consiglio"]["target"] is None


def test_ritmo_e_cache_per_url(tmp_path, chiudere):
    c, m = _pronta(tmp_path, chiudere, *PUNTI["Helsinki"], centro=False)
    c.mondo_per(60.1999, 24.9384)
    assert c.lavora_una_volta() is True
    assert c.n_pronte() == 2
    ck = Orologio()
    fonte = FonteFinta()
    lettore = LettoreFonti(c, scarica=fonte, orologio=ck)
    assert lettore.giro() == 2 and len(fonte.url) == 2                    # ROAD_WORK e TRAFFIC_ANNOUNCEMENT, una volta
    assert all("situationType=" in u and "inactiveHours=0" in u for u in fonte.url)
    assert lettore.giro() == 0
    ck.avanza(299)
    assert lettore.giro() == 0 and len(fonte.url) == 2
    ck.avanza(2)
    assert lettore.giro() == 2 and len(fonte.url) == 4


def test_429_di_una_fonte_rispetta_retry_after(tmp_path, chiudere):
    c, m = _pronta(tmp_path, chiudere, *AMBURGO)
    ck = Orologio()
    fonte = FonteFinta({"wfs_verkehrsinformation": Sovraccarico(120)})
    lettore = LettoreFonti(c, scarica=fonte, orologio=ck)
    lettore.giro()
    assert fonte.contate("wfs_verkehrsinformation") == 1 and fonte.contate("hh_wfs_baustellen") == 1
    ck.avanza(119)
    lettore.giro()
    assert fonte.contate("wfs_verkehrsinformation") == 1
    ck.avanza(2)
    lettore.giro()
    assert fonte.contate("wfs_verkehrsinformation") == 2


def test_dati_vecchi_tolti_dopo_tre_ritmi(tmp_path, chiudere):
    c, m = _pronta(tmp_path, chiudere, *AMBURGO)
    chiusa = _meta(m, "w1000:103:104")
    lat, lon = _meta(m, "w1000:101:102")
    ck = Orologio()
    fonte = FonteFinta({"wfs_verkehrsinformation": _pos_polizia([(1, "Hamburg, Hauptstrasse gesperrt", *chiusa)]),
                        "wfs_hh_verkehrslage": _lage(lat, lon), "hh_wfs_baustellen": _cantieri(*chiusa)})
    lettore = LettoreFonti(c, scarica=fonte, orologio=ck)
    lettore.giro()
    fonti_eventi = lambda: {e.source for e in m.flotta.events.values()}
    assert fonti_eventi() == {"hamburg-polizei", "hamburg-baustellen"}
    assert {s.source for s in m.flotta.segments.values()} == {"hamburg-verkehrslage"}
    fonte.risposte["wfs_verkehrsinformation"] = OSError("giu'")
    fonte.risposte["wfs_hh_verkehrslage"] = OSError("giu'")
    ck.avanza(400)
    lettore.giro()
    assert "hamburg-polizei" in fonti_eventi() and m.flotta.segments            # meno di tre ritmi: il dato c'e' ancora
    ck.avanza(502)                                                             # 902 s dall'ultima lettura buona
    lettore.giro()
    assert fonti_eventi() == {"hamburg-baustellen"}                           # ritmo 3600: non e' ancora vecchio
    assert m.flotta.segments == {}
def test_attribuzioni_nella_pagina_guida():
    from pathlib import Path
    pagina = " ".join((Path(__file__).resolve().parent.parent / "web" / "guida.html").read_text(encoding="utf-8").split())
    for f in REGISTRO:
        if f.automatica:
            assert f.attribuzione in pagina and f.licenza in pagina, f.nome
    assert "OpenStreetMap" in pagina and "ODbL" in pagina and "openstreetmap.org/copyright" in pagina
