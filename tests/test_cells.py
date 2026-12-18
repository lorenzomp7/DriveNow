"""Voce 76: celle di circa 2 x 2 km costruite da OpenStreetMap (drivenow/cells.py). Overpass e rete sono sempre finti."""
import math

import pytest

from drivenow import cells
from drivenow.cells import codice_cella, riquadro, riquadro_dati

CODICI = {
    "Amburgo": (53.5503, 9.9930, "7975_6269", (53.55, 9.969507, 53.568, 9.99981)),
    "Torino": (45.0703, 7.6869, "7503_7364", (45.054, 7.664176, 45.072, 7.68966)),
    "Brescia": (45.5416, 10.2118, "7530_7400", (45.54, 10.2022, 45.558, 10.227903)),
    "Helsinki": (60.1699, 24.9384, "8342_5664", None),
    "Monaco": (48.1372, 11.5756, "7674_7102", None),
    "Amsterdam": (52.3676, 4.9041, "7909_6271", None),
}


def test_codice_cella_valori_fissati_e_bordi():
    for nome, (lat, lon, codice, box) in CODICI.items():
        assert codice_cella(lat, lon) == codice, nome
        assert codice_cella(lat, lon) == codice_cella(lat, lon)
        if box is not None:
            assert riquadro(codice) == pytest.approx(box, abs=1e-6), nome
    # poli e antimeridiano
    assert codice_cella(90, 180) == "9999_3"
    assert codice_cella(-90, -180) == "0_0"
    # bordo sud-ovest nella cella, nord-est nella vicina
    for codice in ("7975_6269", "7503_7364", "7530_7400"):
        s, o, n, e = riquadro(codice)
        assert codice_cella(s, o) == codice
        j, i = (int(x) for x in codice.split("_"))
        assert codice_cella(n, o) == f"{j + 1}_{codice_cella(n, o).split('_')[1]}"
        assert codice_cella(n - 1e-6, e - 1e-6) == codice
        assert codice_cella(s, e) != codice
        assert codice_cella(n, o) != codice
    for male in ("", "abc", "7975", "7975_", "_6269", "7975_6269_1", "-1_5", "12345_1", "1_1234567890",
                 "10000_0", "0_99999", "7975_999999"):
        with pytest.raises(ValueError):
            riquadro(male)


def test_cella_di_circa_2_km_a_ogni_latitudine():
    for lat in (0.0, 30.0, 45.0, 53.0, 60.0, 66.0):
        codice = codice_cella(lat + 0.0005, 10.0)
        s, o, n, e = riquadro(codice)
        centro = (s + n) / 2
        ew = (e - o) * 111320.0 * math.cos(math.radians(centro))
        ns = (n - s) * 111320.0
        assert 1900 <= ew <= 2100, (lat, ew)
        assert 1900 <= ns <= 2100, (lat, ns)


def test_riquadro_dati_allargato_di_300_m():
    s, o, n, e = riquadro("7975_6269")
    ds, do, dn, de = riquadro_dati("7975_6269")
    centro = (s + n) / 2
    assert s - ds == pytest.approx(300 / 111320, rel=1e-6)
    assert dn - n == pytest.approx(300 / 111320, rel=1e-6)
    assert o - do == pytest.approx(300 / (111320 * math.cos(math.radians(centro))), rel=1e-6)
    assert de - e == pytest.approx(o - do, rel=1e-6)
    assert cells.MARGINE_M == 300.0 and cells.LAT_PASSO_U == 18_000
    ds, do, dn, de = riquadro_dati("7975_6269", 100.0)
    assert s - ds == pytest.approx(100 / 111320, rel=1e-6)


def test_celle_intorno_il_proprio_codice_per_primo_senza_doppioni():
    lat, lon = CODICI["Amburgo"][:2]
    c = cells.celle_intorno(lat, lon, 200.0)
    assert c[0] == "7975_6269" and len(set(c)) == len(c)
    assert cells.celle_intorno(lat, lon, 1.0)[0] == "7975_6269"
    # a ridosso del bordo nord-est compaiono le vicine
    s, o, n, e = riquadro("7975_6269")
    vicino = cells.celle_intorno(n - 0.0001, e - 0.0001, 200.0)
    assert vicino[0] == "7975_6269" and "7975_6270" in vicino and any(c.startswith("7976_") for c in vicino)


