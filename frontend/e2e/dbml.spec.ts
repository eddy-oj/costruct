import { expect, test, type BrowserContext, type Locator, type Page } from '@playwright/test'

const monacoSource = (editor: Locator) => editor.locator('.monaco-editor')

async function appendToMonacoSource(page: Page, editor: Locator, value: string) {
  const input = monacoSource(editor).locator('textarea.inputarea')
  await expect(input).toBeAttached()
  await input.focus()
  await page.keyboard.press('Control+End')
  await page.keyboard.insertText(value)
}

async function loginAndOpen(context: BrowserContext): Promise<Page> {
  const page = await context.newPage()
  await page.goto('/login')
  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await page.getByRole('button', { name: 'Open Projects' }).click()
  await expect(page.getByRole('heading', { name: 'Your projects' })).toBeVisible()
  await page.locator('.projects-home__project-card:not(.is-loading)').first().click()
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
  return page
}

async function cleanPreviousDbmlFixtures(page: Page) {
  await page.getByRole('button', { name: 'Open project explorer' }).click()
  const explorer = page.getByRole('complementary', { name: 'Project explorer' })
  const databases = explorer.getByRole('button', { name: /^Databases/ })
  if (!await databases.count()) {
    await explorer.getByRole('button', { name: 'Close project explorer' }).click()
    return
  }
  if (await databases.getAttribute('aria-expanded') !== 'true') await databases.click()
  for (let index = 0; index < 20; index += 1) {
    const fixtures = explorer.locator('.workspace-navigation-dbml-directory').filter({ hasText: 'DBML E2E ' })
    const count = await fixtures.count()
    if (!count) break
    await fixtures.first().locator('.workspace-navigation-timeline-directory__header > .workspace-navigation-item-folder').click({ button: 'right' })
    await page.getByRole('menu').getByRole('menuitem', { name: 'Delete', exact: true }).click()
    await page.getByRole('dialog').getByRole('button', { name: 'Delete item', exact: true }).click()
    await expect(fixtures).toHaveCount(count - 1, { timeout: 10_000 })
  }
  await explorer.getByRole('button', { name: 'Close project explorer' }).click()
}

test('previews Databricks Delta DDL through the lazy browser adapter', async ({ browser }) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  await page.getByRole('button', { name: 'Add element' }).click()
  await page.getByRole('dialog', { name: 'Add to canvas' }).getByTestId('add-database').click()
  await page.getByRole('dialog', { name: 'Add a database' }).getByRole('button', { name: /Design a new database/ }).click()
  const create = page.getByRole('dialog', { name: 'New database' })
  await create.getByTestId('create-database-import-ddl').click()
  const importer = page.getByRole('dialog', { name: 'Import DDL for new database' })
  await importer.getByTestId('dbml-ddl-import-dialect').selectOption('databricks')
  await importer.getByTestId('dbml-ddl-import-input').fill(`
    CREATE TABLE analytics.sales.orders (
      order_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      attributes MAP<STRING, STRING> COMMENT 'Source -- attributes',
      amount DECIMAL(18, 2) NOT NULL
    ) USING DELTA PARTITIONED BY (order_id);
  `)
  await importer.getByTestId('dbml-ddl-import-convert').click()
  await expect(importer.getByTestId('dbml-ddl-import-preview')).toHaveValue(/Table analytics_sales\.orders/, { timeout: 10_000 })
  await expect(importer.getByTestId('dbml-ddl-import-preview')).toHaveValue(/Databricks type: MAP<STRING, STRING>; Source -- attributes/)
  await importer.getByTestId('dbml-ddl-import-use').click()
  await expect(create).toContainText('1 imported table ready')
  await create.getByRole('button', { name: 'Close new database' }).click()
  await context.close()
})

