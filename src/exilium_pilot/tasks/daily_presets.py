"""Persistent store for customizable daily routine presets with built-in default preset."""

from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path

from pydantic import BaseModel, Field

from exilium_pilot.models.tasks import (
    DailyRoutineConfig,
    DailyRoutinePreset,
    DailyStepConfig,
    SupplyStageConfig,
)

DEFAULT_DAILY_PRESET_ID = "default_daily"


class DailyPresetsPayload(BaseModel):
    """Serialized container for all saved daily routine presets and the active default ID."""

    default_preset_id: str = DEFAULT_DAILY_PRESET_ID
    presets: list[DailyRoutinePreset] = Field(default_factory=list)


def build_default_daily_preset() -> DailyRoutinePreset:
    """Return the built-in 7-step CN standard daily routine preset."""
    return DailyRoutinePreset(
        id=DEFAULT_DAILY_PRESET_ID,
        name="默认每日一条龙",
        description="国服标准 7 步日常：班组签到、每日订单收菜派遣、商城免费包、邮箱领取、实兵演习、清体力与日常战令领奖。",
        builtin=True,
        continue_on_step_error=True,
        steps=[
            DailyStepConfig(
                id="step_platoon",
                kind="platoon_checkin",
                label="班组签到与补给",
                enabled=True,
            ),
            DailyStepConfig(
                id="step_dispatch",
                kind="dispatch_orders",
                label="每日订单与调度收菜",
                enabled=True,
            ),
            DailyStepConfig(
                id="step_shop",
                kind="shop_free_pack",
                label="商城每日免费补给",
                enabled=True,
            ),
            DailyStepConfig(
                id="step_mail",
                kind="mail_claim",
                label="邮箱一键领取",
                enabled=True,
            ),
            DailyStepConfig(
                id="step_exercise",
                kind="combat_exercise",
                label="实兵演习日常",
                enabled=True,
                exercise_runs=1,
            ),
            DailyStepConfig(
                id="step_stamina",
                kind="stamina_spend",
                label="清体力（补给刷本）",
                enabled=True,
                stamina_mode="supply",
                supply=SupplyStageConfig(
                    resource_type="combat_report",
                    run_mode="sweep_preferred",
                    target_runs=3,
                    entry_mode="supply_hub",
                ),
            ),
            DailyStepConfig(
                id="step_rewards",
                kind="daily_rewards",
                label="日常委托与战令领奖",
                enabled=True,
            ),
        ],
    )


class DailyPresetStore:
    """Thread-safe atomic JSON store for customizable daily routine presets."""

    def __init__(self, store_path: Path = Path("data/daily_presets.json")) -> None:
        self._path = Path(store_path)
        self._lock = threading.Lock()
        self._state: DailyPresetsPayload = self._load_or_init()

    @property
    def store_path(self) -> Path:
        return self._path

    def _load_or_init(self) -> DailyPresetsPayload:
        if self._path.is_file():
            try:
                raw = json.loads(self._path.read_text(encoding="utf-8"))
                payload = DailyPresetsPayload.model_validate(raw)
                if payload.presets:
                    valid_ids = {p.id for p in payload.presets}
                    if payload.default_preset_id not in valid_ids:
                        payload.default_preset_id = payload.presets[0].id
                    return payload
            except (OSError, ValueError):
                pass
        return DailyPresetsPayload(
            default_preset_id=DEFAULT_DAILY_PRESET_ID,
            presets=[build_default_daily_preset()],
        )

    def _save_locked(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        serialized = json.dumps(
            self._state.model_dump(mode="json"),
            ensure_ascii=False,
            indent=2,
        )
        tmp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self._path.parent,
                prefix=".tmp_presets_",
                suffix=".json",
                delete=False,
            ) as tmp:
                tmp_path = tmp.name
                tmp.write(serialized)
            os.replace(tmp_path, self._path)
            tmp_path = None
        finally:
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    def list_presets(self) -> DailyPresetsPayload:
        """Return a deep copy of all presets and the active default preset ID."""
        with self._lock:
            return self._state.model_copy(deep=True)

    def get_preset(self, preset_id: str) -> DailyRoutinePreset | None:
        """Return the preset matching ``preset_id``, or ``None``."""
        with self._lock:
            for preset in self._state.presets:
                if preset.id == preset_id:
                    return preset.model_copy(deep=True)
            return None

    def get_default_preset(self) -> DailyRoutinePreset:
        """Return the currently configured default daily routine preset."""
        with self._lock:
            for preset in self._state.presets:
                if preset.id == self._state.default_preset_id:
                    return preset.model_copy(deep=True)
            return self._state.presets[0].model_copy(deep=True)

    def upsert_preset(
        self,
        preset: DailyRoutinePreset,
        *,
        set_as_default: bool = False,
    ) -> DailyPresetsPayload:
        """Create or update a preset by ``preset.id`` and persist atomically."""
        with self._lock:
            updated_list: list[DailyRoutinePreset] = []
            replaced = False
            for existing in self._state.presets:
                if existing.id == preset.id:
                    next_preset = preset.model_copy(update={"builtin": existing.builtin})
                    updated_list.append(next_preset)
                    replaced = True
                else:
                    updated_list.append(existing)
            if not replaced:
                updated_list.append(preset.model_copy(update={"builtin": False}))
            self._state.presets = updated_list
            if set_as_default:
                self._state.default_preset_id = preset.id
            self._save_locked()
            return self._state.model_copy(deep=True)

    def delete_preset(self, preset_id: str) -> DailyPresetsPayload:
        """Delete a custom preset by ID; refuse removing the built-in or last preset."""
        with self._lock:
            target = next((p for p in self._state.presets if p.id == preset_id), None)
            if target is None:
                raise KeyError(f"Preset {preset_id!r} not found.")
            if target.builtin:
                raise ValueError("Built-in default preset cannot be deleted; edit it instead.")
            if len(self._state.presets) <= 1:
                raise ValueError("Cannot delete the last remaining daily routine preset.")
            self._state.presets = [p for p in self._state.presets if p.id != preset_id]
            if self._state.default_preset_id == preset_id:
                self._state.default_preset_id = self._state.presets[0].id
            self._save_locked()
            return self._state.model_copy(deep=True)

    def set_default(self, preset_id: str) -> DailyPresetsPayload:
        """Mark an existing preset as the default daily routine."""
        with self._lock:
            if not any(p.id == preset_id for p in self._state.presets):
                raise KeyError(f"Preset {preset_id!r} not found.")
            self._state.default_preset_id = preset_id
            self._save_locked()
            return self._state.model_copy(deep=True)

    def resolve_request(self, request: DailyRoutineConfig) -> DailyRoutineConfig:
        """Hydrate a ``DailyRoutineConfig`` from a saved preset when ``steps`` is omitted."""
        if request.steps is not None and len(request.steps) > 0:
            return request
        if request.preset_id is not None:
            preset = self.get_preset(request.preset_id)
            if preset is None:
                raise KeyError(f"Daily preset {request.preset_id!r} not found.")
        else:
            preset = self.get_default_preset()
        return DailyRoutineConfig(
            preset_id=preset.id,
            preset_name=preset.name,
            continue_on_step_error=preset.continue_on_step_error,
            steps=[step.model_copy(deep=True) for step in preset.steps],
        )
