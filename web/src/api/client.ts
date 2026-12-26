export type ServerRegion = "cn" | "global";

export type TaskStatus =
  | "IDLE"
  | "RUNNING"
  | "PAUSED_NEEDS_INTERVENTION"
  | "STOPPING"
  | "ERROR";

export type TaskOutcome =
  | "SUCCESS"
  | "STAMINA_EXHAUSTED"
  | "EMERGENCY_STOP"
  | "HARD_GUARDRAIL_COLLAPSE_PIECES"
  | "HEALER_PAUSED"
  | "PARTIAL_BLOCKED"
  | "FAILED";

export type EventLevel = "DEBUG" | "INFO" | "WARNING" | "ERROR";

export type ResourceType =
  | "combat_report"
  | "sardis_gold"
  | "breakthrough_mat"
  | "attachment";

export type DollGoalStatus =
  | "PENDING"
  | "IN_PROGRESS"
  | "DONE"
  | "SKIPPED"
  | "BLOCKED";

export type AspectMode = "auto" | "letterbox" | "stretch" | "strict_16_9";

export type DailyStepKind =
  | "platoon_checkin"
  | "dispatch_orders"
  | "shop_free_pack"
  | "mail_claim"
  | "combat_exercise"
  | "stamina_spend"
  | "daily_rewards"
  | "custom_action";

export type DailyStepStatus =
  | "PENDING"
  | "RUNNING"
  | "DONE"
  | "SKIPPED"
  | "FAILED";

export interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface WindowInfo {
  hwnd: number;
  title: string;
  client_width: number;
  client_height: number;
  dpi_aware: boolean;
  elevated_mismatch: boolean;
  backend: string;
  effective_viewport?: [number, number, number, number] | null;
  scale_factor?: number;
  resolution_mode?: string;
}

export interface SafetyPolicy {
  readonly forbid_collapse_pieces: true;
  readonly forbid_neural_core: true;
  readonly allow_stamina_refill: false;
  min_gold_reserve: number;
  allow_auto_farm: boolean;
  max_farm_cycles_per_goal: number;
  stamina_floor: number;
  dry_run: boolean;
}

export interface CaptureConfig {
  backend: "print_window" | "bitblt" | "mock";
  window_title_pattern: string;
  aspect_mode: AspectMode;
}

export interface InputConfig {
  driver: "foreground_humanized" | "post_message" | "mock";
  emergency_stop_vk: number;
  jitter_px: number;
}

export interface AppConfig {
  server: ServerRegion;
  safety: SafetyPolicy;
  capture: CaptureConfig;
  input: InputConfig;
}

export interface SecuritySummary {
  host: string;
  lan_readonly: boolean;
  auth_required: boolean;
}

export interface TaskResult {
  outcome: TaskOutcome;
  summary: string;
  metrics: Record<string, unknown>;
}

export interface TaskStatusSnapshot {
  status: TaskStatus;
  current_task: string | null;
  current_page: string;
  last_result: TaskResult | null;
  started_at: string | null;
  error_message: string | null;
  progress?: Record<string, unknown>;
}

export interface EngineStatusPayload {
  window: WindowInfo;
  task: TaskStatusSnapshot;
  safety: SafetyPolicy;
  server: ServerRegion;
  mock_mode: boolean;
  security: SecuritySummary;
}

export interface EngineEvent {
  timestamp: string;
  level: EventLevel;
  category: string;
  message: string;
  payload: Record<string, unknown>;
}

export interface DebugAnnotation {
  kind: "template" | "ocr" | "click" | "roi";
  label: string;
  roi: Rect | null;
  box: Rect | null;
  score: number | null;
  text: string | null;
  matched: boolean;
  elapsed_ms: number;
}

export interface VisionCaptureResponse {
  page_id: string;
  confidence: number;
  width: number;
  height: number;
  annotations: DebugAnnotation[];
  image_b64: string;
  raw_image_b64: string;
}

export interface TemplateSaveRequest {
  name: string;
  roi: Rect;
  image_b64?: string | null;
  threshold: number;
}

export interface TemplateSaveResponse {
  saved_path: string;
  roi: Rect;
  yaml_snippet: string;
}

export interface SnapshotEntry {
  id: string;
  files: string[];
  state: Record<string, unknown> | null;
}

export interface DollGoal {
  doll_name: string;
  target_level: number;
  allow_breakthrough: boolean;
}

