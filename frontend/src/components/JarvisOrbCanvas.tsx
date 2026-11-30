import { useEffect, useRef } from "react";

export type JarvisOrbState = "idle" | "listening" | "thinking" | "speaking";

interface JarvisOrbCanvasProps {
  state: JarvisOrbState;
  audioLevel: number; // 0..1 live amplitude from mic or Jarvis voice
  size?: number;
  onClick?: () => void;
}

interface SpherePoint {
  x: number;
  y: number;
  z: number;
}

interface DustParticle {
  angle: number;
  radius: number;
  speed: number;
  size: number;
  alpha: number;
  drift: number;
}

function buildFibonacciSphere(count: number): SpherePoint[] {
  const pts: SpherePoint[] = [];
  const golden = Math.PI * (3 - Math.sqrt(5));
  for (let i = 0; i < count; i++) {
    const y = 1 - (i / (count - 1)) * 2;
    const r = Math.sqrt(Math.max(0, 1 - y * y));
    const theta = golden * i;
    pts.push({
      x: Math.cos(theta) * r,
      y,
      z: Math.sin(theta) * r,
    });
  }
  return pts;
}

function buildAmbientParticles(count: number): DustParticle[] {
  const list: DustParticle[] = [];
  for (let i = 0; i < count; i++) {
    list.push({
      angle: (Math.PI * 2 * i) / count + Math.random() * 0.5,
      radius: 0.32 + Math.random() * 0.17,
      speed: (Math.random() * 0.18 + 0.05) * (i % 2 === 0 ? 1 : -1),
      size: Math.random() * 1.4 + 0.6,
      alpha: Math.random() * 0.45 + 0.15,
      drift: Math.random() * Math.PI * 2,
    });
  }
  return list;
}

