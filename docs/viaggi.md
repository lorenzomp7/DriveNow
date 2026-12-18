# Ricezione e archivio dei viaggi (voce 85)

Il telefono (app, voce 84) manda i punti del viaggio al server, che li tiene 30 giorni come dati grezzi e ne ricava, per
sempre, i tempi dei semafori (voce 77) e la velocità media delle strade. Solo libreria standard: `drivenow/firebase_token.py`,
`drivenow/trip_store.py`, `POST /api/viaggi` in `drivenow/server.py`.

## `POST /api/viaggi`

```
POST /api/viaggi
Authorization: Bearer <ID token Firebase>
Content-Type: application/json
Content-Encoding: gzip

gzip( {"v": 1,
       "id": "<32 cifre esadecimali>",   // identificativo casuale del pezzo di viaggio
       "ora_invio": <s Unix, orologio del telefono all'invio>,        // facoltativo
       "punti": [[t, lat, lon, v, dir, prec], ...]} )
```

`t` in secondi Unix dell'orologio del telefono, strettamente crescente; `v` in m/s o `null`; `dir` 0-360 o `null`; `prec`
in metri, maggiore di 0. Un lotto è un pezzo di viaggio con un solo `id` (nuovo ogni 30 minuti; inizio e fine del viaggio li
taglia il telefono). Con `ora_invio` il server sposta i `t` sul proprio orologio (`t + (ora del server - ora_invio)`, come per
i passaggi di `/api/guida`); senza, si fida dell'orologio del telefono.

Tetti (costanti di `trip_store.py`): 256 KB compressi, 2 MB dopo la decompressione (contro le «bombe» gzip), 3600 punti,
6 lotti al minuto per token, corpo letto entro 10 s. Un solo punto sbagliato rifiuta tutto il lotto: mai dati parziali.

| condizione | risposta |
|---|---|
| `DRIVENOW_FIREBASE_PROJECT` assente, o archivio dei viaggi spento (Render, cartella non scrivibile) | 503 `non configurato`, corpo non letto |
| `Content-Length` assente o 0 | 400 |
| `Content-Length` oltre 256 KB | 413, corpo non letto |
| `Authorization` assente o non `Bearer` | 401 con `WWW-Authenticate: Bearer` |
| token non valido, scaduto, di un altro progetto | 401 (stesso testo per tutti) |
| chiavi pubbliche di Google non scaricabili | 503 con `Retry-After: 60`; mai accettato |
| più di 6 lotti nell'ultimo minuto per quel token | 429 con `Retry-After` |
| `Content-Encoding` non `gzip`, gzip rotto, JSON non valido, campi o punti non validi | 400 |
| oltre 2 MB in chiaro | 413 |
| stesso `id` e stesso primo `t` già ricevuti | 200 `{"duplicato": true}`, niente di nuovo |
| coda di elaborazione piena (50 lotti) | 503 con `Retry-After: 60`, niente salvato |
| accettato (i punti sono scritti) | 202 `{"ricevuto": n}` |

`Authorization` è tra gli header permessi dal preflight CORS per le origini di `DRIVENOW_ALLOWED_ORIGINS`.

## Il token Firebase

Il token è un ID token Firebase (JWT RS256) di un progetto Firebase **dedicato a DriveNow**, separato da quello di FreeWay.
Il server ha bisogno solo dell'**ID del progetto** (pubblico, non segreto): variabile `DRIVENOW_FIREBASE_PROJECT`, scritta in
`deploy/.env` dal workflow «Deploy backend» se esiste la variabile del repository con lo stesso nome (facoltativa: senza,
il deploy riesce e `/api/viaggi` risponde 503). Nessun valore Firebase è nel codice, nei test o nel compose.

