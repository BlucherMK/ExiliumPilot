import { useCallback, useEffect, useRef, useState } from "react";
import {
  Crosshair,
  KeyRound,
  Layers,
  ListChecks,
  OctagonX,
  ScrollText,
  Settings,
  ShieldAlert,
  Sparkles,
} from "lucide-react";

import { apiClient } from "./api/client";
import { DailyRoutinePanel } from "./components/DailyRoutinePanel";
import { DeconColorStage, type SceneKey } from "./components/DeconColorStage";
import { LogsSnapshotsPanel } from "./components/LogsSnapshotsPanel";
import { SettingsPanel } from "./components/SettingsPanel";
import { TacticalBackdropCanvas } from "./components/TacticalBackdropCanvas";
import { ElmoEmblem } from "./components/TacticalIcons";
import { TaskCenterPanel } from "./components/TaskCenterPanel";
import { VisionStudioPanel } from "./components/VisionStudioPanel";
import { useEngineStream } from "./hooks/useEngineStream";

const NAV_ITEMS: Array<{
  key: SceneKey;
  label: string;
  shortLabel: string;
  icon: typeof ListChecks;
}> = [
  { key: "daily", label: "每日一条龙", shortLabel: "一条龙", icon: ListChecks },
  { key: "tasks", label: "养成与刷本", shortLabel: "养成刷本", icon: Layers },
  { key: "vision", label: "画面校准", shortLabel: "校准", icon: Crosshair },
  { key: "logs", label: "运行日志", shortLabel: "日志", icon: ScrollText },
  { key: "settings", label: "高级设置", shortLabel: "设置", icon: Settings },
];

