"""Archive of the phones' trips (voce 85): raw points for 30 days, derived data for ever. Standard library only.

A phone sends a batch (``POST /api/viaggi``, gzip, one piece of a trip with a random id that changes every 30 minutes) and the
server keeps the points in ``viaggi.db`` (SQLite in WAL mode, one owner process, lock file ``viaggi.db.lock``). A daily job
deletes the batches received more than 30 days ago (the points go with them). Each batch is then processed on one thread
(``viaggi``, a queue of at most 50 batches):

1. matching to the road (``matching.py``, its own ``Abbinatore``), only the "certo" points are used;
2. stops at the stop lines and drive-offs: they feed the ``ProbeLearner`` and the archive of the lights (voce 77, source "auto")
   when the cycle of that approach is known (confirmed by the learner or already in the archive);
3. average speed per road (``traffico``): the length covered divided by the time taken, summed over the passages, per time
   band and kind of day of the lights' archive. The average speed is ``somma_m / somma_s`` (m/s). It stays for ever.

Privacy: the server keeps neither the token nor the Firebase user (``sub``): the only identifier in the database is the random id
of the piece. The rate limit per token lives in memory (a keyed hash of ``sub``, 60 s). No position, id or token goes to the log.
The daily copy of ``traffico`` (``backup/viaggi-ricavati-AAAAMMGG.db``, last 7) holds no raw point.
"""

from __future__ import annotations

import datetime
import hashlib
import hmac
import math
import os
import queue
import re
import secrets
import sqlite3
import sys
import threading
import time
import zlib
from collections import OrderedDict, deque
from typing import Callable, Dict, List, Optional, Tuple

from .firebase_token import ChiaviNonDisponibili, TokenNonValido
from .matching import Abbinatore, Proiezione
from .probe import GO_SPEED, REACTION, WAIT_DIST, WAIT_SPEED
from .signal_store import BACKUP_COPIE, SignalStore

GIORNI_GREZZI = 30
CODA_MAX = 50
LOTTO_MAX_BYTE = 256 * 1024         # compressed
LOTTO_MAX_JSON = 2 * 1024 * 1024    # after decompression
PUNTI_MAX = 3600
LOTTI_MINUTO = 6                    # per token
CHIAVI_MAX = 10000                  # keys kept by the rate limit
LETTURA_S = 10.0
INTERVALLO_MIN = 0.8                # s: points closer than this are skipped (as /api/guida)
BUCO_MAX = 3.0                      # s: a longer silence breaks the run of a trip
PERCORSO_MIN_M, PERCORSO_MIN_S = 10.0, 3.0
FUTURO_S = 300.0
ID_VIAGGIO = re.compile(r"[0-9a-f]{32}")

TRAFFICO = """
CREATE TABLE IF NOT EXISTS traffico (
  tratto TEXT NOT NULL,
  fascia TEXT NOT NULL, tipo_giorno TEXT NOT NULL,
  n INTEGER NOT NULL,
  somma_m REAL NOT NULL,           -- metres covered on the road...
  somma_s REAL NOT NULL,           -- ...in these seconds: the average speed is somma_m / somma_s
  aggiornato INTEGER NOT NULL,     -- day number of the last update
  PRIMARY KEY (tratto, fascia, tipo_giorno)
) WITHOUT ROWID;
"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (chiave TEXT PRIMARY KEY, valore TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS lotti (
  lotto INTEGER PRIMARY KEY,
  viaggio TEXT NOT NULL,
  t_telefono REAL NOT NULL,
  t_inizio REAL NOT NULL, t_fine REAL NOT NULL, n INTEGER NOT NULL,
  ricevuto REAL NOT NULL,
  elaborato INTEGER NOT NULL DEFAULT 0,
  UNIQUE (viaggio, t_telefono)
);
CREATE TABLE IF NOT EXISTS punti (
  lotto INTEGER NOT NULL REFERENCES lotti(lotto) ON DELETE CASCADE,
  t REAL NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL, v REAL, dir REAL, prec REAL NOT NULL,
  PRIMARY KEY (lotto, t)
) WITHOUT ROWID;
""" + TRAFFICO


