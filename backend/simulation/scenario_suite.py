"""Deterministic rule-interaction scenario suite for the fixed Stage 1 roster.

This module deliberately does not expand the roster.  It builds deterministic
real-backend games around the 24 roles in simulation.roster.SIMULATION_ROSTER.

There are two layers:
1. Broad ordered actor -> target probes for every active targetable power.
2. Focused rule scenarios for documented exceptions, protection ordering,
   Granny/Joker/Jester interactions, King/SB execution, and Corruptor/King.

A probe is an observation unless it has an explicit expected outcome.  This is
intentional: the supplied rulebook documents many interactions, but does not
make every possible actor/target pair a distinct success/failure assertion.
The report distinguishes PASS/FAIL/SKIPPED/OBSERVED.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from simulation.roster import (
    SIMULATION_ROSTER,
    VILLAGER_ROSTER,
    MAFIA_ROSTER,
    NEUTRAL_ROSTER,
    STARTING_CONFIGURATIONS,
)
from simulation.simulator import ApiClient, GameSimulator, SimulationError, SimulationLogger


# Current Stage 1 active powers that can be driven by this harness.
# Jack deliberately exposes all three independently in scenario mode.
LIVING_TARGET_ACTIONS = {
    "cop": ("check_alignment", "NIGHT_POWER"),
    "doctor": ("protect", "NIGHT_POWER"),
    "jack": ("jack_kill", "NIGHT_POWER"),
    "sergeant": ("sergeant_kill", "NIGHT_POWER"),
    "alcoholic": ("role_block", "NIGHT_POWER"),
    "hypnotist": ("force_role_reveal", "NIGHT_POWER"),
    "joker_hunter": ("kill_joker", "NIGHT_POWER"),
    "assassin": ("assassin_kill", "NIGHT_POWER"),
    "brainwasher": ("brainwash", "NIGHT_POWER"),
    "cat": ("mute", "NIGHT_POWER"),
    "corruptor": ("corrupt", "NIGHT_POWER"),
    "diva": ("inspect_true_role", "NIGHT_POWER"),
}

DAY_LIVING_ACTIONS = {
    "king": ("king_elimination", "KING_ELIMINATION"),
    "suicide_bomber": ("suicide_bomber", "DAY_POWER"),
    "lamb": ("reveal_role", "DAY_POWER"),
}

DEAD_TARGET_ACTIONS = {
    "witch": ("resurrect", "DAY_POWER"),
    "doppelganger": ("copy_dead_villager", "NIGHT_POWER"),
}

KILLERS = {"jack", "sergeant", "assassin"}
DAY_KILLERS = {"king", "suicide_bomber"}

# Explicitly documented target exceptions within the fixed 24-role roster.
# The rulebook also names Shogun for some Mafia powers, but Shogun is not in
# the fixed simulation roster and is therefore intentionally excluded.
EXPECTED_REJECTIONS = {
    ("brainwasher", "cop"): "Brainwasher cannot target Cop",
    ("brainwasher", "king"): "Brainwasher cannot target King",
    ("brainwasher", "rogue"): "Brainwasher cannot target Rogue",
    ("brainwasher", "granny"): "Brainwasher cannot target Granny",
    ("brainwasher", "joker"): "Brainwasher cannot target Joker",
    ("alcoholic", "king"): "Alcoholic cannot target King",
    ("alcoholic", "joker"): "Alcoholic cannot target Joker",
    ("corruptor", "king"): "Corruptor cannot corrupt King; attempt must consume/nullify power generically",
}

EXPECTED_SURVIVALS = {
    ("sergeant", "joker"): "Joker is immune to ordinary nighttime kills",
    ("assassin", "joker"): "Joker can only be killed at night by Joker Hunter",
    ("jack", "joker"): "Joker can only be killed at night by Joker Hunter",
    ("sergeant", "king"): "While King remains King, Sergeant can kill King at night",
    ("jack", "king"): "While King remains King, Jack can kill King at night",
}

SCENARIO_VERSION = "B6-scenario-matrix-v2"


@dataclass(frozen=True)
class Scenario:
    scenario_id: str
    family: str
    actor: str
    target: str | None
    required_roles: tuple[str, ...]
    variant: str = "baseline"
    expected: str = "observe"
    notes: str = ""
    protection_role: str | None = None
    order: str | None = None
    dead_target: bool = False


def _smallest_config(required: list[str], *, dead_target_role: str | None = None) -> tuple[int, int]:
    """Choose the largest configured core that can contain the scenario roles.

    Deterministic scenarios must not accidentally end during setup because a
    Round-0 elimination triggers the normal victory check.  The largest
    configured composition gives the scenario harness enough living players
    to reach the phase being tested while still using only the real configured
    starting ratios.
    """
    mafia_required = sum(r in MAFIA_ROSTER for r in required)
    villager_required = sum(r in VILLAGER_ROSTER for r in required)

    for mafia_count, villager_count in reversed(STARTING_CONFIGURATIONS):
        if mafia_count >= mafia_required and villager_count >= villager_required:
            return mafia_count, villager_count

    raise ValueError(f"No configured ratio can fit required roles: {required}")


def _scenario_id(family: str, actor: str, target: str | None, variant: str = "baseline") -> str:
    return f"{family}__{actor}__{target or 'none'}__{variant}"


def build_manifest() -> list[Scenario]:
    scenarios: list[Scenario] = []

    # Broad living-target ordered matrix.
    for actor, (power, _kind) in LIVING_TARGET_ACTIONS.items():
        for target in SIMULATION_ROSTER:
            if target == actor:
                continue
            expected = "observe"
            if (actor, target) in EXPECTED_REJECTIONS:
                expected = "reject_or_consume"
            elif (actor, target) in EXPECTED_SURVIVALS:
                expected = "survival_or_success"
            scenarios.append(
                Scenario(
                    scenario_id=_scenario_id("pair", actor, target),
                    family="ordered_pair",
                    actor=actor,
                    target=target,
                    required_roles=(actor, target),
                    expected=expected,
                    notes=f"{actor} {power} -> {target}",
                )
            )

    # Daytime ordered matrix.
    for actor, (_power, _kind) in DAY_LIVING_ACTIONS.items():
        for target in SIMULATION_ROSTER:
            if target == actor:
                continue
            expected = "observe"
            if actor == "king" and target == "joker":
                expected = "success"
            if actor == "suicide_bomber" and target == "joker":
                expected = "reject_or_survive"
            scenarios.append(
                Scenario(
                    scenario_id=_scenario_id("day_pair", actor, target),
                    family="ordered_day_pair",
                    actor=actor,
                    target=target,
                    required_roles=(actor, target),
                    expected=expected,
                    notes=f"{actor} daytime power -> {target}",
                )
            )

    # Dead-villager matrix: only fixed-roster Villagers are meaningful because
    # both powers explicitly require a dead non-Mafia/Villager target.
    for actor, (_power, _kind) in DEAD_TARGET_ACTIONS.items():
        for target in VILLAGER_ROSTER:
            if target == actor:
                continue
            scenarios.append(
                Scenario(
                    scenario_id=_scenario_id("dead_pair", actor, target),
                    family="dead_target_pair",
                    actor=actor,
                    target=target,
                    required_roles=tuple(dict.fromkeys((actor, target, _dead_target_killer(target, actor)))),
                    expected="success",
                    notes=f"{actor} targets dead Villager role {target}; deterministic helper {_dead_target_killer(target, actor)} creates the dead state",
                    dead_target=True,
                )
            )

    # Protection ordering matrix for the four killing powers present in the
    # fixed roster. Doctor and Secret Service are both available protectors.
    for actor in ("jack", "sergeant", "assassin"):
        for target in SIMULATION_ROSTER:
            if target == actor:
                continue
            protector = "doctor" if target != "doctor" and actor != "doctor" else "secret_service"
            for order in ("protection_first", "kill_first"):
                scenarios.append(
                    Scenario(
                        scenario_id=_scenario_id("protection_order", actor, target, order),
                        family="protection_order",
                        actor=actor,
                        target=target,
                        required_roles=(actor, target, protector),
                        variant=order,
                        expected="observe",
                        notes="Protection is established before kill resolution regardless of submission order",
                        protection_role=protector,
                        order=order,
                    )
                )

    # Focused rule cases that should always be present in the manifest.
    focused = [
        Scenario(
            _scenario_id("focus", "corruptor", "king", "invalid_consuming"),
            "focused_exception", "corruptor", "king",
            ("corruptor", "king"), "invalid_consuming", "consume_generic",
            "Corruptor -> King: no corruption link; power permanently consumed/nullified; no reason leaked",
        ),
        Scenario(
            _scenario_id("focus", "brainwasher", "cop", "blocked"),
            "focused_exception", "brainwasher", "cop",
            ("brainwasher", "cop"), "blocked", "reject",
            "Brainwasher cannot target Cop",
        ),
        Scenario(
            _scenario_id("focus", "sergeant", "joker", "night_immunity"),
            "focused_exception", "sergeant", "joker",
            ("sergeant", "joker"), "night_immunity", "survive",
            "Sergeant attempts nighttime kill on Joker",
        ),
        Scenario(
            _scenario_id("focus", "king", "joker", "day_execute"),
            "focused_day", "king", "joker",
            ("king", "joker"), "day_execute", "success",
            "King must actually execute; Joker is not immune to King",
        ),
        Scenario(
            _scenario_id("focus", "suicide_bomber", "cop", "day_execute"),
            "focused_day", "suicide_bomber", "cop",
            ("suicide_bomber", "cop"), "day_execute", "success",
            "SB must actually execute against a non-immune living target",
        ),
        Scenario(
            _scenario_id("focus", "suicide_bomber", "joker", "immune"),
            "focused_day", "suicide_bomber", "joker",
            ("suicide_bomber", "joker"), "immune", "survive",
            "Joker is immune to Suicide Bomber",
        ),
    ]
    scenarios.extend(focused)


    focused_extra = [
        Scenario(
            _scenario_id("focus", "group_mafia", "granny", "granny_group"),
            "focused_death_chain", "group_mafia", "granny",
            ("granny", "godfather"), "granny_group", "observe",
            "Group Mafia kills Granny: Granny should not trigger solo-killer retaliation; Mafia sacrifices one Group Mafia",
        ),
        Scenario(
            _scenario_id("focus", "group_mafia", "jester", "jester_group"),
            "focused_death_chain", "group_mafia", "jester",
            ("jester", "godfather"), "jester_group", "observe",
            "Group Mafia kills Jester: Jester becomes Normal Villager and survives",
        ),
        Scenario(
            _scenario_id("focus", "group_mafia", "joker", "joker_group"),
            "focused_death_chain", "group_mafia", "joker",
            ("joker", "godfather"), "joker_group", "observe",
            "Group Mafia attacks Joker: ordinary nighttime immunity keeps Joker alive",
        ),
        Scenario(
            _scenario_id("focus", "corruptor", "rogue", "rogue_transfer"),
            "focused_death_chain", "corruptor", "rogue",
            ("corruptor", "rogue", "godfather", "cop"), "rogue_transfer", "observe",
            "Corruptor link transfers to Rogue after the first Mafia group attack; second attack kills Rogue + Corruptor",
        ),
        Scenario(
            _scenario_id("focus", "corruptor", "cop", "retarget_after_target_death"),
            "focused_death_chain", "corruptor", "cop",
            ("corruptor", "cop", "rogue", "godfather"), "retarget_after_target_death", "observe",
            "If corrupted target dies first, Corruptor gets a later opportunity to corrupt another target",
        ),
        Scenario(
            _scenario_id("focus", "corruptor", "cop", "corruptor_death_chain"),
            "focused_death_chain", "corruptor", "cop",
            ("corruptor", "cop", "godfather"), "corruptor_death_chain", "observe",
            "If Corruptor dies, current corrupted target dies as the consequence",
        ),
        Scenario(
            _scenario_id("focus", "secret_service", "cop", "protection"),
            "focused_protection", "secret_service", "cop",
            ("secret_service", "cop", "sergeant"), "protection", "observe",
            "Secret Service protection is explicitly exercised against a solo kill",
            protection_role="secret_service",
        ),
    ]
    scenarios.extend(focused_extra)

    # Deduplicate while preserving order.
    seen: set[str] = set()
    result: list[Scenario] = []
    for scenario in scenarios:
        if scenario.scenario_id not in seen:
            seen.add(scenario.scenario_id)
            result.append(scenario)
    return result


def _find_bot(sim: GameSimulator, role: str):
    sim.refresh_roles()
    return next((b for b in sim.bots if b.role == role and b.alive), None)


def _find_any_bot(sim: GameSimulator, role: str, *, alive: bool | None = None):
    sim.refresh_roles()
    for b in sim.bots:
        if b.role != role:
            continue
        if alive is not None and b.alive != alive:
            continue
        return b
    return None


def _dead_target_killer(target_role: str, actor_role: str) -> str:
    """Return a deterministic in-roster night killer for dead-target setup."""
    if target_role == "joker":
        return "joker_hunter"
    if target_role == "jack":
        return "sergeant"
    if target_role == "sergeant":
        return "jack"
    if target_role == "king":
        return "sergeant" if actor_role == "jack" else "jack"
    return "jack"


def _advance_round0(sim: GameSimulator, *, eliminate_role: str | None = None) -> None:
    """Resolve Round 0 deterministically, voting unanimously for one target."""
    state = sim.god_state()
    if state.get("phase") != "DAY" or state.get("round_number") != 0:
        raise SimulationError("Scenario setup expected Round 0 DAY")

    sim.api.post(
        f"/games/{sim.room_code}/god/day-vote/start-top-group",
        {"god_token": sim.god_token},
    )
    state = sim.god_state()
    candidates = list(state.get("day_vote", {}).get("legal_candidate_ids") or [])

    sim.refresh_roles()
    target_bot = _find_bot(sim, eliminate_role) if eliminate_role else None
    if target_bot is None:
        # Prefer a Villager filler, never the required actor/target.
        target_bot = next(
            (b for b in sim.living_bots() if b.team == "VILLAGER" and b.role not in set(sim.required_roles)),
            None,
        )
    if target_bot is None:
        target_bot = next((b for b in sim.living_bots() if b.role not in set(sim.required_roles)), None)
    if target_bot is None:
        raise SimulationError("Could not find a safe Round 0 vote target")

    if target_bot.player_id not in candidates:
        raise SimulationError(f"Round 0 target {target_bot.role} is not a legal vote candidate")

    for bot in sim.living_bots():
        sim.api.post(
            f"/games/{sim.room_code}/vote",
            {"reconnect_token": bot.token, "stage": "TOP_GROUP", "target_id": target_bot.player_id},
        )

    top = sim.api.post(
        f"/games/{sim.room_code}/god/day-vote/resolve-top-group",
        {"god_token": sim.god_token},
    )
    top_ids = list(top.get("top_group_ids") or [])
    if target_bot.player_id not in top_ids:
        raise SimulationError("Deterministic Round 0 vote did not put target in Top Group")

    sim.api.post(
        f"/games/{sim.room_code}/god/day-vote/start-final",
        {"god_token": sim.god_token},
    )
    for bot in sim.living_bots():
        sim.api.post(
            f"/games/{sim.room_code}/vote",
            {"reconnect_token": bot.token, "stage": "FINAL", "target_id": target_bot.player_id},
        )
    sim.api.post(
        f"/games/{sim.room_code}/god/day-vote/complete",
        {"god_token": sim.god_token, "stage": "FINAL"},
    )


def _submit_background_mafia_vote(sim: GameSimulator, *, excluded_ids: set[str] | None = None) -> None:
    """Submit a harmless collective Mafia vote required before Night resolves.

    Deterministic role scenarios must satisfy the real backend's Night
    preconditions without letting the background Mafia kill interfere with the
    actor/target pair being tested.  Prefer a neutral/filler target and never
    target the scenario actor or intended target.
    """
    excluded = set(excluded_ids or set())
    sim.refresh_roles()
    # Never let the harness background kill consume a role that the scenario
    # explicitly requires. This is especially important for Jester/King/etc.
    # where the setup phase itself must preserve the intended target state.
    excluded.update(b.player_id for b in sim.living_bots() if b.role in set(sim.required_roles))
    mafia = [b for b in sim.living_bots() if b.team == "GROUP_MAFIA"]
    if not mafia:
        raise SimulationError("No Group Mafia available for required background night vote")

    candidates = [
        b for b in sim.living_bots()
        if b.player_id not in excluded and b.team != "GROUP_MAFIA"
    ]
    target = next((b for b in candidates if b.role == "normal_villager"), None)
    if target is None:
        target = next((b for b in candidates if b.team == "NEUTRAL"), None)
    if target is None:
        target = next((b for b in candidates if b.role not in set(sim.required_roles)), None)
    if target is None:
        target = next((b for b in candidates), None)
    if target is None:
        raise SimulationError("Could not find safe target for background Mafia vote")

    for bot in mafia:
        sim.api.post(
            f"/games/{sim.room_code}/mafia-vote",
            {
                "reconnect_token": bot.token,
                "stage": "PRIMARY",
                "target_id": target.player_id,
            },
        )


def _resolve_empty_night_to_day(sim: GameSimulator) -> None:
    state = sim.god_state()
    if state.get("phase") != "NIGHT":
        raise SimulationError(f"Expected NIGHT, got {state.get('phase')}")
    _submit_background_mafia_vote(sim)
    sim.api.post(
        f"/games/{sim.room_code}/god/resolve-night",
        {"god_token": sim.god_token},
    )
    state = sim.god_state()
    if state.get("phase") == "NIGHT" and state.get("night_resolved"):
        sim.api.post(
            f"/games/{sim.room_code}/god/start-morning",
            {"god_token": sim.god_token},
        )
    state = sim.god_state()
    if state.get("phase") != "MORNING":
        raise SimulationError(f"Expected MORNING, got {state.get('phase')}")
    sim.api.post(
        f"/games/{sim.room_code}/god/start-victory-check",
        {"god_token": sim.god_token},
    )
    state = sim.god_state()
    if state.get("phase") == "VICTORY_CHECK":
        result = sim.api.post(
            f"/games/{sim.room_code}/god/resolve-victory-check",
            {"god_token": sim.god_token},
        )
        if result.get("outcome") != "CONTINUE":
            raise SimulationError(f"Scenario ended during setup: {result}")


def _submit_and_observe(sim: GameSimulator, scenario: Scenario) -> dict[str, Any]:
    actor = _find_bot(sim, scenario.actor)
    target = _find_any_bot(sim, scenario.target or "", alive=not scenario.dead_target)
    if actor is None:
        raise SimulationError(f"Actor role not alive: {scenario.actor}")
    if scenario.target and target is None:
        raise SimulationError(f"Target role not in expected alive/dead state: {scenario.target}")

    power, kind = (
        LIVING_TARGET_ACTIONS.get(scenario.actor)
        or DAY_LIVING_ACTIONS.get(scenario.actor)
        or DEAD_TARGET_ACTIONS.get(scenario.actor)
    )
    if power is None:
        raise SimulationError(f"No scenario power mapping for actor {scenario.actor}")

    target_id = target.player_id if target else None
    before = sim.god_state()
    before_alive = {p["player_id"]: p["alive"] for p in before.get("players", [])}

    accepted = None
    error = None
    response = None
    try:
        response = sim.api.post(
            f"/games/{sim.room_code}/action",
            {
                "reconnect_token": actor.token,
                "action_kind": kind,
                "power_id": power,
                "target_ids": [target_id] if target_id else [],
                "metadata": {},
            },
        )
        accepted = True
    except SimulationError as exc:
        accepted = False
        error = str(exc)

    # Day actions can resolve immediately on submission; night actions require
    # the God resolution endpoint.
    state_after_submit = sim.god_state()
    if state_after_submit.get("phase") == "NIGHT" and kind == "NIGHT_POWER":
        try:
            _submit_background_mafia_vote(
                sim,
                excluded_ids={pid for pid in (actor.player_id, target_id) if pid},
            )
            sim.api.post(
                f"/games/{sim.room_code}/god/resolve-night",
                {"god_token": sim.god_token},
            )
            state_after_submit = sim.god_state()
            if state_after_submit.get("phase") == "NIGHT" and state_after_submit.get("night_resolved"):
                sim.api.post(
                    f"/games/{sim.room_code}/god/start-morning",
                    {"god_token": sim.god_token},
                )
        except SimulationError as exc:
            error = f"{error}; night_resolution={exc}" if error else f"night_resolution={exc}"

    after = sim.god_state()
    after_alive = {p["player_id"]: p["alive"] for p in after.get("players", [])}
    target_died = bool(target_id and before_alive.get(target_id, True) and not after_alive.get(target_id, True))

    return {
        "accepted": accepted,
        "error": error,
        "response": response,
        "target_died": target_died,
        "phase_after": after.get("phase"),
        "round_after": after.get("round_number"),
        "actor_alive_after": next((p["alive"] for p in after.get("players", []) if p["player_id"] == actor.player_id), None),
        "players": after.get("players", []),
    }



def _advance_day_to_night(sim: GameSimulator) -> None:
    """Deterministically vote out a non-required filler on a normal DAY."""
    state = sim.god_state()
    if state.get("phase") != "DAY":
        raise SimulationError(f"Expected DAY, got {state.get('phase')}")
    sim.api.post(
        f"/games/{sim.room_code}/god/day-vote/start-top-group",
        {"god_token": sim.god_token},
    )
    state = sim.god_state()
    candidates = list(state.get("day_vote", {}).get("legal_candidate_ids") or [])
    required = set(sim.required_roles)
    sim.refresh_roles()
    filler = next((b for b in sim.living_bots() if b.role == "normal_villager" and b.player_id in candidates), None)
    if filler is None:
        filler = next((b for b in sim.living_bots() if b.role not in required and b.player_id in candidates), None)
    if filler is None:
        filler = next((b for b in sim.living_bots() if b.player_id in candidates), None)
    if filler is None:
        raise SimulationError("Could not find normal-day filler vote target")
    for bot in sim.living_bots():
        sim.api.post(
            f"/games/{sim.room_code}/vote",
            {"reconnect_token": bot.token, "stage": "TOP_GROUP", "target_id": filler.player_id},
        )
    top = sim.api.post(
        f"/games/{sim.room_code}/god/day-vote/resolve-top-group",
        {"god_token": sim.god_token},
    )
    if filler.player_id not in (top.get("top_group_ids") or []):
        raise SimulationError("Normal-day filler did not enter Top Group")
    sim.api.post(
        f"/games/{sim.room_code}/god/day-vote/start-final",
        {"god_token": sim.god_token},
    )
    for bot in sim.living_bots():
        sim.api.post(
            f"/games/{sim.room_code}/vote",
            {"reconnect_token": bot.token, "stage": "FINAL", "target_id": filler.player_id},
        )
    sim.api.post(
        f"/games/{sim.room_code}/god/day-vote/complete",
        {"god_token": sim.god_token, "stage": "FINAL"},
    )
    final_state = sim.god_state()
    if final_state.get("phase") != "NIGHT":
        raise SimulationError(f"Expected DAY filler vote to enter NIGHT, got {final_state.get('phase')}")


def _resolve_night_and_morning(sim: GameSimulator, *, excluded_ids: set[str] | None = None) -> dict[str, Any]:
    _submit_background_mafia_vote(sim, excluded_ids=excluded_ids)
    sim.api.post(
        f"/games/{sim.room_code}/god/resolve-night",
        {"god_token": sim.god_token},
    )
    state = sim.god_state()
    if state.get("phase") == "NIGHT" and state.get("night_resolved"):
        sim.api.post(
            f"/games/{sim.room_code}/god/start-morning",
            {"god_token": sim.god_token},
        )
    return sim.god_state()


def _resolve_morning_victory_continue(sim: GameSimulator) -> dict[str, Any]:
    state = sim.god_state()
    if state.get("phase") != "MORNING":
        raise SimulationError(f"Expected MORNING, got {state.get('phase')}")
    sim.api.post(
        f"/games/{sim.room_code}/god/start-victory-check",
        {"god_token": sim.god_token},
    )
    state = sim.god_state()
    if state.get("phase") != "VICTORY_CHECK":
        return state
    result = sim.api.post(
        f"/games/{sim.room_code}/god/resolve-victory-check",
        {"god_token": sim.god_token},
    )
    if result.get("outcome") != "CONTINUE":
        raise SimulationError(f"Scenario reached GAME_OVER during intermediate setup: {result}")
    return sim.god_state()


def _submit_group_kill_target_id(sim: GameSimulator, target_id: str, *, excluded_ids: set[str] | None = None) -> list[str]:
    """Submit the real collective Mafia kill against an exact player id.

    Focused Corruptor scenarios must keep the corrupted player's identity even
    if corruption changes or exposes role state; resolving the target by role
    after the corruption can accidentally select a different player.
    """
    sim.refresh_roles()
    target = next((b for b in sim.living_bots() if b.player_id == target_id), None)
    if target is None:
        raise SimulationError(f"Group-kill target is not alive: {target_id}")
    excluded = set(excluded_ids or set())
    mafia = [b for b in sim.living_bots() if b.team == "GROUP_MAFIA"]
    if not mafia:
        raise SimulationError("No Group Mafia available for group-kill scenario")
    errors = []
    for bot in mafia:
        try:
            sim.api.post(
                f"/games/{sim.room_code}/mafia-vote",
                {"reconnect_token": bot.token, "stage": "PRIMARY", "target_id": target.player_id},
            )
        except SimulationError as exc:
            errors.append(str(exc))
    if errors:
        raise SimulationError(f"Group Mafia vote submission failed: {errors}")
    _resolve_night_and_morning(sim, excluded_ids=excluded | {target.player_id})
    return [p["player_id"] for p in sim.god_state().get("players", []) if p.get("alive")]


def _submit_group_kill(sim: GameSimulator, target_role: str) -> list[str]:
    sim.refresh_roles()
    target = _find_bot(sim, target_role)
    if target is None:
        raise SimulationError(f"Group-kill target not alive: {target_role}")
    mafia = [b for b in sim.living_bots() if b.team == "GROUP_MAFIA"]
    if not mafia:
        raise SimulationError("No Group Mafia available for group-kill scenario")
    errors = []
    for bot in mafia:
        try:
            sim.api.post(
                f"/games/{sim.room_code}/mafia-vote",
                {
                    "reconnect_token": bot.token,
                    "stage": "PRIMARY",
                    "target_id": target.player_id,
                },
            )
        except SimulationError as exc:
            errors.append(str(exc))
    if errors:
        raise SimulationError(f"Group Mafia vote submission failed: {errors}")
    _resolve_night_and_morning(sim)
    return [p["player_id"] for p in sim.god_state().get("players", []) if p.get("alive")]


def _run_focused_group_or_chain(sim: GameSimulator, scenario: Scenario) -> dict[str, Any]:
    """Run focused multi-actor death-chain scenarios."""
    if scenario.variant in {"granny_group", "jester_group", "joker_group"}:
        target_role = scenario.target or ""
        before = sim.god_state()
        before_mafia = [p["player_id"] for p in before["players"] if p.get("alive") and p.get("team") == "GROUP_MAFIA"]
        _submit_group_kill(sim, target_role)
        after = sim.god_state()
        target = next(p for p in after["players"] if p["player_id"] == _find_any_bot(sim, target_role, alive=None).player_id)
        after_mafia = [p["player_id"] for p in after["players"] if p.get("alive") and p.get("team") == "GROUP_MAFIA"]
        return {
            "target_alive": target.get("alive"),
            "target_role_after": target.get("current_role"),
            "mafia_alive_before": len(before_mafia),
            "mafia_alive_after": len(after_mafia),
            "mafia_sacrifice_count": len(before_mafia) - len(after_mafia),
            "players": after.get("players", []),
        }

    if scenario.variant == "rogue_transfer":
        corruptor = _find_bot(sim, "corruptor")
        rogue = _find_bot(sim, "rogue")
        cop = _find_bot(sim, "cop")
        if not corruptor or not rogue or not cop:
            raise SimulationError("Rogue transfer participants missing")
        sim.api.post(
            f"/games/{sim.room_code}/action",
            {
                "reconnect_token": corruptor.token,
                "action_kind": "NIGHT_POWER",
                "power_id": "corrupt",
                "target_ids": [cop.player_id],
                "metadata": {},
            },
        )
        _submit_group_kill_target_id(sim, rogue.player_id)
        first = sim.god_state()
        rogue_after_first = next(p for p in first["players"] if p["player_id"] == rogue.player_id)
        # Advance the resulting day without touching required roles.
        _resolve_morning_victory_continue(sim)
        _advance_day_to_night(sim)
        _submit_group_kill_target_id(sim, rogue.player_id)
        second = sim.god_state()
        return {
            "rogue_alive_after_first": rogue_after_first.get("alive"),
            "rogue_after_first": rogue_after_first,
            "rogue_alive_after_second": next(p for p in second["players"] if p["player_id"] == rogue.player_id).get("alive"),
            "corruptor_alive_after_second": next(p for p in second["players"] if p["player_id"] == corruptor.player_id).get("alive"),
            "players": second.get("players", []),
        }

    if scenario.variant == "retarget_after_target_death":
        corruptor = _find_bot(sim, "corruptor")
        cop = _find_bot(sim, "cop")
        rogue = _find_bot(sim, "rogue")
        if not corruptor or not cop or not rogue:
            raise SimulationError("Corruptor retarget participants missing")
        sim.api.post(
            f"/games/{sim.room_code}/action",
            {
                "reconnect_token": corruptor.token,
                "action_kind": "NIGHT_POWER",
                "power_id": "corrupt",
                "target_ids": [cop.player_id],
                "metadata": {},
            },
        )
        _submit_group_kill_target_id(sim, cop.player_id)
        first = sim.god_state()
        if next(p for p in first["players"] if p["player_id"] == cop.player_id).get("alive"):
            raise SimulationError("Corruptor retarget setup did not kill first corrupted target")
        _resolve_morning_victory_continue(sim)
        _advance_day_to_night(sim)
        response = sim.api.post(
            f"/games/{sim.room_code}/action",
            {
                "reconnect_token": corruptor.token,
                "action_kind": "NIGHT_POWER",
                "power_id": "corrupt",
                "target_ids": [rogue.player_id],
                "metadata": {},
            },
        )
        _resolve_night_and_morning(sim)
        after = sim.god_state()
        return {"retarget_response": response, "rogue_alive": next(p for p in after["players"] if p["player_id"] == rogue.player_id).get("alive"), "players": after.get("players", [])}

    if scenario.variant == "corruptor_death_chain":
        corruptor = _find_bot(sim, "corruptor")
        cop = _find_bot(sim, "cop")
        if not corruptor or not cop:
            raise SimulationError("Corruptor death-chain participants missing")
        sim.api.post(
            f"/games/{sim.room_code}/action",
            {
                "reconnect_token": corruptor.token,
                "action_kind": "NIGHT_POWER",
                "power_id": "corrupt",
                "target_ids": [cop.player_id],
                "metadata": {},
            },
        )
        _submit_group_kill(sim, "corruptor")
        after = sim.god_state()
        return {
            "corruptor_alive": next(p for p in after["players"] if p["player_id"] == corruptor.player_id).get("alive"),
            "cop_alive": next(p for p in after["players"] if p["player_id"] == cop.player_id).get("alive"),
            "players": after.get("players", []),
        }

    raise SimulationError(f"Unknown focused variant: {scenario.variant}")

def _classify(scenario: Scenario, observation: dict[str, Any]) -> tuple[str, str]:
    if observation.get("error") and observation.get("error").startswith("night_resolution="):
        return "FAIL", "Night resolution failed"
    expected = scenario.expected
    accepted = observation.get("accepted")
    target_died = observation.get("target_died")

    if expected == "observe":
        return "OBSERVED", "No hard expected outcome; captured backend behavior"
    if expected == "reject":
        return ("PASS", "Action rejected as required") if not accepted else ("FAIL", "Action was accepted but rejection was required")
    if expected == "reject_or_consume":
        # For Corruptor -> King, the request may be accepted into resolution
        # because the documented rule is consumption/nullification rather than
        # ordinary rejection. The report therefore requires no death and records
        # the authoritative post-state for manual verification.
        if scenario.actor == "corruptor" and scenario.target == "king":
            return ("PASS", "No corruption/death; inspect power-consumed state") if not target_died else ("FAIL", "King died during Corruptor exception scenario")
        return ("PASS", "Backend rejected exception target") if not accepted else ("OBSERVED", "Accepted; inspect resulting state")
    if expected == "survival_or_success":
        if scenario.target == "joker" and scenario.actor != "joker_hunter":
            return ("PASS", "Joker survived ordinary kill attempt") if not target_died else ("FAIL", "Joker died to non-Joker-Hunter night kill")
        if scenario.actor in {"jack", "sergeant"} and scenario.target == "king":
            return ("PASS", "King died to documented Jack/Sergeant night kill") if target_died else ("FAIL", "King survived Jack/Sergeant kill")
    if expected == "success":
        return ("PASS", "Target died") if target_died else ("FAIL", "Expected successful elimination did not kill target")
    if expected == "reject_or_survive":
        return ("PASS", "Target survived") if not target_died else ("FAIL", "Target died despite documented immunity")
    if expected == "survive":
        return ("PASS", "Target survived") if not target_died else ("FAIL", "Target died")
    return "OBSERVED", "Captured backend behavior"


def run_scenario(scenario: Scenario, *, base_url: str, seed: int, log_dir: Path, quiet: bool) -> dict[str, Any]:
    required = list(dict.fromkeys(scenario.required_roles))
    include_jester = "jester" in required
    config = _smallest_config(required, dead_target_role=scenario.target if scenario.dead_target else None)

    logger = SimulationLogger(log_dir, game_id_hint=scenario.scenario_id[:60])
    logger.write(
        "=== Scenario started ===",
        event="scenario_started",
        data={"scenario": asdict(scenario), "config": config, "seed": seed, "version": SCENARIO_VERSION},
    )

    sim = GameSimulator(
        ApiClient(base_url),
        seed=seed,
        verbose=not quiet,
        configuration=config,
        include_jester=include_jester,
        required_roles=required,
        logger=logger,
    )

    result: dict[str, Any] = {
        "scenario": asdict(scenario),
        "status": "FAILED",
        "classification": "FAIL",
        "error": None,
        "report": None,
    }

    try:
        sim.create_game()
        sim.join_players()
        sim.setup_roles()
        sim.assert_selected_roster()
        sim.assert_information_integrity()
        sim.assert_assassin_roster()

        # Ensure required roles are present and capture the actual assignment.
        sim.refresh_roles()
        missing = [r for r in required if _find_bot(sim, r) is None]
        if missing:
            raise SimulationError(f"Required roles missing after assignment: {missing}")

        # Scenario setup deliberately bypasses the normal Round-0 vote.  The
        # deterministic harness is testing a specific role interaction, not
        # the random Day-0 voting policy.  Going directly to Night 0 keeps the
        # target/actor alive and avoids an unrelated victory check ending the
        # game before the requested interaction can run.
        sim.api.post(
            f"/games/{sim.room_code}/god/start-night",
            {"god_token": sim.god_token},
        )

        if scenario.dead_target:
            # Create the required dead Villager state through the real night
            # engine.  The helper is selected deterministically and is itself
            # added to the required roster so the scenario cannot depend on a
            # randomly selected killer.
            helper_role = _dead_target_killer(scenario.target or "", scenario.actor)
            helper = _find_bot(sim, helper_role)
            target = _find_bot(sim, scenario.target or "")
            if helper is None or target is None:
                raise SimulationError(
                    f"Dead-target setup participants missing: helper={helper_role} target={scenario.target}"
                )
            power = "kill_joker" if helper_role == "joker_hunter" else (
                "sergeant_kill" if helper_role == "sergeant" else "jack_kill"
            )
            sim.api.post(
                f"/games/{sim.room_code}/action",
                {
                    "reconnect_token": helper.token,
                    "action_kind": "NIGHT_POWER",
                    "power_id": power,
                    "target_ids": [target.player_id],
                    "metadata": {},
                },
            )
            _resolve_night_and_morning(
                sim,
                excluded_ids={helper.player_id, target.player_id},
            )
            if not _find_any_bot(sim, scenario.target or "", alive=False):
                raise SimulationError("Dead-target setup did not produce a dead target")
            _resolve_morning_victory_continue(sim)
            if scenario.actor == "doppelganger":
                _advance_day_to_night(sim)

        # Day actions require Round 1 DAY.  Night actions can use Night 0.
        elif scenario.actor in DAY_LIVING_ACTIONS or scenario.actor == "witch":
            _resolve_empty_night_to_day(sim)

        if scenario.actor == "witch":
            # Target must be dead non-Mafia; the matrix only uses fixed
            # Villager targets, so this is valid.
            pass

        # Protection-order scenario: explicitly submit protector and killer in
        # both possible submission orders, then resolve once.
        if scenario.family == "focused_death_chain":
            observation = _run_focused_group_or_chain(sim, scenario)
            classification = "OBSERVED"
            reason = "Focused multi-actor death chain executed; compare authoritative resulting state against rulebook"
        elif scenario.family == "focused_protection" and scenario.variant == "protection":
            observation = None
            # Reuse the exact protection-order mechanism with Secret Service
            # explicitly as the protector.
            actor = _find_bot(sim, "sergeant")
            target = _find_bot(sim, "cop")
            protector = _find_bot(sim, "secret_service")
            if not actor or not target or not protector:
                raise SimulationError("Secret Service protection participants missing")
            sim.api.post(
                f"/games/{sim.room_code}/action",
                {
                    "reconnect_token": protector.token,
                    "action_kind": "NIGHT_POWER",
                    "power_id": "protect",
                    "target_ids": [target.player_id],
                    "metadata": {},
                },
            )
            sim.api.post(
                f"/games/{sim.room_code}/action",
                {
                    "reconnect_token": actor.token,
                    "action_kind": "NIGHT_POWER",
                    "power_id": "sergeant_kill",
                    "target_ids": [target.player_id],
                    "metadata": {},
                },
            )
            _submit_background_mafia_vote(
                sim,
                excluded_ids={actor.player_id, target.player_id, protector.player_id},
            )
            sim.api.post(
                f"/games/{sim.room_code}/god/resolve-night",
                {"god_token": sim.god_token},
            )
            state = sim.god_state()
            if state.get("phase") == "NIGHT" and state.get("night_resolved"):
                sim.api.post(
                    f"/games/{sim.room_code}/god/start-morning",
                    {"god_token": sim.god_token},
                )
            after = sim.god_state()
            observation = {
                "target_alive": next(p["alive"] for p in after["players"] if p["player_id"] == target.player_id),
                "players": after.get("players", []),
            }
            classification = "OBSERVED"
            reason = "Secret Service protection submitted before solo kill; inspect target survival and killer consequence"
        elif scenario.family == "protection_order":
            actor = _find_bot(sim, scenario.actor)
            target = _find_bot(sim, scenario.target)
            protector = _find_bot(sim, scenario.protection_role or "doctor")
            if not actor or not target or not protector:
                raise SimulationError("Protection scenario participants missing")

            actions = []
            if scenario.order == "protection_first":
                actions = [
                    (protector, "protect", "NIGHT_POWER", target),
                    (actor, "jack_kill" if scenario.actor == "jack" else ("sergeant_kill" if scenario.actor == "sergeant" else "assassin_kill"), "NIGHT_POWER", target),
                ]
            else:
                actions = [
                    (actor, "jack_kill" if scenario.actor == "jack" else ("sergeant_kill" if scenario.actor == "sergeant" else "assassin_kill"), "NIGHT_POWER", target),
                    (protector, "protect", "NIGHT_POWER", target),
                ]
            action_errors = []
            for owner, power, kind, victim in actions:
                try:
                    sim.api.post(
                        f"/games/{sim.room_code}/action",
                        {
                            "reconnect_token": owner.token,
                            "action_kind": kind,
                            "power_id": power,
                            "target_ids": [victim.player_id],
                            "metadata": {},
                        },
                    )
                except SimulationError as exc:
                    action_errors.append(str(exc))
            _submit_background_mafia_vote(
                sim,
                excluded_ids={actor.player_id, target.player_id, protector.player_id},
            )
            sim.api.post(
                f"/games/{sim.room_code}/god/resolve-night",
                {"god_token": sim.god_token},
            )
            state = sim.god_state()
            if state.get("phase") == "NIGHT" and state.get("night_resolved"):
                sim.api.post(
                    f"/games/{sim.room_code}/god/start-morning",
                    {"god_token": sim.god_token},
                )
            after = sim.god_state()
            target_alive = next((p["alive"] for p in after.get("players", []) if p["player_id"] == target.player_id), None)
            observation = {
                "accepted": not action_errors,
                "errors": action_errors,
                "target_alive": target_alive,
                "phase_after": after.get("phase"),
                "players": after.get("players", []),
            }
            classification = "OBSERVED"
            reason = "Protection/kill order executed; compare target survival and killer consequence against rulebook"
        else:
            observation = _submit_and_observe(sim, scenario)
            classification, reason = _classify(scenario, observation)

        result.update({
            "status": "COMPLETED",
            "classification": classification,
            "reason": reason,
            "observation": observation,
            "room_code": sim.room_code,
            "selected_roles": sim.selected_roles,
        })
        logger.write("=== Scenario finished ===", event="scenario_finished", data=result)
        logger.write_report(result)
        return result
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        logger.write(result["error"], level="ERROR", event="scenario_failed", data=result)
        logger.write_report(result)
        return result


def run_scenarios(args) -> int:
    manifest = build_manifest()
    manifest_path = Path(args.log_dir) / f"scenario_manifest_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps(
            {
                "version": SCENARIO_VERSION,
                "fixed_roster": list(SIMULATION_ROSTER),
                "scenario_count": len(manifest),
                "scenarios": [asdict(s) for s in manifest],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    selected = manifest[: args.limit] if args.limit else manifest
    print(f"Scenario manifest: {manifest_path}")
    print(f"Fixed roster: {len(SIMULATION_ROSTER)} roles")
    print(f"Scenarios generated: {len(manifest)}; running: {len(selected)}")

    results = []
    failed = 0
    passed = 0
    observed = 0
    skipped = 0

    for index, scenario in enumerate(selected, 1):
        print(f"[{index}/{len(selected)}] {scenario.scenario_id}", flush=True)
        result = run_scenario(
            scenario,
            base_url=args.base_url,
            seed=args.seed + index,
            log_dir=Path(args.log_dir),
            quiet=args.quiet,
        )
        results.append(result)
        classification = result.get("classification")
        if classification == "PASS":
            passed += 1
        elif classification == "OBSERVED":
            observed += 1
        elif classification == "SKIPPED":
            skipped += 1
        else:
            failed += 1

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    report_path = Path(args.log_dir) / f"scenario_suite_{stamp}_report.json"
    report = {
        "version": SCENARIO_VERSION,
        "fixed_roster": list(SIMULATION_ROSTER),
        "manifest_count": len(manifest),
        "requested_count": len(selected),
        "completed": len(results) - failed,
        "failed": failed,
        "passed": passed,
        "observed": observed,
        "skipped": skipped,
        "results": results,
    }
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")

    print("\n=== SCENARIO SUITE SUMMARY ===")
    print(f"manifest={len(manifest)} requested={len(selected)} completed={report['completed']} passed={passed} observed={observed} failed={failed} skipped={skipped}")
    print(f"Report: {report_path}")
    return 1 if failed and args.fail_on_error else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Run deterministic MafiaMadness rule-interaction scenarios using only the fixed Stage 1 roster.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--seed", type=int, default=20260924)
    parser.add_argument("--limit", type=int, default=0, help="Run only the first N generated scenarios; 0 = all")
    parser.add_argument("--log-dir", default="simulation/logs")
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("--fail-on-error", action="store_true")
    args = parser.parse_args()
    return run_scenarios(args)


if __name__ == "__main__":
    raise SystemExit(main())
