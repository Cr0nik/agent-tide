export interface VoicePreset {
  id: string;
  label: string;
  voice: string;
  rate: string;
  pitch: string;
}

export type VoiceComputeMode = "cpu" | "gpu";
export type VoiceEngineMode = "browser" | "cpu" | "gpu";

export function buildGreetingPreview(options: {
  projectName?: string;
  userName?: string;
  customGreeting?: string;
}): string {
  const cleanUser = (options.userName ?? "").trim();
  const cleanProj = (options.projectName ?? "").trim();
  const cleanCustom = (options.customGreeting ?? "").trim();
  if (cleanCustom) {
    return cleanCustom
      .replace(/\{nome\}/g, cleanUser || "senhor")
      .replace(/\{projeto\}/g, cleanProj)
      .replace(/\s+/g, " ")
      .trim();
  }
  const salutation = cleanUser ? `Olá, ${cleanUser}` : "Olá, senhor";
  if (cleanProj) {
    return `${salutation}. J.A.R.V.I.S online no projeto ${cleanProj}. O que gostaria de fazer agora?`;
  }
  return `${salutation}. J.A.R.V.I.S online. O que gostaria de fazer agora?`;
}

export interface VoiceModeSpec {
  id: VoiceComputeMode;
  label: string;
  model: string;
  compute_type: string;
  threads?: number;
  available: boolean;
  gpu_name?: string | null;
}

export interface VoiceCapabilities {
  cuda_available: boolean;
  cuda_device_count: number;
  cuda_compute_types: string[];
  gpu_name: string | null;
  cpu_threads: number;
  recommended_mode: VoiceComputeMode;
  loaded_modes: string[];
  modes: {
    cpu: VoiceModeSpec;
    gpu: VoiceModeSpec;
  };
  presets: VoicePreset[];
}

export interface TranscribeResult {
  text: string;
  elapsed_ms: number;
  actual_device: string;
  model_name: string;
  fallback_reason: string | null;
}

export interface WarmupResult {
  ok: boolean;
  requested_mode: string;
  actual_device: string;
  model_name: string;
  elapsed_ms: number;
  fallback_reason: string | null;
  greeting: string;
}

export const DEFAULT_VOICE_PRESETS: VoicePreset[] = [
  {
    id: "jarvis_pt",
    label: "J.A.R.V.I.S · PT-BR (Antonio Barítono)",
    voice: "pt-BR-AntonioNeural",
    rate: "+8%",
    pitch: "-8Hz",
  },
  {
    id: "jarvis_pt_eu",
    label: "J.A.R.V.I.S · PT-PT (Duarte Clássico)",
    voice: "pt-PT-DuarteNeural",
    rate: "+5%",
    pitch: "-6Hz",
  },
  {
    id: "jarvis_en",
    label: "J.A.R.V.I.S · EN-GB (Ryan Britânico)",
    voice: "en-GB-RyanNeural",
    rate: "+4%",
    pitch: "-6Hz",
  },
  {
    id: "jarvis_en_alt",
    label: "J.A.R.V.I.S · EN-GB (Thomas Sereno)",
    voice: "en-GB-ThomasNeural",
    rate: "+3%",
    pitch: "-5Hz",
  },
];

export interface SpeechRecognitionLike {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  onresult: ((ev: { results: ArrayLike<ArrayLike<{ transcript: string }> & { isFinal?: boolean }> }) => void) | null;
  onerror: ((ev: { error?: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
  abort: () => void;
}

export function getSpeechRecognitionCtor(): (new () => SpeechRecognitionLike) | null {
  const w = window as unknown as {
    SpeechRecognition?: new () => SpeechRecognitionLike;
    webkitSpeechRecognition?: new () => SpeechRecognitionLike;
  };
  return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null;
}

export function getPreferredAudioMimeType(): string {
  if (typeof MediaRecorder === "undefined") return "";
  const candidates = [
    "audio/webm;codecs=opus",
    "audio/webm",
    "audio/ogg;codecs=opus",
    "audio/mp4",
  ];
  for (const mime of candidates) {
    if (MediaRecorder.isTypeSupported(mime)) return mime;
  }
  return "";
}

export async function fetchVoiceCapabilities(): Promise<VoiceCapabilities> {
  const res = await fetch("/api/voice/capabilities");
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return (await res.json()) as VoiceCapabilities;
}

export async function warmupVoice(
  computeMode: "auto" | VoiceEngineMode = "auto",
  presetId = "jarvis_pt",
  projectName = ""
): Promise<WarmupResult> {
  const res = await fetch("/api/voice/warmup", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      compute_mode: computeMode,
      preset_id: presetId,
      project_name: projectName,
    }),
  });
  if (!res.ok) throw new Error(`Warmup HTTP ${res.status}`);
  return (await res.json()) as WarmupResult;
}

