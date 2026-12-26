import { useRef, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  CheckCircle2,
  Package,
  Play,
  Plus,
  Trash2,
  Users,
} from "lucide-react";

import {
  ApiError,
  apiClient,
  type DollGoal,
  type DollGoalReport,
  type DollGoalStatus,
  type EngineStatusPayload,
  type ResourceType,
} from "../api/client";
import { HoloSurface } from "./HoloSurface";
import { ProgressRing, StabilitySegmentedBar } from "./TacticalIcons";

interface TaskCenterPanelProps {
  status: EngineStatusPayload | null;
  onRefreshStatus: () => Promise<void>;
}

type TaskTab = "doll_progression" | "supply";

interface EditableGoal extends DollGoal {
  uid: number;
}

const RESOURCE_OPTIONS: Array<{ value: ResourceType; label: string }> = [
  { value: "combat_report", label: "作战报告 (经验材料)" },
  { value: "sardis_gold", label: "萨狄斯金 (通用货币)" },
  { value: "breakthrough_mat", label: "心智突破材料 (存续痕迹)" },
  { value: "attachment", label: "武器配件 (校准副本)" },
];

const GOAL_STATUS_META: Record<
  DollGoalStatus,
  {
    label: string;
    textColor: string;
    barTone: "orange" | "emerald" | "red" | "cyan";
  }
> = {
  PENDING: { label: "队列等待", textColor: "text-ink-muted", barTone: "cyan" },
  IN_PROGRESS: {
    label: "养成进行中",
    textColor: "text-elmo-orange-bright",
    barTone: "orange",
  },
  DONE: {
    label: "已达成目标",
    textColor: "text-status-ok",
    barTone: "emerald",
  },
  SKIPPED: {
    label: "已按策略跳过",
    textColor: "text-optical-cyan",
    barTone: "cyan",
  },
  BLOCKED: {
    label: "触发阻塞",
    textColor: "text-status-danger",
    barTone: "red",
  },
};

function extractGoalReports(
  status: EngineStatusPayload | null,
): DollGoalReport[] {
  const liveRaw = status?.task.progress?.goals;
  const fallbackRaw = status?.task.last_result?.metrics?.goals;
  const raw =
    Array.isArray(liveRaw) && liveRaw.length > 0 ? liveRaw : fallbackRaw;
  if (!Array.isArray(raw)) return [];
  return raw.filter((item): item is DollGoalReport => {
    return (
      typeof item === "object" &&
      item !== null &&
      "doll_name" in item &&
      "status" in item
    );
  });
}

