/*
 * Builds <agentworks-app> (widget/) into public/widget/agentworks.js: one classic script with React and the
 * stylesheet inlined, served by the AgentWorks site for the OneInfer console. Run with `npm run build:widget`.
 */
import { fileURLToPath } from 'node:url';
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: { '@': fileURLToPath(new URL('./', import.meta.url)) },
  },
  define: {
    'process.env.NODE_ENV': JSON.stringify('production'),
    // The console passes the API URL at runtime (api-url); nothing is baked in.
    'process.env.NEXT_PUBLIC_API_URL': JSON.stringify(''),
  },
  publicDir: false,
  build: {
    outDir: 'public/widget',
    emptyOutDir: true,
    sourcemap: false,
    lib: {
      entry: fileURLToPath(new URL('./widget/index.tsx', import.meta.url)),
      name: 'AgentWorks',
      formats: ['iife'],
      fileName: () => 'agentworks.js',
    },
  },
});