export async function transcribeAudioBlob(
  blob: Blob,
  options: {
    computeMode?: VoiceComputeMode;
    language?: string;
    signal?: AbortSignal;
  } = {}
): Promise<TranscribeResult> {
  const { computeMode = "cpu", language = "pt", signal } = options;
  const ext = blob.type.includes("ogg")
    ? "ogg"
    : blob.type.includes("mp4")
    ? "mp4"
    : blob.type.includes("wav")
    ? "wav"
    : "webm";
  const form = new FormData();
  form.append("audio", blob, `utterance.${ext}`);
  form.append("language", language);
  form.append("compute_mode", computeMode);

  const res = await fetch("/api/voice/transcribe", {
    method: "POST",
    body: form,
    signal,
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Erro na transcrição (HTTP ${res.status})`);
  }
  return (await res.json()) as TranscribeResult;
}

export interface VoiceCallStreamCallbacks {
  onDelta?: (delta: string, fullText: string) => void;
  onDone?: (payload: {
    text: string;
    session_id?: string;
    usage?: Record<string, number>;
  }) => void;
  onError?: (message: string) => void;
}

export async function streamVoiceCallTurn(
  threadId: string,
  content: string,
  callbacks: VoiceCallStreamCallbacks,
  signal?: AbortSignal
): Promise<void> {
  const res = await fetch("/api/voice/call/turn", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ thread_id: threadId, content }),
    signal,
  });

  if (!res.ok || !res.body) {
    const body = await res.json().catch(() => ({}));
    const msg = body.detail || `Erro no Modo Ligação (HTTP ${res.status})`;
    callbacks.onError?.(msg);
    return;
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  let fullText = "";
  let gotDone = false;

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      const parts = buffer.split("\n\n");
      buffer = parts.pop() ?? "";

      for (const rawBlock of parts) {
        const lines = rawBlock.split("\n");
        for (const line of lines) {
          if (!line.startsWith("data:")) continue;
          const jsonStr = line.slice(5).trim();
          if (!jsonStr) continue;
          try {
            const evt = JSON.parse(jsonStr) as {
              type: "delta" | "done" | "error";
              text?: string;
              error?: string;
              session_id?: string;
              usage?: Record<string, number>;
            };
            if (evt.type === "delta" && evt.text) {
              fullText += evt.text;
              callbacks.onDelta?.(evt.text, fullText);
            } else if (evt.type === "done") {
              gotDone = true;
              callbacks.onDone?.({
                text: evt.text || fullText || "Compreendido, senhor.",
                session_id: evt.session_id,
                usage: evt.usage,
              });
            } else if (evt.type === "error") {
              gotDone = true;
              callbacks.onError?.(evt.error || "Falha ao processar resposta do J.A.R.V.I.S.");
            }
          } catch {
            // ignore partial JSON
          }
        }
      }
    }
    if (!gotDone && fullText.trim()) {
      callbacks.onDone?.({ text: fullText.trim() });
    }
  } finally {
    reader.releaseLock();
  }
}

/**
 * Build the signature J.A.R.V.I.S cinematic holographic vocal filter graph:
 * crisp baritone warmth + studio air + subtle 22ms HUD chamber resonance.
 */
function buildJarvisAudioGraph(ctx: AudioContext): {
  input: AudioNode;
  analyser: AnalyserNode;
} {
  const highpass = ctx.createBiquadFilter();
  highpass.type = "highpass";
  highpass.frequency.value = 80;
  highpass.Q.value = 0.7;

  const lowshelf = ctx.createBiquadFilter();
  lowshelf.type = "lowshelf";
  lowshelf.frequency.value = 165;
  lowshelf.gain.value = 3.2;

  const midScoop = ctx.createBiquadFilter();
  midScoop.type = "peaking";
  midScoop.frequency.value = 1150;
  midScoop.Q.value = 1.1;
  midScoop.gain.value = -1.6;

  const presence = ctx.createBiquadFilter();
  presence.type = "highshelf";
  presence.frequency.value = 3700;
  presence.gain.value = 3.8;

  const compressor = ctx.createDynamicsCompressor();
  compressor.threshold.value = -18;
  compressor.knee.value = 12;
  compressor.ratio.value = 3.4;
  compressor.attack.value = 0.005;
  compressor.release.value = 0.14;

  // Dry path + subtle 22ms HUD metallic chamber reflection
  const dryGain = ctx.createGain();
  dryGain.gain.value = 0.94;

  const delay = ctx.createDelay(0.1);
  delay.delayTime.value = 0.022;

  const chamberFilter = ctx.createBiquadFilter();
  chamberFilter.type = "bandpass";
  chamberFilter.frequency.value = 2350;
  chamberFilter.Q.value = 1.1;

  const wetGain = ctx.createGain();
  wetGain.gain.value = 0.14;

  const analyser = ctx.createAnalyser();
  analyser.fftSize = 256;
  analyser.smoothingTimeConstant = 0.75;

  highpass.connect(lowshelf);
  lowshelf.connect(midScoop);
  midScoop.connect(presence);
  presence.connect(compressor);

  compressor.connect(dryGain);
  dryGain.connect(analyser);

  compressor.connect(delay);
  delay.connect(chamberFilter);
  chamberFilter.connect(wetGain);
  wetGain.connect(analyser);

  analyser.connect(ctx.destination);

  return { input: highpass, analyser };
}

function getAudioContextCtor(): typeof AudioContext {
  return (
    window.AudioContext ||
    (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext
  );
}

export interface SpeechPlaybackHandle {
  stop: () => void;
}

/**
 * Play a single J.A.R.V.I.S utterance with cinematic vocal DSP + live level callback.
 */
export async function playJarvisSpeech(
  text: string,
  options: {
    presetId?: string;
    pronunciation?: string;
    cinematicDsp?: boolean;
    onLevel?: (level: number) => void;
    onEnd?: () => void;
  } = {}
): Promise<SpeechPlaybackHandle> {
  const {
    presetId = "jarvis_pt",
    pronunciation,
    cinematicDsp = true,
    onLevel,
    onEnd,
  } = options;
  const queue = new JarvisSpeechQueue({
    presetId,
    pronunciation,
    cinematicDsp,
    onLevel,
    onIdle: onEnd,
  });
  queue.enqueue(text);
  queue.finish();
  return {
    stop: () => queue.stop(),
  };
}

interface QueuedSentence {
  text: string;
  fetchPromise: Promise<ArrayBuffer | null>;
}

/**
 * Zero-gap parallel-prefetching TTS queue for real-time J.A.R.V.I.S conversation.
 * Fetches sentence #2 while sentence #1 is speaking through the WebAudio DSP chain.
 */
export class JarvisSpeechQueue {
  private presetId: string;
  private pronunciation?: string;
  private cinematicDsp: boolean;
  private onLevel?: (level: number) => void;
  private onStart?: () => void;
  private onIdle?: () => void;

  private items: QueuedSentence[] = [];
  private finished = false;
  private stopped = false;
  private running = false;
  private hasStartedSpeaking = false;

  private audioCtx: AudioContext | null = null;
  private graph: { input: AudioNode; analyser: AnalyserNode } | null = null;
  private activeSource: AudioBufferSourceNode | null = null;
  private rafId = 0;
  private abortCtrl = new AbortController();

  constructor(options: {
    presetId?: string;
    pronunciation?: string;
    cinematicDsp?: boolean;
    onLevel?: (level: number) => void;
    onStart?: () => void;
    onIdle?: () => void;
  }) {
    this.presetId = options.presetId ?? "jarvis_pt";
    this.pronunciation = options.pronunciation;
    this.cinematicDsp = options.cinematicDsp ?? true;
    this.onLevel = options.onLevel;
    this.onStart = options.onStart;
    this.onIdle = options.onIdle;
  }

  private ensureAudioContext(): {
    ctx: AudioContext;
    graph: { input: AudioNode; analyser: AnalyserNode };
  } {
    if (!this.audioCtx || this.audioCtx.state === "closed") {
      const Ctx = getAudioContextCtor();
      this.audioCtx = new Ctx();
      if (this.cinematicDsp) {
        this.graph = buildJarvisAudioGraph(this.audioCtx);
      } else {
        const analyser = this.audioCtx.createAnalyser();
        analyser.fftSize = 256;
        analyser.smoothingTimeConstant = 0.75;
        analyser.connect(this.audioCtx.destination);
        this.graph = { input: analyser, analyser };
      }
    }
    if (this.audioCtx.state === "suspended") {
      this.audioCtx.resume().catch(() => {});
    }
    return { ctx: this.audioCtx, graph: this.graph! };
  }

  enqueue(sentence: string): void {
    const trimmed = sentence.trim();
    if (!trimmed || this.stopped) return;

    const signal = this.abortCtrl.signal;
    const presetId = this.presetId;
    const pronunciation = this.pronunciation;

    // Immediately kick off TTS synthesis in parallel so audio is ready before previous sentence ends
    const fetchPromise = fetch("/api/voice/tts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        text: trimmed,
        preset_id: presetId,
        ...(pronunciation ? { pronunciation } : {}),
      }),
      signal,
    })
      .then((res) => (res.ok ? res.arrayBuffer() : null))
      .catch(() => null);

    this.items.push({ text: trimmed, fetchPromise });
    if (!this.running) {
      void this.drain();
    }
  }

  finish(): void {
    this.finished = true;
    if (!this.running && this.items.length === 0 && !this.stopped) {
      this.cleanupContext();
      this.onIdle?.();
    }
  }

  stop(): void {
    if (this.stopped) return;
    this.stopped = true;
    this.abortCtrl.abort();
    this.items = [];
    if (this.rafId) {
      cancelAnimationFrame(this.rafId);
      this.rafId = 0;
    }
    if (this.activeSource) {
      try {
        this.activeSource.onended = null;
        this.activeSource.stop();
        this.activeSource.disconnect();
      } catch {
        // ignore
      }
      this.activeSource = null;
    }
    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    this.onLevel?.(0);
    this.cleanupContext();
  }

  private cleanupContext(): void {
    if (this.audioCtx && this.audioCtx.state !== "closed") {
      this.audioCtx.close().catch(() => {});
    }
    this.audioCtx = null;
    this.graph = null;
  }

  private startLevelPump(analyser: AnalyserNode): void {
    if (this.rafId) cancelAnimationFrame(this.rafId);
    const data = new Uint8Array(analyser.frequencyBinCount);
    const pump = () => {
      if (this.stopped || !this.activeSource) return;
      analyser.getByteFrequencyData(data);
      let sum = 0;
      for (let i = 0; i < data.length; i++) sum += data[i];
      const avg = sum / data.length / 255;
      this.onLevel?.(Math.min(1, avg * 2.9));
      this.rafId = requestAnimationFrame(pump);
    };
    this.rafId = requestAnimationFrame(pump);
  }

  private async playBrowserFallback(text: string): Promise<void> {
    if (this.stopped || typeof window === "undefined" || !("speechSynthesis" in window)) {
      return;
    }
    await new Promise<void>((resolve) => {
      window.speechSynthesis.cancel();
      const clean = text.replace(/```[\s\S]*?```/g, "").replace(/[*_`#]/g, "").slice(0, 900);
      const utter = new SpeechSynthesisUtterance(clean);
      utter.lang = this.presetId.startsWith("jarvis_en") ? "en-GB" : "pt-BR";
      utter.pitch = 0.86;
      utter.rate = 1.06;
      const voices = window.speechSynthesis.getVoices();
      const pref =
        voices.find(
          (v) =>
            /antonio|daniel|duarte|ryan|male/i.test(v.name) &&
            v.lang.toLowerCase().startsWith(utter.lang.slice(0, 2).toLowerCase())
        ) || voices.find((v) => v.lang.toLowerCase().startsWith(utter.lang.slice(0, 2).toLowerCase()));
      if (pref) utter.voice = pref;

      let phase = 0;
      const pulse = () => {
        if (this.stopped) return;
        phase += 0.14;
        this.onLevel?.(0.28 + Math.abs(Math.sin(phase)) * 0.48);
        this.rafId = requestAnimationFrame(pulse);
      };
      this.rafId = requestAnimationFrame(pulse);

      utter.onend = () => {
        if (this.rafId) cancelAnimationFrame(this.rafId);
        this.onLevel?.(0);
        resolve();
      };
      utter.onerror = () => {
        if (this.rafId) cancelAnimationFrame(this.rafId);
        this.onLevel?.(0);
        resolve();
      };
      window.speechSynthesis.speak(utter);
    });
  }

  private async drain(): Promise<void> {
    this.running = true;
    try {
      while (!this.stopped) {
        const next = this.items.shift();
        if (!next) {
          if (this.finished) break;
          await new Promise((r) => setTimeout(r, 35));
          continue;
        }

        const buf = await next.fetchPromise;
        if (this.stopped) break;

        if (!this.hasStartedSpeaking) {
          this.hasStartedSpeaking = true;
          this.onStart?.();
        }

        if (buf && buf.byteLength > 200) {
          try {
            const { ctx, graph } = this.ensureAudioContext();
            const audioBuffer = await ctx.decodeAudioData(buf.slice(0));
            if (this.stopped) break;

            await new Promise<void>((resolve) => {
              const src = ctx.createBufferSource();
              src.buffer = audioBuffer;
              src.connect(graph.input);
              this.activeSource = src;
              this.startLevelPump(graph.analyser);
              src.onended = () => {
                if (this.rafId) {
                  cancelAnimationFrame(this.rafId);
                  this.rafId = 0;
                }
                this.activeSource = null;
                this.onLevel?.(0);
                resolve();
              };
              src.start(0);
            });
            continue;
          } catch {
            // Fall through to browser speechSynthesis
          }
        }

        await this.playBrowserFallback(next.text);
      }
    } finally {
      this.running = false;
      this.onLevel?.(0);
      if (!this.stopped && this.finished) {
        this.cleanupContext();
        this.onIdle?.();
      }
    }
  }
}

/**
 * Split streaming LLM text into natural spoken sentences so J.A.R.V.I.S starts
 * speaking immediately on sentence #1 while the rest continues streaming.
 */
export function extractReadySentences(
  pending: string,
  hasEmittedAny: boolean
): { ready: string[]; rest: string } {
  const ready: string[] = [];
  let buf = pending;

  // Match sentence boundary (. ? ! \n) followed by whitespace or end
  const sentenceRe = /^([\s\S]*?[.!?\n])(?:\s+|$)/;
  while (true) {
    const m = buf.match(sentenceRe);
    if (!m) break;
    const candidate = m[1].trim();
    if (candidate.length >= 8) {
      ready.push(candidate);
      buf = buf.slice(m[0].length);
    } else {
      break;
    }
  }

  // Ultra-low latency first-audio boost: if nothing spoken yet and we have a long clause with comma/colon/dash
  if (!hasEmittedAny && ready.length === 0 && buf.length >= 75) {
    const clauseMatch = buf.match(/^([\s\S]{45,}?[,:;—])\s+/);
    if (clauseMatch) {
      ready.push(clauseMatch[1].trim());
      buf = buf.slice(clauseMatch[0].length);
    }
  }

  return { ready, rest: buf };
}