def _log(testo: str) -> None:
    print("archivio viaggi: " + testo, file=sys.stderr, flush=True)       # never paths, positions, ids or tokens


def _numero(x) -> Optional[float]:
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
        return None
    return float(x)


# -- the batch ------------------------------------------------------------------------------------------

class LottoTroppoGrande(Exception):
    pass


def decomprimi(raw: bytes, massimo: int = LOTTO_MAX_JSON) -> bytes:
    """The gzip body without ever holding more than ``massimo`` bytes; ``LottoTroppoGrande`` beyond it, ``ValueError``
    for a broken or truncated gzip."""
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        out = d.decompress(raw, massimo + 1)
        if len(out) > massimo:
            raise LottoTroppoGrande()
        if not d.eof or d.unused_data:
            raise ValueError("gzip")
        return out
    except zlib.error:
        raise ValueError("gzip")


def valida_lotto(body, ora: float) -> Optional[Tuple[str, List[tuple], float]]:
    """(id, points with the time moved to the server's clock, first time of the phone) or None when anything is wrong.

    ``ora_invio`` (the phone's clock at the moment of sending) moves the times as in /api/guida: ``t + (ora - ora_invio)``.
    The whole batch is refused for a single bad point."""
    if not isinstance(body, dict) or body.get("v") != 1 or isinstance(body.get("v"), bool):
        return None
    viaggio, punti = body.get("id"), body.get("punti")
    if not isinstance(viaggio, str) or not ID_VIAGGIO.fullmatch(viaggio):
        return None
    if not isinstance(punti, list) or not 0 < len(punti) <= PUNTI_MAX:
        return None
    correzione = 0.0
    if body.get("ora_invio") is not None:
        invio = _numero(body["ora_invio"])
        if invio is None:
            return None
        correzione = ora - invio
    out, ultimo, primo = [], -math.inf, None
    for p in punti:
        if not isinstance(p, list) or len(p) != 6:
            return None
        t, lat, lon, v, d, prec = (_numero(p[0]), _numero(p[1]), _numero(p[2]),
                                   None if p[3] is None else _numero(p[3]),
                                   None if p[4] is None else _numero(p[4]), _numero(p[5]))
        if t is None or lat is None or lon is None or prec is None or t <= ultimo:
            return None
        if not (-90 <= lat <= 90 and -180 <= lon <= 180 and 0 < prec <= 100000):
            return None
        if (p[3] is not None and (v is None or not 0 <= v < 70)) or (p[4] is not None and (d is None or not 0 <= d <= 360)):
            return None
        ultimo = t
        primo = t if primo is None else primo
        tc = t + correzione
        if not ora - GIORNI_GREZZI * 86400.0 <= tc <= ora + FUTURO_S:
            return None
        out.append((tc, lat, lon, v, d, prec))
    return viaggio, out, primo


class LimiteMinuto:
    """At most ``massimo`` batches a minute per token. The key is a keyed hash of the user (the key is random per process): the
    user is never kept in clear, the entries live in memory and last 60 s.
    ``quando_pieno``: what a new key meets when ``chiavi_max`` keys are active. ``"rifiuta"`` (default, ``/api/viaggi``) answers
    «wait 60 s»; ``"sfratta"`` (``/api/dati/*``, public) drops the key unused for longest, so a flood of addresses cannot lock
    everyone else out. The keys are kept ordered by last use: expired ones leave from the front, so a request costs the keys it
    removes and not all the keys held."""

    def __init__(self, massimo: int = LOTTI_MINUTO, now: Callable[[], float] = time.time, chiavi_max: int = CHIAVI_MAX,
                 quando_pieno: str = "rifiuta") -> None:
        if quando_pieno not in ("rifiuta", "sfratta"):
            raise ValueError("quando_pieno: rifiuta o sfratta")
        self.massimo, self.now, self.chiavi_max, self.quando_pieno = massimo, now, chiavi_max, quando_pieno
        self._chiave = secrets.token_bytes(32)
        self._voci: "OrderedDict[str, deque]" = OrderedDict()          # oldest last use first
        self._lock = threading.Lock()

    def consenti(self, sub: str) -> Optional[int]:
        """None if the batch may pass, else the seconds to wait."""
        ora = self.now()
        k = hmac.new(self._chiave, sub.encode(), hashlib.sha256).hexdigest()
        with self._lock:
            while self._voci:
                primo = next(iter(self._voci))
                d = self._voci[primo]
                if d and ora - d[-1] < 60.0:
                    break
                del self._voci[primo]
            d = self._voci.get(k)
            if d is None:
                if len(self._voci) >= self.chiavi_max:
                    if self.quando_pieno == "rifiuta":
                        return 60
                    self._voci.popitem(last=False)
                d = self._voci[k] = deque()
            while d and ora - d[0] >= 60.0:
                d.popleft()
            if len(d) >= self.massimo:
                return max(1, int(math.ceil(60.0 - (ora - d[0]))))
            d.append(ora)
            self._voci.move_to_end(k)
            return None


