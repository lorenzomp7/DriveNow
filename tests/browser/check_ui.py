"""Browser smoke checks against a real demo server; no AI/API key required."""
import json
import re
import os
import sys
import threading
from pathlib import Path
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from drivenow.network import demo_city
from drivenow.simulation import Simulation, SimConfig
from drivenow.server import Runner, make_handler
from drivenow.advisor import NextControl
from drivenow.glosa import Advice
from drivenow.simulation import vehicle_row
from playwright.sync_api import sync_playwright, expect

KMH = 1 / 3.6


def main():
    runner = Runner(Simulation(demo_city(), SimConfig(seed=1, penetration=1.0, demand=600)), speed=5)
    server = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(runner))
    server.daemon_threads = True
    runner.start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    errors = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=os.environ.get("DRIVENOW_CHROMIUM"))
            try:
                for width, height in [(1440, 900), (390, 844)]:
                    page = browser.new_page(viewport={'width': width, 'height': height})
                    page.on('pageerror', lambda error: errors.append(str(error)))
                    page.goto(f'http://127.0.0.1:{server.server_port}', wait_until='domcontentloaded')
                    expect(page.locator('#net-name')).not_to_have_text('…')
                    expect(page.locator('#live')).to_have_class(re.compile(r'\bon\b'))
                    expect(page.locator('#clock')).not_to_have_text('00:00', timeout=15000)
                    expect(page.locator('#veh-tag')).to_have_text('Segue DriveNow', timeout=15000)
                    expect(page.locator('#target')).not_to_have_text('—')
                    box = page.locator('#map').bounding_box()
                    assert box and box['width'] > 100 and box['height'] > 100
                    page.locator('#btn-fit').click()
                    expect(page.locator('#btn-follow')).to_have_attribute('aria-pressed', 'false')
                    page.locator('#btn-follow').click()
                    expect(page.locator('#btn-follow')).to_have_attribute('aria-pressed', 'true')
                    before = page.evaluate('selected')
                    page.locator('#btn-next').click()
                    page.wait_for_function('(old) => selected !== old', arg=before)
                    with page.expect_response(lambda r: '/api/settings' in r.url and r.request.method == 'POST') as response:
                        page.locator('[data-speed="2"]').click()
                    assert response.value.ok
                    expect(page.locator('[data-speed="2"]')).to_have_class('on')
                    for selector, value, payload in [('#pen', '75', {'penetration': .75}), ('#dem', '400', {'demand': 400})]:
                        with page.expect_response(lambda r: '/api/settings' in r.url and r.request.method == 'POST' and r.request.post_data_json == payload) as response:
                            page.locator(selector).evaluate("""(el, value) => {
                                el.value = value;
                                el.dispatchEvent(new Event('input', {bubbles: true}));
                                el.dispatchEvent(new Event('change', {bubbles: true}));
                            }""", value)
                        assert response.value.ok
                        assert response.value.request.post_data_json == payload
                    with runner.lock:
                        assert runner.world.cfg.penetration == .75
                        assert runner.world.cfg.demand == 400
                    # Panel texts for a light without data and for one beyond the activation distance
                    # (the selected car's row is patched and the panel redrawn in the same task).
                    panel = page.evaluate("""() => {
                        const out = {};
                        for (const [nk, kc] of [["unknown", 0], ["unknown", 4], ["far", 0]]) {
                            const v = frame.vehicles.find((r) => r[0] === selected);
                            v[7] = kc; v[9] = 30; v[11] = nk; v[12] = null; v[13] = 120;
                            updateHud();
                            out[nk + kc] = [document.querySelector('#kind').textContent,
                                            document.querySelector('#advice').textContent,
                                            document.querySelector('#next').textContent];
                        }
                        return out;
                    }""")
                    assert panel['unknown0'] == ['Semaforo senza dati',
                                                 'Semaforo senza dati tra 120 m: guida secondo il semaforo.',
                                                 'Semaforo senza dati · 120 m'], panel
                    assert panel['unknown4'][0] == 'Semaforo senza dati', panel
                    assert panel['unknown4'][1] == ('Semaforo senza dati tra 120 m: guida secondo il semaforo; '
                                                    'non superare 30 km/h.'), panel
                    assert panel['far0'][1] == 'Semaforo tra 120 m: guida normalmente, il consiglio parte più vicino.', panel
                    assert panel['far0'][2] == 'Semaforo · 120 m', panel
                    page.locator('#map').hover()
                    zoom = page.evaluate('view.s')
                    page.mouse.wheel(0, -200)
                    page.wait_for_function('(old) => view.s !== old', arg=zoom)
                    assert not errors, errors
                    page.close()
                    print(f'PASS: live map, vehicle, controls, zoom ({width}x{height})')
            finally:
                browser.close()
    finally:
        runner._stop = True
        server.shutdown()
        server.server_close()


def check_autopilot():
    """Self-driving cars: the panel says the car drives itself and what its sensors see."""
    cfg = SimConfig(seed=1, penetration=1.0, demand=600, autopilot=True, sensors='camera+radar', weather='fog')
    runner = Runner(Simulation(demo_city(), cfg), speed=5)
    server = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(runner))
    server.daemon_threads = True
    runner.start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    errors = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=os.environ.get("DRIVENOW_CHROMIUM"))
            try:
                page = browser.new_page(viewport={'width': 1440, 'height': 900})
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(f'http://127.0.0.1:{server.server_port}', wait_until='domcontentloaded')
                expect(page.locator('#veh-tag')).to_have_text('Guida da sola', timeout=15000)
                expect(page.locator('#sees-row')).to_be_visible()
                expect(page.locator('#legend-seen')).to_be_visible()
                # Some car sees another one ahead within a while.
                page.wait_for_function("""() => {
                    if (document.querySelector('#sees').textContent.startsWith('auto')) return true;
                    document.querySelector('#btn-next').click();
                    return false;
                }""", polling=700, timeout=60000)
                expect(page.locator('#sees')).to_contain_text('radar')
                assert not errors, errors
                print('PASS: self-driving car, what its sensors see')
            finally:
                browser.close()
    finally:
        runner._stop = True
        server.shutdown()
        server.server_close()


