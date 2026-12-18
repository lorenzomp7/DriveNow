# Server per i guidatori (`/api/guida`)

`POST /api/guida` risponde a un guidatore con una richiesta e una risposta, senza connessione aperta e senza
toccare la simulazione della demo (`drivenow/guida.py`, un Advisor e un lock propri). Corpo (massimo 1024 byte), in due forme:

- **A, già abbinata** (resta per compatibilità e per i test): `{"p": pseudonimo, "edge": "...", "pos": m, "v": m/s}`.
- **B, dal telefono** (riconosciuta dalla presenza di `lat`): `{"p", "lat", "lon", "v": m/s o null, "dir": gradi di bussola
  [0, 360) o null, "prec": metri (> 0), "stato"?}`. Il server trova la strada e il punto (`drivenow/matching.py`: proiezione
  UTM della rete, candidati entro `clamp(3·prec, 20, 50)` m, scelta per distanza, rotta e continuità) e applica un passo del
  filtro di Kalman. Con `edge`/`pos` e `lat` insieme: 400 (una forma sola).

Più, in entrambe, l'elenco facoltativo `passaggi` (massimo 10 voci `{"nodo", "accesso", "t"}`, vedi sotto) e, con i passaggi,
`ora_invio`: l'ora del telefono (s) al momento dell'invio. Il server sposta ogni `t` sul proprio orologio
(`t + (ora server - ora_invio)`) prima del controllo dei 600 s: un telefono con l'orologio sbagliato non perde i passaggi. Resta
l'errore della rete (al più 1,5 s, il timeout del telefono). Senza `ora_invio` (o non numerico) vale l'orologio del telefono.

