import type { ExecutionMode, ModelOption, ModelProfiles, ProviderInfo } from "./types";

export const ORCHESTRATOR_MODE_LABELS: Record<ExecutionMode, string> = {
  eco: "Eco",
  standard: "Padrão",
  power: "Máximo",
};

const EFFORT_LABELS: Record<string, string> = {
  none: "Nenhum",
  minimal: "Minimal",
  low: "Low",
  medium: "Medium",
  high: "High",
  xhigh: "Extra High",
  max: "Max",
  ultra: "Ultra",
};

const DEFAULT_EFFORTS = ["low", "medium", "high", "xhigh", "max"];

export function effortLabel(effort: string) {
  return EFFORT_LABELS[effort] ?? effort;
}

export function findModel(models: ModelOption[], id: string) {
  return models.find((option) =>
    option.id === id || Object.values(option.effort_models ?? {}).includes(id)
  );
}

export function reasoningOptions(provider?: ProviderInfo, model?: ModelOption) {
  return model?.supported_efforts ?? provider?.supported_efforts ?? DEFAULT_EFFORTS;
}

export function selectedEffort(levels: string[], model?: ModelOption, effort = "", id = "") {
  if (levels.includes(effort)) return effort;
  const variantLevel = levels.find((level) => model?.effort_models?.[level] === id);
  const fallback = model?.default_effort;
  return variantLevel ?? (fallback && levels.includes(fallback) ? fallback : levels[0] ?? "");
}

export function modelChoice(option: ModelOption, effort: string) {
  return { model: option.effort_models?.[effort] ?? option.id, effort };
}

export function preferredChatModel(provider: ProviderInfo | undefined, modelId?: string) {
  if (!provider || !modelId) return undefined;
  const option = findModel(provider.available_models ?? [], modelId);
  if (!option) return undefined;
  return modelChoice(option, selectedEffort(reasoningOptions(provider, option), option, "", modelId));
}

export function profileForMode(provider: ProviderInfo, mode: ExecutionMode, profiles: ModelProfiles) {
  return { ...provider.profiles?.[mode], ...profiles[provider.provider]?.[mode] };
}
