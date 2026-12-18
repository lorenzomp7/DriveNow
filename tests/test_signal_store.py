"""Voce 77: archivio permanente dei tempi dei semafori (drivenow/signal_store.py), ore finte, nessuna rete."""
import datetime
import os
import sqlite3
import zoneinfo
from pathlib import Path

import pytest

from drivenow.guida import Guida
from drivenow.network import demo_city, load_sumo_net
from drivenow.probe import ProbeLearner
from drivenow.signal_store import SignalStore, codice_cella, pasqua

ROOT = Path(__file__).resolve().parent.parent
BERLINO = zoneinfo.ZoneInfo("Europe/Berlin")
SEM, ACC = "S1", "strada-1"


def locale(anno, mese, giorno, ora=0, minuto=0, secondo=0):
    return datetime.datetime(anno, mese, giorno, ora, minuto, secondo, tzinfo=BERLINO).timestamp()


MARTEDI = locale(2026, 3, 3, 7)        # martedi' 3 marzo 2026, 07:00 a Berlino (fascia 6-9, feriale)


def apri(cartella, **env):
    return SignalStore.apri(cartella, environ={"DRIVENOW_TZ": "Europe/Berlin", **env})


def nuovo(cartella, **env):
    s = apri(cartella, **env)
    assert s is not None
    assert s.registra_semaforo(SEM, 53.55, 10.01, "prova")
    return s


def ciclo_di_60(store, cicli, inizio=MARTEDI, probe=None, verso=""):
    """Verde 0-29 s di un ciclo di 60 s allineato alla mezzanotte: auto ferme al rosso (30-59), ripartenza
    all'inizio del verde, attraversamenti nel verde."""
    for n in range(cicli):
        t0 = inizio + 60 * n
        for s in range(0, 30):
            if probe is not None:
                probe.attraversamento(ACC, t0 + s)
            store.aggiungi(SEM, ACC, verso, t0 + s, 60, "auto", verdi=1, partenze=1 if s == 0 else 0)
        for s in range(30, 60):
            store.aggiungi(SEM, ACC, verso, t0 + s, 60, "auto", rossi=1)


def test_ciclo_fisso_60_s_previsione_entro_2_s(tmp_path):
    store = nuovo(tmp_path)
    N = store.cicli_min + 5
    probe = ProbeLearner()
    for n in range(N):
        t0 = MARTEDI + 60 * n
        for s in range(30, 60):                                  # ferma alla linea al rosso: poi riparte
            probe.report(t0 + s, "v", ACC, 2.0, 0.0, False)
        probe.report(t0 + 60 + 1, "v", ACC, 2.0, 5.0, False)     # riparte all'inizio del verde (+1 s di reazione)
    ciclo_di_60(store, N, probe=probe)
    ciclo = probe.timing(ACC, MARTEDI + 60 * N)
    assert ciclo is not None and ciclo.cycle == 60.0              # il ciclo viene dalle auto, non e' scritto a mano
    t = MARTEDI + 60 * N + 35                                     # in pieno rosso: il verde vero e' 25-55 s dopo
    risposta = store.finestre(ACC, "", t, 120)
    assert risposta is not None
    finestre, etichetta, certa, qualita, sicure, previsione = risposta
    assert etichetta == "archivio:" + ACC and certa is True and qualita is None and previsione is True
    inizio, fine = finestre[0]
    assert abs(inizio - 25) <= 2 and abs(fine - 55) <= 2
    # con un ciclo in meno del minimo: non conosciuto
    poco = nuovo(tmp_path / "poco")
    ciclo_di_60(poco, poco.cicli_min - 1)
    assert poco.finestre(ACC, "", MARTEDI + 60 * poco.cicli_min + 35, 120) is None


def test_riavvio_previsione_ancora_presente(tmp_path):
    store = nuovo(tmp_path)
    N = store.cicli_min + 2
    ciclo_di_60(store, N)
    t = MARTEDI + 60 * N + 35
    prima = store.finestre(ACC, "", t, 120)
    assert prima is not None
    store.chiudi()
    dopo = apri(tmp_path)
    assert dopo is not None and dopo.finestre(ACC, "", t, 120) == prima
    dopo.chiudi()


