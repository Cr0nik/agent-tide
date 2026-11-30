import { memo, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";

interface TooltipProps {
  text: string;
  children: React.ReactNode;
  placement?: "top" | "bottom";
  align?: "center" | "left" | "right";
  disabled?: boolean;
}

export const Tooltip = memo(function Tooltip({
  text,
  children,
  placement = "top",
  align = "center",
  disabled = false,
}: TooltipProps) {
  const [visible, setVisible] = useState(false);

  const alignClass =
    align === "left"
      ? "left-0"
      : align === "right"
      ? "right-0"
      : "left-1/2 -translate-x-1/2";

  return (
    <div
      className="relative inline-flex"
      onMouseEnter={() => setVisible(true)}
      onMouseLeave={() => setVisible(false)}
      onFocus={() => setVisible(true)}
      onBlur={() => setVisible(false)}
    >
      {children}
      <AnimatePresence>
        {visible && !disabled && (
          <motion.div
            role="tooltip"
            initial={{ opacity: 0, y: placement === "top" ? 4 : -4 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.12 }}
            className={`pointer-events-none absolute ${alignClass} z-[70] w-max max-w-[240px] whitespace-normal rounded-xl border border-tide-light/20 bg-[#0B1524] px-3 py-2 text-[11px] leading-relaxed text-slate-200 shadow-[inset_0_1px_0_rgba(186,230,253,0.08),0_18px_40px_-8px_rgba(0,0,0,0.92)] ${
              placement === "top" ? "bottom-full mb-2" : "top-full mt-2"
            }`}
          >
            {text}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
});
