"""Task contracts, battle policies, supply farming task, and background runner."""

from exilium_pilot.tasks.base import BaseTask, TaskContext, TaskResult
from exilium_pilot.tasks.battle_policy import (
    AutoBattlePolicy,
    AutoBattleUiConfig,
    BattlePolicy,
    BattleStepResult,
)
from exilium_pilot.tasks.doll_planner import (
    DollGoalReport,
    DollProgressionPlanner,
    DollStatus,
    RefittingUiConfig,
    ResourceDeficit,
)
from exilium_pilot.tasks.runner import TaskRunner, TaskStatusSnapshot
from exilium_pilot.tasks.supply import SupplyStageTask, SupplyUiConfig

__all__ = [
    "AutoBattlePolicy",
    "AutoBattleUiConfig",
    "BaseTask",
    "BattlePolicy",
    "BattleStepResult",
    "DollGoalReport",
    "DollProgressionPlanner",
    "DollStatus",
    "RefittingUiConfig",
    "ResourceDeficit",
    "SupplyStageTask",
    "SupplyUiConfig",
    "TaskContext",
    "TaskResult",
    "TaskRunner",
    "TaskStatusSnapshot",
]
