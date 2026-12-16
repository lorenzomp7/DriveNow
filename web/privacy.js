// DriveNow: privacy dei viaggi (voce 80). Nessun account: ogni viaggio ha un pseudonimo casuale nuovo,
// e i passaggi ai semafori per l'archivio escono con 300 m di ritardo; si scartano quelli dei primi 300 m
// e quelli degli ultimi 300 m (non maturano mai prima della fine). La posizione per il consiglio parte comunque.
//
//   const viaggio = DriveNowPrivacy.nuovoViaggio(DriveNowPrivacy.inviaAlServer);
//   viaggio.campione({edge, pos, v, metri, passaggio: "nodo-del-semaforo-appena-passato", t});  // ogni secondo
//   viaggio.fine();   // i passaggi non ancora maturi vengono buttati
//
// ``metri`` sono i metri fatti dalla partenza del viaggio; ``t`` l'ora del passaggio in secondi (default: ora).
(function (root) {
  const TAGLIO_M = 300;      // m: ritardo dei passaggi e metri iniziali scartati
  const PASSAGGI_MAX = 10;   // il server ne accetta al massimo 10 per richiesta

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
        attesa.push({ nodo: c.passaggio, t: c.t !== undefined ? c.t : Date.now() / 1000, metri: c.metri });
      }
      const pronti = attesa.filter((a) => c.metri - a.metri >= TAGLIO_M).slice(0, PASSAGGI_MAX);
      attesa = attesa.filter((a) => !pronti.includes(a));
      const corpo = { p: viaggio.pseudonimo, edge: c.edge, pos: c.pos, v: c.v };
      if (pronti.length) corpo.passaggi = pronti.map((a) => ({ nodo: a.nodo, t: a.t }));
      const esito = invia(corpo);
      // se il server non ha accettato la richiesta, i passaggi non sono partiti: tornano in attesa
      const riporta = () => { if (!viaggio.finito) attesa = pronti.concat(attesa); };
      if (pronti.length && esito && typeof esito.then === "function") {
        esito.then((r) => { if (r && r.ok === false) riporta(); }, riporta);
      }
      return esito;
    };
    viaggio.fine = function () {
      viaggio.finito = true;
      attesa = [];       // gli ultimi 300 m non si inviano
    };
    return viaggio;
  }

  function inviaAlServer(corpo) {
    const base = (root.DRIVENOW_API || "").replace(/\/$/, "");
    return fetch(base + "/api/guida", { method: "POST", headers: { "Content-Type": "application/json" },
                                         body: JSON.stringify(corpo) });
  }

  root.DriveNowPrivacy = { TAGLIO_M, nuovoPseudonimo, nuovoViaggio, inviaAlServer };
})(typeof window !== "undefined" ? window : globalThis);
