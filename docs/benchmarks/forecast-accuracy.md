# Precisione della previsione dei semafori di Amburgo (senza SUMO)

Strumento: `tools/forecast_accuracy.py` (commit 412a5ad). Registrazione del 14 settembre 2023, inizio 17:00 locali (15:00 UTC, `start` 1694703600), ora di prova di 60 minuti, un'origine ogni 5 s, tutti i semafori del corridoio, soglia 0,8. Le sei varianti: profilo, cluster (largest/profile), classi spente/accese. Ogni cella: % giusta / % verde promesso ma rosso / % verde non previsto. Tabella a 30 s di anticipo salvo dove indicato; il JSON ha tutti gli orizzonti (5, 15, 30, 60, 90 s).

Una sola ora di registrazione per scenario, deterministica (nessun seme): non è una prova generale.

## Cicli scartati (voce 11) e ritardo del feed (voce 12)

| Scenario | Cicli scartati | Ritardo feed (s) | profilo, classi off | cluster/largest, classi on | certain_only (cluster/largest, classi on) | Momenti | Copertura (profilo, classi off) |
|---|---|---|---|---|---|---|---|
| willy-brandt | sì: 177 | 0 | 88.1/0.6/11.3 | 88.6/3.7/7.7 | 87.0/1.5/11.5 | 29520 | 100.0 % |
| willy-brandt | no (--no-validate): 0 | 0 | 88.1/0.5/11.4 | 88.6/3.7/7.7 | 87.0/1.5/11.5 | 31143 | 100.0 % |
| willy-brandt | sì: 174 | 2 | 84.4/2.4/13.2 | 84.7/5.9/9.5 | 83.4/3.2/13.4 | 29520 | 100.0 % |
| willy-brandt | sì: 177 | 5 | 80.8/4.3/15.0 | 80.5/7.8/11.7 | 79.8/5.1/15.1 | 29520 | 100.0 % |
| willy-brandt | sì: 177 | 10 | 88.1/0.5/11.4 | 88.1/3.9/8.0 | 67.6/0.0/32.4 | 29520 | 100.0 % |
| gaertnerstrasse | sì: 26 | 0 | 95.6/2.3/2.2 | 95.2/2.6/2.1 | 90.0/2.2/7.8 | 22534 | 98.2 % |
| gaertnerstrasse | no (--no-validate): 0 | 0 | 95.6/2.2/2.2 | 95.2/2.6/2.2 | 89.9/2.2/7.9 | 22534 | 98.2 % |
| gaertnerstrasse | sì: 27 | 2 | 93.9/3.2/2.9 | 93.5/3.6/2.9 | 88.4/3.1/8.5 | 22534 | 98.2 % |
| gaertnerstrasse | sì: 26 | 5 | 92.9/3.6/3.5 | 92.5/4.0/3.5 | 87.5/3.5/9.0 | 22534 | 98.2 % |
| gaertnerstrasse | sì: 26 | 10 | 95.5/2.3/2.2 | 95.0/2.8/2.2 | 54.8/0.0/45.2 | 22534 | 98.2 % |

## Cicli scartati per segnale (default, ritardo 0)

- willy-brandt: 177 cicli scartati in tutto: segnale 69351: 1, segnale 69370: 1, segnale 69374: 1, segnale 70081: 58, segnale 70092: 58, segnale 81829: 58
- gaertnerstrasse: 26 cicli scartati in tutto: segnale 61409: 3, segnale 61483: 3, segnale 61512: 10, segnale 61896: 2, segnale 62139: 2, segnale 81082: 3, segnale 81109: 3

## Come leggerla

- Scartare i cicli con sequenze di colori impossibili cambia di poco la tabella (Willy-Brandt, 30 s: profilo 88,1/0,5/11,4 → 88,1/0,6/11,3; cluster/largest + classi invariato 88,6/3,7/7,7). I momenti scendono da 31.143 a 29.520 a Willy-Brandt (1.623 in meno) perché i segnali con tutti i cicli scartati non hanno più previsione, mai verde.
- Con ritardo del feed la precisione cala (Willy-Brandt, 30 s, profilo: 88,1 → 84,4 → 80,8 → 88,1 con 0, 2, 5, 10 s). Fino a 5 s (regola della voce) le finestre non si spostano, e un dato vecchio di 2 o 5 s dà una previsione sfasata di quel tanto: è il calo. Oltre 5 s le finestre si spostano dell'età e la tabella `all` torna al valore senza ritardo (88,1 a 10 s): lo spostamento funziona, ma le finestre diventano incerte.
- `certain_only` con ritardo oltre 5 s vale solo «nessuna finestra certa»: ogni verde conta come non previsto, quindi il calo (67,6 % a 10 s) misura l'assenza di finestre certe, non errori.
- Con ritardo di 2 s i cicli scartati sono 174 invece di 177: la cache dei cicli scartati si riempie solo con i profili calcolati, e con il ritardo l'ultimo istante dell'ora non viene raggiunto allo stesso modo (non analizzato oltre).
- Il valore a 2 e a 5 s di `certain_only` è stato ricalcolato dopo la correzione che tiene le finestre certe del ramo interno (prima valeva come `all`).

Non eseguiti (richiedono SUMO): fermate, energia, viaggi finiti con il ritardo del feed e orari ricordati (`hamburg_experiment.py`, `probe_accuracy.py`).
