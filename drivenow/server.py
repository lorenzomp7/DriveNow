"""Live map server: runs a world in real time and streams it to the browser.

    python -m drivenow.server                         # demo town, built-in simulation
    python -m drivenow.server --net data/sumo/2_2_intersections.net.xml
    python -m drivenow.server --sumo --net data/sumo/3_3_intersections.net.xml
    python -m drivenow.server --hamburg               # real map and real traffic lights (Gärtnerstraße)
    python -m drivenow.server --hamburg willy-brandt
    python -m drivenow.server --autopilot --sensors camera+radar --weather fog   # cars that drive themselves

Then open http://localhost:8000. Only the Python standard library is needed
(plus SUMO and TraCI for ``--sumo``).

Endpoints:
  GET  /api/network   network geometry, sent once
  GET  /api/stream    Server-Sent Events: vehicles and lights 5 times a
                      second, the speed map once a second; a frame at least
                      once a second (``heartbeat``) even when the world is
                      paused, so the page can tell a lost link from a pause
  GET  /api/admin     {"locked": true} when the settings need the administrator token
  POST /api/settings  {"speed": 2, "penetration": 0.5, "demand": 300}; with the environment variable
                      DRIVENOW_ADMIN_TOKEN set (the public demo on the VM) only requests with the
                      header X-Admin-Token equal to it change them, the others get 401
The page can also be served from another site (GitHub Pages): DRIVENOW_ALLOWED_ORIGINS lists the
origins, comma separated, allowed to read the API and the stream and to send the settings (CORS).
  GET  /api/status    {"guidatori": active drivers, "celle": map cells ready in memory (voce 76), "risposta_ms": {"p50", "p95", "n"},
                       "viaggi": {"lotti_ricevuti", "lotti_in_coda", "punti_in_archivio", "spazio_mb"} or null}
  POST /api/guida     {"p": "pseudonym", "edge": "...", "pos": 12.5, "v": 8.3} or, from a phone,
                      {"p", "lat", "lon", "v", "dir", "prec", "stato"?}: advice for a real driver
                      (guida.py, matching.py), answered at once; the position is not kept in the fleet
  POST /api/viaggi    a gzip batch of points of a piece of a trip, only with a Firebase ID token obtained after sign-in
                      (header Authorization: Bearer; checked and never kept): trip_store.py, docs/viaggi.md
  GET  /api/dati/semafori?bbox=ovest,sud,est,nord  and  GET /api/dati/traffico?bbox=...: derived data only (green windows of
                      the lights, average speed per road), public, no key, cache 60 s, at most 30 requests a minute per
                      address, boxes up to 5 km a side (api_dati.py, docs/api-dati.md)
  POST /api/report    {"car": "pseudonym", "edge": "...", "pos": 12.5, "v": 8.3}: a phone's
                      position into the fleet database (fleet.py); GET /api/fleet counts it
"""

from __future__ import annotations

import argparse
import hmac
import json
import math
import os
import shutil
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional

from .api_dati import DatiRicavati, ip_cliente
from .fleet import FleetDB
from .guida import Guida, guida_max_da_env
from .network import demo_city, load_sumo_net
from .simulation import SimConfig, Simulation, static_network
from .trip_store import LETTURA_S, LOTTO_MAX_BYTE, LottoTroppoGrande, Ricezione, decomprimi

GUIDA_BODY_MAX = 1024     # bytes of a /api/guida request
GUIDA_LETTURA_S = 2.0     # s to read the whole body that Content-Length announces (total, not per read)
WEB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")