export interface DollGoalReport {
  doll_name: string;
  target_level: number;
  status: DollGoalStatus;
  current_level: number | null;
  level_cap: number | null;
  farm_cycles: number;
  reason: string;
}

export interface SupplyStageConfig {
  kind: "supply";
  resource_type: ResourceType;
  sub_category: string | null;
  stage_tier: number | "highest";
  run_mode: "sweep_preferred" | "auto_battle_only";
  target_runs: number | null;
  entry_mode: "supply_hub" | "source_jump";
}

export interface DollProgressionConfig {
  kind: "doll_progression";
  goals: DollGoal[];
  batch_runs: number;
}

export interface DailyStepConfig {
  id: string;
  kind: DailyStepKind;
  label: string;
  enabled: boolean;
  exercise_runs?: number;
  stamina_mode?: "supply" | "doll_progression";
  supply?: SupplyStageConfig | null;
  doll_progression?: DollProgressionConfig | null;
  target_page?: string | null;
  click_keywords?: string[];
}

export interface DailyRoutinePreset {
  id: string;
  name: string;
  description: string;
  builtin: boolean;
  continue_on_step_error: boolean;
  steps: DailyStepConfig[];
}

export interface DailyPresetsPayload {
  default_preset_id: string;
  presets: DailyRoutinePreset[];
}

export interface DailyPresetSaveRequest {
  name: string;
  description: string;
  continue_on_step_error: boolean;
  steps: DailyStepConfig[];
  set_as_default?: boolean;
}

export interface DailyStepReport {
  step_id: string;
  kind: DailyStepKind;
  label: string;
  status: DailyStepStatus;
  summary: string;
  elapsed_sec: number;
  metrics: Record<string, unknown>;
}

export interface DailyRoutineConfig {
  kind: "daily_routine";
  preset_id?: string | null;
  preset_name?: string | null;
  continue_on_step_error?: boolean;
  steps?: DailyStepConfig[] | null;
}

export type TaskRequest =
  | SupplyStageConfig
  | DollProgressionConfig
  | DailyRoutineConfig;

export interface TaskActionResponse {
  started?: boolean;
  stopped?: boolean;
  resumed?: boolean;
  status: TaskStatusSnapshot;
}

export interface WsFrameData {
  image_b64: string;
  page_id: string;
  annotations: DebugAnnotation[];
}

export interface WsErrorData {
  code: number;
  message: string;
}

export type WsServerMessage =
  | { type: "status"; data: EngineStatusPayload }
  | { type: "event"; data: EngineEvent }
  | { type: "frame"; data: WsFrameData }
  | { type: "error"; data: WsErrorData }
  | { type: "pong"; data: Record<string, never> };

export const TOKEN_STORAGE_KEY = "exilium_pilot_bearer_token";

export function getStoredToken(): string {
  try {
    return window.sessionStorage.getItem(TOKEN_STORAGE_KEY) ?? "";
  } catch {
    return "";
  }
}

export function setStoredToken(token: string): void {
  const trimmed = token.trim();
  try {
    if (trimmed) {
      window.sessionStorage.setItem(TOKEN_STORAGE_KEY, trimmed);
    } else {
      window.sessionStorage.removeItem(TOKEN_STORAGE_KEY);
    }
  } catch {
    // Ignore storage unavailability in restricted contexts.
  }
}

export function clearStoredToken(): void {
  try {
    window.sessionStorage.removeItem(TOKEN_STORAGE_KEY);
  } catch {
    // Ignore storage unavailability.
  }
}

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

function authHeaders(extra?: Record<string, string>): Record<string, string> {
  const headers: Record<string, string> = { ...(extra ?? {}) };
  const token = getStoredToken();
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  return headers;
}

async function parseErrorDetail(resp: Response): Promise<string> {
  try {
    const body = (await resp.json()) as { detail?: unknown };
    if (typeof body.detail === "string") {
      return body.detail;
    }
    if (Array.isArray(body.detail)) {
      return body.detail
        .map((item) => {
          if (item && typeof item === "object" && "msg" in item) {
            return String((item as { msg: unknown }).msg);
          }
          return JSON.stringify(item);
        })
        .join("; ");
    }
  } catch {
    // Fall back to statusText.
  }
  return resp.statusText || `HTTP ${resp.status}`;
}

