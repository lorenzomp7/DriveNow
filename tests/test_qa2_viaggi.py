"""QA giro 2 (voci 77 e 85): le correzioni del Coder provate da fuori, con attacchi e dati di una versione precedente."""
import gzip
import sqlite3
import time

import pytest

import jwt_finto as J
import test_signal_store as S
import test_trip_store as T
from drivenow.firebase_token import TokenNonValido, VerificaFirebase
from drivenow.guida import Guida
from drivenow.probe import ProbeLearner
from drivenow.signal_store import consuma_coda
from drivenow.trip_store import ArchivioViaggi
import test_viaggi_http as H
from test_viaggi_http import invia, lotto, lotti_nel_db, mondo  # noqa: F401  (fixture)
from test_trip_store import mondo as mondo_t  # noqa: F401  (fixture)


def test_attacco_passaggi_guida_per_minuti_nessuna_finestra(tmp_path):
    """10 passaggi per richiesta sparsi negli ultimi 600 s, tanti pseudonimi, 20 minuti: l'archivio non deve imparare nulla."""
    net, e = S._rete()
    nodo = e.to_node
    store = S.nuovo(tmp_path)
    store.registra_semaforo(nodo, 53.5, 10.0, "w")
    t = [S.MARTEDI]
    g = Guida(net, store.tempi, 500, now=lambda: t[0])
    probe = ProbeLearner()
    for minuto in range(20):
        for ps in range(30):
            t[0] = S.MARTEDI + minuto * 60 + ps * 2.0
            passaggi = [{"nodo": nodo, "accesso": e.id, "t": t[0] - 60 * k - 3} for k in range(10)]
            code, _ = g.rispondi({"p": f"att-{minuto}-{ps}", "edge": e.id, "pos": e.length - 60.0, "v": 10.0, "passaggi": passaggi})
            assert code == 200
        consuma_coda(g, probe)
        store.scrivi()
    assert not store._righe
    assert store.conn.execute("SELECT count(*) FROM secondi").fetchone()[0] == 0 if _ha_tabella(store, "secondi") else True
    for sec in range(0, 600, 7):
        assert store.finestre(e.id, "", S.MARTEDI + sec) is None
    t[0] = S.MARTEDI + 1300
    code, r = g.rispondi({"p": "vittima", "edge": e.id, "pos": e.length - 60.0, "v": 10.0})
    assert code == 200 and r["affidabilita"] != "certa"
    store.chiudi()


def _ha_tabella(store, nome):
    return store.conn.execute("SELECT 1 FROM sqlite_master WHERE name=?", (nome,)).fetchone() is not None


def test_dati_buoni_di_amburgo_piu_attacco_solo_verdi_non_cambia_il_dato(tmp_path):
    store = S.nuovo(tmp_path)
    S.ciclo_di_60(store, store.cicli_min + 3)
    t = S.MARTEDI + 60 * 20 + 40
    prima = store.finestre(S.ACC, "", t)
    assert prima is not None
    righe = {k: tuple(v) for k, v in store._righe.items()}
    net, e = S._rete()
    g = Guida(net, store.tempi, 100, now=lambda: S.MARTEDI)
    for i in range(50):
        g.rispondi({"p": f"x{i}", "edge": e.id, "pos": 10.0, "v": 5.0,
                    "passaggi": [{"nodo": e.to_node, "accesso": S.ACC, "t": S.MARTEDI - 5 - k} for k in range(10)]})
    consuma_coda(g, ProbeLearner())
    assert {k: tuple(v) for k, v in store._righe.items()} == righe
    assert store.finestre(S.ACC, "", t) == prima
    store.chiudi()


@pytest.mark.parametrize("claim", [{"sign_in_provider": "anonymous"}, {"sign_in_provider": ""}, {}, "anonymous", None, [], 5,
                                   {"sign_in_provider": 3}, {"sign_in_provider": None}])
def test_token_anonimo_o_senza_firebase_401(mondo, claim):
    tok = J.token(time.time(), sub="u-anon", firebase=claim)
    assert invia(mondo, token=tok)[0] == 401
    assert lotti_nel_db(mondo) == 0


@pytest.mark.parametrize("provider", ["google.com", "password", "phone", "apple.com", "custom"])
def test_token_normale_accettato(mondo, provider):
    tok = J.token(time.time(), sub="u-" + provider, firebase={"sign_in_provider": provider})
    assert invia(mondo, token=tok)[0] == 202


def test_json_annidato_400_senza_traceback_nel_log(mondo, capfd):
    capfd.readouterr()
    assert invia(mondo, raw=gzip.compress(b"[" * 300000))[0] == 400
    assert invia(mondo, raw=gzip.compress(b"[" * 300000 + b"]" * 300000))[0] == 400
    assert invia(mondo)[0] == 202                               # il server e' ancora vivo
    out = capfd.readouterr()
    testo = out.out + out.err
    assert "Traceback" not in testo and "RecursionError" not in testo