# -- the storage ----------------------------------------------------------------------------------------

class ArchivioViaggi:
    def __init__(self, conn, lock_fh, cartella: str, now: Callable[[], float], tz) -> None:
        self.conn, self._lock_fh, self.cartella, self.now, self.tz = conn, lock_fh, cartella, now, tz
        self._db = threading.Lock()
        self.coda: "queue.Queue[int]" = queue.Queue(CODA_MAX)
        self.lotti_ricevuti = 0
        self._punti = 0
        self._spazio_mb = 0.0
        self._chiuso = False

    @classmethod
    def apri(cls, cartella, tz, now: Callable[[], float] = time.time) -> Optional["ArchivioViaggi"]:
        cartella = os.fspath(cartella)
        lock_fh = None
        try:
            os.makedirs(cartella, exist_ok=True)
            lock_fh = open(os.path.join(cartella, "viaggi.db.lock"), "a+")
            if not SignalStore._blocca(lock_fh):
                lock_fh.close()
                _log("un altro processo ha l'archivio: parto senza")
                return None
            conn = sqlite3.connect(os.path.join(cartella, "viaggi.db"), check_same_thread=False, timeout=5.0)
            conn.execute("PRAGMA auto_vacuum=INCREMENTAL")        # only effective on a new file: it is created here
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
        a = cls(conn, lock_fh, cartella, now, tz)
        a.aggiorna_conteggi()
        return a

    def accetta(self, viaggio: str, punti: List[tuple], t_telefono: float) -> str:
        """Write a batch: "ok", "duplicato" (same id and same first time), "piena" (processing queue full, nothing
        written) or "errore" (the database). The points are written before "ok" is returned."""
        ora = self.now()
        with self._db:
            if self.coda.full():
                return "piena"
            try:
                with self.conn:
                    cur = self.conn.execute(
                        "INSERT INTO lotti (viaggio, t_telefono, t_inizio, t_fine, n, ricevuto) VALUES (?,?,?,?,?,?)",
                        (viaggio, t_telefono, punti[0][0], punti[-1][0], len(punti), ora))
                    lotto = cur.lastrowid
                    self.conn.executemany("INSERT INTO punti (lotto, t, lat, lon, v, dir, prec) VALUES (?,?,?,?,?,?,?)",
                                          [(lotto,) + p for p in punti])
            except sqlite3.IntegrityError:
                return "duplicato"
            except sqlite3.Error:
                _log("scrittura di un lotto non riuscita")
                return "errore"
            self.coda.put_nowait(lotto)         # cannot fail: only this method (under the lock) fills the queue
            self.lotti_ricevuti += 1
            self._punti += len(punti)
        return "ok"

    def rimetti_in_coda(self) -> int:
        """Batches written but not processed (the server stopped half way) go back in the queue; returns how many."""
        with self._db:
            ids = [r[0] for r in self.conn.execute("SELECT lotto FROM lotti WHERE elaborato=0 ORDER BY lotto LIMIT ?", (CODA_MAX,))]
            n = 0
            for i in ids:
                try:
                    self.coda.put_nowait(i)
                    n += 1
                except queue.Full:
                    break
        return n

    def leggi(self, lotto: int):
        """(id, elaborato, points [(t, lat, lon, v, dir, prec)]) or None if the batch is gone."""
        with self._db:
            r = self.conn.execute("SELECT viaggio, elaborato FROM lotti WHERE lotto=?", (lotto,)).fetchone()
            if r is None:
                return None
            punti = self.conn.execute("SELECT t, lat, lon, v, dir, prec FROM punti WHERE lotto=? ORDER BY t", (lotto,)).fetchall()
        return r[0], r[1], punti

    def chiudi_lotto(self, lotto: int, stato: int, traffico: List[tuple] = ()) -> None:
        """``elaborato`` = 1 (done) or 2 (discarded) and the passages for ``traffico``
        ((tratto, fascia, tipo_giorno, metri, secondi, giorno)), in one transaction."""
        with self._db, self.conn:
            for tratto, fascia, tipo, m, s, giorno in traffico:
                self.conn.execute(
                    "INSERT INTO traffico (tratto, fascia, tipo_giorno, n, somma_m, somma_s, aggiornato) VALUES (?,?,?,1,?,?,?) "
                    "ON CONFLICT (tratto, fascia, tipo_giorno) DO UPDATE SET n=n+1, somma_m=somma_m+excluded.somma_m, "
                    "somma_s=somma_s+excluded.somma_s, aggiornato=max(aggiornato, excluded.aggiornato)",
                    (tratto, fascia, tipo, m, s, giorno))
            self.conn.execute("UPDATE lotti SET elaborato=? WHERE lotto=?", (stato, lotto))

    def velocita_media(self, tratto: str, fascia: str, tipo_giorno: str) -> Optional[float]:
        """Average speed (m/s) on a road in a band and kind of day, or None."""
        with self._db:
            r = self.conn.execute("SELECT somma_m, somma_s FROM traffico WHERE tratto=? AND fascia=? AND tipo_giorno=?",
                                  (tratto, fascia, tipo_giorno)).fetchone()
        return None if r is None or r[1] <= 0 else r[0] / r[1]

    def traffico_ricavato(self, fascia: str, tipo_giorno: str, n_min: int) -> List[tuple]:
        """The derived rows of ``traffico`` for a band and kind of day with at least ``n_min`` passages:
        (tratto, n, somma_m, somma_s, aggiornato). Never reads ``punti`` or ``lotti``."""
        with self._db:
            return self.conn.execute("SELECT tratto, n, somma_m, somma_s, aggiornato FROM traffico "
                                     "WHERE fascia=? AND tipo_giorno=? AND n>=?", (fascia, tipo_giorno, n_min)).fetchall()

    # -- the daily job ----------------------------------------------------------------------------------

    def pulisci(self) -> int:
        """Delete the batches received, or whose last point lies, more than 30 days ago (the points go with them) and give the space back;
        returns the batches deleted. The reception time is the server's; the points' time is the phone's, corrected (so raw points live 30 days at most)."""
        limite = self.now() - GIORNI_GREZZI * 86400.0
        with self._db:
            try:
                with self.conn:
                    n = self.conn.execute("DELETE FROM lotti WHERE ricevuto < ? OR t_fine < ?", (limite, limite)).rowcount
                self.conn.execute("PRAGMA incremental_vacuum")
                self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error:
                _log("pulizia dei grezzi non riuscita")
                return 0
        self.aggiorna_conteggi()
        return n

    def backup_se_serve(self) -> Optional[str]:
        """The daily copy of the derived data only (``traffico``) in ``backup/viaggi-ricavati-AAAAMMGG.db``, last 7, if today's
        is not done yet; its path or None. The raw points are not in the copy: it would make them live beyond 30 days."""
        oggi = datetime.datetime.fromtimestamp(self.now(), self.tz).strftime("%Y%m%d")
        with self._db:
            r = self.conn.execute("SELECT valore FROM meta WHERE chiave='ultimo_backup'").fetchone()
            if r is not None and r[0] >= oggi:
                return None
        cartella = os.path.join(self.cartella, "backup")
        try:
            os.makedirs(cartella, exist_ok=True)
            finale = os.path.join(cartella, f"viaggi-ricavati-{oggi}.db")
            tmp = finale + ".tmp"
            if os.path.exists(tmp):
                os.remove(tmp)
            with self._db:
                righe = self.conn.execute("SELECT tratto, fascia, tipo_giorno, n, somma_m, somma_s, aggiornato FROM traffico").fetchall()
                copia = sqlite3.connect(tmp)
                try:
                    copia.executescript(TRAFFICO)
                    copia.executemany("INSERT INTO traffico VALUES (?,?,?,?,?,?,?)", righe)
                    copia.commit()
                finally:
                    copia.close()
                os.replace(tmp, finale)
                with self.conn:
                    self.conn.execute("INSERT INTO meta (chiave, valore) VALUES ('ultimo_backup', ?) "
                                      "ON CONFLICT (chiave) DO UPDATE SET valore=excluded.valore", (oggi,))
            copie = sorted(f for f in os.listdir(cartella) if re.fullmatch(r"viaggi-ricavati-\d{8}\.db", f))
            for vecchia in copie[:-BACKUP_COPIE]:
                os.remove(os.path.join(cartella, vecchia))
            return finale
        except (OSError, sqlite3.Error):
            _log("copia di sicurezza non riuscita")
            return None

    # -- numbers for /api/status ------------------------------------------------------------------------

    def aggiorna_conteggi(self) -> None:
        with self._db:
            try:
                self._punti = self.conn.execute("SELECT count(*) FROM punti").fetchone()[0]
            except sqlite3.Error:
                pass
        totale = 0
        for radice, _, files in os.walk(self.cartella):
            for f in files:
                try:
                    totale += os.path.getsize(os.path.join(radice, f))
                except OSError:
                    pass
        self._spazio_mb = round(totale / 1048576.0, 1)

    def stato(self) -> Dict:
        """Numbers from memory (the request never reads the database)."""
        return {"lotti_ricevuti": self.lotti_ricevuti, "lotti_in_coda": self.coda.qsize(),
                "punti_in_archivio": self._punti, "spazio_mb": self._spazio_mb}

    def chiudi(self) -> None:
        if self._chiuso:
            return
        self._chiuso = True
        with self._db:
            try:
                self.conn.close()
            except sqlite3.Error:
                pass
        try:
            self._lock_fh.close()
        except OSError:
            pass