def check_admin_lock():
    """Public demo (token set): visitors watch, only the administrator changes the settings."""
    token = 'codice-di-prova-123456'
    runner = Runner(Simulation(demo_city(), SimConfig(seed=1, penetration=0.5, demand=240)), speed=1)
    server = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(runner, admin_token=token))
    server.daemon_threads = True
    runner.start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    errors = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=os.environ.get("DRIVENOW_CHROMIUM"))
            try:
                for width, height in [(1440, 900), (390, 844)]:
                    ctx = browser.new_context(viewport={'width': width, 'height': height})
                    page = ctx.new_page()
                    page.on('pageerror', lambda error: errors.append(str(error)))
                    url = f'http://127.0.0.1:{server.server_port}'
                    page.goto(url, wait_until='domcontentloaded')
                    expect(page.locator('#live')).to_have_class(re.compile(r'\bon\b'))
                    expect(page.locator('#admin')).to_be_visible()
                    expect(page.locator('#admin-note')).to_be_visible()
                    for sel in ['[data-speed="5"]', '#pen', '#dem']:
                        expect(page.locator(sel)).to_be_disabled()
                    page.locator('#admin-token').fill('sbagliato')
                    page.locator('#admin-form button').click()
                    expect(page.locator('#admin-error')).to_have_text('Codice sbagliato.')
                    expect(page.locator('[data-speed="5"]')).to_be_disabled()
                    assert runner.speed == 1
                    # a visitor sees the administrator's changes
                    other = ctx.browser.new_page(viewport={'width': width, 'height': height})
                    other.on('pageerror', lambda error: errors.append(str(error)))
                    other.goto(url, wait_until='domcontentloaded')
                    page.locator('#admin-token').fill(token)
                    page.locator('#admin-form button').click()
                    expect(page.locator('[data-speed="5"]')).to_be_enabled()
                    expect(page.locator('#admin-form')).to_be_hidden()
                    with page.expect_response(lambda r: '/api/settings' in r.url and r.request.post_data_json == {'speed': 5}) as response:
                        page.locator('[data-speed="5"]').click()
                    assert response.value.status == 204 and runner.speed == 5
                    expect(other.locator('[data-speed="5"]')).to_have_class('on')
                    expect(other.locator('[data-speed="5"]')).to_be_disabled()
                    with page.expect_response(lambda r: '/api/settings' in r.url and r.request.post_data_json == {'speed': 1}):
                        page.locator('[data-speed="1"]').click()
                    # the code stays in this browser after a reload, and «Esci» forgets it
                    page.reload(wait_until='domcontentloaded')
                    expect(page.locator('[data-speed="2"]')).to_be_enabled()
                    page.locator('#admin-out').click()
                    expect(page.locator('[data-speed="2"]')).to_be_disabled()
                    assert page.evaluate('localStorage.getItem("drivenow:admin")') is None
                    assert not errors, errors
                    other.close()
                    ctx.close()
                    print(f'PASS: settings locked to the administrator ({width}x{height})')
            finally:
                browser.close()
    finally:
        runner._stop = True
        server.shutdown()
        server.server_close()


def check_github_pages():
    """The page on another site (GitHub Pages) with config.js pointing at the server: map, stream and
    administrator's code across origins (CORS)."""
    import functools
    import shutil
    import tempfile
    from http.server import SimpleHTTPRequestHandler

    token = 'codice-di-prova-123456'
    site = tempfile.mkdtemp(prefix='drivenow-pages-')
    for f in ('index.html', 'app.js', 'style.css'):
        shutil.copy(Path(__file__).resolve().parents[2] / 'web' / f, site)
    pages = ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(SimpleHTTPRequestHandler, directory=site))
    pages.daemon_threads = True
    threading.Thread(target=pages.serve_forever, daemon=True).start()
    origin = f'http://127.0.0.1:{pages.server_port}'
    runner = Runner(Simulation(demo_city(), SimConfig(seed=1)), speed=1)
    api = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(runner, admin_token=token, allowed_origins=[origin]))
    api.daemon_threads = True
    runner.start()
    threading.Thread(target=api.serve_forever, daemon=True).start()
    Path(site, 'config.js').write_text(f'window.DRIVENOW_API = "http://127.0.0.1:{api.server_port}/";\n')
    errors = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=os.environ.get("DRIVENOW_CHROMIUM"))
            try:
                for width, height in [(1440, 900), (390, 844)]:
                    page = browser.new_page(viewport={'width': width, 'height': height})
                    page.on('pageerror', lambda error: errors.append(str(error)))
                    page.on('console', lambda m: m.type == 'error' and errors.append(m.text))
                    page.goto(origin + '/index.html', wait_until='domcontentloaded')
                    expect(page.locator('#net-name')).not_to_have_text('…')
                    expect(page.locator('#live')).to_have_class(re.compile(r'\bon\b'))
                    expect(page.locator('#clock')).not_to_have_text('00:00', timeout=15000)
                    expect(page.locator('[data-speed="5"]')).to_be_disabled()
                    page.locator('#admin-token').fill(token)
                    page.locator('#admin-form button').click()
                    expect(page.locator('[data-speed="5"]')).to_be_enabled()
                    with page.expect_response(lambda r: '/api/settings' in r.url and r.request.post_data_json == {'speed': 5}) as response:
                        page.locator('[data-speed="5"]').click()
                    assert response.value.status == 204 and runner.speed == 5
                    page.locator('#admin-out').click()
                    runner.apply({'speed': 1})
                    assert not errors, errors
                    page.close()
                    print(f'PASS: page on another site (GitHub Pages) uses the server ({width}x{height})')
            finally:
                browser.close()
    finally:
        runner._stop = True
        api.shutdown()
        api.server_close()
        pages.shutdown()
        pages.server_close()
        shutil.rmtree(site, ignore_errors=True)


