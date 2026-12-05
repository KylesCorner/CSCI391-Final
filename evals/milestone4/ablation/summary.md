# Milestone 4 planning ablation

Observed runs: 45/45 planned.

A = non-composite history controller; B = composites, planning disabled; C = composites + planning.

| Golden | Config | Success | Mean reads (n) | Mean LLM calls (n) | Mean wall s (n) |
|---|---|---:|---:|---:|---:|
| G1 | A | 5/5 | 9.00 (5) | 9.00 (5) | 21.20 (5) |
| G1 | B | 5/5 | 9.00 (5) | 7.00 (5) | 20.11 (5) |
| G1 | C | 5/5 | 9.00 (5) | 8.00 (5) | 22.04 (5) |
| G2 | A | 5/5 | 6.00 (5) | 6.00 (5) | 16.72 (5) |
| G2 | B | 4/5 | 7.00 (5) | 6.20 (5) | 19.63 (5) |
| G2 | C | 4/5 | 7.00 (5) | 7.20 (5) | 22.66 (5) |
| G3 | A | 4/5 | N/A | 17.40 (5) | 51.08 (5) |
| G3 | B | 5/5 | 23.00 (5) | 11.00 (5) | 40.28 (5) |
| G3 | C | 5/5 | 23.00 (5) | 12.00 (5) | 43.37 (5) |

Means include all observed runs with that measurement, including failures; missing data are not imputed. CSV includes sample standard deviation and measurement counts. Success requires verified pair counts, correct date, sourced answer, expected planning configuration, and personalization evidence for G3. G3 uses a fixed December 4 date variant.

A retains the historical controller; it is not the original midterm agent or unrestricted ReAct. Non-composite batch lookup primitive counts are unknown. Debug-log inference totals include planner calls only when log coverage agrees with trace call counts. Live results are not deterministic and do not establish causality or general accuracy.