Controlli (`firebase_token.py`): `alg` = RS256; `kid` tra le chiavi di Google; firma RSA PKCS#1 v1.5 con SHA-256 verificata
con `pow(firma, e, n)` e confronto a tempo costante dell'**intera** codifica attesa (`00 01 FF..FF 00` + DigestInfo + hash,
lunga quanto il modulo; la firma deve essere lunga quanto il modulo, modulo almeno 1024 bit); poi `iss` =
`https://securetoken.google.com/<progetto>`, `aud` = `<progetto>`, `exp` nel futuro, `iat` e `auth_time` al più 60 s avanti,
`sub` non vuoto e di al più 128 caratteri, e il claim `firebase.sign_in_provider` presente e diverso da `anonymous` (un token
senza il claim, o ottenuto con l'accesso anonimo, dà 401). Token oltre 4096 byte rifiutati.

Chiavi pubbliche: JWK Set di Google per i token Firebase,
`https://www.googleapis.com/service_accounts/v1/jwk/securetoken@system.gserviceaccount.com`, scaricato con `urllib` (timeout
5 s) fuori dai lock e tenuto in memoria per il `max-age` di `Cache-Control` (al più un giorno). Un `kid` sconosciuto fa
scaricare di nuovo al più una volta ogni 60 s; dopo un fallimento non si riprova prima di 60 s. **Questo indirizzo non è stato
confrontato con la documentazione Firebase da questa sessione (rete bloccata): va verificato.**

Il server **non salva** il token, né la firma, né il `sub`, né l'email: nel database c'è solo l'`id` casuale del pezzo, che il
telefono cambia ogni 30 minuti, senza legame con l'account. Il limite al minuto sta solo in memoria, con chiave
`HMAC-SHA256(chiave casuale del processo, sub)`, per 60 s. Nei log non finiscono token, `sub`, `id` o coordinate. Il test
`test_il_token_non_compare_mai_nel_database` cerca token, firma, `sub` ed email nei byte di `viaggi.db`, del `-wal`, dei
`semafori.db*` e delle copie.

## Dove stanno i dati

`DRIVENOW_DATA_DIR` (sulla VM `/data`, volume `drivenow-data`), file `viaggi.db` (SQLite, WAL, `auto_vacuum=INCREMENTAL`), un
solo processo (`viaggi.db.lock`). Senza `DRIVENOW_FIREBASE_PROJECT` o senza l'archivio dei semafori (`semafori.db`) non si
apre e `/api/status` dà `"viaggi": null`.

| tabella | contenuto | durata |
|---|---|---|
| `lotti` | `id` del pezzo, primo `t` del telefono (per i duplicati), `t_inizio`, `t_fine`, `n`, `ricevuto` (ora del server), `elaborato` (0 da fare, 1 fatto, 2 scartato) | 30 giorni dalla ricezione |
| `punti` | `t` (orologio del server), `lat`, `lon`, `v`, `dir`, `prec` | come il suo lotto (cancellati in cascata) |
| `traffico` | per strada × fascia × tipo di giorno: `n` passaggi, `somma_m`, `somma_s` | per sempre |

Un lavoro, ogni ora, controlla se oggi è già stato fatto: cancella i lotti ricevuti più di 30 giorni prima (misurato su
`ricevuto`, non sull'orologio del telefono), restituisce lo spazio (`incremental_vacuum`, checkpoint del WAL) e fa la copia
`backup/viaggi-ricavati-AAAAMMGG.db` (ultime 7) con la sola tabella `traffico`: i punti grezzi non vanno nella copia, o
vivrebbero oltre 30 giorni. I dati ricavati dei semafori hanno la copia di `docs/archivio.md`.

## Elaborazione di un lotto

Thread `viaggi`, coda di al più 50 lotti, uno alla volta (`time.sleep(0)` ogni 200 punti per lasciare CPU a `/api/guida`).
Un lotto accettato ma non ancora elaborato (server fermato a metà) rientra in coda all'avvio; ogni minuto, a coda vuota, si
recuperano anche quelli rimasti fuori. Un errore su un lotto lo scarta (`elaborato` = 2) senza fermare il thread.

1. **Abbinamento** (`matching.py`, un `Abbinatore` proprio, non quello della Guida che è usato sotto il suo lock): punto per
   punto, con lo stato del punto prima; punti più vicini di 0,8 s saltati; si usano solo i punti «certo»; un punto incerto
   interrompe il tratto di viaggio.
2. **Fermate e ripartenze**: stesse regole di `ProbeLearner.report` (fermo a meno di 8 m dalla linea con v < 0,5 m/s; riparte
   con v > 2 m/s o attraversando). Vanno al `ProbeLearner` (uno solo, con un lock suo, condiviso con la coda di `/api/guida`) e
   all'archivio di 77 (fonte `auto`): fermo → `rossi`, ripartenza → `verdi` e `partenze` un secondo di reazione prima,
   attraversamento → `verdi`. Il ciclo è quello confermato dal `ProbeLearner` o già in archivio per quell'accesso, fascia e
   tipo di giorno; senza ciclo gli eventi restano al solo `ProbeLearner`.
   In pratica l'archivio dei semafori riceve le osservazioni dei viaggi **solo se il ciclo di quell'accesso è già noto** (da
   Amburgo, dall'archivio o confermato dal `ProbeLearner`): su un deploy nuovo con soli telefoni, senza Amburgo, non c'è
   nessun ciclo da cui partire e tutto resta al solo `ProbeLearner` (che riparte vuoto a ogni riavvio).
3. **Traffico**: per ogni tratto di viaggio sulla stessa strada (almeno 10 m e 3 s, senza buchi oltre 3 s) si somma la
   lunghezza percorsa e il tempo impiegato. La velocità media è `somma_m / somma_s`: **lunghezza diviso tempo di
   percorrenza**, non la media delle velocità al secondo (due passaggi a 10 e 14 m/s sulla stessa strada danno 11,7 m/s, non 12).
   Fascia e tipo di giorno sono quelli di 77 (ora locale dei semafori) all'inizio del tratto.

`/api/status` aggiunge `"viaggi": {"lotti_ricevuti" (dall'avvio), "lotti_in_coda", "punti_in_archivio", "spazio_mb"}` (o `null`):
valori in memoria, aggiornati dal thread ogni minuto (lo spazio è la somma dei file della cartella dati, copie comprese).

## Rischi rimasti

- **Privacy**: i punti grezzi sono un tragitto. Restano 30 giorni con un `id` che cambia ogni 30 minuti e senza account, ma chi
  ha il file può riunire pezzi consecutivi (stesso istante e luogo di fine e inizio). Se in app c'è un testo sulla privacy,
  deve dirlo; `web/privacy.html` riguarda la pagina e **non è stato modificato**: serve un paragrafo quando l'app (voce 84)
  esisterà, da far approvare a Lorenzo. Il taglio di inizio e fine viaggio lo fa il telefono: il server non lo controlla.
- **Dati falsi**: il token prova che chi invia ha fatto l'accesso al progetto Firebase, non che i punti siano veri. Un utente
  autenticato può mandare tracce inventate (6 lotti al minuto, 3600 punti) e sporcare `traffico` e l'archivio dei semafori;
  un account falso costa poco se l'accesso è anonimo o aperto. Nessuna difesa oltre ai tetti.
- **Firebase**: un token rubato vale circa un'ora; il progetto Firebase (separato da FreeWay) lo crea Lorenzo, e questa
  sessione non ha provato nessun token vero: la verifica è provata solo con chiavi finte. Il server non controlla se il
  progetto accetta registrazioni anonime: nel **nuovo progetto Firebase l'accesso anonimo va tenuto spento** (il server rifiuta
  comunque i token anonimi, ma restano valide le registrazioni aperte, ad esempio con email e password, se le si attiva).
- **Limite al minuto per `sub`, nessun limite per IP**: chi crea molti account (o ne ha molti) ha 6 lotti al minuto per ciascuno.
  Rischio dichiarato, senza difesa oltre ai tetti. La tabella del limite tiene al più `CHIAVI_MAX` = 10000 utenti attivi
  nell'ultimo minuto: oltre il tetto un utente nuovo riceve 429 (attesa 60 s) finché qualcuno esce dalla finestra; chi è già
  nella tabella non è toccato. Oltre quel tetto un attacco con molti account può quindi tenere fuori anche gli utenti veri.
- **Verifica RSA scritta a mano**: confronto esatto dell'intera codifica, provato con firme alterate e riempimenti sbagliati,
  ma non è una libreria collaudata; chiavi pubbliche solo da Google via HTTPS (certificati di sistema del container).
- **Chiavi di Google non scaricabili** (rete del container, Google fermo): 503 e nessun lotto; il telefono tiene i dati fino
  alla conferma. Le chiavi in cache scadute non si usano.
- **Orologio**: per il secondo del ciclo serve l'ora vera; `ora_invio` toglie lo scarto dell'orologio ma resta la durata
  dell'invio (al più qualche secondo); un lotto mandato molto dopo la fine del viaggio ha lo stesso scarto di quel ritardo.
- **CPU**: 3600 punti sono circa 3600 abbinamenti sul thread `viaggi` (~1 ms l'uno secondo `docs/prestazioni.md`), con
  `cpus: 1` condivisa con `/api/guida`. Non misurato con un lotto reale durante il carico: da fare con `tools/carico_guida.py`.
- **Abbinamento sulla sola rete caricata**: Amburgo (corridoio). Fuori dalla rete i punti sono «incerti» e il lotto si scarta
  senza dati; le celle della voce 76 non sono usate per i viaggi.
- **Spazio**: circa 250 KB all'ora di guida di grezzi (stima), 30 giorni; il volume è sul disco della VM. Nessun tetto
  all'insieme dei grezzi, solo ai lotti (50 in coda) e ai lotti al minuto per token.
- **Copia**: sullo stesso volume della VM, come quella di 77. Il `ProbeLearner` non è su disco: dopo un riavvio riparte vuoto.
- La velocità media considera anche il tempo fermo ai semafori (è il tempo di percorrenza reale), non solo la marcia.
- Il `ProbeLearner` alimentato dai viaggi **non** fornisce ancora le finestre alla Guida (solo l'archivio di 77 lo fa): sarebbe un
  cambio di comportamento non richiesto dalla voce.