# -- rete da Overpass (commit 2) ------------------------------------------------------------------------

import gzip
import importlib.util
import json
from pathlib import Path

from drivenow.matching import Abbinatore
from drivenow.sources import osm
from overpass_finto import NODI, risposta_overpass

ROOT = Path(__file__).resolve().parent.parent
LAT0, LON0 = 53.5503, 9.9930
CODICE = codice_cella(LAT0, LON0)
ADESSO = 20805 * 86400.0 + 3600


def _costruisci(autostrada=False, lat0=LAT0, lon0=LON0):
    return cells.costruisci(codice_cella(lat0, lon0), risposta_overpass(lat0, lon0, autostrada), ADESSO)


def test_tipi_di_strada_come_hamburg_build():
    spec = importlib.util.spec_from_file_location("hamburg_build_prova", ROOT / "tools" / "hamburg_build.py")
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    attesi = [t.split(".", 1)[1] for t in modulo.KEEP_TYPES.split(",")]
    assert list(osm.STRADE) == attesi


def test_query_rete_contiene_riquadro_tipi_e_nodi():
    q = osm.query_rete((53.5473, 9.96497, 53.5707, 10.00433))
    assert q.startswith("[out:json][timeout:60];")
    assert "(53.547300,9.964970,53.570700,10.004330)" in q
    for tipo in osm.STRADE:
        assert tipo in q
    assert '["area"!="yes"]' in q and '["access"!~"^(no|private)$"]' in q and '["motor_vehicle"!~"^(no|private)$"]' in q
    assert "(._;>;);" in q and q.rstrip().endswith("out body qt;")


def test_costruisci_rete_da_risposta_finta():
    dati = _costruisci(autostrada=True)
    rete = cells.rete_da_dati(dati)
    n = lambda k: rete.nodes[str(NODI[k])]
    assert [n(k).kind for k in "ABCD"] == ["border", "signal", "signal", "border"]
    assert n("S").kind == "border" and n("N").kind == "border"
    assert all(n(k).plan is None for k in "BC")
    ids = set(rete.edges)
    assert {"w1000:101:102", "w1000:102:103", "w1000:103:104", "w1000:104:103", "w1000:103:101",
            "w2000:201:103", "w2000:103:202"} <= ids
    # il semaforo «solo avanti» a meta' via non spezza la strada contraria
    assert "w1000:103:102" not in ids and "w1000:102:101" not in ids
    # via a doppio senso in un verso e a senso unico: nessuna strada contraria della laterale
    assert "w2000:202:103" not in ids and "w2000:103:201" not in ids
    # la via reversibile e' scartata
    assert not any(i.startswith("w4000") for i in ids)
    assert rete.edges["w1000:101:102"].speed == pytest.approx(50 / 3.6, abs=0.01)
    assert rete.edges["w2000:201:103"].speed == pytest.approx(30 / 3.6, abs=0.01)         # predefinita prudente
    assert rete.edges["w3000:301:302"].speed == pytest.approx(90 / 3.6, abs=0.01)         # maxspeed=none -> predefinita
    assert rete.edges["w1000:101:102"].name == "Hauptstrasse"
    assert 90 < rete.edges["w1000:101:102"].length < 110
    # nessuna inversione a U
    assert rete.edges["w1000:102:103"].next_edges and "w1000:103:101" not in rete.edges["w1000:102:103"].next_edges
    assert sorted(rete.edges["w2000:201:103"].next_edges) == ["w1000:103:101", "w1000:103:104", "w2000:103:202"]
    assert rete.geo and rete.geo["zona"] == 32 and rete.geo["nord"] is True
    assert dati["autostrade"] == ["A7"]
    assert _costruisci()["autostrade"] == []
    # ricorda: l'abbinatore trova la strada giusta e il prossimo semaforo e' l'id OSM
    ab = Abbinatore(rete)
    a = ab.abbina(LAT0, LON0, 8.0, 0.0, 5.0, None, 1000.0)
    assert a.certo and a.edge == "w2000:201:103"
    assert ab.prossimo_semaforo(a.edge, a.pos)[0] == "103"
    # punti(): una riga per strada, lon/lat vicine al punto
    p = cells.punti(rete)
    assert set(p) == ids and abs(p["w2000:201:103"][0] - LON0) < 1e-4 and 0 <= p["w2000:201:103"][2] < 360


