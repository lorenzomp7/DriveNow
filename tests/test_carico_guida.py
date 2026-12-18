"""tools/carico_guida.py (voce 83): la prova di carico di /api/guida con guidatori simulati."""
import ast
import datetime
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "carico_guida.py"
CHIAVI = ["data", "commit", "seme", "scenario", "cpu", "guidatori", "durata_s", "richieste", "ok", "r429", "r4xx", "r5xx",
          "timeout", "p50_ms", "p95_ms", "max_ms"]


def _gira(*args):
    out = subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True, timeout=120, cwd=ROOT)
    assert out.returncode == 0, out.stderr[-2000:]
    return out.stdout


def _righe(stdout):
    """Le righe dei livelli come dizionari, e la riga finale `guida_max_suggerito=N`."""
    livelli, suggerito = [], None
    for riga in stdout.strip().splitlines():
        if riga.startswith("guida_max_suggerito="):
            suggerito = int(riga.split("=")[1])
        else:
            livelli.append(dict(kv.split("=", 1) for kv in riga.split()))
    return livelli, suggerito


def test_solo_libreria_standard():
    albero = ast.parse(TOOL.read_text(encoding="utf-8"))
    moduli = set()
    for n in ast.walk(albero):
        if isinstance(n, ast.Import):
            moduli |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.level == 0:
            moduli.add(n.module.split(".")[0])
    fuori = {m for m in moduli if m not in sys.stdlib_module_names and m != "drivenow"}
    assert not fuori, fuori
    assert moduli, "nessun import trovato"


def test_giro_breve_esce_0_e_scrive_una_riga():
    out = _gira("--guidatori", "5", "--durata", "3", "--seme", "7")
    livelli, suggerito = _righe(out)
    assert len(livelli) == 1 and suggerito is not None
    r = livelli[0]
    assert list(r) == CHIAVI                                   # tutte le chiavi, in quest'ordine
    assert r["data"] == datetime.date.today().isoformat()
    assert re.fullmatch(r"[0-9a-f]{7,}|sconosciuto", r["commit"])
    assert r["seme"] == "7" and r["guidatori"] == "5" and r["durata_s"] == "3" and r["scenario"] == "willy-brandt"
    assert int(r["richieste"]) >= 5 * 3 - 5                     # un invio al secondo ciascuno, circa
    assert int(r["ok"]) + int(r["r429"]) + int(r["r4xx"]) + int(r["r5xx"]) + int(r["timeout"]) == int(r["richieste"])
    assert int(r["ok"]) > 0 and int(r["r5xx"]) == 0 and int(r["timeout"]) == 0
    assert 0 <= float(r["p50_ms"]) <= float(r["p95_ms"]) <= float(r["max_ms"])


def test_piu_livelli_una_riga_per_livello_e_guida_max_suggerito():
    out = _gira("--guidatori", "2,4", "--durata", "2", "--seme", "3", "--una-cpu")
    livelli, suggerito = _righe(out)
    assert [r["guidatori"] for r in livelli] == ["2", "4"]
    assert suggerito in (0, 2, 4)
    assert all(r["cpu"] == "1" for r in livelli)
    ok = [int(r["guidatori"]) for r in livelli if float(r["p95_ms"]) < 100 and r["r5xx"] == "0" and r["timeout"] == "0"]
    assert suggerito == (max(ok) if ok else 0)


def test_stesso_seme_stessi_conteggi_e_tempi_dello_stesso_ordine():
    """Cio' che il seme decide sono gli istanti di invio, quindi i CONTEGGI (richieste, ok, 429, 4xx, 5xx, timeout) devono
    essere identici. I millisecondi dipendono dalla macchina e dagli altri processi (con tutta la suite in parallelo il p95
    di poche decine di richieste puo' raddoppiare): un confronto al 10 % era instabile. Per i tempi resta solo il controllo
    di coerenza: non negativi, p50 <= p95 e dello stesso ordine di grandezza fra le due esecuzioni (entro 10 volte, o sotto
    i 50 ms)."""
    a, _ = _righe(_gira("--guidatori", "8", "--durata", "4", "--seme", "11"))
    b, _ = _righe(_gira("--guidatori", "8", "--durata", "4", "--seme", "11"))
    for k in ("richieste", "ok", "r429", "r4xx", "r5xx", "timeout"):
        assert a[0][k] == b[0][k], k
    for r in (a[0], b[0]):
        assert 0 <= float(r["p50_ms"]) <= float(r["p95_ms"])
    for k in ("p50_ms", "p95_ms"):
        x, y = float(a[0][k]), float(b[0][k])
        assert max(x, y) < 50.0 or max(x, y) <= 10.0 * min(x, y), (k, x, y)
    c, _ = _righe(_gira("--guidatori", "8", "--durata", "4", "--seme", "12"))
    assert c[0]["seme"] == "12"


