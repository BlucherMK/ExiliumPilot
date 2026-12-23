"""Public exports for ExiliumPilot Pydantic models and exceptions."""

from exilium_pilot.models.common import (
    AspectRatioError,
    AssetValidationError,
    CaptureBlackFrameError,
    ElevationMismatchError,
    EmergencyStopError,
    ExiliumError,
    Point,
    Rect,
    ServerRegion,
    TaskOutcome,
    TaskStatus,
)
from exilium_pilot.models.config import AppConfig, CaptureConfig, InputConfig, SafetyPolicy
from exilium_pilot.models.tasks import (
    DollGoal,
    DollGoalStatus,
    DollProgressionConfig,
    ResourceType,
    SupplyStageConfig,
    TaskRequest,
    TaskRequestAdapter,
)
from exilium_pilot.models.vision import (
    DebugAnnotation,
    HsvRange,
    MatchResult,
    OcrBox,
    OcrResult,
    TemplateSpec,
)

__all__ = [
    "AppConfig",
    "AspectRatioError",
    "AssetValidationError",
    "CaptureBlackFrameError",
    "CaptureConfig",
    "DebugAnnotation",
    "DollGoal",
    "DollGoalStatus",
    "DollProgressionConfig",
    "ElevationMismatchError",
    "EmergencyStopError",
    "ExiliumError",
    "HsvRange",
    "InputConfig",
    "MatchResult",
    "OcrBox",
    "OcrResult",
    "Point",
    "Rect",
    "ResourceType",
    "SafetyPolicy",
    "ServerRegion",
    "SupplyStageConfig",
    "TaskOutcome",
    "TaskRequest",
    "TaskRequestAdapter",
    "TaskStatus",
    "TemplateSpec",
]
