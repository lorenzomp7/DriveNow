"""Permanent archive of the lights' timings (voce 77): SQLite in WAL mode, one owner process, standard library only.

For every light (an OpenStreetMap node), approach (the road that reaches the stop line), exit (``verso``, only where
the source knows it: Hamburg's feed), time band and kind of day, the archive keeps how often each second of the
cycle was green or red (as ``CyclePredictor`` does, TU Dresden study) and the last observation. Nothing else: no
pseudonym, no position, no full date (only the day number of the last update of a row).

- Band (``fascia``): 6-9, 9-16, 16-19, 19-22, night (22-6). Kind of day: ``feriale``, ``sabato``, ``festivo`` (Sunday
  and holidays). Both from the local time of the lights: ``DRIVENOW_TZ`` (default Europe/Berlin). Holidays: the Italian
  national ones (fixed dates, Easter and Easter Monday computed) plus ``DRIVENOW_FESTIVI`` (``MM-DD`` or
  ``AAAA-MM-DD``, comma separated). Limit: Hamburg's own holidays are not in the list.
- Second of the cycle: ``floor(seconds since local midnight) mod cycle``, one convention for every source, so days add up.
  A light not synchronised with midnight flattens the profile: no second reaches the threshold and the answer is
  "unknown" or low, never a false green.
- Unknown is never green: a second without data counts as not green, and with fewer than ``cicli_min`` cycles, or
  data older than ``eta_max_giorni``, the forecast is None ("non conosciuto").
- Requests never read the database: they read a copy in memory, loaded at start and updated at every write. The
  writes are kept in memory and a thread (``archivio``) saves them every 10 s in one transaction. A sudden stop loses at
  most those 10 s.
- One process owns the file: an exclusive lock ``semafori.db.lock`` (``flock``, ``msvcrt`` on Windows). Occupied lock,
  folder not writable or time zone not loaded: ``SignalStore.apri`` returns None and the server runs without archive
  (every light unknown, as before).
- Daily safety copy with sqlite3's ``backup`` in ``backup/`` of the same folder (last 7): it protects from a damaged
  database, not from losing the machine or the volume.
- ``cicli`` (distinct cycles seen) is counted when the cycle index grows; events arriving out of order are not counted
  twice (the count can be lower than the truth, never higher).

The cell of a light is the cell of voce 76 (``cells.codice_cella``, about 2 x 2 km): the same code names the map cell that holds
its node. Rows written with the earlier provisional cell are recalculated when the archive opens.
"""

from __future__ import annotations

import atexit
import datetime
import math
import os
import re
import sqlite3
import sys
import threading
import time
import zoneinfo
from typing import Callable, Dict, List, Optional, Tuple

try:                                    # one owner of the file
    import fcntl
except ImportError:                     # Windows
    fcntl = None
    try:
        import msvcrt
    except ImportError:
        msvcrt = None

from .cells import codice_cella      # noqa: F401  (also exported from here)
from .hamburg.signals import merge_classes

