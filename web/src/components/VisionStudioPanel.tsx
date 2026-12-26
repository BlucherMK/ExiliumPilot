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
import { HoloSurface } from "./HoloSurface";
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
  if (ann.kind === "click") return "#ff7a1f";
  if (ann.kind === "roi") return "#22d3ee";
  return ann.matched ? "#34d399" : "#f87171";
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

  ctx.fillStyle = "rgba(5, 8, 15, 0.9)";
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
    ctx.fillStyle = "#060b16";
    ctx.fillRect(0, 0, CANONICAL_W, CANONICAL_H);

    // Holographic curved optical calibration bench when no frame is loaded
    if (!loadedImageRef.current) {
      const cx = CANONICAL_W / 2;
      const cy = CANONICAL_H / 2;

      const bgGrad = ctx.createRadialGradient(cx, cy, 40, cx, cy, 780);
      bgGrad.addColorStop(0, "rgba(34, 211, 238, 0.10)");
      bgGrad.addColorStop(0.55, "rgba(11, 17, 30, 0.45)");
      bgGrad.addColorStop(1, "rgba(5, 8, 15, 0.95)");
      ctx.fillStyle = bgGrad;
      ctx.fillRect(0, 0, CANONICAL_W, CANONICAL_H);

      // Subtle optical grid
      ctx.strokeStyle = "rgba(56, 189, 248, 0.08)";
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

      // Concentric curved radar arcs
      const rings = [120, 240, 380];
      rings.forEach((r, idx) => {
        ctx.save();
        ctx.strokeStyle =
          idx === 1 ? "rgba(255, 122, 31, 0.25)" : "rgba(34, 211, 238, 0.22)";
        ctx.lineWidth = idx === 0 ? 2 : 1.5;
        if (idx === 2) ctx.setLineDash([12, 16]);
        ctx.beginPath();
        ctx.arc(cx, cy, r, 0, Math.PI * 2);
        ctx.stroke();
        ctx.restore();
      });

      // Flowing harmonic guide curves across calibration plane
      ctx.save();
      const waveGrad = ctx.createLinearGradient(0, 0, CANONICAL_W, 0);
      waveGrad.addColorStop(0, "rgba(34, 211, 238, 0)");
      waveGrad.addColorStop(0.5, "rgba(34, 211, 238, 0.35)");
      waveGrad.addColorStop(1, "rgba(255, 122, 31, 0)");
      ctx.strokeStyle = waveGrad;
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(0, cy + 130);
      ctx.bezierCurveTo(640, cy - 160, 1280, cy + 160, CANONICAL_W, cy - 120);
      ctx.stroke();
      ctx.restore();

      // Optical center reticle
      ctx.strokeStyle = "rgba(34, 211, 238, 0.72)";
      ctx.lineWidth = 2.5;
      ctx.beginPath();
      ctx.moveTo(cx - 56, cy);
      ctx.lineTo(cx - 18, cy);
      ctx.moveTo(cx + 18, cy);
      ctx.lineTo(cx + 56, cy);
      ctx.moveTo(cx, cy - 56);
      ctx.lineTo(cx, cy - 18);
      ctx.moveTo(cx, cy + 18);
      ctx.lineTo(cx, cy + 56);
      ctx.stroke();

      ctx.fillStyle = "#cbd5e1";
      ctx.font = '26px "Segoe UI", "Microsoft YaHei", sans-serif';
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(
        "点击「抓取实机画面」或「导入离线截图」开始 1920×1080 光学标定",
        cx,
        cy + 168,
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
          ctx.strokeStyle = "#22d3ee";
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
      ctx.fillStyle = "rgba(255, 122, 31, 0.16)";
      ctx.fillRect(selection.x, selection.y, selection.w, selection.h);
      ctx.strokeStyle = "#ff7a1f";
      ctx.lineWidth = 3;
      ctx.strokeRect(selection.x, selection.y, selection.w, selection.h);

      const tick = 16;
      ctx.strokeStyle = "#22d3ee";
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
        "#ff9b4a",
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
        text: "任务运行中已暂停主动抓帧以避免与 OCR 管线争用，可先停止任务或点击「载入实时流帧」",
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
            text: `已抓取 1920×1080 画面，当前识别页 ${res.page_id}（${res.annotations.length} 条视觉标注）`,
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
          text: `已载入实时流帧 (${latestFrame.page_id})，精准采图建议使用「抓取实机画面」获取无损 PNG`,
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
        setPageId("离线截图");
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
        text: `模板已写入 assets/${status?.server ?? "cn"}/templates/${res.saved_path}`,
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
      setMessage({
        kind: "error",
        text: "剪贴板写入受限，请直接手动复制下方 YAML",
      });
    }
  };

  return (
    <div className="space-y-4">
      {/* Frosted Glass Calibration Toolbar */}
      <HoloSurface
        as="div"
        className="flex flex-wrap items-center justify-between gap-3 px-4 py-3"
      >
        <div className="flex flex-wrap items-center gap-2.5">
          <button
            type="button"
            disabled={capturing || isBusyTask}
            title={
              isBusyTask
                ? "任务执行中已锁定主动抓帧，避免争用本地 OCR；可直接点击「载入实时流帧」"
                : undefined
            }
            onClick={() => void handleCapture()}
            className="inline-flex min-h-[38px] items-center gap-2 rounded-xl bg-gradient-to-r from-optical-cyan to-optical-sky px-4 py-2 text-[13px] font-semibold text-bg-base shadow-[0_0_20px_-4px_rgba(34,211,238,0.65)] tactical-transition hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Camera className="h-4 w-4" />
            {capturing ? "抓帧中..." : isBusyTask ? "任务运行中" : "抓取实机画面"}
          </button>

          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl border border-white/15 bg-white/[0.05] px-3.5 py-2 text-[13px] font-medium text-ink-primary tactical-transition hover:border-optical-cyan/60 hover:bg-optical-cyan/10 hover:text-optical-cyan"
          >
            <Upload className="h-4 w-4" />
            导入离线截图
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
              className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl border border-optical-cyan/45 bg-optical-cyan/12 px-3.5 py-2 text-[13px] font-medium text-optical-cyan tactical-transition hover:bg-optical-cyan/22"
            >
              <Radio className="h-4 w-4" />
              载入实时流帧
            </button>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <button
            type="button"
            aria-pressed={showAnnotations}
            onClick={() => setShowAnnotations((v) => !v)}
            className={`inline-flex min-h-[38px] items-center gap-1.5 rounded-xl border px-3.5 py-2 text-[13px] font-medium tactical-transition ${
              showAnnotations
                ? "border-status-ok/45 bg-status-ok/12 text-status-ok"
                : "border-white/15 bg-white/[0.04] text-ink-secondary"
            }`}
          >
            {showAnnotations ? (
              <Eye className="h-4 w-4" />
            ) : (
              <EyeOff className="h-4 w-4" />
            )}
            显示识别框
          </button>

          <button
            type="button"
            disabled={!selection}
            onClick={() => setSelection(null)}
            className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl border border-white/15 bg-white/[0.04] px-3.5 py-2 text-[13px] text-ink-secondary tactical-transition hover:text-ink-primary disabled:opacity-40"
          >
            <Eraser className="h-4 w-4" />
            清除选区
          </button>
        </div>
      </HoloSurface>

      {isBusyTask && (
        <div className="rounded-xl border border-elmo-orange/40 bg-elmo-orange/12 px-4 py-2.5 text-[13px] text-ink-primary backdrop-blur-md">
          任务执行中：已临时锁定主动抓帧以避免争用 OCR 管线；如需查看当前识别画面，请点击「载入实时流帧」或等待任务结束后再抓帧。
        </div>
      )}

      {message && (
        <div
          className={`rounded-xl border px-4 py-2.5 text-[13px] backdrop-blur-md ${
            message.kind === "ok"
              ? "border-status-ok/40 bg-status-ok/12 text-emerald-200"
              : "border-status-danger/40 bg-status-danger/12 text-red-200"
          }`}
        >
          {message.text}
        </div>
      )}

      {/* Optical Reticle Canvas + Holographic ROI Inspector */}
      <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
        <div className="space-y-3 xl:col-span-9">
          <div className="relative overflow-hidden rounded-2xl border border-optical-cyan/25 bg-[#060b16]/90 shadow-[0_0_40px_-14px_rgba(34,211,238,0.28)]">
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

          <HoloSurface
            as="div"
            className="flex flex-wrap items-center justify-between gap-3 px-4 py-2.5 font-mono text-[13px] tabular-nums text-ink-secondary"
          >
            <div className="flex flex-wrap items-center gap-4">
              <span>
                来源：
                <strong className="uppercase text-ink-primary">
                  {frameSource}
                </strong>
              </span>
              <span>
                识别页：<strong className="text-optical-cyan">{pageId}</strong>
                {confidence !== null
                  ? ` (${(confidence * 100).toFixed(1)}%)`
                  : ""}
              </span>
              <span>标注数：{annotations.length}</span>
            </div>
            <div className="flex items-center gap-1.5">
              <Crosshair className="h-4 w-4 text-elmo-orange" />
              <span>
                {cursorPt ? `[${cursorPt.x}, ${cursorPt.y}]` : "[-, -]"} /
                1920×1080
              </span>
            </div>
          </HoloSurface>
        </div>

        {/* Right ROI Inspector */}
        <HoloSurface
          as="aside"
          beam={Boolean(selection)}
          beamTone="orange"
          className="flex flex-col divide-y divide-white/[0.08] overflow-hidden xl:col-span-3"
        >
          <div className="space-y-3 p-4">
            <div>
              <h2 className="text-sm font-semibold text-ink-primary">
                1920×1080 基准 ROI
              </h2>
              <p className="mt-0.5 text-[13px] text-ink-muted">
                在画布上按住左键拖拽框选按钮区域
              </p>
            </div>

            <div className="rounded-xl border border-white/10 bg-bg-recessed/80 px-3 py-2 font-mono text-[13px] font-semibold tabular-nums text-elmo-orange-bright">
              {selection
                ? `[${selection.x}, ${selection.y}, ${selection.w}, ${selection.h}]`
                : "尚未框选区域"}
            </div>

            <div className="grid grid-cols-2 gap-2.5">
              {(["x", "y", "w", "h"] as const).map((field) => (
                <label
                  key={field}
                  className="flex items-center gap-2 text-[13px]"
                >
                  <span className="w-4 font-mono font-medium uppercase text-ink-muted">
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
                    className="w-full rounded-lg border border-white/15 bg-bg-recessed/80 px-2 py-1 font-mono text-[13px] tabular-nums text-ink-primary focus:border-optical-cyan focus:outline-none disabled:opacity-40"
                  />
                </label>
              ))}
            </div>
          </div>

          <div className="space-y-3.5 p-4">
            <label className="block space-y-1.5">
              <span className="text-[13px] font-medium text-ink-secondary">
                模板相对路径
              </span>
              <input
                type="text"
                value={templateName}
                onChange={(e) => setTemplateName(e.target.value)}
                placeholder="buttons/start_battle"
                className="w-full rounded-xl border border-white/15 bg-bg-recessed/80 px-3 py-1.5 font-mono text-[13px] text-ink-primary focus:border-optical-cyan focus:outline-none"
              />
              <span className="block text-[13px] text-ink-muted">
                允许字母、数字、下划线、连字符与斜杠
              </span>
            </label>

            <label className="block space-y-1.5">
              <div className="flex items-center justify-between text-[13px]">
                <span className="text-ink-secondary">匹配置信阈值</span>
                <span className="font-mono font-semibold tabular-nums text-optical-cyan">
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
                className="w-full accent-optical-cyan"
              />
            </label>

            <button
              type="button"
              disabled={isReadonly || !selection || !imageB64 || saving}
              onClick={() => void handleSaveTemplate()}
              className="inline-flex min-h-[42px] w-full items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-elmo-orange to-elmo-orange-bright px-4 py-2.5 text-sm font-semibold text-bg-base shadow-[0_0_22px_-4px_rgba(255,122,31,0.65)] tactical-transition hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-45"
            >
              <Save className="h-4 w-4" />
              {saving ? "保存中..." : "保存模板 PNG"}
            </button>
          </div>

          {savedResult && (
            <div className="space-y-2.5 p-4">
              <div className="flex items-center justify-between gap-2">
                <span className="truncate font-mono text-[13px] text-status-ok">
                  {savedResult.saved_path}
                </span>
                <button
                  type="button"
                  onClick={() => void handleCopyYaml()}
                  className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-white/15 bg-white/[0.05] px-2.5 py-1 text-[13px] text-ink-primary tactical-transition hover:border-optical-cyan hover:text-optical-cyan"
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
              <pre className="max-h-48 overflow-auto rounded-xl border border-white/10 bg-bg-recessed/80 p-2.5 font-mono text-[13px] leading-relaxed text-ink-secondary">
                {savedResult.yaml_snippet}
              </pre>
            </div>
          )}
        </HoloSurface>
      </div>
    </div>
  );
}
