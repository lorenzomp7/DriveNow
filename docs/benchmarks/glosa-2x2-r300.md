Rete `2_2_intersections.net.xml`, domanda 300.0 veicoli/h per ingresso per 1800.0 s, poi nessuna auto nuova e simulazione fino a rete vuota (al massimo 3600.0 s), riscaldamento 0.0 s (contano le auto dopo), passo 0.2 s, semi 1, 2, 3, quota DriveNow 0 % (nessun consiglio) o 100 %. Agente: nessuno (solo ciclo fisso). GLOSA di SUMO: dispositivo device.glosa su ogni auto, range 300 m, velocità minima 5 m/s, max-speedfactor 1. Ogni auto conta: tempo dalla partenza programmata (attesa all'ingresso compresa), auto non finite contate a parte.

| Semafori | Regole | Consiglio | Auto finite / totali | Tempo (s) | Attesa all'ingresso (s) | Fermate | Energia freni (kJ) | Δ tempo | Δ fermate | Δ energia | Verde promesso falso (s) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| ciclo fisso | – | GLOSA di SUMO | 1177 / 1177 | 93.67 ± 0.95 | 0.03 ± 0.06 | 0.17 ± 0.02 | 120.37 ± 2.56 |  |  |  | 0 |

Media ± deviazione standard tra i semi (auto finite e totali: medie arrotondate); Δ rispetto agli stessi semafori senza consiglio.
