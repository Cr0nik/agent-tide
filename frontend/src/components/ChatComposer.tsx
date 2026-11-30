import { memo, useEffect, useId, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  ArrowUp,
  AudioLines,
  Check,
  ChevronDown,
  ClipboardList,
  Compass,
  Eye,
  FileText,
  Gauge,
  Globe,
  Layers,
  Loader2,
  Lock,
  Maximize2,
  MessageSquare,
  Mic,
  MicOff,
  Minimize2,
  Paperclip,
  Plus,
  Settings2,
  Shield,
  ShieldAlert,
  Sparkles,
  X,
} from "lucide-react";
import type {
  BranchInfo,
  ChatAttachment,
  ChatPermissionMode,
  ChatThread,
  OrchestratorSettings,
  ProjectItem,
  ProviderInfo,
} from "../types";
import { BranchPickerPopover } from "./BranchPickerPopover";
import { ToggleSwitch } from "./ui/ToggleSwitch";
import { Tooltip } from "./ui/Tooltip";

export type ChatWorkflowMode = "chat" | "plan" | "orchestrator";

interface ChatComposerProps {
  thread: ChatThread;
  providers: ProviderInfo[];
  projects: ProjectItem[];
  orchestratorSettings: OrchestratorSettings;
  branchInfo: BranchInfo | null;
  chatWidthClass: string;
  draft: string;
  setDraft: React.Dispatch<React.SetStateAction<string>>;
  stagedAttachments: ChatAttachment[];
  uploadingFiles: boolean;
  uploadError: string | null;
  isDragOverComposer: boolean;
  setIsDragOverComposer: React.Dispatch<React.SetStateAction<boolean>>;
  composerHeight: number;
  resizingComposer: boolean;
  isExpandedComposer: boolean;
  dictating: boolean;
  transcribingDictation: boolean;
  dictationError: string | null;
  busy: boolean;
  textareaRef: React.RefObject<HTMLTextAreaElement | null>;
  fileInputRef: React.RefObject<HTMLInputElement | null>;
  onSubmit: (e?: React.FormEvent) => Promise<void>;
  onAddFiles: (files: FileList | File[]) => Promise<void>;
  onRemoveStagedAttachment: (attachmentId: string) => Promise<void>;
  onDragResizeStart: (e: React.PointerEvent<HTMLDivElement>) => void;
  onToggleExpand: () => void;
  onToggleDictation: () => Promise<void>;
  onOpenCall: () => void;
  onUpdateThread: (patch: {
    provider?: string;
    model?: string;
    effort?: string;
    service_tier?: string;
    dry_run?: boolean;
    plan_mode?: boolean;
    orchestrator_enabled?: boolean;
    permission_mode?: ChatPermissionMode;
    web_search_enabled?: boolean;
    browser_enabled?: boolean;
  }) => Promise<void>;
  onSelectProjectOnChat: (projectDir: string) => Promise<void>;
  onSelectBranchOnChat: (branchName: string) => Promise<void>;
  onCreateWorktreeOnChat: (branchName: string) => Promise<void>;
  onOpenAddProject: () => void;
  onOpenOrchestratorSettings: () => void;
}

const POPOVER_MOTION = {
  initial: { opacity: 0, y: 6, scale: 0.98 },
  animate: { opacity: 1, y: 0, scale: 1 },
  exit: { opacity: 0, y: 4, scale: 0.98 },
  transition: { duration: 0.14, ease: "easeOut" as const },
};

const POPOVER_SURFACE =
  "rounded-2xl border border-tide-light/20 bg-[#0C1625] shadow-[inset_0_1px_0_rgba(186,230,253,0.08),0_22px_56px_-10px_rgba(0,0,0,0.92)]";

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
const DEFAULT_SPEED = { id: "default", label: "Padrão", description: "" };

interface PermissionOptionSpec {
  id: ChatPermissionMode;
  label: string;
  shortLabel: string;
  description: string;
  isDefault?: boolean;
  icon: typeof Shield;
  accentClass: string;
}

const PERMISSION_MODES: PermissionOptionSpec[] = [
  {
    id: "review",
    label: "Request Review",
    shortLabel: "Review",
    description: "Todo comando exige aprovação.",
    icon: Eye,
    accentClass: "text-slate-300",
  },
  {
    id: "default",
    label: "Default",
    shortLabel: "Default",
    description: "Pergunta antes de operações sensíveis.",
    icon: Lock,
    accentClass: "text-tide-glacial",
  },
  {
    id: "auto",
    label: "Auto",
    shortLabel: "Auto",
    description: "Decide automaticamente se comandos executam.",
    icon: Shield,
    accentClass: "text-tide-light",
  },
  {
    id: "turbo",
    label: "Turbo",
    shortLabel: "Turbo",
    description: "Executa comandos sem restrições.",
    isDefault: true,
    icon: ShieldAlert,
    accentClass: "text-tide-ready",
  },
];

interface WorkflowOptionSpec {
  id: ChatWorkflowMode;
  label: string;
  description: string;
  icon: typeof MessageSquare;
  triggerClass: string;
}

const WORKFLOW_MODES: WorkflowOptionSpec[] = [
  {
    id: "chat",
    label: "Chat",
    description: "Conversa direta com acesso ao projeto e ferramentas.",
    icon: MessageSquare,
    triggerClass: "text-slate-300 hover:bg-elevated/80 hover:text-slate-100",
  },
  {
    id: "plan",
    label: "Plan",
    description: "Planejamento somente leitura (/plan) antes de editar arquivos.",
    icon: ClipboardList,
    triggerClass: "bg-tide-amber/12 text-tide-amber hover:bg-tide-amber/20",
  },
  {
    id: "orchestrator",
    label: "Orquestrador",
    description: "Multi-agentes com Crítica & Premissas, Checkpoints e Failover.",
    icon: Layers,
    triggerClass: "bg-tide-action/15 text-tide-glacial hover:bg-tide-action/25",
  },
];

