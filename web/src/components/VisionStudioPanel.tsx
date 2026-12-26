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
import { ReticleCorners } from "./TacticalIcons";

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
  if (ann.kind === "click") return "#f26419";
  if (ann.kind === "roi") return "#f4f3ee";
  return ann.matched ? "#22c55e" : "#ef4444";
}

function drawTacticalTag(
  ctx: CanvasRenderingContext2D,
  text: string,
  x: number,
  y: number,
  color: string,
) {
  ctx.font = 'bold 18px "Cascadia Code", Consolas, monospace';
  const paddingX = 10;
  const height = 28;
  const width = ctx.measureText(text).width + paddingX * 2;
  const lx = clamp(x, 0, CANONICAL_W - width);
  const ly = y - height >= 0 ? y - height : y + 2;

  ctx.fillStyle = "rgba(13, 14, 17, 0.94)";
  ctx.fillRect(lx, ly, width, height);
  ctx.strokeStyle = color;
  ctx.lineWidth = 2;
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
  const loadTokenRef = useRef(0);

  const [frameSource, setFrameSource] = useState<FrameSource>("none");
  const [imageB64, setImageB64] = useState<string | null>(null);
  const [pageId, setPageId] = useState<string>("未检测");
  const [confidence, setConfidence] = useState<number | null>(null);
  const [annotations, setAnnotations] = useState<DebugAnnotation[]>([]);
  const [showAnnotations, setShowAnnotations] = useState(true);
  const [selection, setSelection] = useState<Rect | null>(null);
  const [cursorPt, setCursorPt] = useState<{ x: number; y: number } | null>(
    null,
  );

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
  const isBusyTask =
    status?.task.status === "RUNNING" || status?.task.status === "STOPPING";

  const redraw = useCallback(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    ctx.clearRect(0, 0, CANONICAL_W, CANONICAL_H);
    ctx.fillStyle = "#0d0e11";
    ctx.fillRect(0, 0, CANONICAL_W, CANONICAL_H);

    // Stark Orange + White + Black deconstructivist calibration grid when empty
    if (!loadedImageRef.current) {
      const cx = CANONICAL_W / 2;
      const cy = CANONICAL_H / 2;

      ctx.strokeStyle = "rgba(244, 243, 238, 0.08)";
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

      // Diagonal drafting line + orange crosshair
      ctx.strokeStyle = "rgba(242, 100, 25, 0.35)";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(cx - 320, cy + 200);
      ctx.lineTo(cx + 320, cy - 200);
      ctx.stroke();

      ctx.strokeStyle = "#f26419";
      ctx.lineWidth = 3;
      ctx.beginPath();
      ctx.moveTo(cx - 56, cy);
      ctx.lineTo(cx - 16, cy);
      ctx.moveTo(cx + 16, cy);
      ctx.lineTo(cx + 56, cy);
      ctx.moveTo(cx, cy - 56);
      ctx.lineTo(cx, cy - 16);
      ctx.moveTo(cx, cy + 16);
      ctx.lineTo(cx, cy + 56);
      ctx.stroke();

      ctx.fillStyle = "#f4f3ee";
      ctx.font = 'bold 26px "Segoe UI", "Microsoft YaHei", sans-serif';
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(
        "点击「抓取游戏画面」或「导入本地截图」，框选按钮保存为模板",
        cx,
        cy + 124,
      );
      ctx.textAlign = "left";
      return;
    }

    ctx.drawImage(loadedImageRef.current, 0, 0, CANONICAL_W, CANONICAL_H);

    if (showAnnotations && annotations.length > 0) {
      for (const ann of annotations) {
        const color = annotationColor(ann);
        if (ann.roi) {
          ctx.save();
          ctx.strokeStyle = "#f4f3ee";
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
          drawTacticalTag(
            ctx,
            `${ann.label}${scoreTag}`,
            ann.box.x,
            ann.box.y,
            color,
          );
        }
      }
    }

    if (selection) {
      ctx.save();
      ctx.fillStyle = "rgba(242, 100, 25, 0.2)";
      ctx.fillRect(selection.x, selection.y, selection.w, selection.h);
      ctx.strokeStyle = "#f26419";
      ctx.lineWidth = 3;
      ctx.strokeRect(selection.x, selection.y, selection.w, selection.h);

      const tick = 16;
      ctx.strokeStyle = "#f4f3ee";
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

      drawTacticalTag(
        ctx,
        `ROI [${selection.x}, ${selection.y}, ${selection.w}, ${selection.h}]`,
        selection.x,
        selection.y,
        "#f26419",
      );
      ctx.restore();
    }
  }, [annotations, selection, showAnnotations]);

  useEffect(() => {
    redraw();
  }, [redraw]);

  const loadDataUrl = useCallback(
    (
      dataUrl: string,
      rawB64: string,
      source: FrameSource,
      onLoaded?: () => void,
    ) => {
      const token = ++loadTokenRef.current;
      const img = new Image();
      img.onload = () => {
        if (token !== loadTokenRef.current) return;
        loadedImageRef.current = img;
        setImageB64(rawB64);
        setFrameSource(source);
        onLoaded?.();
        redraw();
      };
      img.onerror = () => {
        if (token !== loadTokenRef.current) return;
        setMessage({ kind: "error", text: "无法解码图像数据" });
      };
      img.src = dataUrl;
    },
    [redraw],
  );

  const handleCapture = async () => {
    if (isBusyTask) {
      setMessage({
        kind: "error",
        text: "任务运行中已暂停抓帧，请先停止任务或点击「载入实时画面」",
      });
      return;
    }
    setCapturing(true);
    setMessage(null);
    setSavedResult(null);
    try {
      const res = await apiClient.captureVision();
      loadDataUrl(
        `data:image/png;base64,${res.raw_image_b64}`,
        res.raw_image_b64,
        "capture",
        () => {
          setPageId(res.page_id);
          setConfidence(res.confidence);
          setAnnotations(res.annotations);
          setMessage({
            kind: "ok",
            text: `已抓取 1920×1080 标准化画面，当前页 ${res.page_id}（${res.annotations.length} 处标注）`,
          });
        },
      );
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
    setSavedResult(null);
    loadDataUrl(
      `data:image/jpeg;base64,${latestFrame.image_b64}`,
      latestFrame.image_b64,
      "stream",
      () => {
        setPageId(latestFrame.page_id);
        setConfidence(null);
        setAnnotations([]);
        setMessage({
          kind: "ok",
          text: `已载入实时画面 (${latestFrame.page_id})`,
        });
      },
    );
  };

  const handleFileUpload = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      const result = String(reader.result ?? "");
      const commaIdx = result.indexOf(",");
      const b64 = commaIdx >= 0 ? result.slice(commaIdx + 1) : result;
      setSavedResult(null);
      loadDataUrl(result, b64, "upload", () => {
        setPageId("本地截图");
        setConfidence(null);
        setAnnotations([]);
        setMessage({ kind: "ok", text: `已导入本地截图：${file.name}` });
      });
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
    if (e.button !== 0 || !loadedImageRef.current) return;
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
      if (e.currentTarget.hasPointerCapture(e.pointerId)) {
        e.currentTarget.releasePointerCapture(e.pointerId);
      }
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
      setMessage({ kind: "error", text: "请输入模板保存路径" });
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
        text: `已保存模板：assets/${status?.server ?? "cn"}/templates/${res.saved_path}`,
      });
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? `[${err.status}] ${err.detail}`
          : err instanceof Error
            ? err.message
            : "保存失败";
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
      setMessage({ kind: "error", text: "请手动复制下方 YAML 片段" });
    }
  };

  return (
    <div className="space-y-5">
      <header className="border-b-2 border-bg-black pb-4">
        <h1 className="decon-heading-wrap text-2xl font-black tracking-tight text-ink-dark sm:text-3xl">
          画面校准
        </h1>
        <p className="mt-1 text-sm text-ink-body">
          抓取游戏画面或导入截图，拖框保存游戏按钮模板（无论 1440p / 1600p / 2000p 均自动归一化到 1920×1080 基准）。
        </p>
      </header>

      {/* Toolbar */}
      <div className="decon-card-flat flex flex-wrap items-center justify-between gap-3 px-4 py-3">
        <div className="flex flex-wrap items-center gap-2.5">
          <button
            type="button"
            disabled={capturing || isBusyTask}
            title={
              isBusyTask
                ? "任务执行中已暂停抓帧，请等待任务结束或载入实时画面"
                : undefined
            }
            onClick={() => void handleCapture()}
            className="decon-btn-orange inline-flex min-h-[38px] items-center gap-2 px-4 py-1.5 text-[13px] font-black decon-transition disabled:cursor-not-allowed"
          >
            <Camera className="h-4 w-4" />
            {capturing ? "抓帧中..." : isBusyTask ? "任务运行中" : "抓取游戏画面"}
          </button>

          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            className="decon-btn-white inline-flex min-h-[38px] items-center gap-1.5 px-3.5 py-1.5 text-[13px] font-bold decon-transition"
          >
            <Upload className="h-4 w-4" />
            导入本地截图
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
              className="decon-btn-black inline-flex min-h-[38px] items-center gap-1.5 px-3.5 py-1.5 text-[13px] font-bold decon-transition"
            >
              <Radio className="h-4 w-4 text-tactical-orange" />
              载入实时画面
            </button>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            aria-pressed={showAnnotations}
            onClick={() => setShowAnnotations((v) => !v)}
            className={`inline-flex min-h-[38px] items-center gap-1.5 rounded-lg border-2 border-bg-black px-3.5 py-1.5 text-[13px] font-bold decon-transition ${
              showAnnotations
                ? "bg-bg-black text-ink-light"
                : "bg-bg-white text-ink-dark"
            }`}
          >
            {showAnnotations ? (
              <Eye className="h-4 w-4 text-tactical-orange" />
            ) : (
              <EyeOff className="h-4 w-4" />
            )}
            显示识别框
          </button>

          <button
            type="button"
            disabled={!selection}
            onClick={() => setSelection(null)}
            className="decon-btn-white inline-flex min-h-[38px] items-center gap-1.5 px-3.5 py-1.5 text-[13px] font-bold decon-transition disabled:opacity-35"
          >
            <Eraser className="h-4 w-4" />
            清除选区
          </button>
        </div>
      </div>

      {isBusyTask && (
        <div className="rounded-lg border-2 border-bg-black bg-tactical-orange/22 px-4 py-2.5 text-[13px] font-semibold text-ink-dark backdrop-blur-sm">
          任务运行中已暂停主动抓帧；如需查看画面请等待任务停止，或直接载入实时画面。
        </div>
      )}

      {message && (
        <div
          className={`rounded-lg border-2 px-4 py-2.5 text-[13px] font-semibold backdrop-blur-sm ${
            message.kind === "ok"
              ? "border-bg-black bg-bg-white/92 text-ink-dark shadow-[4px_4px_0_#16a34a]"
              : "border-status-danger bg-red-50/95 text-status-danger shadow-[4px_4px_0_#dc2626]"
          }`}
        >
          {message.text}
        </div>
      )}

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
        <div className="space-y-3 xl:col-span-9">
          <div className="decon-monolith relative overflow-hidden">
            <ReticleCorners />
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

          <div className="decon-card-flat flex flex-wrap items-center justify-between gap-3 px-4 py-2.5 font-mono text-[13px] tabular-nums text-ink-body">
            <div className="flex flex-wrap items-center gap-4">
              <span>
                来源：
                <strong className="uppercase text-ink-dark">
                  {frameSource}
                </strong>
              </span>
              <span>
                页面：<strong className="text-tactical-orange-dim">{pageId}</strong>
                {confidence !== null
                  ? ` (${(confidence * 100).toFixed(1)}%)`
                  : ""}
              </span>
              <span>标注：{annotations.length}</span>
            </div>
            <div className="flex items-center gap-1.5 font-bold text-ink-dark">
              <Crosshair className="h-4 w-4 text-tactical-orange" />
              <span>
                {cursorPt ? `[${cursorPt.x}, ${cursorPt.y}]` : "[-, -]"} /
                1920×1080
              </span>
            </div>
          </div>
        </div>

        <aside className="decon-card flex flex-col divide-y-2 divide-bg-black xl:col-span-3">
          <div className="space-y-3 p-4">
            <div>
              <h2 className="text-sm font-bold text-ink-dark">
                按钮选区 (1920×1080)
              </h2>
              <p className="mt-0.5 text-[13px] text-ink-muted">
                在画布上按住左键拖拽框选
              </p>
            </div>

            <div className="rounded-lg border-2 border-bg-black bg-bg-black px-3 py-2 font-mono text-[13px] font-bold tabular-nums text-tactical-orange">
              {selection
                ? `[${selection.x}, ${selection.y}, ${selection.w}, ${selection.h}]`
                : "尚未框选"}
            </div>

            <div className="grid grid-cols-2 gap-2.5">
              {(["x", "y", "w", "h"] as const).map((field) => (
                <label
                  key={field}
                  className="flex items-center gap-2 text-[13px]"
                >
                  <span className="w-4 font-mono font-bold uppercase text-ink-muted">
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
                    placeholder="-"
                    disabled={!selection}
                    onChange={(e) => updateRoiField(field, e.target.value)}
                    className="w-full rounded-md border-2 border-bg-black bg-bg-paper px-2 py-1 font-mono text-[13px] font-bold tabular-nums text-ink-dark focus:border-micro-blue focus:outline-none disabled:opacity-40"
                  />
                </label>
              ))}
            </div>
          </div>

          <div className="space-y-3.5 p-4">
            <label className="block space-y-1.5">
              <span className="text-[13px] font-bold text-ink-dark">
                保存路径
              </span>
              <input
                type="text"
                value={templateName}
                onChange={(e) => setTemplateName(e.target.value)}
                placeholder="buttons/start_battle"
                className="w-full rounded-lg border-2 border-bg-black bg-bg-paper px-3 py-1.5 font-mono text-[13px] text-ink-dark focus:border-micro-blue focus:outline-none"
              />
            </label>

            <label className="block space-y-1.5">
              <div className="flex items-center justify-between text-[13px]">
                <span className="font-bold text-ink-dark">匹配阈值</span>
                <span className="font-mono font-bold tabular-nums text-tactical-orange-dim">
                  {threshold.toFixed(2)}
                </span>
              </div>
              <input
                type="range"
                min={0.5}
                max={0.99}
                step={0.01}
                value={threshold}
                onChange={(e) =>
                  setThreshold(Number.parseFloat(e.target.value))
                }
                className="w-full accent-tactical-orange"
              />
            </label>

            <button
              type="button"
              disabled={isReadonly || !selection || !imageB64 || saving}
              onClick={() => void handleSaveTemplate()}
              className="decon-btn-orange inline-flex min-h-[42px] w-full items-center justify-center gap-2 px-4 py-2.5 text-sm font-black decon-transition disabled:cursor-not-allowed"
            >
              <Save className="h-4 w-4" />
              {saving ? "保存中..." : "保存按钮模板"}
            </button>
          </div>

          {savedResult && (
            <div className="space-y-2.5 p-4">
              <div className="flex items-center justify-between gap-2">
                <span className="truncate font-mono text-[13px] font-bold text-status-ok">
                  {savedResult.saved_path}
                </span>
                <button
                  type="button"
                  onClick={() => void handleCopyYaml()}
                  className="decon-btn-white inline-flex shrink-0 items-center gap-1 px-2.5 py-1 text-[13px] font-bold decon-transition"
                >
                  {copied ? (
                    <>
                      <Check className="h-3.5 w-3.5 text-status-ok" />
                      已复制
                    </>
                  ) : (
                    <>
                      <Copy className="h-3.5 w-3.5" />
                      复制 YAML
                    </>
                  )}
                </button>
              </div>
              <pre className="max-h-48 overflow-auto rounded-lg border-2 border-bg-black bg-bg-black p-2.5 font-mono text-[13px] leading-relaxed text-ink-light">
                {savedResult.yaml_snippet}
              </pre>
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}
