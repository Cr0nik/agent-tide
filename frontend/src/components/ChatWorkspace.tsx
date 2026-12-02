import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { ChatResponse } from "./ChatResponse";
import { downloadChatFile, ImageLightbox, type PreviewImage } from "./ImageLightbox";
import { sanitizeAssistantMessage } from "../formatMessage";
import {
  AlertCircle,
  Check,
  ClipboardList,
  Copy,
  FileText,
  Pencil,
  X,
  GitBranch,
  Loader2,
  RotateCcw,
  Square,
  User,
  Volume2,
  VolumeX,
} from "lucide-react";
import { api } from "../api";
import type {
  AppUserSettings,
  BranchInfo,
  ChatAttachment,
  ChatMessage,
  ChatPermissionMode,
  PlanReviewAction,
  ChatSnapshot,
  ExecutionMode,
  GitDiffSummary,
  OrchestratorSettings,
  ProjectItem,
  ProviderInfo,
} from "../types";
import {
  getPreferredAudioMimeType,
  getSpeechRecognitionCtor,
  playJarvisSpeech,
  transcribeAudioBlob,
  type SpeechPlaybackHandle,
  type SpeechRecognitionLike,
} from "../voice";
import { getChatColorSpec } from "../chatColors";
import {
  ORCHESTRATOR_MODE_LABELS,
  PERMISSION_MODE_LABELS,
  findModel,
  resolveSpeedOptions,
  speedTierLabel,
} from "../modelOptions";
import { ChatComposer } from "./ChatComposer";
import { InlineOrchestratorCard } from "./InlineOrchestratorCard";
import { JarvisCallOverlay } from "./JarvisCallOverlay";
import { JarvisOrbCanvas } from "./JarvisOrbCanvas";
import { Tooltip } from "./ui/Tooltip";

const CALM_SPRING = { type: "spring" as const, stiffness: 140, damping: 26, mass: 0.9 };

export interface LiveTurnInfo {
  provider: string;
  model?: string;
  effort?: string;
  failoverFrom?: string;
}

interface ChatWorkspaceProps {
  snapshot: ChatSnapshot;
  isDraft?: boolean;
  providers: ProviderInfo[];
  projects: ProjectItem[];
  orchestratorSettings: OrchestratorSettings;
  appSettings: AppUserSettings;
  branchInfo: BranchInfo | null;
  sseConnected: boolean;
  diffSummary: GitDiffSummary | null;
  busySince?: number;
  stopping?: boolean;
  liveActivity?: string;
  liveTurn?: LiveTurnInfo;
  onSendMessage: (
    content: string,
    attachmentIds?: string[],
    localFiles?: File[]
  ) => Promise<string | null>;
  onReviewPlan: (id: string, content: string | undefined, action: PlanReviewAction) => Promise<boolean>;
  onRetryMessage: (messageId: string) => Promise<void>;
  onEditMessage: (messageId: string, content: string) => Promise<boolean>;
  onStopChat: () => Promise<void>;
  onEnsureThread?: () => Promise<string | null>;
  onRefreshAfterVoiceTurn: () => Promise<void>;
  onUpdateAppSettings: (patch: Partial<AppUserSettings>) => Promise<boolean>;
  onUpdateThread: (patch: {
    kind?: "normal" | "project_branch";
    project_dir?: string;
    provider?: string;
    model?: string;
    effort?: string;
    service_tier?: string;
    branch_name?: string;
    worktree_path?: string;
    dry_run?: boolean;
    plan_mode?: boolean;
    orchestrator_enabled?: boolean;
    orchestrator_mode?: ExecutionMode;
    permission_mode?: ChatPermissionMode;
    web_search_enabled?: boolean;
    browser_enabled?: boolean;
  }) => Promise<void>;
  onSelectProjectOnChat: (projectDir: string) => Promise<void>;
  onSelectBranchOnChat: (branchName: string) => Promise<void>;
  onCreateWorktreeOnChat: (branchName: string) => Promise<void>;
  onOpenAddProject: () => void;
  onInspectSubscription: (providerId: string) => void;
  onApproveRun: (note: string) => Promise<void>;
  onAdjustRun: (feedback: string) => Promise<void>;
  onResumeFlaw: (note: string, action: "continue" | "replan") => Promise<void>;
  onPauseRun: () => Promise<void>;
  onResumeRun: () => Promise<void>;
  onFailoverRun: () => Promise<void>;
  onRefreshDiff: () => Promise<void>;
  onCallOpenChange?: (open: boolean) => void;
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

const tokenNumber = new Intl.NumberFormat("pt-BR");
const secondNumber = new Intl.NumberFormat("pt-BR", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const CHAT_ORB_SIZE = 38;

function formatResponseDuration(durationMs: number): string {
  const seconds = durationMs / 1000;
  if (seconds < 60) return `${secondNumber.format(seconds)} s`;
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor(seconds / 60) % 60;
  return `${hours ? `${hours} h ` : ""}${minutes} min ${Math.floor(seconds % 60)} s`;
}

function intCount(value: unknown): number | undefined {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : undefined;
}

function responseMetrics(metadata: ChatMessage["metadata"]): string[] {
  const metrics: string[] = [];
  const durationMs = metadata.duration_ms;
  if (typeof durationMs === "number" && Number.isFinite(durationMs) && durationMs >= 0) {
    metrics.push(`Tempo: ${formatResponseDuration(durationMs)}`);
  }
  const usage = typeof metadata.usage === "object" && metadata.usage !== null
    ? metadata.usage as Record<string, unknown>
    : undefined;

  let inp = intCount(usage?.input_tokens);
  const out = intCount(usage?.output_tokens);
  const cache = intCount(usage?.cache_read_tokens);
  let total = intCount(usage?.total_tokens);

  // Historical `agy` replies stored uncached input separately from cache_read_tokens.
  if (inp !== undefined && cache !== undefined && cache > inp) {
    inp += cache;
    if (total !== undefined && out !== undefined && total < inp + out) {
      total = inp + out;
    }
  }
  if (total === undefined && (inp !== undefined || out !== undefined)) {
    total = (inp ?? 0) + (out ?? 0);
  }

  if (total !== undefined && total > 0) {
    const parts: string[] = [];
    if (inp !== undefined && inp > 0) parts.push(`${tokenNumber.format(inp)} entrada`);
    if (out !== undefined && out > 0) parts.push(`${tokenNumber.format(out)} saída`);
    if (cache !== undefined && cache > 0) parts.push(`${tokenNumber.format(cache)} em cache`);
    const detail = parts.length > 0 ? ` (${parts.join(" · ")})` : "";
    metrics.push(`${tokenNumber.format(total)} tokens${detail}`);
  } else if (metadata.dry_run === true) {
    metrics.push("0 tokens");
  } else if (metrics.length || usage) {
    metrics.push("Tokens indisponíveis");
  }
  return metrics;
}

/** Isolated 10Hz elapsed clock so thinking ticks never re-render the message history. */
const ThinkingElapsedClock = memo(function ThinkingElapsedClock({ startedAt }: { startedAt?: number }) {
  const [elapsed, setElapsed] = useState(() => startedAt === undefined ? 0 : performance.now() - startedAt);
  useEffect(() => {
    const started = startedAt ?? performance.now();
    const id = setInterval(() => {
      if (document.visibilityState === "visible") {
        setElapsed(performance.now() - started);
      }
    }, 100);
    return () => clearInterval(id);
  }, [startedAt]);
  return <span className="font-mono text-[10px] text-tide-light">{formatResponseDuration(elapsed)}</span>;
});

function formatFileSize(sizeBytes: number): string {
  if (sizeBytes < 1024) return `${sizeBytes} B`;
  if (sizeBytes < 1024 * 1024) return `${(sizeBytes / 1024).toFixed(1)} KB`;
  return `${(sizeBytes / (1024 * 1024)).toFixed(1)} MB`;
}

function extractMessageAttachments(meta: Record<string, unknown> | undefined): ChatAttachment[] {
  const raw = meta?.attachments;
  if (!Array.isArray(raw)) return [];
  return raw.filter(
    (item): item is ChatAttachment =>
      Boolean(item) &&
      typeof item === "object" &&
      typeof (item as ChatAttachment).id === "string" &&
      typeof (item as ChatAttachment).original_name === "string"
  );
}

const MessageAttachmentsView = memo(function MessageAttachmentsView({
  attachments,
}: {
  attachments: ChatAttachment[];
}) {
  const [previewImage, setPreviewImage] = useState<PreviewImage | null>(null);
  if (attachments.length === 0) return null;
  const images = attachments.filter((a) => a.is_image);
  const files = attachments.filter((a) => !a.is_image);
  return (
    <div className="mb-2.5 space-y-2">
      {images.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {images.map((img) => (
            <button
              key={img.id}
              type="button"
              onClick={() => setPreviewImage({ src: img.url, name: img.original_name })}
              title={`${img.original_name} (${formatFileSize(img.size_bytes)}) — clique para visualizar ou baixar`}
              className="group relative block cursor-zoom-in overflow-hidden rounded-xl border border-tide-light/20 bg-abyss/80 text-left transition-colors hover:border-tide-light/40"
            >
              <img
                src={img.url}
                alt={img.original_name}
                loading="lazy"
                className="max-h-44 max-w-[220px] object-cover transition-opacity group-hover:opacity-90"
              />
              <span className="absolute inset-x-0 bottom-0 truncate bg-abyss/80 px-2 py-0.5 text-[10px] text-slate-200">
                {img.original_name}
              </span>
            </button>
          ))}
        </div>
      )}
      {files.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {files.map((f) => (
            <button
              key={f.id}
              type="button"
              onClick={() => void downloadChatFile(f.url, f.original_name)}
              className="inline-flex max-w-[240px] items-center gap-1.5 rounded-xl border border-tide-light/18 bg-abyss/75 px-2.5 py-1.5 text-[11px] text-tide-glacial hover:border-tide-light/40 transition-colors"
              title={`${f.original_name} (${formatFileSize(f.size_bytes)}) — baixar`}
            >
              <FileText className="h-3.5 w-3.5 shrink-0 text-tide-light" />
              <span className="truncate">{f.original_name}</span>
              <span className="shrink-0 font-mono text-[9.5px] text-slate-400">
                {formatFileSize(f.size_bytes)}
              </span>
            </button>
          ))}
        </div>
      )}
      <ImageLightbox image={previewImage} onClose={() => setPreviewImage(null)} />
    </div>
  );
});

