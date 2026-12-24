import { useCallback, useEffect, useRef, useState } from "react";
import {
  Camera,
  Check,
  Copy,
  Crosshair,
  Eraser,
  Eye,
  EyeOff,
  Radio,
  Save,
  Upload,
} from "lucide-react";

import {
  ApiError,
  apiClient,
  type DebugAnnotation,
  type EngineStatusPayload,
  type Rect,
  type TemplateSaveResponse,
  type WsFrameData,
} from "../api/client";

const CANONICAL_W = 1920;
const CANONICAL_H = 1080;

interface VisionStudioPanelProps {
  status: EngineStatusPayload | null;
  latestFrame: WsFrameData | null;
}

type FrameSource = "none" | "capture" | "upload" | "stream";

function clamp(val: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, val));
}

function annotationColor(ann: DebugAnnotation): string {
  if (ann.kind === "click") return "#f59e0b";
  if (ann.kind === "roi") return "#06b6d4";
  return ann.matched ? "#10b981" : "#ef4444";
}

function drawRoundedLabel(
  ctx: CanvasRenderingContext2D,
  text: string,
  x: number,
  y: number,
  color: string,
) {
  ctx.font = 'bold 18px "Cascadia Code", Consolas, monospace';
  const paddingX = 8;
  const height = 26;
  const width = ctx.measureText(text).width + paddingX * 2;
  const lx = clamp(x, 0, CANONICAL_W - width);
  const ly = y - height >= 0 ? y - height : y + 2;

  ctx.fillStyle = "rgba(12, 15, 20, 0.88)";
  ctx.fillRect(lx, ly, width, height);
  ctx.strokeStyle = color;
  ctx.lineWidth = 1.5;
  ctx.strokeRect(lx, ly, width, height);
  ctx.fillStyle = color;
  ctx.textBaseline = "middle";
  ctx.fillText(text, lx + paddingX, ly + height / 2);
}