export function App() {
  const stream = useEngineStream();
  const [activeNav, setActiveNav] = useState<SceneKey>("daily");
  const [particlesEnabled, setParticlesEnabled] = useState(true);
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
      setBannerError(err instanceof Error ? err.message : "停止指令发送失败");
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

  const connDotColor =
    stream.connectionState === "open"
      ? "bg-micro-blue"
      : stream.connectionState === "connecting"
        ? "bg-tactical-orange"
        : "bg-status-danger-bright";

  const statusText =
    stream.connectionState !== "open"
      ? stream.connectionState === "connecting"
        ? "连接中"
        : stream.connectionState === "auth_error"
          ? "需令牌"
          : "未连接"
      : taskStatus === "RUNNING"
        ? "运行中"
        : taskStatus === "STOPPING"
          ? "停止中"
          : taskStatus === "PAUSED_NEEDS_INTERVENTION"
            ? "已暂停"
            : taskStatus === "ERROR"
              ? "异常"
              : "已连接 · 待命";

  return (
    <div className="relative flex min-h-full flex-col text-ink-dark lg:flex-row">
      {/* Multi-layered translucent Deconstructivist color-block stage (re-composes per module) */}
      <DeconColorStage scene={activeNav} />

      {/* Scene-reactive Orange + Carbon Black geometric particle canvas */}
      <TacticalBackdropCanvas
        enabled={particlesEnabled}
        scene={activeNav}
        isRunning={isBusyTask}
      />

      {/* Left Carbon-Black Tactical Spine (Desktop: 240px fixed; Mobile: compact top bar) */}
      <aside className="relative z-20 flex shrink-0 flex-col justify-between bg-bg-black/96 text-ink-light backdrop-blur-md lg:sticky lg:top-0 lg:h-screen lg:w-60 lg:border-r-2 lg:border-bg-black">
        <div>
          <div className="flex items-center justify-between gap-3 border-b border-white/12 px-4 py-3.5 lg:block lg:px-5 lg:py-5">
            <div className="flex items-center gap-3">
              <ElmoEmblem className="h-9 w-9 shrink-0" />
              <div className="leading-none">
                <div className="text-base font-bold tracking-tight text-ink-light">
                  EXILIUM<span className="text-tactical-orange">PILOT</span>
                </div>
                <div className="mt-1 text-[13px] text-ink-light-muted">
                  少前2 自动化助手
                </div>
              </div>
            </div>

            {/* Mobile compact status + F10 stop */}
            <div className="flex items-center gap-2 lg:hidden">
              <span className="inline-flex items-center gap-1.5 text-[13px] text-ink-light">
                <span className={`h-2 w-2 rounded-full ${connDotColor}`} />
                <span>{statusText}</span>
              </span>
              <button
                type="button"
                disabled={isReadonly || stopping}
                onClick={() => void handleEmergencyStop()}
                className="inline-flex min-h-[36px] items-center gap-1 rounded-lg bg-status-danger px-3 py-1.5 text-[13px] font-bold text-white decon-transition hover:bg-status-danger-bright disabled:opacity-45"
              >
                <OctagonX className="h-4 w-4" />
                <span>F10</span>
              </button>
            </div>
          </div>

          <nav
            aria-label="主导航"
            className="grid grid-cols-5 border-b border-white/12 lg:flex lg:flex-col lg:gap-1.5 lg:border-b-0 lg:p-3"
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
                  className={`flex min-h-[48px] flex-col items-center justify-center gap-1 px-1 py-2 text-center decon-transition lg:min-h-0 lg:flex-row lg:justify-start lg:gap-3 lg:rounded-lg lg:px-3.5 lg:py-3 lg:text-left ${
                    active
                      ? "bg-tactical-orange font-bold text-ink-dark shadow-[0_0_0_1px_rgba(255,255,255,0.12)]"
                      : "text-ink-light/85 hover:bg-bg-charcoal hover:text-ink-light"
                  }`}
                >
                  <Icon
                    className={`h-4 w-4 shrink-0 ${
                      active ? "text-ink-dark" : "text-ink-light-muted"
                    }`}
                  />
                  <span className="text-[13px] lg:hidden">{item.shortLabel}</span>
                  <span className="hidden text-sm lg:inline">{item.label}</span>
                </button>
              );
            })}
          </nav>
        </div>

        {/* Compact Switchable Status Bar pinned at Sidebar Bottom */}
        <div className="border-t border-white/12 bg-bg-charcoal/95 px-4 py-3 lg:space-y-3 lg:p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="hidden items-center gap-2 text-[13px] font-medium text-ink-light lg:inline-flex">
              <span
                className={`h-2 w-2 rounded-full ${connDotColor}`}
                aria-hidden="true"
              />
              <span>{statusText}</span>
            </span>

            <div
              role="group"
              aria-label="运行模式切换"
              className="inline-flex flex-1 rounded-lg border border-white/18 bg-bg-black p-0.5 text-[13px] lg:w-full lg:flex-none"
            >
              <button
                type="button"
                aria-pressed={!mockMode}
                disabled={
                  !stream.status || isReadonly || isBusyTask || switchingMode
                }
                onClick={() => void handleSwitchMode(false)}
                className={`min-h-[36px] flex-1 rounded-md px-2.5 py-1 font-medium decon-transition sm:min-h-[32px] disabled:opacity-45 ${
                  !mockMode && stream.status
                    ? "bg-ink-light font-bold text-ink-dark"
                    : "text-ink-light-muted hover:text-ink-light"
                }`}
              >
                实机
              </button>
              <button
                type="button"
                aria-pressed={mockMode}
                disabled={
                  !stream.status || isReadonly || isBusyTask || switchingMode
                }
                onClick={() => void handleSwitchMode(true)}
                className={`min-h-[36px] flex-1 rounded-md px-2.5 py-1 font-medium decon-transition sm:min-h-[32px] disabled:opacity-45 ${
                  mockMode && stream.status
                    ? "bg-tactical-orange font-bold text-ink-dark"
                    : "text-ink-light-muted hover:text-ink-light"
                }`}
              >
                演示
              </button>
            </div>

            <button
              type="button"
              aria-pressed={particlesEnabled}
              title={particlesEnabled ? "暂停背景粒子" : "开启背景粒子"}
              onClick={() => setParticlesEnabled((v) => !v)}
              className={`inline-flex min-h-[36px] items-center justify-center gap-1.5 rounded-lg border px-2.5 py-1 text-[13px] decon-transition sm:min-h-[32px] lg:w-full ${
                particlesEnabled
                  ? "border-white/25 bg-bg-black text-ink-light hover:border-tactical-orange"
                  : "border-white/12 bg-bg-black/60 text-ink-light-muted hover:text-ink-light"
              }`}
            >
              <Sparkles className="h-3.5 w-3.5 text-tactical-orange" />
              <span>背景粒子</span>
            </button>
          </div>

          <button
            type="button"
            disabled={isReadonly || stopping}
            title={
              isReadonly
                ? "局域网只读模式下已禁用控制"
                : "立即停止当前任务 (快捷键 F10)"
            }
            onClick={() => void handleEmergencyStop()}
            className="hidden min-h-[40px] w-full items-center justify-center gap-2 rounded-lg bg-status-danger px-3 py-2 text-[13px] font-bold text-white decon-transition hover:bg-status-danger-bright disabled:cursor-not-allowed disabled:opacity-45 lg:inline-flex"
          >
            <OctagonX className="h-4 w-4" />
            <span>{stopping ? "正在停止..." : "紧急停止 (F10)"}</span>
          </button>
        </div>
      </aside>

      {/* Right High-Contrast Deconstructivist Workspace */}
      <div className="relative z-10 flex min-w-0 flex-1 flex-col">
        {isReadonly && (
          <div className="flex items-center gap-2.5 border-b-2 border-bg-black bg-tactical-orange/25 px-5 py-2.5 text-[13px] font-medium text-ink-dark backdrop-blur-sm">
            <ShieldAlert className="h-4 w-4 shrink-0 text-tactical-orange-dim" />
            <span>当前为局域网只读模式，启动、停止与修改配置已锁定。</span>
          </div>
        )}

        {(stream.connectionState === "auth_error" ||
          (stream.authRequired && !stream.status)) && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              stream.applyToken(quickToken);
            }}
            className="flex flex-wrap items-center gap-3 border-b-2 border-bg-black bg-bg-white/92 px-5 py-3 text-[13px] backdrop-blur-md"
          >
            <KeyRound className="h-4 w-4 shrink-0 text-tactical-orange" />
            <span className="font-semibold text-ink-dark">
              需要局域网访问令牌：
            </span>
            <input
              type="password"
              value={quickToken}
              onChange={(e) => setQuickToken(e.target.value)}
              placeholder="输入终端显示的 Bearer Token"
              className="w-64 rounded-lg border-2 border-bg-black bg-bg-paper px-3 py-1.5 font-mono text-[13px] text-ink-dark focus:border-micro-blue focus:outline-none"
            />
            <button
              type="submit"
              className="decon-btn-orange px-4 py-1.5 text-[13px] font-bold decon-transition"
            >
              验证连接
            </button>
          </form>
        )}

        {(bannerError || stream.lastError) && (
          <div className="border-b-2 border-status-danger bg-red-50/95 px-5 py-2 font-mono text-[13px] text-status-danger">
            {bannerError ?? stream.lastError}
          </div>
        )}

        <main className="flex-1 overflow-y-auto p-4 sm:p-6 lg:p-8">
          <div key={activeNav} className="decon-page-enter">
            {activeNav === "daily" && (
              <DailyRoutinePanel
                status={stream.status}
                onRefreshStatus={stream.refreshStatus}
                onOpenSettings={() => setActiveNav("settings")}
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
            {activeNav === "settings" && (
              <SettingsPanel
                status={stream.status}
                connectionState={stream.connectionState}
                authRequired={stream.authRequired}
                token={stream.token}
                onApplyToken={stream.applyToken}
                onRefreshStatus={stream.refreshStatus}
              />
            )}
          </div>
        </main>
      </div>
    </div>
  );
}
