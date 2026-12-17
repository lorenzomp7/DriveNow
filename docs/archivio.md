# Archivio dei tempi dei semafori (voce 77)

`drivenow/signal_store.py`: un database SQLite (`semafori.db`, modo WAL) che tiene, per ogni semaforo, quanto spesso ogni
secondo del ciclo è stato verde o rosso. Serve a dare ai guidatori (`/api/guida`) i tempi di un semaforo che non li
pubblica, e non sparisce con un riavvio. Solo libreria standard.

## Dove sta e chi lo possiede

- Cartella: `DRIVENOW_DATA_DIR` (sulla VM `/data`, volume `drivenow-data` di `deploy/compose.yml`). Senza la variabile, o
  se la cartella non si apre, il server parte **senza archivio** e ogni semaforo resta «non conosciuto» (è il caso di
  Render Free, che non ha disco).
- Un solo processo proprietario: un file di blocco `semafori.db.lock` (`flock`; `msvcrt` su Windows). Un secondo
  processo sulla stessa cartella parte senza archivio.
- Le richieste di `/api/guida` non leggono il database: leggono una copia in memoria, caricata all'avvio e aggiornata a ogni
  scrittura. Un thread `archivio` scrive le novità ogni 10 s in una sola transazione; all'arresto ordinato (`chiudi()`)
  scrive il resto. Un arresto brusco, o un `SIGTERM` (il processo non lo gestisce), perde al più 10 s di conteggi: il
  database resta integro.

## Che cosa contiene

| tabella | contenuto |
|---|---|
| `semafori` | id del nodo OpenStreetMap, lat, lon, cella (provvisoria, vedi sotto), nome della rete |
| `osservazioni` | per semaforo × accesso × verso × fascia × tipo di giorno × ciclo × secondo del ciclo: `verdi`, `rossi`, `partenze`, `giorno` dell'ultimo aggiornamento |
| `ultima_osservazione` | per ogni chiave senza il secondo: ciclo in uso, ora dell'ultima osservazione, `cicli` contati, fonte (`amburgo` o `auto`) |
| `meta` | `versione_schema`, `ultimo_backup` |

Niente pseudonimi, id di viaggio, posizioni o date complete: solo conteggi e il numero del giorno dell'ultimo
aggiornamento di una riga. **Accesso** = la strada che arriva alla linea; **verso** = la strada d'uscita, solo per Amburgo
(ogni datastream è un movimento), `''` per i dati delle auto.

**Fasce**: 6-9, 9-16, 16-19, 19-22, notte (22-6). **Tipo di giorno**: feriale, sabato, festivo (domenica e festivi).
Ora e giorno sono quelli **locali** dei semafori: `DRIVENOW_TZ` (default `Europe/Berlin`). Se il fuso non si carica
(Windows senza `tzdata`) l'archivio non parte: mai un fuso sbagliato.

