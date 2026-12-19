"""Voce 69, passo 3-4: tools/hamburg_build.py --demand avme (con risposte SINTETICHE e un fetch finto, senza rete)."""
import argparse
import datetime as dt
import json
import os
import shutil
import urllib.error

import pytest

from drivenow.sources import hamburg_avme as av
from test_avme import LAYER, T0, WB, pages, _stations, tool


@pytest.fixture(autouse=True)
def livello_di_prova(monkeypatch):
    monkeypatch.setattr(av, "LAYER_15MIN", LAYER)        # il nome vero e' da verificare dal vivo


def test_senza_impianti_la_domanda_resta_ai_bordi():
    build = tool("hamburg_build")
    from drivenow.network import load_sumo_net
    net = load_sumo_net(os.path.join(WB, "corridor.net.xml"))
    pts = json.load(open(os.path.join(WB, "edge_points.json")))
    lanes = json.load(open(os.path.join(WB, "lanes.json")))
    lontane_dagli_impianti = [s for s in _stations() if s["id"] == 9002]
    used, edges = build.avme_edges(lontane_dagli_impianti, lanes, pts, net.entry_edges())
    assert used == "bordi"
    assert edges and set(edges) <= set(net.entry_edges()) and "-146275774#1" in edges
    used, edges = build.avme_edges(_stations(), lanes, pts, net.entry_edges())
    assert used == "incroci" and "143726031#0" in edges


# -- 8. fallimenti: nessun ripiego silenzioso -----------------------------------------------------------------------------

def _scenario_copy(tmp_path):
    out = tmp_path / "willy-brandt"
    out.mkdir()
    for name in ("corridor.net.xml", "edge_points.json", "lanes.json", "scenario.json", "routes_dtv.rou.xml"):
        shutil.copy(os.path.join(WB, name), out / name)
    return out


def _args(start=T0):
    import argparse
    return argparse.Namespace(scenario="willy-brandt", avme_start=start)


def _quarters(counts, start=T0):
    iso = lambda t: dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"value": [{"phenomenonTime": f"{iso(start + 900 * i)}/{iso(start + 900 * (i + 1))}", "result": n}
                      for i, n in enumerate(counts)]}


def test_build_avme_senza_rete_non_scrive_nulla(tmp_path):
    build = tool("hamburg_build")
    out = _scenario_copy(tmp_path)
    before = sorted(os.listdir(out))

    def down(url):
        raise urllib.error.URLError("rete assente")

    assert build.build_avme_demand(_args(), build.SCENARIOS["willy-brandt"], str(out), fetch=down) is None
    assert sorted(os.listdir(out)) == before


def test_build_avme_senza_osservazioni_nell_ora_non_scrive_nulla(tmp_path):
    build = tool("hamburg_build")
    out = _scenario_copy(tmp_path)
    before = sorted(os.listdir(out))
    vuoto = lambda url: pages()[0] if "Datastreams?" in url else {"value": []}
    assert build.build_avme_demand(_args(), build.SCENARIOS["willy-brandt"], str(out), fetch=vuoto) is None
    assert sorted(os.listdir(out)) == before


def test_demand_avme_senza_file_dei_conteggi_e_un_errore_chiaro(tmp_path):
    build = tool("hamburg_build")
    out = _scenario_copy(tmp_path)
    with pytest.raises(SystemExit) as e:
        build.avme_or_exit(_args(), build.SCENARIOS["willy-brandt"], str(out), fetch=lambda u: (_ for _ in ()).throw(
            urllib.error.URLError("rete assente")))
    assert "avme" in str(e.value).lower() and "DTV" in str(e.value)
    assert not (out / "routes_avme.rou.xml").exists() and not (out / "avme.json").exists()


def test_build_avme_completo_con_fetch_finto(tmp_path):
    build = tool("hamburg_build")
    out = _scenario_copy(tmp_path)
    book = pages()

    def fetch(url):
        if "/Observations" in url:
            ds = int(url.split("Datastreams(")[1].split(")")[0])
            return _quarters({9001: [300, 300, 300, 300], 9002: [50, 50, 50, 50]}[ds])
        return book[0] if "skip" not in url else book[1]

    info = build.build_avme_demand(_args(), build.SCENARIOS["willy-brandt"], str(out), fetch=fetch)
    assert info is not None
    for name in ("avme.json", "routes_avme.rou.xml"):
        assert (out / name).is_file()
    saved = json.load(open(out / "avme.json"))
    assert saved["start"] == T0 and "SINTETICO" not in json.dumps(saved["source"])
    assert len(saved["counts_gz_b64"]) > 20                              # le risposte grezze, gzip + base64
    scen = json.load(open(out / "scenario.json"))
    d = scen["demand_avme"]
    assert d["counts_date"] == "2026-12-17" and d["hour_local"] == "17:00"
    assert "DL-DE-BY-2.0" in d["license"] or "dl-de/by-2-0" in d["license"]
    assert "Behörde für Verkehr und Mobilitätswende" in d["license"]
    assert "14/09/2023" in d["note"] and "giorno diverso" in d["note"]
    assert scen["avme"]["lights_with_station"] == ["467", "78", "79"] and scen["avme"]["used_for"] == "incroci"
    assert d["factors"]["143726031#0"] > 0
    # l'altra ricostruzione dallo stesso avme.json e' identica byte per byte, senza rete
    first = open(out / "routes_avme.rou.xml", "rb").read()
    (out / "routes_avme.rou.xml").unlink()
    again = build.build_avme_demand(_args(None), build.SCENARIOS["willy-brandt"], str(out),
                                    fetch=lambda u: (_ for _ in ()).throw(AssertionError("rete")))
    assert again is not None and open(out / "routes_avme.rou.xml", "rb").read() == first




