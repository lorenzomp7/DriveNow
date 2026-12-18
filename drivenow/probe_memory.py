"""Timings learnt from the cars, kept by band and kind of day (Piano N°10): experiments and tools only.

``ProbeLearner`` (probe.py) forgets everything when it stops, so for the first 10-15 minutes no light
is learnt. Here the confirmed timings are saved to a JSON file, per approach, time band and kind of day
(the bands and the kinds of ``signal_store``: 6-9, 9-16, 16-19, 19-22, night; weekday, Saturday,
Sunday and holiday), and loaded as *suspected* timings that the first reports confirm or drop
(``ProbeLearner.seed_timing``). The server does not use this file.

    {"versione": 1, "orari": {approach: {band: {kind: {"ciclo", "fase", "verde", "livello",
                                                       "osservazioni", "giorno"}}}}}

``fase`` is the second of the cycle at which the green starts, with the archive's convention (whole
seconds since local midnight, modulo the cycle); ``giorno`` the day number of the saving. Standard
library only; a file with another ``versione`` is never overwritten (``ValueError``); the file is written whole to a temporary file and moved into place.
"""

from __future__ import annotations

import json
import math
import os
import tempfile
from typing import Callable, Dict

from .probe import ProbeLearner, Timing
from .signal_store import classifica

VERSIONE = 1


def fuso_e_festivi(environ=None):
    """(time zone, holidays) as the archive reads them: ``DRIVENOW_TZ`` (default Europe/Berlin) and ``DRIVENOW_FESTIVI``."""
    import zoneinfo

    from .signal_store import _festivi_da_env
    environ = os.environ if environ is None else environ
    return zoneinfo.ZoneInfo(environ.get("DRIVENOW_TZ") or "Europe/Berlin"), _festivi_da_env(environ.get("DRIVENOW_FESTIVI", ""))


def _leggi(path: str) -> dict:
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) and data.get("versione") == VERSIONE else {}


def _rifiuta_altra_versione(path: str) -> None:
    """A readable file written with another ``versione`` is not ours to overwrite: error, file untouched.
    (A missing, unreadable or damaged file is started again, as before.)"""
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return
    if isinstance(data, dict) and "versione" in data and data["versione"] != VERSIONE:
        raise ValueError(f"{path}: versione {data['versione']!r} del file, questo codice scrive la {VERSIONE}: "
                         "non lo sovrascrivo (usa un altro file)")


def salva_orari(probe: ProbeLearner, path: str, t_unix_of: Callable[[float], float], quando_unix: float,
                tz, festivi) -> int:
    """Save the confirmed timings of ``probe`` as of the Unix time ``quando_unix`` (the band and the kind of day
    are those of that moment). ``t_unix_of`` turns a time of the probe into a Unix time (a shift). The other
    entries of the file stay as they are. Returns how many timings were saved."""
    fascia, tipo, giorno, _ = classifica(quando_unix, tz, festivi)
    t_probe = quando_unix - t_unix_of(0.0)
    _rifiuta_altra_versione(path)
    data = _leggi(path)
    data.setdefault("versione", VERSIONE)
    if not isinstance(data.get("orari"), dict):
        data["orari"] = {}
    orari = data["orari"]
    saved = 0
    for edge in sorted(set(probe.onsets) | set(probe.green)):
        tm = probe.timing(edge, t_probe)
        if tm is None or tm.level != "confirmed":
            continue
        ciclo = int(round(tm.cycle))
        sod = classifica(t_unix_of(tm.anchor), tz, festivi)[3]
        if not isinstance(orari.get(edge), dict):
            orari[edge] = {}
        if not isinstance(orari[edge].get(fascia), dict):
            orari[edge][fascia] = {}
        orari[edge][fascia][tipo] = {
            "ciclo": ciclo, "fase": int(math.floor(sod)) % ciclo, "verde": round(tm.green, 1),
            "livello": tm.level, "osservazioni": tm.onsets, "giorno": giorno}
        saved += 1
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".orari-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return saved


def carica_orari(path: str, quando_unix: float, tz, festivi,
                 t_sim_of: Callable[[float], float]) -> Dict[str, Timing]:
    """The timings saved for the band and the kind of day of ``quando_unix``, as suspected ``Timing``s whose
    anchor is the last green start before that moment, in the clock of the probe (``t_sim_of`` turns a Unix
    time into it). A missing, unreadable or other-version file gives nothing."""
    fascia, tipo, _, sod = classifica(quando_unix, tz, festivi)
    out: Dict[str, Timing] = {}
    orari = _leggi(path).get("orari")
    for edge, bands in (orari.items() if isinstance(orari, dict) else ()):
        try:
            e = bands[fascia][tipo]
            for chiave in ("ciclo", "verde", "fase"):
                if isinstance(e[chiave], bool) or not isinstance(e[chiave], (int, float)):
                    raise TypeError(chiave)
            ciclo, verde, fase = float(e["ciclo"]), float(e["verde"]), float(e["fase"])
            # A damaged or edited file must not become a promised green: the same limits as the fit of
            # ProbeLearner (cycle 30-150 s, green at least 5 s short of the whole cycle); nan and inf fail them.
            if not (30.0 <= ciclo <= 150.0 and 5.0 <= verde <= ciclo - 5.0 and math.isfinite(fase)):
                continue
            anchor_unix = quando_unix - ((sod - fase) % ciclo)
            out[edge] = Timing(cycle=ciclo, anchor=t_sim_of(anchor_unix), green=verde, fit=0.0,
                               level="suspected", onsets=int(e.get("osservazioni", 0)))
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    return out
