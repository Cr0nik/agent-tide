import { useEffect, useRef, useState } from "react";
import { motion } from "framer-motion";
import {
  GitBranch,
  Send,
  Settings2,
  Sparkles,
  User,
  Waves,
} from "lucide-react";
import type {
  BranchInfo,
  ChatSnapshot,
  GitDiffSummary,
  OrchestratorSettings,
  ProjectItem,
  ProviderInfo,
} from "../types";
import { BranchPickerPopover } from "./BranchPickerPopover";
import { InlineOrchestratorCard } from "./InlineOrchestratorCard";
import { SelectMenu } from "./ui/SelectMenu";
import { ToggleSwitch } from "./ui/ToggleSwitch";
import { Tooltip } from "./ui/Tooltip";

const CALM_SPRING = { type: "spring" as const, stiffness: 140, damping: 26, mass: 0.9 };

interface ChatWorkspaceProps {
  snapshot: ChatSnapshot;
  providers: ProviderInfo[];
  projects: ProjectItem[];
  orchestratorSettings: OrchestratorSettings;
  branchInfo: BranchInfo | null;
  sseConnected: boolean;
  diffSummary: GitDiffSummary | null;
  busy: boolean;
  onSendMessage: (content: string) => Promise<void>;
  onUpdateThread: (patch: {
    kind?: "normal" | "project_branch";
    project_dir?: string;
    provider?: string;
    model?: string;
    effort?: string;
    branch_name?: string;
    worktree_path?: string;
    dry_run?: boolean;
    plan_mode?: boolean;
    orchestrator_enabled?: boolean;
  }) => Promise<void>;
  onSelectProjectOnChat: (projectDir: string) => Promise<void>;
  onSelectBranchOnChat: (branchName: string) => Promise<void>;
  onCreateWorktreeOnChat: (branchName: string) => Promise<void>;
  onOpenAddProject: () => void;
  onOpenOrchestratorSettings: () => void;
  onInspectSubscription: (providerId: string) => void;
  onApproveRun: (note: string) => Promise<void>;
  onAdjustRun: (feedback: string) => Promise<void>;
  onResumeFlaw: (note: string, action: "continue" | "replan") => Promise<void>;
  onPauseRun: () => Promise<void>;
  onFailoverRun: () => Promise<void>;
  onRefreshDiff: () => Promise<void>;
}

const STARTER_PROMPTS = [
  {
    title: "Auditar premissas",
    prompt: "Critique a arquitetura atual e liste riscos e pontos [NÃO VERIFICADO] antes de alterar código.",
  },
  {
    title: "Planejar refatoração",
    prompt: "Crie um plano em checkpoints pequenos e seguros para evoluir esta branch sem regressões.",
  },
  {
    title: "Comparar trade-offs",
    prompt: "Compare os trade-offs técnicos da implementação atual e sugira a melhoria mais limpa.",
  },
];

function shortModel(id: string): string {
  return id
    .replace("gemini-4-", "")
    .replace("gemini-3.8-", "3.8-")
    .replace("-xhigh", "")
    .replace("-high", "")
    .replace("-medium", "")
    .replace("-low", "");
}

