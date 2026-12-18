"""Voce 86: GET /api/dati/semafori e /api/dati/traffico (drivenow/api_dati.py): dati ricavati, pubblici, senza chiave.
Ore e orologio finti, server su 127.0.0.1, nessuna rete."""
import datetime
import json
import threading
import urllib.error
import urllib.request
import zoneinfo
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from drivenow.api_dati import (BBOX_LATO_MAX_KM, BboxNonValido, DatiRicavati, affidabilita_semaforo, affidabilita_tratto, classe_cicli, classe_passaggi,
                               ip_cliente, leggi_bbox)
from drivenow.network import demo_city, load_sumo_net
from drivenow.server import Runner, make_handler
from drivenow.signal_store import EPOCA_GIORNO, SignalStore
from drivenow.simulation import SimConfig, Simulation
from drivenow.trip_store import ArchivioViaggi

ROOT = Path(__file__).resolve().parent.parent
BERLINO = zoneinfo.ZoneInfo("Europe/Berlin")
SEM, ACC = "S1", "strada-1"
V1 = "a" * 32
BBOX = "9.99,53.54,10.02,53.56"
ORIGINE = "https://esempio.invalid"
MARTEDI = datetime.datetime(2026, 3, 3, 7, 0, 0, tzinfo=BERLINO).timestamp()
ADESSO = MARTEDI + 1800.0                    # martedi' 3/3/2026 7:30, fascia 6-9, feriale
GIORNO = datetime.date(2026, 3, 3).toordinal() - EPOCA_GIORNO
CHIAVI_AMMESSE = {"versione", "bbox", "calcolato", "fuso", "fascia", "tipo_giorno", "attribuzione", "semafori", "tratti",
                  "id", "lat", "lon", "accessi", "accesso", "verso", "ciclo_s", "verde", "cicli_classe", "fonte", "aggiornato",
                  "affidabilita", "forma", "velocita_media_kmh", "passaggi_classe", "errore"}


def ciclo_di_60(store, cicli, inizio=MARTEDI, solo_verdi=False):
    """Verde 0-29 s di un ciclo di 60 s allineato alla mezzanotte (come test_signal_store)."""
    for n in range(cicli):
        t0 = inizio + 60 * n
        for s in range(30):
            store.aggiungi(SEM, ACC, "", t0 + s, 60, "auto", verdi=1)
        for s in range(30, 60):
            store.aggiungi(SEM, ACC, "", t0 + s, 60, "auto", verdi=1 if solo_verdi else 0, rossi=0 if solo_verdi else 1)


@pytest.fixture(scope="module")
def rete():
    return load_sumo_net(str(ROOT / "data" / "hamburg" / "willy-brandt" / "corridor.net.xml"))


class Mondo:
    pass


@pytest.fixture
def mondo(tmp_path, rete):
    m = Mondo()
    m.net, m.ora, m.orologio = rete, [ADESSO], [1000.0]
    m.sem = SignalStore.apri(tmp_path, now=lambda: m.ora[0], environ={"DRIVENOW_TZ": "Europe/Berlin"})
    assert m.sem is not None
    assert m.sem.registra_semaforo(SEM, 53.55, 10.01, "prova")
    assert m.sem.registra_semaforo("S2", 53.70, 10.30, "prova")          # lontano dal riquadro
    ciclo_di_60(m.sem, 15)
    m.arch = ArchivioViaggi.apri(tmp_path, m.sem.tz, now=lambda: m.ora[0])
    assert m.arch is not None
    m.a = next(e for e in rete.edges.values() if e.id == "143726031#0")
    m.b = next(e for e in rete.edges.values() if e.id == "645702101#0")
    # un lotto vero, con coordinate riconoscibili a 7 decimali
    punti = [(ADESSO - 100 + i, 53.5512345, 10.0123457, 5.0, 90.0, 5.0) for i in range(3)]
    assert m.arch.accetta(V1, punti, punti[0][0]) == "ok"
    righe = [(m.a.id, "6-9", "feriale", 150.0, 15.0, GIORNO)] * 6 + [(m.b.id, "6-9", "feriale", 50.0, 5.0, GIORNO)]
    m.arch.chiudi_lotto(1, 1, righe)
    m.dati = DatiRicavati(rete, m.sem, m.arch, now=lambda: m.ora[0], orologio=lambda: m.orologio[0])
    yield m
    m.arch.chiudi()
    m.sem.chiudi()