async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = authHeaders(
    init?.body !== undefined
      ? { "Content-Type": "application/json" }
      : undefined,
  );
  if (init?.headers) {
    const provided = new Headers(init.headers);
    provided.forEach((value, key) => {
      headers[key] = value;
    });
  }

  const resp = await fetch(path, { ...init, headers });
  if (!resp.ok) {
    const detail = await parseErrorDetail(resp);
    throw new ApiError(resp.status, detail);
  }
  return (await resp.json()) as T;
}

export function buildWsUrl(tokenOverride?: string): string {
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  const base = `${protocol}//${window.location.host}/ws/stream`;
  const token = (tokenOverride ?? getStoredToken()).trim();
  if (!token) {
    return base;
  }
  return `${base}?token=${encodeURIComponent(token)}`;
}

export function getSnapshotFileUrl(snapshotId: string, filename: string): string {
  return `/api/snapshots/${encodeURIComponent(snapshotId)}/${encodeURIComponent(filename)}`;
}

export async function fetchSnapshotBlobUrl(
  snapshotId: string,
  filename: string,
  signal?: AbortSignal,
): Promise<string> {
  const url = getSnapshotFileUrl(snapshotId, filename);
  const resp = await fetch(url, {
    headers: authHeaders(),
    signal,
  });
  if (!resp.ok) {
    const detail = await parseErrorDetail(resp);
    throw new ApiError(resp.status, detail);
  }
  const blob = await resp.blob();
  return URL.createObjectURL(blob);
}

export const apiClient = {
  getStatus: (signal?: AbortSignal): Promise<EngineStatusPayload> =>
    apiFetch<EngineStatusPayload>("/api/status", { signal }),

  getConfig: (): Promise<AppConfig> => apiFetch<AppConfig>("/api/config"),

  updateConfig: (config: AppConfig): Promise<AppConfig> =>
    apiFetch<AppConfig>("/api/config", {
      method: "PUT",
      body: JSON.stringify(config),
    }),

  setRuntimeMode: (mockMode: boolean): Promise<EngineStatusPayload> =>
    apiFetch<EngineStatusPayload>("/api/runtime/mode", {
      method: "POST",
      body: JSON.stringify({ mock_mode: mockMode }),
    }),

  listDailyPresets: (): Promise<DailyPresetsPayload> =>
    apiFetch<DailyPresetsPayload>("/api/daily/presets"),

  saveDailyPreset: (
    presetId: string,
    payload: DailyPresetSaveRequest,
  ): Promise<DailyPresetsPayload> =>
    apiFetch<DailyPresetsPayload>(
      `/api/daily/presets/${encodeURIComponent(presetId)}`,
      {
        method: "PUT",
        body: JSON.stringify(payload),
      },
    ),

  deleteDailyPreset: (presetId: string): Promise<DailyPresetsPayload> =>
    apiFetch<DailyPresetsPayload>(
      `/api/daily/presets/${encodeURIComponent(presetId)}`,
      { method: "DELETE" },
    ),

  setDefaultDailyPreset: (presetId: string): Promise<DailyPresetsPayload> =>
    apiFetch<DailyPresetsPayload>(
      `/api/daily/presets/${encodeURIComponent(presetId)}/default`,
      { method: "POST" },
    ),

  startTask: (req: TaskRequest): Promise<TaskActionResponse> =>
    apiFetch<TaskActionResponse>("/api/tasks/start", {
      method: "POST",
      body: JSON.stringify(req),
    }),

  stopTask: (): Promise<TaskActionResponse> =>
    apiFetch<TaskActionResponse>("/api/tasks/stop", {
      method: "POST",
    }),

  resumeTask: (): Promise<TaskActionResponse> =>
    apiFetch<TaskActionResponse>("/api/tasks/resume", {
      method: "POST",
    }),

  captureVision: (): Promise<VisionCaptureResponse> =>
    apiFetch<VisionCaptureResponse>("/api/vision/capture", {
      method: "POST",
    }),

  saveVisionTemplate: (
    req: TemplateSaveRequest,
  ): Promise<TemplateSaveResponse> =>
    apiFetch<TemplateSaveResponse>("/api/vision/templates", {
      method: "POST",
      body: JSON.stringify(req),
    }),

  listSnapshots: (): Promise<SnapshotEntry[]> =>
    apiFetch<SnapshotEntry[]>("/api/snapshots"),

  getEvents: (limit = 200, signal?: AbortSignal): Promise<EngineEvent[]> =>
    apiFetch<EngineEvent[]>(
      `/api/events?limit=${encodeURIComponent(String(limit))}`,
      { signal },
    ),
};
