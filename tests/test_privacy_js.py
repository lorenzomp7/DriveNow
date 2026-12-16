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
    assert all(b["p"] == r["p"] and set(b) <= {"p", "edge", "pos", "v", "passaggi"} for b in inviati)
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