def risposta(m, tipo, query=f"bbox={BBOX}", ip="198.51.100.1", dati=None):
    codice, corpo, intestazioni = (dati or m.dati).rispondi(tipo, query, ip)
    return codice, json.loads(corpo), intestazioni, corpo


def chiavi(x):
    if isinstance(x, dict):
        for k, v in x.items():
            yield k
            yield from chiavi(v)
    elif isinstance(x, list):
        for v in x:
            yield from chiavi(v)


# -- 1, 2: il contenuto ----------------------------------------------------------------------------------

def test_semafori_di_un_riquadro(mondo):
    codice, j, _, _ = risposta(mondo, "semafori")
    assert codice == 200
    assert j["versione"] == 1 and j["fuso"] == "Europe/Berlin"
    assert j["fascia"] == "6-9" and j["tipo_giorno"] == "feriale" and j["calcolato"] == ADESSO
    assert j["bbox"] == [9.99, 53.54, 10.02, 53.56]
    assert any("dl-de/by-2-0" in a for a in j["attribuzione"]) and any("ODbL" in a for a in j["attribuzione"])
    assert [s["id"] for s in j["semafori"]] == [SEM]                 # S2 e' fuori dal riquadro
    s = j["semafori"][0]
    assert (s["lat"], s["lon"]) == (53.55, 10.01)
    (acc,) = s["accessi"]
    assert acc["accesso"] == ACC and acc["verso"] is None and acc["ciclo_s"] == 60
    assert acc["verde"] == [[0, 30, "certo"]]
    assert acc["cicli_classe"] == "10-29" and acc["fonte"] == "auto" and "cicli" not in acc
    assert acc["aggiornato"] == "2026-03-03" and acc["affidabilita"] == "media"


def test_traffico_di_un_riquadro(mondo):
    codice, j, _, _ = risposta(mondo, "traffico")
    assert codice == 200
    assert j["versione"] == 1 and j["fascia"] == "6-9" and j["tipo_giorno"] == "feriale"
    assert all("ODbL" in a or "OpenStreetMap" in a for a in j["attribuzione"])
    assert [t["id"] for t in j["tratti"]] == [mondo.a.id]            # B ha 1 passaggio: assente, mai "libero"
    t = j["tratti"][0]
    assert t["velocita_media_kmh"] == 36.0 and t["passaggi_classe"] == "5-9" and "passaggi" not in t
    assert t["aggiornato"] == "2026-03-03" and t["affidabilita"] == "bassa"
    assert len(t["forma"]) == 9
    for lon, lat in t["forma"]:
        assert round(lon, 5) == lon and round(lat, 5) == lat
    assert t["forma"][0] == [10.00492, 53.5502]


def test_riquadro_senza_dati_e_semaforo_senza_accessi(mondo):
    mondo.sem.registra_semaforo("S3", 53.555, 10.015, "prova")
    _, j, _, _ = risposta(mondo, "semafori")
    s3 = next(s for s in j["semafori"] if s["id"] == "S3")
    assert s3["accessi"] == []
    _, j, _, _ = risposta(mondo, "traffico", "bbox=9.0,53.0,9.01,53.01")
    assert j["tratti"] == []


# -- 3: privacy ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("tipo", ["semafori", "traffico"])
def test_nessun_dato_dei_viaggi_grezzi(mondo, tipo):
    _, j, _, corpo = risposta(mondo, tipo)
    assert set(chiavi(j)) <= CHIAVI_AMMESSE
    testo = corpo.decode()
    for vietato in (V1, "53.5512345", "10.0123457", "5512345", '"punti"', '"lotto"', '"sub"', "viaggio"):
        assert vietato not in testo


# -- 4, 5: il riquadro -----------------------------------------------------------------------------------

def test_riquadro_troppo_grande(mondo):
    for tipo in ("semafori", "traffico"):
        codice, j, h, _ = risposta(mondo, tipo, "bbox=9.99,53.50,10.05,53.56")
        assert codice == 400 and "riquadro troppo grande" in j["errore"] and "5 km" in j["errore"]
        assert h["Cache-Control"] == "no-store"
    assert BBOX_LATO_MAX_KM == 5.0


