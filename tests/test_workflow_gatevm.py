"""I workflow di DriveNow chiamano quelli comuni di GateVM (repo lorenzomp7/GateVM).

Prima del tag v1 il riferimento è lo SHA del commit (40 caratteri) e non il branch: una modifica di GateVM non cambia
da sola il deploy o la sentinella di DriveNow. Qui si controlla che i quattro file puntino allo stesso commit e che i
valori di DriveNow (percorsi, cron, gruppi, servizio Render) siano rimasti quelli di prima. I workflow si leggono come
testo: solo libreria standard e pytest.
"""
import re
from pathlib import Path

import pytest

WF = Path(__file__).resolve().parent.parent / ".github" / "workflows"
COMUNI = {
    "deploy-backend.yml": "deploy-progetto.yml",
    "sentinella.yml": "sentinella.yml",
    "guardia-sentinella.yml": "guardia-sentinella.yml",
    "chiavi-render.yml": "chiavi-render.yml",
}
TESTI = {f: (WF / f).read_text(encoding="utf-8") for f in COMUNI}
USES = re.compile(r"^\s+uses: lorenzomp7/GateVM/\.github/workflows/(\S+?)@(\S+)(?: # (\S+))?$", re.M)


def test_ogni_file_chiama_il_suo_workflow_comune_con_lo_sha():
    shas = set()
    for f, comune in COMUNI.items():
        chiamate = USES.findall(TESTI[f])
        assert len(chiamate) == 1, f
        nome, rif, commento = chiamate[0]
        assert nome == comune, f
        assert re.fullmatch(r"[0-9a-f]{40}", rif), f"{f}: lo SHA è di 40 caratteri esadecimali (poi @v1, dopo l'ok)"
        assert commento == "claude/gatevm-5", f
        shas.add(rif)
    assert len(shas) == 1, f"i quattro file devono puntare allo stesso commit di GateVM: {shas}"


def test_nessuna_staffetta_e_nessun_secrets_inherit():
    # DriveNow non ha la staffetta (la riserva di Render non ha bisogno dell'indirizzo della VM) e non va aggiunta
    assert not (WF / "staffetta-render.yml").exists()
    for f, t in TESTI.items():
        assert "staffetta-render" not in t, f
        assert not re.search(r"secrets:\s*inherit", t), f


def test_vm_host_solo_sotto_secrets():
    for f, t in TESTI.items():
        for riga in t.split("\n"):
            if "VM_HOST" in riga and not riga.lstrip().startswith("#"):
                assert re.fullmatch(r"\s+VM_HOST: \$\{\{ secrets\.VM_HOST \}\}", riga), f"{f}: {riga.strip()}"
    # i secret passati sono solo quelli dell'elenco di GateVM: VM_HOST, VM_SSH_KEY, RENDER_API_KEY e i posti VALORE_n
    for f, t in TESTI.items():
        secret = re.findall(r"^\s+([A-Z_0-9]+): \$\{\{ secrets\.([A-Z_0-9]+) \}\}$", t, re.M)
        for nome, _ in secret:
            assert nome in {"VM_HOST", "VM_SSH_KEY", "RENDER_API_KEY", "VALORE_1", "VALORE_2", "VALORE_3", "VALORE_4"}, f"{f}: {nome}"


def test_deploy_valori_di_drivenow():
    t = TESTI["deploy-backend.yml"]
    assert "paths: [drivenow/**, web/**, deploy/**, data/hamburg/willy-brandt/**, .github/workflows/deploy-backend.yml]" in t
    assert "concurrency: {group: deploy-backend, cancel-in-progress: false}" in t
    assert re.search(r"^\s+app: drivenow$", t, re.M)
    assert re.search(r"^\s+pacchetto: drivenow web data/hamburg/willy-brandt deploy$", t, re.M)
    assert re.search(r"^\s+chiavi: DRIVENOW_ADMIN_TOKEN$", t, re.M)
    assert re.search(r"^\s+obbligatorie: DRIVENOW_ADMIN_TOKEN$", t, re.M)
    # il codice dell'amministratore: almeno 16 caratteri, nessun controllo sui caratteri (GateVM rifiuta apici e a capo)
    assert re.search(r"^\s+lunghezza_minima: 16$", t, re.M)
    assert "VALORE_1: ${{ secrets.DRIVENOW_ADMIN_TOKEN }}" in t
    assert 'python: "3.12"' in t
    assert re.search(r"^\s+/api/admin=\{\"locked\": true\}$", t, re.M)
    controlli = re.search(r"controlli: \|\n((?: {8}\S.*\n)+)", t).group(1).split("\n")
    assert [c.strip() for c in controlli if c.strip()] == ["/api/fleet", "/", '/api/admin={"locked": true}']


def test_sentinella_valori_di_drivenow():
    t = TESTI["sentinella.yml"]
    assert 'cron: "7 * * * *"' in t
    assert re.search(r"^  group: sentinella$", t, re.M)
    assert "cancel-in-progress: ${{ github.event_name == 'push' }}" in t, "solo il push ferma l'esecuzione in corso"
    assert "paths: [.github/workflows/sentinella.yml]" in t
    assert re.search(r"^\s+vm_apps: drivenow/api/fleet$", t, re.M)
    assert "render_host: ${{ vars.RENDER_HOST || 'drivenow-lx2v.onrender.com' }}" in t
    assert re.search(r"^\s+render_percorso: /api/fleet$", t, re.M)
    assert "riepilogo_jq: '{server: $u, stato: \"risponde\", auto_dei_telefoni: .cars}'" in t
    assert "Si chiude da sola quando la VM torna." in t
    assert "https://lorenzomp7.github.io/DriveNow/" in t


def test_guardia_e_chiavi_render_valori_di_drivenow():
    g = TESTI["guardia-sentinella.yml"]
    assert "group: guardia-sentinella" in g and "cancel-in-progress: true" in g
    c = TESTI["chiavi-render.yml"]
    assert "group: chiave-render" in c and "cancel-in-progress: false" in c
    assert "paths: ['.github/workflows/chiavi-render.yml']" in c
    assert 'servizio_render_id: "srv-dc87ghijnfac73e2e9gg"' in c
    assert 'servizio_render_nome: "DriveNow"' in c
    assert "RENDER_API_KEY: ${{ secrets.RENDER_API_KEY }}" in c
    assert "VALORE_1: ${{ secrets.DRIVENOW_ADMIN_TOKEN }}" in c


@pytest.mark.parametrize("f", sorted(COMUNI))
def test_permessi_e_trigger_restano_nel_chiamante(f):
    # un workflow chiamato può solo restringere i permessi del chiamante: devono coprire quelli di GateVM
    t = TESTI[f]
    assert re.search(r"^permissions:", t, re.M), f
    assert "runs-on:" not in t and "steps:" not in t, "il lavoro è in GateVM, non qui"
