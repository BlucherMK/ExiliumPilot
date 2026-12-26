import type { CSSProperties } from "react";
import type { TaskStatus } from "../api/client";

interface ElmoEmblemProps {
  className?: string;
}

/**
 * Modern luminous orbital-hexagonal Elmo Command OS emblem.
 */
export function ElmoEmblem({ className = "h-9 w-9" }: ElmoEmblemProps) {
  return (
    <svg
      viewBox="0 0 44 44"
      fill="none"
      aria-hidden="true"
      className={className}
    >
      <defs>
        <linearGradient id="elmoRingGrad" x1="4" y1="4" x2="40" y2="40">
          <stop offset="0%" stopColor="#22D3EE" />
          <stop offset="55%" stopColor="#38BDF8" />
          <stop offset="100%" stopColor="#FF7A1F" />
        </linearGradient>
        <linearGradient id="elmoCoreGrad" x1="12" y1="10" x2="32" y2="34">
          <stop offset="0%" stopColor="#FF9B4A" />
          <stop offset="100%" stopColor="#FF7A1F" />
        </linearGradient>
      </defs>

      {/* Outer orbital curved arcs */}
      <path
        d="M 11 5.5 A 19 19 0 0 1 37.5 13"
        stroke="url(#elmoRingGrad)"
        strokeWidth="1.8"
        strokeLinecap="round"
      />
      <path
        d="M 33 38.5 A 19 19 0 0 1 6.5 31"
        stroke="url(#elmoRingGrad)"
        strokeWidth="1.8"
        strokeLinecap="round"
      />

      {/* Sleek obsidian rounded-hex core */}
      <path
        d="M 14 7.5 H 30 L 36.5 14 V 30 L 30 36.5 H 14 L 7.5 30 V 14 Z"
        fill="#0B1324"
        fillOpacity="0.92"
        stroke="rgba(56, 189, 248, 0.35)"
        strokeWidth="1.2"
      />

      {/* Stylized E energy chevron */}
      <path
        d="M 15 14.5 H 29.5 M 15 22 H 26.5 M 15 29.5 H 29.5 M 15 14.5 V 29.5"
        stroke="url(#elmoCoreGrad)"
        strokeWidth="2.8"
        strokeLinecap="round"
        strokeLinejoin="round"
      />

      {/* Optical telemetry nodes */}
      <circle cx="34.5" cy="11.5" r="2.2" fill="#22D3EE" />
      <circle cx="9.5" cy="32.5" r="2.2" fill="#FF7A1F" />
    </svg>
  );
}

interface NeuralPipelineCurvesProps {
  windowBound: boolean;
  currentPage: string;
  taskStatus: TaskStatus;
  dryRun: boolean;
}

/**
 * Magic UI Animated-Beam inspired live cubic Bezier telemetry topology.
 * Connects the 4 real engine stages with flowing optical curves reflecting
 * actual runtime state (no synthetic fake metrics).
 */
