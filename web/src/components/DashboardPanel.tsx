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
  Square,
} from "lucide-react";

import {
  ApiError,
  apiClient,
  type AppConfig,
  type EngineStatusPayload,
  type TaskStatus,
} from "../api/client";
import elmoBannerUrl from "../assets/elmo-command-banner.jpg";
import type { ConnectionState } from "../hooks/useEngineStream";
import { HoloSurface } from "./HoloSurface";
import { NeuralPipelineCurves } from "./TacticalIcons";

interface DashboardPanelProps {
  status: EngineStatusPayload | null;
  connectionState: ConnectionState;
  authRequired: boolean;
  token: string;
  onApplyToken: (nextToken: string) => void;
  onRefreshStatus: () => Promise<void>;
}

const STATUS_META: Record<TaskStatus, { label: string; color: string }> = {
  IDLE: { label: "待命就绪", color: "text-optical-cyan" },
  RUNNING: { label: "任务执行中", color: "text-status-ok" },
  PAUSED_NEEDS_INTERVENTION: {
    label: "已暂停，等待人工介入",
    color: "text-elmo-orange-bright",
  },
  STOPPING: { label: "正在安全中止", color: "text-elmo-orange" },
  ERROR: { label: "运行异常", color: "text-status-danger" },
};

const LOCKED_INVARIANTS = [
  {
    key: "forbid_collapse_pieces",
    title: "坍塌晶条硬锁",
    detail: "识别到晶条消耗弹窗立刻中止",
  },
  {
    key: "forbid_neural_core",
    title: "基原信息核硬锁",
    detail: "禁止触碰稀缺心智螺旋核",
  },
  {
    key: "allow_stamina_refill",
    title: "禁止自动回体",
    detail: "体力不足时干净停止，不消耗道具",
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
      // Top-level stream banner already reports connection or auth issues.
    }
  };

  useEffect(() => {
    if (status || connectionState === "open") {
      void loadConfig(false);
    }
  }, [
    status?.server,
    status?.safety.dry_run,
    status?.safety.min_gold_reserve,
    status?.safety.allow_auto_farm,
    status?.safety.max_farm_cycles_per_goal,
    status?.safety.stamina_floor,
    connectionState,
  ]);

  const isReadonly = status?.security.lan_readonly ?? false;
  const taskStatus: TaskStatus = status?.task.status ?? "IDLE";
  const isBusyTask = taskStatus === "RUNNING" || taskStatus === "STOPPING";
  const controlsDisabled = isReadonly || isBusyTask || !config;

  const handleSaveConfig = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!config || isReadonly || isBusyTask) return;
    setSaveFeedback(null);

    const parsedGold = Number.parseInt(minGoldReserve, 10);
    const parsedCycles = Number.parseInt(maxFarmCycles, 10);
    const parsedFloor = Number.parseInt(staminaFloor, 10);

    if (Number.isNaN(parsedGold) || parsedGold < 0) {
      setSaveFeedback({ kind: "error", text: "萨狄斯金保留线必须为 ≥ 0 的整数" });
      return;
    }
    if (Number.isNaN(parsedCycles) || parsedCycles < 1 || parsedCycles > 50) {
      setSaveFeedback({
        kind: "error",
        text: "单目标最大补刷轮次必须在 1 到 50 之间",
      });
      return;
    }
    if (Number.isNaN(parsedFloor) || parsedFloor < 0) {
      setSaveFeedback({ kind: "error", text: "体力保留底线必须为 ≥ 0 的整数" });
      return;
    }

    const payload: AppConfig = {
      ...config,
      safety: {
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
      setSaveFeedback({ kind: "ok", text: "策略已同步至本地运行引擎" });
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
  const statusInfo = STATUS_META[taskStatus];
  const heroBeamTone =
    taskStatus === "ERROR"
      ? "danger"
      : isBusyTask
        ? "emerald"
        : taskStatus === "PAUSED_NEEDS_INTERVENTION"
          ? "orange"
          : "cyan";

  return (
    <div className="space-y-6">
      {win?.elevated_mismatch && (
        <div className="flex items-start gap-3 rounded-2xl border border-status-danger/45 bg-status-danger/12 px-4 py-3 text-sm text-red-100 backdrop-blur-md">
          <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-status-danger" />
          <div>
            <p className="font-semibold">检测到 Windows 权限级别不一致</p>
            <p className="mt-0.5 text-[13px] text-red-200/90">
              当前终端与游戏客户端权限不匹配，系统 UIPI 会拦截模拟点击。请以相同权限重启两者。
            </p>
          </div>
        </div>
      )}

      {/* Holographic Neural Command Stage with Animated Border Beam & Bezier Topology */}
      <HoloSurface
        beam
        beamTone={heroBeamTone}
        className="overflow-hidden"
      >
        <img
          src={elmoBannerUrl}
          alt=""
          aria-hidden="true"
          data-holo-bg=""
          className="pointer-events-none absolute inset-0 z-0 h-full w-full object-cover object-right opacity-25 mix-blend-luminosity"
        />
        <div
          aria-hidden="true"
          data-holo-bg=""
          className="pointer-events-none absolute inset-0 z-0 bg-gradient-to-r from-[#070d1c]/95 via-[#070d1c]/82 to-[#070d1c]/55"
        />

        <div className="relative space-y-5 p-5 sm:p-6">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div className="space-y-1.5">
              <h1 className="text-xl font-bold tracking-tight text-ink-primary">
                艾莫号全息指挥态势
              </h1>
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-ink-secondary">
                <span>
                  引擎状态：
                  <strong className={`font-semibold ${statusInfo.color}`}>
                    {statusInfo.label}
                  </strong>
                </span>
                <span
                  className="hidden text-white/20 sm:inline"
                  aria-hidden="true"
                >
                  /
                </span>
                <span>
                  当前任务：
                  <strong className="font-mono text-ink-primary">
                    {task?.current_task ?? "无运行任务"}
                  </strong>
                </span>
                <span
                  className="hidden text-white/20 sm:inline"
                  aria-hidden="true"
                >
                  /
                </span>
                <span>
                  页面定位：
                  <strong className="font-mono text-optical-cyan">
                    {task?.current_page ?? "UNKNOWN"}
                  </strong>
                </span>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2.5">
              <button
                type="button"
                onClick={() => void onRefreshStatus()}
                className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl border border-white/15 bg-white/[0.05] px-4 py-2 text-[13px] font-medium text-ink-primary tactical-transition hover:border-optical-cyan/60 hover:bg-optical-cyan/10 hover:text-optical-cyan"
              >
                <RefreshCw className="h-3.5 w-3.5" />
                刷新遥测
              </button>

              {taskStatus === "PAUSED_NEEDS_INTERVENTION" && (
                <button
                  type="button"
                  disabled={isReadonly || actionBusy}
                  onClick={() => void handleResume()}
                  className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl bg-gradient-to-r from-emerald-500 to-teal-400 px-4 py-2 text-[13px] font-semibold text-bg-base shadow-[0_0_20px_-4px_rgba(52,211,153,0.6)] tactical-transition hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-45"
                >
                  <Play className="h-3.5 w-3.5" />
                  恢复任务
                </button>
              )}

              {isBusyTask && (
                <button
                  type="button"
                  disabled={isReadonly || actionBusy}
                  onClick={() => void handleStop()}
                  className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl bg-gradient-to-r from-red-600 to-rose-500 px-4 py-2 text-[13px] font-semibold text-white shadow-[0_0_20px_-4px_rgba(248,113,113,0.6)] tactical-transition hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-45"
                >
                  <Square className="h-3.5 w-3.5" />
                  停止当前任务
                </button>
              )}
            </div>
          </div>

          {/* Live Cubic Bezier Pipeline Curves (4 real engine stages) */}
          <NeuralPipelineCurves
            windowBound={Boolean(win && win.hwnd !== 0)}
            currentPage={task?.current_page ?? "UNKNOWN"}
            taskStatus={taskStatus}
            dryRun={status?.safety.dry_run ?? false}
          />
        </div>

        {(task?.last_result || task?.error_message || actionError) && (
          <div className="relative border-t border-white/[0.08] bg-bg-recessed/75 px-6 py-2.5 text-[13px]">
            {actionError || task?.error_message ? (
              <p className="font-mono text-red-300">
                {actionError ?? task?.error_message}
              </p>
            ) : (
              task?.last_result && (
                <p className="flex flex-wrap items-center gap-2 text-ink-secondary">
                  <span className="font-mono font-semibold text-elmo-orange-bright">
                    [{task.last_result.outcome}]
                  </span>
                  <span className="text-ink-primary">
                    {task.last_result.summary}
                  </span>
                  {task.started_at && (
                    <span className="ml-auto font-mono text-ink-muted tabular-nums">
                      {new Date(task.started_at).toLocaleString()}
                    </span>
                  )}
                </p>
              )
            )}
          </div>
        )}
      </HoloSurface>

      {/* Frosted Glass 1px-divided Telemetry Matrix */}
      <HoloSurface>
        <div className="flex items-center justify-between border-b border-white/[0.08] px-5 py-3.5">
          <div className="flex items-center gap-2.5">
            <Monitor className="h-4 w-4 text-optical-cyan" />
            <h2 className="text-base font-semibold text-ink-primary">
              客户端窗口绑定与底层驱动
            </h2>
          </div>
          <span className="font-mono text-[13px] text-ink-muted tabular-nums">
            HWND {win ? `0x${win.hwnd.toString(16).toUpperCase()}` : "0x0"}
          </span>
        </div>

        <dl className="grid grid-cols-1 divide-y divide-white/[0.08] sm:grid-cols-2 sm:divide-x sm:divide-y-0 lg:grid-cols-4">
          <div className="px-5 py-4">
            <dt className="text-[13px] text-ink-muted">绑定窗口标题</dt>
            <dd className="mt-1 truncate font-mono text-sm font-medium text-ink-primary">
              {win?.title ?? "未检测到目标窗口"}
            </dd>
          </div>
          <div className="px-5 py-4">
            <dt className="text-[13px] text-ink-muted">客户区分辨率</dt>
            <dd className="mt-1 font-mono text-sm font-semibold tabular-nums text-optical-cyan">
              {win ? `${win.client_width} × ${win.client_height}` : "-"}
            </dd>
          </div>
          <div className="px-5 py-4">
            <dt className="text-[13px] text-ink-muted">图像捕获通道</dt>
            <dd className="mt-1 font-mono text-sm font-medium uppercase text-ink-primary">
              {win?.backend ?? "-"}
            </dd>
          </div>
          <div className="px-5 py-4">
            <dt className="text-[13px] text-ink-muted">Per-Monitor DPI</dt>
            <dd
              className={`mt-1 font-mono text-sm font-semibold ${
                win?.dpi_aware ? "text-status-ok" : "text-elmo-orange-bright"
              }`}
            >
              {win ? (win.dpi_aware ? "已启用缩放对齐" : "未启用") : "-"}
            </dd>
          </div>
        </dl>
      </HoloSurface>

      {/* Safety Policy & Immutable V1 Hard Locks */}
      <HoloSurface>
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.08] px-5 py-3.5">
          <div className="flex items-center gap-2.5">
            <ShieldAlert className="h-4 w-4 text-status-danger" />
            <h2 className="text-base font-semibold text-ink-primary">
              安全红线与养成策略护栏
            </h2>
          </div>
          {isBusyTask && (
            <span className="text-[13px] font-medium text-elmo-orange-bright">
              任务运行中，配置保存暂时锁定
            </span>
          )}
        </div>

        {/* Immutable Hard Locks */}
        <div className="border-b border-white/[0.08] bg-bg-recessed/55">
          <div className="grid grid-cols-1 divide-y divide-white/[0.08] md:grid-cols-3 md:divide-x md:divide-y-0">
            {LOCKED_INVARIANTS.map((item) => (
              <div
                key={item.key}
                role="status"
                aria-readonly="true"
                className="flex items-stretch"
              >
                <span aria-hidden="true" className="hazard-stripe w-1.5 shrink-0" />
                <div className="flex flex-1 items-start gap-3 px-4 py-3.5">
                  <Lock className="mt-0.5 h-4 w-4 shrink-0 text-status-danger" />
                  <div>
                    <div className="text-sm font-semibold text-ink-primary">
                      {item.title}
                    </div>
                    <div className="mt-0.5 text-[13px] text-ink-muted">
                      {item.detail}
                    </div>
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>

        {/* Configurable Guardrails Form */}
        <form onSubmit={(e) => void handleSaveConfig(e)} className="space-y-5 p-5">
          <div className="grid grid-cols-1 gap-5 md:grid-cols-3">
            <label className="block space-y-1.5">
              <span className="text-[13px] font-medium text-ink-secondary">
                萨狄斯金保留底线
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
                className="w-full rounded-xl border border-white/15 bg-bg-recessed/70 px-3.5 py-2 font-mono text-sm tabular-nums text-ink-primary tactical-transition focus:border-optical-cyan focus:outline-none disabled:cursor-not-allowed disabled:opacity-50"
              />
            </label>

            <label className="block space-y-1.5">
              <span className="text-[13px] font-medium text-ink-secondary">
                单人形最大补刷轮次 (1–50)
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
                className="w-full rounded-xl border border-white/15 bg-bg-recessed/70 px-3.5 py-2 font-mono text-sm tabular-nums text-ink-primary tactical-transition focus:border-optical-cyan focus:outline-none disabled:cursor-not-allowed disabled:opacity-50"
              />
            </label>

            <label className="block space-y-1.5">
              <span className="text-[13px] font-medium text-ink-secondary">
                体力保留底线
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
                className="w-full rounded-xl border border-white/15 bg-bg-recessed/70 px-3.5 py-2 font-mono text-sm tabular-nums text-ink-primary tactical-transition focus:border-optical-cyan focus:outline-none disabled:cursor-not-allowed disabled:opacity-50"
              />
            </label>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-4 border-t border-white/[0.08] pt-4">
            <div className="flex flex-wrap items-center gap-6">
              <label className="inline-flex cursor-pointer items-center gap-2.5 text-sm text-ink-primary">
                <input
                  type="checkbox"
                  checked={allowAutoFarm}
                  disabled={controlsDisabled}
                  onChange={(e) => {
                    setAllowAutoFarm(e.target.checked);
                    setFormDirty(true);
                  }}
                  className="h-4 w-4 accent-optical-cyan disabled:cursor-not-allowed disabled:opacity-50"
                />
                <span>材料不足时自动切换补给本刷取</span>
              </label>

              <label className="inline-flex cursor-pointer items-center gap-2.5 text-sm text-ink-primary">
                <input
                  type="checkbox"
                  checked={dryRun}
                  disabled={controlsDisabled}
                  onChange={(e) => {
                    setDryRun(e.target.checked);
                    setFormDirty(true);
                  }}
                  className="h-4 w-4 accent-optical-cyan disabled:cursor-not-allowed disabled:opacity-50"
                />
                <span>演练模式（仅识别规划，拦截真实键鼠输入）</span>
              </label>
            </div>

            <div className="flex items-center gap-3">
              {saveFeedback && (
                <span
                  className={`inline-flex items-center gap-1.5 text-[13px] ${
                    saveFeedback.kind === "ok"
                      ? "text-status-ok"
                      : "text-status-danger"
                  }`}
                >
                  {saveFeedback.kind === "ok" ? (
                    <CheckCircle2 className="h-4 w-4" />
                  ) : (
                    <AlertTriangle className="h-4 w-4" />
                  )}
                  {saveFeedback.text}
                </span>
              )}
              <button
                type="submit"
                disabled={controlsDisabled || saving}
                className="inline-flex min-h-[40px] items-center gap-2 rounded-xl bg-gradient-to-r from-elmo-orange to-elmo-orange-bright px-5 py-2 text-sm font-semibold text-bg-base shadow-[0_0_22px_-4px_rgba(255,122,31,0.65)] tactical-transition hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-45"
              >
                <Save className="h-4 w-4" />
                {saving ? "保存中..." : "应用策略"}
              </button>
            </div>
          </div>
        </form>
      </HoloSurface>

      {/* LAN Access & Bearer Token */}
      <HoloSurface>
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.08] px-5 py-3.5">
          <div className="flex items-center gap-2.5">
            <KeyRound className="h-4 w-4 text-optical-cyan" />
            <h2 className="text-base font-semibold text-ink-primary">
              局域网访问令牌
            </h2>
          </div>
          <div className="flex items-center gap-3 font-mono text-[13px] text-ink-secondary">
            <span>{sec?.host ?? "127.0.0.1"}</span>
            <span className="text-white/20">/</span>
            <span
              className={
                authRequired ? "text-elmo-orange-bright" : "text-status-ok"
              }
            >
              {authRequired ? "需要令牌校验" : "本机回环直连"}
            </span>
          </div>
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            onApplyToken(tokenInput);
          }}
          className="flex flex-col gap-3 p-5 sm:flex-row"
        >
          <input
            type="password"
            value={tokenInput}
            onChange={(e) => setTokenInput(e.target.value)}
            placeholder="仅远程局域网连接时需要填写 Bearer Token（保存在当前会话）"
            className="flex-1 rounded-xl border border-white/15 bg-bg-recessed/70 px-3.5 py-2 font-mono text-[13px] text-ink-primary placeholder:text-ink-muted tactical-transition focus:border-optical-cyan focus:outline-none"
          />
          <div className="flex items-center gap-2">
            <button
              type="submit"
              className="rounded-xl border border-optical-cyan/45 bg-optical-cyan/12 px-4 py-2 text-[13px] font-semibold text-optical-cyan tactical-transition hover:bg-optical-cyan/22"
            >
              应用重连
            </button>
            <button
              type="button"
              onClick={() => {
                setTokenInput("");
                onApplyToken("");
              }}
              className="rounded-xl border border-white/15 bg-white/[0.04] px-3.5 py-2 text-[13px] text-ink-secondary tactical-transition hover:text-ink-primary"
            >
              清除
            </button>
          </div>
        </form>
      </HoloSurface>
    </div>
  );
}