interface ChatMessageItemProps {
  message: ChatMessage;
  isSpeaking: boolean;
  onSpeak: (msgId: string, content: string) => void;
  onRetry?: (messageId: string) => Promise<void>;
  onEdit?: ChatWorkspaceProps["onEditMessage"];
  onReviewPlan?: ChatWorkspaceProps["onReviewPlan"];
}

const ChatMessageItem = memo(function ChatMessageItem({
  message: m,
  isSpeaking,
  onSpeak,
  onRetry,
  onEdit,
  onReviewPlan,
}: ChatMessageItemProps) {
  const [editing, setEditing] = useState(false);
  const [edited, setEdited] = useState("");
  const [copyState, setCopyState] = useState<"idle" | "copied" | "error">("idle");
  const copyTimerRef = useRef<number | null>(null);
  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
    };
  }, []);
  const handleCopyMessage = async () => {
    if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
    try {
      const payload = m.role === "user" ? m.content : sanitizeAssistantMessage(m.content);
      await navigator.clipboard.writeText(payload);
      setCopyState("copied");
      copyTimerRef.current = window.setTimeout(() => setCopyState("idle"), 1800);
    } catch {
      setCopyState("error");
      copyTimerRef.current = window.setTimeout(() => setCopyState("idle"), 2400);
    }
  };
  const isUser = m.role === "user";
  const isStoppedMessage = !isUser && Boolean(m.metadata?.stopped);
  const displayMessage = useMemo(() => {
    if (!isStoppedMessage) return m;
    const stripped = m.content.replace(/(?:^|\n\n)⏹️?\s*Execução interrompida pelo usuário\.\s*$/, "").trim();
    return stripped === m.content ? m : { ...m, content: stripped };
  }, [isStoppedMessage, m]);
  const attachments = extractMessageAttachments(m.metadata);
  const metrics = m.role === "assistant" ? responseMetrics(m.metadata) : [];
  return (
    <div
      className={`chat-msg-item chat-msg-enter flex gap-3.5 ${
        isUser ? "justify-end" : "justify-start"
      }`}
    >
      {!isUser && (
        <div className="shrink-0" aria-hidden="true">
          <JarvisOrbCanvas state="idle" size={CHAT_ORB_SIZE} staticFrame />
        </div>
      )}

      <div
        className={`min-w-0 max-w-[84%] ${onReviewPlan && m.metadata.plan_review === "pending" ? "w-full" : ""} rounded-2xl px-4 py-3 text-[13.5px] leading-relaxed ${
          isUser
            ? "bg-elevated border border-tide-light/18 text-slate-100"
            : "tide-panel text-slate-200"
        }`}
      >
        {/* Top: J.A.R.V.I.S Name */}
        {!isUser && (
          <div className="mb-1.5 flex items-center justify-between gap-3">
            <span className="text-xs font-semibold tracking-wider text-tide-glacial">
              J.A.R.V.I.S
            </span>
          </div>
        )}

        {/* Uploaded Files & Images */}
        <MessageAttachmentsView attachments={attachments} />

        {/* Body */}
        {!isUser ? (
          editing && onReviewPlan && m.metadata.plan_review === "pending" ? null : (
            <>
              {displayMessage.content && <ChatResponse message={displayMessage} />}
              {isStoppedMessage && (
                <div
                  className={`${displayMessage.content ? "mt-2.5 " : ""}inline-flex items-center gap-2 rounded-xl border border-tide-amber/25 bg-tide-amber/10 px-3 py-1.5 text-xs font-medium text-tide-amber`}
                >
                  <Square className="h-2.5 w-2.5 shrink-0 fill-current" />
                  <span>Execução interrompida pelo usuário.</span>
                </div>
              )}
            </>
          )
        ) : editing ? (
          <div className="space-y-2.5">
            <textarea
              aria-label="Editar mensagem enviada"
              autoFocus
              rows={3}
              value={edited}
              className="w-full min-w-[240px] rounded-xl border border-tide-light/20 bg-abyss/90 px-3 py-2 text-[13px] leading-relaxed text-slate-100 placeholder:text-slate-500 focus:border-tide-action/60 focus:outline-none"
              onChange={(e) => setEdited(e.target.value)}
            />
            <p className="text-[11px] leading-snug text-slate-400">
              Reenviar substitui as mensagens seguintes. Arquivos já alterados permanecem no disco.
            </p>
            <div className="flex items-center justify-end gap-2">
              <button
                type="button"
                onClick={() => setEditing(false)}
                className="inline-flex items-center gap-1.5 rounded-xl border border-tide-light/15 bg-surface/80 px-3 py-1.5 text-xs font-medium text-slate-300 hover:border-tide-light/30 hover:bg-elevated hover:text-slate-100 transition-colors"
              >
                Cancelar
              </button>
              <button
                type="button"
                disabled={!onEdit || (!edited.trim() && !attachments.length)}
                onClick={async () => {
                  if (await onEdit?.(m.id, edited.trim())) setEditing(false);
                }}
                className="inline-flex items-center gap-1.5 rounded-xl border border-tide-action/50 bg-tide-action/25 px-3.5 py-1.5 text-xs font-semibold text-tide-glacial shadow-tideGlow hover:bg-tide-action/35 transition-colors disabled:opacity-45 disabled:shadow-none"
              >
                <Check className="h-3.5 w-3.5" />
                Reenviar
              </button>
            </div>
          </div>
        ) : (
          <div className="whitespace-pre-wrap break-words">{m.content}</div>
        )}
        {isUser && !editing && onEdit && (
          <div className="mt-2 flex justify-end border-t border-tide-light/10 pt-1.5">
            <button
              type="button"
              onClick={() => {
                setEdited(m.content);
                setEditing(true);
              }}
              className="inline-flex items-center gap-1 rounded-lg border border-transparent px-2 py-0.5 text-[10.5px] font-medium text-slate-400 hover:border-tide-light/15 hover:bg-abyss/70 hover:text-tide-light transition-colors"
              title="Editar e reenviar esta mensagem"
            >
              <Pencil className="h-3 w-3" />
              Editar
            </button>
          </div>
        )}

        {m.metadata.plan_review === "rejected" && (
          <div className="mt-3 inline-flex items-center gap-1.5 rounded-full border border-rose-400/25 bg-rose-500/10 px-2.5 py-1 text-[11px] font-medium text-rose-300">
            <X className="h-3 w-3" />
            Plano reprovado
          </div>
        )}
        {onReviewPlan && m.metadata.plan_review === "pending" && (
          <fieldset disabled={!onEdit} className="plan-review">
            <legend className="sr-only">Revisão do plano</legend>
            <div className="plan-review-heading">
              <span className="plan-review-symbol"><ClipboardList size={16} /></span>
              <div>
                <h3>{editing ? "Editar plano" : "Revisão do plano"}</h3>
                <p>{editing ? "Edite o texto em Markdown antes de executar." : "Aguardando sua decisão"}</p>
              </div>
            </div>
            {editing && <textarea aria-label="Texto do plano" autoFocus value={edited}
              onChange={e => setEdited(e.target.value)} />}
            <div className="plan-review-actions">
              {editing ? <>
                <button type="button" className="plan-primary" disabled={!edited.trim()}
                  onClick={async () => { if (await onReviewPlan(m.id, edited.trim(), "save")) setEditing(false); }}>
                  <Check size={14} /> Salvar alterações
                </button>
                <button type="button" onClick={() => setEditing(false)}>Cancelar</button>
              </> : <>
                <button type="button" className="plan-primary" onClick={() => void onReviewPlan(m.id, undefined, "approve")}>
                  <Check size={14} /> Aprovar e executar
                </button>
                <button type="button" onClick={() => { setEdited(m.content); setEditing(true); }}>
                  <Pencil size={13} /> Editar plano
                </button>
                <button type="button" className="plan-reject" onClick={() => void onReviewPlan(m.id, undefined, "reject")}>
                  <X size={14} /> Reprovar
                </button>
              </>}
            </div>
          </fieldset>
        )}

        {onRetry && (
          <button
            type="button"
            onClick={() => void onRetry(m.id)}
            className="mt-2.5 inline-flex items-center gap-1.5 rounded-xl border border-tide-ready/35 bg-tide-ready/12 px-3 py-1.5 text-xs font-medium text-tide-ready hover:border-tide-ready/55 hover:bg-tide-ready/20 transition-colors"
          >
            <RotateCcw aria-hidden="true" className="h-3.5 w-3.5" />
            Tentar novamente
          </button>
        )}

        {/* Bottom Footer: Model & Provider metadata + Copy & Replay Jarvis voice */}
        {!isUser && (
          <div className="mt-2.5 flex items-center justify-between gap-3 border-t border-tide-light/10 pt-2">
            <div className="min-w-0 break-words font-mono text-[10px] text-slate-400">
              {m.provider}
              {(!m.metadata?.orchestrated_run_id || Boolean(m.metadata.planner_attempt)) && (
                <>
                  {m.model ? ` · ${m.model}` : ""}
                  {m.effort ? ` · ${m.effort}` : ""}
                  {typeof m.metadata?.service_tier === "string" &&
                    m.metadata.service_tier &&
                    m.metadata.service_tier !== "default" &&
                    ` · velocidade: ${speedTierLabel(m.metadata.service_tier)}`}
                </>
              )}
              {metrics.length > 0 && <div className="mt-0.5">{metrics.join(" · ")}</div>}
            </div>
            <div className="flex shrink-0 items-center gap-1">
              <button
                type="button"
                aria-live="polite"
                onClick={() => void handleCopyMessage()}
                className={`inline-flex shrink-0 items-center gap-1.5 rounded-lg border px-2 py-1 text-[10.5px] font-medium transition-colors ${
                  copyState === "copied"
                    ? "border-tide-ready/30 bg-tide-ready/12 text-tide-ready"
                    : copyState === "error"
                    ? "border-tide-amber/30 bg-tide-amber/12 text-tide-amber"
                    : "border-transparent text-slate-400 hover:border-tide-light/15 hover:bg-elevated hover:text-tide-light"
                }`}
                title="Copiar resposta"
              >
                {copyState === "copied" ? (
                  <>
                    <Check className="h-3 w-3" /> Copiado
                  </>
                ) : copyState === "error" ? (
                  <>
                    <AlertCircle className="h-3 w-3" /> Erro
                  </>
                ) : (
                  <>
                    <Copy className="h-3 w-3" /> Copiar
                  </>
                )}
              </button>
              <button
                type="button"
                onClick={() => onSpeak(m.id, sanitizeAssistantMessage(m.content))}
                className={`inline-flex shrink-0 items-center gap-1.5 rounded-lg border px-2 py-1 text-[10.5px] font-medium transition-colors ${
                  isSpeaking
                    ? "border-tide-ready/30 bg-tide-ready/12 text-tide-ready"
                    : "border-transparent text-slate-400 hover:border-tide-light/15 hover:bg-elevated hover:text-tide-light"
                }`}
                title={isSpeaking ? "Parar leitura" : "Ouvir na voz do J.A.R.V.I.S"}
              >
                {isSpeaking ? (
                  <>
                    <VolumeX className="h-3 w-3" /> Parar
                  </>
                ) : (
                  <>
                    <Volume2 className="h-3 w-3" /> Ouvir
                  </>
                )}
              </button>
            </div>
          </div>
        )}
      </div>

      {isUser && (
        <div className="mt-1 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-elevated border border-tide-light/12 text-slate-300">
          <User className="h-4 w-4" />
        </div>
      )}
    </div>
  );
});

