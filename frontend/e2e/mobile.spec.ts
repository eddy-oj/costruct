import { expect, test } from '@playwright/test'

test('mobile workspace exposes compact actions, full-screen panels, touch camera gestures, and long press', async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true })
  const page = await context.newPage()
  await page.goto('/login')
  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Your projects.' })).toBeVisible()
  const fixture = await page.evaluate(async () => {
    const refreshResponse = await fetch('/api/v1/auth/refresh', { method: 'POST', credentials: 'include' })
    if (!refreshResponse.ok) throw new Error(`Could not refresh mobile fixture session: ${refreshResponse.status}`)
    const { access_token: token } = await refreshResponse.json() as { access_token: string }
    const projectsResponse = await fetch('/api/v1/projects', { headers: { Authorization: `Bearer ${token}` } })
    if (!projectsResponse.ok) throw new Error(`Could not load mobile fixture project: ${projectsResponse.status}`)
    const projects = await projectsResponse.json() as Array<{ id: string }>
    const projectId = projects[0]?.id
    if (!projectId) throw new Error('Mobile fixture project is missing')
    const response = await fetch('/api/v1/boards', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
      body: JSON.stringify({ project_id: projectId, name: 'Mobile interaction fixture' }),
    })
    if (!response.ok) throw new Error(`Could not create mobile fixture: ${response.status}`)
    const board = await response.json()
    const targetResponse = await fetch('/api/v1/boards', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
      body: JSON.stringify({ project_id: projectId, name: 'Mobile navigation target' }),
    })
    if (!targetResponse.ok) throw new Error(`Could not create mobile navigation target: ${targetResponse.status}`)
    const targetBoard = await targetResponse.json()
    return { projectId, boardId: board.id as string, targetBoardId: targetBoard.id as string, token }
  })
  const { projectId } = fixture

  try {
    await page.goto(`/projects/${projectId}/boards/${fixture.boardId}`)
    await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()

    const workspace = await page.locator('.workspace').boundingBox()
    expect(workspace).not.toBeNull()
    expect(workspace!.x).toBeGreaterThanOrEqual(0)
    expect(workspace!.width).toBeLessThanOrEqual(390)

    await expect(page.locator('.workspace-header-actions')).toBeHidden()
    await expect(page.locator('.workspace-history')).toBeVisible()
    await expect(page.getByRole('button', { name: 'Undo' })).toBeVisible()
    await expect(page.getByRole('button', { name: 'Redo' })).toBeVisible()
    await expect(page.locator('.project-presence')).toBeHidden()
    await expect(page.getByRole('button', { name: /Current page:/ })).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Open board guide' })).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Open AI assistant' })).toHaveCount(1)
    const zoomBar = page.getByRole('toolbar', { name: 'Canvas zoom' })
    await expect(zoomBar.getByRole('button')).toHaveCount(2)
    await expect(zoomBar.getByRole('button', { name: 'Zoom out' })).toBeVisible()
    await expect(zoomBar.getByRole('button', { name: 'Zoom in' })).toBeVisible()
    for (const name of ['Zoom out', 'Zoom in']) {
      const box = await zoomBar.getByRole('button', { name }).boundingBox()
      expect(box?.width).toBeGreaterThanOrEqual(44)
      expect(box?.height).toBeGreaterThanOrEqual(44)
    }

    for (const width of [320, 390, 420, 640]) {
      await page.setViewportSize({ width, height: 844 })
      const projectNav = await page.locator('.workspace-project-nav').boundingBox()
      const utilityNav = await page.locator('.workspace-utility-nav').boundingBox()
      expect(projectNav).not.toBeNull()
      expect(utilityNav).not.toBeNull()
      expect(projectNav!.x + projectNav!.width).toBeLessThanOrEqual(utilityNav!.x)
      const headerSize = await page.locator('.workspace-header').evaluate((element) => ({ clientWidth: element.clientWidth, scrollWidth: element.scrollWidth }))
      expect(headerSize.scrollWidth).toBeLessThanOrEqual(headerSize.clientWidth)
    }
    await page.setViewportSize({ width: 390, height: 844 })

    await page.getByRole('button', { name: 'Project actions' }).click()
    const actions = page.getByLabel('Project actions menu')
    await expect(actions).toBeVisible()
    await expect(actions.getByRole('menuitem', { name: 'Find on canvas' })).toBeVisible()
    await expect(actions.getByRole('menuitem', { name: 'AI assistant' })).toHaveCount(0)
    await expect(actions.getByRole('menuitem', { name: 'Camera' })).toBeVisible()
    await expect(actions.getByRole('menuitem', { name: 'Board guide' })).toBeVisible()
    await expect(actions.getByRole('menuitem', { name: 'AI administration' })).toBeVisible()
    await expect(actions.getByRole('menuitem', { name: 'Support' })).toBeVisible()
    await expect(actions.getByRole('menuitem', { name: 'Subscriptions & billing' })).toBeVisible()
    await expect(actions.getByRole('menuitem', { name: 'Take canvas tour' })).toBeVisible()
    await actions.getByRole('menuitem', { name: 'Camera' }).click()
    const camera = page.getByRole('dialog', { name: 'Camera controls' })
    await expect(camera).toBeVisible()
    await expect(camera.getByRole('button', { name: 'Close camera controls' })).toBeFocused()
    for (const name of ['Fit', '2D', '3D']) {
      const box = await camera.getByRole('button', { name }).boundingBox()
      expect(box?.height).toBeGreaterThanOrEqual(44)
    }
    for (const name of ['Camera pitch', 'Camera rotation', 'Camera distance']) {
      const box = await camera.getByRole('slider', { name }).boundingBox()
      expect(box?.height).toBeGreaterThanOrEqual(44)
    }
    await camera.getByRole('button', { name: 'Close camera controls' }).click()
    await expect(page.getByRole('button', { name: 'Project actions' })).toBeFocused()

    await page.getByRole('button', { name: 'Project actions' }).click()
    await actions.getByRole('menuitem', { name: /Versions/ }).click()
    const versions = page.getByRole('complementary', { name: 'Project version history' })
    await expect(versions).toBeVisible()
    const versionsBox = await versions.boundingBox()
    expect(versionsBox).not.toBeNull()
    expect(versionsBox!.width).toBeLessThanOrEqual(390.1)
    await versions.getByRole('button', { name: 'Close version history' }).click()

    await page.getByRole('button', { name: 'Open project explorer' }).click()
    const explorer = page.getByRole('complementary', { name: 'Project explorer' })
    await expect(explorer).toBeVisible()
    const explorerBox = await explorer.boundingBox()
    expect(explorerBox).not.toBeNull()
    expect(explorerBox!.width).toBeLessThanOrEqual(390.1)
    const targetBoard = explorer.getByRole('button', { name: /Mobile navigation target.*Tap to open/ })
    await expect(targetBoard).toBeVisible()
    await targetBoard.tap()
    await expect(page).toHaveURL(new RegExp(`/projects/${projectId}/boards/${fixture.targetBoardId}$`))
    await expect(explorer).toHaveCount(0)

    const selectTool = page.getByRole('button', { name: 'Select' })
    const selectBox = await selectTool.boundingBox()
    expect(selectBox?.width).toBeGreaterThanOrEqual(44)
    expect(selectBox?.height).toBeGreaterThanOrEqual(44)

    const stage = page.locator('.canvas-stage')
    const cameraRevisionBefore = Number(await stage.getAttribute('data-camera-revision') || 0)
    const canvas = page.locator('.canvas-surface canvas')
    const canvasBox = await canvas.boundingBox()
    expect(canvasBox).not.toBeNull()
    const centreX = canvasBox!.x + canvasBox!.width / 2
    const centreY = canvasBox!.y + canvasBox!.height / 2
    const cdp = await context.newCDPSession(page)
    await cdp.send('Input.dispatchTouchEvent', {
      type: 'touchStart', touchPoints: [{ x: centreX, y: centreY, id: 1 }],
    })
    await cdp.send('Input.dispatchTouchEvent', {
      type: 'touchMove', touchPoints: [{ x: centreX + 45, y: centreY + 30, id: 1 }],
    })
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
    await expect.poll(async () => Number(await stage.getAttribute('data-camera-revision') || 0)).toBeGreaterThan(cameraRevisionBefore)

    const cameraRevisionBeforePinch = Number(await stage.getAttribute('data-camera-revision') || 0)
    await cdp.send('Input.dispatchTouchEvent', {
      type: 'touchStart',
      touchPoints: [
        { x: centreX - 45, y: centreY, id: 1 },
        { x: centreX + 45, y: centreY, id: 2 },
      ],
    })
    await cdp.send('Input.dispatchTouchEvent', {
      type: 'touchMove',
      touchPoints: [
        { x: centreX - 90, y: centreY + 20, id: 1 },
        { x: centreX + 90, y: centreY + 20, id: 2 },
      ],
    })
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
    await expect.poll(async () => Number(await stage.getAttribute('data-camera-revision') || 0)).toBeGreaterThan(cameraRevisionBeforePinch)

    await page.getByRole('button', { name: 'Rectangle' }).click()
    await page.mouse.click(centreX, centreY)
    const selectionToolbar = page.getByRole('toolbar', { name: 'Selected node actions' })
    await expect(selectionToolbar).toBeVisible()
    expect((await selectionToolbar.getByRole('button').first().boundingBox())?.height).toBeGreaterThanOrEqual(44)
    const selectionBox = await selectionToolbar.boundingBox()
    const aiLauncherBox = await page.getByRole('button', { name: 'Open AI assistant' }).boundingBox()
    expect(selectionBox).not.toBeNull()
    expect(aiLauncherBox).not.toBeNull()
    const selectionOverlapsAi = selectionBox!.x < aiLauncherBox!.x + aiLauncherBox!.width
      && selectionBox!.x + selectionBox!.width > aiLauncherBox!.x
      && selectionBox!.y < aiLauncherBox!.y + aiLauncherBox!.height
      && selectionBox!.y + selectionBox!.height > aiLauncherBox!.y
    expect(selectionOverlapsAi).toBe(false)
    await cdp.send('Input.dispatchTouchEvent', {
      type: 'touchStart', touchPoints: [{ x: centreX, y: centreY, id: 3 }],
    })
    await page.waitForTimeout(650)
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
    const contextMenu = page.locator('.canvas-context-menu')
    await expect(contextMenu).toBeVisible()
    await expect(contextMenu.getByRole('menuitem', { name: 'Ask or add with AI' })).toBeVisible()
    await expect(contextMenu.getByRole('menuitem', { name: 'Edit label' })).toBeVisible()
    await expect(contextMenu.getByRole('menuitem', { name: 'Delete' })).toBeVisible()
    await contextMenu.getByRole('button', { name: 'Layering' }).tap()
    const layeringMenu = contextMenu.getByRole('menu', { name: 'Layering' })
    await expect(layeringMenu.getByRole('menuitem', { name: 'Bring to front' })).toBeVisible()
    await expect(layeringMenu.getByRole('menuitem', { name: 'Send to back' })).toBeVisible()
    await layeringMenu.getByRole('button', { name: 'Move to layer' }).tap()
    await expect(layeringMenu.getByRole('menu', { name: 'Move to layer' }).getByRole('menuitemradio').first()).toBeVisible()
    const editLabelBox = await contextMenu.getByRole('menuitem', { name: 'Edit label' }).boundingBox()
    expect(editLabelBox?.height).toBeGreaterThanOrEqual(44)
    await contextMenu.getByRole('menuitem', { name: 'Ask or add with AI' }).click()
    await expect(contextMenu).toHaveCount(0)
    const canvasAiPrompt = page.getByRole('dialog', { name: 'Ask or add with AI' })
    await expect(canvasAiPrompt).toBeVisible()
    await canvasAiPrompt.getByLabel('Tell AI what to do').fill('Explain this canvas node')
    await canvasAiPrompt.getByRole('button', { name: 'Send to AI' }).click()
    const ai = page.getByRole('complementary', { name: 'AI assistant' })
    await expect(ai).toBeVisible()
    await expect(ai.locator('.ai-chat-context-chip')).toContainText('1 selected')
    await expect(page.getByLabel('Message Costruct AI')).toBeFocused()
    await expect(page.getByLabel('Message Costruct AI')).toHaveValue('Explain this canvas node')
    await expect(page.getByRole('button', { name: 'Send message' })).toHaveClass(/needs-confirmation/)
    await page.getByRole('button', { name: 'Close AI assistant' }).click()

    const panStart = { x: canvasBox!.x + 24, y: canvasBox!.y + 80 }
    await cdp.send('Input.dispatchTouchEvent', {
      type: 'touchStart', touchPoints: [{ ...panStart, id: 4 }],
    })
    await cdp.send('Input.dispatchTouchEvent', {
      type: 'touchMove', touchPoints: [{ x: panStart.x + 28, y: panStart.y + 18, id: 4 }],
    })
    await page.waitForTimeout(650)
    await expect(page.locator('.canvas-context-menu')).toHaveCount(0)
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
  } finally {
    await page.evaluate(async ({ boardId, targetBoardId, token }) => {
      await fetch(`/api/v1/boards/${boardId}`, { method: 'DELETE', headers: { Authorization: `Bearer ${token}` } })
      await fetch(`/api/v1/boards/${targetBoardId}`, { method: 'DELETE', headers: { Authorization: `Bearer ${token}` } })
    }, fixture)
    await context.close()
  }
})
