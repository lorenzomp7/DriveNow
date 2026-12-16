"""La repo è pubblica: l'IP della VM sta solo nel secret VM_HOST (come in BoatRadar).

Nessun file tracciato da git lo scrive, né come IP (al posto del secret o della variabile) né dentro
un nome sslip.io; l'unico IP ammesso negli esempi è 130.61.10.20. Vale anche per il deploy sulla VM
(workflow «Deploy backend»): ogni workflow che usa VM_HOST lo prende dal secret e nasconde nei log
anche la forma con i trattini (se chiama un workflow comune di GateVM, lo passa solo sotto «secrets:»).
"""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = {"130-61-10-20", "130.61.10.20"}
# indirizzi locali e privati (servizi dei test, container) non sono l'IP della VM
LOCAL = re.compile(r"^(127\.|0\.0\.0\.0$|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)")


def _tracked():
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    keep = re.compile(r"\.(ya?ml|md|py|js|json|sh|html)$")
    return [
        f for f in out.split("\0")
        if f and not f.startswith("third_party/") and (keep.search(f) or f.endswith("Dockerfile")) and (ROOT / f).is_file()
    ]


def _vm_host_solo_sotto_secrets(text):
    """True se ogni riga (non commento) con VM_HOST è «VM_HOST: ${{ secrets.VM_HOST }}» dentro un blocco «secrets:»."""
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if "VM_HOST" not in line or line.lstrip().startswith("#"):
            continue
        if not re.fullmatch(r"\s+VM_HOST: \$\{\{ secrets\.VM_HOST \}\}", line):
            return False
        indent = len(line) - len(line.lstrip())
        for prev in reversed(lines[:i]):
            if prev.strip() and not prev.lstrip().startswith("#") and len(prev) - len(prev.lstrip()) < indent:
                if prev.strip() != "secrets:":
                    return False
                break
        else:
            return False
    return True


def test_ip_della_vm_solo_nel_secret():
    files = _tracked()
    assert ".github/workflows/chiavi-render.yml" in files
    for f in files:
        text = (ROOT / f).read_text(encoding="utf-8", errors="replace")
        for m in re.finditer(r"\b(\d{1,3}(?:-\d{1,3}){3})\.sslip\.io", text):
            assert m.group(1) in EXAMPLES, f"{f}: nome sslip.io con un IP vero: usa il secret VM_HOST"
        for m in re.finditer(r"VM_HOST\s*[:=]\s*\$\{\{([^}]*)\}\}", text):
            assert m.group(1).strip() == "secrets.VM_HOST", f"{f}: VM_HOST va preso solo dal secret"
        if f.startswith(".github/workflows/"):
            for m in re.finditer(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", text):
                assert m.group(0) in EXAMPLES or LOCAL.match(m.group(0)), f"{f}: indirizzo IPv4 scritto nel file"
            # un workflow che chiama quelli comuni di GateVM passa solo il secret (VM_HOST sotto «secrets:»): la
            # maschera con i trattini la mette il workflow comune, e la controlla il test di GateVM
            chiama_gatevm = "lorenzomp7/GateVM/" in text and _vm_host_solo_sotto_secrets(text)
            if "secrets.VM_HOST" in text and not chiama_gatevm:
                assert re.search(r"::add-mask::\$\{VM_HOST//\./-\}", text), f"{f}: ::add-mask:: della forma con i trattini"
