"""QA voce 69 (AVME): buchi trovati con il mutation testing sulle copie di lavoro. Offline, risposte sintetiche."""
import datetime as dt
import os
import random
import shutil
import xml.etree.ElementTree as ET

import pytest

from drivenow.estimator import CountLane, QueueEstimator
from drivenow.sources import hamburg_avme as av
from test_avme import LAYER, T0, WB, pages, tool, _routes
from test_avme_build import _args, _quarters, _scenario_copy


@pytest.fixture(autouse=True)
def livello_di_prova(monkeypatch):
    monkeypatch.setattr(av, "LAYER_15MIN", LAYER)


# -- conteggi: valori non validi ----------------------------------------------------------------------------------------

def _obs(*results):
    iso = "2026-12-17T16:00:00Z/2026-12-17T16:15:00Z"
    return {"value": [{"phenomenonTime": iso, "result": r} for r in results]}


def test_parse_counts_scarta_negativi_booleani_nan_e_stringhe():
    assert av.parse_counts(_obs(-3, True, False, float("nan"), float("inf"), "12", None)) == []
    assert [c[2] for c in av.parse_counts(_obs(0, 7, 7.4))] == [0, 7, 7]


# -- scale_routes ---------------------------------------------------------------------------------------------------------

def test_scale_routes_la_parte_frazionaria_e_proporzionale(tmp_path):
    src = str(tmp_path / "in.rou.xml")
    _routes(src, 400, 0)
    dst = str(tmp_path / "o.rou.xml")
    out = av.scale_routes(src, dst, {"a": 2.25}, seed=3)
    assert 2.25 * 400 * 0.9 <= out["vehicles_out"] <= 2.25 * 400 * 1.1      # media 2,25: non 2,75 ne' 2


def test_scale_routes_id_duplicati_non_collidono(tmp_path):
    root = ET.Element("routes")
    for i, vid in enumerate(("1", "1x1", "1x1x")):           # gli id delle copie sono gia' presi
        v = ET.SubElement(root, "vehicle", id=vid, depart=str(i * 100))
        ET.SubElement(v, "route", edges="a b")
    src = str(tmp_path / "in.rou.xml")
    ET.ElementTree(root).write(src)
    dst = str(tmp_path / "o.rou.xml")
    av.scale_routes(src, dst, {"a": 3.0}, seed=1)
    ids = [v.attrib["id"] for v in ET.parse(dst).getroot().iter("vehicle")]
    assert len(ids) == 9 and len(set(ids)) == 9


def test_scale_routes_senza_veicoli_o_fattore_zero(tmp_path):
    src = str(tmp_path / "in.rou.xml")
    _routes(src, 5, 5)
    dst = str(tmp_path / "o.rou.xml")
    assert av.scale_routes(src, dst, {"a": 0.0}, seed=1) == {"vehicles_in": 10, "vehicles_out": 5}
    assert av.edge_factors({"a": 10.0}, {"a": 0}) == {}                      # nessuna divisione per zero


# -- ora dei conteggi -------------------------------------------------------------------------------------------------------

def _utc(*a):
    return dt.datetime(*a, tzinfo=dt.timezone.utc).timestamp()


@pytest.mark.parametrize("giorno", range(14, 21))
def test_latest_same_slot_e_sempre_un_giovedi_alle_17_locali_gia_finito(giorno):
    ref = 1694703600                                       # gio 14 set 2023, 17:00 locali
    now = _utc(2026, 12, giorno, 10)
    t = av.latest_same_slot(ref, now)
    import zoneinfo
    loc = dt.datetime.fromtimestamp(t, zoneinfo.ZoneInfo("Europe/Berlin"))
    assert (loc.weekday(), loc.hour, loc.minute) == (3, 17, 0)
    assert t + 3600 <= now < t + 3600 + 7 * 86400


def test_latest_same_slot_attraversa_il_cambio_di_ora_legale():
    ref = 1694703600
    # 26 mar 2026 (giovedi', gia' in ora legale dal 29 mar? no: il cambio e' domenica 29): 26 mar e' inverno
    assert av.latest_same_slot(ref, _utc(2026, 3, 30, 12)) == _utc(2026, 3, 26, 16)
    assert av.latest_same_slot(ref, _utc(2026, 4, 3, 12)) == _utc(2026, 4, 2, 15)
    # 29 ott 2026 (cambio domenica 25): 17:00 locali = 16:00 UTC
    assert av.latest_same_slot(ref, _utc(2026, 10, 26, 12)) == _utc(2026, 10, 22, 15)
    assert av.latest_same_slot(ref, _utc(2026, 10, 30, 12)) == _utc(2026, 10, 29, 16)


# -- CountLane / QueueEstimator -----------------------------------------------------------------------------------------------

def test_count_lane_non_accumula_prima_di_conoscere_il_colore():
    q = CountLane(max_cars=40)
    q.set_rate(0.0, 0.3)
    q.signal(100.0, False)                      # il colore arriva solo ora: prima non si sa nulla
    assert q.cars(100.0) == 0
    assert q.cars(110.0) == 3


def test_count_lane_ignora_i_tassi_negativi():
    q = CountLane(max_cars=40)
    q.signal(0.0, False)
    q.set_rate(0.0, -5.0)
    assert q.cars(100.0) == 0


def test_estimator_una_spira_vince_sul_conteggio_della_stessa_corsia():
    est = QueueEstimator([("a", 0)], {"a": 100.0}, lambda e: None, count_lanes=[("a", 0), ("a", 1)])
    assert ("a", 0) not in est.count_lanes and ("a", 1) in est.count_lanes


# -- hamburg_build: la stazione conta solo con i quattro quarti dell'ora ---------------------------------------------------

def _build(tmp_path, quarti_9001, extra=None):
    build = tool("hamburg_build")
    out = _scenario_copy(tmp_path)
    book = pages()

    def fetch(url):
        if "/Observations" in url:
            ds = int(url.split("Datastreams(")[1].split(")")[0])
            if ds == 9001:
                return quarti_9001
            return _quarters([50, 50, 50, 50])
        return book[0] if "skip" not in url else book[1]

    info = build.build_avme_demand(_args(), build.SCENARIOS["willy-brandt"], str(out), fetch=fetch)
    return info


def test_stazione_con_tre_quarti_non_conta(tmp_path):
    info = _build(tmp_path, _quarters([300, 300, 300]))
    assert info is not None and 9001 not in info["stations_used"] and 9002 in info["stations_used"]


def test_quarti_fuori_dall_ora_non_si_contano(tmp_path):
    q = _quarters([300, 300, 300, 300], start=T0 - 900)       # solo tre quarti dentro l'ora scelta
    info = _build(tmp_path, q)
    assert info is not None and 9001 not in info["stations_used"]


def test_stazione_con_quattro_quarti_conta(tmp_path):
    info = _build(tmp_path, _quarters([300, 300, 300, 300]))
    assert info is not None and {9001, 9002} <= set(info["stations_used"])


# -- avme.json guasto: errore, mai ripiego su DTV ------------------------------------------------------------------------

def test_avme_json_corrotto_non_scrive_le_rotte(tmp_path):
    build = tool("hamburg_build")
    out = _scenario_copy(tmp_path)
    (out / "avme.json").write_text("{non json", encoding="utf-8")
    with pytest.raises(SystemExit):
        build.build_avme_demand(_args(None), build.SCENARIOS["willy-brandt"], str(out),
                                fetch=lambda u: (_ for _ in ()).throw(AssertionError("rete")))
    assert not (out / "routes_avme.rou.xml").exists()
