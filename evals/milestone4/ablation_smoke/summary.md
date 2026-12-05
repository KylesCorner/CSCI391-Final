# Milestone 4 planning ablation

Observed runs: 3/3 planned.

A = non-composite history controller; B = composites, planning disabled; C = composites + planning.

| Golden | Config | Success | Mean reads (n) | Mean LLM calls (n) | Mean wall s (n) |
|---|---|---:|---:|---:|---:|
| G2 | A | 1/1 | 6.00 (1) | 6.00 (1) | 19.24 (1) |
| G2 | B | 1/1 | 6.00 (1) | 5.00 (1) | 15.78 (1) |
| G2 | C | 1/1 | 6.00 (1) | 6.00 (1) | 19.64 (1) |

Means include all observed runs with that measurement, including failures; missing data are not imputed. CSV includes sample standard deviation and measurement counts. Success requires verified pair counts, correct date, sourced answer, expected planning configuration, and personalization evidence for G3. G3 uses a fixed December 4 date variant.

A retains the historical controller; it is not the original midterm agent or unrestricted ReAct. Non-composite batch lookup primitive counts are unknown. Debug-log inference totals include planner calls only when log coverage agrees with trace call counts. Live results are not deterministic and do not establish causality or general accuracy.
