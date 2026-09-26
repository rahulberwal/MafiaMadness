from __future__ import annotations

import argparse
import json
import random
import sys
import time
from datetime import datetime, timezone
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from simulation.roster import (
    SIMULATION_ROSTER,
    STARTING_CONFIGURATIONS,
    choose_composition,
)

ROLE_POWER_KIND: dict[str, str] = {
    "check_alignment": "NIGHT_POWER",
    "inspect_true_role": "NIGHT_POWER",
    "check_joker": "NIGHT_POWER",
    "protect": "NIGHT_POWER",
    "bodyguard_protect": "NIGHT_POWER",
    "frame": "NIGHT_POWER",
    "mute": "NIGHT_POWER",
    "copy_dead_group_mafia": "NIGHT_POWER",
    "copy_dead_villager": "NIGHT_POWER",
    "assassin_kill": "NIGHT_POWER",
    "jack_kill": "NIGHT_POWER",
    "sergeant_kill": "NIGHT_POWER",
    "resurrect": "DAY_POWER",
    "reveal_role": "DAY_POWER",
    "king_elimination": "KING_ELIMINATION",
}


class SimulationError(RuntimeError):
    pass


class SimulationLogger:
    """Dual human-readable + JSONL logger for replay/debugging simulations."""

    def __init__(self, log_dir: Path, *, game_id_hint: str = "pending"):
        log_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        self.text_path = log_dir / f"simulation_{stamp}_{game_id_hint}.log"
        self.jsonl_path = log_dir / f"simulation_{stamp}_{game_id_hint}.jsonl"
        self.report_path = log_dir / f"simulation_{stamp}_{game_id_hint}_report.json"

    @staticmethod
    def _stamp() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="milliseconds")

    def write(self, message: str, *, level: str = "INFO", event: str = "log", data: dict[str, Any] | None = None):
        line = f"{self._stamp()} [{level}] {message}"
        with self.text_path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
        record = {"timestamp": self._stamp(), "level": level, "event": event, "message": message}
        if data is not None:
            record["data"] = data
        with self.jsonl_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")

    def write_report(self, report: dict[str, Any]):
        self.report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")


