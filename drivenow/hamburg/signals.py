"""Recorded signal states, and a forecast that only looks at the past.

Codes in the Hamburg feed: 0 dark, 1 red, 2 amber, 3 green, 4 red-amber,
5 amber flashing, 6 green flashing, 9 unknown.

The lights on the corridor run a fixed cycle (45-90 s depending on the time
of day), but each green inside the cycle stretches or shrinks with demand.
So the forecast is a probability, built the way the TU Dresden study of
these lights does: for every second of the cycle, how often was this signal
green in the last cycles. A future second counts as green when that share
reaches ``threshold``.

``CyclePredictor.classed_windows`` keeps more of that profile (N°36 of the plan):
a second is "certain" green from ``p_certain`` (0.95) on, "probable" from
``p_probable`` (0.5) on, but never green inside the ``unsure`` band (0.3-0.7),
where the forecast is too uncertain to count, as in trafficpilot.

With ``method="cluster"`` (N°3) the past cycles are grouped by similarity, as
PrioBike's predictor does: two cycles belong together when their green differs
in fewer than ``cluster_dist`` seconds. The seconds already observed of the
running cycle pick the closest group, and its green share forecasts the rest of
the cycle; later cycles use the largest group (``cluster_later="largest"``) or
the plain profile (``"profile"``).

``QualityMonitor`` measures live how often the forecast is right (N°2).
"""

from __future__ import annotations

import bisect
import csv
import gzip
import math
import random
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Callable, Deque, Dict, List, Optional, Sequence, Tuple

GREEN = {3, 6}
KNOWN = {1, 2, 3, 4, 6}   # states a forecast can be checked against (0 dark, 5 flashing amber, 9 unknown: no)
Window = Tuple[float, float]

# Colour order of a real signal (N°11, as PrioBike's validator): which state may follow which.
# 1 red, 2 amber, 3 green, 4 red-amber, 6 green flashing. Red may turn green directly (the
# recordings do it), amber only to red, red-amber only to green.
_NEXT = {1: {3, 4, 6}, 2: {1}, 3: {1, 2, 6}, 4: {3, 6}, 6: {1, 2, 3}}
MAX_TRANSITION_S = 10.0   # red-amber, or amber after green, longer than this: not a real cycle


def valid_cycle(changes: Sequence[Tuple[float, int]], end: Optional[float] = None) -> bool:
    """True when the colours of one cycle follow the order of a real signal.

    ``changes``: ``(time, code)`` with the state at the start of the cycle first, then each
    change. Dark (0), flashing amber (5) and unknown (9) are missing data: the cycle is
    discarded. Red-amber and amber after green last at most 10 s. The first and the last
    state are cut by the edge of the window, so their length counts as a lower bound; the
    last one only when ``end`` (the end of the window) is given.
    """
    if not changes:
        return False
    states: List[Tuple[float, int]] = []
    for t, code in changes:
        if code not in _NEXT:
            return False
        if not states or states[-1][1] != code:
            states.append((t, code))
    for (t0, c0), (t1, c1) in zip(states, states[1:]):
        if c1 not in _NEXT[c0]:
            return False
        if c0 == 4 or (c0 == 2 and _from_green(states, t0)):
            if t1 - t0 > MAX_TRANSITION_S:
                return False
    if end is not None:
        t0, c0 = states[-1]
        if (c0 == 4 or (c0 == 2 and _from_green(states, t0))) and end - t0 > MAX_TRANSITION_S:
            return False
    return True


AGE_SHIFT_S = 5.0    # a datum older than this: shift the windows by its age and call them uncertain (N°12)
AGE_MAX_S = 30.0     # older than this: no forecast at all


def age_adjust(windows: Sequence[Window], age: float) -> Tuple[Optional[List[Window]], bool]:
    """Windows seen from now, when the data they were made with are ``age`` seconds old.

    Up to ``AGE_SHIFT_S``: unchanged and still allowed to be certain. Beyond: shifted by ``age``
    (cut at 0, the gone ones dropped) and not certain. Beyond ``AGE_MAX_S``: ``None``, no forecast.
    """
    if age <= AGE_SHIFT_S:
        return list(windows), True
    if age > AGE_MAX_S:
        return None, False
    out: List[Window] = []
    for a, b in windows:
        if b - age > 0:
            out.append((max(a - age, 0.0), b - age))
    return out, False


