"""Green windows a traffic-light agent is committed to (Piano DriveNow, punto 7).

An adaptive controller (LibSignal, or the PPO agent of the repository DriveNow came from)
decides its next phase as it goes, so the future of its lights is not known. What it
cannot do is break its own rules: a green lasts at least ``min_green``, the agent only
decides every ``decision_interval`` seconds, a change always goes through ``yellow`` (and
``all_red``), and with ``max_green`` a green ends by then at the latest. From the present
state alone (which phase is on, since when) those rules give

* *certain* windows: the light is green then whatever the agent decides;
* *likely* windows: green if the agent keeps the phase as long as it may (to ``max_green``),
  or switches as soon as it may (the next green). A suspected timing, not a commitment.

Nothing here reads a future plan: only the current phase and its elapsed time. Times are
seconds; windows are relative to ``now``, like every ``windows_fn`` of the Advisor.

``committed_windows`` is the pure function. ``CommittedSignalSource`` applies it to a
SUMO grid through a TraCI connection (two green phases, each followed by its yellow, as in
the repository's grids) and is a ``windows_fn`` for the Advisor or LibSignalAdvisor.

It reads the present state in one of two ways (``state_from``). The default is
``"colors"``: the phase index is never read unless ``"program"`` is asked for by name.

* ``"program"``: phase index and elapsed time of the program in the network file. Right
  only when the agent drives that program with setPhase/setPhaseDuration, as the PPO agent
  of tools/ppo_bench.py does; it must be asked for explicitly.
* ``"colors"`` (default): only the colours shown (``getRedYellowGreenState``), observed with
  ``observe(t)`` at every step. Needed with LibSignal, which installs its own program
  (``<id>_rl``, greens first and yellows after) and calls setPhase at every step, so the
  phase index and the elapsed time of the XML mean nothing. A change seen between two
  observations happened somewhere in between: the certain windows are those that hold for
  both ends of that interval. Until a change has been seen the source abstains (None).
  The rules must be the true ones, the yellow included. Each change between the two greens
  is checked against ``yellow + all_red``: from the observations around it the true length
  lies strictly between ``d_min`` and ``d_max``; if the length of the rules does not (a
  direct switch when the rules say there is a yellow, an intermediate phase when they say
  there is none, or one of another length, even by one second), the light goes into
  ``inconsistent`` and gets no window from then on. No certain window is given before the
  light has shown one whole change green → (intermediate) → green that keeps the rules
  (``verified``). To start again (new rules, a reset of the simulation) create a new
  source; do not observe during LibSignal's start-up, whose program still has its own
  yellows. LibSignal's «yellow» phases show 'r' on the links that lose their green: any
  colours that are neither green of the program count as the intermediate phase. Colours
  read more than ``max_age`` seconds before the call are too old: no window.
"""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

Window = Tuple[float, float]

GREEN, YELLOW, CONFLICT_GREEN, CONFLICT_YELLOW = "green", "yellow", "conflict_green", "conflict_yellow"
EPS = 1e-6


@dataclass(frozen=True)
class AgentTiming:
    """The rules the agent keeps. ``max_green`` None: it may hold a green for ever."""

    min_green: float = 5.0
    max_green: Optional[float] = None
    yellow: float = 3.0
    all_red: float = 0.0
    decision_interval: float = 1.0
    decision_offset: float = 0.0   # decisions at offset + k * interval

    def __post_init__(self) -> None:
        if self.decision_interval <= 0 or self.min_green < 0 or self.yellow < 0 or self.all_red < 0:
            raise ValueError("decision_interval must be positive; min_green, yellow, all_red not negative")
        if self.max_green is not None and self.max_green < self.min_green:
            raise ValueError("max_green below min_green")

    def decision_at_or_after(self, t: float) -> float:
        """The first decision instant at ``t`` or later."""
        k = math.ceil((t - self.decision_offset) / self.decision_interval - EPS)
        return self.decision_offset + k * self.decision_interval

    def earliest_end(self, green_start: float, now: float) -> float:
        """Soonest a green that began at ``green_start`` can end, seen at ``now``."""
        end = self.decision_at_or_after(max(green_start + self.min_green, now))
        latest = self.latest_end(green_start)
        return end if latest is None else min(end, latest)

    def latest_end(self, green_start: float) -> Optional[float]:
        """Latest it can end: the first decision once ``max_green`` is reached; None without a maximum."""
        if self.max_green is None:
            return None
        return self.decision_at_or_after(green_start + self.max_green)


