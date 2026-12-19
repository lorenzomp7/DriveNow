"""Voce 69, giro 1 di correzioni (Reviewer e QA): dati corrotti, fuso orario, link, colonna avme, ipotesi dichiarate.
Tutte le risposte sono SINTETICHE (rete bloccata)."""
import base64
import gzip
import json
import os
import urllib.error
import zoneinfo

import pytest

from drivenow.sources import hamburg_avme as av
from test_avme import LAYER, T0, WB, _stations, pages, tool
from test_avme_build import _args, _quarters, _scenario_copy

MSG = "avme.json illeggibile o di un'altra versione"


@pytest.fixture(autouse=True)
def livello_di_prova(monkeypatch):
    monkeypatch.setattr(av, "LAYER_15MIN", LAYER)


def _fetch(counts=None):
    book = pages()
    counts = counts or {9001: [300, 300, 300, 300], 9002: [50, 50, 50, 50]}

    def fetch(url):
        if "/Observations" in url:
            return _quarters(counts[int(url.split("Datastreams(")[1].split(")")[0])])
        return book[0] if "skip" not in url else book[1]
    return fetch


def _costruisci(tmp_path, counts=None):
    build = tool("hamburg_build")
    out = _scenario_copy(tmp_path)
    info = build.build_avme_demand(_args(), build.SCENARIOS["willy-brandt"], str(out), fetch=_fetch(counts))
    assert info is not None
    return build, out, info


# -- M1 e m8: ipotesi dichiarate nei dati ---------------------------------------------------------------------------------

def test_scenario_registra_i_datastream_per_arco(tmp_path):
    _, _, info = _costruisci(tmp_path)
    per_edge = info["datastreams_per_edge"]
    assert per_edge and set(per_edge) == set(info["factors"])          # un numero per ogni arco con fattore
    assert all(isinstance(n, int) and n >= 1 for n in per_edge.values())
    assert per_edge["143726031#0"] >= 1


def test_scenario_elenca_gli_archi_con_fattore_zero(tmp_path):
    _, _, info = _costruisci(tmp_path)
    assert info["edges_with_zero_count"] == []                         # conteggi positivi: nessun arco azzerato
    (tmp_path / "zero").mkdir()
    _, _, info = _costruisci(tmp_path / "zero", {9001: [0, 0, 0, 0], 9002: [0, 0, 0, 0]})
    assert info["edges_with_zero_count"] and all(info["factors"][e] == 0 for e in info["edges_with_zero_count"])
    assert info["edges_with_zero_count"] == sorted(e for e, f in info["factors"].items() if f == 0)


# -- M2: dati corrotti -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("page", ["testo", 3, None, ["x"], {"value": "x"}, {"value": [None, 3, "x", []]}])
def test_parse_scarta_pagine_e_righe_non_dict(page):
    assert av.parse_datastreams(page, "s", None) == []
    assert av.parse_counts(page) == []


def test_parse_tiene_le_righe_buone_accanto_a_quelle_rotte():
    ok = pages()[0]["value"][0]
    assert len(av.parse_datastreams({"value": ["x", None, ok]}, av.SERVICE_NAME, LAYER)) == 1
    good = _quarters([1, 2, 3, 4])["value"]
    assert len(av.parse_counts({"value": [7, None] + good})) == 4
    assert av.parse_datastreams({"value": [{"properties": "x", "name": "n"}]}, av.SERVICE_NAME, None) == []


def _gz(raw: bytes) -> str:
    return base64.b64encode(gzip.compress(raw)).decode()


CORROTTI = {
    "non_json": "{non json",
    "lista": "[]",
    "senza_chiavi": json.dumps({"counts_gz_b64": "x"}),
    "senza_start": json.dumps({"service": "s", "layer": None, "retrieved_utc": "x", "counts_gz_b64": _gz(b"{}")}),
    "base64_rotto": json.dumps({"start": T0, "service": "s", "layer": None, "retrieved_utc": "x", "counts_gz_b64": "!!!"}),
    "non_gzip": json.dumps({"start": T0, "service": "s", "layer": None, "retrieved_utc": "x",
                            "counts_gz_b64": base64.b64encode(b"ciao").decode()}),
    "gzip_troncato": json.dumps({"start": T0, "service": "s", "layer": None, "retrieved_utc": "x",
                                 "counts_gz_b64": base64.b64encode(gzip.compress(b"{}" * 500)[:20]).decode()}),
    "gzip_non_json": json.dumps({"start": T0, "service": "s", "layer": None, "retrieved_utc": "x",
                                 "counts_gz_b64": _gz(b"non json")}),
    "gzip_lista": json.dumps({"start": T0, "service": "s", "layer": None, "retrieved_utc": "x", "counts_gz_b64": _gz(b"[]")}),
    "senza_datastreams": json.dumps({"start": T0, "service": "s", "layer": None, "retrieved_utc": "x",
                                     "counts_gz_b64": _gz(b'{"observations": {}}')}),
    "osservazioni_non_dict": json.dumps({"start": T0, "service": "s", "layer": None, "retrieved_utc": "x",
                                         "counts_gz_b64": _gz(b'{"datastreams": [], "observations": [1]}')}),
}


