'use client';

export { THEME_INIT_SCRIPT, THEME_STORAGE_KEY } from '@/lib/themeScript';

/** AgentWorks has one theme, light, everywhere (stand-alone site and inside the OneInfer console). */
export type Theme = 'light';

export const THEME: Theme = 'light';

export function getTheme(): Theme {
  return THEME;
}

/** Kept for callers that read the theme; always light. */
export function useTheme(): Theme {
  return THEME;
}
