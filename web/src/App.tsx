import { useCallback, useEffect, useRef, useState } from "react";
import {
  Crosshair,
  KeyRound,
  LayoutDashboard,
  ListChecks,
  OctagonX,
  ScrollText,
  ShieldAlert,
  Sparkles,
  Wifi,
  WifiOff,
} from "lucide-react";

import { apiClient } from "./api/client";
import { DashboardPanel } from "./components/DashboardPanel";
import { LogsSnapshotsPanel } from "./components/LogsSnapshotsPanel";
import {
  NeuralFlowCanvas,
  type FlowActivityMode,
} from "./components/NeuralFlowCanvas";
import { ElmoEmblem } from "./components/TacticalIcons";
import { TaskCenterPanel } from "./components/TaskCenterPanel";
import { VisionStudioPanel } from "./components/VisionStudioPanel";
import { useEngineStream } from "./hooks/useEngineStream";

type NavKey = "dashboard" | "tasks" | "vision" | "logs";

const NAV_ITEMS: Array<{
  key: NavKey;
  label: string;
  caption: string;
  icon: typeof LayoutDashboard;
}> = [
  {
    key: "dashboard",
    label: "作战总览",
    caption: "链路态势与护栏",
    icon: LayoutDashboard,
  },
  {
    key: "tasks",
    label: "任务中心",
    caption: "整备养成与补给",
    icon: ListChecks,
  },
  {
    key: "vision",
    label: "火控标定台",
    caption: "光学标定与采图",
    icon: Crosshair,
  },
  {
    key: "logs",
    label: "终端日志",
    caption: "事件流与取证",
    icon: ScrollText,
  },
];

