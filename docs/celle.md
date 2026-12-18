# Celle di circa 2 × 2 km (voce 76)

Fuori dalla rete di Amburgo il server non conosce le strade. Con `DRIVENOW_CELLE=1` costruisce, da OpenStreetMap, una rete
stradale per **celle** di circa 2 × 2 km intorno a chi guida, la salva su disco e la tiene in memoria. Codice: `drivenow/cells.py`,
`drivenow/sources/osm.py` (domanda a Overpass), `drivenow/guida.py` (uso). Solo libreria standard.

## Codice della cella

Le coordinate si arrotondano a microgradi interi, così i bordi sono esatti. Righe alte 0,018° (circa 2,0 km) dal polo sud; ogni riga ha
colonne larghe `0,018° / cos(latitudine del centro della riga)`, contate da −180°:

```
j = (lat_µ° + 90 000 000) // 18 000          i = (lon_µ° + 180 000 000) // passo_j          codice = "j_i"
```

Il bordo sud e quello ovest sono della cella, nord ed est della vicina. Esempi: Amburgo (53,5503; 9,9930) `7975_6269`, Torino
(45,0703; 7,6869) `7503_7364`, Brescia (45,5416; 10,2118) `7530_7400`. `riquadro(codice)` dà (sud, ovest, nord, est);
`riquadro_dati(codice)` lo allarga di 300 m per lato, perché le strade al bordo restino intere. È anche la cella dei semafori
dell'archivio ([archivio.md](archivio.md)): `signal_store.codice_cella` è questa funzione.

## Come si costruisce una cella

Una sola richiesta a Overpass pubblico (`POST`, `User-Agent: DriveNow/1 (+https://github.com/lorenzomp7/DriveNow)`, timeout 90 s,
risposta al più 32 MiB) per le strade per auto del riquadro dei dati (gli stessi tipi di `tools/hamburg_build.py`). `cells.costruisci` è
una funzione pura, in Python, senza SUMO:

- una risposta senza `elements`, o con `remark` «runtime error», è un **errore** (la cella non si salva); `elements` vuota senza `remark`
  è una cella senza strade (si salva vuota);
- senso unico: `oneway=yes|true|1`, rotonde, autostrade; `-1`/`reverse` al contrario; `reversible` scartata;
- semafori: `highway=traffic_signals` o `crossing=traffic_signals`; con `traffic_signals:direction` valgono solo per il verso indicato
  e spezzano solo la strada di quel verso (il nodo non esiste nella strada contraria); un nodo con un semaforo è `signal` anche se vale per un verso solo
  (prudente);
- le strade sono i tratti fra due punti di taglio (primi e ultimi nodi, incroci, semafori); id `w<via>:<da>:<a>` (id OSM);
- velocità da `maxspeed` (`maxspeed:forward|backward` per verso), altrimenti predefinite prudenti: autostrada 90, trunk 70,
  primary/secondary/tertiary 50, `_link` 40, residential/unclassified 30 km/h;
- nodi: `signal`, `border` (nessuna strada in entrata o in uscita, vicolo cieco), `roundabout`, `priority` (le strade di rango migliore
  sono «maggiori»); il rango è la posizione del tipo in `osm.STRADE`;
- nessuna inversione a U (`network._link_turns`, più un controllo sulla direzione per le strade tagliate in modo diverso nei due versi);
- `autostrade`: i `ref` delle `highway=motorway` (`"A 7"` → `A7`), per la voce 81. Entrano solo `A` + 1-3 cifre (`^A[0-9]{1,3}$`, dopo aver tolto gli spazi e messo le maiuscole) e al massimo `AUTOSTRADE_MAX` = 8 per cella (3 richieste Autobahn ciascuna); il filtro vale anche quando si legge un file.
- Il riquadro dei dati è tagliato a ±90° di latitudine e ±180° di longitudine (non diviso in due): ai poli e sull'antimeridiano manca il margine sull'altro lato.

Proiezione: UTM della zona del centro della cella, con lo stesso `geo` di una rete SUMO, quindi `Abbinatore` e `Proiezione` funzionano senza modifiche.

## File `/data/celle/<codice>.json.gz`