export function ChatWorkspace({
  snapshot,
  providers,
  projects,
  orchestratorSettings,
  branchInfo,
  sseConnected,
  diffSummary,
  busy,
  onSendMessage,
  onUpdateThread,
  onSelectProjectOnChat,
  onSelectBranchOnChat,
  onCreateWorktreeOnChat,
  onOpenAddProject,
  onOpenOrchestratorSettings,
  onInspectSubscription,
  onApproveRun,
  onAdjustRun,
  onResumeFlaw,
  onPauseRun,
  onFailoverRun,
  onRefreshDiff,
}: ChatWorkspaceProps) {
  const [draft, setDraft] = useState("");
  const endRef = useRef<HTMLDivElement | null>(null);
  const { thread, messages, linked_run } = snapshot;

  const currentProvider =
    providers.find((p) => p.provider === thread.provider) ?? providers[0];
  const modelOptions = currentProvider?.available_models ?? [];
  const effortOptions = currentProvider?.supported_efforts ?? [
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
  ];

  const activeProfile = currentProvider?.profiles?.[orchestratorSettings.mode];

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages.length, linked_run?.run.status, linked_run?.checkpoints.length]);

  const handleSubmit = async (e?: React.FormEvent) => {
    e?.preventDefault();
    const text = draft.trim();
    if (!text || busy) return;
    setDraft("");
    await onSendMessage(text);
  };

  const handleProviderChange = async (nextProvId: string) => {
    const prov = providers.find((p) => p.provider === nextProvId);
    const firstModel = prov?.available_models?.[0];
    await onUpdateThread({
      provider: nextProvId,
      model: firstModel?.id ?? prov?.models.planner ?? "",
      effort: firstModel?.default_effort ?? "xhigh",
    });
  };

  const handlePlanToggle = (next: boolean) => {
    void onUpdateThread({
      plan_mode: next,
      orchestrator_enabled: next ? false : thread.orchestrator_enabled,
    });
  };

  const handleOrchestratorToggle = (next: boolean) => {
    void onUpdateThread({
      orchestrator_enabled: next,
      plan_mode: next ? false : thread.plan_mode,
    });
  };

  return (
    <div className="relative z-10 flex h-screen flex-1 flex-col">
      {/* Ultra-Clean Minimal Header */}
      <header className="flex items-center justify-between gap-4 px-6 py-3.5 border-b border-tide-light/10 bg-[#080E18]/60 backdrop-blur-md">
        <div className="flex items-center gap-2.5 min-w-0">
          <h1 className="text-sm font-medium text-slate-100 truncate">{thread.title}</h1>
          {thread.project_dir && (
            <span className="inline-flex items-center gap-1 rounded-full border border-tide-ready/25 bg-tide-ready/10 px-2.5 py-0.5 font-mono text-[10px] text-tide-ready shrink-0">
              <GitBranch className="h-2.5 w-2.5" />
              {thread.branch_name || branchInfo?.current_branch || "main"}
            </span>
          )}
          {thread.plan_mode && !thread.orchestrator_enabled && (
            <span className="rounded-full border border-tide-amber/30 bg-tide-amber/10 px-2 py-0.5 font-mono text-[10px] text-tide-amber shrink-0">
              Plan
            </span>
          )}
        </div>

        <div className="flex items-center gap-2.5 shrink-0">
          {currentProvider && (
            <button
              type="button"
              onClick={() => onInspectSubscription(currentProvider.provider)}
              className="inline-flex items-center gap-2 rounded-full border border-tide-light/12 bg-surface/80 px-3 py-1 text-[11px] text-slate-300 hover:border-tide-light/30 transition-colors"
              title="Ver uso e status da assinatura"
            >
              <span
                className={`h-2 w-2 rounded-full ${
                  currentProvider.authenticated ? "bg-tide-ready" : "bg-tide-amber"
                }`}
              />
              <span>{currentProvider.display_name}</span>
              <span className="font-mono text-[10px] text-slate-500">
                {currentProvider.usage?.window_5h_calls ?? 0} usos/5h
              </span>
            </button>
          )}

          <Tooltip
            placement="bottom"
            text={sseConnected ? "Conexão em tempo real ativa (SSE)" : "Reconectando ao backend local..."}
          >
            <span
              className={`h-2.5 w-2.5 rounded-full ${
                sseConnected ? "bg-tide-ready shadow-[0_0_8px_#5EEAD4]" : "bg-tide-amber"
              }`}
              aria-label={sseConnected ? "SSE conectado" : "SSE desconectado"}
            />
          </Tooltip>
        </div>
      </header>

      {/* Main Centered Conversation Canvas */}
      <div className="flex-1 overflow-y-auto px-6 py-8">
        <div className="mx-auto max-w-3xl space-y-6">
          {messages.length === 0 && !linked_run ? (
            <motion.div
              initial={{ opacity: 0, y: 12 }}
              animate={{ opacity: 1, y: 0 }}
              transition={CALM_SPRING}
              className="pt-12 text-center space-y-7"
            >
              <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-tide-action/15 border border-tide-light/20 text-tide-light shadow-tideGlow">
                <Waves className="h-6 w-6" />
              </div>

              <div className="space-y-2">
                <h2 className="text-2xl font-semibold tracking-tight text-slate-50">
                  {thread.orchestrator_enabled
                    ? "Modo Orquestrador ativo"
                    : thread.plan_mode
                    ? "Modo Plan (somente leitura)"
                    : thread.project_dir
                    ? `Pronto em ${thread.project_dir.split(/[\\/]/).pop()} (${thread.branch_name || "main"})`
                    : "Como posso ajudar hoje?"}
                </h2>
                <p className="text-sm text-slate-400">
                  {thread.orchestrator_enabled
                    ? `Perfil ${orchestratorSettings.mode === "power" ? "Máximo" : orchestratorSettings.mode} · Crítica & Premissas, Checkpoints e Failover automático.`
                    : thread.plan_mode
                    ? "O agente analisa e planeja sem editar arquivos até você decidir executar."
                    : `Conversa direta com ${currentProvider?.display_name ?? thread.provider} · ${thread.model} (${thread.effort || "medium"}) · Zero API key.`}
                </p>
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3 text-left">
                {STARTER_PROMPTS.map((item) => (
                  <button
                    key={item.title}
                    type="button"
                    onClick={() => setDraft(item.prompt)}
                    className="group rounded-2xl border border-tide-light/10 bg-surface/75 p-4 hover:border-tide-light/28 hover:bg-elevated/80 transition-all"
                  >
                    <div className="text-xs font-semibold text-tide-glacial group-hover:text-slate-50">
                      {item.title}
                    </div>
                    <p className="mt-1.5 text-[11px] text-slate-400 leading-relaxed">
                      {item.prompt}
                    </p>
                  </button>
                ))}
              </div>
            </motion.div>
          ) : (
            <>
              {messages.map((m) => {
                const isUser = m.role === "user";
                return (
                  <motion.div
                    key={m.id}
                    initial={{ opacity: 0, y: 8 }}
                    animate={{ opacity: 1, y: 0 }}
                    transition={CALM_SPRING}
                    className={`flex gap-3.5 ${isUser ? "justify-end" : "justify-start"}`}
                  >
                    {!isUser && (
                      <div className="mt-1 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-tide-action/15 border border-tide-light/20 text-tide-light">
                        <Waves className="h-4 w-4" />
                      </div>
                    )}

                    <div
                      className={`max-w-[84%] rounded-2xl px-4 py-3 text-[13.5px] leading-relaxed ${
                        isUser
                          ? "bg-elevated border border-tide-light/18 text-slate-100"
                          : "tide-panel text-slate-200"
                      }`}
                    >
                      {!isUser && (
                        <div className="mb-1.5 flex items-center gap-1.5 font-mono text-[10px] text-slate-400">
                          <span className="text-tide-light">{m.provider}</span>
                          {m.model && <span>· {m.model}</span>}
                          {m.effort && <span>· {m.effort}</span>}
                        </div>
                      )}
                      <div className="whitespace-pre-wrap break-words">{m.content}</div>
                    </div>

                    {isUser && (
                      <div className="mt-1 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-elevated border border-tide-light/12 text-slate-300">
                        <User className="h-4 w-4" />
                      </div>
                    )}
                  </motion.div>
                );
              })}

              {linked_run && (
                <InlineOrchestratorCard
                  snapshot={linked_run}
                  diffSummary={diffSummary}
                  busy={busy}
                  onApprove={onApproveRun}
                  onAdjust={onAdjustRun}
                  onResumeFlaw={onResumeFlaw}
                  onPause={onPauseRun}
                  onFailover={onFailoverRun}
                  onRefreshDiff={onRefreshDiff}
                />
              )}
            </>
          )}
          <div ref={endRef} />
        </div>
      </div>

      {/* Bottom Floating Composer + Project/Branch Bar (Exact Image 3 bottom bar!) */}
      <div className="px-6 pb-4 pt-2">
        <form
          onSubmit={(e) => void handleSubmit(e)}
          className={`mx-auto max-w-3xl rounded-2xl border bg-[#0C1523]/95 backdrop-blur-xl shadow-[0_20px_60px_-20px_rgba(0,0,0,0.85)] transition-all ${
            thread.orchestrator_enabled
              ? "border-tide-action/45 shadow-tideGlow"
              : thread.plan_mode
              ? "border-tide-amber/40 shadow-amberGlow"
              : "border-tide-light/15 focus-within:border-tide-light/35"
          }`}
        >
          <div className="px-4 pt-3.5 pb-2">
            <textarea
              rows={2}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  void handleSubmit();
                }
              }}
              placeholder={
                thread.orchestrator_enabled
                  ? "Descreva a tarefa — o Orquestrador vai planejar com Crítica & Premissas e Checkpoints..."
                  : thread.plan_mode
                  ? "Descreva o que deseja planejar em modo somente leitura (/plan)..."
                  : "Envie uma mensagem (Enter envia, Shift+Enter quebra linha)..."
              }
              className="max-h-40 min-h-[44px] w-full resize-none bg-transparent text-sm text-slate-100 placeholder:text-slate-500 focus:outline-none"
            />
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-tide-light/10 px-3 py-2.5">
            {/* Left: Provider/Model/Effort + Plan Switch + Orquestrador Switch */}
            <div className="flex flex-wrap items-center gap-2">
              <SelectMenu
                ariaLabel="Selecionar assinatura"
                compact
                placement="top"
                menuWidthClass="min-w-[200px]"
                value={thread.provider}
                options={providers.map((p) => ({
                  value: p.provider,
                  label: p.display_name,
                  sublabel: p.authenticated
                    ? "Assinatura OAuth ativa"
                    : "Aguardando login OAuth",
                  dotColor: p.authenticated ? "ready" : "amber",
                }))}
                onChange={(v) => void handleProviderChange(v)}
              />

              {!thread.orchestrator_enabled ? (
                <>
                  <SelectMenu
                    ariaLabel="Selecionar modelo"
                    compact
                    placement="top"
                    menuWidthClass="min-w-[235px]"
                    value={thread.model}
                    options={modelOptions.map((m) => ({
                      value: m.id,
                      label: m.label,
                      badge: m.default_effort,
                    }))}
                    onChange={(modelId) => {
                      const found = modelOptions.find((m) => m.id === modelId);
                      void onUpdateThread({
                        model: modelId,
                        effort: found?.default_effort || thread.effort,
                      });
                    }}
                  />

                  <SelectMenu
                    ariaLabel="Selecionar nível de esforço"
                    compact
                    placement="top"
                    menuWidthClass="min-w-[160px]"
                    value={thread.effort || "medium"}
                    options={effortOptions.map((eff) => ({
                      value: eff,
                      label: `Esforço: ${eff}`,
                    }))}
                    onChange={(eff) => void onUpdateThread({ effort: eff })}
                  />
                </>
              ) : (
                <button
                  type="button"
                  onClick={onOpenOrchestratorSettings}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-tide-light/15 bg-elevated/80 px-2.5 py-1.5 text-[11px] text-tide-glacial hover:border-tide-action/40 transition-colors"
                  title="Alterar perfil global do Orquestrador"
                >
                  <Settings2 className="h-3 w-3 text-tide-light" />
                  <span>
                    {orchestratorSettings.mode === "power"
                      ? "Máximo"
                      : orchestratorSettings.mode === "eco"
                      ? "Eco"
                      : "Padrão"}
                  </span>
                  {activeProfile && (
                    <span className="font-mono text-[10px] text-slate-400">
                      · {shortModel(activeProfile.planner.model)} → {shortModel(activeProfile.executor.model)}
                    </span>
                  )}
                </button>
              )}

              <div className="h-4 w-px bg-tide-light/12 mx-0.5 hidden sm:block" />

              {/* Plan Mode Switch */}
              <Tooltip text="Ativa modo /plan somente leitura para planejar e auditar sem editar arquivos.">
                <div className="inline-flex items-center gap-2 rounded-xl border border-tide-light/12 bg-abyss/60 px-2.5 py-1.5">
                  <ToggleSwitch
                    size="sm"
                    accent="amber"
                    checked={thread.plan_mode}
                    onChange={handlePlanToggle}
                    ariaLabel="Ativar modo Plan nesta conversa"
                  />
                  <span
                    className={`text-xs font-medium select-none ${
                      thread.plan_mode ? "text-tide-amber" : "text-slate-400"
                    }`}
                  >
                    Plan
                  </span>
                </div>
              </Tooltip>

              {/* Orchestrator Switch */}
              <Tooltip text="Ativa esteira multi-agentes: Crítica & Premissas, Revisão Cruzada, Checkpoints e Failover automático.">
                <div className="inline-flex items-center gap-2 rounded-xl border border-tide-light/12 bg-abyss/60 px-2.5 py-1.5">
                  <ToggleSwitch
                    size="sm"
                    checked={thread.orchestrator_enabled}
                    onChange={handleOrchestratorToggle}
                    ariaLabel="Ativar modo Orquestrador nesta conversa"
                  />
                  <span
                    className={`text-xs font-medium select-none ${
                      thread.orchestrator_enabled ? "text-tide-glacial" : "text-slate-400"
                    }`}
                  >
                    Orquestrador
                  </span>
                </div>
              </Tooltip>
            </div>

            {/* Right: Simulation / OAuth Real + Primary Send/Plan Button */}
            <div className="flex items-center gap-2">
              <Tooltip text="Modo Simulação testa todo o fluxo sem gastar cota real. Clique para alternar para sua assinatura OAuth real.">
                <button
                  type="button"
                  onClick={() => void onUpdateThread({ dry_run: !thread.dry_run })}
                  className={`inline-flex items-center gap-1.5 rounded-xl border px-2.5 py-1.5 text-xs font-medium transition-all ${
                    thread.dry_run
                      ? "border-tide-amber/35 bg-tide-amber/10 text-tide-amber hover:bg-tide-amber/20"
                      : "border-tide-ready/30 bg-tide-ready/10 text-tide-ready hover:bg-tide-ready/20"
                  }`}
                >
                  <Sparkles className="h-3 w-3" />
                  {thread.dry_run ? "Simulação" : "OAuth Real"}
                </button>
              </Tooltip>

              <button
                type="submit"
                disabled={busy || !draft.trim()}
                className="inline-flex items-center gap-1.5 rounded-xl bg-tide-action px-4 py-1.5 text-xs font-semibold text-abyss hover:bg-tide-light transition-colors disabled:opacity-40"
              >
                <Send className="h-3.5 w-3.5" />
                {busy
                  ? "Processando..."
                  : thread.orchestrator_enabled || thread.plan_mode
                  ? "Planejar"
                  : "Enviar"}
              </button>
            </div>
          </div>
        </form>

        {/* Bottom-Left Project & Searchable Branch + Worktree Bar (Exact Image 3) */}
        <BranchPickerPopover
          projects={projects}
          selectedProjectDir={thread.project_dir}
          selectedBranch={thread.branch_name}
          worktreePath={thread.worktree_path}
          branchInfo={branchInfo}
          onSelectProject={onSelectProjectOnChat}
          onSelectBranch={onSelectBranchOnChat}
          onCreateWorktree={onCreateWorktreeOnChat}
          onOpenAddProject={onOpenAddProject}
        />
      </div>
    </div>
  );
}
