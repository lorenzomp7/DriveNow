"""QA voce 87: la skill `.claude/skills/sicurezza-privacy` e il suo aggancio nel Reviewer. Solo libreria standard."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = ROOT / ".claude" / "skills" / "sicurezza-privacy"
SKILL = SKILL_DIR / "SKILL.md"
TESTO = SKILL.read_text(encoding="utf-8")


def frontmatter(testo):
    m = re.match(r"---\n(.*?)\n---\n", testo, re.S)
    assert m, "manca il frontmatter"
    return dict(r.split(": ", 1) for r in m.group(1).splitlines() if ": " in r and not r.startswith(" ")), m.group(1)


def test_e_una_cartella_vera_non_un_collegamento():
    assert SKILL_DIR.is_dir() and not SKILL_DIR.is_symlink() and SKILL.is_file() and not SKILL.is_symlink()


@pytest.mark.parametrize("skill", sorted((ROOT / ".claude" / "skills").glob("*/SKILL.md")), ids=lambda p: p.parent.name)
def test_frontmatter_yaml_valido(skill):
    """`description` senza virgolette e' uno scalare YAML semplice: «: » (due punti + spazio) o « #» lo rendono non valido
    e la skill non verrebbe caricata."""
    testo = skill.read_text(encoding="utf-8")
    campi, grezzo = frontmatter(testo)
    assert campi["name"] == skill.parent.name
    desc = campi["description"]
    assert desc.strip() and len(grezzo.splitlines()) == 2
    if not desc.startswith(('"', "'", ">", "|")):
        assert ": " not in desc, f"YAML non valido: «: » dentro la description di {skill.parent.name}"
        assert " #" not in desc and not desc.endswith(":")


def test_struttura():
    assert "# Sicurezza e privacy (Reviewer)" in TESTO
    assert "Idee prese da secpriv-skill (commit cbda04e, licenza MIT); testo scritto da zero, nessun codice copiato." in TESTO
    assert len(re.findall(r"^## Confini di fiducia", TESTO, re.M)) == 1
    assert len(re.findall(r"^\d\. \*\*", TESTO, re.M)) == 5                      # le 5 fasi
    for n in range(1, 9):
        assert len(re.findall(rf"\*\*R{n}\*\*", TESTO)) == 1
    assert "0,8" in TESTO and "Da verificare" in TESTO
    for voce in ("D1", "D2", "D3", "D4", "D5", "D6", "S1", "S2", "S3", "S4", "S5", "S6"):
        assert f"**{voce} " in TESTO


def test_ventuno_cwe_ciascuno_una_volta():
    sezione = TESTO.split("## CWE")[1].split("## GDPR")[0]
    numeri = re.findall(r"\b(\d{2,3})\b", re.sub(r"\([^)]*\)", "", sezione))
    assert len(numeri) == 21 and len(set(numeri)) == 21, numeri
    assert len(re.findall(r"^- \*\*", sezione, re.M)) == 6                      # sei categorie


def test_dieci_voci_gdpr_senza_art_32():
    sezione = TESTO.split("## GDPR")[1].split("## Regole")[0]
    for art in ("5(1)(b)", "5(1)(c)", "5(1)(e)", "5(1)(f)", "4(5)", "considerando 26", "6 base", "13 informativa", "17 cancellazione",
                "25 privacy", "28 e 44"):
        assert art in sezione, art
    assert "art. 32:" not in sezione.replace("Niente art. 32:", "")


def test_solo_segnaposto_nessun_valore_che_sembri_vero():
    assert "<valore>" in TESTO
    assert not re.search(r"-----BEGIN|AKIA[0-9A-Z]{12}|ghp_[A-Za-z0-9]{20}|AIza[0-9A-Za-z_-]{20}", TESTO)
    assert not re.search(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", TESTO)
    assert not re.search(r"[A-Za-z0-9+/_-]{32,}", TESTO.replace("`.claude/skills/sicurezza-privacy/SKILL.md`", ""))


def test_riferimenti_file_riga_esistono():
    """Ogni `file:riga` (o `file:da-a`) dell'inventario punta a una riga che esiste e non e' vuota."""
    trovati = re.findall(r"`?((?:[\w.-]+/)*[\w.-]+\.(?:py|js|yml|yaml|md|html)):(\d+)(?:-(\d+))?", TESTO)
    assert len(trovati) >= 15
    percorsi = {"deploy-backend.yml": ".github/workflows/deploy-backend.yml", "chiavi-render.yml": ".github/workflows/chiavi-render.yml",
                "here-live.yml": ".github/workflows/here-live.yml"}
    for nome, a, b in trovati:
        p = ROOT / percorsi.get(nome, nome)
        if not p.exists() and "/" not in nome:
            candidati = [c for c in (ROOT / "drivenow").glob(nome)]
            p = candidati[0] if candidati else p
        assert p.is_file(), nome
        righe = p.read_text(encoding="utf-8").splitlines()
        for n in {int(a), int(b or a)}:
            assert 1 <= n <= len(righe) and righe[n - 1].strip(), f"{nome}:{n} non esiste o e' vuota"


def test_riferimenti_di_server_py_dicono_quello_che_promettono():
    righe = (ROOT / "drivenow" / "server.py").read_text(encoding="utf-8").splitlines()
    assert "ttl=10.0" in righe[95]
    assert "def log_message" in righe[211]
    assert any("_report" in r for r in righe[312:313])
    assert "del sub" in righe[388] and "consenti(sub)" in righe[387]
    assert "compare_digest" in righe[303]


def test_reviewer_aggancia_la_skill():
    righe = (ROOT / ".claude" / "agents" / "reviewer.md").read_text(encoding="utf-8").splitlines()
    i = next(n for n, r in enumerate(righe) if r.startswith("- Test:"))
    assert righe[i + 1].startswith("- Sicurezza e privacy:") and ".claude/skills/sicurezza-privacy/SKILL.md" in righe[i + 1]
    assert "R1-R8" in righe[i + 1]
    risposta = next(r for r in righe if r.startswith("Risposta:"))
    assert "**Sicurezza e privacy**" in risposta and "Nessuna segnalazione" in risposta and "0,8" in risposta
    assert sum(r.startswith("Risposta:") for r in righe) == 1


def test_giro2_regole_e_varianti():
    assert "R8" in TESTO and "Rischi accettati" in TESTO and "Senza riferimento scritto non vale" in TESTO
    assert "348" in TESTO.split("- **Accesso**")[1].split("\n")[0]
    assert "(a) l'ingresso è raggiungibile dall'esterno" in TESTO and "(b) il difetto è nel diff" in TESTO
    assert "differenza" in TESTO and "persone\n  distinte" in TESTO
    assert "<base>" in TESTO and "main_claude...HEAD" not in TESTO
    assert TESTO.count("scelta del progetto, da far\n  confermare a Lorenzo") == 1          # R6 resta
