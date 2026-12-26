import deconTopoLightUrl from "../assets/decon-topo-light.jpg";
import frontierMapDarkUrl from "../assets/frontier-map-dark.jpg";

export type SceneKey = "daily" | "tasks" | "vision" | "logs" | "settings";

interface DeconColorStageProps {
  scene: SceneKey;
}

interface BlockPose {
  transform: string;
  opacity: number;
}

interface ScenePreset {
  bgColor: string;
  topoTransform: string;
  topoOpacity: number;
  darkMapTransform: string;
  darkMapOpacity: number;
  gridOpacity: number;
  blockA: BlockPose; // Translucent Tactical Orange primary oblique slab
  blockB: BlockPose; // Translucent Burnt-Orange overlapping collage shard
  blockC: BlockPose; // Translucent Carbon-Black architectural anchor block
  blockD: BlockPose; // Translucent Frosted-White vellum overlap fracture
  blockE: BlockPose; // Micro-Blue (<3% area) precision signal slice
  stripe: BlockPose; // Restrained Orange/Black diagonal hazard accent bar
}

const SCENE_PRESETS: Record<SceneKey, ScenePreset> = {
  daily: {
    bgColor: "#f4f3ee",
    topoTransform: "translate3d(0px, 0px, 0) scale(1) rotate(0deg)",
    topoOpacity: 0.56,
    darkMapTransform: "translate3d(60px, 60px, 0) scale(1.06)",
    darkMapOpacity: 0,
    gridOpacity: 0.04,
    blockA: {
      transform: "translate3d(58vw, -8vh, 0) rotate(-11deg) scale(1.04)",
      opacity: 0.95,
    },
    blockB: {
      transform: "translate3d(70vw, 18vh, 0) rotate(14deg) scale(0.96)",
      opacity: 0.9,
    },
    blockC: {
      transform: "translate3d(44vw, 66vh, 0) rotate(-7deg) scale(1.05)",
      opacity: 0.9,
    },
    blockD: {
      transform: "translate3d(52vw, 6vh, 0) rotate(5deg) scale(1)",
      opacity: 0.85,
    },
    blockE: {
      transform: "translate3d(84vw, 14vh, 0) rotate(-18deg) scale(1)",
      opacity: 0.9,
    },
    stripe: {
      transform: "translate3d(76vw, 44vh, 0) rotate(-11deg)",
      opacity: 0.72,
    },
  },
  tasks: {
    bgColor: "#f6f2ea",
    topoTransform: "translate3d(-24px, 18px, 0) scale(1.06) rotate(-4deg)",
    topoOpacity: 0.28,
    darkMapTransform: "translate3d(30px, 30px, 0) scale(1.04)",
    darkMapOpacity: 0.04,
    gridOpacity: 0.06,
    blockA: {
      transform: "translate3d(66vw, 10vh, 0) rotate(32deg) scale(0.92)",
      opacity: 0.98,
    },
    blockB: {
      transform: "translate3d(56vw, 4vh, 0) rotate(-22deg) scale(1.08)",
      opacity: 0.95,
    },
    blockC: {
      transform: "translate3d(24vw, 62vh, 0) rotate(8deg) scale(0.95)",
      opacity: 0.85,
    },
    blockD: {
      transform: "translate3d(62vw, 24vh, 0) rotate(-14deg) scale(0.9)",
      opacity: 0.88,
    },
    blockE: {
      transform: "translate3d(73vw, 28vh, 0) rotate(32deg) scale(0.88)",
      opacity: 0.85,
    },
    stripe: {
      transform: "translate3d(22vw, 16vh, 0) rotate(22deg)",
      opacity: 0.65,
    },
  },
  vision: {
    bgColor: "#eff1f3",
    topoTransform: "translate3d(40px, -30px, 0) scale(0.96) rotate(3deg)",
    topoOpacity: 0.06,
    darkMapTransform: "translate3d(50px, 50px, 0) scale(1)",
    darkMapOpacity: 0.02,
    gridOpacity: 0.14,
    blockA: {
      transform: "translate3d(74vw, 60vh, 0) rotate(0deg) scale(0.82)",
      opacity: 0.85,
    },
    blockB: {
      transform: "translate3d(20vw, -10vh, 0) rotate(0deg) scale(0.76)",
      opacity: 0.72,
    },
    blockC: {
      transform: "translate3d(54vw, 14vh, 0) rotate(0deg) scale(1.12)",
      opacity: 0.95,
    },
    blockD: {
      transform: "translate3d(34vw, 38vh, 0) rotate(0deg) scale(1.04)",
      opacity: 0.78,
    },
    blockE: {
      transform: "translate3d(82vw, 22vh, 0) rotate(0deg) scale(1.08)",
      opacity: 0.95,
    },
    stripe: {
      transform: "translate3d(68vw, 12vh, 0) rotate(0deg)",
      opacity: 0.62,
    },
  },
  logs: {
    bgColor: "#f1f2ee",
    topoTransform: "translate3d(20px, 36px, 0) scale(1.02) rotate(2deg)",
    topoOpacity: 0.12,
    darkMapTransform: "translate3d(16px, 12px, 0) scale(1.02)",
    darkMapOpacity: 0.07,
    gridOpacity: 0.07,
    blockA: {
      transform: "translate3d(78vw, 8vh, 0) rotate(90deg) scale(0.95)",
      opacity: 0.88,
    },
    blockB: {
      transform: "translate3d(64vw, 48vh, 0) rotate(84deg) scale(0.86)",
      opacity: 0.82,
    },
    blockC: {
      transform: "translate3d(68vw, -4vh, 0) rotate(90deg) scale(1.08)",
      opacity: 0.92,
    },
    blockD: {
      transform: "translate3d(42vw, 26vh, 0) rotate(-3deg) scale(0.92)",
      opacity: 0.82,
    },
    blockE: {
      transform: "translate3d(76vw, 56vh, 0) rotate(90deg) scale(0.9)",
      opacity: 0.82,
    },
    stripe: {
      transform: "translate3d(84vw, 68vh, 0) rotate(90deg)",
      opacity: 0.68,
    },
  },
  settings: {
    bgColor: "#edeae2",
    topoTransform: "translate3d(32px, -20px, 0) scale(0.98) rotate(-2deg)",
    topoOpacity: 0.08,
    darkMapTransform: "translate3d(0px, 0px, 0) scale(1)",
    darkMapOpacity: 0.15,
    gridOpacity: 0.09,
    blockA: {
      transform: "translate3d(24vw, 58vh, 0) rotate(-18deg) scale(0.92)",
      opacity: 0.88,
    },
    blockB: {
      transform: "translate3d(72vw, -6vh, 0) rotate(24deg) scale(0.88)",
      opacity: 0.86,
    },
    blockC: {
      transform: "translate3d(56vw, 38vh, 0) rotate(-12deg) scale(1.15)",
      opacity: 0.98,
    },
    blockD: {
      transform: "translate3d(48vw, 18vh, 0) rotate(10deg) scale(0.94)",
      opacity: 0.84,
    },
    blockE: {
      transform: "translate3d(62vw, 72vh, 0) rotate(-12deg) scale(0.92)",
      opacity: 0.85,
    },
    stripe: {
      transform: "translate3d(30vw, 78vh, 0) rotate(-18deg)",
      opacity: 0.72,
    },
  },
};