def test_workflow_carico_guida_senza_segreti_e_a_mano():
    w = (ROOT / ".github" / "workflows" / "carico-guida.yml").read_text(encoding="utf-8")
    assert "workflow_dispatch:" in w and "pull_request:" not in w   # solo a mano: nessuna esecuzione a ogni PR
    assert "python tools/carico_guida.py" in w and "--una-cpu" in w
    assert "secrets." not in w                                   # nessuna chiave, nessun costo
    assert "GITHUB_STEP_SUMMARY" in w
    assert re.search(r"^permissions:\s*\n\s+contents: read$", w, re.M)


def test_prestazioni_md_ha_data_e_commit():
    md = (ROOT / "docs" / "prestazioni.md").read_text(encoding="utf-8")
    intestazione = next(r for r in md.splitlines() if r.startswith("|") and "p95" in r)
    colonne = [c.strip().lower() for c in intestazione.strip("|").split("|")]
    for nome in ("data", "commit", "macchina", "cpu", "guidatori", "p50", "p95", "max", "errori"):
        assert any(c.startswith(nome) for c in colonne), nome
    righe = [r for r in md.splitlines() if re.match(r"\|\s*\d{4}-\d{2}-\d{2}\s*\|", r)]
    assert righe
    for r in righe:
        celle = [c.strip() for c in r.strip("|").split("|")]
        assert len(celle) == len(colonne), r
        assert re.fullmatch(r"[0-9a-f]{7,}", celle[1]), r
    # la misura locale non si spaccia per quella di GitHub Actions
    assert "locale, non Actions" in md
    assert "CELLE_MAX_MB" in md and "voce 76" in md


def test_compose_tetto_dei_guidatori_provvisorio_finche_manca_la_misura_su_actions():
    compose = (ROOT / "deploy" / "compose.yml").read_text(encoding="utf-8")
    assert re.search(r'^\s+DRIVENOW_GUIDA_MAX: "50"$', compose, re.M)
    commento = compose.split("DRIVENOW_GUIDA_MAX")[0].rstrip().splitlines()[-1]
    assert "provvisori" in commento and "docs/prestazioni.md" in commento and "carico-guida.yml" in commento
    # voce 76 fatta: il tetto su disco delle celle e' un valore dichiarato (500 MiB), non una misura di memoria
    assert re.search(r'^\s+DRIVENOW_CELLE_MAX_MB: "500"$', compose, re.M)


def _modulo():
    import importlib.util
    spec = importlib.util.spec_from_file_location("carico_guida_sotto_test", TOOL)
    m = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = m
    spec.loader.exec_module(m)
    return m


def test_prossimo_stato_come_la_pagina_guida():
    prossimo = _modulo().prossimo_stato
    S, T = {"edge": "a", "t": 1.0}, {"edge": "b", "t": 2.0}
    assert prossimo(200, {"stato": None, "abbinamento": "incerto"}, S) == S      # dopo «incerto» lo stato buono resta
    assert prossimo(200, {"stato": T}, S) == T
    assert prossimo(429, None, S) is None
    assert prossimo(None, None, S) is None                                       # timeout o rete


def test_suggerito_conta_anche_i_429():
    suggerito = _modulo().suggerito
    sano = {"guidatori": 400, "p95_ms": "4.6", "r5xx": 0, "timeout": 0, "r429": 0}
    con429 = {"guidatori": 800, "p95_ms": "12", "r5xx": 0, "timeout": 0, "r429": 3}
    assert suggerito([sano, con429]) == 400
    assert suggerito([con429]) == 0
    assert suggerito([sano, {**sano, "guidatori": 800, "p95_ms": "100.0"}]) == 400
