import { expect, test } from '@playwright/test'
import { mkdir, writeFile, readFile } from 'node:fs/promises'
import { resolve } from 'node:path'
import { execFileSync } from 'node:child_process'

const evidenceRoot=resolve(process.env.EXPORT_PARITY_EVIDENCE_DIR || '../artifacts/export-parity-2026-11-05')
const python=resolve('../backend/.venv/bin/python')
const fixture='/e2e/fixtures/export-parity/'
async function save(path:string,result:{data:number[]}) { await writeFile(path,Buffer.from(result.data));return path }
function compare(reference:string,actual:string,diff:string) {
  const result=JSON.parse(execFileSync(python,['-c',`
from PIL import Image,ImageChops
import json,sys
left=Image.open(sys.argv[1]).convert('RGB');right=Image.open(sys.argv[2]).convert('RGB')
if left.size!=right.size: print(json.dumps({'sameSize':False,'reference':left.size,'actual':right.size}));sys.exit(0)
delta=ImageChops.difference(left,right);pixels=list(delta.get_flattened_data());changed=sum(max(p)>32 for p in pixels)
delta.point(lambda v:min(255,v*4)).save(sys.argv[3])
print(json.dumps({'sameSize':True,'changedFraction':changed/len(pixels),'meanDifference':sum(sum(p) for p in pixels)/(len(pixels)*3)}))
`,reference,actual,diff],{encoding:'utf8'}))
  expect(result.sameSize,JSON.stringify(result)).toBe(true)
  expect(result.changedFraction,JSON.stringify(result)).toBeLessThan(.001)
  return result
}


// Browser screenshots and SVG foreignObject rasterization use different text
// antialiasing. Keep the raw difference, then permit at most one pixel of edge
// displacement for HTML overlays only. Canvas-rendered comparisons stay strict.
function compareHtml(reference:string,actual:string,diff:string) {
  const result=JSON.parse(execFileSync(python,['-c',`
from PIL import Image,ImageChops
import json,sys
a=Image.open(sys.argv[1]).convert('RGB');b=Image.open(sys.argv[2]).convert('RGB')
assert a.size==b.size
raw=ImageChops.difference(a,b);raw.point(lambda v:min(255,v*4)).save(sys.argv[3])
def mask(delta):
 r,g,b=delta.split();return ImageChops.lighter(ImageChops.lighter(r,g),b).point(lambda v:255 if v>32 else 0)
def unmatched(a,b):
 best=mask(ImageChops.difference(a,b))
 for x in [-1,0,1]:
  for y in [-1,0,1]:best=ImageChops.darker(best,mask(ImageChops.difference(a,ImageChops.offset(b,x,y))))
 return sum(v>0 for v in best.get_flattened_data())/(a.width*a.height)
print(json.dumps({'rawChangedFraction':sum(max(v)>32 for v in raw.get_flattened_data())/(a.width*a.height),'unmatchedWithinOnePixel':max(unmatched(a,b),unmatched(b,a))}))
`,reference,actual,diff],{encoding:'utf8'}))
  expect(result.rawChangedFraction,JSON.stringify(result)).toBeLessThan(.04)
  expect(result.unmatchedWithinOnePixel,JSON.stringify(result)).toBeLessThan(.006)
  return result
}

