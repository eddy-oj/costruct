import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  build: {
    manifest: true,
  },
  optimizeDeps: {
    include: [
      '@dbml/core',
      '@monaco-editor/react',
      'monaco-editor/esm/vs/editor/editor.api',
      'monaco-editor/esm/vs/editor/contrib/comment/browser/comment',
      'monaco-editor/esm/vs/editor/contrib/find/browser/findController',
      'monaco-editor/esm/vs/editor/contrib/folding/browser/folding',
      'monaco-editor/esm/vs/editor/contrib/hover/browser/hoverContribution',
      'monaco-editor/esm/vs/editor/contrib/indentation/browser/indentation',
      'monaco-editor/esm/vs/editor/standalone/browser/quickAccess/standaloneCommandsQuickAccess',
      'monaco-editor/esm/vs/editor/standalone/browser/quickAccess/standaloneGotoLineQuickAccess',
      'monaco-editor/esm/vs/editor/standalone/browser/quickAccess/standaloneHelpQuickAccess',
    ],
  },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: process.env.VITE_API_PROXY || 'http://localhost:8010',
        changeOrigin: true,
        ws: true,
      },
    },
  },
  preview: {
    proxy: {
      '/api': {
        target: process.env.VITE_API_PROXY || 'http://localhost:8010',
        changeOrigin: true,
        ws: true,
      },
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: './src/test/setup.ts',
    include: ['src/**/*.test.{ts,tsx}'],
  },
})