def check_failover():
    """GitHub Pages with VM and Render (config.js of tools/config_pages.py): the VM stops → the page moves to Render
    with the administrator's code still working; the VM comes back → the page goes back to the VM. Real servers in
    their own processes, so that stopping the «VM» closes its live streams as a real outage would."""
    import functools
    import json
    import shutil
    import socket
    import subprocess
    import tempfile
    import time
    from http.server import SimpleHTTPRequestHandler

    root = Path(__file__).resolve().parents[2]
    token = 'codice-di-prova-123456'
    site = tempfile.mkdtemp(prefix='drivenow-failover-')
    for f in ('index.html', 'app.js', 'style.css'):
        shutil.copy(root / 'web' / f, site)
    pages = ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(SimpleHTTPRequestHandler, directory=site))
    pages.daemon_threads = True
    threading.Thread(target=pages.serve_forever, daemon=True).start()
    origin = f'http://127.0.0.1:{pages.server_port}'

    def free_port():
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            return s.getsockname()[1]

    def serve(port):
        env = dict(os.environ, DRIVENOW_ADMIN_TOKEN=token, DRIVENOW_ALLOWED_ORIGINS=origin, PYTHONUNBUFFERED='1')
        proc = subprocess.Popen([sys.executable, '-m', 'drivenow.server', '--host', '127.0.0.1', '--port', str(port),
                                 '--speed', '5'], cwd=root, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                with socket.create_connection(('127.0.0.1', port), timeout=0.2):
                    return proc
            except OSError:
                time.sleep(0.1)
        proc.kill()
        raise RuntimeError(f'server on {port} did not start')

    vm_port, render_port = free_port(), free_port()
    servers = [{'url': f'http://127.0.0.1:{vm_port}', 'name': 'VM Oracle', 'sleeps': False},
               {'url': f'http://127.0.0.1:{render_port}', 'name': 'Render', 'sleeps': True}]
    # recheck of the VM and silence of the stream shortened from 5 min and 20 s, so the check lasts seconds
    Path(site, 'config.js').write_text(f'window.DRIVENOW_APIS = {json.dumps(servers)};\n'
                                       'window.DRIVENOW_API = window.DRIVENOW_APIS[0].url;\n'
                                       'window.DRIVENOW_RECHECK_MS = 3000; window.DRIVENOW_STALL_MS = 4000;\n')
    procs = {'vm': serve(vm_port), 'render': serve(render_port)}
    errors = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=os.environ.get("DRIVENOW_CHROMIUM"))
            try:
                page = browser.new_page(viewport={'width': 1440, 'height': 900})
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(origin + '/index.html', wait_until='domcontentloaded')
                expect(page.locator('#server-long')).to_have_text('Server: VM Oracle', timeout=15000)
                expect(page.locator('#live')).to_have_class(re.compile(r'\bon\b'))
                page.locator('#admin-token').fill(token)
                page.locator('#admin-form button').click()
                expect(page.locator('[data-speed="2"]')).to_be_enabled()
                # the VM stops: the page moves to Render, live again, and the administrator still changes it
                procs['vm'].kill()
                procs['vm'].wait()
                expect(page.locator('#server-long')).to_have_text('Server di riserva (Render): la VM non risponde',
                                                             timeout=40000)
                expect(page.locator('#server')).to_have_class(re.compile(r'\bbackup\b'))
                expect(page.locator('#server-short')).to_have_text('Riserva: Render')
                expect(page.locator('#live')).to_have_class(re.compile(r'\bon\b'), timeout=15000)
                clock = page.locator('#clock').text_content()
                expect(page.locator('#clock')).not_to_have_text(clock, timeout=15000)
                expect(page.locator('[data-speed="2"]')).to_be_enabled()
                with page.expect_response(lambda r: r.url.startswith(servers[1]['url'] + '/api/settings')
                                          and r.request.post_data_json == {'speed': 2}) as response:
                    page.locator('[data-speed="2"]').click()
                assert response.value.status == 204
                # the VM comes back: the page goes back to it by itself
                procs['vm'] = serve(vm_port)
                expect(page.locator('#server-long')).to_have_text('Server: VM Oracle', timeout=30000)
                expect(page.locator('#live')).to_have_class(re.compile(r'\bon\b'), timeout=15000)
                assert page.evaluate('localStorage.getItem("drivenow:admin")') == token
                page.close()
                # a page opened while the VM is down goes straight to Render
                procs['vm'].kill()
                procs['vm'].wait()
                page = browser.new_page(viewport={'width': 390, 'height': 844})
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(origin + '/index.html', wait_until='domcontentloaded')
                expect(page.locator('#server-long')).to_have_text('Server di riserva (Render): la VM non risponde',
                                                             timeout=40000)
                expect(page.locator('#live')).to_have_class(re.compile(r'\bon\b'), timeout=15000)
                expect(page.locator('#net-name')).not_to_have_text('…')
                # on a phone only the short text shows
                expect(page.locator('#server-short')).to_be_visible()
                expect(page.locator('#server-long')).to_be_hidden()
                # both down: the badge does not claim a server; the VM comes back: the page finds it
                procs['render'].kill()
                procs['render'].wait()
                expect(page.locator('#server-short')).to_have_text('Connessione…', timeout=40000)
                expect(page.locator('#live')).not_to_have_class(re.compile(r'\bon\b'))
                procs['vm'] = serve(vm_port)
                expect(page.locator('#server-short')).to_have_text('VM', timeout=40000)
                expect(page.locator('#live')).to_have_class(re.compile(r'\bon\b'), timeout=15000)
                assert not errors, errors
                page.close()
                print('PASS: VM down → Render, VM back → VM, page opened with the VM down → Render, both down → VM back')
            finally:
                browser.close()
    finally:
        for proc in procs.values():
            proc.kill()
        pages.shutdown()
        pages.server_close()
        shutil.rmtree(site, ignore_errors=True)


def check_forecast_quality():
    """Recorded lights (Hamburg) send the live quality of their forecast: the panel shows it."""
    runner = Runner(Simulation(demo_city(), SimConfig(seed=1, penetration=1.0, demand=600)), speed=5)
    server = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(runner))
    server.daemon_threads = True
    runner.start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    errors = []
    inject = """(q) => {
        for (const groups of Object.values(frame.signals)) for (const g of Object.values(groups)) g[4] = q;
        updateHud(); draw();
        return document.querySelector('#light').textContent;
    }"""
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=os.environ.get("DRIVENOW_CHROMIUM"))
            try:
                page = browser.new_page(viewport={'width': 1440, 'height': 900})
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(f'http://127.0.0.1:{server.server_port}', wait_until='domcontentloaded')
                expect(page.locator('#target')).not_to_have_text('—', timeout=15000)
                page.wait_for_function("""() => {
                    if (document.querySelector('#light').textContent !== '—') return true;
                    document.querySelector('#btn-next').click();
                    return false;
                }""", polling=700, timeout=60000)
                assert 'previsione' not in page.locator('#light').text_content()   # the demo has plans, no quality
                assert 'affidabile al 93%' in page.evaluate(inject, 0.93)
                assert 'troppo incerta' in page.evaluate(inject, 0.3)
                # N°12: the age of the datum (sixth element of the group) shows from 1 s on.
                set_age = """(age) => {
                    for (const groups of Object.values(frame.signals)) for (const g of Object.values(groups)) g[5] = age;
                    updateHud(); draw();
                    return document.querySelector('#light').textContent;
                }"""
                assert 'Dato di 8 s fa' in page.evaluate(set_age, 8)
                assert 'Dato di' not in page.evaluate(set_age, 0)
                assert 'Dato di' not in page.evaluate(set_age, None)
                assert not errors, errors
                print('PASS: live quality and age of the forecast in the panel')
            finally:
                browser.close()
    finally:
        runner._stop = True
        server.shutdown()
        server.server_close()


def _serve(runner):
    server = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(runner))
    server.daemon_threads = True
    runner.start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _stop(runner, server):
    runner._stop = True
    server.shutdown()
    server.server_close()