@pytest.mark.parametrize("query", ["", "x=1", "bbox=1,2,3", "bbox=nan,53,10,54", "bbox=9,inf,10,54", "bbox=a,b,c,d",
                                   "bbox=10,53,9,54", "bbox=9,54,10,53", "bbox=9,53,10,95", "bbox=-181,53,10,54",
                                   f"bbox={BBOX}&bbox={BBOX}", f"bbox={BBOX}&a=1&b=2&c=3&d=4&e=5", "bbox=9,53,9,54"])
def test_bbox_non_valido(mondo, query):
    for tipo in ("semafori", "traffico"):
        codice, j, h, _ = risposta(mondo, tipo, query)
        assert codice == 400 and "bbox" in j["errore"]
        assert h["Cache-Control"] == "no-store"


def test_bbox_aggancio_alla_griglia():
    assert leggi_bbox("bbox=9.9901,53.5401,10.0201,53.5601") == (9.99, 53.54, 10.021, 53.561)
    with pytest.raises(BboxNonValido) as e:
        leggi_bbox("bbox=1,2,3")
    assert "bbox" in e.value.args[0]


# -- 6: cache --------------------------------------------------------------------------------------------

def test_cache_60_secondi_e_istantanea_del_traffico_una_volta_al_giorno(mondo):
    primo = mondo.dati.rispondi("traffico", f"bbox={BBOX}", "198.51.100.1")[1]
    # dati nuovi: 4 passaggi lenti sul tratto A; il tempo va avanti oltre i 60 s della cache delle risposte
    mondo.arch.chiudi_lotto(1, 1, [(mondo.a.id, "6-9", "feriale", 100.0, 50.0, GIORNO)] * 4)
    mondo.ora[0] += 5
    mondo.orologio[0] += 59
    assert mondo.dati.rispondi("traffico", f"bbox={BBOX}", "198.51.100.2")[1] == primo
    mondo.orologio[0] += 2
    assert json.loads(mondo.dati.rispondi("traffico", f"bbox={BBOX}", "198.51.100.3")[1])["tratti"][0]["passaggi_classe"] == "5-9"
    # la copia della tabella si rinnova al cambio di giorno locale (o dopo 24 h): solo allora i 4 passaggi si vedono
    mondo.ora[0] += 3600
    mondo.orologio[0] += 61
    assert json.loads(mondo.dati.rispondi("traffico", f"bbox={BBOX}", "198.51.100.4")[1])["tratti"][0]["passaggi_classe"] == "5-9"
    mondo.ora[0] += 86400
    mondo.orologio[0] += 61
    t = json.loads(mondo.dati.rispondi("traffico", f"bbox={BBOX}", "198.51.100.5")[1])["tratti"][0]
    assert t["passaggi_classe"] == "10-29" and t["affidabilita"] == "media" and t["velocita_media_kmh"] < 36.0


def test_istantanea_al_cambio_di_giorno_locale_senza_20_ore_non_si_rinnova(mondo):
    mondo.ora[0] = MARTEDI + 16 * 3600 + 3000          # 23:50 di martedi', fascia notte
    riga = (mondo.a.id, "notte", "feriale", 100.0, 50.0, GIORNO)
    mondo.arch.chiudi_lotto(1, 1, [riga] * 5)
    classe = lambda ip: json.loads(mondo.dati.rispondi("traffico", f"bbox={BBOX}", ip)[1])["tratti"][0]["passaggi_classe"]
    assert classe("198.51.100.1") == "5-9"
    mondo.arch.chiudi_lotto(1, 1, [riga] * 5)
    mondo.ora[0] += 3 * 3600 + 300          # 02:55 di mercoledi': altro giorno locale, ma solo 3 h dalla lettura
    mondo.orologio[0] += 61
    assert classe("198.51.100.2") == "5-9"
    mondo.ora[0] += 22 * 3600          # giovedi' 00:55: altro giorno e piu' di 20 h dalla lettura
    mondo.orologio[0] += 61
    assert classe("198.51.100.3") == "10-29"


_LETTURE = []


