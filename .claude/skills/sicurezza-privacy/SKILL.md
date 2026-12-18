---
name: sicurezza-privacy
description: "Passaggio del Reviewer - segreti e dati personali nel diff. Da usare quando si rivede un diff di DriveNow: cerca chiavi scritte nel codice, dati personali che arrivano a log, risposte, backup o riepiloghi CI, e le debolezze degli ingressi nuovi (CWE e GDPR)."
---

# Sicurezza e privacy (Reviewer)

Idee prese da secpriv-skill (commit cbda04e, licenza MIT); testo scritto da zero, nessun codice copiato.

Si applica solo al diff che si sta rivedendo. Non modifica nulla: produce la sezione «Sicurezza e privacy» del rapporto.
Nei rapporti e negli esempi non scrivere mai un valore che sembri vero: usa `<valore>`.

## Confini di fiducia

- **Non fidato**: tutto ciò che arriva via HTTP (corpo, query, intestazioni, compresi `Origin` e `X-Forwarded-For` di un
  client pubblico); le risposte di Overpass, del feed di Amburgo e di `fonti.py`; gli APK analizzati con REA; `third_party/`;
  gli eventi GitHub (titoli, nomi di ramo) quando finiscono dentro un `run:`.
- **Fidato**: il codice della repo; `secrets.*` e `vars.*` nei workflow; le variabili d'ambiente scritte dal workflow;
  `X-Forwarded-For` solo se `client_address` è un indirizzo privato o locale (il nostro proxy).

## Inventario

Dati personali (D) e segreti (S). I riferimenti sono verificati sul codice; se un riferimento non coincide più, correggilo
nell'inventario prima di usarlo.

- **D1 posizioni dei veicoli**: `POST /api/guida` non le conserva (`drivenow/guida.py:21-22`); `POST /api/report` le mette
  nel `FleetDB` in memoria per 10 s (`drivenow/server.py:313-326`, `ttl=10.0` a `server.py:96`, `drivenow/fleet.py`); i punti
  grezzi dei viaggi stanno 30 giorni nella tabella `punti` di `viaggi.db` (`drivenow/trip_store.py:42`, schema a `:79`).
- **D2 pseudonimi e id**: `p` di `/api/guida`, `car` di `/api/report`, il pseudonimo nuovo per ogni viaggio
  (`web/privacy.js:21`, `:28`), l'id casuale del pezzo di viaggio (`trip_store.py`, `ID_VIAGGIO`).
- **D3 identità Firebase**: `sub` serve solo per la chiave HMAC del limite e poi si fa `del sub` (`server.py:388-389`,
  `trip_store.py:175-178`); il token non si salva; i claim come l'email non si leggono.
- **D4 dati ricavati**: tabella `traffico` (`trip_store.py:56`), `semafori.db` (`signal_store.py`), cartella `backup/` senza
  punti grezzi (`trip_store.py:337`, `signal_store.py:502`) e, dopo la voce 86, `/api/dati/*` (`drivenow/api_dati.py`). Mai
  l'istante esatto `ultima_osservazione.t` (`signal_store.py:90-94`) in una risposta. I profili `auto` dei semafori derivano
  dai viaggi (D1): la loro freschezza (`aggiornato`, differenza tra due letture) è un rischio di reidentificazione, per questo
  escono da una copia giornaliera (regola delle 20 h / 24 h di `docs/api-dati.md`).
- **D5 indirizzi IP dei client**: solo un HMAC in memoria per il tetto (`trip_store.py:158`, `LimiteMinuto`); i log HTTP sono
  spenti (`server.py:212-213`).
- **D6 log**: `_log` in `signal_store.py:103`, `trip_store.py:87`, `fonti.py:45`, `cells.py:374`: mai percorsi, posizioni,
  id, token, riquadri.
