"""Fixed-time traffic light plans and their green windows, and an adaptive plan (Max Pressure or longest queue).

A plan is a cycle of phases. Each phase lasts some seconds and gives every
signal group a colour: ``G`` green, ``y`` yellow, ``r`` red. A signal group
is a set of approaches that always share the same colour; in the grid
networks of the base repository these are ``NS`` and ``EW``, like the
CycleRuleSet there.

Because the plan is fixed, the future is known exactly, and that is what
GLOSA needs: the next green windows for the approach the car is on.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from .committed import CONFLICT_YELLOW, EPS, GREEN, AgentTiming, committed_windows

Window = Tuple[float, float]


@dataclass
class Phase:
    duration: float
    states: Dict[str, str]  # group -> 'G' | 'y' | 'r'


@dataclass
class SignalPlan:
    phases: List[Phase]
    offset: float = 0.0
    groups: List[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.phases:
            raise ValueError("a plan needs at least one phase")
        if any(p.duration <= 0 for p in self.phases):
            raise ValueError("phase durations must be positive")
        if not self.groups:
            seen: List[str] = []
            for p in self.phases:
                for g in p.states:
                    if g not in seen:
                        seen.append(g)
            self.groups = seen

    @property
    def cycle(self) -> float:
        return sum(p.duration for p in self.phases)

    def _locate(self, t: float) -> Tuple[int, float]:
        """Phase index at absolute time ``t`` and seconds left in that phase."""
        tc = (t - self.offset) % self.cycle
        acc = 0.0
        for i, p in enumerate(self.phases):
            if tc < acc + p.duration - 1e-9:
                return i, acc + p.duration - tc
            acc += p.duration
        return len(self.phases) - 1, 0.0

    def locate(self, t: float) -> Tuple[int, float]:
        """Phase index at time ``t`` and the seconds left in it."""
        return self._locate(t)

    def state(self, t: float, group: str) -> str:
        i, _ = self._locate(t)
        return self.phases[i].states.get(group, "r")

    def phase_index(self, t: float) -> int:
        return self._locate(t)[0]

    def time_to_change(self, t: float, group: str) -> Tuple[float, str]:
        """Seconds until ``group`` changes colour, and the colour it changes to."""
        i, left = self._locate(t)
        current = self.phases[i].states.get(group, "r")
        elapsed = left
        n = len(self.phases)
        for k in range(1, n + 1):
            p = self.phases[(i + k) % n]
            s = p.states.get(group, "r")
            if s != current:
                return elapsed, s
            elapsed += p.duration
        return math.inf, current

    def green_windows(self, t: float, group: str, horizon: float = 240.0) -> List[Window]:
        """Green intervals for ``group`` from now (``t``) up to ``horizon`` seconds.

        Times in the result are relative to ``t``. A window already in
        progress starts at 0 or earlier (its true start), so callers can tell
        that the light is green right now.
        """
        i, left = self._locate(t)
        n = len(self.phases)
        cur_start = left - self.phases[i].duration  # <= 0
        segments: List[Tuple[float, float, str]] = []
        start = cur_start
        k = 0
        while start < horizon:
            p = self.phases[(i + k) % n]
            segments.append((start, start + p.duration, p.states.get(group, "r")))
            start += p.duration
            k += 1
            if k > 10_000:
                break
        windows: List[Window] = []
        for s, e, st in segments:
            if st != "G":
                continue
            if windows and abs(windows[-1][1] - s) < 1e-9:
                windows[-1] = (windows[-1][0], e)
            else:
                windows.append((s, e))
        return [(s, e) for s, e in windows if e > 0]


def two_group_plan(
    green_a: float,
    green_b: float,
    yellow: float = 3.0,
    all_red: float = 2.0,
    offset: float = 0.0,
    groups: Sequence[str] = ("NS", "EW"),
) -> SignalPlan:
    """The classic two-phase cycle: A green, A yellow, all red, B green, B yellow, all red."""
    a, b = groups
    phases = [
        Phase(green_a, {a: "G", b: "r"}),
        Phase(yellow, {a: "y", b: "r"}),
    ]
    if all_red > 0:
        phases.append(Phase(all_red, {a: "r", b: "r"}))
    phases += [
        Phase(green_b, {a: "r", b: "G"}),
        Phase(yellow, {a: "r", b: "y"}),
    ]
    if all_red > 0:
        phases.append(Phase(all_red, {a: "r", b: "r"}))
    return SignalPlan(phases=phases, offset=offset, groups=list(groups))


CONTROLS = ("fixed", "maxpressure", "longest")


class AdaptivePlan:
    """A light that decides its phase as it goes: Max Pressure or the longest queue (Piano, voce 23).

    ``greens`` are the green phases, each ``{group: 'G' | 'r'}``. Every ``delta`` seconds (at
    k * delta, from 0) the plan reads the queues given to ``update`` and picks the phase with the
    highest score. Max Pressure: for each phase the sum, over its green groups, of the stopped
    cars on the approach minus the mean of the stopped cars downstream (what ``update`` gets as
    ``(in, downstream)``). Longest: the phase whose green groups have the longest queue on the
    approach. A tie keeps the phase on, then takes the lowest index. No random numbers.

    Rules: a green lasts at least ``min_green`` (nothing is decided before) and never more than
    ``max_green``: the change is forced at the last decision for which the green does not pass the
    maximum (when ``elapsed + delta > max_green``), to the best of the other phases. A change goes
    through ``yellow`` seconds of yellow and ``all_red`` of all red, then the new green begins
    (``since`` is its exact start). With the defaults a green lasts from 10 s (never less) to 60 s when the plan has a 2 s all-red
    (the demo's); with no all-red the green starts 3 s after a decision, so it lasts from 12 s to 57 s.

    The future is not known, only what the rules commit the plan to: ``green_windows`` gives the
    *certain* windows only (``committed.committed_windows`` with a free choice of phase, as for any
    agent), from the state at the last ``update`` to the next decision. There are no likely windows:
    a red with no certain window is an empty list (the advice is to stop). During a yellow the next
    green is already decided (not future data), so it is certain from its start.
    """

    def __init__(self, greens: List[Dict[str, str]], control: str, delta: float = 5.0, yellow: float = 3.0,
                 min_green: float = 10.0, max_green: float = 60.0, all_red: float = 0.0) -> None:
        if control not in CONTROLS[1:]:
            raise ValueError(f"control is one of {CONTROLS[1:]}, not {control!r}")
        if len(greens) < 2:
            raise ValueError("an adaptive plan needs at least two green phases")
        self.greens = [dict(g) for g in greens]
        self.control = control
        self.delta = delta
        self.timing = AgentTiming(min_green=min_green, max_green=max_green, yellow=yellow, all_red=all_red,
                                  decision_interval=delta, decision_offset=0.0)
        self._on = [{g for g, c in ph.items() if c == "G"} for ph in self.greens]
        self.groups: List[str] = []
        for ph in self.greens:
            for g in ph:
                if g not in self.groups:
                    self.groups.append(g)
        self.cur, self.since = 0, 0.0           # the green on and its exact start
        self.nxt: Optional[int] = None          # during a yellow: the green that follows
        self.y_start = self.y_end = 0.0
        self.t_u = 0.0                          # time of the last update
        self._last_d = 0.0                      # the last decision made (the start counts as one)

    @classmethod
    def from_plan(cls, plan: SignalPlan, control: str, **kwargs) -> "AdaptivePlan":
        """The green phases of a fixed plan (those with a G and no y) and its all red: the first
        phase with neither G nor y that follows a yellow. ``all_red`` can be given to override it."""
        greens = []
        all_red = None
        prev_yellow = False
        for ph in plan.phases:
            has_g = any(c == "G" for c in ph.states.values())
            has_y = any(c == "y" for c in ph.states.values())
            if has_g and not has_y:
                greens.append({g: "G" if ph.states.get(g) == "G" else "r" for g in plan.groups})
            elif not has_g and not has_y and prev_yellow and all_red is None:
                all_red = ph.duration
            prev_yellow = has_y
        kwargs.setdefault("all_red", all_red or 0.0)
        return cls(greens, control, **kwargs)

    @property
    def cycle(self) -> None:
        return None            # no cycle: the length of each green is decided as it goes

    # -- deciding ---------------------------------------------------------------------------

    def _score(self, i: int, queues: Dict[str, Tuple[float, float]],
               movements: Optional[Dict[str, List[Tuple[float, float]]]] = None) -> float:
        groups = [g for g in self.greens[i] if g in self._on[i]]
        if self.control == "maxpressure":
            total = 0.0
            for g in groups:
                if movements is not None and g in movements:     # per movement: queue in minus queue out
                    total += sum(a - b for a, b in movements[g])
                else:                                            # no detail: the group's figures
                    a, b = queues.get(g, (0.0, 0.0))
                    total += a - b
            return total
        return max((queues.get(g, (0.0, 0.0))[0] for g in groups), default=0.0)

    def _finish_yellow(self, x: float) -> None:
        if self.nxt is not None and self.y_end <= x + EPS:
            self.cur, self.since, self.nxt = self.nxt, self.y_end, None

    def _decide(self, d: float, queues: Dict[str, Tuple[float, float]],
                movements: Optional[Dict[str, List[Tuple[float, float]]]] = None) -> None:
        if self.nxt is not None:
            return                                   # a yellow is under way
        elapsed = d - self.since
        if elapsed < self.timing.min_green - EPS:
            return
        scores = [self._score(i, queues, movements) for i in range(len(self.greens))]
        forced = self.timing.max_green is not None and elapsed + self.delta > self.timing.max_green + EPS
        others = [j for j in range(len(scores)) if j != self.cur]
        if forced:
            best = max(others, key=lambda j: (scores[j], -j))
        else:
            top = max(scores)
            best = self.cur if scores[self.cur] >= top - 1e-9 else min(j for j in range(len(scores))
                                                                       if scores[j] >= top - 1e-9)
        if best != self.cur:
            self.nxt, self.y_start, self.y_end = best, d, d + self.timing.yellow + self.timing.all_red

    def update(self, t: float, queues: Dict[str, Tuple[float, float]],
               movements: Optional[Dict[str, List[Tuple[float, float]]]] = None) -> None:
        """Advance to time ``t`` (never back) with the queues read now: group -> (stopped cars on
        the approach, stopped cars downstream, as a mean). ``movements``, if given, is group -> one
        (stopped cars of that movement on the approach, stopped cars on the road it leads to) for
        each movement of the group: Max Pressure then sums those differences. Decisions due since
        the last call are made."""
        if t < self.t_u - EPS:
            raise ValueError("time must not go back")
        d = self._last_d + self.delta
        while d <= t + EPS:
            self._finish_yellow(d)
            self._decide(d, queues, movements)
            self._last_d = d
            d += self.delta
        self._finish_yellow(t)
        self.t_u = max(t, self.t_u)

    # -- what is on, and what is sure ---------------------------------------------------------

    def state(self, t: float, group: str) -> str:
        """``G``/``y``/``r`` now (``t`` at the last update); later than that ``G`` only inside a
        certain window and ``r`` otherwise (the future is not known)."""
        if t > self.t_u + EPS:
            x = t - self.t_u
            return "G" if any(s <= x < e for s, e in self.green_windows(self.t_u, group, x + 1.0)) else "r"
        on = group in self._on[self.cur]
        if self.nxt is None:
            return "G" if on else "r"
        if on:
            if group in self._on[self.nxt]:
                return "G"
            return "y" if t < self.y_start + self.timing.yellow - EPS else "r"    # then all red
        return "r"

    def time_to_change(self, t: float, group: str) -> Tuple[float, str]:
        """In a yellow: the seconds left and ``r``; otherwise no countdown (the plan does not know)."""
        st = self.state(t, group)
        if st == "y":
            return max(self.y_start + self.timing.yellow - t, 0.0), "r"
        return math.inf, st

    def green_windows(self, t: float, group: str, horizon: float = 240.0) -> List[Window]:
        """Certain green windows of ``group`` relative to ``t``, only from the last update to the next
        decision: outside that nothing is known, so no window (never a guess of green)."""
        nxt_d = self._last_d + self.delta
        if t < self.t_u - EPS or t >= nxt_d - EPS:
            return []
        # the decision at ``_last_d`` is already made: for the rules the next one is a whole delta on
        now = max(t, self._last_d + 1e-3)
        timing = self.timing
        if self.nxt is not None and t < self.y_end:
            if group in self._on[self.nxt] and group not in self._on[self.cur]:
                w = committed_windows(CONFLICT_YELLOW, self.y_start, now, timing, horizon + 1.0, between=None)
            else:
                return []                            # red, or yellow now: no certain window
        else:
            idx, since = (self.cur, self.since) if self.nxt is None else (self.nxt, self.y_end)
            if group not in self._on[idx]:
                return []                            # red: with a free choice of phase, nothing is sure
            w = committed_windows(GREEN, since, now, timing, horizon + 1.0, between=None)
        out: List[Window] = []
        for s, e in w.certain:
            s, e = max(now + s - t, 0.0), min(now + e - t, horizon)
            if e > s + EPS:
                out.append((round(s, 3), round(e, 3)))
        return out
