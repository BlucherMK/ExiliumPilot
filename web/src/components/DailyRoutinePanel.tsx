import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  CheckCircle2,
  Play,
  Plus,
  Save,
  SlidersHorizontal,
  Square,
  Star,
  Trash2,
} from "lucide-react";

import {
  ApiError,
  apiClient,
  type DailyRoutinePreset,
  type DailyStepConfig,
  type DailyStepKind,
  type DailyStepReport,
  type DailyStepStatus,
  type EngineStatusPayload,
  type ResourceType,
} from "../api/client";
import frontierMapDarkUrl from "../assets/frontier-map-dark.jpg";

interface DailyRoutinePanelProps {
  status: EngineStatusPayload | null;
  onRefreshStatus: () => Promise<void>;
  onOpenSettings: () => void;
}

const STEP_LIBRARY: Array<{
  kind: DailyStepKind;
  defaultLabel: string;
  hint: string;
}> = [
  { kind: "platoon_checkin", defaultLabel: "班组签到与补给", hint: "班组日常签到领补给" },
  { kind: "dispatch_orders", defaultLabel: "每日订单与调度收菜", hint: "一键收取 + 重新派遣" },
  { kind: "shop_free_pack", defaultLabel: "商城每日免费补给", hint: "仅领免费项，防误消费" },
  { kind: "mail_claim", defaultLabel: "邮箱一键领取", hint: "领取全部附件" },
  { kind: "combat_exercise", defaultLabel: "实兵演习日常", hint: "打完设定场次并领补给" },
  { kind: "stamina_spend", defaultLabel: "清体力（补给刷本）", hint: "刷材料或推进养成" },
  { kind: "daily_rewards", defaultLabel: "日常委托与战令领奖", hint: "一键领取活跃奖励" },
  { kind: "custom_action", defaultLabel: "自定义页面点击", hint: "指定页面与点击文字" },
];

const RESOURCE_LABELS: Record<ResourceType, string> = {
  combat_report: "作战报告",
  sardis_gold: "萨狄斯金",
  breakthrough_mat: "突破材料",
  attachment: "武器配件",
};

const STEP_STATUS_META: Record<
  DailyStepStatus,
  { label: string; color: string }
> = {
  PENDING: { label: "待执行", color: "text-ink-light-muted" },
  RUNNING: { label: "执行中", color: "text-tactical-orange" },
  DONE: { label: "已完成", color: "text-status-ok-bright" },
  SKIPPED: { label: "已跳过", color: "text-ink-light-muted" },
  FAILED: { label: "异常", color: "text-status-danger-bright" },
};

function extractDailyReports(
  status: EngineStatusPayload | null,
): DailyStepReport[] {
  const liveRaw = status?.task.progress?.steps;
  const fallbackRaw = status?.task.last_result?.metrics?.steps;
  const raw =
    Array.isArray(liveRaw) && liveRaw.length > 0 ? liveRaw : fallbackRaw;
  if (!Array.isArray(raw)) return [];
  return raw.filter((item): item is DailyStepReport => {
    return (
      typeof item === "object" &&
      item !== null &&
      "step_id" in item &&
      "status" in item
    );
  });
}

