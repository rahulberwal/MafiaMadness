# Stage 1 Simulation Logging

Every simulation creates three files under `simulation/logs/` by default:

- `simulation_*.log` — human-readable chronological log.
- `simulation_*.jsonl` — structured event log, one JSON object per line.
- `simulation_*_report.json` — final machine-readable summary.

Authentication tokens are never written to the logs.

The logs are designed to be shared back for rule verification against the current MafiaMadness How to Play document. The simulator records role assignments, phase transitions, accepted/rejected actions, Mafia votes, day votes, Top Group/final/tie-break results, state snapshots, victory checks, and failures.

## Useful commands

Run normally:

```powershell
python -m simulation.simulator
```

Choose a log directory:

```powershell
python -m simulation.simulator --log-dir simulation/logs
```

For a reproducible game:

```powershell
python -m simulation.simulator --seed 12345
```

For a specific valid starting configuration:

```powershell
python -m simulation.simulator --mafia 5 --villagers 11 --include-jester
```


Suite logs

The coverage suite writes one game log per simulation plus a suite report. The suite report distinguishes role selection coverage from accepted role actions; selection alone does not prove a role mechanic worked.
