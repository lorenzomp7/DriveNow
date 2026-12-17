"""Voce 85: archivio dei viaggi (drivenow/trip_store.py): grezzi 30 giorni, ricavati per sempre. Ore finte, nessuna rete."""
import datetime
import gzip
import json
import math
import sqlite3
import zoneinfo
from functools import lru_cache
from pathlib import Path

import pytest

from drivenow.matching import Proiezione
from drivenow.network import load_sumo_net
from drivenow.probe import ProbeLearner
from drivenow.signal_store import SignalStore
from drivenow.trip_store import (CODA_MAX, ArchivioViaggi, Elaboratore, LimiteMinuto, LottoTroppoGrande, ProbeBloccato,
                                 decomprimi, valida_lotto)

ROOT = Path(__file__).resolve().parent.parent
BERLINO = zoneinfo.ZoneInfo("Europe/Berlin")
GIORNO = 86400.0
V1, V2, V3 = "a" * 32, "b" * 32, "c" * 32


def locale(anno, mese, giorno, ora=0, minuto=0, secondo=0):
    return datetime.datetime(anno, mese, giorno, ora, minuto, secondo, tzinfo=BERLINO).timestamp()


MARTEDI_7_30 = locale(2026, 3, 3, 7, 30)


@lru_cache(maxsize=None)
def _rete():
    net = load_sumo_net(str(ROOT / "data" / "hamburg" / "willy-brandt" / "corridor.net.xml"))
    return net, Proiezione(net.geo)


def _strada():
    """(strada con semaforo alla fine, la strada che segue)."""
    net, _ = _rete()
    a = next(e for e in net.edges.values() if net.nodes[e.to_node].kind == "signal" and e.length > 120
             and e.next_edges and net.edges[e.next_edges[0]].length > 60)
    return a, net.edges[a.next_edges[0]]


def punto(edge, pos, v, t, prec=5.0):
    net, proj = _rete()
    x, y, h = net.point_at(edge, pos)
    lon, lat = proj.lonlat(x, y)
    return (t, lat, lon, v, math.degrees(-h + math.pi / 2) % 360, prec)


def lungo_a(velocita, t0, da=20.0, a=180.0):
    """Un viaggio che percorre la strada A a velocita' costante, un punto al secondo."""
    A, _ = _strada()
    n = int((a - da) / velocita)
    return [punto(A.id, da + velocita * i, velocita, t0 + i) for i in range(n + 1)]


def con_fermata(t0):
    """Arriva alla linea del semaforo, sta fermo 20 s a 3 m dalla linea, riparte e attraversa."""
    A, B = _strada()
    p, t = [], t0
    pos = 40.0
    while pos < A.length - 3:                       # avvicinamento a 8 m/s
        p.append(punto(A.id, pos, 8.0, t))
        pos, t = pos + 8.0, t + 1
    for _ in range(20):                             # fermo al rosso
        p.append(punto(A.id, A.length - 3.0, 0.0, t))
        t += 1
    for pos, v in ((A.length - 2.0, 3.0), (A.length - 0.0, 5.0)):   # riparte
        p.append(punto(A.id, pos - 0.01, v, t))
        t += 1
    for i in range(1, 8):                           # oltre la linea, sulla strada dopo
        p.append(punto(B.id, 4.0 * i * 1.5, 6.0, t))
        t += 1
    return p


@pytest.fixture
def mondo(tmp_path):
    net, _ = _rete()
    ora = [MARTEDI_7_30 + 3600.0]
    sem = SignalStore.apri(tmp_path, environ={"DRIVENOW_TZ": "Europe/Berlin"})
    arch = ArchivioViaggi.apri(tmp_path, sem.tz, now=lambda: ora[0])
    assert sem is not None and arch is not None
    probe = ProbeBloccato(ProbeLearner())
    el = Elaboratore(arch, net, sem, probe)
    yield arch, el, sem, probe, ora, tmp_path
    arch.chiudi()
    sem.chiudi()


def manda(arch, el, viaggio, punti):
    assert arch.accetta(viaggio, punti, punti[0][0]) == "ok"
    return el.elabora_pendenti()