def test_senza_il_nome_del_livello_e_con_piu_livelli_non_si_sceglie(tmp_path, monkeypatch):
    monkeypatch.setattr(av, "LAYER_15MIN", None)
    build = tool("hamburg_build")
    out = _scenario_copy(tmp_path)
    before = sorted(os.listdir(out))
    book = pages()
    with pytest.raises(SystemExit):          # il motivo e' in test_avme_giro1 (m6)
        build.build_avme_demand(_args(), build.SCENARIOS["willy-brandt"], str(out),
                                fetch=lambda u: book[0] if "skip" not in u else book[1])
    assert sorted(os.listdir(out)) == before


# -- il mondo di Amburgo: domanda "avme" ------------------------------------------------------------------------------

def test_il_mondo_senza_routes_avme_da_un_errore_chiaro(tmp_path, monkeypatch):
    from drivenow.hamburg import world
    d = tmp_path / "willy-brandt"
    d.mkdir()
    for name in ("scenario.json", "signals.csv.gz", "lanes.json", "links.json"):
        shutil.copy(os.path.join(WB, name), d / name)
    monkeypatch.setattr(world, "scenario_dir", lambda scenario: str(d))
    with pytest.raises(FileNotFoundError) as e:
        world.HamburgWorld(scenario="willy-brandt", demand="avme")
    assert "routes_avme.rou.xml" in str(e.value) and "--demand avme" in str(e.value) and "DTV" in str(e.value)


def test_demand_note_dice_che_i_conteggi_sono_di_un_altro_giorno(tmp_path):
    from drivenow.hamburg import world
    assert world.demand_note(WB, "dtv") is None
    assert world.demand_note(WB, "avme") is None or "giorno diverso" in world.demand_note(WB, "avme")["note"]
    d = tmp_path
    (d / "scenario.json").write_text(json.dumps({"demand_avme": {"counts_date": "2026-12-17", "hour_local": "17:00",
                                                                "note": "giorno diverso dai semafori", "factors": {"e": 2.0}}}))
    n = world.demand_note(str(d), "avme")
    assert n["counts_date"] == "2026-12-17" and "giorno diverso" in n["note"]


def test_gli_archi_con_conteggi_nel_mondo_sono_solo_agli_impianti_senza_spira(tmp_path):
    from drivenow.hamburg.world import HamburgWorld
    from drivenow.network import SIGNAL, load_sumo_net
    net = load_sumo_net(os.path.join(WB, "corridor.net.xml"))
    for name in ("edge_points.json",):
        shutil.copy(os.path.join(WB, name), tmp_path / name)
    w = object.__new__(HamburgWorld)
    w._data_dir, w.net = str(tmp_path), net
    w.edge_ds = {e: 1 for e in net.edges}
    stations = [{"id": s["id"], "lon": s["lon"], "lat": s["lat"]} for s in _stations()]

    def scenario(used):
        (tmp_path / "scenario.json").write_text(json.dumps({"avme": {"used_for": used}, "demand_avme": {"stations": stations}}))

    scenario("incroci")
    assert w._avme_edges(set()) == []                              # senza avme.json: come oggi
    (tmp_path / "avme.json").write_text("{}")
    edges = w._avme_edges(set())
    assert "143726031#0" in edges and all(net.nodes[net.edges[e].to_node].kind == SIGNAL for e in edges)
    assert w._avme_edges({"143726031#0"}) == [e for e in edges if e != "143726031#0"]   # con una spira: niente conteggio
    scenario("bordi")
    assert w._avme_edges(set()) == []                              # stazioni solo ai bordi: nessuna corsia con conteggi


def test_una_riga_non_dict_nella_pagina_viva_non_fa_un_traceback(tmp_path):
    """Giro 2 (m-a): una riga che non è un dict in una pagina non rompe la lettura con la rete."""
    build = tool("hamburg_build")
    out = _scenario_copy(tmp_path)
    book = pages()
    sporca = dict(book[0], value=list(book[0]["value"]) + [7, "x", None])

    def fetch(url):
        if "/Observations" in url:
            ds = int(url.split("Datastreams(")[1].split(")")[0])
            return _quarters({9001: [300, 300, 300, 300], 9002: [50, 50, 50, 50]}[ds])
        return sporca if "skip" not in url else book[1]

    info = build.build_avme_demand(_args(), build.SCENARIOS["willy-brandt"], str(out), fetch=fetch)
    assert info is not None
    assert (out / "avme.json").is_file()
