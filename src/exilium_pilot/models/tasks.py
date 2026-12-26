"""Task request, progression goal, and customizable daily routine models."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, TypeAdapter

ResourceType = Literal["combat_report", "sardis_gold", "breakthrough_mat", "attachment"]

DailyStepKind = Literal[
    "platoon_checkin",
    "dispatch_orders",
    "shop_free_pack",
    "mail_claim",
    "combat_exercise",
    "stamina_spend",
    "daily_rewards",
    "custom_action",
]


class DollGoalStatus(StrEnum):
    """Execution status of an individual doll progression goal."""

    PENDING = "PENDING"
    IN_PROGRESS = "IN_PROGRESS"
    DONE = "DONE"
    SKIPPED = "SKIPPED"
    BLOCKED = "BLOCKED"


class DailyStepStatus(StrEnum):
    """Execution status of a single step inside a daily routine."""

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    DONE = "DONE"
    SKIPPED = "SKIPPED"
    FAILED = "FAILED"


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


class DailyStepConfig(BaseModel):
    """Configurable step entry inside a customizable daily routine preset."""

    id: str = Field(min_length=1, max_length=64)
    kind: DailyStepKind
    label: str = Field(min_length=1, max_length=64)
    enabled: bool = True
    exercise_runs: int = Field(default=1, ge=1, le=5)
    stamina_mode: Literal["supply", "doll_progression"] = "supply"
    supply: SupplyStageConfig | None = None
    doll_progression: DollProgressionConfig | None = None
    target_page: str | None = None
    click_keywords: list[str] = Field(default_factory=list)


class DailyRoutinePreset(BaseModel):
    """Persisted customizable daily routine preset."""

    id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=240)
    builtin: bool = False
    continue_on_step_error: bool = True
    steps: list[DailyStepConfig] = Field(min_length=1)


class DailyStepReport(BaseModel):
    """Live and final telemetry record for an executed daily routine step."""

    step_id: str
    kind: DailyStepKind
    label: str
    status: DailyStepStatus = DailyStepStatus.PENDING
    summary: str = ""
    elapsed_sec: float = 0.0
    metrics: dict[str, Any] = Field(default_factory=dict)


class DailyRoutineConfig(BaseModel):
    """Request to run either the default preset, a named preset, or ad-hoc custom steps."""

    kind: Literal["daily_routine"] = "daily_routine"
    preset_id: str | None = None
    preset_name: str | None = None
    continue_on_step_error: bool = True
    steps: list[DailyStepConfig] | None = None


TaskRequest = Annotated[
    SupplyStageConfig | DollProgressionConfig | DailyRoutineConfig,
    Field(discriminator="kind"),
]
TaskRequestAdapter: TypeAdapter[SupplyStageConfig | DollProgressionConfig | DailyRoutineConfig] = (
    TypeAdapter(TaskRequest)
)