class ApiClient:
    def __init__(self, base_url: str, timeout: float = 10.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def request(self, method: str, path: str, payload: dict[str, Any] | None = None,
                query: dict[str, Any] | None = None) -> dict[str, Any]:
        url = self.base_url + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            try:
                detail = json.loads(body)
            except Exception:
                detail = body
            raise SimulationError(f"HTTP {exc.code} {method} {path}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise SimulationError(f"Cannot reach backend at {self.base_url}: {exc}") from exc

    def get(self, path: str, query: dict[str, Any] | None = None):
        return self.request("GET", path, query=query)

    def post(self, path: str, payload: dict[str, Any]):
        return self.request("POST", path, payload=payload)


@dataclass
class Bot:
    name: str
    player_id: str
    token: str
    role: str | None = None
    team: str | None = None
    alive: bool = True
    acted_rounds: set[tuple[int, str]] = field(default_factory=set)


@dataclass
class SimulationReport:
    game_id: str
    room_code: str
    winner: str | None = None
    rounds: int = 0
    events: int = 0
    actions: int = 0
    invalid_actions: int = 0
    assertions: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    role_action_counts: dict[str, int] = field(default_factory=dict)


class GameSimulator:
    """Drive a real running MafiaMadness backend through its REST API."""

    def __init__(self, api: ApiClient, *, seed: int = 20260924, verbose: bool = True, configuration=None, include_jester=None, required_roles: list[str] | None = None, logger: SimulationLogger | None = None):
        self.api = api
        self.random = random.Random(seed)
        self.verbose = verbose
        self.bots: list[Bot] = []
        self.god_token = ""
        self.room_code = ""
        self.report: SimulationReport | None = None
        self._last_phase: tuple[int, str] | None = None
        self.configuration = configuration
        self.include_jester = include_jester
        self.required_roles = list(required_roles or [])
        self.logger = logger
        self.step = 0
        self.selected_roles: list[str] = []
        self.starting_mafia_count = 0
        self.starting_villager_count = 0
        self.neutral_role_ids: list[str] = []

    def log(self, message: str, *, level: str = "INFO", event: str = "log", data: dict[str, Any] | None = None):
        if self.verbose:
            print(message, flush=True)
        if self.logger:
            self.logger.write(message, level=level, event=event, data=data)

    def log_state(self, label: str, state: dict[str, Any]):
        # Never log authentication tokens. God state is intentionally used for
        # debugging because this is a God-authorized simulation harness.
        if self.logger:
            self.logger.write(
                label,
                event="state_snapshot",
                data={
                    "phase": state.get("phase"),
                    "round_number": state.get("round_number"),
                    "status": state.get("status"),
                    "night_resolved": state.get("night_resolved"),
                    "day_result_pending": state.get("day_result_pending"),
                    "players": state.get("players", []),
                    "day_vote": state.get("day_vote"),
                    "day_interruption": state.get("day_interruption"),
                },
            )

    def create_game(self):
        # Choose the composition BEFORE joining players.  The previous version
        # joined zero players because the required player count was not known
        # until setup_roles() ran.
        (
            self.starting_mafia_count,
            self.starting_villager_count,
            self.neutral_role_ids,
            self.selected_roles,
        ) = choose_composition(
            self.random,
            configuration=self.configuration,
            include_jester=self.include_jester,
            required_roles=self.required_roles,
        )
        self.configuration = (self.starting_mafia_count, self.starting_villager_count)

        response = self.api.post("/games", {"mode": "extended"})
        self.room_code = response["room_code"]
        self.god_token = response["god_token"]
        self.report = SimulationReport(response["id"], self.room_code)
        self.log(f"[LOBBY] Game {self.room_code} created", event="game_created", data={"game_id": response["id"], "room_code": self.room_code})
        self.log(
            f"[ROSTER] ratio={self.starting_mafia_count}:{self.starting_villager_count} "
            f"neutral={self.neutral_role_ids or 'none'}; "
            f"{len(self.selected_roles)} players required"
        )

    def join_players(self):
        player_count = self.starting_mafia_count + self.starting_villager_count + len(self.neutral_role_ids)
        for index in range(player_count):
            name = f"Sim-{index + 1:02d}"
            response = self.api.post(
                f"/games/{self.room_code}/join",
                {"display_name": name},
            )
            self.bots.append(Bot(name, response["player_id"], response["reconnect_token"]))
        self.log(f"[LOBBY] {len(self.bots)} automated players connected", event="players_joined", data={"count": len(self.bots), "players": [{"name": b.name, "player_id": b.player_id} for b in self.bots]})

    def god_state(self) -> dict[str, Any]:
        return self.api.get(
            f"/games/{self.room_code}/god/state",
            {"god_token": self.god_token},
        )

    def bot_state(self, bot: Bot) -> dict[str, Any]:
        return self.api.get(
            f"/games/{self.room_code}/state",
            {"reconnect_token": bot.token},
        )

    def setup_roles(self):
        # Composition and role selection are already finalized in create_game().
        expected_player_count = self.starting_mafia_count + self.starting_villager_count + len(self.neutral_role_ids)
        if len(self.bots) != expected_player_count:
            raise SimulationError(
                f"Internal roster mismatch: {len(self.bots)} players for "
                f"{self.starting_mafia_count}:{self.starting_villager_count} + {len(self.neutral_role_ids)} neutral"
            )
        self.api.post(
            f"/games/{self.room_code}/god/start-role-assignment",
            {"god_token": self.god_token},
        )
        assignments = [
            {"player_id": bot.player_id, "role_id": role}
            for bot, role in zip(self.bots, self.selected_roles)
        ]
        self.api.post(
            f"/games/{self.room_code}/god/setup-roles",
            {"god_token": self.god_token, "assignments": assignments},
        )
        self.refresh_roles()
        self.log(
            f"[SETUP] ratio={self.starting_mafia_count}:{self.starting_villager_count} "
            f"neutral={self.neutral_role_ids or 'none'}; {len(self.selected_roles)} roles assigned; Round 0 Day started"
        )
        for bot in self.bots:
            self.log(f"  {bot.name:8s} -> {bot.role}", event="role_assigned", data={"player": bot.name, "player_id": bot.player_id, "role": bot.role, "team": bot.team})

    def refresh_roles(self):
        state = self.god_state()
        by_id = {p["player_id"]: p for p in state["players"]}
        for bot in self.bots:
            p = by_id[bot.player_id]
            bot.role = p.get("current_role")
            bot.team = p.get("team")
            bot.alive = bool(p.get("alive"))

    def living_bots(self) -> list[Bot]:
        return [b for b in self.bots if b.alive]

    def choose_target(self, bot: Bot, *, allow_dead: bool = False,
                      enemy_only: bool = False) -> str | None:
        candidates = []
        for other in self.bots:
            if other.player_id == bot.player_id:
                continue
            if not other.alive and not allow_dead:
                continue
            if enemy_only and other.team == bot.team:
                continue
            candidates.append(other)
        if not candidates:
            return None
        return self.random.choice(candidates).player_id

    def choose_dead_target(self, bot: Bot, *, villager_only: bool = False,
                           mafia_only: bool = False) -> str | None:
        state = self.god_state()
        candidates = []
        for p in state["players"]:
            if p["player_id"] == bot.player_id or p["alive"]:
                continue
            if villager_only and p.get("current_alignment") != "VILLAGER":
                continue
            if mafia_only and p.get("team") != "GROUP_MAFIA":
                continue
            candidates.append(p["player_id"])
        return self.random.choice(candidates) if candidates else None

    def submit_action(self, bot: Bot, action_kind: str, power_id: str,
                      target_ids: list[str]):
        try:
            self.api.post(
                f"/games/{self.room_code}/action",
                {
                    "reconnect_token": bot.token,
                    "action_kind": action_kind,
                    "power_id": power_id,
                    "target_ids": target_ids,
                    "metadata": {},
                },
            )
            self.report.actions += 1
            self.report.role_action_counts[bot.role or "unknown"] = self.report.role_action_counts.get(bot.role or "unknown", 0) + 1
            self.log(
                f"[ACTION ACCEPTED] {bot.name} role={bot.role} kind={action_kind} power={power_id} target={target_ids}",
                event="action_accepted",
                data={"player": bot.name, "player_id": bot.player_id, "role": bot.role, "action_kind": action_kind, "power_id": power_id, "target_ids": target_ids},
            )
            return True
        except SimulationError as exc:
            # A bot should never silently turn a rejected action into success.
            # Keep the simulation running when a legal strategy choice becomes
            # impossible because another action changed the state first.
            self.report.invalid_actions += 1
            self.report.warnings.append(str(exc))
            self.log(f"[ACTION REJECTED] {bot.name} role={bot.role} power={power_id}: {exc}", level="WARN", event="action_rejected", data={"player": bot.name, "player_id": bot.player_id, "role": bot.role, "power_id": power_id, "target_ids": target_ids, "error": str(exc)})
            return False

    def play_night(self, state: dict[str, Any]):
        self.refresh_roles()
        living = self.living_bots()
        if not living:
            return

        # Group Mafia collective vote. Each living Group Mafia member submits
        # independently; the backend resolves the collective target.
        mafia = [b for b in living if b.team == "GROUP_MAFIA"]
        non_mafia = [b for b in living if b.team != "GROUP_MAFIA"]
        if mafia and non_mafia:
            target = self.random.choice(non_mafia).player_id
            for bot in mafia:
                try:
                    self.api.post(
                        f"/games/{self.room_code}/mafia-vote",
                        {
                            "reconnect_token": bot.token,
                            "stage": "PRIMARY",
                            "target_id": target,
                        },
                    )
                    self.log(f"[MAFIA VOTE] {bot.name} -> {target}", event="mafia_vote", data={"player_id": bot.player_id, "target_id": target})
                except SimulationError as exc:
                    self.report.warnings.append(str(exc))
                    self.log(f"[MAFIA VOTE REJECTED] {bot.name}: {exc}", level="WARN", event="mafia_vote_rejected")

        self.log("[NIGHT] Submitted role powers; resolving night", event="night_resolve_requested")
        for bot in living:
            role = bot.role
            if not role:
                continue
            power = None
            target = None
            kind = None

            # Deliberately conservative power policy: exercise the role's
            # meaningful power without firing every exotic control mechanic.
            if role == "cop":
                power, kind = "check_alignment", "NIGHT_POWER"
                target = self.choose_target(bot, enemy_only=False)
            elif role == "doctor":
                power, kind = "protect", "NIGHT_POWER"
                target = self.random.choice(living).player_id
            elif role == "bodyguard":
                power, kind = "bodyguard_protect", "NIGHT_POWER"
                target = self.random.choice(living).player_id
            elif role == "sergeant":
                power, kind = "sergeant_kill", "NIGHT_POWER"
                target = self.choose_target(bot, enemy_only=True)
            elif role == "jack":
                power, kind = "check_alignment", "NIGHT_POWER"
                target = self.choose_target(bot)
            elif role == "diva":
                power, kind = "inspect_true_role", "NIGHT_POWER"
                target = self.choose_target(bot)
            elif role == "cat":
                power, kind = "mute", "NIGHT_POWER"
                target = self.choose_target(bot, enemy_only=True)
            elif role == "brainwasher":
                power, kind = "brainwash", "NIGHT_POWER"
                target = self.choose_target(bot, enemy_only=True)
            elif role == "corruptor":
                power, kind = "corrupt", "NIGHT_POWER"
                target = self.choose_target(bot, enemy_only=True)
            elif role == "alcoholic":
                power, kind = "role_block", "NIGHT_POWER"
                target = self.choose_target(bot)
            elif role == "hypnotist":
                power, kind = "force_role_reveal", "NIGHT_POWER"
                target = self.choose_target(bot)
            elif role == "joker_hunter":
                power, kind = "kill_joker", "NIGHT_POWER"
                target = next((b.player_id for b in living if b.role == "joker"), None)
            elif role == "framer":
                power, kind = "frame", "NIGHT_POWER"
                target = self.choose_target(bot, enemy_only=True)
            elif role == "assassin":
                power, kind = "assassin_kill", "NIGHT_POWER"
                target = self.choose_target(bot, enemy_only=True)
            elif role == "doppelganger":
                dead_villager = self.choose_dead_target(bot, villager_only=True)
                if dead_villager:
                    power, kind, target = "copy_dead_villager", "NIGHT_POWER", dead_villager
            elif role == "shapeshifter":
                dead_mafia = self.choose_dead_target(bot, mafia_only=True)
                if dead_mafia:
                    power, kind, target = "copy_dead_group_mafia", "NIGHT_POWER", dead_mafia
            elif role == "granny":
                # Passive role: nothing to submit.
                pass

            if power and target:
                key = (state["round_number"], power)
                if key not in bot.acted_rounds:
                    if self.submit_action(bot, kind, power, [target]):
                        bot.acted_rounds.add(key)

        # Resolve the entire night through the actual God endpoint. Preserve
        # enough authoritative context to diagnose backend HTTP 500 errors.
        try:
            self.api.post(
                f"/games/{self.room_code}/god/resolve-night",
                {"god_token": self.god_token},
            )
        except SimulationError as exc:
            diagnostic = {"error": str(exc), "phase": None, "round": None, "living": [], "history_tail": []}
            try:
                current = self.god_state()
                diagnostic["phase"] = current.get("phase")
                diagnostic["round"] = current.get("round_number")
                diagnostic["living"] = [
                    {"player_id": p.get("player_id"), "role": p.get("current_role"), "team": p.get("team")}
                    for p in current.get("players", []) if p.get("alive")
                ]
                history = self.api.get(f"/games/{self.room_code}/history", {"god_token": self.god_token})
                rounds = history.get("rounds", [])
                diagnostic["history_tail"] = rounds[-1:] if rounds else []
            except Exception as diag_exc:
                diagnostic["diagnostic_error"] = str(diag_exc)
            self.log("[NIGHT] Night resolution failed; diagnostic snapshot captured", level="ERROR", event="night_resolution_failed", data=diagnostic)
            raise
        # Night resolution intentionally leaves the lifecycle in NIGHT until
        # God starts Morning. The simulator performs that God transition.
        current = self.god_state()
        if current["phase"] == "NIGHT" and current.get("night_resolved"):
            self.api.post(
                f"/games/{self.room_code}/god/start-morning",
                {"god_token": self.god_token},
            )
        self.log("[NIGHT] Resolved -> Morning")

    def play_day_powers(self, state: dict[str, Any]):
        self.refresh_roles()
        living = self.living_bots()
        dead = [b for b in self.bots if not b.alive]
        round_number = state["round_number"]

        for bot in living:
            power = None
            kind = None
            target = None
            if bot.role == "witch":
                dead_villagers = [
                    p for p in self.god_state()["players"]
                    if not p["alive"] and p.get("current_alignment") != "MAFIA"
                ]
                if dead_villagers:
                    power, kind, target = "resurrect", "DAY_POWER", self.random.choice(dead_villagers)["player_id"]
            elif bot.role == "lamb":
                target = self.choose_target(bot)
                if target:
                    power, kind = "reveal_role", "DAY_POWER"
            elif bot.role == "suicide_bomber":
                if round_number > 0 and self.random.random() < 0.20:
                    target = self.choose_target(bot, enemy_only=True)
                    if target:
                        power, kind = "suicide_bomber", "DAY_POWER"
            elif bot.role == "king":
                # Exercise the King's daytime power occasionally. The God
                # harness below automatically resolves any interruption.
                if round_number > 0 and self.random.random() < 0.35:
                    target = self.choose_target(bot, enemy_only=True)
                    if target:
                        power, kind = "king_elimination", "KING_ELIMINATION"

            if power and target:
                key = (round_number, power)
                if key not in bot.acted_rounds:
                    self.submit_action(bot, kind, power, [target])
                    bot.acted_rounds.add(key)

    def resolve_interruptions(self):
        state = self.god_state()
        interruption = state.get("day_interruption") or {}
        if not interruption.get("pending"):
            return False
        requests = list(interruption.get("requests") or [])
        if not requests:
            return False

        players = state.get("players") or []
        alive = {str(p.get("player_id")): bool(p.get("alive")) for p in players}

        def owner_id(req):
            for key in ("player_id", "actor_player_id", "source_player_id", "owner_player_id", "actor_id"):
                if req.get(key) is not None:
                    return str(req[key])
            return None

        live = [r for r in requests if owner_id(r) is None or alive.get(owner_id(r), True)]
        if not live:
            detail = {"requests": requests, "owners": [owner_id(r) for r in requests], "alive": alive}
            self.log("[DAY] Pending interruption has no live owner", level="ERROR", event="dead_interruption_owner", data=detail)
            raise SimulationError("Pending daytime interruption has no live owner; backend did not clear it")

        winning = live[0].get("request_id")
        if not winning:
            raise SimulationError("Pending daytime interruption has no request_id")
        self.api.post(
            f"/games/{self.room_code}/god/day-interruption/resolve",
            {"god_token": self.god_token, "winning_request_id": winning},
        )
        self.log("[DAY] God auto-resolved daytime interruption", event="day_interruption_resolved", data={"request_id": winning})
        return True

    def vote_day(self):
        """Run the authoritative day-vote state machine.

        Final voting is resolved by /god/day-vote/complete.  Therefore we do
        not try to pre-resolve FINAL or inspect tie-break state before FINAL
        has been resolved.  If FINAL returns the backend's expected 409 saying
        a tie-break is required, we enter TIE_BREAK, cast a deterministic vote,
        and complete that stage.
        """
        self.api.post(
            f"/games/{self.room_code}/god/day-vote/start-top-group",
            {"god_token": self.god_token},
        )
        state = self.god_state()
        candidates = list(state.get("day_vote", {}).get("legal_candidate_ids") or [])
        for bot in self.living_bots():
            if not candidates:
                break
            try:
                self.api.post(
                    f"/games/{self.room_code}/vote",
                    {"reconnect_token": bot.token, "stage": "TOP_GROUP", "target_id": self.random.choice(candidates)},
                )
            except SimulationError as exc:
                self.report.warnings.append(str(exc))

        top = self.api.post(
            f"/games/{self.room_code}/god/day-vote/resolve-top-group",
            {"god_token": self.god_token},
        )
        top_ids = list(top.get("top_group_ids") or [])
        self.log("[DAY] Top Group: %s" % top_ids, event="top_group_resolved", data={"top_group_ids": top_ids})

        self.api.post(
            f"/games/{self.room_code}/god/day-vote/start-final",
            {"god_token": self.god_token},
        )
        state = self.god_state()
        final_candidates = list(state.get("day_vote", {}).get("final_candidate_ids") or top_ids)
        for bot in self.living_bots():
            if not final_candidates:
                break
            try:
                self.api.post(
                    f"/games/{self.room_code}/vote",
                    {"reconnect_token": bot.token, "stage": "FINAL", "target_id": self.random.choice(final_candidates)},
                )
            except SimulationError as exc:
                self.report.warnings.append(str(exc))

        # First ask the backend to resolve FINAL. This is the authoritative
        # operation. If it is tied, the backend tells us that a tie-break is
        # required and leaves the day-vote state ready for TIE_BREAK.
        try:
            completion = self.api.post(
                f"/games/{self.room_code}/god/day-vote/complete",
                {"god_token": self.god_token, "stage": "FINAL"},
            )
            self.log(
                f"[DAY] Vote completed; phase={completion.get('phase')} elimination={completion.get('elimination_ids', [])}",
                event="day_vote_completed", data=completion,
            )
            return
        except SimulationError as exc:
            message = str(exc)
            if "Final voting requires a Tie-Break" not in message:
                self.report.warnings.append(message)
                self.log("[DAY] Final vote completion failed", level="ERROR", event="vote_completion_rejected", data={"stage": "FINAL", "error": message})
                raise
            self.log("[DAY] Final vote tied; entering Tie-Break", event="tie_break_started", data={"error": message})

        self.api.post(
            f"/games/{self.room_code}/god/day-vote/start-tie-break",
            {"god_token": self.god_token},
        )
        state = self.god_state()
        tie_candidates = list(state.get("day_vote", {}).get("tie_break_candidate_ids") or [])
        if not tie_candidates:
            raise SimulationError("Backend requested Tie-Break but exposed no tie-break candidates")

        # Deterministic unanimity prevents the simulator from creating a second
        # tie. The backend still performs the actual vote resolution.
        target = sorted(tie_candidates)[0]
        for bot in self.living_bots():
            try:
                self.api.post(
                    f"/games/{self.room_code}/vote",
                    {"reconnect_token": bot.token, "stage": "TIE_BREAK", "target_id": target},
                )
            except SimulationError as exc:
                self.report.warnings.append(str(exc))
                self.log(f"[VOTE REJECTED] {bot.name} stage=TIE_BREAK: {exc}", level="WARN", event="vote_rejected", data={"player": bot.name, "stage": "TIE_BREAK", "error": str(exc)})

        completion = self.api.post(
            f"/games/{self.room_code}/god/day-vote/complete",
            {"god_token": self.god_token, "stage": "TIE_BREAK"},
        )
        self.log(
            f"[DAY] Tie-Break completed; phase={completion.get('phase')} elimination={completion.get('elimination_ids', [])}",
            event="day_vote_completed", data=completion,
        )

    def assert_selected_roster(self):
        invalid = [role for role in self.selected_roles if role not in SIMULATION_ROSTER]
        if invalid:
            raise SimulationError(f"Simulation selected role outside Stage 1 roster: {invalid}")
        expected_core = self.starting_mafia_count + self.starting_villager_count
        if expected_core != len(self.selected_roles) - len(self.neutral_role_ids):
            raise SimulationError("Selected role count does not match starting core configuration")
        self.report.assertions.append("Selected roles are restricted to the Stage 1 roster")
        self.report.assertions.append(
            f"Valid starting configuration {self.starting_mafia_count}:{self.starting_villager_count}"
        )

    def assert_information_integrity(self):
        """Verify the public API does not expose private roles to a bot."""
        self.refresh_roles()
        for bot in self.living_bots():
            state = self.bot_state(bot)
            public_players = state.get("players", [])
            if any("current_role" in p or "team" in p for p in public_players):
                raise SimulationError(f"Information leak: {bot.name} received private role/team data in public players")
        self.report.assertions.append("Public player list hides roles/alignment/team")

    def assert_assassin_roster(self):
        assassin = next((b for b in self.bots if b.role == "assassin" and b.alive), None)
        if not assassin:
            return
        own = self.bot_state(assassin)["me"]
        known = set(own.get("known_group_mafia_ids") or [])
        expected = {b.player_id for b in self.bots if b.role in {"diva", "framer", "shapeshifter", "don"} and b.alive}
        if not expected.issubset(known) or assassin.player_id in known:
            raise SimulationError(f"Assassin private roster mismatch: expected subset={expected}, actual={known}")
        self.report.assertions.append("Assassin private Group Mafia roster is correct")

    def run(self, max_steps: int = 100):
        self.create_game()
        self.join_players()
        self.setup_roles()
        self.assert_selected_roster()
        missing_required = [r for r in self.required_roles if r not in self.selected_roles]
        if missing_required:
            raise SimulationError(f"Required role(s) were not selected: {missing_required}")
        self.assert_information_integrity()
        self.assert_assassin_roster()

        for step in range(max_steps):
            state = self.god_state()
            self.step += 1
            self.refresh_roles()
            self.log_state(f"[STATE SNAPSHOT] step={self.step}", state)
            phase = state["phase"]
            round_number = state["round_number"]
            self.report.rounds = max(self.report.rounds, round_number)
            self._last_phase = (round_number, phase)

            if phase == "GAME_OVER":
                self.report.winner = next(
                    (e.get("data", {}).get("winner") for e in []), None
                )
                self.log(f"[GAME OVER] status={state['status']} round={round_number}")
                break

            self.log(f"[STATE] round={round_number} phase={phase} living={len(self.living_bots())}")

            if phase == "DAY":
                self.play_day_powers(state)
                self.resolve_interruptions()
                state = self.god_state()
                if state["phase"] != "DAY":
                    continue
                if state.get("day_result_pending"):
                    self.api.post(
                        f"/games/{self.room_code}/god/start-night",
                        {"god_token": self.god_token},
                    )
                    continue
                if state.get("day_vote", {}).get("active_stage") is None:
                    self.vote_day()
                continue

            if phase == "NIGHT":
                self.play_night(state)
                continue

            if phase == "MORNING":
                self.log("[MORNING] Starting victory check", event="morning_complete")
                self.api.post(f"/games/{self.room_code}/god/start-victory-check", {"god_token": self.god_token})
                continue

            if phase == "VICTORY_CHECK":
                result = self.api.post(f"/games/{self.room_code}/god/resolve-victory-check", {"god_token": self.god_token})
                self.log(f"[VICTORY CHECK] {result}", event="victory_check", data=result)
                if result.get("outcome") != "CONTINUE":
                    self.log(f"[VICTORY] {result.get('outcome')}", event="victory_declared", data=result)
                continue

            if phase in {"LOBBY", "ROLE_ASSIGNMENT"}:
                raise SimulationError(f"Unexpected lifecycle phase during simulation: {phase}")

            raise SimulationError(f"Unsupported phase: {phase}")
        else:
            raise SimulationError(f"Simulation exceeded max_steps={max_steps}; last phase={self._last_phase}")

        history = self.api.get(f"/games/{self.room_code}/history", {"god_token": self.god_token})
        self.report.events = sum(len(r.get("events", [])) for r in history.get("rounds", []))
        self.refresh_roles()
        return self.report


def main() -> int:
    parser = argparse.ArgumentParser(description="Run an automated MafiaMadness Stage 1 simulation from the selected role roster.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000", help="Running MafiaMadness backend URL")
    parser.add_argument("--seed", type=int, default=20260924)
    parser.add_argument("--mafia", type=int, choices=range(2, 9), help="Force the Mafia count for this simulation")
    parser.add_argument("--villagers", type=int, choices=range(6, 16), help="Force the Villager count for this simulation")
    parser.add_argument("--configuration-index", type=int, choices=range(len(STARTING_CONFIGURATIONS)), help="Use one configured starting ratio by zero-based index")
    parser.add_argument("--include-jester", action="store_true", help="Force Jester into the simulation")
    parser.add_argument("--exclude-jester", action="store_true", help="Force Jester out of the simulation")
    parser.add_argument("--max-steps", type=int, default=150)
    parser.add_argument("--require-role", action="append", default=[], help="Force a canonical role into this game; repeatable")
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("--log-dir", default="simulation/logs", help="Directory for persistent simulation logs")
    args = parser.parse_args()

    if args.mafia is not None or args.villagers is not None:
        if args.mafia is None or args.villagers is None:
            parser.error("--mafia and --villagers must be supplied together")
        configuration = (args.mafia, args.villagers)
        if configuration not in STARTING_CONFIGURATIONS:
            parser.error(f"Invalid configured starting ratio: {configuration[0]}:{configuration[1]}")
    elif args.configuration_index is not None:
        configuration = STARTING_CONFIGURATIONS[args.configuration_index]
    else:
        configuration = None

    if args.include_jester and args.exclude_jester:
        parser.error("--include-jester and --exclude-jester are mutually exclusive")
    include_jester = True if args.include_jester else (False if args.exclude_jester else None)

    logger = SimulationLogger(Path(args.log_dir))
    logger.write("=== MafiaMadness Simulation Started ===", event="simulation_started", data={"seed": args.seed, "base_url": args.base_url, "configuration": configuration, "include_jester": include_jester})
    simulator = GameSimulator(
        ApiClient(args.base_url),
        seed=args.seed,
        verbose=not args.quiet,
        configuration=configuration,
        include_jester=include_jester,
        required_roles=args.require_role,
        logger=logger,
    )
    try:
        report = simulator.run(max_steps=args.max_steps)
    except Exception as exc:
        logger.write(f"SIMULATION FAILED: {exc}", level="ERROR", event="simulation_failed", data={"exception_type": type(exc).__name__})
        print(f"\nSIMULATION FAILED: {exc}", file=sys.stderr)
        print(f"Log: {logger.text_path}", file=sys.stderr)
        print(f"Structured log: {logger.jsonl_path}", file=sys.stderr)
        return 1

    print(f"\nHuman log: {logger.text_path}")
    print(f"Structured log: {logger.jsonl_path}")
    print(f"Report: {logger.report_path}")
    logger.write("=== MafiaMadness Simulation Finished ===", event="simulation_finished")

    print("\n=== MafiaMadness Simulation Report ===")
    final_report = {
        "game_id": report.game_id,
        "room_code": report.room_code,
        "starting_ratio": f"{simulator.starting_mafia_count}:{simulator.starting_villager_count}",
        "selected_roles": simulator.selected_roles,
        "neutral_roles": simulator.neutral_role_ids,
        "rounds": report.rounds,
        "actions": report.actions,
        "invalid_actions": report.invalid_actions,
        "assertions": report.assertions,
        "warnings": report.warnings,
        "role_action_counts": report.role_action_counts,
    }
    print(json.dumps(final_report, indent=2))
    logger.write_report(final_report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
