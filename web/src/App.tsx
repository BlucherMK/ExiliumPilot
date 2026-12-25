import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  ArrowLeftRight,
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
import { TaskCenterPanel } from "./components/TaskCenterPanel";
import { VisionStudioPanel } from "./components/VisionStudioPanel";
import { useEngineStream } from "./hooks/useEngineStream";

type NavKey = "dashboard" | "tasks" | "vision" | "logs";

const NAV_ITEMS: Array<{
  key: NavKey;
  label: string;
  sublabel: string;
  icon: typeof LayoutDashboard;
}> = [
  {
    key: "dashboard",
    label: "Dashboard",
    sublabel: "总览监控",
    icon: LayoutDashboard,
  },
  {
    key: "tasks",
    label: "Task Center",
    sublabel: "任务中心",
    icon: ListChecks,
  },
  {
    key: "vision",
    label: "Vision Studio",
    sublabel: "视觉工坊",
    icon: Crosshair,
  },
  {
    key: "logs",
    label: "Logs & Snapshots",
    sublabel: "日志快照",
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

  const handleToggleRuntimeMode = useCallback(async () => {
    if (!stream.status || isReadonly || isBusyTask || switchingMode) return;
    setSwitchingMode(true);
    setBannerError(null);
    try {
      await apiClient.setRuntimeMode(!stream.status.mock_mode);
      await stream.refreshStatus();
    } catch (err) {
      setBannerError(err instanceof Error ? err.message : "运行模式切换失败");
    } finally {
      setSwitchingMode(false);
    }
  }, [isBusyTask, isReadonly, stream, switchingMode]);

  const handleEmergencyStop = useCallback(async () => {
    if (isReadonly) return;
    setStopping(true);
    setBannerError(null);
    try {
      await apiClient.stopTask();
      await stream.refreshStatus();
    } catch (err) {
      setBannerError(err instanceof Error ? err.message : "急停指令发送失败");
    } finally {
      setStopping(false);
    }
  }, [isReadonly, stream]);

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

  const connLabel =
    stream.connectionState === "open"
      ? "CONNECTED"
      : stream.connectionState === "connecting"
        ? "CONNECTING"
        : stream.connectionState === "auth_error"
          ? "AUTH REQUIRED"
          : "OFFLINE";

  const connStyle =
    stream.connectionState === "open"
      ? "border-emerald-500/50 bg-emerald-500/15 text-emerald-300"
      : stream.connectionState === "connecting"
        ? "border-amber-500/50 bg-amber-500/15 text-amber-300"
        : "border-red-500/50 bg-red-500/15 text-red-300";

  return (
    <div className="flex min-h-full flex-col bg-bg-base text-slate-100">
      {/* Top Header Bar */}
      <header className="sticky top-0 z-30 flex flex-wrap items-center justify-between gap-3 border-b border-border-subtle bg-bg-panel/95 px-4 py-2.5 backdrop-blur">
        <div className="flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded border border-amber-500/60 bg-amber-500/15">
              <Activity className="h-4 w-4 text-amber-400" />
            </div>
            <div className="leading-tight">
              <div className="text-sm font-bold tracking-wider text-slate-100">
                EXILIUM<span className="text-amber-400">PILOT</span>
              </div>
              <div className="font-mono text-[10px] tracking-widest text-slate-400">
                GF2 · TACTICAL CONSOLE
              </div>
            </div>
          </div>

          <div className="hidden h-5 w-px bg-border-strong sm:block" />

          <button
            type="button"
            disabled={!stream.status || isReadonly || isBusyTask || switchingMode}
            onClick={() => void handleToggleRuntimeMode()}
            title={
              !stream.status
                ? "正在连接后端..."
                : isReadonly
                  ? "LAN 只读模式下禁止切换模式"
                  : isBusyTask
                    ? "任务运行中无法切换模式"
                    : stream.status.mock_mode
                      ? "点击切换至实机 PC (Win32) 模式"
                      : "点击切换至离线演示 (Mock) 模式"
            }
            className={`inline-flex items-center gap-1.5 rounded border px-2 py-0.5 font-mono text-[10px] font-bold tracking-wide transition disabled:cursor-not-allowed disabled:opacity-60 ${
              stream.status?.mock_mode
                ? "border-amber-500/50 bg-amber-500/15 text-amber-300 hover:bg-amber-500/25"
                : "border-emerald-500/50 bg-emerald-500/15 text-emerald-300 hover:bg-emerald-500/25"
            }`}
          >
            <span>
              {switchingMode
                ? "SWITCHING..."
                : stream.status
                  ? stream.status.mock_mode
                    ? "MOCK 演示"
                    : "LIVE 实机"
                  : "LOADING"}
            </span>
            {stream.status && <ArrowLeftRight className="h-2.5 w-2.5 opacity-80" />}
          </button>

          {stream.status?.safety.dry_run && (
            <span className="rounded border border-cyan-500/50 bg-cyan-500/15 px-2 py-0.5 font-mono text-[10px] font-bold text-cyan-300">
              DRY RUN
            </span>
          )}

          <span
            className={`inline-flex items-center gap-1.5 rounded border px-2 py-0.5 font-mono text-[10px] font-semibold ${connStyle}`}
          >
            {stream.connectionState === "open" ? (
              <Wifi className="h-3 w-3" />
            ) : (
              <WifiOff className="h-3 w-3" />
            )}
            {connLabel}
          </span>

          <span className="rounded border border-border-strong bg-bg-base px-2.5 py-0.5 font-mono text-[10px] text-slate-300">
            PAGE:{" "}
            <strong className="text-cyan-300">
              {stream.status?.task.current_page ?? "UNKNOWN"}
            </strong>
          </span>
        </div>

        <button
          type="button"
          disabled={isReadonly || stopping}
          title={
            isReadonly
              ? "LAN 只读模式下已禁用控制指令"
              : "立即发送急停指令并停止当前任务 (F10)"
          }
          onClick={() => void handleEmergencyStop()}
          className="inline-flex items-center gap-2 rounded-md border border-red-500/70 bg-red-600 px-3.5 py-1.5 text-xs font-bold tracking-wide text-white shadow shadow-red-950/60 transition hover:bg-red-500 active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-40"
        >
          <OctagonX className="h-4 w-4" />
          <span>{stopping ? "STOPPING..." : "Emergency Stop (F10)"}</span>
        </button>
      </header>

      {/* Persistent Security & Error Banners */}
      {isReadonly && (
        <div className="flex items-center gap-2 border-b border-amber-500/40 bg-amber-950/40 px-4 py-2 text-xs text-amber-200">
          <ShieldAlert className="h-4 w-4 shrink-0 text-amber-400" />
          <span>
            <strong>LAN Read-Only Mode：</strong>
            当前服务以局域网只读模式运行，所有启动/停止/配置修改/模板保存操作均已禁用。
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
          className="flex flex-wrap items-center gap-2 border-b border-amber-500/50 bg-amber-950/50 px-4 py-2.5 text-xs"
        >
          <KeyRound className="h-4 w-4 shrink-0 text-amber-400" />
          <span className="font-medium text-amber-200">
            此实例已启用 LAN Bearer Token 鉴权：
          </span>
          <input
            type="password"
            value={quickToken}
            onChange={(e) => setQuickToken(e.target.value)}
            placeholder="粘贴终端打印的 Bearer Token"
            className="w-64 rounded border border-amber-500/40 bg-bg-base px-2.5 py-1 font-mono text-xs text-slate-100 focus:border-amber-400 focus:outline-none"
          />
          <button
            type="submit"
            className="rounded bg-amber-500 px-3 py-1 text-xs font-semibold text-slate-950 hover:bg-amber-400"
          >
            验证并连接
          </button>
        </form>
      )}

      {(bannerError || stream.lastError) && (
        <div className="border-b border-red-500/40 bg-red-950/40 px-4 py-1.5 font-mono text-[11px] text-red-300">
          {bannerError ?? stream.lastError}
        </div>
      )}

      {/* Main Body with Sidebar */}
      <div className="flex flex-1 flex-col lg:flex-row">
        <aside className="flex shrink-0 flex-row gap-1 overflow-x-auto border-b border-border-subtle bg-bg-panel/80 p-2 lg:w-56 lg:flex-col lg:border-r lg:border-b-0 lg:p-3">
          <nav className="flex flex-1 flex-row gap-1 lg:flex-col">
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              const active = activeNav === item.key;
              return (
                <button
                  key={item.key}
                  type="button"
                  onClick={() => setActiveNav(item.key)}
                  className={`flex shrink-0 items-center gap-3 rounded-md border px-3 py-2.5 text-left transition ${
                    active
                      ? "border-amber-500/50 bg-amber-500/12 text-amber-300"
                      : "border-transparent text-slate-400 hover:bg-bg-elevated hover:text-slate-100"
                  }`}
                >
                  <Icon className="h-4 w-4 shrink-0" />
                  <div className="leading-tight">
                    <div className="text-xs font-semibold">{item.label}</div>
                    <div className="hidden text-[10px] opacity-75 lg:block">
                      {item.sublabel}
                    </div>
                  </div>
                </button>
              );
            })}
          </nav>

          <div className="mt-auto hidden space-y-1.5 border-t border-border-subtle pt-3 font-mono text-[10px] text-slate-500 lg:block">
            <div className="flex justify-between">
              <span>SERVER</span>
              <span className="text-slate-300 uppercase">
                {stream.status?.server ?? "—"}
              </span>
            </div>
            <div className="flex justify-between">
              <span>CANONICAL</span>
              <span className="text-slate-300 tabular-nums">1920×1080</span>
            </div>
            <div className="flex justify-between">
              <span>HOST</span>
              <span className="truncate pl-2 text-slate-300">
                {stream.status?.security.host ?? "—"}
              </span>
            </div>
          </div>
        </aside>

        <main className="flex-1 overflow-y-auto p-4 lg:p-6">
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
