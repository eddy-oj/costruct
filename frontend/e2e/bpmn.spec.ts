import { mkdir, readFile } from 'node:fs/promises'
import { dirname } from 'node:path'
import { expect, test, type BrowserContext, type Locator, type Page } from '@playwright/test'
import { deflateSync, strToU8 } from 'fflate'

function compressedDrawio(graphXml: string) {
  return `<mxfile><diagram>${Buffer.from(deflateSync(strToU8(encodeURIComponent(graphXml)))).toString('base64')}</diagram></mxfile>`
}

async function loginAndOpen(context: BrowserContext): Promise<Page> {
  const page = await context.newPage()
  await page.goto('/login')
  await page.getByLabel('Email').fill('demo@example.com')
  const loginResponse = page.waitForResponse((response) => response.request().method() === 'POST'
    && new URL(response.url()).pathname === '/api/v1/auth/login')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  const login = await (await loginResponse).json() as { access_token?: string }
  if (login.access_token) await page.evaluate((token) => sessionStorage.setItem('costruct-token', token), login.access_token)
  await page.getByRole('button', { name: 'Open Projects' }).click()
  await expect(page.getByRole('heading', { name: 'Your projects' })).toBeVisible()
  await page.locator('.projects-home__project-card:not(.is-loading)').first().getByRole('button', { name: 'Open project' }).click()
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
  return page
}

async function dropFiles(
  page: Page,
  target: Locator,
  files: Array<{ name: string; mimeType: string; buffer: Buffer }>,
  position: { x: number; y: number },
) {
  const transfer = await page.evaluateHandle((descriptors) => {
    const dataTransfer = new DataTransfer()
    for (const descriptor of descriptors) {
      const binary = atob(descriptor.base64)
      const bytes = Uint8Array.from(binary, (character) => character.charCodeAt(0))
      dataTransfer.items.add(new File([bytes], descriptor.name, { type: descriptor.mimeType }))
    }
    return dataTransfer
  }, files.map((file) => ({ name: file.name, mimeType: file.mimeType, base64: file.buffer.toString('base64') })))
  await target.dispatchEvent('dragenter', { dataTransfer: transfer, clientX: position.x, clientY: position.y })
  await target.dispatchEvent('dragover', { dataTransfer: transfer, clientX: position.x, clientY: position.y })
  await target.dispatchEvent('drop', { dataTransfer: transfer, clientX: position.x, clientY: position.y })
  await transfer.dispose()
}

async function createIsolatedBoard(page: Page, projectId: string, name: string) {
  const board = await page.evaluate(async ({ projectId, name }) => {
    const token = sessionStorage.getItem('costruct-token') || ''
    const response = await fetch('/api/v1/boards', {
      method: 'POST',
      headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({ project_id: projectId, name }),
    })
    if (!response.ok) throw new Error(`Board creation failed: ${response.status}`)
    return response.json()
  }, { projectId, name })
  await page.goto(`/projects/${projectId}/boards/${board.id}`)
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
  return board
}

async function deleteIsolatedBoard(page: Page, boardId: string) {
  const result = await page.evaluate(async (boardId) => {
    const token = sessionStorage.getItem('costruct-token') || ''
    const response = await fetch(`/api/v1/boards/${boardId}`, {
      method: 'DELETE', headers: { Authorization: `Bearer ${token}` },
    })
    return { status: response.status, body: await response.json().catch(() => ({})) }
  }, boardId)
  expect(
    result.status === 204
    || (result.status === 422 && result.body?.detail?.code === 'normative_graph_patch_required'),
  ).toBe(true)
}

