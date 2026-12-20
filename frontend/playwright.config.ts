import { defineConfig } from '@playwright/test'
import { existsSync } from 'node:fs'
import { resolve } from 'node:path'

const databaseUrl = process.env.E2E_DATABASE_URL || `sqlite+aiosqlite:///${resolve('.e2e/costruct2-e2e.sqlite')}`
const apiPort = Number(process.env.E2E_API_PORT || 8011)
const webPort = Number(process.env.E2E_WEB_PORT || 5174)
const apiOrigin = `http://127.0.0.1:${apiPort}`
const webOrigin = `http://127.0.0.1:${webPort}`
const localPython = resolve('../backend/.venv/bin/python')
const apiPython = process.env.E2E_PYTHON || (existsSync(localPython) ? localPython : 'python')

export default defineConfig({
  testDir: './e2e',
  timeout: 30_000,
  fullyParallel: false,
  workers: 1,
  use: {
    baseURL: webOrigin,
    channel: process.env.E2E_BROWSER_CHANNEL || undefined,
    headless: process.env.E2E_HEADED !== '1',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
  webServer: [
    {
      command: `${apiPython} -m uvicorn app.main:app --host 127.0.0.1 --port ${apiPort}`,
      cwd: '../backend',
      url: `${apiOrigin}/api/v1/health`,
      reuseExistingServer: true,
      env: { ...process.env, DATABASE_URL: databaseUrl, FRONTEND_ORIGIN: webOrigin, API_PUBLIC_ORIGIN: apiOrigin },
    },
    {
      command: `npm run dev -- --host 127.0.0.1 --port ${webPort}`,
      cwd: '.',
      url: webOrigin,
      reuseExistingServer: true,
      env: { ...process.env, VITE_API_PROXY: apiOrigin },
    },
  ],
})
