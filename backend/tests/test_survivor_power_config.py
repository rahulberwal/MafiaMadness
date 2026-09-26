from app.config.loader import load_power_configuration, load_role_configuration


def test_survivor_replacement_is_an_active_once_power():
    roles = load_role_configuration()
    powers = load_power_configuration()

    survivor = next(role for role in roles.roles if role.id == "survivor")
    assert "replace_final_vote_slot" in survivor.active_powers

    power = powers.powers["replace_final_vote_slot"]
    assert power.usage.value == "ONCE"