/**
 * Multi-layered translucent Deconstructivist geometric color-block stage.
 * Overlapping translucent Orange, Carbon Black, Frosted White, and <3% Micro-Blue
 * planes glide and re-compose cleanly whenever the active module switches.
 */
export function DeconColorStage({ scene }: DeconColorStageProps) {
  const preset = SCENE_PRESETS[scene];

  return (
    <div
      aria-hidden="true"
      className="decon-stage-bg pointer-events-none fixed inset-0 z-0 overflow-hidden select-none"
      style={{ backgroundColor: preset.bgColor }}
    >
      {/* Subtle architectural drafting grid (intensifies in Vision calibration scene) */}
      <div
        className="decon-stage-block absolute inset-0"
        style={{
          opacity: preset.gridOpacity,
          backgroundImage:
            "linear-gradient(to right, rgba(13, 14, 17, 0.7) 1px, transparent 1px), linear-gradient(to bottom, rgba(13, 14, 17, 0.7) 1px, transparent 1px)",
          backgroundSize: "72px 72px",
        }}
      />

      {/* Light Deconstructivist Topography Plate (primary on Daily & Tasks) */}
      <img
        src={deconTopoLightUrl}
        alt=""
        className="decon-stage-block absolute top-0 right-0 h-[460px] w-[820px] max-w-full object-cover object-top"
        style={{
          transform: preset.topoTransform,
          opacity: preset.topoOpacity,
        }}
      />

      {/* Dark Boundary Push Sandtable Plate (subtle architectural wash on Settings & Logs) */}
      <img
        src={frontierMapDarkUrl}
        alt=""
        className="decon-stage-block absolute right-0 bottom-0 h-[440px] w-[760px] max-w-full object-cover object-center"
        style={{
          transform: preset.darkMapTransform,
          opacity: preset.darkMapOpacity,
        }}
      />

      {/* Block C: Translucent Carbon-Black Architectural Anchor Slab */}
      <div
        className="decon-stage-block absolute top-0 left-0 h-[320px] w-[420px] rounded-2xl border border-bg-black/15"
        style={{
          backgroundColor: "rgba(13, 14, 17, 0.085)",
          transform: preset.blockC.transform,
          opacity: preset.blockC.opacity,
        }}
      />

      {/* Block A: Primary Translucent Safety-Orange Oblique Color Block */}
      <div
        className="decon-stage-block absolute top-0 left-0 h-[270px] w-[390px] rounded-2xl border border-tactical-orange/35"
        style={{
          backgroundColor: "rgba(242, 100, 25, 0.21)",
          transform: preset.blockA.transform,
          opacity: preset.blockA.opacity,
        }}
      />

      {/* Block B: Overlapping Translucent Burnt-Amber Clipped Shard (creates deep amber tonal overlap) */}
      <div
        className="decon-stage-block decon-shard-clip absolute top-0 left-0 h-[230px] w-[300px]"
        style={{
          backgroundColor: "rgba(201, 75, 12, 0.17)",
          transform: preset.blockB.transform,
          opacity: preset.blockB.opacity,
        }}
      />

      {/* Block D: Translucent Frosted-White Vellum Fracture Plane */}
      <div
        className="decon-stage-block absolute top-0 left-0 h-[220px] w-[340px] rounded-2xl border border-bg-black/12"
        style={{
          backgroundColor: "rgba(255, 255, 255, 0.56)",
          transform: preset.blockD.transform,
          opacity: preset.blockD.opacity,
        }}
      />

      {/* Restrained Diagonal Orange/Black Architectural Hazard Strip */}
      <div
        className="decon-stage-block decon-stripe absolute top-0 left-0 h-3 w-36 rounded-sm"
        style={{
          transform: preset.stripe.transform,
          opacity: preset.stripe.opacity,
        }}
      />

      {/* Block E: Strictly <3% Micro-Blue Translucent Signal Slice */}
      <div
        className="decon-stage-block absolute top-0 left-0 h-14 w-28 rounded-lg border border-micro-blue/35"
        style={{
          backgroundColor: "rgba(37, 150, 255, 0.15)",
          transform: preset.blockE.transform,
          opacity: preset.blockE.opacity,
        }}
      />
    </div>
  );
}
