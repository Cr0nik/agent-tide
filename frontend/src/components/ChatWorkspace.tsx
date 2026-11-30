import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  AudioLines,
  Compass,
  FileText,
  GitBranch,
  Globe,
  GripHorizontal,
  Loader2,
  Maximize2,
  Mic,
  MicOff,
  Minimize2,
  Paperclip,
  Send,
  Settings2,
  Sparkles,
  User,
  Volume2,
  VolumeX,
  X,
} from "lucide-react";
import { api } from "../api";
import type {
  AppUserSettings,
  BranchInfo,
  ChatAttachment,
  ChatMessage,
  ChatSnapshot,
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
import { BranchPickerPopover } from "./BranchPickerPopover";
import { InlineOrchestratorCard } from "./InlineOrchestratorCard";
import { JarvisCallOverlay } from "./JarvisCallOverlay";
import { JarvisOrbCanvas } from "./JarvisOrbCanvas";
import { SelectMenu } from "./ui/SelectMenu";
import { ToggleSwitch } from "./ui/ToggleSwitch";
import { Tooltip } from "./ui/Tooltip";

const CALM_SPRING = { type: "spring" as const, stiffness: 140, damping: 26, mass: 0.9 };

interface ChatWorkspaceProps {
  snapshot: ChatSnapshot;
  providers: ProviderInfo[];
  projects: ProjectItem[];
  orchestratorSettings: OrchestratorSettings;
  appSettings: AppUserSettings;
  branchInfo: BranchInfo | null;
  sseConnected: boolean;
  diffSummary: GitDiffSummary | null;
  busy: boolean;
  onSendMessage: (content: string, attachmentIds?: string[]) => Promise<string | null>;
  onRefreshAfterVoiceTurn: () => Promise<void>;
  onUpdateAppSettings: (patch: Partial<AppUserSettings>) => Promise<void>;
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
    web_search_enabled?: boolean;
    browser_enabled?: boolean;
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

function shortModel(id: string): string {
  return id
    .replace("gemini-4-", "")
    .replace("gemini-3.8-", "3.8-")
    .replace("-xhigh", "")
    .replace("-high", "")
    .replace("-medium", "")
    .replace("-low", "");
}

/** Isolated 10Hz elapsed clock so thinking ticks never re-render the chat workspace or message history. */
const ThinkingElapsedClock = memo(function ThinkingElapsedClock() {
  const [elapsed, setElapsed] = useState(0);
  useEffect(() => {
    const started = Date.now();
    const id = setInterval(() => {
      if (document.visibilityState === "visible") {
        setElapsed((Date.now() - started) / 1000);
      }
    }, 100);
    return () => clearInterval(id);
  }, []);
  return <span className="font-mono text-[10px] text-tide-light">{elapsed.toFixed(1)}s</span>;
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
  if (attachments.length === 0) return null;
  const images = attachments.filter((a) => a.is_image);
  const files = attachments.filter((a) => !a.is_image);
  return (
    <div className="mb-2.5 space-y-2">
      {images.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {images.map((img) => (
            <a
              key={img.id}
              href={img.url}
              target="_blank"
              rel="noreferrer"
              title={`${img.original_name} (${formatFileSize(img.size_bytes)}) — abrir imagem`}
              className="group relative block overflow-hidden rounded-xl border border-tide-light/20 bg-abyss/80"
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
            </a>
          ))}
        </div>
      )}
      {files.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {files.map((f) => (
            <a
              key={f.id}
              href={f.url}
              target="_blank"
              rel="noreferrer"
              download={f.original_name}
              className="inline-flex max-w-[240px] items-center gap-1.5 rounded-xl border border-tide-light/18 bg-abyss/75 px-2.5 py-1.5 text-[11px] text-tide-glacial hover:border-tide-light/40 transition-colors"
              title={`${f.original_name} (${formatFileSize(f.size_bytes)})`}
            >
              <FileText className="h-3.5 w-3.5 shrink-0 text-tide-light" />
              <span className="truncate">{f.original_name}</span>
              <span className="shrink-0 font-mono text-[9.5px] text-slate-400">
                {formatFileSize(f.size_bytes)}
              </span>
            </a>
          ))}
        </div>
      )}
    </div>
  );
});

