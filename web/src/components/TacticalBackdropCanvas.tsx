import { useEffect, useRef } from "react";

import type { SceneKey } from "./DeconColorStage";

interface TacticalBackdropCanvasProps {
  enabled: boolean;
  scene: SceneKey;
  isRunning?: boolean;
}

interface Particle {
  x: number;
  y: number;
  vx: number;
  vy: number;
  size: number;
  isOrange: boolean;
  orbitRadius: number;
  orbitAngle: number;
  orbitSpeed: number;
  ringIndex: number;
  rainSpeed: number;
  phase: number;
}

function buildParticles(width: number, height: number): Particle[] {
  const count = width < 640 ? 24 : 48;
  const minDim = Math.min(width, height);
  const particles: Particle[] = [];
  for (let i = 0; i < count; i++) {
    const angle = (i * 137.5 * Math.PI) / 180;
    const spd = 0.22 + (i % 5) * 0.055;
    particles.push({
      x: ((i * 89.1) % 100) * 0.01 * width,
      y: ((i * 61.7) % 100) * 0.01 * height,
      vx: Math.cos(angle) * spd,
      vy: Math.sin(angle) * spd,
      size: i % 4 === 0 ? 3.2 : i % 3 === 0 ? 2.4 : 1.8,
      isOrange: i % 3 !== 2,
      orbitRadius: minDim * (0.12 + (i % 6) * 0.055),
      orbitAngle: (i / count) * Math.PI * 2,
      orbitSpeed: (i % 2 === 0 ? 1 : -1) * (0.004 + (i % 4) * 0.0014),
      ringIndex: i % 2,
      rainSpeed: 0.75 + (i % 6) * 0.28,
      phase: i * 0.73,
    });
  }
  return particles;
}

/**
 * Scene-reactive Deconstructivist Orange + Carbon Black Canvas particle system.
 * Smoothly morphs physics and emits a crisp transition pulse whenever `scene` changes,
 * honors `prefers-reduced-motion`, and pauses automatically when hidden.
 */
