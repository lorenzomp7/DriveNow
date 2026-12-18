"""QA voci 76 e 81: prove attive oltre ai test del Coder (nessuna rete vera, nessun file fuori da tmp_path)."""
import gzip
import http.client
import json
import os
import random
import threading
import time

import pytest

from drivenow import cells
from drivenow.cells import Celle, attesa_da, codice_cella, riquadro, riquadro_dati, celle_intorno
from drivenow.fonti import LettoreFonti
from drivenow.matching import Proiezione
from drivenow.sources import REGISTRO, fonti_per_riquadro
from overpass_finto import ServerFinto, risposta_overpass


class Orologio:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def server():
    s = ServerFinto()
    yield s
    s.chiudi()


def _celle(tmp_path, server, **kw):
    kw.setdefault("orologio", Orologio())
    kw.setdefault("adesso", lambda: 20805 * 86400.0 + 3600)
    c = Celle(str(tmp_path / "celle"), url=server.url, **kw)
    c.intervallo = 0.0
    return c


# -- codice cella: bordi, poli, antimeridiano ------------------------------------------------------------------

def test_ogni_punto_cade_nel_proprio_riquadro_su_tutto_il_globo():
    rnd = random.Random(7)
    punti = [(rnd.uniform(-90, 90), rnd.uniform(-180, 180)) for _ in range(3000)]
    punti += [(90, 180), (-90, -180), (90, -180), (-90, 180), (0, 0), (89.999, 179.9999), (-89.999, -179.9999)]
    for lat, lon in punti:
        s, o, n, e = riquadro(codice_cella(lat, lon))
        assert s <= lat <= n and o <= lon <= e, (lat, lon)


def test_bordi_sud_e_ovest_della_cella_appartengono_alla_cella():
    rnd = random.Random(3)
    for _ in range(500):
        c = codice_cella(rnd.uniform(-85, 85), rnd.uniform(-179, 179))
        s, o, n, e = riquadro(c)
        assert codice_cella(s, o) == c
        assert codice_cella(n - 1e-6, e - 1e-6) == c
        assert codice_cella(n + 1e-6, o) != c


def test_ogni_codice_vicino_ha_celle_adiacenti_senza_buchi_in_longitudine():
    for lat in (0.5, 45.054, 53.55, 66.0, 80.0, -33.0):
        c = codice_cella(lat, -180)
        j = c.split("_")[0]
        precedente_est = None
        i = 0
        while True:
            try:
                s, o, n, e = riquadro(f"{j}_{i}")
            except ValueError:
                break
            if precedente_est is not None:
                assert o == pytest.approx(precedente_est, abs=1e-9)
            precedente_est = e
            i += 1
        assert precedente_est == pytest.approx(180.0, abs=1e-9)


@pytest.mark.parametrize("cattivo", ["", "a_b", "1_", "_1", "-1_0", "10000_0", "0_4", "0_99999999999", "1_2_3", None, 5, "0_0\n"])
def test_codice_non_valido_alza_valueerror(cattivo):
    with pytest.raises(ValueError):
        riquadro(cattivo)


def test_riquadro_dati_resta_dentro_i_limiti_geografici():
    # Il riquadro di una cella al polo o all'antimeridiano finisce in una query Overpass: lat > 90 e' una richiesta
    # sbagliata. Segnalato come bug di gravita' bassa se fallisce (solo ai poli, nessun guidatore reale).
    for lat, lon in ((89.99, 0.0), (-89.99, 0.0)):
        s, o, n, e = riquadro_dati(codice_cella(lat, lon))
        assert -90 <= s and n <= 90, (lat, lon, s, n)
    for lat, lon in ((0.0, 179.99), (0.0, -179.99), (89.99, 179.99), (-89.99, -179.99)):
        s, o, n, e = riquadro_dati(codice_cella(lat, lon))
        assert -180 <= o < e <= 180 and -90 <= s < n <= 90, (lat, lon, o, e)


def test_celle_intorno_ai_poli_non_solleva():
    for lat, lon in ((90, 0), (-90, 180), (89.9999, -180), (0, 180)):
        assert celle_intorno(lat, lon)[0] == codice_cella(lat, lon)


