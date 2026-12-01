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


if __name__ == '__main__':
    main()
    check_autopilot()
