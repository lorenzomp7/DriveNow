Città demo, simulatore interno, tre controllori dei semafori: domanda 220 auto/h per ingresso per 10 min, svuotamento fino a 10 min, riscaldamento 0 s (nessuno: si conta dall'inizio, con la rete vuota), passo 0,2 s, semi 1, 2, 3; ogni auto contata.

| Controllore | DriveNow | Viaggi finiti / totali | Tempo (s) | Fermate | Energia freni (kJ) |
|---|---|---|---|---|---|
| fixed | 0 % | 439 / 439 | 106.37 ± 3.78 | 1.29 ± 0.07 | 95.97 ± 4.34 |
| fixed | 100 % | 439 / 439 | 111.4 ± 5.4 | 0.55 ± 0.09 | 24.57 ± 3.08 |
| maxpressure | 0 % | 439 / 439 | 97.27 ± 2.22 | 1.35 ± 0.04 | 108.27 ± 3.16 |
| maxpressure | 100 % | 439 / 439 | 111.13 ± 6.23 | 1.67 ± 0.21 | 47.13 ± 4.53 |
| longest | 0 % | 439 / 439 | 95.7 ± 3.94 | 1.31 ± 0.1 | 104.7 ± 6.66 |
| longest | 100 % | 439 / 439 | 108.9 ± 3.41 | 1.65 ± 0.05 | 45.9 ± 2.78 |

Media ± deviazione standard tra i semi, per auto finita (viaggi: medie arrotondate). Ogni controllore è provato sulle stesse auto (stesso seme). Con pochi semi e poco tempo i numeri dicono la direzione, non una prova.

| Seme | Scenario | Controllore | Domanda (auto/h) | DriveNow | Durata (min) | Riscaldamento (s) | Viaggi finiti | Totali |
|---|---|---|---|---|---|---|---|---|
| 1 | demo_city | fixed | 220 | 0 % | 10 | 0 | 434 | 434 |
| 1 | demo_city | fixed | 220 | 100 % | 10 | 0 | 434 | 434 |
| 1 | demo_city | maxpressure | 220 | 0 % | 10 | 0 | 434 | 434 |
| 1 | demo_city | maxpressure | 220 | 100 % | 10 | 0 | 434 | 434 |
| 1 | demo_city | longest | 220 | 0 % | 10 | 0 | 434 | 434 |
| 1 | demo_city | longest | 220 | 100 % | 10 | 0 | 434 | 434 |
| 2 | demo_city | fixed | 220 | 0 % | 10 | 0 | 475 | 475 |
| 2 | demo_city | fixed | 220 | 100 % | 10 | 0 | 475 | 475 |
| 2 | demo_city | maxpressure | 220 | 0 % | 10 | 0 | 475 | 475 |
| 2 | demo_city | maxpressure | 220 | 100 % | 10 | 0 | 475 | 475 |
| 2 | demo_city | longest | 220 | 0 % | 10 | 0 | 475 | 475 |
| 2 | demo_city | longest | 220 | 100 % | 10 | 0 | 475 | 475 |
| 3 | demo_city | fixed | 220 | 0 % | 10 | 0 | 407 | 407 |
| 3 | demo_city | fixed | 220 | 100 % | 10 | 0 | 407 | 407 |
| 3 | demo_city | maxpressure | 220 | 0 % | 10 | 0 | 407 | 407 |
| 3 | demo_city | maxpressure | 220 | 100 % | 10 | 0 | 407 | 407 |
| 3 | demo_city | longest | 220 | 0 % | 10 | 0 | 407 | 407 |
| 3 | demo_city | longest | 220 | 100 % | 10 | 0 | 407 | 407 |
