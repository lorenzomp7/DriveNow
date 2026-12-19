"""Deploy della demo sulla VM (deploy/, workflow «Deploy backend», cancello di GateVM).

Il comando del container gira davvero, solo con i file che il Dockerfile copia in /app, e risponde
sugli indirizzi che controllano il deploy e il controllo di salute dell'immagine. Serve SUMO
(deploy/requirements.txt, installato anche dal workflow prima dei test): senza, la parte dal vivo
si salta.
"""
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time

import pytest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCKERFILE = (ROOT / "deploy" / "Dockerfile").read_text(encoding="utf-8")
COMPOSE = (ROOT / "deploy" / "compose.yml").read_text(encoding="utf-8")
WORKFLOW = (ROOT / ".github" / "workflows" / "deploy-backend.yml").read_text(encoding="utf-8")


def _copied():
    """What the Dockerfile copies into the app folder (not the requirements, read only to install)."""
    return [m.group(1) for m in re.finditer(r"^COPY\s+(\S+)\s+\./\S*$", DOCKERFILE, re.M)]


def _cmd():
    return json.loads(re.search(r"^CMD\s+(\[.*\])$", DOCKERFILE, re.M).group(1))


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_comando_del_container():
    cmd = _cmd()
    assert cmd[:3] == ["python", "-m", "drivenow.server"]
    assert cmd[cmd.index("--host") + 1] == "0.0.0.0" and cmd[cmd.index("--port") + 1] == "8000"
    # Amburgo: un'ora registrata, poi si riparte da capo; i dati dello scenario sono fra quelli copiati
    scenario = cmd[cmd.index("--hamburg") + 1]
    assert cmd[cmd.index("--restart-every") + 1] == "3600"
    assert f"data/hamburg/{scenario}" in _copied()
    assert (ROOT / "data" / "hamburg" / scenario / "scenario.json").is_file()
    pins = (ROOT / "deploy" / "requirements.txt").read_text(encoding="utf-8")
    for pkg in ("eclipse-sumo", "traci", "sumolib"):
        assert re.search(rf"^{pkg}==\d", pins, re.M), pkg


@pytest.mark.skipif(importlib.util.find_spec("sumo") is None or importlib.util.find_spec("traci") is None,
                    reason="SUMO non installato (pip install -r deploy/requirements.txt)")
def test_comando_del_container_con_i_soli_file_copiati(tmp_path):
    for src in _copied():
        shutil.copytree(ROOT / src, tmp_path / src, ignore=shutil.ignore_patterns("__pycache__"))
    cmd = _cmd()
    port = _free_port()
    cmd[cmd.index("--port") + 1] = str(port)
    env = {**os.environ, "DRIVENOW_ADMIN_TOKEN": "codice-di-prova-123456"}
    proc = subprocess.Popen([sys.executable, *cmd[1:]], cwd=tmp_path, stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, env=env)
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.time() + 60
        while True:
            try:
                fleet = json.load(urllib.request.urlopen(base + "/api/fleet", timeout=2))
                break
            except OSError:
                assert proc.poll() is None, proc.stderr.read().decode()
                assert time.time() < deadline, "il server non risponde"
                time.sleep(0.2)
        assert set(fleet) == {"cars", "edges"}
        assert "Willy-Brandt" in json.load(urllib.request.urlopen(base + "/api/network", timeout=10))["name"]
        assert "DriveNow" in urllib.request.urlopen(base + "/", timeout=5).read().decode()
        # il controllo del workflow si aspetta esattamente questa risposta
        assert urllib.request.urlopen(base + "/api/admin", timeout=5).read() == b'{"locked": true}'
        req = urllib.request.Request(base + "/api/settings", data=b'{"speed": 5}', method="POST")
        try:
            urllib.request.urlopen(req, timeout=5)
            raise AssertionError("cursori aperti a tutti")
        except urllib.error.HTTPError as e:
            assert e.code == 401
        assert "/api/fleet" in DOCKERFILE.split("HEALTHCHECK", 1)[1]
    finally:
        proc.terminate()
        proc.wait(timeout=20)


