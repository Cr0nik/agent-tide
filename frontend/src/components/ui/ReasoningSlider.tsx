import { useEffect, useId, useRef, useState } from "react";
import { Sparkles } from "lucide-react";
import { effortLabel } from "../../modelOptions";

export function ReasoningSlider({ options, effort, onCommit }: {
  options: string[];
  effort: string;
  onCommit: (effort: string) => Promise<void>;
}) {
  const id = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  const saveVersion = useRef(0);
  const [preview, setPreview] = useState<number | null>(null);
  const index = preview ?? Math.max(0, options.indexOf(effort));
  const max = Math.max(1, options.length - 1);
  const value = options[index] ?? effort;
  const label = effortLabel(value);
  const atTop = index === options.length - 1;

  useEffect(() => {
    const input = inputRef.current;
    if (!input) return;

    // Native change commits the drag on release. React onChange previews each step.
    const save = () => {
      const nextEffort = options[input.valueAsNumber];
      if (nextEffort === undefined) return;
      const version = ++saveVersion.current;
      const clearPreview = () => {
        if (saveVersion.current === version) setPreview(null);
      };
      void onCommit(nextEffort).then(clearPreview, clearPreview);
    };
    input.addEventListener("change", save);
    return () => input.removeEventListener("change", save);
  }, [onCommit, options]);

  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between px-1 text-xs">
        <label htmlFor={id} className="text-slate-400">Esforço de raciocínio</label>
        <span
          className={`inline-flex items-center gap-1 font-semibold ${
            atTop
              ? "text-tide-ready drop-shadow-[0_0_8px_rgba(94,234,212,0.5)]"
              : "text-tide-glacial"
          }`}
        >
          {atTop && <Sparkles aria-hidden="true" className="h-3.5 w-3.5 text-tide-amber" />}
          {label}
        </span>
      </div>
      <div className="relative grid h-8 items-center">
        <div
          aria-hidden="true"
          className={`pointer-events-none absolute inset-x-0 top-1/2 h-5 -translate-y-1/2 overflow-hidden rounded-full border border-tide-light/15 bg-abyss transition-shadow duration-200 ${
            atTop ? "reasoning-slider-track-top" : ""
          }`}
        >
          <div
            className={`reasoning-slider-fill relative h-full rounded-full ${
              atTop ? "reasoning-slider-fill-top" : ""
            }`}
            style={{ width: `${options.length === 1 ? 100 : (index / max) * 100}%` }}
          />
        </div>
        <input
          ref={inputRef}
          id={id}
          type="range"
          className={`reasoning-slider relative z-10 h-8 w-full rounded-full bg-transparent ${
            atTop ? "reasoning-slider-top" : ""
          }`}
          min={0}
          max={max}
          value={index}
          aria-valuetext={label}
          disabled={options.length === 1}
          onChange={(event) => setPreview(event.currentTarget.valueAsNumber)}
          onPointerCancel={() => setPreview(null)}
        />
      </div>
    </div>
  );
}
