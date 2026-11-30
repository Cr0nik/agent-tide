import { motion } from "framer-motion";

interface ToggleSwitchProps {
  checked: boolean;
  onChange: (next: boolean) => void;
  ariaLabel: string;
  size?: "sm" | "md";
  accent?: "blue" | "amber";
}

export function ToggleSwitch({
  checked,
  onChange,
  ariaLabel,
  size = "md",
  accent = "blue",
}: ToggleSwitchProps) {
  const dims =
    size === "sm"
      ? { track: "h-5 w-9", thumb: "h-3.5 w-3.5", translate: 16 }
      : { track: "h-6 w-11", thumb: "h-4 w-4", translate: 20 };

  const activeTrack =
    accent === "amber"
      ? "bg-tide-amber/80 border-tide-amber"
      : "bg-tide-action border-tide-light/60 shadow-[0_0_12px_rgba(56,189,248,0.4)]";

  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={ariaLabel}
      onClick={() => onChange(!checked)}
      className={`relative inline-flex shrink-0 cursor-pointer items-center rounded-full border p-0.5 transition-colors duration-200 ${
        dims.track
      } ${checked ? activeTrack : "bg-abyss border-tide-light/20 hover:border-tide-light/35"}`}
    >
      <motion.span
        animate={{ x: checked ? dims.translate : 0 }}
        transition={{ type: "spring", stiffness: 360, damping: 28 }}
        className={`block rounded-full bg-white shadow-sm ${dims.thumb}`}
      />
    </button>
  );
}
