import { memo, useEffect, useRef, type MutableRefObject } from "react";

export type JarvisOrbState = "idle" | "listening" | "thinking" | "speaking";

interface JarvisOrbCanvasProps {
  state: JarvisOrbState;
  audioLevel?: number; // 0..1 static/fallback amplitude
  audioLevelRef?: MutableRefObject<number>; // zero-rerender live amplitude from mic or Jarvis voice
  size?: number;
  paused?: boolean;
  staticFrame?: boolean;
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
  tier: number;
}

const TWO_PI = Math.PI * 2;
const DUST_TIER_ALPHAS = [0.22, 0.38, 0.56];
const DEPTH_BUCKET_COUNT = 5;
const DEPTH_BUCKET_ALPHAS = [0.18, 0.32, 0.48, 0.66, 0.84];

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
    const alpha = Math.random() * 0.45 + 0.15;
    const tier = alpha < 0.3 ? 0 : alpha < 0.45 ? 1 : 2;
    list.push({
      angle: (TWO_PI * i) / count + Math.random() * 0.5,
      radius: 0.32 + Math.random() * 0.17,
      speed: (Math.random() * 0.18 + 0.05) * (i % 2 === 0 ? 1 : -1),
      size: Math.random() * 1.4 + 0.6,
      alpha,
      drift: Math.random() * TWO_PI,
      tier,
    });
  }
  return list;
}

function createRadialSprite(
  diameterPx: number,
  innerOffsetRatio: number,
  innerRRatio: number,
  stops: Array<[number, string]>
): HTMLCanvasElement {
  const off = document.createElement("canvas");
  off.width = diameterPx;
  off.height = diameterPx;
  const octx = off.getContext("2d");
  if (!octx) return off;
  const half = diameterPx / 2;
  const grad = octx.createRadialGradient(
    half + half * innerOffsetRatio,
    half + half * innerOffsetRatio,
    half * innerRRatio,
    half,
    half,
    half
  );
  for (const [stop, color] of stops) {
    grad.addColorStop(stop, color);
  }
  octx.fillStyle = grad;
  octx.beginPath();
  octx.arc(half, half, half, 0, TWO_PI);
  octx.fill();
  return off;
}

