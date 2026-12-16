"""Riserva su Render (render.yaml): stessa immagine della VM, chiavi dal workflow «Chiavi su Render».

render.yaml si legge con espressioni regolari: i test usano solo la libreria standard.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RENDER = (ROOT / "render.yaml").read_text(encoding="utf-8")
DOCKERFILE = (ROOT / "deploy" / "Dockerfile").read_text(encoding="utf-8")
CHIAVI_WF = (ROOT / ".github" / "workflows" / "chiavi-render.yml").read_text(encoding="utf-8")
SERVER = (ROOT / "drivenow" / "server.py").read_text(encoding="utf-8")


def _field(name):
    m = re.search(rf"^\s+{name}:\s*(\S+)\s*$", RENDER, re.M)
    assert m, name
    return m.group(1)


def _env_keys():
    return re.findall(r"^\s+- key:\s*(\S+)\s*$", RENDER, re.M)


def test_stessa_immagine_della_vm():
    assert _field("runtime") == "docker"
    assert _field("plan") == "free"
    assert _field("branch") == "main"
    assert _field("dockerfilePath") == "./deploy/Dockerfile"
    assert _field("dockerContext") == "."
    assert (ROOT / "deploy" / "Dockerfile").is_file()


def test_porta_e_salute():
    cmd = re.search(r"^CMD\s+(\[.*\])$", DOCKERFILE, re.M).group(1)
    port = re.search(r'"--port",\s*"(\d+)"', cmd).group(1)
    m = re.search(r"- key: PORT\s*\n\s+value:\s*\"(\d+)\"", RENDER)
    assert m and m.group(1) == port
    health = _field("healthCheckPath")
    assert f'"{health}"' in SERVER


def test_build_filter_copre_i_file_dell_immagine():
    paths = re.search(r"paths:\s*\[(.*)\]", RENDER).group(1)
    paths = [p.strip() for p in paths.split(",")]
    copied = [m.group(1) for m in re.finditer(r"^COPY\s+(\S+)\s+\S+$", DOCKERFILE, re.M)]
    for src in copied:
        assert src in paths or f"{src}/**" in paths, src
    assert "deploy/Dockerfile" in paths and "render.yaml" in paths


def test_amministratore_bloccato_fin_dal_primo_avvio():
    # il codice non è mai scritto nella repo: Render ne genera uno, il workflow mette quello di GitHub
    block = re.search(r"- key: DRIVENOW_ADMIN_TOKEN\s*\n(\s+\S.*\n?)", RENDER)
    assert block and "generateValue: true" in block.group(1)
    # il workflow comune di GateVM mette i nomi di «chiavi» nei posti VALORE_1..4, in ordine
    assert "DRIVENOW_ADMIN_TOKEN" in re.search(r'^\s+chiavi:\s*(.+)$', CHIAVI_WF, re.M).group(1).split()
    assert "DRIVENOW_ADMIN_TOKEN" in re.search(r'^\s+obbligatorie:\s*(.+)$', CHIAVI_WF, re.M).group(1).split()
    assert "VALORE_1: ${{ secrets.DRIVENOW_ADMIN_TOKEN }}" in CHIAVI_WF


def test_cors_solo_github_pages():
    m = re.search(r"- key: DRIVENOW_ALLOWED_ORIGINS\s*\n\s+value:\s*(\S+)", RENDER)
    assert m and m.group(1) == "https://lorenzomp7.github.io"


def test_nessun_ip_nel_blueprint():
    assert not re.search(r"\b\d{1,3}(?:[.-]\d{1,3}){3}\b", RENDER)


def test_chiavi_vanno_al_servizio_del_blueprint():
    # id e nome del servizio Render di DriveNow: il workflow controlla che l'id risponda con questo nome
    sid = re.search(r'servizio_render_id:\s*"([^"]*)"', CHIAVI_WF).group(1)
    name = re.search(r'servizio_render_nome:\s*"([^"]*)"', CHIAVI_WF).group(1)
    assert re.fullmatch(r"srv-[a-z0-9]+", sid)
    assert name == _field("name")
