"""Render di riserva come BoatRadar e QuantTradingSystem: la pagina su Pages conosce VM e Render
(tools/config_pages.py) e la «Sentinella VM» tiene sveglio Render quando la VM non risponde.

I workflow si leggono come testo: i test usano solo la libreria standard (e pytest).
"""
import json
import re
from pathlib import Path

import pytest

from tools.config_pages import RENDER_DEFAULT, backends, config_js

ROOT = Path(__file__).resolve().parent.parent
WF = ROOT / ".github" / "workflows"
RENDER = (ROOT / "render.yaml").read_text(encoding="utf-8")
DEPLOY = (WF / "deploy-backend.yml").read_text(encoding="utf-8")
SENTINELLA = (WF / "sentinella.yml").read_text(encoding="utf-8")
GUARDIA = (WF / "guardia-sentinella.yml").read_text(encoding="utf-8")
APP = (ROOT / "web" / "app.js").read_text(encoding="utf-8")


def _apis(js: str) -> list:
    return json.loads(re.search(r"window\.DRIVENOW_APIS = (\[.*\]);", js).group(1))


# ---------------------------------------------------------------- config.js della pagina
def test_vm_poi_render():
    assert backends({"VM_HOST": "130.61.10.20"}) == [
        {"url": "https://drivenow.130-61-10-20.sslip.io", "name": "VM Oracle", "sleeps": False},
        {"url": f"https://{RENDER_DEFAULT}", "name": "Render", "sleeps": True},
    ]


def test_config_js_ha_elenco_e_primo_server():
    js = config_js({"VM_HOST": "130.61.10.20"})
    assert _apis(js)[0]["name"] == "VM Oracle"
    assert "window.DRIVENOW_API = window.DRIVENOW_APIS[0].url;" in js


def test_render_host_dalla_variabile():
    lst = backends({"VM_HOST": "130.61.10.20", "RENDER_HOST": "https://altro.onrender.com/"})
    assert lst[1]["url"] == "https://altro.onrender.com"


@pytest.mark.parametrize("env", [
    {},
    {"VM_HOST": "300.1.2.3"},
    {"VM_HOST": "130.61.10.20.7"},                   # sembra un IP ma non lo è
    {"VM_HOST": "vm.example.com"},                   # sslip.io vuole un IP
    {"VM_HOST": "130.61.10.20", "RENDER_HOST": "x;alert(1)"},
    {"VM_HOST": "130.61.10.20", "RENDER_HOST": "1.2.3.4"},
])
def test_valori_non_validi(env):
    with pytest.raises(ValueError) as e:
        config_js(env)
    if env.get("VM_HOST"):
        assert env["VM_HOST"] not in str(e.value)    # il valore del secret non va nei messaggi


def test_render_predefinito_e_il_servizio_di_render_yaml():
    # il servizio creato dal Blueprint si chiama DriveNow: Render gli ha dato l'indirizzo drivenow-lx2v.onrender.com
    assert re.search(r"^\s+name: DriveNow$", RENDER, re.M)
    assert RENDER_DEFAULT == "drivenow-lx2v.onrender.com"
    pages = (WF / "pages.yml").read_text(encoding="utf-8")
    assert f"RENDER_HOST: ${{{{ vars.RENDER_HOST || '{RENDER_DEFAULT}' }}}}" in pages
    assert f"render_host: ${{{{ vars.RENDER_HOST || '{RENDER_DEFAULT}' }}}}" in SENTINELLA
    # Render accetta la pagina di GitHub Pages come la VM
    assert re.search(r"- key: DRIVENOW_ALLOWED_ORIGINS\s*\n\s+value: https://lorenzomp7\.github\.io\s*$", RENDER, re.M)


def test_la_pagina_conosce_l_elenco_dei_server():
    assert "window.DRIVENOW_APIS" in APP and "PRIMARY_RECHECK_MS" in APP
    # niente indirizzo fisso rimasto: ogni richiesta va al server in uso
    assert not re.search(r"\bAPI \+", APP)
    for path in ["/api/network", "/api/stream", "/api/admin", "/api/settings"]:
        assert path in APP, path
    assert 'id="server"' in (ROOT / "web" / "index.html").read_text(encoding="utf-8")


# ---------------------------------------------------------------- sentinella
def test_sentinella_controlla_la_demo_sulla_vm_e_sveglia_render():
    # stesso nome sslip.io e stesso percorso del controllo di «Deploy backend»
    assert re.search(r"^\s+app: drivenow$", DEPLOY, re.M) and "/api/fleet" in DEPLOY
    assert re.search(r"^\s+vm_apps: (\S+)$", SENTINELLA, re.M).group(1) == "drivenow/api/fleet"
    health = re.search(r"^\s+healthCheckPath:\s*(\S+)\s*$", RENDER, re.M).group(1)
    assert re.search(r"^\s+render_percorso: /api/fleet$", SENTINELLA, re.M) and health == "/api/fleet"
    assert "VM_HOST: ${{ secrets.VM_HOST }}" in SENTINELLA
    # l'IP non finisce nei log: la maschera con i trattini la mette il workflow comune di GateVM (lo controlla il suo test)
    assert "GateVM/.github/workflows/sentinella.yml@" in SENTINELLA


def test_sentinella_e_guardia_sono_una_catena():
    # la catena (gh workflow run, add-mask, controllo del timeout) è nei workflow comuni di GateVM, che li prova nel suo
    # test; qui restano i nomi, che i file comuni cercano per nome (sentinella.yml e guardia-sentinella.yml di questa repo)
    assert "name: Sentinella VM" in SENTINELLA
    assert "name: Guardia sentinella" in GUARDIA
    assert "workflows: [Sentinella VM]" in GUARDIA
    assert "GateVM/.github/workflows/sentinella.yml@" in SENTINELLA
    assert "GateVM/.github/workflows/guardia-sentinella.yml@" in GUARDIA
    for text in (SENTINELLA, GUARDIA):
        assert "actions: write" in text and "issues: write" in text
    # la durata (vuota = quella di GateVM, che sta sotto i 360 minuti di GitHub) e l'intervallo passano a GateVM
    assert "durata: ${{ inputs.durata || vars.SENTINELLA_DURATA || '' }}" in SENTINELLA
    assert "intervallo: ${{ vars.SENTINELLA_INTERVALLO || '' }}" in SENTINELLA
    assert "dopo: ${{ format('{0}', inputs.dopo || github.event.workflow_run.id || '') }}" in GUARDIA


def test_niente_ip_nella_repo():
    files = [WF / "sentinella.yml", WF / "guardia-sentinella.yml", WF / "pages.yml", ROOT / "tools" / "config_pages.py",
             ROOT / "docs" / "operational.md", *sorted((ROOT / "web").iterdir())]
    for f in files:
        if f.is_file():
            assert not re.search(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", f.read_text(encoding="utf-8")), f
