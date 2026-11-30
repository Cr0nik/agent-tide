import { useEffect, useRef, useState } from "react";
import { motion } from "framer-motion";
import {
  GitBranch,
  MessageSquare,
  Rocket,
  Send,
  Sparkles,
  User,
  Waves,
} from "lucide-react";
import type {
  BranchInfo,
  ChatSnapshot,
  ExecutionMode,
  ProviderInfo,
} from "../types";

const CALM_SPRING = { type: "spring" as const, stiffness: 120, damping: 24, mass: 0.9 };

interface ChatWorkspaceProps {
  snapshot: ChatSnapshot;
  providers: ProviderInfo[];
  branchInfo: BranchInfo | null;
  orchestratorMode: ExecutionMode;
  busy: boolean;
  onSendMessage: (content: string) => Promise<void>;
  onUpdateThread: (patch: {
    provider?: string;
    model?: string;
    effort?: string;
    branch_name?: string;
    dry_run?: boolean;
  }) => Promise<void>;
  onPromoteToRun: () => Promise<void>;
}

const STARTER_PROMPTS = [
  "Critique a arquitetura atual e liste premissas [NÃO VERIFICADO] antes de alterar código.",
  "Analise os trade-offs de performance e manutenção desta branch.",
  "Prepare um plano de refatoração em checkpoints curtos e seguros.",
];