export function NeuralPipelineCurves({
  windowBound,
  currentPage,
  taskStatus,
  dryRun,
}: NeuralPipelineCurvesProps) {
  const isRunning = taskStatus === "RUNNING" || taskStatus === "STOPPING";
  const isError = taskStatus === "ERROR";
  const isPaused = taskStatus === "PAUSED_NEEDS_INTERVENTION";

  const strokeActive = isError
    ? "#F87171"
    : isRunning
      ? "#34D399"
      : isPaused
        ? "#FF9B4A"
        : "#22D3EE";

  const execLabel = isError
    ? "运行异常"
    : isRunning
      ? "实时执行中"
      : isPaused
        ? "等待人工确认"
        : dryRun
          ? "演练拦截就绪"
          : "待命就绪";

  const nodes = [
    {
      x: 105,
      y: 66,
      title: "窗口捕获",
      sub: windowBound ? "画面已锁定" : "等待绑定",
      accent: windowBound ? "#22D3EE" : "#94A3B8",
    },
    {
      x: 315,
      y: 44,
      title: "光学识别",
      sub: currentPage,
      accent: "#38BDF8",
    },
    {
      x: 525,
      y: 88,
      title: "安全红线",
      sub: "V1 三锁守卫",
      accent: "#FF7A1F",
    },
    {
      x: 735,
      y: 66,
      title: "动作调度",
      sub: execLabel,
      accent: strokeActive,
    },
  ];

  const curves = [
    "M 105 66 C 185 66, 225 44, 315 44",
    "M 315 44 C 405 44, 435 88, 525 88",
    "M 525 88 C 615 88, 650 66, 735 66",
    // Upper sweeping harmonic feedback arc
    "M 105 66 C 280 8, 560 8, 735 66",
  ];

  return (
    <div className="relative w-full overflow-hidden rounded-xl border border-white/[0.07] bg-bg-recessed/55 px-2.5 py-2.5 sm:px-2 sm:py-2">
      {/* Desktop / Tablet: Wide 4-Node Cubic Bezier SVG Topology */}
      <svg
        viewBox="0 0 840 132"
        className="hidden h-auto w-full sm:block"
        role="img"
        aria-label={`引擎四段实时链路：窗口捕获、光学识别（${currentPage}）、安全红线、动作调度（${execLabel}）`}
      >
        <defs>
          <linearGradient id="pipeBeamGrad" x1="0%" y1="0%" x2="100%" y2="0%">
            <stop offset="0%" stopColor="#22D3EE" />
            <stop offset="55%" stopColor="#38BDF8" />
            <stop offset="100%" stopColor="#FF7A1F" />
          </linearGradient>
          <filter id="pipeGlow" x="-20%" y="-40%" width="140%" height="180%">
            <feGaussianBlur stdDeviation="2.5" result="blur" />
            <feMerge>
              <feMergeNode in="blur" />
              <feMergeNode in="SourceGraphic" />
            </feMerge>
          </filter>
        </defs>

        {/* Subtle ambient track curves */}
        {curves.map((d, idx) => (
          <path
            key={`track-${idx}`}
            d={d}
            fill="none"
            stroke={
              idx === 3
                ? "rgba(56, 189, 248, 0.11)"
                : "rgba(148, 163, 184, 0.18)"
            }
            strokeWidth={idx === 3 ? 1.2 : 2}
            strokeDasharray={idx === 3 ? "4 6" : undefined}
          />
        ))}

        {/* Luminous flowing data pulses along Bezier curves */}
        {curves.slice(0, 3).map((d, idx) => (
          <path
            key={`pulse-${idx}`}
            d={d}
            fill="none"
            stroke={idx === 2 ? strokeActive : "url(#pipeBeamGrad)"}
            strokeWidth="2.4"
            strokeLinecap="round"
            filter="url(#pipeGlow)"
            className={`neural-curve-pulse ${isRunning ? "neural-curve-fast" : ""}`}
            style={{ animationDelay: `${idx * -0.7}s` }}
          />
        ))}

        {/* Subtle harmonic return pulse */}
        <path
          d={curves[3]}
          fill="none"
          stroke="url(#pipeBeamGrad)"
          strokeWidth="1.4"
          strokeOpacity="0.55"
          strokeLinecap="round"
          className="neural-curve-pulse neural-curve-slow"
        />

        {/* 4 Pipeline Nodes */}
        {nodes.map((node) => (
          <g key={node.title} transform={`translate(${node.x}, ${node.y})`}>
            <circle
              r="14"
              fill="#070C18"
              stroke={node.accent}
              strokeOpacity="0.45"
              strokeWidth="1.4"
            />
            <circle
              r="9"
              fill={node.accent}
              fillOpacity="0.16"
              stroke={node.accent}
              strokeWidth="1.6"
            />
            <circle r="3.2" fill={node.accent} />

            <text
              x="0"
              y="-22"
              textAnchor="middle"
              fill="#F1F5F9"
              fontSize="13"
              fontWeight="600"
            >
              {node.title}
            </text>
            <text
              x="0"
              y="31"
              textAnchor="middle"
              fill={node.accent}
              fontSize="13"
              fontFamily="var(--font-mono)"
            >
              {node.sub.length > 14 ? `${node.sub.slice(0, 14)}…` : node.sub}
            </text>
          </g>
        ))}
      </svg>

      {/* Mobile (<640px): Crisp 13px HTML Nodes with Luminous Connecting Wave */}
      <div className="relative sm:hidden">
        <svg
          viewBox="0 0 320 120"
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 h-full w-full opacity-70"
          preserveAspectRatio="none"
        >
          <path
            d="M 40 30 C 160 10, 160 110, 280 90"
            fill="none"
            stroke="#22D3EE"
            strokeOpacity="0.28"
            strokeWidth="1.5"
          />
          <path
            d="M 40 30 C 160 10, 160 110, 280 90"
            fill="none"
            stroke="#22D3EE"
            strokeWidth="2"
            strokeLinecap="round"
            className={`neural-curve-pulse ${isRunning ? "neural-curve-fast" : ""}`}
          />
        </svg>

        <ol className="relative grid grid-cols-2 gap-2.5">
          {nodes.map((node) => (
            <li
              key={node.title}
              className="flex items-start gap-2.5 rounded-xl border border-white/[0.08] bg-[#070c18]/80 px-3 py-2.5"
            >
              <span
                aria-hidden="true"
                className="mt-1.5 h-2.5 w-2.5 shrink-0 rounded-full"
                style={{
                  backgroundColor: node.accent,
                  boxShadow: `0 0 10px ${node.accent}`,
                }}
              />
              <div className="min-w-0 leading-snug">
                <div className="text-[13px] font-semibold text-ink-primary">
                  {node.title}
                </div>
                <div
                  className="truncate font-mono text-[13px]"
                  style={{ color: node.accent }}
                >
                  {node.sub}
                </div>
              </div>
            </li>
          ))}
        </ol>
      </div>
    </div>
  );
}

