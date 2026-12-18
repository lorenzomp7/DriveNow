"""Free traffic sources for the active cells (voce 81): one thread reads, the advice only looks at memory.

For every cell in memory (``Celle.pronte``) and every automatic source of ``sources.REGISTRO`` whose zone meets the cell, the
source is read at its own pace (``Fonte.ritmo``), its events are matched to the roads of the cell and put in the cell's
``FleetDB`` (``MondoCella.flotta``), which the advisor's hooks (``limit_fn``, ``blocked_fn``, ``signal_fault_fn``,
``segment_speed_fn``, wired in ``cells.mondo_da_dati``) read. Nothing is read for a cell no one uses, and the answer of
``/api/guida`` never waits for a source: a slow or silent source keeps busy only this thread, for at most ``timeout`` s.

- National sources (Turin, Finland, NDW, the Autobahn roads) are downloaded once per URL for ``ritmo`` s, however many cells use them.
- A source that answers 429/503/504 is left alone for the time it says; any other error leaves it alone for ``max(ritmo, 60)`` s and the
  others go on.
- Old data is not data: when a source has not been read well for a cell for more than 3 ``ritmo``, its events and speeds are removed.
- Logs: the name of the source and numbers only, never boxes, URLs with a box or cell codes.

Standard library only; no key.
"""

from __future__ import annotations

import copy
import json
import math
import re
import sys
import threading
import time
import zlib
from typing import Callable, Dict, List, Optional, Tuple

from . import road_events
from .cells import MondoCella, Celle, Sovraccarico, scarica_http
from .fleet import FleetDB
from .matching import Proiezione
from .sources import REGISTRO, Fonte, fonti_per_riquadro

CHIARO_MAX = 32 << 20           # bytes of a decompressed answer
RISPOSTA_MAX = 32 << 20
VECCHIO_RITMI = 3               # a source not read well for more than this many ``ritmo`` loses its data
NDW = "https://opendata.ndw.nu/"
NDW_FILE = ("tijdelijke_verkeersmaatregelen_afsluitingen.xml.gz", "tijdelijke_verkeersmaatregelen_maximum_snelheden.xml.gz")
TORINO_DISTANZA_M = 20.0
TORINO_VERSI_GRADI = 90.0


def _log(testo: str) -> None:
    print("fonti: " + testo, file=sys.stderr, flush=True)


def _decomprimi(dati: bytes) -> bytes:
    """The answer in clear: gzip is opened with a cap of ``CHIARO_MAX`` bytes (above: ``ValueError``)."""
    if dati[:2] != b"\x1f\x8b":
        return dati
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    chiaro = d.decompress(dati, CHIARO_MAX + 1)
    if len(chiaro) > CHIARO_MAX or d.unconsumed_tail:
        raise ValueError("risposta troppo grande")
    return chiaro


def _json(dati: bytes):
    return json.loads(_decomprimi(dati).decode("utf-8"))


def _norma(nome: str) -> str:
    return " ".join(re.sub(r"\(\s*to\s*\)", " ", (nome or "").lower()).split())


def _delta(a: float, b: float) -> float:
    return abs((a - b + 180.0) % 360.0 - 180.0)


def _distanza(shape, x: float, y: float) -> float:
    best = math.inf
    for (ax, ay), (bx, by) in zip(shape, shape[1:]):
        dx, dy = bx - ax, by - ay
        L2 = dx * dx + dy * dy
        f = 0.0 if L2 == 0 else min(max(((x - ax) * dx + (y - ay) * dy) / L2, 0.0), 1.0)
        best = min(best, math.hypot(x - (ax + f * dx), y - (ay + f * dy)))
    return best


