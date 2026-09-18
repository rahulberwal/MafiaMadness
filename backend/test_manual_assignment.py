from app.config import load_game_rules, load_role_configuration
from app.engine.role_assignment import (
    AssignedRole,
    RoleAssignmentError,
    validate_manual_role_assignment,
)


config = load_role_configuration()
rules = load_game_rules()


def run_test(name, assignments, mode, player_ids):
    try:
        validate_manual_role_assignment(
            assignments=assignments,
            config=config,
            rules=rules,
            mode=mode,
            player_ids=player_ids,
        )

        print(f"FAIL - {name}: assignment was accepted")
        return False

    except RoleAssignmentError as exc:
        print(f"PASS - {name}: {exc}")
        return True


tests = [
    (
        "Duplicate unique role",
        [
            AssignedRole("p1", "godfather"),
            AssignedRole("p2", "godfather"),
            AssignedRole("p3", "diva"),
            AssignedRole("p4", "framer"),
            AssignedRole("p5", "don"),
            AssignedRole("p6", "normal_villager"),
            AssignedRole("p7", "normal_villager"),
            AssignedRole("p8", "normal_villager"),
            AssignedRole("p9", "normal_villager"),
            AssignedRole("p10", "normal_villager"),
            AssignedRole("p11", "normal_villager"),
            AssignedRole("p12", "normal_villager"),
            AssignedRole("p13", "normal_villager"),
            AssignedRole("p14", "normal_villager"),
            AssignedRole("p15", "normal_villager"),
            AssignedRole("p16", "normal_villager"),
            AssignedRole("p17", "jester"),
        ],
        "normal",
        [f"p{i}" for i in range(1, 18)],
    ),
    (
        "Unknown role",
        [
            AssignedRole("p1", "godfather"),
            AssignedRole("p2", "diva"),
            AssignedRole("p3", "framer"),
            AssignedRole("p4", "don"),
            AssignedRole("p5", "assassin"),
            AssignedRole("p6", "cop"),
            AssignedRole("p7", "doctor"),
            AssignedRole("p8", "king"),
            AssignedRole("p9", "bodyguard"),
            AssignedRole("p10", "sergeant"),
            AssignedRole("p11", "joker"),
            AssignedRole("p12", "granny"),
            AssignedRole("p13", "survivor"),
            AssignedRole("p14", "normal_villager"),
            AssignedRole("p15", "normal_villager"),
            AssignedRole("p16", "not_a_real_role"),
            AssignedRole("p17", "jester"),
        ],
        "normal",
        [f"p{i}" for i in range(1, 18)],
    ),
    (
        "Unavailable role",
        [
            AssignedRole("p1", "godfather"),
            AssignedRole("p2", "diva"),
            AssignedRole("p3", "framer"),
            AssignedRole("p4", "don"),
            AssignedRole("p5", "assassin"),
            AssignedRole("p6", "cop"),
            AssignedRole("p7", "doctor"),
            AssignedRole("p8", "king"),
            AssignedRole("p9", "bodyguard"),
            AssignedRole("p10", "sergeant"),
            AssignedRole("p11", "joker"),
            AssignedRole("p12", "granny"),
            AssignedRole("p13", "survivor"),
            AssignedRole("p14", "normal_villager"),
            AssignedRole("p15", "normal_villager"),
            AssignedRole("p16", "speaker"),
            AssignedRole("p17", "jester"),
        ],
        "turbo",
        [f"p{i}" for i in range(1, 18)],
    ),
    (
        "Invalid Mafia Villager configuration",
        [
            AssignedRole("p1", "godfather"),
            AssignedRole("p2", "diva"),
            AssignedRole("p3", "framer"),
            AssignedRole("p4", "don"),
            AssignedRole("p5", "assassin"),
            AssignedRole("p6", "cop"),
            AssignedRole("p7", "doctor"),
            AssignedRole("p8", "king"),
            AssignedRole("p9", "bodyguard"),
            AssignedRole("p10", "sergeant"),
            AssignedRole("p11", "joker"),
            AssignedRole("p12", "granny"),
            AssignedRole("p13", "survivor"),
            AssignedRole("p14", "normal_villager"),
            AssignedRole("p15", "normal_villager"),
            AssignedRole("p16", "normal_villager"),
            AssignedRole("p17", "normal_villager"),
            AssignedRole("p18", "jester"),
        ],
        "normal",
        [f"p{i}" for i in range(1, 19)],
    ),
    (
        "Too few Mafia",
        [
            AssignedRole("p1", "godfather"),
            AssignedRole("p2", "cop"),
            AssignedRole("p3", "doctor"),
            AssignedRole("p4", "king"),
            AssignedRole("p5", "bodyguard"),
            AssignedRole("p6", "sergeant"),
            AssignedRole("p7", "joker"),
            AssignedRole("p8", "granny"),
        ],
        "normal",
        [f"p{i}" for i in range(1, 9)],
    ),
    (
        "Too few Villagers",
        [
            AssignedRole("p1", "godfather"),
            AssignedRole("p2", "diva"),
            AssignedRole("p3", "assassin"),
            AssignedRole("p4", "don"),
            AssignedRole("p5", "cop"),
        ],
        "normal",
        [f"p{i}" for i in range(1, 6)],
    ),
    (
        "More than 40 players",
        [
            AssignedRole(f"p{i}", "normal_villager")
            for i in range(1, 42)
        ],
        "normal",
        [f"p{i}" for i in range(1, 42)],
    ),
    (
        "Missing player",
        [
            AssignedRole("p1", "godfather"),
            AssignedRole("p2", "diva"),
            AssignedRole("p3", "framer"),
            AssignedRole("p4", "don"),
            AssignedRole("p5", "assassin"),
            AssignedRole("p6", "cop"),
            AssignedRole("p7", "doctor"),
            AssignedRole("p8", "king"),
            AssignedRole("p9", "bodyguard"),
            AssignedRole("p10", "sergeant"),
            AssignedRole("p11", "joker"),
            AssignedRole("p12", "granny"),
            AssignedRole("p13", "survivor"),
            AssignedRole("p14", "normal_villager"),
            AssignedRole("p15", "normal_villager"),
            AssignedRole("p16", "normal_villager"),
            AssignedRole("p17", "jester"),
        ],
        "normal",
        [f"p{i}" for i in range(1, 19)],
    ),
    (
        "Extra player",
        [
            AssignedRole("p1", "godfather"),
            AssignedRole("p2", "diva"),
            AssignedRole("p3", "framer"),
            AssignedRole("p4", "don"),
            AssignedRole("p5", "assassin"),
            AssignedRole("p6", "cop"),
            AssignedRole("p7", "doctor"),
            AssignedRole("p8", "king"),
            AssignedRole("p9", "bodyguard"),
            AssignedRole("p10", "sergeant"),
            AssignedRole("p11", "joker"),
            AssignedRole("p12", "granny"),
            AssignedRole("p13", "survivor"),
            AssignedRole("p14", "normal_villager"),
            AssignedRole("p15", "normal_villager"),
            AssignedRole("p16", "normal_villager"),
            AssignedRole("p17", "jester"),
            AssignedRole("p18", "boom"),
        ],
        "normal",
        [f"p{i}" for i in range(1, 18)],
    ),
]


passed = 0

print("Running manual role assignment negative tests...")
print()

for name, assignments, mode, player_ids in tests:
    if run_test(name, assignments, mode, player_ids):
        passed += 1

print()
print(f"Passed: {passed} / {len(tests)}")

if passed != len(tests):
    raise SystemExit(1)

print("All negative tests passed.")