async function restoreBoardRecency(page: Page, boardId: string) {
  const statuses = await page.evaluate(async (boardId) => {
    const token = sessionStorage.getItem('costruct-token') || ''
    const snapshotResponse = await fetch(`/api/v1/boards/${boardId}/snapshot`, {
      headers: { Authorization: `Bearer ${token}` },
    })
    if (!snapshotResponse.ok) return [snapshotResponse.status]
    const snapshot = await snapshotResponse.json()
    const patchName = async (name: string) => (await fetch(`/api/v1/boards/${boardId}`, {
      method: 'PATCH',
      headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({ name }),
    })).status
    const originalName = String(snapshot.board.name)
    return [await patchName(`${originalName} (recency refresh)`), await patchName(originalName)]
  }, boardId)
  expect(statuses).toEqual([200, 200])
  const projectId = page.url().match(/\/projects\/([^/]+)\/boards\//)?.[1]
  expect(projectId).toBeTruthy()
  await page.goto(`/projects/${projectId}/boards/${boardId}`)
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
}

test('drops BPMN and image files onto the canvas and BPMN modal', async ({ browser }) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const route = page.url().match(/\/projects\/([^/]+)\/boards\/([^/?#]+)/)
  const projectId = route?.[1]
  const originalBoardId = route?.[2]
  expect(projectId).toBeTruthy()
  expect(originalBoardId).toBeTruthy()
  const isolatedBoard = await createIsolatedBoard(page, projectId!, 'External file drop e2e')
  const stage = page.locator('.canvas-stage')
  const canvas = page.locator('.canvas-surface canvas')
  const box = await canvas.boundingBox()
  expect(box).not.toBeNull()
  const dropPoint = { x: box!.x + box!.width * .62, y: box!.y + box!.height * .55 }
  const bpmnXml = Buffer.from('<?xml version="1.0"?><definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL" xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI" xmlns:dc="http://www.omg.org/spec/DD/20100524/DC" xmlns:di="http://www.omg.org/spec/DD/20100524/DI" id="DropDefs" targetNamespace="urn:costruct:e2e:drop"><process id="DropProcess" name="Dropped approval"><startEvent id="DropStart"/><userTask id="DropTask" name="Review drop"/><endEvent id="DropEnd"/><sequenceFlow id="DropFlow1" sourceRef="DropStart" targetRef="DropTask"/><sequenceFlow id="DropFlow2" sourceRef="DropTask" targetRef="DropEnd"/></process><bpmndi:BPMNDiagram id="DropDiagram"><bpmndi:BPMNPlane id="DropPlane" bpmnElement="DropProcess"><bpmndi:BPMNShape id="DropStartShape" bpmnElement="DropStart"><dc:Bounds x="100" y="120" width="40" height="40"/></bpmndi:BPMNShape><bpmndi:BPMNShape id="DropTaskShape" bpmnElement="DropTask"><dc:Bounds x="260" y="100" width="150" height="80"/></bpmndi:BPMNShape><bpmndi:BPMNShape id="DropEndShape" bpmnElement="DropEnd"><dc:Bounds x="530" y="120" width="40" height="40"/></bpmndi:BPMNShape><bpmndi:BPMNEdge id="DropEdge1" bpmnElement="DropFlow1"><di:waypoint x="140" y="140"/><di:waypoint x="260" y="140"/></bpmndi:BPMNEdge><bpmndi:BPMNEdge id="DropEdge2" bpmnElement="DropFlow2"><di:waypoint x="410" y="140"/><di:waypoint x="530" y="140"/></bpmndi:BPMNEdge></bpmndi:BPMNPlane></bpmndi:BPMNDiagram></definitions>')

  await dropFiles(page, stage, [{ name: 'dropped-approval.bpmn', mimeType: 'application/bpmn+xml', buffer: bpmnXml }], dropPoint)
  const droppedModal = page.getByRole('dialog', { name: 'Import BPMN process' })
  await expect(droppedModal).toBeVisible()
  await expect(droppedModal.getByText('dropped-approval.bpmn')).toBeVisible()
  await expect(droppedModal.getByText('Where should this process go?')).toBeVisible()
  await droppedModal.getByRole('button', { name: 'Click to place' }).click()
  await expect(page.getByRole('status')).toContainText('dropped-approval')
  await page.mouse.click(dropPoint.x, dropPoint.y)
  const completion = page.getByRole('dialog', { name: 'Import BPMN process' })
  await expect(completion.getByText('Imported into')).toBeVisible()
  await completion.getByRole('button', { name: 'Done' }).click()

  await page.getByRole('button', { name: 'Add element' }).click()
  const catalog = page.getByRole('dialog', { name: 'Add to canvas' })
  await catalog.getByRole('button', { name: /BPMN process map/ }).click()
  await catalog.getByRole('button', { name: 'Choose BPMN process map' }).click()
  await page.getByRole('dialog', { name: 'Configure BPMN process map' }).getByRole('button', { name: 'Import BPMN 2.0 file…' }).click()
  const manualModal = page.getByRole('dialog', { name: 'Import BPMN process' })
  const modalDropzone = manualModal.locator('.bpmn-import-dropzone').first()
  await dropFiles(page, manualModal, [{ name: 'modal-body-drop.bpmn', mimeType: 'application/bpmn+xml', buffer: bpmnXml }], { x: 720, y: 360 })
  await expect(manualModal.getByText('modal-body-drop.bpmn')).toBeVisible()
  await expect(manualModal.getByText('Where should this process go?')).toBeVisible()
  await dropFiles(page, modalDropzone, [{ name: 'modal-drop.bpmn', mimeType: 'application/bpmn+xml', buffer: bpmnXml }], { x: 720, y: 430 })
  await expect(manualModal.getByText('modal-drop.bpmn')).toBeVisible()
  await expect(manualModal.getByText('Where should this process go?')).toBeVisible()
  await manualModal.getByRole('button', { name: 'Close BPMN import' }).click()

  const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=', 'base64')
  await dropFiles(page, stage, [{ name: 'dropped-image.png', mimeType: 'image/png', buffer: png }], dropPoint)
  await expect(page.locator('.sync-status')).toContainText('saved')
  const imageNodes = async () => page.evaluate(async () => {
    const boardId = location.pathname.match(/\/boards\/([^/]+)/)?.[1]
    const token = sessionStorage.getItem('costruct-token') || ''
    const response = await fetch(`/api/v1/boards/${boardId}/snapshot`, { headers: token ? { Authorization: `Bearer ${token}` } : undefined })
    if (!response.ok) throw new Error(`Snapshot failed: ${response.status}`)
    const snapshot = await response.json()
    return snapshot.nodes.filter((node: { node_type: string }) => node.node_type === 'image')
  })
  await expect.poll(async () => (await imageNodes()).length).toBe(1)
  expect((await imageNodes())[0]).toMatchObject({ node_type: 'image', width: 260, height: 180 })

  const urlBeforeInvalidDrop = page.url()
  await dropFiles(page, stage, [
    { name: 'one.png', mimeType: 'image/png', buffer: png },
    { name: 'two.png', mimeType: 'image/png', buffer: png },
  ], dropPoint)
  const oneFileDialog = page.getByRole('alertdialog', { name: 'Drop one file at a time' })
  await expect(oneFileDialog).toBeVisible()
  await oneFileDialog.getByRole('button', { name: 'Close' }).click()
  expect(page.url()).toBe(urlBeforeInvalidDrop)
  expect(await imageNodes()).toHaveLength(1)

  await dropFiles(page, stage, [
    { name: 'notes.txt', mimeType: 'text/plain', buffer: Buffer.from('not a canvas asset') },
  ], dropPoint)
  const unsupportedDialog = page.getByRole('alertdialog', { name: 'Unsupported canvas file' })
  await expect(unsupportedDialog).toBeVisible()
  await unsupportedDialog.getByRole('button', { name: 'Close' }).click()
  expect(page.url()).toBe(urlBeforeInvalidDrop)
  expect(await imageNodes()).toHaveLength(1)

  await deleteIsolatedBoard(page, isolatedBoard.id)
  await restoreBoardRecency(page, originalBoardId!)
  await context.close()
})

test('creates, governs, validates, and removes a BPMN process map', async ({ browser }) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const route = page.url().match(/\/projects\/([^/]+)\/boards\/([^/?#]+)/)
  const projectId = route?.[1]
  const originalBoardId = route?.[2]
  expect(projectId).toBeTruthy()
  expect(originalBoardId).toBeTruthy()
  const isolatedBoard = await createIsolatedBoard(page, projectId!, 'BPMN authoring e2e')
  const canvas = page.locator('.canvas-surface canvas')
  const canvasBox = await canvas.boundingBox()
  expect(canvasBox).not.toBeNull()

  await page.getByRole('button', { name: 'Add element' }).click()
  const catalog = page.getByRole('dialog', { name: 'Add to canvas' })
  await catalog.getByRole('button', { name: /BPMN process map/ }).click()
  await catalog.getByRole('button', { name: 'Choose BPMN process map' }).click()
  await page.getByRole('dialog', { name: 'Configure BPMN process map' }).getByRole('button', { name: 'Continue to canvas' }).click()
  await page.mouse.click(canvasBox!.x + canvasBox!.width / 2, canvasBox!.y + canvasBox!.height / 2)

  const content = page.getByRole('dialog', { name: 'Add process content' })
  await expect(content).toBeVisible()
  await expect(content.getByRole('heading', { name: 'Connectors' })).toBeVisible()
  await expect(content.getByRole('img', { name: 'Dotted association line preview' })).toBeVisible()
  await content.getByRole('radio', { name: /^Lane/ }).click()
  await expect(content.getByRole('heading', { name: 'Lane details' })).toBeVisible()
  await expect(content.getByLabel('Place inside')).toBeVisible()
  await expect(content.getByRole('tab', { name: /Explorer item/ })).toBeVisible()
  await expect(content.getByRole('tab', { name: /Database record/ })).toBeVisible()
  await content.getByRole('radio', { name: /^Task/ }).click()
  await content.getByLabel('Label').fill('Review invoice')
  await content.getByRole('button', { name: 'Add Task' }).click()
  const toolbar = page.getByRole('toolbar', { name: 'Selected node actions' })
  await expect(toolbar).toContainText('Review invoice')

  await toolbar.getByRole('button', { name: 'Governance controls' }).click()
  const controls = page.getByRole('complementary', { name: 'BPMN governance controls' })
  await expect(controls).toBeVisible()
  await controls.getByRole('button', { name: 'Add first control' }).click()
  await controls.getByLabel('Name').fill('Invoice approval evidence')
  await controls.getByLabel('Key control').check()
  await controls.getByRole('button', { name: 'Save controls' }).click()
  await controls.getByRole('button', { name: 'Close governance controls' }).click()
  await expect(page.locator('.sync-status')).toContainText('saved')

  await toolbar.getByRole('button', { name: 'BPMN tools' }).click()
  await page.getByRole('menuitem', { name: 'Validate' }).click()
  const findings = page.getByRole('dialog', { name: 'Validation results' })
  await expect(findings).toContainText('exactly one start event')
  await findings.getByRole('button', { name: 'Close', exact: true }).click()

  await page.getByRole('button', { name: 'Undo' }).click()
  await page.getByRole('button', { name: 'Undo' }).click()
  await expect(toolbar).toContainText('BPMN Process Map')
  await toolbar.getByRole('button', { name: 'Delete' }).click()
  await expect(page.locator('.sync-status')).toContainText('saved')

  await page.getByRole('button', { name: 'Add element' }).click()
  const importCatalog = page.getByRole('dialog', { name: 'Add to canvas' })
  await importCatalog.getByRole('button', { name: /BPMN process map/ }).click()
  await importCatalog.getByRole('button', { name: 'Choose BPMN process map' }).click()
  await page.getByRole('dialog', { name: 'Configure BPMN process map' }).getByRole('button', { name: 'Import BPMN 2.0 file…' }).click()
  const importModal = page.getByRole('dialog', { name: 'Import BPMN process' })
  await importModal.getByLabel('BPMN file').setInputFiles({
    name: 'simple-approval.bpmn', mimeType: 'application/xml',
    buffer: Buffer.from('<?xml version="1.0"?><definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL" xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI" xmlns:dc="http://www.omg.org/spec/DD/20100524/DC" xmlns:di="http://www.omg.org/spec/DD/20100524/DI" id="Defs" targetNamespace="urn:costruct:e2e:simple"><process id="P" name="Simple approval"><startEvent id="S"/><userTask id="T" name="Review"/><endEvent id="E"/><sequenceFlow id="F1" sourceRef="S" targetRef="T"/><sequenceFlow id="F2" sourceRef="T" targetRef="E"/></process><bpmndi:BPMNDiagram id="D"><bpmndi:BPMNPlane id="Plane" bpmnElement="P"><bpmndi:BPMNShape id="SS" bpmnElement="S"><dc:Bounds x="100" y="120" width="40" height="40"/></bpmndi:BPMNShape><bpmndi:BPMNShape id="ST" bpmnElement="T"><dc:Bounds x="260" y="100" width="150" height="80"/></bpmndi:BPMNShape><bpmndi:BPMNShape id="SE" bpmnElement="E"><dc:Bounds x="530" y="120" width="40" height="40"/></bpmndi:BPMNShape><bpmndi:BPMNEdge id="EF1" bpmnElement="F1"><di:waypoint x="140" y="140"/><di:waypoint x="260" y="140"/></bpmndi:BPMNEdge><bpmndi:BPMNEdge id="EF2" bpmnElement="F2"><di:waypoint x="410" y="140"/><di:waypoint x="530" y="140"/></bpmndi:BPMNEdge></bpmndi:BPMNPlane></bpmndi:BPMNDiagram></definitions>'),
  })
  await expect(importModal.getByText('Where should this process go?')).toBeVisible()
  await importModal.getByRole('button', { name: 'Click to place' }).click()
  await expect(page.getByRole('status')).toContainText('simple-approval')
  await page.mouse.click(canvasBox!.x + canvasBox!.width / 2, canvasBox!.y + canvasBox!.height / 2)
  const importReport = page.getByRole('dialog', { name: 'Import BPMN process' })
  await expect(importReport.getByText('Imported into')).toBeVisible()
  await importReport.getByRole('button', { name: 'Done' }).click()
  await expect(toolbar).toContainText('Simple approval')

  await page.mouse.click(canvasBox!.x + canvasBox!.width / 2, canvasBox!.y + canvasBox!.height / 2, { button: 'right' })
  const nodeContextMenu = page.locator('.canvas-context-menu')
  await expect(nodeContextMenu.getByText(/^Appearance(?: · \d+ nodes)?$/)).toHaveCount(0)
  await expect(nodeContextMenu.getByRole('button', { name: /^(Fill|Text|Border) color$/ })).toHaveCount(0)
  await expect(nodeContextMenu.getByLabel('Node text size in pixels')).toHaveCount(0)
  await expect(nodeContextMenu.getByRole('button', { name: 'Export', exact: true })).toBeVisible()
  await expect(nodeContextMenu.getByRole('button', { name: /Export (BPMN|PDF|draw\.io)/i })).toHaveCount(0)
  await nodeContextMenu.getByRole('button', { name: 'Export', exact: true }).click()
  const exportSubmenu = nodeContextMenu.getByRole('menu', { name: 'Export' })
  await expect(exportSubmenu.getByRole('menuitem', { name: 'BPMN…' })).toBeVisible()
  await expect(exportSubmenu.getByRole('menuitem', { name: 'PDF…' })).toBeVisible()
  await expect(exportSubmenu.getByText(/draw\.io/i)).toHaveCount(0)
  await page.keyboard.press('Escape')

  await page.getByRole('button', { name: 'Open project explorer' }).click()
  const explorer = page.getByRole('complementary', { name: 'Project explorer' })
  const items = explorer.locator('button.workspace-navigation-section').filter({ hasText: 'Items' })
  await expect(items).toHaveAttribute('aria-expanded', 'false')
  await items.click()
  const bpmnProcesses = explorer.getByRole('button', { name: /BPMN processes, \d+ processes?/ })
  await expect(bpmnProcesses).toBeVisible()
  if (await bpmnProcesses.getAttribute('aria-expanded') !== 'true') await bpmnProcesses.click()
  const simpleApproval = explorer.getByRole('button', { name: /^Simple approval(?: \(\d+\))?, 3 BPMN elements$/ }).last()
  await expect(simpleApproval).toBeVisible()
  const processElementsId = await simpleApproval.getAttribute('aria-controls')
  expect(processElementsId).toBeTruthy()
  await simpleApproval.click()
  const processElements = explorer.locator(`#${processElementsId}`)
  await expect(processElements.locator('.workspace-navigation-item-row')).toHaveCount(3)
  await expect(processElements.getByText(/BPMN Start Event/)).toBeVisible()
  await expect(processElements.getByText(/BPMN Task/)).toBeVisible()
  await expect(processElements.getByText(/BPMN End Event/)).toBeVisible()
  await explorer.getByRole('button', { name: 'Close project explorer' }).click()

  const downloadPromise = page.waitForEvent('download')
  await toolbar.getByRole('button', { name: 'Export', exact: true }).click()
  await toolbar.getByRole('menu', { name: 'Export' }).getByRole('menuitem', { name: 'BPMN' }).click()
  expect((await downloadPromise).suggestedFilename()).toMatch(/simple-approval.*\.bpmn/i)
  await expect(toolbar.getByRole('button', { name: 'Export draw.io' })).toHaveCount(0)
  const pdfDownloadPromise = page.waitForEvent('download')
  await toolbar.getByRole('button', { name: 'Export', exact: true }).click()
  await toolbar.getByRole('menu', { name: 'Export' }).getByRole('menuitem', { name: 'PDF' }).click()
  const pdfDownload = await pdfDownloadPromise
  expect(pdfDownload.suggestedFilename()).toMatch(/simple-approval.*\.pdf/i)
  const pdfBytes = await readFile(await pdfDownload.path())
  expect(pdfBytes.subarray(0, 8).toString()).toBe('%PDF-1.7')
  expect(pdfBytes.subarray(-6).toString()).toBe('%%EOF\n')
  const evidencePath = process.env.BPMN_PDF_EVIDENCE_PATH
  if (evidencePath) { await mkdir(dirname(evidencePath), { recursive: true }); await pdfDownload.saveAs(evidencePath) }
  await toolbar.getByRole('button', { name: 'BPMN tools' }).click()
  await page.getByRole('menuitem', { name: 'Validate' }).click()
  const passed = page.getByRole('dialog', { name: /^(No issues found|Process passed validation)$/ })
  await expect(passed).toBeVisible()
  await passed.getByRole('button', { name: 'Close', exact: true }).click()
  await toolbar.getByRole('button', { name: 'Delete' }).click()
  await expect(page.locator('.sync-status')).toContainText('saved')

  await page.getByRole('button', { name: 'Add element' }).click()
  const drawioCatalog = page.getByRole('dialog', { name: 'Add to canvas' })
  await drawioCatalog.getByRole('button', { name: /BPMN process map/ }).click()
  await drawioCatalog.getByRole('button', { name: 'Choose BPMN process map' }).click()
  await page.getByRole('dialog', { name: 'Configure BPMN process map' }).getByRole('button', { name: 'Import BPMN 2.0 file…' }).click()
  const drawioModal = page.getByRole('dialog', { name: 'Import BPMN process' })
  await drawioModal.getByText('Advanced import options').click()
  await drawioModal.getByLabel('Draw.io visual file').setInputFiles({
    name: 'drawio-approval.drawio', mimeType: 'application/vnd.jgraph.mxfile',
    buffer: Buffer.from(compressedDrawio(`<mxGraphModel><root><mxCell id="0"/><mxCell id="1" parent="0"/><mxCell id="process" value="Draw.io approval" data-node-type="bpmnContainer" vertex="1" parent="1"><mxGeometry x="100" y="80" width="800" height="420" as="geometry"/></mxCell><mxCell id="start" value="Start" data-node-type="bpmnStartEvent" vertex="1" parent="process"><mxGeometry x="80" y="100" width="40" height="40" as="geometry"/></mxCell><mxCell id="review" value="Review" data-node-type="bpmnTask" vertex="1" parent="process"><mxGeometry x="240" y="80" width="150" height="80" as="geometry"/></mxCell><mxCell id="end" value="End" data-node-type="bpmnEndEvent" vertex="1" parent="process"><mxGeometry x="500" y="100" width="40" height="40" as="geometry"/></mxCell><mxCell id="f1" edge="1" source="start" target="review" parent="1"><mxGeometry relative="1" as="geometry"/></mxCell><mxCell id="f2" edge="1" source="review" target="end" parent="1"><mxGeometry relative="1" as="geometry"/></mxCell></root></mxGraphModel>`)),
  })
  await expect(drawioModal.getByLabel('Draw.io visual import preview report')).toContainText('3 shapes · 2 connectors')
  await drawioModal.getByRole('button', { name: 'Click to place' }).click()
  await page.mouse.click(canvasBox!.x + canvasBox!.width / 2, canvasBox!.y + canvasBox!.height / 2)
  const drawioReport = page.getByRole('dialog', { name: 'Import BPMN process' })
  await expect(drawioReport.getByText('Imported into')).toBeVisible()
  await drawioReport.getByRole('button', { name: 'Done' }).click()
  await expect(toolbar).toContainText('Draw.io approval')
  await toolbar.getByRole('button', { name: 'Delete' }).click()
  // A stale-revision retry can briefly take the workspace through offline -> saving.
  await expect(page.locator('.sync-status')).toContainText('saved', { timeout: 15_000 })
  await deleteIsolatedBoard(page, isolatedBoard.id)
  await restoreBoardRecency(page, originalBoardId!)
  await context.close()
})

test('lane drop feedback persists subtree order and content drags expand the process', async ({ browser }) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const projectId = page.url().match(/\/projects\/([^/]+)\/boards\//)?.[1]
  expect(projectId).toBeTruthy()
  const fixture = await page.evaluate(async ({ projectId }) => {
    const token = sessionStorage.getItem('costruct-token') || ''
    const request = async (path: string, init: RequestInit = {}) => {
      const response = await fetch(`/api/v1${path}`, {
        ...init,
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}`, ...init.headers },
      })
      const body = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(`${response.status}: ${JSON.stringify(body)}`)
      return body
    }
    const board = await request('/boards', {
      method: 'POST', body: JSON.stringify({ project_id: projectId, name: 'BPMN structural interaction fixture' }),
    })
    const processId = crypto.randomUUID()
    const customerLaneId = crypto.randomUUID()
    const operationsLaneId = crypto.randomUUID()
    const reviewTaskId = crypto.randomUUID()
    const fulfilTaskId = crypto.randomUUID()
    const common = { layer_index: 0, locked: false, hidden: false }
    const nodes = [
      {
        id: processId, node_type: 'bpmnContainer', x: 160, y: 100, width: 720, height: 410,
        style: { fill: '#09111f', stroke: '#2647ff', textColor: '#e9e3d6', headerFill: '#15130e' },
        label: { text: 'Order approval', anchor: 'header', fontSize: 16 }, lift: -3, parent_node_id: null,
        payload: { bpmn_kind: 'container', bpmn_process_container_id: processId }, sort_order: 0, ...common,
      },
      {
        id: customerLaneId, node_type: 'bpmnLane', x: 176, y: 148, width: 688, height: 150,
        style: { fill: '#09111f', stroke: '#94a3b8', textColor: '#e9e3d6', headerFill: '#15130e' },
        label: { text: 'Customer', anchor: 'header', fontSize: 18 }, lift: -1, parent_node_id: processId,
        payload: { bpmn_kind: 'lane', bpmn_process_container_id: processId }, sort_order: 1, ...common,
      },
      {
        id: operationsLaneId, node_type: 'bpmnLane', x: 176, y: 306, width: 688, height: 150,
        style: { fill: '#09111f', stroke: '#94a3b8', textColor: '#e9e3d6', headerFill: '#15130e' },
        label: { text: 'Operations', anchor: 'header', fontSize: 18 }, lift: -1, parent_node_id: processId,
        payload: { bpmn_kind: 'lane', bpmn_process_container_id: processId }, sort_order: 2, ...common,
      },
      {
        id: reviewTaskId, node_type: 'bpmnTask', x: 340, y: 178, width: 160, height: 90,
        style: { fill: '#ffffff', stroke: '#2647ff', textColor: '#15130e' },
        label: { text: 'Review order', anchor: 'inside', fontSize: 16 }, lift: 0, parent_node_id: customerLaneId,
        payload: { bpmn_kind: 'task', bpmn_process_container_id: processId, bpmn_lane_id: customerLaneId }, sort_order: 3, ...common,
      },
      {
        id: fulfilTaskId, node_type: 'bpmnTask', x: 540, y: 336, width: 160, height: 90,
        style: { fill: '#ffffff', stroke: '#2647ff', textColor: '#15130e' },
        label: { text: 'Fulfil order', anchor: 'inside', fontSize: 16 }, lift: 0, parent_node_id: operationsLaneId,
        payload: { bpmn_kind: 'task', bpmn_process_container_id: processId, bpmn_lane_id: operationsLaneId }, sort_order: 4, ...common,
      },
    ]
    await request(`/boards/${board.id}/operations`, {
      method: 'POST', body: JSON.stringify({
        clientRequestId: `bpmn-structure-${crypto.randomUUID()}`,
        baseRevision: Number(board.revision) || 0,
        operations: nodes.map(({ id, ...data }) => ({ entity: 'node', action: 'create', id, data })),
      }),
    })
    return { boardId: board.id as string, token, projectId, processId, customerLaneId, operationsLaneId, reviewTaskId, fulfilTaskId }
  }, { projectId: projectId! })

  const snapshotNodes = async () => page.evaluate(async ({ boardId, token }) => {
    const response = await fetch(`/api/v1/boards/${boardId}/snapshot`, { headers: { Authorization: `Bearer ${token}` } })
    const snapshot = await response.json()
    return Object.fromEntries(snapshot.nodes.map((node: { id: string }) => [node.id, node]))
  }, fixture) as Promise<Record<string, { id: string; x: number; y: number; width: number; height: number; sort_order: number; parent_node_id: string }>>

  try {
    await page.goto(`/projects/${fixture.projectId}/boards/${fixture.boardId}`)
    await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
    const switchTo2D = page.getByRole('button', { name: 'Switch to 2D' })
    if (await switchTo2D.isVisible()) await switchTo2D.click()
    await page.getByRole('button', { name: 'Fit' }).click()
    await page.waitForTimeout(500)
    const canvas = page.locator('.canvas-surface canvas')
    const canvasBox = await canvas.boundingBox()
    expect(canvasBox).not.toBeNull()
    await expect.poll(async () => Number(await canvas.getAttribute('data-bpmn-sticky-lane-header-count') || 0)).toBe(2)
    const headers = JSON.parse(await canvas.getAttribute('data-bpmn-sticky-lane-headers') || '[]') as Array<{ id: string; minX: number; maxX: number; minY: number; maxY: number }>
    const customerHeader = headers.find((header) => header.id === fixture.customerLaneId)
    const operationsHeader = headers.find((header) => header.id === fixture.operationsLaneId)
    expect(customerHeader).toBeTruthy()
    expect(operationsHeader).toBeTruthy()

    const handleX = canvasBox!.x + (customerHeader!.minX + customerHeader!.maxX) / 2
    const handleY = canvasBox!.y + customerHeader!.minY + 14
    await page.mouse.move(handleX, handleY)
    await page.mouse.down()
    await page.mouse.move(handleX, canvasBox!.y + operationsHeader!.maxY + 18, { steps: 12 })
    const indicator = page.locator('.canvas-bpmn-lane-drop-indicator')
    await expect(indicator).toBeVisible()
    await expect(indicator).toHaveAttribute('data-drop-index', '1')
    await expect(indicator).toHaveAttribute('aria-label', 'Drop lane at position 2')
    await page.mouse.up()
    await expect(indicator).toHaveCount(0)
    await expect(page.locator('.sync-status')).toContainText('saved')
    await expect.poll(async () => {
      const nodes = await snapshotNodes()
      return nodes[fixture.operationsLaneId].y < nodes[fixture.customerLaneId].y
    }).toBe(true)

    const reordered = await snapshotNodes()
    expect(reordered[fixture.operationsLaneId].y).toBeLessThan(reordered[fixture.customerLaneId].y)
    expect(reordered[fixture.operationsLaneId].sort_order).toBeLessThan(reordered[fixture.customerLaneId].sort_order)
    expect(reordered[fixture.reviewTaskId].y - reordered[fixture.customerLaneId].y).toBe(30)

    const centres = JSON.parse(await canvas.getAttribute('data-bpmn-node-centers') || '{}') as Record<string, { x: number; y: number; visible: boolean }>
    expect(centres[fixture.fulfilTaskId]?.visible).toBe(true)
    await page.mouse.move(canvasBox!.x + centres[fixture.fulfilTaskId].x, canvasBox!.y + centres[fixture.fulfilTaskId].y)
    await page.mouse.down()
    await page.mouse.move(canvasBox!.x + canvasBox!.width - 18, canvasBox!.y + centres[fixture.fulfilTaskId].y, { steps: 16 })
    await page.mouse.up()
    await expect(page.locator('.sync-status')).toContainText('saved')
    await expect.poll(async () => (await snapshotNodes())[fixture.processId].width).toBeGreaterThan(720)

    const expanded = await snapshotNodes()
    expect(expanded[fixture.processId].width).toBeGreaterThan(720)
    expect(expanded[fixture.customerLaneId].width).toBe(expanded[fixture.operationsLaneId].width)
    expect(expanded[fixture.fulfilTaskId].x + expanded[fixture.fulfilTaskId].width).toBeLessThan(expanded[fixture.processId].x + expanded[fixture.processId].width)
  } finally {
    await page.evaluate(async ({ boardId, token }) => {
      await fetch(`/api/v1/boards/${boardId}`, { method: 'DELETE', headers: { Authorization: `Bearer ${token}` } })
    }, fixture)
    await context.close()
  }
})

test('a selected BPMN connector keeps context-menu priority over its lane', async ({ browser }) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const projectId = page.url().match(/\/projects\/([^/]+)\/boards\//)?.[1]
  expect(projectId).toBeTruthy()
  const fixture = await page.evaluate(async (projectId) => {
    const token = sessionStorage.getItem('costruct-token') || ''
    const request = async (path: string, body: unknown) => {
      const response = await fetch(`/api/v1${path}`, {
        method: 'POST', headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' }, body: JSON.stringify(body),
      })
      if (!response.ok) throw new Error(`Fixture request failed: ${response.status} ${await response.text()}`)
      return response.json()
    }
    const board = await request('/boards', { project_id: projectId, name: 'BPMN connector context-menu fixture' })
    const ids = {
      process: crypto.randomUUID(), lane: crypto.randomUUID(), source: crypto.randomUUID(), target: crypto.randomUUID(), edge: crypto.randomUUID(),
    }
    const common = { layer_index: 0, locked: false, hidden: false }
    const operations = [
      { entity: 'node', action: 'create', id: ids.process, data: {
        node_type: 'bpmnContainer', x: 100, y: 100, width: 760, height: 300, parent_node_id: null, sort_order: 0, lift: -3,
        style: { fill: '#09111f', stroke: '#2647ff', textColor: '#e9e3d6' }, label: { text: 'Approval process' },
        payload: { bpmn_process_container_id: ids.process }, ...common,
      } },
      { entity: 'node', action: 'create', id: ids.lane, data: {
        node_type: 'bpmnLane', x: 116, y: 148, width: 728, height: 220, parent_node_id: ids.process, sort_order: 1, lift: -1,
        style: { fill: '#09111f', stroke: '#94a3b8', textColor: '#e9e3d6' }, label: { text: 'Reviewer' },
        payload: { bpmn_process_container_id: ids.process }, ...common,
      } },
      { entity: 'node', action: 'create', id: ids.source, data: {
        node_type: 'bpmnTask', x: 260, y: 210, width: 160, height: 90, parent_node_id: ids.lane, sort_order: 2, lift: 0,
        style: { fill: '#ffffff', stroke: '#2647ff', textColor: '#15130e' }, label: { text: 'Review' },
        payload: { bpmn_process_container_id: ids.process, bpmn_lane_id: ids.lane }, ...common,
      } },
      { entity: 'node', action: 'create', id: ids.target, data: {
        node_type: 'bpmnTask', x: 580, y: 210, width: 160, height: 90, parent_node_id: ids.lane, sort_order: 3, lift: 0,
        style: { fill: '#ffffff', stroke: '#2647ff', textColor: '#15130e' }, label: { text: 'Approve' },
        payload: { bpmn_process_container_id: ids.process, bpmn_lane_id: ids.lane }, ...common,
      } },
      { entity: 'edge', action: 'create', id: ids.edge, data: {
        source_node_id: ids.source, target_node_id: ids.target,
        source: { port: 'right', offset: .5 }, target: { port: 'left', offset: .5 }, waypoints: [], routing: 'smoothstep',
        style: { bpmnFlow: true, bpmnFlowKind: 'sequence', stroke: '#e9e3d6' }, label: '', directed: true, rewirable: true, sort_order: 4,
      } },
    ]
    await request(`/boards/${board.id}/operations`, {
      clientRequestId: crypto.randomUUID(), baseRevision: Number(board.revision) || 0, operations,
    })
    return { boardId: board.id as string, projectId, ids, token }
  }, projectId!)

  try {
    await page.goto(`/projects/${fixture.projectId}/boards/${fixture.boardId}`)
    await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
    const switchTo2D = page.getByRole('button', { name: 'Switch to 2D' })
    if (await switchTo2D.isVisible()) await switchTo2D.click()
    await page.getByRole('button', { name: 'Fit' }).click()
    const canvas = page.locator('.canvas-surface canvas')
    await expect.poll(async () => Number(await canvas.getAttribute('data-scene-total-edge-count') || 0)).toBe(1)
    const bounds = await canvas.boundingBox()
    const centers = JSON.parse(await canvas.getAttribute('data-canvas-node-centers') || '{}') as Record<string, { x: number; y: number }>
    const source = centers[fixture.ids.source]
    const target = centers[fixture.ids.target]
    const midpoint = { x: bounds!.x + (source.x + target.x) / 2, y: bounds!.y + (source.y + target.y) / 2 }

    await page.mouse.click(midpoint.x, midpoint.y)
    await expect(page.getByRole('toolbar', { name: 'Selected edge actions' })).toBeVisible()
    await page.mouse.click(midpoint.x, midpoint.y + 8, { button: 'right' })
    const menu = page.locator('.canvas-context-menu')
    await expect(menu.getByText('Connector route', { exact: true })).toBeVisible()
    await expect(menu.getByText('BPMN process', { exact: true })).toHaveCount(0)
    await expect(menu.getByRole('menuitem', { name: 'Add lane…' })).toHaveCount(0)

    await page.keyboard.press('Escape')
    await page.mouse.click(midpoint.x, midpoint.y + 30, { button: 'right' })
    await expect(menu.getByText('BPMN process', { exact: true })).toBeVisible()
    await expect(menu.getByRole('menuitem', { name: 'Add lane…' })).toBeVisible()
  } finally {
    await page.evaluate(async ({ boardId, token }) => {
      await fetch(`/api/v1/boards/${boardId}`, { method: 'DELETE', headers: { Authorization: `Bearer ${token}` } })
    }, fixture)
    await context.close()
  }
})

test('visible BPMN lanes keep their full-name tooltip when their layer is inactive', async ({ browser }) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const projectId = page.url().match(/\/projects\/([^/]+)\/boards\//)?.[1]
  expect(projectId).toBeTruthy()
  const fixture = await page.evaluate(async (projectId) => {
    const token = sessionStorage.getItem('costruct-token') || ''
    const request = async (path: string, init: RequestInit = {}) => {
      const response = await fetch(`/api/v1${path}`, {
        ...init,
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}`, ...init.headers },
      })
      const body = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(`${response.status}: ${JSON.stringify(body)}`)
      return body
    }
    const board = await request('/boards', {
      method: 'POST', body: JSON.stringify({ project_id: projectId, name: 'Inactive BPMN lane tooltip fixture' }),
    })
    const configured = await request(`/boards/${board.id}`, {
      method: 'PATCH', body: JSON.stringify({
        layers: [
          { id: crypto.randomUUID(), name: 'Process' },
          { id: crypto.randomUUID(), name: 'Notes', isDefault: true },
        ],
      }),
    })
    const processId = crypto.randomUUID()
    const laneId = crypto.randomUUID()
    const common = { layer_index: 0, locked: false, hidden: false }
    await request(`/boards/${board.id}/operations`, {
      method: 'POST', body: JSON.stringify({
        clientRequestId: crypto.randomUUID(), baseRevision: configured.revision,
        operations: [
          { entity: 'node', action: 'create', id: processId, data: {
            node_type: 'bpmnContainer', x: 120, y: 100, width: 760, height: 320,
            style: {}, label: { text: 'Customer resolution', fontSize: 16 }, lift: -3,
            parent_node_id: null, payload: { bpmn_process_container_id: processId }, sort_order: 0, ...common,
          } },
          { entity: 'node', action: 'create', id: laneId, data: {
            node_type: 'bpmnLane', x: 136, y: 148, width: 728, height: 230,
            style: {}, label: { text: 'Customer service account resolution owner', fontSize: 16 }, lift: -1,
            parent_node_id: processId, payload: { bpmn_process_container_id: processId }, sort_order: 1, ...common,
          } },
        ],
      }),
    })
    return { boardId: board.id as string, laneId, projectId, token }
  }, projectId!)

  try {
    await page.goto(`/projects/${fixture.projectId}/boards/${fixture.boardId}`)
    await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
    const switchTo2D = page.getByRole('button', { name: 'Switch to 2D' })
    if (await switchTo2D.isVisible()) await switchTo2D.click()
    await page.getByRole('button', { name: 'Fit' }).click()
    const canvas = page.locator('.canvas-surface canvas')
    await expect.poll(async () => Number(await canvas.getAttribute('data-bpmn-sticky-lane-header-count') || 0)).toBe(1)
    const header = (JSON.parse(await canvas.getAttribute('data-bpmn-sticky-lane-headers') || '[]') as Array<{ id: string; minX: number; maxX: number; minY: number; maxY: number }>).find((entry) => entry.id === fixture.laneId)!
    const box = (await canvas.boundingBox())!
    const point = { x: box.x + (header.minX + header.maxX) / 2, y: box.y + (header.minY + header.maxY) / 2 }
    const tooltip = page.locator('.canvas-bpmn-lane-tooltip')
    await page.mouse.move(point.x, point.y)
    await expect(tooltip).toBeVisible()
    await expect(tooltip.locator('strong')).toHaveText('Customer service account resolution owner')
    await page.mouse.move(box.x + box.width - 5, box.y + box.height - 5)
    await expect(tooltip).toBeHidden()
    await page.mouse.click(point.x, point.y)
    await page.mouse.move(box.x + box.width - 5, box.y + box.height - 5)
    await expect(tooltip).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(tooltip).toBeHidden()
  } finally {
    await page.evaluate(async ({ boardId, token }) => {
      await fetch(`/api/v1/boards/${boardId}`, { method: 'DELETE', headers: { Authorization: `Bearer ${token}` } })
    }, fixture)
    await context.close()
  }
})

test('BPMN element tooltips stay readable at detail and proxy zoom and process titles open editing', async ({ browser }) => {
  test.setTimeout(75_000)
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const projectId = page.url().match(/\/projects\/([^/]+)\/boards\//)?.[1]
  expect(projectId).toBeTruthy()
  const fixture = await page.evaluate(async (projectId) => {
    const token = sessionStorage.getItem('costruct-token') || ''
    const request = async (path: string, init: RequestInit = {}) => {
      const response = await fetch(`/api/v1${path}`, { ...init, headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}`, ...init.headers } })
      const body = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(`${response.status}: ${JSON.stringify(body)}`)
      return body
    }
    const board = await request('/boards', { method: 'POST', body: JSON.stringify({ project_id: projectId, name: 'BPMN element tooltip fixture' }) })
    const processId = crypto.randomUUID()
    const laneId = crypto.randomUUID()
    const taskId = crypto.randomUUID()
    const common = { layer_index: 0, locked: false, hidden: false }
    const nodes = [
      { id: processId, node_type: 'bpmnContainer', x: 100, y: 100, width: 2600, height: 360, parent_node_id: null, sort_order: 0, lift: -3, style: { fill: '#09111f', stroke: '#2647ff', textColor: '#e9e3d6', headerFill: '#15130e' }, label: { text: 'Invoice approval process', fontSize: 18 }, payload: { bpmn_process_container_id: processId, bpmn_participant_name: 'Managed Service Provider' }, ...common },
      { id: laneId, node_type: 'bpmnLane', x: 116, y: 148, width: 2568, height: 220, parent_node_id: processId, sort_order: 1, lift: -1, style: { fill: '#09111f', stroke: '#94a3b8', textColor: '#e9e3d6' }, label: { text: 'Invoice reviewer', fontSize: 16 }, payload: { bpmn_process_container_id: processId }, ...common },
      { id: taskId, node_type: 'bpmnTask', x: 2000, y: 210, width: 160, height: 90, parent_node_id: laneId, sort_order: 2, lift: 0, style: { fill: '#ffffff', stroke: '#2647ff', textColor: '#15130e' }, label: { text: 'Confirm extracted invoice fields', fontSize: 16 }, payload: { bpmn_process_container_id: processId, bpmn_lane_id: laneId, bpmn_task_type: 'userTask' }, ...common },
    ]
    await request(`/boards/${board.id}/operations`, { method: 'POST', body: JSON.stringify({ clientRequestId: crypto.randomUUID(), baseRevision: Number(board.revision) || 0, operations: nodes.map(({ id, ...data }) => ({ entity: 'node', action: 'create', id, data })) }) })
    return { boardId: board.id as string, projectId, token, processId, laneId, taskId }
  }, projectId!)

  try {
    await page.goto(`/projects/${fixture.projectId}/boards/${fixture.boardId}`)
    await expect(page.getByRole('button', { name: /Current page:/ })).toContainText('BPMN element tooltip fixture')
    await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
    const switchTo2D = page.getByRole('button', { name: 'Switch to 2D' })
    if (await switchTo2D.isVisible()) await switchTo2D.click()
    await page.getByRole('button', { name: 'Fit' }).click()
    const canvas = page.locator('.canvas-surface canvas')
    const elementBounds = async () => (JSON.parse(await canvas.getAttribute('data-bpmn-element-hover-bounds') || '[]') as Array<{ id: string; mode: string; left: number; right: number; top: number; bottom: number }>).find((item) => item.id === fixture.taskId)!
    await expect.poll(async () => Boolean(await elementBounds())).toBe(true)
    const hoverTask = async () => {
      const bounds = await elementBounds()
      const box = (await canvas.boundingBox())!
      await page.mouse.move(box.x + (bounds.left + bounds.right) / 2, box.y + (bounds.top + bounds.bottom) / 2)
    }
    const box = (await canvas.boundingBox())!
    const tooltip = page.locator('.canvas-bpmn-element-tooltip')
    await expect.poll(async () => {
      await hoverTask()
      await page.waitForTimeout(150)
      return tooltip.isVisible()
    }).toBe(true)
    await expect(tooltip).toContainText('Confirm extracted invoice fields')
    await expect(tooltip).toContainText('User task')
    await expect(tooltip).toContainText('Lane: Invoice reviewer')
    await expect(tooltip).toContainText('Pool: Managed Service Provider')
    const evidenceDirectory = process.env.BPMN_ELEMENT_TOOLTIP_EVIDENCE_DIR
    if (evidenceDirectory) {
      await mkdir(evidenceDirectory, { recursive: true })
      await page.screenshot({ path: `${evidenceDirectory}/costruct-bpmn-tooltip-detail.png`, fullPage: true })
    }
    await page.mouse.move(box.x + box.width - 4, box.y + box.height - 4)
    await expect(tooltip).toBeHidden()

    const title = (JSON.parse(await canvas.getAttribute('data-bpmn-container-titles') || '[]') as Array<{ id: string; minX: number; maxX: number; minY: number; maxY: number }>).find((item) => item.id === fixture.processId)!
    const titleCanvasBox = (await canvas.boundingBox())!
    await page.mouse.dblclick(titleCanvasBox.x + (title.minX + title.maxX) / 2, titleCanvasBox.y + (title.minY + title.maxY) / 2)
    const editDialog = page.getByRole('dialog', { name: 'Edit process' })
    await expect(editDialog.getByLabel('Process title')).toHaveValue('Invoice approval process')
    await expect(editDialog.getByLabel('BPMN primary pool label')).toHaveCount(0)
    await editDialog.getByRole('button', { name: 'Close' }).click()

    const nodePositions = async () => page.evaluate(async ({ boardId, token, ids }) => {
      const response = await fetch(`/api/v1/boards/${boardId}/snapshot`, { headers: { Authorization: `Bearer ${token}` } })
      const snapshot = await response.json()
      return Object.fromEntries(snapshot.nodes.filter((node: { id: string }) => ids.includes(node.id)).map((node: { id: string; x: number; y: number }) => [node.id, { x: node.x, y: node.y }]))
    }, { boardId: fixture.boardId, token: fixture.token, ids: [fixture.processId, fixture.laneId, fixture.taskId] }) as Promise<Record<string, { x: number; y: number }>>
    const dragWholeProcess = async (start: { x: number; y: number }, delta: { x: number; y: number }) => {
      const before = await nodePositions()
      const commits = Number(await canvas.getAttribute('data-drag-commit-count') || 0)
      await page.mouse.move(start.x, start.y)
      await page.mouse.down()
      await page.mouse.move(start.x + delta.x, start.y + delta.y, { steps: 8 })
      await page.mouse.up()
      await expect.poll(async () => Number(await canvas.getAttribute('data-drag-commit-count') || 0)).toBe(commits + 1)
      await expect.poll(async () => {
        const current = await nodePositions()
        return Math.hypot(current[fixture.processId].x - before[fixture.processId].x, current[fixture.processId].y - before[fixture.processId].y)
      }).toBeGreaterThan(1)
      const after = await nodePositions()
      const processDelta = { x: after[fixture.processId].x - before[fixture.processId].x, y: after[fixture.processId].y - before[fixture.processId].y }
      expect(Math.hypot(processDelta.x, processDelta.y)).toBeGreaterThan(1)
      for (const id of [fixture.laneId, fixture.taskId]) {
        expect(after[id].x - before[id].x).toBeCloseTo(processDelta.x, 4)
        expect(after[id].y - before[id].y).toBeCloseTo(processDelta.y, 4)
      }
    }

    const titleScale = (title.maxY - title.minY) / 38
    const handlePoint = { x: titleCanvasBox.x + title.minX + titleScale * 24, y: titleCanvasBox.y + title.minY - titleScale * 39 }
    await page.mouse.click(handlePoint.x, handlePoint.y)
    await expect(page.getByRole('toolbar', { name: 'Selected node actions' })).toBeVisible()
    if (evidenceDirectory) await page.screenshot({ path: `${evidenceDirectory}/costruct-bpmn-title-handle-selected.png`, fullPage: true })
    await dragWholeProcess(handlePoint, { x: 84, y: 42 })

    await dragWholeProcess({
      x: titleCanvasBox.x + (title.minX + title.maxX) / 2 + 84,
      y: titleCanvasBox.y + title.minY + titleScale * 24 + 42,
    }, { x: -54, y: 36 })
    if (evidenceDirectory) await page.screenshot({ path: `${evidenceDirectory}/costruct-bpmn-title-dragged.png`, fullPage: true })

    const poolHeader = (JSON.parse(await canvas.getAttribute('data-bpmn-sticky-pool-headers') || '[]') as Array<{ id: string; minX: number; maxX: number; minY: number; maxY: number }>).find((item) => item.id === fixture.processId)!
    await page.mouse.dblclick(titleCanvasBox.x + (poolHeader.minX + poolHeader.maxX) / 2, titleCanvasBox.y + (poolHeader.minY + poolHeader.maxY) / 2)
    const poolDialog = page.getByRole('dialog', { name: 'Edit pool' })
    await expect(poolDialog.getByLabel('BPMN primary pool label')).toHaveValue('Managed Service Provider')
    await expect(poolDialog.getByLabel('Process title')).toHaveCount(0)
    await poolDialog.getByRole('button', { name: 'Close' }).click()

    if (evidenceDirectory) {
      await page.getByRole('button', { name: 'Zoom in' }).click()
      await page.getByRole('button', { name: 'Zoom in' }).click()
      await page.screenshot({ path: `${evidenceDirectory}/costruct-bpmn-title-zoomed-in.png`, fullPage: true })
    }

    for (let index = 0; index < 6 && (await elementBounds()).mode !== 'proxy'; index++) {
      await page.getByRole('button', { name: 'Zoom out' }).click()
      await page.waitForTimeout(80)
    }
    expect((await elementBounds()).mode).toBe('proxy')
    await expect.poll(async () => {
      await hoverTask()
      await page.waitForTimeout(150)
      return tooltip.isVisible()
    }).toBe(true)
    await expect(tooltip).toContainText('Confirm extracted invoice fields')
    if (evidenceDirectory) await page.screenshot({ path: `${evidenceDirectory}/costruct-bpmn-tooltip-proxy.png`, fullPage: true })
  } finally {
    await page.evaluate(async ({ boardId, token }) => {
      await fetch(`/api/v1/boards/${boardId}`, { method: 'DELETE', headers: { Authorization: `Bearer ${token}` } })
    }, fixture)
    await context.close()
  }
})

test('pool handles reorder explicit and primary participants with live gap feedback', async ({ browser }) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const projectId = page.url().match(/\/projects\/([^/]+)\/boards\//)?.[1]
  expect(projectId).toBeTruthy()
  const fixture = await page.evaluate(async (projectId) => {
    const token = sessionStorage.getItem('costruct-token') || ''
    const request = async (path: string, init: RequestInit = {}) => {
      const response = await fetch(`/api/v1${path}`, {
        ...init,
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}`, ...init.headers },
      })
      const body = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(`${response.status}: ${JSON.stringify(body)}`)
      return body
    }
    const board = await request('/boards', { method: 'POST', body: JSON.stringify({ project_id: projectId, name: 'BPMN pool reorder fixture' }) })
    const ids = Object.fromEntries(['process', 'primaryA', 'primaryB', 'primaryTask', 'poolA', 'poolALane', 'poolATask', 'poolB', 'poolBLane', 'poolBTask', 'supplier'].map((key) => [key, crypto.randomUUID()]))
    const common = { layer_index: 0, locked: false, hidden: false }
    const node = (id: string, node_type: string, x: number, y: number, width: number, height: number, parent_node_id: string | null, label: string, sort_order: number, extra: Record<string, unknown> = {}) => ({
      id, node_type, x, y, width, height, parent_node_id, sort_order, lift: node_type === 'bpmnContainer' ? -3 : node_type === 'bpmnPool' ? -2 : node_type === 'bpmnLane' ? -1 : 0,
      style: { fill: '#09111f', stroke: '#94a3b8', textColor: '#e9e3d6', headerFill: '#15130e' }, label: { text: label, fontSize: 16 },
      payload: { bpmn_process_container_id: ids.process, ...extra }, ...common,
    })
    const nodes = [
      node(ids.process, 'bpmnContainer', 120, 80, 760, 860, null, 'Pool reorder process', 0, { bpmn_participant_name: 'Primary participant' }),
      node(ids.primaryA, 'bpmnLane', 136, 128, 728, 130, ids.process, 'Primary A', 1),
      node(ids.primaryB, 'bpmnLane', 136, 266, 728, 130, ids.process, 'Primary B', 2),
      node(ids.primaryTask, 'bpmnTask', 330, 160, 150, 70, ids.primaryA, 'Primary task', 10, { bpmn_lane_id: ids.primaryA }),
      node(ids.poolA, 'bpmnPool', 144, 404, 712, 190, ids.process, 'Supplier', 3),
      node(ids.poolALane, 'bpmnLane', 160, 452, 680, 120, ids.poolA, 'Supplier lane', 11),
      node(ids.poolATask, 'bpmnTask', 350, 480, 150, 70, ids.poolALane, 'Supplier task', 12, { bpmn_lane_id: ids.poolALane }),
      node(ids.poolB, 'bpmnPool', 144, 602, 712, 190, ids.process, 'Client', 4),
      node(ids.poolBLane, 'bpmnLane', 160, 650, 680, 120, ids.poolB, 'Client lane', 13),
      node(ids.poolBTask, 'bpmnTask', 350, 678, 150, 70, ids.poolBLane, 'Client task', 14, { bpmn_lane_id: ids.poolBLane }),
      node(ids.supplier, 'bpmnPool', 144, 800, 712, 80, ids.process, 'Supplier', 5),
    ]
    await request(`/boards/${board.id}/operations`, {
      method: 'POST', body: JSON.stringify({
        clientRequestId: crypto.randomUUID(), baseRevision: Number(board.revision) || 0,
        operations: nodes.map(({ id, ...data }) => ({ entity: 'node', action: 'create', id, data })),
      }),
    })
    return { boardId: board.id as string, projectId, token, ids }
  }, projectId!)
  const snapshot = async () => page.evaluate(async ({ boardId, token }) => {
    const response = await fetch(`/api/v1/boards/${boardId}/snapshot`, { headers: { Authorization: `Bearer ${token}` } })
    const body = await response.json()
    return Object.fromEntries(body.nodes.map((item: { id: string }) => [item.id, item]))
  }, fixture) as Promise<Record<string, { id: string; x: number; y: number; sort_order: number }>>

  try {
    await page.goto(`/projects/${fixture.projectId}/boards/${fixture.boardId}`)
    await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
    const switchTo2D = page.getByRole('button', { name: 'Switch to 2D' })
    if (await switchTo2D.isVisible()) await switchTo2D.click()
    await page.getByRole('button', { name: 'Fit' }).click()
    const canvas = page.locator('.canvas-surface canvas')
    await expect.poll(async () => Number(await canvas.getAttribute('data-bpmn-sticky-pool-header-count') || 0)).toBe(4)
    const box = (await canvas.boundingBox())!
    const assertContainerIncludesPoolHeaders = async () => {
      const visibleHeaders = JSON.parse(await canvas.getAttribute('data-bpmn-sticky-pool-headers') || '[]') as Array<{ id: string; minX: number; maxX: number; minY: number; maxY: number }>
      const extensions = JSON.parse(await canvas.getAttribute('data-bpmn-container-left-extensions') || '[]') as Array<{ processId: string; left: number; top: number; right: number; bottom: number }>
      const extension = extensions.find((item) => item.processId === fixture.ids.process)
      expect(extension).toBeTruthy()
      expect(extension!.left).toBeLessThanOrEqual(Math.min(...visibleHeaders.map((item) => item.minX)) + .5)
      expect(extension!.right).toBeGreaterThan(extension!.left)
      return visibleHeaders
    }
    let headers = await assertContainerIncludesPoolHeaders()
    const evidenceDirectory = process.env.BPMN_CONTAINER_EVIDENCE_DIR
    if (evidenceDirectory) {
      await mkdir(evidenceDirectory, { recursive: true })
      await page.screenshot({ path: `${evidenceDirectory}/costruct-bpmn-container-fit.png`, fullPage: true })
    }
    await page.getByRole('button', { name: 'Zoom in' }).click()
    await expect.poll(async () => (await assertContainerIncludesPoolHeaders()).length).toBe(4)
    if (evidenceDirectory) await page.screenshot({ path: `${evidenceDirectory}/costruct-bpmn-container-zoomed.png`, fullPage: true })
    await page.getByRole('button', { name: 'Zoom out' }).click()
    headers = JSON.parse(await canvas.getAttribute('data-bpmn-sticky-pool-headers') || '[]')
    const poolEvidenceDirectory = process.env.BPMN_POOL_DRAG_EVIDENCE_DIR
    if (poolEvidenceDirectory) {
      await mkdir(poolEvidenceDirectory, { recursive: true })
      await page.screenshot({ path: `${poolEvidenceDirectory}/collapsed-pool-initial.png`, fullPage: true })
    }
    const supplierBefore = await snapshot()
    const collapsedHandles = JSON.parse(await canvas.getAttribute('data-bpmn-collapsed-pool-drag-handles') || '[]') as Array<{ id: string; minX: number; maxX: number; minY: number; maxY: number }>
    const supplierHandle = collapsedHandles.find((item) => item.id === fixture.ids.supplier)!
    expect(supplierHandle).toBeTruthy()
    expect(supplierHandle.maxX - supplierHandle.minX).toBe(32)
    expect(supplierHandle.maxY - supplierHandle.minY).toBe(32)
    const supplierFrom = {
      x: box.x + (supplierHandle.minX + supplierHandle.maxX) / 2,
      y: box.y + (supplierHandle.minY + supplierHandle.maxY) / 2,
    }
    const supplierTo = {
      x: supplierFrom.x,
      y: box.y + Math.max(4, Math.min(...headers.map((item) => item.minY)) - 18),
    }
    await page.mouse.move(supplierFrom.x, supplierFrom.y)
    await page.mouse.down()
    await page.mouse.move(supplierTo.x, supplierTo.y, { steps: 14 })
    const indicator = page.locator('.canvas-bpmn-pool-drop-indicator')
    await expect(indicator).toBeVisible()
    await expect(indicator).toHaveAttribute('data-drop-index', '0')
    await expect.poll(async () => {
      const positions = JSON.parse(await canvas.getAttribute('data-node-drag-live-node-positions') || '[]') as Array<{ id: string; y: number }>
      return positions.find((item) => item.id === fixture.ids.primaryA)?.y
    }).not.toBe(supplierBefore[fixture.ids.primaryA].y)
    if (poolEvidenceDirectory) await page.screenshot({ path: `${poolEvidenceDirectory}/collapsed-pool-active-gap.png`, fullPage: true })
    await page.keyboard.press('Escape')
    await page.mouse.up()
    await expect(indicator).toHaveCount(0)
    await expect.poll(async () => (await snapshot())[fixture.ids.supplier].y).toBe(supplierBefore[fixture.ids.supplier].y)

    await page.mouse.move(supplierFrom.x, supplierFrom.y)
    await page.mouse.down()
    await page.mouse.move(supplierTo.x, supplierTo.y, { steps: 14 })
    await expect(indicator).toHaveAttribute('data-drop-index', '0')
    await page.mouse.up()
    await expect(page.locator('.sync-status')).toContainText('saved')
    await expect.poll(async () => {
      const nodes = await snapshot()
      return nodes[fixture.ids.supplier].y < nodes[fixture.ids.primaryA].y
    }).toBe(true)
    if (poolEvidenceDirectory) await page.screenshot({ path: `${poolEvidenceDirectory}/collapsed-pool-completed.png`, fullPage: true })

    await page.reload()
    await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
    await page.getByRole('button', { name: 'Fit' }).click()
    await expect.poll(async () => Number(await canvas.getAttribute('data-bpmn-sticky-pool-header-count') || 0)).toBe(4)
    headers = JSON.parse(await canvas.getAttribute('data-bpmn-sticky-pool-headers') || '[]')
    const primary = headers.find((item) => item.id === fixture.ids.process)!
    const client = headers.find((item) => item.id === fixture.ids.poolB)!
    const from = { x: box.x + (client.minX + client.maxX) / 2, y: box.y + client.minY + Math.min(14, (client.maxY - client.minY) / 2) }
    const to = { x: from.x, y: box.y + primary.minY - 18 }
    await page.mouse.move(from.x, from.y)
    await page.mouse.down()
    await page.mouse.move(to.x, to.y, { steps: 14 })
    await expect(indicator).toBeVisible()
    await expect(indicator).toHaveAttribute('data-drop-index', '1')
    await expect(indicator).toHaveAttribute('aria-label', 'Drop pool at position 2')
    await expect.poll(async () => {
      const positions = JSON.parse(await canvas.getAttribute('data-node-drag-live-node-positions') || '[]') as Array<{ id: string; y: number }>
      return positions.find((item) => item.id === fixture.ids.poolA)?.y
    }).not.toBe(404)
    await page.mouse.up()
    await expect(indicator).toHaveCount(0)
    await expect(page.locator('.sync-status')).toContainText('saved')
    await expect.poll(async () => {
      const nodes = await snapshot()
      return nodes[fixture.ids.poolB].y < nodes[fixture.ids.primaryA].y && nodes[fixture.ids.primaryA].y < nodes[fixture.ids.poolA].y
    }).toBe(true)
    const afterExplicit = await snapshot()
    expect(afterExplicit[fixture.ids.poolBTask].y - afterExplicit[fixture.ids.poolB].y).toBe(76)

    await page.reload()
    await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
    await page.getByRole('button', { name: 'Fit' }).click()
    await expect.poll(async () => Number(await canvas.getAttribute('data-bpmn-sticky-pool-header-count') || 0)).toBe(4)
    const reorderedHeaders = JSON.parse(await canvas.getAttribute('data-bpmn-sticky-pool-headers') || '[]') as Array<{ id: string; minX: number; maxX: number; minY: number; maxY: number }>
    const reorderedPrimary = reorderedHeaders.find((item) => item.id === fixture.ids.process)!
    const lowest = reorderedHeaders.reduce((value, item) => Math.max(value, item.maxY), 0)
    const primaryFrom = { x: box.x + (reorderedPrimary.minX + reorderedPrimary.maxX) / 2, y: box.y + reorderedPrimary.minY + 14 }
    await page.mouse.move(primaryFrom.x, primaryFrom.y)
    await page.mouse.down()
    await page.mouse.move(primaryFrom.x, box.y + lowest + 22, { steps: 14 })
    await expect(indicator).toHaveAttribute('data-drop-index', '3')
    await page.mouse.up()
    await expect(page.locator('.sync-status')).toContainText('saved')
    await expect.poll(async () => {
      const nodes = await snapshot()
      return nodes[fixture.ids.poolA].y < nodes[fixture.ids.primaryA].y
    }).toBe(true)
  } finally {
    await page.evaluate(async ({ boardId, token }) => {
      await fetch(`/api/v1/boards/${boardId}`, { method: 'DELETE', headers: { Authorization: `Bearer ${token}` } })
    }, fixture)
    await context.close()
  }
})

test('repairs header spacing from the toolbar, keeps sticky rails and applies clearance during auto layout', async ({ browser }) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const projectId = page.url().match(/\/projects\/([^/]+)\/boards\//)![1]
  const fixture = await page.evaluate(async (projectId) => {
    const token = sessionStorage.getItem('costruct-token') || ''
    const request = async (path: string, body?: unknown) => {
      const response = await fetch(`/api/v1${path}`, { method: body ? 'POST' : 'GET', headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined })
      const result = await response.json()
      if (!response.ok) throw new Error(JSON.stringify(result))
      return result
    }
    const board = await request('/boards', { project_id: projectId, name: 'Header spacing regression' })
    const [root, lane, start, task, end] = Array.from({ length: 5 }, () => crypto.randomUUID())
    const node = (id: string, node_type: string, text: string, x: number, y: number, width: number, height: number, parent_node_id: string | null) => ({ entity: 'node', action: 'create', id, data: { node_type, x, y, width, height, parent_node_id, label: { text, fontSize: 16 }, style: {}, payload: { bpmn_process_container_id: root, ...(parent_node_id === lane ? { bpmn_lane_id: lane } : {}) }, lift: node_type === 'bpmnContainer' ? -3 : node_type === 'bpmnLane' ? -1 : 0, layer_index: 0, hidden: false, locked: false, sort_order: 0 } })
    const edge = (source: string, target: string) => ({ entity: 'edge', action: 'create', id: crypto.randomUUID(), data: { source_node_id: source, target_node_id: target, source: { port: 'right' }, target: { port: 'left' }, waypoints: [], style: { bpmnFlow: true, bpmnFlowKind: 'sequence' }, routing: 'smoothstep', label: '', directed: true, rewirable: true, sort_order: 0 } })
    await request(`/boards/${board.id}/operations`, { clientRequestId: crypto.randomUUID(), baseRevision: board.revision, operations: [node(root, 'bpmnContainer', 'Header spacing', 160, 100, 760, 300, null), node(lane, 'bpmnLane', 'GDS', 176, 148, 728, 230, root), node(start, 'bpmnStartEvent', 'Template preparation required', 210, 190, 36, 36, lane), node(task, 'bpmnTask', 'Prepare template', 430, 170, 160, 80, lane), node(end, 'bpmnEndEvent', 'Template ready', 700, 190, 36, 36, lane), edge(start, task), edge(task, end)] })
    return { boardId: board.id, root, lane, start, token }
  }, projectId)
  await page.goto(`/projects/${projectId}/boards/${fixture.boardId}`)
  await expect(page.getByText('Some BPMN content overlaps lane headers.')).toHaveCount(0)
  const switchTo2D = page.getByRole('button', { name: 'Switch to 2D' })
  if (await switchTo2D.isVisible()) await switchTo2D.click()
  await page.getByRole('button', { name: 'Fit', exact: true }).click()
  const canvas = page.locator('.canvas-surface canvas')
  await expect.poll(async () => Number(await canvas.getAttribute('data-bpmn-sticky-lane-header-count') || 0)).toBe(1)
  const header = JSON.parse(await canvas.getAttribute('data-bpmn-sticky-lane-headers') || '[]')[0]
  const box = (await canvas.boundingBox())!
  const scale = (header.maxX - header.minX) / 74
  await page.mouse.click(box.x + header.maxX + 90 * scale, box.y + header.minY - 24 * scale)
  const toolbar = page.getByRole('toolbar', { name: 'Selected node actions' })
  await toolbar.getByRole('button', { name: 'Repair header spacing' }).click()
  await expect(page.getByRole('dialog', { name: 'Repair header spacing' })).toHaveCount(0)
  await expect(page.locator('.sync-status')).toContainText('saved')
  const snapshot = () => page.evaluate(async ({ boardId, token }) => (await fetch(`/api/v1/boards/${boardId}/snapshot`, { headers: { Authorization: `Bearer ${token}` } })).json(), fixture)
  const repaired = await snapshot()
  const repairedStart = repaired.nodes.find((node: { id: string }) => node.id === fixture.start)
  const repairedLane = repaired.nodes.find((node: { id: string }) => node.id === fixture.lane)
  expect(repairedStart.x).toBeGreaterThanOrEqual(repairedLane.x + 224 + 12 + 72)
  await page.getByRole('button', { name: 'Undo', exact: true }).click()
  await expect(page.getByText('Some BPMN content overlaps lane headers.')).toHaveCount(0)
  await toolbar.getByRole('button', { name: 'Auto layout', exact: true }).click()
  await expect(page.locator('.sync-status')).toContainText('saved')
  const autoLaidOut = await snapshot()
  const autoStart = autoLaidOut.nodes.find((node: { id: string }) => node.id === fixture.start)
  const autoLane = autoLaidOut.nodes.find((node: { id: string }) => node.id === fixture.lane)
  expect(autoStart.x).toBeGreaterThanOrEqual(autoLane.x + 224 + 12 + 72)
  const response = page.waitForResponse((item) => item.request().method() === 'POST' && item.url().includes('/export'))
  const download = page.waitForEvent('download')
  await toolbar.getByRole('button', { name: 'Export', exact: true }).click()
  await toolbar.getByRole('menuitem', { name: 'PDF', exact: true }).click()
  expect((await response).ok()).toBe(true)
  expect((await readFile(await (await download).path())).subarray(0, 8).toString()).toBe('%PDF-1.7')
  await page.screenshot({ path: 'test-results/bpmn-spacing-success.png', fullPage: true })
  await context.close()
})
