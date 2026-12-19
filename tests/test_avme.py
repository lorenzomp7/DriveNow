"""Voce 69: conteggi AVME (telecamere ai semafori di Amburgo) come fonte facoltativa.

Le registrazioni in tests/data/hh_avme_*_sintetico.json sono SINTETICHE: scritte secondo OGC SensorThings v1.1,
non sono risposte del server (iot.hamburg.de non era raggiungibile quando sono stati scritti i test). Nomi del
livello e delle proprieta' sono quelli di prova: i nomi veri sono da verificare dal vivo.
"""
import datetime as dt
import importlib.util
import json
import os
import sys
import urllib.parse
import xml.etree.ElementTree as ET
from collections import Counter

import pytest

from drivenow.hamburg.live import _epoch
from drivenow.sources import hamburg_avme as av
from drivenow.sumo_world import read_routes

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "tests", "data")
WB = os.path.join(ROOT, "data", "hamburg", "willy-brandt")
SERVICE = av.SERVICE_NAME
LAYER = "SYNTH_15min"                     # nome di prova: il vero e' da verificare dal vivo
T0 = _epoch("2026-12-17T16:00:00Z")       # giovedi' 17:00 locali


def js(name):
    return json.load(open(os.path.join(DATA, name), encoding="utf-8"))


def pages():
    return js("hh_avme_datastreams_sintetico.json")["pages"]


