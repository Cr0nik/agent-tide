import { memo, useEffect, useState } from "react";
import type { RunStatus } from "../types";

interface WaveCanvasProps {
  status: RunStatus;
  failoverPulseKey: number;
  paused?: boolean;
}

const WAVE_THEME: Record<
  RunStatus,
  {
    primary: string;
    secondary: string;
    tertiary: string;
    glow: string;
    speed: string;
    label: string;
  }
> = {
  idle: {
    primary: "rgba(125, 211, 252, 0.10)",
    secondary: "rgba(186, 230, 253, 0.06)",
    tertiary: "rgba(56, 189, 248, 0.05)",
    glow: "radial-gradient(ellipse at 50% 0%, rgba(56,189,248,0.10), transparent 70%)",
    speed: "26s",
    label: "Maré serena · Aguardando tarefa",
  },
  planning: {
    primary: "rgba(125, 211, 252, 0.22)",
    secondary: "rgba(186, 230, 253, 0.14)",
    tertiary: "rgba(56, 189, 248, 0.12)",
    glow: "radial-gradient(ellipse at 50% 0%, rgba(125,211,252,0.22), transparent 70%)",
    speed: "14s",
    label: "Planejando & Validando Premissas",
  },
  critique_gate: {
    primary: "rgba(186, 230, 253, 0.24)",
    secondary: "rgba(252, 211, 77, 0.14)",
    tertiary: "rgba(125, 211, 252, 0.10)",
    glow: "radial-gradient(ellipse at 50% 0%, rgba(186,230,253,0.22), transparent 70%)",
    speed: "12s",
    label: "Critique Gate estrutural",
  },
  cross_review: {
    primary: "rgba(186, 230, 253, 0.24)",
    secondary: "rgba(125, 211, 252, 0.16)",
    tertiary: "rgba(252, 211, 77, 0.12)",
    glow: "radial-gradient(ellipse at 50% 0%, rgba(186,230,253,0.25), transparent 70%)",
    speed: "11s",
    label: "Revisão Cruzada Adversarial",
  },
  awaiting_approval: {
    primary: "rgba(125, 211, 252, 0.18)",
    secondary: "rgba(94, 234, 212, 0.12)",
    tertiary: "rgba(186, 230, 253, 0.08)",
    glow: "radial-gradient(ellipse at 50% 0%, rgba(94,234,212,0.16), transparent 70%)",
    speed: "20s",
    label: "Aguardando sua aprovação do plano",
  },
  executing: {
    primary: "rgba(56, 189, 248, 0.25)",
    secondary: "rgba(94, 234, 212, 0.16)",
    tertiary: "rgba(125, 211, 252, 0.12)",
    glow: "radial-gradient(ellipse at 50% 0%, rgba(56,189,248,0.25), transparent 70%)",
    speed: "9s",
    label: "Executando checkpoints na maré ativa",
  },
  failover: {
    primary: "rgba(56, 189, 248, 0.34)",
    secondary: "rgba(186, 230, 253, 0.24)",
    tertiary: "rgba(148, 163, 184, 0.16)",
    glow: "radial-gradient(ellipse at 50% 0%, rgba(56,189,248,0.34), transparent 72%)",
    speed: "6s",
    label: "Virada de maré · Failover com Handoff MCP",
  },
  paused_flaw: {
    primary: "rgba(252, 211, 77, 0.24)",
    secondary: "rgba(252, 211, 77, 0.13)",
    tertiary: "rgba(125, 211, 252, 0.08)",
    glow: "radial-gradient(ellipse at 50% 0%, rgba(252,211,77,0.24), transparent 70%)",
    speed: "18s",
    label: "Pausado por Objeção / Premissa Quebrada",
  },
  paused: {
    primary: "rgba(148, 163, 184, 0.16)",
    secondary: "rgba(125, 211, 252, 0.08)",
    tertiary: "rgba(148, 163, 184, 0.06)",
    glow: "radial-gradient(ellipse at 50% 0%, rgba(148,163,184,0.12), transparent 70%)",
    speed: "28s",
    label: "Esteira pausada",
  },
  completed: {
    primary: "rgba(94, 234, 212, 0.22)",
    secondary: "rgba(125, 211, 252, 0.14)",
    tertiary: "rgba(186, 230, 253, 0.09)",
    glow: "radial-gradient(ellipse at 50% 0%, rgba(94,234,212,0.22), transparent 70%)",
    speed: "22s",
    label: "Maré concluída · Checkpoints finalizados",
  },
  failed: {
    primary: "rgba(252, 211, 77, 0.20)",
    secondary: "rgba(148, 163, 184, 0.12)",
    tertiary: "rgba(125, 211, 252, 0.06)",
    glow: "radial-gradient(ellipse at 50% 0%, rgba(252,211,77,0.16), transparent 70%)",
    speed: "24s",
    label: "Execução interrompida · Verifique diagnóstico",
  },
};

