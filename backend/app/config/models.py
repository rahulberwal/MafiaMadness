from pydantic import BaseModel, ConfigDict, Field


class PlayerLimits(BaseModel):
    hard_max_players: int = Field(gt=0)
    standard_core_max_players: int = Field(gt=0)


class StartingRequirements(BaseModel):
    minimum_mafia: int = Field(gt=0)
    minimum_villagers: int = Field(gt=0)


class StartingConfiguration(BaseModel):
    mafia: int = Field(gt=0)
    villagers: int = Field(gt=0)


class EffectiveMafia(BaseModel):
    normal_mafia_value: int = Field(gt=0)
    don_value: int = Field(gt=0)


class VictoryRules(BaseModel):
    mafia_ratio_villagers_per_effective_mafia: int = Field(gt=0)
    large_game_check_threshold: int = Field(ge=0)
    small_game_check_threshold: int = Field(ge=0)
    small_game_starting_core_threshold: int = Field(ge=0)


class RoundRules(BaseModel):
    round_zero_powers_enabled: bool
    round_zero_has_voteout: bool
    new_players_after_round_zero_require_replacement: bool
    player_leave_is_not_death: bool


class ConnectionRules(BaseModel):
    reconnection_window_minutes: int = Field(gt=0)
    disconnect_causes_death: bool


class DayVotingRules(BaseModel):
    normal_top_group_size: int = Field(gt=0)
    allow_self_vote: bool
    allow_multiple_votes: bool


class GameRules(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ruleset_version: str = Field(min_length=1)
    player_limits: PlayerLimits
    starting_requirements: StartingRequirements
    starting_configurations: list[StartingConfiguration] = Field(
        min_length=1
    )
    effective_mafia: EffectiveMafia
    victory: VictoryRules
    round_rules: RoundRules
    connection: ConnectionRules
    day_voting: DayVotingRules