"""Stage 1 simulation role pool.

This is intentionally narrower than the full MafiaMadness role configuration.
Only roles in this pool may be selected by the Stage 1 simulation suite.
"""

from __future__ import annotations

# User-requested pool.  Typos in the human-facing list are normalized to the
# canonical role IDs used by config/roles.json.
SIMULATION_ROSTER = (
    # Villagers
    "king",
    "cop",
    "doctor",
    "jack",
    "sergeant",
    "witch",
    "doppelganger",
    "lamb",
    "granny",
    "alcoholic",
    "secret_service",
    "undertaker",
    "hypnotist",
    "joker",
    "rogue",
    # Mafia / Mafia outsiders (both count toward Mafia starting ratio)
    "diva",
    "brainwasher",
    "cat",
    "godfather",
    "suicide_bomber",
    "corruptor",
    "joker_hunter",
    "assassin",
    # Optional neutral; does not count toward Mafia:Villager ratio
    "jester",
)

VILLAGER_ROSTER = SIMULATION_ROSTER[:15]
MAFIA_ROSTER = SIMULATION_ROSTER[15:23]
NEUTRAL_ROSTER = ("jester",)

# These are the configured starting configurations in config/game_rules.json.
# The simulator validates against this list before calling the real backend.
STARTING_CONFIGURATIONS = (
    (2, 6),
    (3, 9),
    (4, 9),
    (4, 10),
    (5, 10),
    (5, 11),
    (6, 11),
    (6, 12),
    (7, 13),
    (7, 14),
    (8, 15),
)


def choose_composition(rng, *, configuration=None, include_jester=None, required_roles=None):
    """Choose a valid starting composition and random roles from this pool.

    Returns (mafia_count, villager_count, neutral_role_ids, selected_roles).
    """
    if configuration is None:
        configuration = rng.choice(STARTING_CONFIGURATIONS)

    mafia_count, villager_count = configuration

    if mafia_count > len(MAFIA_ROSTER):
        raise ValueError(f"Roster cannot provide {mafia_count} Mafia roles")
    if villager_count > len(VILLAGER_ROSTER):
        raise ValueError(f"Roster cannot provide {villager_count} Villager roles")

    # Jester is optional because neutrals do not participate in the starting
    # Mafia:Villager ratio.  A caller can force inclusion/exclusion for suite
    # coverage.
    if include_jester is None:
        include_jester = bool(rng.getrandbits(1))

    neutral_roles = ["jester"] if include_jester else []
    required_roles = list(required_roles or [])
    unknown = [r for r in required_roles if r not in SIMULATION_ROSTER]
    if unknown:
        raise ValueError(f"Required role(s) outside Stage 1 roster: {unknown}")
    if len(set(required_roles)) != len(required_roles):
        raise ValueError("Required roles must be unique")

    required_mafia = [r for r in required_roles if r in MAFIA_ROSTER]
    required_villagers = [r for r in required_roles if r in VILLAGER_ROSTER]
    required_neutrals = [r for r in required_roles if r in NEUTRAL_ROSTER]
    if len(required_mafia) > mafia_count:
        raise ValueError(f"Configuration {mafia_count}:{villager_count} cannot include required Mafia roles {required_mafia}")
    if len(required_villagers) > villager_count:
        raise ValueError(f"Configuration {mafia_count}:{villager_count} cannot include required Villager roles {required_villagers}")
    if required_neutrals and "jester" not in neutral_roles:
        neutral_roles.append("jester")

    mafia_pool = [r for r in MAFIA_ROSTER if r not in required_mafia]
    villager_pool = [r for r in VILLAGER_ROSTER if r not in required_villagers]
    mafia = required_mafia + rng.sample(mafia_pool, mafia_count - len(required_mafia))
    villagers = required_villagers + rng.sample(villager_pool, villager_count - len(required_villagers))
    selected = mafia + villagers + neutral_roles
    rng.shuffle(selected)

    return mafia_count, villager_count, neutral_roles, selected
