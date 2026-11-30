import { memo, useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { Check, ChevronDown } from "lucide-react";

export interface SelectMenuOption {
  value: string;
  label: string;
  sublabel?: string;
  dotColor?: "ready" | "amber" | "slate" | "blue";
  badge?: string;
}

interface SelectMenuProps {
  value: string;
  options: SelectMenuOption[];
  onChange: (value: string) => void;
  ariaLabel: string;
  placement?: "top" | "bottom";
  align?: "left" | "right";
  compact?: boolean;
  prefixIcon?: React.ReactNode;
  menuWidthClass?: string;
}

const DOT_STYLES: Record<NonNullable<SelectMenuOption["dotColor"]>, string> = {
  ready: "bg-tide-ready shadow-[0_0_6px_rgba(94,234,212,0.6)]",
  amber: "bg-tide-amber",
  slate: "bg-slate-500",
  blue: "bg-tide-action shadow-[0_0_6px_rgba(56,189,248,0.6)]",
};

export const SelectMenu = memo(function SelectMenu({
  value,
  options,
  onChange,
  ariaLabel,
  placement = "bottom",
  align = "left",
  compact = false,
  prefixIcon,
  menuWidthClass = "min-w-[210px]",
}: SelectMenuProps) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);

  const selected = options.find((o) => o.value === value) ?? options[0];

  useEffect(() => {
    if (!open) return;
    const onPointer = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <div ref={rootRef} className="relative inline-block">
      <button
        type="button"
        aria-label={ariaLabel}
        aria-haspopup="listbox"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className={`inline-flex items-center justify-between gap-2 rounded-xl border transition-colors select-none ${
          open
            ? "border-tide-action/50 bg-elevated text-slate-50 shadow-tideGlow"
            : "border-tide-light/12 bg-elevated/70 text-slate-200 hover:border-tide-light/25 hover:bg-elevated"
        } ${compact ? "px-2.5 py-1.5 text-xs" : "px-3 py-2 text-xs"}`}
      >
        <span className="inline-flex items-center gap-2 min-w-0">
          {prefixIcon}
          {selected?.dotColor && (
            <span className={`h-2 w-2 shrink-0 rounded-full ${DOT_STYLES[selected.dotColor]}`} />
          )}
          <span className="truncate font-medium">{selected?.label ?? value}</span>
        </span>
        <ChevronDown
          className={`h-3.5 w-3.5 shrink-0 text-slate-400 transition-transform duration-150 ${
            open ? "rotate-180 text-tide-light" : ""
          }`}
        />
      </button>

      <AnimatePresence>
        {open && (
          <motion.div
            role="listbox"
            aria-label={ariaLabel}
            initial={{ opacity: 0, y: placement === "top" ? 6 : -6, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: placement === "top" ? 4 : -4, scale: 0.98 }}
            transition={{ duration: 0.14, ease: "easeOut" }}
            className={`absolute z-50 ${menuWidthClass} max-h-72 overflow-y-auto rounded-2xl border border-tide-light/18 bg-[#0D1726]/98 p-1.5 shadow-[inset_0_1px_0_rgba(186,230,253,0.07),0_18px_48px_-12px_rgba(0,0,0,0.85)] ${
              placement === "top" ? "bottom-full mb-2" : "top-full mt-2"
            } ${align === "right" ? "right-0" : "left-0"}`}
          >
            {options.map((opt) => {
              const isSelected = opt.value === value;
              return (
                <button
                  key={opt.value}
                  type="button"
                  role="option"
                  aria-selected={isSelected}
                  onClick={() => {
                    onChange(opt.value);
                    setOpen(false);
                  }}
                  className={`flex w-full items-center justify-between gap-3 rounded-xl px-3 py-2 text-left transition-colors ${
                    isSelected
                      ? "bg-tide-action/18 text-slate-50"
                      : "text-slate-300 hover:bg-elevated/90 hover:text-slate-100"
                  }`}
                >
                  <div className="flex items-center gap-2.5 min-w-0">
                    {opt.dotColor && (
                      <span
                        className={`h-2 w-2 shrink-0 rounded-full ${DOT_STYLES[opt.dotColor]}`}
                      />
                    )}
                    <div className="min-w-0">
                      <div className="text-xs font-medium truncate">{opt.label}</div>
                      {opt.sublabel && (
                        <div className="text-[10px] text-slate-400 truncate mt-0.5">
                          {opt.sublabel}
                        </div>
                      )}
                    </div>
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0">
                    {opt.badge && (
                      <span className="rounded-md bg-abyss/80 px-1.5 py-0.5 font-mono text-[10px] text-slate-400 border border-tide-light/10">
                        {opt.badge}
                      </span>
                    )}
                    {isSelected && <Check className="h-3.5 w-3.5 text-tide-light" />}
                  </div>
                </button>
              );
            })}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
});
