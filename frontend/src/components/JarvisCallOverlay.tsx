import { useCallback, useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  Captions,
  Mic,
  MicOff,
  PhoneOff,
  Send,
  Volume2,
  X,
} from "lucide-react";
import {
  DEFAULT_VOICE_PRESETS,
  getSpeechRecognitionCtor,
  playJarvisSpeech,
  type SpeechPlaybackHandle,
  type SpeechRecognitionLike,
} from "../voice";
import { JarvisOrbCanvas, type JarvisOrbState } from "./JarvisOrbCanvas";
import { SelectMenu } from "./ui/SelectMenu";

interface JarvisCallOverlayProps {
  open: boolean;
  providerLabel: string;
  modelLabel: string;
  voicePresetId: string;
  onVoicePresetChange: (presetId: string) => void;
  onSendVoiceMessage: (spokenText: string) => Promise<string | null>;
  onClose: () => void;
}

export function JarvisCallOverlay({
  open,
  providerLabel,
  modelLabel,
  voicePresetId,
  onVoicePresetChange,
  onSendVoiceMessage,
  onClose,
}: JarvisCallOverlayProps) {
  const [orbState, setOrbState] = useState<JarvisOrbState>("idle");
  const [audioLevel, setAudioLevel] = useState(0);
  const [muted, setMuted] = useState(false);
  const [showCaptions, setShowCaptions] = useState(true);
  const [liveTranscript, setLiveTranscript] = useState("");
  const [jarvisCaption, setJarvisCaption] = useState(
    "Jarvis online. Pode falar comigo quando quiser."
  );
  const [micWarning, setMicWarning] = useState<string | null>(null);
  const [fallbackInput, setFallbackInput] = useState("");
  const [elapsedSec, setElapsedSec] = useState(0);

  const openRef = useRef(open);
  const mutedRef = useRef(muted);
  const voicePresetRef = useRef(voicePresetId);
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);
  const playbackRef = useRef<SpeechPlaybackHandle | null>(null);
  const micStreamRef = useRef<MediaStream | null>(null);
  const micAudioCtxRef = useRef<AudioContext | null>(null);
  const micRafRef = useRef<number>(0);
  const processingRef = useRef(false);

  openRef.current = open;
  mutedRef.current = muted;
  voicePresetRef.current = voicePresetId;

  // Elapsed timer while Jarvis is thinking
  useEffect(() => {
    if (orbState !== "thinking") {
      setElapsedSec(0);
      return;
    }
    const started = Date.now();
    const id = setInterval(() => {
      setElapsedSec((Date.now() - started) / 1000);
    }, 100);
    return () => clearInterval(id);
  }, [orbState]);

  const stopMicAnalyser = useCallback(() => {
    if (micRafRef.current) {
      cancelAnimationFrame(micRafRef.current);
      micRafRef.current = 0;
    }
    if (micStreamRef.current) {
      micStreamRef.current.getTracks().forEach((t) => t.stop());
      micStreamRef.current = null;
    }
    if (micAudioCtxRef.current) {
      micAudioCtxRef.current.close().catch(() => {});
      micAudioCtxRef.current = null;
    }
  }, []);

  const stopRecognition = useCallback(() => {
    if (recognitionRef.current) {
      try {
        recognitionRef.current.onend = null;
        recognitionRef.current.stop();
      } catch {
        // ignore
      }
      recognitionRef.current = null;
    }
  }, []);

  const stopPlayback = useCallback(() => {
    if (playbackRef.current) {
      playbackRef.current.stop();
      playbackRef.current = null;
    }
  }, []);

  const startMicAnalyser = useCallback(async () => {
    if (!navigator.mediaDevices?.getUserMedia) return;
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (!openRef.current) {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }
      micStreamRef.current = stream;
      const Ctx =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
      const ctx = new Ctx();
      micAudioCtxRef.current = ctx;
      const src = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 256;
      src.connect(analyser);
      const buf = new Uint8Array(analyser.frequencyBinCount);

      const tick = () => {
        if (!openRef.current) return;
        if (!mutedRef.current && !processingRef.current) {
          analyser.getByteFrequencyData(buf);
          let sum = 0;
          for (let i = 0; i < buf.length; i++) sum += buf[i];
          const norm = Math.min(1, (sum / buf.length / 255) * 3.0);
          setAudioLevel(norm);
        }
        micRafRef.current = requestAnimationFrame(tick);
      };
      micRafRef.current = requestAnimationFrame(tick);
    } catch {
      setMicWarning(
        "Microfone indisponível ou sem permissão — você pode digitar abaixo para ouvir a resposta do Jarvis."
      );
    }
  }, []);

  const startListening = useCallback(() => {
    if (!openRef.current || mutedRef.current || processingRef.current) return;
    const Ctor = getSpeechRecognitionCtor();
    if (!Ctor) {
      setMicWarning(
        "Reconhecimento de voz não suportado neste navegador — digite abaixo para conversar com áudio."
      );
      setOrbState("idle");
      return;
    }

    stopRecognition();
    const rec = new Ctor();
    rec.lang = voicePresetRef.current === "jarvis_en" ? "en-GB" : "pt-BR";
    rec.continuous = false;
    rec.interimResults = true;
    recognitionRef.current = rec;
    setOrbState("listening");
    setLiveTranscript("");

    let finalSpoken = "";
    rec.onresult = (ev) => {
      let interim = "";
      for (let i = 0; i < ev.results.length; i++) {
        const res = ev.results[i];
        const piece = res[0]?.transcript ?? "";
        if (res.isFinal) finalSpoken += piece + " ";
        else interim += piece;
      }
      setLiveTranscript((finalSpoken + interim).trim());
    };

    rec.onerror = (ev) => {
      if (ev.error === "not-allowed" || ev.error === "service-not-allowed") {
        setMicWarning("Permissão de microfone negada. Libere o microfone ou digite abaixo.");
        setOrbState("idle");
      }
    };

    rec.onend = () => {
      recognitionRef.current = null;
      const text = finalSpoken.trim();
      if (text && openRef.current) {
        void handleUserTurn(text);
      } else if (openRef.current && !mutedRef.current && !processingRef.current) {
        setTimeout(() => {
          if (openRef.current && !mutedRef.current && !processingRef.current) {
            startListening();
          }
        }, 300);
      }
    };

    try {
      rec.start();
    } catch {
      // already started
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stopRecognition]);

  const handleUserTurn = useCallback(
    async (spokenText: string) => {
      if (!spokenText.trim() || processingRef.current) return;
      processingRef.current = true;
      stopRecognition();
      stopPlayback();
      setLiveTranscript(spokenText);
      setOrbState("thinking");

      try {
        const reply = await onSendVoiceMessage(spokenText);
        if (!openRef.current) return;

        const cleanReply = reply?.trim() || "Pronto, senhor.";
        setJarvisCaption(cleanReply);
        setOrbState("speaking");

        playbackRef.current = await playJarvisSpeech(cleanReply, {
          presetId: voicePresetRef.current,
          onLevel: (lvl) => setAudioLevel(lvl),
          onEnd: () => {
            playbackRef.current = null;
            processingRef.current = false;
            setAudioLevel(0);
            if (openRef.current && !mutedRef.current) {
              startListening();
            } else {
              setOrbState("idle");
            }
          },
        });
      } catch {
        processingRef.current = false;
        setJarvisCaption("Desculpe, houve uma falha momentânea ao processar.");
        setOrbState("idle");
      }
    },
    [onSendVoiceMessage, startListening, stopPlayback, stopRecognition]
  );

  // Lifecycle when call opens/closes
  useEffect(() => {
    if (!open) {
      processingRef.current = false;
      stopRecognition();
      stopPlayback();
      stopMicAnalyser();
      setOrbState("idle");
      setAudioLevel(0);
      setLiveTranscript("");
      return;
    }

    setMicWarning(null);
    setMuted(false);
    void startMicAnalyser();
    startListening();

    return () => {
      processingRef.current = false;
      stopRecognition();
      stopPlayback();
      stopMicAnalyser();
    };
  }, [open, startListening, startMicAnalyser, stopMicAnalyser, stopPlayback, stopRecognition]);

  const handleToggleMute = () => {
    const next = !muted;
    setMuted(next);
    mutedRef.current = next;
    if (next) {
      stopRecognition();
      setAudioLevel(0);
      if (!processingRef.current) setOrbState("idle");
    } else if (!processingRef.current) {
      startListening();
    }
  };

  const handleOrbTap = () => {
    if (orbState === "speaking") {
      // Barge-in interrupt!
      stopPlayback();
      processingRef.current = false;
      setAudioLevel(0);
      if (!muted) startListening();
      else setOrbState("idle");
    } else if (orbState === "idle" && !muted) {
      startListening();
    }
  };

  const statusText =
    orbState === "listening"
      ? "Ouvindo você..."
      : orbState === "thinking"
      ? `Jarvis está pensando · ${elapsedSec.toFixed(1)}s`
      : orbState === "speaking"
      ? "Jarvis está falando · toque na esfera para interromper"
      : muted
      ? "Microfone silenciado"
      : "Jarvis pronto";

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.22 }}
          className="fixed inset-0 z-50 flex flex-col justify-between bg-[#03070E]/95 backdrop-blur-2xl"
        >
          {/* Subtle top header */}
          <header className="flex flex-wrap items-center justify-between gap-3 px-6 py-5">
            <div className="flex items-center gap-3">
              <span className="h-2.5 w-2.5 rounded-full bg-tide-ready shadow-[0_0_12px_#5EEAD4]" />
              <div>
                <div className="text-sm font-semibold tracking-tight text-slate-100">
                  Jarvis · Modo Ligação
                </div>
                <div className="font-mono text-[10px] text-slate-400">
                  {providerLabel} · {modelLabel}
                </div>
              </div>
            </div>

            <div className="flex items-center gap-2.5">
              <SelectMenu
                ariaLabel="Selecionar voz do Jarvis"
                compact
                align="right"
                menuWidthClass="min-w-[240px]"
                value={voicePresetId}
                prefixIcon={<Volume2 className="h-3.5 w-3.5 text-tide-light" />}
                options={DEFAULT_VOICE_PRESETS.map((v) => ({
                  value: v.id,
                  label: v.label,
                }))}
                onChange={onVoicePresetChange}
              />

              <button
                type="button"
                onClick={onClose}
                aria-label="Fechar modo ligação"
                className="rounded-xl border border-tide-light/15 bg-elevated/70 p-2 text-slate-300 hover:bg-elevated hover:text-slate-50 transition-colors"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
          </header>

          {/* Center Holographic Jarvis Fluid Orb */}
          <main className="flex flex-1 flex-col items-center justify-center px-6 text-center">
            <motion.div
              initial={{ scale: 0.88, opacity: 0 }}
              animate={{ scale: 1, opacity: 1 }}
              transition={{ type: "spring", stiffness: 120, damping: 22 }}
            >
              <JarvisOrbCanvas
                state={orbState}
                audioLevel={audioLevel}
                size={340}
                onClick={handleOrbTap}
              />
            </motion.div>

            <div className="mt-4 inline-flex items-center gap-2 rounded-full border border-tide-light/18 bg-surface/80 px-4 py-1.5 text-xs font-medium text-tide-glacial">
              <span
                className={`h-2 w-2 rounded-full ${
                  orbState === "speaking"
                    ? "bg-tide-ready animate-pulse"
                    : orbState === "thinking"
                    ? "bg-tide-action animate-ping"
                    : orbState === "listening"
                    ? "bg-tide-light animate-pulse"
                    : "bg-slate-500"
                }`}
              />
              {statusText}
            </div>

            {showCaptions && (
              <div className="mt-5 max-w-xl min-h-[68px] space-y-2 px-4">
                {liveTranscript && (
                  <p className="text-xs text-slate-400 italic">“{liveTranscript}”</p>
                )}
                <p className="text-sm text-slate-200 leading-relaxed line-clamp-3">
                  {jarvisCaption}
                </p>
              </div>
            )}

            {micWarning && (
              <p className="mt-2 max-w-md text-[11px] text-tide-amber">{micWarning}</p>
            )}

            {/* Quick spoken-turn text fallback inside call */}
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const txt = fallbackInput.trim();
                if (!txt) return;
                setFallbackInput("");
                void handleUserTurn(txt);
              }}
              className="mt-4 flex w-full max-w-md items-center gap-2 rounded-2xl border border-tide-light/12 bg-surface/70 px-3 py-1.5"
            >
              <input
                type="text"
                value={fallbackInput}
                onChange={(e) => setFallbackInput(e.target.value)}
                placeholder="Ou digite aqui para o Jarvis responder por voz..."
                className="flex-1 bg-transparent text-xs text-slate-200 placeholder:text-slate-500 focus:outline-none"
              />
              <button
                type="submit"
                disabled={!fallbackInput.trim() || orbState === "thinking"}
                className="rounded-xl bg-tide-action/20 border border-tide-action/40 p-1.5 text-tide-glacial hover:bg-tide-action/30 disabled:opacity-40"
                title="Enviar por voz"
              >
                <Send className="h-3.5 w-3.5" />
              </button>
            </form>
          </main>

          {/* Floating Call Controls */}
          <footer className="flex items-center justify-center gap-4 pb-8 pt-4">
            <button
              type="button"
              onClick={handleToggleMute}
              aria-label={muted ? "Ativar microfone" : "Silenciar microfone"}
              className={`flex h-13 w-13 items-center justify-center rounded-full border p-3.5 transition-all ${
                muted
                  ? "border-tide-amber/40 bg-tide-amber/15 text-tide-amber"
                  : "border-tide-light/20 bg-elevated/80 text-slate-100 hover:border-tide-light/40"
              }`}
              title={muted ? "Ativar microfone" : "Silenciar microfone"}
            >
              {muted ? <MicOff className="h-5 w-5" /> : <Mic className="h-5 w-5" />}
            </button>

            <button
              type="button"
              onClick={() => setShowCaptions((v) => !v)}
              aria-label="Alternar legendas"
              className={`flex h-13 w-13 items-center justify-center rounded-full border p-3.5 transition-all ${
                showCaptions
                  ? "border-tide-light/30 bg-tide-light/15 text-tide-glacial"
                  : "border-tide-light/15 bg-elevated/70 text-slate-400 hover:text-slate-200"
              }`}
              title={showCaptions ? "Ocultar legendas" : "Mostrar legendas"}
            >
              <Captions className="h-5 w-5" />
            </button>

            <button
              type="button"
              onClick={onClose}
              aria-label="Encerrar ligação"
              className="flex h-14 w-14 items-center justify-center rounded-full bg-rose-500/85 text-white shadow-[0_0_24px_rgba(244,63,94,0.45)] hover:bg-rose-500 transition-all"
              title="Encerrar ligação"
            >
              <PhoneOff className="h-5 w-5" />
            </button>
          </footer>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