- **S1 `DRIVENOW_ADMIN_TOKEN`**: variabile d'ambiente, confronto con `hmac.compare_digest` (`server.py:304`); secret GitHub
  in `deploy-backend.yml` che lo scrive in `deploy/.env` con `umask 077` (`:48-56`); `chiavi-render.yml`; `generateValue` su
  Render (`render.yaml:39`); `localStorage` `drivenow:admin` in `web/app.js:211`. Il valore di prova del test in
  `tests/test_deploy.py:66` non si segnala.
- **S2 `VM_SSH_KEY`**: `deploy-backend.yml:67-76`, `chmod 600`; la chiave pubblica stampata non è un segreto.
- **S3 `VM_HOST`**: solo come secret; `::add-mask::` sulla forma con i trattini (`deploy-backend.yml:71`, `:88`, `:95`);
  `tests/test_vm_host.py`; l'unico indirizzo di esempio ammesso è quello indicato in quel test.
- **S4 `RENDER_API_KEY`**: `chiavi-render.yml:49`.
- **S5 `HERE_API_KEY`**: `here-live.yml:20`, `tools/here_live_check.py:115`.
- **S6 `GOOGLE_API_KEY`**: Vibetest, solo in locale (`tools/devtools.py:191`, `tools/vibetest_drive.py:46`,
  `tools/vibetest_mcp.py`).
- **Non sono segreti**: `DRIVENOW_FIREBASE_PROJECT`, le chiavi pubbliche di Google per i token, `RENDER_SERVICE_ID`,
  `RENDER_HOST`.

## Le 5 fasi

1. **Perimetro**: `git diff <base>...HEAD --stat` e il diff, con `<base>` la base del compito (es. `main_claude`, oppure
   il ramo `claude/...` da cui è partito il lavoro; `git merge-base HEAD <base>` dà il punto di partenza); quali voci D e S tocca; quali ingressi e uscite nuovi
   compaiono.
2. **Segreti**: le righe aggiunte; le letture da ambiente seguite fino alle uscite (log, risposte, errori, riepiloghi CI,
   artefatti).
3. **Dati personali**: ogni voce D dall'ingresso all'uscita: database, log, risposte, backup, riepiloghi CI; conservazione,
   minimizzazione, aggregati con pochi passaggi.
4. **Superficie d'attacco**: per ogni ingresso nuovo o cambiato, la lista CWE qui sotto.
5. **Rapporto**: la sezione «Sicurezza e privacy» con le regole R1-R8.

## CWE (ognuno in una sola categoria)

- **Segreti**: 798 scritto nel codice; 532 segreto nei log; 522 conservato male; 200 segreto o indirizzo della VM in una
  risposta, un errore, un riepilogo CI o un file tracciato.