export function TaskCenterPanel({
  status,
  onRefreshStatus,
}: TaskCenterPanelProps) {
  const nextUidRef = useRef(2);
  const [activeTab, setActiveTab] = useState<TaskTab>("doll_progression");

  const [goals, setGoals] = useState<EditableGoal[]>([
    { uid: 1, doll_name: "可露凯", target_level: 60, allow_breakthrough: true },
  ]);
  const [batchRuns, setBatchRuns] = useState("3");

  const [resourceType, setResourceType] =
    useState<ResourceType>("combat_report");
  const [subCategory, setSubCategory] = useState("");
  const [useHighestTier, setUseHighestTier] = useState(true);
  const [customTier, setCustomTier] = useState("1");
  const [runMode, setRunMode] = useState<"sweep_preferred" | "auto_battle_only">(
    "sweep_preferred",
  );
  const [entryMode, setEntryMode] = useState<"supply_hub" | "source_jump">(
    "supply_hub",
  );
  const [runUntilFloor, setRunUntilFloor] = useState(false);
  const [targetRuns, setTargetRuns] = useState("3");

  const [submitting, setSubmitting] = useState(false);
  const [feedback, setFeedback] = useState<{
    kind: "ok" | "error";
    text: string;
  } | null>(null);

  const isReadonly = status?.security.lan_readonly ?? false;
  const isRunning =
    status?.task.status === "RUNNING" || status?.task.status === "STOPPING";
  const goalReports = extractGoalReports(status);

  const updateGoal = (uid: number, patch: Partial<DollGoal>) => {
    setGoals((prev) =>
      prev.map((item) => (item.uid === uid ? { ...item, ...patch } : item)),
    );
  };

  const addGoal = () => {
    const uid = nextUidRef.current++;
    setGoals((prev) => [
      ...prev,
      { uid, doll_name: "", target_level: 60, allow_breakthrough: true },
    ]);
  };

  const removeGoal = (uid: number) => {
    setGoals((prev) => prev.filter((item) => item.uid !== uid));
  };

  const moveGoal = (index: number, dir: -1 | 1) => {
    setGoals((prev) => {
      const target = index + dir;
      if (target < 0 || target >= prev.length) return prev;
      const copy = [...prev];
      const [item] = copy.splice(index, 1);
      copy.splice(target, 0, item);
      return copy;
    });
  };

  const handleStartDollProgression = async (e: React.FormEvent) => {
    e.preventDefault();
    if (isReadonly || isRunning) return;
    setFeedback(null);

    const cleanedGoals = goals
      .map((g) => ({
        doll_name: g.doll_name.trim(),
        target_level: Math.min(60, Math.max(1, Math.round(g.target_level))),
        allow_breakthrough: g.allow_breakthrough,
      }))
      .filter((g) => g.doll_name.length > 0);

    if (cleanedGoals.length === 0) {
      setFeedback({ kind: "error", text: "请至少填写一名人形目标名称" });
      return;
    }
    const parsedBatch = Number.parseInt(batchRuns, 10);
    if (Number.isNaN(parsedBatch) || parsedBatch < 1 || parsedBatch > 20) {
      setFeedback({ kind: "error", text: "单批补刷次数必须在 1 到 20 之间" });
      return;
    }

    setSubmitting(true);
    try {
      await apiClient.startTask({
        kind: "doll_progression",
        goals: cleanedGoals,
        batch_runs: parsedBatch,
      });
      setFeedback({
        kind: "ok",
        text: `已派发整备室养成队列，共 ${cleanedGoals.length} 名人形目标`,
      });
      await onRefreshStatus();
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? `[${err.status}] ${err.detail}`
          : err instanceof Error
            ? err.message
            : "启动失败";
      setFeedback({ kind: "error", text: msg });
    } finally {
      setSubmitting(false);
    }
  };

  const handleStartSupply = async (e: React.FormEvent) => {
    e.preventDefault();
    if (isReadonly || isRunning) return;
    setFeedback(null);

    let stageTier: number | "highest" = "highest";
    if (!useHighestTier) {
      const parsed = Number.parseInt(customTier, 10);
      if (Number.isNaN(parsed) || parsed < 1) {
        setFeedback({ kind: "error", text: "自定义关卡阶数必须 ≥ 1" });
        return;
      }
      stageTier = parsed;
    }

    let resolvedRuns: number | null = null;
    if (!runUntilFloor) {
      const parsedRuns = Number.parseInt(targetRuns, 10);
      if (Number.isNaN(parsedRuns) || parsedRuns < 1) {
        setFeedback({ kind: "error", text: "目标刷取次数必须 ≥ 1" });
        return;
      }
      resolvedRuns = parsedRuns;
    }

    setSubmitting(true);
    try {
      await apiClient.startTask({
        kind: "supply",
        resource_type: resourceType,
        sub_category: subCategory.trim() ? subCategory.trim() : null,
        stage_tier: stageTier,
        run_mode: runMode,
        target_runs: resolvedRuns,
        entry_mode: entryMode,
      });
      setFeedback({
        kind: "ok",
        text: `已派发补给作战刷本任务 (${resourceType})`,
      });
      await onRefreshStatus();
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? `[${err.status}] ${err.detail}`
          : err instanceof Error
            ? err.message
            : "启动失败";
      setFeedback({ kind: "error", text: msg });
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* WAI-ARIA Tablist with luminous gradient indicator */}
      <div className="flex flex-wrap items-end justify-between gap-4 border-b border-white/[0.08]">
        <div
          role="tablist"
          aria-label="自动化任务类型"
          className="flex items-center gap-1"
        >
          <button
            type="button"
            role="tab"
            id="tab-doll-progression"
            aria-selected={activeTab === "doll_progression"}
            onClick={() => {
              setActiveTab("doll_progression");
              setFeedback(null);
            }}
            className={`elmo-tab inline-flex items-center gap-2 px-5 py-3 text-sm font-semibold tactical-transition ${
              activeTab === "doll_progression"
                ? "text-ink-primary"
                : "text-ink-muted hover:text-ink-secondary"
            }`}
          >
            <Users className="h-4 w-4 text-optical-cyan" />
            人形整备队列
          </button>

          <button
            type="button"
            role="tab"
            id="tab-supply-farming"
            aria-selected={activeTab === "supply"}
            onClick={() => {
              setActiveTab("supply");
              setFeedback(null);
            }}
            className={`elmo-tab inline-flex items-center gap-2 px-5 py-3 text-sm font-semibold tactical-transition ${
              activeTab === "supply"
                ? "text-ink-primary"
                : "text-ink-muted hover:text-ink-secondary"
            }`}
          >
            <Package className="h-4 w-4 text-elmo-orange" />
            独立补给作战
          </button>
        </div>

        {isRunning && (
          <p className="pb-2.5 font-mono text-[13px] text-status-ok">
            执行中：{status?.task.current_task ?? "active"}
          </p>
        )}
      </div>

      {feedback && (
        <div
          className={`rounded-xl border px-4 py-2.5 text-sm backdrop-blur-md ${
            feedback.kind === "ok"
              ? "border-status-ok/40 bg-status-ok/12 text-emerald-200"
              : "border-status-danger/40 bg-status-danger/12 text-red-200"
          }`}
        >
          {feedback.text}
        </div>
      )}

      {activeTab === "doll_progression" ? (
        <div
          role="tabpanel"
          aria-labelledby="tab-doll-progression"
          className="grid grid-cols-1 gap-6 xl:grid-cols-12"
        >
          <HoloSurface
            as="div"
            beam={isRunning}
            beamTone="emerald"
            className="overflow-hidden xl:col-span-7"
          >
            <form onSubmit={(e) => void handleStartDollProgression(e)}>
              <div className="flex items-center justify-between border-b border-white/[0.08] px-5 py-3.5">
                <h2 className="text-base font-semibold text-ink-primary">
                  整备室目标队列
                </h2>
                <button
                  type="button"
                  disabled={isReadonly}
                  onClick={addGoal}
                  className="inline-flex min-h-[36px] items-center gap-1.5 rounded-xl border border-white/15 bg-white/[0.05] px-3.5 py-1.5 text-[13px] font-medium text-ink-primary tactical-transition hover:border-optical-cyan/60 hover:bg-optical-cyan/10 hover:text-optical-cyan disabled:cursor-not-allowed disabled:opacity-45"
                >
                  <Plus className="h-4 w-4" />
                  添加人形
                </button>
              </div>

              <div className="divide-y divide-white/[0.08]">
                {goals.length === 0 ? (
                  <div className="px-5 py-10 text-center text-sm text-ink-muted">
                    队列为空，点击「添加人形」设定自动升级与突破目标。
                  </div>
                ) : (
                  goals.map((goal, idx) => (
                    <div
                      key={goal.uid}
                      className="grid grid-cols-1 items-center gap-3 px-5 py-3.5 sm:grid-cols-12"
                    >
                      <div className="flex items-center gap-3 sm:col-span-5">
                        <span className="w-6 shrink-0 font-mono text-[13px] text-ink-muted tabular-nums">
                          {idx + 1}.
                        </span>
                        <input
                          type="text"
                          placeholder="人形名称（如：可露凯）"
                          value={goal.doll_name}
                          disabled={isReadonly}
                          onChange={(e) =>
                            updateGoal(goal.uid, { doll_name: e.target.value })
                          }
                          className="w-full rounded-xl border border-white/15 bg-bg-recessed/75 px-3 py-1.5 text-sm text-ink-primary placeholder:text-ink-muted tactical-transition focus:border-optical-cyan focus:outline-none disabled:opacity-50"
                        />
                      </div>

                      <label className="flex items-center gap-2 text-[13px] text-ink-secondary sm:col-span-3">
                        <span className="shrink-0">目标 Lv</span>
                        <input
                          type="number"
                          min={1}
                          max={60}
                          value={goal.target_level}
                          disabled={isReadonly}
                          onChange={(e) =>
                            updateGoal(goal.uid, {
                              target_level:
                                Number.parseInt(e.target.value, 10) || 1,
                            })
                          }
                          className="w-full rounded-xl border border-white/15 bg-bg-recessed/75 px-2.5 py-1.5 font-mono text-sm tabular-nums text-optical-cyan tactical-transition focus:border-optical-cyan focus:outline-none disabled:opacity-50"
                        />
                      </label>

                      <label className="inline-flex cursor-pointer items-center gap-2 text-[13px] text-ink-secondary sm:col-span-2">
                        <input
                          type="checkbox"
                          checked={goal.allow_breakthrough}
                          disabled={isReadonly}
                          onChange={(e) =>
                            updateGoal(goal.uid, {
                              allow_breakthrough: e.target.checked,
                            })
                          }
                          className="h-4 w-4 accent-optical-cyan"
                        />
                        自动突破
                      </label>

                      <div className="flex items-center justify-end gap-1.5 sm:col-span-2 sm:gap-1">
                        <button
                          type="button"
                          aria-label="上移优先级"
                          disabled={isReadonly || idx === 0}
                          onClick={() => moveGoal(idx, -1)}
                          className="inline-flex h-10 w-10 items-center justify-center rounded-xl border border-white/12 bg-bg-recessed/70 text-ink-secondary tactical-transition hover:border-optical-cyan/50 hover:text-optical-cyan sm:h-8 sm:w-8 disabled:opacity-30"
                        >
                          <ArrowUp className="h-4 w-4 sm:h-3.5 sm:w-3.5" />
                        </button>
                        <button
                          type="button"
                          aria-label="下移优先级"
                          disabled={isReadonly || idx === goals.length - 1}
                          onClick={() => moveGoal(idx, 1)}
                          className="inline-flex h-10 w-10 items-center justify-center rounded-xl border border-white/12 bg-bg-recessed/70 text-ink-secondary tactical-transition hover:border-optical-cyan/50 hover:text-optical-cyan sm:h-8 sm:w-8 disabled:opacity-30"
                        >
                          <ArrowDown className="h-4 w-4 sm:h-3.5 sm:w-3.5" />
                        </button>
                        <button
                          type="button"
                          aria-label="移除目标"
                          disabled={isReadonly}
                          onClick={() => removeGoal(goal.uid)}
                          className="inline-flex h-10 w-10 items-center justify-center rounded-xl border border-status-danger/35 bg-status-danger/10 text-status-danger tactical-transition hover:bg-status-danger/22 sm:h-8 sm:w-8 disabled:opacity-30"
                        >
                          <Trash2 className="h-4 w-4 sm:h-3.5 sm:w-3.5" />
                        </button>
                      </div>
                    </div>
                  ))
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-4 border-t border-white/[0.08] bg-bg-recessed/55 px-5 py-4">
                <label className="inline-flex items-center gap-2.5 text-[13px] text-ink-secondary">
                  <span>单轮材料缺口补刷次数</span>
                  <input
                    type="number"
                    min={1}
                    max={20}
                    value={batchRuns}
                    disabled={isReadonly}
                    onChange={(e) => setBatchRuns(e.target.value)}
                    className="w-20 rounded-xl border border-white/15 bg-bg-panel/80 px-2.5 py-1.5 font-mono text-sm tabular-nums text-ink-primary focus:border-optical-cyan focus:outline-none disabled:opacity-50"
                  />
                </label>

                <button
                  type="submit"
                  disabled={
                    isReadonly || isRunning || submitting || goals.length === 0
                  }
                  className="inline-flex min-h-[42px] items-center gap-2 rounded-xl bg-gradient-to-r from-elmo-orange to-elmo-orange-bright px-6 py-2.5 text-sm font-semibold text-bg-base shadow-[0_0_24px_-4px_rgba(255,122,31,0.65)] tactical-transition hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-45"
                >
                  <Play className="h-4 w-4" />
                  {submitting ? "正在派发..." : "启动整备养成"}
                </button>
              </div>
            </form>
          </HoloSurface>

          {/* Curved ProgressRing + Luminous Stability Segmented Telemetry Panel */}
          <HoloSurface
            as="aside"
            beam={isRunning}
            beamTone="cyan"
            className="overflow-hidden xl:col-span-5"
          >
            <div className="flex items-center justify-between border-b border-white/[0.08] px-5 py-3.5">
              <div className="flex items-center gap-2">
                <CheckCircle2 className="h-4 w-4 text-status-ok" />
                <h2 className="text-base font-semibold text-ink-primary">
                  队列养成进度
                </h2>
              </div>
              <span className="font-mono text-[13px] text-ink-muted tabular-nums">
                {goalReports.length} 项记录
              </span>
            </div>

            {goalReports.length === 0 ? (
              <p className="px-5 py-12 text-center text-sm text-ink-muted">
                尚未启动队列。执行后此处以环形进度仪与稳态条实时汇报每位人形等级与补刷轮次。
              </p>
            ) : (
              <ul className="divide-y divide-white/[0.08]">
                {goalReports.map((report, idx) => {
                  const rawMeta =
                    GOAL_STATUS_META[report.status] ?? GOAL_STATUS_META.PENDING;
                  const meta =
                    report.status === "IN_PROGRESS" && !isRunning
                      ? status?.task.last_result?.outcome === "EMERGENCY_STOP" ||
                        status?.task.last_result?.outcome === "FAILED" ||
                        status?.task.last_result?.outcome ===
                          "HARD_GUARDRAIL_COLLAPSE_PIECES"
                        ? {
                            label: "已中止",
                            textColor: "text-status-danger",
                            barTone: "red" as const,
                          }
                        : {
                            label: "已中断",
                            textColor: "text-ink-secondary",
                            barTone: "cyan" as const,
                          }
                      : rawMeta;
                  const pct =
                    report.status === "DONE"
                      ? 100
                      : report.target_level > 0 && report.current_level != null
                        ? Math.min(
                            100,
                            Math.max(
                              0,
                              Math.round(
                                (report.current_level / report.target_level) *
                                  100,
                              ),
                            ),
                          )
                        : 0;
                  return (
                    <li
                      key={`${report.doll_name}-${idx}`}
                      className="flex items-center gap-4 px-5 py-4"
                    >
                      <ProgressRing
                        percent={pct}
                        tone={meta.barTone}
                        size={56}
                        thickness={5}
                        label={`${report.doll_name} 养成完成率`}
                      />

                      <div className="min-w-0 flex-1 space-y-2">
                        <div className="flex items-baseline justify-between gap-3">
                          <span className="truncate text-sm font-semibold text-ink-primary">
                            {report.doll_name}
                          </span>
                          <span
                            className={`shrink-0 text-[13px] font-semibold ${meta.textColor}`}
                          >
                            {meta.label}
                          </span>
                        </div>

                        <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[13px] tabular-nums text-ink-secondary">
                          <span>
                            Lv.{report.current_level ?? "?"} /{" "}
                            {report.level_cap ?? "?"} → Lv.{report.target_level}
                          </span>
                          <span className="text-ink-muted">
                            补刷 {report.farm_cycles} 轮
                          </span>
                        </div>

                        <StabilitySegmentedBar
                          percent={pct}
                          tone={meta.barTone}
                          segments={12}
                          label={`${report.doll_name} 稳态分段进度`}
                        />

                        {report.reason && (
                          <p className="font-mono text-[13px] text-ink-muted">
                            {report.reason}
                          </p>
                        )}
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}
          </HoloSurface>
        </div>
      ) : (
        <HoloSurface
          as="div"
          beam={isRunning}
          beamTone="orange"
          className="max-w-3xl overflow-hidden"
        >
          <form
            role="tabpanel"
            aria-labelledby="tab-supply-farming"
            onSubmit={(e) => void handleStartSupply(e)}
          >
            <div className="border-b border-white/[0.08] px-5 py-3.5">
              <h2 className="text-base font-semibold text-ink-primary">
                独立补给作战参数
              </h2>
            </div>

            <div className="grid grid-cols-1 gap-5 p-5 md:grid-cols-2">
              <label className="block space-y-1.5">
                <span className="text-[13px] font-medium text-ink-secondary">
                  目标物资类型
                </span>
                <select
                  value={resourceType}
                  disabled={isReadonly}
                  onChange={(e) =>
                    setResourceType(e.target.value as ResourceType)
                  }
                  className="w-full rounded-xl border border-white/15 bg-bg-recessed/80 px-3 py-2 text-sm text-ink-primary focus:border-optical-cyan focus:outline-none disabled:opacity-50"
                >
                  {RESOURCE_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </label>

              <label className="block space-y-1.5">
                <span className="text-[13px] font-medium text-ink-secondary">
                  子分类标记（可选）
                </span>
                <input
                  type="text"
                  placeholder="留空沿用当前默认本"
                  value={subCategory}
                  disabled={isReadonly}
                  onChange={(e) => setSubCategory(e.target.value)}
                  className="w-full rounded-xl border border-white/15 bg-bg-recessed/80 px-3 py-2 text-sm text-ink-primary placeholder:text-ink-muted focus:border-optical-cyan focus:outline-none disabled:opacity-50"
                />
                <span className="block text-[13px] text-ink-muted">
                  V1 仅记录参数并沿用游戏当前选中档位，精细切档见 V1.1
                </span>
              </label>

              <div className="space-y-1.5">
                <span className="block text-[13px] font-medium text-ink-secondary">
                  关卡难度档位
                </span>
                <div className="flex items-center gap-3 pt-1">
                  <label className="inline-flex cursor-pointer items-center gap-2 text-sm text-ink-primary">
                    <input
                      type="checkbox"
                      checked={useHighestTier}
                      disabled={isReadonly}
                      onChange={(e) => setUseHighestTier(e.target.checked)}
                      className="h-4 w-4 accent-optical-cyan"
                    />
                    最高已解锁档位
                  </label>
                  {!useHighestTier && (
                    <input
                      type="number"
                      min={1}
                      value={customTier}
                      disabled={isReadonly}
                      onChange={(e) => setCustomTier(e.target.value)}
                      className="w-24 rounded-xl border border-white/15 bg-bg-recessed/80 px-2.5 py-1.5 font-mono text-sm tabular-nums text-ink-primary focus:border-optical-cyan focus:outline-none disabled:opacity-50"
                    />
                  )}
                </div>
                <span className="block text-[13px] text-ink-muted">
                  V1 仅记录参数并沿用游戏当前选中档位，精细切档见 V1.1
                </span>
              </div>

              <label className="block space-y-1.5">
                <span className="text-[13px] font-medium text-ink-secondary">
                  通关执行策略
                </span>
                <select
                  value={runMode}
                  disabled={isReadonly}
                  onChange={(e) =>
                    setRunMode(
                      e.target.value as "sweep_preferred" | "auto_battle_only",
                    )
                  }
                  className="w-full rounded-xl border border-white/15 bg-bg-recessed/80 px-3 py-2 text-sm text-ink-primary focus:border-optical-cyan focus:outline-none disabled:opacity-50"
                >
                  <option value="sweep_preferred">优先扫荡 / 自律一键完成</option>
                  <option value="auto_battle_only">进入实战托管内置 AUTO</option>
                </select>
              </label>

              <label className="block space-y-1.5">
                <span className="text-[13px] font-medium text-ink-secondary">
                  导航入口方式
                </span>
                <select
                  value={entryMode}
                  disabled={isReadonly}
                  onChange={(e) =>
                    setEntryMode(
                      e.target.value as "supply_hub" | "source_jump",
                    )
                  }
                  className="w-full rounded-xl border border-white/15 bg-bg-recessed/80 px-3 py-2 text-sm text-ink-primary focus:border-optical-cyan focus:outline-none disabled:opacity-50"
                >
                  <option value="supply_hub">从主大厅自动路由至补给本</option>
                  <option value="source_jump">已在目标关卡页直接开刷</option>
                </select>
              </label>

              <div className="space-y-1.5">
                <span className="block text-[13px] font-medium text-ink-secondary">
                  目标刷取次数
                </span>
                <div className="flex items-center gap-3">
                  <input
                    type="number"
                    min={1}
                    value={targetRuns}
                    disabled={isReadonly || runUntilFloor}
                    onChange={(e) => setTargetRuns(e.target.value)}
                    className="w-24 rounded-xl border border-white/15 bg-bg-recessed/80 px-2.5 py-1.5 font-mono text-sm tabular-nums text-ink-primary focus:border-optical-cyan focus:outline-none disabled:opacity-50"
                  />
                  <label className="inline-flex cursor-pointer items-center gap-2 text-sm text-ink-primary">
                    <input
                      type="checkbox"
                      checked={runUntilFloor}
                      disabled={isReadonly}
                      onChange={(e) => setRunUntilFloor(e.target.checked)}
                      className="h-4 w-4 accent-optical-cyan"
                    />
                    刷至体力底线自动停机
                  </label>
                </div>
              </div>
            </div>

            <div className="flex items-center justify-end border-t border-white/[0.08] bg-bg-recessed/55 px-5 py-4">
              <button
                type="submit"
                disabled={isReadonly || isRunning || submitting}
                className="inline-flex min-h-[42px] items-center gap-2 rounded-xl bg-gradient-to-r from-elmo-orange to-elmo-orange-bright px-6 py-2.5 text-sm font-semibold text-bg-base shadow-[0_0_24px_-4px_rgba(255,122,31,0.65)] tactical-transition hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-45"
              >
                <Play className="h-4 w-4" />
                {submitting ? "正在派发..." : "启动补给作战"}
              </button>
            </div>
          </form>
        </HoloSurface>
      )}
    </div>
  );
}