@dataclass
class Committed:
    certain: List[Window] = field(default_factory=list)
    likely: List[Window] = field(default_factory=list)


def _clip(windows: Sequence[Window], now: float, horizon: float) -> List[Window]:
    out = []
    for s, e in windows:
        s, e = max(s - now, 0.0), min(e - now, horizon)
        if e > s + EPS:
            out.append((round(s, 3), round(e, 3)))
    return out


def phase_kind(state: str) -> str:
    """``'yellow'`` when the phase shows y/Y, ``'green'`` when it shows G/g (and no yellow),
    else ``'red'``. Read from the colours, never from the phase index: a program may have
    any number of greens and its yellows are not at the odd indices."""
    if any(c in "yY" for c in state):
        return "yellow"
    if any(c in "Gg" for c in state):
        return "green"
    return "red"


def yellow_after(states: Sequence[str], phase: int) -> Optional[int]:
    """Index of the first yellow phase after the green ``phase`` of a program (cyclic), read from
    the colours; None if ``phase`` is not a green or a green comes before any yellow. For an agent
    that ends a green by jumping to its yellow (tools/ppo_bench.py): never ``phase + 1`` by assumption."""
    n = len(states)
    if phase_kind(states[phase]) != "green":
        return None
    for j in range(1, n):
        i = (phase + j) % n
        kind = phase_kind(states[i])
        if kind == "yellow":
            return i
        if kind == "green":
            return None
    return None


def committed_windows(state: str, since: float, now: float, timing: AgentTiming,
                      horizon: float = 180.0, *, between: Optional[int] = 0) -> Committed:
    """Certain and likely green windows of one movement, relative to ``now``.

    ``state`` is the movement's situation now and ``since`` when it began:
    ``green`` (its green began at ``since``), ``yellow`` (its yellow began at ``since``),
    ``conflict_green`` (another phase's green began at ``since``) or ``conflict_yellow``
    (the other phase's yellow began at ``since``: this movement is next).

    ``between`` says how the agent may order its phases while this movement is red:

    * ``0`` (default): the green on is the only one before ours (two greens, as before);
    * ``k > 0``: fixed order, ``k`` other greens come after the one on and before ours, each
      lasting at least ``min_green`` and, with a maximum, at most ``max_green``. Every one of
      them is shown (a phase the agent skips is not covered: use ``None``);
    * ``None``: the agent may pick any phase next: while this movement is red or yellow there
      is no certain window, only a likely one. The green in progress stays certain.
    """
    t = timing
    change = t.yellow + t.all_red
    if state == YELLOW:      # another phase gets its green next, then this one
        return committed_windows(CONFLICT_GREEN, since + change, now, t, horizon, between=between)
    if state == GREEN:
        end = t.earliest_end(since, now)
        latest = t.latest_end(since)
        certain = [(now, end)]
        likely = [(now, latest)] if latest is not None else [(now, now + horizon)]
        return Committed(_clip(certain, now, horizon), _clip(likely, now, horizon))
    if state == CONFLICT_YELLOW:
        start = since + change
        end = t.earliest_end(start, max(now, start))
        latest = t.latest_end(start)
        certain = [(start, end)]
        likely = [(start, latest if latest is not None else start + horizon)]
        return Committed(_clip(certain, now, horizon), _clip(likely, now, horizon))
    if state == CONFLICT_GREEN:
        first = t.earliest_end(since, now) + change      # soonest this movement turns green
        if between is None:                               # any phase may come first: nothing sure
            return Committed([], _clip([(first, first + t.min_green)], now, horizon))
        last: Optional[float] = None if t.max_green is None else t.latest_end(since) + change
        for _ in range(between):                          # each green in between, in its fixed order
            first = t.earliest_end(first, first) + change
            if last is not None:
                last = t.latest_end(last) + change
        certain: List[Window] = []
        if last is not None:
            hold = t.earliest_end(first, max(now, first))  # a green that began at ``first`` lasts to here
            if last < hold:
                certain.append((last, hold))
            likely = [(last, last + t.min_green)]
        else:
            likely = [(first, first + t.min_green)]
        return Committed(_clip(certain, now, horizon), _clip(likely, now, horizon))
    raise ValueError(f"unknown state {state!r}")