def check_direction():
    """Punto 5: the panel says whether to speed up, keep, lift off or wait, from the car's own speed.

    The stream is cut and frames are injected, so the speed of the car is the one we choose."""
    sim = Simulation(demo_city(), SimConfig(seed=1, penetration=1.0, demand=0))
    runner = Runner(sim, speed=0)
    server = _serve(runner)
    net = sim.net
    base = sim.snapshot()
    nc = NextControl('signal', 'J00', 120.0, 'EW', lights=[('J00', 'EW', 120.0, 'W0>J00')])

    def frame(v_kmh, adv, notes=()):
        if notes:
            adv = Advice(adv.kind, adv.low, adv.high, adv.target, notes=list(notes))
        f = dict(base)
        f['vehicles'] = [vehicle_row(net, 'x', 'W0>J00', 60.0, v_kmh * KMH, True, adv, nc) + [None]]
        return f

    slow = Advice('slow', 30 * KMH, 45 * KMH, 38 * KMH)
    errors = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=os.environ.get("DRIVENOW_CHROMIUM"))
            try:
                page = browser.new_page(viewport={'width': 1440, 'height': 900})
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.route('**/api/stream', lambda route: route.abort())
                page.goto(f'http://127.0.0.1:{server.server_port}/?stale_grey=600&stale_hide=1200&dir_hold=0',
                          wait_until='domcontentloaded')
                expect(page.locator('#net-name')).not_to_have_text('…')
                show = 'f => { selected = "x"; showFrame(f); }'
                page.evaluate(show, frame(15, slow))
                expect(page.locator('#kind')).to_have_text(re.compile(r'^Accelera fino a 38 km/h'))
                expect(page.locator('#dir-icon')).to_have_text('↑')
                said = page.locator('#kind').text_content() + page.locator('#advice').text_content()
                assert 'scendi' not in said, said
                page.evaluate(show, frame(38, slow))
                expect(page.locator('#kind')).to_have_text('Velocità giusta')
                page.evaluate(show, frame(50, slow))
                expect(page.locator('#kind')).to_have_text(re.compile(r'^Alza il piede fino a 38 km/h'))
                page.evaluate(show, frame(40, Advice('stop', None, None, None)))
                expect(page.locator('#kind')).to_have_text(re.compile(r'^Il verde non si prende'))
                # A standing or creeping car in a queue: never «Accelera», never «scendi».
                for v in (0, 3):
                    page.evaluate(show, frame(v, slow))
                    expect(page.locator('#kind')).to_have_text('In coda: riparti con calma')
                    said = page.locator('#kind').text_content() + page.locator('#advice').text_content()
                    assert 'scendi' not in said and 'Accelera' not in said, (v, said)
                    assert 'riparte' in said, said
                # Advice on windows that are only probable: never a promise of the green.
                page.evaluate(show, frame(15, slow, notes=['uncertain:J00']))
                expect(page.locator('#kind')).to_have_text('Stima del verde incerta')
                said = page.locator('#kind').text_content() + page.locator('#advice').text_content()
                assert 'Accelera' not in said and 'arrivi col verde' not in said and 'scendi' not in said, said
                page.close()
                # Without dir_hold=0 a new direction must last 1 s before it shows (no flicker).
                page = browser.new_page(viewport={'width': 1440, 'height': 900})
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.route('**/api/stream', lambda route: route.abort())
                page.goto(f'http://127.0.0.1:{server.server_port}/?stale_grey=600&stale_hide=1200',
                          wait_until='domcontentloaded')
                expect(page.locator('#net-name')).not_to_have_text('…')
                page.evaluate(show, frame(38, slow))
                expect(page.locator('#kind')).to_have_text('Velocità giusta')
                page.evaluate(show, frame(15, slow))
                expect(page.locator('#kind')).to_have_text('Velocità giusta')   # held
                page.wait_for_timeout(1100)
                page.evaluate(show, frame(15, slow))
                expect(page.locator('#kind')).to_have_text(re.compile(r'^Accelera fino a 38 km/h'))
                page.evaluate(show, frame(15, Advice('stop', None, None, None)))
                expect(page.locator('#kind')).to_have_text(re.compile(r'^Il verde non si prende'))  # at once
                # Safety directions show at once even with the hold: only a move to «Accelera» or
                # «Velocità giusta» waits. Each check right after a single frame, no waiting.
                def back_to_accelerate():
                    page.evaluate(show, frame(15, slow))
                    page.wait_for_timeout(1100)
                    page.evaluate(show, frame(15, slow))
                    expect(page.locator('#kind')).to_have_text(re.compile(r'^Accelera'))
                for v, notes, want in [(0, (), 'In coda: riparti con calma'),
                                       (15, ('uncertain:J00',), 'Stima del verde incerta'),
                                       (50, (), re.compile(r'^Alza il piede')),
                                       (3, (), 'In coda: riparti con calma')]:
                    back_to_accelerate()
                    page.evaluate(show, frame(v, slow, notes=notes))
                    assert page.locator('#kind').text_content() != '' and \
                        not page.locator('#kind').text_content().startswith('Accelera'), (v, notes)
                    expect(page.locator('#kind')).to_have_text(want, timeout=100)
                page.close()
                # A zebra crossing ahead: no direction texts, the crossing text stays.
                page = browser.new_page(viewport={'width': 1440, 'height': 900})
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.route('**/api/stream', lambda route: route.abort())
                page.goto(f'http://127.0.0.1:{server.server_port}/?stale_grey=600&stale_hide=1200&dir_hold=0',
                          wait_until='domcontentloaded')
                expect(page.locator('#net-name')).not_to_have_text('…')
                zebra = NextControl('crossing', 'J00', 60.0, '')
                for v in (0, 15, 38, 50):
                    f = dict(base)
                    f['vehicles'] = [vehicle_row(net, 'x', 'W0>J00', 60.0, v * KMH, True, slow, zebra) + [None]]
                    page.evaluate(show, f)
                    expect(page.locator('#advice')).to_have_text(re.compile(r'^Strisce pedonali tra 60 m: non accelerare'))
                    said = page.locator('#kind').text_content() + page.locator('#advice').text_content()
                    for bad in ('col verde', 'riparti', 'Accelera', 'Velocità giusta', 'Alza il piede fino'):
                        assert bad not in said, (v, said)
                    assert page.locator('#dir-icon').text_content() == '', v
                assert not errors, errors
                print('PASS: direction of the advice (accelera / mantieni / rallenta / aspetta)')
            finally:
                browser.close()
    finally:
        _stop(runner, server)


