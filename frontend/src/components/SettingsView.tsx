import { useEffect, useRef, useState } from "react";
import { motion } from "framer-motion";
import {
  Check,
  Cloud,
  Cpu,
  Info,
  Monitor,
  Play,
  Settings,
  Square,
  User,
  Volume2,
  Zap,
} from "lucide-react";
import type { AppUserSettings, ChatWidthMode, ProviderInfo, VoiceEngineMode } from "../types";
import { findModel } from "../modelOptions";
import {
  DEFAULT_VOICE_PRESETS,
  buildGreetingPreview,
  fetchVoiceCapabilities,
  playJarvisSpeech,
  warmupVoice,
  type SpeechPlaybackHandle,
  type VoiceCapabilities,
} from "../voice";
import { SelectMenu } from "./ui/SelectMenu";
import { ToggleSwitch } from "./ui/ToggleSwitch";

interface SettingsViewProps {
  settings: AppUserSettings;
  providers: ProviderInfo[];
  onSaveSettings: (patch: Partial<AppUserSettings>) => Promise<boolean>;
}

const WIDTH_OPTIONS: Array<{
  id: ChatWidthMode;
  label: string;
  desc: string;
}> = [
  { id: "comfortable", label: "Confortável", desc: "896px centralizado" },
  { id: "wide", label: "Amplo", desc: "1152px · ideal p/ telas grandes" },
  { id: "full", label: "Tela Cheia", desc: "100% da largura disponível" },
];

const COMPOSER_PRESETS = [
  { label: "Compacta", height: 96 },
  { label: "Média", height: 140 },
  { label: "Longa", height: 220 },
  { label: "Gigante", height: 320 },
];