# -- Retry-After -------------------------------------------------------------------------------------------------

def test_retry_after_formato_data_http():
    import email.utils
    adesso = 1_800_000_000.0
    tra_90 = email.utils.formatdate(adesso + 90, usegmt=True)
    assert 85 <= attesa_da(tra_90, adesso) <= 95
    assert attesa_da(email.utils.formatdate(adesso - 500, usegmt=True), adesso) == 1.0       # data passata: minimo
    assert attesa_da(email.utils.formatdate(adesso + 10 ** 7, usegmt=True), adesso) == 3600.0
    for cattivo in ("domani", "-5", "1.5", "", None, "99999999999999999999", "Wed, 99 Foo 2026 99:99:99 GMT"):
        assert attesa_da(cattivo, adesso) in (60.0, 1.0, 3600.0)


def test_429_con_retry_after_in_data_blocca_fino_alla_data(tmp_path):
    import email.utils
    from drivenow.cells import Sovraccarico
    ora = Orologio(5000.0)
    chiamate = []

    def scarica(url, dati=None, headers=None, timeout=1, max_byte=1):
        chiamate.append(1)
        raise Sovraccarico(attesa_da(email.utils.formatdate(time.time() + 120, usegmt=True), time.time()))

    c = Celle(str(tmp_path / "c"), scarica=scarica, orologio=ora, adesso=lambda: 20805 * 86400.0)
    c.intervallo = 0.0
    c.mondo_per(45.0, 9.0)
    assert c.lavora_una_volta() and len(chiamate) == 1
    ora.t += 100
    c.lavora_una_volta()
    assert len(chiamate) == 1                       # ancora in pausa
    ora.t += 30
    c.lavora_una_volta()
    assert len(chiamate) == 2


# -- richieste concorrenti sulla stessa cella ---------------------------------------------------------------------

def test_richiesta_durante_la_costruzione_non_ne_accoda_una_seconda(tmp_path):
    # BUG (media): lavora_una_volta toglie la cella da _in_coda prima di costruirla, quindi un guidatore che chiede
    # (ogni secondo) mentre Overpass lavora la rimette in coda: seconda richiesta a Overpass per la stessa cella.
    n = []
    blocco, avviata = threading.Event(), threading.Event()

    def scarica(url, dati=None, headers=None, timeout=1, max_byte=1):
        n.append(1)
        avviata.set()
        blocco.wait(10)
        return json.dumps(risposta_overpass(45.0, 9.0)).encode()

    c = Celle(str(tmp_path / "c"), scarica=scarica, orologio=Orologio(), adesso=lambda: 20805 * 86400.0)
    c.intervallo = 0.0
    c.mondo_per(45.0, 9.0)
    t = threading.Thread(target=c.lavora_una_volta)
    t.start()
    assert avviata.wait(5)
    for _ in range(5):
        assert c.mondo_per(45.0, 9.0) is None            # non e' ancora pronta: "mappa in preparazione"
    blocco.set()
    t.join(10)
    assert c.mondo_per(45.0, 9.0) is not None
    c.lavora_una_volta()
    assert len(n) == 1, "la stessa cella e' stata chiesta %d volte a Overpass" % len(n)