const ChatMessageList = memo(function ChatMessageList({
  messages,
  speakingMsgId,
  onSpeak,
  onRetryLatest,
  onEdit,
  onReviewPlan,
}: {
  messages: ChatMessage[];
  speakingMsgId: string | null;
  onSpeak: (msgId: string, content: string) => void;
  onRetryLatest?: (messageId: string) => Promise<void>;
  onEdit?: ChatWorkspaceProps["onEditMessage"];
  onReviewPlan?: ChatWorkspaceProps["onReviewPlan"];
}) {
  return (
    <>
      {messages.map((m, index) => (
        <ChatMessageItem
          key={m.id}
          message={m}
          isSpeaking={speakingMsgId === m.id}
          onSpeak={onSpeak}
          onReviewPlan={index === messages.length - 1 ? onReviewPlan : undefined}
          onEdit={onEdit}
          onRetry={index === messages.length - 1 ? onRetryLatest : undefined}
        />
      ))}
    </>
  );
});

export const ChatWorkspace = memo(function ChatWorkspace({
  snapshot,
  isDraft = false,
  providers,
  projects,
  orchestratorSettings,
  appSettings,
  branchInfo,
  sseConnected,
  diffSummary,
  busySince,
  stopping = false,
  liveActivity = "",
  liveTurn,
  onSendMessage,
  onReviewPlan,
  onRetryMessage,
  onEditMessage,
  onStopChat,
  onEnsureThread,
  onRefreshAfterVoiceTurn,
  onUpdateAppSettings,
  onUpdateThread,
  onSelectProjectOnChat,
  onSelectBranchOnChat,
  onCreateWorktreeOnChat,
  onOpenAddProject,
  onInspectSubscription,
  onApproveRun,
  onAdjustRun,
  onResumeFlaw,
  onPauseRun,
  onResumeRun,
  onFailoverRun,
  onRefreshDiff,
  onCallOpenChange,
}: ChatWorkspaceProps) {
  const busy = busySince !== undefined;
  const [draft, setDraft] = useState("");
  const previousUserId = useRef<string | undefined>(undefined);
  const [pendingUserText, setPendingUserText] = useState<string | null>(null);
  const [pendingUserAttachments, setPendingUserAttachments] = useState<ChatAttachment[]>([]);

  // Session File Attachments (click paperclip, drag-and-drop, or Ctrl+V paste)
  const [stagedAttachments, setStagedAttachments] = useState<ChatAttachment[]>([]);
  const [uploadingFiles, setUploadingFiles] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [isDragOverComposer, setIsDragOverComposer] = useState(false);

  // Resizable prompt composer height (drag top edge upward for huge prompts!)
  const [composerHeight, setComposerHeight] = useState<number>(
    appSettings.composer_height || 116
  );
  const [resizingComposer, setResizingComposer] = useState(false);

  // Voice & Dictation state (supports Zero-CPU Browser Speech + CPU INT8 / GPU CUDA)
  const [dictating, setDictating] = useState(false);
  const [transcribingDictation, setTranscribingDictation] = useState(false);
  const [dictationError, setDictationError] = useState<string | null>(null);
  const [callOpen, setCallOpen] = useState(false);
  const [speakingMsgId, setSpeakingMsgId] = useState<string | null>(null);

  const historyRef = useRef<HTMLDivElement | null>(null);
  const followHistory = useRef(true);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const prevThreadIdRef = useRef<string>(snapshot.thread.id);
  const localDraftFilesRef = useRef<Map<string, { file: File; objectUrl?: string }>>(new Map());
  const speakingMsgIdRef = useRef<string | null>(null);
  const appSettingsRef = useRef<AppUserSettings>(appSettings);
  const browserDictationRef = useRef<SpeechRecognitionLike | null>(null);
  const dictationRecorderRef = useRef<MediaRecorder | null>(null);
  const dictationStreamRef = useRef<MediaStream | null>(null);
  const dictationChunksRef = useRef<Blob[]>([]);
  const playbackRef = useRef<SpeechPlaybackHandle | null>(null);
  const { thread, messages, linked_run } = snapshot;

  speakingMsgIdRef.current = speakingMsgId;
  appSettingsRef.current = appSettings;

  useEffect(() => {
    onCallOpenChange?.(callOpen);
    return () => {
      if (callOpen) onCallOpenChange?.(false);
    };
  }, [callOpen, onCallOpenChange]);

  useEffect(() => {
    if (!resizingComposer && appSettings.composer_height) {
      setComposerHeight(appSettings.composer_height);
    }
  }, [appSettings.composer_height, resizingComposer]);

  // Reset transient composer draft & staged files when switching to a different conversation
  // (but NOT when a local draft transitions to its persisted thread ID on first message send!)
  useEffect(() => {
    const prev = prevThreadIdRef.current;
    if (prev === "__draft__" && thread.id !== "__draft__") {
      return;
    }
    if (prev !== thread.id) {
      for (const entry of localDraftFilesRef.current.values()) {
        if (entry.objectUrl) URL.revokeObjectURL(entry.objectUrl);
      }
      localDraftFilesRef.current.clear();
      setDraft("");
      setPendingUserText(null);
      setPendingUserAttachments([]);
      setStagedAttachments([]);
      setUploadError(null);
      setDictationError(null);
    }
  }, [thread.id]);

  const chatWidthClass =
    appSettings.chat_width === "full"
      ? "max-w-none"
      : appSettings.chat_width === "comfortable"
      ? "max-w-4xl"
      : "max-w-6xl";

  const isExpandedComposer = composerHeight >= 260;

  const handleComposerDragStart = (e: React.PointerEvent<HTMLDivElement>) => {
    e.preventDefault();
    const startY = e.clientY;
    const startHeight = composerHeight;
    const maxH = Math.min(600, Math.max(320, Math.round(window.innerHeight * 0.62)));
    let latestH = startHeight;
    let dragRaf = 0;
    setResizingComposer(true);

    const onMove = (ev: PointerEvent) => {
      const deltaY = startY - ev.clientY;
      latestH = Math.max(84, Math.min(maxH, Math.round(startHeight + deltaY)));
      if (!dragRaf) {
        dragRaf = requestAnimationFrame(() => {
          dragRaf = 0;
          if (textareaRef.current) {
            textareaRef.current.style.height = `${latestH}px`;
          }
        });
      }
    };
    const onUp = () => {
      if (dragRaf) {
        cancelAnimationFrame(dragRaf);
        dragRaf = 0;
      }
      setResizingComposer(false);
      setComposerHeight(latestH);
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      void onUpdateAppSettings({ composer_height: latestH });
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  };

  const handleToggleExpandComposer = () => {
    const nextH = isExpandedComposer
      ? 116
      : Math.min(460, Math.max(300, Math.round(window.innerHeight * 0.45)));
    setComposerHeight(nextH);
    void onUpdateAppSettings({ composer_height: nextH });
  };

  const currentProvider = useMemo(
    () => providers.find((p) => p.provider === thread.provider) ?? providers[0],
    [providers, thread.provider]
  );

  useEffect(() => {
    const switchedThread = prevThreadIdRef.current !== thread.id;
    prevThreadIdRef.current = thread.id;
    if (switchedThread) followHistory.current = true;
    const history = historyRef.current;
    if (history && followHistory.current) history.scrollTop = history.scrollHeight;
  }, [thread.id, messages.length, pendingUserText]);

  useEffect(() => {
    return () => {
      try {
        browserDictationRef.current?.abort();
      } catch {
        // ignore
      }
      try {
        if (dictationRecorderRef.current?.state === "recording") {
          dictationRecorderRef.current.stop();
        }
      } catch {
        // ignore
      }
      dictationStreamRef.current?.getTracks().forEach((t) => t.stop());
      playbackRef.current?.stop();
      for (const entry of localDraftFilesRef.current.values()) {
        if (entry.objectUrl) URL.revokeObjectURL(entry.objectUrl);
      }
      localDraftFilesRef.current.clear();
    };
  }, []);

  const handleAddFiles = async (incoming: FileList | File[]) => {
    const files = Array.from(incoming);
    if (files.length === 0) return;
    setUploadError(null);

    const remainingSlots = Math.max(0, 10 - stagedAttachments.length);
    if (remainingSlots === 0) {
      setUploadError("Limite de 10 arquivos por mensagem atingido.");
      return;
    }
    const batch = files.slice(0, remainingSlots);
    const oversized = batch.find((f) => f.size > 25 * 1024 * 1024);
    if (oversized) {
      setUploadError(`"${oversized.name}" excede o limite de 25 MB.`);
      return;
    }

    if (isDraft) {
      const staged: ChatAttachment[] = batch.map((file, idx) => {
        const localId = `local-${Date.now()}-${idx}-${Math.random().toString(36).slice(2, 7)}`;
        const isImage =
          file.type.startsWith("image/") ||
          /\.(png|jpe?g|webp|gif|bmp|svg)$/i.test(file.name);
        const objectUrl = isImage ? URL.createObjectURL(file) : undefined;
        localDraftFilesRef.current.set(localId, { file, objectUrl });
        return {
          id: localId,
          thread_id: thread.id,
          original_name: file.name,
          mime_type: file.type || "application/octet-stream",
          size_bytes: file.size,
          is_image: isImage,
          url: objectUrl ?? "",
        };
      });
      setStagedAttachments((prev) => [...prev, ...staged]);
      return;
    }

    setUploadingFiles(true);
    try {
      const res = await api.uploadChatAttachments(thread.id, batch);
      setStagedAttachments((prev) => [...prev, ...res.attachments]);
    } catch (err) {
      setUploadError(
        err instanceof Error ? err.message : "Falha ao enviar arquivo anexo."
      );
    } finally {
      setUploadingFiles(false);
    }
  };

  const handleRemoveStagedAttachment = async (attachmentId: string) => {
    setStagedAttachments((prev) => prev.filter((a) => a.id !== attachmentId));
    const localEntry = localDraftFilesRef.current.get(attachmentId);
    if (localEntry) {
      if (localEntry.objectUrl) URL.revokeObjectURL(localEntry.objectUrl);
      localDraftFilesRef.current.delete(attachmentId);
      return;
    }
    try {
      await api.deleteChatAttachment(thread.id, attachmentId);
    } catch {
      // ignore cleanup failure
    }
  };

  const handleSubmit = async (e?: React.FormEvent) => {
    e?.preventDefault();
    const text = draft.trim();
    if ((!text && stagedAttachments.length === 0) || busy || uploadingFiles) return;
    if (dictating) stopDictation(true);
    const attachmentsToSend = stagedAttachments;
    const remoteIds: string[] = [];
    const localFilesToUpload: File[] = [];
    const objectUrlsToRevoke: string[] = [];
    for (const att of attachmentsToSend) {
      const localEntry = localDraftFilesRef.current.get(att.id);
      if (localEntry) {
        localFilesToUpload.push(localEntry.file);
        if (localEntry.objectUrl) objectUrlsToRevoke.push(localEntry.objectUrl);
        localDraftFilesRef.current.delete(att.id);
      } else {
        remoteIds.push(att.id);
      }
    }
    setDraft("");
    setStagedAttachments([]);
    setUploadError(null);
    followHistory.current = true;
    previousUserId.current = messages.filter(m => m.role === "user").at(-1)?.id;
    setPendingUserText(text);
    setPendingUserAttachments(attachmentsToSend);
    try {
      await onSendMessage(text, remoteIds, localFilesToUpload);
    } finally {
      setPendingUserText(null);
      setPendingUserAttachments([]);
      for (const url of objectUrlsToRevoke) {
        URL.revokeObjectURL(url);
      }
    }
  };

  const stopDictation = (discard = false) => {
    if (browserDictationRef.current) {
      try {
        browserDictationRef.current.stop();
      } catch {
        // ignore
      }
      browserDictationRef.current = null;
    }
    const rec = dictationRecorderRef.current;
    if (rec && rec.state === "recording") {
      if (discard) {
        rec.onstop = null;
        dictationChunksRef.current = [];
      }
      try {
        rec.stop();
      } catch {
        // ignore
      }
    }
    if (discard) {
      dictationStreamRef.current?.getTracks().forEach((t) => t.stop());
      dictationStreamRef.current = null;
      dictationRecorderRef.current = null;
    }
    setDictating(false);
  };

  const startLocalRecorderDictation = async () => {
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      setDictationError("Microfone indisponível neste ambiente.");
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
      dictationStreamRef.current = stream;
      dictationChunksRef.current = [];
      const mimeType = getPreferredAudioMimeType();
      const rec = mimeType
        ? new MediaRecorder(stream, { mimeType })
        : new MediaRecorder(stream);

      rec.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) dictationChunksRef.current.push(ev.data);
      };
      rec.onstop = () => {
        const chunks = dictationChunksRef.current;
        dictationChunksRef.current = [];
        stream.getTracks().forEach((t) => t.stop());
        dictationStreamRef.current = null;
        dictationRecorderRef.current = null;
        setDictating(false);

        const blob = new Blob(chunks, {
          type: rec.mimeType || mimeType || "audio/webm",
        });
        if (blob.size < 500) return;

        setTranscribingDictation(true);
        const lang = appSettings.voice_preset_id.startsWith("jarvis_en") ? "en" : "pt";
        const localMode = appSettings.voice_engine_mode === "gpu" ? "gpu" : "cpu";
        void transcribeAudioBlob(blob, {
          computeMode: localMode,
          language: lang,
        })
          .then((res) => {
            if (res.text.trim()) {
              setDraft((prev) =>
                prev.trim() ? `${prev.trimEnd()} ${res.text.trim()}` : res.text.trim()
              );
            }
          })
          .catch((err) => {
            setDictationError(
              err instanceof Error ? err.message : "Falha na transcrição do áudio."
            );
          })
          .finally(() => setTranscribingDictation(false));
      };

      dictationRecorderRef.current = rec;
      setDictating(true);
      rec.start(150);
    } catch {
      setDictationError("Permissão de microfone negada ou indisponível.");
      setDictating(false);
    }
  };

  const handleToggleDictation = async () => {
    setDictationError(null);
    if (dictating) {
      stopDictation(false);
      return;
    }
    if (transcribingDictation) return;

    // Zero-CPU Browser Cloud mode first when configured, with automatic fallback to local CPU INT8
    if (appSettings.voice_engine_mode === "browser") {
      const Ctor = getSpeechRecognitionCtor();
      if (Ctor) {
        const rec = new Ctor();
        rec.lang = appSettings.voice_preset_id.startsWith("jarvis_en") ? "en-GB" : "pt-BR";
        rec.continuous = true;
        rec.interimResults = true;
        const baseDraft = draft ? `${draft.trimEnd()} ` : "";
        let fallbackTriggered = false;

        rec.onresult = (ev) => {
          let spoken = "";
          for (let i = 0; i < ev.results.length; i++) {
            spoken += ev.results[i][0]?.transcript ?? "";
          }
          setDraft((baseDraft + spoken).trimStart());
        };
        rec.onerror = (ev) => {
          if (ev.error === "network" || ev.error === "service-not-allowed") {
            fallbackTriggered = true;
            browserDictationRef.current = null;
            void startLocalRecorderDictation();
            return;
          }
          if (ev.error === "not-allowed") {
            setDictationError("Permissão de microfone negada.");
          }
          setDictating(false);
          browserDictationRef.current = null;
        };
        rec.onend = () => {
          if (!fallbackTriggered) {
            setDictating(false);
            browserDictationRef.current = null;
          }
        };
        browserDictationRef.current = rec;
        setDictating(true);
        try {
          rec.start();
          return;
        } catch {
          browserDictationRef.current = null;
        }
      }
    }

    await startLocalRecorderDictation();
  };

  const handleSpeakMessage = useCallback((msgId: string, content: string) => {
    if (speakingMsgIdRef.current === msgId) {
      playbackRef.current?.stop();
      playbackRef.current = null;
      setSpeakingMsgId(null);
      return;
    }
    playbackRef.current?.stop();
    setSpeakingMsgId(msgId);
    const cfg = appSettingsRef.current;
    void playJarvisSpeech(content, {
      presetId: cfg.voice_preset_id,
      pronunciation: cfg.voice_pronunciation,
      cinematicDsp: cfg.voice_cinematic_dsp,
      onEnd: () => {
        setSpeakingMsgId(null);
        playbackRef.current = null;
      },
    }).then((handle) => {
      playbackRef.current = handle;
    });
  }, []);

  const handleCloseCall = useCallback(() => setCallOpen(false), []);
  const handleVoicePresetChange = useCallback(
    (preset: string) => {
      void onUpdateAppSettings({ voice_preset_id: preset });
    },
    [onUpdateAppSettings]
  );
  const handleEngineModeChange = useCallback(
    (mode: AppUserSettings["voice_engine_mode"]) => {
      void onUpdateAppSettings({ voice_engine_mode: mode });
    },
    [onUpdateAppSettings]
  );

  const webSearchEnabled = thread.web_search_enabled ?? true;
  const browserEnabled = thread.browser_enabled ?? true;
  const liveProviderId = (!thread.orchestrator_enabled && liveTurn?.provider) || thread.provider;
  const liveProviderObj = useMemo(
    () => providers.find((p) => p.provider === liveProviderId) ?? currentProvider,
    [providers, liveProviderId, currentProvider]
  );
  const liveModelId = (!thread.orchestrator_enabled && liveTurn?.model) || thread.model;
  const liveEffortId =
    !thread.orchestrator_enabled && liveTurn?.effort !== undefined
      ? liveTurn.effort
      : thread.effort;
  const activeModelObj = useMemo(
    () => findModel(liveProviderObj?.available_models ?? [], liveModelId),
    [liveProviderObj, liveModelId]
  );
  const activeSpeedInfo = useMemo(
    () => resolveSpeedOptions(activeModelObj, liveTurn?.failoverFrom ? "" : thread.service_tier),
    [activeModelObj, liveTurn?.failoverFrom, thread.service_tier]
  );
  const failoverFromLabel = liveTurn?.failoverFrom
    ? providers.find((p) => p.provider === liveTurn.failoverFrom)?.display_name ?? liveTurn.failoverFrom
    : "";
  const activePermissionLabel =
    PERMISSION_MODE_LABELS[thread.permission_mode ?? "turbo"] ?? "Acesso livre";

  const profileLabel = ORCHESTRATOR_MODE_LABELS[thread.orchestrator_mode || orchestratorSettings.mode];
  const isRunActive =
    linked_run != null &&
    ["planning", "critique_gate", "cross_review", "executing", "failover"].includes(
      linked_run.run.status
    );
  const canStop = busy || isRunActive;
  const isReplanning =
    busy &&
    thread.orchestrator_enabled &&
    linked_run != null &&
    ["awaiting_approval", "planning", "critique_gate", "cross_review"].includes(
      linked_run.run.status
    );
  const thinkingLabel =
    liveActivity ||
    (isReplanning
      ? "J.A.R.V.I.S está atualizando o plano com sua resposta..."
      : thread.orchestrator_enabled
      ? "J.A.R.V.I.S está planejando e validando premissas..."
      : thread.plan_mode
      ? "J.A.R.V.I.S está analisando em modo Plan..."
      : browserEnabled || webSearchEnabled
      ? "J.A.R.V.I.S está pesquisando e processando..."
      : "J.A.R.V.I.S está pensando...");

  const hasPendingTurn = pendingUserText !== null || pendingUserAttachments.length > 0;
  const latestUser = messages.filter(m => m.role === "user").at(-1);
  const showPendingBubble = hasPendingTurn && (!latestUser || latestUser.id === previousUserId.current);
  const latest = messages[messages.length - 1];
  const latestMeta = latest?.metadata;
  const planRetryAllowed = !latestMeta?.orchestrated_run_id || (
    latestMeta.orchestrated_run_id === linked_run?.run.id &&
    ["awaiting_approval", "paused", "failed"].includes(linked_run.run.status) &&
    linked_run.checkpoints.every((cp) => cp.status === "pending")
  );
  const canRetryLatest = !busy && !stopping && !hasPendingTurn && !callOpen && latest &&
    !latestMeta?.voice_call && !latestMeta?.execution_report && planRetryAllowed &&
    (latest.role === "user" ||
      (latest.role === "assistant" && messages[messages.length - 2]?.role === "user" &&
        (latestMeta?.stopped || latestMeta?.rate_limited || latestMeta?.error ||
          (latestMeta?.orchestrated_run_id && latest.content.startsWith("Status do planejamento: ")))));
  const showEmptyHero = messages.length === 0 && !linked_run && !hasPendingTurn;

  const headerQuota = currentProvider?.usage?.quota;
  const headerPrimaryWins = (headerQuota?.windows ?? []).filter(
    (w) => w.group === "primary" || w.kind === "session" || w.kind === "weekly"
  );
  const headerWin5h = headerPrimaryWins.find((w) => w.kind === "session" && w.group !== "secondary");
  const headerWin7d = headerPrimaryWins.find((w) => w.kind === "weekly" && w.group !== "secondary");

  return (
    <div className="relative z-10 flex h-screen min-w-0 flex-1 flex-col">
      {/* Ultra-Clean Minimal Header */}
      <header className="flex items-center justify-between gap-4 px-6 py-3 border-b border-tide-light/10 bg-[#080E18]/85">
        <div className="flex items-center gap-2.5 min-w-0">
          {thread.color && (
            <span
              className={`h-2.5 w-2.5 shrink-0 rounded-full ${getChatColorSpec(thread.color).dotClass}`}
              title={`Cor: ${getChatColorSpec(thread.color).label}`}
            />
          )}
          {thread.title.trim() && (
            <h1 className="text-sm font-medium text-slate-100 truncate">{thread.title}</h1>
          )}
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
          {thread.orchestrator_enabled && (
            <span className="rounded-full border border-tide-action/30 bg-tide-action/10 px-2 py-0.5 font-mono text-[10px] text-tide-glacial shrink-0">
              Orquestrador
            </span>
          )}
        </div>

        <div className="flex items-center gap-2 shrink-0">
          {currentProvider && (
            <button
              type="button"
              onClick={() => onInspectSubscription(currentProvider.provider)}
              className="inline-flex items-center gap-2 rounded-full border border-tide-light/15 bg-surface/80 px-3 py-1 text-[11px] text-slate-300 hover:border-tide-light/30 hover:text-slate-100 transition-colors"
              title="Ver uso e status da assinatura"
            >
              <span
                className={`h-2 w-2 rounded-full ${
                  currentProvider.authenticated ? "bg-tide-ready" : "bg-tide-amber"
                }`}
              />
              <span>{currentProvider.display_name}</span>
              <span
                className={`font-mono text-[10px] ${
                  headerQuota?.primary_percent_remaining != null
                    ? headerQuota.primary_percent_remaining <= 15
                      ? "text-rose-400"
                      : headerQuota.primary_percent_remaining <= 35
                      ? "text-tide-amber"
                      : "text-tide-ready"
                    : "text-slate-500"
                }`}
              >
                {headerWin5h?.percent_remaining != null || headerWin7d?.percent_remaining != null
                  ? [
                      headerWin5h?.percent_remaining != null
                        ? `5h ${Math.round(headerWin5h.percent_remaining)}%`
                        : "",
                      headerWin7d?.percent_remaining != null
                        ? `7d ${Math.round(headerWin7d.percent_remaining)}%`
                        : "",
                    ]
                      .filter(Boolean)
                      .join(" · ") + (headerQuota?.stale ? " (cache)" : "")
                  : headerQuota?.primary_percent_remaining != null
                  ? `${Math.round(headerQuota.primary_percent_remaining)}% livre${
                      headerQuota.stale ? " (cache)" : ""
                    }`
                  : headerQuota?.auth_status === "expired_refreshable"
                  ? "Renovar OAuth"
                  : !currentProvider.authenticated ||
                    headerQuota?.status === "auth_required"
                  ? "Fazer login"
                  : "Cota indisponível"}
              </span>
            </button>
          )}

          <Tooltip
            placement="bottom"
            align="right"
            text={sseConnected ? "Conexão em tempo real ativa (SSE)" : "Reconectando ao backend local..."}
          >
            <span
              className="inline-flex h-7 w-7 items-center justify-center rounded-full border border-tide-light/10 bg-surface/60"
              aria-label={sseConnected ? "SSE conectado" : "SSE desconectado"}
            >
              <span
                className={`h-2 w-2 rounded-full ${
                  sseConnected ? "bg-tide-ready shadow-[0_0_8px_#5EEAD4]" : "bg-tide-amber"
                }`}
              />
            </span>
          </Tooltip>
        </div>
      </header>

      {/* Main Centered Conversation Canvas */}
      <div ref={historyRef} className="min-h-0 flex-1 overflow-y-auto px-3 py-8 sm:px-6"
        onScroll={e => {
          const history = e.currentTarget;
          followHistory.current = history.scrollHeight - history.scrollTop - history.clientHeight < 64;
        }}>
        <div className={`mx-auto ${chatWidthClass} space-y-6 transition-[max-width] duration-200`}>
          {showEmptyHero ? (
            <motion.div
              initial={{ opacity: 0, y: 12 }}
              animate={{ opacity: 1, y: 0 }}
              transition={CALM_SPRING}
              className="pt-8 text-center space-y-6"
            >
              <div className="mx-auto flex justify-center">
                <JarvisOrbCanvas
                  state="idle"
                  audioLevel={0.08}
                  size={112}
                  paused={callOpen}
                  onClick={() => setCallOpen(true)}
                />
              </div>

              <div className="space-y-2">
                <h2 className="text-2xl font-semibold tracking-tight text-slate-50">
                  {thread.orchestrator_enabled
                    ? "J.A.R.V.I.S · Modo Orquestrador"
                    : thread.plan_mode
                    ? "J.A.R.V.I.S · Modo Plan"
                    : thread.project_dir
                    ? `J.A.R.V.I.S pronto em ${thread.project_dir.split(/[\\/]/).pop()}`
                    : "J.A.R.V.I.S online. Como posso ajudar?"}
                </h2>
                <p className="text-sm text-slate-400">
                  {thread.orchestrator_enabled
                    ? `Perfil ${profileLabel} · Crítica & Premissas, Checkpoints e Failover automático.`
                    : thread.plan_mode
                    ? "Planejamento somente leitura antes de editar arquivos."
                    : `Toque na esfera acima ou no ícone de ligação para falar em tempo real · ${currentProvider?.display_name ?? thread.provider} (${thread.model}).`}
                </p>
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3 text-left">
                {STARTER_PROMPTS.map((item) => (
                  <button
                    key={item.title}
                    type="button"
                    onClick={() => setDraft(item.prompt)}
                    className="group rounded-2xl border border-tide-light/10 bg-surface/75 p-4 hover:border-tide-light/28 hover:bg-elevated/80 transition-colors"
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
              <ChatMessageList
                messages={messages}
                speakingMsgId={speakingMsgId}
                onSpeak={handleSpeakMessage}
                onReviewPlan={onReviewPlan}
                onRetryLatest={canRetryLatest ? onRetryMessage : undefined}
                onEdit={!busy && !stopping && !hasPendingTurn && !callOpen && !isRunActive ? onEditMessage : undefined}
              />

              {/* Optimistic User Bubble while awaiting response */}
              <AnimatePresence>
                {showPendingBubble && (
                  <motion.div
                    initial={{ opacity: 0, y: 8 }}
                    animate={{ opacity: 1, y: 0 }}
                    exit={{ opacity: 0 }}
                    transition={CALM_SPRING}
                    className="flex justify-end gap-3.5"
                  >
                    <div className="max-w-[84%] rounded-2xl bg-elevated border border-tide-light/18 px-4 py-3 text-[13.5px] leading-relaxed text-slate-100">
                      <MessageAttachmentsView attachments={pendingUserAttachments} />
                      {pendingUserText && (
                        <div className="whitespace-pre-wrap break-words">{pendingUserText}</div>
                      )}
                    </div>
                    <div className="mt-1 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-elevated border border-tide-light/12 text-slate-300">
                      <User className="h-4 w-4" />
                    </div>
                  </motion.div>
                )}
              </AnimatePresence>

              {/* Alive Fluid Jarvis Loading Indicator (never looks frozen!) */}
              <AnimatePresence>
                {(busy || hasPendingTurn) && !(linked_run && isReplanning) && (
                  <motion.div
                    initial={{ opacity: 0, y: 8 }}
                    animate={{ opacity: 1, y: 0 }}
                    exit={{ opacity: 0, y: -4 }}
                    transition={CALM_SPRING}
                    className="flex items-start gap-3.5"
                    aria-live="polite"
                  >
                    <div className="shrink-0">
                      <JarvisOrbCanvas
                        state="thinking"
                        audioLevel={0.45}
                        size={CHAT_ORB_SIZE}
                        paused={callOpen}
                      />
                    </div>
                    <div className="tide-panel min-w-[280px] max-w-lg rounded-2xl px-4 py-3 space-y-2.5 border-tide-action/25 shadow-tideGlow">
                      <div className="flex items-center justify-between gap-4">
                        <div className="flex flex-wrap items-center gap-2 min-w-0">
                          <span className="text-xs font-semibold tracking-wider text-tide-glacial">
                            J.A.R.V.I.S
                          </span>
                          {failoverFromLabel && (
                            <span className="rounded-full border border-tide-ready/30 bg-tide-ready/10 px-2 py-0.5 text-[10px] font-medium text-tide-ready">
                              Failover: {failoverFromLabel} → {liveProviderObj?.display_name ?? liveProviderId}
                            </span>
                          )}
                        </div>
                        <div className="flex items-center gap-2.5 shrink-0">
                          <ThinkingElapsedClock startedAt={busySince} />
                          {!isDraft && (
                            <button
                              type="button"
                              disabled={stopping}
                              onClick={() => void onStopChat()}
                              className="inline-flex items-center gap-1 rounded-lg border border-rose-400/35 bg-rose-500/15 px-2 py-0.5 text-[10.5px] font-medium text-rose-200 hover:bg-rose-500/25 hover:text-white transition-colors disabled:opacity-50"
                              title="Interromper agora para mandar outra mensagem"
                            >
                              <Square className="h-2.5 w-2.5 fill-current" />
                              {stopping ? "Parando..." : "Parar"}
                            </button>
                          )}
                        </div>
                      </div>
                      <div className="flex items-center gap-2 text-xs text-slate-300">
                        <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-tide-ready" />
                        <span className="break-words">{thinkingLabel}</span>
                      </div>
                      {/* Smooth fluid shimmer loading wave */}
                      <div className="relative h-1.5 w-full overflow-hidden rounded-full bg-abyss">
                        <motion.div
                          className="absolute inset-y-0 w-1/2 rounded-full"
                          style={{
                            background:
                              "linear-gradient(90deg, transparent, #38BDF8, #5EEAD4, transparent)",
                          }}
                          animate={{ x: ["-100%", "220%"] }}
                          transition={{
                            duration: 1.4,
                            repeat: Infinity,
                            ease: "easeInOut",
                          }}
                        />
                      </div>
                      {!thread.orchestrator_enabled && (
                        <div className="font-mono text-[10px] text-slate-500">
                          {liveProviderId} · {liveModelId}
                          {liveEffortId ? ` · ${liveEffortId}` : ""}
                          {activeSpeedInfo.options.length > 1 ? ` · velocidade: ${activeSpeedInfo.active.label}` : ""}
                          {` · permissão: ${activePermissionLabel}`}
                        </div>
                      )}
                    </div>
                  </motion.div>
                )}
              </AnimatePresence>

            </>
          )}
        </div>
      </div>

      {linked_run && (
        <div className={`mx-auto w-full shrink-0 px-6 ${chatWidthClass}`}>
          <InlineOrchestratorCard
            key={linked_run.run.id}
            snapshot={linked_run}
            diffSummary={diffSummary}
            busy={busy}
            replanning={isReplanning}
            liveActivity={liveActivity}
            onApprove={onApproveRun}
            onAdjust={onAdjustRun}
            onResumeFlaw={onResumeFlaw}
            onPause={onPauseRun}
            onResume={onResumeRun}
            onFailover={onFailoverRun}
            onRefreshDiff={onRefreshDiff}
          />
        </div>
      )}

      {/* Unified Clean Floating Composer with Modes & Local Permissions */}
      <ChatComposer
        thread={thread}
        providers={providers}
        chatDefaultModels={appSettings.chat_default_models}
        projects={projects}
        orchestratorSettings={orchestratorSettings}
        branchInfo={branchInfo}
        chatWidthClass={chatWidthClass}
        draft={draft}
        setDraft={setDraft}
        stagedAttachments={stagedAttachments}
        uploadingFiles={uploadingFiles}
        uploadError={uploadError}
        isDragOverComposer={isDragOverComposer}
        setIsDragOverComposer={setIsDragOverComposer}
        composerHeight={composerHeight}
        resizingComposer={resizingComposer}
        isExpandedComposer={isExpandedComposer}
        dictating={dictating}
        transcribingDictation={transcribingDictation}
        dictationError={dictationError}
        busy={busy}
        canStop={canStop}
        stopping={stopping}
        linkedRunStatus={linked_run?.run.status ?? null}
        textareaRef={textareaRef}
        fileInputRef={fileInputRef}
        onSubmit={handleSubmit}
        onStop={onStopChat}
        onAddFiles={handleAddFiles}
        onRemoveStagedAttachment={handleRemoveStagedAttachment}
        onDragResizeStart={handleComposerDragStart}
        onToggleExpand={handleToggleExpandComposer}
        onToggleDictation={handleToggleDictation}
        onOpenCall={() => setCallOpen(true)}
        onUpdateThread={onUpdateThread}
        onSelectProjectOnChat={onSelectProjectOnChat}
        onSelectBranchOnChat={onSelectBranchOnChat}
        onCreateWorktreeOnChat={onCreateWorktreeOnChat}
        onOpenAddProject={onOpenAddProject}
      />

      {/* Full-Screen Fluid Holographic J.A.R.V.I.S Call Mode (locked Gemini 4 Neon High · OAuth Real) */}
      <JarvisCallOverlay
        open={callOpen}
        threadId={thread.id}
        onEnsureThread={onEnsureThread}
        projectName={thread.project_dir ? thread.project_dir.split(/[\\/]/).pop() ?? "" : ""}
        userName={appSettings.user_name}
        customGreeting={appSettings.voice_custom_greeting}
        pronunciation={appSettings.voice_pronunciation}
        cinematicDsp={appSettings.voice_cinematic_dsp}
        voicePresetId={appSettings.voice_preset_id}
        engineMode={appSettings.voice_engine_mode}
        onVoicePresetChange={handleVoicePresetChange}
        onEngineModeChange={handleEngineModeChange}
        onTurnCompleted={onRefreshAfterVoiceTurn}
        onClose={handleCloseCall}
      />
    </div>
  );
});
