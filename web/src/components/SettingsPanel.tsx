import { useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  KeyRound,
  Lock,
  Monitor,
  RefreshCw,
  Save,
} from "lucide-react";

import {
  ApiError,
  apiClient,
  type AppConfig,
  type AspectMode,
  type EngineStatusPayload,
} from "../api/client";
import type { ConnectionState } from "../hooks/useEngineStream";

interface SettingsPanelProps {
  status: EngineStatusPayload | null;
  connectionState: ConnectionState;
  authRequired: boolean;
  token: string;
  onApplyToken: (nextToken: string) => void;
  onRefreshStatus: () => Promise<void>;
}

const ASPECT_MODE_OPTIONS: Array<{ value: AspectMode; label: string }> = [
  { value: "auto", label: "自动适配（推荐：支持 1440p / 1600p / 2000p / 带鱼屏自动去黑边）" },
  { value: "letterbox", label: "居中 16:9 去黑边（强制裁掉上下或左右黑边）" },
  { value: "stretch", label: "全幅拉伸映射（适配显卡驱动强制全屏拉伸）" },
  { value: "strict_16_9", label: "严格 16:9 校验（仅允许标准 16:9 窗口）" },
];

const RESOLUTION_MODE_LABELS: Record<string, string> = {
  native_16_9: "原生 16:9 等比",
  letterbox_16_9: "上下黑边已自动扣除",
  pillarbox_16_9: "左右黑边已自动扣除",
  stretch: "全幅等比适配",
};

const ALWAYS_ON_GUARDS = [
  { title: "不消耗坍塌晶条", detail: "检测到晶条消耗弹窗立即停止" },
  { title: "不消耗基原信息核", detail: "避免误触稀缺培养资源" },
  { title: "不自动补充体力", detail: "体力不足时干净停机" },
] as const;