def check_stale():
    """Punto 50: when frames stop, the advice turns grey after 2 s and is hidden after 5 s;
    it comes back with the next frame. Holding the runner's lock stops new frames."""
    import time
    runner = Runner(Simulation(demo_city(), SimConfig(seed=1, penetration=1.0, demand=600)), speed=5)
    server = _serve(runner)
    errors = []
    held = False
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=os.environ.get("DRIVENOW_CHROMIUM"))
            try:
                page = browser.new_page(viewport={'width': 1440, 'height': 900})
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(f'http://127.0.0.1:{server.server_port}', wait_until='domcontentloaded')
                expect(page.locator('#veh-tag')).to_have_text('Segue DriveNow', timeout=15000)
                expect(page.locator('#target')).not_to_have_text('—', timeout=15000)
                hud = page.locator('#hud')
                runner.lock.acquire(); held = True
                t0 = time.monotonic()
                page.wait_for_timeout(1000)
                expect(hud).not_to_have_class(re.compile(r'\bstale\b'), timeout=100)
                expect(hud).to_have_class(re.compile(r'\bstale\b'), timeout=3000)
                assert time.monotonic() - t0 >= 1.5
                expect(page.locator('#kind')).to_have_text('Collegamento perso')
                expect(page.locator('#live')).not_to_have_class(re.compile(r'\bon\b'))
                expect(hud).to_have_attribute('data-reason', 'stale', timeout=4000)
                assert time.monotonic() - t0 >= 4.5
                expect(page.locator('#target')).to_have_text('—')
                expect(page.locator('#next')).to_have_text('—')
                expect(page.locator('#advice')).to_contain_text('nascosto')
                runner.lock.release(); held = False
                expect(hud).not_to_have_class(re.compile(r'\bstale\b'), timeout=3000)
                expect(page.locator('#target')).not_to_have_text('—', timeout=3000)
                expect(page.locator('#kind')).not_to_have_text('Collegamento perso')
                assert page.locator('#hud').get_attribute('data-reason') is None
                # Thresholds from the address: never below 1.5 s (the heartbeat is 1 s);
                # with only stale_grey the advice hides at max(grey, 5) s.
                for query, grey, hide in [('stale_grey=0.2&stale_hide=0.3', 1500, 1500),
                                          ('stale_grey=3', 3000, 5000), ('stale_grey=7', 7000, 7000),
                                          ('stale_grey=x', 2000, 5000)]:
                    page.goto(f'http://127.0.0.1:{server.server_port}/?{query}', wait_until='domcontentloaded')
                    got = page.evaluate('[STALE.greyMs, STALE.hideMs]')
                    assert got == [grey, hide], (query, got)
                assert not errors, errors
                print('PASS: stale advice (grey after 2 s, hidden after 5 s, back on the next frame)')
            finally:
                browser.close()
    finally:
        if held:
            runner.lock.release()
        _stop(runner, server)


