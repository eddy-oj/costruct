import { expect, test } from '@playwright/test'

test('keeps workspace chrome and version history inside the viewport', async ({ page }) => {
  await page.setViewportSize({ width: 1864, height: 1110 })
  await page.goto('/login')
  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await page.getByRole('button', { name: 'Open Projects' }).click()
  await expect(page.getByRole('heading', { name: 'Your projects' })).toBeVisible()
  await page.locator('.projects-home__project-card:not(.is-loading)').first().click()
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()

  const workspaceViewport = await page.locator('.workspace').evaluate((element) => {
    const rect = element.getBoundingClientRect()
    return {
      left: rect.left,
      top: rect.top,
      width: rect.width,
      height: rect.height,
      visualLeft: window.visualViewport?.offsetLeft || 0,
      visualTop: window.visualViewport?.offsetTop || 0,
      visualWidth: window.visualViewport?.width || document.documentElement.clientWidth,
      visualHeight: window.visualViewport?.height || document.documentElement.clientHeight,
    }
  })
  expect(workspaceViewport.left).toBeCloseTo(workspaceViewport.visualLeft, 1)
  expect(workspaceViewport.top).toBeCloseTo(workspaceViewport.visualTop, 1)
  expect(workspaceViewport.width).toBeCloseTo(workspaceViewport.visualWidth, 1)
  expect(workspaceViewport.height).toBeCloseTo(workspaceViewport.visualHeight, 1)

  const assertInsideViewport = async (selector: string) => {
    const bounds = await page.locator(selector).evaluate((element) => {
      const rect = element.getBoundingClientRect()
      return {
        left: rect.left,
        top: rect.top,
        right: rect.right,
        bottom: rect.bottom,
        viewportWidth: window.innerWidth,
        viewportHeight: window.innerHeight,
      }
    })
    expect(bounds.left).toBeGreaterThanOrEqual(0)
    expect(bounds.top).toBeGreaterThanOrEqual(0)
    expect(bounds.right).toBeLessThanOrEqual(bounds.viewportWidth)
    expect(bounds.bottom).toBeLessThanOrEqual(bounds.viewportHeight)
  }

  await assertInsideViewport('.workspace-current-board')
  await assertInsideViewport('.canvas-tool-rail')
  await assertInsideViewport('.zoom-bar')

  await page.getByRole('button', { name: 'Project actions' }).click()
  await page.getByRole('menu', { name: 'Project actions menu' }).getByRole('menuitem', { name: /Versions/ }).click()
  const versions = page.getByRole('complementary', { name: 'Project version history' })
  await expect(versions).toBeVisible()
  await versions.evaluate(async (element) => {
    await Promise.all(element.getAnimations().map((animation) => animation.finished))
  })
  await assertInsideViewport('.project-versions-panel')

  const pageSize = await page.evaluate(() => ({
    clientWidth: document.documentElement.clientWidth,
    clientHeight: document.documentElement.clientHeight,
    scrollWidth: document.documentElement.scrollWidth,
    scrollHeight: document.documentElement.scrollHeight,
  }))
  expect(pageSize.scrollWidth).toBe(pageSize.clientWidth)
  expect(pageSize.scrollHeight).toBe(pageSize.clientHeight)
})