function formatFileSize(sizeBytes: number): string {
  if (sizeBytes < 1024) return `${sizeBytes} B`;
  if (sizeBytes < 1024 * 1024) return `${(sizeBytes / 1024).toFixed(1)} KB`;
  return `${(sizeBytes / (1024 * 1024)).toFixed(1)} MB`;
}

function shortModel(id: string): string {
  return id
    .replace("gemini-4-", "")
    .replace("gemini-3.8-", "3.8-")
    .replace("-xhigh", "")
    .replace("-high", "")
    .replace("-medium", "")
    .replace("-low", "");
}

function cleanModelDisplayName(label: string): string {
  return label.replace(/\s*\((Low|Medium|High|Extra High|XHigh|Max)\)\s*$/i, "").trim();
}

function ReasoningSlider({ options, effort, onCommit }: {
  options: string[];
  effort: string;
  onCommit: (effort: string) => Promise<void>;
}) {
  const id = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  const saveVersion = useRef(0);
  const [preview, setPreview] = useState<number | null>(null);
  const index = preview ?? Math.max(0, options.indexOf(effort));
  const max = Math.max(1, options.length - 1);
  const value = options[index] ?? effort;
  const label = EFFORT_LABELS[value] ?? value;

  useEffect(() => {
    const input = inputRef.current;
    if (!input) return;

    // Native change commits the drag on release. React onChange previews each step.
    const save = () => {
      const nextEffort = options[input.valueAsNumber];
      if (nextEffort === undefined) return;
      const version = ++saveVersion.current;
      const clearPreview = () => {
        if (saveVersion.current === version) setPreview(null);
      };
      void onCommit(nextEffort).then(clearPreview, clearPreview);
    };
    input.addEventListener("change", save);
    return () => input.removeEventListener("change", save);
  }, [onCommit, options]);

  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between px-1 text-xs">
        <label htmlFor={id} className="text-slate-400">Esforço de raciocínio</label>
        <span className="font-semibold text-violet-200">{label}</span>
      </div>
      <div className="relative grid h-8 items-center">
        <div aria-hidden="true" className="pointer-events-none absolute inset-x-0 top-1/2 h-5 -translate-y-1/2 overflow-hidden rounded-full border border-slate-200/10 bg-abyss">
          <div
            className="reasoning-slider-fill h-full rounded-full"
            style={{ width: `${options.length === 1 ? 100 : (index / max) * 100}%` }}
          />
        </div>
        <input
          ref={inputRef}
          id={id}
          type="range"
          className="reasoning-slider relative z-10 h-8 w-full rounded-full bg-transparent"
          min={0}
          max={max}
          value={index}
          aria-valuetext={label}
          disabled={options.length === 1}
          onChange={(event) => setPreview(event.currentTarget.valueAsNumber)}
          onPointerCancel={() => setPreview(null)}
        />
      </div>
    </div>
  );
}

