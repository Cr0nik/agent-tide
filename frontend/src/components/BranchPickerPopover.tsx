import { memo, useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  Check,
  ChevronDown,
  Folder,
  FolderPlus,
  GitBranch,
  GitFork,
  Search,
} from "lucide-react";
import type { BranchInfo, ProjectItem } from "../types";

interface BranchPickerPopoverProps {
  projects: ProjectItem[];
  selectedProjectDir: string;
  selectedBranch: string;
  worktreePath: string;
  branchInfo: BranchInfo | null;
  maxWidthClass?: string;
  variant?: "standalone" | "inline";
  onSelectProject: (projectDir: string) => Promise<void>;
  onSelectBranch: (branchName: string) => Promise<void>;
  onCreateWorktree: (branchName: string) => Promise<void>;
  onOpenAddProject: () => void;
}

export const BranchPickerPopover = memo(function BranchPickerPopover({
  projects,
  selectedProjectDir,
  selectedBranch,
  worktreePath,
  branchInfo,
  maxWidthClass = "max-w-6xl",
  variant = "standalone",
  onSelectProject,
  onSelectBranch,
  onCreateWorktree,
  onOpenAddProject,
}: BranchPickerPopoverProps) {
  const [openMenu, setOpenMenu] = useState<"none" | "project" | "branch">("none");
  const [branchSearch, setBranchSearch] = useState("");
  const [showWorktreeForm, setShowWorktreeForm] = useState(false);
  const [worktreeBranch, setWorktreeBranch] = useState("");
  const [creatingWt, setCreatingWt] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);

  const activeProject = projects.find((p) => p.path === selectedProjectDir);
  const activeProjectName =
    activeProject?.name ||
    (selectedProjectDir ? selectedProjectDir.split(/[\\/]/).pop() : "");
  const activeBranch = selectedBranch || branchInfo?.current_branch || "";

  const filteredBranches = (branchInfo?.branches ?? []).filter(
    (b) => !branchSearch.trim() || b.toLowerCase().includes(branchSearch.toLowerCase())
  );

  useEffect(() => {
    if (openMenu === "none") return;
    const onDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpenMenu("none");
        setShowWorktreeForm(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setOpenMenu("none");
        setShowWorktreeForm(false);
      }
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [openMenu]);

  return (
    <div
      ref={rootRef}
      className={
        variant === "inline"
          ? "flex min-w-0 items-center gap-1 text-xs"
          : `mx-auto mt-2 flex ${maxWidthClass} flex-wrap items-center gap-2 px-1 text-xs`
      }
    >
      {/* Project Picker Pill (📁 ds-tsea-docspec-ai ▾) */}
      <div className="relative">
        <button
          type="button"
          onClick={() => setOpenMenu((m) => (m === "project" ? "none" : "project"))}
          className={`inline-flex items-center gap-1.5 rounded-lg px-2 py-1 text-xs transition-colors ${
            openMenu === "project"
              ? "bg-elevated text-slate-100"
              : "text-slate-400 hover:bg-elevated/60 hover:text-slate-200"
          }`}
        >
          <Folder className="h-3.5 w-3.5 text-slate-400" />
          <span className="max-w-[180px] truncate">
            {activeProjectName || "Sem projeto"}
          </span>
          <ChevronDown className="h-3 w-3 text-slate-500" />
        </button>

        <AnimatePresence>
          {openMenu === "project" && (
            <motion.div
              initial={{ opacity: 0, y: 6, scale: 0.98 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, y: 4, scale: 0.98 }}
              transition={{ duration: 0.14 }}
              className="absolute bottom-full left-0 z-[60] mb-2 w-64 rounded-2xl border border-tide-light/20 bg-[#0C1625] p-1.5 shadow-[inset_0_1px_0_rgba(186,230,253,0.08),0_20px_50px_-10px_rgba(0,0,0,0.92)]"
            >
              <div className="px-2.5 py-1.5 text-[10px] font-semibold uppercase tracking-wider text-slate-500">
                Projeto da conversa
              </div>
              <button
                type="button"
                onClick={async () => {
                  await onSelectProject("");
                  setOpenMenu("none");
                }}
                className={`flex w-full items-center justify-between rounded-xl px-2.5 py-2 text-left text-xs transition-colors ${
                  !selectedProjectDir
                    ? "bg-tide-action/18 text-slate-50"
                    : "text-slate-300 hover:bg-elevated"
                }`}
              >
                <span>Sem projeto (conversa livre)</span>
                {!selectedProjectDir && <Check className="h-3.5 w-3.5 text-tide-light" />}
              </button>

              {projects.length > 0 && (
                <>
                  <div className="my-1 h-px bg-tide-light/10" />

                  <div className="max-h-52 overflow-y-auto space-y-0.5">
                    {projects.map((proj) => {
                      const selected = proj.path === selectedProjectDir;
                      return (
                        <button
                          key={proj.id}
                          type="button"
                          onClick={async () => {
                            await onSelectProject(proj.path);
                            setOpenMenu("none");
                          }}
                          className={`flex w-full items-center justify-between gap-2 rounded-xl px-2.5 py-2 text-left text-xs transition-colors ${
                            selected
                              ? "bg-tide-action/18 text-slate-50"
                              : "text-slate-300 hover:bg-elevated"
                          }`}
                        >
                          <span className="inline-flex items-center gap-2 min-w-0">
                            <Folder className="h-3.5 w-3.5 shrink-0 text-tide-light/70" />
                            <span className="truncate">{proj.name}</span>
                          </span>
                          {selected && <Check className="h-3.5 w-3.5 shrink-0 text-tide-light" />}
                        </button>
                      );
                    })}
                  </div>
                </>
              )}

              <div className="mt-1 border-t border-tide-light/10 pt-1">
                <button
                  type="button"
                  onClick={() => {
                    setOpenMenu("none");
                    onOpenAddProject();
                  }}
                  className="flex w-full items-center gap-2 rounded-xl px-2.5 py-2 text-xs text-tide-light hover:bg-elevated transition-colors"
                >
                  <FolderPlus className="h-3.5 w-3.5" />
                  Adicionar projeto...
                </button>
              </div>
            </motion.div>
          )}
        </AnimatePresence>
      </div>

      {/* Searchable Branch Picker + Worktree (exact Image 3 design!) */}
      {selectedProjectDir && branchInfo?.is_git_repo && (
        <div className="relative">
          <button
            type="button"
            onClick={() => setOpenMenu((m) => (m === "branch" ? "none" : "branch"))}
            className={`inline-flex items-center gap-1.5 rounded-lg px-2 py-1 font-mono text-xs transition-colors ${
              openMenu === "branch"
                ? "bg-elevated text-slate-50"
                : "text-slate-200 hover:bg-elevated/60"
            }`}
          >
            <GitBranch className="h-3.5 w-3.5 text-tide-light" />
            <span className="max-w-[210px] truncate">{activeBranch || "main"}</span>
            {worktreePath && (
              <span className="rounded bg-tide-ready/15 border border-tide-ready/30 px-1.5 py-0.5 text-[9px] text-tide-ready">
                worktree
              </span>
            )}
            <ChevronDown className="h-3 w-3 text-slate-500" />
          </button>

          <AnimatePresence>
            {openMenu === "branch" && (
              <motion.div
                initial={{ opacity: 0, y: 6, scale: 0.98 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                exit={{ opacity: 0, y: 4, scale: 0.98 }}
                transition={{ duration: 0.14 }}
                className="absolute bottom-full left-0 z-[60] mb-2 w-80 rounded-2xl border border-tide-light/20 bg-[#0C1625] shadow-[inset_0_1px_0_rgba(186,230,253,0.08),0_22px_56px_-10px_rgba(0,0,0,0.94)] overflow-hidden"
              >
                {/* Search branches input */}
                <div className="flex items-center gap-2 border-b border-tide-light/10 px-3.5 py-2.5">
                  <Search className="h-3.5 w-3.5 text-slate-500" />
                  <input
                    type="text"
                    autoFocus
                    value={branchSearch}
                    onChange={(e) => setBranchSearch(e.target.value)}
                    placeholder="Buscar branches..."
                    className="w-full bg-transparent text-xs text-slate-100 placeholder:text-slate-500 focus:outline-none"
                  />
                </div>

                {/* Project folder header */}
                <div className="flex items-center gap-2 px-3.5 pt-2.5 pb-1.5 text-[11px] text-slate-400">
                  <Folder className="h-3.5 w-3.5 text-slate-500" />
                  <span className="truncate font-medium">{activeProjectName}</span>
                </div>

                {/* Branch list */}
                <div className="max-h-56 overflow-y-auto px-1.5 pb-2 space-y-0.5">
                  {filteredBranches.length === 0 ? (
                    <div className="px-3 py-3 text-center text-[11px] text-slate-500">
                      Nenhuma branch encontrada.
                    </div>
                  ) : (
                    filteredBranches.map((b) => {
                      const isCurrent = b === activeBranch;
                      return (
                        <button
                          key={b}
                          type="button"
                          onClick={async () => {
                            await onSelectBranch(b);
                            setOpenMenu("none");
                            setBranchSearch("");
                          }}
                          className={`flex w-full items-center justify-between gap-2 rounded-xl px-2.5 py-2 text-left font-mono text-xs transition-colors ${
                            isCurrent
                              ? "bg-tide-action/18 text-slate-50 font-semibold"
                              : "text-slate-300 hover:bg-elevated"
                          }`}
                        >
                          <span className="inline-flex items-center gap-2 min-w-0">
                            <GitBranch
                              className={`h-3.5 w-3.5 shrink-0 ${
                                isCurrent ? "text-tide-light" : "text-slate-500"
                              }`}
                            />
                            <span className="truncate">{b}</span>
                          </span>
                          {isCurrent && <Check className="h-3.5 w-3.5 shrink-0 text-tide-light" />}
                        </button>
                      );
                    })
                  )}
                </div>

                {/* Work in a New Worktree footer */}
                <div className="border-t border-tide-light/10 bg-abyss/55 p-2">
                  {!showWorktreeForm ? (
                    <button
                      type="button"
                      onClick={() => setShowWorktreeForm(true)}
                      className="flex w-full items-center gap-3 rounded-xl px-2.5 py-2 text-left hover:bg-elevated transition-colors"
                    >
                      <GitFork className="h-4 w-4 shrink-0 text-tide-light" />
                      <div>
                        <div className="text-xs font-medium text-slate-100">
                          Trabalhar em um Novo Worktree
                        </div>
                        <div className="text-[10px] text-slate-400">
                          Mantém seu checkout principal intacto
                        </div>
                      </div>
                    </button>
                  ) : (
                    <form
                      onSubmit={async (e) => {
                        e.preventDefault();
                        if (!worktreeBranch.trim() || creatingWt) return;
                        setCreatingWt(true);
                        try {
                          await onCreateWorktree(worktreeBranch.trim());
                          setWorktreeBranch("");
                          setShowWorktreeForm(false);
                          setOpenMenu("none");
                        } finally {
                          setCreatingWt(false);
                        }
                      }}
                      className="space-y-2 p-1"
                    >
                      <div className="text-[11px] font-medium text-slate-200">
                        Nome da branch para o novo worktree:
                      </div>
                      <div className="flex gap-1.5">
                        <input
                          type="text"
                          autoFocus
                          value={worktreeBranch}
                          onChange={(e) => setWorktreeBranch(e.target.value)}
                          placeholder="feat/minha-tarefa"
                          className="flex-1 rounded-lg border border-tide-light/18 bg-surface px-2.5 py-1.5 font-mono text-xs text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-tide-action"
                        />
                        <button
                          type="submit"
                          disabled={creatingWt || !worktreeBranch.trim()}
                          className="rounded-lg bg-tide-action px-3 py-1.5 text-xs font-semibold text-abyss hover:bg-tide-light disabled:opacity-45"
                        >
                          {creatingWt ? "..." : "Criar"}
                        </button>
                      </div>
                    </form>
                  )}
                </div>
              </motion.div>
            )}
          </AnimatePresence>
        </div>
      )}
    </div>
  );
});
