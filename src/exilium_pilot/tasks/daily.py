"""MAA-style customizable daily routine orchestrator for ExiliumPilot."""

from __future__ import annotations

import time
from typing import Any

from exilium_pilot.models.common import (
    EmergencyStopError,
    Point,
    TaskOutcome,
)
from exilium_pilot.models.tasks import (
    DailyRoutineConfig,
    DailyStepConfig,
    DailyStepReport,
    DailyStepStatus,
    SupplyStageConfig,
)
from exilium_pilot.models.vision import OcrBox
from exilium_pilot.navigation.healer import HardGuardrailError
from exilium_pilot.tasks.base import BaseTask, TaskContext, TaskResult
from exilium_pilot.tasks.battle_policy import AutoBattlePolicy, BattleStepResult
from exilium_pilot.tasks.daily_presets import build_default_daily_preset
from exilium_pilot.tasks.doll_planner import DollProgressionPlanner
from exilium_pilot.tasks.supply import SupplyStageTask

_DISMISS_POINT = Point(x=960, y=1020)
_NAV_MAX_STEPS = 6


def _find_ocr_keyword(boxes: list[OcrBox], keywords: list[str]) -> OcrBox | None:
    """Return the highest-confidence OCR box containing any keyword in ``keywords``."""
    best: OcrBox | None = None
    for box in boxes:
        text = box.text.strip()
        if not text:
            continue
        if any(kw in text for kw in keywords) and (
            best is None or box.confidence > best.confidence
        ):
            best = box
    return best


