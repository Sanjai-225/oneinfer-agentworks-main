import type { Config } from "tailwindcss";

/** A Tailwind colour backed by an RGB-triplet CSS variable, so `/alpha` modifiers keep working. */
const themed = (name: string) => `rgb(var(--${name}) / <alpha-value>)`;
/** Pale accent shades used as text; each theme in globals.css supplies the actual value. */
const shades = (hue: string, steps: number[]) =>
  Object.fromEntries(steps.map((step) => [step, themed(`tw-${hue}-${step}`)]));

const config: Config = {
  content: [
    "./pages/**/*.{js,ts,jsx,tsx,mdx}",
    "./components/**/*.{js,ts,jsx,tsx,mdx}",
    "./app/**/*.{js,ts,jsx,tsx,mdx}",
    "./widget/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  darkMode: "class",
  theme: {
    extend: {
      colors: {
        background: "var(--background)",
        foreground: "var(--foreground)",
        obsidian: "#07080C",
        elevated: "#0D0F17",
        /** Neutral overlay: white in the dark theme, slate in the light theme. */
        tint: themed("tint"),
        // The accent: indigo and violet resolve to the logo teal in both themes (globals.css).
        indigo: shades("indigo", [200, 300, 400, 500, 600]),
        violet: shades("violet", [200, 300, 400, 500, 600]),
        fuchsia: shades("fuchsia", [500]),
        rose: shades("rose", [300, 400]),
        amber: shades("amber", [300, 400]),
        emerald: shades("emerald", [300, 400]),
        cyan: shades("cyan", [300, 400]),
      },
      fontFamily: {
        sans: ["Inter", "ui-sans-serif", "system-ui", "sans-serif"],
        mono: ["JetBrains Mono", "ui-monospace", "SFMono-Regular", "Menlo", "monospace"],
      },
    },
  },
  plugins: [],
};

export default config;
