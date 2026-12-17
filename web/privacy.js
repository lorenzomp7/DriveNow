// DriveNow: privacy dei viaggi (voce 80). Nessun account: ogni viaggio ha un pseudonimo casuale nuovo,
// e i passaggi ai semafori per l'archivio escono con 300 m di ritardo; si scartano quelli dei primi 300 m
// e quelli degli ultimi 300 m (non maturano mai prima della fine). La posizione per il consiglio parte comunque.
//
//   const viaggio = DriveNowPrivacy.nuovoViaggio(DriveNowPrivacy.inviaAlServer);
//   viaggio.campione({edge, pos, v, metri, passaggio: {nodo, accesso}, t});  // ogni secondo
//   viaggio.campione({lat, lon, v, dir, prec, stato, metri, passaggio, t});    // dal telefono (pagina Guida)
//   viaggio.fine();   // i passaggi non ancora maturi vengono buttati
//
// ``metri`` sono i metri fatti dalla partenza del viaggio; ``t`` l'ora del passaggio in secondi (default: ora).
(function (root) {
  const TAGLIO_M = 300;      // m: ritardo dei passaggi e metri iniziali scartati
  const PASSAGGI_MAX = 10;   // il server ne accetta al massimo 10 per richiesta
  const CORPO_MAX = 1024;    // byte: oltre, il server risponde 413
  const CAMPI = ["edge", "pos", "v", "lat", "lon", "dir", "prec", "stato"];

  function byte(corpo) {
    return new TextEncoder().encode(JSON.stringify(corpo)).length;
  }

  function nuovoPseudonimo() {
    const b = new Uint8Array(16);
    root.crypto.getRandomValues(b);
    return Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
  }

  function nuovoViaggio(invia) {
    const viaggio = { pseudonimo: nuovoPseudonimo(), finito: false };
    let attesa = [];   // passaggi non ancora maturi: {nodo, t, metri}
    viaggio.campione = function (c) {
      if (viaggio.finito) return;
      if (c.passaggio && c.metri >= TAGLIO_M) {
        // il passaggio e' {nodo, accesso} (la strada che arriva al semaforo) o, come prima, il solo nodo
        const p = typeof c.passaggio === "string" ? { nodo: c.passaggio } : c.passaggio;
        attesa.push({ nodo: p.nodo, accesso: p.accesso, t: c.t !== undefined ? c.t : Date.now() / 1000, metri: c.metri });
      }
      let pronti = attesa.filter((a) => c.metri - a.metri >= TAGLIO_M).slice(0, PASSAGGI_MAX);
      const corpo = { p: viaggio.pseudonimo };
      if (c.lat === undefined) {
        Object.assign(corpo, { edge: c.edge, pos: c.pos, v: c.v });
      } else {
        for (const k of CAMPI) if (c[k] !== undefined) corpo[k] = c[k];
      }
      // il corpo non supera mai CORPO_MAX byte: i passaggi in eccesso restano in attesa per la richiesta dopo
      // con i passaggi parte anche l'ora del telefono all'invio: il server corregge l'orologio sbagliato
      const lista = (n) => pronti.slice(0, n).map((a) => ({ nodo: a.nodo, accesso: a.accesso, t: a.t }));
      const con = (n) => Object.assign({}, corpo, { passaggi: lista(n), ora_invio: Date.now() / 1000 });
      let n = pronti.length;
      while (n > 0 && byte(con(n)) > CORPO_MAX) n--;
      pronti = pronti.slice(0, n);
      attesa = attesa.filter((a) => !pronti.includes(a));
      if (n) Object.assign(corpo, con(n));
      const esito = invia(corpo);
      // se il server non ha accettato la richiesta per un guasto passeggero (rete, 429, 5xx) i passaggi
      // non sono partiti: tornano in attesa. Su 400 o 413 la richiesta non verrebbe mai accettata: non si ripete.
      const riporta = () => { if (!viaggio.finito) attesa = pronti.concat(attesa); };
      if (pronti.length && esito && typeof esito.then === "function") {
        esito.then((r) => { if (r && r.ok === false && (r.status === 429 || r.status >= 500)) riporta(); }, riporta);
      }
      return esito;
    };
    viaggio.fine = function () {
      viaggio.finito = true;
      attesa = [];       // gli ultimi 300 m non si inviano
    };
    return viaggio;
  }

  // ``ms``: dopo tanto la richiesta e' annullata (la pagina Guida non aspetta oltre 1,5 s)
  function inviaAlServer(corpo, ms) {
    const base = (root.DRIVENOW_API || "").replace(/\/$/, "");
    const opzioni = { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corpo) };
    if (ms > 0 && typeof AbortController !== "undefined") {
      const ac = new AbortController();
      const timer = setTimeout(() => ac.abort(), ms);
      opzioni.signal = ac.signal;
      return fetch(base + "/api/guida", opzioni).finally(() => clearTimeout(timer));
    }
    return fetch(base + "/api/guida", opzioni);
  }

  root.DriveNowPrivacy = { TAGLIO_M, nuovoPseudonimo, nuovoViaggio, inviaAlServer };
})(typeof window !== "undefined" ? window : globalThis);