def observed_at(real: float, delay: float, gaps: Sequence[Window]) -> float:
    """The moment of the newest datum the feed has delivered at ``real``.

    The feed is ``delay`` seconds late and, during a gap, delivers nothing: the newest datum is
    the one from just before the gap began.
    """
    for a, b in gaps:
        if a <= real < b:
            return a - delay
    return real - delay


def dropout_gaps(seed: int, per_hour: float, until: float) -> List[Window]:
    """Reproducible gaps of 5 to 60 s in the feed, about ``per_hour`` an hour, within ``0..until`` s."""
    if per_hour <= 0:
        return []
    rng = random.Random(f"{seed}:feed")
    out: List[Window] = []
    t = rng.expovariate(per_hour / 3600.0)
    while t < until:
        length = rng.uniform(5.0, 60.0)
        out.append((t, t + length))
        t += length + rng.expovariate(per_hour / 3600.0)
    return out


def _from_green(states: Sequence[Tuple[float, int]], t: float) -> bool:
    prev = [c for tt, c in states if tt < t]
    return bool(prev) and prev[-1] in GREEN


class SignalHistory:
    """State changes per datastream, as recorded."""

    def __init__(self, rows: Sequence[Tuple[int, int, int]]) -> None:
        series: Dict[int, List[Tuple[int, int]]] = defaultdict(list)
        for t, code, ds in rows:
            series[ds].append((t, code))
        self.times: Dict[int, List[int]] = {}
        self.codes: Dict[int, List[int]] = {}
        for ds, s in series.items():
            s.sort()
            self.times[ds] = [t for t, _ in s]
            self.codes[ds] = [c for _, c in s]
        self._all_times: List[int] = sorted(t for ts in self.times.values() for t in ts)

    @classmethod
    def load(cls, path: str) -> "SignalHistory":
        opener = gzip.open if path.endswith(".gz") else open
        with opener(path, "rt") as f:
            r = csv.reader(f)
            next(r)
            return cls([(int(a), int(b), int(c)) for a, b, c in r])

    def __contains__(self, ds: int) -> bool:
        return ds in self.times

    def last_update(self, t: float) -> Optional[int]:
        """Time of the newest row of the whole feed (any datastream) up to ``t``, or None.

        One signal can stay red for a long time; a feed of many signals that
        reports nothing at all for minutes has stopped."""
        i = bisect.bisect_right(self._all_times, t) - 1
        return self._all_times[i] if i >= 0 else None

    def code_at(self, ds: int, t: float) -> int:
        ts = self.times.get(ds)
        if not ts:
            return 9
        i = bisect.bisect_right(ts, t) - 1
        return self.codes[ds][i] if i >= 0 else 9

    def changes(self, ds: int, t0: float, t1: float) -> List[Tuple[int, int]]:
        ts = self.times.get(ds)
        if not ts:
            return []
        i, j = bisect.bisect_left(ts, t0), bisect.bisect_right(ts, t1)
        return list(zip(ts[i:j], self.codes[ds][i:j]))

    def green_windows(self, ds: int, t: float, horizon: float) -> List[Window]:
        """True green intervals from the recording (relative to ``t``): the oracle."""
        out: List[Window] = []
        if ds not in self.times:
            return []
        cur = self.code_at(ds, t)
        start: Optional[float] = 0.0 if cur in GREEN else None
        if start == 0.0:
            # find when the current green started
            ts = self.times[ds]
            i = bisect.bisect_right(ts, t) - 1
            start = ts[i] - t if i >= 0 else 0.0
        for tc, code in self.changes(ds, t + 1e-6, t + horizon):
            if code in GREEN and start is None:
                start = tc - t
            elif code not in GREEN and start is not None:
                out.append((start, tc - t))
                start = None
        if start is not None:
            out.append((start, horizon + 60))
        return out


