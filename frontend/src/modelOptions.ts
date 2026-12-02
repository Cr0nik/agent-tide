import type {
  ChatPermissionMode,
  ExecutionMode,
  ModelOption,
  ModelProfiles,
  ProfileChoice,
  ProviderInfo,
} from "./types";

export const ORCHESTRATOR_MODE_LABELS: Record<ExecutionMode, string> = {
  eco: "Eco",
  standard: "Padrão",
  power: "Máximo",
};

export const PERMISSION_MODE_LABELS: Record<ChatPermissionMode, string> = {
  review: "Revisão",
  default: "Padrão",
  auto: "Auto",
  turbo: "Acesso livre",
};

export const DEFAULT_SPEED = { id: "default", label: "Padrão", description: "" };

const SPEED_TIER_LABELS: Record<string, string> = {
  default: "Padrão",
  priority: "Fast",
  fast: "Fast",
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
  const raw = { ...provider.profiles?.[mode], ...profiles[provider.provider]?.[mode] };
  const catalog = provider.available_models ?? [];
  if (catalog.length === 0) return raw;
  const fallback = catalog[0];
  const normalize = (choice?: ProfileChoice): ProfileChoice | undefined => {
    if (!choice) return choice;
    const option = findModel(catalog, choice.model) ?? fallback;
    return modelChoice(
      option,
      selectedEffort(reasoningOptions(provider, option), option, choice.effort, choice.model)
    );
  };
  return {
    ...raw,
    ...(raw.planner ? { planner: normalize(raw.planner) } : {}),
    ...(raw.executor ? { executor: normalize(raw.executor) } : {}),
    ...(raw.escalation ? { escalation: normalize(raw.escalation) } : {}),
  };
}

export function resolveSpeedOptions(model?: ModelOption, serviceTier = "") {
  const modelSpeeds = model?.service_tiers ?? [];
  const options = modelSpeeds.some((tier) => tier.id === DEFAULT_SPEED.id)
    ? modelSpeeds
    : [DEFAULT_SPEED, ...modelSpeeds];
  const active =
    options.find((tier) => tier.id === serviceTier) ??
    options.find((tier) => tier.id === model?.default_service_tier) ??
    DEFAULT_SPEED;
  return {
    options,
    active,
    isCustom: options.length > 1 && active.id !== DEFAULT_SPEED.id,
  };
}

export function speedTierLabel(serviceTier: string, model?: ModelOption): string {
  const match = model?.service_tiers?.find((tier) => tier.id === serviceTier);
  return match?.label ?? SPEED_TIER_LABELS[serviceTier] ?? serviceTier;
}
