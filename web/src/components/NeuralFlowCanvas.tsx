import { useEffect, useRef } from "react";

export type FlowActivityMode = "idle" | "running" | "danger";

interface NeuralFlowCanvasProps {
  enabled: boolean;
  activityMode?: FlowActivityMode;
}

interface Particle {
  x: number;
  y: number;
  vx: number;
  vy: number;
  radius: number;
  hue: "cyan" | "amber";
  alpha: number;
  phase: number;
}

interface RibbonSpec {
  yRatio: number;
  amp1: number;
  amp2: number;
  freq1: number;
  freq2: number;
  speed: number;
  phase: number;
  width: number;
  opacity: number;
  accent: "cyan" | "amber" | "mixed";
}

const RIBBONS: RibbonSpec[] = [
  {
    yRatio: 0.24,
    amp1: 42,
    amp2: 20,
    freq1: 0.0021,
    freq2: 0.0052,
    speed: 0.42,
    phase: 0.0,
    width: 1.5,
    opacity: 0.34,
    accent: "cyan",
  },
  {
    yRatio: 0.38,
    amp1: 58,
    amp2: 26,
    freq1: 0.0017,
    freq2: 0.0041,
    speed: 0.33,
    phase: 1.4,
    width: 1.9,
    opacity: 0.42,
    accent: "mixed",
  },
  {
    yRatio: 0.54,
    amp1: 48,
    amp2: 24,
    freq1: 0.0024,
    freq2: 0.0049,
    speed: 0.48,
    phase: 2.7,
    width: 1.4,
    opacity: 0.32,
    accent: "amber",
  },
  {
    yRatio: 0.68,
    amp1: 64,
    amp2: 22,
    freq1: 0.0015,
    freq2: 0.0038,
    speed: 0.28,
    phase: 4.1,
    width: 1.7,
    opacity: 0.36,
    accent: "cyan",
  },
  {
    yRatio: 0.82,
    amp1: 38,
    amp2: 18,
    freq1: 0.0022,
    freq2: 0.0056,
    speed: 0.37,
    phase: 5.3,
    width: 1.2,
    opacity: 0.26,
    accent: "mixed",
  },
];

function createParticles(width: number, height: number): Particle[] {
  const count = width < 640 ? 42 : width < 1200 ? 66 : 86;
  const list: Particle[] = [];
  for (let i = 0; i < count; i++) {
    // Deterministic seeded-like spread mixed with organic variance
    const angle = (i * 137.508 * Math.PI) / 180;
    const speed = 0.16 + (i % 7) * 0.045;
    list.push({
      x: ((i * 97.3) % 100) * 0.01 * width + Math.random() * 40 - 20,
      y: ((i * 53.7) % 100) * 0.01 * height + Math.random() * 40 - 20,
      vx: Math.cos(angle) * speed,
      vy: Math.sin(angle) * speed,
      radius: 1.1 + (i % 4) * 0.55,
      hue: i % 3 === 0 ? "amber" : "cyan",
      alpha: 0.38 + (i % 5) * 0.11,
      phase: i * 0.65,
    });
  }
  return list;
}

function evalRibbonY(
  ribbon: RibbonSpec,
  x: number,
  height: number,
  t: number,
): number {
  return (
    height * ribbon.yRatio +
    Math.sin(x * ribbon.freq1 + t * ribbon.speed + ribbon.phase) * ribbon.amp1 +
    Math.cos(x * ribbon.freq2 - t * ribbon.speed * 0.65 + ribbon.phase * 1.3) *
      ribbon.amp2
  );
}

/**
 * Full-viewport interactive particle flow field and glowing Bezier wave ribbons.
 * Automatically sleeps when the window/tab is hidden to keep CPU/GPU usage at 0%
 * while gaming, and renders a crisp static holographic frame when paused or under
 * prefers-reduced-motion.
 */
