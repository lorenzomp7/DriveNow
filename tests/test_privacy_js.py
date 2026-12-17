"""web/privacy.js (voce 80): pseudonimo nuovo a ogni viaggio, nessun passaggio dei primi e ultimi 300 m.

La logica gira con Node (senza browser); senza Node il test si salta. La prova nella pagina vera e' in
tests/browser/check_ui.py (GitHub Actions).
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).resolve().parent.parent / "web" / "privacy.js"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="Node non installato")


def _node(script):
    code = f"require({json.dumps(str(JS))}); const P = globalThis.DriveNowPrivacy; {script}"
    out = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_pseudonimo_nuovo_a_ogni_viaggio():
    r = _node("""
      const a = P.nuovoViaggio(() => {}).pseudonimo, b = P.nuovoViaggio(() => {}).pseudonimo;
      console.log(JSON.stringify([a, b]));""")
    a, b = r
    assert a != b and len(a) == 32 and len(b) == 32
    assert all(c in "0123456789abcdef" for c in a + b)


def test_viaggio_intero_non_invia_passaggi_entro_300_m_da_partenza_e_arrivo():
    r = _node("""
      const inviati = [];
      const v = P.nuovoViaggio((b) => inviati.push(b));
      // 2000 m a 10 m/s, un campione al secondo; un semaforo ogni 100 m (il metro e' anche il nome)
      for (let m = 0; m <= 2000; m += 10) {
        v.campione({edge: "e", pos: m, v: 10, metri: m, passaggio: m % 100 === 0 && m > 0 ? "S" + m : null,
                    t: 1000 + m / 10});
      }
      v.fine();
      console.log(JSON.stringify({inviati, p: v.pseudonimo}));""")
    inviati = r["inviati"]
    assert len(inviati) == 201                                # la posizione per il consiglio parte sempre
    assert all(b["p"] == r["p"] and set(b) <= {"p", "edge", "pos", "v", "passaggi", "ora_invio"} for b in inviati)
    metri = sorted(int(x["nodo"][1:]) for b in inviati for x in b.get("passaggi", []))
    assert metri and min(metri) >= 300 and max(metri) <= 2000 - 300
    assert metri == list(range(300, 1701, 100))               # ogni passaggio in mezzo arriva, una volta sola
    assert [b["passaggi"][0]["t"] for b in inviati if b.get("passaggi")][0] == 1030   # tempo del passaggio


def test_i_passaggi_non_ancora_maturi_si_perdono_alla_fine_del_viaggio():
    r = _node("""
      const inviati = [];
      const v = P.nuovoViaggio((b) => inviati.push(b));
      v.campione({edge: "e", pos: 0, v: 5, metri: 0});
      v.campione({edge: "e", pos: 400, v: 5, metri: 400, passaggio: "A", t: 1});
      v.campione({edge: "e", pos: 600, v: 5, metri: 600});     // solo 200 m dopo A
      v.fine();
      v.campione({edge: "e", pos: 900, v: 5, metri: 900});     // dopo la fine non esce piu' nulla di vecchio
      console.log(JSON.stringify(inviati));""")
    assert not any(b.get("passaggi") for b in r)


def test_se_la_risposta_non_e_ok_i_passaggi_tornano_in_attesa():
    r = _node("""
      const inviati = [];
      let esito = {ok: false, status: 429};
      const v = P.nuovoViaggio((b) => { inviati.push(b); return Promise.resolve(esito); });
      (async () => {
        v.campione({edge: "e", pos: 400, v: 5, metri: 400, passaggio: "A", t: 1});
        v.campione({edge: "e", pos: 700, v: 5, metri: 700});    // A matura: parte, ma il server risponde 429
        await new Promise((r) => setTimeout(r, 10));
        esito = {ok: true, status: 200};
        v.campione({edge: "e", pos: 710, v: 5, metri: 710});    // A e' tornato in attesa: riparte
        await new Promise((r) => setTimeout(r, 10));
        v.campione({edge: "e", pos: 720, v: 5, metri: 720});    // ok: non riparte piu'
        console.log(JSON.stringify(inviati.map((b) => b.passaggi || null)));
      })();""")
    A = [{"nodo": "A", "t": 1}]
    assert r == [None, A, A, None]


def test_se_la_richiesta_fallisce_i_passaggi_tornano_in_attesa():
    r = _node("""
      const inviati = [];
      let rifiuta = true;
      const v = P.nuovoViaggio((b) => { inviati.push(b); return rifiuta ? Promise.reject(new Error("rete")) : Promise.resolve({ok: true}); });
      process.on("unhandledRejection", () => {});               // il chiamante vero gestisce l'errore di rete
      (async () => {
        v.campione({edge: "e", pos: 400, v: 5, metri: 400, passaggio: "A", t: 1});
        v.campione({edge: "e", pos: 700, v: 5, metri: 700});    // parte, la rete cade
        await new Promise((r) => setTimeout(r, 10));
        rifiuta = false;
        v.campione({edge: "e", pos: 710, v: 5, metri: 710});    // riparte
        await new Promise((r) => setTimeout(r, 10));
        v.campione({edge: "e", pos: 720, v: 5, metri: 720});    // consegnato: non ripete
        console.log(JSON.stringify(inviati.map((b) => b.passaggi || null)));
      })();""")
    A = [{"nodo": "A", "t": 1}]
    assert r == [None, A, A, None]


def _esito_dopo_il_rifiuto(esito_js):
    """Un passaggio matura, il server risponde con ``esito_js``; poi si vede se ricompare."""
    return _node("""
      const inviati = [];
      let esito = %s;
      const v = P.nuovoViaggio((b) => { inviati.push(b); return Promise.resolve(esito); });
      (async () => {
        v.campione({edge: "e", pos: 400, v: 5, metri: 400, passaggio: "A", t: 1});
        v.campione({edge: "e", pos: 700, v: 5, metri: 700});
        await new Promise((r) => setTimeout(r, 10));
        esito = {ok: true, status: 200};
        v.campione({edge: "e", pos: 710, v: 5, metri: 710});
        await new Promise((r) => setTimeout(r, 10));
        console.log(JSON.stringify(inviati.map((b) => b.passaggi || null)));
      })();""" % esito_js)


def test_413_non_rimette_in_attesa_i_passaggi():
    assert _esito_dopo_il_rifiuto('{ok: false, status: 413}') == [None, [{"nodo": "A", "t": 1}], None]


def test_400_non_rimette_in_attesa_i_passaggi():
    assert _esito_dopo_il_rifiuto('{ok: false, status: 400}') == [None, [{"nodo": "A", "t": 1}], None]


def test_5xx_rimette_in_attesa_i_passaggi():
    A = [{"nodo": "A", "t": 1}]
    assert _esito_dopo_il_rifiuto('{ok: false, status: 503}') == [None, A, A]


def test_corpo_mai_oltre_1024_byte_con_nodi_lunghi():
    r = _node("""
      const inviati = [];
      const v = P.nuovoViaggio((b) => { inviati.push(b); return Promise.resolve({ok: true, status: 200}); });
      const nodo = (i) => "cluster_" + String(1505478589 + i) + "_" + "x".repeat(57 - 8 - 10 - 1 - 2) + "#" + (i % 10);
      const stato = {edge: "-1196332065", s: 41.2, v: 12.1, P: [9.1, 0.8, 0.4], t: 1700000012.3};
      const enc = new TextEncoder();
      (async () => {
        for (let i = 0; i < 15; i++) v.campione({edge: "e".repeat(90), pos: 41.2, lat: 53.5, lon: 9.9, v: 5, dir: 80, prec: 8, stato, metri: 400, passaggio: nodo(i), t: 1700000000.123 + i});
        for (let m = 700; m < 760; m++) {
          v.campione({edge: "e".repeat(90), pos: 41.2, lat: 53.5, lon: 9.9, v: 5, dir: 80, prec: 8, stato, metri: m});
          await new Promise((r) => setTimeout(r, 0));
        }
        const dim = inviati.map((b) => enc.encode(JSON.stringify(b)).length);
        const nodi = inviati.flatMap((b) => (b.passaggi || []).map((x) => x.nodo));
        console.log(JSON.stringify({max: Math.max(...dim), nodi, attesi: Array.from({length: 15}, (_, i) => nodo(i)),
                                    lung: nodo(0).length}));
      })();""")
    assert r["lung"] == 57
    assert r["max"] <= 1024
    assert r["nodi"] == r["attesi"]            # tutti, in ordine, nessuno duplicato


def test_campione_copia_i_campi_gps_nel_corpo():
    r = _node("""
      const inviati = [];
      const v = P.nuovoViaggio((b) => inviati.push(b));
      v.campione({lat: 53.5491, lon: 9.9902, v: 12.4, dir: 84, prec: 8, stato: {edge: "e"}, metri: 5});
      console.log(JSON.stringify(inviati[0]));""")
    assert set(r) == {"p", "lat", "lon", "v", "dir", "prec", "stato"}
    assert r["lat"] == 53.5491 and r["stato"] == {"edge": "e"}


def test_ora_invio_solo_con_i_passaggi_e_corpo_sotto_1024_byte():
    r = _node("""
      const inviati = [];
      const v = P.nuovoViaggio((b) => inviati.push(b));
      const nodo = (i) => "cluster_" + String(1505478589 + i) + "_" + "x".repeat(30) + "#" + (i % 10);
      v.campione({edge: "e", pos: 0, v: 5, metri: 0});
      for (let i = 0; i < 10; i++) v.campione({edge: "e", pos: 400, v: 5, metri: 400, passaggio: nodo(i), t: 1 + i});
      v.campione({edge: "e", pos: 800, v: 5, metri: 800});
      const dopo = Date.now() / 1000;
      console.log(JSON.stringify({inviati, dopo, byte: inviati.map((b) => new TextEncoder().encode(JSON.stringify(b)).length)}));""")
    senza = [b for b in r["inviati"] if "passaggi" not in b]
    con = [b for b in r["inviati"] if "passaggi" in b]
    assert senza and con
    assert all("ora_invio" not in b for b in senza)
    assert all(isinstance(b["ora_invio"], float) and abs(b["ora_invio"] - r["dopo"]) < 5 for b in con)
    assert max(r["byte"]) <= 1024


def test_il_passaggio_porta_anche_l_accesso():
    r = _node("""
      const inviati = [];
      const v = P.nuovoViaggio((b) => inviati.push(b));
      v.campione({edge: "e", pos: 400, v: 5, metri: 400, passaggio: {nodo: "A", accesso: "via-A"}, t: 1});
      v.campione({edge: "e", pos: 450, v: 5, metri: 450, passaggio: "B", t: 2});      // solo il nodo: resta com'era
      v.campione({edge: "e", pos: 800, v: 5, metri: 800});
      console.log(JSON.stringify(inviati.map((b) => b.passaggi || null)));""")
    assert r[-1] == [{"nodo": "A", "accesso": "via-A", "t": 1}, {"nodo": "B", "t": 2}]
