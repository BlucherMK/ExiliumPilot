"""Supply stage farming task supporting sweep-preferred and auto-battle fallback."""

from __future__ import annotations

from typing import Literal

import numpy as np
from pydantic import BaseModel, Field

from exilium_pilot.models.common import EmergencyStopError, Point, Rect, TaskOutcome
from exilium_pilot.models.tasks import ResourceType, SupplyStageConfig
from exilium_pilot.models.vision import TemplateSpec
from exilium_pilot.navigation.healer import HardGuardrailError
from exilium_pilot.navigation.schema import RecoveryAction
from exilium_pilot.tasks.base import BaseTask, TaskContext, TaskResult, try_match_template
from exilium_pilot.tasks.battle_policy import AutoBattlePolicy, BattlePolicy, BattleStepResult

_SweepResult = Literal["unavailable", "completed", "unrecognized"]

_MAX_TOTAL_RUNS = 100
_DEFAULT_STAGE_COST = 20
_SWEEP_OCR_KEYWORDS = ("自律", "扫荡")
_CONFIRM_OCR_KEYWORDS = ("确认", "确定")
_CONTINUE_OCR_KEYWORD = "点击空白处继续"
_START_BATTLE_OCR = "开始作战"
_DEPLOY_OCR = "出击"


def _default_resource_page_map() -> dict[ResourceType, str]:
    return {
        "combat_report": "supply_combat_report",
        "sardis_gold": "supply_sardis_gold",
        "breakthrough_mat": "supply_breakthrough",
        "attachment": "supply_attachment",
    }


class SupplyUiConfig(BaseModel):
    """Canonical 1920x1080 ROIs, template specs, and page mappings for supply stages."""

    stamina_roi: Rect = Field(default_factory=lambda: Rect(x=1400, y=20, w=260, h=70))
    stage_cost_roi: Rect = Field(default_factory=lambda: Rect(x=1520, y=800, w=240, h=60))
    sweep_button: TemplateSpec = Field(
        default_factory=lambda: TemplateSpec(
            name="supply_sweep_btn",
            path="supply/btn_sweep.png",
            roi=Rect(x=1200, y=860, w=260, h=140),
            threshold=0.82,
        )
    )
    sweep_confirm_button: TemplateSpec = Field(
        default_factory=lambda: TemplateSpec(
            name="supply_sweep_confirm",
            path="supply/btn_sweep_confirm.png",
            roi=Rect(x=980, y=640, w=400, h=160),
            threshold=0.82,
        )
    )
    start_battle_button: TemplateSpec = Field(
        default_factory=lambda: TemplateSpec(
            name="supply_start_battle",
            path="supply/btn_start_battle.png",
            roi=Rect(x=1400, y=860, w=460, h=160),
            threshold=0.82,
        )
    )
    battle_prep_start_button: TemplateSpec = Field(
        default_factory=lambda: TemplateSpec(
            name="battle_prep_start",
            path="battle/btn_deploy.png",
            roi=Rect(x=1460, y=860, w=400, h=160),
            threshold=0.82,
        )
    )
    settlement_continue_point: Point = Field(default_factory=lambda: Point(x=960, y=920))
    resource_page_map: dict[ResourceType, str] = Field(default_factory=_default_resource_page_map)