# -- the learner shared by two threads ------------------------------------------------------------------

class ProbeBloccato:
    """A ``ProbeLearner`` with a lock of its own: the thread of the trips and the one of the archive both feed it."""

    def __init__(self, probe) -> None:
        self._probe, self._lock = probe, threading.Lock()

    def report(self, *a, **k):
        with self._lock:
            return self._probe.report(*a, **k)

    def forget(self, vid):
        with self._lock:
            return self._probe.forget(vid)

    def attraversamento(self, edge, t):
        with self._lock:
            return self._probe.attraversamento(edge, t)

    def timing(self, edge, t):
        with self._lock:
            return self._probe.timing(edge, t)


# -- the processing -------------------------------------------------------------------------------------

class Elaboratore:
    def __init__(self, archivio: ArchivioViaggi, net, semafori: SignalStore, probe) -> None:
        self.archivio, self.net, self.semafori, self.probe = archivio, net, semafori, probe
        self.abbinatore = Abbinatore(net)          # its own: the one of /api/guida is used under that lock
        self.proiezione = Proiezione(net.geo) if net.geo else None
        self._fermo = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def _semaforo_di(self, edge: str) -> Optional[str]:
        nodo = self.net.nodes[self.net.edges[edge].to_node]
        return nodo.id if nodo.kind == "signal" else None

    def _abbina(self, punti) -> List[Optional[tuple]]:
        """[(t, edge, pos, v)] for the "certo" points, None where the matching is uncertain (a break of the trip)."""
        out: List[Optional[tuple]] = []
        stato, ultimo = None, -math.inf
        for i, (t, lat, lon, v, d, prec) in enumerate(punti):
            if i % 200 == 199:
                time.sleep(0)                      # the requests of /api/guida share the CPU
            if t - ultimo < INTERVALLO_MIN:
                continue
            ultimo = t
            a = self.abbinatore.abbina(lat, lon, v, d, prec, stato, t)
            if not a.certo:
                stato = None
                if out and out[-1] is not None:
                    out.append(None)
                continue
            stato = a.stato
            out.append((t, a.edge, a.pos, v if v is not None else a.v))
        return out

    def _traffico(self, tracce) -> List[tuple]:
        """One entry per run of "certo" points on the same road: (road, band, kind of day, metres, seconds, day)."""
        out, corsa = [], []

        def chiudi():
            if len(corsa) >= 2:
                (t0, e, p0, _), (t1, _, p1, _) = corsa[0], corsa[-1]
                m, s = p1 - p0, t1 - t0
                if m >= PERCORSO_MIN_M and s >= PERCORSO_MIN_S and m / s < 70.0:
                    fascia, tipo, giorno, _ = self.semafori.classifica(t0)
                    out.append((e, fascia, tipo, m, s, giorno))
            corsa.clear()

        for p in tracce:
            if p is None or (corsa and (p[1] != corsa[-1][1] or p[0] - corsa[-1][0] > BUCO_MAX)):
                chiudi()
            if p is not None:
                corsa.append(p)
        chiudi()
        return out

    def _eventi(self, tracce, vid: str) -> List[tuple]:
        """Stops and drive-offs at the stop lines: feeds the learner and returns [(kind, edge, t)] with kind "rosso" (stopped),
        "partenza" (drove off, at the time the green began) and "verde" (crossed the line). Same rules as ``ProbeLearner.report``."""
        eventi: List[tuple] = []
        attesa: Optional[str] = None
        prima = None

        def passo(t, edge, to_line, v, attraversato):
            nonlocal attesa
            self.probe.report(t, vid, edge, to_line, v, attraversato)
            if attesa is not None and (attraversato or v > GO_SPEED or attesa != edge):
                eventi.append(("partenza", attesa, t - REACTION))
                attesa = None
            if attraversato:
                eventi.append(("verde", edge, t))
            elif to_line < WAIT_DIST and v < WAIT_SPEED:
                attesa = edge
                eventi.append(("rosso", edge, t))

        for p in tracce:
            if p is None:
                prima, attesa = None, None
                self.probe.forget(vid)
                continue
            t, edge, pos, v = p
            if prima is not None and prima[1] != edge and t - prima[0] <= BUCO_MAX and self._semaforo_di(prima[1]):
                # the road that ended in a light: the line is crossed, at the instant interpolated between the two points
                resto = self.net.edges[prima[1]].length - prima[2]
                totale = resto + pos
                tl = prima[0] + (t - prima[0]) * resto / totale if totale > 0 and resto >= 0 else t
                passo(tl, prima[1], 0.0, v, True)
            L = self.net.edges[edge].length
            passo(t, edge, L - pos if self._semaforo_di(edge) else 1e9, v, False)
            prima = p
        self.probe.forget(vid)
        return eventi

    def _nell_archivio(self, eventi, t_fine: float) -> None:
        ciclo: Dict[str, Optional[int]] = {}
        for tipo, edge, t in eventi:
            sem = self._semaforo_di(edge)
            if sem is None:
                continue
            if edge not in ciclo:
                tm = self.probe.timing(edge, t_fine)
                ciclo[edge] = int(round(tm.cycle)) if tm is not None else self.semafori.ciclo_noto(sem, edge, "", t)
            if ciclo[edge] is None:
                continue                              # no cycle: the events stay with the learner alone
            if not self.semafori.semaforo_noto(sem):
                if self.proiezione is None:
                    continue
                nodo = self.net.nodes[sem]
                lon, lat = self.proiezione.lonlat(nodo.x, nodo.y)
                self.semafori.registra_semaforo(sem, lat, lon, getattr(self.net, "name", "") or "")
            if tipo == "rosso":
                self.semafori.aggiungi(sem, edge, "", t, ciclo[edge], "auto", rossi=1)
            elif tipo == "partenza":
                self.semafori.aggiungi(sem, edge, "", t, ciclo[edge], "auto", verdi=1, partenze=1)
            else:
                self.semafori.aggiungi(sem, edge, "", t, ciclo[edge], "auto", verdi=1)

    def elabora(self, lotto: int) -> bool:
        """Process one batch; False if it was gone or already done. An error discards the batch (``elaborato`` = 2)."""
        letto = self.archivio.leggi(lotto)
        if letto is None or letto[1] != 0:
            return False
        viaggio, _, punti = letto
        try:
            tracce = self._abbina(punti)
            self._nell_archivio(self._eventi(tracce, viaggio), punti[-1][0])
            traffico = self._traffico(tracce)
            self.archivio.chiudi_lotto(lotto, 1, traffico)
        except Exception:                           # one batch must not stop the thread
            _log("lotto scartato per un errore")
            try:
                self.archivio.chiudi_lotto(lotto, 2)
            except sqlite3.Error:
                pass
        return True

    def elabora_pendenti(self) -> int:
        """Synchronously process what is in the queue (and what the database still has as not done); returns the batches done."""
        n = 0
        self.archivio.rimetti_in_coda()
        while True:
            try:
                lotto = self.archivio.coda.get_nowait()
            except queue.Empty:
                return n
            n += self.elabora(lotto)

    def avvia_thread(self) -> None:
        """The ``viaggi`` thread: the queue, and every minute the numbers; every hour the daily job (cleaning, copy)."""
        def giro() -> None:
            self.archivio.rimetti_in_coda()
            ultimo_conteggi = ultimo_recupero = time.monotonic()
            ultimo_giornaliero = -1e9
            while not self._fermo.is_set():
                try:
                    lotto = self.archivio.coda.get(timeout=1.0)
                except queue.Empty:
                    lotto = None
                try:
                    if lotto is not None:
                        self.elabora(lotto)
                    ora = time.monotonic()
                    if ora - ultimo_conteggi >= 60:
                        ultimo_conteggi = ora
                        self.archivio.aggiorna_conteggi()
                    if lotto is None and ora - ultimo_recupero >= 60:
                        ultimo_recupero = ora
                        self.archivio.rimetti_in_coda()
                    if ora - ultimo_giornaliero >= 3600:
                        ultimo_giornaliero = ora
                        self.archivio.pulisci()
                        self.archivio.backup_se_serve()
                except Exception:
                    _log("errore nel giro del thread")
        self._thread = threading.Thread(target=giro, name="viaggi", daemon=True)
        self._thread.start()

    def ferma(self) -> None:
        self._fermo.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=15)