class LettoreFonti:
    def __init__(self, celle: Celle, registro=REGISTRO, scarica=scarica_http, orologio=time.monotonic,
                 adesso=time.time, timeout: float = 10.0) -> None:
        self.celle, self.registro, self.scarica = celle, registro, scarica
        self.orologio, self.adesso, self.timeout = orologio, adesso, timeout
        self._prossima: Dict[Tuple[str, str], float] = {}
        self._pausa: Dict[str, float] = {}
        self._ultimo_ok: Dict[Tuple[str, str], float] = {}
        self._cache: Dict[str, Tuple[float, object, float]] = {}      # URL -> (clock, value, ritmo)
        self._richieste = 0
        self._fermo = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lettori: Dict[str, Callable[[Fonte, MondoCella], None]] = {
            "torino": self._torino, "digitraffic": self._digitraffic, "autobahn": self._autobahn,
            "hamburg-polizei": self._hamburg_eventi, "hamburg-baustellen": self._hamburg_eventi,
            "hamburg-verkehrslage": self._hamburg_lage, "ndw": self._ndw}

    # -- one pass --------------------------------------------------------------------------------------------------

    def giro(self) -> int:
        """One pass over the cells in memory; the number of HTTP requests made."""
        self._richieste = 0
        mondi = {m.codice: m for m in self.celle.pronte()}
        for fonte in self.registro:
            if not fonte.automatica or fonte.nome not in self._lettori:
                continue
            for m in mondi.values():
                if fonte.nome not in {f.nome for f in fonti_per_riquadro(m.riquadro_dati)}:
                    continue
                ora = self.orologio()
                if ora < self._pausa.get(fonte.nome, -math.inf):
                    break
                if ora < self._prossima.get((fonte.nome, m.codice), -math.inf):
                    continue
                try:
                    self._lettori[fonte.nome](fonte, m)
                except Sovraccarico as e:
                    _log(f"{fonte.nome} occupata, attesa {int(e.attesa)} s")
                    self._pausa[fonte.nome] = ora + e.attesa
                    break
                except Exception:                     # the thread never dies; a source that fails does not stop the others
                    _log(f"{fonte.nome} non risponde")
                    self._pausa[fonte.nome] = ora + max(fonte.ritmo, 60.0)
                    break
                self._prossima[(fonte.nome, m.codice)] = ora + fonte.ritmo
                self._ultimo_ok[(fonte.nome, m.codice)] = ora
        self._invecchia(mondi)
        self._pulisci(mondi)
        return self._richieste

    def _pulisci(self, mondi: Dict[str, MondoCella]) -> None:
        """Nothing grows for ever: the entries of cells that left the memory and the expired ones are dropped."""
        ora = self.orologio()
        for chiave in [k for k, t in self._prossima.items() if k[1] not in mondi or t <= ora]:
            del self._prossima[chiave]
        for nome in [n for n, t in self._pausa.items() if t <= ora]:
            del self._pausa[nome]
        for url in [u for u, (t, _, ritmo) in self._cache.items() if ora - t >= ritmo]:
            del self._cache[url]

    def _invecchia(self, mondi: Dict[str, MondoCella]) -> None:
        ora = self.orologio()
        ritmo = {f.nome: f.ritmo for f in self.registro}
        for (nome, codice), ok in list(self._ultimo_ok.items()):
            m = mondi.get(codice)
            if m is None or nome not in ritmo:
                del self._ultimo_ok[(nome, codice)]            # the cell left the memory: nothing to clean
                continue
            if ora - ok > VECCHIO_RITMI * ritmo[nome]:
                with m.lock:
                    m.flotta.replace_events(nome, [])
                    m.flotta.segments = {k: v for k, v in m.flotta.segments.items() if v.source != nome}
                del self._ultimo_ok[(nome, codice)]

    # -- the thread ------------------------------------------------------------------------------------------------

    def avvia_thread(self, ogni: float = 5.0) -> None:
        if self._thread is not None:
            return

        def ciclo() -> None:
            while not self._fermo.is_set():
                try:
                    self.giro()
                except Exception:
                    _log("errore inatteso")
                self._fermo.wait(ogni)

        self._thread = threading.Thread(target=ciclo, name="fonti", daemon=True)
        self._thread.start()

    def ferma(self) -> None:
        self._fermo.set()
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None

    # -- download, with a cache per URL ------------------------------------------------------------------------------

    def _prendi(self, url: str, ritmo: float, leggi: Callable[[bytes], object], headers=None):
        """``leggi(answer)`` of the URL; a download is kept for ``ritmo`` s for every cell that asks for it."""
        ora = self.orologio()
        voce = self._cache.get(url)
        if voce is not None and ora - voce[0] < ritmo:
            return voce[1]
        self._richieste += 1
        dati = self.scarica(url, headers=headers, timeout=self.timeout, max_byte=RISPOSTA_MAX)
        valore = leggi(dati)
        self._cache[url] = (ora, valore, ritmo)
        return valore

    def _senza_cache(self, url: str) -> bytes:
        self._richieste += 1
        return self.scarica(url, timeout=self.timeout, max_byte=RISPOSTA_MAX)

    # -- what a reading does to a cell ---------------------------------------------------------------------------------

    @staticmethod
    def _metti_eventi(fonte: Fonte, m: MondoCella, eventi: List[road_events.RoadEvent]) -> None:
        s, o, n, e = m.riquadro_dati
        dentro = [copy.copy(ev) for ev in eventi if any(s <= la <= n and o <= lo <= e for lo, la in ev.line)]
        abbinati = road_events.match_all(dentro, m.punti)
        with m.lock:
            m.flotta.replace_events(fonte.nome, abbinati)

    @staticmethod
    def _metti_segmenti(fonte: Fonte, m: MondoCella, nuovi: FleetDB) -> None:
        with m.lock:
            m.flotta.segments = {k: v for k, v in m.flotta.segments.items() if v.source != fonte.nome}
            m.flotta.segments.update(nuovi.segments)

    # -- the readers ---------------------------------------------------------------------------------------------------

    def _torino(self, fonte: Fonte, m: MondoCella) -> None:
        from .sources import torino
        righe = self._prendi(torino.URL, fonte.ritmo, torino.parse)
        s, o, n, e = m.riquadro_dati
        proj = Proiezione(m.rete.geo)
        per_nome: Dict[str, list] = {}
        for ed in m.rete.edges.values():
            per_nome.setdefault(_norma(ed.name), []).append(ed)
        nuovi = FleetDB({})
        for r in righe:
            if not (s <= r["lat"] <= n and o <= r["lon"] <= e) or r["speed"] <= 0 or r["time"] is None:
                continue                                # outside the cell, no measurement (0 km/h is not a speed) or no time
            x, y = proj.xy(r["lon"], r["lat"])
            vicine = [ed for ed in per_nome.get(_norma(r["road"]), ()) if ed.shape and _distanza(ed.shape, x, y) <= TORINO_DISTANZA_M]
            if not vicine:
                continue
            rotte = [m.punti[ed.id][2] for ed in vicine]
            if any(_delta(a, b) > TORINO_VERSI_GRADI for a in rotte for b in rotte):
                continue                                # two directions of the road: the measure does not say which
            for ed in vicine:
                nuovi.segment(ed.id, r["speed"] / 3.6, ed.speed, r["time"], fonte.nome)
        self._metti_segmenti(fonte, m, nuovi)

    def _digitraffic(self, fonte: Fonte, m: MondoCella) -> None:
        from .sources import digitraffic
        eventi = []
        for tipo in ("ROAD_WORK", "TRAFFIC_ANNOUNCEMENT"):
            url = f"{digitraffic.URL}?situationType={tipo}&inactiveHours=0&includeAreaGeometry=false"
            eventi += self._prendi(url, fonte.ritmo, lambda d: digitraffic.parse(_json(d), fonte.nome),
                                   headers=digitraffic.HEADERS)
        self._metti_eventi(fonte, m, eventi)

    def _autobahn(self, fonte: Fonte, m: MondoCella) -> None:
        from .sources import autobahn

        def prendi(url: str):
            return self._prendi(url, fonte.ritmo, _json)

        eventi = []
        for strada in m.autostrade:                  # only the motorways of the cell: none, no request
            eventi += autobahn.fetch_road(strada, prendi)
        self._metti_eventi(fonte, m, eventi)

    def _hamburg_eventi(self, fonte: Fonte, m: MondoCella) -> None:
        from .sources import hamburg_police, hamburg_roadworks
        modulo = hamburg_police if fonte.nome == "hamburg-polizei" else hamburg_roadworks
        s, o, n, e = m.riquadro_dati
        eventi = modulo.parse(self._senza_cache(modulo.url((o, s, e, n))), fonte.nome)
        self._metti_eventi(fonte, m, eventi)

    def _hamburg_lage(self, fonte: Fonte, m: MondoCella) -> None:
        from .sources import hamburg_traffic
        s, o, n, e = m.riquadro_dati
        righe = hamburg_traffic.parse(self._senza_cache(hamburg_traffic.url((o, s, e, n))))
        nuovi = FleetDB({})
        hamburg_traffic.apply(righe, m.punti, nuovi, {ed.id: ed.speed for ed in m.rete.edges.values()}, fonte.nome)
        self._metti_segmenti(fonte, m, nuovi)

    def _ndw(self, fonte: Fonte, m: MondoCella) -> None:
        from .sources import datex2
        eventi = []
        for nome_file in NDW_FILE:
            eventi += self._prendi(NDW + nome_file, fonte.ritmo,
                                   lambda d: datex2.parse_situations(_decomprimi(d), fonte.nome)[0])
        self._metti_eventi(fonte, m, eventi)
