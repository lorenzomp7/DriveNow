"""Browser smoke checks against a real demo server; no AI/API key required."""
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
from playwright.sync_api import sync_playwright, expect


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
                assert not errors, errors
                print('PASS: live quality of the forecast in the panel')
            finally:
                browser.close()
    finally:
        runner._stop = True
        server.shutdown()
        server.server_close()


if __name__ == '__main__':
    main()
    check_autopilot()
    check_admin_lock()
    check_github_pages()
    check_failover()
    check_forecast_quality()
