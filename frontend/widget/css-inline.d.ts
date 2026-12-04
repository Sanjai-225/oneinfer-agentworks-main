// Vite's ?inline imports return the processed stylesheet as a string (widget/index.tsx).
declare module '*.css?inline' {
  const css: string;
  export default css;
}
