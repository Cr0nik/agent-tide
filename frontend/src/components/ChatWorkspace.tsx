import { useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  AudioLines,
  GitBranch,
  GripHorizontal,
  Loader2,
  Maximize2,
  Mic,
  MicOff,
  Minimize2,
  Send,
  Settings2,
  Sparkles,
  User,
  Volume2,
  VolumeX,
} from "lucide-react";
import type {
  AppUserSettings,
  BranchInfo,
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
  onSendMessage: (content: string) => Promise<string | null>;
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
}: ChatWorkspaceProps) {
  const [draft, setDraft] = useState("");
  const [pendingUserText, setPendingUserText] = useState<string | null>(null);
  const [thinkingElapsed, setThinkingElapsed] = useState(0);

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
  const browserDictationRef = useRef<SpeechRecognitionLike | null>(null);
  const dictationRecorderRef = useRef<MediaRecorder | null>(null);
  const dictationStreamRef = useRef<MediaStream | null>(null);
  const dictationChunksRef = useRef<Blob[]>([]);
  const playbackRef = useRef<SpeechPlaybackHandle | null>(null);
  const { thread, messages, linked_run } = snapshot;

  useEffect(() => {
    if (!resizingComposer && appSettings.composer_height) {
      setComposerHeight(appSettings.composer_height);
    }
  }, [appSettings.composer_height, resizingComposer]);

  // Reset transient composer draft when opening a new or different conversation
  useEffect(() => {
    setDraft("");
    setPendingUserText(null);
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
    setResizingComposer(true);

    const onMove = (ev: PointerEvent) => {
      const deltaY = startY - ev.clientY;
      latestH = Math.max(84, Math.min(maxH, Math.round(startHeight + deltaY)));
      setComposerHeight(latestH);
    };
    const onUp = () => {
      setResizingComposer(false);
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

  // Live elapsed counter while Jarvis is processing
  useEffect(() => {
    if (!busy && !pendingUserText) {
      setThinkingElapsed(0);
      return;
    }
    const started = Date.now();
    const id = setInterval(() => {
      setThinkingElapsed((Date.now() - started) / 1000);
    }, 100);
    return () => clearInterval(id);
  }, [busy, pendingUserText]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages.length, pendingUserText, busy, linked_run?.run.status, linked_run?.checkpoints.length]);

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

  const handleSubmit = async (e?: React.FormEvent) => {
    e?.preventDefault();
    const text = draft.trim();
    if (!text || busy) return;
    if (dictating) stopDictation(true);
    setDraft("");
    setPendingUserText(text);
    try {
      await onSendMessage(text);
    } finally {
      setPendingUserText(null);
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

  const handleSpeakMessage = async (msgId: string, content: string) => {
    if (speakingMsgId === msgId) {
      playbackRef.current?.stop();
      playbackRef.current = null;
      setSpeakingMsgId(null);
      return;
    }
    playbackRef.current?.stop();
    setSpeakingMsgId(msgId);
    playbackRef.current = await playJarvisSpeech(content, {
      presetId: appSettings.voice_preset_id,
      pronunciation: appSettings.voice_pronunciation,
      cinematicDsp: appSettings.voice_cinematic_dsp,
      onEnd: () => {
        setSpeakingMsgId(null);
        playbackRef.current = null;
      },
    });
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

  const thinkingLabel = thread.orchestrator_enabled
    ? "J.A.R.V.I.S está planejando e validando premissas..."
    : thread.plan_mode
    ? "J.A.R.V.I.S está analisando em modo Plan..."
    : "J.A.R.V.I.S está pensando...";

  const showEmptyHero = messages.length === 0 && !linked_run && !pendingUserText;

  return (
    <div className="relative z-10 flex h-screen flex-1 flex-col">
      {/* Ultra-Clean Minimal Header */}
      <header className="flex items-center justify-between gap-4 px-6 py-3.5 border-b border-tide-light/10 bg-[#080E18]/60 backdrop-blur-md">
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
        <div className={`mx-auto ${chatWidthClass} space-y-6 transition-all duration-200`}>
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
                const isSpeakingThis = speakingMsgId === m.id;
                return (
                  <motion.div
                    key={m.id}
                    initial={{ opacity: 0, y: 8 }}
                    animate={{ opacity: 1, y: 0 }}
                    transition={CALM_SPRING}
                    className={`flex gap-3.5 ${isUser ? "justify-end" : "justify-start"}`}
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

                      {/* Body */}
                      <div className="whitespace-pre-wrap break-words">{m.content}</div>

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
                            onClick={() => void handleSpeakMessage(m.id, m.content)}
                            className={`inline-flex items-center gap-1 rounded-lg px-2 py-0.5 text-[10px] transition-colors ${
                              isSpeakingThis
                                ? "bg-tide-ready/15 text-tide-ready"
                                : "text-slate-500 hover:bg-elevated hover:text-tide-light"
                            }`}
                            title={isSpeakingThis ? "Parar leitura" : "Ouvir na voz do J.A.R.V.I.S"}
                          >
                            {isSpeakingThis ? (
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
                  </motion.div>
                );
              })}

              {/* Optimistic User Bubble while awaiting response */}
              <AnimatePresence>
                {pendingUserText && (
                  <motion.div
                    initial={{ opacity: 0, y: 8 }}
                    animate={{ opacity: 1, y: 0 }}
                    exit={{ opacity: 0 }}
                    transition={CALM_SPRING}
                    className="flex justify-end gap-3.5"
                  >
                    <div className="max-w-[84%] rounded-2xl bg-elevated border border-tide-light/18 px-4 py-3 text-[13.5px] leading-relaxed text-slate-100">
                      <div className="whitespace-pre-wrap break-words">{pendingUserText}</div>
                    </div>
                    <div className="mt-1 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-elevated border border-tide-light/12 text-slate-300">
                      <User className="h-4 w-4" />
                    </div>
                  </motion.div>
                )}
              </AnimatePresence>

              {/* Alive Fluid Jarvis Loading Indicator (never looks frozen!) */}
              <AnimatePresence>
                {(busy || pendingUserText) && (
                  <motion.div
                    initial={{ opacity: 0, y: 8 }}
                    animate={{ opacity: 1, y: 0 }}
                    exit={{ opacity: 0, y: -4 }}
                    transition={CALM_SPRING}
                    className="flex items-start gap-3.5"
                    aria-live="polite"
                  >
                    <div className="shrink-0 -ml-0.5">
                      <JarvisOrbCanvas state="thinking" audioLevel={0.45} size={38} />
                    </div>
                    <div className="tide-panel min-w-[260px] max-w-md rounded-2xl px-4 py-3 space-y-2.5 border-tide-action/25 shadow-tideGlow">
                      <div className="flex items-center justify-between gap-4">
                        <span className="text-xs font-semibold tracking-wider text-tide-glacial">
                          J.A.R.V.I.S
                        </span>
                        <span className="font-mono text-[10px] text-tide-light">
                          {thinkingElapsed.toFixed(1)}s
                        </span>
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

      {/* Bottom Floating Composer (Wide + Top Drag-to-Resize Handle for Long Prompts) */}
      <div className="px-6 pb-4 pt-1">
        {dictationError && (
          <div className={`mx-auto mb-2 ${chatWidthClass} text-center text-[11px] text-tide-amber`}>
            {dictationError}
          </div>
        )}

        <form
          onSubmit={(e) => void handleSubmit(e)}
          className={`mx-auto ${chatWidthClass} rounded-2xl border bg-[#0C1523]/95 backdrop-blur-xl shadow-[0_20px_60px_-20px_rgba(0,0,0,0.85)] transition-colors ${
            resizingComposer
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

          <div className="relative px-4 pt-1 pb-2">
            <textarea
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  void handleSubmit();
                }
              }}
              style={{ height: `${composerHeight}px` }}
              placeholder={
                dictating
                  ? "Gravando seu microfone... clique no microfone novamente para finalizar."
                  : transcribingDictation
                  ? "Transcrevendo áudio localmente..."
                  : thread.orchestrator_enabled
                  ? "Descreva a tarefa — o J.A.R.V.I.S vai planejar com Crítica & Premissas e Checkpoints..."
                  : thread.plan_mode
                  ? "Descreva o que o J.A.R.V.I.S deve planejar em modo somente leitura (/plan)..."
                  : "Fale ou escreva para o J.A.R.V.I.S (arraste a borda superior para cima para prompts longos)..."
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
                    menuWidthClass="min-w-[155px]"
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
            </div>

            {/* Right: Mode + Dictation Mic + Live Call Orb + Send */}
            <div className="flex items-center gap-1.5">
              <Tooltip text="Modo Simulação testa todo o fluxo sem gastar cota real. Clique para alternar para sua assinatura OAuth real.">
                <button
                  type="button"
                  onClick={() => void onUpdateThread({ dry_run: !thread.dry_run })}
                  className={`inline-flex items-center gap-1 rounded-xl border px-2.5 py-1.5 text-xs font-medium transition-all ${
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
                  className={`inline-flex h-8 w-8 items-center justify-center rounded-xl border transition-all ${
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
                  className="inline-flex h-8 w-8 items-center justify-center rounded-xl border border-tide-ready/30 bg-tide-ready/10 text-tide-ready hover:bg-tide-ready/20 hover:border-tide-ready/50 transition-all shadow-[0_0_14px_rgba(94,234,212,0.18)]"
                >
                  <AudioLines className="h-3.5 w-3.5" />
                </button>
              </Tooltip>

              <button
                type="submit"
                disabled={busy || !draft.trim()}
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
        onVoicePresetChange={(preset) => void onUpdateAppSettings({ voice_preset_id: preset })}
        onEngineModeChange={(mode) => void onUpdateAppSettings({ voice_engine_mode: mode })}
        onTurnCompleted={onRefreshAfterVoiceTurn}
        onClose={() => setCallOpen(false)}
      />
    </div>
  );
}