def tool(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, "tools", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# -- 1. Datastreams ---------------------------------------------------------------------------------------------------

def test_le_registrazioni_di_prova_sono_dichiarate_sintetiche():
    for name in ("hh_avme_datastreams_sintetico.json", "hh_avme_observations_sintetico.json"):
        raw = open(os.path.join(DATA, name), encoding="utf-8").read()
        assert "SINTETICO" in raw and "non è una risposta del server" in raw


def test_parse_datastreams_tiene_solo_servizio_e_livello():
    rows = av.parse_datastreams(pages()[0], SERVICE, LAYER)
    assert [r["id"] for r in rows] == [9001]                     # il livello a 1 h e' scartato
    rows2 = av.parse_datastreams(pages()[1], SERVICE, LAYER)
    assert [r["id"] for r in rows2] == [9002]                    # l'altro servizio e' scartato
    # senza livello configurato: tutto il servizio, e layers() dice quali nomi ci sono
    tutti = av.parse_datastreams(pages()[0], SERVICE, None)
    assert [r["id"] for r in tutti] == [9001, 9003]
    assert av.layers(tutti) == ["SYNTH_15min", "SYNTH_1h"]


def test_layer_15min_non_e_inventato():
    assert av.LAYER_15MIN is None
    assert av.SERVICE_NAME == "HH_STA_Automated Traffic Volume Recording"
    assert av.MQTT_HOST == "iot.hamburg.de" and av.MQTT_PATH == "/mqtt"


def test_url_dei_datastreams_con_il_filtro_su_servizio_e_livello():
    url = urllib.parse.unquote(av.datastreams_url(SERVICE, LAYER))
    assert url.startswith(av.STA + "Datastreams?")
    assert "properties/serviceName eq" in url and "HH_STA_Automated" in url
    assert "properties/layerName eq" in url and LAYER in url
    assert "Thing/Locations" in url
    assert "layerName" not in urllib.parse.unquote(av.datastreams_url(SERVICE, None))


def test_read_datastreams_segue_nextlink_con_un_fetch_finto():
    seen = []
    book = pages()

    def fetch(url):
        seen.append(url)
        return book[0] if len(seen) == 1 else book[1]

    rows = av.read_datastreams(SERVICE, LAYER, fetch=fetch)
    assert [r["id"] for r in rows] == [9001, 9002]
    assert len(seen) == 2 and seen[1] == book[0]["@iot.nextLink"]
    assert "properties/serviceName" in seen[0] and "properties/layerName" in seen[0]
    assert " " not in seen[0]                                   # un URL che urllib accetta


def test_read_datastreams_si_ferma_a_50_pagine():
    page = {"value": [], "@iot.nextLink": av.STA + "Datastreams?$skip=1000"}
    n = []
    av.read_datastreams(SERVICE, LAYER, fetch=lambda url: n.append(url) or page)
    assert len(n) == 50


# -- 2. posizione delle stazioni ---------------------------------------------------------------------------------------

def test_stations_da_locations_o_da_feature_of_interest():
    rows = av.parse_datastreams(pages()[0], SERVICE, LAYER) + av.parse_datastreams(pages()[1], SERVICE, LAYER)
    st = {s["id"]: s for s in av.stations(rows)}
    assert st[9001]["lon"] == pytest.approx(10.00180) and st[9001]["lat"] == pytest.approx(53.55012)
    assert st[9002]["lon"] == pytest.approx(9.994880) and st[9002]["lat"] == pytest.approx(53.549420)   # FeatureOfInterest
    rows.append({"id": 1, "lon": None, "lat": None})
    assert 1 not in {s["id"] for s in av.stations(rows)}         # senza posizione: scartata


def test_read_datastreams_filtra_per_riquadro():
    book = pages()
    rows = av.read_datastreams(SERVICE, LAYER, bbox=(10.0, 53.54, 10.01, 53.56),
                               fetch=lambda url: book[0] if "skip" not in url else book[1])
    assert [r["id"] for r in rows] == [9001]


# -- 3. conteggi ------------------------------------------------------------------------------------------------------

def test_parse_counts_scarta_i_risultati_non_numerici():
    c = av.parse_counts(js("hh_avme_observations_sintetico.json"))
    assert c == [(T0, T0 + 900, 101), (T0 + 900, T0 + 1800, 98), (T0 + 2700, T0 + 3600, 120)]


def test_counts_url_filtra_sul_tempo():
    url = urllib.parse.unquote(av.counts_url(9001, T0, T0 + 3600))
    assert url.startswith(av.STA + "Datastreams(9001)/Observations?")
    assert "phenomenonTime ge 2026-12-17T16:00:00Z" in url and "2026-12-17T17:00:00Z" in url
    assert "$orderby=phenomenonTime" in url and "$top=1000" in url


def test_read_counts_con_fetch_finto():
    obs = js("hh_avme_observations_sintetico.json")
    seen = []
    c = av.read_counts(9001, T0, T0 + 3600, fetch=lambda url: seen.append(url) or obs)
    assert len(c) == 3 and len(seen) == 1


# -- 4. MQTT ----------------------------------------------------------------------------------------------------------

def test_mqtt_count_riusa_parse_observation():
    assert av.topics([9001, 9002]) == ["v1.1/Datastreams(9001)/Observations", "v1.1/Datastreams(9002)/Observations"]
    payload = json.dumps({"phenomenonTime": "2026-12-17T16:15:00Z/2026-12-17T16:30:00Z", "result": 87}).encode()
    assert av.mqtt_count("v1.1/Datastreams(9001)/Observations", payload) == (9001, T0 + 900, T0 + 1800, 87)
    assert av.mqtt_count("v1.1/Things(5)/Locations", payload) is None            # topic sbagliato
    assert av.mqtt_count("v1.1/Datastreams(9001)/Observations", b"non json") is None
    senza = json.dumps({"phenomenonTime": "2026-12-17T16:15:00Z/2026-12-17T16:30:00Z", "result": "x"}).encode()
    assert av.mqtt_count("v1.1/Datastreams(9001)/Observations", senza) is None


def test_listen_usa_il_feed_esistente_senza_rete():
    made = {}

    class Feed:
        def __init__(self, topics, host=None, path=None):
            made.update(topics=topics, host=host, path=path)

        def connect(self):
            made["connected"] = True

        def observations(self, seconds):
            made["seconds"] = seconds
            yield ("v1.1/Datastreams(9001)/Observations",
                   json.dumps({"phenomenonTime": "2026-12-17T16:00:00Z/2026-12-17T16:15:00Z", "result": 5}).encode(), 0.0)
            yield "v1.1/Datastreams(9001)/Observations", b"{}", 0.0       # senza dati: saltato

        def close(self):
            made["closed"] = True

    out = list(av.listen([9001], 3, feed_factory=Feed))
    assert out == [(9001, T0, T0 + 900, 5)]
    assert made["host"] == "iot.hamburg.de" and made["path"] == "/mqtt" and made["closed"] and made["connected"]
    assert made["topics"] == ["v1.1/Datastreams(9001)/Observations"]


# -- 5. stazione e archi ----------------------------------------------------------------------------------------------

def test_station_edges_solo_archi_che_finiscono_entro_30_m():
    # arco lungo 100 m che va a est: il suo punto medio e' a 50 m dalla fine
    lon_m = 1 / (111320.0 * 0.5946)        # gradi di longitudine per metro a 53.55 N
    pts = {"a": [10.0, 53.55, 90.0, 100.0], "b": [10.0, 53.5503, 0.0, 40.0]}
    fine_a = 10.0 + 50 * lon_m
    assert av.station_edges(fine_a, 53.55, pts) == ["a"]
    assert av.station_edges(fine_a + 20 * lon_m, 53.55, pts) == ["a"]       # a 20 m dalla fine
    assert av.station_edges(fine_a + 40 * lon_m, 53.55, pts) == []          # a 40 m
    assert av.station_edges(10.0, 53.55, pts) == []                         # al punto medio: 50 m dalla fine
    assert av.station_edges(fine_a + 40 * lon_m, 53.55, pts, within=45.0) == ["a"]


def test_station_edges_sulla_rete_di_prova():
    pts = json.load(open(os.path.join(WB, "edge_points.json")))
    st = {s["id"]: s for s in av.stations(av.parse_datastreams(pages()[0], SERVICE, LAYER)
                                           + av.parse_datastreams(pages()[1], SERVICE, LAYER))}
    edges = av.station_edges(st[9001]["lon"], st[9001]["lat"], pts)
    assert "143726031#0" in edges and len(edges) < 6
    for e in edges:                                   # fine dell'arco entro 30 m (con la tolleranza dell'approssimazione)
        assert av.edge_end_distance(st[9001]["lon"], st[9001]["lat"], pts[e]) <= 30.0
    assert av.station_edges(10.05, 53.60, pts) == []


# -- 6. impianti con una stazione --------------------------------------------------------------------------------------

def _stations():
    rows = av.parse_datastreams(pages()[0], SERVICE, LAYER) + av.parse_datastreams(pages()[1], SERVICE, LAYER)
    return av.stations(rows)


def test_lights_with_station_sul_caso_sintetico():
    lanes = json.load(open(os.path.join(WB, "lanes.json")))
    # la stazione sintetica sta sul gruppo di impianti 79/467/78 (le geometrie registrate si sfiorano: 0, 9 e 27 m):
    # il piano diceva ["79"], ma entro 60 m le corsie degli impianti vicini sono tutte raggiunte (raggio invariato)
    assert av.lights_with_station(_stations(), lanes) == ["467", "78", "79"]
    assert av.lights_with_station(_stations(), lanes, within=5.0) == ["79"]
    assert av.lights_with_station([s for s in _stations() if s["id"] == 9002], lanes) == []   # la stazione al bordo
    lontane = [{"id": 1, "lon": 10.05, "lat": 53.60}]
    assert av.lights_with_station(lontane, lanes) == []


# -- 7. scala le rotte -------------------------------------------------------------------------------------------------

def _routes(path, n_a=40, n_b=40):
    root = ET.Element("routes")
    ET.SubElement(root, "vType", id="DEFAULT_VEHTYPE", length="4.5")
    k = 0
    for i in range(max(n_a, n_b)):
        for edges, n in (("a b", n_a), ("c d", n_b)):
            if i < n:
                v = ET.SubElement(root, "vehicle", id=str(k), depart="%.2f" % (k * 0.5))
                ET.SubElement(v, "route", edges=edges)
                k += 1
    ET.ElementTree(root).write(path)


def _count(path):
    out = Counter()
    for v in ET.parse(path).getroot().iter("vehicle"):
        out[v.find("route").attrib["edges"]] += 1
    return out


def test_scale_routes_raddoppia_e_dimezza(tmp_path):
    src = str(tmp_path / "in.rou.xml")
    _routes(src)
    dst = str(tmp_path / "out2.rou.xml")
    av.scale_routes(src, dst, {"a": 2.0}, seed=7)
    c = _count(dst)
    assert c["a b"] == 80 and c["c d"] == 40
    root = ET.parse(dst).getroot()
    ids = [v.attrib["id"] for v in root.iter("vehicle")]
    assert len(ids) == len(set(ids))
    departs = [float(v.attrib["depart"]) for v in root.iter("vehicle")]
    assert departs == sorted(departs)
    assert root.find("vType") is not None
    dst2 = str(tmp_path / "out05.rou.xml")
    av.scale_routes(src, dst2, {"a": 0.5}, seed=7)
    c = _count(dst2)
    assert 12 <= c["a b"] <= 28 and c["c d"] == 40
    dst3 = str(tmp_path / "out05b.rou.xml")
    av.scale_routes(src, dst3, {"a": 0.5}, seed=7)
    assert open(dst2, "rb").read() == open(dst3, "rb").read()            # seme fisso: deterministico
    av.scale_routes(src, str(tmp_path / "x.rou.xml"), {"a": 0.5}, seed=8)
    assert _count(str(tmp_path / "x.rou.xml"))["c d"] == 40


def test_scale_routes_media_dei_fattori_degli_archi_con_stazione(tmp_path):
    src = str(tmp_path / "in.rou.xml")
    _routes(src, 40, 0)
    dst = str(tmp_path / "o.rou.xml")
    av.scale_routes(src, dst, {"a": 3.0, "b": 1.0}, seed=7)             # media 2 su "a b"
    assert _count(dst)["a b"] == 80


@pytest.mark.skipif(not os.path.exists(os.path.join(WB, "routes_dtv.rou.xml")), reason="routes_dtv.rou.xml assente")
def test_scale_routes_sul_vero_routes_dtv(tmp_path):
    src = os.path.join(WB, "routes_dtv.rou.xml")
    before = av.route_counts(src)
    edge = "143726031#0"
    assert before[edge] > 20
    for f in (2.0, 0.5):
        dst = str(tmp_path / f"{f}.rou.xml")
        av.scale_routes(src, dst, {edge: f}, seed=7)
        after = av.route_counts(dst)
        assert after[edge] == pytest.approx(before[edge] * f, rel=0.2)
        touched = {e for r in read_routes(src).values() if edge in r for e in r}
        for e in set(before) - touched:             # le rotte che non passano dall'arco non cambiano
            assert after[e] == before[e]


def test_edge_factors_veicoli_ora_su_veicoli_dtv():
    assert av.edge_factors({"a": 600.0, "b": 100.0, "c": 50.0}, {"a": 300, "b": 400, "c": 0}) == {"a": 2.0, "b": 0.25}


# -- ora dei conteggi: stesso giorno e stessa ora, la piu' recente ------------------------------------------------------

def _utc(*a):
    return dt.datetime(*a, tzinfo=dt.timezone.utc).timestamp()


def test_stesso_giorno_e_ora_piu_recenti():
    ref = 1694703600                                    # gio 14 set 2023, 17:00 locali
    assert av.latest_same_slot(ref, _utc(2026, 12, 19, 12)) == _utc(2026, 12, 17, 16)         # inverno: 16:00 UTC
    assert av.latest_same_slot(ref, _utc(2026, 7, 4, 12)) == _utc(2026, 7, 2, 15)             # estate: 15:00 UTC
    # l'ora deve essere finita
    assert av.latest_same_slot(ref, _utc(2026, 12, 17, 16, 30)) == _utc(2026, 12, 10, 16)
    assert av.latest_same_slot(ref, _utc(2026, 12, 17, 17, 1)) == _utc(2026, 12, 17, 16)


# -- emulatore dei conteggi nella simulazione: mai dati futuri ----------------------------------------------------------

def test_count_emulator_usa_il_quarto_d_ora_solo_dopo_la_sua_fine():
    from drivenow.hamburg.world import CountEmulator
    em = CountEmulator(["e"], quarter=900.0)
    t = 0.0
    while t < 1800.0:
        # un veicolo ogni 10 s sull'arco "e", fermo sull'arco per due passi da 5 s: va contato una volta
        em.step(t, [("v%d" % int(t // 10), "e"), ("altro", "x")])
        assert (em.rate("e", t) is None) == (t < 900.0)
        t += 5.0
    assert em.rate("e", 900.0) == pytest.approx(90 / 900.0)
    assert em.rate("e", 1799.0) == pytest.approx(90 / 900.0)         # del quarto 0: il quarto 1 non e' ancora finito
    assert em.rate("x", 1000.0) is None                              # arco senza stazione: non contato


def test_count_emulator_non_vede_il_quarto_in_corso():
    from drivenow.hamburg.world import CountEmulator
    em = CountEmulator(["e"], quarter=900.0)
    for i in range(10):
        em.step(i * 10.0, [("a%d" % i, "e")])                          # 10 veicoli nel quarto 0
    for i in range(500):
        em.step(900.0 + i, [("b%d" % i, "e")])                          # 500 nel quarto 1, ancora in corso
    assert em.rate("e", 1399.0) == pytest.approx(10 / 900.0)
    assert em.rate("e", 1800.0) == pytest.approx(500 / 900.0)