export function TacticalBackdropCanvas({
  enabled,
  scene,
  isRunning = false,
}: TacticalBackdropCanvasProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const sceneRef = useRef<SceneKey>(scene);
  const runningRef = useRef<boolean>(isRunning);
  const pulseRef = useRef<number>(0);
  const redrawRef = useRef<(() => void) | null>(null);

  useEffect(() => {
    runningRef.current = isRunning;
  }, [isRunning]);

  useEffect(() => {
    if (sceneRef.current !== scene) {
      sceneRef.current = scene;
      pulseRef.current = 1;
      redrawRef.current?.();
    }
  }, [scene]);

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
    let particles = buildParticles(width, height);
    let rafId: number | null = null;
    let t = 0.6;
    const pointer = { x: -9999, y: -9999, active: false };

    const draw = (advance: boolean) => {
      const currentScene = sceneRef.current;
      const speedMul = runningRef.current ? 1.55 : 1;
      if (advance) {
        t += 0.01 * speedMul;
        if (pulseRef.current > 0) {
          pulseRef.current = Math.max(0, pulseRef.current - 0.024);
        }
      }
      const pulse = pulseRef.current;

      ctx.clearRect(0, 0, width, height);

      // 1. Scene-specific geometric guide lines & transition pulse waves
      if (currentScene === "daily") {
        // Diagonal expedition routes + twin orange topographic ribbons
        ctx.save();
        ctx.strokeStyle = "rgba(13, 14, 17, 0.07)";
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(width * 0.56, 0);
        ctx.lineTo(width, height * 0.44);
        ctx.moveTo(0, height * 0.86);
        ctx.lineTo(width * 0.38, height);
        ctx.stroke();

        ctx.strokeStyle = "rgba(242, 100, 25, 0.24)";
        ctx.lineWidth = 1.6;
        ctx.beginPath();
        const step = Math.max(36, Math.floor(width / 28));
        for (let x = 0; x <= width + step; x += step) {
          const y =
            height * 0.80 +
            Math.sin(x * 0.0024 + t) * 26 +
            Math.cos(x * 0.0052 - t * 0.7) * 12;
          if (x === 0) ctx.moveTo(x, y);
          else ctx.lineTo(x, y);
        }
        ctx.stroke();

        if (pulse > 0.01) {
          const sweepX = (1 - pulse) * (width + 180) - 90;
          ctx.strokeStyle = `rgba(242, 100, 25, ${(pulse * 0.45).toFixed(3)})`;
          ctx.lineWidth = 2.5;
          ctx.beginPath();
          ctx.moveTo(sweepX, 0);
          ctx.lineTo(sweepX - 110, height);
          ctx.stroke();
        }
        ctx.restore();
      } else if (currentScene === "tasks") {
        // Upper-right orbital progression arcs
        const cx = width * 0.78;
        const cy = height * 0.30;
        const baseR = Math.min(width, height) * 0.18;
        ctx.save();
        ctx.strokeStyle = "rgba(242, 100, 25, 0.16)";
        ctx.lineWidth = 1.2;
        ctx.setLineDash([8, 8]);
        for (let r = 0; r < 3; r++) {
          ctx.beginPath();
          ctx.ellipse(
            cx,
            cy,
            baseR * (1 + r * 0.45),
            baseR * (0.62 + r * 0.28),
            -0.32 + r * 0.12,
            0,
            Math.PI * 2,
          );
          ctx.stroke();
        }
        ctx.setLineDash([]);
        if (pulse > 0.01) {
          const ringR = (1 - pulse) * Math.max(width, height) * 0.65;
          ctx.strokeStyle = `rgba(242, 100, 25, ${(pulse * 0.48).toFixed(3)})`;
          ctx.lineWidth = 2.4;
          ctx.beginPath();
          ctx.arc(cx, cy, ringR, 0, Math.PI * 2);
          ctx.stroke();
        }
        ctx.restore();
      } else if (currentScene === "vision") {
        // Horizontal precision calibration scan beam + subtle pointer crosshair
        const scanY = ((t * 58) % (height + 80)) - 40;
        ctx.save();
        ctx.strokeStyle = "rgba(242, 100, 25, 0.22)";
        ctx.lineWidth = 1.4;
        ctx.beginPath();
        ctx.moveTo(0, scanY);
        ctx.lineTo(width, scanY);
        ctx.stroke();

        if (pointer.active) {
          ctx.strokeStyle = "rgba(13, 14, 17, 0.09)";
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.moveTo(pointer.x, 0);
          ctx.lineTo(pointer.x, height);
          ctx.moveTo(0, pointer.y);
          ctx.lineTo(width, pointer.y);
          ctx.stroke();
          // Tiny <1% micro-blue calibration lock dot
          ctx.fillStyle = "rgba(37, 150, 255, 0.72)";
          ctx.beginPath();
          ctx.arc(pointer.x, pointer.y, 3.2, 0, Math.PI * 2);
          ctx.fill();
        }
        if (pulse > 0.01) {
          const sweepY = (1 - pulse) * height;
          ctx.strokeStyle = `rgba(242, 100, 25, ${(pulse * 0.5).toFixed(3)})`;
          ctx.lineWidth = 2.5;
          ctx.beginPath();
          ctx.moveTo(0, sweepY);
          ctx.lineTo(width, sweepY);
          ctx.stroke();
        }
        ctx.restore();
      } else if (currentScene === "logs") {
        // Vertical subtle telemetry rails
        ctx.save();
        ctx.strokeStyle = "rgba(13, 14, 17, 0.055)";
        ctx.lineWidth = 1;
        for (let x = 120; x < width; x += 180) {
          ctx.beginPath();
          ctx.moveTo(x, 0);
          ctx.lineTo(x, height);
          ctx.stroke();
        }
        if (pulse > 0.01) {
          const dropY = (1 - pulse) * height * 0.7;
          ctx.fillStyle = `rgba(242, 100, 25, ${(pulse * 0.14).toFixed(3)})`;
          ctx.fillRect(0, dropY - 24, width, 24);
        }
        ctx.restore();
      } else {
        // settings: Dual counter-rotating precision gyroscope rings
        const cx = width * 0.80;
        const cy = height * 0.52;
        const r1 = Math.min(width, height) * 0.24;
        const r2 = Math.min(width, height) * 0.38;
        ctx.save();
        ctx.strokeStyle = "rgba(13, 14, 17, 0.12)";
        ctx.lineWidth = 1.2;
        ctx.beginPath();
        ctx.arc(cx, cy, r1, t * 0.4, t * 0.4 + Math.PI * 1.45);
        ctx.stroke();
        ctx.strokeStyle = "rgba(242, 100, 25, 0.22)";
        ctx.beginPath();
        ctx.arc(cx, cy, r2, -t * 0.28, -t * 0.28 + Math.PI * 1.25);
        ctx.stroke();
        if (pulse > 0.01) {
          ctx.strokeStyle = `rgba(242, 100, 25, ${(pulse * 0.42).toFixed(3)})`;
          ctx.lineWidth = 2;
          ctx.beginPath();
          ctx.arc(cx, cy, r1 + pulse * 55, 0, Math.PI * 2);
          ctx.stroke();
        }
        ctx.restore();
      }

      // 2. Update particle physics per active scene
      const gridSize = 72;
      for (let i = 0; i < particles.length; i++) {
        const p = particles[i];
        if (!advance) continue;

        if (currentScene === "daily") {
          const boost = 1 + pulse * 2.4;
          p.x += (0.34 + p.vx * 0.55) * speedMul * boost;
          p.y += (-0.16 + p.vy * 0.55 + Math.sin(t + p.phase) * 0.12) * speedMul;
        } else if (currentScene === "tasks") {
          const cx = width * 0.78;
          const cy = height * 0.30;
          p.orbitAngle += p.orbitSpeed * speedMul * (1 + pulse * 3.5);
          const targetX = cx + Math.cos(p.orbitAngle) * p.orbitRadius * 1.35;
          const targetY = cy + Math.sin(p.orbitAngle) * p.orbitRadius * 0.78;
          p.x += (targetX - p.x) * 0.045;
          p.y += (targetY - p.y) * 0.045;
        } else if (currentScene === "vision") {
          const snapX = Math.round(p.x / gridSize) * gridSize;
          const snapY = Math.round(p.y / gridSize) * gridSize;
          p.x += (snapX - p.x) * (0.04 + pulse * 0.08) + Math.cos(t + p.phase) * 0.16;
          p.y += (snapY - p.y) * (0.04 + pulse * 0.08) + Math.sin(t + p.phase) * 0.16;
        } else if (currentScene === "logs") {
          const boost = 1 + pulse * 3.2;
          p.y += p.rainSpeed * speedMul * boost;
          if (pointer.active) {
            const dx = p.x - pointer.x;
            const dy = p.y - pointer.y;
            const distSq = dx * dx + dy * dy;
            if (distSq < 16000 && distSq > 1) {
              p.x += (dx / Math.sqrt(distSq)) * 1.1;
            }
          }
        } else {
          // settings: lock onto twin counter-rotating gyroscope rings
          const cx = width * 0.80;
          const cy = height * 0.52;
          const r =
            Math.min(width, height) * (p.ringIndex === 0 ? 0.24 : 0.38);
          const dir = p.ringIndex === 0 ? 1 : -1;
          p.orbitAngle += dir * 0.0045 * (1 + pulse * 4);
          const targetX = cx + Math.cos(p.orbitAngle) * r;
          const targetY = cy + Math.sin(p.orbitAngle) * r;
          p.x += (targetX - p.x) * 0.055;
          p.y += (targetY - p.y) * 0.055;
        }

        // Smooth edge wrap for free-flowing modes
        if (currentScene === "daily" || currentScene === "logs") {
          if (p.x < -16) p.x = width + 16;
          if (p.x > width + 16) p.x = -16;
          if (p.y < -16) p.y = height + 16;
          if (p.y > height + 16) p.y = -16;
        }
      }

      // 3. Render scene-tuned connections & particle shapes
      const linkDist =
        currentScene === "logs"
          ? 0
          : currentScene === "vision"
            ? 102
            : width < 640
              ? 96
              : 136;
      const linkDistSq = linkDist * linkDist;

      if (linkDist > 0) {
        ctx.lineWidth = 0.9;
        for (let i = 0; i < particles.length; i++) {
          const a = particles[i];
          for (let j = i + 1; j < particles.length; j++) {
            const b = particles[j];
            const dx = a.x - b.x;
            const dy = a.y - b.y;
            const dSq = dx * dx + dy * dy;
            if (dSq < linkDistSq) {
              const ratio = 1 - Math.sqrt(dSq) / linkDist;
              ctx.strokeStyle =
                a.isOrange && b.isOrange
                  ? `rgba(242, 100, 25, ${(ratio * 0.30).toFixed(3)})`
                  : `rgba(13, 14, 17, ${(ratio * 0.12).toFixed(3)})`;
              ctx.beginPath();
              ctx.moveTo(a.x, a.y);
              ctx.lineTo(b.x, b.y);
              ctx.stroke();
            }
          }

          if (pointer.active && currentScene !== "vision") {
            const dx = pointer.x - a.x;
            const dy = pointer.y - a.y;
            const dSq = dx * dx + dy * dy;
            if (dSq < 24000) {
              const ratio = 1 - Math.sqrt(dSq) / 155;
              ctx.strokeStyle = `rgba(242, 100, 25, ${(ratio * 0.38).toFixed(3)})`;
              ctx.beginPath();
              ctx.moveTo(a.x, a.y);
              ctx.lineTo(pointer.x, pointer.y);
              ctx.stroke();
            }
          }
        }
      }

      for (let i = 0; i < particles.length; i++) {
        const p = particles[i];
        if (currentScene === "logs") {
          // Crisp vertical telemetry rain micro-bars
          ctx.fillStyle = p.isOrange
            ? "rgba(242, 100, 25, 0.52)"
            : "rgba(13, 14, 17, 0.28)";
          ctx.fillRect(p.x - 1, p.y - 6, 2, p.size * 4.2);
        } else if (currentScene === "vision") {
          // Precision tiny + reticle markers
          ctx.strokeStyle = p.isOrange
            ? "rgba(242, 100, 25, 0.65)"
            : "rgba(13, 14, 17, 0.34)";
          ctx.lineWidth = 1.2;
          const arm = p.size + 1.5;
          ctx.beginPath();
          ctx.moveTo(p.x - arm, p.y);
          ctx.lineTo(p.x + arm, p.y);
          ctx.moveTo(p.x, p.y - arm);
          ctx.lineTo(p.x, p.y + arm);
          ctx.stroke();
        } else if (currentScene === "tasks" || currentScene === "settings") {
          // Soft rounded orbital nodes / precision dots
          ctx.fillStyle = p.isOrange
            ? "rgba(242, 100, 25, 0.68)"
            : "rgba(13, 14, 17, 0.36)";
          ctx.beginPath();
          ctx.arc(p.x, p.y, p.size * 0.72, 0, Math.PI * 2);
          ctx.fill();
        } else {
          // Daily: tactile rounded-feel diamond / architectural squares
          ctx.fillStyle = p.isOrange
            ? "rgba(242, 100, 25, 0.68)"
            : "rgba(13, 14, 17, 0.34)";
          ctx.save();
          ctx.translate(p.x, p.y);
          ctx.rotate(Math.PI / 4);
          ctx.fillRect(-p.size * 0.55, -p.size * 0.55, p.size * 1.1, p.size * 1.1);
          ctx.restore();
        }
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

    redrawRef.current = () => {
      if (!shouldRun()) draw(false);
    };

    const onResize = () => {
      width = window.innerWidth;
      height = window.innerHeight;
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.max(1, Math.floor(width * dpr));
      canvas.height = Math.max(1, Math.floor(height * dpr));
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      particles = buildParticles(width, height);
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
      redrawRef.current = null;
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
