import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: './visual-validation',
  timeout: 45_000,
  fullyParallel: false,
  workers: 1,
  use: {
    baseURL: process.env.VISUAL_BASE_URL || 'http://127.0.0.1:5176',
    browserName: 'chromium',
    channel: 'chrome',
    headless: true,
    screenshot: 'off',
  },
})