# -- a SUMO grid driven by an agent -------------------------------------------------

@dataclass
class _Movement:
    tl: str
    links: Tuple[int, ...]
    green: int       # phase index of its green
    yellow: int      # its yellow, after that green
    other: int       # the green that follows its own in the program (the other one with two greens)
    other_yellow: int
    other_links: Tuple[int, ...] = ()   # links green in the conflicting green (state from the colours)
    order: Tuple[int, ...] = ()         # the green phases of the light, in program order
    yellows: Tuple[Tuple[int, int], ...] = ()   # (green phase, the yellow phase after it) for each green


def _intersect(a: Sequence[Window], b: Sequence[Window]) -> List[Window]:
    out = []
    for s1, e1 in a:
        for s2, e2 in b:
            s, e = max(s1, s2), min(e1, e2)
            if e > s + EPS:
                out.append((s, e))
    return out


class CommittedSignalSource:
    """``windows_fn`` from the live state of agent-controlled SUMO lights.

    ``mode``: ``"certain"`` returns only the certain windows (the windows_fn contract of
    LibSignalAdvisor: guaranteed greens, flagged certain), None when there are none;
    ``"committed"`` returns the certain windows, flagged certain, when they tell all there is
    to tell (the likely ones are no longer); otherwise the likely windows, flagged not certain,
    so the advice uses them only for small changes (glosa.advise).

    ``record`` keeps every certain window handed out as absolute times, for ``check``.

    ``order`` (programs with more than two greens, state from the program): ``"free"`` (default)
    the agent may pick any phase next, so a red movement has no certain window; ``"fixed"`` the
    phases come in the order of the program, each one shown for at least ``min_green``.
    **WARNING: an agent that skips phases breaks ``"fixed"``** (its sum of minimums is too late and
    a certain window can be false, see tests/test_committed.py): for such agents use ``"free"``.
    From the colours alone (``state_from="colors"``) with more than two greens only the green in
    progress is certain, whatever ``order``.
    """

    def __init__(self, conn, net_path: str, timing: AgentTiming, mode: str = "committed",
                 horizon: float = 180.0, record: bool = False, state_from: str = "colors",
                 max_age: float = 0.5, order: str = "free") -> None:
        if order not in ("free", "fixed"):
            raise ValueError("order is 'free' or 'fixed'")
        if mode not in ("certain", "committed"):
            raise ValueError("mode is 'certain' or 'committed'")
        if state_from not in ("program", "colors"):
            raise ValueError("state_from is 'program' or 'colors'")
        self.conn, self.timing, self.mode, self.horizon = conn, timing, mode, horizon
        self.state_from = state_from
        # "free": the agent may pick any phase next (with more than two greens nothing is certain
        # while a movement is red); "fixed": the phases come in the order of the program.
        self.order = order
        # colours: movement key -> (state or None, change seen after, change seen at or before)
        self._seen: Dict[Tuple[str, Optional[str]], Tuple[Optional[str], Optional[float], Optional[float]]] = {}
        self._observed_at: Optional[float] = None
        self.max_age = max_age                          # s: older colours give no window
        self.inconsistent: set = set()                  # lights whose changes break the rules
        self.verified: set = set()                      # lights that showed a change keeping them
        # light -> [class ('A', 'B' or 'mid'), entered the class after, at or before, last green]
        self._tl: Dict[str, list] = {}
        self._greens = _program_greens(net_path) if state_from == "colors" else {}
        self.movements: Dict[Tuple[str, Optional[str]], _Movement] = _movements(net_path)
        self.record = record
        self.promised: Dict[Tuple[str, Optional[str]], List[Window]] = {}
        self._cache: Dict[Tuple[str, Optional[str]], object] = {}
        self._cache_t: Optional[float] = None
        self.calls = self.certain_given = self.likely_given = 0

    def observe(self, now: float) -> None:
        """Read the colours shown now (``state_from="colors"``; a no-op otherwise).
        Call once per simulation step, after the step."""
        if self.state_from != "colors":
            return
        if self._observed_at is not None and now <= self._observed_at + EPS:
            raise ValueError("observations must advance in time; recreate the source after a reset")
        states: Dict[str, str] = {}
        for key, m in self.movements.items():
            if m.tl not in states:
                states[m.tl] = self.conn.trafficlight.getRedYellowGreenState(m.tl)
                self._follow_light(m.tl, states[m.tl], now)
            st = _colour_state(states[m.tl], m)
            old = self._seen.get(key)
            if old is None:
                self._seen[key] = (st, None, None)          # no change seen yet: since unknown
            elif old[0] != st:
                self._seen[key] = (st, self._observed_at, now)
        self._observed_at = now

    def _follow_light(self, tl: str, state: str, now: float) -> None:
        """Check each change between the two greens against yellow + all_red.

        A change seen between the observations at ``lo`` and ``hi`` happened in (lo, hi]; the
        intermediate phase therefore lasted strictly between ``d_min`` (left after the last
        observation that still showed it, entered at or before the first) and ``d_max``.
        The length of the rules must lie in that open interval (EPS only for rounding).
        A consistent change verifies the light only if it was measured finely enough to rule
        out rules wrong by 1 s: ``change - 1 <= d_min`` and ``d_max <= change + 1`` (hence
        ``d_max - d_min <= 2``), or ``hi - lo <= 1`` for a direct change; a coarser one
        neither verifies nor accuses."""
        greens = self._greens.get(tl)
        if greens is None or tl in self.inconsistent:
            return
        cls = _green_class(state, greens)
        change = self.timing.yellow + self.timing.all_red
        prev = self._tl.get(tl)
        lo, hi = self._observed_at, now
        if prev is None:
            self._tl[tl] = [cls, None, None, cls if cls != "mid" else None]
            return
        bad = whole = False
        if cls == prev[0]:
            # still in the intermediate phase: it has lasted more than now - (entered at or before)
            bad = cls == "mid" and prev[2] is not None and change <= now - prev[2] + EPS
        elif cls == "mid":                              # a green ends
            bad = change <= EPS                         # the rules say there is no intermediate phase
            prev[:3] = [cls, lo, hi]
        elif prev[0] == "mid":                          # the next green begins
            if prev[1] is not None and prev[3] is not None:
                d_min, d_max = lo - prev[2], hi - prev[1]
                bad = change <= d_min + EPS or change >= d_max - EPS or prev[3] == cls
                # a proof only if measured finely enough to rule out rules wrong by 1 s:
                # (d_min, d_max) must leave out change - 1 and change + 1 (so it is at most
                # 2 s wide, each edge within 1 s, and placed around the rules' length)
                whole = d_min >= change - 1.0 - EPS and d_max <= change + 1.0 + EPS
            self._tl[tl] = [cls, lo, hi, cls]
        else:                                           # straight from one green to the other
            bad = change >= (hi - lo) - EPS             # it lasted less than hi - lo
            whole = hi - lo <= 1.0 + EPS                # a proof only if seen within 1 s
            self._tl[tl] = [cls, lo, hi, cls]
        if bad:
            self.inconsistent.add(tl)
            self.verified.discard(tl)
        elif whole:
            self.verified.add(tl)

    def state(self, m: _Movement, now: float) -> Tuple[str, float, Optional[int]]:
        """(situation, since, between) of a movement from the light's program (``state_from="program"``).

        ``between`` is what ``committed_windows`` needs: the greens that come between the one on
        (or next) and this movement's, in a fixed order; None when the order is free."""
        if self.state_from == "colors":
            raise ValueError("with state_from='colors' use windows(): the start is an interval")
        tl = self.conn.trafficlight
        phase = tl.getPhase(m.tl)
        elapsed = tl.getPhaseDuration(m.tl) - (tl.getNextSwitch(m.tl) - now)
        since = now - max(elapsed, 0.0)
        change = self.timing.yellow + self.timing.all_red
        n = len(m.order)

        def between(green: int) -> Optional[int]:
            """Greens strictly between ``green`` (the one on or next) and ours."""
            if n == 2 or self.order == "fixed":
                return (m.order.index(m.green) - m.order.index(green)) % n - 1
            return None

        if phase == m.green:
            return GREEN, since, 0
        if phase in m.order:
            return CONFLICT_GREEN, since, between(phase)
        for g, y in m.yellows:
            if phase == y:           # the yellow of green ``g``: the next green follows it
                nxt = m.order[(m.order.index(g) + 1) % n]
                if g == m.green:
                    return YELLOW, since, (n - 2 if (n == 2 or self.order == "fixed") else None)
                if nxt == m.green and (n == 2 or self.order == "fixed"):
                    return CONFLICT_YELLOW, since, 0
                return CONFLICT_GREEN, since + change, between(nxt)
        raise ValueError(f"{m.tl}: phase {phase} is not part of its program")

    def windows(self, edge: str, next_edge: Optional[str], now: float) -> Optional[Committed]:
        m = self.movements.get((edge, next_edge)) or self.movements.get((edge, None))
        if m is None:
            return None
        if self.state_from == "colors":
            key = (edge, next_edge) if (edge, next_edge) in self.movements else (edge, None)
            st, lo, hi = self._seen.get(key, (None, None, None))
            if st is None or lo is None or self._observed_at is None or now + EPS < self._observed_at:
                return None      # unknown colours, or no change seen yet: abstain
            if now - self._observed_at > self.max_age or m.tl in self.inconsistent:
                return None      # colours too old, or the light does not keep the rules given
            many = len(m.order) > 2
            if many and st != GREEN:
                # More than two greens: from the colours alone the next green is not known, so a
                # movement that is red or yellow has no window; only the green in progress is certain.
                return Committed([], [])
            between = None if many else 0
            a = committed_windows(st, lo, now, self.timing, self.horizon, between=between)
            if m.tl not in self.verified:   # the rules not yet seen at work: nothing is certain
                return Committed([], a.likely)
            b = committed_windows(st, hi, now, self.timing, self.horizon, between=between)
            return Committed(_intersect(a.certain, b.certain), a.likely)
        state, since, between = self.state(m, now)
        return committed_windows(state, since, now, self.timing, self.horizon, between=between)

    def __call__(self, edge: str, next_edge: Optional[str], now: float):
        if self._cache_t != now:
            self._cache, self._cache_t = {}, now
        key = (edge, next_edge)
        if key in self._cache:
            return self._cache[key]
        self.calls += 1
        w = self.windows(edge, next_edge, now)
        out = None
        if w is not None:
            m = self.movements.get(key) or self.movements[(edge, None)]
            group = f"{m.tl}:{m.green}"
            if w.certain and (self.mode == "certain" or w.certain == w.likely):
                out = (w.certain, group, True)
                self.certain_given += 1
                if self.record:
                    self._promise(key, w.certain, now)
            elif self.mode == "committed" and w.likely:
                out = (w.likely, group, False)
                self.likely_given += 1
        self._cache[key] = out
        return out

    def _promise(self, key, windows: Sequence[Window], now: float) -> None:
        lst = self.promised.setdefault(key, [])
        for s, e in windows:
            s, e = now + s, now + e
            if lst and s <= lst[-1][1] + EPS:
                lst[-1] = (min(lst[-1][0], s), max(lst[-1][1], e))
            else:
                lst.append((s, e))

    def check(self, now: float, tolerance: float) -> List[Tuple[str, Optional[str]]]:
        """Movements promised green at ``now`` (more than ``tolerance`` inside a certain window)
        whose SUMO light is not green. An empty list: no false promise right now."""
        wrong = []
        states: Dict[str, str] = {}
        for key, lst in self.promised.items():
            if not any(s + tolerance < now < e - tolerance for s, e in lst):
                continue
            m = self.movements.get(key) or self.movements[(key[0], None)]
            if m.tl not in states:
                states[m.tl] = self.conn.trafficlight.getRedYellowGreenState(m.tl)
            if not all(states[m.tl][i] in "Gg" for i in m.links):
                wrong.append(key)
        return wrong


