Città demo, simulatore interno, tre controllori dei semafori: domanda 220 auto/h per ingresso per 10 min, svuotamento fino a 10 min, riscaldamento 0 s (nessuno: si conta dall'inizio, con la rete vuota), passo 0,2 s, semi 1, 2, 3; ogni auto contata.

| Controllore | DriveNow | Viaggi finiti / totali | Tempo (s) | Fermate | Energia freni (kJ) |
|---|---|---|---|---|---|
| fixed | 0 % | 468 / 468 | 109.9 ± 1.15 | 1.39 ± 0.02 | 97.8 ± 1.51 |
| fixed | 100 % | 468 / 468 | 115.27 ± 2.29 | 0.64 ± 0.06 | 25.7 ± 2.19 |
| maxpressure | 0 % | 468 / 468 | 91.57 ± 0.85 | 1.17 ± 0.02 | 101.67 ± 2.24 |
| maxpressure | 100 % | 468 / 468 | 103.63 ± 1.07 | 1.48 ± 0.03 | 43.17 ± 1.66 |
| longest | 0 % | 468 / 468 | 91.57 ± 0.85 | 1.17 ± 0.02 | 101.67 ± 2.24 |
| longest | 100 % | 468 / 468 | 103.63 ± 1.07 | 1.48 ± 0.03 | 43.17 ± 1.66 |

Media ± deviazione standard tra i semi, per auto finita (viaggi: medie arrotondate). Ogni controllore è provato sulle stesse auto (stesso seme). Con pochi semi e poco tempo i numeri dicono la direzione, non una prova.

| Seme | Scenario | Controllore | Domanda (auto/h) | DriveNow | Durata (min) | Riscaldamento (s) | Viaggi finiti | Totali |
|---|---|---|---|---|---|---|---|---|
| 1 | demo_city | fixed | 220 | 0 % | 10 | 0 | 477 | 477 |
| 1 | demo_city | fixed | 220 | 100 % | 10 | 0 | 477 | 477 |
| 1 | demo_city | maxpressure | 220 | 0 % | 10 | 0 | 477 | 477 |
| 1 | demo_city | maxpressure | 220 | 100 % | 10 | 0 | 477 | 477 |
| 1 | demo_city | longest | 220 | 0 % | 10 | 0 | 477 | 477 |
| 1 | demo_city | longest | 220 | 100 % | 10 | 0 | 477 | 477 |
| 2 | demo_city | fixed | 220 | 0 % | 10 | 0 | 445 | 445 |
| 2 | demo_city | fixed | 220 | 100 % | 10 | 0 | 445 | 445 |
| 2 | demo_city | maxpressure | 220 | 0 % | 10 | 0 | 445 | 445 |
| 2 | demo_city | maxpressure | 220 | 100 % | 10 | 0 | 445 | 445 |
| 2 | demo_city | longest | 220 | 0 % | 10 | 0 | 445 | 445 |
| 2 | demo_city | longest | 220 | 100 % | 10 | 0 | 445 | 445 |
| 3 | demo_city | fixed | 220 | 0 % | 10 | 0 | 481 | 481 |
| 3 | demo_city | fixed | 220 | 100 % | 10 | 0 | 481 | 481 |
| 3 | demo_city | maxpressure | 220 | 0 % | 10 | 0 | 481 | 481 |
| 3 | demo_city | maxpressure | 220 | 100 % | 10 | 0 | 481 | 481 |
| 3 | demo_city | longest | 220 | 0 % | 10 | 0 | 481 | 481 |
| 3 | demo_city | longest | 220 | 100 % | 10 | 0 | 481 | 481 |
