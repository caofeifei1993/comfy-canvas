import { defineConfig } from 'vite';
import wasm from 'vite-plugin-wasm';
import tailwindcss from '@tailwindcss/vite';
import { resolve } from 'node:path';

export default defineConfig({
  base: '/opencut/',
  plugins: [wasm(), tailwindcss()],
  esbuild: { jsx: 'automatic' },
  resolve: {
    alias: {
      'next/navigation': resolve('shell.tsx'),
      'next/image': resolve('shell.tsx'),
      '@/components/editor/editor-header': resolve('header.tsx'),
      '@': resolve('src'),
    },
  },
  build: {
    rollupOptions: {
      onwarn(warning, warn) {
        if (warning.code !== 'MODULE_LEVEL_DIRECTIVE') warn(warning);
      },
    },
    target: 'esnext',
    chunkSizeWarningLimit: 5000,
  },
});
