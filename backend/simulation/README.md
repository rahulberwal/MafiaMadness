# MafiaMadness Stage 1 Simulation

Stage 1 drives a real running MafiaMadness backend without opening multiple browser tabs.

## Stage 1 role pool

The simulator is intentionally restricted to the current focused roster:

### Villagers
- King
- Cop
- Doctor
- Jack
- Sergeant
- Witch
- Doppelganger
- Lamb
- Granny
- Alcoholic
- Secret Service
- Undertaker
- Hypnotist
- Joker
- Rogue

### Mafia / Mafia Outsiders
- Diva
- Brainwasher
- Cat
- Godfather
- Suicide Bomber
- Corruptor
- Joker Hunter
- Assassin

### Optional Neutral
- Jester

There are **24 role IDs** in the Stage 1 pool: 15 Villagers + 8 Mafia-aligned + 1 Neutral.

Typos from the human-facing roster are normalized to backend IDs (`doppelganger`, `brainwasher`, `alcoholic`, `assassin`).

## Starting configurations

The simulator uses the configured Mafia:Villager starting ratios:

`2:6, 3:9, 4:9, 4:10, 5:10, 5:11, 6:11, 6:12, 7:13, 7:14, 8:15`

For every game, it randomly selects unique roles from the Stage 1 pool while respecting the chosen ratio. Jester is optional and never affects the Mafia:Villager ratio.

## Run

Start the backend normally, then:

```powershell
python simulation/simulator.py
```

This randomly chooses one valid starting ratio and randomly selects roles from the Stage 1 pool.

Force a particular ratio:

```powershell
python simulation/simulator.py --mafia 5 --villagers 11
```

Or use a configuration index:

```powershell
python simulation/simulator.py --configuration-index 0
```

The indexes are zero-based and follow the order above.

Force Jester coverage:

```powershell
python simulation/simulator.py --include-jester
```

Exclude Jester:

```powershell
python simulation/simulator.py --exclude-jester
```

## Important

The simulator uses the real backend role validation and manual role setup endpoint. It does not bypass game rules by injecting internal runtime state.

The current Stage 1 bot strategy is intentionally conservative. Roles without a safe automated action strategy are still selected and observed; their individual powers will be added to the simulator as each role is validated end-to-end.

## Stage 1 role-coverage suite

The suite keeps the Stage 1 pool restricted to the 24 selected roles, but deliberately forces coverage of rare roles and important role pairs while randomizing the rest of each setup.

Run one game:

```powershell
python -m simulation.simulator
```

Run the coverage suite (30 games by default):

```powershell
python -m simulation.suite
```

Useful options:

```powershell
python -m simulation.suite --games 50
python -m simulation.suite --games 100 --seed 12345
python -m simulation.suite --games 50 --max-steps 200
```

The suite deliberately exercises pairs such as Witch+Doppelgänger, King+Suicide Bomber, Assassin+Joker Hunter, Brainwasher+Cop, Corruptor+Rogue, Granny+Sergeant, Undertaker+Witch, Lamb+King, Cat+Hypnotist, and Jester+Suicide Bomber. The remaining roles are selected randomly from the Stage 1 pool according to the configured Mafia:Villager ratio.

Each game gets its own `.log`, `.jsonl`, and `_report.json`. The suite also writes `suite_<timestamp>_report.json` containing role selection coverage and accepted actions by role.

A role being selected is **coverage**, not proof that its mechanic worked. We will use the per-game logs/JSONL and the How to Play document to verify actual successful effects, rejected illegal attempts, phase restrictions, information visibility, transformations, and victory conditions.


## Deterministic rule-interaction scenario mode

The existing random Stage 1 suite is unchanged and remains the default.

For exhaustive deterministic interaction testing using **only the fixed 24-role
Stage 1 roster**, run:

```powershell
python -m simulation.suite --mode scenarios --fail-on-error
```

The scenario manifest is generated from the fixed roster in `roster.py`; it
does not introduce any roles outside that list.

The current manifest contains **524 scenarios**:

- 276 ordered living-target power probes
- 69 ordered daytime power probes
- 28 dead-Villager target probes for Witch/Doppelgänger
- 138 protection-order probes (killer → target with Doctor/Secret Service,
  both submission orders)
- 13 focused exception/death-chain/protection cases

The suite deliberately distinguishes:
- `PASS`: a documented hard expectation was satisfied.
- `FAIL`: a documented hard expectation was violated or the backend failed.
- `OBSERVED`: the backend completed the scenario and the resulting state was
  captured, but the supplied rulebook does not define that arbitrary pair as a
  single hard pass/fail assertion.
- `SKIPPED`: reserved for scenarios that cannot be constructed without
  violating the fixed roster or documented lifecycle.


### Deterministic setup behavior

Scenario mode does **not** run the normal random Round-0 vote before the
scenario action. It starts the real backend at Night 0 so an unrelated Round-0
victory condition cannot terminate the test before the requested interaction.
For scenarios that require a dead Villager target, the suite uses a deterministic
in-roster night killer to create that dead state, then advances through the real
Morning/Victory Check lifecycle. The harness uses the largest configured
composition that can contain the required roles, preventing setup deaths from
artificially ending small games.

This is still a real-backend test: it does not inject internal runtime state or
mock the role engine.

Every scenario gets its own persistent log/report, and the suite also writes:
- a complete `scenario_manifest_<timestamp>.json`
- a `scenario_suite_<timestamp>_report.json`

Run only a small prefix first:

```powershell
python -m simulation.suite --mode scenarios --limit 10
```

Then run the complete matrix:

```powershell
python -m simulation.suite --mode scenarios --fail-on-error
```

The existing random suite remains:

```powershell
python -m simulation.suite
```

### Important scope rule

Scenario mode uses exactly these 24 roles and does not expand the roster:

`king, cop, doctor, jack, sergeant, witch, doppelganger, lamb, granny,
alcoholic, secret_service, undertaker, hypnotist, joker, rogue, diva,
brainwasher, cat, godfather, suicide_bomber, corruptor, joker_hunter,
assassin, jester`

Roles outside this list, including Shogun, Bodyguard, Converter, Speaker,
and all other Extended-mode roles, are intentionally excluded from the
scenario matrix.

### Focused chains included

In addition to the pair matrix, scenario mode explicitly drives:
- Corruptor → King exception/consumption behavior
- Brainwasher → Cop blocked target
- Sergeant → Joker immunity
- Jack → King nighttime kill
- Sergeant → King nighttime kill
- King → Joker daytime execution
- Suicide Bomber → non-immune target execution
- Suicide Bomber → Joker immunity
- Mafia group → Granny sacrifice consequence
- Mafia group → Jester transformation/survival
- Mafia group → Joker immunity
- Corruptor/Rogue link transfer across two Mafia attacks
- Corruptor retargeting after its current target dies
- Corruptor death causing its current corrupted target to die
- Secret Service protection against a solo kill
