import { useState } from "react";
import { Reorder, motion } from "framer-motion";
import {
  Check,
  FolderOpen,
  GripVertical,
  ShieldCheck,
  Sparkles,
  Zap,
} from "lucide-react";
import type {
  ExecutionMode,
  OrchestratorSettings,
  ProfileChoice,
  ProfileRole,
  ProviderInfo,
} from "../types";
import { ORCHESTRATOR_MODE_LABELS, findModel, modelChoice, profileForMode, reasoningOptions, selectedEffort } from "../modelOptions";
import { ReasoningSlider } from "./ui/ReasoningSlider";
import { ToggleSwitch } from "./ui/ToggleSwitch";

const CALM_SPRING = { type: "spring" as const, stiffness: 130, damping: 24, mass: 0.9 };

interface OrchestratorSettingsViewProps {
  providers: ProviderInfo[];
  settings: OrchestratorSettings;
  onUpdateSettings: (patch: Partial<OrchestratorSettings>) => Promise<void>;
  onReorder: (nextOrder: string[]) => Promise<void>;
  onInspectSubscription: (providerId: string) => void;
}

const MODE_CARDS: Array<{
  id: ExecutionMode;
  tagline: string;
}> = [
  {
    id: "power",
    tagline: "Máxima qualidade para tarefas críticas",
  },
  {
    id: "standard",
    tagline: "Equilíbrio entre inteligência e cota semanal",
  },
  {
    id: "eco",
    tagline: "Máxima economia de cota",
  },
];

const PROFILE_ROLES: { id: ProfileRole; label: string }[] = [
  { id: "planner", label: "Planejador" },
  { id: "executor", label: "Executor" },
  { id: "escalation", label: "Escalação" },
];

