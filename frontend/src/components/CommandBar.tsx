import { useState } from "react";
import { Pause, Send, Shuffle } from "lucide-react";
import type { Run } from "../types";

interface CommandBarProps {
  run: Run | null;
  busy: boolean;
  onStartPlan: (goal: string) => Promise<void>;
  onPause: () => Promise<void>;
  onFailover: () => Promise<void>;
}

export function CommandBar({
  run,
  busy,
  onStartPlan,
  onPause,
  onFailover,
}: CommandBarProps) {
  const [goal, setGoal] = useState("");
  const isExecuting = run?.status === "executing" || run?.status === "failover";

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = goal.trim();
    if (!trimmed || busy) return;
    await onStartPlan(trimmed);
    setGoal("");
  };

  return (
    <footer className="sticky bottom-0 z-30 mx-auto w-full max-w-[1440px] px-6 pb-6 pt-3">
      <form
        onSubmit={handleSubmit}
        className="tide-panel flex flex-wrap items-center gap-3 rounded-2xl p-3.5 shadow-2xl"
      >
        <input
          type="text"
          value={goal}
          onChange={(e) => setGoal(e.target.value)}
          placeholder="Descreva a tarefa para planejar com senso crítico e executar em checkpoints..."
          aria-label="Descrever tarefa"
          className="min-w-[240px] flex-1 bg-transparent px-3 py-2 text-sm text-slate-100 placeholder:text-slate-500 focus:outline-none"
        />

        <div className="flex items-center gap-2">
          {run && isExecuting && (
            <button
              type="button"
              onClick={onPause}
              className="inline-flex items-center gap-1.5 rounded-xl border border-tide-light/15 bg-elevated px-3.5 py-2.5 text-xs font-medium text-slate-200 hover:bg-elevated/80 transition-colors"
            >
              <Pause className="h-3.5 w-3.5" />
              Pausar
            </button>
          )}

          {run && run.status !== "completed" && run.status !== "idle" && (
            <button
              type="button"
              onClick={onFailover}
              className="inline-flex items-center gap-1.5 rounded-xl border border-tide-light/20 bg-elevated px-3.5 py-2.5 text-xs font-medium text-tide-light hover:border-tide-action/40 transition-colors"
              title="Guardar trabalho parcial em git stash e passar bastão ao próximo provedor"
            >
              <Shuffle className="h-3.5 w-3.5" />
              Failover Manual
            </button>
          )}

          <button
            type="submit"
            disabled={busy || !goal.trim()}
            className="inline-flex items-center gap-2 rounded-xl bg-tide-action/25 border border-tide-action/50 px-5 py-2.5 text-xs font-semibold text-tide-glacial shadow-tideGlow hover:bg-tide-action/35 transition-colors disabled:opacity-45"
          >
            <Send className="h-3.5 w-3.5" />
            {busy ? "Processando..." : "Planejar"}
          </button>
        </div>
      </form>
    </footer>
  );
}