def test_dati_piu_vecchi_eta_massima_non_conosciuto(tmp_path):
    store = nuovo(tmp_path)
    N = store.cicli_min + 2
    ciclo_di_60(store, N)
    fine = MARTEDI + 60 * N
    assert store.finestre(ACC, "", fine + 35, 120) is not None
    assert store.eta_max_giorni == 30
    dopo = fine + (store.eta_max_giorni + 1) * 86400
    assert store.finestre(ACC, "", dopo + 35, 120) is None
    # un evento nuovo non riusa i conteggi vecchi: la riga riparte da zero, e un solo ciclo non basta
    store.aggiungi(SEM, ACC, "", dopo, 60, "auto", verdi=1)
    fascia, tipo, _, _ = store.classifica(dopo)
    riga = store._righe[(SEM, ACC, "", fascia, tipo, 60)][int(store.classifica(dopo)[3]) % 60]
    assert riga[0] == 1
    assert store.finestre(ACC, "", dopo + 35, 120) is None


def test_soglie_dall_ambiente_e_valori_non_validi(tmp_path):
    s = apri(tmp_path / "a", DRIVENOW_SEMAFORI_CICLI_MIN="3", DRIVENOW_SEMAFORI_ETA_MAX_GIORNI="7")
    assert (s.cicli_min, s.eta_max_giorni) == (3, 7)
    s.chiudi()
    s = apri(tmp_path / "b", DRIVENOW_SEMAFORI_CICLI_MIN="x", DRIVENOW_SEMAFORI_ETA_MAX_GIORNI="-5")
    assert (s.cicli_min, s.eta_max_giorni) == (10, 30)
    s.chiudi()


def test_fascia_e_tipo_giorno(tmp_path):
    s = apri(tmp_path)
    caso = [((2026, 3, 3, 5, 59, 59), "notte", "feriale"), ((2026, 3, 3, 6, 0, 0), "6-9", "feriale"),
            ((2026, 3, 3, 8, 59, 59), "6-9", "feriale"), ((2026, 3, 3, 9, 0, 0), "9-16", "feriale"),
            ((2026, 3, 3, 15, 59, 59), "9-16", "feriale"), ((2026, 3, 3, 16, 0, 0), "16-19", "feriale"),
            ((2026, 3, 3, 18, 59, 59), "16-19", "feriale"), ((2026, 3, 3, 19, 0, 0), "19-22", "feriale"),
            ((2026, 3, 3, 21, 59, 59), "19-22", "feriale"), ((2026, 3, 3, 22, 0, 0), "notte", "feriale"),
            ((2026, 3, 7, 10, 0, 0), "9-16", "sabato"), ((2026, 3, 8, 10, 0, 0), "9-16", "festivo"),
            ((2026, 7, 1, 7, 30, 0), "6-9", "feriale"), ((2026, 1, 13, 7, 30, 0), "6-9", "feriale"),   # ora legale e solare
            ((2026, 8, 15, 10, 0, 0), "9-16", "festivo"),           # sabato ma festivo
            ((2026, 6, 2, 10, 0, 0), "9-16", "festivo"),
            ((2026, 4, 6, 10, 0, 0), "9-16", "festivo"),            # Pasquetta (lunedi')
            ((2026, 4, 7, 10, 0, 0), "9-16", "feriale")]
    for quando, fascia, tipo in caso:
        f, g, _, _ = s.classifica(locale(*quando))
        assert (f, g) == (fascia, tipo), quando
    assert pasqua(2026) == datetime.date(2026, 4, 5) and pasqua(2027) == datetime.date(2027, 3, 28)
    assert pasqua(2024) == datetime.date(2024, 3, 31)
    s.chiudi()
    extra = apri(tmp_path / "x", DRIVENOW_FESTIVI="03-04, 2026-03-05, sbagliato")
    assert extra.classifica(locale(2026, 3, 4, 10))[1] == "festivo"
    assert extra.classifica(locale(2027, 3, 4, 10))[1] == "festivo"             # MM-DD vale ogni anno
    assert extra.classifica(locale(2026, 3, 5, 10))[1] == "festivo"
    assert extra.classifica(locale(2027, 3, 5, 10))[1] == "feriale"             # AAAA-MM-DD vale un anno solo
    extra.chiudi()