def _contatore(dati, giorno, t, chiave=("prova",)):
    """Quante volte il calcolo e' partito finora (la lista e' azzerata dal primo uso di ogni test)."""
    dati._istantanea(chiave, giorno, t, lambda: _LETTURE.append(1))
    return len(_LETTURE)


def test_regola_di_rinnovo_20_ore_con_cambio_di_giorno_o_24_ore(mondo):
    d, g, t0 = mondo.dati, 100, 1_000_000.0
    _LETTURE.clear()
    assert _contatore(d, g, t0) == 1
    assert _contatore(d, g + 1, t0 + 35) == 1                       # giorno cambiato dopo 35 s: no
    assert _contatore(d, g + 1, t0 + 20 * 3600 - 1) == 1            # giorno cambiato, 19 h 59 min 59 s: no
    assert _contatore(d, g + 1, t0 + 20 * 3600) == 2                # giorno cambiato e 20 h: si'
    t1 = t0 + 20 * 3600
    assert _contatore(d, g + 1, t1 + 86399) == 2                    # stesso giorno, meno di 24 h: no
    assert _contatore(d, g + 1, t1 + 86400) == 3                    # 24 h: si', anche nello stesso giorno
    t2 = t1 + 86400
    assert _contatore(d, g + 5, t2 - 3600) == 3                     # orologio indietro: non rinnova, anche con giorno diverso
    assert _contatore(d, g + 1, t2 - 86400 * 3) == 3
    assert _contatore(d, g + 1, t2 + 86401) == 4                    # t + 86401 s dalla lettura: si'


def test_istantanea_nella_stessa_giornata_non_si_rilegge(mondo):
    letture = []
    originale = mondo.arch.traffico_ricavato
    mondo.arch.traffico_ricavato = lambda *a: letture.append(a) or originale(*a)
    for i in range(5):
        mondo.orologio[0] += 61                 # cache delle risposte scaduta ogni volta
        mondo.ora[0] += 61
        mondo.dati.rispondi("traffico", f"bbox={BBOX}", "198.51.100.1")
    assert len(letture) == 1


def test_due_riquadri_nello_stesso_quadrato_sono_la_stessa_voce(mondo):
    a = mondo.dati.rispondi("semafori", "bbox=9.9901,53.5401,10.0201,53.5601", "198.51.100.1")
    mondo.ora[0] += 5
    b = mondo.dati.rispondi("semafori", "bbox=9.9902,53.5402,10.0202,53.5602", "198.51.100.1")
    assert a[0] == 200 and a[1] == b[1]


# -- 7: tetto per indirizzo ------------------------------------------------------------------------------

def test_tetto_per_ip(mondo):
    for _ in range(30):
        assert mondo.dati.rispondi("semafori", f"bbox={BBOX}", "198.51.100.1")[0] == 200
    codice, corpo, h = mondo.dati.rispondi("semafori", f"bbox={BBOX}", "198.51.100.1")
    assert codice == 429 and int(h["Retry-After"]) >= 1 and h["Cache-Control"] == "no-store"
    assert "troppe richieste" in json.loads(corpo)["errore"]
    assert mondo.dati.rispondi("semafori", f"bbox={BBOX}", "198.51.100.2")[0] == 200       # un altro indirizzo
    mondo.ora[0] += 61
    assert mondo.dati.rispondi("semafori", f"bbox={BBOX}", "198.51.100.1")[0] == 200


def test_ip_cliente():
    assert ip_cliente("203.0.113.5", "198.51.100.7") == "203.0.113.5"            # client pubblico: X-Forwarded-For ignorato
    assert ip_cliente("127.0.0.1", "203.0.113.9, 198.51.100.7") == "198.51.100.7"  # dietro il proxy: l'ultima voce
    assert ip_cliente("10.0.0.2", "198.51.100.7") == "198.51.100.7"
    assert ip_cliente("127.0.0.1", None) == "127.0.0.1"
    assert ip_cliente("127.0.0.1", "non-un-indirizzo") == "127.0.0.1"
    assert ip_cliente("2001:db8::1:2:3:4", None) == ip_cliente("2001:db8::9:9:9:9", None)    # stesso /64
    assert ip_cliente("2001:db8::1:2:3:4", None) != ip_cliente("2001:db8:0:1::1", None)