def test_compose_e_workflow_per_il_cancello():
    # container «drivenow» (PREFIX e UPSTREAM drivenow:8000 di progetti/drivenow.conf in GateVM) sulla rete «web»
    assert re.search(r"^\s+container_name: drivenow$", COMPOSE, re.M)
    assert re.search(r"^\s+image: drivenow-", COMPOSE, re.M)
    assert re.search(r"^\s+networks: \[web\]$", COMPOSE, re.M)
    assert re.search(r"^\s+external: true$", COMPOSE, re.M)
    assert "EXPOSE 8000" in DOCKERFILE
    # il pacchetto per la VM contiene tutto quello che il Dockerfile copia, e il deploy parte quando cambia
    tar = re.search(r"tar -czf \S+ (?:--exclude=\S+ )*(.+)$", WORKFLOW, re.M).group(1).split()
    assert "deploy" in tar and "-r deploy/requirements.txt" in WORKFLOW
    for src in [*_copied(), "deploy"]:
        assert src in tar
        assert f"{src}/**" in WORKFLOW
    assert "APP: drivenow" in WORKFLOW
    # il codice dell'amministratore arriva al container e il controllo verifica che i cursori siano bloccati
    assert re.search(r"^\s+env_file: \.env$", COMPOSE, re.M)
    assert "DRIVENOW_ADMIN_TOKEN: ${{ secrets.DRIVENOW_ADMIN_TOKEN }}" in WORKFLOW
    assert "> deploy/.env" in WORKFLOW and '/api/admin' in WORKFLOW
    assert "VM_HOST: ${{ secrets.VM_HOST }}" in WORKFLOW


def test_pagina_su_github_pages():
    pages = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
    # ogni file della pagina va sul sito; config.js lo scrive tools/config_pages.py: prima la VM, poi Render
    for f in sorted(p.name for p in (ROOT / "web").iterdir() if p.is_file() and p.name != "config.js"):
        assert f"web/{f}" in pages, f
    assert "python3 tools/config_pages.py > _site/config.js" in pages
    assert "VM_HOST: ${{ secrets.VM_HOST }}" in pages
    index = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    assert index.index('src="config.js"') < index.index('src="app.js"')
    # il server sulla VM accetta la pagina di GitHub Pages
    assert re.search(r"^\s+DRIVENOW_ALLOWED_ORIGINS: https://lorenzomp7\.github\.io$", COMPOSE, re.M)
    # in locale config.js è vuoto: la pagina usa il server che la serve
    assert 'window.DRIVENOW_API = "";' in (ROOT / "web" / "config.js").read_text(encoding="utf-8")


def test_nota_privacy_e_script_dei_viaggi_sul_sito():
    # voce 80: nota con il contatto, linkata dalla pagina, e i file nuovi di web/ sul sito di GitHub Pages
    nota = (ROOT / "web" / "privacy.html").read_text(encoding="utf-8")
    assert "lorenzomainettipm@gmail.com" in nota
    for parola in ("pseudonimo", "300 m", "log", "aggregat"):
        assert parola in nota, parola
    nota = " ".join(nota.split())
    assert "i passaggi ai semafori dei primi e degli ultimi 300 m di ogni viaggio non vengono mai inviati" in nota
    assert "la posizione per il consiglio parte anche da lì" in nota
    assert "non ancora usata" not in nota                      # la pagina del guidatore la usa (voce 75)
    assert "coordinate GPS" in nota and "guida.html" in nota
    assert "non tiene lo stato del filtro" in nota
    assert "mappa stradale" in nota and "senza il percorso" in nota          # voce 76: le mappe delle zone
    index = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    assert 'href="privacy.html"' in index
    js = (ROOT / "web" / "privacy.js").read_text(encoding="utf-8")
    assert "crypto.getRandomValues" in js and "300" in js
    pages = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
    cp = re.search(r"^\s+cp (.+) _site/$", pages, re.M).group(1).split()
    assert {"web/privacy.html", "web/privacy.js"} <= set(cp)
    # il server li serve anche dalla VM: web/ e' copiata per intero
    assert "COPY web ./web" in DOCKERFILE


