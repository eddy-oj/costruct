import { defineConfig } from '@playwright/test'
const port = Number(process.env.E2E_DBML_NOTES_PORT || 5196)
export default defineConfig({
  testDir: './e2e', testMatch: 'dbml-notes.spec.ts', timeout: 30_000, workers: 1,
  use: { baseURL: `http://127.0.0.1:${port}`, headless: true, viewport: { width: 1100, height: 800 }, screenshot: 'only-on-failure' },
  webServer: { command: `npm run dev -- --host 127.0.0.1 --port ${port} --strictPort`, url: `http://127.0.0.1:${port}`, reuseExistingServer: true },
})
