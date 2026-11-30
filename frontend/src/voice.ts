export interface VoicePreset {
  id: string;
  label: string;
  voice: string;
  rate: string;
  pitch: string;
}

export const DEFAULT_VOICE_PRESETS: VoicePreset[] = [
  {
    id: "jarvis_pt",
    label: "Jarvis · Antonio Neural (PT-BR)",
    voice: "pt-BR-AntonioNeural",
    rate: "+4%",
    pitch: "-3Hz",
  },
  {
    id: "jarvis_pt_alt",
    label: "Jarvis Calmo · Fabio Neural (PT-BR)",
    voice: "pt-BR-FabioNeural",
    rate: "+2%",
    pitch: "-2Hz",
  },
  {
    id: "jarvis_en",
    label: "Jarvis Classic · Ryan Neural (EN-GB)",
    voice: "en-GB-RyanNeural",
    rate: "+2%",
    pitch: "-3Hz",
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

export interface SpeechPlaybackHandle {
  stop: () => void;
}

/**
 * Synthesize & play Jarvis's neural voice via `/api/voice/tts` (zero API key)
 * with real-time WebAudio amplitude analysis, falling back seamlessly to
 * browser `speechSynthesis` if offline.
 */
export async function playJarvisSpeech(
  text: string,
  options: {
    presetId?: string;
    onLevel?: (level: number) => void;
    onEnd?: () => void;
  } = {}
): Promise<SpeechPlaybackHandle> {
  const { presetId = "jarvis_pt", onLevel, onEnd } = options;
  let stopped = false;
  let rafId = 0;
  let audioEl: HTMLAudioElement | null = null;
  let objectUrl = "";
  let audioCtx: AudioContext | null = null;

  const cleanup = () => {
    if (stopped) return;
    stopped = true;
    if (rafId) cancelAnimationFrame(rafId);
    onLevel?.(0);
    if (audioEl) {
      audioEl.pause();
      audioEl.src = "";
      audioEl = null;
    }
    if (objectUrl) {
      URL.revokeObjectURL(objectUrl);
      objectUrl = "";
    }
    if (audioCtx) {
      audioCtx.close().catch(() => {});
      audioCtx = null;
    }
    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
  };

  try {
    const res = await fetch("/api/voice/tts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, preset_id: presetId }),
    });
    if (!res.ok) throw new Error(`TTS HTTP ${res.status}`);
    const blob = await res.blob();
    if (stopped) return { stop: cleanup };

    objectUrl = URL.createObjectURL(blob);
    audioEl = new Audio(objectUrl);
    audioEl.crossOrigin = "anonymous";

    try {
      const Ctx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
      audioCtx = new Ctx();
      const source = audioCtx.createMediaElementSource(audioEl);
      const analyser = audioCtx.createAnalyser();
      analyser.fftSize = 256;
      source.connect(analyser);
      analyser.connect(audioCtx.destination);
      const data = new Uint8Array(analyser.frequencyBinCount);

      const pump = () => {
        if (stopped) return;
        analyser.getByteFrequencyData(data);
        let sum = 0;
        for (let i = 0; i < data.length; i++) sum += data[i];
        const avg = sum / data.length / 255;
        onLevel?.(Math.min(1, avg * 2.6));
        rafId = requestAnimationFrame(pump);
      };
      rafId = requestAnimationFrame(pump);
    } catch {
      // Fallback visual pulse if AudioContext blocked
      let phase = 0;
      const pump = () => {
        if (stopped) return;
        phase += 0.12;
        onLevel?.(0.35 + Math.abs(Math.sin(phase)) * 0.45);
        rafId = requestAnimationFrame(pump);
      };
      rafId = requestAnimationFrame(pump);
    }

    audioEl.onended = () => {
      cleanup();
      onEnd?.();
    };
    audioEl.onerror = () => {
      cleanup();
      onEnd?.();
    };

    await audioEl.play();
    return { stop: cleanup };
  } catch {
    if (stopped) return { stop: cleanup };
    // Seamless browser SpeechSynthesis fallback (prefer calm male pt-BR voice)
    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      window.speechSynthesis.cancel();
      const utter = new SpeechSynthesisUtterance(
        text.replace(/```[\s\S]*?```/g, "").replace(/[*_`#]/g, "").slice(0, 900)
      );
      utter.lang = presetId === "jarvis_en" ? "en-GB" : "pt-BR";
      utter.pitch = 0.88;
      utter.rate = 1.03;

      const voices = window.speechSynthesis.getVoices();
      const preferred =
        voices.find((v) => /antonio|daniel|fabio|male/i.test(v.name) && v.lang.toLowerCase().startsWith("pt")) ||
        voices.find((v) => v.lang.toLowerCase().startsWith(utter.lang.slice(0, 2).toLowerCase()));
      if (preferred) utter.voice = preferred;

      let t = 0;
      const pump = () => {
        if (stopped) return;
        t += 0.14;
        onLevel?.(0.3 + Math.abs(Math.sin(t) * Math.cos(t * 0.6)) * 0.55);
        rafId = requestAnimationFrame(pump);
      };
      rafId = requestAnimationFrame(pump);

      utter.onend = () => {
        cleanup();
        onEnd?.();
      };
      utter.onerror = () => {
        cleanup();
        onEnd?.();
      };
      window.speechSynthesis.speak(utter);
      return { stop: cleanup };
    }
    cleanup();
    onEnd?.();
    return { stop: cleanup };
  }
}
