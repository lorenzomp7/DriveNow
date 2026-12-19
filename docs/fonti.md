# Fonti di traffico per zona (voce 81)

Con `DRIVENOW_CELLE=1` il server legge da solo le fonti di traffico **gratuite e senza chiave** che coprono le celle in uso
([celle.md](celle.md)). Codice: `drivenow/sources/__init__.py` (registro), `drivenow/fonti.py` (`LettoreFonti`, thread `fonti`).
Solo libreria standard, 0 €. Senza `DRIVENOW_CELLE` non parte nulla.

## Registro

`REGISTRO` elenca le fonti; `fonti_per_riquadro(riquadro)` dà le automatiche il cui riquadro interseca quello dato, nell'ordine del registro.

| nome | modulo | zona (S, O, N, E) | licenza | ritmo | automatica |
|---|---|---|---|---|---|
| `torino` | `torino` | 44,85 7,35 45,30 8,00 | licenza da verificare | 300 s | sì |
| `digitraffic` | `digitraffic` | 59,45 19,00 70,10 31,60 | CC BY 4.0 | 300 s | sì |
| `autobahn` | `autobahn` | 47,27 5,87 55,06 15,04 | licenza da verificare | 600 s | sì |
| `hamburg-polizei` | `hamburg_police` | 53,39 9,73 53,74 10,33 | Datenlizenz Deutschland – Namensnennung – 2.0 | 300 s | sì |
| `hamburg-baustellen` | `hamburg_roadworks` | idem | Datenlizenz Deutschland – Namensnennung – 2.0 | 3600 s | sì |
| `hamburg-verkehrslage` | `hamburg_traffic` | idem | Datenlizenz Deutschland – Namensnennung – 2.0, licenza da confermare | 300 s | sì |
| `ndw` | `datex2` | 50,75 3,35 53,56 7,23 | licenza da verificare | 300 s | sì |
| `here` | `here` | mondo | commerciale, serve una chiave | 300 s | **no** |

TomTom e Waze (chiave o accordo con il partner) e Mobilithek (certificato) non sono nel registro: non sono fonti gratuite senza chiave. Non è nel registro nemmeno AVME (`hamburg_avme`, conteggi delle telecamere ai semafori di Amburgo, DL-DE BY 2.0, Behörde für Verkehr und Mobilitätswende): è una fonte facoltativa usata dagli esperimenti di Amburgo (`--demand avme`), il server non la legge; vedi il README. HERE è
nel registro solo per dire che è escluso (`automatica=False`: `fonti_per_riquadro` non lo dà mai). Copertura attesa: Torino `[torino]`, Brescia `[]`,
Amburgo `[autobahn, hamburg-polizei, hamburg-baustellen, hamburg-verkehrslage]`, Monaco `[autobahn]`, Helsinki `[digitraffic]`,
Amsterdam `[ndw]`. I riquadri sono rettangoli: una cella di confine può scegliere una fonte del paese vicino (gli eventi fuori cella sono scartati).

**Licenze.** Le pagine dei fornitori (5T, Autobahn, NDW, Verkehrslage di Amburgo) **non erano raggiungibili** quando è stato scritto il registro:
sono marcate «licenza da verificare» e la fonte resta, con l'attribuzione. Se una licenza risultasse incompatibile con l'uso, la fonte passa a
`automatica=False` con un commit a parte. Le attribuzioni sono nella pagina Guida (scheda «Dati»), anche per OpenStreetMap (ODbL).

## Come legge `LettoreFonti`

Un thread (`fonti`, ogni 5 s) chiama `giro()`: per ogni cella pronta e per ogni fonte che la copre, se è passato il `ritmo` (scadenza per coppia
fonte-cella) e la fonte non è in pausa, la legge:

- `torino`: tutti i punti di misura (5T) → quelli dentro la cella → le strade a 20 m o meno con lo stesso nome (minuscole, senza `(TO)`);
  se le candidate hanno rotte che differiscono di più di 90° (due versi) il punto si scarta: il verso non è noto. Velocità 0 = nessuna misura, scartata.
- `digitraffic`: due richieste (`ROAD_WORK`, `TRAFFIC_ANNOUNCEMENT`, `inactiveHours=0`, `includeAreaGeometry=false`).
- `autobahn`: solo le autostrade della cella (`ref` OSM delle `highway=motorway`); senza, nessuna richiesta.
- `hamburg-polizei`, `hamburg-baustellen`: l'URL con il riquadro dei dati della cella.
- `hamburg-verkehrslage`: l'URL con il riquadro; la classe di stato diventa una velocità sulle strade lungo il tratto.
- `ndw`: i file delle chiusure e dei limiti temporanei (stessi di `tools/public_data_check.py`), decompressi con tetto di 32 MiB in chiaro.

Le fonti nazionali (Torino, Digitraffic, NDW, ogni URL di Autobahn) si scaricano **una volta per URL** ogni `ritmo`, anche per più celle. Gli eventi si
filtrano al riquadro dei dati della cella, si abbinano alle strade (`road_events.match_all`) e sostituiscono quelli della stessa fonte nel `FleetDB`
della cella (`flotta`), sotto il lock della cella.

**Agganci all'Advisor** (`cells.mondo_da_dati`, come `sumo_world`): `limit_fn`, `blocked_fn`, `signal_fault_fn`, `segment_speed_fn` leggono la `flotta` con il lock. Nessuna
logica di consiglio nuova. Senza fonti la `flotta` è vuota e il consiglio viene dai soli tempi dei semafori. `/api/guida` legge solo la memoria: una fonte
lenta tiene occupato solo il thread `fonti` (al più `timeout` = 10 s per richiesta).

| caso | effetto |
|---|---|
| 429, 503, 504 | la fonte è lasciata stare per il tempo indicato (`Retry-After`, 60 s se manca) |
| timeout, rete, formato | la fonte è lasciata stare per `max(ritmo, 60)` s e si salta il resto di quella fonte nel giro; le altre proseguono |
| nessuna lettura riuscita per una cella da più di 3 ritmi | eventi e velocità di quella fonte tolti: un dato vecchio non è un dato |

Log: solo il nome della fonte e numeri (`fonti: <nome> non risponde`, `occupata, attesa N s`), mai riquadri, URL con riquadro o codici cella.

## Limiti

- Licenze di 5T, Autobahn, NDW e Verkehrslage da verificare (sopra).
- Torino: punti ambigui scartati; misure senza ora (`end_time`) scartate; nessun verso della misura.
- NDW: file nazionali (tetto 32 MiB in chiaro); Autobahn: tre richieste per autostrada della cella.
- Le fonti non toccano la rete base di Amburgo (la voce parla di celle): il corridoio Willy-Brandt non ha questi eventi.
- Nessuna misura del costo in CPU/memoria sulla VM; il p95 di `/api/guida` con le fonti accese non è misurato.
- Render: celle e fonti spente.
