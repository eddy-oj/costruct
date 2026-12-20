import { defineConfig } from '@playwright/test'

const port = Number(process.env.E2E_MOBILE_PAN_PORT || 5198)
export default defineConfig({
  testDir: './e2e', testMatch: 'mobile-pan.spec.ts', workers: 1,
  use: { baseURL: `http://127.0.0.1:${port}`, viewport: { width: 1100, height: 800 }, hasTouch: true },
  webServer: { command: `npm run dev -- --host 127.0.0.1 --port ${port} --strictPort`, url: `http://127.0.0.1:${port}`, reuseExistingServer: true },
})