class DailyRoutineTask(BaseTask):
    """Executes a user-ordered list of daily routine steps with fault isolation and safety locks."""

    def __init__(self, config: DailyRoutineConfig) -> None:
        self.config = config

    @property
    def name(self) -> str:
        if self.config.preset_id:
            return f"daily_routine:{self.config.preset_id}"
        return "daily_routine"

    def _resolved_steps(self) -> list[DailyStepConfig]:
        if self.config.steps:
            return list(self.config.steps)
        return build_default_daily_preset().steps

    def _publish_progress(
        self,
        ctx: TaskContext,
        reports: list[DailyStepReport],
        preset_id: str,
        preset_name: str,
    ) -> None:
        enabled_total = sum(1 for s in self._resolved_steps() if s.enabled)
        completed = sum(
            1
            for r in reports
            if r.status in (DailyStepStatus.DONE, DailyStepStatus.FAILED, DailyStepStatus.SKIPPED)
        )
        ctx.update_progress(
            {
                "kind": "daily_routine",
                "preset_id": preset_id,
                "preset_name": preset_name,
                "completed_steps": completed,
                "total_steps": len(reports),
                "enabled_steps": enabled_total,
                "steps": [r.model_dump(mode="json") for r in reports],
            }
        )

    def _capture_guarded(self, ctx: TaskContext, page_hint: str) -> Any:
        ctx.check_cancelled()
        frame = ctx.controller.capture()
        ctx.guard_no_collapse_pieces(frame, task_name=self.name)
        ctx.publish_frame(frame, [], page_hint)
        return frame

    def _navigate_safe(self, ctx: TaskContext, target_page: str) -> bool:
        ctx.check_cancelled()
        frame = self._capture_guarded(ctx, target_page)
        detected = ctx.page_graph.detect_page(frame)
        if detected.page_id == target_page:
            return True
        if ctx.page_graph.navigate_to(target_page, max_steps=_NAV_MAX_STEPS):
            return True
        # Attempt recovery back to lobby then navigate once more
        if target_page != "lobby" and ctx.page_graph.navigate_to("lobby", max_steps=_NAV_MAX_STEPS):
            return ctx.page_graph.navigate_to(target_page, max_steps=_NAV_MAX_STEPS)
        return False

    def _click_ocr_sequence(
        self,
        ctx: TaskContext,
        page_id: str,
        keyword_groups: list[list[str]],
        *,
        dismiss_after_each: bool = True,
    ) -> list[str]:
        clicked: list[str] = []
        for group in keyword_groups:
            frame = self._capture_guarded(ctx, page_id)
            boxes = ctx.ocr.read_boxes(frame).boxes
            hit = _find_ocr_keyword(boxes, group)
            if hit is None:
                continue
            ctx.controller.click(hit.box.center)
            clicked.append(hit.text)
            ctx.sleep_fn(0.4)
            # Re-verify no danger modal opened after clicking
            after = self._capture_guarded(ctx, page_id)
            if dismiss_after_each:
                after_boxes = ctx.ocr.read_boxes(after).boxes
                if _find_ocr_keyword(after_boxes, ["点击空白处关闭", "获得道具", "确认"]):
                    ctx.controller.click(_DISMISS_POINT)
                    ctx.sleep_fn(0.25)
        return clicked

    def _run_platoon_checkin(self, ctx: TaskContext) -> tuple[DailyStepStatus, str, dict[str, Any]]:
        if not self._navigate_safe(ctx, "platoon_hub"):
            return DailyStepStatus.FAILED, "未能进入班组界面", {}
        clicked = self._click_ocr_sequence(
            ctx,
            "platoon_hub",
            [["签到", "每日签到"], ["领取补给", "一键领取", "领取"]],
        )
        self._navigate_safe(ctx, "lobby")
        if not clicked:
            return DailyStepStatus.SKIPPED, "班组今日已签到或无可领补给", {"clicked": []}
        return (
            DailyStepStatus.DONE,
            f"班组签到完成（点击：{', '.join(clicked)}）",
            {"clicked": clicked},
        )

    def _run_dispatch_orders(self, ctx: TaskContext) -> tuple[DailyStepStatus, str, dict[str, Any]]:
        if not self._navigate_safe(ctx, "dispatch_orders"):
            return DailyStepStatus.FAILED, "未能进入每日订单/调度界面", {}
        clicked = self._click_ocr_sequence(
            ctx,
            "dispatch_orders",
            [
                ["一键领取", "一键收取", "收取全部"],
                ["一键派遣", "再次派遣", "开始派遣"],
            ],
        )
        self._navigate_safe(ctx, "lobby")
        if not clicked:
            return DailyStepStatus.SKIPPED, "调度室暂无待收取或待派遣订单", {"clicked": []}
        return (
            DailyStepStatus.DONE,
            f"调度收菜派遣完成（{', '.join(clicked)}）",
            {"clicked": clicked},
        )

    def _run_shop_free_pack(self, ctx: TaskContext) -> tuple[DailyStepStatus, str, dict[str, Any]]:
        if not self._navigate_safe(ctx, "shop_hub"):
            return DailyStepStatus.FAILED, "未能进入商城界面", {}
        frame = self._capture_guarded(ctx, "shop_hub")
        boxes = ctx.ocr.read_boxes(frame).boxes
        # Strict safety rule: ONLY click items explicitly labeled 免费, never guess or click priced goods
        free_box = _find_ocr_keyword(boxes, ["免费", "每日免费"])
        if free_box is None:
            self._navigate_safe(ctx, "lobby")
            return (
                DailyStepStatus.SKIPPED,
                "未检测到「免费」标识补给，已安全跳过以防误消费",
                {"claimed": False},
            )
        ctx.controller.click(free_box.box.center)
        ctx.sleep_fn(0.4)
        after = self._capture_guarded(ctx, "shop_hub")
        after_boxes = ctx.ocr.read_boxes(after).boxes
        confirm_box = _find_ocr_keyword(after_boxes, ["免费领取", "确认", "领取"])
        if confirm_box is not None:
            ctx.controller.click(confirm_box.box.center)
            ctx.sleep_fn(0.3)
            self._capture_guarded(ctx, "shop_hub")
            ctx.controller.click(_DISMISS_POINT)
        self._navigate_safe(ctx, "lobby")
        return DailyStepStatus.DONE, "已领取商城每日免费补给", {"claimed": True}

    def _run_mail_claim(self, ctx: TaskContext) -> tuple[DailyStepStatus, str, dict[str, Any]]:
        if not self._navigate_safe(ctx, "mail_box"):
            return DailyStepStatus.FAILED, "未能进入邮箱界面", {}
        clicked = self._click_ocr_sequence(
            ctx,
            "mail_box",
            [["一键领取", "全部领取"]],
        )
        self._navigate_safe(ctx, "lobby")
        if not clicked:
            return DailyStepStatus.SKIPPED, "邮箱暂无未领附件", {"claimed": False}
        return DailyStepStatus.DONE, "邮箱附件已一键领取", {"claimed": True}

    def _run_combat_exercise(
        self, ctx: TaskContext, step: DailyStepConfig
    ) -> tuple[DailyStepStatus, str, dict[str, Any]]:
        if not self._navigate_safe(ctx, "combat_exercise"):
            return DailyStepStatus.FAILED, "未能进入实兵演习界面", {}
        battle_policy = AutoBattlePolicy()
        completed = 0
        for _ in range(step.exercise_runs):
            frame = self._capture_guarded(ctx, "combat_exercise")
            boxes = ctx.ocr.read_boxes(frame).boxes
            start_btn = _find_ocr_keyword(boxes, ["开始作战", "挑战", "出击"])
            if start_btn is None:
                break
            ctx.controller.click(start_btn.box.center)
            ctx.sleep_fn(0.5)
            battle_outcome = BattleStepResult.CONTINUE
            for _tick in range(120):
                b_frame = self._capture_guarded(ctx, "battle_active")
                battle_outcome = battle_policy.step(b_frame, ctx)
                if battle_outcome != BattleStepResult.CONTINUE:
                    break
                ctx.sleep_fn(1.0)
            if battle_outcome != BattleStepResult.VICTORY:
                self._navigate_safe(ctx, "lobby")
                return (
                    DailyStepStatus.FAILED,
                    f"实兵演习第 {completed + 1} 场异常结束：{battle_outcome.value}",
                    {"completed_runs": completed},
                )
            completed += 1
        # Claim exercise supply reward if visible
        self._click_ocr_sequence(ctx, "combat_exercise", [["演习补给", "一键领取", "领取"]])
        self._navigate_safe(ctx, "lobby")
        if completed == 0:
            return (
                DailyStepStatus.SKIPPED,
                "实兵演习今日次数已用完或未找到出击入口",
                {"completed_runs": 0},
            )
        return (
            DailyStepStatus.DONE,
            f"完成实兵演习 {completed} 场",
            {"completed_runs": completed},
        )

    def _run_stamina_spend(
        self, ctx: TaskContext, step: DailyStepConfig
    ) -> tuple[DailyStepStatus, str, dict[str, Any]]:
        sub_task: BaseTask
        if step.stamina_mode == "doll_progression" and step.doll_progression is not None:
            sub_task = DollProgressionPlanner(step.doll_progression)
        else:
            supply_cfg = step.supply or SupplyStageConfig(
                resource_type="combat_report",
                run_mode="sweep_preferred",
                target_runs=3,
                entry_mode="supply_hub",
            )
            sub_task = SupplyStageTask(supply_cfg)

        sub_result = sub_task.run(ctx)
        if sub_result.outcome == TaskOutcome.HARD_GUARDRAIL_COLLAPSE_PIECES:
            raise HardGuardrailError(sub_result.summary)
        if sub_result.outcome == TaskOutcome.EMERGENCY_STOP:
            raise EmergencyStopError(sub_result.summary)
        if sub_result.outcome in (
            TaskOutcome.SUCCESS,
            TaskOutcome.STAMINA_EXHAUSTED,
            TaskOutcome.PARTIAL_BLOCKED,
        ):
            return DailyStepStatus.DONE, sub_result.summary, dict(sub_result.metrics)
        return DailyStepStatus.FAILED, sub_result.summary, dict(sub_result.metrics)

    def _run_daily_rewards(self, ctx: TaskContext) -> tuple[DailyStepStatus, str, dict[str, Any]]:
        if not self._navigate_safe(ctx, "daily_missions"):
            return DailyStepStatus.FAILED, "未能进入日常委托/战令界面", {}
        clicked = self._click_ocr_sequence(
            ctx,
            "daily_missions",
            [["一键领取", "全部领取"], ["远航巡录", "巡录"], ["一键领取", "领取奖励"]],
        )
        self._navigate_safe(ctx, "lobby")
        if not clicked:
            return DailyStepStatus.SKIPPED, "日常委托与战令暂无待领奖励", {"clicked": []}
        return (
            DailyStepStatus.DONE,
            f"已领取日常/战令奖励（{', '.join(clicked)}）",
            {"clicked": clicked},
        )

    def _run_custom_action(
        self, ctx: TaskContext, step: DailyStepConfig
    ) -> tuple[DailyStepStatus, str, dict[str, Any]]:
        target = step.target_page or "lobby"
        if not self._navigate_safe(ctx, target):
            return DailyStepStatus.FAILED, f"自定义步骤未能导航至页面 {target}", {}
        if not step.click_keywords:
            return DailyStepStatus.DONE, f"已到达自定义页面 {target}", {"clicked": []}
        clicked = self._click_ocr_sequence(
            ctx,
            target,
            [[kw] for kw in step.click_keywords],
        )
        self._navigate_safe(ctx, "lobby")
        if not clicked:
            return DailyStepStatus.SKIPPED, "未匹配到自定义点击关键词", {"clicked": []}
        return (
            DailyStepStatus.DONE,
            f"自定义动作执行完成（{', '.join(clicked)}）",
            {"clicked": clicked},
        )

    def _execute_step(
        self, ctx: TaskContext, step: DailyStepConfig
    ) -> tuple[DailyStepStatus, str, dict[str, Any]]:
        if step.kind == "platoon_checkin":
            return self._run_platoon_checkin(ctx)
        if step.kind == "dispatch_orders":
            return self._run_dispatch_orders(ctx)
        if step.kind == "shop_free_pack":
            return self._run_shop_free_pack(ctx)
        if step.kind == "mail_claim":
            return self._run_mail_claim(ctx)
        if step.kind == "combat_exercise":
            return self._run_combat_exercise(ctx, step)
        if step.kind == "stamina_spend":
            return self._run_stamina_spend(ctx, step)
        if step.kind == "daily_rewards":
            return self._run_daily_rewards(ctx)
        return self._run_custom_action(ctx, step)

    def run(self, ctx: TaskContext) -> TaskResult:
        """Execute all configured steps in order and return a structured daily summary report."""
        t0 = time.monotonic()
        steps = self._resolved_steps()
        preset_id = self.config.preset_id or "custom"
        preset_name = self.config.preset_name or "自定义每日一条龙"
        reports = [
            DailyStepReport(
                step_id=s.id,
                kind=s.kind,
                label=s.label,
                status=DailyStepStatus.PENDING if s.enabled else DailyStepStatus.SKIPPED,
                summary="" if s.enabled else "已关闭",
            )
            for s in steps
        ]
        self._publish_progress(ctx, reports, preset_id, preset_name)
        ctx.emit(
            "INFO",
            "daily.started",
            f"开始执行一条龙方案：{preset_name}（共 {len(steps)} 项）",
            preset_id=preset_id,
            preset_name=preset_name,
        )

        halted_on_error = False
        for idx, step in enumerate(steps):
            ctx.check_cancelled()
            if not step.enabled:
                continue

            reports[idx].status = DailyStepStatus.RUNNING
            reports[idx].summary = "执行中"
            self._publish_progress(ctx, reports, preset_id, preset_name)
            step_t0 = time.monotonic()

            try:
                status_val, summary, step_metrics = self._execute_step(ctx, step)
            except (EmergencyStopError, HardGuardrailError):
                reports[idx].status = DailyStepStatus.FAILED
                reports[idx].summary = "触发急停或安全红线中止"
                reports[idx].elapsed_sec = round(time.monotonic() - step_t0, 2)
                self._publish_progress(ctx, reports, preset_id, preset_name)
                raise
            except Exception as exc:  # noqa: BLE001 - isolate non-fatal step errors when enabled
                status_val = DailyStepStatus.FAILED
                summary = str(exc) or type(exc).__name__
                step_metrics = {}
                ctx.emit(
                    "WARNING",
                    "daily.step_error",
                    f"步骤「{step.label}」执行异常：{summary}",
                    step_id=step.id,
                    kind=step.kind,
                )

            reports[idx].status = status_val
            reports[idx].summary = summary
            reports[idx].elapsed_sec = round(time.monotonic() - step_t0, 2)
            reports[idx].metrics = step_metrics
            self._publish_progress(ctx, reports, preset_id, preset_name)
            ctx.emit(
                "INFO" if status_val != DailyStepStatus.FAILED else "WARNING",
                "daily.step_finished",
                f"步骤「{step.label}」-> {status_val.value}: {summary}",
                step_id=step.id,
                status=status_val.value,
            )

            if status_val == DailyStepStatus.FAILED and not self.config.continue_on_step_error:
                halted_on_error = True
                break

        done_count = sum(1 for r in reports if r.status == DailyStepStatus.DONE)
        skipped_count = sum(1 for r in reports if r.status == DailyStepStatus.SKIPPED)
        failed_count = sum(1 for r in reports if r.status == DailyStepStatus.FAILED)
        elapsed = round(time.monotonic() - t0, 2)

        if halted_on_error:
            outcome = TaskOutcome.FAILED
        elif failed_count > 0:
            outcome = TaskOutcome.PARTIAL_BLOCKED
        else:
            outcome = TaskOutcome.SUCCESS

        summary_text = (
            f"「{preset_name}」执行结束：完成 {done_count} 项，"
            f"跳过 {skipped_count} 项，异常 {failed_count} 项（耗时 {elapsed:.1f}s）。"
        )
        return TaskResult(
            outcome=outcome,
            summary=summary_text,
            metrics={
                "preset_id": preset_id,
                "preset_name": preset_name,
                "done_count": done_count,
                "skipped_count": skipped_count,
                "failed_count": failed_count,
                "elapsed_sec": elapsed,
                "steps": [r.model_dump(mode="json") for r in reports],
            },
        )
