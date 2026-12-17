"""QA voce 85/77: prove di rottura su token, lotti, concorrenza, log e deploy (nessuna rete, chiavi giocattolo)."""
import contextlib
import gzip
import hashlib
import hmac
import io
import json
import re
import socket
import threading
import time
import zlib
from pathlib import Path

import pytest

import jwt_finto as J
from drivenow.firebase_token import TokenNonValido, VerificaFirebase, pkcs1_verifica
from drivenow.trip_store import ArchivioViaggi, decomprimi, valida_lotto
import test_viaggi_http as H
from test_viaggi_http import invia, lotto, lotti_nel_db, mondo  # noqa: F401  (fixture)

ROOT = Path(__file__).resolve().parent.parent
ORA = 1_800_000_000.0


def _ver():
    return VerificaFirebase(J.PROGETTO, scarica=lambda: (json.dumps({"keys": [J.jwk("k1")]}).encode(), 3600), now=lambda: ORA)


def _con_firma(token, firma: bytes):
    return token.rsplit(".", 1)[0] + "." + J.b64(firma)


def test_hs256_con_la_chiave_pubblica_come_segreto_rifiutato():
    n, e, _ = J.coppia()
    pub = json.dumps(J.jwk("k1")).encode()
    for segreto in (pub, n.to_bytes(128, "big"), J.jwk("k1")["n"].encode()):
        testa = J.b64(json.dumps({"alg": "HS256", "kid": "k1", "typ": "JWT"}).encode())
        corpo = J.b64(json.dumps({"iss": "https://securetoken.google.com/" + J.PROGETTO, "aud": J.PROGETTO, "sub": "x",
                                  "iat": int(ORA) - 5, "auth_time": int(ORA) - 5, "exp": int(ORA) + 99}).encode())
        firma = hmac.new(segreto, (testa + "." + corpo).encode(), hashlib.sha256).digest()
        with pytest.raises(TokenNonValido):
            _ver().verifica(testa + "." + corpo + "." + J.b64(firma))


def test_firme_di_lunghezza_o_valore_sbagliati():
    n, e, d = J.coppia()
    tok = J.token(ORA)
    firma = J.b64  # silence linters
    buona = __import__("base64").urlsafe_b64decode(tok.rsplit(".", 1)[1] + "==")
    assert _ver().verifica(tok)
    s = int.from_bytes(buona, "big")
    for cattiva in (buona[1:], b"\x00" + buona, buona + b"\x00", b"", b"\x00" * len(buona), b"\xff" * len(buona),
                    (s + n).to_bytes(len(buona) + 1, "big"), n.to_bytes(len(buona), "big"),
                    (s ^ 1).to_bytes(len(buona), "big")):
        with pytest.raises(TokenNonValido):
            _ver().verifica(_con_firma(tok, cattiva))
    assert not pkcs1_verifica(n, 1, buona, b"x") and not pkcs1_verifica(n, 4, buona, b"x")   # esponenti folli
    assert not pkcs1_verifica(77, 3, b"\x01", b"x")                                             # modulo piccolo


@pytest.mark.parametrize("testa", [{"alg": "RS256"}, {"alg": "RS256", "kid": 1}, {"alg": "rs256", "kid": "k1"},
                                   {"alg": ["RS256"], "kid": "k1"}, {"kid": "k1"}, [], "RS256"])
def test_intestazioni_strane(testa):
    n, e, d = J.coppia()
    h = J.b64(json.dumps(testa).encode())
    c = J.b64(json.dumps({"sub": "x"}).encode())
    with pytest.raises(TokenNonValido):
        _ver().verifica(h + "." + c + "." + J.b64(J.firma_pkcs1((h + "." + c).encode(), n, d)))