export function NeuralFlowCanvas({
  enabled,
  activityMode = "idle",
}: NeuralFlowCanvasProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const modeRef = useRef<FlowActivityMode>(activityMode);
  modeRef.current = activityMode;

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const mediaQuery = window.matchMedia("(prefers-reduced-motion: reduce)");
    let reducedMotion = mediaQuery.matches;

    let width = window.innerWidth;
    let height = window.innerHeight;
    let dpr = Math.min(window.devicePixelRatio || 1, 2);
    let particles = createParticles(width, height);
    let rafId: number | null = null;
    let time = 1.8;

    const pointer = { x: -9999, y: -9999, active: false };

    const resize = () => {
      width = window.innerWidth;
      height = window.innerHeight;
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.max(1, Math.floor(width * dpr));
      canvas.height = Math.max(1, Math.floor(height * dpr));
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      particles = createParticles(width, height);
      drawFrame(false);
    };

    const getPalette = () => {
      const m = modeRef.current;
      if (m === "running") {
        return {
          primary: [45, 212, 191] as const, // luminous teal-emerald
          secondary: [56, 189, 248] as const, // optical cyan
          warm: [255, 146, 60] as const, // elmo amber
          speedBoost: 1.35,
        };
      }
      if (m === "danger") {
        return {
          primary: [248, 113, 113] as const, // warning crimson
          secondary: [255, 122, 31] as const, // amber-orange
          warm: [251, 146, 60] as const,
          speedBoost: 0.9,
        };
      }
      return {
        primary: [34, 211, 238] as const, // electric cyan
        secondary: [56, 189, 248] as const, // optical sky
        warm: [255, 122, 31] as const, // elmo orange
        speedBoost: 1.0,
      };
    };

    const drawFrame = (advance: boolean) => {
      const pal = getPalette();
      if (advance) {
        time += 0.014 * pal.speedBoost;
      }

      ctx.clearRect(0, 0, width, height);

      // 1. Deep ambient volumetric light pools
      const orb1X = width * (0.18 + Math.sin(time * 0.22) * 0.05);
      const orb1Y = height * (0.2 + Math.cos(time * 0.18) * 0.05);
      const g1 = ctx.createRadialGradient(
        orb1X,
        orb1Y,
        0,
        orb1X,
        orb1Y,
        Math.max(width, height) * 0.48,
      );
      g1.addColorStop(
        0,
        `rgba(${pal.primary[0]}, ${pal.primary[1]}, ${pal.primary[2]}, 0.13)`,
      );
      g1.addColorStop(1, "rgba(5, 8, 15, 0)");
      ctx.fillStyle = g1;
      ctx.fillRect(0, 0, width, height);

      const orb2X = width * (0.84 + Math.cos(time * 0.19) * 0.05);
      const orb2Y = height * (0.76 + Math.sin(time * 0.24) * 0.05);
      const g2 = ctx.createRadialGradient(
        orb2X,
        orb2Y,
        0,
        orb2X,
        orb2Y,
        Math.max(width, height) * 0.44,
      );
      g2.addColorStop(
        0,
        `rgba(${pal.warm[0]}, ${pal.warm[1]}, ${pal.warm[2]}, 0.10)`,
      );
      g2.addColorStop(1, "rgba(5, 8, 15, 0)");
      ctx.fillStyle = g2;
      ctx.fillRect(0, 0, width, height);

      // 2. Flowing Bezier/Sinusoidal luminous curves + traveling energy sparks
      const stepX = Math.max(24, Math.floor(width / 46));
      for (let rIdx = 0; rIdx < RIBBONS.length; rIdx++) {
        const ribbon = RIBBONS[rIdx];
        const grad = ctx.createLinearGradient(0, 0, width, 0);
        const midColor =
          ribbon.accent === "amber"
            ? pal.warm
            : ribbon.accent === "cyan"
              ? pal.primary
              : pal.secondary;
        const endColor = ribbon.accent === "mixed" ? pal.warm : pal.primary;

        grad.addColorStop(0, "rgba(0, 0, 0, 0)");
        grad.addColorStop(
          0.22,
          `rgba(${midColor[0]}, ${midColor[1]}, ${midColor[2]}, ${ribbon.opacity})`,
        );
        grad.addColorStop(
          0.62,
          `rgba(${endColor[0]}, ${endColor[1]}, ${endColor[2]}, ${ribbon.opacity * 1.1})`,
        );
        grad.addColorStop(1, "rgba(0, 0, 0, 0)");

        // Build smooth quadratic-midpoint spline
        ctx.beginPath();
        let prevX = -stepX;
        let prevY = evalRibbonY(ribbon, prevX, height, time);
        ctx.moveTo(prevX, prevY);

        for (let x = 0; x <= width + stepX; x += stepX) {
          let y = evalRibbonY(ribbon, x, height, time);
          if (pointer.active) {
            const dx = x - pointer.x;
            const dy = y - pointer.y;
            const distSq = dx * dx + dy * dy;
            if (distSq < 36000) {
              const pull = (1 - Math.sqrt(distSq) / 190) * 18;
              y += dy >= 0 ? pull : -pull;
            }
          }
          const midX = (prevX + x) * 0.5;
          const midY = (prevY + y) * 0.5;
          ctx.quadraticCurveTo(prevX, prevY, midX, midY);
          prevX = x;
          prevY = y;
        }

        // Soft outer luminous halo pass
        ctx.save();
        ctx.strokeStyle = grad;
        ctx.lineWidth = ribbon.width * 4.5;
        ctx.globalAlpha = 0.16;
        ctx.stroke();

        // Crisp optical core curve
        ctx.lineWidth = ribbon.width;
        ctx.globalAlpha = 1;
        ctx.stroke();
        ctx.restore();

        // Traveling luminous data spark surfing each curve
        const sparkT = ((time * (0.11 + rIdx * 0.025) + rIdx * 0.21) % 1.2) - 0.1;
        if (sparkT >= 0 && sparkT <= 1) {
          const sx = sparkT * width;
          const sy = evalRibbonY(ribbon, sx, height, time);
          const sparkColor = rIdx % 2 === 0 ? pal.primary : pal.warm;
          const sg = ctx.createRadialGradient(sx, sy, 0, sx, sy, 14);
          sg.addColorStop(
            0,
            `rgba(${sparkColor[0]}, ${sparkColor[1]}, ${sparkColor[2]}, 0.92)`,
          );
          sg.addColorStop(
            0.35,
            `rgba(${sparkColor[0]}, ${sparkColor[1]}, ${sparkColor[2]}, 0.32)`,
          );
          sg.addColorStop(1, "rgba(0, 0, 0, 0)");
          ctx.fillStyle = sg;
          ctx.beginPath();
          ctx.arc(sx, sy, 14, 0, Math.PI * 2);
          ctx.fill();
        }
      }

      // 3. Interactive Particle Constellation & Curl-Like Flow Field
      const linkDist = width < 640 ? 96 : 132;
      const linkDistSq = linkDist * linkDist;
      const pointerDist = 175;
      const pointerDistSq = pointerDist * pointerDist;

      for (let i = 0; i < particles.length; i++) {
        const p = particles[i];
        if (advance) {
          // Subtle flow-field curl drift
          const flowAngle =
            Math.sin(p.x * 0.003 + time * 0.4) * 1.4 +
            Math.cos(p.y * 0.003 - time * 0.35) * 1.4;
          p.x += (p.vx + Math.cos(flowAngle) * 0.18) * pal.speedBoost;
          p.y += (p.vy + Math.sin(flowAngle) * 0.18) * pal.speedBoost;

          if (pointer.active) {
            const dx = pointer.x - p.x;
            const dy = pointer.y - p.y;
            const dSq = dx * dx + dy * dy;
            if (dSq > 16 && dSq < pointerDistSq) {
              const d = Math.sqrt(dSq);
              const influence = (1 - d / pointerDist) * 0.55;
              // Gentle orbital swirl around pointer
              p.x += (-dy / d) * influence + (dx / d) * influence * 0.25;
              p.y += (dx / d) * influence + (dy / d) * influence * 0.25;
            }
          }

          if (p.x < -20) p.x = width + 20;
          if (p.x > width + 20) p.x = -20;
          if (p.y < -20) p.y = height + 20;
          if (p.y > height + 20) p.y = -20;
        }
      }

      // Constellation hairlines between nearby particles
      ctx.lineWidth = 0.85;
      for (let i = 0; i < particles.length; i++) {
        const a = particles[i];
        for (let j = i + 1; j < particles.length; j++) {
          const b = particles[j];
          const dx = a.x - b.x;
          const dy = a.y - b.y;
          const dSq = dx * dx + dy * dy;
          if (dSq < linkDistSq) {
            const ratio = 1 - Math.sqrt(dSq) / linkDist;
            const col =
              a.hue === "amber" && b.hue === "amber" ? pal.warm : pal.primary;
            ctx.strokeStyle = `rgba(${col[0]}, ${col[1]}, ${col[2]}, ${(ratio * 0.24).toFixed(3)})`;
            ctx.beginPath();
            ctx.moveTo(a.x, a.y);
            ctx.lineTo(b.x, b.y);
            ctx.stroke();
          }
        }

        // Interactive pointer constellation links
        if (pointer.active) {
          const dx = pointer.x - a.x;
          const dy = pointer.y - a.y;
          const dSq = dx * dx + dy * dy;
          if (dSq < pointerDistSq) {
            const ratio = 1 - Math.sqrt(dSq) / pointerDist;
            const col = a.hue === "amber" ? pal.warm : pal.primary;
            ctx.strokeStyle = `rgba(${col[0]}, ${col[1]}, ${col[2]}, ${(ratio * 0.38).toFixed(3)})`;
            ctx.beginPath();
            ctx.moveTo(a.x, a.y);
            ctx.lineTo(pointer.x, pointer.y);
            ctx.stroke();
          }
        }
      }

      // Draw luminous particles
      for (let i = 0; i < particles.length; i++) {
        const p = particles[i];
        const pulse = 0.78 + 0.22 * Math.sin(time * 2.1 + p.phase);
        const col = p.hue === "amber" ? pal.warm : pal.primary;
        const glowR = p.radius * 3.4;

        const pg = ctx.createRadialGradient(p.x, p.y, 0, p.x, p.y, glowR);
        pg.addColorStop(
          0,
          `rgba(${col[0]}, ${col[1]}, ${col[2]}, ${(p.alpha * pulse).toFixed(3)})`,
        );
        pg.addColorStop(1, "rgba(0, 0, 0, 0)");
        ctx.fillStyle = pg;
        ctx.beginPath();
        ctx.arc(p.x, p.y, glowR, 0, Math.PI * 2);
        ctx.fill();

        ctx.fillStyle = `rgba(241, 248, 255, ${(p.alpha * 0.9 * pulse).toFixed(3)})`;
        ctx.beginPath();
        ctx.arc(p.x, p.y, p.radius * 0.7, 0, Math.PI * 2);
        ctx.fill();
      }

      // Subtle pointer aura
      if (pointer.active) {
        const mg = ctx.createRadialGradient(
          pointer.x,
          pointer.y,
          0,
          pointer.x,
          pointer.y,
          120,
        );
        mg.addColorStop(
          0,
          `rgba(${pal.primary[0]}, ${pal.primary[1]}, ${pal.primary[2]}, 0.12)`,
        );
        mg.addColorStop(1, "rgba(0, 0, 0, 0)");
        ctx.fillStyle = mg;
        ctx.beginPath();
        ctx.arc(pointer.x, pointer.y, 120, 0, Math.PI * 2);
        ctx.fill();
      }
    };

    const shouldAnimate = () =>
      enabled && !reducedMotion && document.visibilityState === "visible";

    const stopLoop = () => {
      if (rafId !== null) {
        cancelAnimationFrame(rafId);
        rafId = null;
      }
    };

    const startLoop = () => {
      stopLoop();
      if (!shouldAnimate()) {
        drawFrame(false);
        return;
      }
      const tick = () => {
        if (!shouldAnimate()) {
          rafId = null;
          return;
        }
        drawFrame(true);
        rafId = requestAnimationFrame(tick);
      };
      rafId = requestAnimationFrame(tick);
    };

    const onPointerMove = (e: PointerEvent) => {
      pointer.x = e.clientX;
      pointer.y = e.clientY;
      pointer.active = true;
    };

    const onPointerLeave = () => {
      pointer.active = false;
    };

    const onVisibility = () => {
      if (shouldAnimate()) {
        startLoop();
      } else {
        stopLoop();
      }
    };

    const onReducedMotionChange = (e: MediaQueryListEvent) => {
      reducedMotion = e.matches;
      startLoop();
    };

    resize();
    startLoop();

    window.addEventListener("resize", resize);
    window.addEventListener("pointermove", onPointerMove, { passive: true });
    window.addEventListener("pointerleave", onPointerLeave);
    document.addEventListener("visibilitychange", onVisibility);
    mediaQuery.addEventListener("change", onReducedMotionChange);

    return () => {
      stopLoop();
      window.removeEventListener("resize", resize);
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerleave", onPointerLeave);
      document.removeEventListener("visibilitychange", onVisibility);
      mediaQuery.removeEventListener("change", onReducedMotionChange);
    };
  }, [enabled]);

  return (
    <canvas
      ref={canvasRef}
      aria-hidden="true"
      className="pointer-events-none fixed inset-0 z-0 h-full w-full"
    />
  );
}
