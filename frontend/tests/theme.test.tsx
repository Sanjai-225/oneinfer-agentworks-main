import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';

import { categoryColor, withAlpha } from '@/lib/status';
import { THEME_INIT_SCRIPT, THEME_STORAGE_KEY, getTheme } from '@/lib/theme';

function runInitScript() {
  // The inline <head> script, executed the way the browser would before hydration.
  new Function(THEME_INIT_SCRIPT)();
}

afterEach(() => {
  localStorage.clear();
  document.documentElement.removeAttribute('data-theme');
  document.documentElement.style.colorScheme = '';
});

describe('theme (light only)', () => {
  it('the page is always light, also when an older version saved a dark choice', () => {
    localStorage.setItem(THEME_STORAGE_KEY, 'dark');
    runInitScript();
    expect(document.documentElement.getAttribute('data-theme')).toBe('light');
    expect(document.documentElement.style.colorScheme).toBe('light');
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBeNull();
    expect(getTheme()).toBe('light');
  });

  it('the stylesheet defines one light palette and no dark theme', () => {
    const css = readFileSync(resolve(__dirname, '../app/globals.css'), 'utf8');
    expect(css).toContain('color-scheme: light');
    expect(css).not.toContain('color-scheme: dark');
    expect(css).not.toMatch(/data-theme=['"]?(light|dark)/);
  });

  it('category colours are theme variables with a fallback', () => {
    expect(categoryColor('logic_flow')).toBe('var(--cat-logic-flow)');
    expect(categoryColor('nope')).toBe('var(--cat-unknown)');
    expect(categoryColor(undefined)).toBe('var(--cat-unknown)');
    expect(withAlpha('var(--cat-ai)', 15)).toBe('color-mix(in srgb, var(--cat-ai) 15%, transparent)');
  });
});