def test_punti_di_31_giorni_cancellati_e_dati_ricavati_intatti(mondo):
    arch, el, sem, probe, ora, cartella = mondo
    t0 = ora[0]
    ora[0] = t0 - 31 * GIORNO
    assert arch.accetta(V1, [(t0 - 31 * GIORNO + i, 53.0, 10.0, 5.0, 90.0, 5.0) for i in range(3)], 1.0) == "ok"
    ora[0] = t0 - 29 * GIORNO
    assert arch.accetta(V2, [(t0 - 29 * GIORNO + i, 53.0, 10.0, 5.0, 90.0, 5.0) for i in range(4)], 2.0) == "ok"
    ora[0] = t0
    arch.chiudi_lotto(1, 1, [("strada-x", "6-9", "feriale", 100.0, 10.0, 5)])
    arch.chiudi_lotto(2, 1, [("strada-x", "6-9", "feriale", 100.0, 8.0, 5)])
    prima = arch.conn.execute("SELECT * FROM traffico").fetchall()
    assert arch.pulisci() == 1
    assert [r[0] for r in arch.conn.execute("SELECT viaggio FROM lotti")] == [V2]
    assert arch.conn.execute("SELECT count(*) FROM punti").fetchone()[0] == 4          # i punti sono andati via in cascata
    assert arch.conn.execute("SELECT * FROM traffico").fetchall() == prima
    assert arch.stato()["punti_in_archivio"] == 4
    # la copia ha solo i dati ricavati, mai i punti o i lotti, e si fa una volta al giorno
    copia = arch.backup_se_serve()
    assert copia and Path(copia).name == "viaggi-ricavati-20260303.db"
    c = sqlite3.connect(copia)
    assert [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")] == ["traffico"]
    assert c.execute("SELECT * FROM traffico").fetchall() == prima
    c.close()
    assert arch.backup_se_serve() is None
    for g in range(1, 10):                                                              # solo le ultime 7
        ora[0] = t0 + g * GIORNO
        arch.backup_se_serve()
    assert len(list((cartella / "backup").glob("viaggi-ricavati-*.db"))) == 7


def test_viaggio_con_fermata_al_rosso_e_ripartenza_da_un_osservazione(mondo):
    arch, el, sem, probe, ora, _ = mondo
    A, _ = _strada()
    nodo = A.to_node
    t0 = MARTEDI_7_30
    # il ciclo di quell'accesso e' gia' in archivio (60 s): senza ciclo gli eventi restano al solo ProbeLearner
    sem.registra_semaforo(nodo, 53.55, 10.0, "prova")
    for s in range(60):
        sem.aggiungi(nodo, A.id, "", t0 - 3600 + s, 60, "auto", verdi=1)
    assert manda(arch, el, V1, con_fermata(t0)) == 1
    assert arch.conn.execute("SELECT elaborato FROM lotti").fetchone() == (1,)
    assert probe._probe.onsets[A.id], "la ripartenza arriva al ProbeLearner"
    assert probe._probe.red[A.id]
    righe = [r for k, d in sem._righe.items() if k[0] == nodo and k[1] == A.id for r in d.values()]
    assert sum(r[2] for r in righe) >= 1            # partenze
    assert sum(r[1] for r in righe) >= 10           # rossi: i secondi da fermo
    # senza ciclo noto: nessuna osservazione, il ProbeLearner si'
    arch2 = ArchivioViaggi.apri(_cartella_altra(mondo), sem.tz, now=lambda: ora[0])
    sem2 = SignalStore.apri(_cartella_altra(mondo) / "s", environ={"DRIVENOW_TZ": "Europe/Berlin"})
    p2 = ProbeBloccato(ProbeLearner())
    el2 = Elaboratore(arch2, el.net, sem2, p2)
    assert manda(arch2, el2, V1, con_fermata(t0)) == 1
    assert p2._probe.onsets[A.id] and sem2._righe == {}
    arch2.chiudi()
    sem2.chiudi()


def _cartella_altra(mondo):
    d = mondo[5] / "altra"
    d.mkdir(exist_ok=True)
    return d


def test_traffico_per_tratto_fascia_e_tipo_di_giorno_da_tracce_note(mondo):
    arch, el, *_ = mondo
    A, _ = _strada()
    manda(arch, el, V1, lungo_a(10.0, MARTEDI_7_30))
    manda(arch, el, V2, lungo_a(14.0, MARTEDI_7_30 + 900))
    manda(arch, el, V3, lungo_a(10.0, locale(2026, 3, 3, 10, 0)))
    v = arch.velocita_media(A.id, "6-9", "feriale")
    # lunghezza / tempo di percorrenza: ~160 m in 16 s e ~160 m in 11,4 s -> 320 / 27,4 = 11,7 m/s (non la media dei due 12)
    assert v is not None and abs(v - 11.67) < 0.5
    assert abs(arch.velocita_media(A.id, "9-16", "feriale") - 10.0) < 0.6
    manda(arch, el, "d" * 32, lungo_a(10.0, locale(2026, 3, 7, 8, 0)))                 # sabato
    assert abs(arch.velocita_media(A.id, "6-9", "sabato") - 10.0) < 0.6
    assert arch.velocita_media(A.id, "19-22", "feriale") is None
    assert arch.conn.execute("SELECT n FROM traffico WHERE fascia='6-9' AND tipo_giorno='feriale'").fetchone() == (2,)


def test_lotti_di_prova_non_toccano_traffico_ne_osservazioni(mondo):
    arch, el, sem, probe, *_ = mondo
    A, _ = _strada()
    sem.registra_semaforo(A.to_node, 53.55, 10.0, "prova")
    for s in range(60):
        sem.aggiungi(A.to_node, A.id, "", MARTEDI_7_30 - 3600 + s, 60, "auto", verdi=1)
    prima = {k: {s: list(r) for s, r in d.items()} for k, d in sem._righe.items()}
    assert manda(arch, el, "T-" + "e" * 32, con_fermata(MARTEDI_7_30)) == 1
    assert arch.conn.execute("SELECT prova, elaborato FROM lotti").fetchone() == (1, 1)
    assert arch.conn.execute("SELECT count(*) FROM traffico").fetchone() == (0,)
    assert {k: {s: list(r) for s, r in d.items()} for k, d in sem._righe.items()} == prima
    assert not probe._probe.onsets


def test_riavvio_con_un_lotto_da_elaborare(tmp_path):
    net, _ = _rete()
    sem = SignalStore.apri(tmp_path, environ={"DRIVENOW_TZ": "Europe/Berlin"})
    a1 = ArchivioViaggi.apri(tmp_path, sem.tz, now=lambda: MARTEDI_7_30 + 3600)
    assert a1.accetta(V1, lungo_a(10.0, MARTEDI_7_30), 1.0) == "ok"
    a1.chiudi()                                      # il server si ferma prima di elaborarlo
    a2 = ArchivioViaggi.apri(tmp_path, sem.tz, now=lambda: MARTEDI_7_30 + 3600)
    assert a2.conn.execute("SELECT elaborato FROM lotti").fetchone() == (0,)
    el = Elaboratore(a2, net, sem, ProbeBloccato(ProbeLearner()))
    assert el.elabora_pendenti() == 1
    assert a2.conn.execute("SELECT elaborato FROM lotti").fetchone() == (1,)
    assert a2.conn.execute("SELECT count(*) FROM traffico").fetchone()[0] >= 1
    a2.chiudi()
    sem.chiudi()


def test_duplicato_coda_piena_e_un_solo_processo(mondo):
    arch, *_ = mondo
    p = [(MARTEDI_7_30 + i, 53.0, 10.0, 5.0, 90.0, 5.0) for i in range(3)]
    assert arch.accetta(V1, p, 5.0) == "ok"
    assert arch.accetta(V1, p, 5.0) == "duplicato"
    assert arch.conn.execute("SELECT count(*) FROM lotti").fetchone() == (1,)
    for i in range(CODA_MAX - 1):
        assert arch.accetta(f"{i:032x}", p, 5.0) == "ok"
    assert arch.accetta("f" * 32, p, 5.0) == "piena"
    assert arch.conn.execute("SELECT count(*) FROM lotti").fetchone() == (CODA_MAX,)       # niente salvato
    assert ArchivioViaggi.apri(mondo[5], mondo[2].tz) is None                               # un solo processo: lucchetto
    assert arch.stato() == {"lotti_ricevuti": CODA_MAX, "lotti_in_coda": CODA_MAX,
                            "punti_in_archivio": 3 * CODA_MAX, "spazio_mb": arch.stato()["spazio_mb"]}


def test_un_errore_scarta_il_lotto_e_il_thread_continua(mondo):
    arch, el, *_ = mondo
    el.abbinatore = None                             # qualunque guasto dentro l'elaborazione
    assert manda(arch, el, V1, lungo_a(10.0, MARTEDI_7_30)) == 1
    assert arch.conn.execute("SELECT elaborato FROM lotti").fetchone() == (2,)


def test_validazione_del_lotto_e_ora_invio():
    ora = 1_800_000_000.0
    pt = lambda t: [t, 53.0, 10.0, 5.0, 90.0, 5.0]
    ok = {"v": 1, "id": V1, "punti": [pt(ora - 10), pt(ora - 9)]}
    assert valida_lotto(ok, ora)[0] == V1
    assert valida_lotto({**ok, "id": "T-" + V1}, ora)
    cattivi = [{**ok, "v": 2}, {**ok, "id": "xyz"}, {**ok, "id": V1.upper()}, {**ok, "punti": []},
               {**ok, "punti": [pt(ora), pt(ora)]}, {**ok, "punti": [pt(ora), pt(ora - 1)]},
               {**ok, "punti": [pt(ora - 31 * GIORNO)]}, {**ok, "punti": [pt(ora + 301)]},
               {**ok, "punti": [[ora, 91.0, 10.0, 5.0, 90.0, 5.0]]}, {**ok, "punti": [[ora, 53.0, 10.0, 5.0, 90.0, 0]]},
               {**ok, "punti": [[ora, 53.0, 10.0, -1.0, 90.0, 5.0]]}, {**ok, "punti": [[ora, 53.0, 10.0, 5.0, 361, 5.0]]},
               {**ok, "punti": [[ora, float("nan"), 10.0, 5.0, 90.0, 5.0]]}, {**ok, "punti": [[ora, 53.0, 10.0]]},
               {**ok, "punti": [pt(ora)] * 3601}, {**ok, "ora_invio": "x"}, [], None]
    for c in cattivi:
        assert valida_lotto(c, ora) is None, c
    assert valida_lotto({**ok, "punti": [pt(ora) for _ in range(1)], "punti_x": 1}, ora)
    assert valida_lotto({"v": 1, "id": V1, "punti": [[ora, 53.0, 10.0, None, None, 5.0]]}, ora)       # v e dir assenti
    # telefono avanti di 2 ore: con ora_invio i tempi tornano all'orologio del server
    avanti = {"v": 1, "id": V1, "punti": [pt(ora + 7200 - 20)], "ora_invio": ora + 7200}
    assert valida_lotto(avanti, ora)[1][0][0] == ora - 20 and valida_lotto(avanti, ora)[2] == ora + 7200 - 20
    assert valida_lotto({**avanti, "ora_invio": None}, ora) is None            # senza correzione e' nel futuro


def test_decompressione_con_tetto():
    dati = json.dumps({"x": "a" * 1000}).encode()
    assert decomprimi(gzip.compress(dati)) == dati
    with pytest.raises(LottoTroppoGrande):
        decomprimi(gzip.compress(b"0" * 100_000), massimo=50_000)
    for rotto in (b"non e' gzip", gzip.compress(dati)[:-8], gzip.compress(dati) + b"x"):
        with pytest.raises(ValueError):
            decomprimi(rotto)


def test_limite_al_minuto_per_token():
    t = [1000.0]
    lim = LimiteMinuto(6, now=lambda: t[0], chiavi_max=3)
    assert [lim.consenti("utente-1") for _ in range(6)] == [None] * 6
    assert lim.consenti("utente-1") >= 1
    assert lim.consenti("utente-2") is None                      # un altro token passa
    assert "utente-1" not in repr(vars(lim))                     # mai l'utente in chiaro
    t[0] += 61
    assert lim.consenti("utente-1") is None
    for u in "abc":                                              # tetto alle chiavi tenute
        lim.consenti(u)
    assert lim.consenti("nuovo") == 60


def test_lotto_con_punti_vecchi_si_cancella_dalla_data_dei_punti_non_da_quella_di_arrivo(mondo):
    arch, el, sem, probe, ora, _ = mondo
    t0 = ora[0]
    assert arch.accetta(V1, [(t0 - 29 * GIORNO + i, 53.0, 10.0, 5.0, 90.0, 5.0) for i in range(3)], 1.0) == "ok"
    arch.chiudi_lotto(1, 1, [("strada-x", "6-9", "feriale", 100.0, 10.0, 5)])
    prima = arch.conn.execute("SELECT * FROM traffico").fetchall()
    ora[0] = t0 + GIORNO - 10                       # i punti hanno 29 giorni e 1 giorno meno 10 s: ancora dentro i 30
    assert arch.pulisci() == 0
    ora[0] = t0 + GIORNO + 10                       # i punti hanno 30 giorni e 10 s: via un giorno dopo, non 30
    assert arch.pulisci() == 1
    assert arch.conn.execute("SELECT count(*) FROM punti").fetchone()[0] == 0
    assert arch.conn.execute("SELECT * FROM traffico").fetchall() == prima


def test_attraversamento_interpolato_tra_i_due_punti(mondo):
    arch, el, sem, probe, ora, _ = mondo
    A, B = _strada()
    t0 = MARTEDI_7_30
    # 10 m prima della linea, poi 20 m sulla strada dopo, 3 s piu' tardi: la linea (a 10 m su 30) e' passata a t0 + 1 s
    eventi = el._eventi([(t0, A.id, A.length - 10.0, 10.0), (t0 + 3.0, B.id, 20.0, 10.0)], "v")
    verdi = [e for e in eventi if e[0] == "verde"]
    assert len(verdi) == 1 and verdi[0][1] == A.id and verdi[0][2] == pytest.approx(t0 + 1.0, rel=0, abs=1e-6)
