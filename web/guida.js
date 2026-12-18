// DriveNow · Guida (voce 75): la pagina del telefono. Legge la posizione, la manda al server (POST /api/guida) e
// mostra il consiglio. Se qualcosa non torna (abbinamento incerto, rete caduta, risposta lenta o vecchia) mostra
// «Nessun consiglio» e tutti i campi a «—»: mai un valore vecchio.
//
// Stati: spenta -> (tocco «Inizia il viaggio») -> in_viaggio -> (tocco «Fine») -> spenta; oppure negata.
// Privacy: ogni invio passa da privacy.js (pseudonimo nuovo a ogni viaggio, passaggi ai semafori con 300 m di ritardo).
// La parte senza pagina (calcoli e decisioni) e' esportata in DriveNowGuida e provata con Node: tests/test_guida_js.py.
(function (root) {
  "use strict";
  const INVIO_MIN_MS = 1000;    // al massimo una richiesta al secondo
  const INVIO_MAX_MS = 2000;    // almeno una ogni due secondi: la posizione piu' vecchia di cosi' non si ripete
  const TIMEOUT_MS = 1500;      // oltre, la richiesta e' annullata
  const VALIDA_MS = 2000;       // un consiglio piu' vecchio non si mostra (come la mappa, punto 50)
  const PASSAGGIO_M = 30;       // un semaforo che sparisce dalla risposta da meno di 30 m e' stato passato
  const MOSSA_M = 5;            // sotto, due posizioni uguali sono rumore del GPS
  const TRATTINO = "—";
  const R = 6371000;

  const rad = (x) => (x * Math.PI) / 180;
  const finito = (x) => typeof x === "number" && Number.isFinite(x);

  function delta(a, b) {        // metri a est e a nord da a verso b
    return [rad(b.lon - a.lon) * Math.cos(rad((a.lat + b.lat) / 2)) * R, rad(b.lat - a.lat) * R];
  }

  // Velocita' (m/s) e rotta (gradi di bussola) di una posizione: quelle del GPS se ci sono, altrimenti dalle due
  // ultime posizioni (rotta solo se si e' mosso di piu' di 5 m; fermo: velocita' 0). ``prec`` puo' essere null.
  function movimento(prec, cur, gpsV, gpsDir) {
    let v = finito(gpsV) && gpsV >= 0 ? gpsV : null;
    let dir = finito(gpsDir) && gpsDir >= 0 && gpsDir < 360 ? gpsDir : null;
    if (prec && (v === null || dir === null)) {
      const [dx, dy] = delta(prec, cur);
      const d = Math.hypot(dx, dy), dt = (cur.t - prec.t) / 1000;
      if (v === null && dt > 0) v = d > MOSSA_M ? d / dt : 0;
      if (dir === null && d > MOSSA_M) dir = ((Math.atan2(dx, dy) * 180) / Math.PI + 360) % 360;
    }
    if (v !== null && !(v >= 0 && v < 70)) v = null;
    return { v, dir };
  }

  const NESSUNO = { tipo: "nessuno", messaggio: "Nessun consiglio", velocita: TRATTINO, fascia: TRATTINO,
                    semaforo: TRATTINO, distanza: TRATTINO, secondi: TRATTINO };

  // Cio' che il pannello mostra, dato l'ultimo consiglio valido e la sua eta' in ms.
  function pannello(r, etaMs) {
    if (r && r.mappa === "in preparazione" && etaMs <= VALIDA_MS) {
      return Object.assign({}, NESSUNO, { tipo: "preparazione", messaggio: "Mappa in preparazione" });
    }
    if (!r || r.abbinamento !== "certo" || !(etaMs <= VALIDA_MS)) return Object.assign({}, NESSUNO);
    const km = (x) => String(Math.round(x));
    const s = r.semaforo;
    if (!s) {
      return Object.assign({}, NESSUNO, { tipo: "libero", messaggio: "Nessun semaforo davanti" });
    }
    const distanza = Math.round(s.distanza) + " m";
    const c = r.consiglio || {}, f = r.fascia || {};
    if (r.affidabilita === "nessuna" || !finito(c.target)) {
      // senza i tempi del semaforo non c'e' velocita' consigliata: mai un verde, mai il limite spacciato per consiglio
      return Object.assign({}, NESSUNO, { tipo: "sconosciuto", messaggio: "Semaforo non conosciuto",
                                          semaforo: "Semaforo avanti", distanza, secondi: "semaforo non conosciuto" });
    }
    return { tipo: "consiglio", messaggio: "Velocità consigliata", velocita: km(c.target),
             fascia: finito(f.low) && finito(f.high) ? km(f.low) + "–" + km(f.high) : TRATTINO,
             semaforo: "Semaforo avanti", distanza,
             secondi: finito(r.secondi) ? Math.round(r.secondi) + " s" : "semaforo non conosciuto" };
  }

  // Il semaforo appena passato ({nodo, accesso}: la strada che ci arriva), se la risposta nuova non lo mostra piu' e la
  // precedente lo dava a meno di 30 m.
  function passaggio(prec, nuova) {
    if (!prec || !nuova || prec.abbinamento !== "certo" || nuova.abbinamento !== "certo") return null;
    const a = prec.semaforo, b = nuova.semaforo;
    if (!a || a.distanza > PASSAGGIO_M) return null;
    return !b || b.nodo !== a.nodo ? { nodo: a.nodo, accesso: a.accesso } : null;
  }

  // Quando mandare la prossima richiesta: "invia", "attendi" (non ora) — mai due in volo, al massimo una al secondo,
  // almeno una ogni 2 s ripetendo l'ultima posizione solo se ha meno di 2 s.
  function decidiInvio(s) {
    if (s.inVolo || s.etaPosizione === null || s.etaPosizione === undefined) return "attendi";
    const da = s.ora - s.ultimoInvio;
    if (da < INVIO_MIN_MS) return "attendi";
    if (s.posizioneNuova) return "invia";
    return da >= INVIO_MAX_MS && s.etaPosizione < INVIO_MAX_MS ? "invia" : "attendi";
  }

  root.DriveNowGuida = { INVIO_MIN_MS, INVIO_MAX_MS, TIMEOUT_MS, VALIDA_MS, movimento, pannello, passaggio, decidiInvio };
  if (typeof document === "undefined") return;

  // ---- la pagina ------------------------------------------------------------------------------------------------
  const $ = (id) => document.getElementById(id);
  let stato = "spenta";          // spenta | chiede_posizione | in_viaggio | negata
  let viaggio = null, watchId = null, timer = null, lock = null;
  let ultima = null;             // ultima posizione ricevuta {lat, lon, prec, t, v, dir}
  let nuova = false, ultimoInvio = 0, inVolo = false, metri = 0, ultimoCampione = 0;
  let risposta = null, rispostaOra = 0, rispostaPrec = null, passaggioPendente = null, statoFiltro = null;

  function mostra(p) {
    $("messaggio").textContent = p.messaggio;
    $("pannello").dataset.tipo = p.tipo;
    for (const k of ["velocita", "fascia", "semaforo", "distanza", "secondi"]) $(k).textContent = p[k];
  }

  function aggiorna() {
    if (stato !== "in_viaggio") return mostra(NESSUNO);
    mostra(pannello(risposta, Date.now() - rispostaOra));
  }

  function nota(testo) { $("nota").textContent = testo || ""; }

  function imposta(nuovo) {
    stato = nuovo;
    $("inizia").hidden = nuovo !== "spenta" && nuovo !== "negata";
    $("fine").hidden = nuovo !== "in_viaggio" && nuovo !== "chiede_posizione";
    $("consenso").hidden = nuovo !== "spenta";
    $("negata").hidden = nuovo !== "negata";
    $("pannello").hidden = nuovo === "spenta" || nuovo === "negata";
    $("stato").textContent = { spenta: "Fermo", chiede_posizione: "Cerco la posizione…", in_viaggio: "In viaggio",
                               negata: "Posizione non consentita" }[nuovo];
    aggiorna();
  }

  async function schermoAcceso() {
    if (!("wakeLock" in navigator)) return nota("Tieni lo schermo acceso dalle impostazioni del telefono.");
    try {
      lock = await navigator.wakeLock.request("screen");
      nota("");
    } catch (e) {
      lock = null;
      nota("Tieni lo schermo acceso dalle impostazioni del telefono.");
    }
  }

  function inizia() {
    if (stato !== "spenta" && stato !== "negata") return;    // un doppio tocco non fa due viaggi
    if (!navigator.geolocation) { imposta("negata"); return; }
    imposta("chiede_posizione");
    viaggio = root.DriveNowPrivacy.nuovoViaggio((corpo) => root.DriveNowPrivacy.inviaAlServer(corpo, TIMEOUT_MS));
    ultima = null; nuova = false; ultimoInvio = 0; inVolo = false; metri = 0; ultimoCampione = 0;
    risposta = null; rispostaPrec = null; passaggioPendente = null; statoFiltro = null;
    watchId = navigator.geolocation.watchPosition(posizione, errore,
                                                  { enableHighAccuracy: true, maximumAge: 0, timeout: 10000 });
    timer = setInterval(tic, 250);
    schermoAcceso();
  }

  function fine() {
    if (viaggio) viaggio.fine();
    viaggio = null;
    if (watchId !== null) navigator.geolocation.clearWatch(watchId);
    watchId = null;
    clearInterval(timer); timer = null;
    if (lock) { try { lock.release(); } catch (e) { /* gia' rilasciato */ } lock = null; }
    ultima = null; risposta = null; rispostaPrec = null; passaggioPendente = null; statoFiltro = null;
    nota("");
    imposta("spenta");
  }

  function posizione(p) {
    if (stato === "chiede_posizione") imposta("in_viaggio");
    if (stato !== "in_viaggio") return;
    const c = p.coords;
    const cur = { lat: c.latitude, lon: c.longitude, prec: c.accuracy, t: p.timestamp || Date.now() };
    const m = movimento(ultima, cur, c.speed, c.heading);
    cur.v = m.v; cur.dir = m.dir; cur.ricevuta = Date.now();
    ultima = cur; nuova = true;
    tic();
  }

  function errore(e) {
    if (e && e.code === 1) {                       // PERMISSION_DENIED
      fine();
      imposta("negata");
      return;
    }
    risposta = null;                               // POSITION_UNAVAILABLE, TIMEOUT: si continua ad ascoltare
    aggiorna();
  }

  function tic() {
    if (stato !== "in_viaggio") return;
    const ora = Date.now();
    aggiorna();
    const eta = ultima ? ora - ultima.ricevuta : null;
    if (decidiInvio({ ora, ultimoInvio, posizioneNuova: nuova, etaPosizione: eta, inVolo }) !== "invia") return;
    if (!finito(ultima.prec) || ultima.prec <= 0) { nuova = false; return; }     // senza precisione non si invia
    invia(ultima, ora);
  }

  function invia(p, ora) {
    inVolo = true; nuova = false; ultimoInvio = ora;
    // metri fatti: l'integrale di v*dt, non la somma dei salti del GPS (che col rumore si gonfierebbe)
    if (ultimoCampione) metri += (p.v || 0) * Math.min((ora - ultimoCampione) / 1000, INVIO_MAX_MS / 1000);
    ultimoCampione = ora;
    const c = { lat: p.lat, lon: p.lon, v: p.v, dir: p.dir, prec: p.prec, metri };
    if (statoFiltro) c.stato = statoFiltro;
    if (passaggioPendente) { c.passaggio = passaggioPendente; c.t = ora / 1000; passaggioPendente = null; }
    const v = viaggio;
    const esito = v.campione(c);
    if (!esito) { inVolo = false; return; }
    esito.then((r) => (r.status === 200 ? r.json() : Promise.reject(new Error("HTTP " + r.status)))).then((j) => {
      if (viaggio !== v) return;
      const prec = rispostaPrec;
      risposta = j; rispostaOra = Date.now(); rispostaPrec = j;
      if (j.stato) statoFiltro = j.stato;   // dopo una risposta «incerta» si rimanda l'ultimo stato buono (il server lo scarta dopo 5 s)
      const passato = passaggio(prec, j);
      if (passato) passaggioPendente = passato;
    }).catch(() => {
      if (viaggio !== v) return;
      risposta = null; rispostaPrec = null; statoFiltro = null;
    }).then(() => { inVolo = false; if (viaggio === v) aggiorna(); });
  }

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && stato === "in_viaggio" && !lock) schermoAcceso();
  });
  $("inizia").addEventListener("click", inizia);
  $("fine").addEventListener("click", fine);
  imposta("spenta");
})(typeof window !== "undefined" ? window : globalThis);