def test_risposta_con_errore_di_runtime_non_e_una_cella_vuota():
    for male in ({"remark": "runtime error: Query timed out in \"query\" at line 3", "elements": []}, {}, {"elements": None},
                 {"elements": "x"}):
        with pytest.raises(ValueError):
            cells.costruisci(CODICE, male, ADESSO)
    vuota = cells.costruisci(CODICE, {"elements": []}, ADESSO)
    rete = cells.rete_da_dati(vuota)
    assert not rete.nodes and not rete.edges and vuota["autostrade"] == []


def test_formato_del_file_e_ritorno_identico(tmp_path):
    dati = _costruisci(autostrada=True)
    assert dati["versione"] == 1 and dati["cella"] == CODICE
    assert isinstance(dati["giorno"], int) and dati["giorno"] == 20805
    assert dati["fonte"].startswith("© OpenStreetMap contributors")
    assert len(dati["riquadro_dati"]) == 4 and set(dati["geo"]) == {"offset", "zona", "nord"}
    assert not any(k in dati for k in ("ora", "t", "adesso"))
    percorso = tmp_path / f"{CODICE}.json.gz"
    byte = cells.scrivi_file(str(percorso), dati)
    assert byte == percorso.stat().st_size
    assert not (tmp_path / f"{CODICE}.json.gz.tmp").exists()
    grezzo = json.loads(gzip.decompress(percorso.read_bytes()).decode("utf-8"))
    assert grezzo == json.loads(json.dumps(dati))
    letto = cells.leggi_file(str(percorso))
    a, b = cells.rete_da_dati(dati), cells.rete_da_dati(letto)
    assert set(a.nodes) == set(b.nodes) and set(a.edges) == set(b.edges)
    for k in a.edges:
        assert (a.edges[k].length, a.edges[k].speed, a.edges[k].shape, a.edges[k].next_edges) == \
               (b.edges[k].length, b.edges[k].speed, b.edges[k].shape, b.edges[k].next_edges)
    assert all((a.nodes[k].x, a.nodes[k].y, a.nodes[k].kind, a.nodes[k].major) ==
               (b.nodes[k].x, b.nodes[k].y, b.nodes[k].kind, b.nodes[k].major) for k in a.nodes)
    # un file non valido si cancella
    for male in (b"non gzip", gzip.compress(b"{non json"), gzip.compress(json.dumps({**dati, "versione": 2}).encode()),
                 gzip.compress(json.dumps({**dati, "cella": "1_1"}).encode())):
        percorso.write_bytes(male)
        with pytest.raises(ValueError):
            cells.leggi_file(str(percorso))
        assert not percorso.exists()


# -- Celle: coda, disco, 429, tetti (commit 3) ----------------------------------------------------------------------

import email.utils
import os
import socket
import threading
import time
import urllib.parse

from drivenow.cells import Celle
from overpass_finto import ServerFinto


class Orologio:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t

    def avanza(self, s):
        self.t += s


@pytest.fixture
def server():
    s = ServerFinto()
    yield s
    s.chiudi()


def _punto(k):
    """Il punto numero k: celle diverse, lontane fra loro."""
    return 45.0 + 0.05 * k, 9.0


def _celle(tmp_path, server, **kw):
    kw.setdefault("orologio", Orologio())
    kw.setdefault("adesso", lambda: 20805 * 86400.0 + 3600)
    c = Celle(str(tmp_path / "celle"), url=server.url, **kw)
    c.intervallo = 0.0
    return c


def _costruisci_k(c, k):
    lat, lon = _punto(k)
    c.mondo_per(lat, lon)
    assert c.lavora_una_volta() is True
    return codice_cella(lat, lon)


def _porta_chiusa():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{s.getsockname()[1]}/api/interpreter"


