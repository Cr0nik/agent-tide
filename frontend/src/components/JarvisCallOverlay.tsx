import { memo, useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { AnimatePresence, motion } from "framer-motion";
import {
  Captions,
  Cloud,
  Cpu,
  Mic,
  MicOff,
  PhoneOff,
  Send,
  Volume2,
  X,
  Zap,
} from "lucide-react";
import {
  DEFAULT_VOICE_PRESETS,
  JarvisSpeechQueue,
  buildGreetingPreview,
  extractReadySentences,
  fetchVoiceCapabilities,
  getPreferredAudioMimeType,
  getSpeechRecognitionCtor,
  streamVoiceCallTurn,
  transcribeAudioBlob,
  warmupVoice,
  type SpeechRecognitionLike,
  type VoiceCapabilities,
  type VoiceEngineMode,
} from "../voice";
import { JarvisOrbCanvas, type JarvisOrbState } from "./JarvisOrbCanvas";
import { SelectMenu } from "./ui/SelectMenu";
import { Tooltip } from "./ui/Tooltip";

interface JarvisCallOverlayProps {
  open: boolean;
  threadId: string;
  onEnsureThread?: () => Promise<string | null>;
  projectName?: string;
  userName?: string;
  customGreeting?: string;
  pronunciation?: string;
  cinematicDsp?: boolean;
  voicePresetId: string;
  engineMode: VoiceEngineMode;
  onVoicePresetChange: (presetId: string) => void;
  onEngineModeChange: (mode: VoiceEngineMode) => void;
  onTurnCompleted: () => Promise<void>;
  onClose: () => void;
}

const SPEECH_START_RMS = 0.026;
const SPEECH_SILENCE_RMS = 0.016;
const MIN_SPEECH_MS = 320;
const SILENCE_END_MS = 820;
const IDLE_RECYCLE_MS = 12000;

const VOICE_PRESET_OPTIONS = DEFAULT_VOICE_PRESETS.map((v) => ({
  value: v.id,
  label: v.label,
}));

/** Isolated 10Hz timer so elapsed ticks never re-render the entire Call Overlay. */
const ThinkingElapsedSuffix = memo(function ThinkingElapsedSuffix() {
  const [sec, setSec] = useState(0);
  useEffect(() => {
    const started = Date.now();
    const id = setInterval(() => {
      if (document.visibilityState === "visible") {
        setSec((Date.now() - started) / 1000);
      }
    }, 100);
    return () => clearInterval(id);
  }, []);
  return <> · {sec.toFixed(1)}s</>;
});

export const JarvisCallOverlay = memo(function JarvisCallOverlay({
  open,
  threadId,
  onEnsureThread,
  projectName = "",
  userName = "",
  customGreeting = "",
  pronunciation = "Javis",
  cinematicDsp = true,
  voicePresetId,
  engineMode,
  onVoicePresetChange,
  onEngineModeChange,
  onTurnCompleted,
  onClose,
}: JarvisCallOverlayProps) {
  const [orbState, setOrbState] = useState<JarvisOrbState>("idle");
  const [subStatus, setSubStatus] = useState<string>("");
  const [muted, setMuted] = useState(false);
  const [showCaptions, setShowCaptions] = useState(true);
  const [liveTranscript, setLiveTranscript] = useState("");
  const [jarvisCaption, setJarvisCaption] = useState("");
  const [micWarning, setMicWarning] = useState<string | null>(null);
  const [fallbackNotice, setFallbackNotice] = useState<string | null>(null);
  const [lastSttStats, setLastSttStats] = useState<string>("");
  const [capabilities, setCapabilities] = useState<VoiceCapabilities | null>(null);
  const [warmingUp, setWarmingUp] = useState(false);
  const [speechDetected, setSpeechDetected] = useState(false);
  const [fallbackInput, setFallbackInput] = useState("");

  // Live audio amplitude fed directly into JarvisOrbCanvas via ref (0 React re-renders/sec!)
  const audioLevelRef = useRef(0);
  const startMicLoopRef = useRef<(() => void) | null>(null);

  const openRef = useRef(open);
  const mutedRef = useRef(muted);
  const threadIdRef = useRef(threadId);
  const presetRef = useRef(voicePresetId);
  const engineModeRef = useRef<VoiceEngineMode>(engineMode);
  const browserBlockedRef = useRef(false);
  const pronunciationRef = useRef(pronunciation);
  const cinematicDspRef = useRef(cinematicDsp);

  const speechQueueRef = useRef<JarvisSpeechQueue | null>(null);
  const turnAbortRef = useRef<AbortController | null>(null);
  const processingRef = useRef(false);
  const listeningActiveRef = useRef(false);

  // Browser Zero-CPU SpeechRecognition ref
  const browserRecRef = useRef<SpeechRecognitionLike | null>(null);

  // Microphone + VAD + Local MediaRecorder refs
  const micStreamRef = useRef<MediaStream | null>(null);
  const micCtxRef = useRef<AudioContext | null>(null);
  const micAnalyserRef = useRef<AnalyserNode | null>(null);
  const micRafRef = useRef<number>(0);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const speechStartedAtRef = useRef<number>(0);
  const silenceStartedAtRef = useRef<number>(0);
  const recorderStartedAtRef = useRef<number>(0);
  const discardOnStopRef = useRef<boolean>(false);

  openRef.current = open;
  mutedRef.current = muted;
  threadIdRef.current = threadId;
  presetRef.current = voicePresetId;
  engineModeRef.current = engineMode;
  pronunciationRef.current = pronunciation;
  cinematicDspRef.current = cinematicDsp;

  const stopBrowserRecognition = useCallback(() => {
    const rec = browserRecRef.current;
    if (rec) {
      browserRecRef.current = null;
      try {
        rec.onend = null;
        rec.onerror = null;
        rec.onresult = null;
        rec.abort();
      } catch {
        // ignore
      }
    }
  }, []);

  const stopRecorder = useCallback((discard: boolean) => {
    discardOnStopRef.current = discard;
    const rec = recorderRef.current;
    if (rec && rec.state !== "inactive") {
      try {
        rec.stop();
      } catch {
        // ignore
      }
    }
    if (discard) {
      recorderRef.current = null;
      chunksRef.current = [];
      speechStartedAtRef.current = 0;
      silenceStartedAtRef.current = 0;
      setSpeechDetected(false);
    }
  }, []);

  const stopMicPipeline = useCallback(() => {
    listeningActiveRef.current = false;
    stopBrowserRecognition();
    stopRecorder(true);
    if (micRafRef.current) {
      cancelAnimationFrame(micRafRef.current);
      micRafRef.current = 0;
    }
    startMicLoopRef.current = null;
    if (micStreamRef.current) {
      micStreamRef.current.getTracks().forEach((t) => t.stop());
      micStreamRef.current = null;
    }
    if (micCtxRef.current) {
      micCtxRef.current.close().catch(() => {});
      micCtxRef.current = null;
    }
    micAnalyserRef.current = null;
  }, [stopBrowserRecognition, stopRecorder]);

  const stopSpeechAndStream = useCallback(() => {
    if (turnAbortRef.current) {
      turnAbortRef.current.abort();
      turnAbortRef.current = null;
    }
    if (speechQueueRef.current) {
      speechQueueRef.current.stop();
      speechQueueRef.current = null;
    }
  }, []);

  const beginListeningRef = useRef<() => void>(() => {});
  const handleUserTurnRef = useRef<(spokenText: string) => Promise<void>>(async () => {});

  const startFreshSegmentRecorder = useCallback(() => {
    const stream = micStreamRef.current;
    if (!stream || !openRef.current || mutedRef.current || processingRef.current) return;
    if (typeof MediaRecorder === "undefined") {
      setMicWarning(
        "Gravação de áudio não disponível neste navegador — use o campo abaixo para falar com J.A.R.V.I.S."
      );
      return;
    }

    const mimeType = getPreferredAudioMimeType();
    chunksRef.current = [];
    discardOnStopRef.current = false;
    speechStartedAtRef.current = 0;
    silenceStartedAtRef.current = 0;
    recorderStartedAtRef.current = performance.now();
    setSpeechDetected(false);

    try {
      const rec = mimeType
        ? new MediaRecorder(stream, { mimeType })
        : new MediaRecorder(stream);

      rec.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) {
          chunksRef.current.push(ev.data);
        }
      };

      rec.onstop = () => {
        const shouldDiscard = discardOnStopRef.current;
        const recorded = chunksRef.current;
        chunksRef.current = [];
        if (recorderRef.current === rec) {
          recorderRef.current = null;
        }
        setSpeechDetected(false);

        if (shouldDiscard || !openRef.current || processingRef.current) {
          return;
        }

        const blob = new Blob(recorded, { type: rec.mimeType || mimeType || "audio/webm" });
        if (blob.size < 600) {
          if (openRef.current && !mutedRef.current && !processingRef.current) {
            beginListeningRef.current();
          }
          return;
        }

        const localMode = engineModeRef.current === "gpu" ? "gpu" : "cpu";
        void (async () => {
          processingRef.current = true;
          listeningActiveRef.current = false;
          setOrbState("thinking");
          setSubStatus(
            localMode === "gpu"
              ? "Transcrevendo (GPU CUDA)..."
              : "Transcrevendo (CPU INT8)..."
          );
          try {
            const lang = presetRef.current.startsWith("jarvis_en") ? "en" : "pt";
            const stt = await transcribeAudioBlob(blob, {
              computeMode: localMode,
              language: lang,
            });
            if (!openRef.current) return;

            const deviceTag = stt.actual_device === "gpu" ? "CUDA FP16" : "CPU INT8";
            setLastSttStats(`${deviceTag} · ${Math.round(stt.elapsed_ms)}ms`);
            if (stt.fallback_reason) {
              setFallbackNotice(stt.fallback_reason);
            }

            const cleaned = (stt.text || "").trim();
            if (!cleaned) {
              processingRef.current = false;
              setSubStatus("");
              if (openRef.current && !mutedRef.current) {
                beginListeningRef.current();
              } else {
                setOrbState("idle");
              }
              return;
            }

            processingRef.current = false;
            await handleUserTurnRef.current(cleaned);
          } catch (err) {
            processingRef.current = false;
            setSubStatus("");
            setMicWarning(
              err instanceof Error ? err.message : "Falha na transcrição local."
            );
            if (openRef.current && !mutedRef.current) {
              setTimeout(() => beginListeningRef.current(), 600);
            } else {
              setOrbState("idle");
            }
          }
        })();
      };

      recorderRef.current = rec;
      rec.start(120);
    } catch {
      setMicWarning("Não foi possível iniciar a gravação do microfone.");
    }
  }, []);

  const ensureMicReady = useCallback(async (): Promise<boolean> => {
    if (micStreamRef.current && micAnalyserRef.current) return true;
    if (!navigator.mediaDevices?.getUserMedia) {
      setMicWarning("Microfone indisponível neste ambiente — digite abaixo para falar com J.A.R.V.I.S.");
      return false;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
      if (!openRef.current) {
        stream.getTracks().forEach((t) => t.stop());
        return false;
      }
      micStreamRef.current = stream;
      const Ctx =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
      const ctx = new Ctx();
      micCtxRef.current = ctx;
      const source = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 512;
      analyser.smoothingTimeConstant = 0.55;
      source.connect(analyser);
      micAnalyserRef.current = analyser;

      const timeData = new Uint8Array(analyser.fftSize);
      const tick = () => {
        micRafRef.current = 0;
        if (!openRef.current || !listeningActiveRef.current || mutedRef.current || processingRef.current) {
          return;
        }
        analyser.getByteTimeDomainData(timeData);
        let sumSq = 0;
        for (let i = 0; i < timeData.length; i++) {
          const v = (timeData[i] - 128) / 128;
          sumSq += v * v;
        }
        const rms = Math.sqrt(sumSq / timeData.length);
        audioLevelRef.current = Math.min(1, rms * 6.5);

        const usingLocalRecorder =
          engineModeRef.current !== "browser" || browserBlockedRef.current;
        const now = performance.now();
        const rec = recorderRef.current;

        if (usingLocalRecorder && rec && rec.state === "recording") {
          if (rms >= SPEECH_START_RMS) {
            if (!speechStartedAtRef.current) {
              speechStartedAtRef.current = now;
              setSpeechDetected(true);
            }
            silenceStartedAtRef.current = 0;
          } else if (speechStartedAtRef.current) {
            if (rms < SPEECH_SILENCE_RMS) {
              if (!silenceStartedAtRef.current) {
                silenceStartedAtRef.current = now;
              } else if (
                now - speechStartedAtRef.current >= MIN_SPEECH_MS &&
                now - silenceStartedAtRef.current >= SILENCE_END_MS
              ) {
                listeningActiveRef.current = false;
                stopRecorder(false);
                return;
              }
            }
          } else if (now - recorderStartedAtRef.current >= IDLE_RECYCLE_MS) {
            stopRecorder(true);
            startFreshSegmentRecorder();
          }
        }
        micRafRef.current = requestAnimationFrame(tick);
      };
      startMicLoopRef.current = () => {
        if (!micRafRef.current && openRef.current && listeningActiveRef.current && !mutedRef.current && !processingRef.current) {
          micRafRef.current = requestAnimationFrame(tick);
        }
      };
      startMicLoopRef.current();
      setMicWarning(null);
      return true;
    } catch {
      setMicWarning(
        "Permissão de microfone bloqueada ou indisponível — libere o microfone ou digite abaixo."
      );
      return false;
    }
  }, [startFreshSegmentRecorder, stopRecorder]);

  const startBrowserCloudListening = useCallback(() => {
    const Ctor = getSpeechRecognitionCtor();
    if (!Ctor) {
      browserBlockedRef.current = true;
      setFallbackNotice(
        "Reconhecimento em nuvem indisponível neste navegador — usando CPU INT8 local automaticamente."
      );
      void warmupVoice("cpu", presetRef.current, projectName).catch(() => {});
      startFreshSegmentRecorder();
      return;
    }

    stopBrowserRecognition();
    stopRecorder(true);

    const rec = new Ctor();
    rec.lang = presetRef.current.startsWith("jarvis_en") ? "en-GB" : "pt-BR";
    rec.continuous = false;
    rec.interimResults = true;
    browserRecRef.current = rec;
    setLastSttStats("Zero CPU (Navegador)");
    setLiveTranscript("");

    let finalSpoken = "";
    let fellBack = false;

    rec.onresult = (ev) => {
      let interim = "";
      for (let i = 0; i < ev.results.length; i++) {
        const res = ev.results[i];
        const piece = res[0]?.transcript ?? "";
        if (res.isFinal) finalSpoken += piece + " ";
        else interim += piece;
      }
      const combined = (finalSpoken + interim).trim();
      if (combined) {
        setSpeechDetected(true);
        setLiveTranscript(combined);
      }
    };

    rec.onerror = (ev) => {
      const errCode = ev.error || "";
      if (
        errCode === "network" ||
        errCode === "service-not-allowed" ||
        errCode === "language-not-supported"
      ) {
        fellBack = true;
        browserBlockedRef.current = true;
        stopBrowserRecognition();
        setFallbackNotice(
          "Webview sem serviço de voz em nuvem — alternado automaticamente para CPU INT8 local. Abra no Chrome/Edge para 0% CPU."
        );
        void warmupVoice("cpu", presetRef.current, projectName).catch(() => {});
        if (openRef.current && !mutedRef.current && !processingRef.current) {
          startFreshSegmentRecorder();
        }
      } else if (errCode === "not-allowed") {
        setMicWarning("Permissão de microfone negada. Libere o microfone ou digite abaixo.");
        setOrbState("idle");
      }
    };

    rec.onend = () => {
      if (browserRecRef.current === rec) browserRecRef.current = null;
      setSpeechDetected(false);
      if (fellBack || !openRef.current || processingRef.current) return;
      const text = finalSpoken.trim();
      if (text) {
        void handleUserTurnRef.current(text);
      } else if (openRef.current && !mutedRef.current && !processingRef.current) {
        setTimeout(() => {
          if (openRef.current && !mutedRef.current && !processingRef.current) {
            beginListeningRef.current();
          }
        }, 220);
      }
    };

    try {
      rec.start();
    } catch {
      browserBlockedRef.current = true;
      startFreshSegmentRecorder();
    }
  }, [projectName, startFreshSegmentRecorder, stopBrowserRecognition, stopRecorder]);

  const beginListening = useCallback(() => {
    if (!openRef.current || mutedRef.current || processingRef.current) return;
    void (async () => {
      const ok = await ensureMicReady();
      if (!ok || !openRef.current || mutedRef.current || processingRef.current) {
        if (!ok) setOrbState("idle");
        return;
      }
      listeningActiveRef.current = true;
      startMicLoopRef.current?.();
      setOrbState("listening");
      setSubStatus("");

      if (engineModeRef.current === "browser" && !browserBlockedRef.current) {
        startBrowserCloudListening();
      } else {
        startFreshSegmentRecorder();
      }
    })();
  }, [ensureMicReady, startBrowserCloudListening, startFreshSegmentRecorder]);

  beginListeningRef.current = beginListening;

  const handleUserTurn = useCallback(
    async (spokenText: string) => {
      const cleanUser = spokenText.trim();
      if (!cleanUser || processingRef.current) return;

      processingRef.current = true;
      listeningActiveRef.current = false;
      stopBrowserRecognition();
      stopRecorder(true);
      stopSpeechAndStream();

      setLiveTranscript(cleanUser);
      setJarvisCaption("");
      setOrbState("thinking");
      setSubStatus("Gemini 4 Neon (High) respondendo...");

      const abortCtrl = new AbortController();
      turnAbortRef.current = abortCtrl;

      let sentenceBuffer = "";
      let emittedAnySentence = false;
      let latestFullText = "";

      const queue = new JarvisSpeechQueue({
        presetId: presetRef.current,
        pronunciation: pronunciationRef.current,
        cinematicDsp: cinematicDspRef.current,
        onStart: () => {
          if (openRef.current) {
            setOrbState("speaking");
            setSubStatus("");
          }
        },
        onLevel: (lvl) => {
          if (openRef.current) audioLevelRef.current = lvl;
        },
        onIdle: () => {
          speechQueueRef.current = null;
          processingRef.current = false;
          audioLevelRef.current = 0;
          setSubStatus("");
          void onTurnCompleted();
          if (openRef.current && !mutedRef.current) {
            beginListeningRef.current();
          } else if (openRef.current) {
            setOrbState("idle");
          }
        },
      });
      speechQueueRef.current = queue;

      try {
        const targetThreadId = onEnsureThread
          ? (await onEnsureThread()) ?? threadIdRef.current
          : threadIdRef.current;
        if (!targetThreadId) {
          throw new Error("Conversa indisponível para ligação.");
        }
        await streamVoiceCallTurn(
          targetThreadId,
          cleanUser,
          {
            onDelta: (delta, fullText) => {
              if (!openRef.current || abortCtrl.signal.aborted) return;
              latestFullText = fullText;
              setJarvisCaption(fullText);

              sentenceBuffer += delta;
              const { ready, rest } = extractReadySentences(
                sentenceBuffer,
                emittedAnySentence
              );
              if (ready.length > 0) {
                sentenceBuffer = rest;
                emittedAnySentence = true;
                for (const s of ready) {
                  queue.enqueue(s);
                }
              }
            },
            onDone: ({ text }) => {
              if (!openRef.current || abortCtrl.signal.aborted) return;
              const finalText = text.trim() || latestFullText.trim() || "Compreendido, senhor.";
              setJarvisCaption(finalText);

              const tail = sentenceBuffer.trim();
              if (tail) {
                queue.enqueue(tail);
                sentenceBuffer = "";
              } else if (!emittedAnySentence) {
                queue.enqueue(finalText);
              }
              queue.finish();
            },
            onError: (msg) => {
              if (!openRef.current) return;
              setJarvisCaption(msg);
              queue.enqueue("Desculpe. Ocorreu uma instabilidade momentânea.");
              queue.finish();
            },
          },
          abortCtrl.signal
        );
      } catch (err) {
        if ((err as Error)?.name === "AbortError") {
          return;
        }
        processingRef.current = false;
        setSubStatus("");
        setJarvisCaption("Houve uma falha de conexão momentânea com o J.A.R.V.I.S.");
        setOrbState("idle");
      }
    },
    [onTurnCompleted, stopBrowserRecognition, stopRecorder, stopSpeechAndStream]
  );

  handleUserTurnRef.current = handleUserTurn;

  // Call Mode lifecycle: instant opening greeting (zero LLM wait, zero workspace scan!) + warmup
  useEffect(() => {
    if (!open) {
      processingRef.current = false;
      browserBlockedRef.current = false;
      stopSpeechAndStream();
      stopMicPipeline();
      setOrbState("idle");
      setSubStatus("");
      audioLevelRef.current = 0;
      setLiveTranscript("");
      setSpeechDetected(false);
      return;
    }

    let cancelled = false;
    browserBlockedRef.current = false;
    setMicWarning(null);
    setFallbackNotice(null);
    setMuted(false);
    mutedRef.current = false;
    setLiveTranscript("");

    const greetingText = buildGreetingPreview({
      projectName,
      userName,
      customGreeting,
    });

    setJarvisCaption(greetingText);
    setOrbState("speaking");
    setSubStatus("Iniciando ligação...");
    processingRef.current = true;

    setWarmingUp(engineModeRef.current !== "browser");
    void fetchVoiceCapabilities()
      .then((caps) => {
        if (cancelled) return;
        setCapabilities(caps);
        return warmupVoice(engineModeRef.current, presetRef.current, projectName);
      })
      .then((warm) => {
        if (cancelled || !warm) return;
        if (warm.fallback_reason) setFallbackNotice(warm.fallback_reason);
      })
      .catch(() => {})
      .finally(() => {
        if (!cancelled) setWarmingUp(false);
      });

    void ensureMicReady();

    const greetingQueue = new JarvisSpeechQueue({
      presetId: presetRef.current,
      pronunciation: pronunciationRef.current,
      cinematicDsp: cinematicDspRef.current,
      onStart: () => {
        if (!cancelled) {
          setOrbState("speaking");
          setSubStatus("");
        }
      },
      onLevel: (lvl) => {
        if (!cancelled) audioLevelRef.current = lvl;
      },
      onIdle: () => {
        if (cancelled) return;
        speechQueueRef.current = null;
        processingRef.current = false;
        audioLevelRef.current = 0;
        setSubStatus("");
        if (openRef.current && !mutedRef.current) {
          beginListeningRef.current();
        } else {
          setOrbState("idle");
        }
      },
    });
    speechQueueRef.current = greetingQueue;
    greetingQueue.enqueue(greetingText);
    greetingQueue.finish();

    return () => {
      cancelled = true;
      processingRef.current = false;
      stopSpeechAndStream();
      stopMicPipeline();
    };
  }, [
    open,
    projectName,
    userName,
    customGreeting,
    ensureMicReady,
    stopMicPipeline,
    stopSpeechAndStream,
  ]);

  const handleSwitchEngineMode = (nextMode: VoiceEngineMode) => {
    onEngineModeChange(nextMode);
    engineModeRef.current = nextMode;
    browserBlockedRef.current = false;
    setFallbackNotice(null);

    if (nextMode === "browser") {
      setLastSttStats("Zero CPU (Navegador)");
      setWarmingUp(false);
      if (orbState === "listening" && !mutedRef.current && !processingRef.current) {
        stopRecorder(true);
        startBrowserCloudListening();
      }
      return;
    }

    setWarmingUp(true);
    void warmupVoice(nextMode, presetRef.current, projectName)
      .then((res) => {
        if (res.fallback_reason) {
          setFallbackNotice(res.fallback_reason);
        } else {
          setLastSttStats(
            `${res.actual_device === "gpu" ? "CUDA FP16" : "CPU INT8"} pronto`
          );
        }
      })
      .catch(() => {})
      .finally(() => setWarmingUp(false));

    if (orbState === "listening" && !mutedRef.current && !processingRef.current) {
      stopBrowserRecognition();
      startFreshSegmentRecorder();
    }
  };

  const handleToggleMute = () => {
    const next = !muted;
    setMuted(next);
    mutedRef.current = next;
    if (next) {
      listeningActiveRef.current = false;
      stopBrowserRecognition();
      stopRecorder(true);
      audioLevelRef.current = 0;
      if (!processingRef.current) setOrbState("idle");
    } else if (!processingRef.current) {
      beginListening();
    }
  };

  const handleForceSendSpeech = () => {
    if (orbState === "listening") {
      if (browserRecRef.current) {
        try {
          browserRecRef.current.stop();
        } catch {
          // ignore
        }
      } else if (recorderRef.current?.state === "recording") {
        listeningActiveRef.current = false;
        stopRecorder(false);
      }
    }
  };

  const handleOrbTap = () => {
    if (orbState === "speaking") {
      stopSpeechAndStream();
      processingRef.current = false;
      audioLevelRef.current = 0;
      setSubStatus("");
      if (!muted) beginListening();
      else setOrbState("idle");
    } else if (orbState === "listening" && speechDetected) {
      handleForceSendSpeech();
    } else if (orbState === "idle" && !muted) {
      beginListening();
    }
  };

  const statusText =
    orbState === "listening"
      ? speechDetected
        ? "Captando sua voz · pare ou toque na esfera para enviar"
        : "Ouvindo você... pode falar agora"
      : orbState === "thinking"
      ? subStatus || "J.A.R.V.I.S está pensando"
      : orbState === "speaking"
      ? "J.A.R.V.I.S falando · toque na esfera para interromper"
      : muted
      ? "Microfone silenciado"
      : "J.A.R.V.I.S pronto";

  const cudaAvailable = capabilities?.cuda_available ?? false;

  const overlay = (
    <AnimatePresence>
      {open && (
        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.2 }}
          className="fixed inset-0 z-[100] flex flex-col justify-between bg-[radial-gradient(ellipse_at_50%_42%,rgba(14,34,58,0.97)_0%,rgba(5,11,22,0.99)_52%,rgba(3,7,14,0.995)_100%)]"
        >
          {/* Top header: J.A.R.V.I.S identity + Gemini 4 Neon High + 3-way Voice Engine Toggle + Voice selector */}
          <header className="flex flex-wrap items-center justify-between gap-3 px-6 py-5">
            <div className="flex items-center gap-3">
              <span className="h-2.5 w-2.5 rounded-full bg-tide-ready shadow-[0_0_12px_#5EEAD4]" />
              <div>
                <div className="flex items-center gap-2">
                  <span className="text-sm font-semibold tracking-wider text-slate-100">
                    J.A.R.V.I.S · Modo Ligação
                  </span>
                  <span className="rounded-full border border-tide-ready/30 bg-tide-ready/10 px-2 py-0.5 font-mono text-[9.5px] text-tide-ready">
                    OAuth Real
                  </span>
                </div>
                <div className="font-mono text-[10px] text-slate-400">
                  Gemini 4 Neon (High) · Tempo Real
                  {lastSttStats ? ` · STT ${lastSttStats}` : ""}
                </div>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2.5">
              {/* 3-Way Voice Engine Switch: Zero CPU (Browser) | Sem GPU (CPU INT8) | GPU Local (CUDA) */}
              <div
                className="inline-flex items-center rounded-xl border border-tide-light/15 bg-surface/90 p-0.5"
                role="group"
                aria-label="Motor de reconhecimento de voz"
              >
                <Tooltip
                  placement="bottom"
                  text="0% CPU/GPU local: usa a nuvem de voz nativa do Chrome/Edge em tempo real (com fallback automático para CPU INT8 em webviews)."
                >
                  <button
                    type="button"
                    onClick={() => handleSwitchEngineMode("browser")}
                    className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-[11px] font-medium transition-colors ${
                      engineMode === "browser"
                        ? "bg-tide-light/20 text-tide-glacial border border-tide-light/40 shadow-[0_0_12px_rgba(125,211,252,0.2)]"
                        : "text-slate-400 hover:text-slate-200 border border-transparent"
                    }`}
                  >
                    <Cloud className="h-3.5 w-3.5" />
                    <span>Zero CPU</span>
                  </button>
                </Tooltip>

                <Tooltip
                  placement="bottom"
                  text="Sem placa de vídeo: Whisper base INT8 pré-aquecido na CPU (funciona em qualquer navegador ou webview)."
                >
                  <button
                    type="button"
                    onClick={() => handleSwitchEngineMode("cpu")}
                    className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-[11px] font-medium transition-colors ${
                      engineMode === "cpu"
                        ? "bg-tide-action/20 text-tide-glacial border border-tide-action/40 shadow-[0_0_12px_rgba(56,189,248,0.2)]"
                        : "text-slate-400 hover:text-slate-200 border border-transparent"
                    }`}
                  >
                    <Cpu className="h-3.5 w-3.5" />
                    <span>Sem GPU</span>
                  </button>
                </Tooltip>

                <Tooltip
                  placement="bottom"
                  text={
                    cudaAvailable
                      ? `GPU NVIDIA detectada (${capabilities?.gpu_name ?? "CUDA"}): Whisper small FP16 ultra-rápido na VRAM.`
                      : "Modo para PCs com placa NVIDIA CUDA (FP16). Nesta máquina sem CUDA, faz fallback automático para CPU INT8."
                  }
                >
                  <button
                    type="button"
                    onClick={() => handleSwitchEngineMode("gpu")}
                    className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-[11px] font-medium transition-colors ${
                      engineMode === "gpu"
                        ? "bg-tide-ready/20 text-tide-ready border border-tide-ready/40 shadow-[0_0_12px_rgba(94,234,212,0.2)]"
                        : "text-slate-400 hover:text-slate-200 border border-transparent"
                    }`}
                  >
                    <Zap className="h-3.5 w-3.5" />
                    <span>GPU Local</span>
                    <span
                      className={`h-1.5 w-1.5 rounded-full ${
                        cudaAvailable ? "bg-tide-ready" : "bg-slate-600"
                      }`}
                    />
                  </button>
                </Tooltip>
              </div>

              <SelectMenu
                ariaLabel="Selecionar voz do J.A.R.V.I.S"
                compact
                align="right"
                menuWidthClass="min-w-[265px]"
                value={voicePresetId}
                prefixIcon={<Volume2 className="h-3.5 w-3.5 text-tide-light" />}
                options={VOICE_PRESET_OPTIONS}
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

          {/* Center Holographic J.A.R.V.I.S Fluid Orb */}
          <main className="flex flex-1 flex-col items-center justify-center px-6 text-center">
            <motion.div
              initial={{ scale: 0.88, opacity: 0 }}
              animate={{ scale: 1, opacity: 1 }}
              transition={{ type: "spring", stiffness: 120, damping: 22 }}
            >
              <JarvisOrbCanvas
                state={orbState}
                audioLevelRef={audioLevelRef}
                size={330}
                paused={!open}
                onClick={handleOrbTap}
              />
            </motion.div>

            {/* Status pill + instant Send Speech button when voice detected */}
            <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
              <div className="inline-flex items-center gap-2 rounded-full border border-tide-light/18 bg-surface/85 px-4 py-1.5 text-xs font-medium text-tide-glacial">
                <span
                  className={`h-2 w-2 rounded-full ${
                    orbState === "speaking"
                      ? "bg-tide-ready animate-pulse"
                      : orbState === "thinking"
                      ? "bg-tide-action animate-ping"
                      : orbState === "listening"
                      ? speechDetected
                        ? "bg-tide-ready animate-ping"
                        : "bg-tide-light animate-pulse"
                      : "bg-slate-500"
                  }`}
                />
                {statusText}
                {orbState === "thinking" && <ThinkingElapsedSuffix />}
              </div>

              {orbState === "listening" && speechDetected && (
                <button
                  type="button"
                  onClick={handleForceSendSpeech}
                  className="inline-flex items-center gap-1.5 rounded-full border border-tide-ready/40 bg-tide-ready/15 px-3 py-1.5 text-[11px] font-medium text-tide-ready hover:bg-tide-ready/25 transition-colors"
                >
                  <Send className="h-3 w-3" />
                  Enviar fala agora
                </button>
              )}
            </div>

            {/* Live captions */}
            {showCaptions && (
              <div className="mt-5 max-w-xl min-h-[72px] space-y-2 px-4">
                {liveTranscript && (
                  <p className="text-xs text-slate-400 italic">“{liveTranscript}”</p>
                )}
                <p className="text-sm text-slate-100 leading-relaxed line-clamp-4">
                  {jarvisCaption}
                </p>
              </div>
            )}

            {warmingUp && (
              <p className="mt-1 text-[11px] text-tide-light/80">
                Pré-aquecendo motor de transcrição local ({engineMode === "gpu" ? "CUDA" : "CPU INT8"})...
              </p>
            )}
            {fallbackNotice && (
              <p className="mt-1.5 max-w-lg text-[11px] text-tide-amber/90">
                {fallbackNotice}
              </p>
            )}
            {micWarning && (
              <p className="mt-1.5 max-w-md text-[11px] text-tide-amber">{micWarning}</p>
            )}

            {/* Quick text input inside Call Mode */}
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const txt = fallbackInput.trim();
                if (!txt) return;
                setFallbackInput("");
                void handleUserTurn(txt);
              }}
              className="mt-4 flex w-full max-w-md items-center gap-2 rounded-2xl border border-tide-light/12 bg-surface/75 px-3.5 py-2"
            >
              <input
                type="text"
                value={fallbackInput}
                onChange={(e) => setFallbackInput(e.target.value)}
                placeholder="Ou digite aqui para o J.A.R.V.I.S responder por voz..."
                className="flex-1 bg-transparent text-xs text-slate-200 placeholder:text-slate-500 focus:outline-none"
              />
              <button
                type="submit"
                disabled={!fallbackInput.trim() || orbState === "thinking"}
                className="rounded-xl bg-tide-action/20 border border-tide-action/40 p-1.5 text-tide-glacial hover:bg-tide-action/30 disabled:opacity-40"
                title="Enviar para o J.A.R.V.I.S"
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
              className={`flex h-13 w-13 items-center justify-center rounded-full border p-3.5 transition-colors ${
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
              className={`flex h-13 w-13 items-center justify-center rounded-full border p-3.5 transition-colors ${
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
              className="flex h-14 w-14 items-center justify-center rounded-full bg-rose-500/85 text-white shadow-[0_0_24px_rgba(244,63,94,0.45)] hover:bg-rose-500 transition-colors"
              title="Encerrar ligação"
            >
              <PhoneOff className="h-5 w-5" />
            </button>
          </footer>
        </motion.div>
      )}
    </AnimatePresence>
  );

  if (typeof document === "undefined") return null;
  return createPortal(overlay, document.body);
});