for(const scenario of ['shapes','labels','groups','bpmn','data','images','visibility','dense']) for(const mode of ['dark','light']) {
  test(`${scenario} ${mode}: canvas / PNG / SVG / PDF parity`,async({page})=>{
    test.setTimeout(120000)
    const dir=resolve(evidenceRoot,`${scenario}-${mode}`);await mkdir(dir,{recursive:true})
    const errors:string[]=[];page.on('pageerror',error=>errors.push(error.stack || error.message))
    await page.goto(`${fixture}?scenario=${scenario}&mode=${mode}`)
    await expect(page.locator('body')).toHaveAttribute('data-ready','true')
    const initial=await page.evaluate(()=>JSON.stringify({board:window.exportParityFixture.store.doc.board,camera:window.exportParityFixture.store.$camera.get(),selection:[...window.exportParityFixture.store.$selection.get().nodes],revision:window.exportParityFixture.store.$revision.get()}))
    const reference=await page.evaluate(()=>window.exportParityFixture.reference())
    await save(resolve(dir,'canvas-reference.png'),reference)
    await page.locator('#canvas-host').screenshot({path:resolve(dir,'canvas-browser.png')})
    const viewport=await page.evaluate(()=>window.exportParityFixture.output('png',{scope:'viewport'}))
    await save(resolve(dir,'viewport.png'),viewport)
    const pngDiff=compare(resolve(dir,'canvas-reference.png'),resolve(dir,'viewport.png'),resolve(dir,'png-difference.png'))
    const svg=await page.evaluate(()=>window.exportParityFixture.output('svg',{scope:'viewport'}))
    const svgPath=await save(resolve(dir,'viewport.svg'),svg)
    const svgText=await readFile(svgPath,'utf8')
    const embedded=svgText.match(/href="data:image\/png;base64,([^"]+)"/)
    expect(embedded).not.toBeNull()
    await writeFile(resolve(dir,'svg-image.png'),Buffer.from(embedded![1],'base64'))
    const svgDiff=compare(resolve(dir,'canvas-reference.png'),resolve(dir,'svg-image.png'),resolve(dir,'svg-difference.png'))
    const pdf=await page.evaluate(()=>window.exportParityFixture.output('pdf',{scope:'viewport',pdf:{resolution:1,pageSize:'full'}}))
    const pdfPath=await save(resolve(dir,'viewport.pdf'),pdf)
    execFileSync('pdfimages',['-png',pdfPath,resolve(dir,'pdf-image')])
    const pdfDiff=compare(resolve(dir,'canvas-reference.png'),resolve(dir,'pdf-image-000.png'),resolve(dir,'pdf-difference.png'))
    execFileSync('pdftoppm',['-f','1','-singlefile','-scale-to','1100','-png',pdfPath,resolve(dir,'pdf-page')])
    const full=await page.evaluate(()=>window.exportParityFixture.output('png',{scope:'full'}))
    await save(resolve(dir,'full-canvas.png'),full)
    const manifest=await page.evaluate(()=>window.exportParityFixture.manifest())
    expect(manifest.nodes).not.toContain('Hidden sentinel');expect(manifest.nodes).not.toContain('Hidden layer sentinel')
    const final=await page.evaluate(()=>JSON.stringify({board:window.exportParityFixture.store.doc.board,camera:window.exportParityFixture.store.$camera.get(),selection:[...window.exportParityFixture.store.$selection.get().nodes],revision:window.exportParityFixture.store.$revision.get()}))
    await writeFile(resolve(dir,'checks.json'),JSON.stringify({scenario,mode,manifest,pngDiff,svgDiff,pdfDiff,errors},null,2))
    expect(final).toBe(initial);expect(errors).toEqual([])
  })
}

test('selection, hidden content, deletion, undo and redo use the current document',async({page})=>{
  const dir=resolve(evidenceRoot,'membership');await mkdir(dir,{recursive:true})
  await page.goto(`${fixture}?scenario=visibility&mode=dark`)
  await expect(page.locator('body')).toHaveAttribute('data-ready','true')
  await page.evaluate(()=>window.exportParityFixture.select(['Rounded rectangle','Circle']))
  const selection=await page.evaluate(()=>window.exportParityFixture.manifest('selection'))
  expect(selection.nodes.sort()).toEqual(['Circle','Rounded rectangle']);expect(selection.edges).toEqual(['Elbow'])
  await save(resolve(dir,'selection.png'),await page.evaluate(()=>window.exportParityFixture.output('png',{scope:'selection'})))
  await page.evaluate(()=>window.exportParityFixture.remove('Offscreen rectangle'))
  expect((await page.evaluate(()=>window.exportParityFixture.manifest())).nodes).not.toContain('Offscreen rectangle')
  await save(resolve(dir,'after-delete.png'),await page.evaluate(()=>window.exportParityFixture.output('png',{scope:'full'})))
  await page.evaluate(()=>window.exportParityFixture.undo())
  expect((await page.evaluate(()=>window.exportParityFixture.manifest())).nodes).toContain('Offscreen rectangle')
  await save(resolve(dir,'after-undo.png'),await page.evaluate(()=>window.exportParityFixture.output('png',{scope:'full'})))
  await page.evaluate(()=>window.exportParityFixture.redo())
  expect((await page.evaluate(()=>window.exportParityFixture.manifest())).nodes).not.toContain('Offscreen rectangle')
  await save(resolve(dir,'after-redo.png'),await page.evaluate(()=>window.exportParityFixture.output('png',{scope:'full'})))
})

