Rete `2_2_intersections.net.xml`, domanda 300.0 veicoli/h per ingresso per 1800.0 s, poi nessuna auto nuova e simulazione fino a rete vuota (al massimo 3600.0 s), riscaldamento 0.0 s (contano le auto dopo), passo 0.2 s, semi 1, 2, 3, quota DriveNow 0 % (nessun consiglio) o 100 %. Agente: nessuno (solo ciclo fisso). GLOSA di SUMO: dispositivo device.glosa su ogni auto, range 100 m, velocità minima 5 m/s, max-speedfactor 1. Ogni auto conta: tempo dalla partenza programmata (attesa all'ingresso compresa), auto non finite contate a parte.

| Semafori | Regole | Consiglio | Auto finite / totali | Tempo (s) | Attesa all'ingresso (s) | Fermate | Energia freni (kJ) | Δ tempo | Δ fermate | Δ energia | Verde promesso falso (s) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| ciclo fisso | – | nessuno | 1177 / 1177 | 94.97 ± 0.91 | 0.03 ± 0.06 | 1.43 ± 0.03 | 152.17 ± 1.78 |  |  |  | 0 |
| ciclo fisso | – | GLOSA di SUMO | 1177 / 1177 | 94.83 ± 0.83 | 0.03 ± 0.06 | 1.33 ± 0.03 | 153.2 ± 1.87 | -0.1 % | -7.2 % | +0.7 % | 0 |
| ciclo fisso | – | piano noto | 1177 / 1177 | 99.1 ± 1.82 | 0.03 ± 0.06 | 0.23 ± 0.04 | 19.87 ± 1.46 | +4.4 % | -84.0 % | -86.9 % | 0 |

Media ± deviazione standard tra i semi (auto finite e totali: medie arrotondate); Δ rispetto agli stessi semafori senza consiglio.