def test_prima_richiesta_costruisce_la_seconda_legge_dal_disco_senza_rete(tmp_path, server):
    c = _celle(tmp_path, server)
    assert c.mondo_per(LAT0, LON0) is None
    assert c.lavora_una_volta() is True
    assert (tmp_path / "celle" / f"{CODICE}.json.gz").is_file()
    m = c.mondo_per(LAT0, LON0)
    assert m is not None and m.codice == CODICE and m.rete.edges and c.n_pronte() == 1
    assert c.lavora_una_volta() is False
    d = Celle(str(tmp_path / "celle"), url=_porta_chiusa())
    assert d.mondo_per(LAT0, LON0) is None
    assert d.lavora_una_volta() is True
    assert d.mondo_per(LAT0, LON0) is not None
    assert server.n_richieste == 1


def test_una_costruzione_alla_volta(tmp_path, server):
    rilascio = threading.Event()
    server.copione = [("blocca", rilascio)]
    c = _celle(tmp_path, server, orologio=time.monotonic)
    c.avvia_thread()
    try:
        for k in range(3):
            assert c.mondo_per(*_punto(k)) is None
        t0 = time.monotonic()
        while server.n_richieste < 1 and time.monotonic() - t0 < 5:
            time.sleep(0.01)
        time.sleep(0.3)
        assert server.n_richieste == 1 and server.max_attive == 1
        rilascio.set()
        t0 = time.monotonic()
        while c.n_pronte() < 3 and time.monotonic() - t0 < 10:
            time.sleep(0.02)
        assert c.n_pronte() == 3 and server.max_attive == 1 and server.n_richieste == 3
    finally:
        rilascio.set()
        c.ferma()


@pytest.mark.parametrize("valore,attesa", [("120", 120), (None, 60), ("data", 100), ("boh", 60)])
def test_429_nessun_tentativo_prima_del_retry_after(tmp_path, valore, attesa):
    adesso = 1_700_000_000.0
    if valore == "data":                       # la data si legge con l'ora vera di scarica_http
        valore = email.utils.formatdate(time.time() + 100, usegmt=True)
    s = ServerFinto([("429", valore)])
    try:
        ck = Orologio()
        c = _celle(tmp_path, s, orologio=ck, adesso=lambda: adesso)
        assert c.mondo_per(LAT0, LON0) is None
        assert c.lavora_una_volta() is True and s.n_richieste == 1 and c.n_pronte() == 0
        ck.avanza(attesa - 5)
        assert c.lavora_una_volta() is False and s.n_richieste == 1
        ck.avanza(10)
        assert c.lavora_una_volta() is True and s.n_richieste == 2
        assert c.mondo_per(LAT0, LON0) is not None
    finally:
        s.chiudi()


def test_attesa_da_limiti():
    assert cells.attesa_da("0", 0) == 1 and cells.attesa_da("999999", 0) == 3600
    assert cells.attesa_da(email.utils.formatdate(0, usegmt=True), 10_000) == 1
    assert cells.attesa_da("", 0) == 60 and cells.attesa_da(None, 0) == 60


def test_timeout_di_overpass_non_salva_e_mette_in_pausa(tmp_path):
    s = ServerFinto([("dorme", 5)] * 3)
    try:
        ck = Orologio()
        corta = lambda *a, **k: cells.scarica_http(*a, **{**k, "timeout": 0.5})
        c = _celle(tmp_path, s, orologio=ck, scarica=corta)
        assert c.mondo_per(LAT0, LON0) is None
        assert c.lavora_una_volta() is True and s.n_richieste == 1
        assert not list((tmp_path / "celle").glob("*.json.gz")) and c.n_pronte() == 0
        ck.avanza(59)
        assert c.lavora_una_volta() is False
        ck.avanza(2)                                    # pausa di 60 s passata
        assert c.lavora_una_volta() is True and s.n_richieste == 2
        ck.avanza(121)                                  # la seconda pausa e' di 120 s
        assert c.lavora_una_volta() is True and s.n_richieste == 3
        # terzo errore della stessa cella: un'ora senza riprovarla
        assert c.mondo_per(LAT0, LON0) is None
        ck.avanza(1000)
        assert c.lavora_una_volta() is False and s.n_richieste == 3
        ck.avanza(2700)
        assert c.mondo_per(LAT0, LON0) is None
        assert c.lavora_una_volta() is True and s.n_richieste == 4 and c.mondo_per(LAT0, LON0) is not None
    finally:
        s.chiudi()


