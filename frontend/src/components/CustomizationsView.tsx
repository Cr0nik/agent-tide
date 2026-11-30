import { useState } from "react";
import { motion } from "framer-motion";
import {
  Blocks,
  CheckCircle2,
  FileCode2,
  Plug,
  RefreshCw,
  Search,
  ShieldCheck,
  Sparkles,
  AlertCircle,
} from "lucide-react";
import { api } from "../api";
import type { CustomizationsOverview, SkillItem } from "../types";

const CALM_SPRING = { type: "spring" as const, stiffness: 120, damping: 24, mass: 0.9 };

interface CustomizationsViewProps {
  overview: CustomizationsOverview | null;
  projectDir: string;
  onRefresh: () => Promise<void>;
  onPropagateAll: () => Promise<void>;
}

export function CustomizationsView({
  overview,
  projectDir,
  onRefresh,
  onPropagateAll,
}: CustomizationsViewProps) {
  const [tab, setTab] = useState<"skills" | "mcps" | "rules">("skills");
  const [query, setQuery] = useState("");
  const [selectedSkill, setSelectedSkill] = useState<{
    name: string;
    description: string;
    path: string;
    content: string;
  } | null>(null);
  const [loadingSkill, setLoadingSkill] = useState(false);
  const [propagating, setPropagating] = useState(false);

  const skills = (overview?.skills ?? []).filter(
    (s) =>
      !query.trim() ||
      s.name.toLowerCase().includes(query.toLowerCase()) ||
      s.description.toLowerCase().includes(query.toLowerCase()) ||
      s.source.toLowerCase().includes(query.toLowerCase())
  );
  const mcps = overview?.mcps ?? [];
  const rulesAndHooks = overview?.rules_and_hooks;

  const openSkill = async (item: SkillItem) => {
    setLoadingSkill(true);
    try {
      const detail = await api.getSkillDetail(item.path, projectDir || undefined);
      setSelectedSkill(detail);
    } finally {
      setLoadingSkill(false);
    }
  };

  const handlePropagate = async () => {
    setPropagating(true);
    try {
      await onPropagateAll();
      await onRefresh();
    } finally {
      setPropagating(false);
    }
  };

  return (
    <div className="relative z-10 flex h-screen flex-1 flex-col overflow-hidden">
      {/* Header */}
      <header className="flex flex-wrap items-center justify-between gap-4 border-b border-tide-light/10 bg-surface/75 backdrop-blur-md px-6 py-4">
        <div>
          <h1 className="text-base font-semibold text-slate-100">
            Customizações · Skills, MCPs &amp; Regras
          </h1>
          <p className="text-xs text-slate-400 mt-0.5">
            Visão unificada descoberta dinamicamente em Antigravity, Gemini CLI, Claude Code e Codex.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => void onRefresh()}
            className="inline-flex items-center gap-1.5 rounded-xl border border-tide-light/15 bg-elevated px-3 py-2 text-xs font-medium text-slate-200 hover:border-tide-light/30 transition-colors"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            Atualizar
          </button>
          <button
            type="button"
            disabled={propagating}
            onClick={() => void handlePropagate()}
            className="inline-flex items-center gap-1.5 rounded-xl bg-tide-action/20 border border-tide-action/45 px-3.5 py-2 text-xs font-semibold text-tide-glacial shadow-tideGlow hover:bg-tide-action/30 transition-colors disabled:opacity-50"
          >
            <ShieldCheck className="h-3.5 w-3.5" />
            {propagating ? "Propagando..." : "Revalidar & Propagar Stack"}
          </button>
        </div>
      </header>

      {/* Tabs */}
      <div className="flex items-center gap-2 border-b border-tide-light/10 bg-surface/40 px-6 py-3">
        {(
          [
            ["skills", `Skills (${overview?.skills.length ?? 0})`, Sparkles],
            ["mcps", `Servidores MCP (${mcps.length})`, Plug],
            ["rules", "Regras & Hooks", Blocks],
          ] as const
        ).map(([id, label, Icon]) => (
          <button
            key={id}
            type="button"
            onClick={() => setTab(id)}
            className={`inline-flex items-center gap-2 rounded-xl border px-3.5 py-2 text-xs font-medium transition-colors ${
              tab === id
                ? "border-tide-action/45 bg-tide-action/15 text-tide-glacial"
                : "border-tide-light/10 bg-abyss/60 text-slate-400 hover:text-slate-200"
            }`}
          >
            <Icon className="h-3.5 w-3.5" />
            {label}
          </button>
        ))}
      </div>

      {/* Content */}
      <div className="flex-1 overflow-y-auto p-6">
        {tab === "skills" && (
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
            <div className="lg:col-span-7 space-y-4">
              <div className="flex items-center gap-2 rounded-xl border border-tide-light/15 bg-abyss/75 px-3.5 py-2">
                <Search className="h-4 w-4 text-slate-500" />
                <input
                  type="text"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Filtrar skills por nome, origem ou descrição..."
                  className="w-full bg-transparent text-xs text-slate-200 placeholder:text-slate-500 focus:outline-none"
                />
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                {skills.map((s) => (
                  <motion.button
                    key={s.id}
                    type="button"
                    layout
                    transition={CALM_SPRING}
                    onClick={() => void openSkill(s)}
                    className={`rounded-2xl border p-4 text-left transition-colors ${
                      selectedSkill?.path === s.path
                        ? "border-tide-action/45 bg-elevated shadow-tideGlow"
                        : s.is_economy_core
                        ? "border-tide-ready/25 bg-tide-ready/5 hover:border-tide-ready/45"
                        : "border-tide-light/10 bg-surface/80 hover:border-tide-light/25 hover:bg-elevated/70"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-sm font-semibold text-slate-100 truncate">
                        {s.name}
                      </span>
                      {s.is_economy_core ? (
                        <span className="shrink-0 rounded-full border border-tide-ready/30 bg-tide-ready/10 px-2 py-0.5 text-[10px] font-medium text-tide-ready">
                          Core Economia
                        </span>
                      ) : (
                        <span className="shrink-0 rounded-full border border-tide-light/15 bg-abyss px-2 py-0.5 text-[10px] text-tide-light">
                          {s.source}
                        </span>
                      )}
                    </div>
                    <p className="mt-2 line-clamp-3 text-xs text-slate-400 leading-relaxed">
                      {s.description || "Sem descrição no frontmatter."}
                    </p>
                    {s.surfaces && s.surfaces.length > 1 && (
                      <div className="mt-2.5 flex flex-wrap gap-1">
                        {s.surfaces.map((sf) => (
                          <span
                            key={sf}
                            className="rounded-md border border-tide-light/12 bg-abyss/80 px-1.5 py-0.5 text-[9.5px] text-slate-400"
                          >
                            {sf}
                          </span>
                        ))}
                      </div>
                    )}
                  </motion.button>
                ))}
              </div>
            </div>

            <div className="lg:col-span-5">
              <div className="tide-panel sticky top-0 rounded-2xl p-5 min-h-[360px]">
                <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-tide-glacial mb-3">
                  <FileCode2 className="h-4 w-4 text-tide-light" />
                  Visualizador SKILL.md
                </div>
                {loadingSkill ? (
                  <p className="text-xs text-slate-400">Carregando SKILL.md...</p>
                ) : selectedSkill ? (
                  <div className="space-y-3">
                    <div className="font-semibold text-sm text-slate-100">
                      {selectedSkill.name}
                    </div>
                    <pre className="max-h-[60vh] overflow-auto rounded-xl border border-tide-light/10 bg-abyss/80 p-4 font-mono text-[11px] text-slate-300 whitespace-pre-wrap">
                      {selectedSkill.content}
                    </pre>
                  </div>
                ) : (
                  <p className="text-xs text-slate-500">
                    Clique em qualquer skill à esquerda para ler suas instruções completas.
                  </p>
                )}
              </div>
            </div>
          </div>
        )}

        {tab === "mcps" && (
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
            {mcps.map((m) => (
              <div
                key={m.name}
                className={`rounded-2xl border p-5 ${
                  m.is_economy_core
                    ? "border-tide-ready/30 bg-tide-ready/5"
                    : "border-tide-light/10 bg-surface/80"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-sm font-semibold text-slate-100">
                    {m.name}
                  </span>
                  {m.is_economy_core && (
                    <span className="rounded-full border border-tide-ready/30 bg-tide-ready/10 px-2 py-0.5 text-[10px] font-medium text-tide-ready">
                      Core Economia
                    </span>
                  )}
                </div>
                <div className="mt-3 flex flex-wrap gap-1.5">
                  {m.surfaces.map((sf) => (
                    <span
                      key={sf}
                      className="rounded-lg border border-tide-light/15 bg-abyss/80 px-2 py-0.5 text-[10px] text-tide-glacial"
                    >
                      {sf}
                    </span>
                  ))}
                </div>
                <div className="mt-3 rounded-xl bg-abyss/80 px-3 py-2 font-mono text-[10px] text-slate-400 break-all border border-tide-light/10">
                  {m.command} {m.args_preview}
                </div>
              </div>
            ))}
          </div>
        )}

        {tab === "rules" && rulesAndHooks && (
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
            <div className="lg:col-span-5 space-y-5">
              <div className="tide-panel rounded-2xl p-5 space-y-3">
                <div className="flex items-center justify-between">
                  <h2 className="text-xs font-semibold uppercase tracking-wider text-tide-glacial">
                    Sincronização MASTER_RULES.md
                  </h2>
                  <span className="font-mono text-[10px] text-tide-light">
                    hash: {rulesAndHooks.master_rules_hash}
                  </span>
                </div>
                <div className="space-y-2">
                  {Object.entries(rulesAndHooks.targets).map(([agent, info]) => (
                    <div
                      key={agent}
                      className="flex items-center justify-between rounded-xl border border-tide-light/10 bg-abyss/70 px-3.5 py-2.5 text-xs"
                    >
                      <span className="font-medium capitalize text-slate-200">{agent}</span>
                      {info.synced ? (
                        <span className="inline-flex items-center gap-1 text-tide-ready">
                          <CheckCircle2 className="h-3.5 w-3.5" /> Sincronizado
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 text-tide-amber">
                          <AlertCircle className="h-3.5 w-3.5" /> {info.status}
                        </span>
                      )}
                    </div>
                  ))}
                </div>
              </div>

              <div className="tide-panel rounded-2xl p-5 space-y-3">
                <h2 className="text-xs font-semibold uppercase tracking-wider text-tide-glacial">
                  Hooks Ativos (RTK &amp; Indexação)
                </h2>
                <div className="space-y-2">
                  {rulesAndHooks.hooks.map((h, i) => (
                    <div
                      key={`${h.surface}-${h.name}-${i}`}
                      className="flex items-center justify-between rounded-xl border border-tide-light/10 bg-abyss/70 px-3.5 py-2 text-xs"
                    >
                      <span className="text-slate-200">
                        <span className="text-tide-light font-medium">{h.surface}</span> · {h.name}
                      </span>
                      <span className="font-mono text-[10px] text-slate-400">{h.events}</span>
                    </div>
                  ))}
                </div>
              </div>
            </div>

            <div className="lg:col-span-7">
              <div className="tide-panel rounded-2xl p-5">
                <h2 className="text-xs font-semibold uppercase tracking-wider text-tide-glacial mb-3">
                  Contrato Unificado (config/MASTER_RULES.md)
                </h2>
                <pre className="max-h-[65vh] overflow-auto rounded-xl border border-tide-light/10 bg-abyss/80 p-4 font-mono text-xs text-slate-300 whitespace-pre-wrap leading-relaxed">
                  {rulesAndHooks.master_rules_markdown}
                </pre>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