FASCE = ("6-9", "9-16", "16-19", "19-22", "notte")
TIPI = ("feriale", "sabato", "festivo")
CICLO_MIN, CICLO_MAX = 30, 150
CICLI_MIN_DEFAULT = 10
ETA_MAX_GIORNI_DEFAULT = 30
CAMPIONI_MIN_SECONDO_DEFAULT = 3    # observations of a second below which it is not a datum (both colours also needed, see finestre)
P_SICURO, P_PROBABILE, INCERTO = 0.95, 0.5, (0.3, 0.7)    # as CyclePredictor.classed_windows
ORIZZONTE = 120.0
BACKUP_COPIE = 7
EPOCA_GIORNO = 719163            # datetime.date(1970, 1, 1).toordinal()
FESTIVI_FISSI = {(1, 1), (1, 6), (4, 25), (5, 1), (6, 2), (8, 15), (11, 1), (12, 8), (12, 25), (12, 26)}

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (chiave TEXT PRIMARY KEY, valore TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS semafori (
  id TEXT PRIMARY KEY,
  lat REAL NOT NULL, lon REAL NOT NULL,
  cella TEXT NOT NULL,
  rete TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS osservazioni (
  semaforo TEXT NOT NULL REFERENCES semafori(id),
  accesso TEXT NOT NULL, verso TEXT NOT NULL DEFAULT '',
  fascia TEXT NOT NULL CHECK (fascia IN ('6-9','9-16','16-19','19-22','notte')),
  tipo_giorno TEXT NOT NULL CHECK (tipo_giorno IN ('feriale','sabato','festivo')),
  ciclo INTEGER NOT NULL CHECK (ciclo BETWEEN 30 AND 150),
  secondo INTEGER NOT NULL,
  verdi INTEGER NOT NULL DEFAULT 0, rossi INTEGER NOT NULL DEFAULT 0, partenze INTEGER NOT NULL DEFAULT 0,
  giorno INTEGER NOT NULL,
  PRIMARY KEY (semaforo, accesso, verso, fascia, tipo_giorno, ciclo, secondo),
  CHECK (secondo >= 0 AND secondo < ciclo)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS ultima_osservazione (
  semaforo TEXT NOT NULL, accesso TEXT NOT NULL, verso TEXT NOT NULL DEFAULT '',
  fascia TEXT NOT NULL, tipo_giorno TEXT NOT NULL,
  ciclo INTEGER NOT NULL,
  t REAL NOT NULL,
  cicli INTEGER NOT NULL,
  ultimo_ciclo INTEGER NOT NULL,
  fonte TEXT NOT NULL CHECK (fonte IN ('amburgo','auto')),
  PRIMARY KEY (semaforo, accesso, verso, fascia, tipo_giorno)
) WITHOUT ROWID;
"""


def _log(testo: str) -> None:
    print("archivio semafori: " + testo, file=sys.stderr, flush=True)       # never paths, positions or tokens


def _intero_da_env(environ, nome: str, default: int) -> int:
    try:
        n = int(str(environ.get(nome, "")).strip())
    except ValueError:
        return default
    return n if n > 0 else default


def pasqua(anno: int) -> datetime.date:
    """Easter Sunday (Gregorian calendar, Meeus/Jones/Butcher)."""
    a, b, c = anno % 19, anno // 100, anno % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    el = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * el) // 451
    mese = (h + el - 7 * m + 114) // 31
    giorno = (h + el - 7 * m + 114) % 31 + 1
    return datetime.date(anno, mese, giorno)


def _festivi_da_env(testo: str):
    """({(mese, giorno)}, {date}) from ``DRIVENOW_FESTIVI``; wrong entries are ignored."""
    ogni_anno, una_volta = set(), set()
    for voce in (testo or "").split(","):
        voce = voce.strip()
        try:
            if re.fullmatch(r"\d{2}-\d{2}", voce):
                d = datetime.date(2024, int(voce[:2]), int(voce[3:]))      # a leap year: 02-29 is allowed
                ogni_anno.add((d.month, d.day))
            elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", voce):
                una_volta.add(datetime.date.fromisoformat(voce))
        except ValueError:
            continue
    return ogni_anno, una_volta


def festivo(d: datetime.date, festivi) -> bool:
    """Whether ``d`` is a holiday: the Italian national ones, Easter Monday and ``festivi`` (see ``_festivi_da_env``)."""
    ogni_anno, una_volta = festivi
    if (d.month, d.day) in FESTIVI_FISSI or (d.month, d.day) in ogni_anno or d in una_volta:
        return True
    p = pasqua(d.year)
    return d in (p, p + datetime.timedelta(days=1))


def classifica(t: float, tz, festivi) -> Tuple[str, str, int, float]:
    """(band, kind of day, day number, seconds since local midnight) of the Unix time ``t`` in ``tz``."""
    dt = datetime.datetime.fromtimestamp(t, tz)
    sod = dt.hour * 3600 + dt.minute * 60 + dt.second + dt.microsecond / 1e6
    h = dt.hour
    fascia = "6-9" if 6 <= h < 9 else "9-16" if 9 <= h < 16 else "16-19" if 16 <= h < 19 \
        else "19-22" if 19 <= h < 22 else "notte"
    d = dt.date()
    tipo = "festivo" if d.weekday() == 6 or festivo(d, festivi) else "sabato" if d.weekday() == 5 else "feriale"
    return fascia, tipo, d.toordinal() - EPOCA_GIORNO, sod


def _probabilita(righe: Dict[int, list], ciclo: int, giorno: int, eta_max_giorni: int,
                 campioni_min: int) -> Optional[List[float]]:
    """P(green) of every second of the cycle from the rows of one key, or None when nothing tells where the green ends."""
    p = [0.0] * ciclo                    # a second without data is never green
    dati = False
    tot_verdi = tot_rossi = 0
    for secondo, (verdi, rossi, _, g) in righe.items():
        n = verdi + rossi
        if giorno - g <= eta_max_giorni and n >= campioni_min:
            p[secondo] = verdi / n
            dati = True
            tot_verdi += verdi
            tot_rossi += rossi
    # only greens (or only reds) on a key cannot tell where the green ends: p would be 1.0 (or 0.0) by construction
    if not dati or tot_verdi == 0 or tot_rossi == 0:
        return None
    return p


def _classi(p: List[float], s0: int, orizzonte: float) -> List[Tuple[float, float, str]]:
    """Windows (start, end, "certain" | "probable") from second ``s0`` of the cycle, ``orizzonte`` s ahead."""
    ciclo = len(p)
    lo, hi = INCERTO
    classi: List[Tuple[float, float, str]] = []
    cur: Optional[str] = None
    inizio = 0.0
    for k in range(int(orizzonte) + 1):
        q = p[(s0 + k) % ciclo]
        if q >= P_SICURO:
            c = "certain"
        elif q >= P_PROBABILE and not lo < q < hi:
            c = "probable"
        else:
            c = None
        if c != cur:
            if cur is not None:
                classi.append((inizio, float(k), cur))
            cur, inizio = c, float(k)
    if cur is not None:
        classi.append((inizio, orizzonte + 1.0, cur))
    return classi


class SignalStore:
    def __init__(self, conn, lock_fh, cartella: str, tz, festivi, cicli_min: int, eta_max_giorni: int,
                 now: Callable[[], float]) -> None:
        self.conn, self._lock_fh, self.cartella = conn, lock_fh, cartella
        self.tz, self._festivi = tz, festivi
        self.cicli_min, self.eta_max_giorni = cicli_min, eta_max_giorni
        self.campioni_min = CAMPIONI_MIN_SECONDO_DEFAULT
        self.now = now
        self._mem = threading.RLock()       # the copy in memory
        self._db = threading.Lock()         # the only connection
        self._semafori: Dict[str, Tuple[float, float, str, str]] = {}
        self._righe: Dict[tuple, Dict[int, list]] = {}      # (sem, acc, verso, fascia, tipo, ciclo) -> secondo -> [verdi, rossi, partenze, giorno]
        self._ultime: Dict[tuple, dict] = {}                # (sem, acc, verso, fascia, tipo) -> {ciclo, t, cicli, ultimo_ciclo, fonte}
        self._per_accesso: Dict[str, str] = {}
        self._sporche_righe: set = set()
        self._sporche_ultime: set = set()
        self._sporchi_semafori: set = set()
        self._da_cancellare: List[tuple] = []
        self._fermo = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._chiuso = False

    # -- opening -------------------------------------------------------------------------------------

    @classmethod
    def apri(cls, cartella, now: Callable[[], float] = time.time, environ=None) -> Optional["SignalStore"]:
        environ = os.environ if environ is None else environ
        cartella = os.fspath(cartella)
        try:
            tz = zoneinfo.ZoneInfo(environ.get("DRIVENOW_TZ", "").strip() or "Europe/Berlin")
        except (zoneinfo.ZoneInfoNotFoundError, ValueError, OSError):
            _log("fuso orario non disponibile: nessun archivio")
            return None
        lock_fh = None
        try:
            os.makedirs(cartella, exist_ok=True)
            lock_fh = open(os.path.join(cartella, "semafori.db.lock"), "a+")
            if not cls._blocca(lock_fh):
                lock_fh.close()
                _log("un altro processo ha l'archivio: parto senza")
                return None
            conn = sqlite3.connect(os.path.join(cartella, "semafori.db"), check_same_thread=False, timeout=5.0)
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.executescript(SCHEMA)
            conn.execute("INSERT OR IGNORE INTO meta VALUES ('versione_schema', '1')")
            conn.commit()
        except (OSError, sqlite3.Error):
            _log("cartella non scrivibile o database non apribile: parto senza")
            if lock_fh is not None:
                try:
                    lock_fh.close()
                except OSError:
                    pass
            return None
        store = cls(conn, lock_fh, cartella, tz, _festivi_da_env(environ.get("DRIVENOW_FESTIVI", "")),
                    _intero_da_env(environ, "DRIVENOW_SEMAFORI_CICLI_MIN", CICLI_MIN_DEFAULT),
                    _intero_da_env(environ, "DRIVENOW_SEMAFORI_ETA_MAX_GIORNI", ETA_MAX_GIORNI_DEFAULT), now)
        store.campioni_min = _intero_da_env(environ, "DRIVENOW_SEMAFORI_CAMPIONI_MIN", CAMPIONI_MIN_SECONDO_DEFAULT)
        store._carica()
        return store

    @staticmethod
    def _blocca(fh) -> bool:
        if fcntl is not None:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except OSError:
                return False
        if msvcrt is not None:
            try:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                return True
            except OSError:
                return False
        _log("nessun modo di bloccare il file: un solo processo va garantito da chi lo avvia")
        return True

    def _carica(self) -> None:
        with self._mem, self._db:
            for sid, lat, lon, cella, rete in self.conn.execute("SELECT id, lat, lon, cella, rete FROM semafori"):
                self._semafori[sid] = (lat, lon, cella, rete)
            vecchie = [(codice_cella(v[0], v[1]), k) for k, v in self._semafori.items()
                       if v[2] != codice_cella(v[0], v[1])]
            if vecchie:
                self.conn.executemany("UPDATE semafori SET cella=? WHERE id=?", vecchie)
                self.conn.commit()
                for nuova, k in vecchie:
                    lat, lon, _, rete = self._semafori[k]
                    self._semafori[k] = (lat, lon, nuova, rete)
                _log(f"{len(vecchie)} celle dei semafori aggiornate")
            for r in self.conn.execute("SELECT semaforo, accesso, verso, fascia, tipo_giorno, ciclo, secondo, verdi, "
                                       "rossi, partenze, giorno FROM osservazioni"):
                self._righe.setdefault(r[:6], {})[r[6]] = [r[7], r[8], r[9], r[10]]
            for r in self.conn.execute("SELECT semaforo, accesso, verso, fascia, tipo_giorno, ciclo, t, cicli, "
                                       "ultimo_ciclo, fonte FROM ultima_osservazione"):
                self._ultime[r[:5]] = {"ciclo": r[5], "t": r[6], "cicli": r[7], "ultimo_ciclo": r[8], "fonte": r[9]}
                self._per_accesso[r[1]] = r[0]

    # -- local time ----------------------------------------------------------------------------------

    def _festivo(self, d: datetime.date) -> bool:
        return festivo(d, self._festivi)

    def classifica(self, t: float) -> Tuple[str, str, int, float]:
        """(band, kind of day, day number, seconds since local midnight) of the Unix time ``t``."""
        return classifica(t, self.tz, self._festivi)

    # -- writing -------------------------------------------------------------------------------------

    def registra_semaforo(self, id: str, lat: float, lon: float, rete: str) -> bool:
        if not isinstance(id, str) or not id or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return False
        with self._mem:
            if id not in self._semafori:
                self._semafori[id] = (float(lat), float(lon), codice_cella(lat, lon), str(rete))
                self._sporchi_semafori.add(id)
        return True

    def semaforo_noto(self, id: str) -> bool:
        with self._mem:
            return id in self._semafori

    def aggiungi(self, semaforo: str, accesso: str, verso: str, t: float, ciclo: int, fonte: str,
                 verdi: int = 0, rossi: int = 0, partenze: int = 0) -> bool:
        """Add counts for the second of the cycle of the Unix time ``t``. False when nothing was written (unknown light,
        cycle outside 30-150 s, nothing to add)."""
        if (not isinstance(ciclo, int) or isinstance(ciclo, bool) or not CICLO_MIN <= ciclo <= CICLO_MAX
                or fonte not in ("amburgo", "auto") or not math.isfinite(t) or verdi < 0 or rossi < 0 or partenze < 0):
            return False
        with self._mem:
            if semaforo not in self._semafori:
                return False
            fascia, tipo, giorno, sod = self.classifica(t)
            k5 = (semaforo, accesso, verso, fascia, tipo)
            u = self._ultime.get(k5)
            if u is not None and abs(u["ciclo"] - ciclo) < 2:
                ciclo = u["ciclo"]
            elif u is not None:
                # a new cycle length: the rows of the old one are of another light plan
                vecchio = k5 + (u["ciclo"],)
                self._righe.pop(vecchio, None)
                self._sporche_righe = {x for x in self._sporche_righe if x[0] != vecchio}
                self._da_cancellare.append(vecchio)
                u = None
            if u is not None and t - u["t"] > self.eta_max_giorni * 86400.0:
                u["cicli"], u["ultimo_ciclo"] = 0, -1
            if u is None:
                u = {"ciclo": ciclo, "t": t, "cicli": 0, "ultimo_ciclo": -1, "fonte": fonte}
                self._ultime[k5] = u
            self._per_accesso[accesso] = semaforo
            indice = int(t // ciclo)
            if indice > u["ultimo_ciclo"]:
                u["cicli"] += 1
                u["ultimo_ciclo"] = indice
            u["t"] = max(u["t"], t)
            u["fonte"] = fonte
            self._sporche_ultime.add(k5)
            k6 = k5 + (ciclo,)
            secondo = int(sod) % ciclo
            righe = self._righe.setdefault(k6, {})
            r = righe.get(secondo)
            if r is not None and giorno - r[3] > self.eta_max_giorni:
                r = None                     # too old: the counts start again from zero
            if r is None:
                r = righe[secondo] = [0, 0, 0, giorno]
            r[0] += verdi
            r[1] += rossi
            r[2] += partenze
            r[3] = max(r[3], giorno)
            self._sporche_righe.add((k6, secondo))
            return True

    def ciclo_noto(self, semaforo: str, accesso: str, verso: str, t: float) -> Optional[int]:
        """The cycle already in the archive for this key (same exit, else any exit of the approach), for the band
        and the kind of day of ``t``; None if there is none or it is too old."""
        fascia, tipo, _, _ = self.classifica(t)
        with self._mem:
            u = self._ultime.get((semaforo, accesso, verso, fascia, tipo))
            if u is None:
                for k, v in self._ultime.items():
                    if k[0] == semaforo and k[1] == accesso and k[3] == fascia and k[4] == tipo:
                        u = v
                        break
            if u is None or t - u["t"] > self.eta_max_giorni * 86400.0:
                return None
            return u["ciclo"]

    # -- forecast ------------------------------------------------------------------------------------

    def finestre(self, accesso: str, verso: str, t: float, orizzonte: float = ORIZZONTE):
        """Green windows (relative to ``t``) of the movement, or None ("non conosciuto").

        Answer in the contract of the advisor's ``windows_fn``: (windows, label, certain, quality, sure windows,
        forecast)."""
        fascia, tipo, giorno, sod = self.classifica(t)
        with self._mem:
            semaforo = self._per_accesso.get(accesso)
            if semaforo is None:
                return None
            u = k5 = None
            for v in ((verso, "") if verso else ("",)):
                cand = self._ultime.get((semaforo, accesso, v, fascia, tipo))
                if cand is not None and cand["cicli"] >= self.cicli_min and t - cand["t"] <= self.eta_max_giorni * 86400.0:
                    u, k5 = cand, (semaforo, accesso, v, fascia, tipo)
                    break
            if u is None:
                return None
            p = _probabilita(self._righe.get(k5 + (u["ciclo"],), {}), u["ciclo"], giorno, self.eta_max_giorni,
                             self.campioni_min)
        if p is None:
            return None
        ciclo = len(p)
        classi = _classi(p, int(sod) % ciclo, orizzonte)
        finestre, sicure = merge_classes(classi)
        return finestre, "archivio:" + accesso, True, None, sicure, True

    def profili(self, ovest: float, sud: float, est: float, nord: float, t: float) -> List[dict]:
        """The lights inside the box with the profile of each approach for the band and kind of day of ``t`` (copies):
        ``{"id", "lat", "lon", "accessi": [{"accesso", "verso", "ciclo", "classi" | None, "cicli", "fonte", "giorno"}]}``.
        ``classi`` are the green windows in seconds of the cycle, in [0, cycle); None ("non conosciuto") in the same
        conditions in which ``finestre`` answers None."""
        fascia, tipo, giorno, _ = self.classifica(t)
        with self._mem:
            nel = {i: (v[0], v[1]) for i, v in self._semafori.items() if sud <= v[0] <= nord and ovest <= v[1] <= est}
            accessi: Dict[str, list] = {i: [] for i in nel}
            for (sem, acc, verso, f, tp), u in self._ultime.items():
                if sem not in nel or f != fascia or tp != tipo:
                    continue
                classi = None
                if u["cicli"] >= self.cicli_min and t - u["t"] <= self.eta_max_giorni * 86400.0:
                    righe = self._righe.get((sem, acc, verso, f, tp, u["ciclo"]), {})
                    p = _probabilita(righe, u["ciclo"], giorno, self.eta_max_giorni, self.campioni_min)
                    if p is not None:
                        classi = _classi(p, 0, u["ciclo"] - 1)
                # the day of the last row; with no rows left, the day of the last observation (never «today»: it would claim
                # a freshness the data do not have)
                ultimo = max((r[3] for r in self._righe.get((sem, acc, verso, f, tp, u["ciclo"]), {}).values()),
                             default=self.classifica(u["t"])[2])
                accessi[sem].append({"accesso": acc, "verso": verso, "ciclo": u["ciclo"], "classi": classi,
                                     "cicli": u["cicli"], "fonte": u["fonte"], "giorno": ultimo})
            return [{"id": i, "lat": nel[i][0], "lon": nel[i][1], "accessi": accessi[i]} for i in sorted(nel)]

    def tempi(self, edge: str, next_edge: Optional[str], t: float):
        """The advisor's ``windows_fn``."""
        return self.finestre(edge, next_edge or "", t, ORIZZONTE)

    # -- saving --------------------------------------------------------------------------------------

    def scrivi(self) -> int:
        """Save what changed in one transaction; returns the rows written."""
        with self._mem:
            semafori = [(i,) + self._semafori[i] for i in self._sporchi_semafori]
            cancella = list(self._da_cancellare)
            righe = []
            for k6, secondo in self._sporche_righe:
                r = self._righe.get(k6, {}).get(secondo)
                if r is not None:
                    righe.append((*k6[:5], k6[5], secondo, r[0], r[1], r[2], r[3]))
            ultime = []
            for k5 in self._sporche_ultime:
                u = self._ultime[k5]
                ultime.append((*k5, u["ciclo"], u["t"], u["cicli"], u["ultimo_ciclo"], u["fonte"]))
            self._sporchi_semafori, self._sporche_righe, self._sporche_ultime = set(), set(), set()
            self._da_cancellare = []
        if not (semafori or cancella or righe or ultime):
            return 0
        try:
            with self._db:
                self.conn.executemany("INSERT OR IGNORE INTO semafori (id, lat, lon, cella, rete) VALUES (?,?,?,?,?)",
                                      semafori)
                self.conn.executemany("DELETE FROM osservazioni WHERE semaforo=? AND accesso=? AND verso=? AND fascia=? "
                                      "AND tipo_giorno=? AND ciclo=?", cancella)
                self.conn.executemany(
                    "INSERT INTO osservazioni (semaforo, accesso, verso, fascia, tipo_giorno, ciclo, secondo, verdi, rossi, "
                    "partenze, giorno) VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT (semaforo, accesso, verso, fascia, "
                    "tipo_giorno, ciclo, secondo) DO UPDATE SET verdi=excluded.verdi, rossi=excluded.rossi, "
                    "partenze=excluded.partenze, giorno=excluded.giorno", righe)
                self.conn.executemany(
                    "INSERT INTO ultima_osservazione (semaforo, accesso, verso, fascia, tipo_giorno, ciclo, t, cicli, "
                    "ultimo_ciclo, fonte) VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT (semaforo, accesso, verso, fascia, "
                    "tipo_giorno) DO UPDATE SET ciclo=excluded.ciclo, t=excluded.t, cicli=excluded.cicli, "
                    "ultimo_ciclo=excluded.ultimo_ciclo, fonte=excluded.fonte", ultime)
                self.conn.commit()
        except sqlite3.Error:
            _log("scrittura non riuscita: riprovo al prossimo giro")
            try:
                self.conn.rollback()
            except sqlite3.Error:
                pass
            with self._mem:                  # the data are still in memory: mark them again
                self._sporchi_semafori.update(s[0] for s in semafori)
                self._da_cancellare = cancella + self._da_cancellare
                self._sporche_righe.update(((r[:6], r[6]) for r in righe))
                self._sporche_ultime.update(u[:5] for u in ultime)
            return 0
        return len(righe)

    def backup_se_serve(self) -> Optional[str]:
        """The daily copy (``backup/semafori-AAAAMMGG.db``, last 7), if today's is not done yet; its path or None."""
        oggi = datetime.datetime.fromtimestamp(self.now(), self.tz).strftime("%Y%m%d")
        with self._db:
            r = self.conn.execute("SELECT valore FROM meta WHERE chiave='ultimo_backup'").fetchone()
            if r is not None and r[0] >= oggi:
                return None
        self.scrivi()
        cartella = os.path.join(self.cartella, "backup")
        try:
            os.makedirs(cartella, exist_ok=True)
            finale = os.path.join(cartella, f"semafori-{oggi}.db")
            tmp = finale + ".tmp"
            with self._db:
                copia = sqlite3.connect(tmp)
                try:
                    self.conn.backup(copia)
                finally:
                    copia.close()
                os.replace(tmp, finale)
                self.conn.execute("INSERT INTO meta (chiave, valore) VALUES ('ultimo_backup', ?) "
                                  "ON CONFLICT (chiave) DO UPDATE SET valore=excluded.valore", (oggi,))
                self.conn.commit()
            copie = sorted(f for f in os.listdir(cartella) if re.fullmatch(r"semafori-\d{8}\.db", f))
            for vecchia in copie[:-BACKUP_COPIE]:
                os.remove(os.path.join(cartella, vecchia))
            return finale
        except (OSError, sqlite3.Error):
            _log("copia di sicurezza non riuscita")
            return None

    def avvia_thread(self, prima: Optional[Callable[[], object]] = None, ogni: float = 10.0) -> None:
        """The ``archivio`` thread: every ``ogni`` s run ``prima`` (e.g. the queue of /api/guida), save, and once an
        hour check the daily copy."""
        def giro() -> None:
            ultimo_controllo = -1e9
            while not self._fermo.wait(ogni):
                try:
                    if prima is not None:
                        prima()
                    self.scrivi()
                    if time.monotonic() - ultimo_controllo >= 3600:
                        ultimo_controllo = time.monotonic()
                        self.backup_se_serve()
                except Exception:       # the thread must not die: the next round tries again
                    _log("errore nel giro del thread")
        self._thread = threading.Thread(target=giro, name="archivio", daemon=True)
        self._thread.start()
        atexit.register(self.chiudi)

    def chiudi(self) -> None:
        if self._chiuso:
            return
        self._chiuso = True
        self._fermo.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=15)
        self.scrivi()
        with self._db:
            try:
                self.conn.close()
            except sqlite3.Error:
                pass
        try:
            self._lock_fh.close()                # closing the file frees the lock
        except OSError:
            pass


def consuma_coda(guida, probe) -> int:
    """Empty the queue of /api/guida (called by the ``archivio`` thread): every passage of a light feeds the learner of the
    cars and nothing else. The archive of the lights receives only Hamburg and the authenticated trips: /api/guida is open to
    everybody and its passages are greens only, so they could make any second «certain». Returns the entries consumed."""
    with guida.lock:
        voci = sorted(guida.coda, key=lambda v: v["secondo"])
        guida.coda.clear()
    for v in voci:
        probe.attraversamento(v["accesso"], float(v["secondo"]))
    return len(voci)
