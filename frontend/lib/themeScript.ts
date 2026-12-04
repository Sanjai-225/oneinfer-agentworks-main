// Server-safe (no React imports): used by the root layout, which is a Server Component.

/** Key of the theme choice older versions stored; it is cleared so nothing switches the page back to dark. */
export const THEME_STORAGE_KEY = 'af-theme';

/**
 * AgentWorks has one theme: light (the OneInfer console's look). Runs inline in <head> before first paint and
 * removes any dark-mode choice saved by an older version.
 */
export const THEME_INIT_SCRIPT = `(function(){try{localStorage.removeItem('${THEME_STORAGE_KEY}')}catch(e){}var d=document.documentElement;d.setAttribute('data-theme','light');d.style.colorScheme='light'})();`;