export const JarvisOrbCanvas = memo(function JarvisOrbCanvas({
  state,
  audioLevel = 0,
  audioLevelRef,
  size = 340,
  paused = false,
  staticFrame = false,
  onClick,
}: JarvisOrbCanvasProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const stateRef = useRef<JarvisOrbState>(state);
  const levelRef = useRef<number>(audioLevel);
  const externalLevelRef = useRef<MutableRefObject<number> | undefined>(audioLevelRef);
  const pausedRef = useRef<boolean>(paused);
  const syncLoopRef = useRef<(() => void) | null>(null);

  stateRef.current = state;
  levelRef.current = audioLevel;
  externalLevelRef.current = audioLevelRef;
  pausedRef.current = paused;

  useEffect(() => {
    pausedRef.current = paused;
    syncLoopRef.current?.();
  }, [paused]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d", { alpha: true });
    if (!ctx) return;

    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(size * dpr);
    canvas.height = Math.round(size * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.lineJoin = "round";
    ctx.lineCap = "round";

    // Scale vertex resolution cleanly with physical canvas size (visibly identical, far fewer ops on small orbs)
    const ringSteps = size >= 200 ? 128 : size >= 80 ? 84 : 48;
    const sphereCount = size >= 200 ? 160 : size >= 80 ? 96 : 48;
    const particleCount = size >= 200 ? 44 : size >= 80 ? 28 : 14;

    const spherePts = buildFibonacciSphere(sphereCount);
    const particles = buildAmbientParticles(particleCount);

    // Precompute unit-circle angles once (eliminates redundant cos/sin per vertex every frame)
    const thetas = new Float32Array(ringSteps);
    const cosTheta = new Float32Array(ringSteps);
    const sinTheta = new Float32Array(ringSteps);
    for (let i = 0; i < ringSteps; i++) {
      const th = (i / ringSteps) * TWO_PI;
      thetas[i] = th;
      cosTheta[i] = Math.cos(th);
      sinTheta[i] = Math.sin(th);
    }

    // Pre-allocate scratch buffers for batched sphere dots (zero GC per frame)
    const bucketX: Float32Array[] = [];
    const bucketY: Float32Array[] = [];
    const bucketR: Float32Array[] = [];
    const bucketLen = new Int32Array(DEPTH_BUCKET_COUNT);
    for (let b = 0; b < DEPTH_BUCKET_COUNT; b++) {
      bucketX.push(new Float32Array(sphereCount));
      bucketY.push(new Float32Array(sphereCount));
      bucketR.push(new Float32Array(sphereCount));
    }

    // Pre-render static radial glow sprites once per size (zero createRadialGradient per frame)
    const spritePx = Math.max(64, Math.min(384, Math.round(size * dpr)));
    const haloNormalSprite = createRadialSprite(spritePx, 0, 0.09, [
      [0, "rgba(94, 234, 212, 0.24)"],
      [0.45, "rgba(45, 212, 191, 0.12)"],
      [0.78, "rgba(56, 189, 248, 0.05)"],
      [1, "rgba(6, 11, 18, 0)"],
    ]);
    const haloThinkingSprite = createRadialSprite(spritePx, 0, 0.09, [
      [0, "rgba(186, 230, 253, 0.22)"],
      [0.42, "rgba(56, 189, 248, 0.13)"],
      [0.76, "rgba(20, 184, 166, 0.06)"],
      [1, "rgba(6, 11, 18, 0)"],
    ]);
    const coreSpritePx = Math.max(48, Math.min(192, Math.round(size * 0.38 * dpr)));
    const coreSprite = createRadialSprite(coreSpritePx, -0.25, 0.04, [
      [0, "rgba(186, 230, 253, 0.24)"],
      [0.65, "rgba(45, 212, 191, 0.12)"],
      [1, "rgba(6, 11, 18, 0.35)"],
    ]);

    let rafId = 0;
    let time = 0;
    let smoothLevel = 0;
    let lastTs = 0;
    let isVisible = true;
    let isTabVisible = document.visibilityState !== "hidden";
    let disposed = false;

    const shouldRun = () => !disposed && !pausedRef.current && isVisible && isTabVisible;

    /**
     * Multi-pass additive luminous ring stroke — reproduces rich holographic neon bloom
     * with ZERO ctx.shadowBlur offscreen blur passes (~10-20x faster in Canvas 2D).
     */
    const drawFluidRing = (
      cx: number,
      cy: number,
      baseRadius: number,
      amp: number,
      phaseOffset: number,
      freqA: number,
      freqB: number,
      strokeColor: string,
      outerGlowColor: string,
      midGlowColor: string,
      fillColor: string,
      lineWidth: number,
      glowSpread: number
    ) => {
      const tA = time * 1.7 + phaseOffset;
      const tB = -time * 1.25 + phaseOffset * 1.4;
      const tC = time * 2.4;
      const freqC = freqA + 3;
      const ampB = amp * 0.58;
      const ampC = amp * 0.25;

      ctx.beginPath();
      for (let i = 0; i < ringSteps; i++) {
        const th = thetas[i];
        const wave =
          Math.sin(th * freqA + tA) * amp +
          Math.cos(th * freqB + tB) * ampB +
          Math.sin(th * freqC + tC) * ampC;
        const r = baseRadius + wave;
        const px = cx + cosTheta[i] * r;
        const py = cy + sinTheta[i] * r;
        if (i === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      }
      ctx.closePath();

      if (fillColor) {
        ctx.fillStyle = fillColor;
        ctx.fill();
      }

      if (glowSpread > 0) {
        ctx.globalCompositeOperation = "lighter";
        ctx.strokeStyle = outerGlowColor;
        ctx.lineWidth = lineWidth + glowSpread * 0.58;
        ctx.stroke();

        ctx.strokeStyle = midGlowColor;
        ctx.lineWidth = lineWidth + glowSpread * 0.22;
        ctx.stroke();
        ctx.globalCompositeOperation = "source-over";
      }

      ctx.strokeStyle = strokeColor;
      ctx.lineWidth = lineWidth;
      ctx.stroke();
    };

    const render = (now: number) => {
      rafId = 0;
      if (!staticFrame && !shouldRun()) return;

      const dt = lastTs > 0 ? Math.min(0.05, Math.max(0.001, (now - lastTs) / 1000)) : 0.016;
      lastTs = now;
      const dtNorm = dt / 0.016;

      const curState = stateRef.current;
      const liveVal = externalLevelRef.current
        ? externalLevelRef.current.current
        : levelRef.current;
      const rawLevel = Math.max(0, Math.min(1, liveVal));
      const targetLevel =
        curState === "thinking"
          ? 0.34 + Math.sin(time * 2.8) * 0.14
          : curState === "idle"
          ? 0.08
          : Math.max(curState === "speaking" ? 0.18 : 0.08, rawLevel);

      smoothLevel += (targetLevel - smoothLevel) * Math.min(1, 0.14 * dtNorm);

      const speedMul =
        curState === "thinking" ? 1.55 : curState === "speaking" ? 1.35 : 0.85;
      time += dt * speedMul;

      const cx = size / 2;
      const cy = size / 2;
      ctx.clearRect(0, 0, size, size);

      // 1. Deep volumetric cyan/teal ambient halo (blitted from cached offscreen sprite)
      const haloR = size * (0.44 + smoothLevel * 0.04);
      ctx.drawImage(
        curState === "thinking" ? haloThinkingSprite : haloNormalSprite,
        cx - haloR,
        cy - haloR,
        haloR * 2,
        haloR * 2
      );

      // 2. Ambient orbiting holographic dust motes (batched into 3 alpha passes)
      const dustStep = 0.012 * dtNorm;
      const dustAlphaScale = 0.65 + smoothLevel * 0.5;
      ctx.fillStyle = "rgb(186, 230, 253)";
      for (let tier = 0; tier < 3; tier++) {
        ctx.globalAlpha = Math.min(1, DUST_TIER_ALPHAS[tier] * dustAlphaScale);
        ctx.beginPath();
        for (let i = 0; i < particleCount; i++) {
          const p = particles[i];
          if (tier === 0) {
            p.angle += p.speed * dustStep;
          }
          if (p.tier !== tier) continue;
          const rad = size * p.radius + Math.sin(time * 1.1 + p.drift) * 6;
          const px = cx + Math.cos(p.angle) * rad;
          const py = cy + Math.sin(p.angle) * rad;
          ctx.moveTo(px + p.size, py);
          ctx.arc(px, py, p.size, 0, TWO_PI);
        }
        ctx.fill();
      }
      ctx.globalAlpha = 1;

      // 3. Outer liquid holographic ripple membranes (zero shadowBlur, multi-pass additive bloom)
      const glowScale = Math.min(1, Math.max(0.35, size / 260));
      const outerR = size * (0.37 + smoothLevel * 0.025);
      const midR = size * (0.32 + smoothLevel * 0.02);
      const innerRippleR = size * (0.24 + smoothLevel * 0.015);
      const rippleScale = Math.min(1, size / 240 + 0.25) * (staticFrame ? 0.35 : 1);
      const dynamicAmp = (4.2 + smoothLevel * 12.5) * rippleScale;

      // Membrane 1 (Outer luminous teal-cyan glass crest)
      drawFluidRing(
        cx,
        cy,
        outerR,
        dynamicAmp,
        0,
        5,
        8,
        "rgba(94, 234, 212, 0.80)",
        "rgba(45, 212, 191, 0.11)",
        "rgba(94, 234, 212, 0.24)",
        "rgba(20, 184, 166, 0.07)",
        Math.max(1.2, 2.1 * glowScale),
        14 * glowScale
      );
      // Secondary thin caustic shimmer right along outer crest
      drawFluidRing(
        cx,
        cy,
        outerR - 2.5 * glowScale,
        dynamicAmp * 0.85,
        1.1,
        6,
        9,
        "rgba(186, 230, 253, 0.44)",
        "rgba(186, 230, 253, 0.07)",
        "rgba(186, 230, 253, 0.16)",
        "",
        Math.max(0.8, 1.1 * glowScale),
        7 * glowScale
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
        "rgba(56, 189, 248, 0.60)",
        "rgba(56, 189, 248, 0.09)",
        "rgba(56, 189, 248, 0.20)",
        "rgba(14, 116, 144, 0.08)",
        Math.max(1.0, 1.6 * glowScale),
        10 * glowScale
      );

      // Membrane 3 (Inner scalloped energy ring surrounding geodesic core)
      drawFluidRing(
        cx,
        cy,
        innerRippleR,
        (2.4 + smoothLevel * 4.8) * rippleScale,
        4.1,
        9,
        5,
        "rgba(94, 234, 212, 0.36)",
        "rgba(94, 234, 212, 0.06)",
        "rgba(94, 234, 212, 0.14)",
        "rgba(6, 78, 92, 0.14)",
        Math.max(0.8, 1.1 * glowScale),
        6 * glowScale
      );

      // 4. Central 3D Rotating Dotted Geodesic Core Sphere (blitted from cached sprite)
      const coreRadius = size * (0.145 + smoothLevel * 0.014);
      ctx.drawImage(
        coreSprite,
        cx - coreRadius,
        cy - coreRadius,
        coreRadius * 2,
        coreRadius * 2
      );

      // Core rim contour (additive bloom, zero shadowBlur)
      ctx.beginPath();
      ctx.arc(cx, cy, coreRadius, 0, TWO_PI);
      ctx.globalCompositeOperation = "lighter";
      ctx.strokeStyle = "rgba(94, 234, 212, 0.13)";
      ctx.lineWidth = 7.5 * glowScale;
      ctx.stroke();
      ctx.strokeStyle = "rgba(94, 234, 212, 0.28)";
      ctx.lineWidth = 3.2 * glowScale;
      ctx.stroke();
      ctx.globalCompositeOperation = "source-over";
      ctx.strokeStyle = "rgba(125, 211, 252, 0.58)";
      ctx.lineWidth = Math.max(0.9, 1.4 * glowScale);
      ctx.stroke();

      // Project & batch rotating dotted 3D sphere mesh into 5 depth passes
      const rotY = time * 0.65;
      const rotX = Math.sin(time * 0.35) * 0.32;
      const cosY = Math.cos(rotY);
      const sinY = Math.sin(rotY);
      const cosX = Math.cos(rotX);
      const sinX = Math.sin(rotX);
      const meshR = coreRadius * 0.92;

      bucketLen.fill(0);
      for (let i = 0; i < sphereCount; i++) {
        const pt = spherePts[i];
        const x1 = pt.x * cosY - pt.z * sinY;
        const z1 = pt.x * sinY + pt.z * cosY;
        const y2 = pt.y * cosX - z1 * sinX;
        const z2 = pt.y * sinX + z1 * cosX;

        const depth = (z2 + 1.2) / 2.2;
        const b = Math.min(DEPTH_BUCKET_COUNT - 1, Math.max(0, Math.floor(depth * DEPTH_BUCKET_COUNT)));
        const idx = bucketLen[b]++;
        bucketX[b][idx] = cx + x1 * meshR;
        bucketY[b][idx] = cy + y2 * meshR;
        bucketR[b][idx] = 0.7 + depth * 1.15;
      }

      ctx.fillStyle = "rgb(186, 230, 253)";
      for (let b = 0; b < DEPTH_BUCKET_COUNT; b++) {
        const count = bucketLen[b];
        if (count === 0) continue;
        const xs = bucketX[b];
        const ys = bucketY[b];
        const rs = bucketR[b];
        ctx.globalAlpha = DEPTH_BUCKET_ALPHAS[b];
        ctx.beginPath();
        for (let j = 0; j < count; j++) {
          const x = xs[j];
          const y = ys[j];
          const r = rs[j];
          ctx.moveTo(x + r, y);
          ctx.arc(x, y, r, 0, TWO_PI);
        }
        ctx.fill();
      }
      ctx.globalAlpha = 1;

      if (!staticFrame && shouldRun()) {
        rafId = requestAnimationFrame(render);
      }
    };

    if (staticFrame) {
      render(0);
      return;
    }

    const kick = () => {
      if (shouldRun() && !rafId) {
        lastTs = 0;
        rafId = requestAnimationFrame(render);
      }
    };

    const stopLoop = () => {
      if (rafId) {
        cancelAnimationFrame(rafId);
        rafId = 0;
      }
    };

    const syncLoop = () => {
      if (shouldRun()) kick();
      else stopLoop();
    };
    syncLoopRef.current = syncLoop;

    const onVisibility = () => {
      isTabVisible = document.visibilityState !== "hidden";
      syncLoop();
    };
    document.addEventListener("visibilitychange", onVisibility);

    let observer: IntersectionObserver | null = null;
    if (typeof IntersectionObserver !== "undefined") {
      observer = new IntersectionObserver(
        (entries) => {
          const entry = entries[0];
          isVisible = entry ? entry.isIntersecting : true;
          syncLoop();
        },
        { threshold: 0.01 }
      );
      observer.observe(canvas);
    }

    syncLoop();

    return () => {
      disposed = true;
      syncLoopRef.current = null;
      stopLoop();
      document.removeEventListener("visibilitychange", onVisibility);
      observer?.disconnect();
    };
  }, [size, staticFrame]);

  const canvas = (
    <canvas
      ref={canvasRef}
      style={{ width: size, height: size }}
      className="block rounded-full"
    />
  );

  if (staticFrame) return canvas;

  return (
    <button
      type="button"
      onClick={onClick}
      aria-label="Orbe holográfico do J.A.R.V.I.S"
      className="relative flex items-center justify-center rounded-full focus:outline-none cursor-pointer transition-transform duration-300 hover:scale-[1.02] active:scale-[0.98]"
      style={{ width: size, height: size, contain: "layout style paint" }}
    >
      {canvas}
    </button>
  );
});