# -- 8: senza archivio -----------------------------------------------------------------------------------

def test_senza_archivio_503(mondo):
    senza = DatiRicavati(mondo.net, None, None, now=lambda: ADESSO)
    for tipo in ("semafori", "traffico"):
        codice, j, h, _ = risposta(mondo, tipo, dati=senza)
        assert codice == 503 and "manca l'archivio" in j["errore"] and "Retry-After" not in h
    assert risposta(mondo, "semafori", "bbox=1,2,3", dati=senza)[0] == 400       # prima il riquadro, poi la disponibilita'
    solo_semafori = DatiRicavati(mondo.net, mondo.sem, None, now=lambda: ADESSO)
    assert risposta(mondo, "semafori", dati=solo_semafori)[0] == 200
    assert risposta(mondo, "traffico", dati=solo_semafori)[0] == 503


# -- 9: via HTTP -----------------------------------------------------------------------------------------

@pytest.fixture
def server(mondo):
    runner = Runner(Simulation(demo_city(), SimConfig(seed=2)), speed=1)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(runner, allowed_origins=(ORIGINE,), dati=mondo.dati))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def prendi(base, path, **headers):
    try:
        with urllib.request.urlopen(urllib.request.Request(base + path, headers=headers), timeout=10) as r:
            return r.status, r.read(), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers


def test_intestazioni_http(server):
    codice, corpo, h = prendi(server, f"/api/dati/semafori?bbox={BBOX}", Origin=ORIGINE)
    assert codice == 200 and json.loads(corpo)["versione"] == 1
    assert h["Cache-Control"] == "public, max-age=60"
    assert h.get_all("Access-Control-Allow-Origin") == ["*"]
    assert h["Content-Type"] == "application/json; charset=utf-8"
    codice, corpo, h = prendi(server, "/api/dati/traffico?bbox=1,2,3")
    assert codice == 400 and h["Cache-Control"] == "no-store"
    assert prendi(server, "/api/dati/altro")[0] == 404


def test_tetto_via_http_con_x_forwarded_for(server):
    for _ in range(30):
        assert prendi(server, f"/api/dati/traffico?bbox={BBOX}", **{"X-Forwarded-For": "198.51.100.7"})[0] == 200
    codice, _, h = prendi(server, f"/api/dati/traffico?bbox={BBOX}", **{"X-Forwarded-For": "198.51.100.7"})
    assert codice == 429 and int(h["Retry-After"]) >= 1
    assert prendi(server, f"/api/dati/traffico?bbox={BBOX}", **{"X-Forwarded-For": "198.51.100.8"})[0] == 200


def test_senza_dati_il_server_risponde_503(rete):
    runner = Runner(Simulation(demo_city(), SimConfig(seed=2)), speed=1)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(runner))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        codice, corpo, _ = prendi(f"http://127.0.0.1:{srv.server_address[1]}", f"/api/dati/semafori?bbox={BBOX}")
        assert codice == 503 and "errore" in json.loads(corpo)
    finally:
        srv.shutdown()


# -- 10: mai un verde inventato --------------------------------------------------------------------------

def test_profili_senza_dati_sufficienti(tmp_path):
    poco = SignalStore.apri(tmp_path / "poco", environ={"DRIVENOW_TZ": "Europe/Berlin"})
    poco.registra_semaforo(SEM, 53.55, 10.01, "prova")
    ciclo_di_60(poco, poco.cicli_min - 1)
    ((p,),) = [s["accessi"] for s in poco.profili(9.99, 53.54, 10.02, 53.56, ADESSO)]
    assert p["classi"] is None and p["cicli"] == poco.cicli_min - 1
    verdi = SignalStore.apri(tmp_path / "verdi", environ={"DRIVENOW_TZ": "Europe/Berlin"})
    verdi.registra_semaforo(SEM, 53.55, 10.01, "prova")
    ciclo_di_60(verdi, verdi.cicli_min + 5, solo_verdi=True)
    ((p,),) = [s["accessi"] for s in verdi.profili(9.99, 53.54, 10.02, 53.56, ADESSO)]
    assert p["classi"] is None
    poco.chiudi()
    verdi.chiudi()


