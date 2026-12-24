import { useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  KeyRound,
  Lock,
  Monitor,
  Play,
  RefreshCw,
  Save,
  ShieldAlert,
  ShieldCheck,
  Square,
} from "lucide-react";

import {
  ApiError,
  apiClient,
  type AppConfig,
  type EngineStatusPayload,
  type TaskStatus,
} from "../api/client";
import type { ConnectionState } from "../hooks/useEngineStream";

interface DashboardPanelProps {
  status: EngineStatusPayload | null;
  connectionState: ConnectionState;
  authRequired: boolean;
  token: string;
  onApplyToken: (nextToken: string) => void;
  onRefreshStatus: () => Promise<void>;
}

const STATUS_STYLE: Record<TaskStatus, string> = {
  IDLE: "border-slate-600/60 bg-slate-800/60 text-slate-300",
  RUNNING: "border-emerald-500/50 bg-emerald-500/15 text-emerald-300",
  PAUSED_NEEDS_INTERVENTION:
    "border-amber-500/60 bg-amber-500/15 text-amber-300",
  STOPPING: "border-amber-500/40 bg-amber-500/10 text-amber-200",
  ERROR: "border-red-500/60 bg-red-500/15 text-red-300",
};

const LOCKED_INVARIANTS = [
  {
    key: "forbid_collapse_pieces",
    label: "坍塌晶条硬锁 (不可关闭)",
    value: "LOCKED: TRUE",
  },
  {
    key: "forbid_neural_core",
    label: "基原信息核硬锁 (不可关闭)",
    value: "LOCKED: TRUE",
  },
  {
    key: "allow_stamina_refill",
    label: "禁止自动回体 (不可关闭)",
    value: "LOCKED: FALSE",
  },
] as const;

