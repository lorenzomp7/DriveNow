# API dei dati ricavati (voce 86)

`GET /api/dati/semafori` e `GET /api/dati/traffico` (`drivenow/api_dati.py`, solo libreria standard) danno i dati che il
server ha *ricavato*: le finestre di verde dei semafori (voce 77) e la velocità media per strada (voce 85). Mai un punto
grezzo, mai un viaggio.

## 1. Chi può leggerle

Chiunque: sono pubbliche e senza chiave (decisione del 18/12/2026). Le difese sono solo la cache di 60 s, un tetto di
richieste per indirizzo e il limite alla grandezza del riquadro (vedi 7).

## 2. La richiesta

```
GET /api/dati/semafori?bbox=9.99,53.54,10.02,53.56
GET /api/dati/traffico?bbox=9.99,53.54,10.02,53.56
```

`bbox=ovest,sud,est,nord` in gradi decimali WGS84, un solo parametro. Il riquadro è agganciato alla griglia di 0,001°
(può solo allargarsi) e quello agganciato torna nella risposta (`bbox`). Lato massimo 5 km, misurato sul riquadro chiesto:
nord-sud = Δlat × 111,32 km; est-ovest = Δlon × 111,32 × cos(latitudine media).

## 3. Risposta dei semafori

```
{"versione":1,"bbox":[9.99,53.54,10.02,53.56],"calcolato":1772519400,"fuso":"Europe/Berlin","fascia":"6-9",
 "tipo_giorno":"feriale",
 "attribuzione":["Semafori: Freie und Hansestadt Hamburg, LSBG, dl-de/by-2-0","Mappa: © OpenStreetMap, ODbL"],
 "semafori":[{"id":"S1","lat":53.55,"lon":10.01,"accessi":[
   {"accesso":"strada-1","verso":null,"ciclo_s":60,"verde":[[0,30,"certo"]],"cicli_classe":"10-29","fonte":"auto",
    "aggiornato":"2026-03-03","affidabilita":"media"}]}]}
```

Unità: gradi WGS84 a 5 decimali, secondi interi, date `AAAA-MM-GG` nel fuso dei semafori. Liste ordinate per `id`, poi
`accesso`, `verso`. `verde` è una lista di intervalli [inizio, fine) in secondi del ciclo; secondo del ciclo =
`floor(secondi dalla mezzanotte locale) mod ciclo` (convenzione di `signal_store.py`). `"certo"` se la probabilità di verde
è almeno 0,95, `"probabile"` se almeno 0,7. La fascia e il tipo di giorno sono quelli del momento della richiesta (letto
una volta sola per risposta: intestazione e profili hanno la stessa fascia e lo stesso `calcolato`).

