import { useEffect, useRef } from "react";

interface TacticalBackdropCanvasProps {
  enabled: boolean;
}

interface NodeDot {
  x: number;
  y: number;
  vx: number;
  vy: number;
  size: number;
  isOrange: boolean;
}

function buildDots(width: number, height: number): NodeDot[] {
  const count = width < 640 ? 22 : 42;
  const dots: NodeDot[] = [];
  for (let i = 0; i < count; i++) {
    const angle = (i * 137.5 * Math.PI) / 180;
    const spd = 0.14 + (i % 5) * 0.035;
    dots.push({
      x: ((i * 89.1) % 100) * 0.01 * width,
      y: ((i * 61.7) % 100) * 0.01 * height,
      vx: Math.cos(angle) * spd,
      vy: Math.sin(angle) * spd,
      size: i % 4 === 0 ? 2.6 : 1.7,
      isOrange: i % 3 === 0,
    });
  }
  return dots;
}

/**
 * Restrained deconstructivist Orange + Black geometric particle and drafting-line canvas
 * over the warm chalk-paper workspace (zero blue fog; auto-sleeps when tab/window is hidden).
 */
export function TacticalBackdropCanvas({
  enabled,
}: TacticalBackdropCanvasProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    let reduced = mq.matches;
    let width = window.innerWidth;
    let height = window.innerHeight;
    let dpr = Math.min(window.devicePixelRatio || 1, 2);
    let dots = buildDots(width, height);
    let rafId: number | null = null;
    let t = 0.6;
    const pointer = { x: -9999, y: -9999, active: false };

    const draw = (advance: boolean) => {
      if (advance) t += 0.008;
      ctx.clearRect(0, 0, width, height);

      // Subtle architectural diagonal drafting line & sweeping orange contour curve
      ctx.save();
      ctx.strokeStyle = "rgba(13, 14, 17, 0.065)";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(width * 0.62, 0);
      ctx.lineTo(width, height * 0.42);
      ctx.stroke();

      // Gentle single tactical orange topographic wave curve
      ctx.strokeStyle = "rgba(242, 100, 25, 0.20)";
      ctx.lineWidth = 1.4;
      ctx.beginPath();
      const step = Math.max(36, Math.floor(width / 28));
      for (let x = 0; x <= width + step; x += step) {
        const y =
          height * 0.78 +
          Math.sin(x * 0.0022 + t) * 28 +
          Math.cos(x * 0.0048 - t * 0.7) * 14;
        if (x === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.stroke();
      ctx.restore();

      const linkDist = width < 640 ? 90 : 128;
      const linkDistSq = linkDist * linkDist;

      for (let i = 0; i < dots.length; i++) {
        const d = dots[i];
        if (advance) {
          d.x += d.vx;
          d.y += d.vy;
          if (d.x < -12) d.x = width + 12;
          if (d.x > width + 12) d.x = -12;
          if (d.y < -12) d.y = height + 12;
          if (d.y > height + 12) d.y = -12;
        }
      }

      // Fine charcoal & safety-orange tactical node links
      ctx.lineWidth = 0.85;
      for (let i = 0; i < dots.length; i++) {
        const a = dots[i];
        for (let j = i + 1; j < dots.length; j++) {
          const b = dots[j];
          const dx = a.x - b.x;
          const dy = a.y - b.y;
          const dSq = dx * dx + dy * dy;
          if (dSq < linkDistSq) {
            const ratio = 1 - Math.sqrt(dSq) / linkDist;
            ctx.strokeStyle =
              a.isOrange && b.isOrange
                ? `rgba(242, 100, 25, ${(ratio * 0.28).toFixed(3)})`
                : `rgba(13, 14, 17, ${(ratio * 0.11).toFixed(3)})`;
            ctx.beginPath();
            ctx.moveTo(a.x, a.y);
            ctx.lineTo(b.x, b.y);
            ctx.stroke();
          }
        }

        if (pointer.active) {
          const dx = pointer.x - a.x;
          const dy = pointer.y - a.y;
          const dSq = dx * dx + dy * dy;
          if (dSq < 22500) {
            const ratio = 1 - Math.sqrt(dSq) / 150;
            ctx.strokeStyle = `rgba(242, 100, 25, ${(ratio * 0.35).toFixed(3)})`;
            ctx.beginPath();
            ctx.moveTo(a.x, a.y);
            ctx.lineTo(pointer.x, pointer.y);
            ctx.stroke();
          }
        }
      }

      // Draw crisp architectural square/diamond markers
      for (let i = 0; i < dots.length; i++) {
        const d = dots[i];
        ctx.fillStyle = d.isOrange
          ? "rgba(242, 100, 25, 0.65)"
          : "rgba(13, 14, 17, 0.32)";
        ctx.fillRect(d.x - d.size * 0.5, d.y - d.size * 0.5, d.size, d.size);
      }
    };

    const shouldRun = () =>
      enabled && !reduced && document.visibilityState === "visible";

    const stop = () => {
      if (rafId !== null) {
        cancelAnimationFrame(rafId);
        rafId = null;
      }
    };

    const start = () => {
      stop();
      if (!shouldRun()) {
        draw(false);
        return;
      }
      const tick = () => {
        if (!shouldRun()) {
          rafId = null;
          return;
        }
        draw(true);
        rafId = requestAnimationFrame(tick);
      };
      rafId = requestAnimationFrame(tick);
    };

    const onResize = () => {
      width = window.innerWidth;
      height = window.innerHeight;
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.max(1, Math.floor(width * dpr));
      canvas.height = Math.max(1, Math.floor(height * dpr));
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      dots = buildDots(width, height);
      draw(false);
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
      if (shouldRun()) start();
      else stop();
    };
    const onReducedChange = (e: MediaQueryListEvent) => {
      reduced = e.matches;
      start();
    };

    onResize();
    start();

    window.addEventListener("resize", onResize);
    window.addEventListener("pointermove", onPointerMove, { passive: true });
    window.addEventListener("pointerleave", onPointerLeave);
    document.addEventListener("visibilitychange", onVisibility);
    mq.addEventListener("change", onReducedChange);

    return () => {
      stop();
      window.removeEventListener("resize", onResize);
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerleave", onPointerLeave);
      document.removeEventListener("visibilitychange", onVisibility);
      mq.removeEventListener("change", onReducedChange);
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