export function DashboardPanel({
  status,
  connectionState,
  authRequired,
  token,
  onApplyToken,
  onRefreshStatus,
}: DashboardPanelProps) {
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [minGoldReserve, setMinGoldReserve] = useState("50000");
  const [allowAutoFarm, setAllowAutoFarm] = useState(true);
  const [maxFarmCycles, setMaxFarmCycles] = useState("10");
  const [staminaFloor, setStaminaFloor] = useState("0");
  const [dryRun, setDryRun] = useState(false);

  const [saving, setSaving] = useState(false);
  const [formDirty, setFormDirty] = useState(false);
  const [saveFeedback, setSaveFeedback] = useState<{
    kind: "ok" | "error";
    text: string;
  } | null>(null);
  const [actionBusy, setActionBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [tokenInput, setTokenInput] = useState(token);

  useEffect(() => {
    setTokenInput(token);
  }, [token]);

  const loadConfig = async (force = false) => {
    try {
      const cfg = await apiClient.getConfig();
      setConfig(cfg);
      if (force || !formDirty) {
        setMinGoldReserve(String(cfg.safety.min_gold_reserve));
        setAllowAutoFarm(cfg.safety.allow_auto_farm);
        setMaxFarmCycles(String(cfg.safety.max_farm_cycles_per_goal));
        setStaminaFloor(String(cfg.safety.stamina_floor));
        setDryRun(cfg.safety.dry_run);
        setFormDirty(false);
      }
    } catch {
      // Surface auth/connection issues via top-level stream banner.
    }
  };

  useEffect(() => {
    if (status || connectionState === "open") {
      void loadConfig(false);
    }
  }, [status?.server, status?.safety.dry_run, status?.safety.min_gold_reserve, status?.safety.allow_auto_farm, status?.safety.max_farm_cycles_per_goal, status?.safety.stamina_floor, connectionState]);

  const isReadonly = status?.security.lan_readonly ?? false;
  const taskStatus: TaskStatus = status?.task.status ?? "IDLE";
  const isBusyTask = taskStatus === "RUNNING" || taskStatus === "STOPPING";
  const controlsDisabled = isReadonly || isBusyTask || !config;

  const handleSaveConfig = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!config || isReadonly) return;
    setSaveFeedback(null);

    const parsedGold = Number.parseInt(minGoldReserve, 10);
    const parsedCycles = Number.parseInt(maxFarmCycles, 10);
    const parsedFloor = Number.parseInt(staminaFloor, 10);

    if (Number.isNaN(parsedGold) || parsedGold < 0) {
      setSaveFeedback({ kind: "error", text: "金币保底必须为 ≥ 0 的整数" });
      return;
    }
    if (Number.isNaN(parsedCycles) || parsedCycles < 1 || parsedCycles > 50) {
      setSaveFeedback({ kind: "error", text: "单目标最大刷本次数必须在 1–50 之间" });
      return;
    }
    if (Number.isNaN(parsedFloor) || parsedFloor < 0) {
      setSaveFeedback({ kind: "error", text: "体力底线必须为 ≥ 0 的整数" });
      return;
    }

    const payload: AppConfig = {
      ...config,
      safety: {
        // Hard-enforced immutable invariants preserved verbatim.
        forbid_collapse_pieces: true,
        forbid_neural_core: true,
        allow_stamina_refill: false,
        min_gold_reserve: parsedGold,
        allow_auto_farm: allowAutoFarm,
        max_farm_cycles_per_goal: parsedCycles,
        stamina_floor: parsedFloor,
        dry_run: dryRun,
      },
    };

    setSaving(true);
    try {
      const updated = await apiClient.updateConfig(payload);
      setConfig(updated);
      setFormDirty(false);
      setSaveFeedback({ kind: "ok", text: "安全策略已保存并同步到运行引擎" });
      await onRefreshStatus();
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? `[${err.status}] ${err.detail}`
          : err instanceof Error
            ? err.message
            : "保存失败";
      setSaveFeedback({ kind: "error", text: msg });
    } finally {
      setSaving(false);
    }
  };

  const handleResume = async () => {
    if (isReadonly) return;
    setActionBusy(true);
    setActionError(null);
    try {
      await apiClient.resumeTask();
      await onRefreshStatus();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err));
    } finally {
      setActionBusy(false);
    }
  };

  const handleStop = async () => {
    if (isReadonly) return;
    setActionBusy(true);
    setActionError(null);
    try {
      await apiClient.stopTask();
      await onRefreshStatus();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err));
    } finally {
      setActionBusy(false);
    }
  };

  const win = status?.window;
  const task = status?.task;
  const sec = status?.security;

  return (
    <div className="space-y-5">
      {win?.elevated_mismatch && (
        <div className="flex items-start gap-3 rounded-lg border border-red-500/60 bg-red-950/50 px-4 py-3 text-sm text-red-200">
          <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-red-400" />
          <div>
            <p className="font-semibold text-red-300">
              检测到 UAC 权限不匹配 (elevated_mismatch)
            </p>
            <p className="mt-0.5 text-xs text-red-200/90">
              当前 ExiliumPilot 进程与游戏客户端权限级别不一致，前台/后台输入可能被 Windows UIPI 拦截。请以相同权限（管理员或普通用户）重启两者。
            </p>
          </div>
        </div>
      )}

      {/* Top metric row */}
      <div className="grid grid-cols-1 gap-5 xl:grid-cols-2">
        {/* Window Binding Card */}
        <section className="rounded-lg border border-border-subtle bg-bg-panel p-5">
          <div className="mb-4 flex items-center justify-between">
            <div className="flex items-center gap-2">
              <Monitor className="h-4 w-4 text-amber-400" />
              <h2 className="text-sm font-semibold tracking-wide text-slate-100 uppercase">
                Window Binding / 窗口绑定
              </h2>
            </div>
            <button
              type="button"
              onClick={() => void onRefreshStatus()}
              className="inline-flex items-center gap-1.5 rounded border border-border-strong bg-bg-elevated px-2.5 py-1 text-xs text-slate-300 transition hover:border-amber-500/50 hover:text-amber-300"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              刷新
            </button>
          </div>

          <dl className="grid grid-cols-2 gap-3 text-xs">
            <div className="col-span-2 rounded border border-border-subtle bg-bg-base/70 px-3 py-2">
              <dt className="text-slate-400">窗口标题</dt>
              <dd className="mt-0.5 truncate font-mono text-sm text-slate-100">
                {win?.title ?? "—"}
              </dd>
            </div>
            <div className="rounded border border-border-subtle bg-bg-base/70 px-3 py-2">
              <dt className="text-slate-400">客户区分辨率</dt>
              <dd className="mt-0.5 font-mono text-sm text-amber-300 tabular-nums">
                {win ? `${win.client_width} × ${win.client_height}` : "—"}
              </dd>
            </div>
            <div className="rounded border border-border-subtle bg-bg-base/70 px-3 py-2">
              <dt className="text-slate-400">捕获后端</dt>
              <dd className="mt-0.5 font-mono text-sm uppercase text-slate-100">
                {win?.backend ?? "—"}
              </dd>
            </div>
            <div className="rounded border border-border-subtle bg-bg-base/70 px-3 py-2">
              <dt className="text-slate-400">DPI 感知</dt>
              <dd className="mt-0.5">
                <span
                  className={`inline-flex items-center gap-1 rounded px-2 py-0.5 font-mono text-[11px] font-medium ${
                    win?.dpi_aware
                      ? "bg-emerald-500/15 text-emerald-300"
                      : "bg-amber-500/15 text-amber-300"
                  }`}
                >
                  {win ? (win.dpi_aware ? "AWARE" : "UNAWARE") : "—"}
                </span>
              </dd>
            </div>
            <div className="rounded border border-border-subtle bg-bg-base/70 px-3 py-2">
              <dt className="text-slate-400">窗口句柄 (HWND)</dt>
              <dd className="mt-0.5 font-mono text-sm text-slate-300 tabular-nums">
                {win ? `0x${win.hwnd.toString(16).toUpperCase()}` : "—"}
              </dd>
            </div>
          </dl>
        </section>

        {/* Live Task Status Card */}
        <section className="flex flex-col justify-between rounded-lg border border-border-subtle bg-bg-panel p-5">
          <div>
            <div className="mb-4 flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <ShieldCheck className="h-4 w-4 text-emerald-400" />
                <h2 className="text-sm font-semibold tracking-wide text-slate-100 uppercase">
                  Task Status / 实时任务状态
                </h2>
              </div>
              <span
                className={`rounded border px-2.5 py-0.5 font-mono text-xs font-semibold ${STATUS_STYLE[taskStatus]}`}
              >
                {taskStatus}
              </span>
            </div>

            <dl className="grid grid-cols-2 gap-3 text-xs">
              <div className="rounded border border-border-subtle bg-bg-base/70 px-3 py-2">
                <dt className="text-slate-400">当前任务</dt>
                <dd className="mt-0.5 font-mono text-sm text-slate-100">
                  {task?.current_task ?? "NONE"}
                </dd>
              </div>
              <div className="rounded border border-border-subtle bg-bg-base/70 px-3 py-2">
                <dt className="text-slate-400">PageGraph 识别页</dt>
                <dd className="mt-0.5 font-mono text-sm text-cyan-300">
                  {task?.current_page ?? "UNKNOWN"}
                </dd>
              </div>
              <div className="col-span-2 rounded border border-border-subtle bg-bg-base/70 px-3 py-2">
                <dt className="text-slate-400">最近执行结果</dt>
                {task?.last_result ? (
                  <dd className="mt-1 space-y-1">
                    <div className="flex items-center gap-2">
                      <span className="rounded bg-slate-700/70 px-1.5 py-0.5 font-mono text-[11px] text-amber-300">
                        {task.last_result.outcome}
                      </span>
                      <span className="text-slate-200">
                        {task.last_result.summary}
                      </span>
                    </div>
                  </dd>
                ) : (
                  <dd className="mt-0.5 font-mono text-slate-500">暂无记录</dd>
                )}
              </div>
            </dl>

            {(task?.error_message || actionError) && (
              <div className="mt-3 rounded border border-red-500/40 bg-red-950/40 px-3 py-2 font-mono text-xs text-red-300">
                {actionError ?? task?.error_message}
              </div>
            )}
          </div>

          <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-border-subtle pt-3">
            <span className="font-mono text-[11px] text-slate-500 tabular-nums">
              {task?.started_at
                ? `STARTED: ${new Date(task.started_at).toLocaleString()}`
                : "STARTED: —"}
            </span>
            <div className="flex items-center gap-2">
              {taskStatus === "PAUSED_NEEDS_INTERVENTION" && (
                <button
                  type="button"
                  disabled={isReadonly || actionBusy}
                  onClick={() => void handleResume()}
                  className="inline-flex items-center gap-1.5 rounded bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  <Play className="h-3.5 w-3.5" />
                  恢复任务 (Resume)
                </button>
              )}
              {isBusyTask && (
                <button
                  type="button"
                  disabled={isReadonly || actionBusy}
                  onClick={() => void handleStop()}
                  className="inline-flex items-center gap-1.5 rounded bg-red-600 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-red-500 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  <Square className="h-3.5 w-3.5" />
                  停止任务
                </button>
              )}
            </div>
          </div>
        </section>
      </div>

      {/* Safety Policy Card */}
      <section className="rounded-lg border border-border-subtle bg-bg-panel p-5">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <ShieldAlert className="h-4 w-4 text-red-400" />
            <h2 className="text-sm font-semibold tracking-wide text-slate-100 uppercase">
              Safety Policy / 安全红线与策略护栏
            </h2>
          </div>
          {isBusyTask && (
            <span className="rounded border border-amber-500/40 bg-amber-500/10 px-2.5 py-0.5 text-[11px] text-amber-300">
              任务运行中，配置保存已锁定 (409)
            </span>
          )}
        </div>

        {/* Immutable Read-Only Locked Badges */}
        <div className="mb-5">
          <p className="mb-2 text-xs font-medium text-slate-400">
            V1 不可变安全硬锁（代码层强制只读，不可关闭）
          </p>
          <div className="grid grid-cols-1 gap-2.5 md:grid-cols-3">
            {LOCKED_INVARIANTS.map((item) => (
              <div
                key={item.key}
                role="status"
                aria-readonly="true"
                className="flex items-center justify-between rounded-md border border-red-500/40 bg-red-950/30 px-3.5 py-2.5"
              >
                <div className="flex items-center gap-2">
                  <Lock className="h-4 w-4 shrink-0 text-red-400" />
                  <span className="text-xs font-semibold text-red-200">
                    {item.label}
                  </span>
                </div>
                <span className="rounded bg-red-500/20 px-1.5 py-0.5 font-mono text-[10px] font-bold text-red-300">
                  {item.value}
                </span>
              </div>
            ))}
          </div>
        </div>

        {/* Editable Guardrails Form */}
        <form onSubmit={(e) => void handleSaveConfig(e)} className="space-y-4">
          <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
            <label className="block space-y-1.5">
              <span className="text-xs font-medium text-slate-300">
                萨狄斯金保底 (min_gold_reserve)
              </span>
              <input
                type="number"
                min={0}
                step={1000}
                value={minGoldReserve}
                disabled={controlsDisabled}
                onChange={(e) => {
                  setMinGoldReserve(e.target.value);
                  setFormDirty(true);
                }}
                className="w-full rounded border border-border-strong bg-bg-base px-3 py-2 font-mono text-sm text-slate-100 tabular-nums focus:border-amber-500 focus:outline-none disabled:cursor-not-allowed disabled:opacity-50"
              />
            </label>

            <label className="block space-y-1.5">
              <span className="text-xs font-medium text-slate-300">
                单目标最大刷本轮次 (max_farm_cycles_per_goal)
              </span>
              <input
                type="number"
                min={1}
                max={50}
                value={maxFarmCycles}
                disabled={controlsDisabled}
                onChange={(e) => {
                  setMaxFarmCycles(e.target.value);
                  setFormDirty(true);
                }}
                className="w-full rounded border border-border-strong bg-bg-base px-3 py-2 font-mono text-sm text-slate-100 tabular-nums focus:border-amber-500 focus:outline-none disabled:cursor-not-allowed disabled:opacity-50"
              />
            </label>

            <label className="block space-y-1.5">
              <span className="text-xs font-medium text-slate-300">
                体力底线保留 (stamina_floor)
              </span>
              <input
                type="number"
                min={0}
                value={staminaFloor}
                disabled={controlsDisabled}
                onChange={(e) => {
                  setStaminaFloor(e.target.value);
                  setFormDirty(true);
                }}
                className="w-full rounded border border-border-strong bg-bg-base px-3 py-2 font-mono text-sm text-slate-100 tabular-nums focus:border-amber-500 focus:outline-none disabled:cursor-not-allowed disabled:opacity-50"
              />
            </label>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-4 border-t border-border-subtle pt-4">
            <div className="flex flex-wrap items-center gap-6">
              <label className="inline-flex cursor-pointer items-center gap-2.5 text-xs text-slate-200">
                <input
                  type="checkbox"
                  checked={allowAutoFarm}
                  disabled={controlsDisabled}
                  onChange={(e) => {
                    setAllowAutoFarm(e.target.checked);
                    setFormDirty(true);
                  }}
                  className="h-4 w-4 rounded border-border-strong bg-bg-base accent-amber-500 disabled:cursor-not-allowed disabled:opacity-50"
                />
                <span>
                  允许自动补刷材料 (
                  <code className="font-mono text-slate-400">allow_auto_farm</code>
                  )
                </span>
              </label>

              <label className="inline-flex cursor-pointer items-center gap-2.5 text-xs text-slate-200">
                <input
                  type="checkbox"
                  checked={dryRun}
                  disabled={controlsDisabled}
                  onChange={(e) => {
                    setDryRun(e.target.checked);
                    setFormDirty(true);
                  }}
                  className="h-4 w-4 rounded border-border-strong bg-bg-base accent-amber-500 disabled:cursor-not-allowed disabled:opacity-50"
                />
                <span>
                  演练模式 / 拦截真实点击 (
                  <code className="font-mono text-amber-300">dry_run</code>)
                </span>
              </label>
            </div>

            <div className="flex items-center gap-3">
              {saveFeedback && (
                <span
                  className={`inline-flex items-center gap-1.5 text-xs ${
                    saveFeedback.kind === "ok"
                      ? "text-emerald-400"
                      : "text-red-400"
                  }`}
                >
                  {saveFeedback.kind === "ok" ? (
                    <CheckCircle2 className="h-3.5 w-3.5" />
                  ) : (
                    <AlertTriangle className="h-3.5 w-3.5" />
                  )}
                  {saveFeedback.text}
                </span>
              )}
              <button
                type="submit"
                disabled={controlsDisabled || saving}
                className="inline-flex items-center gap-2 rounded bg-amber-500 px-4 py-2 text-xs font-semibold text-slate-950 transition hover:bg-amber-400 disabled:cursor-not-allowed disabled:opacity-40"
              >
                <Save className="h-3.5 w-3.5" />
                {saving ? "保存中..." : "保存配置"}
              </button>
            </div>
          </div>
        </form>
      </section>

      {/* LAN Security & Token Card */}
      <section className="rounded-lg border border-border-subtle bg-bg-panel p-5">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <KeyRound className="h-4 w-4 text-amber-400" />
            <h2 className="text-sm font-semibold tracking-wide text-slate-100 uppercase">
              LAN Security &amp; Bearer Token
            </h2>
          </div>
          <div className="flex items-center gap-2 font-mono text-[11px]">
            <span className="rounded border border-border-strong bg-bg-base px-2 py-0.5 text-slate-300">
              HOST: {sec?.host ?? "—"}
            </span>
            <span
              className={`rounded border px-2 py-0.5 ${
                authRequired
                  ? "border-amber-500/50 bg-amber-500/15 text-amber-300"
                  : "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
              }`}
            >
              {authRequired ? "AUTH REQUIRED" : "LOCAL OPEN"}
            </span>
            {sec?.lan_readonly && (
              <span className="rounded border border-amber-500/50 bg-amber-500/15 px-2 py-0.5 text-amber-300">
                READ-ONLY
              </span>
            )}
          </div>
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            onApplyToken(tokenInput);
          }}
          className="flex flex-col gap-2 sm:flex-row"
        >
          <input
            type="password"
            value={tokenInput}
            onChange={(e) => setTokenInput(e.target.value)}
            placeholder="输入局域网 Bearer Token（仅保存在当前会话 sessionStorage）"
            className="flex-1 rounded border border-border-strong bg-bg-base px-3 py-2 font-mono text-xs text-slate-100 placeholder:text-slate-500 focus:border-amber-500 focus:outline-none"
          />
          <div className="flex items-center gap-2">
            <button
              type="submit"
              className="rounded border border-amber-500/60 bg-amber-500/15 px-3.5 py-2 text-xs font-semibold text-amber-300 transition hover:bg-amber-500/25"
            >
              应用并重连
            </button>
            <button
              type="button"
              onClick={() => {
                setTokenInput("");
                onApplyToken("");
              }}
              className="rounded border border-border-strong bg-bg-elevated px-3 py-2 text-xs text-slate-300 transition hover:text-slate-100"
            >
              清除
            </button>
          </div>
        </form>
      </section>
    </div>
  );
}