def test_fuso_che_non_si_carica_niente_archivio(tmp_path):
    assert SignalStore.apri(tmp_path, environ={"DRIVENOW_TZ": "Non/Esiste"}) is None


def test_secondo_senza_dati_mai_verde(tmp_path):
    store = nuovo(tmp_path)
    N = store.cicli_min + 2
    for n in range(N):
        t0 = MARTEDI + 60 * n
        for s in list(range(0, 20)) + list(range(30, 60)):        # i secondi 20-29 non hanno mai un dato
            store.aggiungi(SEM, ACC, "", t0 + s, 60, "auto", verdi=1 if s < 20 else 0, rossi=0 if s < 20 else 1)
    finestre = store.finestre(ACC, "", MARTEDI + 60 * N + 35, 120)[0]
    verdi = {k for a, b in finestre for k in range(int(a), int(b))}
    assert all(not 45 <= k < 55 for k in verdi) and 25 in verdi   # secondo 20-29 del ciclo = 45-54 da qui: mai verde


def test_rossi_nel_verde_abbassano_a_bassa_o_niente(tmp_path):
    def con(verdi, rossi, cartella):
        store = nuovo(cartella)
        for n in range(store.cicli_min + 2):
            t0 = MARTEDI + 60 * n
            for s in range(0, 30):
                store.aggiungi(SEM, ACC, "", t0 + s, 60, "auto", verdi=verdi if n < 1 else 0, rossi=rossi if n < 1 else 0)
            for s in range(30, 60):
                store.aggiungi(SEM, ACC, "", t0 + s, 60, "auto", rossi=1)
        return store.finestre(ACC, "", MARTEDI + 60 * 12 + 35, 120)
    bassa = con(7, 3, tmp_path / "a")                             # p = 0,7: «probabile», nessuna parte sicura
    assert bassa is not None and bassa[0] and bassa[4] == []
    niente = con(5, 5, tmp_path / "b")                            # p = 0,5: dentro la fascia 0,3-0,7: mai verde
    assert niente is not None and niente[0] == []


def test_cambio_di_ciclo_azzera_la_chiave(tmp_path):
    store = nuovo(tmp_path)
    ciclo_di_60(store, 5)
    fascia, tipo, _, _ = store.classifica(MARTEDI)
    assert (SEM, ACC, "", fascia, tipo, 60) in store._righe
    store.aggiungi(SEM, ACC, "", MARTEDI + 400, 61, "auto", verdi=1)       # 61 contro 60: stesso ciclo
    assert store._ultime[(SEM, ACC, "", fascia, tipo)]["ciclo"] == 60
    store.aggiungi(SEM, ACC, "", MARTEDI + 500, 70, "auto", verdi=1)       # 70: ciclo nuovo
    assert not [k for k in store._righe if k[5] == 60 and k[:5] == (SEM, ACC, "", fascia, tipo)]
    u = store._ultime[(SEM, ACC, "", fascia, tipo)]
    assert u["ciclo"] == 70 and u["cicli"] == 1
    store.scrivi()
    conn = sqlite3.connect(tmp_path / "semafori.db")
    assert conn.execute("SELECT count(*) FROM osservazioni WHERE ciclo=60").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM osservazioni WHERE ciclo=70").fetchone()[0] == 1
    conn.close()
    assert store.aggiungi(SEM, ACC, "", MARTEDI, 29, "auto") is False and store.aggiungi(SEM, ACC, "", MARTEDI, 151, "auto") is False