@pytest.mark.parametrize("nome", sorted(CORROTTI))
@pytest.mark.parametrize("start", [T0, None])
def test_avme_json_corrotto_da_un_errore_chiaro_e_non_scrive_nulla(tmp_path, nome, start):
    build = tool("hamburg_build")
    out = _scenario_copy(tmp_path)
    (out / "avme.json").write_text(CORROTTI[nome], encoding="utf-8")
    before = sorted(os.listdir(out))
    with pytest.raises(SystemExit) as e:
        build.avme_or_exit(_args(start), build.SCENARIOS["willy-brandt"], str(out),
                           fetch=lambda u: (_ for _ in ()).throw(AssertionError("rete")))
    assert MSG in str(e.value) and "--demand avme" in str(e.value)
    assert sorted(os.listdir(out)) == before and not (out / "routes_avme.rou.xml").exists()


# -- M3: fuso orario senza tzdata -------------------------------------------------------------------------------------------

def _senza_tzdata(monkeypatch):
    def manca(*a, **k):
        raise zoneinfo.ZoneInfoNotFoundError("Europe/Berlin")
    monkeypatch.setattr(zoneinfo, "ZoneInfo", manca)


def test_latest_same_slot_senza_tzdata_dice_di_installarlo(monkeypatch):
    _senza_tzdata(monkeypatch)
    with pytest.raises(RuntimeError) as e:
        av.latest_same_slot(T0, T0 + 86400)
    assert "tzdata" in str(e.value)


def test_build_avme_senza_tzdata_e_un_errore_chiaro_e_non_scrive_nulla(tmp_path, monkeypatch):
    build = tool("hamburg_build")
    out = _scenario_copy(tmp_path)
    before = sorted(os.listdir(out))
    _senza_tzdata(monkeypatch)
    with pytest.raises(SystemExit) as e:
        build.build_avme_demand(_args(), build.SCENARIOS["willy-brandt"], str(out), fetch=_fetch())
    assert "tzdata" in str(e.value)
    assert sorted(os.listdir(out)) == before


# -- m4 e m5: la colonna avme e i colori delle spire -----------------------------------------------------------------------

class _Reg:
    """Registra le chiamate allo stimatore."""
    def __init__(self):
        self.calls, self.edges = [], set()

    def signal(self, e, lane, t, green):
        self.calls.append(("signal", e, lane, t, green))

    def rate(self, e, lane, t, v):
        self.calls.append(("rate", e, lane, t, v))

    def merge(self, occ, t, with_counts=False):
        out = {e: list(v) for e, v in occ.items()}
        if with_counts:
            out["a"].append((1.0, 0.0))                    # una coda in piu' dai conteggi
        return out


def _mondo_conteggi(codes, t, quarter0=90):
    from drivenow.hamburg.world import CountEmulator, HamburgWorld
    w = object.__new__(HamburgWorld)
    w.vehicles, w._internal, w.T0, w.t, w.dt = {}, set(), 1000.0, t, 1.0
    w.loops, w.fleet, w._queue_clock = [], None, 99.0
    w._loop_em = type("L", (), {"step": lambda self, cars: []})()
    w.history = type("H", (), {"code_at": lambda self, ds, real: codes.get(ds)})()
    w.estimator = _Reg()
    w._count_em = CountEmulator(["e"])
    w._count_em.counts["e"][0] = quarter0
    w._count_lanes, w.edge_ds = {"e": 2}, {"e": "dse"}
    return w


@pytest.mark.parametrize("code,green", [(1, False), (2, False), (3, True), (4, False), (6, True)])
def test_codici_di_colore_delle_corsie_con_conteggi(code, green):
    w = _mondo_conteggi({"dse": code}, 1000.0)
    w._step_loops()
    assert [c for c in w.estimator.calls if c[0] == "signal"] == [("signal", "e", 0, 1000.0, green), ("signal", "e", 1, 1000.0, green)]


@pytest.mark.parametrize("code", [0, 5, 9, None, 7])
def test_dato_mancante_o_spento_non_e_verde_ne_cambia_nulla(code):
    w = _mondo_conteggi({"dse": code}, 1000.0)
    w._step_loops()
    assert [c for c in w.estimator.calls if c[0] == "signal"] == []


def test_il_tasso_va_diviso_per_le_corsie_e_manca_nel_primo_quarto():
    w = _mondo_conteggi({"dse": 3}, 1000.0)                    # quarto 1: il quarto 0 e' finito (90 veicoli in 900 s)
    w._step_loops()
    assert [c for c in w.estimator.calls if c[0] == "rate"] == [("rate", "e", 0, 1000.0, 0.05), ("rate", "e", 1, 1000.0, 0.05)]
    w = _mondo_conteggi({"dse": 3}, 100.0)                     # primo quarto: nessun tasso
    w._step_loops()
    assert [c for c in w.estimator.calls if c[0] == "rate"] == []


