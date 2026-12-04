/*
 * Where AgentWorks is running: on its own Next.js site, or inside the OneInfer console as the <agentworks-app>
 * element (widget/). Shared components never import next/* routing; they navigate, theme and toggle page-level
 * classes through this module, and each host fills it in:
 *   - the Next.js site: components/NextNavigation.tsx (router.push) and document.documentElement;
 *   - the console: widget/WidgetApp.tsx (the console's router, under /console/agentworks) and the element's own root.
 */

export type Navigator = {
  /** The URL to show in a link for an app path such as "/workflows/wf_1". */
  href(path: string): string;
  /** Go to an app path. */
  push(path: string): void;
  /** Change the address bar to an app path without leaving the current screen (a new workflow got its id). */
  replaceUrl(path: string): void;
};

const pageNavigator: Navigator = {
  href: (path) => path,
  push: (path) => window.location.assign(path),
  replaceUrl: (path) => window.history.replaceState(null, '', path),
};

let currentNavigator: Navigator = pageNavigator;
let appRoot: HTMLElement | null = null;
let embedded = false;

/** Called by a host when it starts (and with no arguments when it stops). */
export function setHost(host: { navigator?: Navigator; root?: HTMLElement; embedded?: boolean } = {}): void {
  currentNavigator = host.navigator ?? pageNavigator;
  appRoot = host.root ?? null;
  embedded = host.embedded ?? false;
}

export function nav(): Navigator {
  return currentNavigator;
}

/** The element that carries data-theme and page-level state classes: the page itself, or the console element. */
export function getAppRoot(): HTMLElement | null {
  if (appRoot) return appRoot;
  return typeof document === 'undefined' ? null : document.documentElement;
}

/** Inside the OneInfer console: the console owns sign-in and sign-out. */
export function isEmbedded(): boolean {
  return embedded;
}