def test_un_solo_proprietario(tmp_path):
    primo = apri(tmp_path)
    assert primo is not None
    assert apri(tmp_path) is None                                  # lucchetto occupato
    primo.chiudi()
    secondo = apri(tmp_path)
    assert secondo is not None                                     # liberato alla chiusura
    secondo.chiudi()
    (tmp_path / "file").write_text("x")
    assert apri(tmp_path / "file" / "dati") is None                # cartella non creabile: server senza archivio
    # senza archivio ogni semaforo e' sconosciuto: la Guida non promette mai un verde
    net = demo_city()
    g = Guida(net, None, 50, now=lambda: MARTEDI)
    e = next(e for e in net.edges.values() if net.nodes[e.to_node].kind == "signal")
    code, r = g.rispondi({"p": "a", "edge": e.id, "pos": e.length - 100.0, "v": 10.0})
    assert code == 200 and r["affidabilita"] == "nessuna"


def test_schema_e_wal(tmp_path):
    store = nuovo(tmp_path)
    ciclo_di_60(store, 2)
    store.scrivi()
    conn = sqlite3.connect(tmp_path / "semafori.db")
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    nomi = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"meta", "semafori", "osservazioni", "ultima_osservazione"} <= nomi
    assert conn.execute("SELECT cella, rete FROM semafori").fetchall() == [(codice_cella(53.55, 10.01), "prova")]
    assert conn.execute("SELECT count(*) FROM osservazioni").fetchone()[0] == 60
    assert conn.execute("SELECT cicli FROM ultima_osservazione").fetchone()[0] == 2
    conn.close()
    assert codice_cella(53.55, 10.01) == codice_cella(53.5501, 10.0101) != codice_cella(53.60, 10.01)


def test_backup_giornaliero(tmp_path):
    ora = [MARTEDI]
    store = SignalStore.apri(tmp_path, now=lambda: ora[0], environ={"DRIVENOW_TZ": "Europe/Berlin"})
    store.registra_semaforo(SEM, 53.55, 10.01, "prova")
    ciclo_di_60(store, 2)
    primo = store.backup_se_serve()
    assert primo is not None and Path(primo).name == "semafori-20260303.db"
    assert store.backup_se_serve() is None                         # un backup al giorno
    copia = sqlite3.connect(primo)
    assert copia.execute("SELECT count(*) FROM osservazioni").fetchone()[0] == 60
    assert copia.execute("SELECT count(*) FROM semafori").fetchone()[0] == 1
    copia.close()
    for giorno in range(1, 10):
        ora[0] = MARTEDI + giorno * 86400
        assert store.backup_se_serve() is not None
    file = sorted(p.name for p in (tmp_path / "backup").iterdir())
    assert len(file) == 7 and file[-1] == "semafori-20260312.db" and not any(n.endswith(".tmp") for n in file)
    store.chiudi()


# -- Amburgo dal vivo ----------------------------------------------------------------------------------------

def test_amburgo_scrittore(tmp_path):
    from drivenow.hamburg.archivio import ScrittoreAmburgo
    store = nuovo(tmp_path)
    scrittore = ScrittoreAmburgo(store, {1: (SEM, ACC, "uscita")}, {1: 2})
    t0 = MARTEDI                                                   # 07:00:00: multiplo di 70 s dalla mezzanotte
    cicli = store.cicli_min + 5
    for n in range(cicli):
        for s in range(70):
            t = t0 + 70 * n + s
            scrittore.osserva(2, t, float(s))                      # secondo del ciclo (0-69): da qui il ciclo di 70 s
            if s == 0:
                scrittore.osserva(1, t, 3.0)                       # verde 0-34
            if s == 35:
                scrittore.osserva(1, t, 1.0)                       # rosso 35-69
    # un giallo lampeggiante (5) e uno sconosciuto (9) non contano
    scrittore.osserva(1, t0 + 70 * cicli, 5.0)
    scrittore.osserva(1, t0 + 70 * cicli + 20, 9.0)
    scrittore.osserva(1, t0 + 70 * cicli + 40, 3.0)
    fascia, tipo, _, _ = store.classifica(t0)
    righe = store._righe[(SEM, ACC, "uscita", fascia, tipo, 70)]
    assert righe[10][0] > 0 and righe[10][1] == 0                  # verde al secondo 10
    assert righe[50][1] > 0 and righe[50][0] == 0                  # rosso al secondo 50
    assert store._ultime[(SEM, ACC, "uscita", fascia, tipo)]["fonte"] == "amburgo"
    finestre = store.finestre(ACC, "uscita", t0 + 70 * cicli + 40, 120)[0]       # al secondo 40: rosso
    assert abs(finestre[0][0] - 30) <= 2 and abs(finestre[0][1] - 65) <= 2
    # la risposta con un verso che non c'e' cade sulla chiave senza verso, che qui non esiste: non conosciuto
    assert store.finestre(ACC, "altro", t0 + 70 * cicli + 40, 120) is None
    # flusso fermo da oltre 120 s: niente campioni per il buco
    prima = {s: list(v) for s, v in righe.items()}
    scrittore.osserva(1, t0 + 70 * cicli + 1000, 1.0)
    assert {s: list(v) for s, v in righe.items()} == prima


