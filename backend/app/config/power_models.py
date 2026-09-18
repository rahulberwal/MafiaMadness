from enum import Enum

from pydantic import BaseModel, ConfigDict, Field


class PowerUsage(str, Enum):
    """Broad power consumption categories."""

    REPEATABLE = "REPEATABLE"
    ONCE = "ONCE"
    LIMITED = "LIMITED"
    PASSIVE = "PASSIVE"


class PowerDefinition(BaseModel):
    """Configuration for one game power."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    usage: PowerUsage
    max_uses: int | None = Field(default=None, ge=1)


class PowerConfiguration(BaseModel):
    """Complete power configuration."""

    model_config = ConfigDict(extra="forbid")

    power_config_version: str = Field(min_length=1)
    powers: dict[str, PowerDefinition] = Field(min_length=1)