# -- what the HTTP handler uses --------------------------------------------------------------------------

class Ricezione:
    """Token check, rate limit and writing of a batch for ``POST /api/viaggi``. ``verifica`` is a ``VerificaFirebase`` or None
    (``DRIVENOW_FIREBASE_PROJECT`` missing): without it, or without the archive, nothing is accepted (503)."""

    def __init__(self, archivio: Optional[ArchivioViaggi], verifica, limite: Optional[LimiteMinuto] = None,
                 now: Callable[[], float] = time.time) -> None:
        self.archivio, self.verifica, self.now = archivio, verifica, now
        self.limite = limite or LimiteMinuto(now=now)

    def configurato(self) -> bool:
        return self.archivio is not None and self.verifica is not None

    def autorizza(self, token: str) -> Tuple[int, Optional[str]]:
        """(200, sub) | (401, None) | (503, None). The token is not kept."""
        try:
            return 200, self.verifica.verifica(token)
        except TokenNonValido:
            return 401, None
        except ChiaviNonDisponibili:
            return 503, None

    def ricevi(self, body) -> Tuple[int, Optional[Dict]]:
        v = valida_lotto(body, self.now())
        if v is None:
            return 400, None
        esito = self.archivio.accetta(v[0], v[1], v[2])
        if esito == "ok":
            return 202, {"ricevuto": len(v[1])}
        if esito == "duplicato":
            return 200, {"duplicato": True}
        return 503, None

    def stato(self) -> Optional[Dict]:
        return self.archivio.stato() if self.archivio is not None else None