def test_cancellazione_grezzi_a_29_giorni_via_un_giorno_dopo_traffico_intatto(mondo_t):
    arch, el, sem, probe, ora, _ = mondo_t
    t0 = ora[0]
    G = T.GIORNO
    assert arch.accetta(T.V1, [(t0 - 29 * G + i, 53.0, 10.0, 5.0, 90.0, 5.0) for i in range(3)], t0 - 29 * G) == "ok"
    arch.chiudi_lotto(1, 1, [("strada-y", "6-9", "feriale", 50.0, 5.0, 3)])
    prima = arch.conn.execute("SELECT * FROM traffico").fetchall()
    assert prima
    assert arch.pulisci() == 0
    ora[0] = t0 + 1 * G + 5
    assert arch.pulisci() == 1
    assert arch.conn.execute("SELECT count(*) FROM lotti").fetchone()[0] == 0
    assert arch.conn.execute("SELECT count(*) FROM punti").fetchone()[0] == 0
    assert arch.conn.execute("SELECT * FROM traffico").fetchall() == prima


def test_interpolazione_a_un_quarto_e_ai_bordi(mondo_t):
    arch, el, sem, probe, ora, _ = mondo_t
    A, B = T._strada()
    t0 = T.MARTEDI_7_30
    # 5 m prima della linea, poi 15 m dopo, 3 s di distanza (il massimo): la linea e' a 5/20 del tempo, cioe' t0 + 0.75 s
    ev = [e for e in el._eventi([(t0, A.id, A.length - 5.0, 10.0), (t0 + 3.0, B.id, 15.0, 10.0)], "v") if e[0] == "verde"]
    assert len(ev) == 1 and ev[0][2] == pytest.approx(t0 + 0.75, abs=1e-6)
    # il primo punto dopo e' esattamente sulla linea (pos 0): l'istante e' quello del secondo punto
    ev = [e for e in el._eventi([(t0, A.id, A.length - 5.0, 10.0), (t0 + 3.0, B.id, 0.0, 10.0)], "v") if e[0] == "verde"]
    assert len(ev) == 1 and ev[0][2] == pytest.approx(t0 + 3.0, abs=1e-6)
    # l'ultimo prima e' esattamente sulla linea (resto 0): l'istante e' quello del primo punto
    ev = [e for e in el._eventi([(t0, A.id, A.length, 10.0), (t0 + 3.0, B.id, 10.0, 10.0)], "v") if e[0] == "verde"]
    assert len(ev) == 1 and ev[0][2] == pytest.approx(t0, abs=1e-6)
    # l'istante interpolato sta sempre fra i due punti
    for resto, pos in ((0.1, 40.0), (30.0, 0.5), (1.0, 1.0)):
        ev = [e for e in el._eventi([(t0, A.id, A.length - resto, 8.0), (t0 + 3.0, B.id, pos, 8.0)], "v") if e[0] == "verde"]
        assert ev and t0 <= ev[0][2] <= t0 + 3.0


def test_lotti_con_id_T_400_e_un_id_valido_resta_202(mondo):
    assert invia(mondo, lotto("T-" + "a" * 32))[0] == 400
    assert invia(mondo, lotto("t-" + "a" * 32))[0] == 400
    assert invia(mondo, lotto("a" * 32))[0] == 202
    assert lotti_nel_db(mondo) == 1


def test_viaggio_db_di_una_versione_precedente_con_la_colonna_prova(tmp_path):
    p = tmp_path / "viaggi.db"
    c = sqlite3.connect(p)
    c.executescript("""
    CREATE TABLE lotti (lotto INTEGER PRIMARY KEY, viaggio TEXT NOT NULL, t_telefono REAL NOT NULL, t_inizio REAL NOT NULL,
      t_fine REAL NOT NULL, n INTEGER NOT NULL, ricevuto REAL NOT NULL, elaborato INTEGER NOT NULL DEFAULT 0,
      prova INTEGER NOT NULL DEFAULT 0, UNIQUE (viaggio, t_telefono));
    CREATE TABLE punti (lotto INTEGER NOT NULL REFERENCES lotti(lotto) ON DELETE CASCADE, t REAL NOT NULL, lat REAL NOT NULL,
      lon REAL NOT NULL, v REAL, dir REAL, prec REAL NOT NULL, PRIMARY KEY (lotto, t)) WITHOUT ROWID;
    INSERT INTO lotti VALUES (1, 'T-""" + "d" * 32 + """', 1.0, 1.0, 3.0, 1, 10.0, 0, 1);
    INSERT INTO lotti VALUES (2, '""" + "e" * 32 + """', 1.0, 1.0, 3.0, 1, 10.0, 0, 0);
    INSERT INTO punti VALUES (1, 1.0, 53.0, 10.0, 5.0, 90.0, 5.0);
    INSERT INTO punti VALUES (2, 1.0, 53.0, 10.0, 5.0, 90.0, 5.0);
    """)
    c.commit(); c.close()
    ora = [time.time()]
    arch = ArchivioViaggi.apri(tmp_path, S.BERLINO, now=lambda: ora[0])
    assert arch is not None
    try:
        assert arch.accetta("f" * 32, [(ora[0] - 10 + i, 53.0, 10.0, 5.0, 90.0, 5.0) for i in range(3)], ora[0]) == "ok"
        nuovo = arch.conn.execute("SELECT max(lotto) FROM lotti").fetchone()[0]
        assert arch.leggi(nuovo)[2]                                 # (id, elaborato, punti)
        assert arch.leggi(2)[0] == "e" * 32
        arch.chiudi_lotto(nuovo, 1, [("s", "6-9", "feriale", 10.0, 5.0, 1)])
        assert arch.pulisci() == 2                                  # i due vecchi, ricevuti nel 1970, via
        assert arch.stato() is not None
    finally:
        arch.chiudi()
