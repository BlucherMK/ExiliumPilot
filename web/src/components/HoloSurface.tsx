import { useCallback, type ReactNode } from "react";

interface HoloSurfaceProps {
  as?: "section" | "div" | "aside";
  beam?: boolean;
  beamTone?: "cyan" | "orange" | "emerald" | "danger";
  className?: string;
  children: ReactNode;
}

const BEAM_TONE_CLASS: Record<
  NonNullable<HoloSurfaceProps["beamTone"]>,
  string
> = {
  cyan: "holo-beam-cyan",
  orange: "holo-beam-orange",
  emerald: "holo-beam-emerald",
  danger: "holo-beam-danger",
};

/**
 * Smoked frosted-glass container with cursor-tracking luminous rim spotlight
 * and optional rotating CSS @property border beam.
 */
export function HoloSurface({
  as = "section",
  beam = false,
  beamTone = "cyan",
  className = "",
  children,
}: HoloSurfaceProps) {
  const handlePointerMove = useCallback(
    (e: React.PointerEvent<HTMLElement>) => {
      const rect = e.currentTarget.getBoundingClientRect();
      e.currentTarget.style.setProperty("--spot-x", `${e.clientX - rect.left}px`);
      e.currentTarget.style.setProperty("--spot-y", `${e.clientY - rect.top}px`);
    },
    [],
  );

  const Tag = as;
  const classes = [
    "holo-panel",
    beam ? `holo-beam ${BEAM_TONE_CLASS[beamTone]}` : "",
    className,
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <Tag onPointerMove={handlePointerMove} className={classes}>
      {children}
    </Tag>
  );
}
