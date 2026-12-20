import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: './e2e-real',
  outputDir: process.env.REAL_AI_PLAYWRIGHT_OUTPUT_DIR || './test-results-real-ai',
  // A successful release journey intentionally performs several serial,
  // pre-admitted provider turns. Keep the per-assertion timeout bounded while
  // allowing the complete manually confirmed guarded journey to finish.
  timeout: 30 * 60_000,
  expect: { timeout: 4 * 60_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  forbidOnly: true,
  // The guarded runner owns three freshly allocated processes and rejects an
  // occupied port. Playwright must never attach to a developer's existing app.
  webServer: undefined,
  use: {
    baseURL: process.env.REAL_AI_BASE_URL || 'http://127.0.0.1:5173',
    headless: process.env.REAL_AI_HEADLESS !== 'false',
    viewport: { width: 1600, height: 1000 },
    screenshot: 'only-on-failure',
    // Traces and videos can retain request bodies and rendered provider output.
    // The billable gate keeps only its deliberate screenshots and sanitized
    // JSON acceptance summary.
    trace: 'off',
    video: 'off',
  },
  reporter: [
    ['list'],
    ['html', {
      outputFolder: process.env.REAL_AI_PLAYWRIGHT_REPORT_DIR || 'playwright-report-real-ai',
      open: 'never',
    }],
  ],
})