class Runner:
    """Advances a world in (scaled) real time on a background thread."""

    def __init__(self, world, speed: float = 1.0, restart_every: float = 0.0, factory=None,
                 heartbeat: float = 1.0, ferma_senza_spettatori: bool = False) -> None:
        """``restart_every`` > 0 with ``factory(penetration)``: when the world's clock reaches it, the
        world is closed and a new one starts from the beginning with the same settings (a recorded
        scenario such as Hamburg covers one hour only)."""
        self.world = world
        self.speed = speed
        self.restart_every = restart_every
        self.factory = factory
        self.restarts = 0
        # s: longest time without a frame, even when the world does not move (speed 0).
        # The page greys the advice after 2 s without frames (punto 50).
        self.heartbeat = heartbeat
        # Punto 78.4: with True the loop sleeps (no CPU) while no /api/stream is open and starts
        # again at the first one. False (default): it always runs, as the tests expect.
        self.ferma_senza_spettatori = ferma_senza_spettatori
        self._spettatori = 0
        self._spettatori_lock = threading.Lock()
        self._acceso = threading.Event()
        if not ferma_senza_spettatori:
            self._acceso.set()
        self._thread: Optional[threading.Thread] = None
        self.lock = threading.Lock()
        self.frame: Optional[str] = None
        self.field: Optional[str] = None
        self.version = 0
        self._stop = False
        self.static = json.dumps(static_network(world.net))
        # What phones on the road report (the demo's own cars are simulated, not in here).
        self.fleet = FleetDB({e.id: e.length for e in world.net.edges.values()}, ttl=10.0)
        # The fleet has its own lock: /api/fleet (the health check on Render) and /api/report must not wait
        # while the simulation holds ``lock`` for up to 200 steps, which on a tenth of a CPU takes seconds.
        self.fleet_lock = threading.Lock()

    @property
    def spettatori(self) -> int:
        return self._spettatori

    def spettatore(self, delta: int) -> None:
        """A live stream opened (+1) or closed (-1)."""
        with self._spettatori_lock:
            self._spettatori = max(self._spettatori + delta, 0)
            if self._spettatori > 0 or not self.ferma_senza_spettatori:
                self._acceso.set()
            else:
                self._acceso.clear()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        dt = getattr(self.world, "dt", None) or self.world.cfg.dt
        last = time.monotonic()
        budget = 0.0
        last_field = -10.0
        last_frame = -10.0
        while not self._stop:
            if not self._acceso.is_set():
                # nobody is watching: sleep, and on waking do not catch up the time that passed
                self._acceso.wait(0.5)
                if self._acceso.is_set():
                    last = time.monotonic()
                    budget = 0.0
                    last_frame = -10.0
                continue
            now = time.monotonic()
            budget += (now - last) * self.speed
            last = now
            steps = 0
            with self.lock:
                while budget >= dt and steps < 200:
                    self.world.step()
                    budget -= dt
                    steps += 1
                if (steps and now - last_frame >= 0.2) or now - last_frame >= self.heartbeat:
                    last_frame = now
                    snap = self.world.snapshot()
                    snap["speed"] = self.speed
                    snap["penetration"] = self._penetration()
                    snap["demand"] = self._demand()
                    self.frame = json.dumps(snap, separators=(",", ":"))
                    if now - last_field >= 1.0:
                        last_field = now
                        fld = self.world.advisor.speed_field(self.world.t, self.world.occupancy())
                        self.field = json.dumps({"t": round(self.world.t, 1), "field": fld}, separators=(",", ":"))
                    self.version += 1
            if budget > dt * 400:  # fell far behind: do not try to catch up
                budget = 0.0
            if self.factory is not None and self.restart_every > 0 and self.world.t >= self.restart_every:
                self._restart()
                last = time.monotonic()
                budget = 0.0
                dt = getattr(self.world, "dt", None) or self.world.cfg.dt
            time.sleep(0.01)

    def _restart(self) -> None:
        # The old world is closed first: a SUMO world keeps its TraCI label, the new one reuses it.
        with self.lock:
            old, penetration = self.world, self._penetration()
        close = getattr(old, "close", None)
        if close is not None:
            close()
        tmp = getattr(old, "_tmp", None)
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
        new = self.factory(penetration)
        with self.lock:
            self.world = new
            self.restarts += 1

    def _penetration(self) -> float:
        w = self.world
        return w.cfg.penetration if hasattr(w, "cfg") else w.penetration

    def _demand(self) -> Optional[float]:
        w = self.world
        return w.cfg.demand if hasattr(w, "cfg") else None

    def apply(self, settings: dict) -> None:
        with self.lock:
            if "speed" in settings:
                self.speed = min(max(float(settings["speed"]), 0.0), 20.0)
            w = self.world
            if "penetration" in settings:
                p = min(max(float(settings["penetration"]), 0.0), 1.0)
                if hasattr(w, "cfg"):
                    w.cfg.penetration = p
                else:
                    w.penetration = p
            if "demand" in settings and hasattr(w, "cfg"):
                w.cfg.demand = min(max(float(settings["demand"]), 0.0), 900.0)


