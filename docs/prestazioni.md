# Prestazioni di `/api/guida`

Misure della prova di carico `tools/carico_guida.py` (voce 83): guidatori simulati che mandano la forma B del corpo
(lat, lon, velocità, direzione, precisione, stato del filtro) circa una volta al secondo, con rumore GPS di 5–15 m, sulla rete
Willy-Brandt-Straße. Il server è quello vero (`make_handler`, abbinamento e Kalman compresi), nello stesso processo del
generatore di carico, fissato a un core (`--una-cpu`, come `cpus: 1` del container sulla VM). I tempi sono quelli visti dal
client, connessione compresa, e includono il lavoro del generatore: sono prudenti.

Comando: `python tools/carico_guida.py --guidatori 25,50,100,200 --durata 30 --seme 1 --una-cpu`. Le righe 400 e 800 hanno durata 10 s: comando non registrato, con ogni probabilità `--guidatori 400,800 --durata 10 --seme 1 --una-cpu` (non confermato). Ultima riga: `guida_max_suggerito=N`,
il livello più alto con p95 < 100 ms e nessun 5xx, timeout né 429 (qui un 429 vuol dire «core saturo», vedi sotto).

| data | commit | macchina | cpu | guidatori | durata | p50 ms | p95 ms | max ms | errori |
|---|---|---|---|---|---|---|---|---|---|
| 2026-12-17 | cf9e6d8 | locale, non Actions: sandbox Linux 6.18, Xeon 2,1 GHz (2 CPU), Python 3.13 | 1 | 25 | 30 s | 1,56 | 2,38 | 7,21 | 0 |
| 2026-12-17 | cf9e6d8 | locale, non Actions: sandbox Linux 6.18, Xeon 2,1 GHz (2 CPU), Python 3.13 | 1 | 50 | 30 s | 1,37 | 2,37 | 5,35 | 0 |
| 2026-12-17 | cf9e6d8 | locale, non Actions: sandbox Linux 6.18, Xeon 2,1 GHz (2 CPU), Python 3.13 | 1 | 100 | 30 s | 1,18 | 2,25 | 5,68 | 0 |
| 2026-12-17 | cf9e6d8 | locale, non Actions: sandbox Linux 6.18, Xeon 2,1 GHz (2 CPU), Python 3.13 | 1 | 200 | 30 s | 1,21 | 2,86 | 9,98 | 0 |
| 2026-12-17 | cf9e6d8 | locale, non Actions: sandbox Linux 6.18, Xeon 2,1 GHz (2 CPU), Python 3.13 | 1 | 400 | 10 s | 1,43 | 4,62 | 14,92 | 0 |
| 2026-12-17 | cf9e6d8 | locale, non Actions: sandbox Linux 6.18, Xeon 2,1 GHz (2 CPU), Python 3.13 | 1 | 800 | 10 s | 2,92 | 12,29 | 1045,20 | 104 × 429, 10 timeout |

Locale: fino a 400 guidatori p95 sotto 5 ms e nessun errore; il livello sano più alto è 400 (`guida_max_suggerito=400`).

Come leggere i numeri:

- **I 429 a 800 guidatori non sono un errore del programma.** Lo strumento alza il tetto `GUIDA_MAX` sopra il numero di
  guidatori simulati (così il tetto non falsa la misura) e invia a 1,00–1,15 s: i 429 sono quindi il limite di frequenza per
  pseudonimo (0,8 s), che scatta quando il core è saturo: una risposta in ritardo (fino al timeout di 2 s, `TIMEOUT_S` in `tools/carico_guida.py`) fa arrivare la
  richiesta successiva troppo vicina alla precedente, e il server la rifiuta apposta con 429 invece di lavorarla. Il numero
  esatto (37 nella misura precedente, 104 in questa) cambia da una misura all'altra; sono il segnale che 800 è oltre il
  livello sano (400), non un malfunzionamento. In produzione il tetto di guidatori attivi è `DRIVENOW_GUIDA_MAX` (50,
  provvisorio): oltre quel numero il server risponde 429 per scelta.
- **Generatore e server girano nello stesso processo**, sullo stesso core (`--una-cpu`): il generatore di carico ruba tempo al
  server, quindi i tempi sono prudenti per eccesso. Su un server vero, con il carico su un'altra macchina, andrebbero meglio;
  ma i timeout a 800 (10 su 7469) vengono in parte dal generatore stesso.
- La colonna «commit» è il commit su cui sono state eseguite le misure (stampato dallo strumento): `cf9e6d8`, con l'abbinamento
  attuale. Cambia il codice di `guida.py` o `matching.py`: va rifatta la misura.

## Valore di `DRIVENOW_GUIDA_MAX`

Regola scelta (Lorenzo): **metà del livello massimo sano** (p95 < 100 ms, zero 5xx, zero timeout e zero 429), misurato su un runner di GitHub Actions
fissato a un core (workflow `carico-guida.yml`, lanciato a mano). **Non c'è ancora nessuna misura su Actions**: le righe qui
sopra sono locali, non Actions, e non servono a scegliere il tetto. Finché il workflow non ha girato, `deploy/compose.yml`
tiene il valore provvisorio 50. Il valore finale è la metà del `guida_max_suggerito` del primo run (se tutti i livelli
risultano sani, il numero è solo un minimo: allargare i livelli con `--guidatori`).

## `CELLE_MAX_MB`

Per la voce 76 (celle), è il tetto **su disco** delle mappe delle celle (`DRIVENOW_CELLE_MAX_MB`, 500 nel compose); in memoria al più `DRIVENOW_CELLE_MEMORIA` celle (6). Nessuna misura di memoria e tempi di costruzione ancora fatta.
