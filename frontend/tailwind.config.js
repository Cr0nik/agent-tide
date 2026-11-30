/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        abyss: "#060B12",
        surface: "#0C1420",
        elevated: "#121E2F",
        tide: {
          light: "#7DD3FC",
          glacial: "#BAE6FD",
          action: "#38BDF8",
          ready: "#5EEAD4",
          cooldown: "#94A3B8",
          amber: "#FCD34D",
        },
      },
      fontFamily: {
        sans: ['"Plus Jakarta Sans"', "Inter", "system-ui", "sans-serif"],
        mono: ['"JetBrains Mono"', "ui-monospace", "SFMono-Regular", "monospace"],
      },
      boxShadow: {
        tideGlow: "0 0 28px -6px rgba(56, 189, 248, 0.35)",
        amberGlow: "0 0 28px -6px rgba(252, 211, 77, 0.32)",
      },
      opacity: {
        12: "0.12",
        18: "0.18",
        28: "0.28",
        82: "0.82",
        98: "0.98",
      },
    },
  },
  plugins: [],
};