class SupplyStageTask(BaseTask):
    """Farms a supply stage via sweep when available, otherwise falls back to ``BattlePolicy``."""

    def __init__(
        self,
        config: SupplyStageConfig,
        *,
        battle_policy: BattlePolicy | None = None,
        ui: SupplyUiConfig | None = None,
        max_battle_polls: int = 120,
        poll_interval_sec: float = 1.0,
    ) -> None:
        self.config = config
        self._battle_policy = battle_policy or AutoBattlePolicy()
        self._ui = ui or SupplyUiConfig()
        self._max_battle_polls = max(1, max_battle_polls)
        self._poll_interval_sec = max(0.0, poll_interval_sec)

    @property
    def name(self) -> str:
        return f"supply:{self.config.resource_type}"

    def _metrics(self, runs: int, spent: int) -> dict[str, int | str]:
        return {
            "runs_completed": runs,
            "stamina_spent": spent,
            "resource_type": self.config.resource_type,
        }

    def _locate_button(
        self,
        frame: np.ndarray,
        ctx: TaskContext,
        spec: TemplateSpec,
        ocr_keywords: tuple[str, ...],
    ) -> Point | None:
        match = try_match_template(frame, ctx.matcher, spec)
        if match is not None:
            return match.box.center if (match.matched and match.box is not None) else None
        for keyword in ocr_keywords:
            hit = ctx.ocr.find_text(frame, spec.roi, keyword)
            if hit is not None:
                return hit.box.center
        return None

    def _run_sweep(
        self,
        frame: np.ndarray,
        ctx: TaskContext,
        target_page: str,
    ) -> tuple[_SweepResult, np.ndarray | None]:
        sweep_pt = self._locate_button(frame, ctx, self._ui.sweep_button, _SWEEP_OCR_KEYWORDS)
        if sweep_pt is None:
            return ("unavailable", None)

        ctx.check_cancelled()
        ctx.controller.click(sweep_pt)
        ctx.sleep_fn(self._poll_interval_sec)
        ctx.check_cancelled()

        confirm_frame = ctx.controller.capture()
        ctx.guard_no_collapse_pieces(confirm_frame, task_name=self.name)
        ctx.publish_frame(confirm_frame, page_id=target_page)

        confirm_pt = self._locate_button(
            confirm_frame,
            ctx,
            self._ui.sweep_confirm_button,
            _CONFIRM_OCR_KEYWORDS,
        )
        if confirm_pt is None:
            continue_hit = ctx.ocr.find_text(confirm_frame, None, _CONTINUE_OCR_KEYWORD)
            if continue_hit is not None:
                confirm_pt = continue_hit.box.center

        if confirm_pt is None:
            ctx.emit(
                "WARNING",
                "supply.sweep_unrecognized",
                f"Sweep confirmation unrecognized on {target_page!r}; refusing blind click.",
                resource_type=self.config.resource_type,
            )
            return ("unrecognized", confirm_frame)

        ctx.check_cancelled()
        ctx.controller.click(confirm_pt)
        ctx.sleep_fn(self._poll_interval_sec)
        return ("completed", confirm_frame)

    def _enter_battle(
        self,
        frame: np.ndarray,
        ctx: TaskContext,
        target_page: str,
    ) -> bool:
        start_pt = self._locate_button(
            frame, ctx, self._ui.start_battle_button, (_START_BATTLE_OCR,)
        )
        if start_pt is not None:
            ctx.check_cancelled()
            ctx.controller.click(start_pt)
            ctx.sleep_fn(self._poll_interval_sec)
            ctx.check_cancelled()
            next_frame = ctx.controller.capture()
            ctx.guard_no_collapse_pieces(next_frame, task_name=self.name)
            ctx.publish_frame(next_frame, page_id="battle_prep")

            deploy_pt = self._locate_button(
                next_frame, ctx, self._ui.battle_prep_start_button, (_DEPLOY_OCR,)
            )
            if deploy_pt is not None:
                ctx.check_cancelled()
                ctx.controller.click(deploy_pt)
                ctx.sleep_fn(self._poll_interval_sec)
            return True

        deploy_pt = self._locate_button(
            frame, ctx, self._ui.battle_prep_start_button, (_DEPLOY_OCR,)
        )
        if deploy_pt is not None:
            ctx.check_cancelled()
            ctx.controller.click(deploy_pt)
            ctx.sleep_fn(self._poll_interval_sec)
            return True

        ctx.emit(
            "WARNING",
            "supply.no_start_button",
            f"Neither sweep nor start-battle button found on {target_page!r}.",
            resource_type=self.config.resource_type,
        )
        return False

    def run(self, ctx: TaskContext) -> TaskResult:
        runs = 0
        spent = 0
        target_page = self._ui.resource_page_map[self.config.resource_type]
        max_runs = (
            min(self.config.target_runs, _MAX_TOTAL_RUNS)
            if self.config.target_runs is not None
            else _MAX_TOTAL_RUNS
        )

        try:
            ctx.check_cancelled()
            if self.config.sub_category is not None or self.config.stage_tier != "highest":
                ctx.emit(
                    "WARNING",
                    "supply.selector_notice",
                    (
                        "V1 farms the currently active stage slot; custom "
                        f"sub_category={self.config.sub_category!r} and "
                        f"stage_tier={self.config.stage_tier!r} require V1.1 tier selectors."
                    ),
                    sub_category=self.config.sub_category,
                    stage_tier=self.config.stage_tier,
                )
            if self.config.entry_mode == "supply_hub" and not ctx.page_graph.navigate_to(
                target_page, task_name=self.name, stop_event=ctx.stop_event
            ):
                return TaskResult(
                    outcome=TaskOutcome.HEALER_PAUSED,
                    summary=f"Navigation to {target_page} paused by healer.",
                    metrics=self._metrics(runs, spent),
                )

            while runs < max_runs:
                ctx.check_cancelled()
                frame = ctx.controller.capture()
                ctx.guard_no_collapse_pieces(frame, task_name=self.name)
                ctx.publish_frame(frame, page_id=target_page)

                ratio = ctx.ocr.read_ratio(frame, self._ui.stamina_roi)
                current_stamina = ratio[0] if ratio is not None else None
                parsed_cost = ctx.ocr.read_int(frame, self._ui.stage_cost_roi)
                stage_cost = (
                    parsed_cost
                    if parsed_cost is not None and parsed_cost > 0
                    else _DEFAULT_STAGE_COST
                )

                # Immutable V1 guardrail: never trigger stamina refill.
                if current_stamina is not None and (
                    current_stamina < stage_cost
                    or current_stamina - stage_cost < ctx.safety.stamina_floor
                ):
                    ctx.emit(
                        "INFO",
                        "supply.stamina_exhausted",
                        (
                            f"Stopping before run {runs + 1}: stamina={current_stamina}, "
                            f"cost={stage_cost}, floor={ctx.safety.stamina_floor}."
                        ),
                        runs_completed=runs,
                        stamina_spent=spent,
                        current_stamina=current_stamina,
                        stage_cost=stage_cost,
                        stamina_floor=ctx.safety.stamina_floor,
                    )
                    return TaskResult(
                        outcome=TaskOutcome.STAMINA_EXHAUSTED,
                        summary=(
                            f"Stopped at stamina floor after {runs} run(s) "
                            f"(stamina={current_stamina}, cost={stage_cost}, "
                            f"floor={ctx.safety.stamina_floor})."
                        ),
                        metrics=self._metrics(runs, spent),
                    )

                sweep_status: _SweepResult = "unavailable"
                confirm_frame: np.ndarray | None = None
                if self.config.run_mode == "sweep_preferred":
                    sweep_status, confirm_frame = self._run_sweep(frame, ctx, target_page)

                if sweep_status == "completed":
                    runs += 1
                    spent += stage_cost
                    ctx.emit(
                        "INFO",
                        "supply.run_completed",
                        f"Completed sweep run {runs}/{max_runs}.",
                        mode="sweep",
                        runs_completed=runs,
                        stamina_spent=spent,
                    )
                    continue

                if sweep_status == "unrecognized":
                    assert confirm_frame is not None
                    recovery = ctx.healer.try_recover(confirm_frame, task_name=self.name)
                    if recovery == RecoveryAction.HARD_GUARDRAIL_ABORT:
                        return TaskResult(
                            outcome=TaskOutcome.HARD_GUARDRAIL_COLLAPSE_PIECES,
                            summary="Hard guardrail triggered during sweep confirmation recovery.",
                            metrics=self._metrics(runs, spent),
                        )
                    if recovery == RecoveryAction.PAUSED_WITH_SNAPSHOT:
                        return TaskResult(
                            outcome=TaskOutcome.HEALER_PAUSED,
                            summary="Sweep confirmation unrecognized; healer paused with snapshot.",
                            metrics=self._metrics(runs, spent),
                        )
                    return TaskResult(
                        outcome=TaskOutcome.FAILED,
                        summary=f"Sweep confirmation modal unrecognized on {target_page}.",
                        metrics=self._metrics(runs, spent),
                    )

                if not self._enter_battle(frame, ctx, target_page):
                    return TaskResult(
                        outcome=TaskOutcome.FAILED,
                        summary=f"Start battle button not found on {target_page}.",
                        metrics=self._metrics(runs, spent),
                    )

                won = False
                for _ in range(self._max_battle_polls):
                    ctx.check_cancelled()
                    battle_frame = ctx.controller.capture()
                    # AutoBattlePolicy.step() is self-guarding; avoid duplicate full-frame OCR.
                    if not isinstance(self._battle_policy, AutoBattlePolicy):
                        ctx.guard_no_collapse_pieces(battle_frame, task_name=self.name)
                    step = self._battle_policy.step(battle_frame, ctx)
                    if step == BattleStepResult.VICTORY:
                        won = True
                        ctx.sleep_fn(self._poll_interval_sec)
                        break
                    if step == BattleStepResult.DEFEAT:
                        ctx.emit(
                            "WARNING",
                            "supply.battle_defeat",
                            f"Battle defeat on run {runs + 1}.",
                            runs_completed=runs,
                        )
                        return TaskResult(
                            outcome=TaskOutcome.FAILED,
                            summary=f"Battle ended in defeat after {runs} run(s).",
                            metrics=self._metrics(runs, spent),
                        )
                    if step == BattleStepResult.ABORT:
                        ctx.emit(
                            "WARNING",
                            "supply.battle_abort",
                            f"Battle policy aborted on run {runs + 1}.",
                            runs_completed=runs,
                        )
                        return TaskResult(
                            outcome=TaskOutcome.FAILED,
                            summary=f"Battle policy aborted after {runs} run(s).",
                            metrics=self._metrics(runs, spent),
                        )
                    ctx.sleep_fn(self._poll_interval_sec)

                if not won:
                    return TaskResult(
                        outcome=TaskOutcome.FAILED,
                        summary=f"Battle did not complete within {self._max_battle_polls} polls.",
                        metrics=self._metrics(runs, spent),
                    )

                runs += 1
                spent += stage_cost
                ctx.emit(
                    "INFO",
                    "supply.run_completed",
                    f"Completed auto-battle run {runs}/{max_runs}.",
                    mode="auto_battle",
                    runs_completed=runs,
                    stamina_spent=spent,
                )

            ctx.emit(
                "INFO",
                "supply.completed",
                f"Completed {runs} run(s) of {self.config.resource_type}.",
                runs_completed=runs,
                stamina_spent=spent,
            )
            return TaskResult(
                outcome=TaskOutcome.SUCCESS,
                summary=f"Completed {runs} run(s) of {self.config.resource_type}.",
                metrics=self._metrics(runs, spent),
            )
        except EmergencyStopError as exc:
            ctx.emit(
                "WARNING",
                "task.emergency_stop",
                str(exc) or "Emergency stop triggered.",
                task_name=self.name,
                runs_completed=runs,
            )
            return TaskResult(
                outcome=TaskOutcome.EMERGENCY_STOP,
                summary=str(exc) or "Emergency stop triggered.",
                metrics=self._metrics(runs, spent),
            )
        except HardGuardrailError as exc:
            # DeterministicHealer.guard_no_danger_keyword already emitted the ERROR event.
            return TaskResult(
                outcome=TaskOutcome.HARD_GUARDRAIL_COLLAPSE_PIECES,
                summary=str(exc),
                metrics=self._metrics(runs, spent),
            )