def _program_phases(states: Sequence[str]) -> Optional[Tuple[Tuple[int, ...], Tuple[Tuple[int, int], ...]]]:
    """(green phases in order, (green, its yellow) pairs) of a program, or None when it is not
    one this source can tell: fewer than two greens, or a green not followed (cyclically) by
    exactly one yellow phase before the next green. Phases are told apart by their colours
    (``phase_kind``), not by their index."""
    kinds = [phase_kind(st) for st in states]
    greens = tuple(i for i, k in enumerate(kinds) if k == "green")
    if len(greens) < 2:
        return None
    pairs = []
    n = len(states)
    for pos, g in enumerate(greens):
        nxt = greens[(pos + 1) % len(greens)]
        between_ = [(g + j) % n for j in range(1, (nxt - g) % n or n)]
        if len(between_) != 1 or kinds[between_[0]] != "yellow":
            return None
        pairs.append((g, between_[0]))
    return greens, tuple(pairs)


def _movements(net_path: str) -> Dict[Tuple[str, Optional[str]], _Movement]:
    """(approach edge, next edge or None) -> its links and phases, for programs with two or more greens.

    A light with fewer than two greens, or whose phases are not green, one yellow, green...,
    is left out; so is a movement that is green in more than one phase (or never)."""
    root = ET.parse(net_path).getroot()
    programs = {}
    for tl in root.iter("tlLogic"):
        programs[tl.attrib["id"]] = [p.attrib["state"] for p in tl.iter("phase")]
    links: Dict[Tuple[str, str], Dict[Optional[str], List[int]]] = {}
    for c in root.iter("connection"):
        if "tl" in c.attrib:
            per = links.setdefault((c.attrib["tl"], c.attrib["from"]), {})
            per.setdefault(c.attrib["to"], []).append(int(c.attrib["linkIndex"]))
            per.setdefault(None, []).append(int(c.attrib["linkIndex"]))
    out: Dict[Tuple[str, Optional[str]], _Movement] = {}
    for (tl, frm), per in links.items():
        states = programs.get(tl)
        shape = _program_phases(states) if states else None
        if shape is None:
            continue
        order, yellows = shape
        yellow_of = dict(yellows)
        for to, idx in per.items():
            mine = [p for p in order if all(i < len(states[p]) and states[p][i] in "Gg" for i in idx)]
            if len(mine) != 1:
                continue   # never green, or green in several phases: not a movement this source can tell
            g = mine[0]
            o = order[(order.index(g) + 1) % len(order)]
            other_links = tuple(sorted({i for p in order if p != g for i, c in enumerate(states[p]) if c in "Gg"}))
            out[(frm, to)] = _Movement(tl, tuple(sorted(set(idx))), g, yellow_of[g], o, yellow_of[o],
                                       other_links, order, yellows)
    return out