test('collapsed database groups stay collapsed in exported images',async({page})=>{
  const dir=resolve(evidenceRoot,'collapsed-data');await mkdir(dir,{recursive:true})
  await page.goto(`${fixture}?scenario=data&mode=dark`)
  await expect(page.locator('body')).toHaveAttribute('data-ready','true')
  await page.evaluate(()=>window.exportParityFixture.collapse())
  await save(resolve(dir,'canvas.png'),await page.evaluate(()=>window.exportParityFixture.reference()))
  await save(resolve(dir,'export.png'),await page.evaluate(()=>window.exportParityFixture.output('png',{scope:'viewport'})))
  const diff=compare(resolve(dir,'canvas.png'),resolve(dir,'export.png'),resolve(dir,'difference.png'))
  await writeFile(resolve(dir,'checks.json'),JSON.stringify(diff,null,2))
})

test('PDF fit, tiled, resolution and transparency options preserve the rendered scene',async({page})=>{
  test.setTimeout(90000)
  const dir=resolve(evidenceRoot,'options');await mkdir(dir,{recursive:true})
  await page.goto(`${fixture}?scenario=visibility&mode=light`)
  await expect(page.locator('body')).toHaveAttribute('data-ready','true')
  for(const layout of ['fit','tiled']){
    const pdf=await page.evaluate(layout=>window.exportParityFixture.output('pdf',{scope:'full',pdf:{resolution:2,pageSize:'a4',orientation:'landscape',layout}}),layout)
    const path=await save(resolve(dir,`a4-${layout}.pdf`),pdf)
    execFileSync('pdftoppm',['-f','1','-singlefile','-scale-to','1100','-png',path,resolve(dir,`a4-${layout}`)])
    const info=execFileSync('pdfinfo',[path],{encoding:'utf8'});await writeFile(resolve(dir,`a4-${layout}.txt`),info)
    const pages=Number(info.match(/Pages:\s+(\d+)/)?.[1]);expect(pages).toBeGreaterThan(layout==='tiled'?1:0);if(layout==='fit')expect(pages).toBe(1)
  }
  const png=await page.evaluate(()=>window.exportParityFixture.output('png',{scope:'viewport',png:{resolution:2,transparent:true}}))
  await save(resolve(dir,'transparent-2x.png'),png)
  const alpha=JSON.parse(execFileSync(python,['-c',"from PIL import Image;import json,sys;im=Image.open(sys.argv[1]);print(json.dumps({'size':im.size,'alpha':im.convert('RGBA').getextrema()[3]}))",resolve(dir,'transparent-2x.png')],{encoding:'utf8'}))
  expect(alpha.size).toEqual([2000,1440]);expect(alpha.alpha[0]).toBe(0);expect(alpha.alpha[1]).toBe(255)
})


