/** globals.css targets the page (:root, body); inside the shadow root those are the host and the theme element. */
export function scopeCss(css: string): string {
  return css
    .replace(/:root\[data-theme=(['"]?)light\1\]/g, '.aw-theme[data-theme="light"]')
    .replace(/:root/g, ':host')
    .replace(/(^|[\s,{}>+~])body(?=[\s,{.:[>+~])/g, '$1.aw-theme');
}