def _program_greens(net_path: str) -> Dict[str, Tuple[Tuple[int, ...], ...]]:
    """light -> for each green of its program, in order, the links green in it."""
    out = {}
    for tl in ET.parse(net_path).getroot().iter("tlLogic"):
        states = [p.attrib["state"] for p in tl.iter("phase")]
        shape = _program_phases(states)
        if shape is not None:
            out[tl.attrib["id"]] = tuple(tuple(i for i, c in enumerate(states[p]) if c in "Gg") for p in shape[0])
    return out


def _green_class(state: str, greens: Sequence[Tuple[int, ...]]) -> object:
    """The index of the green the colours show (all its links green and no link green that only
    another green has), or 'mid' for anything else."""
    def lit(i):
        return i < len(state) and state[i] in "Gg"

    for k, links in enumerate(greens):
        others = set().union(*(g for j, g in enumerate(greens) if j != k)) - set(links)
        if all(lit(i) for i in links) and not any(lit(i) for i in others):
            return k
    return "mid"


def _colour_state(state: str, m: _Movement) -> Optional[str]:
    """The movement's situation from the colours alone, or None when they do not tell."""
    mine = [state[i] if i < len(state) else "?" for i in m.links]
    if all(c in "Gg" for c in mine):
        return GREEN
    if any(c in "yY" for c in mine):
        return YELLOW
    if any(c in "yY" for c in state):
        return CONFLICT_YELLOW
    if any(state[i] in "Gg" for i in m.other_links if i < len(state)) and all(c in "rs" for c in mine):
        return CONFLICT_GREEN
    return None
