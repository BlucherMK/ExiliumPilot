"""Task request and progression goal models."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, Field, TypeAdapter

ResourceType = Literal["combat_report", "sardis_gold", "breakthrough_mat", "attachment"]


class DollGoalStatus(StrEnum):
    """Execution status of an individual doll progression goal."""

    PENDING = "PENDING"
    IN_PROGRESS = "IN_PROGRESS"
    DONE = "DONE"
    SKIPPED = "SKIPPED"
    BLOCKED = "BLOCKED"


class SupplyStageConfig(BaseModel):
    """Configuration for running a supply/resource stage."""

    kind: Literal["supply"] = "supply"
    resource_type: ResourceType
    sub_category: str | None = None
    stage_tier: int | Literal["highest"] = "highest"
    run_mode: Literal["sweep_preferred", "auto_battle_only"] = "sweep_preferred"
    target_runs: int | None = Field(default=3, ge=1)
    entry_mode: Literal["supply_hub", "source_jump"] = "supply_hub"


class DollGoal(BaseModel):
    """Target level and breakthrough permission for a single doll."""

    doll_name: str = Field(min_length=1)
    target_level: int = Field(ge=1, le=60)
    allow_breakthrough: bool = True


class DollProgressionConfig(BaseModel):
    """Configuration for leveling and advancing one or more dolls."""

    kind: Literal["doll_progression"] = "doll_progression"
    goals: list[DollGoal] = Field(min_length=1)
    batch_runs: int = Field(default=3, ge=1, le=20)


TaskRequest = Annotated[SupplyStageConfig | DollProgressionConfig, Field(discriminator="kind")]
TaskRequestAdapter: TypeAdapter[SupplyStageConfig | DollProgressionConfig] = TypeAdapter(
    TaskRequest
)
