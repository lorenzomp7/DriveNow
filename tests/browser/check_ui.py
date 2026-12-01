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


if __name__ == '__main__':
    main()
    check_autopilot()
    check_direction()
    check_stale()