export function VisionStudioPanel({
  status,
  latestFrame,
}: VisionStudioPanelProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const loadedImageRef = useRef<HTMLImageElement | null>(null);
  const dragStartRef = useRef<{ x: number; y: number } | null>(null);

  const [frameSource, setFrameSource] = useState<FrameSource>("none");
  const [imageB64, setImageB64] = useState<string | null>(null);
  const [pageId, setPageId] = useState<string>("—");
  const [confidence, setConfidence] = useState<number | null>(null);
  const [annotations, setAnnotations] = useState<DebugAnnotation[]>([]);
  const [showAnnotations, setShowAnnotations] = useState(true);
  const [selection, setSelection] = useState<Rect | null>(null);
  const [cursorPt, setCursorPt] = useState<{ x: number; y: number } | null>(null);

  const [templateName, setTemplateName] = useState("buttons/start_battle");
  const [threshold, setThreshold] = useState(0.82);
  const [capturing, setCapturing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [savedResult, setSavedResult] = useState<TemplateSaveResponse | null>(
    null,
  );
  const [copied, setCopied] = useState(false);
  const [message, setMessage] = useState<{
    kind: "ok" | "error";
    text: string;
  } | null>(null);

  const isReadonly = status?.security.lan_readonly ?? false;

  const redraw = useCallback(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    ctx.clearRect(0, 0, CANONICAL_W, CANONICAL_H);
    ctx.fillStyle = "#0c0f14";
    ctx.fillRect(0, 0, CANONICAL_W, CANONICAL_H);

    // Subtle 1920x1080 tactical calibration grid when empty
    if (!loadedImageRef.current) {
      ctx.strokeStyle = "rgba(44, 55, 73, 0.45)";
      ctx.lineWidth = 1;
      for (let x = 0; x <= CANONICAL_W; x += 120) {
        ctx.beginPath();
        ctx.moveTo(x, 0);
        ctx.lineTo(x, CANONICAL_H);
        ctx.stroke();
      }
      for (let y = 0; y <= CANONICAL_H; y += 120) {
        ctx.beginPath();
        ctx.moveTo(0, y);
        ctx.lineTo(CANONICAL_W, y);
        ctx.stroke();
      }
      ctx.fillStyle = "#64748b";
      ctx.font = '28px "Cascadia Code", Consolas, monospace';
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(
        "点击「Capture Live Frame」抓帧或「Upload Offline PNG」加载本地截图 (1920×1080)",
        CANONICAL_W / 2,
        CANONICAL_H / 2,
      );
      ctx.textAlign = "left";
      return;
    }

    ctx.drawImage(loadedImageRef.current, 0, 0, CANONICAL_W, CANONICAL_H);

    // Debug annotations overlay
    if (showAnnotations && annotations.length > 0) {
      for (const ann of annotations) {
        const color = annotationColor(ann);
        if (ann.roi) {
          ctx.save();
          ctx.strokeStyle = "#06b6d4";
          ctx.lineWidth = 2;
          ctx.setLineDash([8, 6]);
          ctx.strokeRect(ann.roi.x, ann.roi.y, ann.roi.w, ann.roi.h);
          ctx.restore();
        }
        if (ann.box) {
          ctx.strokeStyle = color;
          ctx.lineWidth = 3;
          ctx.strokeRect(ann.box.x, ann.box.y, ann.box.w, ann.box.h);
          const scoreTag =
            ann.score !== null ? ` ${(ann.score * 100).toFixed(1)}%` : "";
          drawRoundedLabel(
            ctx,
            `${ann.label}${scoreTag}`,
            ann.box.x,
            ann.box.y,
            color,
          );
        }
      }
    }

    // Active ROI drag selection
    if (selection) {
      ctx.save();
      ctx.fillStyle = "rgba(245, 158, 11, 0.14)";
      ctx.fillRect(selection.x, selection.y, selection.w, selection.h);
      ctx.strokeStyle = "#fbbf24";
      ctx.lineWidth = 3;
      ctx.strokeRect(selection.x, selection.y, selection.w, selection.h);

      // Corner ticks
      const tick = 14;
      ctx.strokeStyle = "#f59e0b";
      ctx.lineWidth = 5;
      const x1 = selection.x;
      const y1 = selection.y;
      const x2 = selection.x + selection.w;
      const y2 = selection.y + selection.h;
      ctx.beginPath();
      ctx.moveTo(x1, y1 + tick);
      ctx.lineTo(x1, y1);
      ctx.lineTo(x1 + tick, y1);
      ctx.moveTo(x2 - tick, y1);
      ctx.lineTo(x2, y1);
      ctx.lineTo(x2, y1 + tick);
      ctx.moveTo(x1, y2 - tick);
      ctx.lineTo(x1, y2);
      ctx.lineTo(x1 + tick, y2);
      ctx.moveTo(x2 - tick, y2);
      ctx.lineTo(x2, y2);
      ctx.lineTo(x2, y2 - tick);
      ctx.stroke();

      drawRoundedLabel(
        ctx,
        `ROI [${selection.x}, ${selection.y}, ${selection.w}, ${selection.h}]`,
        selection.x,
        selection.y,
        "#fbbf24",
      );
      ctx.restore();
    }
  }, [annotations, selection, showAnnotations]);

  useEffect(() => {
    redraw();
  }, [redraw]);

  const loadDataUrl = useCallback(
    (dataUrl: string, rawB64: string, source: FrameSource) => {
      const img = new Image();
      img.onload = () => {
        loadedImageRef.current = img;
        setImageB64(rawB64);
        setFrameSource(source);
        redraw();
      };
      img.onerror = () => {
        setMessage({ kind: "error", text: "无法解码图像数据" });
      };
      img.src = dataUrl;
    },
    [redraw],
  );

  const handleCapture = async () => {
    setCapturing(true);
    setMessage(null);
    setSavedResult(null);
    try {
      const res = await apiClient.captureVision();
      setPageId(res.page_id);
      setConfidence(res.confidence);
      setAnnotations(res.annotations);
      loadDataUrl(
        `data:image/png;base64,${res.raw_image_b64}`,
        res.raw_image_b64,
        "capture",
      );
      setMessage({
        kind: "ok",
        text: `已抓取 1920×1080 帧 · 识别页: ${res.page_id} (${res.annotations.length} 条标注)`,
      });
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? `[${err.status}] ${err.detail}`
          : err instanceof Error
            ? err.message
            : "抓帧失败";
      setMessage({ kind: "error", text: msg });
    } finally {
      setCapturing(false);
    }
  };

  const handleUseStreamFrame = () => {
    if (!latestFrame) return;
    setPageId(latestFrame.page_id);
    setConfidence(null);
    setAnnotations([]);
    loadDataUrl(
      `data:image/jpeg;base64,${latestFrame.image_b64}`,
      latestFrame.image_b64,
      "stream",
    );
    setMessage({
      kind: "ok",
      text: `已加载最新实时流帧 (${latestFrame.page_id})；精准切图建议使用「Capture Live Frame」获取无标注原图`,
    });
  };

  const handleFileUpload = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      const result = String(reader.result ?? "");
      const commaIdx = result.indexOf(",");
      const b64 = commaIdx >= 0 ? result.slice(commaIdx + 1) : result;
      setPageId("OFFLINE");
      setConfidence(null);
      setAnnotations([]);
      setSavedResult(null);
      loadDataUrl(result, b64, "upload");
      setMessage({ kind: "ok", text: `已加载离线截图：${file.name}` });
    };
    reader.readAsDataURL(file);
    e.target.value = "";
  };

  const clientToCanonical = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const canvas = canvasRef.current;
    if (!canvas) return { x: 0, y: 0 };
    const rect = canvas.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return { x: 0, y: 0 };
    const x = Math.round(((e.clientX - rect.left) / rect.width) * CANONICAL_W);
    const y = Math.round(((e.clientY - rect.top) / rect.height) * CANONICAL_H);
    return {
      x: clamp(x, 0, CANONICAL_W - 1),
      y: clamp(y, 0, CANONICAL_H - 1),
    };
  };

  const handlePointerDown = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (!loadedImageRef.current) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    const pt = clientToCanonical(e);
    const x = clamp(pt.x, 0, CANONICAL_W - 1);
    const y = clamp(pt.y, 0, CANONICAL_H - 1);
    dragStartRef.current = { x, y };
    setSelection({
      x,
      y,
      w: clamp(1, 1, CANONICAL_W - x),
      h: clamp(1, 1, CANONICAL_H - y),
    });
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const pt = clientToCanonical(e);
    setCursorPt(pt);
    const start = dragStartRef.current;
    if (!start) return;
    const x1 = clamp(Math.min(start.x, pt.x), 0, CANONICAL_W - 1);
    const y1 = clamp(Math.min(start.y, pt.y), 0, CANONICAL_H - 1);
    const x2 = clamp(Math.max(start.x, pt.x), x1 + 1, CANONICAL_W);
    const y2 = clamp(Math.max(start.y, pt.y), y1 + 1, CANONICAL_H);
    setSelection({
      x: x1,
      y: y1,
      w: clamp(x2 - x1, 1, CANONICAL_W - x1),
      h: clamp(y2 - y1, 1, CANONICAL_H - y1),
    });
  };

  const handlePointerUp = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (dragStartRef.current) {
      e.currentTarget.releasePointerCapture(e.pointerId);
      dragStartRef.current = null;
    }
  };

  const updateRoiField = (field: keyof Rect, value: string) => {
    const parsed = Number.parseInt(value, 10);
    if (Number.isNaN(parsed)) return;
    setSelection((prev) => {
      const base = prev ?? { x: 0, y: 0, w: 100, h: 50 };
      const next = { ...base, [field]: parsed };
      next.x = clamp(next.x, 0, CANONICAL_W - 1);
      next.y = clamp(next.y, 0, CANONICAL_H - 1);
      next.w = clamp(next.w, 1, CANONICAL_W - next.x);
      next.h = clamp(next.h, 1, CANONICAL_H - next.y);
      return next;
    });
  };

  const handleSaveTemplate = async () => {
    if (isReadonly || !selection || !imageB64) return;
    const trimmed = templateName.trim();
    if (!trimmed) {
      setMessage({ kind: "error", text: "请输入模板路径名称" });
      return;
    }
    setSaving(true);
    setMessage(null);
    setCopied(false);
    try {
      const res = await apiClient.saveVisionTemplate({
        name: trimmed,
        roi: selection,
        image_b64: imageB64,
        threshold,
      });
      setSavedResult(res);
      setMessage({
        kind: "ok",
        text: `模板已保存至 assets/${status?.server ?? "cn"}/templates/${res.saved_path}`,
      });
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? `[${err.status}] ${err.detail}`
          : err instanceof Error
            ? err.message
            : "模板保存失败";
      setMessage({ kind: "error", text: msg });
    } finally {
      setSaving(false);
    }
  };

  const handleCopyYaml = async () => {
    if (!savedResult) return;
    try {
      await navigator.clipboard.writeText(savedResult.yaml_snippet);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      setMessage({ kind: "error", text: "剪贴板写入失败，请手动复制 YAML" });
    }
  };

  return (
    <div className="space-y-4">
      {/* Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border-subtle bg-bg-panel px-4 py-3">
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={capturing}
            onClick={() => void handleCapture()}
            className="inline-flex items-center gap-1.5 rounded bg-amber-500 px-3.5 py-1.5 text-xs font-semibold text-slate-950 transition hover:bg-amber-400 disabled:opacity-50"
          >
            <Camera className="h-3.5 w-3.5" />
            {capturing ? "抓帧中..." : "Capture Live Frame"}
          </button>

          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            className="inline-flex items-center gap-1.5 rounded border border-border-strong bg-bg-elevated px-3 py-1.5 text-xs font-medium text-slate-200 transition hover:border-amber-500/50 hover:text-amber-300"
          >
            <Upload className="h-3.5 w-3.5" />
            Upload Offline PNG
          </button>
          <input
            ref={fileInputRef}
            type="file"
            accept="image/png,image/jpeg,image/webp"
            onChange={handleFileUpload}
            className="hidden"
          />

          {latestFrame && (
            <button
              type="button"
              onClick={handleUseStreamFrame}
              className="inline-flex items-center gap-1.5 rounded border border-cyan-500/40 bg-cyan-500/10 px-3 py-1.5 text-xs text-cyan-300 transition hover:bg-cyan-500/20"
            >
              <Radio className="h-3.5 w-3.5" />
              加载实时流帧
            </button>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setShowAnnotations((v) => !v)}
            className={`inline-flex items-center gap-1.5 rounded border px-3 py-1.5 text-xs transition ${
              showAnnotations
                ? "border-emerald-500/50 bg-emerald-500/15 text-emerald-300"
                : "border-border-strong bg-bg-elevated text-slate-400"
            }`}
          >
            {showAnnotations ? (
              <Eye className="h-3.5 w-3.5" />
            ) : (
              <EyeOff className="h-3.5 w-3.5" />
            )}
            Show Annotations
          </button>

          <button
            type="button"
            disabled={!selection}
            onClick={() => setSelection(null)}
            className="inline-flex items-center gap-1.5 rounded border border-border-strong bg-bg-elevated px-3 py-1.5 text-xs text-slate-300 transition hover:text-slate-100 disabled:opacity-40"
          >
            <Eraser className="h-3.5 w-3.5" />
            Clear Selection
          </button>
        </div>
      </div>

      {message && (
        <div
          className={`rounded-lg border px-4 py-2 text-xs ${
            message.kind === "ok"
              ? "border-emerald-500/50 bg-emerald-500/10 text-emerald-300"
              : "border-red-500/50 bg-red-950/40 text-red-300"
          }`}
        >
          {message.text}
        </div>
      )}

      {/* Main Canvas + Side Inspector */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <div className="space-y-2 xl:col-span-9">
          <div className="relative overflow-hidden rounded-lg border border-border-strong bg-bg-base shadow-lg">
            <canvas
              ref={canvasRef}
              width={CANONICAL_W}
              height={CANONICAL_H}
              onPointerDown={handlePointerDown}
              onPointerMove={handlePointerMove}
              onPointerUp={handlePointerUp}
              onPointerCancel={handlePointerUp}
              className={`block aspect-video w-full select-none touch-none ${
                frameSource !== "none" ? "cursor-crosshair" : "cursor-default"
              }`}
            />
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[11px] text-slate-400 tabular-nums">
            <div className="flex items-center gap-4">
              <span>
                SOURCE:{" "}
                <strong className="text-slate-200 uppercase">
                  {frameSource}
                </strong>
              </span>
              <span>
                PAGE: <strong className="text-cyan-300">{pageId}</strong>
                {confidence !== null
                  ? ` (${(confidence * 100).toFixed(1)}%)`
                  : ""}
              </span>
              <span>ANNOTATIONS: {annotations.length}</span>
            </div>
            <div className="flex items-center gap-1.5">
              <Crosshair className="h-3.5 w-3.5 text-amber-400" />
              <span>
                CURSOR:{" "}
                {cursorPt ? `[${cursorPt.x}, ${cursorPt.y}]` : "[—, —]"} / 1920×1080
              </span>
            </div>
          </div>
        </div>

        {/* Side Panel */}
        <aside className="space-y-4 rounded-lg border border-border-subtle bg-bg-panel p-4 xl:col-span-3">
          <div>
            <h3 className="text-xs font-semibold tracking-wide text-slate-200 uppercase">
              Canonical 1920×1080 ROI
            </h3>
            <p className="mt-0.5 text-[11px] text-slate-400">
              在左侧画布按住拖拽框选目标区域
            </p>
            <div className="mt-3 rounded border border-border-subtle bg-bg-base px-3 py-2 font-mono text-xs text-amber-300 tabular-nums">
              {selection
                ? `[${selection.x}, ${selection.y}, ${selection.w}, ${selection.h}]`
                : "[未选择区域]"}
            </div>
            <div className="mt-2.5 grid grid-cols-2 gap-2">
              {(["x", "y", "w", "h"] as const).map((field) => (
                <label key={field} className="flex items-center gap-1.5 text-xs">
                  <span className="w-4 font-mono uppercase text-slate-400">
                    {field}
                  </span>
                  <input
                    type="number"
                    min={field === "w" || field === "h" ? 1 : 0}
                    max={
                      field === "x"
                        ? CANONICAL_W - 1
                        : field === "y"
                          ? CANONICAL_H - 1
                          : field === "w"
                            ? selection
                              ? CANONICAL_W - selection.x
                              : CANONICAL_W
                            : selection
                              ? CANONICAL_H - selection.y
                              : CANONICAL_H
                    }
                    value={selection ? selection[field] : ""}
                    placeholder="—"
                    disabled={!selection}
                    onChange={(e) => updateRoiField(field, e.target.value)}
                    className="w-full rounded border border-border-strong bg-bg-base px-2 py-1 font-mono text-xs text-slate-100 tabular-nums focus:border-amber-500 focus:outline-none disabled:opacity-40"
                  />
                </label>
              ))}
            </div>
          </div>

          <div className="space-y-3 border-t border-border-subtle pt-4">
            <label className="block space-y-1">
              <span className="text-xs font-medium text-slate-300">
                模板名称 (相对 templates/)
              </span>
              <input
                type="text"
                value={templateName}
                onChange={(e) => setTemplateName(e.target.value)}
                placeholder="buttons/start_battle"
                className="w-full rounded border border-border-strong bg-bg-base px-2.5 py-1.5 font-mono text-xs text-slate-100 focus:border-amber-500 focus:outline-none"
              />
              <span className="block text-[10px] text-slate-500">
                仅允许 [A-Za-z0-9_-] 与斜杠 /
              </span>
            </label>

            <label className="block space-y-1.5">
              <div className="flex items-center justify-between text-xs">
                <span className="text-slate-300">匹配阈值 (threshold)</span>
                <span className="font-mono font-semibold text-amber-300 tabular-nums">
                  {threshold.toFixed(2)}
                </span>
              </div>
              <input
                type="range"
                min={0.5}
                max={0.99}
                step={0.01}
                value={threshold}
                onChange={(e) => setThreshold(Number.parseFloat(e.target.value))}
                className="w-full accent-amber-500"
              />
            </label>

            <button
              type="button"
              disabled={isReadonly || !selection || !imageB64 || saving}
              onClick={() => void handleSaveTemplate()}
              className="inline-flex w-full items-center justify-center gap-2 rounded bg-amber-500 px-3 py-2 text-xs font-semibold text-slate-950 transition hover:bg-amber-400 disabled:cursor-not-allowed disabled:opacity-40"
            >
              <Save className="h-3.5 w-3.5" />
              {saving ? "保存中..." : "Save Template PNG"}
            </button>
          </div>

          {savedResult && (
            <div className="space-y-2 border-t border-border-subtle pt-4">
              <div className="flex items-center justify-between gap-2">
                <span className="truncate font-mono text-[11px] text-emerald-400">
                  {savedResult.saved_path}
                </span>
                <button
                  type="button"
                  onClick={() => void handleCopyYaml()}
                  className="inline-flex shrink-0 items-center gap-1 rounded border border-border-strong bg-bg-elevated px-2 py-1 text-[11px] text-slate-200 transition hover:border-amber-500/50 hover:text-amber-300"
                >
                  {copied ? (
                    <>
                      <Check className="h-3 w-3 text-emerald-400" />
                      Copied
                    </>
                  ) : (
                    <>
                      <Copy className="h-3 w-3" />
                      Copy YAML Snippet
                    </>
                  )}
                </button>
              </div>
              <pre className="max-h-48 overflow-auto rounded border border-border-subtle bg-bg-base p-2.5 font-mono text-[11px] leading-relaxed text-slate-300">
                {savedResult.yaml_snippet}
              </pre>
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}
