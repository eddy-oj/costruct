import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { resolve } from 'node:path'
import AxeBuilder from '@axe-core/playwright'
import { chromium } from '@playwright/test'

const baseUrl = process.env.COSTRUCT_BASE_URL || 'http://127.0.0.1:5173'
const email = process.env.COSTRUCT_EVIDENCE_EMAIL
const password = process.env.COSTRUCT_EVIDENCE_PASSWORD
const guideOnly = process.env.COSTRUCT_GUIDE_ONLY === '1'
if (!email || !password) throw new Error('COSTRUCT_EVIDENCE_EMAIL and COSTRUCT_EVIDENCE_PASSWORD are required')

const projectId = '942e27ea-d525-4f7e-91a6-e7b9b7f4f3e1'
const boardId = 'f53a2ea6-5767-4319-88cc-e97105825757'
const outputDirectory = resolve(process.cwd(), '../artifacts/ai-assisted-e2e-delivery-assurance/evidence')
await mkdir(outputDirectory, { recursive: true })

const views = [
  ['live-01-overview.png', 'Overview: Build, release and prove a platform feature'],
  ['live-02-step-1-define-approve.png', 'Step 1: Define and approve the feature'],
  ['live-03-step-2-build-verify.png', 'Step 2: Build and verify the feature'],
  ['live-04-step-3-release-install.png', 'Step 3: Release and install the feature'],
  ['live-05-step-4-demonstrate-evidence.png', 'Step 4: Demonstrate the feature and retain evidence'],
]

const browser = await chromium.launch({ channel: 'chrome', headless: true })
const context = await browser.newContext({ viewport: { width: 2048, height: 1200 }, colorScheme: 'dark' })
const page = await context.newPage()
let previousReport = {}
try {
  previousReport = JSON.parse(await readFile(resolve(outputDirectory, 'live-browser-audit.json'), 'utf8'))
} catch {
  // The first capture has no earlier report to retain.
}
const report = {
  boardId,
  boardRevision: guideOnly ? previousReport.boardRevision || null : null,
  title: '',
  views: guideOnly && Array.isArray(previousReport.views) ? previousReport.views : [],
  accessibility: guideOnly ? {} : previousReport.accessibility || {},
  viewportChecks: guideOnly ? {} : previousReport.viewportChecks || {},
}

try {
  const loginResponse = await page.request.post(`${baseUrl}/api/v1/auth/login`, {
    data: { email, password },
  })
  if (!loginResponse.ok()) throw new Error(`Evidence login failed (${loginResponse.status()})`)
  const loginResult = await loginResponse.json()
  await page.goto(`${baseUrl}/projects/${projectId}/boards/${boardId}`)
  await page.waitForLoadState('networkidle').catch(() => {})
  console.log(`Evidence browser opened ${page.url()}`)
  await page.screenshot({ path: resolve(outputDirectory, 'live-00-load-check.png') })
  await page.getByRole('toolbar', { name: 'Canvas tools' }).waitFor({ state: 'visible', timeout: 60_000 })
  await page.waitForTimeout(1_500)

  report.title = await page.getByRole('button', { name: /Current page:/ }).getAttribute('aria-label')
  const snapshotResponse = await page.request.get(`${baseUrl}/api/v1/boards/${boardId}/snapshot/background-full`, {
    headers: { Authorization: `Bearer ${loginResult.access_token}` },
  })
  if (!snapshotResponse.ok()) throw new Error(`Board revision readback failed (${snapshotResponse.status()})`)
  report.boardRevision = (await snapshotResponse.json()).board.revision

  if (!guideOnly) {
    for (let index = 0; index < views.length; index += 1) {
      const [filename, title] = views[index]
      await page.keyboard.press('Control+f')
      const find = page.getByRole('search', { name: 'Find on current board' })
      const query = find.getByRole('combobox', { name: 'Find on current board' })
      await query.fill(title)
      const match = find.getByRole('option').filter({ hasText: title }).first()
      await match.waitFor({ state: 'visible' })
      await query.press('Enter')
      await query.press('Escape')
      await page.getByRole('toolbar', { name: 'Selected node actions' }).waitFor({ state: 'visible' })
      const zoomToolbar = page.getByRole('toolbar', { name: 'Canvas zoom' })
      const currentZoom = async () => Number((await zoomToolbar.textContent())?.match(/(\d+)\s*%/)?.[1] || 0)
      while (await currentZoom() > 55) await page.getByRole('button', { name: 'Zoom out' }).click()
      while (await currentZoom() < 40) await page.getByRole('button', { name: 'Zoom in' }).click()
      await page.waitForTimeout(350)
      await page.screenshot({ path: resolve(outputDirectory, filename) })
      report.views.push({ title, filename, selected: true })
    }

    const reviewSplitTitle = 'Run the approved automated UI and recovery checks'
    await page.keyboard.press('Control+f')
    const reviewFind = page.getByRole('search', { name: 'Find on current board' })
    const reviewQuery = reviewFind.getByRole('combobox', { name: 'Find on current board' })
    await reviewQuery.fill(reviewSplitTitle)
    const reviewMatch = reviewFind.getByRole('option').filter({ hasText: reviewSplitTitle }).first()
    await reviewMatch.waitFor({ state: 'visible' })
    await reviewQuery.press('Enter')
    await reviewQuery.press('Escape')
    await page.getByRole('toolbar', { name: 'Selected node actions' }).waitFor({ state: 'visible' })
    const reviewZoomToolbar = page.getByRole('toolbar', { name: 'Canvas zoom' })
    const reviewZoom = async () => Number((await reviewZoomToolbar.textContent())?.match(/(\d+)\s*%/)?.[1] || 0)
    while (await reviewZoom() > 72) await page.getByRole('button', { name: 'Zoom out' }).click()
    while (await reviewZoom() < 64) await page.getByRole('button', { name: 'Zoom in' }).click()
    await page.waitForTimeout(350)
    await page.screenshot({ path: resolve(outputDirectory, 'live-03b-step-2-review-split.png') })
    report.views.push({
      title: 'Step 2 responsibility split: automated checks, optional AI findings and human acceptance',
      filename: 'live-03b-step-2-review-split.png',
      selected: true,
    })
  }

  if (guideOnly) {
    await page.getByRole('button', { name: 'Open board guide' }).click()
    await page.getByRole('heading', { name: 'Build, release and prove a platform feature' }).waitFor({ state: 'visible' })
    await page.screenshot({ path: resolve(outputDirectory, 'live-06-guide-and-evidence-rule.png') })

    const accessibility = await new AxeBuilder({ page }).analyze()
    report.accessibility = {
      violationCount: accessibility.violations.length,
      violations: accessibility.violations.map((item) => ({ id: item.id, impact: item.impact, nodes: item.nodes.length })),
    }

    await page.setViewportSize({ width: 390, height: 844 })
    await page.screenshot({ path: resolve(outputDirectory, 'live-07-phone-guide.png') })
    report.viewportChecks.phone = { width: 390, height: 844, captured: true }

    await page.setViewportSize({ width: 720, height: 900 })
    await page.screenshot({ path: resolve(outputDirectory, 'live-08-200-percent-guide-reflow.png') })
    report.viewportChecks.twoHundredPercent = {
      captured: true,
      method: '720px proportional reflow proxy for a 1440px viewport at 200 percent',
      nativeBrowserZoomVerified: false,
    }
  }
  await writeFile(resolve(outputDirectory, 'live-browser-audit.json'), JSON.stringify(report, null, 2))
} finally {
  await context.close()
  await browser.close()
}