def test_remark_di_runtime_non_salva_la_cella(tmp_path):
    s = ServerFinto([("remark",)])
    try:
        c = _celle(tmp_path, s)
        c.mondo_per(LAT0, LON0)
        assert c.lavora_una_volta() is True
        assert not list((tmp_path / "celle").glob("*")) and c.mondo_per(LAT0, LON0) is None
    finally:
        s.chiudi()




def test_tetto_di_spazio_esce_la_cella_meno_usata(tmp_path, server):
    c = _celle(tmp_path, server)
    a = _costruisci_k(c, 0)
    c.orologio.avanza(5)
    b = _costruisci_k(c, 1)
    c.orologio.avanza(5)
    dim = c.spazio_byte() // 2
    c.max_byte = int(dim * 2.5)
    assert c.mondo_per(*_punto(0)) is not None             # A usata dopo B
    c.orologio.avanza(5)
    cc = _costruisci_k(c, 2)
    cartella = tmp_path / "celle"
    assert not (cartella / f"{b}.json.gz").exists()
    assert (cartella / f"{a}.json.gz").exists() and (cartella / f"{cc}.json.gz").exists()
    assert c.spazio_byte() <= c.max_byte
    assert c.n_pronte() == 3                                  # B resta in memoria anche senza file


def test_tetto_abbassato_si_applica_all_avvio(tmp_path, server):
    c = _celle(tmp_path, server)
    codici = [_costruisci_k(c, k) for k in range(3)]
    dim = c.spazio_byte() // 3
    for giorno, codice in zip((100, 200, 300), codici):
        t = giorno * 86400.0
        os.utime(tmp_path / "celle" / f"{codice}.json.gz", (t, t))
    (tmp_path / "celle" / f"{codici[0]}.json.gz.tmp").write_bytes(b"x")
    d = Celle(str(tmp_path / "celle"), max_byte=int(dim * 2.5))
    presenti = sorted(p.name for p in (tmp_path / "celle").iterdir())
    assert presenti == sorted(f"{x}.json.gz" for x in codici[1:])      # il piu' vecchio esce, il .tmp e' tolto
    assert d.spazio_byte() <= d.max_byte


def test_celle_in_memoria_con_tetto(tmp_path, server):
    c = _celle(tmp_path, server, in_memoria=2)
    codici = [_costruisci_k(c, k) for k in range(3)]
    assert c.n_pronte() == 2
    assert (tmp_path / "celle" / f"{codici[0]}.json.gz").exists()
    n = server.n_richieste
    assert c.mondo_per(*_punto(0)) is None            # uscita dalla memoria: si rilegge dal disco
    assert c.lavora_una_volta() is True and c.mondo_per(*_punto(0)) is not None and server.n_richieste == n


def test_senza_cartella_solo_in_memoria(tmp_path, server):
    c = Celle(None, url=server.url)
    c.intervallo = 0.0
    assert c.mondo_per(LAT0, LON0) is None and c.lavora_una_volta() is True
    assert c.mondo_per(LAT0, LON0) is not None and c.spazio_byte() == 0
    assert list(tmp_path.iterdir()) == []


def test_file_corrotto_si_cancella_e_si_ricostruisce(tmp_path, server):
    c = _celle(tmp_path, server)
    c.mondo_per(LAT0, LON0)
    c.lavora_una_volta()
    percorso = tmp_path / "celle" / f"{CODICE}.json.gz"
    percorso.write_bytes(b"corrotto")
    d = _celle(tmp_path, server)
    assert d.mondo_per(LAT0, LON0) is None
    assert d.lavora_una_volta() is True and not percorso.exists() and d.n_pronte() == 0
    assert d.lavora_una_volta() is True and percorso.exists()
    assert d.mondo_per(LAT0, LON0) is not None and server.n_richieste == 2