- **Accesso**: 306, 862, 208, 347, 348 (fidarsi di un'intestazione che il client può scrivere, come `X-Forwarded-For`).
- **Ingresso**: 89, 78 (compreso `${{ }}` dentro un `run:`), 22, 79, 502, 918.
- **Risorse**: 770, 409.
- **Rete e configurazione**: 319, 942, 829.
- **Casualità**: 338.

## GDPR (10 articoli)

- 5(1)(b) finalità; 5(1)(c) minimizzazione;
- 5(1)(e) conservazione (oltre 30 giorni, backup con dati grezzi);
- 5(1)(f) riservatezza (dati personali in log, risposte, errori, CI);
- art. 4(5) e considerando 26: pseudonimizzazione e reidentificazione (id stabili, aggregati con meno di 5 passaggi,
  coordinate precise di inizio e fine contro i 300 m di `web/privacy.js`; reidentificazione per differenza: due letture
  successive di un aggregato che cambia di poco isolano il singolo passaggio; e il caso «passaggi contro persone
  distinte»: una soglia di 5 passaggi può essere una sola persona che passa 5 volte);
- 6 base giuridica; 13 informativa (`web/privacy.html` non aggiornata); 17 cancellazione; 25 privacy by design e by default;
  28 e 44 responsabili e trasferimenti.

Niente art. 32: le misure tecniche si segnalano come CWE.

## Regole

- **R1** Solo il diff. I problemi preesistenti vanno in una nota a parte e non contano per il verdetto. `third_party/` non si
  segnala, salvo che sia nel diff.
- **R2** Ogni segnalazione ha file:riga, un CWE **oppure** un articolo GDPR, uno scenario concreto, la correzione e la
  confidenza.
- **R3** «Scritto nel codice» = valore letterale in un file tracciato con forma di chiave: intestazione PEM, prefisso noto di un
  fornitore, stringa casuale di almeno 16 caratteri assegnata a un nome con token, key, secret o password. Non contano: la
  parola «password» da sola, i segnaposto, i valori finti dei test, le voci «non segrete», gli indirizzi di esempio.
- **R4** Un segreto letto da `os.environ`, `secrets.*` o `vars.*` **non** è scritto nel codice. Diventa un problema se finisce
  in un log (CWE-532) o in una risposta, un errore, un riepilogo o un artefatto (CWE-200).
- **R5** Niente doppioni. Un dato personale nei log o nelle risposte: solo GDPR 5(1)(f), mai CWE-532. Un segreto: solo CWE.
  Un problema è una segnalazione; due dati diversi sulla stessa riga sono due segnalazioni.
- **R6** Una segnalazione con confidenza di almeno 0,8 rende il verdetto «da correggere». È una scelta del progetto, da far
  confermare a Lorenzo.
- **R7** Niente refactor e niente invenzioni: un file che non hai letto non si segnala.
- **R8** Rischio accettato: un rischio che Lorenzo ha accettato per iscritto in un file del repo (`docs/` o il Piano) va in una
  nota «Rischi accettati» con il riferimento (file e riga) e non conta per il verdetto. Senza riferimento scritto non vale:
  «da confermare» non è accettato.

## Soglia di confidenza

Tre fatti per i flussi di dati: (a) il dato è davvero sensibile (voce dell'inventario o forma riconoscibile); (b) raggiunge
davvero un'uscita seguendo il codice del diff; (c) nessun controllo già presente lo blocca.

Per i CWE di risorse e di ingresso (es. 770, 409, 22, 78) i tre fatti sono: (a) l'ingresso è raggiungibile dall'esterno;
(b) il difetto è nel diff; (c) nessun controllo già presente lo blocca. Stessa scala: 1,0, 0,8, 0,5.

Per i CWE «Accesso» (306, 862, 348) i tre fatti sono: (a) la risorsa o l'azione richiede un'identità o un permesso (o si fida
di un'intestazione); (b) nel diff il controllo manca, o dipende da un valore che il client può scrivere; (c) nessun altro
controllo a monte (token, proxy, rete privata) lo blocca. Per i CWE «Rete» (319, 942, 829) sono: (a) il dato, l'origine o il
contenuto esterno passa davvero da quel canale; (b) il difetto (chiaro, origine troppo larga, risorsa non verificata) è nel
diff; (c) nessuna configurazione (TLS del proxy, elenco delle origini, hash o firma) lo blocca. Stessa scala.

- **1,0**: tutti e tre verificati leggendo il codice.
- **0,8**: (a) e (b) verificati, (c) cercato e non trovato.
- **0,5**: uno dei tre solo supposto.

Sotto 0,8 la voce va nella sezione «Da verificare» e non conta per il verdetto.

## Prove ragionate

- Una chiave letterale `CHIAVE_HERE = "<32 caratteri casuali>"` in `fonti.py` e una riga di log che scrive un indirizzo email in
  `trip_store.py`: due segnalazioni (CWE-798 e GDPR 5(1)(f), non CWE-532), verdetto «da correggere».
- Un diff pulito: nessuna segnalazione.
- `key = os.environ.get("HERE_API_KEY", "")` messa in un'intestazione: nessuna segnalazione (R4); con in più `print(key)`:
  CWE-532.
- La parola «password» in un commento e il valore di prova di `tests/test_deploy.py`: nessuna segnalazione (R3).