export function SettingsView({ settings, providers, onSaveSettings }: SettingsViewProps) {
  const [draft, setDraft] = useState<AppUserSettings>(settings);
  const [saving, setSaving] = useState(false);
  const [savedToast, setSavedToast] = useState(false);
  const [caps, setCaps] = useState<VoiceCapabilities | null>(null);
  const [testingVoice, setTestingVoice] = useState(false);
  const playbackRef = useRef<SpeechPlaybackHandle | null>(null);

  useEffect(() => {
    setDraft(settings);
  }, [settings]);

  useEffect(() => {
    void fetchVoiceCapabilities()
      .then((c) => setCaps(c))
      .catch(() => {});
    return () => {
      playbackRef.current?.stop();
    };
  }, []);

  const greetingPreview = buildGreetingPreview({
    userName: draft.user_name,
    customGreeting: draft.voice_custom_greeting,
  });

  const handleSave = async () => {
    setSaving(true);
    setSavedToast(false);
    try {
      if (!(await onSaveSettings(draft))) return;
      if (draft.voice_engine_mode === "cpu" || draft.voice_engine_mode === "gpu") {
        void warmupVoice(draft.voice_engine_mode, draft.voice_preset_id).catch(() => {});
      }
      setSavedToast(true);
      setTimeout(() => setSavedToast(false), 2600);
    } finally {
      setSaving(false);
    }
  };

  const handleTestVoice = async () => {
    if (testingVoice) {
      playbackRef.current?.stop();
      playbackRef.current = null;
      setTestingVoice(false);
      return;
    }
    setTestingVoice(true);
    playbackRef.current = await playJarvisSpeech(greetingPreview, {
      presetId: draft.voice_preset_id,
      pronunciation: draft.voice_pronunciation || "Javis",
      cinematicDsp: draft.voice_cinematic_dsp,
      onEnd: () => {
        setTestingVoice(false);
        playbackRef.current = null;
      },
    });
  };

  const voiceModes: Array<{
    id: VoiceEngineMode;
    title: string;
    badge: string;
    desc: string;
    icon: React.ReactNode;
  }> = [
    {
      id: "browser",
      title: "Zero CPU (Navegador)",
      badge: "Mais rápido · 0% CPU local",
      desc: "Usa o reconhecimento em nuvem do Chrome/Edge sem gastar CPU/GPU local. Em webviews embarcados, faz fallback automático para CPU INT8.",
      icon: <Cloud className="h-4 w-4 text-tide-light" />,
    },
    {
      id: "cpu",
      title: "Sem GPU (CPU INT8)",
      badge: `${caps?.cpu_threads ?? 8} threads · universal`,
      desc: "Whisper base quantizado (INT8) pré-aquecido na CPU. Funciona em qualquer navegador ou webview com alta precisão em PT-BR (~0.4–0.8s).",
      icon: <Cpu className="h-4 w-4 text-tide-glacial" />,
    },
    {
      id: "gpu",
      title: "GPU Local (CUDA)",
      badge: caps?.cuda_available
        ? caps.gpu_name ?? "NVIDIA CUDA ativa"
        : "Sem CUDA neste PC (auto-fallback)",
      desc: "Whisper small FP16 na VRAM de placas NVIDIA (~100ms). Em notebooks sem placa NVIDIA, usa CPU INT8 automaticamente.",
      icon: <Zap className="h-4 w-4 text-tide-ready" />,
    },
  ];

  return (
    <div className="relative z-10 flex h-screen flex-1 flex-col overflow-hidden">
      {/* Header */}
      <header className="flex items-center justify-between gap-4 border-b border-tide-light/10 bg-[#080E18]/82 px-8 py-4">
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl border border-tide-light/20 bg-tide-action/15 text-tide-light">
            <Settings className="h-4 w-4" />
          </div>
          <div>
            <h1 className="text-base font-semibold tracking-tight text-slate-100">
              Configurações
            </h1>
            <p className="text-xs text-slate-400">
              Perfil pessoal, motor de voz do J.A.R.V.I.S e layout do chat (salvo apenas no SQLite local, fora do Git).
            </p>
          </div>
        </div>

        <button
          type="button"
          onClick={() => void handleSave()}
          disabled={saving}
          className="inline-flex items-center gap-2 rounded-xl bg-tide-action px-4 py-2 text-xs font-semibold text-abyss hover:bg-tide-light transition-colors disabled:opacity-50"
        >
          {savedToast ? (
            <>
              <Check className="h-3.5 w-3.5" />
              Configurações salvas
            </>
          ) : saving ? (
            "Salvando..."
          ) : (
            "Salvar alterações"
          )}
        </button>
      </header>

      {/* Scrollable Content */}
      <div className="flex-1 overflow-y-auto px-8 py-7">
        <div className="mx-auto max-w-4xl space-y-6 pb-12">
          {/* 1. Perfil & Contexto Global */}
          <motion.section
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            className="tide-panel rounded-2xl p-6 space-y-5"
          >
            <div className="flex items-center gap-2.5 border-b border-tide-light/10 pb-3.5">
              <User className="h-4 w-4 text-tide-light" />
              <div>
                <h2 className="text-sm font-semibold text-slate-100">
                  Seu Perfil & Contexto para o Agent Tide
                </h2>
                <p className="text-[11px] text-slate-400">
                  Injetado de forma compacta apenas no 1º turno de cada conversa e usado na saudação do J.A.R.V.I.S.
                </p>
              </div>
            </div>

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-slate-300">
                  Seu nome (como o J.A.R.V.I.S deve te chamar)
                </label>
                <input
                  type="text"
                  value={draft.user_name}
                  onChange={(e) => setDraft({ ...draft, user_name: e.target.value })}
                  placeholder="Ex.: Alex"
                  className="w-full rounded-xl border border-tide-light/15 bg-abyss/80 px-3.5 py-2.5 text-sm text-slate-100 placeholder:text-slate-500 focus:border-tide-light/45 focus:outline-none"
                />
              </div>

              <div className="space-y-1.5">
                <label className="text-xs font-medium text-slate-300">
                  Papel / Área principal
                </label>
                <input
                  type="text"
                  value={draft.user_role}
                  onChange={(e) => setDraft({ ...draft, user_role: e.target.value })}
                  placeholder="Ex.: Engenheiro de Software, Tech Lead, Arquiteto..."
                  className="w-full rounded-xl border border-tide-light/15 bg-abyss/80 px-3.5 py-2.5 text-sm text-slate-100 placeholder:text-slate-500 focus:border-tide-light/45 focus:outline-none"
                />
              </div>
            </div>

            <div className="space-y-1.5">
              <label className="text-xs font-medium text-slate-300">
                Informações úteis & preferências globais para o Agent Tide
              </label>
              <textarea
                rows={4}
                value={draft.user_context}
                onChange={(e) => setDraft({ ...draft, user_context: e.target.value })}
                placeholder="Ex.: Trabalho com Python, TypeScript/React e FastAPI no Windows. Prefiro respostas diretas em PT-BR, arquitetura limpa, sem dependências desnecessárias e sempre com testes automatizados."
                className="w-full rounded-xl border border-tide-light/15 bg-abyss/80 px-3.5 py-2.5 text-sm text-slate-100 placeholder:text-slate-500 focus:border-tide-light/45 focus:outline-none leading-relaxed"
              />
              <p className="text-[11px] text-slate-500">
                Armazenado exclusivamente no banco local (`data/agent_tide.db`, ignorado pelo Git) — zero vazamento em commits.
              </p>
            </div>
          </motion.section>

          {/* 2. Voz & J.A.R.V.I.S */}
          <motion.section
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ delay: 0.04 }}
            className="tide-panel rounded-2xl p-6 space-y-5"
          >
            <div className="flex items-center justify-between gap-3 border-b border-tide-light/10 pb-3.5">
              <div className="flex items-center gap-2.5">
                <Volume2 className="h-4 w-4 text-tide-ready" />
                <div>
                  <h2 className="text-sm font-semibold text-slate-100">
                    Voz & J.A.R.V.I.S (Modo Ligação · Gemini 4 Neon High)
                  </h2>
                  <p className="text-[11px] text-slate-400">
                    Escolha o motor de transcrição, voz neural, pronúncia sem pontos e saudação inicial.
                  </p>
                </div>
              </div>

              <button
                type="button"
                onClick={() => void handleTestVoice()}
                className={`inline-flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-xs font-medium transition-all ${
                  testingVoice
                    ? "border-tide-ready/50 bg-tide-ready/15 text-tide-ready"
                    : "border-tide-light/20 bg-elevated/80 text-tide-glacial hover:border-tide-light/40"
                }`}
              >
                {testingVoice ? (
                  <>
                    <Square className="h-3 w-3" /> Parar teste
                  </>
                ) : (
                  <>
                    <Play className="h-3 w-3" /> Testar voz
                  </>
                )}
              </button>
            </div>

            {/* Honest technical note about Antigravity native Voice Mode */}
            <div className="flex items-start gap-2.5 rounded-xl border border-tide-light/15 bg-abyss/70 px-3.5 py-2.5 text-[11.5px] text-slate-300 leading-relaxed">
              <Info className="mt-0.5 h-4 w-4 shrink-0 text-tide-light" />
              <div>
                <span className="font-medium text-tide-glacial">Sobre o Voice Mode nativo do Antigravity:</span>{" "}
                o modo <code className="text-tide-light">/voice live</code> (<code className="text-tide-light">F6</code>) roda exclusivamente dentro do app/TUI oficial do Antigravity e não expõe API pública no <code className="text-tide-light">agy.exe</code>. Para ter <strong>0% de CPU local</strong> aqui no Agent Tide, selecione <strong>Zero CPU (Navegador)</strong> e abra <code className="text-tide-light">{typeof window !== "undefined" ? window.location.origin : "http://127.0.0.1"}</code> no Chrome ou Edge.
              </div>
            </div>

            {/* 3 Voice Engine Modes */}
            <div className="space-y-2">
              <label className="text-xs font-medium text-slate-300">
                Motor de reconhecimento de voz (STT)
              </label>
              <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
                {voiceModes.map((m) => {
                  const selected = draft.voice_engine_mode === m.id;
                  return (
                    <button
                      key={m.id}
                      type="button"
                      onClick={() => setDraft({ ...draft, voice_engine_mode: m.id })}
                      className={`rounded-2xl border p-4 text-left transition-all ${
                        selected
                          ? "border-tide-action/60 bg-tide-action/12 shadow-[0_0_24px_-8px_rgba(56,189,248,0.45)]"
                          : "border-tide-light/12 bg-abyss/60 hover:border-tide-light/28 hover:bg-elevated/50"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="inline-flex items-center gap-2 text-xs font-semibold text-slate-100">
                          {m.icon}
                          {m.title}
                        </span>
                      </div>
                      <div className="mt-1 font-mono text-[10px] text-tide-light">
                        {m.badge}
                      </div>
                      <p className="mt-2 text-[11px] leading-relaxed text-slate-400">
                        {m.desc}
                      </p>
                    </button>
                  );
                })}
              </div>
            </div>

            {/* Voice Preset + Pronunciation */}
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-slate-300">
                  Voz neural padrão
                </label>
                <SelectMenu
                  ariaLabel="Voz neural padrão do J.A.R.V.I.S"
                  menuWidthClass="min-w-[280px]"
                  value={draft.voice_preset_id}
                  options={DEFAULT_VOICE_PRESETS.map((v) => ({
                    value: v.id,
                    label: v.label,
                  }))}
                  onChange={(v) => setDraft({ ...draft, voice_preset_id: v })}
                />
              </div>

              <div className="space-y-1.5">
                <label className="text-xs font-medium text-slate-300">
                  Pronúncia falada de “J.A.R.V.I.S”
                </label>
                <input
                  type="text"
                  value={draft.voice_pronunciation}
                  onChange={(e) =>
                    setDraft({ ...draft, voice_pronunciation: e.target.value })
                  }
                  placeholder="Javis"
                  className="w-full rounded-xl border border-tide-light/15 bg-abyss/80 px-3.5 py-2 text-sm text-slate-100 placeholder:text-slate-500 focus:border-tide-light/45 focus:outline-none"
                />
                <p className="text-[10.5px] text-slate-500">
                  Na tela aparece <strong>J.A.R.V.I.S</strong>; no áudio ele lê este texto (padrão <code className="text-tide-light">Javis</code>) para não soletrar os pontos.
                </p>
              </div>
            </div>

            {/* Custom Greeting + Cinematic DSP Toggle */}
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-slate-300">
                Saudação inicial do Modo Ligação (opcional)
              </label>
              <input
                type="text"
                value={draft.voice_custom_greeting}
                onChange={(e) =>
                  setDraft({ ...draft, voice_custom_greeting: e.target.value })
                }
                placeholder="Deixe vazio para padrão automático · aceita {nome} e {projeto}"
                className="w-full rounded-xl border border-tide-light/15 bg-abyss/80 px-3.5 py-2.5 text-sm text-slate-100 placeholder:text-slate-500 focus:border-tide-light/45 focus:outline-none"
              />
              <p className="text-[11px] text-slate-400">
                Prévia na tela: <span className="italic text-slate-200">“{greetingPreview}”</span>
              </p>
            </div>

            <div className="flex items-center justify-between rounded-xl border border-tide-light/10 bg-abyss/50 px-4 py-3">
              <div>
                <div className="text-xs font-medium text-slate-200">
                  Acústica cinematográfica J.A.R.V.I.S (WebAudio DSP)
                </div>
                <div className="text-[11px] text-slate-400">
                  Aplica equalização barítono, presença vocal e leve ressonância de estúdio/HUD.
                </div>
              </div>
              <ToggleSwitch
                checked={draft.voice_cinematic_dsp}
                onChange={(v) => setDraft({ ...draft, voice_cinematic_dsp: v })}
                ariaLabel="Ativar efeito acústico J.A.R.V.I.S"
              />
            </div>
          </motion.section>

          {/* 3. Layout do Chat & Editor de Prompts */}
          <motion.section
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ delay: 0.08 }}
            className="tide-panel rounded-2xl p-6 space-y-5"
          >
            <div className="flex items-center gap-2.5 border-b border-tide-light/10 pb-3.5">
              <Monitor className="h-4 w-4 text-tide-light" />
              <div>
                <h2 className="text-sm font-semibold text-slate-100">
                  Chat & Editor de Prompts Longos
                </h2>
                <p className="text-[11px] text-slate-400">
                  Escolha os modelos padrão e ajuste a largura da conversa e a altura do campo de escrita.
                </p>
              </div>
            </div>

            <div className="space-y-2">
              <h3 className="text-xs font-medium text-slate-300">Modelo padrão por assinatura</h3>
              <div className="grid gap-3 sm:grid-cols-3">
                {providers.map((provider) => {
                  const options = provider.available_models ?? [];
                  const savedId = draft.chat_default_models[provider.provider] ?? "";
                  const option = findModel(options, savedId);
                  const model = option?.id ?? savedId;
                  return (
                    <label key={provider.provider} className="min-w-0 space-y-1.5 text-xs text-slate-400">
                      <span className="block">{provider.display_name}</span>
                      <select
                        value={model}
                        onChange={(event) => {
                          const value = event.target.value;
                          setDraft((previous) => {
                            const defaults = { ...previous.chat_default_models };
                            if (value) defaults[provider.provider] = value;
                            else delete defaults[provider.provider];
                            return { ...previous, chat_default_models: defaults };
                          });
                        }}
                        className="w-full rounded-xl border border-tide-light/15 bg-abyss px-3 py-2 text-xs text-slate-100 hover:border-tide-light/30 focus:border-tide-light/45 focus:outline-none transition-colors"
                      >
                        <option value="">Automático</option>
                        {model && !option && (
                          <option value={model}>{model} (indisponível)</option>
                        )}
                        {options.map((option) => <option key={option.id} value={option.id}>{option.label}</option>)}
                      </select>
                    </label>
                  );
                })}
              </div>
            </div>

            <div className="space-y-2">
              <label className="text-xs font-medium text-slate-300">
                Largura da área de chat
              </label>
              <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
                {WIDTH_OPTIONS.map((opt) => {
                  const active = draft.chat_width === opt.id;
                  return (
                    <button
                      key={opt.id}
                      type="button"
                      onClick={() => setDraft({ ...draft, chat_width: opt.id })}
                      className={`rounded-xl border px-3.5 py-3 text-left transition-all ${
                        active
                          ? "border-tide-action/60 bg-tide-action/15 text-tide-glacial"
                          : "border-tide-light/12 bg-abyss/60 text-slate-300 hover:border-tide-light/28"
                      }`}
                    >
                      <div className="text-xs font-semibold">{opt.label}</div>
                      <div className="mt-0.5 text-[10.5px] text-slate-400">{opt.desc}</div>
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <label className="text-xs font-medium text-slate-300">
                  Altura padrão da caixa de prompt
                </label>
                <span className="font-mono text-[11px] text-tide-light">
                  {draft.composer_height}px
                </span>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {COMPOSER_PRESETS.map((p) => (
                  <button
                    key={p.label}
                    type="button"
                    onClick={() => setDraft({ ...draft, composer_height: p.height })}
                    className={`rounded-xl border px-3 py-1.5 text-xs transition-colors ${
                      Math.abs(draft.composer_height - p.height) <= 16
                        ? "border-tide-action/50 bg-tide-action/15 text-tide-glacial"
                        : "border-tide-light/12 bg-abyss/60 text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    {p.label} ({p.height}px)
                  </button>
                ))}
              </div>
            </div>

            <div className="flex items-center justify-between rounded-xl border border-tide-light/10 bg-abyss/50 px-4 py-3">
              <div>
                <div className="text-xs font-medium text-slate-200">
                  Iniciar novas conversas em Simulação (Dry-Run)
                </div>
                <div className="text-[11px] text-slate-400">
                  Desligado por padrão para usar sua assinatura OAuth real imediatamente (sem placeholder).
                </div>
              </div>
              <ToggleSwitch
                accent="amber"
                checked={draft.default_dry_run}
                onChange={(v) => setDraft({ ...draft, default_dry_run: v })}
                ariaLabel="Iniciar novas conversas em modo Simulação"
              />
            </div>
          </motion.section>
        </div>
      </div>
    </div>
  );
}
