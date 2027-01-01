| Env | Drill | Variant | Runs | Error window, median s (min-max) | Failed requests | Alert fired after, s |
|---|---|---|---|---|---|---|
| local | bad-release | baseline | 1 | 86.5 (86.5-86.5) | 54.3% | 10.3 |
| local | node-drain | baseline | 3 | 30.5 (26-31) | 19.8% | 8.3 |
| local | pod-kill | baseline | 3 | 25.5 (20.5-25.5) | 30.9% | 7.8 |

Excluded runs (raw data kept):

- `local_pod-kill_20270101-194159.json`: the probe was silent for 1191s, so the machine was frozen