# -- la coda di /api/guida ------------------------------------------------------------------------------------

def _rete():
    net = load_sumo_net(str(ROOT / "data" / "hamburg" / "willy-brandt" / "corridor.net.xml"))
    e = next(e for e in net.edges.values() if net.nodes[e.to_node].kind == "signal" and e.length > 60)
    return net, e


def test_coda_guida_consumata(tmp_path):
    from drivenow.signal_store import consuma_coda
    net, e = _rete()
    nodo = e.to_node
    altra = next(x for x in net.edges.values() if x.to_node != nodo)
    t = [MARTEDI + 100.0]
    g = Guida(net, None, 50, now=lambda: t[0])
    corpo = {"p": "pseudonimo-segreto-1", "edge": e.id, "pos": e.length - 50.0, "v": 8.0}
    passaggi = [{"nodo": nodo, "accesso": e.id, "t": t[0] - 20}, {"nodo": nodo, "accesso": e.id, "t": t[0] - 20},
                {"nodo": nodo, "t": t[0] - 20},                                      # senza accesso: scartato
                {"nodo": nodo, "accesso": altra.id, "t": t[0] - 20},                 # strada che non porta al nodo
                {"nodo": nodo, "accesso": "nessuna", "t": t[0] - 20}]
    assert g.rispondi({**corpo, "passaggi": passaggi})[0] == 200
    assert [(a["semaforo"], a["accesso"], a["secondo"], a["conteggio"]) for a in g.coda] == \
        [(nodo, e.id, int(t[0] - 20), 2)]
    store = apri(tmp_path)
    probe = ProbeLearner()
    # senza un ciclo noto per quell'accesso il passaggio resta solo al ProbeLearner (nessuna riga in archivio)
    assert consuma_coda(g, probe) == 1
    assert len(g.coda) == 0 and probe.green[e.id] == [t[0] - 20]
    assert not store._righe
    # anche con un ciclo noto (da Amburgo) i passaggi della guida vanno solo al ProbeLearner, mai all'archivio
    assert store.registra_semaforo(nodo, 53.5, 10.0, "w")
    store.aggiungi(nodo, e.id, "uscita", t[0] - 3000, 60, "amburgo", rossi=1)
    t[0] += 2
    assert g.rispondi({**corpo, "p": "pseudonimo-segreto-2", "passaggi": [{"nodo": nodo, "accesso": e.id, "t": t[0] - 20}]})[0] == 200
    assert consuma_coda(g, probe) == 1
    fascia, tipo, _, sod = store.classifica(t[0] - 20)
    assert (nodo, e.id, "", fascia, tipo, 60) not in store._righe
    assert probe.green[e.id] == [t[0] - 22, t[0] - 20] or sorted(probe.green[e.id]) == [t[0] - 22, t[0] - 20]
    store.scrivi()
    # nessun pseudonimo nell'archivio (file .db e -wal), ne' prima ne' dopo la chiusura
    for _ in range(2):
        for f in tmp_path.rglob("semafori.db*"):
            assert b"segreto" not in f.read_bytes(), f.name
        store.chiudi()