def test_da_env(tmp_path):
    assert Celle.da_env(str(tmp_path), None, environ={}) is None
    assert Celle.da_env(str(tmp_path), None, environ={"DRIVENOW_CELLE": "0"}) is None
    c = Celle.da_env(str(tmp_path), None, environ={"DRIVENOW_CELLE": "1"})
    assert c.max_byte == 500 * 1048576 and c.in_memoria == 6 and c.cartella == str(tmp_path / "celle")
    assert (tmp_path / "celle").is_dir()
    c = Celle.da_env(str(tmp_path), None, environ={"DRIVENOW_CELLE": "1", "DRIVENOW_CELLE_MAX_MB": "7",
                                                  "DRIVENOW_CELLE_MEMORIA": "3"})
    assert c.max_byte == 7 * 1048576 and c.in_memoria == 3
    for male in ("0", "-5", "abc", ""):
        c = Celle.da_env(str(tmp_path), None, environ={"DRIVENOW_CELLE": "1", "DRIVENOW_CELLE_MAX_MB": male,
                                                      "DRIVENOW_CELLE_MEMORIA": male})
        assert c.max_byte == 500 * 1048576 and c.in_memoria == 6
    c = Celle.da_env(None, None, environ={"DRIVENOW_CELLE": "1"})
    assert c.cartella is None
    (tmp_path / "file").write_text("x")
    assert Celle.da_env(str(tmp_path / "file"), None, environ={"DRIVENOW_CELLE": "1"}).cartella is None


def test_user_agent_post_e_un_riquadro(tmp_path, server):
    c = _celle(tmp_path, server)
    c.mondo_per(LAT0, LON0)
    c.lavora_una_volta()
    r = server.richieste[0]
    assert r["metodo"] == "POST" and "DriveNow" in r["intestazioni"]["User-Agent"]
    assert r["intestazioni"]["Content-Type"] == "application/x-www-form-urlencoded"
    assert r["intestazioni"]["Accept-Encoding"] == "identity"
    assert urllib.parse.parse_qs(r["corpo"])["data"] == [osm.query_rete(riquadro_dati(CODICE))]


def test_limite_di_costruzioni_per_ora(tmp_path, server):
    c = _celle(tmp_path, server)
    for k in range(30):
        _costruisci_k(c, k)
        c.orologio.avanza(11)
    c.mondo_per(*_punto(30))
    assert c.lavora_una_volta() is False and server.n_richieste == 30
    c.orologio.avanza(3600)
    assert c.lavora_una_volta() is True and server.n_richieste == 31


def test_nessuna_coordinata_ne_codice_cella_nei_log(tmp_path, capfd):
    s = ServerFinto([("ok",), ("429", "5"), ("dorme", 5)])
    try:
        ck = Orologio()
        corta = lambda *a, **k: cells.scarica_http(*a, **{**k, "timeout": 0.5})
        c = _celle(tmp_path, s, orologio=ck, scarica=corta)
        c.mondo_per(LAT0, LON0)
        c.lavora_una_volta()                       # costruita
        c.mondo_per(*_punto(1))
        c.lavora_una_volta()                       # 429
        ck.avanza(10)
        c.lavora_una_volta()                       # timeout
        (tmp_path / "celle" / f"{CODICE}.json.gz").write_bytes(b"x")
        d = _celle(tmp_path, s, orologio=ck)
        d.mondo_per(LAT0, LON0)
        d.lavora_una_volta()                       # file corrotto
        err = capfd.readouterr().err
        assert "celle: " in err and "costruita" in err and "occupato" in err
        for vietato in (CODICE, codice_cella(*_punto(1)), "53.55", "9.99", "45.05", "127.0.0.1", "data="):
            assert vietato not in err
    finally:
        s.chiudi()


def test_mondo_per_usa_la_vicina_vicino_al_bordo(tmp_path, server):
    c = _celle(tmp_path, server)
    c.mondo_per(LAT0, LON0)
    c.lavora_una_volta()
    s, o, n, e = riquadro(CODICE)
    lat = (s + n) / 2
    dlon = lambda m: m / (111320.0 * math.cos(math.radians(lat)))
    assert c.mondo_per(lat, e + dlon(50)).codice == CODICE       # a 50 m dal bordo, nella vicina non ancora pronta
    assert c.mondo_per(lat, e + dlon(500)) is None               # a 500 m: mappa in preparazione
