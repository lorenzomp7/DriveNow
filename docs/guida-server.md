# Server per i guidatori (`/api/guida`)

`POST /api/guida` risponde a un guidatore con una richiesta e una risposta, senza connessione aperta e senza
toccare la simulazione della demo (`drivenow/guida.py`, un Advisor e un lock propri). Corpo (massimo 1024 byte):
`{"p": pseudonimo, "edge": "...", "pos": m, "v": m/s}` con strada e posizione già abbinate, più l'elenco
facoltativo `passaggi` (massimo 10 voci `{"nodo", "t"}`, vedi sotto). `lat` e `lon` non vengono letti.

Risposta: `consiglio` (`kind`, `target` in km/h), `fascia` (`low`, `high` in km/h), `semaforo` (`nodo`,
`distanza` in m), `secondi` e `affidabilita`: `nessuna` (semaforo senza dati), `bassa` (tempi solo probabili),
`certa`. Senza fonte dei tempi (oggi sempre) ogni semaforo è sconosciuto: `kind` è `unknown`, mai `go`, e `target` e `fascia` (`low`, `high`) sono `null`: il limite di velocità non è un consiglio.

| Caso | Risposta |
|---|---|
| strada sconosciuta, `pos` fuori dalla strada (meno di 0 o oltre la sua lunghezza; 0 e la lunghezza sono ammessi), numeri mancanti o non finiti, `Content-Length` assente o falso, JSON non valido | 400 |
| corpo non arrivato per intero entro 2 s dall'inizio della lettura (`GUIDA_LETTURA_S`, scadenza totale: un client lento che manda un byte alla volta è tagliato) | 400 |
| corpo oltre 1024 byte (rifiutato senza leggerlo) | 413 |
| due richieste dello stesso pseudonimo a meno di 0,8 s l'una dall'altra (un telefono che invia ogni secondo, anche con jitter, passa); guidatori attivi (ultimi 10 s) già `DRIVENOW_GUIDA_MAX` (default 50) | 429 |

Memoria: la posizione (strada, punto, velocità) serve solo a rispondere e non viene conservata; per ogni pseudonimo
resta soltanto l'istante dell'ultima richiesta, al massimo `GUIDA_MAX` pseudonimi, dimenticati dopo 10 s (la pulizia
avviene a ogni richiesta e a ogni `/api/status`; non c'è un thread di pulizia). La posizione non entra nella flotta.
La coda verso l'archivio dei semafori tiene solo aggregati `{semaforo, intervallo (60 s), conteggio}` (al massimo
`GUIDA_MAX`), senza pseudonimo, posizione o strada; i nodi che non sono semafori sono scartati. Oltre `GUIDA_MAX` aggregati la coda perde i più vecchi (`deque` con `maxlen`). L'archivio vero
non esiste ancora (voce 77): la coda si svuota solo con il riavvio.

`GET /api/status`: `{"guidatori", "celle" (0: le celle non ci sono ancora), "risposta_ms": {"p50", "p95", "n"}}`;
i tempi sono quelli degli ultimi 200 consigli (`CAMPIONI_MAX`, indipendente da `GUIDA_MAX`). `risposta_ms` misura solo il calcolo del consiglio: esclude
la lettura del corpo e l'attesa del lock.

## Rischi rimasti (non corretti)

- Pseudonimi scelti dal client: chi ne inventa 50 nuovi ogni 10 s può saturare il tetto `GUIDA_MAX` e far dare 429
  a tutti gli altri guidatori.
- Chiunque può gonfiare i conteggi della coda con fino a 10 passaggi uguali per richiesta. Da considerare prima
  della voce 77 (archivio): oggi i conteggi non sono verificabili.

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