export function DailyRoutinePanel({
  status,
  onRefreshStatus,
  onOpenSettings,
}: DailyRoutinePanelProps) {
  const [presets, setPresets] = useState<DailyRoutinePreset[]>([]);
  const [defaultPresetId, setDefaultPresetId] = useState("default_daily");
  const [selectedPresetId, setSelectedPresetId] = useState("default_daily");

  // Draft editing state for the active preset
  const [draftName, setDraftName] = useState("默认每日一条龙");
  const [draftContinueOnErr, setDraftContinueOnErr] = useState(true);
  const [draftSteps, setDraftSteps] = useState<DailyStepConfig[]>([]);
  const [dirty, setDirty] = useState(false);

  const [addKind, setAddKind] = useState<DailyStepKind>("custom_action");
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{
    kind: "ok" | "error";
    text: string;
  } | null>(null);

  const isReadonly = status?.security.lan_readonly ?? false;
  const taskStatus = status?.task.status ?? "IDLE";
  const isRunning = taskStatus === "RUNNING" || taskStatus === "STOPPING";

  const applyPresetToDraft = useCallback((preset: DailyRoutinePreset) => {
    setSelectedPresetId(preset.id);
    setDraftName(preset.name);
    setDraftContinueOnErr(preset.continue_on_step_error);
    setDraftSteps(preset.steps.map((s) => ({ ...s })));
    setDirty(false);
  }, []);

  const loadPresets = useCallback(
    async (preferId?: string) => {
      try {
        const data = await apiClient.listDailyPresets();
        setPresets(data.presets);
        setDefaultPresetId(data.default_preset_id);
        const targetId = preferId ?? data.default_preset_id;
        const found =
          data.presets.find((p) => p.id === targetId) ?? data.presets[0];
        if (found) {
          applyPresetToDraft(found);
        }
      } catch (err) {
        setFeedback({
          kind: "error",
          text: err instanceof Error ? err.message : "加载一条龙方案失败",
        });
      }
    },
    [applyPresetToDraft],
  );

  useEffect(() => {
    void loadPresets();
  }, [loadPresets]);

  const currentPreset = useMemo(
    () => presets.find((p) => p.id === selectedPresetId) ?? null,
    [presets, selectedPresetId],
  );

  const stepReports = extractDailyReports(status);
  const enabledCount = draftSteps.filter((s) => s.enabled).length;

  const updateStep = (index: number, patch: Partial<DailyStepConfig>) => {
    setDraftSteps((prev) =>
      prev.map((item, i) => (i === index ? { ...item, ...patch } : item)),
    );
    setDirty(true);
  };

  const moveStep = (index: number, dir: -1 | 1) => {
    setDraftSteps((prev) => {
      const target = index + dir;
      if (target < 0 || target >= prev.length) return prev;
      const copy = [...prev];
      const [item] = copy.splice(index, 1);
      copy.splice(target, 0, item);
      return copy;
    });
    setDirty(true);
  };

  const removeStep = (index: number) => {
    setDraftSteps((prev) => prev.filter((_, i) => i !== index));
    setDirty(true);
  };

  const handleAddStep = () => {
    const spec =
      STEP_LIBRARY.find((x) => x.kind === addKind) ?? STEP_LIBRARY[0];
    const uid = `step_${Date.now().toString(36)}_${Math.floor(Math.random() * 1000)}`;
    const next: DailyStepConfig = {
      id: uid,
      kind: spec.kind,
      label: spec.defaultLabel,
      enabled: true,
      exercise_runs: spec.kind === "combat_exercise" ? 1 : undefined,
      stamina_mode: spec.kind === "stamina_spend" ? "supply" : undefined,
      supply:
        spec.kind === "stamina_spend"
          ? {
              kind: "supply",
              resource_type: "combat_report",
              sub_category: null,
              stage_tier: "highest",
              run_mode: "sweep_preferred",
              target_runs: 3,
              entry_mode: "supply_hub",
            }
          : undefined,
      target_page: spec.kind === "custom_action" ? "lobby" : undefined,
      click_keywords: spec.kind === "custom_action" ? ["一键领取"] : undefined,
    };
    setDraftSteps((prev) => [...prev, next]);
    setDirty(true);
  };

  const handleCreateCustomPreset = async () => {
    if (isReadonly || busy) return;
    const newId = `custom_${Date.now().toString(36)}`;
    const baseSteps =
      draftSteps.length > 0
        ? draftSteps
        : [
            {
              id: "step_mail",
              kind: "mail_claim" as const,
              label: "邮箱一键领取",
              enabled: true,
            },
          ];
    setBusy(true);
    setFeedback(null);
    try {
      const res = await apiClient.saveDailyPreset(newId, {
        name: `自定义一条龙 ${presets.length}`,
        description: "自定义日常步骤组合",
        continue_on_step_error: draftContinueOnErr,
        steps: baseSteps,
        set_as_default: false,
      });
      setPresets(res.presets);
      setDefaultPresetId(res.default_preset_id);
      const created = res.presets.find((p) => p.id === newId);
      if (created) applyPresetToDraft(created);
      setFeedback({ kind: "ok", text: "已新建自定义一条龙方案，可自由调整步骤后保存" });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof ApiError ? err.detail : "新建方案失败",
      });
    } finally {
      setBusy(false);
    }
  };

  const handleSavePreset = async (asDefault = false) => {
    if (isReadonly || busy || draftSteps.length === 0) return;
    const trimmedName = draftName.trim();
    if (!trimmedName) {
      setFeedback({ kind: "error", text: "方案名称不能为空" });
      return;
    }
    setBusy(true);
    setFeedback(null);
    try {
      const res = await apiClient.saveDailyPreset(selectedPresetId, {
        name: trimmedName,
        description: currentPreset?.description ?? "",
        continue_on_step_error: draftContinueOnErr,
        steps: draftSteps,
        set_as_default: asDefault,
      });
      setPresets(res.presets);
      setDefaultPresetId(res.default_preset_id);
      const updated = res.presets.find((p) => p.id === selectedPresetId);
      if (updated) applyPresetToDraft(updated);
      setFeedback({
        kind: "ok",
        text: asDefault ? "已保存并设为默认方案" : "方案修改已保存到本地",
      });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof ApiError ? err.detail : "保存方案失败",
      });
    } finally {
      setBusy(false);
    }
  };

  const handleSetDefault = async () => {
    if (isReadonly || busy) return;
    if (dirty) {
      await handleSavePreset(true);
      return;
    }
    setBusy(true);
    setFeedback(null);
    try {
      const res = await apiClient.setDefaultDailyPreset(selectedPresetId);
      setPresets(res.presets);
      setDefaultPresetId(res.default_preset_id);
      setFeedback({ kind: "ok", text: `已将「${draftName}」设为默认方案` });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof ApiError ? err.detail : "设置默认失败",
      });
    } finally {
      setBusy(false);
    }
  };

  const handleDeletePreset = async () => {
    if (isReadonly || busy || !currentPreset || currentPreset.builtin) return;
    setBusy(true);
    setFeedback(null);
    try {
      const res = await apiClient.deleteDailyPreset(selectedPresetId);
      setPresets(res.presets);
      setDefaultPresetId(res.default_preset_id);
      const next =
        res.presets.find((p) => p.id === res.default_preset_id) ??
        res.presets[0];
      if (next) applyPresetToDraft(next);
      setFeedback({ kind: "ok", text: "已删除自定义方案" });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof ApiError ? err.detail : "删除方案失败",
      });
    } finally {
      setBusy(false);
    }
  };

  const handleLaunchDaily = async () => {
    if (isReadonly || isRunning || busy || enabledCount === 0) return;
    setBusy(true);
    setFeedback(null);
    try {
      await apiClient.startTask({
        kind: "daily_routine",
        preset_id: selectedPresetId,
        preset_name: draftName.trim() || "每日一条龙",
        continue_on_step_error: draftContinueOnErr,
        steps: draftSteps,
      });
      setFeedback({
        kind: "ok",
        text: `已启动「${draftName.trim() || "每日一条龙"}」（共 ${enabledCount} 项启用步骤）`,
      });
      await onRefreshStatus();
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof ApiError ? err.detail : "启动一条龙失败",
      });
    } finally {
      setBusy(false);
    }
  };

  const handleStopOrResume = async (action: "stop" | "resume") => {
    if (isReadonly || busy) return;
    setBusy(true);
    setFeedback(null);
    try {
      if (action === "stop") await apiClient.stopTask();
      else await apiClient.resumeTask();
      await onRefreshStatus();
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : "操作失败",
      });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* Deconstructivist Asymmetric Page Header */}
      <header className="flex flex-wrap items-end justify-between gap-4 border-b-2 border-bg-black pb-4">
        <div>
          <h1 className="decon-heading-wrap text-2xl font-black tracking-tight text-ink-dark sm:text-3xl">
            每日一条龙
          </h1>
          <p className="mt-1 text-sm text-ink-body">
            默认 7 步标准日常开箱即用，也可自由增减步骤并保存多套自定义方案。
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <button
            type="button"
            disabled={isReadonly || busy}
            onClick={() => void handleCreateCustomPreset()}
            className="decon-btn-white inline-flex min-h-[38px] items-center gap-1.5 px-3.5 py-1.5 text-[13px] font-bold decon-transition disabled:opacity-45"
          >
            <Plus className="h-4 w-4" />
            新建方案
          </button>

          <button
            type="button"
            onClick={onOpenSettings}
            className="decon-btn-black inline-flex min-h-[38px] items-center gap-1.5 px-3.5 py-1.5 text-[13px] font-bold decon-transition"
          >
            <SlidersHorizontal className="h-4 w-4" />
            分辨率与保护设置
          </button>
        </div>
      </header>

      {feedback && (
        <div
          className={`rounded-lg border-2 px-4 py-2.5 text-sm font-medium backdrop-blur-sm ${
            feedback.kind === "ok"
              ? "border-bg-black bg-bg-white/92 text-ink-dark shadow-[4px_4px_0_#16a34a]"
              : "border-status-danger bg-red-50/95 text-status-danger shadow-[4px_4px_0_#dc2626]"
          }`}
        >
          {feedback.text}
        </div>
      )}

      {/* Deconstructivist 7:5 Asymmetric Split (White Main Checklist x Black Offset Expedition Monolith) */}
      <div className="grid grid-cols-1 items-start gap-7 xl:grid-cols-12">
        {/* Left 7-col Pure-White Checklist Card */}
        <section className="decon-card xl:col-span-7">
          {/* Stark Black Preset Switcher Strip */}
          <div className="flex flex-wrap items-center justify-between gap-2 bg-bg-black px-4 py-3 text-ink-light">
            <div className="flex flex-wrap items-center gap-1.5">
              {presets.map((preset) => {
                const selected = preset.id === selectedPresetId;
                const isDefault = preset.id === defaultPresetId;
                return (
                  <button
                    key={preset.id}
                    type="button"
                    onClick={() => applyPresetToDraft(preset)}
                    className={`inline-flex min-h-[34px] items-center gap-1.5 rounded-md px-3 py-1 text-[13px] font-bold decon-transition ${
                      selected
                        ? "bg-tactical-orange text-ink-dark"
                        : "bg-bg-charcoal text-ink-light/85 hover:bg-bg-graphite hover:text-ink-light"
                    }`}
                  >
                    {isDefault && (
                      <Star className="h-3.5 w-3.5 fill-current" />
                    )}
                    <span>{preset.name}</span>
                  </button>
                );
              })}
            </div>

            <div className="flex items-center gap-1.5">
              {selectedPresetId !== defaultPresetId && (
                <button
                  type="button"
                  disabled={isReadonly || busy}
                  onClick={() => void handleSetDefault()}
                  className="rounded-md border border-white/25 bg-bg-charcoal px-2.5 py-1 text-[13px] font-semibold text-ink-light decon-transition hover:border-tactical-orange hover:text-tactical-orange disabled:opacity-45"
                >
                  设为默认
                </button>
              )}
              {currentPreset && !currentPreset.builtin && (
                <button
                  type="button"
                  aria-label="删除方案"
                  disabled={isReadonly || busy}
                  onClick={() => void handleDeletePreset()}
                  className="inline-flex h-8 w-8 items-center justify-center rounded-md border border-status-danger/60 text-status-danger-bright decon-transition hover:bg-status-danger hover:text-white disabled:opacity-40"
                >
                  <Trash2 className="h-4 w-4" />
                </button>
              )}
            </div>
          </div>

          {/* Preset Name & Save Row */}
          <div className="flex flex-wrap items-center justify-between gap-3 border-b-2 border-bg-black bg-bg-paper px-5 py-3">
            <label className="flex min-w-0 flex-1 items-center gap-2.5">
              <span className="shrink-0 text-[13px] font-bold text-ink-dark">
                方案名
              </span>
              <input
                type="text"
                value={draftName}
                disabled={isReadonly}
                onChange={(e) => {
                  setDraftName(e.target.value);
                  setDirty(true);
                }}
                className="min-w-0 flex-1 rounded-lg border-2 border-bg-black bg-bg-white px-3 py-1.5 text-sm font-semibold text-ink-dark focus:border-micro-blue focus:outline-none disabled:opacity-50"
              />
            </label>

            <button
              type="button"
              disabled={isReadonly || busy || !dirty || draftSteps.length === 0}
              onClick={() => void handleSavePreset(false)}
              className="decon-btn-black inline-flex min-h-[36px] items-center gap-1.5 px-3.5 py-1.5 text-[13px] font-bold decon-transition disabled:opacity-35"
            >
              <Save className="h-3.5 w-3.5" />
              保存方案
            </button>
          </div>

          {/* Step Checklist Rows */}
          <div className="divide-y divide-rule-soft">
            {draftSteps.length === 0 ? (
              <div className="px-5 py-10 text-center text-sm text-ink-muted">
                当前方案没有步骤，请在下方添加至少一个日常步骤。
              </div>
            ) : (
              draftSteps.map((step, idx) => (
                <div
                  key={`${step.id}-${idx}`}
                  className={`flex flex-col gap-2.5 px-5 py-3.5 sm:flex-row sm:items-center sm:justify-between ${
                    step.enabled ? "bg-bg-white" : "bg-bg-paper/60 opacity-65"
                  }`}
                >
                  <div className="flex min-w-0 flex-1 items-start gap-3">
                    <input
                      type="checkbox"
                      aria-label={`启用 ${step.label}`}
                      checked={step.enabled}
                      disabled={isReadonly}
                      onChange={(e) =>
                        updateStep(idx, { enabled: e.target.checked })
                      }
                      className="mt-1 h-4 w-4 shrink-0 accent-tactical-orange"
                    />

                    <span className="mt-0.5 w-6 shrink-0 font-mono text-[13px] font-bold text-ink-muted tabular-nums">
                      {String(idx + 1).padStart(2, "0")}
                    </span>

                    <div className="min-w-0 flex-1 space-y-1.5">
                      <input
                        type="text"
                        value={step.label}
                        disabled={isReadonly}
                        onChange={(e) =>
                          updateStep(idx, { label: e.target.value })
                        }
                        className="w-full border-b border-transparent bg-transparent text-sm font-bold text-ink-dark focus:border-bg-black focus:outline-none"
                      />

                      {/* Step-specific inline plain controls */}
                      {step.kind === "combat_exercise" && (
                        <div className="flex items-center gap-2 text-[13px] text-ink-muted">
                          <span>演习场次</span>
                          <input
                            type="number"
                            min={1}
                            max={5}
                            value={step.exercise_runs ?? 1}
                            disabled={isReadonly}
                            onChange={(e) =>
                              updateStep(idx, {
                                exercise_runs: Math.min(
                                  5,
                                  Math.max(1, Number.parseInt(e.target.value, 10) || 1),
                                ),
                              })
                            }
                            className="w-16 rounded-md border border-bg-black bg-bg-paper px-2 py-0.5 font-mono text-[13px] font-bold text-ink-dark"
                          />
                        </div>
                      )}

                      {step.kind === "stamina_spend" && (
                        <div className="flex flex-wrap items-center gap-2 text-[13px] text-ink-muted">
                          <select
                            value={step.supply?.resource_type ?? "combat_report"}
                            disabled={isReadonly}
                            onChange={(e) =>
                              updateStep(idx, {
                                stamina_mode: "supply",
                                supply: {
                                  kind: "supply",
                                  resource_type: e.target.value as ResourceType,
                                  sub_category: null,
                                  stage_tier: "highest",
                                  run_mode: step.supply?.run_mode ?? "sweep_preferred",
                                  target_runs: step.supply?.target_runs ?? 3,
                                  entry_mode: "supply_hub",
                                },
                              })
                            }
                            className="rounded-md border border-bg-black bg-bg-paper px-2 py-0.5 text-[13px] text-ink-dark"
                          >
                            {(Object.keys(RESOURCE_LABELS) as ResourceType[]).map(
                              (rt) => (
                                <option key={rt} value={rt}>
                                  {RESOURCE_LABELS[rt]}
                                </option>
                              ),
                            )}
                          </select>
                          <span>次数</span>
                          <input
                            type="number"
                            min={1}
                            max={20}
                            value={step.supply?.target_runs ?? 3}
                            disabled={isReadonly}
                            onChange={(e) =>
                              updateStep(idx, {
                                stamina_mode: "supply",
                                supply: {
                                  kind: "supply",
                                  resource_type:
                                    step.supply?.resource_type ?? "combat_report",
                                  sub_category: null,
                                  stage_tier: "highest",
                                  run_mode: step.supply?.run_mode ?? "sweep_preferred",
                                  target_runs: Math.max(
                                    1,
                                    Number.parseInt(e.target.value, 10) || 1,
                                  ),
                                  entry_mode: "supply_hub",
                                },
                              })
                            }
                            className="w-16 rounded-md border border-bg-black bg-bg-paper px-2 py-0.5 font-mono text-[13px] font-bold text-ink-dark"
                          />
                        </div>
                      )}

                      {step.kind === "custom_action" && (
                        <div className="flex flex-wrap items-center gap-2 text-[13px]">
                          <input
                            type="text"
                            value={step.target_page ?? ""}
                            placeholder="目标页 ID（如 mail_box）"
                            disabled={isReadonly}
                            onChange={(e) =>
                              updateStep(idx, { target_page: e.target.value })
                            }
                            className="w-40 rounded-md border border-bg-black bg-bg-paper px-2 py-0.5 font-mono text-[13px] text-ink-dark"
                          />
                          <input
                            type="text"
                            value={(step.click_keywords ?? []).join(",")}
                            placeholder="点击文字（逗号分隔）"
                            disabled={isReadonly}
                            onChange={(e) =>
                              updateStep(idx, {
                                click_keywords: e.target.value
                                  .split(/[,，]/)
                                  .map((s) => s.trim())
                                  .filter(Boolean),
                              })
                            }
                            className="min-w-40 flex-1 rounded-md border border-bg-black bg-bg-paper px-2 py-0.5 text-[13px] text-ink-dark"
                          />
                        </div>
                      )}
                    </div>
                  </div>

                  {/* Step Reorder & Delete Controls (40x40 mobile touch target) */}
                  <div className="flex shrink-0 items-center justify-end gap-1">
                    <button
                      type="button"
                      aria-label="上移步骤"
                      disabled={isReadonly || idx === 0}
                      onClick={() => moveStep(idx, -1)}
                      className="inline-flex h-10 w-10 items-center justify-center rounded-md border border-rule-soft bg-bg-paper text-ink-dark decon-transition hover:border-bg-black hover:bg-bg-black hover:text-ink-light sm:h-8 sm:w-8 disabled:opacity-30"
                    >
                      <ArrowUp className="h-4 w-4 sm:h-3.5 sm:w-3.5" />
                    </button>
                    <button
                      type="button"
                      aria-label="下移步骤"
                      disabled={isReadonly || idx === draftSteps.length - 1}
                      onClick={() => moveStep(idx, 1)}
                      className="inline-flex h-10 w-10 items-center justify-center rounded-md border border-rule-soft bg-bg-paper text-ink-dark decon-transition hover:border-bg-black hover:bg-bg-black hover:text-ink-light sm:h-8 sm:w-8 disabled:opacity-30"
                    >
                      <ArrowDown className="h-4 w-4 sm:h-3.5 sm:w-3.5" />
                    </button>
                    <button
                      type="button"
                      aria-label="删除步骤"
                      disabled={isReadonly || draftSteps.length <= 1}
                      onClick={() => removeStep(idx)}
                      className="inline-flex h-10 w-10 items-center justify-center rounded-md border border-status-danger/40 text-status-danger decon-transition hover:bg-status-danger hover:text-white sm:h-8 sm:w-8 disabled:opacity-30"
                    >
                      <Trash2 className="h-4 w-4 sm:h-3.5 sm:w-3.5" />
                    </button>
                  </div>
                </div>
              ))
            )}
          </div>

          {/* Add Custom Step Strip */}
          <div className="flex flex-wrap items-center gap-2.5 border-t border-rule-soft bg-bg-paper/70 px-5 py-3">
            <select
              aria-label="选择要添加的步骤类型"
              value={addKind}
              disabled={isReadonly}
              onChange={(e) => setAddKind(e.target.value as DailyStepKind)}
              className="min-w-44 flex-1 rounded-lg border-2 border-bg-black bg-bg-white px-3 py-1.5 text-[13px] font-medium text-ink-dark focus:border-micro-blue focus:outline-none"
            >
              {STEP_LIBRARY.map((item) => (
                <option key={item.kind} value={item.kind}>
                  {item.defaultLabel} ({item.hint})
                </option>
              ))}
            </select>
            <button
              type="button"
              disabled={isReadonly}
              onClick={handleAddStep}
              className="decon-btn-white inline-flex min-h-[36px] items-center gap-1.5 px-3.5 py-1.5 text-[13px] font-bold decon-transition disabled:opacity-40"
            >
              <Plus className="h-4 w-4" />
              添加步骤
            </button>
          </div>

          {/* Stark Launch Bar */}
          <div className="flex flex-wrap items-center justify-between gap-4 border-t-2 border-bg-black bg-bg-paper px-5 py-4">
            <label className="inline-flex cursor-pointer items-center gap-2 text-[13px] font-medium text-ink-dark">
              <input
                type="checkbox"
                checked={draftContinueOnErr}
                disabled={isReadonly}
                onChange={(e) => {
                  setDraftContinueOnErr(e.target.checked);
                  setDirty(true);
                }}
                className="h-4 w-4 accent-tactical-orange"
              />
              <span>单步异常时跳过继续下一步</span>
            </label>

            <div className="flex items-center gap-2.5">
              {taskStatus === "PAUSED_NEEDS_INTERVENTION" && (
                <button
                  type="button"
                  disabled={isReadonly || busy}
                  onClick={() => void handleStopOrResume("resume")}
                  className="decon-btn-black inline-flex min-h-[42px] items-center gap-2 px-4 py-2 text-sm font-bold decon-transition disabled:opacity-45"
                >
                  <Play className="h-4 w-4" />
                  恢复运行
                </button>
              )}

              {isRunning ? (
                <button
                  type="button"
                  disabled={isReadonly || busy}
                  onClick={() => void handleStopOrResume("stop")}
                  className="inline-flex min-h-[44px] items-center gap-2 rounded-lg border-2 border-bg-black bg-status-danger px-6 py-2.5 text-sm font-bold text-white shadow-[4px_4px_0_#0d0e11] decon-transition hover:bg-status-danger-bright disabled:opacity-45"
                >
                  <Square className="h-4 w-4" />
                  停止当前任务
                </button>
              ) : (
                <button
                  type="button"
                  disabled={isReadonly || busy || enabledCount === 0}
                  onClick={() => void handleLaunchDaily()}
                  className="decon-btn-orange inline-flex min-h-[44px] items-center gap-2 px-7 py-2.5 text-sm font-black decon-transition disabled:cursor-not-allowed"
                >
                  <Play className="h-4 w-4 fill-current" />
                  启动一条龙 ({enabledCount})
                </button>
              )}
            </div>
          </div>
        </section>

        {/* Right 5-col Stark Carbon-Black Offset Monolith (Boundary Push Map + Live Feed) */}
        <aside className="decon-monolith overflow-hidden xl:col-span-5 xl:mt-6">
          {/* Sliced Boundary Push Tactical Expedition Map Plate */}
          <div className="decon-map-cut relative h-44 overflow-hidden bg-bg-charcoal">
            <img
              src={frontierMapDarkUrl}
              alt=""
              aria-hidden="true"
              className="h-full w-full object-cover object-center opacity-85"
            />
            <div
              aria-hidden="true"
              className="pointer-events-none absolute inset-0 bg-gradient-to-t from-bg-black via-bg-black/35 to-transparent"
            />
            <div className="absolute inset-x-0 bottom-0 flex items-end justify-between px-5 pb-4">
              <div>
                <h2 className="text-lg font-black tracking-tight text-ink-light">
                  今日执行进度
                </h2>
                <p className="mt-0.5 font-mono text-[13px] text-tactical-orange">
                  {draftName}
                </p>
              </div>
              <span className="font-mono text-[13px] font-bold tabular-nums text-ink-light/85">
                {enabledCount} / {draftSteps.length} 项
              </span>
            </div>
          </div>

          {/* Plain Step-by-Step Progress List */}
          <div className="p-5">
            {stepReports.length === 0 ? (
              <div className="space-y-3 py-6">
                <p className="text-sm text-ink-light-muted">
                  点击左侧「启动一条龙」后，这里会逐项显示每一步的完成情况与耗时。
                </p>
                {status?.task.last_result && (
                  <div className="rounded-r-lg border-l-4 border-tactical-orange bg-bg-charcoal px-3.5 py-2.5 text-[13px] text-ink-light">
                    上次结果：{status.task.last_result.summary}
                  </div>
                )}
              </div>
            ) : (
              <ul className="divide-y divide-white/12">
                {stepReports.map((rep, idx) => {
                  const meta =
                    rep.status === "RUNNING" && !isRunning
                      ? { label: "已中止", color: "text-status-danger-bright" }
                      : STEP_STATUS_META[rep.status] ?? STEP_STATUS_META.PENDING;
                  return (
                    <li
                      key={`${rep.step_id}-${idx}`}
                      className="flex items-start justify-between gap-3 py-3"
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          {rep.status === "RUNNING" && isRunning && (
                            <span
                              className="h-2 w-2 shrink-0 rounded-full bg-micro-blue"
                              aria-hidden="true"
                            />
                          )}
                          <span className="truncate text-sm font-semibold text-ink-light">
                            {rep.label}
                          </span>
                        </div>
                        {rep.summary && (
                          <p className="mt-0.5 text-[13px] text-ink-light-muted">
                            {rep.summary}
                          </p>
                        )}
                      </div>
                      <div className="shrink-0 text-right font-mono text-[13px] tabular-nums">
                        <div className={`font-bold ${meta.color}`}>
                          {meta.label}
                        </div>
                        {rep.elapsed_sec > 0 && (
                          <div className="text-ink-light-muted">
                            {rep.elapsed_sec.toFixed(1)}s
                          </div>
                        )}
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}

            {status?.task.last_result && stepReports.length > 0 && (
              <div className="mt-4 flex items-start gap-2.5 border-t border-white/15 pt-4 text-[13px] text-ink-light">
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-tactical-orange" />
                <span>{status.task.last_result.summary}</span>
              </div>
            )}
          </div>
        </aside>
      </div>
    </div>
  );
}