export function JarvisOrbCanvas({
  state,
  audioLevel,
  size = 340,
  onClick,
}: JarvisOrbCanvasProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const stateRef = useRef<JarvisOrbState>(state);
  const levelRef = useRef<number>(audioLevel);

  stateRef.current = state;
  levelRef.current = audioLevel;

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = size * dpr;
    canvas.height = size * dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const spherePts = buildFibonacciSphere(180);
    const particles = buildAmbientParticles(46);

    let rafId = 0;
    let time = 0;
    let smoothLevel = 0;

    const drawFluidRing = (
      cx: number,
      cy: number,
      baseRadius: number,
      amp: number,
      phaseOffset: number,
      freqA: number,
      freqB: number,
      strokeColor: string,
      fillColor: string,
      lineWidth: number,
      glowBlur: number
    ) => {
      const steps = 128;
      ctx.save();
      ctx.beginPath();
      for (let i = 0; i <= steps; i++) {
        const theta = (i / steps) * Math.PI * 2;
        const wave =
          Math.sin(theta * freqA + time * 1.7 + phaseOffset) * amp +
          Math.cos(theta * freqB - time * 1.25 + phaseOffset * 1.4) * (amp * 0.58) +
          Math.sin(theta * (freqA + 3) + time * 2.4) * (amp * 0.25);
        const r = baseRadius + wave;
        const px = cx + Math.cos(theta) * r;
        const py = cy + Math.sin(theta) * r;
        if (i === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      }
      ctx.closePath();

      if (fillColor) {
        ctx.fillStyle = fillColor;
        ctx.fill();
      }
      ctx.shadowColor = strokeColor;
      ctx.shadowBlur = glowBlur;
      ctx.strokeStyle = strokeColor;
      ctx.lineWidth = lineWidth;
      ctx.stroke();
      ctx.restore();
    };

    const render = () => {
      const curState = stateRef.current;
      const rawLevel = Math.max(0, Math.min(1, levelRef.current));
      const targetLevel =
        curState === "thinking"
          ? 0.34 + Math.sin(time * 2.8) * 0.14
          : curState === "idle"
          ? 0.08
          : Math.max(curState === "speaking" ? 0.18 : 0.08, rawLevel);

      smoothLevel += (targetLevel - smoothLevel) * 0.14;

      const speedMul =
        curState === "thinking" ? 1.55 : curState === "speaking" ? 1.35 : 0.85;
      time += 0.016 * speedMul;

      const cx = size / 2;
      const cy = size / 2;
      ctx.clearRect(0, 0, size, size);

      // 1. Deep volumetric cyan/teal ambient halo
      const haloR = size * (0.44 + smoothLevel * 0.04);
      const bgGrad = ctx.createRadialGradient(cx, cy, size * 0.04, cx, cy, haloR);
      if (curState === "thinking") {
        bgGrad.addColorStop(0, "rgba(186, 230, 253, 0.22)");
        bgGrad.addColorStop(0.42, "rgba(56, 189, 248, 0.13)");
        bgGrad.addColorStop(0.76, "rgba(20, 184, 166, 0.06)");
        bgGrad.addColorStop(1, "rgba(6, 11, 18, 0)");
      } else {
        bgGrad.addColorStop(0, "rgba(94, 234, 212, 0.24)");
        bgGrad.addColorStop(0.45, "rgba(45, 212, 191, 0.12)");
        bgGrad.addColorStop(0.78, "rgba(56, 189, 248, 0.05)");
        bgGrad.addColorStop(1, "rgba(6, 11, 18, 0)");
      }
      ctx.fillStyle = bgGrad;
      ctx.beginPath();
      ctx.arc(cx, cy, haloR, 0, Math.PI * 2);
      ctx.fill();

      // 2. Ambient orbiting holographic dust motes
      for (const p of particles) {
        p.angle += p.speed * 0.012;
        const rad = size * p.radius + Math.sin(time * 1.1 + p.drift) * 6;
        const px = cx + Math.cos(p.angle) * rad;
        const py = cy + Math.sin(p.angle) * rad;
        ctx.fillStyle = `rgba(186, 230, 253, ${p.alpha * (0.65 + smoothLevel * 0.5)})`;
        ctx.beginPath();
        ctx.arc(px, py, p.size, 0, Math.PI * 2);
        ctx.fill();
      }

      // 3. Outer liquid holographic ripple membranes (inspired directly by user reference orb)
      const outerR = size * (0.37 + smoothLevel * 0.025);
      const midR = size * (0.32 + smoothLevel * 0.02);
      const innerRippleR = size * (0.24 + smoothLevel * 0.015);
      const dynamicAmp = 4.2 + smoothLevel * 12.5;

      // Membrane 1 (Outer luminous teal-cyan glass crest)
      drawFluidRing(
        cx,
        cy,
        outerR,
        dynamicAmp,
        0,
        5,
        8,
        "rgba(94, 234, 212, 0.78)",
        "rgba(20, 184, 166, 0.07)",
        2.2,
        18
      );
      // Secondary thin caustic shimmer right along outer crest
      drawFluidRing(
        cx,
        cy,
        outerR - 2.5,
        dynamicAmp * 0.85,
        1.1,
        6,
        9,
        "rgba(186, 230, 253, 0.42)",
        "",
        1.1,
        10
      );

      // Membrane 2 (Mid translucent undulating ring)
      drawFluidRing(
        cx,
        cy,
        midR,
        dynamicAmp * 0.82,
        2.3,
        4,
        7,
        "rgba(56, 189, 248, 0.58)",
        "rgba(14, 116, 144, 0.08)",
        1.6,
        14
      );

      // Membrane 3 (Inner scalloped energy ring surrounding geodesic core)
      drawFluidRing(
        cx,
        cy,
        innerRippleR,
        2.4 + smoothLevel * 4.8,
        4.1,
        9,
        5,
        "rgba(94, 234, 212, 0.34)",
        "rgba(6, 78, 92, 0.14)",
        1.1,
        8
      );

      // 4. Central 3D Rotating Dotted Geodesic Core Sphere
      const coreRadius = size * (0.145 + smoothLevel * 0.014);
      const coreGrad = ctx.createRadialGradient(
        cx - coreRadius * 0.25,
        cy - coreRadius * 0.25,
        2,
        cx,
        cy,
        coreRadius
      );
      coreGrad.addColorStop(0, "rgba(186, 230, 253, 0.22)");
      coreGrad.addColorStop(0.65, "rgba(45, 212, 191, 0.12)");
      coreGrad.addColorStop(1, "rgba(6, 11, 18, 0.35)");
      ctx.fillStyle = coreGrad;
      ctx.beginPath();
      ctx.arc(cx, cy, coreRadius, 0, Math.PI * 2);
      ctx.fill();

      // Core rim contour
      ctx.save();
      ctx.strokeStyle = "rgba(125, 211, 252, 0.55)";
      ctx.shadowColor = "rgba(94, 234, 212, 0.85)";
      ctx.shadowBlur = 12;
      ctx.lineWidth = 1.4;
      ctx.beginPath();
      ctx.arc(cx, cy, coreRadius, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();

      // Project & render rotating dotted 3D sphere mesh
      const rotY = time * 0.65;
      const rotX = Math.sin(time * 0.35) * 0.32;
      const cosY = Math.cos(rotY);
      const sinY = Math.sin(rotY);
      const cosX = Math.cos(rotX);
      const sinX = Math.sin(rotX);

      for (const pt of spherePts) {
        const x1 = pt.x * cosY - pt.z * sinY;
        const z1 = pt.x * sinY + pt.z * cosY;
        const y2 = pt.y * cosX - z1 * sinX;
        const z2 = pt.y * sinX + z1 * cosX;

        const depth = (z2 + 1.2) / 2.2; // ~0.09..1.0
        const px = cx + x1 * coreRadius * 0.92;
        const py = cy + y2 * coreRadius * 0.92;
        const dotR = 0.7 + depth * 1.15;
        const alpha = 0.12 + depth * 0.72;

        ctx.fillStyle = `rgba(186, 230, 253, ${alpha})`;
        ctx.beginPath();
        ctx.arc(px, py, dotR, 0, Math.PI * 2);
        ctx.fill();
      }

      rafId = requestAnimationFrame(render);
    };

    rafId = requestAnimationFrame(render);
    return () => cancelAnimationFrame(rafId);
  }, [size]);

  return (
    <button
      type="button"
      onClick={onClick}
      aria-label="Orbe holográfico do J.A.R.V.I.S"
      className="relative flex items-center justify-center rounded-full focus:outline-none cursor-pointer transition-transform duration-300 hover:scale-[1.02] active:scale-[0.98]"
      style={{ width: size, height: size }}
    >
      <canvas
        ref={canvasRef}
        style={{ width: size, height: size }}
        className="block rounded-full"
      />
    </button>
  );
}
