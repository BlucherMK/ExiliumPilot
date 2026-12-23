"""Battle policy interface and L1 AutoBattlePolicy implementation."""

from __future__ import annotations

from abc import ABC, abstractmethod
from enum import StrEnum

import numpy as np
from pydantic import BaseModel, Field

from exilium_pilot.models.common import Point, Rect
from exilium_pilot.models.vision import OcrBox, TemplateSpec
from exilium_pilot.tasks.base import TaskContext, try_match_template
from exilium_pilot.vision.ocr import fuzzy_similarity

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

    @staticmethod
    def _match_any_keyword(
        boxes: list[OcrBox],
        keywords: tuple[str, ...],
        fuzzy_threshold: float = 0.75,
    ) -> OcrBox | None:
        best_exact: tuple[float, float, OcrBox] | None = None
        best_fuzzy: tuple[float, float, OcrBox] | None = None
        for keyword in keywords:
            if not keyword:
                continue
            for box in boxes:
                sim = fuzzy_similarity(box.text, keyword)
                if keyword in box.text:
                    cand = (sim, box.confidence, box)
                    if best_exact is None or (cand[0], cand[1]) > (best_exact[0], best_exact[1]):
                        best_exact = cand
                elif sim >= fuzzy_threshold:
                    cand = (sim, box.confidence, box)
                    if best_fuzzy is None or (cand[0], cand[1]) > (best_fuzzy[0], best_fuzzy[1]):
                        best_fuzzy = cand
        if best_exact is not None:
            return best_exact[2]
        if best_fuzzy is not None:
            return best_fuzzy[2]
        return None

    def _find_any_keyword(
        self,
        frame: np.ndarray,
        ctx: TaskContext,
        roi: Rect,
        keywords: tuple[str, ...],
    ) -> OcrBox | None:
        boxes = ctx.ocr.read_boxes(frame, roi=roi).boxes
        return self._match_any_keyword(boxes, keywords)

    def step(self, frame: np.ndarray, ctx: TaskContext) -> BattleStepResult:
        ctx.check_cancelled()
        ctx.guard_no_collapse_pieces(frame, task_name="battle")

        # Single OCR pass on settlement_title_roi reused for both defeat and victory checks.
        title_boxes = ctx.ocr.read_boxes(frame, roi=self._ui.settlement_title_roi).boxes
        # Check defeat before settlement page anchor so shared continue prompts stay distinct.
        if self._match_any_keyword(title_boxes, self._ui.defeat_keywords) is not None:
            ctx.publish_frame(frame, page_id="battle_settlement")
            ctx.emit("WARNING", "battle.defeat", "Battle defeat detected on settlement screen.")
            return BattleStepResult.DEFEAT

        victory_hit = self._match_any_keyword(title_boxes, self._ui.victory_keywords)
        continue_hit = self._find_any_keyword(
            frame, ctx, self._ui.settlement_continue_roi, self._ui.continue_keywords
        )
        page_is_settlement = (
            victory_hit is not None
            or continue_hit is not None
            or ctx.page_graph.detect_page(frame).page_id == "battle_settlement"
        )
        if page_is_settlement:
            ctx.publish_frame(frame, page_id="battle_settlement")
            ctx.check_cancelled()
            click_pt = (
                continue_hit.box.center
                if continue_hit is not None
                else self._ui.settlement_continue_point
            )
            ctx.controller.click(click_pt)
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
            auto_hit = self._find_any_keyword(
                frame, ctx, self._ui.auto_roi, self._ui.auto_ocr_keywords
            )
            if auto_hit is not None and not any(
                marker in auto_hit.text for marker in _ACTIVE_AUTO_MARKERS
            ):
                ctx.check_cancelled()
                ctx.controller.click(auto_hit.box.center)
                ctx.emit("INFO", "battle.auto", f"Enabled AUTO toggle via OCR ({auto_hit.text!r}).")

        # Active battle screen: bump speed from 1x if present.
        speed_hit = self._find_any_keyword(
            frame, ctx, self._ui.speed_roi, self._ui.speed_1x_keywords
        )
        if speed_hit is not None:
            ctx.check_cancelled()
            ctx.controller.click(speed_hit.box.center)
            ctx.emit("INFO", "battle.speed", "Toggled battle speed away from 1x.")

        ctx.publish_frame(frame, page_id="battle_active")
        return BattleStepResult.CONTINUE