def check_privacy():
    """Voce 80: la nota privacy e' linkata dalla pagina; ogni viaggio ha un pseudonimo nuovo; un viaggio intero
    inviato dalla pagina (web/privacy.js, passaggi con 300 m di ritardo) non lascia in coda passaggi entro 300 m
    da partenza e arrivo. L'orologio del server e' finto: 6 s per richiesta (un campione ogni 10 m) e il tempo
    del passaggio e' T0 + 0,6 s per metro, cosi' ogni intervallo di 60 s della coda corrisponde a 100 m."""
    import itertools
    from drivenow.guida import Guida

    t0 = 1_200_000
    net = demo_city()
    edge = next(e for e in net.edges.values() if net.nodes[e.to_node].kind == 'signal')
    clock = itertools.count(t0, 6)
    guida = Guida(net, None, 50, now=lambda: float(next(clock)))
    runner = Runner(Simulation(net, SimConfig(seed=1)), speed=1)
    server = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(runner, guida=guida))
    server.daemon_threads = True
    runner.start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{server.server_port}'
    errors = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=os.environ.get("DRIVENOW_CHROMIUM"))
            try:
                page = browser.new_page(viewport={'width': 1440, 'height': 900})
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(base, wait_until='domcontentloaded')
                page.locator('a[href="privacy.html"]').click()
                expect(page.locator('body')).to_contain_text('lorenzomainettipm@gmail.com')
                page.add_script_tag(url=base + '/privacy.js')
                trip = """async ([edge, node, t0]) => {
                    const v = DriveNowPrivacy.nuovoViaggio(DriveNowPrivacy.inviaAlServer);
                    const orologio = Date.now;
                    for (let m = 0; m <= 2000; m += 10) {
                        // l'orologio del telefono coincide con quello (finto) del server: ora_invio non sposta i passaggi
                        Date.now = () => (t0 + (m * 6) / 10) * 1000;
                        const r = await v.campione({edge, pos: 50, v: 10, metri: m,
                            passaggio: (m > 0 && m % 100 === 0) ? {nodo: node, accesso: edge} : null, t: t0 + (m * 6) / 10});
                        if (!r.ok) return 'HTTP ' + r.status + ' a ' + m + ' m';
                    }
                    Date.now = orologio;
                    v.fine();
                    return v.pseudonimo;
                }"""
                first = page.evaluate(trip, [edge.id, edge.to_node, t0])
                assert re.fullmatch(r'[0-9a-f]{32}', first), first
                second = page.evaluate('DriveNowPrivacy.nuovoViaggio(() => {}).pseudonimo')
                assert second != first and re.fullmatch(r'[0-9a-f]{32}', second), (first, second)
                metri = sorted((a['secondo'] - t0) * 10 // 6 for a in guida.coda)
                assert metri == list(range(300, 1701, 100)), metri   # niente entro 300 m da partenza e arrivo
                assert all(a['conteggio'] == 1 for a in guida.coda)
                assert first not in repr(list(guida.coda))
                assert not errors, errors
                print('PASS: privacy (nota linkata, pseudonimo nuovo a ogni viaggio, niente passaggi entro 300 m da partenza e arrivo)')
            finally:
                browser.close()
    finally:
        _stop(runner, server)


# ---------------------------------------------------------------------------------------------------------------
# Voce 75: la pagina Guida (web/guida.html). La geolocalizzazione, il Wake Lock e la rete di fetch sono finti nella
# pagina (add_init_script), l'orologio e' quello di page.clock: un «secondo» di viaggio costa un run_for(1000), non
# un secondo vero. Il server e' quello vero, sulla rete Willy-Brandt (con coordinate) e un orologio finto.

GUIDA_INIT = """
(() => {
  const watchers = new Map(); let nextId = 0;
  window.__geo = { watches: 0, cleared: 0, opts: null };
  window.__wake = { requests: 0, released: 0, refuse: false };
  window.__req = []; window.__resp = [];
  Object.defineProperty(navigator, 'geolocation', { configurable: true, value: {
    watchPosition(ok, err, opts) { nextId += 1; watchers.set(nextId, { ok, err }); window.__geo.watches += 1;
                                   window.__geo.opts = opts; return nextId; },
    clearWatch(id) { watchers.delete(id); window.__geo.cleared += 1; },
    getCurrentPosition() {} } });
  window.__push = (lat, lon, acc, speed, heading) => {
    const p = { coords: { latitude: lat, longitude: lon, accuracy: acc, speed, heading }, timestamp: Date.now() };
    for (const w of watchers.values()) w.ok(p);
  };
  window.__fail = (code) => { for (const w of watchers.values()) w.err({ code, message: 'finto' }); };
  Object.defineProperty(navigator, 'wakeLock', { configurable: true, value: {
    request: async () => { if (window.__wake.refuse) throw new Error('refused'); window.__wake.requests += 1;
                           return { release: async () => { window.__wake.released += 1; } }; } } });
  const f = window.fetch.bind(window);
  window.fetch = (u, o) => {
    if (String(u).includes('/api/guida')) {
      window.__req.push({ t: Date.now(), body: JSON.parse(o.body) });
      const p = f(u, o);
      p.then((r) => r.clone().json().then((j) => window.__resp.push({ status: r.status, json: j }),
                                         () => window.__resp.push({ status: r.status, json: null })),
             () => window.__resp.push({ status: 0, json: null }));
      return p;
    }
    return f(u, o);
  };
})();
"""

WB_NET = Path(__file__).resolve().parents[2] / 'data' / 'hamburg' / 'willy-brandt'


def _wb():
    import xml.etree.ElementTree as ET
    from drivenow.network import load_sumo_net
    from drivenow.matching import Abbinatore, Proiezione
    net = load_sumo_net(str(WB_NET / 'corridor.net.xml'))
    return net, Proiezione(net.geo), Abbinatore(net), ET


def _percorso_willy_brandt(net, ET):
    """Il percorso di routes.rou.xml con il tratto piu' lungo sulla Willy-Brandt-Strasse: lista di edge che parte da li'."""
    best = None
    for veh in ET.parse(str(WB_NET / 'routes.rou.xml')).getroot().iter('vehicle'):
        edges = veh.find('route').attrib['edges'].split()
        if any(e not in net.edges for e in edges):
            continue
        cur, start = 0.0, 0
        for i, e in enumerate(edges):
            if 'Willy-Brandt' in net.edges[e].name:
                cur += net.edges[e].length
                if cur == net.edges[e].length:
                    start = i
                if best is None or cur > best[0]:
                    best = (cur, edges[start:])
            else:
                cur = 0.0
    return best[1]


def _punti(net, proj, percorso, metri=700.0, passo=10.0):
    """(lat, lon, edge, pos, rotta, nel_giunto) ogni ``passo`` metri lungo il percorso, per i primi ``metri``. Fra la
    fine di una strada e l'inizio della successiva (il giunto, che nella rete non ha una strada) l'auto va in linea
    retta, come la vera: la velocita' resta quella; li' edge e pos sono quelli della fine della strada che si lascia."""
    import math
    out, D, base = [], 0.0, 0.0
    for k, eid in enumerate(percorso):
        e = net.edges[eid]
        while D - base < e.length and D < metri:
            x, y, h = net.point_at(eid, D - base)
            lon, lat = proj.lonlat(x, y)
            out.append((lat, lon, eid, D - base, math.degrees(-h + math.pi / 2) % 360, False))
            D += passo
        base += e.length
        if k + 1 < len(percorso):
            (x0, y0), (x1, y1) = e.shape[-1], net.edges[percorso[k + 1]].shape[0]
            gap = math.hypot(x1 - x0, y1 - y0)
            rotta = math.degrees(math.atan2(x1 - x0, y1 - y0)) % 360
            while D - base < gap and D < metri:
                f = (D - base) / gap if gap else 0.0
                lon, lat = proj.lonlat(x0 + f * (x1 - x0), y0 + f * (y1 - y0))
                out.append((lat, lon, eid, e.length, rotta, True))
                D += passo
            base += gap
        if D >= metri:
            break
    return out


def _guida_server(net, tempi=None):
    """Server vero, rete Willy-Brandt per la Guida, orologio finto di 1 s a richiesta."""
    import itertools
    from drivenow.guida import Guida
    clock = itertools.count(1_700_000_000, 1)
    guida = Guida(net, tempi, 100, now=lambda: float(next(clock)))
    runner = Runner(Simulation(demo_city(), SimConfig(seed=1)), speed=1)
    server = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(runner, guida=guida))
    server.daemon_threads = True
    runner.start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return runner, server, guida, f'http://127.0.0.1:{server.server_port}'


def _guida_page(browser, base, viewport=None):
    page = browser.new_page(viewport=viewport or {'width': 390, 'height': 844})
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.add_init_script(GUIDA_INIT)
    page.clock.install(time=1_700_000_000)
    page.goto(base + '/guida.html', wait_until='domcontentloaded')
    return page, errors


def _passo(page, lat, lon, acc=8, speed=None, heading=None):
    """Un secondo di viaggio: la posizione arriva, passa un secondo, aspetta la risposta del server."""
    n = page.evaluate('window.__resp.length')
    page.evaluate('([a, b, c, d, e]) => window.__push(a, b, c, d, e)', [lat, lon, acc, speed, heading])
    page.clock.run_for(1000)
    page.wait_for_function('n => window.__resp.length > n', arg=n)
    return page.evaluate('window.__resp[window.__resp.length - 1]')


def _atteso(j):
    """Cio' che il pannello deve mostrare per la risposta ``j`` (le regole di DriveNowGuida.pannello)."""
    def r(x):
        return str(int(x + 0.5))
    nessuno = dict(msg='Nessun consiglio', vel='—', fascia='—', sem='—', dist='—', sec='—')
    if j['abbinamento'] != 'certo':
        return nessuno
    if j['semaforo'] is None:
        return {**nessuno, 'msg': 'Nessun semaforo davanti'}
    dist = r(j['semaforo']['distanza']) + ' m'
    if j['affidabilita'] == 'nessuna' or j['consiglio']['target'] is None:
        return {**nessuno, 'msg': 'Semaforo non conosciuto', 'sem': 'Semaforo avanti', 'dist': dist,
                'sec': 'semaforo non conosciuto'}
    f = j['fascia']
    fascia = r(f['low']) + '–' + r(f['high']) if f['low'] is not None and f['high'] is not None else '—'
    return dict(msg='Velocità consigliata', vel=r(j['consiglio']['target']), fascia=fascia,
                sem='Semaforo avanti', dist=dist, sec=(r(j['secondi']) + ' s') if j['secondi'] is not None else 'semaforo non conosciuto')