interface ChatMessageItemProps {
  message: ChatMessage;
  isSpeaking: boolean;
  onSpeak: (msgId: string, content: string) => void;
}

const ChatMessageItem = memo(function ChatMessageItem({
  message: m,
  isSpeaking,
  onSpeak,
}: ChatMessageItemProps) {
  const isUser = m.role === "user";
  const attachments = extractMessageAttachments(m.metadata);
  return (
    <div
      className={`chat-msg-item chat-msg-enter flex gap-3.5 ${
        isUser ? "justify-end" : "justify-start"
      }`}
    >
      {!isUser && (
        <div className="mt-1 flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-tide-ready/30 bg-tide-action/10 shadow-[0_0_14px_rgba(94,234,212,0.22)]">
          <span className="h-2.5 w-2.5 rounded-full bg-tide-ready shadow-[0_0_8px_#5EEAD4]" />
        </div>
      )}

      <div
        className={`max-w-[84%] rounded-2xl px-4 py-3 text-[13.5px] leading-relaxed ${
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
        {m.content && <div className="whitespace-pre-wrap break-words">{m.content}</div>}

        {/* Bottom Footer: Model & Provider metadata + Replay Jarvis voice */}
        {!isUser && (
          <div className="mt-2.5 flex items-center justify-between gap-4 border-t border-tide-light/10 pt-2">
            <span className="font-mono text-[10px] text-slate-500">
              {m.provider}
              {m.model ? ` · ${m.model}` : ""}
              {m.effort ? ` · ${m.effort}` : ""}
            </span>
            <button
              type="button"
              onClick={() => onSpeak(m.id, m.content)}
              className={`inline-flex items-center gap-1 rounded-lg px-2 py-0.5 text-[10px] transition-colors ${
                isSpeaking
                  ? "bg-tide-ready/15 text-tide-ready"
                  : "text-slate-500 hover:bg-elevated hover:text-tide-light"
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
}: {
  messages: ChatMessage[];
  speakingMsgId: string | null;
  onSpeak: (msgId: string, content: string) => void;
}) {
  return (
    <>
      {messages.map((m) => (
        <ChatMessageItem
          key={m.id}
          message={m}
          isSpeaking={speakingMsgId === m.id}
          onSpeak={onSpeak}
        />
      ))}
    </>
  );
});

export const ChatWorkspace = memo(function ChatWorkspace({
  snapshot,
  providers,
  projects,
  orchestratorSettings,
  appSettings,
  branchInfo,
  sseConnected,
  diffSummary,
  busy,
  onSendMessage,
  onRefreshAfterVoiceTurn,
  onUpdateAppSettings,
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
  onCallOpenChange,
}: ChatWorkspaceProps) {
  const [draft, setDraft] = useState("");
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

  const endRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const prevThreadIdRef = useRef<string>(snapshot.thread.id);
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

  // Reset transient composer draft & staged files when opening a new or different conversation
  useEffect(() => {
    setDraft("");
    setPendingUserText(null);
    setPendingUserAttachments([]);
    setStagedAttachments([]);
    setUploadError(null);
    setDictationError(null);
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
  const modelOptions = useMemo(
    () => currentProvider?.available_models ?? [],
    [currentProvider]
  );
  const effortOptions = useMemo(
    () => currentProvider?.supported_efforts ?? ["low", "medium", "high", "xhigh", "max"],
    [currentProvider]
  );
  const activeProfile = currentProvider?.profiles?.[orchestratorSettings.mode];

  const providerMenuOptions = useMemo(
    () =>
      providers.map((p) => ({
        value: p.provider,
        label: p.display_name,
        sublabel: p.authenticated ? "Assinatura OAuth ativa" : "Aguardando login OAuth",
        dotColor: (p.authenticated ? "ready" : "amber") as "ready" | "amber",
      })),
    [providers]
  );

  const modelMenuOptions = useMemo(
    () =>
      modelOptions.map((m) => ({
        value: m.id,
        label: m.label,
        badge: m.default_effort,
      })),
    [modelOptions]
  );

  const effortMenuOptions = useMemo(
    () =>
      effortOptions.map((eff) => ({
        value: eff,
        label: `Esforço: ${eff}`,
      })),
    [effortOptions]
  );

  useEffect(() => {
    const switchedThread = prevThreadIdRef.current !== thread.id;
    prevThreadIdRef.current = thread.id;
    endRef.current?.scrollIntoView({ behavior: switchedThread ? "auto" : "smooth" });
  }, [thread.id, messages.length, pendingUserText, busy, linked_run?.run.status, linked_run?.checkpoints.length]);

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
    setDraft("");
    setStagedAttachments([]);
    setUploadError(null);
    setPendingUserText(text);
    setPendingUserAttachments(attachmentsToSend);
    try {
      await onSendMessage(
        text,
        attachmentsToSend.map((a) => a.id)
      );
    } finally {
      setPendingUserText(null);
      setPendingUserAttachments([]);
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

  const webSearchEnabled = thread.web_search_enabled ?? true;
  const browserEnabled = thread.browser_enabled ?? true;

  const thinkingLabel = thread.orchestrator_enabled
    ? "J.A.R.V.I.S está planejando e validando premissas..."
    : thread.plan_mode
    ? "J.A.R.V.I.S está analisando em modo Plan..."
    : browserEnabled || webSearchEnabled
    ? "J.A.R.V.I.S está pesquisando e processando..."
    : "J.A.R.V.I.S está pensando...";

  const hasPendingTurn = pendingUserText !== null || pendingUserAttachments.length > 0;
  const showEmptyHero = messages.length === 0 && !linked_run && !hasPendingTurn;

  return (
    <div className="relative z-10 flex h-screen flex-1 flex-col">
      {/* Ultra-Clean Minimal Header */}
      <header className="flex items-center justify-between gap-4 px-6 py-3.5 border-b border-tide-light/10 bg-[#080E18]/80">
        <div className="flex items-center gap-2.5 min-w-0">
          {thread.color && (
            <span
              className={`h-2.5 w-2.5 shrink-0 rounded-full ${getChatColorSpec(thread.color).dotClass}`}
              title={`Cor: ${getChatColorSpec(thread.color).label}`}
            />
          )}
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
              <span
                className={`font-mono text-[10px] ${
                  currentProvider.usage?.quota?.primary_percent_remaining != null
                    ? currentProvider.usage.quota.primary_percent_remaining <= 15
                      ? "text-rose-400"
                      : currentProvider.usage.quota.primary_percent_remaining <= 35
                      ? "text-tide-amber"
                      : "text-tide-ready"
                    : "text-slate-500"
                }`}
              >
                {currentProvider.usage?.quota?.primary_percent_remaining != null
                  ? `${Math.round(currentProvider.usage.quota.primary_percent_remaining)}% livre${
                      currentProvider.usage.quota.stale ? " (cache)" : ""
                    }`
                  : currentProvider.usage?.quota?.auth_status === "expired_refreshable"
                  ? "Renovar OAuth"
                  : !currentProvider.authenticated ||
                    currentProvider.usage?.quota?.status === "auth_required"
                  ? "Fazer login"
                  : "Cota indisponível"}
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
                    ? `Perfil ${orchestratorSettings.mode === "power" ? "Máximo" : orchestratorSettings.mode} · Crítica & Premissas, Checkpoints e Failover automático.`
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
              />

              {/* Optimistic User Bubble while awaiting response */}
              <AnimatePresence>
                {hasPendingTurn && (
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
                {(busy || hasPendingTurn) && (
                  <motion.div
                    initial={{ opacity: 0, y: 8 }}
                    animate={{ opacity: 1, y: 0 }}
                    exit={{ opacity: 0, y: -4 }}
                    transition={CALM_SPRING}
                    className="flex items-start gap-3.5"
                    aria-live="polite"
                  >
                    <div className="shrink-0 -ml-0.5">
                      <JarvisOrbCanvas
                        state="thinking"
                        audioLevel={0.45}
                        size={38}
                        paused={callOpen}
                      />
                    </div>
                    <div className="tide-panel min-w-[260px] max-w-md rounded-2xl px-4 py-3 space-y-2.5 border-tide-action/25 shadow-tideGlow">
                      <div className="flex items-center justify-between gap-4">
                        <span className="text-xs font-semibold tracking-wider text-tide-glacial">
                          J.A.R.V.I.S
                        </span>
                        <ThinkingElapsedClock />
                      </div>
                      <div className="flex items-center gap-2 text-xs text-slate-300">
                        <Loader2 className="h-3.5 w-3.5 animate-spin text-tide-ready" />
                        <span>{thinkingLabel}</span>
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
                      <div className="font-mono text-[10px] text-slate-500">
                        {thread.provider} · {thread.model} · {thread.effort || "medium"}
                      </div>
                    </div>
                  </motion.div>
                )}
              </AnimatePresence>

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

      {/* Bottom Floating Composer (Wide + Top Drag-to-Resize Handle + File Attachments + Web/Browser Tools) */}
      <div className="px-6 pb-4 pt-1">
        {(dictationError || uploadError) && (
          <div className={`mx-auto mb-2 ${chatWidthClass} text-center text-[11px] text-tide-amber`}>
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
              void handleAddFiles(e.target.files);
              e.target.value = "";
            }
          }}
        />

        <form
          onSubmit={(e) => void handleSubmit(e)}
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
              void handleAddFiles(e.dataTransfer.files);
            }
          }}
          className={`relative mx-auto ${chatWidthClass} rounded-2xl border bg-[linear-gradient(180deg,rgba(15,25,40,0.96),rgba(11,19,31,0.98))] shadow-[inset_0_1px_0_rgba(186,230,253,0.06),0_20px_60px_-20px_rgba(0,0,0,0.85)] transition-colors ${
            isDragOverComposer
              ? "border-dashed border-tide-ready bg-[#0D1E2E] shadow-[0_0_32px_-6px_rgba(94,234,212,0.5)]"
              : resizingComposer
              ? "border-tide-light/55 shadow-[0_0_28px_-6px_rgba(56,189,248,0.45)] select-none"
              : dictating
              ? "border-tide-ready/60 shadow-[0_0_28px_-4px_rgba(94,234,212,0.4)]"
              : thread.orchestrator_enabled
              ? "border-tide-action/45 shadow-tideGlow"
              : thread.plan_mode
              ? "border-tide-amber/40 shadow-amberGlow"
              : "border-tide-light/15 focus-within:border-tide-light/35"
          }`}
        >
          {/* Draggable Top Resize Grip Bar ("puxar para cima") */}
          <div
            role="separator"
            aria-orientation="horizontal"
            aria-label="Arraste para cima ou para baixo para redimensionar o campo de prompt"
            onPointerDown={handleComposerDragStart}
            onDoubleClick={handleToggleExpandComposer}
            title="Arraste para cima para expandir o editor de prompts (duplo clique alterna)"
            className="group flex h-4 w-full cursor-ns-resize items-center justify-center rounded-t-2xl hover:bg-tide-light/5 transition-colors"
          >
            <div className="flex items-center gap-1.5 text-slate-600 group-hover:text-tide-light transition-colors">
              <span className="h-1 w-10 rounded-full bg-tide-light/20 group-hover:bg-tide-light/65 transition-colors" />
              <GripHorizontal className="h-3 w-3 opacity-50 group-hover:opacity-100" />
              <span className="h-1 w-10 rounded-full bg-tide-light/20 group-hover:bg-tide-light/65 transition-colors" />
            </div>
          </div>

          {/* Staged Attachments Preview Strip */}
          {(stagedAttachments.length > 0 || uploadingFiles) && (
            <div className="flex flex-wrap items-center gap-2 px-4 pt-1 pb-2">
              {stagedAttachments.map((att) => (
                <div
                  key={att.id}
                  className="group inline-flex max-w-[230px] items-center gap-2 rounded-xl border border-tide-light/20 bg-abyss/80 pl-1.5 pr-2 py-1 text-[11px] text-slate-200"
                >
                  {att.is_image ? (
                    <img
                      src={att.url}
                      alt={att.original_name}
                      className="h-8 w-8 shrink-0 rounded-lg object-cover border border-tide-light/15"
                    />
                  ) : (
                    <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-elevated text-tide-light">
                      <FileText className="h-4 w-4" />
                    </div>
                  )}
                  <div className="min-w-0 flex-1">
                    <div className="truncate font-medium text-slate-100">
                      {att.original_name}
                    </div>
                    <div className="font-mono text-[9.5px] text-slate-400">
                      {formatFileSize(att.size_bytes)}
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => void handleRemoveStagedAttachment(att.id)}
                    aria-label={`Remover anexo ${att.original_name}`}
                    className="rounded-md p-0.5 text-slate-500 hover:bg-elevated hover:text-rose-400 transition-colors"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                </div>
              ))}
              {uploadingFiles && (
                <span className="inline-flex items-center gap-1.5 rounded-xl border border-tide-action/30 bg-tide-action/10 px-2.5 py-1.5 text-[11px] text-tide-glacial">
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  Anexando...
                </span>
              )}
            </div>
          )}

          <div className="relative px-4 pt-1 pb-2">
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
                  void handleAddFiles(pastedFiles);
                }
              }}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  void handleSubmit();
                }
              }}
              style={{ height: `${composerHeight}px` }}
              placeholder={
                isDragOverComposer
                  ? "Solte os arquivos aqui para anexar à sessão..."
                  : dictating
                  ? "Gravando seu microfone... clique no microfone novamente para finalizar."
                  : transcribingDictation
                  ? "Transcrevendo áudio localmente..."
                  : thread.orchestrator_enabled
                  ? "Descreva a tarefa ou arraste arquivos — o J.A.R.V.I.S vai planejar com Crítica & Premissas e Checkpoints..."
                  : thread.plan_mode
                  ? "Descreva o que o J.A.R.V.I.S deve planejar em modo somente leitura (/plan)..."
                  : "Fale, escreva, cole prints ou arraste arquivos para o J.A.R.V.I.S..."
              }
              className="w-full resize-none bg-transparent pr-10 text-sm leading-relaxed text-slate-100 placeholder:text-slate-500 focus:outline-none"
            />

            {/* Quick 1-click Expand / Collapse button + subtle length counter for long prompts */}
            <div className="absolute right-3 top-1 flex flex-col items-end gap-1">
              <Tooltip
                text={
                  isExpandedComposer
                    ? "Recolher caixa de prompt"
                    : "Expandir caixa para prompts longos (ou arraste a barra superior)"
                }
              >
                <button
                  type="button"
                  onClick={handleToggleExpandComposer}
                  aria-label={isExpandedComposer ? "Recolher editor de prompt" : "Expandir editor de prompt"}
                  className="rounded-lg border border-tide-light/12 bg-abyss/70 p-1.5 text-slate-400 hover:border-tide-light/35 hover:text-tide-light transition-colors"
                >
                  {isExpandedComposer ? (
                    <Minimize2 className="h-3.5 w-3.5" />
                  ) : (
                    <Maximize2 className="h-3.5 w-3.5" />
                  )}
                </button>
              </Tooltip>

              {(draft.length > 120 || draft.includes("\n")) && (
                <span className="font-mono text-[10px] text-slate-500">
                  {draft.split("\n").length}L · {draft.length}c
                </span>
              )}
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-tide-light/10 px-3 py-2.5">
            {/* Left: Provider/Model/Effort + Plan Switch + Orquestrador Switch */}
            <div className="flex flex-wrap items-center gap-1.5">
              <SelectMenu
                ariaLabel="Selecionar assinatura"
                compact
                placement="top"
                menuWidthClass="min-w-[195px]"
                value={thread.provider}
                options={providerMenuOptions}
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
                    options={modelMenuOptions}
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
                    menuWidthClass="min-w-[155px]"
                    value={thread.effort || "medium"}
                    options={effortMenuOptions}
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

              <Tooltip text="Ativa modo /plan somente leitura para planejar e auditar sem editar arquivos.">
                <div className="inline-flex items-center gap-1.5 rounded-xl border border-tide-light/12 bg-abyss/60 px-2 py-1.5">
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

              <Tooltip text="Ativa esteira multi-agentes: Crítica & Premissas, Revisão Cruzada, Checkpoints e Failover automático.">
                <div className="inline-flex items-center gap-1.5 rounded-xl border border-tide-light/12 bg-abyss/60 px-2 py-1.5">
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

              <Tooltip text="Permite ao agente fazer pesquisas na web e consultar páginas online nesta conversa.">
                <button
                  type="button"
                  onClick={() => void onUpdateThread({ web_search_enabled: !webSearchEnabled })}
                  aria-pressed={webSearchEnabled}
                  className={`inline-flex items-center gap-1.5 rounded-xl border px-2.5 py-1.5 text-xs font-medium transition-colors ${
                    webSearchEnabled
                      ? "border-tide-action/40 bg-tide-action/12 text-tide-glacial hover:bg-tide-action/20"
                      : "border-tide-light/12 bg-abyss/60 text-slate-400 hover:border-tide-light/25 hover:text-slate-200"
                  }`}
                >
                  <Globe className="h-3.5 w-3.5" />
                  <span>Web</span>
                </button>
              </Tooltip>

              <Tooltip text="Permite ao agente abrir e controlar o navegador (Chrome / DevTools / automação) e executar ferramentas sem bloqueio.">
                <button
                  type="button"
                  onClick={() => void onUpdateThread({ browser_enabled: !browserEnabled })}
                  aria-pressed={browserEnabled}
                  className={`inline-flex items-center gap-1.5 rounded-xl border px-2.5 py-1.5 text-xs font-medium transition-colors ${
                    browserEnabled
                      ? "border-tide-ready/40 bg-tide-ready/12 text-tide-ready hover:bg-tide-ready/20"
                      : "border-tide-light/12 bg-abyss/60 text-slate-400 hover:border-tide-light/25 hover:text-slate-200"
                  }`}
                >
                  <Compass className="h-3.5 w-3.5" />
                  <span>Navegador</span>
                </button>
              </Tooltip>
            </div>

            {/* Right: Attach Files + Mode + Dictation Mic + Live Call Orb + Send */}
            <div className="flex items-center gap-1.5">
              <Tooltip text="Anexar arquivos, imagens, PDFs ou código (também pode arrastar ou colar Ctrl+V)">
                <button
                  type="button"
                  disabled={uploadingFiles || busy}
                  onClick={() => fileInputRef.current?.click()}
                  aria-label="Anexar arquivos na conversa"
                  className={`relative inline-flex h-8 w-8 items-center justify-center rounded-xl border transition-colors disabled:opacity-45 ${
                    stagedAttachments.length > 0
                      ? "border-tide-light/40 bg-tide-light/15 text-tide-glacial hover:bg-tide-light/25"
                      : "border-tide-light/15 bg-elevated/70 text-slate-300 hover:border-tide-light/35 hover:text-tide-light"
                  }`}
                >
                  {uploadingFiles ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Paperclip className="h-3.5 w-3.5" />
                  )}
                  {stagedAttachments.length > 0 && (
                    <span className="absolute -right-1 -top-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-tide-action px-1 font-mono text-[9px] font-bold text-abyss">
                      {stagedAttachments.length}
                    </span>
                  )}
                </button>
              </Tooltip>

              <Tooltip text="Modo Simulação testa todo o fluxo sem gastar cota real. Clique para alternar para sua assinatura OAuth real.">
                <button
                  type="button"
                  onClick={() => void onUpdateThread({ dry_run: !thread.dry_run })}
                  className={`inline-flex items-center gap-1 rounded-xl border px-2.5 py-1.5 text-xs font-medium transition-colors ${
                    thread.dry_run
                      ? "border-tide-amber/35 bg-tide-amber/10 text-tide-amber hover:bg-tide-amber/20"
                      : "border-tide-ready/30 bg-tide-ready/10 text-tide-ready hover:bg-tide-ready/20"
                  }`}
                >
                  <Sparkles className="h-3 w-3" />
                  {thread.dry_run ? "Simulação" : "OAuth Real"}
                </button>
              </Tooltip>

              {/* Microphone Dictation Button (local faster-whisper CPU/GPU) */}
              <Tooltip
                text={
                  dictating
                    ? "Parar gravação e transcrever para o campo"
                    : transcribingDictation
                    ? "Transcrevendo sua fala..."
                    : "Falar o prompt pelo microfone (transcrição local)"
                }
              >
                <button
                  type="button"
                  onClick={() => void handleToggleDictation()}
                  disabled={transcribingDictation}
                  aria-label={dictating ? "Parar ditado por voz" : "Ditar prompt pelo microfone"}
                  className={`inline-flex h-8 w-8 items-center justify-center rounded-xl border transition-colors ${
                    dictating
                      ? "border-tide-ready bg-tide-ready/20 text-tide-ready animate-pulse"
                      : transcribingDictation
                      ? "border-tide-action/50 bg-tide-action/15 text-tide-light"
                      : "border-tide-light/15 bg-elevated/70 text-slate-300 hover:border-tide-light/35 hover:text-tide-light"
                  }`}
                >
                  {transcribingDictation ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : dictating ? (
                    <MicOff className="h-3.5 w-3.5" />
                  ) : (
                    <Mic className="h-3.5 w-3.5" />
                  )}
                </button>
              </Tooltip>

              {/* Real-Time J.A.R.V.I.S Voice Call Mode Button */}
              <Tooltip text="Modo Ligação: conversa em tempo real por voz com o J.A.R.V.I.S (Gemini 4 Neon High)">
                <button
                  type="button"
                  onClick={() => setCallOpen(true)}
                  aria-label="Abrir modo ligação em tempo real com J.A.R.V.I.S"
                  className="inline-flex h-8 w-8 items-center justify-center rounded-xl border border-tide-ready/30 bg-tide-ready/10 text-tide-ready hover:bg-tide-ready/20 hover:border-tide-ready/50 transition-colors shadow-[0_0_14px_rgba(94,234,212,0.18)]"
                >
                  <AudioLines className="h-3.5 w-3.5" />
                </button>
              </Tooltip>

              <button
                type="submit"
                disabled={busy || uploadingFiles || (!draft.trim() && stagedAttachments.length === 0)}
                className="inline-flex items-center gap-1.5 rounded-xl bg-tide-action px-3.5 py-1.5 text-xs font-semibold text-abyss hover:bg-tide-light transition-colors disabled:opacity-40"
              >
                {busy ? (
                  <>
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    Pensando
                  </>
                ) : (
                  <>
                    <Send className="h-3.5 w-3.5" />
                    {thread.orchestrator_enabled || thread.plan_mode ? "Planejar" : "Enviar"}
                  </>
                )}
              </button>
            </div>
          </div>
        </form>

        <BranchPickerPopover
          projects={projects}
          selectedProjectDir={thread.project_dir}
          selectedBranch={thread.branch_name}
          worktreePath={thread.worktree_path}
          branchInfo={branchInfo}
          maxWidthClass={chatWidthClass}
          onSelectProject={onSelectProjectOnChat}
          onSelectBranch={onSelectBranchOnChat}
          onCreateWorktree={onCreateWorktreeOnChat}
          onOpenAddProject={onOpenAddProject}
        />
      </div>

      {/* Full-Screen Fluid Holographic J.A.R.V.I.S Call Mode (locked Gemini 4 Neon High · OAuth Real) */}
      <JarvisCallOverlay
        open={callOpen}
        threadId={thread.id}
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