Risposta: `consiglio` (`kind`, `target` in km/h), `fascia` (`low`, `high` in km/h), `semaforo` (`nodo`,
`distanza` in m, `accesso`: la strada che arriva al semaforo), `secondi` (tempo d'arrivo al semaforo alla velocità consigliata, `null` senza tempi) e `affidabilita`:
`nessuna` (semaforo senza dati), `bassa` (tempi solo probabili), `certa`. Senza fonte dei tempi (senza archivio, cioè senza `DRIVENOW_DATA_DIR`, o per un semaforo non ancora archiviato) ogni
semaforo è sconosciuto: `kind` è `unknown`, mai `go`, e `target` e `fascia` (`low`, `high`) sono `null`: il limite di velocità non è un consiglio.
La forma B aggiunge `abbinamento` (`"certo"` o `"incerto"`) e `stato`.

**Forma B: rete base, poi cella (voce 76).** Il server abbina prima la posizione alla rete base (Willy-Brandt sulla VM). Solo se
questa non trova strade (`nessuna_strada`) o non ha coordinate (`senza_mappa`) e le celle sono accese (`DRIVENOW_CELLE=1`, vedi
[celle.md](celle.md)), cerca la cella di circa 2 × 2 km della posizione: se è in memoria abbina lì e dà il consiglio come
sempre; altrimenti la mette in coda e risponde subito, senza aspettare, **«mappa in preparazione»**:

```json
{"consiglio": {"kind": "nessuno", "target": null}, "fascia": {"low": null, "high": null}, "semaforo": null,
 "secondi": null, "affidabilita": "nessuna", "abbinamento": "incerto", "stato": null, "mappa": "in preparazione"}
```

Il campo `mappa` c'è solo in questa risposta; la pagina Guida mostra «Mappa in preparazione». Gli altri motivi di incertezza
della rete base (precisione, strade ambigue, filtro) restano «nessun consiglio» come prima. Nelle celle ogni semaforo è
«non conosciuto» finché nessuno scrive nell'archivio con le strade delle celle (mai un verde).

**Abbinamento incerto = nessun consiglio.** Se la precisione è oltre 30 m, nessuna strada è nel raggio, i candidati
plausibili portano a semafori diversi (strade parallele vicine, fermo senza direzione su una strada a doppio senso), il
filtro è troppo incerto (σ > 20 m) o la rete non ha coordinate (la demo `demo_city`), la risposta è 200 con
`consiglio.kind = "nessuno"`, `semaforo`, `secondi` e `stato` a `null`: un semaforo sbagliato è peggio di nessuno.
I `passaggi` di una richiesta accettata entrano comunque in coda.

**Stato del filtro.** `stato` = `{"edge", "s", "v", "P": [p00, p01, p11], "t"}` (strada, metri lungo la strada, m/s,
covarianza, ora del server): è dentro la risposta e il telefono lo rimanda tale e quale alla richiesta dopo; il server
non conserva nulla. Un `stato` di tipo sbagliato o incompleto, con strada sconosciuta (un'altra rete), più vecchio di 5 s o con
una matrice non valida è ignorato (200) e il filtro riparte da capo: il telefono rimanda uno stato scritto dal server e un 400 gli toglierebbe il consiglio.

| Caso | Risposta |
|---|---|
| strada sconosciuta, `pos` fuori dalla strada (meno di 0 o oltre la sua lunghezza; 0 e la lunghezza sono ammessi), numeri mancanti o non finiti, `lat`/`lon`/`prec`/`dir` non validi (`lat` fuori da ±90, `lon` fuori da ±180, `prec` ≤ 0, `dir` fuori da [0, 360)), forma A e B insieme, `Content-Length` assente o falso, JSON non valido | 400 |
| corpo non arrivato per intero entro 2 s dall'inizio della lettura (`GUIDA_LETTURA_S`, scadenza totale: un client lento che manda un byte alla volta è tagliato) | 400 |
| corpo oltre 1024 byte (rifiutato senza leggerlo) | 413 |
| due richieste dello stesso pseudonimo a meno di 0,8 s l'una dall'altra (un telefono che invia ogni secondo, anche con jitter, passa); guidatori attivi (ultimi 10 s) già `DRIVENOW_GUIDA_MAX` (default 50) | 429 |

Memoria: la posizione (`lat`/`lon`, strada, punto, velocità) e lo stato del filtro servono solo a rispondere e non viene conservata; per ogni pseudonimo
resta soltanto l'istante dell'ultima richiesta, al massimo `GUIDA_MAX` pseudonimi, dimenticati dopo 10 s (la pulizia
avviene a ogni richiesta e a ogni `/api/status`; non c'è un thread di pulizia). La posizione non entra nella flotta. Resta sul volume solo la mappa della zona (circa 2 × 2 km) con il giorno dell'ultimo uso,
vedi [celle.md](celle.md).
La coda verso l'archivio dei semafori tiene solo aggregati `{semaforo, accesso, secondo, conteggio}` (al più
`GUIDA_MAX`), senza pseudonimo o posizione: `accesso` è la strada che arriva al semaforo (la risposta la dà come
`semaforo.accesso` e il telefono la rimanda con il passaggio), `secondo` è il secondo sull'orologio del server. Sono scartati i
nodi che non sono semafori, i passaggi senza `accesso` e quelli con un `accesso` che non porta a quel nodo. Oltre `GUIDA_MAX`
aggregati la coda perde i più vecchi (`deque` con `maxlen`). Con `DRIVENOW_DATA_DIR` il thread `archivio` la svuota ogni 10 s
(`signal_store.consuma_coda`) e la porta al solo `ProbeLearner`, non all'archivio dei tempi ([archivio.md](archivio.md)); senza archivio la coda si
svuota solo con il riavvio.

`GET /api/status`: `{"guidatori", "celle" (le celle pronte in memoria, 0 senza celle), "risposta_ms": {"p50", "p95", "n"}}`;
i tempi sono quelli degli ultimi 200 consigli (`CAMPIONI_MAX`, indipendente da `GUIDA_MAX`). `risposta_ms` misura l'abbinamento, il passo di Kalman e il calcolo del consiglio: esclude
la lettura del corpo e l'attesa del lock.

## Rischi rimasti (non corretti)

- Uno `stato` inventato ma dentro i limiti (varianze tra 0,25 e i massimi di `matching.py`, età, strada raggiungibile)
  sposta ancora un poco il risultato. Il rimedio vero sarebbe firmare lo `stato` (HMAC con una chiave casuale del
  processo): non è fatto.
- Pseudonimi scelti dal client: chi ne inventa 50 nuovi ogni 10 s può saturare il tetto `GUIDA_MAX` e far dare 429
  a tutti gli altri guidatori.
- Chiunque può gonfiare i conteggi della coda con fino a 10 passaggi uguali per richiesta: gonfia solo il `ProbeLearner`
  (i passaggi della guida non entrano nell'archivio dei tempi, voce 77). I conteggi non sono verificabili.
- Il secondo di un passaggio ha l'errore della rete (al più 1,5 s) anche con `ora_invio`.

La demo (`python -m drivenow.server`) ferma la simulazione quando nessuna diretta (`/api/stream`) è aperta e la
riprende alla prima connessione.

## Tempi di risposta misurati

Misura locale (funzione `misura_risposte` in `tests/test_guida.py`), **non** eseguita su GitHub Actions né sulla
VM Oracle; il test `test_tempi_di_risposta_p95_sotto_100_ms` ripete la misura e controlla solo p95 < 100 ms.

- Data: 2026-12-16. Macchina: sandbox Linux 6.18 x86_64, Intel Xeon 2,3 GHz, 2 CPU, Python 3.13.18.
- Server e client nello stesso processo, rete locale (127.0.0.1), città di prova `demo_city`, tempi dei semafori finti.
- n = 200 richieste con 200 pseudonimi diversi, una dopo l'altra, `GUIDA_MAX` = 200: p50 = 0,96 ms, p95 = 1,46 ms,
  massimo 8,62 ms (tempo visto dal client, connessione compresa). Una sola serie, su una sola macchina.
- Non coprono le richieste contemporanee, la rete vera né una cella con dati veri.

La prova di carico con più guidatori contemporanei (`tools/carico_guida.py`, workflow `carico-guida.yml`) e il tetto `DRIVENOW_GUIDA_MAX`
sono in [prestazioni.md](prestazioni.md).