def _mondo_coda(con_conteggi):
    from drivenow.hamburg.world import CountEmulator
    w = _mondo_conteggi({}, 1000.0)
    w._count_em = CountEmulator(["e"]) if con_conteggi else None
    w._queue_clock, w.dt = 0.0, 1.0
    w.fleet = type("F", (), {"occupancy": lambda self, t: {"a": [(5.0, 0.0), (9.0, 8.0)]}})()
    w._approaches, w.queue_errors = {"a": ["a"]}, {}
    return w


def test_la_colonna_avme_c_e_solo_con_i_conteggi_e_fleet_e_fused_non_cambiano():
    senza, con = _mondo_coda(False), _mondo_coda(True)
    senza._step_loops()
    con._step_loops()
    for group in ("all", "others"):
        assert sorted(senza.queue_errors[group]) == ["fleet", "fused"]
        assert sorted(con.queue_errors[group]) == ["avme", "fleet", "fused"]
        for name in ("fleet", "fused"):
            assert senza.queue_errors[group][name] == con.queue_errors[group][name]
    assert con.queue_errors["all"]["fleet"] == [(1, 0)] and con.queue_errors["all"]["avme"] == [(2, 0)]


def _setup(monkeypatch, tmp_path, used_for):
    import shutil
    from drivenow.hamburg import world
    from drivenow.network import load_sumo_net
    net = load_sumo_net(os.path.join(WB, "corridor.net.xml"))
    shutil.copy(os.path.join(WB, "edge_points.json"), tmp_path / "edge_points.json")
    (tmp_path / "scenario.json").write_text(json.dumps({"avme": {"used_for": used_for},
                                                        "demand_avme": {"stations": _stations()}}))
    (tmp_path / "avme.json").write_text("{}")
    monkeypatch.setattr(world, "place_loops", lambda *a, **k: [])
    w = object.__new__(world.HamburgWorld)
    w._data_dir, w.net, w.det_offset = str(tmp_path), net, 0.0
    w.edge_ds = {e: 1 for e in net.edges}
    w.conn = type("C", (), {"edge": type("E", (), {"getLaneNumber": lambda self, e: 2})()})()
    w.advisor = type("A", (), {"car_space": 7.5})()
    w._setup_loops()
    return w


def test_con_stazioni_solo_ai_bordi_non_c_e_ne_emulatore_ne_colonna(monkeypatch, tmp_path):
    w = _setup(monkeypatch, tmp_path, "bordi")
    assert w.count_edges == [] and w._count_em is None


def test_con_stazioni_agli_incroci_c_e_l_emulatore(monkeypatch, tmp_path):
    w = _setup(monkeypatch, tmp_path, "incroci")
    assert w.count_edges and w._count_em is not None


# -- m6: piu' livelli e nessun nome ---------------------------------------------------------------------------------------

def test_piu_livelli_e_nessun_nome_dice_di_impostare_layer_15min(tmp_path, monkeypatch):
    monkeypatch.setattr(av, "LAYER_15MIN", None)
    build = tool("hamburg_build")
    out = _scenario_copy(tmp_path)
    before = sorted(os.listdir(out))
    with pytest.raises(SystemExit) as e:
        build.avme_or_exit(_args(), build.SCENARIOS["willy-brandt"], str(out), fetch=_fetch())
    assert "LAYER_15MIN" in str(e.value) and "più livelli" in str(e.value) and LAYER in str(e.value)
    assert "rete assente" not in str(e.value)
    assert sorted(os.listdir(out)) == before


# -- s10: nextLink solo verso il servizio ---------------------------------------------------------------------------------

@pytest.mark.parametrize("link", ["file:///etc/passwd", "https://example.invalid/v1.1/Datastreams?x=1",
                                  "http://iot.hamburg.de/v1.1/Datastreams", "https://iot.hamburg.de.evil.example/v1.1/",
                                  5, ""])
def test_nextlink_fuori_dal_servizio_non_si_segue(link):
    seen = []
    page = {"value": pages()[0]["value"], "@iot.nextLink": link}
    rows = av.read_datastreams(av.SERVICE_NAME, LAYER, fetch=lambda u: seen.append(u) or page)
    assert len(seen) == 1 and rows
    seen.clear()
    assert len(av.read_counts(9001, T0, T0 + 3600, fetch=lambda u: seen.append(u) or {"value": [], "@iot.nextLink": link})) == 0
    assert len(seen) == 1


def test_nextlink_del_servizio_si_segue_ancora():
    seen = []
    link = av.STA + "Datastreams?$skip=1000"
    pgs = [{"value": [], "@iot.nextLink": link}, {"value": []}]
    av.read_counts(9001, T0, T0 + 3600, fetch=lambda u: seen.append(u) or pgs[len(seen) - 1])
    assert seen[1] == link