**Festivi**: i nazionali italiani con data fissa (1/1, 6/1, 25/4, 1/5, 2/6, 15/8, 1/11, 8/12, 25/12, 26/12) più Pasqua e
Pasquetta calcolate, più quelli di `DRIVENOW_FESTIVI` (date `MM-DD`, ogni anno, o `AAAA-MM-DD`, separate da virgole;
voci sbagliate ignorate). **Limite**: per Amburgo il calendario resta quello italiano, quindi i festivi tedeschi che non
sono anche italiani (per esempio l'Unità tedesca il 3 ottobre) contano come giorni feriali, e quelli italiani che in
Germania non lo sono (per esempio il 2 giugno) come festivi. Si correggono con `DRIVENOW_FESTIVI` solo aggiungendo giorni.

**Secondo del ciclo** = `floor(secondi dalla mezzanotte locale) mod ciclo`: una sola regola per tutte le fonti, così i giorni
si sommano. Se un semaforo non è sincronizzato con la mezzanotte i giorni si sovrappongono sfasati, il profilo si
appiattisce, nessun secondo raggiunge la soglia e l'esito è «non conosciuto» o «bassa», mai un verde falso. Nei due giorni
del cambio dell'ora legale la regola salta di un'ora (effetto trascurato).

**Cella**: `codice_cella(lat, lon)` è **provvisoria** (circa 2 × 2 km a 53° N: `floor(lat/0,018)_floor(lon/0,03)`), perché le
celle della voce 76 non sono ancora fatte; la 76 la sostituirà.

## Come si scrive

- **Amburgo** (`drivenow/hamburg/archivio.py`): solo con `--hamburg` e `DRIVENOW_AMBURGO_LIVE=1` un thread `amburgo-live`
  ascolta il flusso MQTT ufficiale (nessuna chiave, nessun costo; si riconnette con attesa 5 → 300 s). Ogni secondo intero
  di uno stato noto è un campione: verde (codici 3, 6) o rosso (1, 2, 4); 0, 5 e 9 non si scrivono. Il ciclo è l'intervallo
  fra due ripartenze del «secondo del ciclo» (30-150 s). Un flusso fermo da oltre 120 s non scrive nulla per il buco. La
  demo (`HamburgWorld`) non cambia: usa sempre la registrazione del 14/09/2023.
- **Dalle auto** (`/api/guida`): il telefono manda i passaggi `{nodo, accesso, t}`; il server li tiene in coda con
  `{semaforo, accesso, secondo, conteggio}` (secondo sull'orologio del server, vedi `ora_invio` in
  [guida-server.md](guida-server.md)), e il thread `archivio` svuota la coda ogni 10 s: ogni passaggio va **solo** a
  `ProbeLearner`, mai all'archivio. Motivo: i passaggi dal telefono sono solo verdi e `/api/guida` è aperta a tutti, quindi
  scriverli nell'archivio permetterebbe di far risultare «certo» un secondo rosso. L'archivio riceve solo Amburgo e i
  viaggi autenticati (voce 85).
- **Età**: se una riga è più vecchia di `eta_max` giorni, i suoi conteggi ripartono da zero prima di sommare; se l'ultima
  osservazione di una chiave è più vecchia, `cicli` riparte da 0; se il ciclo cambia di 2 s o più le righe del vecchio ciclo
  si cancellano e `cicli` riparte. `cicli` conta i cicli distinti visti, solo quando l'indice del ciclo cresce: un evento
  in ritardo non conta due volte (può sottostimare, mai sovrastimare).

## Come si risponde

`SignalStore.finestre(accesso, verso, t, orizzonte)` (usata dalla Guida come `windows_fn`, via `tempi`): la chiave
(accesso, verso), poi (accesso, ''), per fascia e tipo di giorno di `t`. **«Non conosciuto»** (nessuna finestra, quindi
affidabilità «nessuna») se manca la chiave, se `cicli` < `cicli_min`, se l'ultima osservazione è più vecchia di `eta_max`,
o se nessun secondo ha dati. Un secondo conta solo se la sua chiave ha osservazioni di entrambi i colori (verdi e rossi) e almeno
`campioni_min` campioni (default 3, `DRIVENOW_SEMAFORI_CAMPIONI_MIN`). Per ogni secondo del ciclo `p = verdi / (verdi + rossi)` con righe non più vecchie di `eta_max`;
un secondo senza dati vale 0 (mai verde). Le finestre sono come quelle di `CyclePredictor.classed_windows`: «certa» da
p ≥ 0,95, «probabile» da p ≥ 0,5, mai dentro 0,3-0,7; le parti probabili danno affidabilità «bassa». La fascia e il tipo
di giorno sono quelli di `t` per tutto l'orizzonte (120 s).

Soglie, lette all'avvio (valori non validi → default):

| variabile | default |
|---|---|
| `DRIVENOW_SEMAFORI_CICLI_MIN` | 10 cicli |
| `DRIVENOW_SEMAFORI_ETA_MAX_GIORNI` | 30 giorni |
| `DRIVENOW_SEMAFORI_CAMPIONI_MIN` | 3 osservazioni per secondo |

Con 30 giorni la fascia «festivo» resta spesso «non conosciuta» (pochi festivi al mese): è voluto, meglio nessun consiglio
di uno falso.

## Copia di sicurezza

Una volta al giorno (controllo ogni ora) `backup_se_serve()` scrive `backup/semafori-AAAAMMGG.db` con l'API `.backup` di
SQLite (file temporaneo, poi `os.replace`) e tiene le ultime 7. **Sta sullo stesso volume**: protegge da un database
rovinato, **non** dalla perdita della VM o del volume.

## Rischi rimasti

- La copia di sicurezza è sullo stesso volume: se si perde la VM si perde anche lei.
- `/api/guida` è aperta a tutti: per questo i suoi passaggi **non** entrano nell'archivio dei semafori, ma solo nel
  `ProbeLearner` (la coda resta, la svuota `consuma_coda`). Prima arrivavano come soli `verdi` sulla chiave
  (semaforo, accesso, verso `""`), su cui nessuno scriveva `rossi`: `p` valeva 1,0 e un secondo rosso poteva diventare «certo».
  La 77 punto 3 dice Amburgo → archivio, la 85 dice viaggi → archivio: nessuna delle due dice passaggi della guida → archivio;
  è un cambiamento dichiarato. Difesa in più in `finestre`: un secondo è «certo» solo se la chiave ha osservazioni di entrambi
  i colori e il secondo ha almeno 3 osservazioni (`DRIVENOW_SEMAFORI_CAMPIONI_MIN`); con soli verdi (o soli rossi) la
  previsione è «non conosciuta». I dati autenticati dei viaggi sono in `docs/viaggi.md`.
- Privacy: l'ora al secondo di un passaggio con la sua strada d'arrivo è più precisa del minuto di prima; resta senza
  pseudonimo, in coda al più 10 s e nel database solo come conteggio per secondo del ciclo, senza data.
- Il ritardo di rete (al più 1,5 s) sposta il secondo del ciclo dei passaggi dei telefoni.
- Un semaforo con più movimenti sullo stesso datastream (Amburgo) è scritto sul primo movimento in ordine di chiave.
- Le righe vecchie non si cancellano da sole: restano finché la loro chiave non riceve dati nuovi, ma non contano oltre `eta_max`.
- Nessun confronto con `state_store.py` di QuantTradingSystem (non leggibile da qui): lo schema segue la voce.
- Il formato è `versione_schema = 1`: nessuna migrazione scritta.
