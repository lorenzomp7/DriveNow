# Prestazioni di `/api/guida`

Misure della prova di carico `tools/carico_guida.py` (voce 83): guidatori simulati che mandano la forma B del corpo
(lat, lon, velocità, direzione, precisione, stato del filtro) circa una volta al secondo, con rumore GPS di 5–15 m, sulla rete
Willy-Brandt-Straße. Il server è quello vero (`make_handler`, abbinamento e Kalman compresi), nello stesso processo del
generatore di carico, fissato a un core (`--una-cpu`, come `cpus: 1` del container sulla VM). I tempi sono quelli visti dal
client, connessione compresa, e includono il lavoro del generatore: sono prudenti.

Comando: `python tools/carico_guida.py --guidatori 25,50,100,200 --durata 30 --seme 1 --una-cpu`. Ultima riga: `guida_max_suggerito=N`,
il livello più alto con p95 < 100 ms e nessun 5xx né timeout.

| data | commit | macchina | cpu | guidatori | durata | p50 ms | p95 ms | max ms | errori |
|---|---|---|---|---|---|---|---|---|---|
| 2026-12-17 | c4844a7 | locale, non Actions: sandbox Linux 6.18, Xeon 2,1 GHz (2 CPU), Python 3.13 | 1 | 25 | 30 s | 1,43 | 2,18 | 4,71 | 0 |
| 2026-12-17 | c4844a7 | locale, non Actions: sandbox Linux 6.18, Xeon 2,1 GHz (2 CPU), Python 3.13 | 1 | 50 | 30 s | 1,37 | 2,61 | 5,43 | 0 |
| 2026-12-17 | c4844a7 | locale, non Actions: sandbox Linux 6.18, Xeon 2,1 GHz (2 CPU), Python 3.13 | 1 | 100 | 30 s | 1,21 | 2,45 | 11,07 | 0 |
| 2026-12-17 | c4844a7 | locale, non Actions: sandbox Linux 6.18, Xeon 2,1 GHz (2 CPU), Python 3.13 | 1 | 200 | 30 s | 1,16 | 2,79 | 10,43 | 0 |
| 2026-12-17 | c4844a7 | locale, non Actions: sandbox Linux 6.18, Xeon 2,1 GHz (2 CPU), Python 3.13 | 1 | 400 | 10 s | 1,10 | 3,16 | 19,52 | 0 |
| 2026-12-17 | c4844a7 | locale, non Actions: sandbox Linux 6.18, Xeon 2,1 GHz (2 CPU), Python 3.13 | 1 | 800 | 10 s | 2,10 | 7,75 | 1033,52 | 37 × 429, 5 timeout |

Locale: p95 sotto 10 ms fino a 800 guidatori, ma con 800 compaiono i primi timeout: il livello sano più alto è 400.

## Valore di `DRIVENOW_GUIDA_MAX`

Regola scelta (Lorenzo): **metà del livello massimo sano** (p95 < 100 ms e zero 5xx), misurato su un runner di GitHub Actions
fissato a un core (workflow `carico-guida.yml`, lanciato a mano). **Non c'è ancora nessuna misura su Actions**: le righe qui
sopra sono locali, non Actions, e non servono a scegliere il tetto. Finché il workflow non ha girato, `deploy/compose.yml`
tiene il valore provvisorio 50. Il valore finale è la metà del `guida_max_suggerito` del primo run (se tutti i livelli
risultano sani, il numero è solo un minimo: allargare i livelli con `--guidatori`).

## `CELLE_MAX_MB`

Non impostato: le celle in memoria sono della voce 76, che non è stata fatta (`/api/status` riporta `celle: 0`).