async function loginForParity(page:any) {
  await page.goto('/login')
  await page.getByRole('button',{name:/^(Enter demo|Sign in)$/}).first().waitFor()
  if(await page.getByRole('button',{name:'Enter demo',exact:true}).isVisible()) await page.getByRole('button',{name:'Enter demo',exact:true}).click()
  else { await page.getByLabel('Email',{exact:true}).fill('demo@example.com');await page.getByLabel('Password',{exact:true}).fill('demo-password');await page.getByRole('button',{name:'Sign in',exact:true}).click() }
  await expect(page.getByRole('heading',{name:/^(Projects|Your projects\.)$/})).toBeVisible()
}
async function exportDialog(page:any) {
  await page.getByRole('button',{name:'Project actions',exact:true}).click()
  await page.getByRole('menuitem',{name:'Export',exact:true}).click()
  const dialog=page.getByRole('dialog',{name:/^Export /});await expect(dialog).toBeVisible();return dialog
}
async function saveUiExport(page:any,format:string,dir:string,scope='full') {
  const dialog=await exportDialog(page)
  await dialog.getByRole('button',{name:new RegExp(`^${format} `)}).click()
  await dialog.getByLabel('Scope').selectOption(scope)
  await dialog.getByLabel('Export theme').selectOption('dark')
  const version=dialog.getByLabel('Create a project version first');if(await version.count()) await version.uncheck()
  if(format==='PNG') await dialog.getByLabel(/^Resolution/).selectOption('1')
  if(format==='PDF') {await dialog.getByLabel(/^PDF quality/).selectOption('2');await dialog.getByLabel(/^Page size/).selectOption('full')}
  await page.screenshot({path:resolve(dir,`dialog-${format.toLowerCase()}.png`)})
  const downloadPromise=page.waitForEvent('download')
  await dialog.getByRole('button',{name:`Export ${format}`,exact:true}).click()
  const download=await downloadPromise
  const path=resolve(dir,`browser-export.${format.toLowerCase()}`);await download.saveAs(path)
  if(format==='PDF') execFileSync('pdftoppm',['-f','1','-singlefile','-scale-to','1200','-png',path,resolve(dir,'browser-pdf-page')])
  return path
}

