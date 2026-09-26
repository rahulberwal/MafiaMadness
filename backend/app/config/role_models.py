from pydantic import BaseModel, ConfigDict, Field

from app.config.power_models import PowerUsage


class RoleDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    alignment: str = Field(min_length=1)
    team: str = Field(min_length=1)
    category: str = Field(min_length=1)
    unique: bool
    active_powers: list[str] = Field(default_factory=list)
    passive_powers: list[str] = Field(default_factory=list)
    power_usage_overrides: dict[str, PowerUsage] = Field(default_factory=dict)


class StandardModeRoles(BaseModel):
    model_config = ConfigDict(extra="forbid")

    villager_roles: list[str] = Field(min_length=1)
    mafia_roles: list[str] = Field(min_length=1)
    neutral_roles: list[str] = Field(min_length=1)


class ExtendedModeRoles(BaseModel):
    model_config = ConfigDict(extra="forbid")

    all_roles: bool


class RoleModes(BaseModel):
    model_config = ConfigDict(extra="forbid")

    normal: StandardModeRoles
    extended: ExtendedModeRoles
    turbo: StandardModeRoles


class RoleConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role_config_version: str = Field(min_length=1)
    roles: list[RoleDefinition] = Field(min_length=1)
    modes: RoleModes