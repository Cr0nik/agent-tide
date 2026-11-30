import { memo, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";

interface TooltipProps {
  text: string;
  children: React.ReactNode;
  placement?: "top" | "bottom";
}

export const Tooltip = memo(function Tooltip({ text, children, placement = "top" }: TooltipProps) {
  const [visible, setVisible] = useState(false);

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
        {visible && (
          <motion.div
            role="tooltip"
            initial={{ opacity: 0, y: placement === "top" ? 4 : -4 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.12 }}
            className={`pointer-events-none absolute left-1/2 z-50 w-60 -translate-x-1/2 rounded-xl border border-tide-light/20 bg-[#0D1726]/98 px-3 py-2 text-[11px] leading-relaxed text-slate-200 shadow-[inset_0_1px_0_rgba(186,230,253,0.07),0_18px_40px_-10px_rgba(0,0,0,0.85)] ${
              placement === "top" ? "bottom-full mb-2.5" : "top-full mt-2.5"
            }`}
          >
            {text}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
});