@dataclass
class CycleInfo:
    start: float    # absolute time the current cycle started
    length: float   # seconds
    source: str = "feed"   # "feed": the controller's cycle-second stream; "onsets": inferred; "flat": no cycle


class CyclePredictor:
    """Green probability per second of the cycle, learned from recent cycles.

    The cycle comes from the controller's cycle-second stream when it is
    live. That stream has long gaps in the recording (hours at some
    junctions), so otherwise the cycle is inferred from the signal's own
    green starts; and when there is no regular cycle at all (a main road
    that only turns red on demand), the forecast is the plain share of time
    the signal was green recently, the same for every future second.
    """

    def __init__(self, history: SignalHistory, cycle_ds: Dict[int, int], lookback_cycles: int = 20,
                 threshold: float = 0.8, window: float = 1800.0, p_certain: float = 0.95,
                 p_probable: float = 0.5, unsure: Tuple[float, float] = (0.3, 0.7),
                 method: str = "profile", cluster_dist: int = 20, cluster_min: int = 1,
                 cluster_later: str = "profile", validate_cycles: bool = True,
                 program_ds: Optional[Dict[int, int]] = None) -> None:
        if method not in ("profile", "cluster"):
            raise ValueError("method: profile or cluster")
        if cluster_later not in ("largest", "profile"):
            raise ValueError("cluster_later: largest or profile")
        self.method, self.cluster_dist, self.cluster_min, self.cluster_later = \
            method, cluster_dist, cluster_min, cluster_later
        self.validate_cycles = validate_cycles
        # signal datastream -> the datastream that says which programme it runs (N°10). With data for
        # it, only the cycles that ran the same programme as the current one make the profile.
        self.program_ds = program_ds or {}
        self._discarded: Dict[int, set] = defaultdict(set)   # signal -> starts of the cycles left out (N°11)
        self._ccache: Dict[Tuple[int, int, str, Optional[int]], List[Tuple[int, List[float], int]]] = {}
        self.h = history
        self.cycle_ds = cycle_ds          # signal datastream -> its cycle-second datastream
        self.lookback = lookback_cycles
        self.threshold = threshold
        self.p_certain, self.p_probable, self.unsure = p_certain, p_probable, unsure
        self.window = window              # seconds of the past used when inferring
        self._cache: Dict[Tuple[int, int, str, Optional[int]], List[float]] = {}

    # -- where are we in the cycle ------------------------------------------------

    def cycle(self, ds: int, t: float) -> Optional[CycleInfo]:
        return self._from_feed(ds, t) or self._from_onsets(ds, t)

    def _from_feed(self, ds: int, t: float) -> Optional[CycleInfo]:
        cds = self.cycle_ds.get(ds)
        if cds is None or cds not in self.h:
            return None
        resets = [tc for tc, _ in self.h.changes(cds, t - 6 * 90, t)]
        if len(resets) < 2:
            return None
        lengths = sorted(b - a for a, b in zip(resets, resets[1:]))
        length = float(lengths[len(lengths) // 2])
        if t - resets[-1] > 2 * length:
            return None  # the stream went quiet: stale
        return CycleInfo(start=resets[-1], length=length, source="feed")

    def _onsets(self, ds: int, t0: float, t1: float) -> List[float]:
        prev = self.h.code_at(ds, t0) in GREEN
        out = []
        for tc, code in self.h.changes(ds, t0 + 1e-6, t1):
            g = code in GREEN
            if g and not prev:
                out.append(float(tc))
            prev = g
        return out

    def _from_onsets(self, ds: int, t: float) -> Optional[CycleInfo]:
        onsets = self._onsets(ds, t - self.window, t)
        if len(onsets) < 6:
            return None
        diffs = sorted(b - a for a, b in zip(onsets, onsets[1:]))
        C = round(diffs[len(diffs) // 2])
        if not 30 <= C <= 150:
            return None
        regular = sum(1 for d in diffs if min(abs(d - k * C) for k in (1, 2, 3)) <= 3)
        if regular < 0.7 * len(diffs):
            return None
        # Anchor the cycle at the usual green start (circular mean of the phases).
        ang = [2 * math.pi * (o % C) / C for o in onsets]
        phase = (math.atan2(sum(map(math.sin, ang)), sum(map(math.cos, ang))) / (2 * math.pi) * C) % C
        start = t - ((t - phase) % C)
        return CycleInfo(start=start, length=float(C), source="onsets")

    # -- how likely is green ------------------------------------------------------

    def profile(self, ds: int, t: float) -> Optional[Tuple[CycleInfo, List[float]]]:
        if ds not in self.h or self.h.times[ds][0] > t:
            return None   # nothing recorded yet for this signal: no forecast (not "never green")
        info = self.cycle(ds, t)
        if info is None:
            return self._flat(ds, t)
        key = (ds, int(info.start), info.source, self._program(ds, info.start))
        if key in self._cache:
            return info, self._cache[key]
        C = int(round(info.length))
        raw = self._cycle_starts(ds, info)
        if not raw:
            return self._flat(ds, t)
        starts = self._valid_starts(ds, info, C)
        if not starts:
            return None   # every recent cycle had impossible colours: no forecast, never "green"
        hits = [0] * C
        for a in starts:
            for s in range(C):
                if self.h.code_at(ds, a + s + 0.5) in GREEN:
                    hits[s] += 1
        prof = [x / len(starts) for x in hits]
        if len(self._cache) > 5000:
            self._cache.clear()
        self._cache[key] = prof
        return info, prof

    def _cycle_starts(self, ds: int, info: CycleInfo) -> List[float]:
        """Starts of the recent complete cycles of the current length, all ended by ``info.start``."""
        C = int(round(info.length))
        if info.source == "feed":
            cds = self.cycle_ds[ds]
            resets = [tc for tc, _ in self.h.changes(cds, info.start - (self.lookback + 2) * C, info.start)]
            # Only cycles of the current length: a different programme was running otherwise.
            return [a for a, b in zip(resets, resets[1:]) if round(b - a) == C]
        first = self.h.times[ds][0]
        return [info.start - k * C for k in range(1, self.lookback + 1) if info.start - k * C >= first]

    def _program(self, ds: int, t: float) -> Optional[int]:
        """The programme signal ``ds`` runs at ``t``, or None when the feed does not say."""
        pds = self.program_ds.get(ds)
        if pds is None or pds not in self.h or self.h.times[pds][0] > t:
            return None
        return self.h.code_at(pds, t)

    def _valid_starts(self, ds: int, info: CycleInfo, C: int) -> List[float]:
        """The recent cycle starts of the programme now running, whose colours follow the order of a real signal
        (N°11)."""
        starts = self._cycle_starts(ds, info)
        now = self._program(ds, info.start)
        if now is not None:
            starts = [a for a in starts if self._program(ds, a + 0.5) == now]
        if not self.validate_cycles:
            return starts
        good = []
        for a in starts:
            changes = [(a, self.h.code_at(ds, a))] + [(float(tc), c) for tc, c in self.h.changes(ds, a + 1e-6, a + C - 1e-6)]
            if valid_cycle(changes, end=a + C):
                good.append(a)
            else:
                self._discarded[ds].add(a)
        return good

    def discarded_cycles(self, ds: int) -> int:
        """How many cycles of signal ``ds`` were left out because of impossible colours so far."""
        return len(self._discarded.get(ds, ()))

    def _clusters(self, ds: int, info: CycleInfo) -> List[Tuple[int, List[float], int]]:
        """Groups of similar past cycles: (size, green share per second, order; 0 = most recent)."""
        key = (ds, int(info.start), info.source, self._program(ds, info.start))
        if key in self._ccache:
            return self._ccache[key]
        C = int(round(info.length))
        vectors = [[self.h.code_at(ds, a + s + 0.5) in GREEN for s in range(C)]
                   for a in sorted(self._valid_starts(ds, info, C), reverse=True)]
        groups: List[Tuple[List[bool], List[List[bool]]]] = []   # (lead = most recent member, members)
        for v in vectors:
            for lead, members in groups:
                if sum(x != y for x, y in zip(lead, v)) < self.cluster_dist:
                    members.append(v)
                    break
            else:
                groups.append((v, [v]))
        out = [(len(m), [sum(col) / len(m) for col in zip(*m)], i) for i, (_, m) in enumerate(groups)]
        if len(self._ccache) > 5000:
            self._ccache.clear()
        self._ccache[key] = out
        return out

    def _flat(self, ds: int, t: float) -> Optional[Tuple[CycleInfo, List[float]]]:
        """No cycle: the share of the recent past the signal was green."""
        ts, codes = self.h.times[ds], self.h.codes[ds]
        t0 = max(t - self.window, ts[0])
        if t - t0 < 600:
            return None  # too little history to say anything
        i = max(bisect.bisect_right(ts, t0) - 1, 0)
        green, cur = 0.0, t0
        while i < len(ts) and ts[i] < t:
            nxt = ts[i + 1] if i + 1 < len(ts) else t
            a, b = max(ts[i], t0), min(nxt, t)
            if b > a and codes[i] in GREEN:
                green += b - a
            i += 1
        return CycleInfo(start=t, length=1.0, source="flat"), [green / (t - t0)]

    def green_windows(self, ds: int, t: float, horizon: float) -> Optional[List[Window]]:
        """Forecast green intervals (relative to ``t``), using only data up to ``t``.

        ``None`` means no forecast at all (unknown signal, or too little history):
        not the same as "no green coming".
        """
        got = self._probs(ds, t, horizon)
        if got is None:
            return None
        probs, now_green = got
        out: List[Window] = []
        start: Optional[float] = None
        for k in range(int(horizon) + 1):
            g = probs[k] >= self.threshold
            if k == 0:
                g = now_green  # the present is observed, not predicted
            if k > 0 and now_green and start == 0.0 and not out and probs[k] >= 0.5:
                g = True       # a running green lasts at least as long as it usually does
            if g and start is None:
                start = float(k)
            elif not g and start is not None:
                out.append((start, float(k)))
                start = None
        if start is not None:
            out.append((start, horizon + 1.0))
        return out

    def _probs(self, ds: int, t: float, horizon: float) -> Optional[Tuple[List[float], bool]]:
        """Green probability of every whole second 0..horizon from ``t``, and whether it is green now."""
        got = self.profile(ds, t)
        if got is None:
            return None
        info, prof = got
        C = len(prof)
        now_green = self.h.code_at(ds, t) in GREEN
        groups = self._clusters(ds, info) if self.method == "cluster" and info.source != "flat" else []
        if not groups:
            return [prof[int((t + k - info.start) % C)] for k in range(int(horizon) + 1)], now_green
        # The running cycle: what was seen of it so far picks the closest group.
        nt = math.floor((t - info.start) / C)
        cs = info.start + nt * C
        seen = [self.h.code_at(ds, cs + s + 0.5) in GREEN for s in range(min(C, int(t - cs)))]
        eligible = [g for g in groups if g[0] >= self.cluster_min] or groups
        best = min(eligible, key=lambda g: (sum((g[1][s] >= 0.5) != o for s, o in enumerate(seen)), -g[0], g[2]))
        later = max(groups, key=lambda g: (g[0], -g[2]))[1] if self.cluster_later == "largest" else prof
        probs = []
        for k in range(int(horizon) + 1):
            x = t + k - info.start
            s = int(x % C)
            probs.append(best[1][s] if math.floor(x / C) == nt else later[s])
        return probs, now_green

    def classed_windows(self, ds: int, t: float, horizon: float) -> Optional[List[Tuple[float, float, str]]]:
        """Green stretches (relative to ``t``) with their class, "certain" or "probable".

        The present second counts as observed (certain when green). A future second is
        certain from ``p_certain`` on, probable from ``p_probable`` on, and never green
        inside the open ``unsure`` band. Unlike ``green_windows`` a running green is not
        stretched on a guess. ``None``: no forecast at all.
        """
        got = self._probs(ds, t, horizon)
        if got is None:
            return None
        probs, now_green = got
        lo, hi = self.unsure
        out: List[Tuple[float, float, str]] = []
        cur: Optional[str] = None
        start = 0.0
        for k in range(int(horizon) + 1):
            p = probs[k]
            if k == 0:
                c = "certain" if now_green else None
            elif p >= self.p_certain:
                c = "certain"
            elif p >= self.p_probable and not lo < p < hi:
                c = "probable"
            else:
                c = None
            if c != cur:
                if cur is not None:
                    out.append((start, float(k), cur))
                cur, start = c, float(k)
        if cur is not None:
            out.append((start, horizon + 1.0, cur))
        return out


class QualityMonitor:
    """How often the forecast was right in the last ``window`` seconds, per signal.

    As PrioBike's predictor does: every second ``s`` compare what the forecast
    made one second earlier (with the data up to ``s - 1``) said about ``s``
    with the state actually recorded at ``s``. Only the past is used. Seconds
    without a forecast or with an unknown state are not counted; with fewer
    than ``min_samples`` counted seconds the quality is ``None`` (unknown).

    ``status``: "hidden" below ``minimum`` (no forecast shown nor used),
    "certain" from ``certain_at`` on, otherwise "uncertain". An unknown quality
    is "uncertain": never certain, but not a reason to hide the light either.

    Stalled feed: as PrioBike (quality -1 when the data are more than 10
    minutes old), ``stale(t)`` is true when the whole feed (every datastream
    of the history) has had no row for more than ``max_age`` seconds; the
    world then withdraws the forecast. It is judged on the feed, not on one
    signal, because a signal can stay red for a long time (Gärtnerstraße's
    ds 9901 for 3328 s). Seconds of a stale feed are not compared. Limit: a
    history holding a single signal cannot tell a stopped feed from a long red.
    """

    def __init__(self, history: SignalHistory,
                 forecast: Callable[[int, float, float], Optional[List[Window]]],
                 window: int = 120, min_samples: int = 60,
                 certain_at: float = 0.9, minimum: float = 0.5, max_age: float = 600.0) -> None:
        self.h = history
        self.forecast = forecast
        self.window = int(window)
        self.min_samples = min_samples
        self.certain_at = certain_at
        self.minimum = minimum
        self.max_age = max_age
        self._samples: Dict[int, Deque[Tuple[int, bool]]] = {}
        self._last: Dict[int, int] = {}

    def stale(self, t: float) -> bool:
        """The feed has reported nothing for more than ``max_age`` seconds."""
        last = self.h.last_update(t)
        return last is not None and t - last > self.max_age

    def _sample(self, ds: int, s: int) -> Optional[bool]:
        code = self.h.code_at(ds, s)
        if code not in KNOWN or self.stale(s):
            return None
        w = self.forecast(ds, s - 1, 2)
        if w is None:
            return None
        predicted = any(a <= 1 < b for a, b in w)
        return predicted == (code in GREEN)

    def quality(self, ds: int, t: float) -> Optional[float]:
        now = int(math.floor(t))
        last = self._last.get(ds)
        if last is None or now < last:
            self._samples[ds] = deque()
            last = now - self.window
        q = self._samples[ds]
        for s in range(max(last, now - self.window) + 1, now + 1):
            ok = self._sample(ds, s)
            if ok is not None:
                q.append((s, ok))
        self._last[ds] = max(now, last)
        while q and q[0][0] <= now - self.window:
            q.popleft()
        if len(q) < self.min_samples:
            return None
        return sum(1 for _, ok in q if ok) / len(q)

    def status(self, q: Optional[float]) -> str:
        if q is None:
            return "uncertain"
        if q < self.minimum:
            return "hidden"
        return "certain" if q >= self.certain_at else "uncertain"


def merge_classes(cls: Sequence[Tuple[float, float, str]]) -> Tuple[List[Window], Optional[List[Window]]]:
    """(all green windows, adjacent stretches joined; the certain ones alone, or None
    when nothing is only probable)."""
    windows: List[Window] = []
    for a, b, _ in cls:
        if windows and abs(windows[-1][1] - a) < 1e-9:
            windows[-1] = (windows[-1][0], b)
        else:
            windows.append((a, b))
    if all(c == "certain" for _, _, c in cls):
        return windows, None
    return windows, [(a, b) for a, b, c in cls if c == "certain"]
