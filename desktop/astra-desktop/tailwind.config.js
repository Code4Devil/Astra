/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        void: "#05080f",
        abyss: "#080e18",
        astra: {
          50: "#ecfeff",
          100: "#cffafe",
          200: "#a5f3fc",
          300: "#67e8f9",
          400: "#22d3ee",
          500: "#06b6d4",
          600: "#0891b2",
          700: "#0e7490",
        },
        nova: "#a78bfa",
      },
      fontFamily: {
        ui: [
          "Inter",
          "SF Pro Text",
          "Segoe UI Variable",
          "Segoe UI",
          "Ubuntu",
          "Cantarell",
          "system-ui",
          "sans-serif",
        ],
        mono: ["JetBrains Mono", "SFMono-Regular", "Cascadia Code", "monospace"],
      },
      boxShadow: {
        glass: "0 24px 60px -20px rgba(0, 0, 0, 0.85), 0 0 0 1px rgba(103, 232, 249, 0.14)",
        halo: "0 0 42px -6px rgba(34, 211, 238, 0.45)",
      },
      keyframes: {
        "fade-up": {
          "0%": { opacity: "0", transform: "translateY(6px) scale(0.985)" },
          "100%": { opacity: "1", transform: "translateY(0) scale(1)" },
        },
        "fade-in": {
          "0%": { opacity: "0" },
          "100%": { opacity: "1" },
        },
        "pulse-soft": {
          "0%, 100%": { opacity: "0.45" },
          "50%": { opacity: "1" },
        },
        shimmer: {
          "0%": { backgroundPosition: "-200% 0" },
          "100%": { backgroundPosition: "200% 0" },
        },
      },
      animation: {
        "fade-up": "fade-up 180ms cubic-bezier(0.2, 0.8, 0.2, 1)",
        "fade-in": "fade-in 160ms ease-out",
        "pulse-soft": "pulse-soft 2.4s ease-in-out infinite",
        shimmer: "shimmer 2.2s linear infinite",
      },
    },
  },
  plugins: [],
};
