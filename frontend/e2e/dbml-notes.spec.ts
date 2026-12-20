import { expect, test, type Page } from '@playwright/test'
const fixture = '/e2e/fixtures/dbml-notes/'
async function control(page: Page, id: string, label: string) {
  await page.evaluate(() => (window as any).dbmlFixture.settle())
  await expect.poll(() => page.evaluate(({ id, label }) => { try { return (window as any).dbmlFixture.text(id).includes(label) } catch { return false } }, { id, label })).toBe(true)
  return page.evaluate(({ id, label }) => (window as any).dbmlFixture.control(id, label), { id, label })
}
async function hover(page: Page, id: string, label: string) { const p=await control(page,id,label);await page.mouse.move(p.x,p.y);await expect(page.getByRole('tooltip')).toBeVisible() }
const saved = (page: Page) => page.evaluate(() => (window as any).dbmlFixture.board())

test.beforeEach(async ({page}) => {
  await page.goto(fixture)
  await expect(page.locator('body')).toHaveAttribute('data-ready','true')
})

for (const [mode,pitch] of [['flat',Math.PI/2],['perspective',1.05]] as const) {
  test(`${mode}: logical details hover and expansion are temporary`,async ({page})=>{
    await page.evaluate(pitch=>(window as any).dbmlFixture.view('logical',pitch),pitch)
    const before=await saved(page)
    await hover(page,'table','+')
    await expect(page.locator('.canvas-dbml-notes-tooltip__heading')).toHaveText('public.very_long_table_title_to_truncate')
    await expect(page.getByRole('tooltip')).toContainText('ABOUT THIS TABLE')
    await expect(page.getByRole('tooltip')).not.toContainText('Full column note')
    await expect(page.getByRole('tooltip')).not.toContainText('TABLE METADATA')
    const plus=await control(page,'table','+');await page.mouse.click(plus.x,plus.y)
    await expect.poll(()=>page.evaluate(()=>(window as any).dbmlFixture.expanded())).toEqual(['table'])
    await hover(page,'table','−')
    await expect(page.getByRole('tooltip')).not.toContainText('Full column note')
    await expect(page.getByRole('tooltip')).not.toContainText('TABLE METADATA')
    const minus=await control(page,'table','−');await page.mouse.click(minus.x,minus.y)
    await expect.poll(()=>page.evaluate(()=>(window as any).dbmlFixture.expanded())).toEqual([])
    expect(await saved(page)).toBe(before)
  })
  test(`${mode}: conceptual preview, full notes and collapsed-group tooltip`,async ({page})=>{
    await page.evaluate(pitch=>(window as any).dbmlFixture.view('conceptual',pitch),pitch)
    await page.evaluate(()=>(window as any).dbmlFixture.collapse())
    const before=await saved(page)
    const text=await page.evaluate(()=>(window as any).dbmlFixture.text('table'))
    expect(text.some((value:string)=>value.startsWith('First line')&&value.endsWith('…'))).toBe(true)
    expect(text.some((value:string)=>value.endsWith('…')&&value.includes('very_long_table'))).toBe(true)
    await hover(page,'table','i')
    const notes=await page.evaluate(()=>(window as any).dbmlFixture.notes)
    await expect(page.locator('.canvas-dbml-notes-tooltip__heading')).toHaveText('very_long_table_title_to_truncate')
    await expect(page.locator('.canvas-dbml-notes-tooltip__body')).toHaveText(notes)
    expect(await page.evaluate(()=>(window as any).dbmlFixture.manipulation())).toBeNull()
    const plus=await control(page,'table','+');await page.mouse.click(plus.x,plus.y)
    await expect.poll(()=>page.evaluate(()=>(window as any).dbmlFixture.expanded())).toEqual(['table'])
    await expect.poll(()=>page.evaluate(()=>(window as any).dbmlFixture.text('table'))).toContain(notes)
    const expanded=await page.evaluate(()=>(window as any).dbmlFixture.text('table'))
    expect(expanded.some((value:string)=>value.startsWith('First line')&&value.endsWith('…'))).toBe(true)
    await hover(page,'group','i')
    await expect(page.locator('.canvas-dbml-notes-tooltip__heading')).toHaveText('A very long group title with no icon overlap')
    await expect(page.locator('.canvas-dbml-notes-tooltip__body')).toHaveText('  Full group notes.\nSecond group line.\n')
    expect(await saved(page)).toBe(before)
    await page.screenshot({ path: test.info().outputPath('notes-expanded.png') })
  })
  test(`${mode}: expanded notes drag with the card and cancel without saving`,async({page})=>{
    await page.evaluate(pitch=>(window as any).dbmlFixture.view('conceptual',pitch),pitch)
    const plus=await control(page,'table','+');await page.mouse.click(plus.x,plus.y)
    await expect.poll(()=>page.evaluate(()=>(window as any).dbmlFixture.expanded())).toEqual(['table'])
    const before=await saved(page)
    const initialInfo = await control(page, 'table', 'i')
    const point=await page.evaluate(()=>{const f=(window as any).dbmlFixture;const n=f.store.doc.board.nodes.table;return f.engine.screenFromWorld(n.x+80,n.y+100,f.engine.nodeHeight(n))})
    await page.mouse.move(point.x,point.y);await page.mouse.down();await page.mouse.move(point.x+45,point.y+25,{steps:5})
    await expect.poll(()=>page.evaluate(()=>(window as any).dbmlFixture.manipulation())).toBe('node')
    await expect.poll(async () => { const position = await control(page, 'table', 'i'); return Math.hypot(position.x-initialInfo.x, position.y-initialInfo.y) }).toBeGreaterThan(20)
    await page.locator('canvas').dispatchEvent('pointercancel',{pointerId:1,pointerType:'mouse',isPrimary:true,buttons:0,bubbles:true,clientX:point.x+45,clientY:point.y+25})
    await page.mouse.up()
    await expect.poll(()=>page.evaluate(()=>(window as any).dbmlFixture.manipulation())).toBeNull()
    expect(await saved(page)).toBe(before)
    await hover(page,'table','i')
  })
}

