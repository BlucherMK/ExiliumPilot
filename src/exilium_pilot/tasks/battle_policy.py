"""Battle policy interface and L1 AutoBattlePolicy implementation."""

from __future__ import annotations

from abc import ABC, abstractmethod
from enum import StrEnum

import numpy as np
from pydantic import BaseModel, Field

from exilium_pilot.models.common import Point, Rect
from exilium_pilot.models.vision import TemplateSpec
from exilium_pilot.tasks.base import TaskContext, try_match_template

_ACTIVE_AUTO_MARKERS = ("自律中", "已开启")


class BattleStepResult(StrEnum):
    """Decision outcome produced by a single ``BattlePolicy.step`` tick."""

    CONTINUE = "CONTINUE"
    VICTORY = "VICTORY"
    DEFEAT = "DEFEAT"
    ABORT = "ABORT"


class BattlePolicy(ABC):
    """Abstract battle controller (V2 reserves ``TacticalCopilotPolicy`` on this interface)."""

    @abstractmethod
    def step(self, frame: np.ndarray, ctx: TaskContext) -> BattleStepResult:
        """Inspect the current battle frame, dispatch at most needed controls, and return state."""


class AutoBattleUiConfig(BaseModel):
    """Canonical 1920x1080 ROIs and template specs aligned with ``assets/cn/pages/battle.yaml``."""

    auto_roi: Rect = Field(default_factory=lambda: Rect(x=1580, y=20, w=300, h=120))
    speed_roi: Rect = Field(default_factory=lambda: Rect(x=1400, y=20, w=180, h=120))
    settlement_title_roi: Rect = Field(default_factory=lambda: Rect(x=600, y=120, w=720, h=200))
    settlement_continue_roi: Rect = Field(default_factory=lambda: Rect(x=600, y=820, w=720, h=200))
    settlement_continue_point: Point = Field(default_factory=lambda: Point(x=960, y=920))
    auto_off_template: TemplateSpec = Field(
        default_factory=lambda: TemplateSpec(
            name="battle_auto_off",
            path="battle/btn_auto_off.png",
            roi=Rect(x=1580, y=20, w=300, h=120),
            threshold=0.82,
        )
    )
    auto_ocr_keywords: tuple[str, ...] = ("自律",)
    speed_1x_keywords: tuple[str, ...] = ("1x", "1X", "1倍")
    victory_keywords: tuple[str, ...] = ("作战胜利", "作战完成")
    continue_keywords: tuple[str, ...] = ("点击空白处继续",)
    defeat_keywords: tuple[str, ...] = ("作战失败",)


class AutoBattlePolicy(BattlePolicy):
    """L1 battle policy that enables in-game AUTO and 2x/3x speed, then clears settlement."""

    def __init__(self, ui: AutoBattleUiConfig | None = None) -> None:
        self._ui = ui or AutoBattleUiConfig()

    def _find_any_keyword(
        self,
        frame: np.ndarray,
        ctx: TaskContext,
        roi: Rect,
        keywords: tuple[str, ...],
    ) -> Point | None:
        for keyword in keywords:
            hit = ctx.ocr.find_text(frame, roi, keyword)
            if hit is not None:
                return hit.box.center
        return None

    def step(self, frame: np.ndarray, ctx: TaskContext) -> BattleStepResult:
        ctx.check_cancelled()
        ctx.guard_no_collapse_pieces(frame, task_name="battle")

        # Check defeat before settlement page anchor so shared continue prompts stay distinct.
        defeat_pt = self._find_any_keyword(
            frame, ctx, self._ui.settlement_title_roi, self._ui.defeat_keywords
        )
        if defeat_pt is not None:
            ctx.publish_frame(frame, page_id="battle_settlement")
            ctx.emit("WARNING", "battle.defeat", "Battle defeat detected on settlement screen.")
            return BattleStepResult.DEFEAT

        victory_pt = self._find_any_keyword(
            frame, ctx, self._ui.settlement_title_roi, self._ui.victory_keywords
        )
        continue_pt = self._find_any_keyword(
            frame, ctx, self._ui.settlement_continue_roi, self._ui.continue_keywords
        )
        page_is_settlement = (
            victory_pt is not None
            or continue_pt is not None
            or ctx.page_graph.detect_page(frame).page_id == "battle_settlement"
        )
        if page_is_settlement:
            ctx.publish_frame(frame, page_id="battle_settlement")
            ctx.check_cancelled()
            ctx.controller.click(continue_pt or self._ui.settlement_continue_point)
            ctx.emit("INFO", "battle.victory", "Battle victory confirmed; dismissed settlement.")
            return BattleStepResult.VICTORY

        # Active battle screen: ensure AUTO is enabled.
        auto_match = try_match_template(frame, ctx.matcher, self._ui.auto_off_template)
        if auto_match is not None:
            if auto_match.matched and auto_match.box is not None:
                ctx.check_cancelled()
                ctx.controller.click(auto_match.box.center)
                ctx.emit("INFO", "battle.auto", "Enabled AUTO toggle via template match.")
        else:
            for keyword in self._ui.auto_ocr_keywords:
                hit = ctx.ocr.find_text(frame, self._ui.auto_roi, keyword)
                if hit is None:
                    continue
                if any(marker in hit.text for marker in _ACTIVE_AUTO_MARKERS):
                    break
                ctx.check_cancelled()
                ctx.controller.click(hit.box.center)
                ctx.emit("INFO", "battle.auto", f"Enabled AUTO toggle via OCR ({hit.text!r}).")
                break

        # Active battle screen: bump speed from 1x if present.
        speed_pt = self._find_any_keyword(
            frame, ctx, self._ui.speed_roi, self._ui.speed_1x_keywords
        )
        if speed_pt is not None:
            ctx.check_cancelled()
            ctx.controller.click(speed_pt)
            ctx.emit("INFO", "battle.speed", "Toggled battle speed away from 1x.")

        ctx.publish_frame(frame, page_id="battle_active")
        return BattleStepResult.CONTINUE
