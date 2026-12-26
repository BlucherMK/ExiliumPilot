import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Download,
  Image as ImageIcon,
  RefreshCw,
  ScrollText,
  Trash2,
} from "lucide-react";

import {
  apiClient,
  fetchSnapshotBlobUrl,
  type EngineEvent,
  type EventLevel,
  type SnapshotEntry,
} from "../api/client";

interface LogsSnapshotsPanelProps {
  events: EngineEvent[];
  onRefreshEvents: () => Promise<void>;
  onClearEvents: () => void;
  token: string;
}

type LevelFilter = "ALL" | EventLevel;

const LEVEL_TEXT: Record<EventLevel, string> = {
  DEBUG: "text-ink-muted",
  INFO: "text-status-ok",
  WARNING: "text-tactical-orange-dim",
  ERROR: "text-status-danger",
};

export function LogsSnapshotsPanel({
  events,
  onRefreshEvents,
  onClearEvents,
  token,
}: LogsSnapshotsPanelProps) {
  const [levelFilter, setLevelFilter] = useState<LevelFilter>("ALL");
  const [search, setSearch] = useState("");
  const [autoScroll, setAutoScroll] = useState(true);
  const logContainerRef = useRef<HTMLDivElement | null>(null);

  const [snapshots, setSnapshots] = useState<SnapshotEntry[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [rawImgUrl, setRawImgUrl] = useState<string | null>(null);
  const [annotatedImgUrl, setAnnotatedImgUrl] = useState<string | null>(null);
  const [imgError, setImgError] = useState<string | null>(null);
  const [loadingSnaps, setLoadingSnaps] = useState(false);
  const [snapError, setSnapError] = useState<string | null>(null);

  const filteredEvents = useMemo(() => {
    const q = search.trim().toLowerCase();
    return events.filter((ev) => {
      if (levelFilter !== "ALL" && ev.level !== levelFilter) return false;
      if (!q) return true;
      return (
        ev.message.toLowerCase().includes(q) ||
        ev.category.toLowerCase().includes(q)
      );
    });
  }, [events, levelFilter, search]);

  useEffect(() => {
    if (autoScroll && logContainerRef.current) {
      logContainerRef.current.scrollTop = logContainerRef.current.scrollHeight;
    }
  }, [autoScroll, filteredEvents.length]);

  const loadSnapshots = useCallback(async () => {
    setLoadingSnaps(true);
    setSnapError(null);
    try {
      const list = await apiClient.listSnapshots();
      setSnapshots(list);
      setSelectedId((prev) =>
        prev && list.some((s) => s.id === prev) ? prev : (list[0]?.id ?? null),
      );
    } catch (err) {
      setSnapError(err instanceof Error ? err.message : "加载异常截图失败");
    } finally {
      setLoadingSnaps(false);
    }
  }, []);

  useEffect(() => {
    void loadSnapshots();
  }, [loadSnapshots, token]);

  const selectedSnapshot = useMemo(
    () => snapshots.find((s) => s.id === selectedId) ?? null,
    [selectedId, snapshots],
  );
  const selectedSnapKey = selectedSnapshot
    ? `${selectedSnapshot.id}:${selectedSnapshot.files.join(",")}`
    : "";

  useEffect(() => {
    if (!selectedSnapshot) {
      setRawImgUrl(null);
      setAnnotatedImgUrl(null);
      setImgError(null);
      return;
    }

    const controller = new AbortController();
    const createdUrls: string[] = [];

    const loadFile = async (filename: string): Promise<string | null> => {
      if (!selectedSnapshot.files.includes(filename)) return null;
      const url = await fetchSnapshotBlobUrl(
        selectedSnapshot.id,
        filename,
        controller.signal,
      );
      if (controller.signal.aborted) {
        URL.revokeObjectURL(url);
        return null;
      }
      createdUrls.push(url);
      return url;
    };

    const loadAll = async () => {
      setRawImgUrl(null);
      setAnnotatedImgUrl(null);
      setImgError(null);
      try {
        const [rawUrl, annUrl] = await Promise.all([
          loadFile("raw.png"),
          loadFile("annotated.png"),
        ]);
        if (!controller.signal.aborted) {
          setRawImgUrl(rawUrl);
          setAnnotatedImgUrl(annUrl);
        }
      } catch (err) {
        if (!controller.signal.aborted) {
          setImgError(err instanceof Error ? err.message : "截图加载失败");
        }
      }
    };

    void loadAll();

    return () => {
      controller.abort();
      for (const url of createdUrls) {
        URL.revokeObjectURL(url);
      }
    };
  }, [selectedSnapKey, token]);

  const handleDownloadState = () => {
    if (!selectedSnapshot?.state) return;
    const blob = new Blob([JSON.stringify(selectedSnapshot.state, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `${selectedSnapshot.id}-state.json`;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  return (
    <div className="space-y-6">
      <header className="border-b-2 border-bg-black pb-4">
        <h1 className="decon-heading-wrap text-2xl font-black tracking-tight text-ink-dark sm:text-3xl">
          运行日志
        </h1>
        <p className="mt-1 text-sm text-ink-body">
          查看实时执行记录与异常中断时自动保存的现场截图。
        </p>
      </header>

      {/* Editorial Monochrome Event Log Table */}
      <section className="decon-card">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b-2 border-bg-black bg-bg-black px-5 py-3.5 text-ink-light">
          <div className="flex items-center gap-2.5">
            <ScrollText className="h-4 w-4 text-tactical-orange" />
            <h2 className="text-base font-bold">实时事件流</h2>
            <span className="font-mono text-[13px] tabular-nums text-ink-light-muted">
              {filteredEvents.length} / {events.length}
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div
              role="group"
              aria-label="日志级别过滤"
              className="inline-flex rounded-lg border border-white/20 bg-bg-charcoal p-0.5 text-[13px]"
            >
              {(["ALL", "INFO", "WARNING", "ERROR"] as const).map((lvl) => (
                <button
                  key={lvl}
                  type="button"
                  aria-pressed={levelFilter === lvl}
                  onClick={() => setLevelFilter(lvl)}
                  className={`rounded-md px-2.5 py-1 font-mono font-bold decon-transition ${
                    levelFilter === lvl
                      ? "bg-tactical-orange text-ink-dark"
                      : "text-ink-light-muted hover:text-ink-light"
                  }`}
                >
                  {lvl}
                </button>
              ))}
            </div>

            <input
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="筛选关键词"
              className="w-40 rounded-lg border border-white/25 bg-bg-charcoal px-3 py-1 text-[13px] text-ink-light placeholder:text-ink-light-muted focus:border-micro-blue focus:outline-none"
            />

            <label className="inline-flex cursor-pointer items-center gap-1.5 text-[13px] text-ink-light">
              <input
                type="checkbox"
                checked={autoScroll}
                onChange={(e) => setAutoScroll(e.target.checked)}
                className="h-4 w-4 accent-tactical-orange"
              />
              自动滚动
            </label>

            <button
              type="button"
              onClick={() => void onRefreshEvents()}
              className="inline-flex items-center gap-1 rounded-md border border-white/25 bg-bg-charcoal px-3 py-1 text-[13px] font-semibold text-ink-light decon-transition hover:border-tactical-orange hover:text-tactical-orange"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              刷新
            </button>

            <button
              type="button"
              onClick={onClearEvents}
              className="inline-flex items-center gap-1 rounded-md border border-white/25 bg-bg-charcoal px-3 py-1 text-[13px] font-semibold text-ink-light decon-transition hover:border-status-danger hover:text-status-danger-bright"
            >
              <Trash2 className="h-3.5 w-3.5" />
              清空
            </button>
          </div>
        </div>

        <div
          ref={logContainerRef}
          className="h-72 overflow-y-auto bg-bg-white p-2 font-mono text-[13px] leading-relaxed"
        >
          {filteredEvents.length === 0 ? (
            <div className="py-12 text-center font-sans text-sm text-ink-muted">
              暂无匹配日志
            </div>
          ) : (
            filteredEvents.map((ev, idx) => (
              <div
                key={`${ev.timestamp}-${idx}`}
                className="grid grid-cols-[auto_4.5rem_auto_1fr] items-baseline gap-3 border-b border-rule-soft px-2.5 py-1.5 hover:bg-bg-paper"
              >
                <span className="text-ink-muted tabular-nums">
                  {new Date(ev.timestamp).toLocaleTimeString()}
                </span>
                <span className={`font-bold ${LEVEL_TEXT[ev.level]}`}>
                  {ev.level}
                </span>
                <span className="font-semibold text-ink-dark">
                  {ev.category}
                </span>
                <span className="break-all text-ink-body">
                  {ev.message}
                  {Object.keys(ev.payload).length > 0 && (
                    <span className="ml-2 text-ink-muted">
                      {JSON.stringify(ev.payload)}
                    </span>
                  )}
                </span>
              </div>
            ))
          )}
        </div>
      </section>

      {/* Exception Snapshots */}
      <section className="decon-card-flat">
        <div className="flex items-center justify-between gap-2 border-b-2 border-bg-black bg-bg-paper px-5 py-3.5">
          <div className="flex items-center gap-2">
            <ImageIcon className="h-4 w-4 text-tactical-orange" />
            <h2 className="text-base font-bold text-ink-dark">异常现场截图</h2>
            <span className="font-mono text-[13px] tabular-nums text-ink-muted">
              {snapshots.length} 份
            </span>
          </div>
          <button
            type="button"
            disabled={loadingSnaps}
            onClick={() => void loadSnapshots()}
            className="decon-btn-white inline-flex items-center gap-1.5 px-3.5 py-1.5 text-[13px] font-bold decon-transition disabled:opacity-50"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            {loadingSnaps ? "加载中..." : "刷新截图"}
          </button>
        </div>

        {snapError && (
          <div className="m-4 rounded-lg border-2 border-status-danger bg-red-50 px-4 py-2 text-[13px] font-semibold text-status-danger">
            {snapError}
          </div>
        )}

        <div className="grid grid-cols-1 divide-y-2 divide-bg-black lg:grid-cols-12 lg:divide-x-2 lg:divide-y-0">
          <div className="max-h-96 overflow-y-auto bg-bg-paper/60 p-2 lg:col-span-3">
            {snapshots.length === 0 ? (
              <div className="px-3 py-10 text-center text-sm text-ink-muted">
                暂无异常截图
              </div>
            ) : (
              <ul className="space-y-1">
                {snapshots.map((snap) => {
                  const active = snap.id === selectedId;
                  const reason =
                    typeof snap.state?.reason === "string"
                      ? snap.state.reason
                      : typeof snap.state?.page_id === "string"
                        ? snap.state.page_id
                        : "";
                  return (
                    <li key={snap.id}>
                      <button
                        type="button"
                        onClick={() => setSelectedId(snap.id)}
                        className={`w-full rounded-lg border-2 px-3 py-2.5 text-left decon-transition ${
                          active
                            ? "border-bg-black bg-tactical-orange font-bold text-ink-dark"
                            : "border-transparent text-ink-body hover:border-bg-black hover:bg-bg-white"
                        }`}
                      >
                        <div className="truncate font-mono text-[13px] font-bold">
                          {snap.id}
                        </div>
                        {reason && (
                          <div className="mt-0.5 truncate text-[13px] opacity-80">
                            {reason}
                          </div>
                        )}
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>

          <div className="space-y-4 p-5 lg:col-span-9">
            {!selectedSnapshot ? (
              <div className="py-16 text-center text-sm text-ink-muted">
                在左侧选择一条记录，查看原始画面、标注画面与状态详情
              </div>
            ) : (
              <>
                {imgError && (
                  <div className="border-2 border-status-danger bg-red-50 px-4 py-2 text-[13px] font-semibold text-status-danger">
                    {imgError}
                  </div>
                )}

                <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                  <div className="space-y-1.5">
                    <p className="font-mono text-[13px] font-bold text-ink-dark">
                      raw.png
                    </p>
                    <div className="overflow-hidden rounded-lg border-2 border-bg-black bg-bg-black">
                      {rawImgUrl ? (
                        <img
                          src={rawImgUrl}
                          alt={`${selectedSnapshot.id} 原始画面`}
                          className="aspect-video w-full object-contain"
                        />
                      ) : (
                        <div className="flex aspect-video items-center justify-center text-[13px] text-ink-light-muted">
                          {imgError
                            ? "图像加载失败"
                            : selectedSnapshot.files.includes("raw.png")
                              ? "加载中..."
                              : "无 raw.png"}
                        </div>
                      )}
                    </div>
                  </div>
                  <div className="space-y-1.5">
                    <p className="font-mono text-[13px] font-bold text-ink-dark">
                      annotated.png
                    </p>
                    <div className="overflow-hidden rounded-lg border-2 border-bg-black bg-bg-black">
                      {annotatedImgUrl ? (
                        <img
                          src={annotatedImgUrl}
                          alt={`${selectedSnapshot.id} 标注画面`}
                          className="aspect-video w-full object-contain"
                        />
                      ) : (
                        <div className="flex aspect-video items-center justify-center text-[13px] text-ink-light-muted">
                          {imgError
                            ? "图像加载失败"
                            : selectedSnapshot.files.includes("annotated.png")
                              ? "加载中..."
                              : "无 annotated.png"}
                        </div>
                      )}
                    </div>
                  </div>
                </div>

                <div className="space-y-2">
                  <div className="flex items-center justify-between">
                    <p className="font-mono text-[13px] font-bold text-ink-dark">
                      state.json
                    </p>
                    {selectedSnapshot.state && (
                      <button
                        type="button"
                        onClick={handleDownloadState}
                        className="decon-btn-black inline-flex items-center gap-1.5 px-3 py-1.5 text-[13px] font-bold decon-transition"
                      >
                        <Download className="h-3.5 w-3.5" />
                        下载 JSON
                      </button>
                    )}
                  </div>
                  <pre className="max-h-56 overflow-auto rounded-lg border-2 border-bg-black bg-bg-black p-3 font-mono text-[13px] leading-relaxed text-ink-light">
                    {selectedSnapshot.state
                      ? JSON.stringify(selectedSnapshot.state, null, 2)
                      : "无 state.json"}
                  </pre>
                </div>
              </>
            )}
          </div>
        </div>
      </section>
    </div>
  );
}