export function App() {
  const stream = useEngineStream();
  const [activeNav, setActiveNav] = useState<NavKey>("dashboard");
  const [flowEnabled, setFlowEnabled] = useState(true);
  const [stopping, setStopping] = useState(false);
  const [switchingMode, setSwitchingMode] = useState(false);
  const [bannerError, setBannerError] = useState<string | null>(null);
  const [quickToken, setQuickToken] = useState(stream.token);

  useEffect(() => {
    setQuickToken(stream.token);
  }, [stream.token]);

  const isReadonly = stream.status?.security.lan_readonly ?? false;
  const taskStatus = stream.status?.task.status ?? "IDLE";
  const isBusyTask = taskStatus === "RUNNING" || taskStatus === "STOPPING";
  const mockMode = stream.status?.mock_mode ?? false;

  const activityMode: FlowActivityMode =
    taskStatus === "ERROR"
      ? "danger"
      : isBusyTask
        ? "running"
        : "idle";

  const refreshStatusRef = useRef(stream.refreshStatus);
  refreshStatusRef.current = stream.refreshStatus;

  const stoppingRef = useRef(stopping);
  stoppingRef.current = stopping;

  const handleEmergencyStop = useCallback(async () => {
    if (isReadonly || stoppingRef.current) return;
    setStopping(true);
    setBannerError(null);
    try {
      await apiClient.stopTask();
      await refreshStatusRef.current();
    } catch (err) {
      setBannerError(err instanceof Error ? err.message : "急停指令发送失败");
    } finally {
      setStopping(false);
    }
  }, [isReadonly]);

  const handleSwitchMode = useCallback(
    async (targetMock: boolean) => {
      if (
        !stream.status ||
        stream.status.mock_mode === targetMock ||
        isReadonly ||
        isBusyTask ||
        switchingMode
      ) {
        return;
      }
      setSwitchingMode(true);
      setBannerError(null);
      try {
        await apiClient.setRuntimeMode(targetMock);
        await refreshStatusRef.current();
      } catch (err) {
        setBannerError(err instanceof Error ? err.message : "运行模式切换失败");
      } finally {
        setSwitchingMode(false);
      }
    },
    [isBusyTask, isReadonly, stream.status, switchingMode],
  );

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "F10" && !isReadonly) {
        e.preventDefault();
        void handleEmergencyStop();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [handleEmergencyStop, isReadonly]);

  const connText =
    stream.connectionState === "open"
      ? "遥测在线"
      : stream.connectionState === "connecting"
        ? "连接中"
        : stream.connectionState === "auth_error"
          ? "需要鉴权"
          : "离线";

  const connColor =
    stream.connectionState === "open"
      ? "text-status-ok"
      : stream.connectionState === "connecting"
        ? "text-elmo-orange-bright"
        : "text-status-danger";

  return (
    <div
      data-motion={flowEnabled ? "on" : "off"}
      className="relative flex min-h-full flex-col bg-bg-base text-ink-primary"
    >
      {/* Full-viewport Interactive Particle Flow Field & Glowing Bezier Curves */}
      <NeuralFlowCanvas enabled={flowEnabled} activityMode={activityMode} />

      <div className="relative z-10 flex min-h-full flex-1 flex-col">
        {/* Sleek Floating Smoked-Glass Command Header */}
        <header className="sticky top-0 z-30 flex flex-wrap items-center justify-between gap-3 border-b border-white/[0.08] bg-[#060b16]/75 px-4 py-3 backdrop-blur-2xl sm:px-6">
          <div className="flex flex-wrap items-center gap-4 sm:gap-5">
            <div className="flex items-center gap-3">
              <ElmoEmblem className="h-9 w-9 shrink-0 drop-shadow-[0_0_12px_rgba(34,211,238,0.35)]" />
              <div className="leading-none">
                <span className="text-lg font-bold tracking-tight text-ink-primary">
                  Exilium
                  <span className="bg-gradient-to-r from-optical-cyan to-elmo-orange bg-clip-text text-transparent">
                    Pilot
                  </span>
                </span>
                <span className="mt-0.5 block text-[13px] text-ink-muted">
                  艾莫号全息指挥终端
                </span>
              </div>
            </div>

            <div
              className="hidden h-7 w-px bg-white/10 md:block"
              aria-hidden="true"
            />

            {/* Connected glass segmented mode switch */}
            <div
              role="group"
              aria-label="运行模式切换"
              className="inline-flex rounded-xl border border-white/12 bg-bg-recessed/80 p-1 text-[13px]"
            >
              <button
                type="button"
                aria-pressed={!mockMode}
                disabled={
                  !stream.status || isReadonly || isBusyTask || switchingMode
                }
                onClick={() => void handleSwitchMode(false)}
                className={`min-h-[36px] rounded-lg px-3 py-1 font-medium tactical-transition sm:min-h-[30px] disabled:cursor-not-allowed disabled:opacity-50 ${
                  !mockMode && stream.status
                    ? "bg-gradient-to-r from-optical-cyan/90 to-optical-sky/90 text-bg-base font-semibold shadow-[0_0_16px_-3px_rgba(34,211,238,0.65)]"
                    : "text-ink-secondary hover:text-ink-primary"
                }`}
              >
                实机 PC
              </button>
              <button
                type="button"
                aria-pressed={mockMode}
                disabled={
                  !stream.status || isReadonly || isBusyTask || switchingMode
                }
                onClick={() => void handleSwitchMode(true)}
                className={`min-h-[36px] rounded-lg px-3 py-1 font-medium tactical-transition sm:min-h-[30px] disabled:cursor-not-allowed disabled:opacity-50 ${
                  mockMode && stream.status
                    ? "bg-gradient-to-r from-elmo-orange to-elmo-orange-bright text-bg-base font-semibold shadow-[0_0_16px_-3px_rgba(255,122,31,0.65)]"
                    : "text-ink-secondary hover:text-ink-primary"
                }`}
              >
                离线演示
              </button>
            </div>

            {/* Direct typographic telemetry readout */}
            <div className="hidden items-center gap-3.5 text-[13px] text-ink-secondary xl:flex">
              <span
                className={`inline-flex items-center gap-1.5 font-medium ${connColor}`}
              >
                {stream.connectionState === "open" ? (
                  <Wifi className="h-4 w-4" />
                ) : (
                  <WifiOff className="h-4 w-4" />
                )}
                {connText}
              </span>
              <span className="text-white/20">/</span>
              <span className="tabular-nums">
                当前页：
                <strong className="font-mono font-semibold text-optical-cyan">
                  {stream.status?.task.current_page ?? "UNKNOWN"}
                </strong>
              </span>
              {stream.status?.safety.dry_run && (
                <>
                  <span className="text-white/20">/</span>
                  <span className="font-medium text-elmo-orange-bright">
                    演练拦截
                  </span>
                </>
              )}
            </div>
          </div>

          <div className="flex items-center gap-2.5">
            {/* WCAG 2.2.2 Pause/Resume control for continuous background motion */}
            <button
              type="button"
              aria-pressed={flowEnabled}
              title={
                flowEnabled
                  ? "暂停粒子与曲线流动（保留静态画面）"
                  : "开启粒子与曲线动态流场"
              }
              onClick={() => setFlowEnabled((prev) => !prev)}
              className={`inline-flex min-h-[38px] items-center gap-1.5 rounded-xl border px-3 py-1.5 text-[13px] font-medium tactical-transition ${
                flowEnabled
                  ? "border-optical-cyan/35 bg-optical-cyan/10 text-optical-cyan hover:border-optical-cyan/60 hover:bg-optical-cyan/15"
                  : "border-white/12 bg-bg-recessed/70 text-ink-muted hover:border-white/25 hover:text-ink-primary"
              }`}
            >
              <Sparkles className="h-4 w-4" />
              <span>流场动效</span>
            </button>

            {/* Luminous F10 Emergency Stop */}
            <button
              type="button"
              disabled={isReadonly || stopping}
              title={
                isReadonly
                  ? "局域网只读模式下已禁用控制指令"
                  : "立即中止所有自动化动作 (快捷键 F10)"
              }
              onClick={() => void handleEmergencyStop()}
              className="inline-flex min-h-[38px] items-center gap-2 rounded-xl border border-red-400/40 bg-gradient-to-r from-red-600 to-rose-500 px-4 py-1.5 text-[13px] font-semibold text-white shadow-[0_0_20px_-4px_rgba(248,113,113,0.65)] tactical-transition hover:brightness-110 active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-45"
            >
              <OctagonX className="h-4 w-4" />
              <span>{stopping ? "正在中止..." : "紧急中止 (F10)"}</span>
            </button>
          </div>
        </header>

        {/* Security & Error Notices */}
        {isReadonly && (
          <div className="flex items-center gap-2.5 border-b border-elmo-orange/35 bg-elmo-orange/10 px-5 py-2.5 text-[13px] text-ink-primary backdrop-blur-md">
            <ShieldAlert className="h-4 w-4 shrink-0 text-elmo-orange" />
            <span>
              当前处于局域网只读模式，仅允许查看遥测画面与日志，启动、停止、改配置与保存模板均已锁定。
            </span>
          </div>
        )}

        {(stream.connectionState === "auth_error" ||
          (stream.authRequired && !stream.status)) && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              stream.applyToken(quickToken);
            }}
            className="flex flex-wrap items-center gap-3 border-b border-optical-cyan/30 bg-[#070d1c]/85 px-5 py-3 text-[13px] backdrop-blur-xl"
          >
            <KeyRound className="h-4 w-4 shrink-0 text-optical-cyan" />
            <span className="font-medium text-ink-primary">
              此实例已开启局域网令牌校验：
            </span>
            <input
              type="password"
              value={quickToken}
              onChange={(e) => setQuickToken(e.target.value)}
              placeholder="粘贴终端显示的 Bearer Token"
              className="w-72 rounded-xl border border-white/15 bg-bg-recessed/80 px-3 py-1.5 font-mono text-[13px] text-ink-primary placeholder:text-ink-muted focus:border-optical-cyan focus:outline-none"
            />
            <button
              type="submit"
              className="rounded-xl bg-gradient-to-r from-optical-cyan to-optical-sky px-4 py-1.5 text-[13px] font-semibold text-bg-base tactical-transition hover:brightness-110"
            >
              验证连接
            </button>
          </form>
        )}

        {(bannerError || stream.lastError) && (
          <div className="border-b border-status-danger/35 bg-status-danger/12 px-5 py-2 font-mono text-[13px] text-red-200 backdrop-blur-md">
            {bannerError ?? stream.lastError}
          </div>
        )}

        {/* Main Holographic Workspace */}
        <div className="flex flex-1 flex-col lg:flex-row">
          <aside className="flex shrink-0 flex-col border-b border-white/[0.08] bg-[#070c18]/65 backdrop-blur-xl lg:w-64 lg:border-r lg:border-b-0">
            <nav
              aria-label="主功能导航"
              className="grid grid-cols-4 gap-1 p-1.5 lg:flex lg:flex-1 lg:flex-col lg:gap-1.5 lg:p-3.5"
            >
              {NAV_ITEMS.map((item) => {
                const Icon = item.icon;
                const active = activeNav === item.key;
                return (
                  <button
                    key={item.key}
                    type="button"
                    aria-current={active ? "page" : undefined}
                    onClick={() => setActiveNav(item.key)}
                    className={`relative flex min-h-[48px] flex-col items-center justify-center gap-1 rounded-xl px-2 py-2 text-center tactical-transition sm:flex-row sm:gap-2.5 sm:px-3 lg:min-h-0 lg:justify-start lg:gap-3.5 lg:px-4 lg:py-3 lg:text-left ${
                      active
                        ? "border border-optical-cyan/35 bg-gradient-to-r from-optical-cyan/16 via-optical-sky/8 to-elmo-orange/10 text-ink-primary shadow-[0_0_24px_-8px_rgba(34,211,238,0.55)]"
                        : "border border-transparent text-ink-secondary hover:border-white/10 hover:bg-white/[0.04] hover:text-ink-primary"
                    }`}
                  >
                    <Icon
                      className={`h-4 w-4 shrink-0 ${
                        active ? "text-optical-cyan" : "text-ink-muted"
                      }`}
                    />
                    <div className="leading-snug">
                      <div className="text-[13px] font-semibold sm:text-sm">
                        {item.label}
                      </div>
                      <div className="hidden text-[13px] text-ink-muted lg:block">
                        {item.caption}
                      </div>
                    </div>
                  </button>
                );
              })}
            </nav>

            {/* Compact System Spec Footer */}
            <dl className="mt-auto hidden space-y-2 border-t border-white/[0.08] px-5 py-4 text-[13px] text-ink-muted lg:block">
              <div className="flex items-center justify-between">
                <dt>区服资产</dt>
                <dd className="font-mono font-medium uppercase text-ink-secondary">
                  {stream.status?.server ?? "-"}
                </dd>
              </div>
              <div className="flex items-center justify-between">
                <dt>基准画幅</dt>
                <dd className="font-mono font-medium tabular-nums text-optical-cyan">
                  1920×1080
                </dd>
              </div>
              <div className="flex items-center justify-between">
                <dt>监听地址</dt>
                <dd className="truncate pl-2 font-mono text-ink-secondary">
                  {stream.status?.security.host ?? "-"}
                </dd>
              </div>
            </dl>
          </aside>

          <main className="flex-1 overflow-y-auto p-4 sm:p-6 lg:p-7">
            {activeNav === "dashboard" && (
              <DashboardPanel
                status={stream.status}
                connectionState={stream.connectionState}
                authRequired={stream.authRequired}
                token={stream.token}
                onApplyToken={stream.applyToken}
                onRefreshStatus={stream.refreshStatus}
              />
            )}
            {activeNav === "tasks" && (
              <TaskCenterPanel
                status={stream.status}
                onRefreshStatus={stream.refreshStatus}
              />
            )}
            {activeNav === "vision" && (
              <VisionStudioPanel
                status={stream.status}
                latestFrame={stream.latestFrame}
              />
            )}
            {activeNav === "logs" && (
              <LogsSnapshotsPanel
                events={stream.events}
                onRefreshEvents={stream.refreshEvents}
                onClearEvents={stream.clearEvents}
                token={stream.token}
              />
            )}
          </main>
        </div>
      </div>
    </div>
  );
}
