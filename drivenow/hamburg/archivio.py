"""Hamburg's official feed writes into the archive of the lights (voce 77), standard library only.

``ScrittoreAmburgo.osserva(ds, t, valore)`` takes the observations of the live feed (``live.py``): the colour of a
signal datastream (codes of ``signals.py``: 1 red, 2 amber, 4 red-amber count as red, 3 and 6 as green; 0 dark, 5
flashing amber and 9 unknown are not written) and the cycle second stream, whose restarts give the cycle length.
When a colour changes, every whole second of the colour that ended is written to the archive (``SignalStore.aggiungi``,
source "amburgo"). A feed silent for over 120 s writes nothing for the gap: the open colours are forgotten.

The recorded hour of 14/09/2023 stays the only data of the demo (``HamburgWorld``): this writer feeds the archive, never
the forecast of the demo.
"""

from __future__ import annotations

import json
import math
import os
import threading
from typing import Callable, Dict, List, Optional, Tuple

from .live import LiveFeed, parse_observation
from .signals import GREEN

ROSSI = {1, 2, 4}
BUCO_S = 120.0           # s: a feed silent for longer than this has stopped
STATO_MAX_S = 3600       # s of one colour written at most
CICLO_TOLLERANZA = 1.5   # s: distance of the interval between two restarts from a whole number of seconds


class ScrittoreAmburgo:
    def __init__(self, store, mappa: Dict[int, Tuple[str, str, str]], cicli_ds: Dict[int, int]) -> None:
        self.store = store
        self.mappa = mappa              # signal datastream -> (light, approach, exit)
        self.cicli_ds = cicli_ds        # signal datastream -> its cycle second datastream
        self._cicli = set(cicli_ds.values())
        self._colore: Dict[int, Tuple[int, float]] = {}      # ds -> (code, time it started)
        self._ultimo: Optional[float] = None                 # time of the last observation of any stream
        self._valore: Dict[int, float] = {}                  # cycle ds -> last value
        self._ripartenza: Dict[int, float] = {}              # cycle ds -> time of the last restart
        self._lunghezza: Dict[int, int] = {}                 # cycle ds -> cycle length in s

    def osserva(self, ds: int, t: float, valore: float) -> None:
        if not (math.isfinite(t) and math.isfinite(valore)):
            return
        if self._ultimo is not None and t - self._ultimo > BUCO_S:
            self._colore.clear()                              # the feed stopped: nothing is written for the gap
            self._valore.clear()
            self._ripartenza.clear()
        self._ultimo = t if self._ultimo is None else max(self._ultimo, t)
        if ds in self._cicli:
            prima = self._valore.get(ds)
            if prima is not None and valore < prima:          # the cycle second went back: a new cycle
                inizio = t - valore
                ultimo = self._ripartenza.get(ds)
                if ultimo is not None:
                    d = inizio - ultimo
                    c = int(round(d))
                    if 30 <= c <= 150 and abs(d - c) <= CICLO_TOLLERANZA:
                        self._lunghezza[ds] = c
                self._ripartenza[ds] = inizio
            self._valore[ds] = valore
        if ds not in self.mappa:
            return
        codice = int(valore)
        prima = self._colore.get(ds)
        if prima is None:
            self._colore[ds] = (codice, t)
        elif codice != prima[0]:
            self._scrivi(ds, prima[0], prima[1], t)
            self._colore[ds] = (codice, t)

    def _scrivi(self, ds: int, codice: int, da: float, a: float) -> None:
        verdi = codice in GREEN
        if not verdi and codice not in ROSSI:
            return
        ciclo = self._lunghezza.get(self.cicli_ds.get(ds))
        if ciclo is None:
            return
        sem, acc, verso = self.mappa[ds]
        for s in range(max(math.ceil(da), math.ceil(a) - STATO_MAX_S), math.ceil(a)):
            self.store.aggiungi(sem, acc, verso, float(s), ciclo, "amburgo", verdi=int(verdi), rossi=int(not verdi))


def mappa_scenario(net, data_dir: str) -> Tuple[Dict[int, Tuple[str, str, str]], Dict[int, int], List[str]]:
    """(datastream -> (light, approach, exit), signal ds -> cycle ds, MQTT topics) of a scenario of ``data/hamburg``.

    A datastream that serves several movements (``links.json``) is kept for the first one in key order."""
    with open(os.path.join(data_dir, "links.json"), encoding="utf-8") as f:
        links = json.load(f)
    with open(os.path.join(data_dir, "lanes.json"), encoding="utf-8") as f:
        lanes = json.load(f)
    mappa: Dict[int, Tuple[str, str, str]] = {}
    for chiave in sorted(links):
        rec = links[chiave]
        ds, da = rec.get("ds"), rec.get("from")
        if rec.get("how") == "none" or not isinstance(ds, int) or da not in net.edges or ds in mappa:
            continue
        mappa[ds] = (net.edges[da].to_node, da, str(rec.get("to") or ""))
    cicli = {}
    for lane in lanes:
        d = lane.get("datastreams", {})
        if d.get("primary_signal") in mappa and "cycle_second" in d:
            cicli[d["primary_signal"]] = d["cycle_second"]
    topics = [f"v1.1/Datastreams({ds})/Observations" for ds in sorted(set(mappa) | set(cicli.values()))]
    return mappa, cicli, topics


def avvia_live(scrittore: ScrittoreAmburgo, topics: List[str], fermo: threading.Event,
               feed_factory: Callable = LiveFeed, attesa_max: float = 300.0, attesa_min: float = 5.0) -> threading.Thread:
    """The ``amburgo-live`` thread: listens to the feed, reconnects with a growing wait (5 s up to 300 s)."""
    def giro() -> None:
        attesa = attesa_min
        while not fermo.is_set():
            feed = None
            try:
                feed = feed_factory(topics)
                feed.connect()
                attesa = attesa_min
                for topic, payload, _ in feed.observations(3600):
                    if fermo.is_set():
                        break
                    obs = parse_observation(topic, payload)
                    if obs is not None and obs[1] is not None:
                        scrittore.osserva(obs[0], obs[1], obs[2])
            except (OSError, ConnectionError, ValueError):
                pass                                           # the wait below, then a new connection
            finally:
                if feed is not None:
                    feed.close()
            fermo.wait(attesa)
            attesa = min(attesa * 2, attesa_max)
    t = threading.Thread(target=giro, name="amburgo-live", daemon=True)
    t.start()
    return t