for(const kind of ['mixed','bpmn','database','timeline']) test(`MCP creation and real browser editing: ${kind} exports`,async({page})=>{
  test.setTimeout(120000)
  const fixtures=JSON.parse(await readFile(resolve(evidenceRoot,'mcp-fixtures.json'),'utf8'))
  const dir=resolve(evidenceRoot,`mcp-browser-${kind}`);await mkdir(dir,{recursive:true})
  const errors:string[]=[];page.on('pageerror',error=>errors.push(error.stack||error.message))
  await loginForParity(page)
  const boardId=kind==='mixed'?fixtures.mixedBoardId:kind==='bpmn'?fixtures.bpmnResult.boardId:kind==='timeline'?fixtures.timelineBoardId:fixtures.databaseBoardId
  await page.goto(`/projects/${fixtures.projectId}/boards/${boardId}`)
  await expect(page.getByRole('toolbar',{name:'Canvas tools',exact:true})).toBeVisible()
  const to2d=page.getByRole('button',{name:'Switch to 2D',exact:true});if(await to2d.isVisible())await to2d.click()
  await page.getByRole('button',{name:'Fit',exact:true}).click()
  await page.screenshot({path:resolve(dir,'01-mcp-created-board.png')})
  console.log(kind, 'MCP board opened in the browser')
  if(kind==='timeline') {
    const canvas=page.locator('.canvas-surface canvas'), table=page.locator('.timeline-object-table').first()
    const canvasBox=await canvas.boundingBox(), tableBox=await table.boundingBox()
    expect(tableBox).not.toBeNull()
    const clip={x:Math.floor(tableBox!.x),y:Math.floor(tableBox!.y),width:Math.ceil(tableBox!.width),height:Math.ceil(tableBox!.height)}
    await page.screenshot({path:resolve(dir,'table-reference.png'),clip})
    const png=await saveUiExport(page,'PNG',dir,'viewport')
    execFileSync(python,['-c',"from PIL import Image;import sys;im=Image.open(sys.argv[1]);x,y,w,h=map(int,sys.argv[3:]);im.crop((x,y,x+w,y+h)).save(sys.argv[2])",png,resolve(dir,'table-export.png'),String(clip.x-Math.floor(canvasBox!.x)),String(clip.y-Math.floor(canvasBox!.y)),String(clip.width),String(clip.height)])
    const diff=compareHtml(resolve(dir,'table-reference.png'),resolve(dir,'table-export.png'),resolve(dir,'table-difference.png'))
    await writeFile(resolve(dir,'table-checks.json'),JSON.stringify(diff,null,2))
  }
  if(kind==='mixed') {
    const canvas=page.locator('.canvas-surface canvas');const box=await canvas.boundingBox();expect(box).not.toBeNull()
    await page.getByRole('button',{name:'Rectangle',exact:true}).click()
    await page.mouse.click(box!.x+box!.width*.60,box!.y+box!.height*.50)
    await expect(page.getByRole('toolbar',{name:'Selected node actions',exact:true})).toBeVisible()
    await expect(page.locator('.sync-status')).toContainText('saved')
    await page.mouse.click(box!.x+box!.width*.60,box!.y+box!.height*.50,{button:'right'})
    await page.getByRole('menuitem',{name:'Edit label',exact:true}).click()
    await page.screenshot({path:resolve(dir,'02-inline-editor.png')})
    await page.getByLabel('Node label',{exact:true}).fill('Browser edited rectangle')
    await page.getByLabel('Node label',{exact:true}).press('Enter')
    await expect(page.locator('.sync-status')).toContainText('saved')
    await page.screenshot({path:resolve(dir,'02-browser-created-and-renamed.png')})
    console.log(kind, 'browser rectangle created and renamed')
    const dialog=await exportDialog(page)
    await dialog.getByText(/Review canvas objects/).click()
    const target=dialog.locator(`[data-export-node-id="${fixtures.nodeIds['Offscreen MCP rectangle']}"]`)
    await expect(target).toBeVisible();await target.click()
    await expect(dialog).toBeHidden()
    await expect(page.getByRole('toolbar',{name:'Selected node actions',exact:true})).toBeVisible()
    const rect=await canvas.boundingBox()
    await expect.poll(async()=>{const data=JSON.parse(await canvas.getAttribute('data-canvas-node-centers')||'{}');const point=data[fixtures.nodeIds['Offscreen MCP rectangle']];return Boolean(point&&point.x>0&&point.y>0&&point.x<rect!.width&&point.y<rect!.height)}).toBe(true)
    await page.screenshot({path:resolve(dir,'03-offscreen-node-revealed.png')})
    console.log(kind, 'offscreen node revealed and selected')
    await page.getByRole('toolbar',{name:'Selected node actions',exact:true}).getByRole('button',{name:'Delete',exact:true}).click()
    await expect(page.locator('.sync-status')).toContainText('saved')
    await page.screenshot({path:resolve(dir,'04-offscreen-node-deleted.png')})
    await page.getByRole('button',{name:'Fit',exact:true}).click()
  }
  for(const format of ['PNG','PDF','SVG','VSDX','JSON']) {
    const path=await saveUiExport(page,format,dir)
    expect((await readFile(path)).length).toBeGreaterThan(50)
    console.log(kind, format, 'downloaded')
    if(format==='JSON') {
      const document=JSON.parse(await readFile(path,'utf8'))
      if(kind==='mixed') {
        expect(document.board.nodes[fixtures.nodeIds['Offscreen MCP rectangle']]).toBeUndefined()
        expect(Object.values(document.board.nodes).some((node:any)=>node.label.text==='Browser edited rectangle')).toBe(true)
        expect(document.board.nodes[fixtures.nodeIds['MCP circle']].node_type).toBe('circle')
      }
      await writeFile(resolve(dir,'export-inventory.json'),JSON.stringify({nodeIds:Object.keys(document.board.nodes),edgeIds:Object.keys(document.board.edges)},null,2))
    }
  }
  await page.reload()
  await expect(page.getByRole('toolbar',{name:'Canvas tools',exact:true})).toBeVisible()
  await page.screenshot({path:resolve(dir,'05-reloaded-board.png')})
  expect(errors).toEqual([])
})


test('objects omitted from the saved paint order remain visible, selectable and exportable',async({page})=>{
  const dir=resolve(evidenceRoot,'missing-order');await mkdir(dir,{recursive:true})
  await page.goto(`${fixture}?scenario=shapes&missingOrder=true&mode=dark`)
  await expect(page.locator('body')).toHaveAttribute('data-ready','true')
  await save(resolve(dir,'canvas.png'),await page.evaluate(()=>window.exportParityFixture.reference()))
  await save(resolve(dir,'export.png'),await page.evaluate(()=>window.exportParityFixture.output('png',{scope:'viewport'})))
  compare(resolve(dir,'canvas.png'),resolve(dir,'export.png'),resolve(dir,'difference.png'))
  const centers=JSON.parse(await page.locator('.project-canvas').getAttribute('data-canvas-node-centers')||'{}')
  expect(centers.Circle).toBeDefined()
  const circle=await page.evaluate(()=>window.exportParityFixture.manifest());expect(circle.nodes).toContain('Circle')
})