def test_pagina_guida_struttura_e_link():
    guida = (ROOT / "web" / "guida.html").read_text(encoding="utf-8")
    assert "<title>DriveNow · Guida</title>" in guida
    assert '<link rel="manifest" href="guida.webmanifest">' in guida
    assert guida.index('src="config.js"') < guida.index('src="privacy.js"') < guida.index('src="guida.js"')
    assert "Non toccare il telefono mentre guidi" in guida
    manifest = json.loads((ROOT / "web" / "guida.webmanifest").read_text(encoding="utf-8"))
    assert manifest["name"] == "DriveNow · Guida" and manifest["short_name"] == "DriveNow"
    assert manifest["start_url"] == "guida.html" and manifest["display"] == "standalone"
    assert manifest["background_color"] == manifest["theme_color"] == "#0d1117"
    assert manifest["icons"] == [{"src": "logo.svg", "sizes": "any", "type": "image/svg+xml"}]
    assert (ROOT / "web" / "logo.svg").read_text(encoding="utf-8").lstrip().startswith("<svg")
    assert 'href="guida.html"' in (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    assert 'href="guida.html"' in (ROOT / "web" / "privacy.html").read_text(encoding="utf-8")
    pages = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
    cp = re.search(r"^\s+cp (.+) _site/$", pages, re.M).group(1).split()
    assert {"web/guida.html", "web/guida.js", "web/guida.webmanifest", "web/logo.svg"} <= set(cp)


def test_pagina_guida_su_pages_con_cache_busting():
    pages = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
    sed = re.search(r'^\s+sed -i (".+") _site/guida\.html$', pages, re.M)
    assert sed, "pages.yml deve riscrivere _site/guida.html con ?v="
    for f in ("config.js", "privacy.js", "guida.js"):
        assert 's#src=\\"%s\\"#src=\\"%s?v=$v\\"#' % (f, f) in sed.group(1), f
        assert 'grep -q "%s?v=$v" _site/guida.html' % f in pages, f
    guida = (ROOT / "web" / "guida.html").read_text(encoding="utf-8")
    assert guida.index('src="config.js"') < guida.index('src="privacy.js"') < guida.index('src="guida.js"')


def test_compose_tetto_dei_guidatori_e_cpu():
    # voce 78: il tetto dei guidatori contemporanei si regola dall'ambiente; la simulazione si ferma senza spettatori
    assert re.search(r"^\s+DRIVENOW_GUIDA_MAX: \"?\d+\"?$", COMPOSE, re.M)
    assert re.search(r"^\s+cpus: 1$", COMPOSE, re.M)
    comment = COMPOSE.split("cpus: 1")[0].rstrip().splitlines()[-1]
    assert comment.lstrip().startswith("#") and "spettator" in comment
    # il Dockerfile non cambia: guida.py sta in drivenow/, gia' copiata per intero
    assert "COPY drivenow ./drivenow" in DOCKERFILE


def test_volume_dei_dati_per_l_archivio_dei_semafori():
    # voce 77: l'archivio sta su un volume della VM; senza volume (Render Free) non c'e' archivio
    assert re.search(r"^\s+volumes: \[\"?drivenow-data:/data\"?\]$", COMPOSE, re.M) or \
        re.search(r"^\s+- drivenow-data:/data$", COMPOSE, re.M)
    assert re.search(r"^volumes:\n\s+drivenow-data: \{\}$", COMPOSE, re.M)
    assert re.search(r"^\s+DRIVENOW_DATA_DIR: /data$", COMPOSE, re.M)
    assert re.search(r"^\s+DRIVENOW_TZ: Europe/Berlin$", COMPOSE, re.M)
    assert re.search(r"^\s+DRIVENOW_AMBURGO_LIVE: \"1\"$", COMPOSE, re.M)
    assert "niente volumi" not in COMPOSE
    # la cartella esiste e appartiene a nobody prima di USER: un volume nuovo ne prende proprieta' e permessi
    righe = DOCKERFILE.splitlines()
    i = next(n for n, r in enumerate(righe) if re.match(r"^RUN mkdir -p /data && chown nobody:nogroup /data$", r))
    assert i < next(n for n, r in enumerate(righe) if r.startswith("USER nobody"))
    # Render non ha disco: nessun archivio
    assert "DRIVENOW_DATA_DIR" not in (ROOT / "render.yaml").read_text(encoding="utf-8").replace("# ", "#").split("envVars:")[1]
    # il codice dell'archivio e' in drivenow/, copiata per intero
    assert (ROOT / "drivenow" / "signal_store.py").is_file() and "COPY drivenow ./drivenow" in DOCKERFILE


def test_progetto_firebase_dei_viaggi_dal_workflow_senza_valori_nel_codice():
    # voce 85: l'id del progetto Firebase arriva dalla variabile del repository, in modo facoltativo (il deploy non fallisce)
    assert "DRIVENOW_FIREBASE_PROJECT: ${{ vars.DRIVENOW_FIREBASE_PROJECT }}" in WORKFLOW
    assert ">> deploy/.env" in WORKFLOW and "exit 1" not in WORKFLOW.split("DRIVENOW_FIREBASE_PROJECT\" ]; then")[1].split("fi\n")[0]
    assert "DRIVENOW_FIREBASE_PROJECT" in COMPOSE and not re.search(r"DRIVENOW_FIREBASE_PROJECT:\s*\S", COMPOSE)   # nessun valore
    assert "DRIVENOW_FIREBASE_PROJECT" not in (ROOT / "render.yaml").read_text(encoding="utf-8")                  # Render: spento
    assert "COPY drivenow ./drivenow" in DOCKERFILE and (ROOT / "drivenow" / "trip_store.py").is_file()
    assert (ROOT / "drivenow" / "firebase_token.py").is_file()


def test_celle_sul_volume_esistente():
    # voce 76: le celle stanno nello stesso volume dell'archivio (/data/celle), mai in un secondo volume
    assert re.search(r"^\s+DRIVENOW_CELLE: \"1\"$", COMPOSE, re.M)
    assert re.search(r"^\s+DRIVENOW_CELLE_MAX_MB: \"\d+\"$", COMPOSE, re.M)
    assert len(re.findall(r"drivenow-data:/data", COMPOSE)) == 1
    assert len(re.findall(r"^volumes:$", COMPOSE, re.M)) == 1 and len(re.findall(r"^\s+volumes:", COMPOSE, re.M)) == 1
    assert "/data/celle" in COMPOSE                                       # il commento lo dice
    render = (ROOT / "render.yaml").read_text(encoding="utf-8")
    assert "DRIVENOW_CELLE" not in render.split("envVars:")[1]            # Render: celle spente
    assert "COPY drivenow ./drivenow" in DOCKERFILE
    assert (ROOT / "drivenow" / "cells.py").is_file() and (ROOT / "drivenow" / "fonti.py").is_file()


def test_le_rotte_scalate_avme_non_entrano_nella_repo_ne_nell_immagine():
    # routes_avme.rou.xml (circa 8 MB) si rigenera da avme.json e routes_dtv.rou.xml (voce 69): non si committa
    riga = "data/hamburg/*/routes_avme.rou.xml"
    assert riga in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert riga in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert "routes_avme" not in DOCKERFILE and "routes_avme" not in WORKFLOW
    # il server non legge la fonte AVME: non e' nel registro delle fonti automatiche
    for f in ("server.py", "fonti.py", "sources/__init__.py"):
        assert "hamburg_avme" not in (ROOT / "drivenow" / f).read_text(encoding="utf-8"), f