test('imports DDL into a database container and manages DBML versions', async ({ browser }) => {
  test.setTimeout(120_000)
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  await cleanPreviousDbmlFixtures(page)
  const databaseName = `DBML E2E ${Date.now()}`

  await page.getByRole('button', { name: 'Add element' }).click()
  await page.getByRole('dialog', { name: 'Add to canvas' }).getByTestId('add-database').click()
  await page.getByRole('dialog', { name: 'Add a database' }).getByRole('button', { name: /Design a new database/ }).click()

  const create = page.getByRole('dialog', { name: 'New database' })
  await create.getByTestId('create-database-name-input').fill(databaseName)
  await create.getByTestId('create-database-import-ddl').click()

  const importer = page.getByRole('dialog', { name: 'Import DDL for new database' })
  await importer.getByTestId('dbml-ddl-import-input').fill(`
CREATE TABLE customers (
  id BIGSERIAL PRIMARY KEY,
  email VARCHAR(255) NOT NULL UNIQUE
);
CREATE TABLE orders (
  id BIGSERIAL PRIMARY KEY,
  customer_id BIGINT NOT NULL,
  CONSTRAINT orders_customer_fk FOREIGN KEY (customer_id) REFERENCES customers(id)
);`)
  await importer.getByTestId('dbml-ddl-import-convert').click()
  await expect(importer.getByTestId('dbml-ddl-import-preview')).toHaveValue(/customers/, { timeout: 20_000 })
  await importer.getByTestId('dbml-ddl-import-use').click()
  await expect(create).toContainText('2 imported tables ready')
  await create.getByTestId('create-database-submit').click()

  await expect(page.getByRole('status')).toContainText(`Click on canvas to add ${databaseName}`)
  const canvas = page.locator('.canvas-surface canvas')
  const bounds = await canvas.boundingBox()
  expect(bounds).not.toBeNull()
  await page.mouse.click(bounds!.x + bounds!.width * 0.82, bounds!.y + bounds!.height * 0.14)

  const editor = page.getByTestId('dbml-editor-panel')
  await expect(editor).toBeVisible()
  await expect(monacoSource(editor)).toContainText(/customers/)
  await expect(page.getByRole('toolbar', { name: 'Selected node actions' })).toContainText(databaseName)
  await expect(page.locator('.sync-status')).toContainText('saved')

  await editor.getByLabel('New DBML source tab').click()
  const newSourceTab = page.getByRole('dialog', { name: 'New source tab' })
  await newSourceTab.getByLabel('Tab name').fill('Billing')
  await newSourceTab.getByRole('button', { name: 'Create tab' }).click()
  await editor.getByLabel('Rename Billing source tab').click()
  const renameSourceTab = editor.getByLabel('Rename Billing source tab')
  await renameSourceTab.fill('Domains')
  await renameSourceTab.press('Enter')
  await expect(editor.getByRole('tab', { name: 'Domains' })).toBeVisible()
  await editor.getByTestId('dbml-apply-changes-btn').click()
  await expect(editor.getByRole('status')).toContainText('DBML source organization applied to the canvas')
  await expect(page.locator('.sync-status')).toContainText('saved')

  await editor.getByRole('button', { name: 'Close DBML editor' }).click()
  const canvasNavigator = page.getByRole('region', { name: 'Canvas object navigator' })
  await canvasNavigator.getByRole('button', { name: 'Next canvas object' }).focus()
  await canvasNavigator.getByRole('button', { name: 'Next canvas object' }).click()
  const tableActions = page.getByRole('toolbar', { name: 'Selected node actions' })
  await expect(tableActions.getByRole('button', { name: 'Isolate relationships' })).toBeVisible()
  await tableActions.getByRole('button', { name: 'Isolate relationships' }).click()
  const neighborhood = page.getByRole('dialog', { name: /public\.(customers|orders)/ })
  await expect(neighborhood).toContainText('1 directly related table')
  await expect(neighborhood).toContainText('public.customers')
  await expect(neighborhood).toContainText('public.orders')
  await neighborhood.getByRole('button', { name: 'Close table neighborhood' }).click()

  const selectedTableId = await page.evaluate(async () => {
    const token = sessionStorage.getItem('costruct-token') || ''
    const boardId = location.pathname.match(/\/boards\/([^/]+)/)?.[1] || ''
    const response = await fetch(`/api/v1/boards/${boardId}/snapshot`, { headers: { Authorization: `Bearer ${token}` } })
    const snapshot = await response.json()
    return snapshot.nodes.find((node: { node_type: string; payload: Record<string, unknown> }) => node.node_type === 'dbmlTable' && node.payload.dbmlTableName === 'customers')?.id as string
  })
  const nodeCenters = JSON.parse(await canvas.getAttribute('data-canvas-node-centers') || '{}') as Record<string, { x: number; y: number }>
  const selectedTableCenter = nodeCenters[selectedTableId]
  expect(selectedTableCenter).toBeTruthy()
  await page.mouse.click(bounds!.x + selectedTableCenter.x, bounds!.y + selectedTableCenter.y, { button: 'right' })
  const isolateContextAction = page.getByRole('button', { name: 'Show related tables…' })
  await expect(isolateContextAction).toBeVisible()
  await isolateContextAction.click()
  await expect(page.getByRole('dialog', { name: /public\.customers/ })).toContainText('public.orders')
  await page.getByRole('button', { name: 'Close table neighborhood' }).click()
  await tableActions.getByRole('button', { name: 'Open DBML' }).click()
  await expect(editor).toBeVisible()

  await editor.getByRole('button', { name: 'Schema', exact: true }).click()
  await editor.locator('.dbml-groups-section > summary').click()
  await editor.getByRole('button', { name: 'New group' }).click()
  const groupDialog = page.getByRole('dialog', { name: 'New table group' })
  await groupDialog.getByLabel('Name').fill('Core domain')
  await groupDialog.getByRole('checkbox', { name: 'public.customers' }).check()
  await groupDialog.getByRole('button', { name: 'Create group' }).click()
  await editor.getByRole('tab', { name: 'Domains' }).click()
  await expect(monacoSource(editor)).toContainText('TableGroup')
  await editor.getByTestId('dbml-apply-changes-btn').click()
  await page.getByTestId('dbml-confirm-apply-btn').click()
  await expect(editor.getByRole('status')).toContainText('Schema applied to the canvas')
  await expect.poll(async () => page.evaluate(async () => {
    const token = sessionStorage.getItem('costruct-token') || ''
    const boardId = location.pathname.match(/\/boards\/([^/]+)/)?.[1] || ''
    const response = await fetch(`/api/v1/boards/${boardId}/snapshot`, { headers: { Authorization: `Bearer ${token}` } })
    const snapshot = await response.json()
    return snapshot.nodes.some((node: { node_type: string; label?: { text?: string } }) => node.node_type === 'dbmlTableGroup' && node.label?.text === 'Core domain')
  })).toBe(true)

  await editor.getByRole('button', { name: 'Instances', exact: true }).click()
  await expect(editor.getByTestId('dbml-instance-designer')).toBeVisible()
  await editor.getByTestId('dbml-add-example-row').click()
  const exampleEmail = editor.getByLabel('email, example row 1')
  await expect(exampleEmail).toHaveValue('person1@example.com')
  await exampleEmail.fill('e2e.customer@example.com')
  await expect(page.locator('.sync-status')).toContainText('saved')

  await editor.getByRole('button', { name: /Versions/ }).click()
  await expect(editor).toContainText('Uncommitted schema changes')
  await editor.getByRole('button', { name: 'Commit version' }).click()
  const commit = page.getByRole('dialog', { name: 'Commit V0001' })
  await commit.getByLabel('Optional name').fill('Imported order schema')
  await commit.getByLabel('Change reason').fill('Baseline imported from PostgreSQL DDL')
  await commit.getByRole('button', { name: 'Commit version', exact: true }).click()
  await expect(editor).toContainText('V0001')
  await expect(editor).toContainText('Matches latest committed version')

  await editor.getByRole('button', { name: 'Instances', exact: true }).click()
  await editor.getByLabel('email, example row 1').fill('changed@example.com')
  await editor.getByRole('button', { name: 'Editor', exact: true }).click()
  await appendToMonacoSource(page, editor, '\n\nTable payments {\n  id bigint [pk]\n  order_id bigint [not null]\n}\n')
  await editor.getByTestId('dbml-apply-changes-btn').click()
  await page.getByTestId('dbml-confirm-apply-btn').click()
  await expect(editor.getByRole('status')).toContainText('Schema applied to the canvas')
  await editor.getByRole('button', { name: /Versions/ }).click()
  await expect(editor).toContainText('Uncommitted schema changes')
  await editor.getByRole('button', { name: 'V0001' }).click()
  await editor.getByRole('button', { name: 'Restore' }).click()
  await expect(monacoSource(editor)).not.toContainText(/Table payments/)
  await editor.getByRole('button', { name: 'Instances', exact: true }).click()
  await expect(editor.getByLabel('email, example row 1')).toHaveValue('e2e.customer@example.com')

  await page.getByRole('button', { name: 'Open project explorer' }).click()
  const explorer = page.getByRole('complementary', { name: 'Project explorer' })
  const databases = explorer.getByRole('button', { name: /^Databases/ })
  if (await databases.getAttribute('aria-expanded') !== 'true') await databases.click()
  const database = explorer.getByRole('button', { name: `${databaseName}, 2 database tables` })
  await expect(database).toBeVisible()
  await database.click()
  await expect(explorer.getByText('public.customers', { exact: true })).toBeVisible()
  await expect(explorer.getByText('public.orders', { exact: true })).toBeVisible()

  const persistClick = async (button: Locator) => {
    await Promise.all([
      page.waitForResponse((response) => response.url().includes(`/projects/`) && response.url().endsWith('/preferences') && response.request().method() === 'PUT'),
      button.click(),
    ])
  }
  const persistResize = async (handle: Locator, deltaX: number) => {
    const box = await handle.boundingBox()
    expect(box).not.toBeNull()
    await Promise.all([
      page.waitForResponse((response) => response.url().endsWith('/preferences') && response.request().method() === 'PUT'),
      page.mouse.move(box!.x + box!.width / 2, box!.y + box!.height / 2).then(() => page.mouse.down()).then(() => page.mouse.move(box!.x + box!.width / 2 + deltaX, box!.y + box!.height / 2)).then(() => page.mouse.up()),
    ])
  }
  const persistReset = async (handle: Locator) => {
    await Promise.all([
      page.waitForResponse((response) => response.url().endsWith('/preferences') && response.request().method() === 'PUT'),
      handle.dblclick(),
    ])
  }

  await persistClick(explorer.getByRole('button', { name: 'Pin Explorer pane' }))
  await persistResize(explorer.getByRole('separator', { name: 'Explorer pane' }), 36)
  const explorerWidth = await explorer.evaluate((element) => element.getBoundingClientRect().width)

  await persistClick(editor.getByRole('button', { name: 'Pin DBML pane' }))
  await persistResize(editor.getByRole('separator', { name: 'DBML pane' }), -44)
  const dbmlWidth = await editor.evaluate((element) => element.getBoundingClientRect().width)
  await editor.getByRole('button', { name: 'Close DBML editor' }).click()

  await page.getByRole('button', { name: 'Project actions' }).click()
  await page.getByRole('menu', { name: 'Project actions menu' }).getByRole('menuitem', { name: /Versions/ }).click()
  const projectVersions = page.getByRole('complementary', { name: 'Project version history' })
  await persistClick(projectVersions.getByRole('button', { name: 'Pin Versions pane' }))
  await persistResize(projectVersions.getByRole('separator', { name: 'Versions pane' }), -40)
  const versionsWidth = await projectVersions.evaluate((element) => element.getBoundingClientRect().width)

  await page.reload()
  const reopenedEditor = page.getByTestId('dbml-editor-panel')
  const reopenedExplorer = page.getByRole('complementary', { name: 'Project explorer' })
  const reopenedVersions = page.getByRole('complementary', { name: 'Project version history' })
  await expect(reopenedEditor).toBeVisible()
  await expect(reopenedExplorer).toBeVisible()
  await expect(reopenedVersions).toBeVisible()
  await expect.poll(() => reopenedEditor.evaluate((element) => element.getBoundingClientRect().width)).toBeCloseTo(dbmlWidth, 0)
  await expect.poll(() => reopenedExplorer.evaluate((element) => element.getBoundingClientRect().width)).toBeCloseTo(explorerWidth, 0)
  await expect.poll(() => reopenedVersions.evaluate((element) => element.getBoundingClientRect().width)).toBeCloseTo(versionsWidth, 0)

  await persistReset(reopenedEditor.getByRole('separator', { name: 'DBML pane' }))
  await persistClick(reopenedEditor.getByRole('button', { name: 'Unpin DBML pane' }))
  await reopenedEditor.getByRole('button', { name: 'Close DBML editor' }).click()
  await persistReset(reopenedVersions.getByRole('separator', { name: 'Versions pane' }))
  await persistClick(reopenedVersions.getByRole('button', { name: 'Unpin Versions pane' }))
  await reopenedVersions.getByRole('button', { name: 'Close version history' }).click()
  await persistReset(reopenedExplorer.getByRole('separator', { name: 'Explorer pane' }))
  await persistClick(reopenedExplorer.getByRole('button', { name: 'Unpin Explorer pane' }))
  await reopenedExplorer.getByRole('button', { name: 'Close project explorer' }).click()

  await page.getByRole('button', { name: 'Open project explorer' }).click()
  const cleanupExplorer = page.getByRole('complementary', { name: 'Project explorer' })
  const cleanupDatabases = cleanupExplorer.getByRole('button', { name: /^Databases/ })
  if (await cleanupDatabases.getAttribute('aria-expanded') !== 'true') await cleanupDatabases.click()
  const fixture = cleanupExplorer.locator('.workspace-navigation-dbml-directory').filter({ hasText: databaseName })
  await fixture.dispatchEvent('contextmenu', { button: 2, buttons: 2, bubbles: true, cancelable: true })
  const deleteItem = page.getByRole('menu').getByRole('menuitem', { name: 'Delete', exact: true })
  await expect(deleteItem).toBeVisible()
  await deleteItem.click()
  await page.getByRole('dialog').getByRole('button', { name: 'Delete item', exact: true }).click()
  await expect(fixture).toHaveCount(0)
  await expect(page.locator('.sync-status')).toContainText('saved')
  await context.close()
})
