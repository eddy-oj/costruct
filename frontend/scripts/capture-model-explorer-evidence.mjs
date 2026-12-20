import { mkdir, writeFile } from 'node:fs/promises'
import { resolve } from 'node:path'
import AxeBuilder from '@axe-core/playwright'
import { chromium } from '@playwright/test'

const baseUrl = process.env.COSTRUCT_BASE_URL || 'http://127.0.0.1:5173'
const email = process.env.COSTRUCT_EVIDENCE_EMAIL
const password = process.env.COSTRUCT_EVIDENCE_PASSWORD
if (!email || !password) throw new Error('COSTRUCT_EVIDENCE_EMAIL and COSTRUCT_EVIDENCE_PASSWORD are required')

const outputDirectory = resolve(process.cwd(), '../evidence/model-explorer')
await mkdir(outputDirectory, { recursive: true })

const browser = await chromium.launch({ channel: 'chrome', headless: true })
const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, colorScheme: 'dark' })
const page = await context.newPage()

try {
  await page.goto(`${baseUrl}/login`)
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill(password)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await page.waitForURL('**/projects')
  await page.getByRole('button', { name: /Open project/ }).first().click()
  await page.waitForURL('**/boards/**', { timeout: 60_000 })
  await page.getByRole('button', { name: 'Open project explorer' }).waitFor({ state: 'visible', timeout: 60_000 })

  await page.getByRole('button', { name: 'Open project explorer' }).click()
  if (!page.url().includes('f9419cdb-a664-4326-9c17-ff8b89613aa5')) {
    await page.getByRole('button', { name: /Boards 33/ }).click()
    const serviceMap = page.getByText('MSP Service Map', { exact: true })
    await serviceMap.waitFor({ state: 'visible' })
    await serviceMap.dblclick()
    await page.waitForURL('**/boards/f9419cdb-a664-4326-9c17-ff8b89613aa5')
  }
  if (!(await page.getByRole('button', { name: /Explore model/ }).isVisible())) {
    await page.getByRole('button', { name: 'Open project explorer' }).click()
  }
  await page.getByRole('button', { name: /Explore model/ }).waitFor({ state: 'visible' })
  await page.screenshot({ path: resolve(outputDirectory, '01-access-point-desktop.png') })

  await page.getByRole('button', { name: /Explore model/ }).click()
  const dialog = page.getByRole('dialog', { name: 'Explore model' })
  await dialog.waitFor({ state: 'visible' })
  await page.screenshot({ path: resolve(outputDirectory, '02-object-directory-desktop.png') })

  const objectSearch = dialog.getByRole('combobox', { name: 'Find a model object' })
  await objectSearch.fill('Buying & sourcing')
  await dialog.getByRole('option', { name: 'Buying & sourcing Item' }).waitFor({ state: 'visible' })
  await objectSearch.press('ArrowDown')
  await objectSearch.press('Enter')
  await dialog.getByRole('group', { name: 'Relationship diagram for Buying & sourcing' }).waitFor({ state: 'visible' })
  await dialog.getByRole('button', { name: 'Lineage' }).click()
  await dialog.getByText('Lineage', { exact: true }).last().waitFor({ state: 'visible' })
  await page.screenshot({ path: resolve(outputDirectory, '03-lineage-diagram-desktop.png') })

  await dialog.getByRole('button', { name: 'Filters', exact: true }).click()
  await dialog.getByLabel('Levels').selectOption('2')
  await dialog.getByText('List view shows every returned relationship in this multi-level neighbourhood. Use 1 level for a diagram.').waitFor({ state: 'visible' })
  await page.screenshot({ path: resolve(outputDirectory, '07-multi-level-complete-list-desktop.png') })
  await dialog.getByLabel('Levels').selectOption('1')
  await dialog.getByRole('button', { name: 'Filters', exact: true }).click()
  await dialog.getByRole('button', { name: 'Diagram' }).click()
  await dialog.getByRole('group', { name: 'Relationship diagram for Buying & sourcing' }).waitFor({ state: 'visible' })

  await dialog.getByRole('button', { name: 'Help' }).click()
  await dialog.getByRole('region', { name: 'How model exploration works' }).waitFor({ state: 'visible' })
  await page.screenshot({ path: resolve(outputDirectory, '04-help-desktop.png') })
  const accessibility = await new AxeBuilder({ page }).include('.model-explorer').analyze()
  await dialog.getByRole('button', { name: 'Help' }).click()

  await page.setViewportSize({ width: 390, height: 844 })
  await dialog.getByRole('button', { name: 'List' }).waitFor({ state: 'visible' })
  const diagramDisabled = await dialog.getByRole('button', { name: 'Diagram' }).evaluate((element) => element.hasAttribute('disabled'))
  const listSelected = await dialog.getByRole('button', { name: 'List' }).getAttribute('aria-pressed')
  await page.screenshot({ path: resolve(outputDirectory, '05-lineage-list-phone.png') })

  await page.setViewportSize({ width: 720, height: 900 })
  await page.screenshot({ path: resolve(outputDirectory, '06-lineage-list-200-percent-reflow.png') })

  await writeFile(resolve(outputDirectory, 'audit.json'), `${JSON.stringify({
    browser: 'Google Chrome',
    capturedAt: new Date().toISOString(),
    desktopViewport: { width: 1440, height: 1000 },
    phoneViewport: { width: 390, height: 844 },
    zoom200ReflowViewport: { width: 720, height: 900 },
    responsiveState: { diagramDisabled, listSelected },
    keyboardSearchSelection: true,
    recoveryState: { multiLevelUsesCompleteList: true },
    accessibility: {
      violations: accessibility.violations.map(({ id, impact, nodes }) => ({ id, impact, nodeCount: nodes.length })),
      passes: accessibility.passes.length,
    },
  }, null, 2)}\n`)
} catch (error) {
  await page.screenshot({ path: resolve(outputDirectory, 'capture-error.png') })
  console.error(`Capture failed at ${page.url()}`)
  throw error
} finally {
  await browser.close()
}