def test_mai_verde_senza_dati(tmp_path, rete):
    """Senza profilo: un accesso `auto` (imparato da pochi viaggi) non esce; uno `amburgo` esce senza ciclo ne' verde."""
    for nome, cicli, solo_verdi in (("poco", 3, False), ("verdi", 15, True)):
        for fonte in ("auto", "amburgo"):
            s = SignalStore.apri(tmp_path / (nome + fonte), now=lambda: ADESSO, environ={"DRIVENOW_TZ": "Europe/Berlin"})
            s.registra_semaforo(SEM, 53.55, 10.01, "prova")
            for n in range(cicli):
                for sec in range(60):
                    ver = solo_verdi or sec < 30
                    s.aggiungi(SEM, ACC, "", MARTEDI + 60 * n + sec, 60, fonte, verdi=int(ver), rossi=int(not ver))
            d = DatiRicavati(rete, s, None, now=lambda: ADESSO)
            codice, corpo, _ = d.rispondi("semafori", f"bbox={BBOX}", "198.51.100.1")
            (sem,) = json.loads(corpo)["semafori"]
            assert codice == 200
            if fonte == "auto":
                assert sem["accessi"] == [] and ACC not in corpo.decode()
            else:
                (acc,) = sem["accessi"]
                assert acc["ciclo_s"] is None and acc["verde"] is None and acc["affidabilita"] == "nessuna"
                assert acc["cicli_classe"] is None and acc["fonte"] == "amburgo"
            s.chiudi()


def test_semaforo_imparato_da_un_solo_viaggio_non_esce(tmp_path, rete):
    s = SignalStore.apri(tmp_path, now=lambda: ADESSO, environ={"DRIVENOW_TZ": "Europe/Berlin"})
    try:
        s.registra_semaforo(SEM, 53.55, 10.01, "prova")
        for sec in range(60):
            s.aggiungi(SEM, ACC, "", MARTEDI + sec, 60, "auto", verdi=int(sec < 30), rossi=int(sec >= 30))
        corpo = DatiRicavati(rete, s, None, now=lambda: ADESSO).rispondi("semafori", f"bbox={BBOX}", "198.51.100.1")[1].decode()
        assert json.loads(corpo)["semafori"][0]["accessi"] == []
        for vietato in (ACC, "2026-03-03", '"cicli'):
            assert vietato not in corpo
    finally:
        s.chiudi()


def test_nessun_conteggio_esatto_nelle_risposte(mondo):
    for tipo in ("semafori", "traffico"):
        corpo = risposta(mondo, tipo)[3].decode()
        for chiave in ('"cicli"', '"passaggi"'):
            assert chiave not in corpo
    assert risposta(mondo, "semafori")[1]["semafori"][0]["accessi"][0]["cicli_classe"] in ("10-29", "30+")
    for n, atteso in ((5, "5-9"), (9, "5-9"), (10, "10-29"), (29, "10-29"), (30, "30+"), (500, "30+")):
        assert classe_passaggi(n) == atteso
    for n, atteso in ((10, "10-29"), (29, "10-29"), (30, "30+")):
        assert classe_cicli(n, 10) == atteso


def test_affidabilita():
    sicuro, probabile = [(0.0, 30.0, "certain")], [(0.0, 30.0, "probable")]
    assert affidabilita_semaforo(None, 50, 10) == "nessuna"
    assert affidabilita_semaforo(probabile, 50, 10) == "bassa"
    assert affidabilita_semaforo(sicuro, 15, 10) == "media"
    assert affidabilita_semaforo(sicuro, 29, 10) == "media"
    assert affidabilita_semaforo(sicuro, 30, 10) == "alta"
    assert affidabilita_semaforo(sicuro, 14, 5) == "media" and affidabilita_semaforo(sicuro, 15, 5) == "alta"   # 3 x cicli_min
    assert affidabilita_tratto(5, 1, 30) == "bassa" and affidabilita_tratto(9, 1, 30) == "bassa"
    assert affidabilita_tratto(10, 1, 30) == "media" and affidabilita_tratto(29, 1, 30) == "media"
    assert affidabilita_tratto(30, 1, 30) == "alta"
    assert affidabilita_tratto(100, 31, 30) == "bassa"