def make_handler(runner: Runner, admin_token: Optional[str] = None, allowed_origins=(), guida: Optional[Guida] = None,
                 viaggi: Optional[Ricezione] = None, dati: Optional[DatiRicavati] = None):
    """``admin_token``: if set, only requests carrying it in X-Admin-Token change the settings.
    ``allowed_origins``: other sites (e.g. https://lorenzomp7.github.io) whose pages may use the API.
    ``viaggi``: the reception of the phones' trips (voce 85); without it ``/api/viaggi`` answers 503.
    ``dati``: the public derived data (voce 86); without it ``/api/dati/*`` answers 503."""
    origins = tuple(allowed_origins)
    # advice for real drivers (guida.py): its own advisor and lock, never the demo's
    guida = guida or Guida(runner.world.net, None, guida_max_da_env())

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # quiet
            pass

        def handle(self) -> None:
            # A client that leaves before the answer (a page closed, a health check that gave up) is not
            # a server error: without this the server printed a «Broken pipe» traceback for each one.
            try:
                super().handle()
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True

        def _cors(self) -> None:
            self.send_header("Vary", "Origin")
            origin = self.headers.get("Origin")
            if origin and origin in origins:
                self.send_header("Access-Control-Allow-Origin", origin)

        def _send(self, code: int, body: bytes, ctype: str, extra=None) -> None:
            extra = extra or {}
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            if "Cache-Control" not in extra:
                self.send_header("Cache-Control", "no-store")
            for k, v in extra.items():
                self.send_header(k, v)
            if "Access-Control-Allow-Origin" in extra:        # the public data already carry theirs: never two
                self.send_header("Vary", "Origin")
            else:
                self._cors()
            self.end_headers()
            self.wfile.write(body)

        def do_OPTIONS(self) -> None:
            # preflight of a page on another allowed site: the administrator's code is a custom header
            self.send_response(204)
            self._cors()
            if self.headers.get("Origin") in origins:
                self.send_header("Access-Control-Allow-Methods", "GET, POST")
                self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Admin-Token, Authorization")
                self.send_header("Access-Control-Max-Age", "600")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            if path == "/api/network":
                return self._send(200, runner.static.encode(), "application/json")
            if path == "/api/stream":
                return self._stream()
            if path == "/api/admin":
                return self._send(200, json.dumps({"locked": admin_token is not None}).encode(),
                                  "application/json")
            if path == "/api/status":
                stato = dict(guida.stato())
                stato["viaggi"] = viaggi.stato() if viaggi is not None else None      # numbers in memory, no database read
                return self._send(200, json.dumps(stato).encode(), "application/json")
            if path in ("/api/dati/traffico", "/api/dati/semafori"):
                return self._dati(path)
            if path == "/api/fleet":
                with runner.fleet_lock:
                    occ = runner.fleet.occupancy(time.time())
                    body = {"cars": len(runner.fleet.cars), "edges": len(occ)}
                return self._send(200, json.dumps(body).encode(), "application/json")
            if path == "/":
                path = "/index.html"
            file = os.path.normpath(os.path.join(WEB_DIR, path.lstrip("/")))
            if not file.startswith(WEB_DIR) or not os.path.isfile(file):
                return self._send(404, b"not found", "text/plain")
            ctype = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                     ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml",
                     ".webmanifest": "application/manifest+json"}.get(os.path.splitext(file)[1],
                                                                                    "application/octet-stream")
            with open(file, "rb") as f:
                self._send(200, f.read(), ctype)

        def _dati(self, path: str) -> None:
            if dati is None:
                return self._send(503, json.dumps({"errore": "dati non disponibili su questo server"}).encode(),
                                  "application/json")
            codice, corpo, intestazioni = dati.rispondi(
                path.rsplit("/", 1)[1], self.path.partition("?")[2],
                ip_cliente(self.client_address[0], self.headers.get("X-Forwarded-For")))
            ctype = intestazioni.pop("Content-Type")
            self._send(codice, corpo, ctype, intestazioni)

        def do_POST(self) -> None:
            if self.path == "/api/report":
                return self._report()
            if self.path == "/api/guida":
                return self._guida()
            if self.path == "/api/viaggi":
                return self._viaggi()
            if self.path != "/api/settings":
                return self._send(404, b"not found", "text/plain")
            if admin_token is not None:
                given = self.headers.get("X-Admin-Token", "")
                if not hmac.compare_digest(given.encode(), admin_token.encode()):
                    return self._send(401, b"administrator only", "text/plain")
            n = int(self.headers.get("Content-Length", "0") or 0)
            try:
                runner.apply(json.loads(self.rfile.read(min(n, 4096)) or b"{}"))
            except (ValueError, TypeError):
                return self._send(400, b"bad settings", "text/plain")
            self._send(204, b"", "text/plain")

        def _report(self) -> None:
            n = int(self.headers.get("Content-Length", "0") or 0)
            try:
                r = json.loads(self.rfile.read(min(n, 4096)) or b"{}")
                car, edge = str(r["car"])[:64], str(r["edge"])
                pos, v = float(r["pos"]), float(r["v"])
            except (ValueError, TypeError, KeyError):
                return self._send(400, b"bad report", "text/plain")
            length = runner.fleet.lengths.get(edge)
            if length is None or not (math.isfinite(pos) and math.isfinite(v)) or not 0 <= v < 70:
                return self._send(400, b"bad report", "text/plain")
            with runner.fleet_lock:
                runner.fleet.report(car, time.time(), edge, min(max(pos, 0.0), length), v)
            self._send(204, b"", "text/plain")

        def _guida(self) -> None:
            # The size is checked before reading: a body that is too big is never read.
            try:
                n = int(self.headers.get("Content-Length", ""))
            except ValueError:
                n = -1
            if n < 0:
                return self._send(400, b"bad request", "text/plain")
            if n > GUIDA_BODY_MAX:
                self.close_connection = True
                return self._send(413, b"body too large", "text/plain")
            try:
                # One deadline for the WHOLE body: a client that sends a byte every so often (each read would
                # re-arm a per-read timeout) is cut at GUIDA_LETTURA_S, whatever Content-Length says.
                fine = time.monotonic() + GUIDA_LETTURA_S
                raw = b""
                while len(raw) < n:
                    resto = fine - time.monotonic()
                    if resto <= 0:
                        raise ValueError("body too slow")
                    self.connection.settimeout(resto)
                    pezzo = self.rfile.read1(n - len(raw))
                    if not pezzo:
                        raise ValueError("short body")
                    raw += pezzo
                body = json.loads(raw)
            except (ValueError, TypeError, OSError):
                self.close_connection = True
                return self._send(400, b"bad request", "text/plain")
            code, answer = guida.rispondi(body)
            if answer is None:
                return self._send(code, b"too many requests" if code == 429 else b"bad request", "text/plain")
            try:
                data = json.dumps(answer, allow_nan=False).encode()
            except ValueError:               # a non-finite number must never go out as invalid JSON
                return self._send(500, b"internal error", "text/plain")
            self._send(code, data, "application/json")

        def _viaggi(self) -> None:
            """A batch of a trip (voce 85). The cheapest checks come first and the body is read only when it is needed. The
            token is checked and dropped: it is never stored, logged or kept in a variable beyond this call."""
            self.close_connection = True              # a body that was not read must not be taken for the next request
            if viaggi is None or not viaggi.configurato():
                return self._send(503, b"non configurato", "text/plain")
            try:
                n = int(self.headers.get("Content-Length", ""))
            except ValueError:
                n = -1
            if n <= 0:
                return self._send(400, b"bad request", "text/plain")
            if n > LOTTO_MAX_BYTE:
                return self._send(413, b"body too large", "text/plain")
            auth = self.headers.get("Authorization", "")
            if not auth.startswith("Bearer ") or len(auth) <= 7:
                return self._send(401, b"unauthorized", "text/plain", {"WWW-Authenticate": "Bearer"})
            codice, sub = viaggi.autorizza(auth[7:].strip())
            if codice == 401:
                return self._send(401, b"unauthorized", "text/plain", {"WWW-Authenticate": "Bearer"})
            if codice != 200:
                return self._send(503, b"keys not available", "text/plain", {"Retry-After": "60"})
            attesa = viaggi.limite.consenti(sub)
            del sub
            if attesa is not None:
                return self._send(429, b"too many requests", "text/plain", {"Retry-After": str(attesa)})
            if self.headers.get("Content-Encoding", "").strip().lower() != "gzip":
                return self._send(400, b"bad request", "text/plain")
            try:
                fine = time.monotonic() + LETTURA_S         # one deadline for the whole body
                raw = b""
                while len(raw) < n:
                    resto = fine - time.monotonic()
                    if resto <= 0:
                        raise ValueError("body too slow")
                    self.connection.settimeout(resto)
                    pezzo = self.rfile.read1(n - len(raw))
                    if not pezzo:
                        raise ValueError("short body")
                    raw += pezzo
                corpo = json.loads(decomprimi(raw))
            except LottoTroppoGrande:
                return self._send(413, b"body too large", "text/plain")
            except (ValueError, TypeError, OSError, RecursionError):
                return self._send(400, b"bad request", "text/plain")
            code, risposta = viaggi.ricevi(corpo)
            if risposta is None:
                extra = {"Retry-After": "60"} if code == 503 else None
                return self._send(code, b"bad request" if code == 400 else b"try later", "text/plain", extra)
            self._send(code, json.dumps(risposta).encode(), "application/json")

        def _stream(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self._cors()
            self.end_headers()
            seen = -1
            sent_field = None
            runner.spettatore(+1)
            try:
                while True:
                    if runner.version != seen and runner.frame:
                        seen = runner.version
                        msg = f"event: frame\ndata: {runner.frame}\n\n"
                        if runner.field is not sent_field and runner.field:
                            sent_field = runner.field
                            msg += f"event: field\ndata: {runner.field}\n\n"
                        self.wfile.write(msg.encode())
                        self.wfile.flush()
                    time.sleep(0.05)
            except (BrokenPipeError, ConnectionResetError):
                return
            finally:
                runner.spettatore(-1)

    Handler.admin_token = admin_token
    Handler.allowed_origins = origins
    return Handler


# Cars waiting at each entry of the built-in simulation (Piano N°6): the server runs without end,
# so beyond this many a blocked entry drops new cars (counted in Simulation.rejected).
ENTRY_QUEUE_MAX = 50


def build_world(args):
    if args.hamburg:
        from .hamburg.world import HamburgWorld

        return HamburgWorld(scenario=args.hamburg, penetration=args.penetration, forecast=args.forecast,
                            seed=args.seed, gui=args.gui, predictor=args.predictor)
    if args.sumo:
        from .sumo_world import SumoWorld

        if not args.net:
            raise SystemExit("--sumo needs --net path/to/file.net.xml")
        return SumoWorld(args.net, demand=args.demand, penetration=args.penetration, seed=args.seed,
                         duration=args.duration, gui=args.gui)
    net = load_sumo_net(args.net) if args.net else demo_city()
    return Simulation(net, SimConfig(demand=args.demand, penetration=args.penetration, seed=args.seed,
                                     autopilot=args.autopilot, sensors=args.sensors, weather=args.weather,
                                     light_timing=not args.no_light_timing, double_parking=args.double_parking,
                                     pedestrians=args.pedestrians, entry_queue_max=ENTRY_QUEUE_MAX,
                                     control=getattr(args, "control", "fixed")))


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="DriveNow live speed map")
    ap.add_argument("--net", help="SUMO .net.xml network (default: the demo town)")
    ap.add_argument("--sumo", action="store_true", help="run the traffic in SUMO through TraCI")
    ap.add_argument("--hamburg", nargs="?", const="gaertnerstrasse", default=None, metavar="SCENARIO",
                    help="real Hamburg corridor: gaertnerstrasse (default) or willy-brandt (needs SUMO)")
    ap.add_argument("--forecast", choices=["predict", "oracle"], default="predict",
                    help="with --hamburg: forecast the lights from the past, or use the recorded future")
    ap.add_argument("--predictor", choices=["profile", "cluster"], default="profile",
                    help="with --hamburg: forecast from all recent cycles, or from the group of similar cycles")
    ap.add_argument("--gui", action="store_true", help="with --sumo, open sumo-gui as well")
    ap.add_argument("--restart-every", type=float, default=0.0, metavar="SECONDS",
                    help="start the scenario again from the beginning when its clock reaches SECONDS "
                         "(--hamburg covers one recorded hour: 3600), keeping speed and share of DriveNow cars")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--speed", type=float, default=1.0, help="simulation speed, 1 = real time")
    ap.add_argument("--demand", type=float, default=240.0, help="vehicles per hour per entry road")
    ap.add_argument("--penetration", type=float, default=0.5, help="share of DriveNow vehicles, 0-1")
    ap.add_argument("--duration", type=float, default=7200.0, help="with --sumo, seconds of traffic to generate")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--autopilot", action="store_true",
                    help="built-in simulation: DriveNow cars drive themselves from their own sensors")
    ap.add_argument("--sensors", default="camera+radar",
                    choices=["perfect", "radar", "camera", "camera+radar", "camera+radar+lidar"],
                    help="with --autopilot: the sensors each car has")
    ap.add_argument("--weather", default="clear", choices=["clear", "night", "rain", "fog"])
    ap.add_argument("--no-light-timing", action="store_true",
                    help="with --autopilot: the lights' timings are not known, only the camera reads them")
    ap.add_argument("--double-parking", type=float, default=0.0, metavar="N",
                    help="built-in simulation: N cars an hour stop in the lane for 15-40 s")
    ap.add_argument("--pedestrians", type=float, default=0.0, metavar="N",
                    help="built-in simulation: N people an hour at each zebra crossing (one mid-street)")
    ap.add_argument("--control", default="fixed", choices=["fixed", "maxpressure", "longest"],
                    help="built-in simulation: who sets the lights: the fixed plans (default), Max Pressure or "
                         "the longest queue (every light with two or more greens decides every 5 s)")
    args = ap.parse_args(argv)
    if args.control != "fixed" and (args.sumo or args.hamburg):
        ap.error("--control other than fixed is only for the built-in simulation (not with --sumo or --hamburg)")

    def factory(penetration: float):
        again = argparse.Namespace(**vars(args))
        again.penetration = penetration
        return build_world(again)

    runner = Runner(build_world(args), speed=args.speed, restart_every=args.restart_every,
                    factory=factory if args.restart_every > 0 else None, ferma_senza_spettatori=True)
    runner.start()
    # Archive of the lights' timings (voce 77): only with DRIVENOW_DATA_DIR (the volume of the VM); without it, or when it
    # cannot be opened, every light stays unknown, as before. One owner process (a lock file).
    archivio = viaggi = elaboratore = None
    fermo_live = threading.Event()
    data_dir = os.environ.get("DRIVENOW_DATA_DIR", "").strip()
    if data_dir:
        from .signal_store import SignalStore
        archivio = SignalStore.apri(data_dir)
    # Cells of about 2 x 2 km built from OpenStreetMap around drivers outside the base network (voce 76) and the free
    # traffic sources that cover them (voce 81): only with DRIVENOW_CELLE=1 (the VM). Off: nothing asks Overpass.
    celle = fonti = None
    if os.environ.get("DRIVENOW_CELLE", "").strip() == "1":
        from .cells import Celle
        from .fonti import LettoreFonti
        celle = Celle.da_env(data_dir or None, archivio.tempi if archivio is not None else None)
        celle.avvia_thread()
        fonti = LettoreFonti(celle)
        fonti.avvia_thread()
    guida = Guida(runner.world.net, archivio.tempi if archivio is not None else None, guida_max_da_env(), celle=celle)
    if archivio is not None:
        from .probe import ProbeLearner
        from .signal_store import consuma_coda
        from .trip_store import ProbeBloccato
        # one learner for the two threads that feed it (the passages of /api/guida and the trips), with a lock of its own
        probe, net = ProbeBloccato(ProbeLearner()), runner.world.net
        archivio.avvia_thread(prima=lambda: consuma_coda(guida, probe))
        viaggi, elaboratore = _apri_viaggi(data_dir, archivio, net, probe)
        if args.hamburg and os.environ.get("DRIVENOW_AMBURGO_LIVE", "").strip() == "1":
            _avvia_amburgo(archivio, net, args.hamburg, fermo_live)
    admin_token = os.environ.get("DRIVENOW_ADMIN_TOKEN", "").strip() or None
    allowed = tuple(o.strip().rstrip("/") for o in os.environ.get("DRIVENOW_ALLOWED_ORIGINS", "").split(",") if o.strip())
    dati = DatiRicavati(runner.world.net, archivio, elaboratore.archivio if elaboratore is not None else None)
    server = ThreadingHTTPServer((args.host, args.port),
                                 make_handler(runner, admin_token=admin_token, allowed_origins=allowed, guida=guida,
                                              viaggi=viaggi, dati=dati))
    lock = "  settings: administrator only" if admin_token else ""
    print(f"DriveNow: http://{args.host}:{args.port}  ({runner.world.net.name}){lock}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if fonti is not None:
            fonti.ferma()
        if celle is not None:
            celle.ferma()
        fermo_live.set()
        if elaboratore is not None:
            elaboratore.ferma()
            elaboratore.archivio.chiudi()
        if archivio is not None:
            archivio.chiudi()


def _apri_viaggi(data_dir: str, archivio, net, probe):
    """(reception, processor) of the phones' trips (voce 85), or (None, None): they need the archive of the lights and
    ``DRIVENOW_FIREBASE_PROJECT`` (the id of the Firebase project that signs the phones in; public, not a secret). Without
    them ``/api/viaggi`` answers 503 "non configurato" and nothing is accepted."""
    progetto = os.environ.get("DRIVENOW_FIREBASE_PROJECT", "").strip()
    if not progetto:
        return None, None
    from .firebase_token import VerificaFirebase
    from .trip_store import ArchivioViaggi, Elaboratore, Ricezione
    arch = ArchivioViaggi.apri(data_dir, archivio.tz)
    if arch is None:
        return None, None
    elaboratore = Elaboratore(arch, net, archivio, probe)
    elaboratore.avvia_thread()
    return Ricezione(arch, VerificaFirebase(progetto)), elaboratore


def _avvia_amburgo(archivio, net, scenario: str, fermo) -> None:
    """With DRIVENOW_AMBURGO_LIVE=1: Hamburg's official feed writes into the archive (no key, no cost)."""
    from .hamburg.archivio import ScrittoreAmburgo, avvia_live, mappa_scenario
    from .hamburg.world import scenario_dir
    from .matching import Proiezione
    mappa, cicli, topics = mappa_scenario(net, scenario_dir(scenario))
    if net.geo:
        proiezione = Proiezione(net.geo)
        for semaforo in {s for s, _, _ in mappa.values()}:
            nodo = net.nodes[semaforo]
            lon, lat = proiezione.lonlat(nodo.x, nodo.y)
            archivio.registra_semaforo(semaforo, lat, lon, net.name)
        avvia_live(ScrittoreAmburgo(archivio, mappa, cicli), topics, fermo)


if __name__ == "__main__":
    main()