def test_guida_con_archivio(tmp_path):
    net, e = _rete()
    nodo = e.to_node
    t = MARTEDI + 60 * 15 + 35
    store = apri(tmp_path)
    store.registra_semaforo(nodo, 53.55, 10.0, "w")
    for n in range(store.cicli_min + 5):
        t0 = MARTEDI + 60 * n
        for s in range(60):
            store.aggiungi(nodo, e.id, "", t0 + s, 60, "auto", verdi=1 if s < 30 else 0, rossi=0 if s < 30 else 1)
    corpo = {"p": "a", "edge": e.id, "pos": e.length - 60.0, "v": 10.0}
    g = Guida(net, store.tempi, 50, now=lambda: t)
    code, r = g.rispondi(corpo)
    assert code == 200 and r["affidabilita"] in ("certa", "bassa") and r["consiglio"]["kind"] != "unknown"
    assert r["semaforo"]["accesso"] == e.id
    # senza dati: come oggi
    vuoto = Guida(net, apri(tmp_path / "vuoto").tempi, 50, now=lambda: t)
    code, r = vuoto.rispondi(corpo)
    assert code == 200 and r["affidabilita"] == "nessuna" and r["consiglio"]["target"] is None
    store.chiudi()


def test_il_thread_archivio_scrive_e_chiude(tmp_path):
    store = nuovo(tmp_path)
    chiamate = []
    store.avvia_thread(prima=lambda: chiamate.append(1), ogni=0.05)
    store.aggiungi(SEM, ACC, "", MARTEDI, 60, "auto", verdi=1)
    import time
    for _ in range(100):
        if chiamate and not store._sporche_righe:
            break
        time.sleep(0.05)
    assert chiamate and not store._sporche_righe
    store.chiudi()
    conn = sqlite3.connect(tmp_path / "semafori.db")
    assert conn.execute("SELECT count(*) FROM osservazioni").fetchone()[0] == 1
    conn.close()


