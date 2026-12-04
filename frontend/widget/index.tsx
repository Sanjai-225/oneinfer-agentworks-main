/*
 * <agentworks-app>: AgentWorks inside the OneInfer console, without an iframe.
 *
 * Built by `npm run build:widget` into public/widget/agentworks.js and served by the AgentWorks site. The console
 * loads that script and creates the element (oneinfer-enterprise/src/features/agentworks/):
 *
 *   const el = document.createElement('agentworks-app');
 *   el.setAttribute('api-url', 'https://agentworks.oneinfer.ai');   // AgentWorks' public URL
 *   el.setAttribute('base-path', '/console/agentworks');            // where the console shows it
 *   el.setAttribute('path', '/workflows/wf_1');                     // the app path; update it on navigation
 *   el.setAttribute('issuer', 'oneinfer');                          // optional; which console: default enterprise
 *   el.getSession = async () => ({ developerId, accessToken });     // the console's signed-in account
 *   el.navigate = (path, { replace }) => router.push(basePath + path);   // optional; default: history API
 *   container.appendChild(el);
 *
 * Everything renders in a shadow root with AgentWorks' own stylesheet, so its styles and the console's never mix.
 */
import { createRoot, type Root } from 'react-dom/client';

import { scopeCss } from './scopeCss';
import cssText from './widget.css?inline';
import WidgetApp, { type ConsoleSession } from './WidgetApp';

const TAG = 'agentworks-app';
const FONTS_URL =
  'https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&family=JetBrains+Mono:wght@400;500;600&display=swap';

/** AgentWorks has one theme: light, like the console (white and gray with the logo teal). */
function initialTheme(): 'light' {
  return 'light';
}

/** Fonts must be declared by the page: @font-face inside a shadow root is ignored. */
function ensureFonts() {
  if (document.querySelector(`link[data-agentworks-fonts]`)) return;
  const link = document.createElement('link');
  link.rel = 'stylesheet';
  link.href = FONTS_URL;
  link.dataset.agentworksFonts = '';
  document.head.appendChild(link);
}

type Navigate = (path: string, options: { replace: boolean }) => void;

class AgentWorksElement extends HTMLElement {
  static observedAttributes = ['api-url', 'base-path', 'path', 'issuer'];

  getSession?: () => Promise<ConsoleSession | null>;
  navigate?: Navigate;

  private reactRoot?: Root;
  private themeRoot?: HTMLDivElement;

  connectedCallback() {
    if (!this.shadowRoot) {
      const shadow = this.attachShadow({ mode: 'open' });
      const style = document.createElement('style');
      style.textContent = scopeCss(cssText);
      this.themeRoot = document.createElement('div');
      this.themeRoot.className = 'aw-theme antialiased';
      const theme = initialTheme();
      this.themeRoot.setAttribute('data-theme', theme);
      this.themeRoot.style.colorScheme = theme;
      shadow.append(style, this.themeRoot);
    }
    ensureFonts();
    this.reactRoot = createRoot(this.themeRoot!);
    this.render();
  }

  disconnectedCallback() {
    this.reactRoot?.unmount();
    this.reactRoot = undefined;
  }

  attributeChangedCallback() {
    this.render();
  }

  private basePath() {
    return (this.getAttribute('base-path') || '').replace(/\/+$/, '');
  }

  private defaultNavigate: Navigate = (path, { replace }) => {
    const url = `${this.basePath()}${path === '/' ? '' : path}` || '/';
    window.history[replace ? 'replaceState' : 'pushState'](null, '', url);
    this.setAttribute('path', path);
  };

  private render() {
    if (!this.reactRoot || !this.themeRoot) return;
    this.reactRoot.render(
      <WidgetApp
        apiUrl={this.getAttribute('api-url') || ''}
        basePath={this.basePath()}
        path={this.getAttribute('path') || '/'}
        issuer={this.getAttribute('issuer') || 'enterprise'}
        getSession={this.getSessionStable}
        navigate={this.navigateStable}
        root={this.themeRoot}
      />,
    );
  }

  // Stable function identities, so re-rendering on a path change does not sign in again.
  private getSessionStable = () => (this.getSession ? this.getSession() : Promise.resolve(null));
  private navigateStable: Navigate = (path, options) => (this.navigate ?? this.defaultNavigate)(path, options);
}

if (!customElements.get(TAG)) customElements.define(TAG, AgentWorksElement);