interface ProgressRingProps {
  percent: number;
  tone?: "orange" | "emerald" | "red" | "cyan";
  size?: number;
  thickness?: number;
  label?: string;
}

const RING_TONE_COLOR: Record<NonNullable<ProgressRingProps["tone"]>, string> = {
  orange: "#FF7A1F",
  emerald: "#34D399",
  red: "#F87171",
  cyan: "#22D3EE",
};

/**
 * Native <progress> circular progress ring following Modern Web Guidance:
 * conic-gradient + background-clip: border-area with mask-image fallback,
 * @property --value smooth transition, and full screen-reader accessibility.
 */
export function ProgressRing({
  percent,
  tone = "cyan",
  size = 56,
  thickness = 5,
  label = "进度",
}: ProgressRingProps) {
  const clamped = Math.max(0, Math.min(100, Math.round(percent)));
  const ringStyle = {
    "--size": `${size}px`,
    "--thickness": `${thickness}px`,
    "--value": clamped,
    "--fill-color": RING_TONE_COLOR[tone],
    "--track-color": "rgba(148, 163, 184, 0.16)",
  } as CSSProperties;

  return (
    <div className="progress-ring-wrapper shrink-0" style={{ width: size, height: size }}>
      <progress
        value={clamped}
        max={100}
        aria-label={label}
        aria-valuetext={`${clamped}%`}
        className="progress-ring"
        style={ringStyle}
      />
      <div
        className="progress-ring-content font-mono text-[13px] font-semibold tabular-nums text-ink-primary"
        aria-hidden="true"
      >
        {clamped}%
      </div>
    </div>
  );
}

interface StabilitySegmentedBarProps {
  percent: number;
  tone?: "orange" | "emerald" | "red" | "cyan";
  segments?: number;
  label?: string;
}

const TONE_FILL: Record<NonNullable<StabilitySegmentedBarProps["tone"]>, string> =
  {
    orange: "bg-elmo-orange shadow-[0_0_8px_rgba(255,122,31,0.55)]",
    emerald: "bg-status-ok shadow-[0_0_8px_rgba(52,211,153,0.55)]",
    red: "bg-status-danger shadow-[0_0_8px_rgba(248,113,113,0.55)]",
    cyan: "bg-optical-cyan shadow-[0_0_8px_rgba(34,211,238,0.55)]",
  };

/**
 * GF2 Stability-Index inspired luminous segmented gauge.
 */
export function StabilitySegmentedBar({
  percent,
  tone = "orange",
  segments = 12,
  label = "进度",
}: StabilitySegmentedBarProps) {
  const clamped = Math.max(0, Math.min(100, Math.round(percent)));
  const filledCount = Math.round((clamped / 100) * segments);
  const fillClass = TONE_FILL[tone];

  return (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={clamped}
      className="grid gap-1.5"
      style={{ gridTemplateColumns: `repeat(${segments}, minmax(0, 1fr))` }}
    >
      {Array.from({ length: segments }, (_, index) => {
        const active = index < filledCount;
        return (
          <span
            key={index}
            className={`h-2 rounded-full tactical-transition ${
              active ? fillClass : "bg-white/[0.08]"
            }`}
          />
        );
      })}
    </div>
  );
}

export function ReticleCorners() {
  return (
    <div className="pointer-events-none absolute inset-0" aria-hidden="true">
      <span className="absolute top-2.5 left-2.5 h-4 w-4 rounded-tl-md border-t-2 border-l-2 border-optical-cyan/80" />
      <span className="absolute top-2.5 right-2.5 h-4 w-4 rounded-tr-md border-t-2 border-r-2 border-optical-cyan/80" />
      <span className="absolute bottom-2.5 left-2.5 h-4 w-4 rounded-bl-md border-b-2 border-l-2 border-elmo-orange/80" />
      <span className="absolute right-2.5 bottom-2.5 h-4 w-4 rounded-br-md border-r-2 border-b-2 border-elmo-orange/80" />
    </div>
  );
}