test('zoomed-out BPMN events keep their circular footprint in the canvas and capture',async({page})=>{
  const dir=resolve(evidenceRoot,'low-zoom-events');await mkdir(dir,{recursive:true})
  await page.goto(`${fixture}?scenario=bpmn&mode=dark&zoom=0.5`)
  await expect(page.locator('body')).toHaveAttribute('data-ready','true')
  await save(resolve(dir,'canvas.png'),await page.evaluate(()=>window.exportParityFixture.reference()))
  await save(resolve(dir,'export.png'),await page.evaluate(()=>window.exportParityFixture.output('png',{scope:'viewport'})))
  compare(resolve(dir,'canvas.png'),resolve(dir,'export.png'),resolve(dir,'difference.png'))
  const footprint=JSON.parse(execFileSync(python,['-c',"from PIL import Image;import json,sys;im=Image.open(sys.argv[1]).convert('RGB');print(json.dumps({'corner':im.getpixel((351,341)),'center':im.getpixel((360,350))}))",resolve(dir,'export.png')],{encoding:'utf8'}))
  expect(Math.max(...footprint.corner)).toBeLessThan(180);expect(Math.min(...footprint.center)).toBeGreaterThan(180)
})

for(const view of [{name:'panned',query:'panX=115&panY=-75'},{name:'perspective',query:'pitch=0.95&yaw=0.25'}]) test(`${view.name} current view retains its camera in exported images`,async({page})=>{
  const dir=resolve(evidenceRoot,view.name);await mkdir(dir,{recursive:true})
  await page.goto(`${fixture}?scenario=shapes&mode=dark&${view.query}`)
  await expect(page.locator('body')).toHaveAttribute('data-ready','true')
  await save(resolve(dir,'canvas.png'),await page.evaluate(()=>window.exportParityFixture.reference()))
  await page.locator('#canvas-host').screenshot({path:resolve(dir,'browser.png')})
  await save(resolve(dir,'export.png'),await page.evaluate(()=>window.exportParityFixture.output('png',{scope:'viewport'})))
  const diff=compare(resolve(dir,'canvas.png'),resolve(dir,'export.png'),resolve(dir,'difference.png'))
  await writeFile(resolve(dir,'checks.json'),JSON.stringify(diff,null,2))
})

test('full-canvas framing includes an entire long external label',async({page})=>{
 const dir=resolve(evidenceRoot,'long-label');await mkdir(dir,{recursive:true})
 await page.goto(`${fixture}?scenario=long-label&mode=dark`)
 await expect(page.locator('body')).toHaveAttribute('data-ready','true')
 await save(resolve(dir,'canvas.png'),await page.evaluate(()=>window.exportParityFixture.reference()))
 const frame=await page.evaluate(()=>window.exportParityFixture.frame())
 expect(frame.width).toBeGreaterThan(300)
 const x=500+frame.x,y=360+frame.y
 execFileSync(python,['-c',"from PIL import Image;import sys;x,y,w,h=map(int,sys.argv[3:]);Image.open(sys.argv[1]).crop((x,y,x+w,y+h)).save(sys.argv[2])",resolve(dir,'canvas.png'),resolve(dir,'reference-crop.png'),String(x),String(y),String(frame.width),String(frame.height)])
 await save(resolve(dir,'export.png'),await page.evaluate(()=>window.exportParityFixture.output('png',{scope:'full'})))
 const diff=compare(resolve(dir,'reference-crop.png'),resolve(dir,'export.png'),resolve(dir,'difference.png'))
 await writeFile(resolve(dir,'checks.json'),JSON.stringify({frame,diff},null,2))
})
