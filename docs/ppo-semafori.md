# Semafori comandati dal PPO e finestre «impegnate»

DriveNow è nato da Traffc_light_control, che a sua volta viene da
[Multi-Agent-Distributed-PPO-Traffc-light-control](https://github.com/MagMueller/Multi-Agent-Distributed-PPO-Traffc-light-control)
di MagMueller: stesse reti a griglia di `data/sumo/` (i file 2×2 sono identici byte per byte),
stesso SUMO. Lì un agente PPO per incrocio decide ogni secondo se cambiare fase; le fasi
verdi del file di rete durano 100000 s proprio perché le termina l'agente. Il futuro di
quei semafori non è noto, e finora DriveNow, per dare consigli, li sostituiva con il ciclo
fisso del `CycleRuleSet` della stessa repository.

Questa integrazione (Piano DriveNow, foglio «Integrazioni GitHub», DriveNow n. 1; punti 7 e
9 del foglio «Modifiche») fa girare il PPO vero e dà al consiglio solo ciò a cui l'agente è
impegnato.

## Le finestre «impegnate» (`drivenow/committed.py`)

Un agente non può violare le proprie regole: un verde dura almeno `min_green`, l'agente
decide solo ogni `decision_interval` secondi, un cambio passa sempre dal giallo (e
dall'eventuale tutto rosso), e con `max_green` un verde finisce entro quel limite. Dallo
stato presente (fase accesa e da quanto) `committed_windows` ricava:

- finestre **certe**: verde qualunque cosa decida l'agente. Con il verde acceso: fino alla
  prima decisione in cui il cambio è consentito. Con il verde dell'altra direzione: solo se
  il massimo dell'altra fase è così corto che il nostro verde, comunque inizi, è acceso in
  quell'intervallo. Con il giallo dell'altra direzione: dall'inizio sicuro del nostro verde
  per il verde minimo;
- finestre **probabili**: il verde acceso tenuto fino al massimo, oppure il prossimo verde
  all'ora in cui arriva al più tardi. Senza massimo il verde acceso è «aperto» (orizzonte
  intero, mai certo).

Non si legge nessun piano futuro: solo `getPhase` e il tempo trascorso nella fase. Una
decisione dovuta proprio adesso conta come ancora da prendere.

`CommittedSignalSource` applica la funzione a una rete SUMO con programmi a due verdi
(verde, giallo, verde, giallo) ed è un `windows_fn` per `Advisor` e `LibSignalAdvisor`:

- `mode="certain"`: solo le finestre certe, segnate certe (il contratto di
  `LibSignalAdvisor` in `docs/libsignal.md`: verdi garantiti, nessuna previsione se non ce
  ne sono);
- `mode="committed"`: le finestre certe quando dicono tutto (le probabili coincidono),
  altrimenti le probabili segnate **non certe**, che `glosa.advise` usa solo per piccoli
  cambi di velocità (al più 10 km/h in meno).

Con `record=True` tiene ogni finestra certa data al consiglio e `check(t)` dice quali
movimenti, in una finestra certa, in SUMO non sono verdi: la misura `false_green_s` del
confronto.

## Addestrare il PPO (`tools/ppo_train.py`)

Il repository è integrato in DriveNow come sottomodulo git, `third_party/ppo-traffic-light`,
fissato al commit `66786e3`. Non dichiara una licenza, quindi DriveNow non ne copia il codice:
il sottomodulo è un collegamento al repository originale. Lo script ne usa le classi
(`IntersectionsEnv`, `NN_Model`, `PPOWorker`) in un solo processo, senza interfaccia grafica.
I pesi addestrati (4,5 kB) sono in `data/ppo/ppo_2x2.pt`, con `ppo_2x2.json` accanto
(parametri, rollout, tempo, commit del repository).

```bash
python tools/devtools.py setup ppo        # sottomodulo + ambiente con requirements-ppo.txt
python tools/ppo_train.py --rollouts 200  # riaddestra e sovrascrive data/ppo/ppo_2x2.pt
```

Il repository è del 2023: lo script supplisce a due cose cambiate da allora (TraCI tiene le
connessioni in `traci.connection`, NumPy non ha più `np.float`/`np.int`) senza modificarne
i file. Iperparametri del repository (`constants/constants.json`), rete 2×2, 200 rollout da
2048 passi invece di 300 (21 minuti su 2 CPU).

## Il confronto (`tools/ppo_bench.py`)

```bash
python tools/devtools.py run ppo -- --seeds 1 2 3 --out docs/benchmarks/ppo-2x2
```

Senza argomenti usa il sottomodulo e i pesi di `data/ppo/`; `--agent random` prova le finestre
con un agente casuale e richiede solo SUMO.

Stessi veicoli in tutti i casi (punto 9): per ogni seme il file degli arrivi è scritto una
volta e dato a ogni caso (l'hash è in `docs/benchmarks/ppo-2x2.json`); la quota DriveNow è
0 % o 100 %, quindi anche le auto equipaggiate sono le stesse. L'agente vede lo stato del
repository letto da SUMO (auto in coda sui rilevatori di 150 m a fine di ogni arco, fase,
secondi nella fase, tempo normalizzato a 1250 s) e campiona l'azione dalla sua
distribuzione con un generatore con seme.

Casi: ciclo fisso senza consiglio e con il piano noto; PPO **come addestrato** (decide ogni
secondo, nessun verde minimo o massimo, come nel repository) e PPO **con verde 5-60 s**
(stesso agente; le richieste di cambio prima di 5 s di verde sono rifiutate, a 60 s il
cambio è imposto, come fanno SUMO-RL e GreenWave); per ciascuno nessun consiglio, solo
finestre certe, certe + probabili.

Rete 2×2, 216 veicoli/h per ingresso (la probabilità 0,06 al secondo del repository) per
1000 s, simulazione fino a 1250 s, riscaldamento 200 s (contano i viaggi conclusi dopo),
passo 0,2 s, semi 1, 2, 3, pesi sha256 `6a234a23e975…`. Queste misure sono precedenti alla
regola sul semaforo senza dati (`Advisor.unknown_lights = "block"`, README, punto 8 di «Come
funziona il calcolo»): allora un semaforo senza finestre veniva saltato e si usava quello dopo,
oggi blocca il consiglio per i semafori oltre. La regola cambia soprattutto i casi «solo
certe», dove un semaforo senza finestre certe è senza dati; per rifare queste tabelle uguali
`--unknown-lights ignore`, altrimenti vanno rimisurate tutte con il default:

| Semafori | Regole | Consiglio | Viaggi | Tempo (s) | Fermate | Energia freni (kJ) | Δ tempo | Δ fermate | Δ energia | Verde promesso falso (s) |
|---|---|---|---|---|---|---|---|---|---|---|
| ciclo fisso | – | nessuno | 418 | 93,6 ± 1,0 | 1,37 ± 0,03 | 149,1 ± 3,0 |  |  |  | 0 |
| ciclo fisso | – | piano noto | 419 | 95,6 ± 1,5 | 0,13 ± 0,03 | 17,0 ± 2,0 | +2,2 % | −90,5 % | −88,6 % | 0 |
| PPO | come addestrato | nessuno | 420 | 106,3 ± 3,4 | 2,22 ± 0,08 | 181,9 ± 1,0 |  |  |  | 0 |
| PPO | come addestrato | solo certe | 422 | 106,6 ± 1,9 | 2,19 ± 0,08 | 127,7 ± 2,9 | +0,3 % | −1,2 % | −29,8 % | 0 |
| PPO | come addestrato | certe + probabili | 420 | 105,0 ± 1,1 | 2,13 ± 0,07 | 135,7 ± 3,2 | −1,2 % | −3,9 % | −25,4 % | 0 |
| PPO | verde 5-60 s | nessuno | 417 | 85,6 ± 2,4 | 1,32 ± 0,08 | 156,7 ± 7,5 |  |  |  | 0 |
| PPO | verde 5-60 s | solo certe | 419 | 93,6 ± 1,1 | 1,61 ± 0,03 | 108,5 ± 2,5 | +9,4 % | +22,3 % | −30,7 % | 0 |
| PPO | verde 5-60 s | certe + probabili | 418 | 86,5 ± 2,3 | 1,34 ± 0,08 | 138,2 ± 5,9 | +1,1 % | +1,8 % | −11,8 % | 0 |

Media ± deviazione standard tra i semi (viaggi: media); Δ rispetto agli stessi semafori
senza consiglio. Dati per corsa in `docs/benchmarks/ppo-2x2.csv`.

Questa tabella è misurata con il **conteggio precedente** (solo viaggi conclusi entro
1250 s, tempo dall'ingresso in rete) e `docs/benchmarks/ppo-2x2.*` non è stato rigenerato.
Dal Piano N°6 `ppo_bench` conta ogni auto: dopo `--duration` non genera più auto, si ferma
appena la rete è vuota (al più a `--until`), il tempo parte dalla partenza programmata e le
auto non finite sono contate a parte; le nuove colonne sono «Auto finite / totali» e
«Attesa all'ingresso» (vedi [Come si conta](../README.it.md#come-si-conta-ogni-auto-conta)).
Con il ciclo fisso c'è anche il caso `fixed::sumo-glosa`: tutte le auto con il dispositivo
GLOSA di SUMO al posto di DriveNow (`--glosa-range` ecc.), confronto nel README alla
sezione «Confronto con il GLOSA di SUMO» (`docs/benchmarks/glosa-2x2.*`, `glosa-3x3.*`).

Cosa dice:

- **Nessun verde promesso falso.** Nelle corse in cui il consiglio riceve finestre certe
  (8.000-22.000 per corsa; con «certe + probabili» arrivano sempre come probabili, perché il
  massimo verde lascia sempre un dubbio) erano sempre verdi in SUMO. Un test fa anche la prova contraria:
  con finestre calcolate per un verde minimo di 20 s mentre l'agente cambia dopo 5 s, il
  controllo trova verdi promessi falsi.
- **Con un agente si sa poco.** Con il piano noto il consiglio toglie il 90 % delle fermate;
  con il PPO le fermate non calano (−4 % al massimo, dentro la variabilità) perché
  l'agente non si impegna mai su un verde che arriverà. Cala l'energia nei freni (12-31 %):
  le auto arrivano più piano ai rossi già sicuri.
- **Solo le finestre certe costano tempo** quando l'agente ha un verde minimo: un verde
  acceso è certo solo per pochi secondi, dopo i quali il consiglio deve dare per rosso ciò
  che non sa, e le auto rallentano per luci che poi restano verdi (+22 % fermate, +9 % tempo).
  Certe + probabili non costa tempo ed è la scelta da usare con un agente.
- **Il PPO addestrato qui, lasciato libero, cambia troppo spesso**: circa 950 cambi per
  corsa (uno ogni 5 s per incrocio), più lento del ciclo fisso (106 s contro 94 s) e anche
  di un agente casuale che cambia con probabilità 0,1 a ogni decisione (96,5 s, 1,47
  fermate sugli stessi semi). Con il verde 5-60 s lo stesso agente diventa il migliore dei
  controllori (85,6 s contro 93,6 s del ciclo fisso e 93,5 s del casuale con le stesse
  regole). Sono 200 rollout invece di 300 e le auto di DriveNow non sono quelle
  dell'addestramento (accelerazione 1,4 m/s² invece di 0,8, velocità del tratto invece di
  15 m/s): un agente addestrato meglio potrebbe cambiare il quadro, non il risultato sulle
  finestre certe.

Limiti: una sola rete (2×2) e tre semi; quota DriveNow 0 % o 100 %, non intermedia (con
quote intermedie l'equipaggiamento in SUMO viene ancora dal generatore casuale, punto 9);
l'agente reagisce alle auto DriveNow, quindi «PPO con consiglio» confronta anche due
comportamenti diversi dell'agente.

Il benchmark usa `AgentWorld` (lo stato si legge dal programma XML che l'agente comanda),
non `LibSignalAdvisor`. Ricontrollato il 01/12/2026 con le sole righe «verde 5-60 s»
(`--cases ppo:rules:none ppo:rules:certain ppo:rules:committed`, semi 1-3, torch 2.15.0 da
PyPI): numeri identici alla tabella, 0 s di verde promesso falso.

### Con LibSignal (punto 59 e punto 7)

In `LibSignalAdvisor` «certe + probabili» è il default quando si passano le regole
dell'agente (`timing=AgentTiming(...)`); «solo certe» resta come `mode="certain"`. Con
LibSignal lo stato si legge dai colori, perché LibSignal usa un proprio programma
([libsignal.md](libsignal.md)). Prova con `tools/libsignal_smoke.py --committed`, LibSignal
`127af9f`, rete 1×1, 600 passi, agente a regole (verde 5-30 s; cambia quando gli ingressi
in rosso hanno più auto ferme di quelli in verde), una sola corsa per riga:

| Modo | Giallo supposto | Cambi | Stati tra i verdi visti | Semaforo segnalato | Finestre certe | Finestre probabili | Consigli con semaforo | Verde promesso falso |
|---|---|---|---|---|---|---|---|---|
| solo certe | 0 s | 27 | 0 | no | 40 | 0 | 698 | 0 s |
| certe + probabili | 0 s | 27 | 0 | no | 0 | 336 | 365 | — (nessuna finestra certa data: non verificabile in questa corsa) |
| solo certe | 1 s | 28 | 0 | sì | 0 | 0 | 0 | — |
| solo certe | 3 s | 28 | 0 | sì | 0 | 0 | 0 | — |
| certe + probabili | 3 s | 28 | 0 | sì | 0 | 0 | 0 | — |

È una prova di compatibilità, non un benchmark: dice che il ponte funziona con il vero
`World` di LibSignal e che le 40 finestre certe date con le regole giuste non sono mai
state smentite, non quanto il consiglio aiuti. Si controllano solo le finestre certe: le
probabili, per definizione, possono non avverarsi.

**Il giallo deve essere esattamente quello vero, nei due versi.** Un giallo supposto più
corto del vero promette il verde mentre c'è ancora il giallo; uno più lungo (o un giallo
che non c'è) sposta in avanti il verde atteso e può promettere secondi di verde dopo che il
verde vero è già finito. Che LibSignal `127af9f`, dopo l'avvio, cambi verde senza giallo si
legge nel codice (`pseudo_step`: `current_phase_time` non torna più a 0, quindi si chiama
direttamente `_change_phase`); la prova lo conferma: nessuno stato diverso dai verdi del suo
programma (le sue fasi intermedie mostrano `r`, non `y`, e sono contate anch'esse). Per
questo la fonte controlla ogni cambio tra i due verdi: la durata vera della fase intermedia
sta strettamente tra il minimo e il massimo permessi dalle osservazioni prima e dopo il
cambio, e se `yellow + all_red` ne esce (anche di un secondo, senza tolleranze aggiunte) il
semaforo viene segnalato e da quel momento non riceve più finestre, come nelle righe con
giallo supposto 1 e 3 s. Inoltre nessuna finestra certa viene data prima che il semaforo
abbia mostrato un cambio completo coerente con le regole. I test (`tests/test_committed.py`:
`test_a_wrong_yellow_makes_the_light_abstain`,
`test_a_yellow_wrong_by_a_second_is_caught_before_any_certain_window`) provano gialli
sbagliati nei due versi (vero 3 e supposto 0, vero 0 e supposto 3; di un secondo: 3/2, 4/3,
2/3, 3/4; e 3/1), con verde massimo 8 e 30 s: nessun verde certo falso, mai una finestra
certa data. Con il giallo giusto e osservazioni sfasate rispetto ai cambi nessun falso
allarme. Con verde massimo 30 s, in questa corsa, l'attesa del verde non ha dato finestre
certe.

### Punto 7, parti 2 e 3: `AdaptivePlan` e programmi con più di due verdi

Stato: la 23 è fatta (con i limiti sotto). **La 61 e la 7 (punto 3) restano aperte** finché
non c'è la prova `tools/libsignal_smoke.py` su una rete LibSignal con più di due verdi: non si
può eseguire qui (LibSignal e SUMO assenti), quindi è **non verificata**.

- **`AdaptivePlan` nel simulatore interno** (`drivenow/signals.py`, opzione `--control
  maxpressure|longest`). Decide ogni 5 s; giallo 3 s più il tutto rosso del piano fisso di
  partenza (`from_plan` lo copia, così il confronto con il piano fisso è alla pari); verde minimo
  10 s e massimo 60 s **reali**: il cambio è forzato all'ultima decisione per cui il verde non
  supera 60 s (se `elapsed + 5 > 60`), quindi un verde dura da 10 a 60 s (ma mai meno di 10 s).
  Max Pressure somma per ogni movimento (arco in ingresso, arco in uscita) la coda ferma sul
  ingresso diretta a quell'uscita meno la coda ferma sull'uscita; «coda più lunga» guarda solo
  la coda in ingresso del gruppo.
- **Solo finestre certe, per scelta esplicita.** `AdaptivePlan.green_windows` restituisce solo
  le finestre *certe* di `committed_windows(..., between=None)`: dallo stato dell'ultimo
  aggiornamento fino alla prossima decisione. Durante il giallo il verde in arrivo è già
  deciso (non è un dato futuro) e conta dal suo inizio. **Non ci sono finestre probabili**: un
  rosso senza finestra certa dà `[]`, cioè il consiglio di fermarsi. Le code che il controllore
  legge (auto sotto 2 m/s) sono i suoi sensori e non entrano nella previsione. Prova nel
  simulatore (`tests/test_simulation.py`): 600 s al 100 % di auto DriveNow, due semi e due
  controllori, 0 s di verde promesso falso.
- **Effetto sul consiglio** (`docs/benchmarks/demo-controllori.*`): con il controllo adattivo
  l'uso di DriveNow al 100 % peggiora fermate e tempo di viaggio rispetto allo 0 %, vedi il README del
  benchmark per i numeri; la causa probabile è la scelta di cui sopra (solo finestre certe,
  rosso senza finestra = «fermati»).
- **Più di due verdi** (`committed_windows(..., between=...)`, `CommittedSignalSource(order=...)`).
  I gialli si riconoscono dai colori (`y`/`Y`), non dall'indice. Con `order="free"` (default)
  l'agente può scegliere qualunque fase: con più di due verdi un movimento in rosso non ha
  finestre certe. Con `order="fixed"` (ordine del programma, ogni fase mostrata almeno
  `min_green`) si sommano i minimi e i massimi delle fasi intermedie. **Avviso: un agente che
  salta una fase rompe `order="fixed"`** (la somma dei minimi è troppo tardi e una finestra
  certa può essere falsa; esempio in `tests/test_committed.py`): per agenti che saltano fasi
  usare `order="free"`. Con due verdi il risultato è quello di prima.
- **Letture dai colori** (`state_from="colors"`, quello di LibSignal): con più di due verdi la
  fonte dà solo il verde in corso (certo, dopo aver visto le regole all'opera, come con due
  verdi); per i movimenti in rosso o giallo nessuna finestra, qualunque `order`. Con
  `state_from="program"` le luci con più di due verdi funzionano, se ogni verde è seguito da un
  solo giallo.
- **Non verificato**: `tools/libsignal_smoke.py` su una rete LibSignal con più di due verdi (vedi
  sopra); `tools/ppo_bench.py` con il salto al primo giallo letto dal programma non è stato
  eseguito (serve SUMO), è provata solo la funzione pura `yellow_after`.
- Confronto dei tre controllori sulla città demo: `docs/benchmarks/demo-controllori.*`.

## Verifica

```bash
python -m pytest -q tests/test_committed.py tests/test_ppo_bench.py
```

`test_committed.py` prova la funzione pura (verde appena iniziato, oltre il minimo, vicino al
massimo, decisione dovuta adesso, verde dell'altra direzione, agente senza regole);
`test_ppo_bench.py` fa girare SUMO con un agente casuale che rispetta le regole e controlla
che le finestre certe siano sempre verdi, che il controllo veda un verde promesso falso e che
i casi abbiano gli stessi veicoli. Senza SUMO i test SUMO si saltano.

## Prossimi passi del Piano

L'ambiente `AgentWorld` di `tools/ppo_bench.py` (stato del repository, azione «cambia o no»,
regole dell'agente, finestre impegnate) è la base per il Gymnasium del punto 30 e per il
PettingZoo del punto 31: un agente per incrocio è già il modo in cui il PPO è addestrato.
