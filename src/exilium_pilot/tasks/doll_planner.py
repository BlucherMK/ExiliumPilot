"""Goal-driven doll auto-leveling and breakthrough closed-loop planner."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, Field

from exilium_pilot.models.common import EmergencyStopError, Point, Rect, TaskOutcome
from exilium_pilot.models.tasks import (
    DollGoal,
    DollGoalStatus,
    DollProgressionConfig,
    SupplyStageConfig,
)
from exilium_pilot.models.vision import TemplateSpec
from exilium_pilot.navigation.healer import HardGuardrailError
from exilium_pilot.tasks.base import BaseTask, TaskContext, TaskResult, try_match_template
from exilium_pilot.tasks.supply import SupplyStageTask, SupplyUiConfig
from exilium_pilot.vision.ocr import parse_ratio_text

_GLOBAL_BLOCKER_OUTCOMES = frozenset(
    {
        TaskOutcome.STAMINA_EXHAUSTED,
        TaskOutcome.EMERGENCY_STOP,
        TaskOutcome.HARD_GUARDRAIL_COLLAPSE_PIECES,
        TaskOutcome.HEALER_PAUSED,
    }
)
_COMMANDER_CAP_KEYWORD = "指挥官等级"
_SHORT_KEYWORD = "不足"
_SOURCE_JUMP_OCR_KEYWORDS = ("获取途径", "前往")
_CONFIRM_LEVEL_UP_OCR_KEYWORDS = ("升级", "确认", "确定")
_CONFIRM_BREAKTHROUGH_OCR_KEYWORDS = ("突破", "确认", "确定")


class DollStatus(BaseModel):
    """Observed level state for a single doll in the Refitting Room."""

    doll_name: str
    current_level: int
    level_cap: int
    commander_capped: bool = False


class ResourceDeficit(BaseModel):
    """Gold and material sufficiency snapshot read from a Refitting Room preview."""

    gold_needed: int = 0
    gold_owned: int = 0
    gold_unreadable: bool = False
    materials_unreadable: bool = False
    combat_report_short: bool = False
    breakthrough_mat_short: bool = False


class DollGoalReport(BaseModel):
    """Execution outcome and metrics for a single doll progression goal."""

    doll_name: str
    target_level: int
    status: DollGoalStatus
    current_level: int | None = None
    level_cap: int | None = None
    farm_cycles: int = 0
    reason: str = ""


class RefittingUiConfig(BaseModel):
    """Canonical 1920x1080 ROIs, points, and template specs for the CN Refitting Room UI."""

    doll_list_roi: Rect = Field(default_factory=lambda: Rect(x=40, y=140, w=320, h=860))
    doll_list_drag_start: Point = Field(default_factory=lambda: Point(x=200, y=820))
    doll_list_drag_end: Point = Field(default_factory=lambda: Point(x=200, y=280))
    max_scrolls: int = Field(default=8, ge=0)
    level_ratio_roi: Rect = Field(default_factory=lambda: Rect(x=1400, y=180, w=260, h=70))
    commander_cap_roi: Rect = Field(default_factory=lambda: Rect(x=1360, y=250, w=460, h=60))
    gold_owned_roi: Rect = Field(default_factory=lambda: Rect(x=1260, y=20, w=240, h=60))
    gold_needed_roi: Rect = Field(default_factory=lambda: Rect(x=1460, y=720, w=260, h=60))
    combat_report_ratio_roi: Rect = Field(default_factory=lambda: Rect(x=1400, y=540, w=320, h=80))
    breakthrough_mat_ratio_roi: Rect = Field(
        default_factory=lambda: Rect(x=1400, y=540, w=320, h=80)
    )
    open_level_up_point: Point = Field(default_factory=lambda: Point(x=1620, y=800))
    preview_max_level_point: Point = Field(default_factory=lambda: Point(x=1660, y=420))
    step_level_up_point: Point | None = None
    confirm_level_up_button: TemplateSpec = Field(
        default_factory=lambda: TemplateSpec(
            name="refitting_confirm_level_up",
            path="refitting/btn_confirm_level_up.png",
            roi=Rect(x=1420, y=840, w=420, h=140),
            threshold=0.82,
        )
    )
    open_breakthrough_point: Point = Field(default_factory=lambda: Point(x=1620, y=860))
    confirm_breakthrough_button: TemplateSpec = Field(
        default_factory=lambda: TemplateSpec(
            name="refitting_confirm_breakthrough",
            path="refitting/btn_confirm_breakthrough.png",
            roi=Rect(x=1420, y=840, w=420, h=140),
            threshold=0.82,
        )
    )
    missing_breakthrough_mat_point: Point = Field(default_factory=lambda: Point(x=1480, y=580))
    source_jump_button: TemplateSpec = Field(
        default_factory=lambda: TemplateSpec(
            name="refitting_source_jump",
            path="refitting/btn_source_jump.png",
            roi=Rect(x=700, y=520, w=560, h=220),
            threshold=0.82,
        )
    )


class DollProgressionPlanner(BaseTask):
    """Drives dolls to target levels via Refitting Room UI previews and bounded farming."""

    def __init__(
        self,
        config: DollProgressionConfig,
        *,
        ui: RefittingUiConfig | None = None,
        supply_ui: SupplyUiConfig | None = None,
        supply_task_factory: Callable[[SupplyStageConfig], BaseTask] | None = None,
        max_iterations_per_goal: int = 25,
        ui_settle_sec: float = 0.35,
    ) -> None:
        self.config = config
        self._ui = ui or RefittingUiConfig()
        self._supply_ui = supply_ui
        self._supply_task_factory = supply_task_factory or (
            lambda supply_cfg: SupplyStageTask(supply_cfg, ui=self._supply_ui)
        )
        self._max_iterations_per_goal = max(1, max_iterations_per_goal)
        self._ui_settle_sec = max(0.0, ui_settle_sec)

    @property
    def name(self) -> str:
        return "doll_progression"

    def _build_metrics(self, reports: list[DollGoalReport]) -> dict[str, Any]:
        return {
            "goals": [r.model_dump() for r in reports],
            "completed_count": sum(1 for r in reports if r.status == DollGoalStatus.DONE),
            "blocked_count": sum(1 for r in reports if r.status == DollGoalStatus.BLOCKED),
            "total_farm_cycles": sum(r.farm_cycles for r in reports),
        }

    def _push_progress(
        self,
        ctx: TaskContext,
        reports: list[DollGoalReport],
        active_doll: str | None,
    ) -> None:
        ctx.update_progress(
            {
                "goals": [r.model_dump() for r in reports],
                "active_doll": active_doll,
                "total_farm_cycles": sum(r.farm_cycles for r in reports),
            }
        )

    def _locate_button(
        self,
        frame: np.ndarray,
        ctx: TaskContext,
        spec: TemplateSpec,
        ocr_keywords: tuple[str, ...],
        *,
        fallback_on_miss: bool = False,
    ) -> Point | None:
        match = try_match_template(frame, ctx.matcher, spec)
        if match is not None:
            if match.matched and match.box is not None:
                return match.box.center
            if not fallback_on_miss:
                return None
        for keyword in ocr_keywords:
            hit = ctx.ocr.find_text(frame, spec.roi, keyword)
            if hit is not None:
                return hit.box.center
        return None

    def _is_material_short(
        self, frame: np.ndarray, ctx: TaskContext, roi: Rect
    ) -> Literal["sufficient", "short", "unreadable"]:
        boxes = ctx.ocr.read_boxes(frame, roi=roi).boxes
        if not boxes or not any(box.text.strip() for box in boxes):
            return "unreadable"
        for box in boxes:
            if _SHORT_KEYWORD in box.text:
                return "short"
        for box in boxes:
            ratio = parse_ratio_text(box.text)
            if ratio is not None:
                return "short" if ratio[0] < ratio[1] else "sufficient"
        joined = " ".join(box.text for box in boxes)
        if _SHORT_KEYWORD in joined:
            return "short"
        ratio = parse_ratio_text(joined)
        if ratio is not None:
            return "short" if ratio[0] < ratio[1] else "sufficient"
        return "sufficient"

    def _read_deficit(
        self,
        frame: np.ndarray,
        ctx: TaskContext,
        *,
        mode: Literal["level_up", "breakthrough"],
    ) -> ResourceDeficit:
        raw_gold_owned = ctx.ocr.read_int(frame, self._ui.gold_owned_roi)
        raw_gold_needed = ctx.ocr.read_int(frame, self._ui.gold_needed_roi)
        gold_unreadable = raw_gold_owned is None or raw_gold_needed is None
        gold_owned = raw_gold_owned if raw_gold_owned is not None else 0
        gold_needed = raw_gold_needed if raw_gold_needed is not None else 0
        if mode == "breakthrough":
            bt_status = self._is_material_short(frame, ctx, self._ui.breakthrough_mat_ratio_roi)
            return ResourceDeficit(
                gold_needed=gold_needed,
                gold_owned=gold_owned,
                gold_unreadable=gold_unreadable,
                materials_unreadable=bt_status == "unreadable",
                breakthrough_mat_short=bt_status == "short",
            )
        report_status = self._is_material_short(frame, ctx, self._ui.combat_report_ratio_roi)
        return ResourceDeficit(
            gold_needed=gold_needed,
            gold_owned=gold_owned,
            gold_unreadable=gold_unreadable,
            materials_unreadable=report_status == "unreadable",
            combat_report_short=report_status == "short",
        )

    def _locate_doll(self, ctx: TaskContext, doll_name: str) -> bool:
        for scroll_idx in range(self._ui.max_scrolls + 1):
            ctx.check_cancelled()
            frame = ctx.controller.capture()
            ctx.guard_no_collapse_pieces(frame, task_name=self.name)
            ctx.publish_frame(frame, page_id="refitting_room")

            hit = ctx.ocr.find_text(frame, self._ui.doll_list_roi, doll_name)
            if hit is not None:
                ctx.check_cancelled()
                ctx.controller.click(hit.box.center)
                ctx.sleep_fn(self._ui_settle_sec)
                return True

            if scroll_idx < self._ui.max_scrolls:
                ctx.check_cancelled()
                ctx.controller.drag(self._ui.doll_list_drag_start, self._ui.doll_list_drag_end)
                ctx.sleep_fn(self._ui_settle_sec)
        return False

    def _open_breakthrough_source(
        self,
        preview_frame: np.ndarray,
        ctx: TaskContext,
    ) -> Literal["source_jump", "supply_hub"]:
        ctx.guard_no_collapse_pieces(preview_frame, task_name=self.name)
        ctx.check_cancelled()
        ctx.controller.click(self._ui.missing_breakthrough_mat_point)
        ctx.sleep_fn(self._ui_settle_sec)

        popup_frame = ctx.controller.capture()
        ctx.guard_no_collapse_pieces(popup_frame, task_name=self.name)
        ctx.publish_frame(popup_frame, page_id="refitting_source_popup")

        jump_pt = self._locate_button(
            popup_frame,
            ctx,
            self._ui.source_jump_button,
            _SOURCE_JUMP_OCR_KEYWORDS,
            fallback_on_miss=True,
        )
        if jump_pt is not None:
            ctx.check_cancelled()
            ctx.controller.click(jump_pt)
            ctx.sleep_fn(self._ui_settle_sec)
            return "source_jump"
        ctx.check_cancelled()
        ctx.controller.press_key(0x1B)
        ctx.sleep_fn(self._ui_settle_sec)
        return "supply_hub"

    def _dispatch_supply(
        self,
        ctx: TaskContext,
        report: DollGoalReport,
        reports: list[DollGoalReport],
        supply_cfg: SupplyStageConfig,
    ) -> TaskResult | None:
        supply_task = self._supply_task_factory(supply_cfg)
        ctx.emit(
            "INFO",
            "planner.dispatch_supply",
            f"Dispatching {supply_cfg.resource_type} ({supply_cfg.entry_mode}) "
            f"for {report.doll_name!r}.",
            doll_name=report.doll_name,
            resource_type=supply_cfg.resource_type,
            entry_mode=supply_cfg.entry_mode,
            target_runs=supply_cfg.target_runs,
        )
        sub_result = supply_task.run(ctx)
        report.farm_cycles += 1
        self._push_progress(ctx, reports, report.doll_name)

        if sub_result.outcome in _GLOBAL_BLOCKER_OUTCOMES:
            ctx.emit(
                "WARNING",
                "planner.global_blocker",
                f"Halting progression queue due to {sub_result.outcome.value}.",
                doll_name=report.doll_name,
                outcome=sub_result.outcome.value,
            )
            return TaskResult(
                outcome=sub_result.outcome,
                summary=sub_result.summary,
                metrics=self._build_metrics(reports),
            )

        if sub_result.outcome != TaskOutcome.SUCCESS:
            ctx.emit(
                "WARNING",
                "planner.supply_non_success",
                f"Supply subtask returned {sub_result.outcome.value}; re-inspecting goal.",
                doll_name=report.doll_name,
                outcome=sub_result.outcome.value,
            )
        return None

    def _block_goal(
        self,
        ctx: TaskContext,
        report: DollGoalReport,
        reports: list[DollGoalReport],
        status: DollGoalStatus,
        reason: str,
    ) -> None:
        report.status = status
        report.reason = reason
        self._push_progress(ctx, reports, report.doll_name)
        ctx.emit(
            "INFO" if status == DollGoalStatus.SKIPPED else "WARNING",
            "planner.goal_stopped",
            f"Goal {report.doll_name!r} ended {status.value}: {reason}.",
            doll_name=report.doll_name,
            status=status.value,
            reason=reason,
            farm_cycles=report.farm_cycles,
        )

    def _process_goal(
        self,
        ctx: TaskContext,
        goal: DollGoal,
        report: DollGoalReport,
        reports: list[DollGoalReport],
    ) -> TaskResult | None:
        for _ in range(self._max_iterations_per_goal):
            ctx.check_cancelled()
            if not ctx.page_graph.navigate_to(
                "refitting_room", task_name=self.name, stop_event=ctx.stop_event
            ):
                return TaskResult(
                    outcome=TaskOutcome.HEALER_PAUSED,
                    summary="Navigation to refitting_room paused by healer.",
                    metrics=self._build_metrics(reports),
                )

            if not self._locate_doll(ctx, goal.doll_name):
                self._block_goal(ctx, report, reports, DollGoalStatus.BLOCKED, "DOLL_NOT_FOUND")
                return None

            ctx.check_cancelled()
            status_frame = ctx.controller.capture()
            ctx.guard_no_collapse_pieces(status_frame, task_name=self.name)
            ctx.publish_frame(status_frame, page_id="refitting_room")

            level_ratio = ctx.ocr.read_ratio(status_frame, self._ui.level_ratio_roi)
            if level_ratio is None:
                self._block_goal(ctx, report, reports, DollGoalStatus.BLOCKED, "LEVEL_UNREADABLE")
                return None

            cap_boxes = ctx.ocr.read_boxes(status_frame, roi=self._ui.commander_cap_roi).boxes
            commander_capped = any(_COMMANDER_CAP_KEYWORD in box.text for box in cap_boxes)
            status = DollStatus(
                doll_name=goal.doll_name,
                current_level=level_ratio[0],
                level_cap=level_ratio[1],
                commander_capped=commander_capped,
            )
            report.current_level = status.current_level
            report.level_cap = status.level_cap
            self._push_progress(ctx, reports, goal.doll_name)

            if status.current_level >= goal.target_level:
                report.status = DollGoalStatus.DONE
                self._push_progress(ctx, reports, goal.doll_name)
                ctx.emit(
                    "INFO",
                    "planner.goal_done",
                    f"Reached target level {status.current_level}/{goal.target_level} "
                    f"for {goal.doll_name!r}.",
                    doll_name=goal.doll_name,
                    current_level=status.current_level,
                    level_cap=status.level_cap,
                    farm_cycles=report.farm_cycles,
                )
                return None

            if status.current_level > status.level_cap:
                self._block_goal(
                    ctx, report, reports, DollGoalStatus.BLOCKED, "INVALID_LEVEL_RATIO"
                )
                return None

            mode: Literal["level_up", "breakthrough"]
            if status.current_level == status.level_cap:
                if not goal.allow_breakthrough:
                    self._block_goal(
                        ctx, report, reports, DollGoalStatus.SKIPPED, "BREAKTHROUGH_DISABLED"
                    )
                    return None
                if status.commander_capped:
                    self._block_goal(
                        ctx, report, reports, DollGoalStatus.BLOCKED, "COMMANDER_LEVEL_CAP"
                    )
                    return None
                mode = "breakthrough"
                ctx.check_cancelled()
                ctx.controller.click(self._ui.open_breakthrough_point)
                ctx.sleep_fn(self._ui_settle_sec)
                preview_frame = ctx.controller.capture()
                ctx.guard_no_collapse_pieces(preview_frame, task_name=self.name)
                ctx.publish_frame(preview_frame, page_id="refitting_breakthrough")
            else:
                mode = "level_up"
                ctx.check_cancelled()
                ctx.controller.click(self._ui.open_level_up_point)
                ctx.sleep_fn(self._ui_settle_sec)
                lv_frame = ctx.controller.capture()
                ctx.guard_no_collapse_pieces(lv_frame, task_name=self.name)
                ctx.publish_frame(lv_frame, page_id="refitting_level_up")

                if (
                    goal.target_level < status.level_cap
                    and self._ui.step_level_up_point is not None
                ):
                    clicks_needed = goal.target_level - status.current_level
                    for _ in range(clicks_needed):
                        ctx.check_cancelled()
                        ctx.controller.click(self._ui.step_level_up_point)
                        ctx.sleep_fn(self._ui_settle_sec)
                else:
                    ctx.check_cancelled()
                    ctx.controller.click(self._ui.preview_max_level_point)
                    ctx.sleep_fn(self._ui_settle_sec)
                    if goal.target_level < status.level_cap:
                        ctx.emit(
                            "WARNING",
                            "planner.level_cap_preview",
                            (
                                f"V1 previews up to level_cap={status.level_cap} for "
                                f"{goal.doll_name!r} (target={goal.target_level}) because "
                                "step_level_up_point is not configured."
                            ),
                            doll_name=goal.doll_name,
                            target_level=goal.target_level,
                            level_cap=status.level_cap,
                        )
                preview_frame = ctx.controller.capture()
                ctx.guard_no_collapse_pieces(preview_frame, task_name=self.name)
                ctx.publish_frame(preview_frame, page_id="refitting_level_up")

            deficit = self._read_deficit(preview_frame, ctx, mode=mode)

            # Fail closed if either gold balance or upgrade cost could not be read via OCR.
            if deficit.gold_unreadable:
                self._block_goal(ctx, report, reports, DollGoalStatus.BLOCKED, "GOLD_UNREADABLE")
                return None

            # Fail closed if required material ratio/text could not be read via OCR.
            if deficit.materials_unreadable:
                self._block_goal(
                    ctx, report, reports, DollGoalStatus.BLOCKED, "MATERIALS_UNREADABLE"
                )
                return None

            # Priority 1: Never allow gold balance to drop below min_gold_reserve.
            if deficit.gold_owned - deficit.gold_needed < ctx.safety.min_gold_reserve:
                if not ctx.safety.allow_auto_farm:
                    self._block_goal(
                        ctx, report, reports, DollGoalStatus.BLOCKED, "GOLD_RESERVE_GUARDRAIL"
                    )
                    return None
                if report.farm_cycles >= ctx.safety.max_farm_cycles_per_goal:
                    self._block_goal(
                        ctx, report, reports, DollGoalStatus.BLOCKED, "MAX_FARM_CYCLES_REACHED"
                    )
                    return None
                blocker = self._dispatch_supply(
                    ctx,
                    report,
                    reports,
                    SupplyStageConfig(
                        resource_type="sardis_gold",
                        target_runs=self.config.batch_runs,
                        entry_mode="supply_hub",
                    ),
                )
                if blocker is not None:
                    return blocker
                continue

            # Priority 2: Farm missing Combat Reports or Breakthrough Materials.
            if deficit.combat_report_short or deficit.breakthrough_mat_short:
                if not ctx.safety.allow_auto_farm:
                    self._block_goal(
                        ctx,
                        report,
                        reports,
                        DollGoalStatus.BLOCKED,
                        "INSUFFICIENT_MATERIALS_NO_FARM",
                    )
                    return None
                if report.farm_cycles >= ctx.safety.max_farm_cycles_per_goal:
                    self._block_goal(
                        ctx, report, reports, DollGoalStatus.BLOCKED, "MAX_FARM_CYCLES_REACHED"
                    )
                    return None
                if deficit.combat_report_short:
                    supply_cfg = SupplyStageConfig(
                        resource_type="combat_report",
                        target_runs=self.config.batch_runs,
                        entry_mode="supply_hub",
                    )
                else:
                    entry_mode = self._open_breakthrough_source(preview_frame, ctx)
                    supply_cfg = SupplyStageConfig(
                        resource_type="breakthrough_mat",
                        target_runs=self.config.batch_runs,
                        entry_mode=entry_mode,
                    )
                blocker = self._dispatch_supply(ctx, report, reports, supply_cfg)
                if blocker is not None:
                    return blocker
                continue

            # Priority 3: Materials and gold are sufficient; guard fresh frame before confirm.
            ctx.check_cancelled()
            confirm_check_frame = ctx.controller.capture()
            ctx.guard_no_collapse_pieces(confirm_check_frame, task_name=self.name)
            ctx.publish_frame(
                confirm_check_frame,
                page_id="refitting_breakthrough"
                if mode == "breakthrough"
                else "refitting_level_up",
            )
            confirm_spec = (
                self._ui.confirm_breakthrough_button
                if mode == "breakthrough"
                else self._ui.confirm_level_up_button
            )
            confirm_kws = (
                _CONFIRM_BREAKTHROUGH_OCR_KEYWORDS
                if mode == "breakthrough"
                else _CONFIRM_LEVEL_UP_OCR_KEYWORDS
            )
            confirm_pt = self._locate_button(confirm_check_frame, ctx, confirm_spec, confirm_kws)
            if confirm_pt is None:
                self._block_goal(
                    ctx,
                    report,
                    reports,
                    DollGoalStatus.BLOCKED,
                    f"CONFIRM_BUTTON_NOT_FOUND_{mode.upper()}",
                )
                return None

            ctx.check_cancelled()
            ctx.controller.click(confirm_pt)
            ctx.sleep_fn(self._ui_settle_sec)
            ctx.emit(
                "INFO",
                "planner.confirmed",
                f"Confirmed {mode} for {goal.doll_name!r}.",
                doll_name=goal.doll_name,
                mode=mode,
            )

        self._block_goal(ctx, report, reports, DollGoalStatus.BLOCKED, "MAX_ITERATIONS_REACHED")
        return None

    def run(self, ctx: TaskContext) -> TaskResult:
        reports: list[DollGoalReport] = []
        try:
            for goal in self.config.goals:
                report = DollGoalReport(
                    doll_name=goal.doll_name,
                    target_level=goal.target_level,
                    status=DollGoalStatus.IN_PROGRESS,
                )
                reports.append(report)
                self._push_progress(ctx, reports, goal.doll_name)
                blocker = self._process_goal(ctx, goal, report, reports)
                if blocker is not None:
                    self._push_progress(ctx, reports, None)
                    return blocker
        except EmergencyStopError as exc:
            self._push_progress(ctx, reports, None)
            ctx.emit(
                "WARNING",
                "task.emergency_stop",
                str(exc) or "Emergency stop triggered.",
                task_name=self.name,
            )
            return TaskResult(
                outcome=TaskOutcome.EMERGENCY_STOP,
                summary=str(exc) or "Emergency stop triggered.",
                metrics=self._build_metrics(reports),
            )
        except HardGuardrailError as exc:
            self._push_progress(ctx, reports, None)
            return TaskResult(
                outcome=TaskOutcome.HARD_GUARDRAIL_COLLAPSE_PIECES,
                summary=str(exc),
                metrics=self._build_metrics(reports),
            )

        self._push_progress(ctx, reports, None)

        metrics = self._build_metrics(reports)
        if all(r.status == DollGoalStatus.DONE for r in reports):
            return TaskResult(
                outcome=TaskOutcome.SUCCESS,
                summary=f"Completed {metrics['completed_count']}/{len(reports)} doll goal(s).",
                metrics=metrics,
            )
        return TaskResult(
            outcome=TaskOutcome.PARTIAL_BLOCKED,
            summary=(
                f"Completed {metrics['completed_count']}/{len(reports)} doll goal(s); "
                f"{metrics['blocked_count']} blocked."
            ),
            metrics=metrics,
        )
