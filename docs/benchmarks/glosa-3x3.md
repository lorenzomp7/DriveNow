Rete `3_3_intersections.net.xml`, domanda 300.0 veicoli/h per ingresso per 1800.0 s, poi nessuna auto nuova e simulazione fino a rete vuota (al massimo 3600.0 s), riscaldamento 0.0 s (contano le auto dopo), passo 0.2 s, semi 1, 2, 3, quota DriveNow 0 % (nessun consiglio) o 100 %. Agente: nessuno (solo ciclo fisso). GLOSA di SUMO: dispositivo device.glosa su ogni auto, range 100 m, velocità minima 5 m/s, max-speedfactor 1. Ogni auto conta: tempo dalla partenza programmata (attesa all'ingresso compresa), auto non finite contate a parte.

| Semafori | Regole | Consiglio | Auto finite / totali | Tempo (s) | Attesa all'ingresso (s) | Fermate | Energia freni (kJ) | Δ tempo | Δ fermate | Δ energia | Verde promesso falso (s) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| ciclo fisso | – | nessuno | 1776 / 1776 | 134.17 ± 0.74 | 0.07 ± 0.06 | 2.26 ± 0.02 | 231.67 ± 1.19 |  |  |  | 0 |
| ciclo fisso | – | GLOSA di SUMO | 1776 / 1776 | 134.23 ± 0.71 | 0.07 ± 0.06 | 2.15 ± 0.03 | 234.03 ± 1.42 | +0.0 % | -4.7 % | +1.0 % | 0 |
| ciclo fisso | – | piano noto | 1776 / 1776 | 138.47 ± 1.18 | 0.07 ± 0.06 | 0.3 ± 0.03 | 29.57 ± 0.6 | +3.2 % | -86.7 % | -87.2 % | 0 |

Media ± deviazione standard tra i semi (auto finite e totali: medie arrotondate); Δ rispetto agli stessi semafori senza consiglio.
