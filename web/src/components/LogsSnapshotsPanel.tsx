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

const LEVEL_BADGE: Record<EventLevel, string> = {
  DEBUG: "bg-slate-700/70 text-slate-300",
  INFO: "bg-emerald-500/15 text-emerald-300",
  WARNING: "bg-amber-500/15 text-amber-300",
  ERROR: "bg-red-500/20 text-red-300",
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
      setSnapError(err instanceof Error ? err.message : "加载快照失败");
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

  // Fetch snapshot images with Bearer Authorization header into object URLs so
  // LAN token-protected servers still render previews cleanly.
  useEffect(() => {
    if (!selectedSnapshot) {
      setRawImgUrl(null);
      setAnnotatedImgUrl(null);
      return;
    }

    const controller = new AbortController();
    const createdUrls: string[] = [];

    const loadImages = async () => {
      setRawImgUrl(null);
      setAnnotatedImgUrl(null);
      if (selectedSnapshot.files.includes("raw.png")) {
        try {
          const url = await fetchSnapshotBlobUrl(
            selectedSnapshot.id,
            "raw.png",
            controller.signal,
          );
          if (controller.signal.aborted) {
            URL.revokeObjectURL(url);
          } else {
            createdUrls.push(url);
            setRawImgUrl(url);
          }
        } catch {
          // Ignore aborted or missing image fetch.
        }
      }
      if (selectedSnapshot.files.includes("annotated.png")) {
        try {
          const url = await fetchSnapshotBlobUrl(
            selectedSnapshot.id,
            "annotated.png",
            controller.signal,
          );
          if (controller.signal.aborted) {
            URL.revokeObjectURL(url);
          } else {
            createdUrls.push(url);
            setAnnotatedImgUrl(url);
          }
        } catch {
          // Ignore aborted or missing image fetch.
        }
      }
    };

    void loadImages();

    return () => {
      controller.abort();
      for (const url of createdUrls) {
        URL.revokeObjectURL(url);
      }
    };
  }, [selectedSnapshot, token]);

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
    URL.revokeObjectURL(url);
  };

  return (
    <div className="space-y-5">
      {/* Live Log Stream */}
      <section className="rounded-lg border border-border-subtle bg-bg-panel">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border-subtle px-4 py-3">
          <div className="flex items-center gap-2">
            <ScrollText className="h-4 w-4 text-amber-400" />
            <h2 className="text-sm font-semibold text-slate-100">
              Live Event Log Stream / 实时事件日志
            </h2>
            <span className="rounded bg-bg-elevated px-2 py-0.5 font-mono text-[11px] text-slate-400 tabular-nums">
              {filteredEvents.length} / {events.length}
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="inline-flex rounded border border-border-strong bg-bg-base p-0.5">
              {(["ALL", "INFO", "WARNING", "ERROR"] as const).map((lvl) => (
                <button
                  key={lvl}
                  type="button"
                  onClick={() => setLevelFilter(lvl)}
                  className={`rounded px-2 py-1 font-mono text-[10px] font-semibold transition ${
                    levelFilter === lvl
                      ? "bg-amber-500 text-slate-950"
                      : "text-slate-400 hover:text-slate-200"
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
              placeholder="过滤类别 / 关键词"
              className="w-40 rounded border border-border-strong bg-bg-base px-2.5 py-1 text-xs text-slate-200 placeholder:text-slate-500 focus:border-amber-500 focus:outline-none"
            />

            <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs text-slate-300">
              <input
                type="checkbox"
                checked={autoScroll}
                onChange={(e) => setAutoScroll(e.target.checked)}
                className="h-3.5 w-3.5 accent-amber-500"
              />
              自动滚动
            </label>

            <button
              type="button"
              onClick={() => void onRefreshEvents()}
              className="inline-flex items-center gap-1 rounded border border-border-strong bg-bg-elevated px-2.5 py-1 text-xs text-slate-300 hover:text-amber-300"
            >
              <RefreshCw className="h-3 w-3" />
              刷新
            </button>

            <button
              type="button"
              onClick={onClearEvents}
              className="inline-flex items-center gap-1 rounded border border-border-strong bg-bg-elevated px-2.5 py-1 text-xs text-slate-300 hover:text-red-300"
            >
              <Trash2 className="h-3 w-3" />
              清空视图
            </button>
          </div>
        </div>

        <div
          ref={logContainerRef}
          className="h-72 overflow-y-auto bg-bg-base/80 p-2 font-mono text-[11px] leading-relaxed"
        >
          {filteredEvents.length === 0 ? (
            <div className="py-12 text-center text-slate-500">
              暂无匹配日志记录
            </div>
          ) : (
            filteredEvents.map((ev, idx) => (
              <div
                key={`${ev.timestamp}-${idx}`}
                className="grid grid-cols-[auto_auto_auto_1fr] items-baseline gap-2 border-b border-border-subtle/40 px-2 py-1 hover:bg-bg-elevated/40"
              >
                <span className="text-slate-500 tabular-nums">
                  {new Date(ev.timestamp).toLocaleTimeString()}
                </span>
                <span
                  className={`rounded px-1.5 py-0 text-[10px] font-bold ${LEVEL_BADGE[ev.level]}`}
                >
                  {ev.level}
                </span>
                <span className="text-cyan-400">{ev.category}</span>
                <span className="break-all text-slate-200">
                  {ev.message}
                  {Object.keys(ev.payload).length > 0 && (
                    <span className="ml-2 text-slate-500">
                      {JSON.stringify(ev.payload)}
                    </span>
                  )}
                </span>
              </div>
            ))
          )}
        </div>
      </section>

      {/* Forensic Snapshots Gallery */}
      <section className="rounded-lg border border-border-subtle bg-bg-panel">
        <div className="flex items-center justify-between gap-2 border-b border-border-subtle px-4 py-3">
          <div className="flex items-center gap-2">
            <ImageIcon className="h-4 w-4 text-cyan-400" />
            <h2 className="text-sm font-semibold text-slate-100">
              Forensic Snapshots / 现场取证快照
            </h2>
            <span className="rounded bg-bg-elevated px-2 py-0.5 font-mono text-[11px] text-slate-400 tabular-nums">
              {snapshots.length}
            </span>
          </div>
          <button
            type="button"
            disabled={loadingSnaps}
            onClick={() => void loadSnapshots()}
            className="inline-flex items-center gap-1.5 rounded border border-border-strong bg-bg-elevated px-3 py-1 text-xs text-slate-300 hover:border-amber-500/50 hover:text-amber-300 disabled:opacity-50"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            {loadingSnaps ? "加载中..." : "刷新快照"}
          </button>
        </div>

        {snapError && (
          <div className="m-4 rounded border border-red-500/40 bg-red-950/40 px-3 py-2 text-xs text-red-300">
            {snapError}
          </div>
        )}

        <div className="grid grid-cols-1 divide-y divide-border-subtle lg:grid-cols-12 lg:divide-x lg:divide-y-0">
          {/* Snapshot List */}
          <div className="max-h-96 overflow-y-auto p-2 lg:col-span-3">
            {snapshots.length === 0 ? (
              <div className="px-3 py-10 text-center text-xs text-slate-500">
                暂无取证快照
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
                        className={`w-full rounded-md border px-3 py-2 text-left transition ${
                          active
                            ? "border-amber-500/60 bg-amber-500/15 text-amber-200"
                            : "border-transparent bg-bg-base/40 text-slate-300 hover:border-border-strong hover:bg-bg-elevated"
                        }`}
                      >
                        <div className="truncate font-mono text-xs font-semibold">
                          {snap.id}
                        </div>
                        {reason && (
                          <div className="mt-0.5 truncate text-[10px] text-slate-400">
                            {reason}
                          </div>
                        )}
                        <div className="mt-1 flex flex-wrap gap-1">
                          {snap.files.map((f) => (
                            <span
                              key={f}
                              className="rounded bg-bg-panel px-1.5 py-0.5 font-mono text-[9px] text-slate-400"
                            >
                              {f}
                            </span>
                          ))}
                        </div>
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>

          {/* Snapshot Inspector */}
          <div className="space-y-4 p-4 lg:col-span-9">
            {!selectedSnapshot ? (
              <div className="py-16 text-center text-xs text-slate-500">
                从左侧选择一条快照以查看原图、标注图与 state.json
              </div>
            ) : (
              <>
                <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                  <div className="space-y-1.5">
                    <p className="font-mono text-[11px] font-semibold text-slate-400">
                      raw.png
                    </p>
                    <div className="overflow-hidden rounded border border-border-strong bg-bg-base">
                      {rawImgUrl ? (
                        <img
                          src={rawImgUrl}
                          alt={`${selectedSnapshot.id} raw`}
                          className="aspect-video w-full object-contain"
                        />
                      ) : (
                        <div className="flex aspect-video items-center justify-center text-xs text-slate-600">
                          {selectedSnapshot.files.includes("raw.png")
                            ? "加载中..."
                            : "无 raw.png"}
                        </div>
                      )}
                    </div>
                  </div>
                  <div className="space-y-1.5">
                    <p className="font-mono text-[11px] font-semibold text-slate-400">
                      annotated.png
                    </p>
                    <div className="overflow-hidden rounded border border-border-strong bg-bg-base">
                      {annotatedImgUrl ? (
                        <img
                          src={annotatedImgUrl}
                          alt={`${selectedSnapshot.id} annotated`}
                          className="aspect-video w-full object-contain"
                        />
                      ) : (
                        <div className="flex aspect-video items-center justify-center text-xs text-slate-600">
                          {selectedSnapshot.files.includes("annotated.png")
                            ? "加载中..."
                            : "无 annotated.png"}
                        </div>
                      )}
                    </div>
                  </div>
                </div>

                <div className="space-y-1.5">
                  <div className="flex items-center justify-between">
                    <p className="font-mono text-[11px] font-semibold text-slate-400">
                      state.json
                    </p>
                    {selectedSnapshot.state && (
                      <button
                        type="button"
                        onClick={handleDownloadState}
                        className="inline-flex items-center gap-1 rounded border border-border-strong bg-bg-elevated px-2.5 py-1 text-[11px] text-slate-200 hover:border-amber-500/50 hover:text-amber-300"
                      >
                        <Download className="h-3 w-3" />
                        下载 JSON
                      </button>
                    )}
                  </div>
                  <pre className="max-h-56 overflow-auto rounded border border-border-subtle bg-bg-base p-3 font-mono text-[11px] leading-relaxed text-slate-300">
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