export function SettingsPanel({
  status,
  connectionState,
  authRequired,
  token,
  onApplyToken,
  onRefreshStatus,
}: SettingsPanelProps) {
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [aspectMode, setAspectMode] = useState<AspectMode>("auto");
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
  const [tokenInput, setTokenInput] = useState(token);

  useEffect(() => {
    setTokenInput(token);
  }, [token]);

  const loadConfig = async (force = false) => {
    try {
      const cfg = await apiClient.getConfig();
      setConfig(cfg);
      if (force || !formDirty) {
        setAspectMode(cfg.capture.aspect_mode ?? "auto");
        setMinGoldReserve(String(cfg.safety.min_gold_reserve));
        setAllowAutoFarm(cfg.safety.allow_auto_farm);
        setMaxFarmCycles(String(cfg.safety.max_farm_cycles_per_goal));
        setStaminaFloor(String(cfg.safety.stamina_floor));
        setDryRun(cfg.safety.dry_run);
        setFormDirty(false);
      }
    } catch {
      // Top-level stream banner reports connection or auth errors.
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
  const taskStatus = status?.task.status ?? "IDLE";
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
      setSaveFeedback({ kind: "error", text: "保留萨狄斯金必须为 ≥ 0 的整数" });
      return;
    }
    if (Number.isNaN(parsedCycles) || parsedCycles < 1 || parsedCycles > 50) {
      setSaveFeedback({ kind: "error", text: "最大补刷轮次必须在 1 到 50 之间" });
      return;
    }
    if (Number.isNaN(parsedFloor) || parsedFloor < 0) {
      setSaveFeedback({ kind: "error", text: "保留体力底线必须为 ≥ 0 的整数" });
      return;
    }

    const payload: AppConfig = {
      ...config,
      capture: {
        ...config.capture,
        aspect_mode: aspectMode,
      },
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
      setSaveFeedback({ kind: "ok", text: "设置已保存并立即生效" });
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

  const win = status?.window;
  const sec = status?.security;
  const vp = win?.effective_viewport;
  const resModeText =
    RESOLUTION_MODE_LABELS[win?.resolution_mode ?? "native_16_9"] ??
    win?.resolution_mode ??
    "自动适配";

  return (
    <div className="space-y-6">
      <header className="border-b-2 border-bg-black pb-4">
        <h1 className="decon-heading-wrap text-2xl font-black tracking-tight text-ink-dark sm:text-3xl">
          高级设置
        </h1>
        <p className="mt-1 text-sm text-ink-body">
          窗口绑定、多分辨率自适应（1440p / 1600p / 2000p / 带鱼屏）、消费保护与局域网远程访问。
        </p>
      </header>

      {win?.elevated_mismatch && (
        <div className="flex items-start gap-3 rounded-lg border-2 border-status-danger bg-red-50/95 px-4 py-3 text-sm text-status-danger backdrop-blur-sm">
          <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0" />
          <div>
            <p className="font-bold">Windows 权限级别不一致</p>
            <p className="mt-0.5 text-[13px]">
              当前程序与游戏权限不匹配会导致点击被拦截，请以相同权限重启两者。
            </p>
          </div>
        </div>
      )}

      {/* Window Binding & Adaptive Multi-Resolution Section (Moved here from Home!) */}
      <section className="decon-card">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b-2 border-bg-black bg-bg-black px-5 py-3.5 text-ink-light">
          <div className="flex items-center gap-2.5">
            <Monitor className="h-4 w-4 text-tactical-orange" />
            <h2 className="text-base font-bold">窗口绑定与分辨率自适应</h2>
          </div>
          <button
            type="button"
            onClick={() => void onRefreshStatus()}
            className="inline-flex min-h-[34px] items-center gap-1.5 rounded-md border border-white/25 bg-bg-charcoal px-3 py-1 text-[13px] font-semibold text-ink-light decon-transition hover:border-tactical-orange hover:text-tactical-orange"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            刷新窗口
          </button>
        </div>

        <dl className="grid grid-cols-1 divide-y divide-rule-soft sm:grid-cols-2 sm:divide-x sm:divide-y-0 lg:grid-cols-4">
          <div className="px-5 py-4">
            <dt className="text-[13px] text-ink-muted">当前游戏窗口</dt>
            <dd className="mt-1 truncate font-mono text-sm font-bold text-ink-dark">
              {win?.title ?? "未检测到窗口"}
            </dd>
          </div>
          <div className="px-5 py-4">
            <dt className="text-[13px] text-ink-muted">客户区分辨率</dt>
            <dd className="mt-1 font-mono text-sm font-bold tabular-nums text-tactical-orange-dim">
              {win ? `${win.client_width} × ${win.client_height}` : "-"}
            </dd>
          </div>
          <div className="px-5 py-4">
            <dt className="text-[13px] text-ink-muted">有效 16:9 视口与倍率</dt>
            <dd className="mt-1 font-mono text-sm font-bold tabular-nums text-ink-dark">
              {vp
                ? `${vp[2]} × ${vp[3]} (${(win?.scale_factor ?? 1).toFixed(2)}×)`
                : win
                  ? `${win.client_width} × ${win.client_height} (${(win.scale_factor ?? 1).toFixed(2)}×)`
                  : "-"}
            </dd>
          </div>
          <div className="px-5 py-4">
            <dt className="text-[13px] text-ink-muted">当前适配状态</dt>
            <dd className="mt-1 flex items-center gap-1.5 text-sm font-bold text-ink-dark">
              <span
                className="h-2 w-2 rounded-full bg-micro-blue"
                aria-hidden="true"
              />
              <span>{resModeText}</span>
            </dd>
          </div>
        </dl>
      </section>

      {/* Spending Protection & Guardrails Form */}
      <section className="decon-card">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b-2 border-bg-black bg-bg-paper px-5 py-3.5">
          <h2 className="text-base font-bold text-ink-dark">
            消费保护与运行设置
          </h2>
          {isBusyTask && (
            <span className="text-[13px] font-bold text-tactical-orange-dim">
              任务运行中，暂不可保存设置
            </span>
          )}
        </div>

        {/* Always-on Protection Bar */}
        <div className="grid grid-cols-1 divide-y divide-white/15 border-b-2 border-bg-black bg-bg-black text-ink-light md:grid-cols-3 md:divide-x md:divide-y-0">
          {ALWAYS_ON_GUARDS.map((item) => (
            <div
              key={item.title}
              role="status"
              aria-readonly="true"
              className="flex items-stretch"
            >
              <span aria-hidden="true" className="decon-stripe w-2 shrink-0" />
              <div className="flex flex-1 items-start gap-2.5 px-4 py-3.5">
                <Lock className="mt-0.5 h-4 w-4 shrink-0 text-tactical-orange" />
                <div>
                  <div className="text-sm font-bold text-ink-light">
                    {item.title}
                  </div>
                  <div className="mt-0.5 text-[13px] text-ink-light-muted">
                    {item.detail}
                  </div>
                </div>
              </div>
            </div>
          ))}
        </div>

        <form onSubmit={(e) => void handleSaveConfig(e)} className="space-y-5 p-5">
          <label className="block space-y-1.5">
            <span className="text-[13px] font-bold text-ink-dark">
              画面比例适配模式
            </span>
            <select
              value={aspectMode}
              disabled={controlsDisabled}
              onChange={(e) => {
                setAspectMode(e.target.value as AspectMode);
                setFormDirty(true);
              }}
              className="w-full rounded-lg border-2 border-bg-black bg-bg-paper px-3 py-2 text-sm font-medium text-ink-dark focus:border-micro-blue focus:outline-none disabled:opacity-50"
            >
              {ASPECT_MODE_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </label>

          <div className="grid grid-cols-1 gap-5 md:grid-cols-3">
            <label className="block space-y-1.5">
              <span className="text-[13px] font-bold text-ink-dark">
                保留萨狄斯金底线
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
                className="w-full rounded-lg border-2 border-bg-black bg-bg-paper px-3 py-2 font-mono text-sm font-bold tabular-nums text-ink-dark focus:border-micro-blue focus:outline-none disabled:opacity-50"
              />
            </label>

            <label className="block space-y-1.5">
              <span className="text-[13px] font-bold text-ink-dark">
                单角色最多补刷轮次 (1–50)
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
                className="w-full rounded-lg border-2 border-bg-black bg-bg-paper px-3 py-2 font-mono text-sm font-bold tabular-nums text-ink-dark focus:border-micro-blue focus:outline-none disabled:opacity-50"
              />
            </label>

            <label className="block space-y-1.5">
              <span className="text-[13px] font-bold text-ink-dark">
                保留体力底线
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
                className="w-full rounded-lg border-2 border-bg-black bg-bg-paper px-3 py-2 font-mono text-sm font-bold tabular-nums text-ink-dark focus:border-micro-blue focus:outline-none disabled:opacity-50"
              />
            </label>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-4 border-t border-rule-soft pt-4">
            <div className="flex flex-wrap items-center gap-6">
              <label className="inline-flex cursor-pointer items-center gap-2 text-sm font-medium text-ink-dark">
                <input
                  type="checkbox"
                  checked={allowAutoFarm}
                  disabled={controlsDisabled}
                  onChange={(e) => {
                    setAllowAutoFarm(e.target.checked);
                    setFormDirty(true);
                  }}
                  className="h-4 w-4 accent-tactical-orange"
                />
                <span>材料不足时自动刷补给本</span>
              </label>

              <label className="inline-flex cursor-pointer items-center gap-2 text-sm font-medium text-ink-dark">
                <input
                  type="checkbox"
                  checked={dryRun}
                  disabled={controlsDisabled}
                  onChange={(e) => {
                    setDryRun(e.target.checked);
                    setFormDirty(true);
                  }}
                  className="h-4 w-4 accent-tactical-orange"
                />
                <span>演练模式（仅识别，不触发真实点击）</span>
              </label>
            </div>

            <div className="flex items-center gap-3">
              {saveFeedback && (
                <span
                  className={`inline-flex items-center gap-1.5 text-[13px] font-semibold ${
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
                className="decon-btn-orange inline-flex min-h-[42px] items-center gap-2 px-6 py-2 text-sm font-black decon-transition disabled:cursor-not-allowed"
              >
                <Save className="h-4 w-4" />
                {saving ? "保存中..." : "保存设置"}
              </button>
            </div>
          </div>
        </form>
      </section>

      {/* LAN Access Token */}
      <section className="decon-card-flat">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-rule-soft bg-bg-paper px-5 py-3.5">
          <div className="flex items-center gap-2">
            <KeyRound className="h-4 w-4 text-tactical-orange" />
            <h2 className="text-base font-bold text-ink-dark">局域网远程访问</h2>
          </div>
          <span className="font-mono text-[13px] text-ink-muted">
            {sec?.host ?? "127.0.0.1"} ·{" "}
            {authRequired ? "需要令牌校验" : "本机直连"}
          </span>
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
            placeholder="仅在局域网其他设备访问时需要填写 Bearer Token"
            className="flex-1 rounded-lg border-2 border-bg-black bg-bg-paper px-3 py-2 font-mono text-[13px] text-ink-dark focus:border-micro-blue focus:outline-none"
          />
          <div className="flex items-center gap-2">
            <button
              type="submit"
              className="decon-btn-black px-4 py-2 text-[13px] font-bold decon-transition"
            >
              应用重连
            </button>
            <button
              type="button"
              onClick={() => {
                setTokenInput("");
                onApplyToken("");
              }}
              className="decon-btn-white px-3.5 py-2 text-[13px] font-bold decon-transition"
            >
              清除
            </button>
          </div>
        </form>
      </section>
    </div>
  );
}