gzip (livello 6) di un JSON compatto: `versione` (1), `cella`, `riquadro_dati`, `giorno` (giorno UTC dal 1970 della costruzione: mai l'ora),
`fonte` («© OpenStreetMap contributors, ODbL 1.0»), `geo`, `nodi`, `strade`, `autostrade`. Scritto in `<codice>.json.gz.tmp` e poi
`os.replace`; un file che non si apre, ha un'altra versione o un'altra cella è cancellato e la cella si ricostruisce. Dimensione: da misurare su celle
vere (stima 50-200 KB per una cella di città).

## Coda, un lavoratore, limiti

`/api/guida` non aspetta mai: `Celle.mondo_per(lat, lon)` guarda la memoria e, se la cella manca, la mette in coda (al più 16 per coda;
oltre si perde la richiesta più vecchia) e risponde «mappa in preparazione». Un solo thread (`celle`) legge i file (prima) e costruisce:
al più una richiesta a Overpass alla volta, 10 s fra due, **30 l'ora**.

| caso | effetto |
|---|---|
| 429, 503, 504 | nessuna richiesta prima di `Retry-After` (secondi o data HTTP; 60 s se manca o non è valido; fra 1 e 3600 s); la cella torna in testa |
| timeout, rete, JSON non valido, «runtime error», risposta oltre 32 MiB | pausa 60 s raddoppiata a ogni errore di fila (al più 1 ora); al 3° errore della stessa cella non si riprova per un'ora |
| scrittura su disco non riuscita | la cella resta solo in memoria |
| file corrotto | cancellato, la cella torna da costruire |

In memoria al più `DRIVENOW_CELLE_MEMORIA` celle (6, le meno usate escono; il file resta). Su disco al più `DRIVENOW_CELLE_MAX_MB` MiB
(solo i file `celle/*.json.gz`): oltre, esce il file meno usato (giorno d'uso scritto come data del file, poi l'ordine d'uso nel processo); un
solo file più grande del tetto resta.

Vicino al bordo: se la cella del punto non è pronta ma il punto è a meno di 100 m oltre il bordo di una vicina pronta (ad almeno 200 m dal
bordo dei suoi dati), si usa la vicina.

| variabile | predefinito |
|---|---|
| `DRIVENOW_CELLE` | spento (solo `1` accende celle e fonti) |
| `DRIVENOW_CELLE_MAX_MB` | 500 |
| `DRIVENOW_CELLE_MEMORIA` | 6 |

Con `DRIVENOW_DATA_DIR` le celle stanno in `<DRIVENOW_DATA_DIR>/celle`; senza, solo in memoria. Ordine dei lock: `Guida.lock` → `Celle._lock`;
rete e disco mai sotto un lock.

## Precedenza e Render

Si prova prima la rete base (Willy-Brandt sulla VM, l'unica con tempi nell'archivio); le celle servono solo se questa non trova strade (o
non ha coordinate, come `demo_city`). Render Free resta senza celle (`render.yaml` non imposta `DRIVENOW_CELLE`): senza archivio ogni semaforo è «non conosciuto» e costruire
con 0,1 CPU fermerebbe la demo; fuori da Amburgo risponde «nessun consiglio» come prima. In locale, senza la variabile, nessuna richiesta a Overpass.

## Privacy

Sul volume restano le mappe delle zone usate e il giorno dell'ultimo uso (data del file arrotondata al giorno): nessuna ora, pseudonimo o percorso.
I log hanno solo testi fissi e numeri: mai coordinate, **codici cella** (una posizione a 2 km), URL o risposte. Vedi `web/privacy.html`.

## Rischi e limiti

- **Nelle celle tutti i semafori sono «non conosciuti»** finché nessuno scrive nell'archivio con le strade delle celle (Amburgo scrive con le
  strade SUMO; i viaggi usano la sola rete base): il consiglio dice «Semaforo non conosciuto», mai un verde. I passaggi delle celle
  vanno comunque al `ProbeLearner`.
- **Id delle strade instabili**: `w<via>:<da>:<a>` cambia se OSM divide o rifà una via; le righe d'archivio con l'id vecchio restano orfane.
- **Semafori**: la direzione dipende dai tag OSM; semafori pedonali a chiamata contano come semafori (prudente). Niente `stop`/`give_way`:
  le precedenze vengono dal rango delle strade.
- **Velocità predefinite basse** dove manca `maxspeed`: consigli prudenti, a volte più lenti del lecito.
- **Overpass pubblico**: può rifiutare o bloccare l'IP della VM; con Overpass fermo le celle nuove restano «in preparazione».
- **Memoria e CPU, da misurare**: la risposta di una cella fitta (fino a 32 MiB di JSON) può occupare 100-200 MB durante la costruzione; con SUMO
  (160 MB) e `mem_limit: 512m` il margine è stretto. La costruzione è Python puro sullo stesso core di `/api/guida` (`time.sleep(0)` ogni 200 vie); il p95
  durante una costruzione non è misurato.
- **Abuso**: chiunque può chiedere consigli in punti a caso e far costruire celle: limitato da coda, 30 richieste l'ora e tetto di spazio, ma può spingere
  fuori le celle utili.
- **Bordi**: passando da una cella all'altra possono comparire alcuni secondi di «mappa in preparazione».
- **Virgola mobile**: `cos` è `math.cos`; macchine diverse potrebbero arrotondare il passo di colonna di 1 µ° in casi limite: il codice è stabile sulla
  stessa macchina, l'unica che usa i file.
- **Tornanti** (limite dichiarato): il filtro 't' sulla direzione della corda non è applicato; nei tornanti può togliere collegamenti veri, con sola perdita di continuità.
- **Memoria** (limite dichiarato): il margine con `mem_limit: 512m` è da misurare sulla VM, non è stato misurato qui.
- I viaggi (voce 85) restano sulla sola rete base.