def _schermo(page):
    t = lambda sel: page.locator(sel).inner_text().strip()
    return dict(msg=t('#messaggio'), vel=t('#velocita'), fascia=t('#fascia'), sem=t('#semaforo'), dist=t('#distanza'),
                sec=t('#secondi'))


def check_guida_pagina():
    """La pagina Guida: manifest, titolo, logo, avviso fisso (prima, durante e dopo il viaggio), niente scorrimento
    orizzontale a 390x844."""
    net, proj, ab, ET = _wb()
    runner, server, guida, base = _guida_server(net)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=os.environ.get("DRIVENOW_CHROMIUM"))
            try:
                page, errors = _guida_page(browser, base)
                assert page.title() == 'DriveNow · Guida', page.title()
                assert page.locator('link[rel="manifest"]').get_attribute('href') == 'guida.webmanifest'
                r = page.request.get(base + '/guida.webmanifest')
                assert r.ok and r.headers['content-type'].startswith('application/manifest+json'), r.headers
                m = r.json()
                assert m['name'] == 'DriveNow · Guida' and m['short_name'] == 'DriveNow'
                assert m['icons'][0]['src'] == 'logo.svg'
                logo = page.request.get(base + '/logo.svg')
                assert logo.ok and logo.headers['content-type'].startswith('image/svg+xml')
                avviso = page.locator('#avviso')
                sc = lambda: page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
                expect(avviso).to_be_visible()
                expect(avviso).to_contain_text('Non toccare il telefono mentre guidi')
                assert sc()
                page.locator('#inizia').click()
                page.evaluate('window.__push(53.5491, 9.9902, 8, null, null)')
                expect(page.locator('#pannello')).to_be_visible()
                expect(avviso).to_be_visible()
                assert sc()
                assert page.evaluate('window.__wake.requests') == 1
                page.locator('#fine').click()
                expect(page.locator('#inizia')).to_be_visible()
                expect(avviso).to_be_visible()
                assert sc()
                assert not errors, errors
                print('PASS: guida pagina (manifest, titolo, logo, avviso sempre visibile, 390x844 senza scorrimento)')
            finally:
                browser.close()
    finally:
        _stop(runner, server)


def check_guida_percorso_willy_brandt():
    """Un percorso di routes.rou.xml lungo la Willy-Brandt-Strasse, una posizione al secondo, convertita in lat/lon.
    Per ogni risposta: lo schermo mostra la risposta e il semaforo e' quello dell'Advisor per la posizione vera (entro
    15 m) oppure «nessun consiglio». Senza i tempi dei semafori «semaforo non conosciuto», mai una velocita'; con
    tempi finti numeri in km/h."""
    import re as _re
    net, proj, ab, ET = _wb()
    percorso = _percorso_willy_brandt(net, ET)
    punti = _punti(net, proj, percorso, metri=600.0)
    for etichetta, tempi in (('senza tempi', None),
                             ('con tempi finti', lambda edge, nxt, t: ([(t - 1, t + 3600)], 'g'))):
        runner, server, guida, base = _guida_server(net, tempi)
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(executable_path=os.environ.get("DRIVENOW_CHROMIUM"))
                try:
                    page, errors = _guida_page(browser, base)
                    page.locator('#inizia').click()
                    certi = 0
                    for i, (lat, lon, eid, pos, rotta, giunto) in enumerate(punti):
                        # il GPS dice velocita' e rotta ogni due campioni, l'altra meta' li lascia calcolare alla pagina
                        gps = (10.0, rotta) if i % 2 else (None, None)
                        risp = _passo(page, lat, lon, 8, *gps)
                        assert risp['status'] == 200, risp
                        j = risp['json']
                        att = _atteso(j)
                        expect(page.locator('#messaggio')).to_have_text(att['msg'])
                        assert _schermo(page) == {k: v for k, v in att.items()}, (i, _schermo(page), att)
                        vero, dvero = ab.prossimo_semaforo(eid, pos)
                        if j['abbinamento'] == 'certo':
                            certi += 1
                            # dentro un giunto e a meno di 30 m dalla linea il rumore e il filtro la fanno passare:
                            # non c'e' un semaforo «vero» da confrontare
                            if not giunto and not (dvero is not None and dvero < 30):
                                if vero is None:
                                    assert j['semaforo'] is None, (i, j['semaforo'])
                                else:
                                    assert j['semaforo'] is not None and j['semaforo']['nodo'] == vero, (i, j['semaforo'], vero)
                                    assert abs(j['semaforo']['distanza'] - dvero) <= 15, (i, j['semaforo'], dvero)
                        else:
                            assert att['vel'] == '—' and att['msg'] == 'Nessun consiglio'
                        if tempi is None:
                            assert j['consiglio']['target'] is None and att['vel'] == '—'
                        elif j['abbinamento'] == 'certo' and j['semaforo'] is not None:
                            assert att['vel'].isdigit(), att
                            assert att['sec'].endswith(' s') or j['secondi'] is None, att
                    assert certi >= len(punti) // 3, (etichetta, certi, len(punti))
                    reqs = page.evaluate('window.__req')
                    assert len(reqs) == len(punti), (len(reqs), len(punti))
                    for q in reqs:
                        b = q['body']
                        assert _re.fullmatch(r'[0-9a-f]{32}', b['p']), b
                        assert all(k in b for k in ('lat', 'lon', 'v', 'dir', 'prec')) and 'edge' not in b, b
                        assert len(json.dumps(b)) <= 1024
                    gaps = [(b['t'] - a['t']) for a, b in zip(reqs, reqs[1:])]
                    assert all(1000 <= g <= 2000 for g in gaps), gaps
                    assert page.evaluate('window.__wake.requests') == 1
                    assert not errors, errors
                    print(f'PASS: guida percorso Willy-Brandt {etichetta} ({len(punti)} posizioni, {certi} con consiglio)')
                finally:
                    browser.close()
        finally:
            _stop(runner, server)


def check_guida_posizione_negata():
    """Posizione negata: istruzioni visibili e nessuna POST /api/guida."""
    net, proj, ab, ET = _wb()
    runner, server, guida, base = _guida_server(net)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=os.environ.get("DRIVENOW_CHROMIUM"))
            try:
                page, errors = _guida_page(browser, base)
                page.locator('#inizia').click()
                page.evaluate('window.__fail(1)')                      # PERMISSION_DENIED
                expect(page.locator('#negata')).to_be_visible()
                expect(page.locator('#negata')).to_contain_text('Chrome su Android')
                expect(page.locator('#negata')).to_contain_text('Safari su iPhone')
                expect(page.locator('#avviso')).to_be_visible()
                page.clock.run_for(5000)
                assert page.evaluate('window.__req.length') == 0
                assert guida.attivi == {}
                assert not errors, errors
                print('PASS: guida posizione negata (istruzioni, nessuna richiesta al server)')
            finally:
                browser.close()
    finally:
        _stop(runner, server)


