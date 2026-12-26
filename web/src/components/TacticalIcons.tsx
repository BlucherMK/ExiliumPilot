import type { CSSProperties } from "react";

interface ElmoEmblemProps {
  className?: string;
}

/**
 * Stark black, white, and tactical-orange deconstructivist stencil emblem.
 */
export function ElmoEmblem({ className = "h-9 w-9" }: ElmoEmblemProps) {
  return (
    <svg
      viewBox="0 0 40 40"
      fill="none"
      aria-hidden="true"
      className={className}
    >
      <polygon
        points="0,0 31,0 40,9 40,40 9,40 0,31"
        fill="#F26419"
      />
      <polygon
        points="5,5 29,5 35,11 35,35 11,35 5,29"
        fill="#0D0E11"
      />
      <path
        d="M 12 12 H 28 V 16 H 17 V 18.5 H 25 V 22 H 17 V 24.5 H 28 V 28.5 H 12 Z"
        fill="#F4F3EE"
      />
      <rect x="29" y="29" width="4" height="4" fill="#F26419" />
    </svg>
  );
}

interface ProgressRingProps {
  percent: number;
  tone?: "orange" | "emerald" | "red" | "white";
  size?: number;
  thickness?: number;
  label?: string;
}

const RING_TONE_COLOR: Record<NonNullable<ProgressRingProps["tone"]>, string> = {
  orange: "#F26419",
  emerald: "#22C55E",
  red: "#EF4444",
  white: "#F4F3EE",
};

/**
 * Native <progress> circular progress ring following Modern Web Guidance.
 */
export function ProgressRing({
  percent,
  tone = "orange",
  size = 56,
  thickness = 6,
  label = "进度",
}: ProgressRingProps) {
  const clamped = Math.max(0, Math.min(100, Math.round(percent)));
  const ringStyle = {
    "--size": `${size}px`,
    "--thickness": `${thickness}px`,
    "--value": clamped,
    "--fill-color": RING_TONE_COLOR[tone],
    "--track-color": "rgba(244, 243, 238, 0.16)",
  } as CSSProperties;

  return (
    <div
      className="progress-ring-wrapper shrink-0"
      style={{ width: size, height: size }}
    >
      <progress
        value={clamped}
        max={100}
        aria-label={label}
        aria-valuetext={`${clamped}%`}
        className="progress-ring"
        style={ringStyle}
      />
      <div
        className="progress-ring-content font-mono text-[13px] font-bold tabular-nums text-ink-light"
        aria-hidden="true"
      >
        {clamped}%
      </div>
    </div>
  );
}

interface StabilitySegmentedBarProps {
  percent: number;
  tone?: "orange" | "emerald" | "red" | "white";
  segments?: number;
  label?: string;
}

const TONE_FILL: Record<NonNullable<StabilitySegmentedBarProps["tone"]>, string> = {
  orange: "bg-tactical-orange",
  emerald: "bg-status-ok-bright",
  red: "bg-status-danger-bright",
  white: "bg-ink-light",
};

/**
 * Crisp rectangular 12-segment tactical progress bar (GFL2 stability gauge).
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
      className="grid gap-1"
      style={{ gridTemplateColumns: `repeat(${segments}, minmax(0, 1fr))` }}
    >
      {Array.from({ length: segments }, (_, index) => {
        const active = index < filledCount;
        return (
          <span
            key={index}
            className={`h-2 decon-transition ${
              active ? fillClass : "bg-white/15"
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
      <span className="absolute top-2.5 left-2.5 h-4 w-4 border-t-2 border-l-2 border-tactical-orange" />
      <span className="absolute top-2.5 right-2.5 h-4 w-4 border-t-2 border-r-2 border-tactical-orange" />
      <span className="absolute bottom-2.5 left-2.5 h-4 w-4 border-b-2 border-l-2 border-ink-light/85" />
      <span className="absolute right-2.5 bottom-2.5 h-4 w-4 border-r-2 border-b-2 border-ink-light/85" />
    </div>
  );
}
