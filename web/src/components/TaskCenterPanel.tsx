import { useState } from "react";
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

interface TaskCenterPanelProps {
  status: EngineStatusPayload | null;
  onRefreshStatus: () => Promise<void>;
}

type TaskTab = "doll_progression" | "supply";

const RESOURCE_OPTIONS: Array<{ value: ResourceType; label: string }> = [
  { value: "combat_report", label: "作战报告 (combat_report)" },
  { value: "sardis_gold", label: "萨狄斯金 (sardis_gold)" },
  { value: "breakthrough_mat", label: "军备解析 / 突破材料 (breakthrough_mat)" },
  { value: "attachment", label: "配件 / 武器校准 (attachment)" },
];

const GOAL_BADGE_STYLE: Record<DollGoalStatus, string> = {
  PENDING: "border-slate-600/60 bg-slate-800/70 text-slate-300",
  IN_PROGRESS: "border-amber-500/60 bg-amber-500/15 text-amber-300",
  DONE: "border-emerald-500/60 bg-emerald-500/15 text-emerald-300",
  SKIPPED: "border-cyan-500/50 bg-cyan-500/15 text-cyan-300",
  BLOCKED: "border-red-500/60 bg-red-500/15 text-red-300",
};

function extractGoalReports(status: EngineStatusPayload | null): DollGoalReport[] {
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
  const [activeTab, setActiveTab] = useState<TaskTab>("doll_progression");

  // Doll Planner state
  const [goals, setGoals] = useState<DollGoal[]>([
    { doll_name: "闪电", target_level: 60, allow_breakthrough: true },
  ]);
  const [batchRuns, setBatchRuns] = useState("3");

  // Supply Farming state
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

  const updateGoal = (index: number, patch: Partial<DollGoal>) => {
    setGoals((prev) =>
      prev.map((item, idx) => (idx === index ? { ...item, ...patch } : item)),
    );
  };

  const addGoal = () => {
    setGoals((prev) => [
      ...prev,
      { doll_name: "", target_level: 60, allow_breakthrough: true },
    ]);
  };

  const removeGoal = (index: number) => {
    setGoals((prev) => prev.filter((_, idx) => idx !== index));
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
      setFeedback({ kind: "error", text: "单批补刷次数必须在 1–20 之间" });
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
        text: `已启动人形养成队列（共 ${cleanedGoals.length} 个目标）`,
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
        setFeedback({ kind: "error", text: "目标次数必须 ≥ 1" });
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
        text: `已启动补给刷本任务 (${resourceType})`,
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
    <div className="space-y-5">
      {/* Dual Tab Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="inline-flex rounded-lg border border-border-subtle bg-bg-panel p-1">
          <button
            type="button"
            onClick={() => {
              setActiveTab("doll_progression");
              setFeedback(null);
            }}
            className={`inline-flex items-center gap-2 rounded-md px-4 py-2 text-xs font-semibold transition ${
              activeTab === "doll_progression"
                ? "bg-amber-500 text-slate-950"
                : "text-slate-300 hover:bg-bg-elevated hover:text-slate-100"
            }`}
          >
            <Users className="h-3.5 w-3.5" />
            人形养成队列 (Doll Planner)
          </button>
          <button
            type="button"
            onClick={() => {
              setActiveTab("supply");
              setFeedback(null);
            }}
            className={`inline-flex items-center gap-2 rounded-md px-4 py-2 text-xs font-semibold transition ${
              activeTab === "supply"
                ? "bg-amber-500 text-slate-950"
                : "text-slate-300 hover:bg-bg-elevated hover:text-slate-100"
            }`}
          >
            <Package className="h-3.5 w-3.5" />
            独立补给刷本 (Supply Farming)
          </button>
        </div>

        {isRunning && (
          <span className="rounded border border-emerald-500/40 bg-emerald-500/10 px-3 py-1 font-mono text-xs text-emerald-300">
            ENGINE {status?.task.status}: {status?.task.current_task ?? "active"}
          </span>
        )}
      </div>

      {feedback && (
        <div
          className={`rounded-lg border px-4 py-2.5 text-xs ${
            feedback.kind === "ok"
              ? "border-emerald-500/50 bg-emerald-500/10 text-emerald-300"
              : "border-red-500/50 bg-red-950/40 text-red-300"
          }`}
        >
          {feedback.text}
        </div>
      )}

      {activeTab === "doll_progression" ? (
        <div className="grid grid-cols-1 gap-5 xl:grid-cols-3">
          <form
            onSubmit={(e) => void handleStartDollProgression(e)}
            className="space-y-4 rounded-lg border border-border-subtle bg-bg-panel p-5 xl:col-span-2"
          >
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-slate-100">
                养成目标队列
              </h2>
              <button
                type="button"
                disabled={isReadonly}
                onClick={addGoal}
                className="inline-flex items-center gap-1.5 rounded border border-border-strong bg-bg-elevated px-3 py-1.5 text-xs text-slate-200 transition hover:border-amber-500/50 hover:text-amber-300 disabled:cursor-not-allowed disabled:opacity-40"
              >
                <Plus className="h-3.5 w-3.5" />
                添加人形
              </button>
            </div>

            <div className="space-y-2.5">
              {goals.length === 0 ? (
                <div className="rounded border border-dashed border-border-strong px-4 py-8 text-center text-xs text-slate-500">
                  队列为空，点击「添加人形」加入养成目标。
                </div>
              ) : (
                goals.map((goal, idx) => (
                  <div
                    key={idx}
                    className="grid grid-cols-1 items-center gap-3 rounded-md border border-border-subtle bg-bg-base/70 p-3 sm:grid-cols-12"
                  >
                    <div className="flex items-center gap-2 sm:col-span-5">
                      <span className="w-6 shrink-0 text-center font-mono text-xs text-slate-500 tabular-nums">
                        #{idx + 1}
                      </span>
                      <input
                        type="text"
                        placeholder="人形名称（如：闪电）"
                        value={goal.doll_name}
                        disabled={isReadonly}
                        onChange={(e) =>
                          updateGoal(idx, { doll_name: e.target.value })
                        }
                        className="w-full rounded border border-border-strong bg-bg-panel px-2.5 py-1.5 text-xs text-slate-100 focus:border-amber-500 focus:outline-none disabled:opacity-50"
                      />
                    </div>

                    <label className="flex items-center gap-2 text-xs text-slate-300 sm:col-span-3">
                      <span className="shrink-0 text-slate-400">目标 Lv</span>
                      <input
                        type="number"
                        min={1}
                        max={60}
                        value={goal.target_level}
                        disabled={isReadonly}
                        onChange={(e) =>
                          updateGoal(idx, {
                            target_level: Number.parseInt(e.target.value, 10) || 1,
                          })
                        }
                        className="w-full rounded border border-border-strong bg-bg-panel px-2 py-1.5 font-mono text-xs text-amber-300 tabular-nums focus:border-amber-500 focus:outline-none disabled:opacity-50"
                      />
                    </label>

                    <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs text-slate-300 sm:col-span-2">
                      <input
                        type="checkbox"
                        checked={goal.allow_breakthrough}
                        disabled={isReadonly}
                        onChange={(e) =>
                          updateGoal(idx, { allow_breakthrough: e.target.checked })
                        }
                        className="h-3.5 w-3.5 accent-amber-500"
                      />
                      允许突破
                    </label>

                    <div className="flex items-center justify-end gap-1 sm:col-span-2">
                      <button
                        type="button"
                        aria-label="上移"
                        disabled={isReadonly || idx === 0}
                        onClick={() => moveGoal(idx, -1)}
                        className="rounded border border-border-subtle bg-bg-panel p-1.5 text-slate-400 hover:text-slate-100 disabled:opacity-30"
                      >
                        <ArrowUp className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        aria-label="下移"
                        disabled={isReadonly || idx === goals.length - 1}
                        onClick={() => moveGoal(idx, 1)}
                        className="rounded border border-border-subtle bg-bg-panel p-1.5 text-slate-400 hover:text-slate-100 disabled:opacity-30"
                      >
                        <ArrowDown className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        aria-label="移除"
                        disabled={isReadonly}
                        onClick={() => removeGoal(idx)}
                        className="rounded border border-red-500/30 bg-red-950/30 p-1.5 text-red-400 hover:bg-red-900/40 disabled:opacity-30"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                ))
              )}
            </div>

            <div className="flex flex-wrap items-center justify-between gap-4 border-t border-border-subtle pt-4">
              <label className="inline-flex items-center gap-2 text-xs text-slate-300">
                <span>单批补刷次数 (batch_runs)</span>
                <input
                  type="number"
                  min={1}
                  max={20}
                  value={batchRuns}
                  disabled={isReadonly}
                  onChange={(e) => setBatchRuns(e.target.value)}
                  className="w-20 rounded border border-border-strong bg-bg-base px-2.5 py-1.5 font-mono text-xs text-slate-100 tabular-nums focus:border-amber-500 focus:outline-none disabled:opacity-50"
                />
              </label>

              <button
                type="submit"
                disabled={isReadonly || isRunning || submitting || goals.length === 0}
                className="inline-flex items-center gap-2 rounded bg-amber-500 px-5 py-2 text-xs font-semibold text-slate-950 transition hover:bg-amber-400 disabled:cursor-not-allowed disabled:opacity-40"
              >
                <Play className="h-3.5 w-3.5" />
                {submitting ? "启动中..." : "启动养成队列"}
              </button>
            </div>
          </form>

          {/* Live Goal Progress */}
          <aside className="rounded-lg border border-border-subtle bg-bg-panel p-5">
            <div className="mb-3 flex items-center gap-2">
              <CheckCircle2 className="h-4 w-4 text-emerald-400" />
              <h3 className="text-sm font-semibold text-slate-100">
                队列执行进度
              </h3>
            </div>
            {goalReports.length === 0 ? (
              <p className="rounded border border-dashed border-border-subtle px-3 py-6 text-center text-xs text-slate-500">
                暂无养成结果。启动任务后此处展示各人形状态与等级进度。
              </p>
            ) : (
              <ul className="space-y-2.5">
                {goalReports.map((report, idx) => {
                  const pct =
                    report.status === "DONE"
                      ? 100
                      : report.target_level > 0 && report.current_level !== null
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
                      className="rounded border border-border-subtle bg-bg-base/70 p-3 text-xs"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold text-slate-100">
                          {report.doll_name}
                        </span>
                        <span
                          className={`rounded border px-2 py-0.5 font-mono text-[10px] font-semibold ${GOAL_BADGE_STYLE[report.status] ?? GOAL_BADGE_STYLE.PENDING}`}
                        >
                          {report.status}
                        </span>
                      </div>
                      <div className="mt-1.5 flex items-center gap-3 font-mono text-[11px] text-slate-400 tabular-nums">
                        <span>
                          Lv {report.current_level ?? "?"} /{" "}
                          {report.level_cap ?? "?"}
                        </span>
                        <span>目标 Lv {report.target_level}</span>
                        <span>补刷 {report.farm_cycles} 轮</span>
                      </div>
                      <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
                        <div
                          className={`h-full transition-all ${
                            report.status === "DONE"
                              ? "bg-emerald-500"
                              : report.status === "BLOCKED"
                                ? "bg-red-500"
                                : "bg-amber-500"
                          }`}
                          style={{ width: `${pct}%` }}
                        />
                      </div>
                      {report.reason && (
                        <p className="mt-1 text-[11px] text-slate-400">
                          {report.reason}
                        </p>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
          </aside>
        </div>
      ) : (
        <form
          onSubmit={(e) => void handleStartSupply(e)}
          className="max-w-3xl space-y-5 rounded-lg border border-border-subtle bg-bg-panel p-5"
        >
          <h2 className="text-sm font-semibold text-slate-100">
            独立补给本参数配置
          </h2>

          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <label className="block space-y-1.5">
              <span className="text-xs font-medium text-slate-300">
                资源类型 (resource_type)
              </span>
              <select
                value={resourceType}
                disabled={isReadonly}
                onChange={(e) => setResourceType(e.target.value as ResourceType)}
                className="w-full rounded border border-border-strong bg-bg-base px-3 py-2 text-xs text-slate-100 focus:border-amber-500 focus:outline-none disabled:opacity-50"
              >
                {RESOURCE_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </label>

            <label className="block space-y-1.5">
              <span className="text-xs font-medium text-slate-300">
                子分类 (sub_category，可选)
              </span>
              <input
                type="text"
                placeholder="留空表示默认"
                value={subCategory}
                disabled={isReadonly}
                onChange={(e) => setSubCategory(e.target.value)}
                className="w-full rounded border border-border-strong bg-bg-base px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:border-amber-500 focus:outline-none disabled:opacity-50"
              />
              <span className="block text-[11px] text-slate-500">
                V1 仅记录参数并沿用游戏当前选中档位，精细切档见 V1.1
              </span>
            </label>

            <div className="space-y-1.5">
              <span className="block text-xs font-medium text-slate-300">
                关卡阶数 (stage_tier)
              </span>
              <div className="flex items-center gap-3">
                <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs text-slate-300">
                  <input
                    type="checkbox"
                    checked={useHighestTier}
                    disabled={isReadonly}
                    onChange={(e) => setUseHighestTier(e.target.checked)}
                    className="h-3.5 w-3.5 accent-amber-500"
                  />
                  最高阶 (highest)
                </label>
                {!useHighestTier && (
                  <input
                    type="number"
                    min={1}
                    value={customTier}
                    disabled={isReadonly}
                    onChange={(e) => setCustomTier(e.target.value)}
                    className="w-24 rounded border border-border-strong bg-bg-base px-2.5 py-1.5 font-mono text-xs text-slate-100 tabular-nums focus:border-amber-500 focus:outline-none disabled:opacity-50"
                  />
                )}
              </div>
              <span className="block text-[11px] text-slate-500">
                V1 仅记录参数并沿用游戏当前选中档位，精细切档见 V1.1
              </span>
            </div>

            <label className="block space-y-1.5">
              <span className="text-xs font-medium text-slate-300">
                执行方式 (run_mode)
              </span>
              <select
                value={runMode}
                disabled={isReadonly}
                onChange={(e) =>
                  setRunMode(
                    e.target.value as "sweep_preferred" | "auto_battle_only",
                  )
                }
                className="w-full rounded border border-border-strong bg-bg-base px-3 py-2 text-xs text-slate-100 focus:border-amber-500 focus:outline-none disabled:opacity-50"
              >
                <option value="sweep_preferred">优先扫荡 (sweep_preferred)</option>
                <option value="auto_battle_only">仅自律战斗 (auto_battle_only)</option>
              </select>
            </label>

            <label className="block space-y-1.5">
              <span className="text-xs font-medium text-slate-300">
                入口模式 (entry_mode)
              </span>
              <select
                value={entryMode}
                disabled={isReadonly}
                onChange={(e) =>
                  setEntryMode(e.target.value as "supply_hub" | "source_jump")
                }
                className="w-full rounded border border-border-strong bg-bg-base px-3 py-2 text-xs text-slate-100 focus:border-amber-500 focus:outline-none disabled:opacity-50"
              >
                <option value="supply_hub">模拟作战入口 (supply_hub)</option>
                <option value="source_jump">来源跳转 (source_jump)</option>
              </select>
            </label>

            <div className="space-y-1.5">
              <span className="block text-xs font-medium text-slate-300">
                目标次数 (target_runs)
              </span>
              <div className="flex items-center gap-3">
                <input
                  type="number"
                  min={1}
                  value={targetRuns}
                  disabled={isReadonly || runUntilFloor}
                  onChange={(e) => setTargetRuns(e.target.value)}
                  className="w-24 rounded border border-border-strong bg-bg-base px-2.5 py-1.5 font-mono text-xs text-slate-100 tabular-nums focus:border-amber-500 focus:outline-none disabled:opacity-50"
                />
                <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs text-slate-300">
                  <input
                    type="checkbox"
                    checked={runUntilFloor}
                    disabled={isReadonly}
                    onChange={(e) => setRunUntilFloor(e.target.checked)}
                    className="h-3.5 w-3.5 accent-amber-500"
                  />
                  刷至体力底线
                </label>
              </div>
            </div>
          </div>

          <div className="flex items-center justify-end border-t border-border-subtle pt-4">
            <button
              type="submit"
              disabled={isReadonly || isRunning || submitting}
              className="inline-flex items-center gap-2 rounded bg-amber-500 px-5 py-2 text-xs font-semibold text-slate-950 transition hover:bg-amber-400 disabled:cursor-not-allowed disabled:opacity-40"
            >
              <Play className="h-3.5 w-3.5" />
              {submitting ? "启动中..." : "启动补给刷本"}
            </button>
          </div>
        </form>
      )}
    </div>
  );
}