def _main_con_server_finto(monkeypatch, env):
    import drivenow.server as server_mod
    visti = {}

    class FakeServer:
        def __init__(self, addr, handler):
            visti["handler"] = handler

        def serve_forever(self):
            pass

    monkeypatch.setattr(server_mod, "ThreadingHTTPServer", FakeServer)
    monkeypatch.setattr(server_mod.Runner, "start", lambda self: None)
    monkeypatch.delenv("DRIVENOW_DATA_DIR", raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    server_mod.main([])
    return visti


def test_main_apre_l_archivio_da_data_dir_e_lo_chiude(tmp_path, monkeypatch):
    _main_con_server_finto(monkeypatch, {"DRIVENOW_DATA_DIR": str(tmp_path / "dati")})
    assert (tmp_path / "dati" / "semafori.db").is_file()
    riaperto = SignalStore.apri(tmp_path / "dati")           # il lucchetto e' stato rilasciato alla chiusura
    assert riaperto is not None
    riaperto.chiudi()


def test_main_senza_data_dir_o_con_cartella_inutilizzabile_parte_senza_archivio(tmp_path, monkeypatch):
    _main_con_server_finto(monkeypatch, {})
    assert not list(tmp_path.iterdir())
    (tmp_path / "file").write_text("x")
    visti = _main_con_server_finto(monkeypatch, {"DRIVENOW_DATA_DIR": str(tmp_path / "file" / "dati")})
    assert "handler" in visti                                  # il server e' partito lo stesso


def test_mappa_scenario_e_thread_live_con_feed_finto():
    import json
    import threading
    from drivenow.hamburg.archivio import avvia_live, mappa_scenario
    net, _ = _rete()
    mappa, cicli, topics = mappa_scenario(net, str(ROOT / "data" / "hamburg" / "willy-brandt"))
    assert mappa and all(acc in net.edges and sem == net.edges[acc].to_node for sem, acc, _ in mappa.values())
    assert set(cicli) <= set(mappa) and len(topics) == len(set(mappa) | set(cicli.values()))
    assert all(t.startswith("v1.1/Datastreams(") and t.endswith(")/Observations") for t in topics)
    visti, fermo, aperture = [], threading.Event(), []

    class Finto:
        def __init__(self, topics):
            aperture.append(topics)

        def connect(self):
            if len(aperture) == 1:
                raise ConnectionError("rete assente")           # la prima volta cade: si riprova

        def observations(self, secondi):
            payload = json.dumps({"phenomenonTime": "2026-03-03T06:00:00Z", "result": 3}).encode()
            yield "v1.1/Datastreams(77)/Observations", payload, 0.0
            yield "v1.1/Datastreams(78)/Observations", b"non e' json", 0.0
            fermo.set()

        def close(self):
            pass

    class Scrittore:
        def osserva(self, ds, t, valore):
            visti.append((ds, t, valore))

    thread = avvia_live(Scrittore(), topics, fermo, feed_factory=Finto, attesa_min=0.01, attesa_max=0.02)
    thread.join(timeout=10)
    assert visti == [(77, datetime.datetime(2026, 3, 3, 6, tzinfo=datetime.timezone.utc).timestamp(), 3.0)]
    assert len(aperture) == 2 and aperture[0] == topics


def test_solo_verdi_non_danno_mai_un_secondo_sicuro(tmp_path):
    """Un attaccante (o dei telefoni onesti) scrive solo verdi: senza rossi p=1.0 sarebbe «certain». Nessuna finestra."""
    store = nuovo(tmp_path)
    for n in range(store.cicli_min + 5):
        t0 = MARTEDI + 60 * n
        for s in range(60):
            store.aggiungi(SEM, ACC, "", t0 + s, 60, "auto", verdi=5)
    assert store.finestre(ACC, "", MARTEDI + 60 * 20) is None
    store.chiudi()


def test_dieci_passaggi_sparsi_non_producono_finestre(tmp_path):
    store = nuovo(tmp_path)
    for n in range(10):
        store.aggiungi(SEM, ACC, "", MARTEDI + 60 * n + 7 * n, 60, "auto", verdi=1)
    assert store.finestre(ACC, "", MARTEDI + 700) is None
    store.chiudi()


def test_un_secondo_con_meno_di_tre_campioni_non_e_sicuro(tmp_path):
    store = nuovo(tmp_path)
    ciclo_di_60(store, store.cicli_min + 2)
    r = store.finestre(ACC, "", MARTEDI + 60 * (store.cicli_min + 2))
    assert r is not None and r[0]
    store.campioni_min = 10 ** 6
    assert store.finestre(ACC, "", MARTEDI + 60 * (store.cicli_min + 2)) is None
    store.chiudi()


def test_campioni_min_default_e_variabile_d_ambiente(tmp_path):
    a = SignalStore.apri(tmp_path / "a", environ={})
    assert a.campioni_min == 3
    a.chiudi()
    b = SignalStore.apri(tmp_path / "b", environ={"DRIVENOW_SEMAFORI_CAMPIONI_MIN": "5"})
    assert b.campioni_min == 5
    b.chiudi()
    c = SignalStore.apri(tmp_path / "c", environ={"DRIVENOW_SEMAFORI_CAMPIONI_MIN": "0"})
    assert c.campioni_min == 3
    c.chiudi()


def test_codice_cella_e_quello_delle_celle():
    from drivenow import cells, signal_store
    assert signal_store.codice_cella is cells.codice_cella


def test_cella_provvisoria_ricalcolata_all_apertura(tmp_path, capfd):
    store = nuovo(tmp_path)
    store.scrivi()
    store.chiudi()
    conn = sqlite3.connect(tmp_path / "semafori.db")
    conn.execute("UPDATE semafori SET cella='2975_333'")
    conn.commit()
    conn.close()
    capfd.readouterr()
    store = apri(tmp_path)
    atteso = codice_cella(53.55, 10.01)
    assert store._semafori[SEM][2] == atteso
    assert "1 celle dei semafori aggiornate" in capfd.readouterr().err
    store.chiudi()
    conn = sqlite3.connect(tmp_path / "semafori.db")
    assert conn.execute("SELECT cella FROM semafori").fetchone()[0] == atteso
    conn.close()