export function ChatWorkspace({
  snapshot,
  providers,
  branchInfo,
  orchestratorMode,
  busy,
  onSendMessage,
  onUpdateThread,
  onPromoteToRun,
}: ChatWorkspaceProps) {
  const [draft, setDraft] = useState("");
  const endRef = useRef<HTMLDivElement | null>(null);
  const { thread, messages } = snapshot;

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

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages.length]);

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

  return (
    <div className="relative z-10 flex h-screen flex-1 flex-col">
      {/* Clean Gemini-style Top Bar */}
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-tide-light/10 bg-surface/75 backdrop-blur-md px-6 py-3.5">
        <div className="flex items-center gap-3 min-w-0">
          <div className="flex h-8 w-8 items-center justify-center rounded-xl bg-elevated border border-tide-light/15 text-tide-light">
            {thread.kind === "project_branch" ? (
              <GitBranch className="h-4 w-4 text-tide-ready" />
            ) : (
              <MessageSquare className="h-4 w-4" />
            )}
          </div>
          <div className="min-w-0">
            <h1 className="text-sm font-semibold text-slate-100 truncate">
              {thread.title}
            </h1>
            <div className="flex items-center gap-2 text-[11px] text-slate-400">
              <span>
                {thread.kind === "project_branch"
                  ? "Chat de Projeto"
                  : "Conversa Normal"}
              </span>
              {thread.kind === "project_branch" && (
                <span className="inline-flex items-center gap-1 rounded-full border border-tide-ready/30 bg-tide-ready/10 px-2 py-0.5 font-mono text-[10px] text-tide-ready">
                  <GitBranch className="h-2.5 w-2.5" />
                  {thread.branch_name || branchInfo?.current_branch || "main"}
                </span>
              )}
            </div>
          </div>
        </div>

        {/* Model / Effort / Mode controls */}
        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="Provedor da conversa"
            value={thread.provider}
            onChange={(e) => void handleProviderChange(e.target.value)}
            className="rounded-xl border border-tide-light/15 bg-abyss/80 px-2.5 py-1.5 text-xs text-slate-200 focus:outline-none focus:border-tide-action"
          >
            {providers.map((p) => (
              <option key={p.provider} value={p.provider}>
                {p.display_name} ({p.authenticated ? "OAuth" : "Offline"})
              </option>
            ))}
          </select>

          <select
            aria-label="Modelo da conversa"
            value={thread.model}
            onChange={(e) => {
              const found = modelOptions.find((m) => m.id === e.target.value);
              void onUpdateThread({
                model: e.target.value,
                effort: found?.default_effort || thread.effort,
              });
            }}
            className="rounded-xl border border-tide-light/15 bg-abyss/80 px-2.5 py-1.5 font-mono text-xs text-tide-glacial focus:outline-none focus:border-tide-action"
          >
            {modelOptions.map((m) => (
              <option key={m.id} value={m.id}>
                {m.label}
              </option>
            ))}
          </select>

          <select
            aria-label="Nível de esforço"
            value={thread.effort || "xhigh"}
            onChange={(e) => void onUpdateThread({ effort: e.target.value })}
            className="rounded-xl border border-tide-light/15 bg-abyss/80 px-2.5 py-1.5 font-mono text-xs text-tide-light focus:outline-none focus:border-tide-action"
          >
            {effortOptions.map((eff) => (
              <option key={eff} value={eff}>
                effort: {eff}
              </option>
            ))}
          </select>

          <button
            type="button"
            onClick={() => void onUpdateThread({ dry_run: !thread.dry_run })}
            className={`inline-flex items-center gap-1.5 rounded-xl border px-2.5 py-1.5 text-xs font-medium transition-colors ${
              thread.dry_run
                ? "border-tide-amber/35 bg-tide-amber/10 text-tide-amber"
                : "border-tide-ready/30 bg-tide-ready/10 text-tide-ready"
            }`}
            title="Alternar entre Modo Simulação e CLI OAuth real"
          >
            <Sparkles className="h-3 w-3" />
            {thread.dry_run ? "Dry-Run" : "CLI OAuth"}
          </button>

          <button
            type="button"
            disabled={busy}
            onClick={() => void onPromoteToRun()}
            className="inline-flex items-center gap-1.5 rounded-xl bg-tide-action/20 border border-tide-action/45 px-3 py-1.5 text-xs font-medium text-tide-glacial hover:bg-tide-action/30 transition-colors disabled:opacity-50"
            title={`Converter conversa em Run Orquestrada (${orchestratorMode})`}
          >
            <Rocket className="h-3.5 w-3.5" />
            Promover para Run
          </button>
        </div>
      </header>

      {/* Messages Canvas */}
      <div className="flex-1 overflow-y-auto px-6 py-8">
        <div className="mx-auto max-w-3xl space-y-6">
          {messages.length === 0 ? (
            <motion.div
              initial={{ opacity: 0, y: 12 }}
              animate={{ opacity: 1, y: 0 }}
              transition={CALM_SPRING}
              className="mt-14 text-center space-y-6"
            >
              <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-tide-action/15 border border-tide-light/25 text-tide-light shadow-tideGlow">
                <Waves className="h-7 w-7" />
              </div>
              <div>
                <h2 className="text-2xl font-semibold tracking-tight text-slate-100">
                  {thread.kind === "project_branch"
                    ? `Pronto na branch ${thread.branch_name || "main"}`
                    : "Como posso ajudar hoje?"}
                </h2>
                <p className="mt-2 text-sm text-slate-400">
                  Operando em modo <span className="text-tide-glacial font-mono">{thread.model}</span>{" "}
                  (esforço <span className="text-tide-light font-mono">{thread.effort || "xhigh"}</span>) · Zero API key.
                </p>
              </div>

              <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3 text-left pt-2">
                {STARTER_PROMPTS.map((p) => (
                  <button
                    key={p}
                    type="button"
                    onClick={() => setDraft(p)}
                    className="rounded-2xl border border-tide-light/10 bg-surface/80 p-4 text-xs text-slate-300 leading-relaxed hover:border-tide-light/30 hover:bg-elevated/80 transition-colors"
                  >
                    {p}
                  </button>
                ))}
              </div>
            </motion.div>
          ) : (
            messages.map((m) => {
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
                    <div className="mt-1 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-tide-action/15 border border-tide-light/25 text-tide-light">
                      <Waves className="h-4 w-4" />
                    </div>
                  )}

                  <div
                    className={`max-w-[85%] rounded-2xl px-5 py-3.5 text-sm leading-relaxed ${
                      isUser
                        ? "bg-elevated border border-tide-light/20 text-slate-100"
                        : "tide-panel text-slate-200"
                    }`}
                  >
                    {!isUser && (
                      <div className="mb-2 flex items-center gap-2 font-mono text-[10px] text-slate-400">
                        <span className="text-tide-light">{m.provider}</span>
                        {m.model && <span>· {m.model}</span>}
                        {m.effort && <span>· {m.effort}</span>}
                      </div>
                    )}
                    <div className="whitespace-pre-wrap break-words font-sans text-[13.5px]">
                      {m.content}
                    </div>
                  </div>

                  {isUser && (
                    <div className="mt-1 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-elevated border border-tide-light/15 text-slate-300">
                      <User className="h-4 w-4" />
                    </div>
                  )}
                </motion.div>
              );
            })
          )}
          <div ref={endRef} />
        </div>
      </div>

      {/* Floating Bottom Composer */}
      <div className="px-6 pb-6 pt-2">
        <form
          onSubmit={(e) => void handleSubmit(e)}
          className="tide-panel mx-auto flex max-w-3xl items-end gap-3 rounded-2xl p-3 shadow-2xl"
        >
          <textarea
            rows={1}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                void handleSubmit();
              }
            }}
            placeholder={
              thread.kind === "project_branch"
                ? `Pergunte ou peça análise na branch ${thread.branch_name || "main"}...`
                : "Envie uma mensagem (Enter envia, Shift+Enter quebra linha)..."
            }
            className="max-h-36 min-h-[38px] flex-1 resize-none bg-transparent px-2.5 py-1.5 text-sm text-slate-100 placeholder:text-slate-500 focus:outline-none"
          />
          <button
            type="submit"
            disabled={busy || !draft.trim()}
            className="inline-flex items-center gap-1.5 rounded-xl bg-tide-action/25 border border-tide-action/50 px-4 py-2 text-xs font-semibold text-tide-glacial shadow-tideGlow hover:bg-tide-action/35 transition-colors disabled:opacity-45"
          >
            <Send className="h-3.5 w-3.5" />
            {busy ? "Enviando..." : "Enviar"}
          </button>
        </form>
      </div>
    </div>
  );
}