test('tooltip stays scrollable within the viewport and dismisses through its lifecycle',async({page})=>{
  await page.evaluate(()=>(window as any).dbmlFixture.note('Long notes\n'.repeat(100)))
  await page.evaluate(()=>(window as any).dbmlFixture.camera({panX:450}))
  await hover(page,'table','i')
  const tooltip=page.getByRole('tooltip')
  const bounds=await tooltip.boundingBox();expect(bounds).not.toBeNull()
  const viewport=page.viewportSize()!
  expect(bounds!.x).toBeGreaterThanOrEqual(0);expect(bounds!.y).toBeGreaterThanOrEqual(0)
  expect(bounds!.x+bounds!.width).toBeLessThanOrEqual(viewport.width);expect(bounds!.y+bounds!.height).toBeLessThanOrEqual(viewport.height)
  await tooltip.hover();await page.mouse.wheel(0,250)
  await expect.poll(()=>tooltip.evaluate(el=>el.scrollTop)).toBeGreaterThan(0)
  await expect(tooltip).toBeVisible()
  await page.keyboard.press('Escape');await expect(tooltip).toBeHidden()
  await hover(page,'table','i');await page.mouse.move(5,5);await expect(tooltip).toBeHidden()
  await hover(page,'table','i');await page.evaluate(()=>(window as any).dbmlFixture.camera({zoom:1.15,panX:20,panY:10}));await expect(tooltip).toBeHidden()
  await hover(page,'table','i');await page.evaluate(()=>(window as any).dbmlFixture.view('logical',1.05));await expect(tooltip).toBeHidden()
  await hover(page,'table','+');await page.evaluate(()=>(window as any).dbmlFixture.remove());await expect(tooltip).toBeHidden()
})

test('empty notes keep controls and narrow cards reserve space for long titles',async({page})=>{
  for(const note of ['', ' \n ']) {
    await page.evaluate(note=>(window as any).dbmlFixture.note(note,105),note)
    await hover(page,'table','i');await expect(page.locator('.canvas-dbml-notes-tooltip__heading')).toHaveText('very_long_table_title_to_truncate');await expect(page.locator('.canvas-dbml-notes-tooltip__body')).toHaveText('No table notes')
    const info=await control(page,'table','i'),plus=await control(page,'table','+')
    expect(plus.x-info.x).toBeGreaterThanOrEqual(20)
  }
  await page.evaluate(()=>{const f=(window as any).dbmlFixture;f.store.doc.board.nodes.group.payload.dbmlGroupNote=' \n ';f.engine.requestRender();return f.settle()})
  await hover(page,'group','i');await expect(page.locator('.canvas-dbml-notes-tooltip__heading')).toHaveText('A very long group title with no icon overlap');await expect(page.locator('.canvas-dbml-notes-tooltip__body')).toHaveText('No group notes')
})

test('expanded notes remain rendered when their header moves beyond the viewport', async ({ page }) => {
  await page.evaluate(() => (window as any).dbmlFixture.note('Visible expanded notes line.\n'.repeat(65)))
  const plus = await control(page, 'table', '+'); await page.mouse.click(plus.x, plus.y)
  await control(page, 'table', '−')
  await page.evaluate(async () => { const f = (window as any).dbmlFixture; await f.camera({ panY: -650 }); f.engine.requestRender(); await f.settle() })
  await expect.poll(() => page.evaluate(() => { try { return (window as any).dbmlFixture.text('table').some((text: string) => text.includes('Visible expanded notes line.\n')) } catch { return false } })).toBe(true)
  const picked = await page.evaluate(() => { const f = (window as any).dbmlFixture; const node = f.store.doc.board.nodes.table; return f.engine.hitNodes(node.x + 30, node.y + 500).map((n: any) => n.id) })
  expect(picked).toContain('table')
})