def check_guida_rete_assente():
    """Dopo consigli validi la rete cade: entro un invio «nessun consiglio» e nessun valore vecchio nel pannello.
    Poi una risposta lenta (oltre 1,5 s), poi la rete torna: consiglio nuovo."""
    net, proj, ab, ET = _wb()
    punti = _punti(net, proj, _percorso_willy_brandt(net, ET), metri=900.0)
    runner, server, guida, base = _guida_server(net, lambda edge, nxt, t: ([(t - 1, t + 3600)], 'g'))
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=os.environ.get("DRIVENOW_CHROMIUM"))
            try:
                page, errors = _guida_page(browser, base)
                page.locator('#inizia').click()
                i, buono = 0, None
                while buono is None:                                   # fino a un consiglio con velocita'
                    lat, lon, _, _, rotta, _ = punti[i]
                    j = _passo(page, lat, lon, 8, 10.0, rotta)['json']
                    if j['abbinamento'] == 'certo' and j['semaforo'] is not None and j['consiglio']['target'] is not None:
                        buono = j
                    i += 1
                    assert i < len(punti) - 6, 'nessun consiglio con velocita\' lungo il percorso'
                expect(page.locator('#velocita')).to_have_text(_atteso(buono)['vel'])
                vecchi = _atteso(buono)
                # 1. rete assente
                page.route('**/api/guida', lambda route: route.abort())
                lat, lon, _, _, rotta, _ = punti[i]
                n = page.evaluate('window.__resp.length')
                page.evaluate('([a, b, c, d]) => window.__push(a, b, 8, c, d)', [lat, lon, 10.0, rotta])
                page.clock.run_for(1000)
                page.wait_for_function('n => window.__resp.length > n', arg=n)
                expect(page.locator('#messaggio')).to_have_text('Nessun consiglio')
                assert _schermo(page) == {'msg': 'Nessun consiglio', 'vel': '—', 'fascia': '—', 'sem': '—', 'dist': '—', 'sec': '—'}
                testo = page.locator('#pannello').inner_text()
                for k in ('vel', 'dist', 'sec'):
                    assert vecchi[k] not in testo, (k, vecchi[k], testo)
                page.unroute_all()
                # 2. risposta lenta: la richiesta resta appesa, dopo 1,5 s la pagina la annulla
                appese = []
                page.route('**/api/guida', lambda route: appese.append(route))
                lat, lon, _, _, rotta, _ = punti[i + 1]
                prima = page.evaluate('window.__req.length')
                page.evaluate('([a, b, c, d]) => window.__push(a, b, 8, c, d)', [lat, lon, 10.0, rotta])
                page.clock.run_for(1000)
                page.wait_for_function('n => window.__req.length > n', arg=prima)    # la richiesta e' partita
                assert len(appese) == 1                                          # la richiesta e' appesa sul server finto
                page.clock.run_for(1600)                                         # oltre 1,5 s: la pagina la annulla
                page.wait_for_function('window.__resp[window.__resp.length - 1].status === 0')
                expect(page.locator('#messaggio')).to_have_text('Nessun consiglio')
                assert _schermo(page)['vel'] == '—'
                for r in appese:
                    try:
                        r.abort()
                    except Exception:
                        pass
                page.unroute_all(behavior='ignoreErrors')
                # 3. la rete torna: consiglio nuovo, mai il vecchio
                lat, lon, _, _, rotta, _ = punti[i + 2]
                j = _passo(page, lat, lon, 8, 10.0, rotta)['json']
                att = _atteso(j)
                expect(page.locator('#messaggio')).to_have_text(att['msg'])
                assert _schermo(page) == att
                assert not errors, errors
                print('PASS: guida rete assente (nessun consiglio, nessun valore vecchio, risposta lenta annullata, consiglio nuovo al ritorno)')
            finally:
                browser.close()
    finally:
        _stop(runner, server)


def check_guida_nuovo_viaggio():
    """Doppio tocco su «Inizia»: un solo watchPosition. «Fine»: ascolto, Wake Lock e pannello azzerati. Nuovo viaggio:
    pseudonimo diverso."""
    net, proj, ab, ET = _wb()
    punti = _punti(net, proj, _percorso_willy_brandt(net, ET), metri=100.0)
    runner, server, guida, base = _guida_server(net)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=os.environ.get("DRIVENOW_CHROMIUM"))
            try:
                page, errors = _guida_page(browser, base)
                page.locator('#inizia').dblclick()
                assert page.evaluate('window.__geo.watches') == 1
                lat, lon, _, _, rotta, _ = punti[0]
                _passo(page, lat, lon, 8, 10.0, rotta)
                primo = page.evaluate('window.__req[0].body.p')
                page.locator('#fine').click()
                expect(page.locator('#inizia')).to_be_visible()
                expect(page.locator('#pannello')).to_be_hidden()
                assert page.evaluate('window.__geo.cleared') == 1
                assert page.evaluate('window.__wake.released') == 1
                n = page.evaluate('window.__req.length')
                page.clock.run_for(5000)
                assert page.evaluate('window.__req.length') == n          # fermo: nessuna richiesta
                page.locator('#inizia').click()
                lat, lon, _, _, rotta, _ = punti[1]
                _passo(page, lat, lon, 8, 10.0, rotta)
                secondo = page.evaluate('window.__req[window.__req.length - 1].body.p')
                assert re.fullmatch(r'[0-9a-f]{32}', primo) and re.fullmatch(r'[0-9a-f]{32}', secondo)
                assert primo != secondo, (primo, secondo)
                assert page.evaluate('window.__geo.watches') == 2
                assert not errors, errors
                print('PASS: guida nuovo viaggio (un solo watch, Fine pulisce tutto, pseudonimo nuovo)')
            finally:
                browser.close()
    finally:
        _stop(runner, server)


if __name__ == '__main__':
    main()
    check_autopilot()
    check_admin_lock()
    check_github_pages()
    check_failover()
    check_forecast_quality()
    check_direction()
    check_stale()
    check_privacy()
    check_guida_pagina()
    check_guida_percorso_willy_brandt()
    check_guida_posizione_negata()
    check_guida_rete_assente()
    check_guida_nuovo_viaggio()
