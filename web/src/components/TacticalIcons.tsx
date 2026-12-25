interface ElmoEmblemProps {
  className?: string;
}

/**
 * Original GF2-inspired Elmo tactical command hexagonal stencil emblem.
 */
export function ElmoEmblem({ className = "h-8 w-8" }: ElmoEmblemProps) {
  return (
    <svg
      viewBox="0 0 40 40"
      fill="none"
      aria-hidden="true"
      className={className}
    >
      <polygon
        points="10,2 34,2 38,6 38,30 30,38 6,38 2,34 2,10"
        fill="#16191E"
        stroke="#F26C1D"
        strokeWidth="1.75"
      />
      <polygon
        points="11,9 29,9 31,11 31,15 17,15 17,18 27,18 27,22 17,22 17,25 31,25 31,29 29,31 11,31"
        fill="#F26C1D"
      />
      <rect x="6" y="14" width="2.5" height="12" fill="#2ED3EA" />
    </svg>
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
    orange: "bg-elmo-orange",
    emerald: "bg-status-ok",
    red: "bg-status-danger",
    cyan: "bg-optical-cyan",
  };

/**
 * GF2 Stability-Index inspired segmented armor progress gauge.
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
            className={`h-2 tactical-transition ${
              active ? fillClass : "bg-bg-elevated"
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
      <span className="absolute top-2 left-2 h-3.5 w-3.5 border-t-2 border-l-2 border-elmo-orange/75" />
      <span className="absolute top-2 right-2 h-3.5 w-3.5 border-t-2 border-r-2 border-elmo-orange/75" />
      <span className="absolute bottom-2 left-2 h-3.5 w-3.5 border-b-2 border-l-2 border-elmo-orange/75" />
      <span className="absolute right-2 bottom-2 h-3.5 w-3.5 border-r-2 border-b-2 border-elmo-orange/75" />
    </div>
  );
}