export const ChatComposer = memo(function ChatComposer({
  thread,
  providers,
  projects,
  orchestratorSettings,
  branchInfo,
  chatWidthClass,
  draft,
  setDraft,
  stagedAttachments,
  uploadingFiles,
  uploadError,
  isDragOverComposer,
  setIsDragOverComposer,
  composerHeight,
  resizingComposer,
  isExpandedComposer,
  dictating,
  transcribingDictation,
  dictationError,
  busy,
  textareaRef,
  fileInputRef,
  onSubmit,
  onAddFiles,
  onRemoveStagedAttachment,
  onDragResizeStart,
  onToggleExpand,
  onToggleDictation,
  onOpenCall,
  onUpdateThread,
  onSelectProjectOnChat,
  onSelectBranchOnChat,
  onCreateWorktreeOnChat,
  onOpenAddProject,
  onOpenOrchestratorSettings,
}: ChatComposerProps) {
  const [openMenu, setOpenMenu] = useState<
    "none" | "tools" | "model" | "workflow" | "permissions"
  >("none");
  const speedSelectId = useId();
  const toolbarRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (openMenu === "none") return;
    const onDown = (e: MouseEvent) => {
      if (toolbarRef.current && !toolbarRef.current.contains(e.target as Node)) {
        setOpenMenu("none");
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpenMenu("none");
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [openMenu]);

  const currentProvider = useMemo(
    () => providers.find((p) => p.provider === thread.provider) ?? providers[0],
    [providers, thread.provider]
  );
  const modelOptions = useMemo(
    () => currentProvider?.available_models ?? [],
    [currentProvider]
  );
  const activeModelObj = useMemo(
    () => modelOptions.find((m) => m.id === thread.model),
    [modelOptions, thread.model]
  );
  const effortOptions = activeModelObj?.supported_efforts ?? currentProvider?.supported_efforts ?? DEFAULT_EFFORTS;
  const activeProfile = currentProvider?.profiles?.[orchestratorSettings.mode];

  const workflowMode: ChatWorkflowMode = thread.orchestrator_enabled
    ? "orchestrator"
    : thread.plan_mode
    ? "plan"
    : "chat";
  const workflowSpec =
    WORKFLOW_MODES.find((m) => m.id === workflowMode) ?? WORKFLOW_MODES[0];
  const WorkflowIcon = workflowSpec.icon;

  const permissionMode: ChatPermissionMode = thread.permission_mode ?? "turbo";
  const permSpec =
    PERMISSION_MODES.find((m) => m.id === permissionMode) ?? PERMISSION_MODES[3];
  const PermIcon = permSpec.icon;

  const webSearchEnabled = thread.web_search_enabled ?? true;
  const browserEnabled = thread.browser_enabled ?? true;
  const activeEffort = effortOptions.includes(thread.effort)
    ? thread.effort
    : activeModelObj?.default_effort ?? effortOptions[0];
  const activeEffortLabel = activeEffort ? EFFORT_LABELS[activeEffort] ?? activeEffort : "";
  const modelSpeeds = activeModelObj?.service_tiers ?? [];
  const speedOptions = modelSpeeds.some((tier) => tier.id === DEFAULT_SPEED.id)
    ? modelSpeeds
    : [DEFAULT_SPEED, ...modelSpeeds];
  const activeSpeed = speedOptions.find((tier) => tier.id === thread.service_tier)
    ?? speedOptions.find((tier) => tier.id === activeModelObj?.default_service_tier)
    ?? DEFAULT_SPEED;

  const handleProviderSelect = async (nextProvId: string) => {
    if (nextProvId === thread.provider) return;
    const prov = providers.find((p) => p.provider === nextProvId);
    const firstModel = prov?.available_models?.[0];
    await onUpdateThread({
      provider: nextProvId,
      model: firstModel?.id ?? prov?.models.planner ?? "",
      effort: firstModel?.default_effort ?? "xhigh",
      service_tier: "",
    });
  };

  const handleWorkflowSelect = (nextMode: ChatWorkflowMode) => {
    void onUpdateThread({
      plan_mode: nextMode === "plan",
      orchestrator_enabled: nextMode === "orchestrator",
    });
    setOpenMenu("none");
  };

  const handlePermissionSelect = (nextPerm: ChatPermissionMode) => {
    void onUpdateThread({ permission_mode: nextPerm });
    setOpenMenu("none");
  };

  const canSubmit =
    !busy && !uploadingFiles && (Boolean(draft.trim()) || stagedAttachments.length > 0);

  const imageAttachments = stagedAttachments.filter((a) => a.is_image);
  const fileAttachments = stagedAttachments.filter((a) => !a.is_image);

  return (
    <div className="px-6 pb-4 pt-1">
      {(dictationError || uploadError) && (
        <div
          className={`mx-auto mb-2 ${chatWidthClass} text-center text-[11px] text-tide-amber`}
        >
          {uploadError || dictationError}
        </div>
      )}

      <input
        ref={fileInputRef}
        type="file"
        multiple
        className="hidden"
        onChange={(e) => {
          if (e.target.files && e.target.files.length > 0) {
            void onAddFiles(e.target.files);
            e.target.value = "";
          }
        }}
      />

      {/* Unified Two-Tier Outer Shell (Context Strip + Inner Composer Card) */}
      <div
        className={`relative mx-auto ${chatWidthClass} rounded-[20px] border border-tide-light/15 bg-[#08101C]/95 p-1.5 shadow-[inset_0_1px_0_rgba(186,230,253,0.05),0_22px_56px_-18px_rgba(0,0,0,0.88)]`}
      >
        {/* Top Integrated Context Strip: Project + Branch + Drag Resize Grip + Expand */}
        <div className="relative flex items-center justify-between gap-2 px-2 pb-1.5 pt-0.5">
          <BranchPickerPopover
            variant="inline"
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

          {/* Centered Drag-to-Resize Handle */}
          <div
            role="separator"
            aria-orientation="horizontal"
            aria-label="Arraste para redimensionar o campo de prompt"
            onPointerDown={onDragResizeStart}
            onDoubleClick={onToggleExpand}
            title="Arraste para redimensionar (duplo clique expande/recolhe)"
            className="group absolute left-1/2 top-0 hidden h-full w-24 -translate-x-1/2 cursor-ns-resize items-center justify-center sm:flex"
          >
            <span className="h-1 w-10 rounded-full bg-tide-light/15 transition-colors group-hover:bg-tide-light/55" />
          </div>

          {/* Right Utilities: Dry-Run Badge (only when active) + Length + Expand */}
          <div className="flex items-center gap-1.5 shrink-0">
            {thread.dry_run && (
              <Tooltip
                align="right"
                text="Modo Simulação ativo (sem gastar cota). Clique para alternar para OAuth Real."
              >
                <button
                  type="button"
                  onClick={() => void onUpdateThread({ dry_run: false })}
                  className="inline-flex items-center gap-1 rounded-lg border border-tide-amber/30 bg-tide-amber/10 px-2 py-0.5 text-[11px] font-medium text-tide-amber hover:bg-tide-amber/20 transition-colors"
                >
                  <Sparkles className="h-3 w-3" />
                  <span>Simulação</span>
                </button>
              </Tooltip>
            )}

            {(draft.length > 120 || draft.includes("\n")) && (
              <span className="font-mono text-[10px] text-slate-500">
                {draft.split("\n").length}L · {draft.length}c
              </span>
            )}

            <Tooltip
              align="right"
              text={
                isExpandedComposer
                  ? "Recolher editor de prompt"
                  : "Expandir editor para prompts longos"
              }
            >
              <button
                type="button"
                onClick={onToggleExpand}
                aria-label={
                  isExpandedComposer ? "Recolher editor de prompt" : "Expandir editor de prompt"
                }
                className="inline-flex h-6 w-6 items-center justify-center rounded-lg text-slate-500 hover:bg-elevated/80 hover:text-tide-light transition-colors"
              >
                {isExpandedComposer ? (
                  <Minimize2 className="h-3.5 w-3.5" />
                ) : (
                  <Maximize2 className="h-3.5 w-3.5" />
                )}
              </button>
            </Tooltip>
          </div>
        </div>

        {/* Inner Composer Card */}
        <form
          onSubmit={(e) => void onSubmit(e)}
          onDragOver={(e) => {
            if (e.dataTransfer.types.includes("Files")) {
              e.preventDefault();
              if (!isDragOverComposer) setIsDragOverComposer(true);
            }
          }}
          onDragLeave={(e) => {
            if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
              setIsDragOverComposer(false);
            }
          }}
          onDrop={(e) => {
            if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
              e.preventDefault();
              setIsDragOverComposer(false);
              void onAddFiles(e.dataTransfer.files);
            }
          }}
          className={`relative rounded-[14px] border bg-[#0E1827] transition-colors ${
            isDragOverComposer
              ? "border-dashed border-tide-ready bg-[#0D1E2E] shadow-[0_0_28px_-6px_rgba(94,234,212,0.45)]"
              : resizingComposer
              ? "border-tide-light/45 select-none"
              : dictating
              ? "border-tide-ready/55 shadow-[0_0_24px_-4px_rgba(94,234,212,0.35)]"
              : workflowMode === "orchestrator"
              ? "border-tide-action/40 shadow-tideGlow"
              : workflowMode === "plan"
              ? "border-tide-amber/35 shadow-amberGlow"
              : "border-tide-light/15 focus-within:border-tide-light/30"
          }`}
        >
          {/* Compact Staged Attachments Strip */}
          {(stagedAttachments.length > 0 || uploadingFiles) && (
            <div className="flex flex-wrap items-center gap-2 border-b border-tide-light/10 px-3 py-2">
              {imageAttachments.map((att) => (
                <div
                  key={att.id}
                  className="group relative h-11 w-11 shrink-0 overflow-hidden rounded-lg border border-tide-light/20 bg-abyss"
                  title={`${att.original_name} (${formatFileSize(att.size_bytes)})`}
                >
                  <img
                    src={att.url}
                    alt={att.original_name}
                    className="h-full w-full object-cover"
                  />
                  <button
                    type="button"
                    onClick={() => void onRemoveStagedAttachment(att.id)}
                    aria-label={`Remover anexo ${att.original_name}`}
                    className="absolute right-0.5 top-0.5 flex h-4 w-4 items-center justify-center rounded-full bg-abyss/85 text-slate-200 opacity-0 transition-opacity hover:text-rose-400 group-hover:opacity-100"
                  >
                    <X className="h-2.5 w-2.5" />
                  </button>
                </div>
              ))}

              {fileAttachments.map((att) => (
                <div
                  key={att.id}
                  className="inline-flex max-w-[210px] items-center gap-1.5 rounded-lg border border-tide-light/15 bg-abyss/80 px-2 py-1.5 text-[11px] text-slate-200"
                >
                  <FileText className="h-3.5 w-3.5 shrink-0 text-tide-light" />
                  <span className="truncate">{att.original_name}</span>
                  <span className="shrink-0 font-mono text-[9.5px] text-slate-500">
                    {formatFileSize(att.size_bytes)}
                  </span>
                  <button
                    type="button"
                    onClick={() => void onRemoveStagedAttachment(att.id)}
                    aria-label={`Remover anexo ${att.original_name}`}
                    className="ml-0.5 text-slate-500 hover:text-rose-400 transition-colors"
                  >
                    <X className="h-3 w-3" />
                  </button>
                </div>
              ))}

              {uploadingFiles && (
                <span className="inline-flex items-center gap-1.5 rounded-lg border border-tide-action/30 bg-tide-action/10 px-2.5 py-1 text-[11px] text-tide-glacial">
                  <Loader2 className="h-3 w-3 animate-spin" />
                  Anexando...
                </span>
              )}
            </div>
          )}

          {/* Clean Prompt Textarea */}
          <div className="px-3.5 pt-3 pb-1">
            <textarea
              ref={textareaRef}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onPaste={(e) => {
                const pastedFiles: File[] = [];
                for (const item of Array.from(e.clipboardData.items)) {
                  if (item.kind === "file") {
                    const f = item.getAsFile();
                    if (f) pastedFiles.push(f);
                  }
                }
                if (pastedFiles.length > 0) {
                  e.preventDefault();
                  void onAddFiles(pastedFiles);
                }
              }}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  void onSubmit();
                }
              }}
              style={{ height: `${composerHeight}px` }}
              placeholder={
                isDragOverComposer
                  ? "Solte os arquivos aqui para anexar..."
                  : dictating
                  ? "Gravando microfone... clique no microfone para finalizar."
                  : transcribingDictation
                  ? "Transcrevendo áudio localmente..."
                  : workflowMode === "orchestrator"
                  ? "Descreva a tarefa para planejar com Crítica & Premissas e Checkpoints..."
                  : workflowMode === "plan"
                  ? "Descreva o que planejar em modo somente leitura (/plan)..."
                  : "Pergunte, cole prints ou arraste arquivos para o J.A.R.V.I.S..."
              }
              className="w-full resize-none bg-transparent text-sm leading-relaxed text-slate-100 placeholder:text-slate-500 focus:outline-none"
            />
          </div>

          {/* Single-Row Minimal Action Bar */}
          <div
            ref={toolbarRef}
            className="flex items-center justify-between gap-2 px-2.5 pb-2.5 pt-1"
          >
            {/* Left: [+] Attach & Tools + Unified [Model · Effort] Picker */}
            <div className="flex items-center gap-1 min-w-0">
              {/* [+] Tools & Attachments Menu */}
              <div className="relative">
                <Tooltip
                  align="left"
                  disabled={openMenu === "tools"}
                  text="Anexar arquivos e configurar ferramentas (Web, Navegador, Simulação)"
                >
                  <button
                    type="button"
                    aria-label="Anexar arquivos e ferramentas"
                    aria-expanded={openMenu === "tools"}
                    onClick={() =>
                      setOpenMenu((m) => (m === "tools" ? "none" : "tools"))
                    }
                    className={`relative inline-flex h-8 w-8 items-center justify-center rounded-xl transition-colors ${
                      openMenu === "tools"
                        ? "bg-elevated text-slate-50"
                        : "text-slate-400 hover:bg-elevated/80 hover:text-slate-100"
                    }`}
                  >
                    {uploadingFiles ? (
                      <Loader2 className="h-4 w-4 animate-spin text-tide-light" />
                    ) : (
                      <Plus className="h-4 w-4" />
                    )}
                    {stagedAttachments.length > 0 && (
                      <span className="absolute -right-0.5 -top-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-tide-action px-1 font-mono text-[9px] font-bold text-abyss">
                        {stagedAttachments.length}
                      </span>
                    )}
                  </button>
                </Tooltip>

                <AnimatePresence>
                  {openMenu === "tools" && (
                    <motion.div
                      {...POPOVER_MOTION}
                      className={`absolute bottom-full left-0 z-[60] mb-2 w-72 p-1.5 ${POPOVER_SURFACE}`}
                    >
                      <button
                        type="button"
                        disabled={uploadingFiles || busy}
                        onClick={() => {
                          setOpenMenu("none");
                          fileInputRef.current?.click();
                        }}
                        className="flex w-full items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-xs text-slate-200 hover:bg-elevated transition-colors disabled:opacity-45"
                      >
                        <Paperclip className="h-4 w-4 shrink-0 text-tide-light" />
                        <div className="min-w-0">
                          <div className="font-medium text-slate-100">
                            Anexar arquivos ou prints
                          </div>
                          <div className="text-[10.5px] text-slate-400">
                            Imagens, PDFs, código · ou cole Ctrl+V
                          </div>
                        </div>
                      </button>

                      <div className="my-1.5 h-px bg-tide-light/10" />

                      <div className="px-2.5 pb-1 text-[10px] font-semibold uppercase tracking-wider text-slate-500">
                        Ferramentas da sessão
                      </div>

                      <div className="space-y-0.5">
                        <div className="flex items-center justify-between gap-2 rounded-xl px-2.5 py-2 hover:bg-elevated/60">
                          <div className="flex items-center gap-2.5 min-w-0">
                            <Globe
                              className={`h-4 w-4 shrink-0 ${
                                webSearchEnabled ? "text-tide-light" : "text-slate-500"
                              }`}
                            />
                            <div className="min-w-0">
                              <div className="text-xs font-medium text-slate-200">
                                Pesquisa Web
                              </div>
                              <div className="text-[10.5px] text-slate-400">
                                Consultar páginas e buscas online
                              </div>
                            </div>
                          </div>
                          <ToggleSwitch
                            size="sm"
                            checked={webSearchEnabled}
                            onChange={(next) =>
                              void onUpdateThread({ web_search_enabled: next })
                            }
                            ariaLabel="Alternar Pesquisa Web"
                          />
                        </div>

                        <div className="flex items-center justify-between gap-2 rounded-xl px-2.5 py-2 hover:bg-elevated/60">
                          <div className="flex items-center gap-2.5 min-w-0">
                            <Compass
                              className={`h-4 w-4 shrink-0 ${
                                browserEnabled ? "text-tide-ready" : "text-slate-500"
                              }`}
                            />
                            <div className="min-w-0">
                              <div className="text-xs font-medium text-slate-200">
                                Navegador
                              </div>
                              <div className="text-[10.5px] text-slate-400">
                                Controle de Chrome e automação
                              </div>
                            </div>
                          </div>
                          <ToggleSwitch
                            size="sm"
                            checked={browserEnabled}
                            onChange={(next) =>
                              void onUpdateThread({ browser_enabled: next })
                            }
                            ariaLabel="Alternar Navegador"
                          />
                        </div>

                        <div className="flex items-center justify-between gap-2 rounded-xl px-2.5 py-2 hover:bg-elevated/60">
                          <div className="flex items-center gap-2.5 min-w-0">
                            <Sparkles
                              className={`h-4 w-4 shrink-0 ${
                                thread.dry_run ? "text-tide-amber" : "text-tide-ready"
                              }`}
                            />
                            <div className="min-w-0">
                              <div className="text-xs font-medium text-slate-200">
                                {thread.dry_run ? "Simulação (Dry-Run)" : "OAuth Real"}
                              </div>
                              <div className="text-[10.5px] text-slate-400">
                                {thread.dry_run
                                  ? "Sem gastar cota da assinatura"
                                  : "Executando via assinatura autenticada"}
                              </div>
                            </div>
                          </div>
                          <ToggleSwitch
                            size="sm"
                            accent="amber"
                            checked={thread.dry_run}
                            onChange={(next) => void onUpdateThread({ dry_run: next })}
                            ariaLabel="Alternar Modo Simulação"
                          />
                        </div>
                      </div>
                    </motion.div>
                  )}
                </AnimatePresence>
              </div>

              {/* Unified Provider + Model + Effort Selector */}
              <div className="relative min-w-0">
                <button
                  type="button"
                  aria-label="Selecionar provedor, modelo e esforço"
                  aria-expanded={openMenu === "model"}
                  onClick={() =>
                    setOpenMenu((m) => (m === "model" ? "none" : "model"))
                  }
                  className={`inline-flex max-w-full items-center gap-1.5 rounded-xl px-2.5 py-1.5 text-xs transition-colors select-none ${
                    openMenu === "model"
                      ? "bg-elevated text-slate-50"
                      : "text-slate-200 hover:bg-elevated/75 hover:text-slate-50"
                  }`}
                >
                  <span
                    className={`h-2 w-2 shrink-0 rounded-full ${
                      currentProvider?.authenticated
                        ? "bg-tide-ready shadow-[0_0_6px_rgba(94,234,212,0.55)]"
                        : "bg-tide-amber"
                    }`}
                  />
                  {workflowMode === "orchestrator" ? (
                    <span className="truncate font-medium">
                      {currentProvider?.display_name ?? thread.provider}
                      <span className="ml-1.5 font-normal text-slate-400">
                        {orchestratorSettings.mode === "power"
                          ? "Máximo"
                          : orchestratorSettings.mode === "eco"
                          ? "Eco"
                          : "Padrão"}
                        {activeProfile
                          ? ` · ${shortModel(activeProfile.planner.model)} → ${shortModel(
                              activeProfile.executor.model
                            )}`
                          : ""}
                      </span>
                    </span>
                  ) : (
                    <>
                      <span className="truncate font-medium text-slate-100">
                        {activeModelObj
                          ? cleanModelDisplayName(activeModelObj.label)
                          : thread.model || currentProvider?.display_name}
                      </span>
                      {activeEffortLabel && (
                        <>
                          <span className="hidden shrink-0 text-slate-400 sm:inline">
                            {activeEffortLabel}
                          </span>
                          <Gauge className="hidden h-3.5 w-3.5 shrink-0 text-tide-amber/80 sm:inline" />
                        </>
                      )}
                    </>
                  )}
                  <ChevronDown
                    className={`h-3.5 w-3.5 shrink-0 text-slate-500 transition-transform duration-150 ${
                      openMenu === "model" ? "rotate-180 text-tide-light" : ""
                    }`}
                  />
                </button>

                <AnimatePresence>
                  {openMenu === "model" && (
                    <motion.div
                      {...POPOVER_MOTION}
                      className={`absolute bottom-full left-0 z-[60] mb-2 w-[310px] p-2 ${POPOVER_SURFACE}`}
                    >
                      {/* Provider Tabs */}
                      <div className="mb-2 grid grid-cols-3 gap-1 rounded-xl bg-abyss/80 p-1">
                        {providers.map((p) => {
                          const selected = p.provider === thread.provider;
                          return (
                            <button
                              key={p.provider}
                              type="button"
                              onClick={() => void handleProviderSelect(p.provider)}
                              className={`inline-flex items-center justify-center gap-1.5 rounded-lg px-2 py-1.5 text-[11px] font-medium transition-colors ${
                                selected
                                  ? "bg-elevated text-slate-50 shadow-sm"
                                  : "text-slate-400 hover:text-slate-200"
                              }`}
                            >
                              <span
                                className={`h-1.5 w-1.5 rounded-full ${
                                  p.authenticated ? "bg-tide-ready" : "bg-tide-amber"
                                }`}
                              />
                              <span className="truncate">{p.display_name}</span>
                            </button>
                          );
                        })}
                      </div>

                      {workflowMode === "orchestrator" ? (
                        <div className="space-y-2 px-1 py-1">
                          <div className="rounded-xl border border-tide-light/15 bg-abyss/60 p-2.5 text-[11px] text-slate-300 leading-relaxed">
                            No modo <span className="font-semibold text-tide-glacial">Orquestrador</span>, os modelos são gerenciados pelo perfil global (
                            <span className="font-mono text-tide-light">
                              {orchestratorSettings.mode}
                            </span>
                            ) com failover entre assinaturas.
                          </div>
                          <button
                            type="button"
                            onClick={() => {
                              setOpenMenu("none");
                              onOpenOrchestratorSettings();
                            }}
                            className="flex w-full items-center justify-center gap-1.5 rounded-xl border border-tide-light/15 bg-elevated px-3 py-2 text-xs font-medium text-tide-glacial hover:border-tide-action/40 transition-colors"
                          >
                            <Settings2 className="h-3.5 w-3.5" />
                            Configurar perfil do Orquestrador
                          </button>
                        </div>
                      ) : (
                        <>
                          {/* Model List */}
                          <div className="max-h-[min(13rem,34dvh)] space-y-0.5 overflow-y-auto pr-0.5">
                            {modelOptions.map((m) => {
                              const isSelected = m.id === thread.model;
                              return (
                                <button
                                  key={m.id}
                                  type="button"
                                  aria-pressed={isSelected}
                                  onClick={() => {
                                    if (isSelected) return;
                                    void onUpdateThread({
                                      model: m.id,
                                      effort: m.default_effort ?? thread.effort,
                                      service_tier: "",
                                    });
                                  }}
                                  className={`flex w-full items-center justify-between gap-2 rounded-xl px-2.5 py-2 text-left text-xs transition-colors ${
                                    isSelected
                                      ? "bg-tide-action/15 text-slate-50"
                                      : "text-slate-300 hover:bg-elevated/90 hover:text-slate-100"
                                  }`}
                                >
                                  <span className="truncate font-medium">
                                    {cleanModelDisplayName(m.label)}
                                  </span>
                                  <span className="flex items-center gap-1.5 shrink-0">
                                    {(!m.supported_efforts || m.supported_efforts.length > 0) && m.default_effort && (
                                      <span className="rounded-md bg-abyss/80 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                                        {m.default_effort}
                                      </span>
                                    )}
                                    {isSelected && (
                                      <Check className="h-3.5 w-3.5 text-tide-light" />
                                    )}
                                  </span>
                                </button>
                              );
                            })}
                          </div>

                          {(effortOptions.length > 0 || speedOptions.length > 1) && (
                            <div className="mt-2 space-y-2 border-t border-tide-light/10 px-1 pt-2">
                              {effortOptions.length > 0 && (
                                <ReasoningSlider
                                  key={`${thread.id}:${thread.provider}:${thread.model}:${effortOptions.join(",")}`}
                                  options={effortOptions}
                                  effort={activeEffort ?? effortOptions[0]}
                                  onCommit={(effort) => onUpdateThread({ effort })}
                                />
                              )}
                              {speedOptions.length > 1 && (
                                <div className="flex items-center justify-between gap-3 px-1 text-xs text-slate-400">
                                  <label htmlFor={speedSelectId}>Velocidade</label>
                                  <select
                                    id={speedSelectId}
                                    title={activeSpeed.description}
                                    value={activeSpeed.id}
                                    onChange={(event) => void onUpdateThread({ service_tier: event.currentTarget.value })}
                                    className="max-w-[60%] rounded-md border border-tide-light/20 bg-abyss px-2 py-1 text-slate-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-tide-light"
                                  >
                                    {speedOptions.map((tier) => (
                                      <option key={tier.id} value={tier.id}>{tier.label}</option>
                                    ))}
                                  </select>
                                </div>
                              )}
                            </div>
                          )}
                        </>
                      )}
                    </motion.div>
                  )}
                </AnimatePresence>
              </div>
            </div>

            {/* Right: Workflow Mode + Local Permissions Mode + Mic + Voice Call + Send */}
            <div className="flex items-center gap-1 shrink-0">
              {/* Workflow Mode Trigger (Chat / Plan / Orquestrador) */}
              <div className="relative">
                <button
                  type="button"
                  aria-label="Selecionar modo do chat"
                  aria-expanded={openMenu === "workflow"}
                  onClick={() =>
                    setOpenMenu((m) => (m === "workflow" ? "none" : "workflow"))
                  }
                  className={`inline-flex items-center gap-1.5 rounded-xl px-2.5 py-1.5 text-xs font-medium transition-colors select-none ${
                    openMenu === "workflow"
                      ? "bg-elevated text-slate-50"
                      : workflowSpec.triggerClass
                  }`}
                >
                  <WorkflowIcon className="h-3.5 w-3.5 shrink-0" />
                  <span>{workflowSpec.label}</span>
                  <ChevronDown
                    className={`h-3 w-3 opacity-60 transition-transform duration-150 ${
                      openMenu === "workflow" ? "rotate-180" : ""
                    }`}
                  />
                </button>

                <AnimatePresence>
                  {openMenu === "workflow" && (
                    <motion.div
                      {...POPOVER_MOTION}
                      className={`absolute bottom-full right-0 z-[60] mb-2 w-72 p-1.5 ${POPOVER_SURFACE}`}
                    >
                      <div className="px-2.5 py-1.5 text-[11px] font-medium text-slate-400">
                        Modo da conversa
                      </div>
                      <div className="space-y-0.5">
                        {WORKFLOW_MODES.map((opt) => {
                          const Icon = opt.icon;
                          const selected = opt.id === workflowMode;
                          return (
                            <button
                              key={opt.id}
                              type="button"
                              onClick={() => handleWorkflowSelect(opt.id)}
                              className={`flex w-full items-start justify-between gap-2.5 rounded-xl px-2.5 py-2 text-left transition-colors ${
                                selected
                                  ? "bg-tide-action/15 text-slate-50"
                                  : "text-slate-300 hover:bg-elevated/90"
                              }`}
                            >
                              <div className="flex items-start gap-2.5 min-w-0">
                                <Icon
                                  className={`mt-0.5 h-4 w-4 shrink-0 ${
                                    opt.id === "plan"
                                      ? "text-tide-amber"
                                      : opt.id === "orchestrator"
                                      ? "text-tide-light"
                                      : "text-slate-300"
                                  }`}
                                />
                                <div className="min-w-0">
                                  <div className="text-xs font-medium text-slate-100">
                                    {opt.label}
                                  </div>
                                  <div className="mt-0.5 text-[11px] leading-snug text-slate-400">
                                    {opt.description}
                                  </div>
                                </div>
                              </div>
                              {selected && (
                                <Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-tide-light" />
                              )}
                            </button>
                          );
                        })}
                      </div>
                    </motion.div>
                  )}
                </AnimatePresence>
              </div>

              {/* Local Permissions Trigger (Request Review / Default / Auto / Turbo) */}
              <div className="relative">
                <button
                  type="button"
                  aria-label="Selecionar permissões locais"
                  aria-expanded={openMenu === "permissions"}
                  onClick={() =>
                    setOpenMenu((m) => (m === "permissions" ? "none" : "permissions"))
                  }
                  className={`inline-flex items-center gap-1.5 rounded-xl px-2.5 py-1.5 text-xs font-medium transition-colors select-none ${
                    openMenu === "permissions"
                      ? "bg-elevated text-slate-50"
                      : "text-slate-300 hover:bg-elevated/80 hover:text-slate-100"
                  } ${workflowMode === "plan" ? "opacity-60" : ""}`}
                >
                  <PermIcon className={`h-3.5 w-3.5 shrink-0 ${permSpec.accentClass}`} />
                  <span>{permSpec.shortLabel}</span>
                  <ChevronDown
                    className={`h-3 w-3 text-slate-500 transition-transform duration-150 ${
                      openMenu === "permissions" ? "rotate-180 text-tide-light" : ""
                    }`}
                  />
                </button>

                <AnimatePresence>
                  {openMenu === "permissions" && (
                    <motion.div
                      {...POPOVER_MOTION}
                      className={`absolute bottom-full right-0 z-[60] mb-2 w-[290px] p-1.5 ${POPOVER_SURFACE}`}
                    >
                      <div className="flex items-center justify-between px-2.5 py-1.5">
                        <span className="text-[11px] font-medium text-slate-400">
                          Permissões Locais
                        </span>
                        {workflowMode === "plan" && (
                          <span className="rounded bg-tide-amber/15 px-1.5 py-0.5 text-[9.5px] font-medium text-tide-amber">
                            Plan = somente leitura
                          </span>
                        )}
                      </div>

                      <div className="space-y-0.5">
                        {PERMISSION_MODES.map((opt) => {
                          const Icon = opt.icon;
                          const selected = opt.id === permissionMode;
                          return (
                            <button
                              key={opt.id}
                              type="button"
                              onClick={() => handlePermissionSelect(opt.id)}
                              className={`flex w-full items-start justify-between gap-2.5 rounded-xl px-2.5 py-2 text-left transition-colors ${
                                selected
                                  ? "bg-tide-action/15 text-slate-50"
                                  : "text-slate-300 hover:bg-elevated/90"
                              }`}
                            >
                              <div className="flex items-start gap-2.5 min-w-0">
                                <Icon
                                  className={`mt-0.5 h-4 w-4 shrink-0 ${opt.accentClass}`}
                                />
                                <div className="min-w-0">
                                  <div className="flex items-center gap-1.5">
                                    <span className="text-xs font-medium text-slate-100">
                                      {opt.label}
                                    </span>
                                    {opt.isDefault && (
                                      <span className="rounded-md bg-elevated px-1.5 py-0.5 text-[9.5px] font-medium text-slate-400">
                                        Default
                                      </span>
                                    )}
                                  </div>
                                  <div className="mt-0.5 text-[11px] leading-snug text-slate-400">
                                    {opt.description}
                                  </div>
                                </div>
                              </div>
                              {selected && (
                                <Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-tide-light" />
                              )}
                            </button>
                          );
                        })}
                      </div>
                    </motion.div>
                  )}
                </AnimatePresence>
              </div>

              <div className="mx-0.5 h-4 w-px bg-tide-light/10" />

              {/* Microphone Dictation */}
              <Tooltip
                align="right"
                text={
                  dictating
                    ? "Parar gravação e transcrever"
                    : transcribingDictation
                    ? "Transcrevendo áudio..."
                    : "Ditar prompt pelo microfone"
                }
              >
                <button
                  type="button"
                  onClick={() => void onToggleDictation()}
                  disabled={transcribingDictation}
                  aria-label={dictating ? "Parar ditado por voz" : "Ditar prompt pelo microfone"}
                  className={`inline-flex h-8 w-8 items-center justify-center rounded-xl transition-colors ${
                    dictating
                      ? "bg-tide-ready/20 text-tide-ready animate-pulse"
                      : transcribingDictation
                      ? "bg-tide-action/15 text-tide-light"
                      : "text-slate-400 hover:bg-elevated/80 hover:text-slate-100"
                  }`}
                >
                  {transcribingDictation ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : dictating ? (
                    <MicOff className="h-4 w-4" />
                  ) : (
                    <Mic className="h-4 w-4" />
                  )}
                </button>
              </Tooltip>

              {/* Real-Time J.A.R.V.I.S Voice Call */}
              <Tooltip
                align="right"
                text="Modo Ligação: conversa por voz em tempo real com o J.A.R.V.I.S"
              >
                <button
                  type="button"
                  onClick={onOpenCall}
                  aria-label="Abrir modo ligação em tempo real com J.A.R.V.I.S"
                  className="inline-flex h-8 w-8 items-center justify-center rounded-xl text-tide-ready/85 hover:bg-tide-ready/15 hover:text-tide-ready transition-colors"
                >
                  <AudioLines className="h-4 w-4" />
                </button>
              </Tooltip>

              {/* Circular Primary Send Button (anchored far right) */}
              <button
                type="submit"
                disabled={!canSubmit}
                aria-label={
                  busy
                    ? "Processando"
                    : workflowMode === "orchestrator" || workflowMode === "plan"
                    ? "Planejar"
                    : "Enviar mensagem"
                }
                title={
                  workflowMode === "orchestrator" || workflowMode === "plan"
                    ? "Planejar (Enter)"
                    : "Enviar (Enter)"
                }
                className="ml-0.5 inline-flex h-8 w-8 items-center justify-center rounded-full bg-tide-action text-abyss shadow-[0_0_16px_-2px_rgba(56,189,248,0.45)] transition-all hover:bg-tide-light disabled:opacity-35 disabled:shadow-none"
              >
                {busy ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <ArrowUp className="h-4 w-4 stroke-[2.5]" />
                )}
              </button>
            </div>
          </div>
        </form>
      </div>
    </div>
  );
});