export function OrchestratorSettingsView({
  providers,
  settings,
  onUpdateSettings,
  onReorder,
  onInspectSubscription,
}: OrchestratorSettingsViewProps) {
  const [providerId, setProviderId] = useState("");
  const profileProvider = providers.find((provider) => provider.provider === providerId) ?? providers[0];
  const profile = profileProvider && profileForMode(profileProvider, settings.mode, settings.model_profiles);
  const models = profileProvider?.available_models ?? [];

  const saveChoice = (role: ProfileRole, choice: ProfileChoice) => onUpdateSettings({
    model_profiles: { [profileProvider.provider]: { [settings.mode]: { [role]: choice } } },
  });

  return (
    <div className="relative z-10 flex h-screen flex-1 flex-col overflow-y-auto">
      <div className="mx-auto w-full max-w-4xl px-6 py-8 space-y-8">
        {/* Header */}
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-slate-50">
            Configuração do Orquestrador
          </h1>
          <p className="mt-1 text-sm text-slate-400">
            Defina uma única vez a ordem de failover e o perfil de modelos. Depois, ative o switch{" "}
            <span className="text-tide-glacial font-medium">Orquestrador</span> dentro de qualquer conversa.
          </p>
        </div>

        {/* Card 1: Ordem de Failover */}
        <section className="tide-panel rounded-2xl p-6 space-y-4">
          <div className="flex items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-slate-100">
                1. Ordem de Failover das Assinaturas
              </h2>
              <p className="text-xs text-slate-400 mt-0.5">
                Arraste para priorizar. Se a cota da primeira assinatura acabar (429), o Agent Tide
                salva o trabalho em <code className="font-mono text-tide-light">git stash</code> e continua na próxima.
              </p>
            </div>
          </div>

          <Reorder.Group
            axis="x"
            values={providers.map((p) => p.provider)}
            onReorder={(next) => void onReorder(next)}
            className="grid grid-cols-1 gap-3 md:grid-cols-3"
          >
            {providers.map((p, idx) => {
              const ecoActive = Object.values(p.economy).filter((v) => v === "active").length;
              return (
                <Reorder.Item
                  key={p.provider}
                  value={p.provider}
                  transition={CALM_SPRING}
                  whileDrag={{ scale: 1.02 }}
                  className="list-none"
                >
                  <motion.div
                    layout
                    transition={CALM_SPRING}
                    onClick={() => onInspectSubscription(p.provider)}
                    role="button"
                    tabIndex={0}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") onInspectSubscription(p.provider);
                    }}
                    className="group cursor-pointer rounded-2xl border border-tide-light/12 bg-elevated/70 p-4 hover:border-tide-light/30 hover:bg-elevated transition-colors"
                  >
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-2">
                        <GripVertical className="h-4 w-4 text-slate-500 group-hover:text-tide-light cursor-grab" />
                        <span className="font-mono text-xs text-slate-500">0{idx + 1}</span>
                        <span className="text-sm font-semibold text-slate-100">
                          {p.display_name}
                        </span>
                      </div>
                      <span
                        className={`h-2.5 w-2.5 rounded-full ${
                          p.authenticated
                            ? "bg-tide-ready shadow-[0_0_8px_#5EEAD4]"
                            : "bg-tide-amber"
                        }`}
                      />
                    </div>

                    <div className="mt-3 flex items-center justify-between text-[11px]">
                      <span className={p.authenticated && p.status !== "cooldown" ? "text-tide-ready" : "text-tide-amber"}>
                        {p.status === "cooldown"
                          ? p.remaining_seconds > 0
                            ? `Em cooldown (${
                                p.remaining_seconds >= 3600
                                  ? `${Math.floor(p.remaining_seconds / 3600)}h ${Math.floor((p.remaining_seconds % 3600) / 60)}m`
                                  : p.remaining_seconds >= 60
                                  ? `${Math.floor(p.remaining_seconds / 60)}m`
                                  : "<1m"
                              })`
                            : "Em cooldown"
                          : p.usage?.quota?.primary_percent_remaining != null
                          ? `${Math.round(p.usage.quota.primary_percent_remaining)}% livre${
                              p.usage.quota.stale ? " (cache)" : ""
                            }`
                          : p.authenticated
                          ? "OAuth conectado"
                          : "Aguardando login"}
                      </span>
                      <span className="inline-flex items-center gap-1 text-slate-400">
                        <ShieldCheck className="h-3.5 w-3.5 text-tide-light" />
                        {ecoActive}/{Object.keys(p.economy).length}
                      </span>
                    </div>
                    {p.usage?.quota?.primary_percent_remaining != null && (() => {
                      const qWins = (p.usage?.quota?.windows ?? []).filter(
                        (w) => w.group === "primary" || w.kind === "session" || w.kind === "weekly"
                      );
                      const w5 = qWins.find((w) => w.kind === "session" && w.group !== "secondary");
                      const w7 = qWins.find((w) => w.kind === "weekly" && w.group !== "secondary");
                      return (
                        <div className="mt-2 space-y-1">
                          <div className="h-1 w-full overflow-hidden rounded-full bg-abyss">
                            <div
                              className={`h-full rounded-full transition-all duration-300 ${
                                p.usage.quota.primary_percent_remaining <= 15
                                  ? "bg-rose-500"
                                  : p.usage.quota.primary_percent_remaining <= 35
                                  ? "bg-tide-amber"
                                  : "bg-tide-ready"
                              }`}
                              style={{
                                width: `${Math.max(
                                  2,
                                  Math.min(100, Math.round(p.usage.quota.primary_percent_remaining))
                                )}%`,
                              }}
                            />
                          </div>
                          {(w5?.percent_remaining != null || w7?.percent_remaining != null) && (
                            <div className="flex items-center justify-between font-mono text-[10px] text-slate-400">
                              <span>
                                {w5?.percent_remaining != null ? `5h ${Math.round(w5.percent_remaining)}%` : ""}
                              </span>
                              <span>
                                {w7?.percent_remaining != null ? `7d ${Math.round(w7.percent_remaining)}%` : ""}
                              </span>
                            </div>
                          )}
                        </div>
                      );
                    })()}
                  </motion.div>
                </Reorder.Item>
              );
            })}
          </Reorder.Group>
        </section>

        {/* Card 2: Perfil de Modelos */}
        <section className="tide-panel rounded-2xl p-6 space-y-4">
          <div>
            <h2 className="text-sm font-semibold text-slate-100">
              2. Perfil de Modelos
            </h2>
            <p className="text-xs text-slate-400 mt-0.5">
              Escolha um modo e configure os modelos de cada assinatura.
            </p>
          </div>

          <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
            {MODE_CARDS.map((card) => {
              const active = settings.mode === card.id;
              return (
                <button
                  key={card.id}
                  type="button"
                  aria-pressed={active}
                  onClick={() => void onUpdateSettings({ mode: card.id })}
                  className={`rounded-2xl border p-4 text-left transition-all ${
                    active
                      ? "border-tide-action/50 bg-tide-action/12 shadow-tideGlow"
                      : "border-tide-light/10 bg-abyss/60 hover:border-tide-light/25 hover:bg-elevated/60"
                  }`}
                >
                  <div className="flex items-center justify-between">
                    <span className="inline-flex items-center gap-1.5 text-sm font-semibold text-slate-100">
                      {card.id === "power" && <Zap className="h-3.5 w-3.5 text-tide-light" />}
                      {ORCHESTRATOR_MODE_LABELS[card.id]}
                    </span>
                    {active && (
                      <span className="flex h-5 w-5 items-center justify-center rounded-full bg-tide-action text-abyss">
                        <Check className="h-3 w-3" />
                      </span>
                    )}
                  </div>
                  <p className="mt-1 text-[11px] text-slate-400">{card.tagline}</p>
                  <ul className="mt-3 space-y-1 font-mono text-[10px] text-slate-300">
                    {providers.map((provider) => {
                      const { planner, executor } = profileForMode(provider, card.id, settings.model_profiles);
                      const catalog = provider.available_models ?? [];
                      if (!planner || !executor) return null;
                      const from = findModel(catalog, planner.model)?.label ?? planner.model;
                      const to = findModel(catalog, executor.model)?.label ?? executor.model;
                      return <li key={provider.provider} className="truncate">{provider.display_name} · {from} → {to}</li>;
                    })}
                  </ul>
                </button>
              );
            })}
          </div>

          {profileProvider && profile && (
            <div className="space-y-4 border-t border-tide-light/10 pt-4">
              <div role="group" aria-label="Assinatura do perfil" className="flex flex-wrap gap-2">
                {providers.map((provider) => (
                  <button
                    key={provider.provider}
                    type="button"
                    aria-pressed={profileProvider.provider === provider.provider}
                    onClick={() => setProviderId(provider.provider)}
                    className={`rounded-xl border px-3 py-1.5 text-xs transition-colors ${
                      profileProvider.provider === provider.provider
                        ? "border-tide-action/45 bg-tide-action/18 font-semibold text-tide-glacial"
                        : "border-tide-light/10 bg-abyss/70 text-slate-400 hover:border-tide-light/25 hover:text-slate-100"
                    }`}
                  >
                    {provider.display_name}
                  </button>
                ))}
              </div>
              <div className="grid gap-3 lg:grid-cols-3">
                {PROFILE_ROLES.map((role) => {
                  const choice = profile[role.id];
                  const model = findModel(models, choice?.model ?? "");
                  const levels = model ? reasoningOptions(profileProvider, model) : [];
                  const effort = selectedEffort(levels, model, choice?.effort, choice?.model);
                  return (
                    <div key={role.id} className="min-w-0 space-y-3 rounded-xl border border-tide-light/10 bg-abyss/40 p-3">
                      <label className="block text-xs font-semibold text-slate-300" htmlFor={`profile-${role.id}`}>
                        {role.label}
                      </label>
                      <select
                        id={`profile-${role.id}`}
                        className="w-full rounded-xl border border-tide-light/18 bg-abyss px-2.5 py-2 text-xs text-slate-100 hover:border-tide-light/30 focus-visible:outline focus-visible:outline-2 focus-visible:outline-tide-light transition-colors"
                        value={model?.id ?? choice?.model ?? ""}
                        onChange={(event) => {
                          const nextModel = findModel(models, event.currentTarget.value);
                          if (!nextModel) return;
                          const nextEffort = selectedEffort(reasoningOptions(profileProvider, nextModel), nextModel);
                          void saveChoice(role.id, modelChoice(nextModel, nextEffort));
                        }}
                      >
                        {!model && <option value={choice?.model ?? ""}>{choice?.model || "Selecione um modelo"}</option>}
                        {models.map((option) => <option key={option.id} value={option.id}>{option.label}</option>)}
                      </select>
                      {model && levels.length > 0 && (
                        <ReasoningSlider
                          key={`${profileProvider.provider}:${settings.mode}:${model.id}:${levels.join(",")}`}
                          options={levels}
                          effort={effort}
                          onCommit={(level) => saveChoice(role.id, modelChoice(model, level))}
                        />
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </section>

        {/* Card 3: Comportamento & Projeto Padrão */}
        <section className="tide-panel rounded-2xl p-6 space-y-5">
          <h2 className="text-sm font-semibold text-slate-100">
            3. Comportamento Padrão
          </h2>

          <div className="divide-y divide-tide-light/10">
            <div className="flex items-center justify-between gap-4 py-3.5 first:pt-0">
              <div>
                <div className="text-xs font-semibold text-slate-100">
                  Revisão Cruzada Adversarial
                </div>
                <p className="text-xs text-slate-400 mt-0.5">
                  O segundo provedor da esteira revisa o plano do primeiro para apontar furos e itens não verificados.
                </p>
              </div>
              <ToggleSwitch
                checked={settings.cross_review}
                onChange={(v) => void onUpdateSettings({ cross_review: v })}
                ariaLabel="Ativar Revisão Cruzada Adversarial"
              />
            </div>

            <div className="flex items-center justify-between gap-4 py-3.5">
              <div>
                <div className="inline-flex items-center gap-1.5 text-xs font-semibold text-slate-100">
                  <Sparkles className="h-3.5 w-3.5 text-tide-amber" />
                  Iniciar novas conversas em Modo Simulação (Dry-Run)
                </div>
                <p className="text-xs text-slate-400 mt-0.5">
                  Permite testar toda a esteira de planejamento, escalonamento e failover 429 sem consumir cota real.
                </p>
              </div>
              <ToggleSwitch
                accent="amber"
                checked={settings.dry_run}
                onChange={(v) => void onUpdateSettings({ dry_run: v })}
                ariaLabel="Iniciar conversas em Modo Simulação"
              />
            </div>

            <div className="pt-4 space-y-2">
              <label className="text-xs font-semibold text-slate-100 flex items-center gap-1.5">
                <FolderOpen className="h-3.5 w-3.5 text-tide-light" />
                Diretório padrão do projeto
              </label>
              <input
                type="text"
                value={settings.default_project_dir}
                onChange={(e) =>
                  void onUpdateSettings({ default_project_dir: e.target.value })
                }
                className="w-full rounded-xl border border-tide-light/12 bg-abyss/80 px-3.5 py-2.5 font-mono text-xs text-slate-200 focus:outline-none focus:border-tide-action"
              />
            </div>
          </div>
        </section>
      </div>
    </div>
  );
}
