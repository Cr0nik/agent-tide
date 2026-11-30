export interface ChatColorSpec {
  id: string;
  label: string;
  dotClass: string;
  swatchHex: string;
  rowTintClass: string;
  activeBorderClass: string;
  barClass: string;
}

export const CHAT_COLORS: ChatColorSpec[] = [
  {
    id: "",
    label: "Padrão",
    dotClass: "bg-slate-500",
    swatchHex: "#475569",
    rowTintClass: "",
    activeBorderClass: "border-tide-light/20",
    barClass: "bg-transparent",
  },
  {
    id: "sky",
    label: "Azul Maré",
    dotClass: "bg-sky-400",
    swatchHex: "#38BDF8",
    rowTintClass: "bg-sky-500/[0.06] hover:bg-sky-500/[0.11]",
    activeBorderClass: "border-sky-400/40 bg-sky-500/[0.13]",
    barClass: "bg-sky-400",
  },
  {
    id: "teal",
    label: "Água-marinha",
    dotClass: "bg-teal-300",
    swatchHex: "#5EEAD4",
    rowTintClass: "bg-teal-400/[0.06] hover:bg-teal-400/[0.11]",
    activeBorderClass: "border-teal-300/40 bg-teal-400/[0.13]",
    barClass: "bg-teal-300",
  },
  {
    id: "violet",
    label: "Violeta",
    dotClass: "bg-violet-400",
    swatchHex: "#A78BFA",
    rowTintClass: "bg-violet-500/[0.07] hover:bg-violet-500/[0.12]",
    activeBorderClass: "border-violet-400/45 bg-violet-500/[0.14]",
    barClass: "bg-violet-400",
  },
  {
    id: "amber",
    label: "Âmbar",
    dotClass: "bg-amber-300",
    swatchHex: "#FCD34D",
    rowTintClass: "bg-amber-400/[0.06] hover:bg-amber-400/[0.11]",
    activeBorderClass: "border-amber-300/40 bg-amber-400/[0.13]",
    barClass: "bg-amber-300",
  },
  {
    id: "rose",
    label: "Coral",
    dotClass: "bg-rose-400",
    swatchHex: "#FB7185",
    rowTintClass: "bg-rose-500/[0.07] hover:bg-rose-500/[0.12]",
    activeBorderClass: "border-rose-400/45 bg-rose-500/[0.14]",
    barClass: "bg-rose-400",
  },
  {
    id: "emerald",
    label: "Esmeralda",
    dotClass: "bg-emerald-400",
    swatchHex: "#34D399",
    rowTintClass: "bg-emerald-500/[0.06] hover:bg-emerald-500/[0.11]",
    activeBorderClass: "border-emerald-400/40 bg-emerald-500/[0.13]",
    barClass: "bg-emerald-400",
  },
];

export function getChatColorSpec(colorId?: string): ChatColorSpec {
  const clean = (colorId ?? "").trim().toLowerCase();
  return CHAT_COLORS.find((c) => c.id === clean) ?? CHAT_COLORS[0];
}