def test_gzip_bomb_413_senza_riempire_la_memoria(mondo):
    m = mondo
    bomba = zlib.compressobj(9, zlib.DEFLATED, 31)
    dati = bomba.compress(b"[" + b"0," * (400 * 1024 * 1024 // 2)) + bomba.flush()      # 400 MB, compressi pochi KB
    assert len(dati) < 1024 * 1024
    t = time.time()
    code, *_ = invia(m, raw=dati)
    assert code in (413, 400) and time.time() - t < 20
    assert lotti_nel_db(m) == 0
    with pytest.raises(Exception):
        decomprimi(dati)


def test_lotto_oltre_il_tetto_compresso_413(mondo):
    casuale = __import__("os").urandom(300 * 1024)
    assert invia(mondo, raw=gzip.compress(casuale))[0] == 413
    assert lotti_nel_db(mondo) == 0


@pytest.mark.parametrize("raw", [b"{", b"non json", b"", b"\x1f\x8b\x08", gzip.compress(b"{") ,
                                 gzip.compress(b"[]"), gzip.compress(b"null"), gzip.compress(b"\xff\xfe"),
                                 gzip.compress(b"{}") + gzip.compress(b"{}"), gzip.compress(b"{}") + b"junk"])
def test_corpi_malformati_400_mai_500(mondo, raw):
    code = invia(mondo, raw=raw)[0]
    assert code in (400,) or (code == 401)      # raw vuoto: Content-Length 0 -> 400
    assert lotti_nel_db(mondo) == 0


def test_punti_con_nan_inf_e_coordinate_fuori_range_400(mondo):
    base = lotto()
    cattivi = []
    for campo, valore in ((0, float("nan")), (1, float("inf")), (2, float("-inf")), (1, 90.0001), (1, -91), (2, 180.5),
                          (2, -181), (5, 0), (5, -1), (5, float("nan")), (3, -1), (3, 70), (4, 361), (3, "5"), (1, None),
                          (1, True), (0, "x")):
        c = json.loads(json.dumps(base))
        c["punti"][1][campo] = valore
        cattivi.append(json.dumps(c).encode())            # NaN/Infinity restano nel testo (allow_nan di json.dumps)
    for testo in cattivi:
        assert invia(mondo, raw=gzip.compress(testo))[0] == 400, testo
    for extra in ({"ora_invio": float("nan")}, {"ora_invio": "x"}, {"v": 2}, {"v": True}, {"id": "A" * 32}, {"id": "a" * 31},
                  {"id": 5}, {"punti": []}, {"punti": [[1, 2, 3]]}, {"punti": {}}):
        c = lotto()
        c.update(extra)
        assert invia(mondo, raw=gzip.compress(json.dumps(c).encode()))[0] == 400, extra
    assert lotti_nel_db(mondo) == 0
    # tetto sui punti e istanti non crescenti
    assert valida_lotto(lotto(n=3601), time.time()) is None
    c = lotto(); c["punti"][2][0] = c["punti"][1][0]
    assert valida_lotto(c, time.time()) is None
    assert valida_lotto(lotto(t0=time.time() - 31 * 86400), time.time()) is None
    assert valida_lotto(lotto(t0=time.time() + 4000), time.time()) is None


def test_cento_lotti_al_minuto_dallo_stesso_token(mondo):
    tok = J.token(time.time(), sub="uno-solo")
    codici = [invia(mondo, lotto(viaggio=f"{i:032x}"), token=tok)[0] for i in range(100)]
    assert codici.count(202) == 6 and codici.count(429) == 94
    assert lotti_nel_db(mondo) == 6


def test_senza_chiavi_o_senza_token_o_con_esito_di_rete_rotto(mondo):
    m = mondo
    assert invia(m, token=None)[0] == 401
    assert invia(m, headers={"Authorization": "Bearer"})[0] == 401
    assert invia(m, headers={"Authorization": "Bearer    "})[0] == 401
    assert invia(m, headers={"Authorization": "bearer " + J.token(time.time())})[0] == 401      # schema in minuscolo
    m.verifica._scarica = lambda: (_ for _ in ()).throw(OSError("rete"))
    m.verifica._chiavi, m.verifica._scade = {}, 0.0
    assert invia(m)[0] == 503
    assert lotti_nel_db(m) == 0


def test_tanti_thread_insieme_e_thread_di_elaborazione(mondo):
    m = mondo
    from drivenow.network import load_sumo_net
    from drivenow.probe import ProbeLearner
    from drivenow.trip_store import Elaboratore, ProbeBloccato, LimiteMinuto
    m.ric.limite = LimiteMinuto(10000)
    el = Elaboratore(m.arch, load_sumo_net(str(ROOT / "data/hamburg/willy-brandt/corridor.net.xml")), m.sem,
                     ProbeBloccato(ProbeLearner()))
    el.avvia_thread()
    esiti, errori = [], []

    def lavora(k):
        try:
            for i in range(10):
                esiti.append(invia(m, lotto(viaggio=f"{k:02x}{i:030x}"))[0])
        except Exception as e:                      # pragma: no cover
            errori.append(e)
    th = [threading.Thread(target=lavora, args=(k,)) for k in range(8)]
    [t.start() for t in th]
    [t.join(60) for t in th]
    for _ in range(100):
        if m.arch.conn.execute("SELECT count(*) FROM lotti WHERE elaborato=0").fetchone()[0] == 0:
            break
        time.sleep(0.2)
    el.ferma()
    assert not errori
    assert set(esiti) <= {202, 503} and esiti.count(202) >= 30        # 503 = coda da 50 piena: ammesso, mai altro
    assert lotti_nel_db(m) == esiti.count(202)
    assert m.arch.conn.execute("SELECT count(*) FROM lotti WHERE elaborato=0").fetchone()[0] == 0


def test_riavvio_a_meta_lotto_poi_il_thread_lo_elabora(tmp_path):
    from drivenow.network import load_sumo_net
    from drivenow.probe import ProbeLearner
    from drivenow.signal_store import SignalStore
    from drivenow.trip_store import Elaboratore, ProbeBloccato
    sem = SignalStore.apri(tmp_path, environ={"DRIVENOW_TZ": "Europe/Berlin"})
    a = ArchivioViaggi.apri(tmp_path, sem.tz)
    p = lotto(n=5)["punti"]
    assert a.accetta("a" * 32, [tuple(x) for x in p], p[0][0]) == "ok"
    a.chiudi()                                         # il processo muore prima di elaborare
    a2 = ArchivioViaggi.apri(tmp_path, sem.tz)
    assert a2.accetta("a" * 32, [tuple(x) for x in p], p[0][0]) == "duplicato"
    el = Elaboratore(a2, load_sumo_net(str(ROOT / "data/hamburg/willy-brandt/corridor.net.xml")), sem, ProbeBloccato(ProbeLearner()))
    el.avvia_thread()
    for _ in range(50):
        if a2.conn.execute("SELECT elaborato FROM lotti").fetchone()[0] != 0:
            break
        time.sleep(0.2)
    el.ferma()
    assert a2.conn.execute("SELECT elaborato FROM lotti").fetchone()[0] in (1, 2)
    a2.chiudi(); sem.chiudi()


def test_nessuna_lat_lon_ne_token_nei_log(mondo, capfd):
    m = mondo
    from drivenow.network import load_sumo_net
    from drivenow.probe import ProbeLearner
    from drivenow.trip_store import Elaboratore, ProbeBloccato
    token = J.token(time.time(), sub="utente-log-segreto")
    c = lotto(n=4); c["punti"] = [[p[0], 53.123456, 10.654321, 5.0, 90.0, 5.0] for p in c["punti"]]
    invia(m, c, token=token)
    invia(m, c, token=token)                                                    # duplicato
    invia(m, raw=gzip.compress(b"{"), token=token)                              # malformato
    invia(m, c, token=token[:-3] + "AAA")                                       # token alterato
    Elaboratore(m.arch, load_sumo_net(str(ROOT / "data/hamburg/willy-brandt/corridor.net.xml")), m.sem,
                ProbeBloccato(ProbeLearner())).elabora_pendenti()
    out = capfd.readouterr()
    testo = out.out + out.err
    for vietato in ("53.123456", "10.654321", token, token.split(".")[1], "utente-log-segreto", "a" * 32):
        assert vietato not in testo


def test_token_e_sub_non_nel_database_neppure_dopo_checkpoint_wal(mondo):
    m = mondo
    token = J.token(time.time(), sub="sub-da-cercare-777")
    invia(m, lotto(), token=token)
    for nome in ("-wal", "-shm", ""):
        f = m.cartella / ("viaggi.db" + nome)
        if f.exists():
            dati = f.read_bytes()
            assert b"sub-da-cercare-777" not in dati and token.encode() not in dati and token.split(".")[2].encode() not in dati
    tabelle = [r[0] for r in m.arch.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    for t in tabelle:
        cols = [c[1] for c in m.arch.conn.execute(f"PRAGMA table_info({t})")]
        assert not any(c in ("sub", "token", "utente", "uid", "email") for c in cols), (t, cols)


def test_deploy_dockerfile_compose_workflow():
    dock = (ROOT / "deploy" / "Dockerfile").read_text()
    assert re.search(r"mkdir[^\n]*/data", dock) and re.search(r"chown[^\n]*/data", dock)
    assert dock.index("mkdir") < dock.index("USER")
    comp = (ROOT / "deploy" / "compose.yml").read_text()
    assert "drivenow-data:/data" in comp and re.search(r"^volumes:\s*\n\s+drivenow-data", comp, re.M)
    wf = (ROOT / ".github" / "workflows" / "deploy-backend.yml").read_text()
    assert "DRIVENOW_FIREBASE_PROJECT" in wf
    for f in ("signal_store.py", "trip_store.py", "firebase_token.py"):
        assert (ROOT / "drivenow" / f).exists()


def test_json_annidato_a_fondo_400_non_una_connessione_interrotta(mondo):
    fondo = b"[" * 200000 + b"]" * 200000                      # sotto i 2 MB, ma oltre il limite di ricorsione
    assert invia(mondo, raw=gzip.compress(fondo))[0] == 400
    assert invia(mondo, raw=gzip.compress(b'{"a":' * 100000 + b"1" + b"}" * 100000))[0] == 400
    assert lotti_nel_db(mondo) == 0
