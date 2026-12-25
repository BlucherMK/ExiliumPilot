import { useCallback, useEffect, useRef, useState } from "react";
import {
  Crosshair,
  KeyRound,
  LayoutDashboard,
  ListChecks,
  OctagonX,
  ScrollText,
  ShieldAlert,
  Wifi,
  WifiOff,
} from "lucide-react";

import { apiClient } from "./api/client";
import { DashboardPanel } from "./components/DashboardPanel";
import { LogsSnapshotsPanel } from "./components/LogsSnapshotsPanel";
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
    caption: "状态与安全策略",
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
    caption: "视觉调试与采图",
    icon: Crosshair,
  },
  {
    key: "logs",
    label: "终端日志",
    caption: "事件流与快照",
    icon: ScrollText,
  },
];

export function App() {
  const stream = useEngineStream();
  const [activeNav, setActiveNav] = useState<NavKey>("dashboard");
  const [stopping, setStopping] = useState(false);
  const [switchingMode, setSwitchingMode] = useState(false);
  const [bannerError, setBannerError] = useState<string | null>(null);
  const [quickToken, setQuickToken] = useState(stream.token);

  useEffect(() => {
    setQuickToken(stream.token);
  }, [stream.token]);

  const isReadonly = stream.status?.security.lan_readonly ?? false;
  const isBusyTask =
    stream.status?.task.status === "RUNNING" ||
    stream.status?.task.status === "STOPPING";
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
      ? "遥测已连接"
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
    <div className="flex min-h-full flex-col bg-bg-base text-ink-primary">
      {/* Compact single-line Elmo Command Header */}
      <header className="sticky top-0 z-30 flex flex-wrap items-center justify-between gap-4 border-b border-border-subtle bg-bg-panel/95 px-5 py-3 backdrop-blur-sm">
        <div className="flex flex-wrap items-center gap-5">
          <div className="flex items-center gap-3">
            <ElmoEmblem className="h-9 w-9 shrink-0" />
            <div className="leading-none">
              <span className="text-lg font-bold tracking-tight text-ink-primary">
                Exilium<span className="text-elmo-orange">Pilot</span>
              </span>
              <span className="mt-0.5 block text-[13px] text-ink-muted">
                艾莫号战术终端
              </span>
            </div>
          </div>

          <div
            className="hidden h-7 w-px bg-border-subtle md:block"
            aria-hidden="true"
          />

          {/* Connected segmented mode switch (interactive non-button-wall control) */}
          <div
            role="group"
            aria-label="运行模式切换"
            className="inline-flex border border-border-strong bg-bg-recessed p-0.5 text-[13px]"
          >
            <button
              type="button"
              aria-pressed={!mockMode}
              disabled={!stream.status || isReadonly || isBusyTask || switchingMode}
              onClick={() => void handleSwitchMode(false)}
              className={`min-h-[38px] px-3 py-1.5 font-medium tactical-transition sm:min-h-[32px] sm:py-1 disabled:cursor-not-allowed disabled:opacity-50 ${
                !mockMode && stream.status
                  ? "bg-elmo-orange text-bg-base font-semibold"
                  : "text-ink-secondary hover:text-ink-primary"
              }`}
            >
              实机 PC
            </button>
            <button
              type="button"
              aria-pressed={mockMode}
              disabled={!stream.status || isReadonly || isBusyTask || switchingMode}
              onClick={() => void handleSwitchMode(true)}
              className={`min-h-[38px] px-3 py-1.5 font-medium tactical-transition sm:min-h-[32px] sm:py-1 disabled:cursor-not-allowed disabled:opacity-50 ${
                mockMode && stream.status
                  ? "bg-elmo-orange text-bg-base font-semibold"
                  : "text-ink-secondary hover:text-ink-primary"
              }`}
            >
              离线演示
            </button>
          </div>

          {/* Direct typographic status readout (zero decorative capsules) */}
          <div className="hidden items-center gap-4 text-[13px] text-ink-secondary xl:flex">
            <span className={`inline-flex items-center gap-1.5 font-medium ${connColor}`}>
              {stream.connectionState === "open" ? (
                <Wifi className="h-4 w-4" />
              ) : (
                <WifiOff className="h-4 w-4" />
              )}
              {connText}
            </span>
            <span className="text-border-strong">/</span>
            <span className="tabular-nums">
              当前界面：
              <strong className="font-mono font-semibold text-optical-cyan">
                {stream.status?.task.current_page ?? "UNKNOWN"}
              </strong>
            </span>
            {stream.status?.safety.dry_run && (
              <>
                <span className="text-border-strong">/</span>
                <span className="font-medium text-optical-cyan">演练拦截已开启</span>
              </>
            )}
          </div>
        </div>

        {/* Chamfered F10 Emergency Stop */}
        <button
          type="button"
          disabled={isReadonly || stopping}
          title={
            isReadonly
              ? "局域网只读模式下已禁用控制指令"
              : "立即中止所有自动化动作 (快捷键 F10)"
          }
          onClick={() => void handleEmergencyStop()}
          className="chamfer-btn inline-flex items-center gap-2 bg-status-danger px-4 py-2 text-[13px] font-semibold text-white tactical-transition hover:bg-red-500 active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-45"
        >
          <OctagonX className="h-4 w-4" />
          <span>{stopping ? "正在中止..." : "紧急中止 (F10)"}</span>
        </button>
      </header>

      {/* Security & Error Notices */}
      {isReadonly && (
        <div className="flex items-center gap-2.5 border-b border-elmo-orange/40 bg-elmo-orange/10 px-5 py-2.5 text-[13px] text-ink-primary">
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
          className="flex flex-wrap items-center gap-3 border-b border-elmo-orange/50 bg-bg-panel px-5 py-3 text-[13px]"
        >
          <KeyRound className="h-4 w-4 shrink-0 text-elmo-orange" />
          <span className="font-medium text-ink-primary">
            此实例已开启局域网令牌校验：
          </span>
          <input
            type="password"
            value={quickToken}
            onChange={(e) => setQuickToken(e.target.value)}
            placeholder="粘贴终端显示的 Bearer Token"
            className="w-72 border border-border-strong bg-bg-recessed px-3 py-1.5 font-mono text-[13px] text-ink-primary placeholder:text-ink-muted focus:border-elmo-orange focus:outline-none"
          />
          <button
            type="submit"
            className="chamfer-sm bg-elmo-orange px-4 py-1.5 text-[13px] font-semibold text-bg-base tactical-transition hover:bg-elmo-orange-bright"
          >
            验证连接
          </button>
        </form>
      )}

      {(bannerError || stream.lastError) && (
        <div className="border-b border-status-danger/40 bg-status-danger/10 px-5 py-2 font-mono text-[13px] text-red-200">
          {bannerError ?? stream.lastError}
        </div>
      )}

      {/* Main Tactical Layout */}
      <div className="flex flex-1 flex-col lg:flex-row">
        <aside className="flex shrink-0 flex-col border-b border-border-subtle bg-bg-panel lg:w-60 lg:border-r lg:border-b-0">
          <nav
            aria-label="主功能导航"
            className="grid grid-cols-4 lg:flex lg:flex-1 lg:flex-col"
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
                  className={`relative flex min-h-[48px] flex-col items-center justify-center gap-1 border-b-2 px-2 py-2.5 text-center tactical-transition sm:flex-row sm:gap-2.5 sm:px-3 lg:min-h-0 lg:justify-start lg:gap-3.5 lg:border-b lg:border-l-[3px] lg:border-b-border-subtle/50 lg:px-5 lg:py-3.5 lg:text-left ${
                    active
                      ? "border-b-elmo-orange bg-bg-elevated text-ink-primary lg:border-l-elmo-orange"
                      : "border-b-transparent text-ink-secondary hover:bg-bg-elevated/60 hover:text-ink-primary lg:border-l-transparent"
                  }`}
                >
                  <Icon
                    className={`h-4 w-4 shrink-0 ${
                      active ? "text-elmo-orange" : "text-ink-muted"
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

          {/* Compact System Footer Spec */}
          <dl className="mt-auto hidden space-y-2 border-t border-border-subtle px-5 py-4 text-[13px] text-ink-muted lg:block">
            <div className="flex items-center justify-between">
              <dt>区服资产</dt>
              <dd className="font-mono font-medium uppercase text-ink-secondary">
                {stream.status?.server ?? "-"}
              </dd>
            </div>
            <div className="flex items-center justify-between">
              <dt>基准画幅</dt>
              <dd className="font-mono font-medium tabular-nums text-ink-secondary">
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

        <main className="flex-1 overflow-y-auto p-5 lg:p-7">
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
  );
}
