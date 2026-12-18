# Collegamento sperimentale a LibSignal

`drivenow.libsignal.LibSignalAdvisor` collega DriveNow al mondo **SUMO** di
[DaRL-LibSignal/LibSignal](https://github.com/DaRL-LibSignal/LibSignal),
verificato al commit `127af9f93902778e556de2eedb2b606c4c9447e6`.

LibSignal decide i semafori e avanza la simulazione; DriveNow legge da
`world.eng` (TraCI o interfaccia equivalente libsumo) posizioni, percorsi e
velocità, costruisce le code e calcola i consigli. Non sostituisce il programma
semaforico e non avvia un secondo SUMO. L'applicazione delle velocità è opzionale.
Il modulo non importa LibSignal né librerie AI: il server demo rimane indipendente.

## Uso nel ciclo di LibSignal

Rendere importabile la cartella DriveNow nell'ambiente in cui si esegue
LibSignal (per esempio aggiungendola a `PYTHONPATH`). Dopo la creazione del
proprio `world` SUMO e dei propri agenti:

```python
from drivenow.libsignal import LibSignalAdvisor

world.reset()
bridge = LibSignalAdvisor(world, penetration=0.5, seed=1)
try:
    for actions in sequenza_azioni_del_proprio_controllore:
        world.step(actions)
        consigli = bridge.step(apply=True)
finally:
    bridge.release()  # prima di chiudere la connessione SUMO
```

`sequenza_azioni_del_proprio_controllore` rappresenta le azioni già prodotte
dal proprio esperimento LibSignal; non è una funzione aggiunta da DriveNow.
`bridge.step()` senza `apply=True` legge e restituisce i consigli senza scrivere
velocità. Chiamarlo una volta dopo ogni passo che fa avanzare il tempo; dopo
`world.reset()` creare un nuovo adapter. La quota equipaggiata è stabile per
ID veicolo e seme. Il controllo rilascia le auto vicino o dentro gli incroci,
quando manca il consiglio e alla chiusura dell'esperimento. Mantiene i controlli
SUMO predefiniti; non cambia speedMode o laneChangeMode.

## Finestre di verde: contratto esplicito

La rete XML può contenere un piano fisso che LibSignal sostituisce. Per questo
l'adapter **ignora sempre quel piano come previsione**. Senza una fonte esplicita
di finestre future non emette consigli basati su un verde garantito. Continua
comunque a leggere i veicoli e calcolare ciò che il motore può ricavare senza
prevedere le luci. Questo comportamento non dimostra un beneficio GLOSA.

Per un controllore che rende disponibile un programma impegnativo e noto:

```python
bridge = LibSignalAdvisor(world, windows_fn=finestre_impegnate,
                          penetration=0.5, seed=1)
```

Il callback `finestre_impegnate(edge_id, next_edge_id, t)` restituisce
`([(inizio, fine), ...], nome_gruppo)` oppure `None` se non conosce quel movimento.
Gli intervalli sono in secondi **relativi a `t`**, solo per verdi garantiti,
escludendo il giallo. Una lista vuota indica nessun verde noto nell'orizzonte;
`None` indica assenza di previsione: il semaforo diventa «senza dati» e, con
l'impostazione predefinita `Advisor.unknown_lights = "block"`, nessun semaforo oltre
quello viene usato per il consiglio. I margini del motore DriveNow restano attivi.
La tupla può continuare con altri elementi, nell'ordine comune a tutte le sorgenti
(commento di `WindowsFn` in `drivenow/advisor.py`): `certo`, qualità, finestre sicure e
`previsione`. Le finestre imparate da `learn_signals=True` sono segnate come previsione
(sesto elemento vero) e ricevono `Advisor.forecast_margin` quando è impostato.
Il chiamante deve mantenere la previsione coerente con le successive azioni
semaforiche: il solo colore attuale o l'XML non bastano per un agente adattivo.
Questa integrazione non aggiunge un previsore di azioni RL.

La tupla può avere un terzo elemento, `certo` (vero se assente): una finestra con
`certo=False` è solo probabile e il motore la usa soltanto per piccoli cambi di velocità
(al massimo 10 km/h in meno, `glosa.advise`), mai per un consiglio di fermarsi.

### Agente con regole note: `timing` (punto 59)

Per un agente che rispetta regole note (verde minimo e massimo, intervallo di decisione,
giallo) basta passarle all'adapter:

```python
from drivenow.committed import AgentTiming

bridge = LibSignalAdvisor(world, timing=AgentTiming(min_green=5, max_green=30, yellow=0,
                                                    decision_interval=world.interval),
                          penetration=0.5, seed=1)
```

- **Default `mode="committed"`**: finestre certe segnate certe quando dicono tutto; altrimenti
  le finestre probabili (l'agente tiene il verde fino al massimo, o cambia appena può),
  segnate non certe. Con le sole finestre certe il PPO faceva rallentare per luci che
  restavano verdi (+22,3 % fermate, +9,4 % tempo; [ppo-semafori.md](ppo-semafori.md)).
- **`mode="certain"`**: solo le finestre certe, come il contratto sopra.
- **Stato letto dai colori**, mai dall'indice di fase: LibSignal installa un proprio
  programma (`<id>_rl`, prima i verdi e poi i gialli) e chiama `setPhase` a ogni passo,
  quindi indice e tempo trascorso del programma XML non significano nulla. Un cambio
  visto tra due passi è avvenuto in quell'intervallo: si tengono le finestre certe valide
  per entrambi gli estremi. Finché non ha visto un cambio, la fonte si astiene (`None`).
- **Il giallo deve essere esattamente quello vero, nei due versi**: più corto promette il
  verde durante il giallo, più lungo (o un giallo che non c'è) può promettere verde dopo
  la fine del verde vero. Al commit fissato LibSignal, dopo i primi passi, passa da un
  verde all'altro **senza giallo** (si legge in `pseudo_step`: `current_phase_time` non
  torna più a 0), quindi con LibSignal si usa `yellow=0`. Le sue fasi intermedie, quando
  ci sono, mostrano `r` e non `y`.
- **Regole smentite → astensione.** La fonte controlla ogni cambio tra i due verdi. Dalle
  osservazioni prima e dopo il cambio la durata vera della fase intermedia sta strettamente
  tra un minimo e un massimo (con osservazioni ogni secondo, per esempio, tra 2 e 4 s per un
  giallo di 3 s): se `yellow + all_red` non sta in quell'intervallo il semaforo è
  incoerente. Basta quindi anche un secondo di differenza, senza tolleranze aggiunte,
  **purché il cambio sia misurato abbastanza fine**: con osservazioni ogni secondo sì; con
  osservazioni più rade un giallo sbagliato di 1 s può stare nell'intervallo e passare
  inosservato (vedi sotto: allora il cambio non vale come prova). Lo
  stesso vale per un passaggio diretto quando le regole prevedono un giallo e per una fase
  intermedia quando non lo prevedono. Un semaforo incoerente finisce in
  `source.inconsistent` e da lì non riceve più finestre.
- **Prima la prova, poi la certezza.** Nessuna finestra certa finché il semaforo non ha
  mostrato un cambio completo verde → (intermedio) → verde coerente con le regole **e
  misurato abbastanza fine da escludere un errore di 1 s** (`source.verified`): per la fase
  intermedia l'intervallo (minimo, massimo) deve lasciare fuori `yellow + all_red ± 1 s`
  (quindi è largo al più 2 s, ciascun bordo noto entro 1 s); per il passaggio diretto le due
  osservazioni distano al più 1 s. Un cambio coerente ma misurato più largo non verifica e
  non accusa: si resta senza finestre certe finché non arriva un cambio misurato bene.
  Intanto, in modo «committed», solo finestre probabili.
- **Passo di osservazione.** `observe()` va chiamata una volta per passo di simulazione,
  dopo il passo. Con un passo regolare di 1 s (o osservazioni irregolari che talvolta
  stringono i bordi entro 1 s) i semafori vengono verificati; con un passo regolare
  superiore a 1 s (1,5 s, 2 s…) nessun cambio è misurato abbastanza fine e **le finestre
  certe possono non arrivare mai** (in modo «committed» restano quelle probabili).
- **Stato visibile e ripartenza.** `source.inconsistent` e `source.verified` dicono a che
  punto è ogni semaforo (lo smoke li riporta nel JSON: `lights_breaking_the_rules`,
  `lights_verified`). Uno stato incoerente non si azzera da solo: per ripartire (regole
  corrette, `world.reset()`) si crea un nuovo adapter, cioè una nuova fonte. Non osservare
  durante l'avvio di LibSignal (le 500 fasi in cui scopre le fasi con il programma del file,
  che ha i suoi gialli): creare l'adapter dopo `world.reset()`, come nello smoke.
- Colori letti più di `max_age` (0,5 s) prima della richiesta non danno finestre.
- `timing`, `windows_fn` e `learn_signals` si escludono a vicenda; `mode` senza `timing` è
  un errore. Serve il file della rete (`world.net` o `net_path=`) per conoscere i movimenti.
  Dai colori (`state_from="colors"`) funziona con programmi a due verdi come le griglie di
  `data/sumo/`; con più di due verdi dà solo il verde in corso (certo), nessuna finestra per i rossi. Con
  `state_from="program"` e `order="free"|"fixed"` anche più di due verdi (punto 61, vedi
  `docs/ppo-semafori.md`); su una rete LibSignal con più verdi non è stato provato.

Lo stesso `drivenow.committed.CommittedSignalSource(world.eng, rete, AgentTiming(...),
mode="certain")` si può passare come `windows_fn`. In generale, se la
fonte delle finestre (`windows_fn`, `timing` o `learn_signals`) ha un metodo `observe(t)`,
l'adapter lo chiama a ogni `step()`, prima dei consigli: una fonte che deve osservare i
colori non va aggiornata a mano. Il default è `state_from="colors"`: l'indice di fase non si legge mai. Con
`state_from="program"` (da chiedere in modo esplicito, come fa `tools/ppo_bench.py`) la fonte
legge invece fase e tempo trascorso del programma XML, giusto solo quando l'agente comanda
proprio quel programma.

## Verifica ripetibile con LibSignal reale

Da DriveNow, con Python 3.12, creare un ambiente separato:

```bash
python -m venv .venv-libsignal
.venv-libsignal/bin/python -m pip install -r requirements-libsignal.txt
git clone https://github.com/DaRL-LibSignal/LibSignal.git ../LibSignal
git -C ../LibSignal checkout 127af9f93902778e556de2eedb2b606c4c9447e6
.venv-libsignal/bin/python tools/libsignal_smoke.py --libsignal-root ../LibSignal
```

Su Windows usare `.venv-libsignal\Scripts\python.exe`.
Lo script carica il modulo SUMO reale dal checkout indicato, senza importare
il pacchetto `world` che richiederebbe anche CityFlow. Non modifica upstream.
Crea in una cartella temporanea un flusso sintetico sulla rete 1×1 di DriveNow,
inizializza `World`, esegue 90 passi con azioni alternate, calcola i consigli e
verifica che l'adapter non cambi lo stato delle luci. L'inizializzazione upstream
esegue inoltre 500 passi per individuare le fasi, prima del reset del controllo.
Non allena agenti e non scarica dati o modelli durante l'esecuzione.

Con `--committed committed` (o `certain`) lo script usa invece un agente a regole
(`RuleAgent`: verde tra `--min-green` e `--max-green`, default 5 e 30 s) e
`LibSignalAdvisor(timing=...)` con `--yellow` (default 0, come LibSignal); conta i secondi
di finestre certe smentite dal colore vero (`false_green_s`, deve restare 0; `null` se
non è stata data nessuna finestra certa, quindi non c'era nulla da verificare), gli stati
diversi dai verdi del programma di LibSignal, i semafori che violano le regole
(`lights_breaking_the_rules`) e quelli verificati da un cambio coerente (`lights_verified`).
Esito del
01/12/2026, 600 passi, giallo 0: con «solo certe» 40 finestre certe e 0 s di verde
promesso falso; con «certe + probabili» nessuna finestra certa data, quindi la metrica non
è verificabile in quella corsa; nessuno stato intermedio visto. Con `--yellow 1` e
`--yellow 3` il semaforo viene segnalato al primo cambio e non riceve finestre. Dettagli in [ppo-semafori.md](ppo-semafori.md).

Il workflow `LibSignal integration` ripete queste verifiche e i test del ponte.
La prova locale ha prodotto 1.865 campioni veicolo; è un controllo di
compatibilità, **non un benchmark di traffico**. CityFlow, addestramento RL e
confronti prestazionali non sono inclusi. Il percorso TraCI è verificato dal
controllo reale; il backend libsumo non è stato eseguito.

Per confrontare algoritmi usare lo stesso scenario, domanda, durata e warm-up,
più semi e quote DriveNow 0%/100%; riportare viaggi finiti, tempo di viaggio,
fermate ed energia nei freni. Non confondere un consiglio restituito con una
riduzione misurata delle fermate. Il modello DriveNow aggrega le auto per
strada e non distingue le corsie; le svolte con code separate richiedono cautela
nell'interpretazione degli esperimenti.

Nessun sorgente o dataset di LibSignal viene redistribuito: restano nel checkout
esterno con le proprie condizioni d'uso e attribuzioni. Il commit fissato e i
punti di collegamento (`World.net`, `World.eng`, `World.interval`, `step/reset`)
vanno ricontrollati prima di aggiornare upstream.

### Previsione attiva dai segnali osservati

È disponibile anche `LibSignalAdvisor(world, learn_signals=True)`: campiona gli
stati effettivi e applica il previsore ciclico DriveNow ai soli dati già
osservati. Non richiede un callback esterno, si astiene durante il riscaldamento
e produce finestre probabilistiche, non impegni del controllore. È mutuamente
esclusivo con `windows_fn`. La prova estesa si avvia con
`python tools/devtools.py run libsignal`; vedere [il flusso operativo](operational.md).