**Ritardo fino a 24 h per gli accessi `auto`.** Gli accessi `fonte: "auto"` derivano dai viaggi: escono da una copia per
(fascia, tipo di giorno), come il traffico, e non dal calcolo del momento. Il profilo, `cicli_classe` e `aggiornato` possono
quindi essere in ritardo fino a 24 h (anche più se l'orologio torna indietro); un passaggio singolo non cambia la risposta di
quel giorno. Gli accessi `amburgo` (feed pubblico) restano dal vivo. Un accesso `auto` che ottiene un profilo dopo la copia
compare solo al rinnovo. La copia si rinnova solo se il giorno locale è cambiato **e** sono passate almeno 20 ore
dall'ultima lettura, oppure dopo 24 ore; un orologio che torna indietro non la rinnova. Il riavvio del server azzera tutte le
copie (la prima richiesta dopo il riavvio rilegge i dati).

`cicli_classe` dice quanti cicli sostengono il profilo, mai il numero esatto: `"10-29"` o `"30+"` (da `cicli_min` a
`3 * cicli_min - 1`, poi da `3 * cicli_min` in su; con il valore predefinito 10, quindi 30).

Senza profilo (meno di `cicli_min` cicli, dati più vecchi di 30 giorni, meno di 3 campioni al secondo, un solo colore):
- fonte `auto` (imparato dai viaggi): **l'accesso non compare**. Un semaforo imparato da un solo viaggio sarebbe la
  traccia di una persona (accesso, fascia, giorno). Il semaforo resta con `"accessi":[]` se non ne ha altri.
- fonte `amburgo` (feed pubblico del Comune, non dati di persone): compare con `"ciclo_s":null,"verde":null,
  "cicli_classe":null,"affidabilita":"nessuna"`.

Mai un verde inventato. Un semaforo noto senza accessi nella fascia ha `"accessi":[]`.

## 4. Risposta del traffico

```
{"versione":1,"bbox":[...],"calcolato":1772519400,"fuso":"Europe/Berlin","fascia":"6-9","tipo_giorno":"feriale",
 "attribuzione":["Mappa: © OpenStreetMap, ODbL"],
 "tratti":[{"id":"<tratto>","forma":[[9.99012,53.54871],[9.99100,53.54870]],"velocita_media_kmh":36.0,
            "passaggi_classe":"5-9","aggiornato":"2026-03-03","affidabilita":"bassa"}]}
```

`forma` è la geometria della strada in [lon, lat]; un tratto è nel riquadro se il rettangolo della sua forma interseca il
riquadro. Un tratto senza dati o con meno di 5 passaggi **non compare**: l'assenza vuol dire «non conosciuto», mai «libero».

`passaggi_classe` è `"5-9"`, `"10-29"` o `"30+"`: il numero esatto non si pubblica. La velocità media ha un decimale.

**Ritardo dei dati di traffico.** La cache delle risposte è di 60 s, ma i dati del traffico sono una copia della tabella
`traffico` rinnovata **al cambio di giorno locale (fuso dei semafori) se sono passate almeno 20 h dall'ultima lettura, o dopo 24 h**,
per ogni coppia fascia/tipo di giorno: possono avere fino a 24 h di ritardo. Così la differenza tra due letture consecutive
è di almeno 20 ore di passaggi aggregati e non un passaggio solo. `calcolato` è
l'istante della risposta, `aggiornato` il giorno dell'ultimo passaggio del tratto; un riavvio del server azzera la copia.

## 5. Affidabilità

- Semafori: `nessuna` (nessun profilo); `bassa` (un profilo ma nessun secondo «certo»); `media` (almeno un secondo certo,
  meno di `3 * cicli_min` cicli); `alta` (almeno un secondo certo e almeno `3 * cicli_min` cicli, cioè 30 con il valore predefinito 10). `fonte` (`amburgo` o `auto`) è un campo a parte.
- Traffico: `bassa` da 5 a 9 passaggi, `media` da 10 a 29, `alta` da 30; scende a `bassa` se `aggiornato` è più vecchio di
  30 giorni.

## 6. Errori

Corpo `{"errore":"..."}` con `Cache-Control: no-store`:

| codice | quando |
|---|---|
| 429 | più di 30 richieste al minuto dallo stesso indirizzo; `Retry-After: N` |
| 400 | `bbox` mancante o ripetuto; non valido (non 4 numeri, non finiti, fuori campo, ovest ≥ est, sud ≥ nord); riquadro oltre 5 km per lato |
| 503 | manca l'archivio dei semafori, o (solo traffico) quello dei viaggi o la georeferenziazione della rete; senza `Retry-After` |

Ordine dei controlli: tetto, riquadro, disponibilità, cache.

## 7. Cache, tetto, indirizzo dietro un proxy

- Cache di 60 s in memoria per (tipo, riquadro agganciato), al massimo 256 voci (si tolgono prima le scadute, poi le più
  vecchie). La copia del traffico e quella dei semafori `auto` si rinnovano con la regola delle 20 h / 24 h (vedi 3 e 4).
- Risposta 200: `Cache-Control: public, max-age=60`, `Access-Control-Allow-Origin: *`,
  `Content-Type: application/json; charset=utf-8`.
- Tetto: 30 richieste al minuto per indirizzo, contate con la stessa `LimiteMinuto` dei viaggi (chiave HMAC casuale per
  processo, solo in memoria, 60 s). A tabella piena (10.000 chiavi attive) `/api/dati/*` usa `quando_pieno="sfratta"`: si
  toglie la chiave usata meno di recente, così una piena di indirizzi non blocca gli altri (`/api/viaggi` continua a
  rifiutare le chiavi nuove). Le chiavi sono ordinate per ultimo uso e le scadute escono dalla testa: il costo di una
  richiesta non cresce con le chiavi tenute. L'indirizzo è quello della connessione; se la connessione arriva da un indirizzo privato
  o locale (il nostro proxy) conta l'ultima voce di `X-Forwarded-For`, altrimenti l'intestazione si ignora. IPv6 raggruppato
  per /64.

## 8. Privacy

Mai nelle risposte: punti, id di viaggio, `sub`, pseudonimi, le tabelle `punti`, `lotti`, `osservazioni`, l'istante esatto
dell'ultima osservazione, il numero esatto di passaggi e di cicli, gli accessi dei semafori `auto` senza profilo. Solo coordinate di infrastruttura (nodi dei semafori, forme delle strade) a 5 decimali, date al
solo giorno, strade con almeno 5 passaggi.

## 9. Dove funziona

Sulla VM (con `DRIVENOW_DATA_DIR`) sì. Dove manca l'archivio, per esempio su Render, rispondono 503.

## 10. Licenze e attribuzione

La mappa è © OpenStreetMap contributors, ODbL: un estratto ridistribuito resta ODbL. I tempi dei semafori di Amburgo sono
della Freie und Hansestadt Hamburg, LSBG, licenza dl-de/by-2-0. Le due righe di attribuzione sono nella risposta.

## 11. Rischi rimasti

- Senza chiave chiunque può leggere e il tetto per indirizzo non ferma chi ha molti indirizzi: la difesa è la cache. Con lo
  sfratto, chi ha migliaia di indirizzi può far uscire dalla tabella un indirizzo già al tetto e azzerarne il conto: **da
  confermare** da Lorenzo (non è un rischio accettato, vedi 12); costa all'attaccante più indirizzi di quanti ne servano per
  leggere comunque.
- Un'area con pochi viaggi può far risalire a un percorso abituale anche con 5 passaggi: la soglia è una scelta, non una
  garanzia di anonimato. **Il tetto di 5 conta passaggi e non persone distinte**: 5 passaggi possono essere una sola persona
  che fa lo stesso tratto 5 volte. Rischio **da confermare** da Lorenzo: finché non lo conferma per iscritto non è un
  rischio accettato.
- Con le classi e la copia (traffico **e** semafori `auto`) la differenza tra due letture è almeno 20 ore di passaggi
  aggregati, mai un singolo passaggio; su un tratto con pochi passaggi al giorno resta un'informazione sui singoli. Il
  riavvio azzera le copie. Le copie hanno un ritardo fino a 24 h (vedi 3 e 4).
- `aggiornato` è il giorno dell'ultimo passaggio: su un tratto percorso da una persona sola dice in che giorno è passata.
  Il tetto di 5 passaggi non lo protegge (passaggi, non persone).
- Costo per richiesta con molti riquadri (CWE-770): ogni riquadro nuovo costa un filtro delle forme o dei profili; il tetto per
  indirizzo e la cache lo limitano, ma con molti indirizzi **non è stato misurato**.
- Le informative (`web/privacy.html`) non parlano ancora di questi dati pubblici.

## 12. Rischi accettati

Nessuno per iscritto.
