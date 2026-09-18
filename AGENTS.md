# MafiaMadness Codex Instructions

## Project safety

- Treat the existing repository state as valuable working code. Preserve existing behavior unless a requested change explicitly requires it.
- Never invent, reinterpret, simplify, remove, or change game rules.
- Never assume a role has a power that is not explicitly defined in the project specification/configuration.
- Before modifying code, inspect the relevant existing implementation and its dependencies.
- Do not modify unrelated files.
- Prefer small, isolated changes with tests.
- After implementation, run the most relevant tests/checks and report their results.
- If implementation conflicts with a game rule, stop and report the conflict instead of deciding the rule.
- If requirements are ambiguous, stop and ask for clarification.

## Game architecture

- Backend is the authoritative source of game state.
- Clients submit intentions/actions; clients must never be trusted with hidden game state.
- Game resolution must remain deterministic and server-controlled.
- Preserve the separation between domain/engine logic, persistence, and HTTP/WebSocket layers.
- Preserve immutable game history/event-log semantics.
- Preserve original role separately from current role.
- Preserve historical player references required by actions, votes, and events.

## Development workflow

- Inspect before editing.
- For multi-file changes, identify all affected files and explain why each is affected.
- Do not perform migrations or destructive database operations unless explicitly requested.
- Do not alter secrets or commit environment files.
- Do not change Git history unless explicitly requested.
- Do not create a public GitHub repository. The MafiaMadness repository must remain private and accessible only to explicitly added collaborators.

## Important existing rules

- Cop has only the check power; Cop does not have a kill power.
- King cannot eliminate themselves.
- Suicide Bomber cannot target King or Joker.
- Joker can only be killed at night by Joker Hunter under the current rules.
- Converter chooses the eligible Villager to convert; the engine must never automatically select one.
- Converter qualification is based on the explicitly configured qualifying killing powers, not on a generic assumption that every Villager-side action is a kill.
- Player disconnect does not automatically mean death or leaving the game.
- A player leaving after Round 0 is removed from the active game but is not killed.
- Do not overwrite original role/alignment/history when a player transforms.

## Documentation

- Player-facing How-to-Play documentation is documentation of the approved game rules.
- Documentation must not silently become an authority for changing engine behavior.
- If documentation conflicts with the canonical game specification, report the conflict.