export const WaveCanvas = memo(function WaveCanvas({
  status,
  failoverPulseKey,
  paused = false,
}: WaveCanvasProps) {
  const [tabHidden, setTabHidden] = useState(
    () => typeof document !== "undefined" && document.visibilityState === "hidden"
  );

  useEffect(() => {
    const onVisibility = () => {
      setTabHidden(document.visibilityState === "hidden");
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => document.removeEventListener("visibilitychange", onVisibility);
  }, []);

  const theme = WAVE_THEME[status] ?? WAVE_THEME.idle;
  const isAmberPulse = status === "paused_flaw";
  const isPaused = paused || tabHidden;

  return (
    <div
      className={`pointer-events-none fixed inset-x-0 top-0 z-0 h-[340px] overflow-hidden select-none ${
        isPaused ? "wave-paused" : ""
      }`}
      style={{ contain: "strict" }}
      aria-hidden="true"
    >
      {/* Ambient top glow (pure CSS, zero JS main-thread gradient interpolation) */}
      <div
        className={`absolute inset-0 transition-opacity duration-700 ${
          isAmberPulse ? "animate-amber-glow" : ""
        }`}
        style={{ background: theme.glow }}
      />

      {/* Horizontal tide-turn wave sweep on failover */}
      {failoverPulseKey > 0 && (
        <div
          key={failoverPulseKey}
          className="wave-gpu-layer animate-tide-sweep absolute inset-y-0 left-0 w-1/2"
          style={{
            background:
              "linear-gradient(90deg, transparent, rgba(56,189,248,0.28), rgba(186,230,253,0.34), transparent)",
          }}
        />
      )}

      {/* Layer 1 (Back wave) */}
      <div
        className="wave-gpu-layer animate-wave-slow absolute inset-x-0 top-12 flex w-[200%] opacity-90"
        style={{ animationDuration: theme.speed }}
      >
        {[0, 1].map((idx) => (
          <svg
            key={idx}
            viewBox="0 0 1440 220"
            preserveAspectRatio="none"
            className="h-[220px] w-1/2 shrink-0"
          >
            <path
              d="M0,110 C220,40 420,175 720,110 C1020,45 1220,165 1440,110 L1440,220 L0,220 Z"
              fill={theme.tertiary}
            />
          </svg>
        ))}
      </div>

      {/* Layer 2 (Mid wave) */}
      <div className="wave-gpu-layer animate-wave-med absolute inset-x-0 top-16 flex w-[200%]">
        {[0, 1].map((idx) => (
          <svg
            key={idx}
            viewBox="0 0 1440 220"
            preserveAspectRatio="none"
            className="h-[210px] w-1/2 shrink-0"
          >
            <path
              d="M0,128 C260,185 480,55 720,122 C960,188 1180,62 1440,128 L1440,220 L0,220 Z"
              fill={theme.secondary}
            />
          </svg>
        ))}
      </div>

      {/* Layer 3 (Front crest wave with luminous stroke) */}
      <div className="wave-gpu-layer animate-wave-fast absolute inset-x-0 top-20 flex w-[200%]">
        {[0, 1].map((idx) => (
          <svg
            key={idx}
            viewBox="0 0 1440 220"
            preserveAspectRatio="none"
            className="h-[200px] w-1/2 shrink-0"
          >
            <path
              d="M0,140 C240,86 480,188 720,136 C960,84 1200,184 1440,140 L1440,220 L0,220 Z"
              fill={theme.primary}
            />
            <path
              d="M0,140 C240,86 480,188 720,136 C960,84 1200,184 1440,140"
              fill="none"
              stroke={
                isAmberPulse
                  ? "rgba(252, 211, 77, 0.35)"
                  : "rgba(186, 230, 253, 0.25)"
              }
              strokeWidth="1.5"
            />
          </svg>
        ))}
      </div>

      {/* Soft fade into abyssal background */}
      <div
        className="absolute inset-x-0 bottom-0 h-32"
        style={{
          background:
            "linear-gradient(to bottom, rgba(6,11,18,0), rgba(6,11,18,1))",
        }}
      />
    </div>
  );
});

export function getWaveStatusLabel(status: RunStatus): string {
  return (WAVE_THEME[status] ?? WAVE_THEME.idle).label;
}