def test_richieste_concorrenti_di_celle_diverse_mai_due_costruzioni_insieme(tmp_path, server):
    c = _celle(tmp_path, server)
    c.avvia_thread()
    try:
        def chiedi(k):
            for _ in range(10):
                c.mondo_per(45.0 + 0.05 * k, 9.0)
                time.sleep(0.002)

        ts = [threading.Thread(target=chiedi, args=(k,)) for k in range(4)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        t0 = time.monotonic()
        while c.n_pronte() < 4 and time.monotonic() - t0 < 10:
            time.sleep(0.02)
        assert c.n_pronte() == 4
    finally:
        c.ferma()
    assert server.max_attive == 1


# -- file corrotto -------------------------------------------------------------------------------------------------

def _file_di(c, lat, lon):
    return os.path.join(c.cartella, codice_cella(lat, lon) + ".json.gz")


def _riavvia(tmp_path, server):
    return _celle(tmp_path, server)


@pytest.mark.parametrize("come", ["troncato", "non_gzip", "json_rotto", "versione", "cella_sbagliata", "nodi_malformati",
                                  "vuoto", "strade_malformate",
                                  "deflate_corrotto"])
def test_file_corrotto_di_ogni_tipo_viene_ricostruito_senza_uccidere_il_thread(tmp_path, server, come):
    c = _celle(tmp_path, server)
    c.mondo_per(45.0, 9.0)
    assert c.lavora_una_volta()
    p = _file_di(c, 45.0, 9.0)
    with open(p, "rb") as f:
        buono = f.read()
    dati = json.loads(gzip.decompress(buono))
    if come == "troncato":
        nuovo = buono[: len(buono) // 2]
    elif come == "non_gzip":
        nuovo = b"questo non e' gzip"
    elif come == "json_rotto":
        nuovo = gzip.compress(b"{non json")
    elif come == "versione":
        dati["versione"] = 99
        nuovo = gzip.compress(json.dumps(dati).encode())
    elif come == "cella_sbagliata":
        dati["cella"] = "1_1"
        nuovo = gzip.compress(json.dumps(dati).encode())
    elif come == "nodi_malformati":
        dati["nodi"] = [["solo", "due"]]
        nuovo = gzip.compress(json.dumps(dati).encode())
    elif come == "strade_malformate":
        dati["strade"] = [["a", "b", "c", "lung", "vel", "n", [["x"]]]]
        nuovo = gzip.compress(json.dumps(dati).encode())
    elif come == "deflate_corrotto":
        b = bytearray(buono)
        for k in range(20, min(len(b) - 8, 60)):
            b[k] ^= 0xFF
        nuovo = bytes(b)
    else:
        nuovo = b""
    with open(p, "wb") as f:
        f.write(nuovo)
    c2 = _riavvia(tmp_path, server)
    n0 = server.n_richieste
    assert c2.mondo_per(45.0, 9.0) is None
    c2.avvia_thread()
    try:
        t0 = time.monotonic()
        while c2.mondo_per(45.0, 9.0) is None and time.monotonic() - t0 < 3:
            time.sleep(0.02)
        assert c2.mondo_per(45.0, 9.0) is not None, "la cella non torna mai pronta"
    finally:
        c2.ferma()
    assert server.n_richieste == n0 + 1


# -- disco pieno e tetto ----------------------------------------------------------------------------------------------

def test_disco_pieno_la_cella_resta_pronta_in_memoria_senza_tmp(tmp_path, server, monkeypatch):
    def pieno(percorso, dati):
        open(percorso + ".tmp", "wb").write(b"x")
        raise OSError(28, "No space left on device")

    c = _celle(tmp_path, server)
    monkeypatch.setattr(cells, "scrivi_file", pieno)
    c.mondo_per(45.0, 9.0)
    assert c.lavora_una_volta()
    assert c.mondo_per(45.0, 9.0) is not None
    assert c.spazio_byte() == 0


def test_tetto_mai_superato_dopo_molte_celle_e_ultima_costruita_sempre_presente(tmp_path, server):
    c = _celle(tmp_path, server, max_byte=1)         # tetto minuscolo: resta solo l'ultima
    for k in range(5):
        lat = 45.0 + 0.05 * k
        c.mondo_per(lat, 9.0)
        assert c.lavora_una_volta()
    files = [f for f in os.listdir(c.cartella) if f.endswith(".json.gz")]
    assert len(files) == 1 and files[0] == codice_cella(45.0 + 0.05 * 4, 9.0) + ".json.gz"
    assert not [f for f in os.listdir(c.cartella) if f.endswith(".tmp")]


def test_tetto_in_mb_da_env_non_valido_usa_il_predefinito(tmp_path):
    for v in ("", "0", "-5", "abc", "1e3", " "):
        c = Celle.da_env(str(tmp_path / v.strip().replace("-", "m") or "x"), None,
                         {"DRIVENOW_CELLE": "1", "DRIVENOW_CELLE_MAX_MB": v})
        assert c.max_byte == 500 << 20


def test_cella_senza_strade_e_una_cella_pronta_e_non_si_ricostruisce(tmp_path):
    ris = []

    def scarica(url, dati=None, headers=None, timeout=1, max_byte=1):
        ris.append(1)
        return json.dumps({"elements": []}).encode()

    c = Celle(str(tmp_path / "c"), scarica=scarica, orologio=Orologio(), adesso=lambda: 20805 * 86400.0)
    c.intervallo = 0.0
    c.mondo_per(10.0, 10.0)
    assert c.lavora_una_volta()
    m = c.mondo_per(10.0, 10.0)
    assert m is not None
    a = m.abbinatore.abbina(10.0, 10.0, 8.0, 0.0, 5.0, None, 0.0)
    assert not a.certo                               # niente strade: nessun consiglio, mai un verde
    for _ in range(3):
        c.mondo_per(10.0, 10.0)
        assert not c.lavora_una_volta()
    assert len(ris) == 1


# -- thread che muore --------------------------------------------------------------------------------------------------

def test_eccezione_inattesa_del_lavoratore_non_uccide_il_thread(tmp_path):
    n = []

    def scarica(url, dati=None, headers=None, timeout=1, max_byte=1):
        n.append(1)
        if len(n) == 1:
            raise RuntimeError("bug imprevisto")
        return json.dumps(risposta_overpass(45.0, 9.0)).encode()

    ora = Orologio()
    c = Celle(str(tmp_path / "c"), scarica=scarica, orologio=ora, adesso=lambda: 20805 * 86400.0)
    c.intervallo = 0.0
    c.avvia_thread()
    try:
        t0 = time.monotonic()
        while time.monotonic() - t0 < 6:
            if c.mondo_per(45.0, 9.0) is not None:
                break
            ora.t += 100.0                            # the error now costs a pause (60 s): the test lets it pass
            time.sleep(0.05)
        assert c._thread.is_alive()
        assert c.mondo_per(45.0, 9.0) is not None, "dopo un'eccezione la cella non viene piu' ritentata"
    finally:
        c.ferma()


# -- log e privacy -----------------------------------------------------------------------------------------------------

def test_log_di_celle_e_fonti_senza_coordinate_ne_codici_anche_negli_errori(tmp_path, server, capfd):
    lat, lon = 45.0703, 7.6869
    cod = codice_cella(lat, lon)
    c = _celle(tmp_path, server)
    c.mondo_per(lat, lon)
    c.lavora_una_volta()

    def rotta(url, dati=None, headers=None, timeout=1, max_byte=1):
        raise OSError(f"boom {url} {lat} {lon} {cod}")

    LettoreFonti(c, scarica=rotta, orologio=Orologio()).giro()
    c2 = Celle(str(tmp_path / "x"), scarica=rotta, orologio=Orologio())
    c2.intervallo = 0.0
    c2.mondo_per(lat, lon)
    c2.lavora_una_volta()
    err = capfd.readouterr().err
    for vietato in (cod, "45.07", "7.68", "boom", "http"):
        assert vietato not in err, vietato


# -- registro fonti ----------------------------------------------------------------------------------------------------

def test_registro_fonti_su_celle_ai_confini_delle_zone():
    nomi = lambda lat, lon: [f.nome for f in fonti_per_riquadro(riquadro_dati(codice_cella(lat, lon)))]
    assert nomi(45.5416, 10.2118) == []                      # Brescia
    assert nomi(45.0703, 7.6869) == ["torino"]
    assert nomi(0.0, 0.0) == [] and nomi(-33.0, 151.0) == []
    assert "here" not in [f.nome for f in REGISTRO if f.automatica]


def test_attribuzioni_della_guida_contengono_tutte_le_fonti_automatiche():
    html = open(os.path.join(os.path.dirname(__file__), "..", "web", "guida.html"), encoding="utf-8").read()
    for f in REGISTRO:
        if f.automatica:
            assert f.attribuzione in html, f.nome
            assert f.licenza in html, f.nome
    assert "OpenStreetMap" in html and "ODbL" in html


# -- errori imprevisti dello scarico (giro 1, Reviewer 2) ---------------------------------------------------------

@pytest.mark.parametrize("errore", [http.client.IncompleteRead(b"ab", 10), http.client.BadStatusLine("x"), RecursionError("json")])
def test_errore_imprevisto_dello_scarico_conta_come_errore_di_cella(tmp_path, errore):
    ora = Orologio()

    def scarica(url, dati=None, headers=None, timeout=1, max_byte=1):
        raise errore

    c = Celle(str(tmp_path / "c"), scarica=scarica, orologio=ora, adesso=lambda: 20805 * 86400.0)
    c.intervallo = 0.0
    c.mondo_per(45.0, 9.0)
    assert c.lavora_una_volta() is True                 # non solleva: niente "errore inatteso" nel ciclo
    codice = codice_cella(45.0, 9.0)
    assert c._errori_cella[codice] == 1 and c._errori_di_fila == 1
    assert c._pausa_fino == ora.t + 60.0               # pausa esponenziale
    assert codice in c._da_costruire and codice not in c._in_costruzione


# -- ref delle autostrade (giro 1, Reviewer 1) -------------------------------------------------------------------------

def _con_refs(refs):
    r = risposta_overpass(45.0, 9.0, autostrada=True)
    r["elements"] = [e for e in r["elements"] if not (e["type"] == "way" and e["id"] == 3000)]
    for k, ref in enumerate(refs):
        r["elements"].append({"type": "way", "id": 5000 + k, "nodes": [301, 302], "tags": {"highway": "motorway", "ref": ref}})
    return r


@pytest.mark.parametrize("ref,atteso", [("A1/../x", []), ("A1?x=1", []), ("A1\n", ["A1"]), ("A 7;A1/x;B3;A1234;A", ["A7"]),
                                        ("a9", ["A9"]), ("A1#f", []), ("A1%2F", []), ("A\u0661", [])])
def test_solo_ref_a_cifre_entrano_nell_url_autobahn(ref, atteso):
    dati = cells.costruisci(codice_cella(45.0, 9.0), _con_refs([ref]), 20805 * 86400.0)
    assert dati["autostrade"] == atteso


def test_tetto_alle_autostrade_di_una_cella():
    refs = [f"A{k}" for k in range(10, 30)]
    dati = cells.costruisci(codice_cella(45.0, 9.0), _con_refs(refs), 20805 * 86400.0)
    assert len(dati["autostrade"]) == cells.AUTOSTRADE_MAX == 8


def test_un_file_di_cella_con_autostrade_cattive_non_arriva_all_url():
    dati = cells.costruisci(codice_cella(45.0, 9.0), risposta_overpass(45.0, 9.0), 20805 * 86400.0)
    dati["autostrade"] = ["A1/../x", "A7", "A1?x=1"] + [f"A{k}" for k in range(20, 40)]
    m = cells.mondo_da_dati(dati)
    assert len(m.autostrade) == 8 and "A1/../x" not in m.autostrade
    assert all(cells._REF_AUTOSTRADA.fullmatch(a) for a in m.autostrade)


# -- Torino senza ora della misura (giro 1, Reviewer 5) ------------------------------------------------------------

def test_torino_misura_senza_ora_viene_scartata(tmp_path, server):
    from test_fonti import FonteFinta
    c = _celle(tmp_path, server)
    c.mondo_per(45.0703, 7.6869)
    c.lavora_una_volta()
    m = c.mondo_per(45.0703, 7.6869)
    assert m is not None
    ed = next(e for e in m.rete.edges.values() if e.shape)
    for altro in m.rete.edges.values():
        altro.name = "Altro"
    ed.name = "Hauptstrasse"                                 # un solo verso vicino: il verso e' certo
    x, y = ed.shape[0]
    lon, lat = Proiezione(m.rete.geo).lonlat(x, y)
    riga = (f'<FDT_data lng="{lon}" lat="{lat}" Road_name="HAUPTSTRASSE (TO)" direction="positive" offset="1">'
            f'<speedflow flow="100" speed="12"/></FDT_data>')

    def giro(attributo):
        xml = f'<traffic_data{attributo}><FDT_DATA>{riga}</FDT_DATA></traffic_data>'.encode()
        LettoreFonti(c, scarica=FonteFinta({"5t.torino.it": xml}), orologio=Orologio()).giro()
        return dict(m.flotta.segments)

    assert giro("") == {}                                    # senza end_time: un dato senza ora non e' un dato
    assert giro(' end_time="2026-11-23T10:55:00Z"') != {}    # con l'ora: lo stesso dato arriva


# -- tetto alla decompressione di NDW (giro 1, Reviewer 4) ---------------------------------------------------------

def test_gzip_ndw_oltre_il_tetto_e_un_errore_della_fonte_senza_dati(tmp_path, server, monkeypatch):
    from test_fonti import FonteFinta
    from drivenow import fonti
    monkeypatch.setattr(fonti, "CHIARO_MAX", 1000)
    c = _celle(tmp_path, server)
    c.mondo_per(52.3676, 4.9041)
    c.lavora_una_volta()
    m = c.mondo_per(52.3676, 4.9041)
    assert m is not None
    bomba = gzip.compress(b"<root>" + b" " * 50_000 + b"</root>")      # piccolo compresso, 50 kB in chiaro
    assert len(bomba) < 1000
    lettore = LettoreFonti(c, scarica=FonteFinta({"opendata.ndw.nu": bomba}), orologio=Orologio())
    lettore.giro()
    assert lettore._pausa.get("ndw", 0) > 1000.0            # errore della fonte: lasciata in pace
    assert not m.flotta.events and ("ndw", m.codice) not in lettore._ultimo_ok
    with pytest.raises(ValueError):
        fonti._decomprimi(bomba)


# -- i dizionari non crescono per sempre (giro 1, Reviewer 6) ------------------------------------------------------

def test_fonti_prossima_pausa_e_cache_si_svuotano(tmp_path, server):
    from test_fonti import FonteFinta, RISPOSTE_VUOTE
    c = _celle(tmp_path, server)
    c.mondo_per(45.0703, 7.6869)
    c.lavora_una_volta()
    ora = Orologio()
    lettore = LettoreFonti(c, scarica=FonteFinta(RISPOSTE_VUOTE), orologio=ora)
    lettore.giro()
    assert lettore._prossima and lettore._cache                      # Torino letta: ci sono voci
    ora.t += 10 ** 6                                                  # tutto scaduto, ma la cella e' ancora in memoria
    lettore._pausa["x"] = ora.t - 1
    lettore._pulisci({m.codice: m for m in c.pronte()})
    assert not lettore._cache and "x" not in lettore._pausa
    assert all(t > ora.t for t in lettore._prossima.values())
    lettore.giro()
    assert lettore._prossima                                          # la cella attiva viene riletta
    c._memoria.clear()                                                # la cella esce dalla memoria
    lettore.giro()
    assert not lettore._prossima and not lettore._ultimo_ok


def test_non_prima_si_svuota_alla_scadenza(tmp_path):
    ora = Orologio()

    def scarica(url, dati=None, headers=None, timeout=1, max_byte=1):
        raise OSError("giu'")

    c = Celle(str(tmp_path / "c"), scarica=scarica, orologio=ora, adesso=lambda: 20805 * 86400.0)
    c.intervallo = 0.0
    c.mondo_per(45.0, 9.0)
    for _ in range(cells.ERRORI_PER_CELLA):
        ora.t += 4000.0
        assert c.lavora_una_volta()
    codice = codice_cella(45.0, 9.0)
    assert codice in c._non_prima
    ora.t += 3601.0
    c.lavora_una_volta()
    assert codice not in c._non_prima


# -- Retry-After senza fuso (giro 1, QA nota 5) --------------------------------------------------------------------

def test_retry_after_data_senza_fuso_vale_utc(monkeypatch):
    monkeypatch.setenv("TZ", "Asia/Tokyo")                 # il fuso locale non deve contare
    time.tzset()
    adesso = 1_800_000_000.0
    import datetime
    tra_90 = datetime.datetime.fromtimestamp(adesso + 90, datetime.timezone.utc).strftime("%d %b %Y %H:%M:%S -0000")
    # "-0000" e "senza fuso": parsedate_to_datetime restituisce un datetime naive
    try:
        assert 85 <= attesa_da("Wed, " + tra_90, adesso) <= 95
    finally:
        monkeypatch.undo()
        time.tzset()
