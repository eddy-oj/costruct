import { expect, test, type Page } from '@playwright/test'

async function setup(page: Page) {
 await page.goto('/login')
 await page.evaluate(async()=>{
  const load=(path:string)=>import(/* @vite-ignore */path)
  const [{createCanvasStore},{makeBpmnNode},{CanvasEngine},{DEFAULT_APP_THEME},ReactModule,ReactDom,{Toolbar},{BpmnContentDialog}]=await Promise.all([
   load('/src/canvas/engine/store.ts'),load('/src/canvas/bpmn.ts'),load('/src/canvas/engine/CanvasEngine.ts'),load('/src/theme/costructTheme.ts'),load('/node_modules/.vite/deps/react.js'),load('/node_modules/.vite/deps/react-dom_client.js'),load('/src/canvas/Toolbar.tsx'),load('/src/canvas/BpmnContentDialog.tsx'),
  ])
  const React=ReactModule.default || ReactModule,createRoot=(ReactDom.default || ReactDom).createRoot
  document.body.replaceChildren()
  const host=document.createElement('div');host.style.cssText='position:absolute;inset:0';document.body.append(host)
  const ui=document.createElement('div');document.body.append(ui)
  const p=makeBpmnNode({id:'p',boardId:'board',kind:'bpmnContainer',label:'Process',x:100,y:100,processId:'p'});p.width=900;p.height=500
  const lanes=['a','b'].map((id,i)=>({...makeBpmnNode({id,boardId:'board',kind:'bpmnLane',label:i?'Operations':'Customer',x:116,y:148+i*180,parentId:'p',processId:'p',sortOrder:i+1}),width:868,height:164}))
  const tasks=lanes.map((l,i)=>makeBpmnNode({id:'task'+i,boardId:'board',kind:'bpmnTask',label:'Task '+i,x:360,y:l.y+40,parentId:l.id,processId:'p',laneId:l.id}))
  const other={...makeBpmnNode({id:'other',boardId:'board',kind:'bpmnTask',label:'Other layer',x:500,y:200,processId:'none'}),layer_index:1}
  const camera={focusX:550,focusY:300,zoom:1,pitch:Math.PI/2,yaw:0,distance:1200,panX:0,panY:0}
  const nodes=[p,...lanes,...tasks,other]
  const board={id:'board',name:'Board',revision:0,camera,layers:[{id:'zero',name:'Operations'},{id:'one',name:'Other'}],nodes:Object.fromEntries(nodes.map(n=>[n.id,n])),edges:{},order:nodes.map(n=>n.id)}
  const store=createCanvasStore(board),root=createRoot(ui)
  const render=(ids?:string[])=>root.render(React.createElement(React.Fragment,null,React.createElement(Toolbar,{store,onInsert:()=>render([])}),ids?React.createElement(BpmnContentDialog,{store,container:store.doc.board.nodes.p,initialKind:'bpmnPool',initialAdoptLaneIds:ids,onClose:()=>render(),onInsert:async(v:any)=>{const {planPoolCreation}=await load('/src/canvas/bpmnPoolCreation.ts');store.actions.createPoolFromLanes(planPoolCreation(store.doc.board,'p',v.label,v.adoptLaneIds));render()}}):null))
  const engine=new CanvasEngine({host,store,snapshot:store.data.snapshot,theme:DEFAULT_APP_THEME.canvas,onCreateBpmnPoolFromLanes:(ids:string[])=>render(ids),onAddBpmnContent:()=>render([])})
  await engine.mount();render()
  ;(window as any).spaceFixture={store,engine,host,render}
 })
 await expect(page.locator('canvas')).toBeVisible()
}
async function screenPoint(page:Page,x:number,y:number){return page.evaluate(async({x,y})=>{const path='/src/canvas/cameraTransform.ts';const {createCameraProjector}=await import(/* @vite-ignore */path);const {store,host}=(window as any).spaceFixture;const b=host.getBoundingClientRect();const p=createCameraProjector(store.$camera.get(),{width:b.width,height:b.height}).project(x,y,store.$activeLayer.get()*store.$floorSpacing.get());return{x:p.x+b.x,y:p.y+b.y}}, {x,y})}

test('selected lanes create a pool; space gestures preview, commit, undo and work in 3D',async({page})=>{
 await page.setViewportSize({width:1440,height:900});await setup(page)
 const errors:string[]=[];page.on('pageerror',e=>errors.push(e.message))
 const a=await screenPoint(page,700,220),b=await screenPoint(page,700,400)
 await page.mouse.click(a.x,a.y);await page.keyboard.down('Control');await page.mouse.click(b.x,b.y);await page.keyboard.up('Control')
 expect(await page.evaluate(()=>[...(window as any).spaceFixture.store.$selection.get().nodes])).toEqual(['a','b'])
 await page.mouse.click(b.x,b.y,{button:'right'})
 await page.getByRole('menuitem',{name:'Move selected lanes into new pool…'}).click()
 const dialog=page.getByRole('dialog',{name:'Add process content'})
 await expect(dialog.getByRole('checkbox',{name:'Customer'})).toBeChecked();await expect(dialog.getByRole('checkbox',{name:'Operations'})).toBeChecked()
 await dialog.getByLabel('Label',{exact:true}).fill('New participant');await dialog.getByRole('button',{name:'Add Pool'}).click();await expect(dialog).toBeHidden()
 expect(await page.evaluate(()=>{const {store}=(window as any).spaceFixture;return store.doc.board.nodes.a.parent_node_id===store.doc.board.nodes.b.parent_node_id && store.doc.board.nodes.a.parent_node_id!=='p'})).toBe(true)
 await page.evaluate(()=>{const {store}=(window as any).spaceFixture;store.actions.undo()})
 await page.getByRole('button',{name:'Create/remove space',exact:true}).click()
 await expect(page.locator('.canvas-space-notice')).toHaveText('Moving space · Layer 1: Operations')
 const start=await screenPoint(page,300,220),end=await screenPoint(page,390,220)
 await page.mouse.move(start.x,start.y);await page.mouse.down();await page.mouse.move(end.x,end.y,{steps:8})
 expect(await page.evaluate(()=>(window as any).spaceFixture.store.doc.board.nodes.task0.x)).toBe(360)
 await expect(page.locator('svg path[stroke-dasharray="6 5"]')).toHaveCount(1)
 await page.mouse.up()
 expect(await page.evaluate(()=>(window as any).spaceFixture.store.doc.board.nodes.task0.x)).toBeCloseTo(450,0)
 expect(await page.evaluate(()=>(window as any).spaceFixture.store.doc.board.nodes.task1.x)).toBe(360)
 expect(await page.evaluate(()=>(window as any).spaceFixture.store.doc.board.nodes.other.x)).toBe(500)
 await page.keyboard.press('Escape');await expect(page.locator('.canvas-space-notice')).toBeHidden()
 await page.evaluate(()=>{const {store}=(window as any).spaceFixture;store.actions.undo();store.actions.updateCamera({pitch:Math.PI/3,yaw:.25})})
 await page.locator('canvas').focus();await page.keyboard.press('s')
 const p3=await screenPoint(page,300,220),e3=await screenPoint(page,350,220)
 await page.mouse.move(p3.x,p3.y);await expect(page.locator('svg path[stroke-dasharray="6 5"]')).toHaveCount(2)
 await page.keyboard.down('Shift');await page.mouse.down();await page.keyboard.up('Shift');await page.mouse.move(e3.x,e3.y,{steps:6});await page.mouse.up()
 expect(await page.evaluate(()=>(window as any).spaceFixture.store.doc.board.nodes.task0.x)).toBeCloseTo(410,0)
 expect(await page.evaluate(()=>(window as any).spaceFixture.store.doc.board.nodes.task1.x)).toBeCloseTo(410,0)
 await page.setViewportSize({width:390,height:800});await expect(page.getByRole('button',{name:'Create/remove space',exact:true})).toHaveCount(0)
 expect(await page.evaluate(()=>(window as any).spaceFixture.store.$tool.get())).toBe('select')
 expect(errors).toEqual([])
})

test('sticky grips toggle selection, ordinary Pool starts unchecked and Escape cancels the preview',async({page})=>{
 await page.setViewportSize({width:1440,height:900});await setup(page)
 const canvas=page.locator('canvas')
 await expect.poll(async()=>JSON.parse(await canvas.getAttribute('data-bpmn-sticky-lane-headers') || '[]').length).toBe(2)
 const headers=JSON.parse(await canvas.getAttribute('data-bpmn-sticky-lane-headers') || '[]')
 const a=headers.find((h:any)=>h.id==='a'),b=headers.find((h:any)=>h.id==='b')
 await page.keyboard.down('Control');await page.mouse.click((a.minX+a.maxX)/2,a.minY+14);await page.mouse.click((b.minX+b.maxX)/2,b.minY+14);await page.keyboard.up('Control')
 expect(await page.evaluate(()=>[...(window as any).spaceFixture.store.$selection.get().nodes])).toEqual(['a','b'])
 expect(await page.evaluate(()=>(window as any).spaceFixture.store.actions.canUndo())).toBe(false)
 await page.keyboard.down('Meta');await page.mouse.click((a.minX+a.maxX)/2,a.minY+60);await page.keyboard.up('Meta')
 expect(await page.evaluate(()=>[...(window as any).spaceFixture.store.$selection.get().nodes])).toEqual(['b'])
 await page.getByRole('button',{name:'Add element',exact:true}).click()
 const dialog=page.getByRole('dialog',{name:'Add process content'})
 await expect(dialog.getByRole('checkbox',{name:'Customer'})).not.toBeChecked()
 await expect(dialog.getByRole('checkbox',{name:'Operations'})).not.toBeChecked()
 await dialog.getByLabel('Label',{exact:true}).fill('s')
 expect(await page.evaluate(()=>(window as any).spaceFixture.store.$tool.get())).toBe('select')
 await dialog.getByRole('button',{name:'Cancel'}).click()
 await canvas.focus();await page.keyboard.press('s')
 const from=await screenPoint(page,300,220),to=await screenPoint(page,410,220)
 await page.mouse.move(from.x,from.y);await page.mouse.down();await page.mouse.move(to.x,to.y,{steps:4})
 await page.keyboard.press('Escape');await page.mouse.up()
 expect(await page.evaluate(()=>(window as any).spaceFixture.store.doc.board.nodes.task0.x)).toBe(360)
 expect(await page.evaluate(()=>(window as any).spaceFixture.store.actions.canUndo())).toBe(false)
 await page.keyboard.press('s')
 await page.evaluate(()=>{const {store}=(window as any).spaceFixture;store.actions.setActiveLayer(1)})
 await expect(page.locator('.canvas-space-notice')).toHaveText('Moving space · Layer 2: Other')
})

test('pool strip stays left of lane labels and both remain sticky while panning',async({page})=>{
 await page.setViewportSize({width:1440,height:900});await setup(page)
 await page.evaluate(async()=>{
  const {store}=(window as any).spaceFixture
  const {planPoolCreation}=await import('/src/canvas/bpmnPoolCreation.ts')
  store.actions.createPoolFromLanes(planPoolCreation(store.doc.board,'p','New participant',['a','b']))
 })
 const canvas=page.locator('canvas')
 const headers=async()=>({
  pools:JSON.parse(await canvas.getAttribute('data-bpmn-sticky-pool-headers') || '[]'),
  lanes:JSON.parse(await canvas.getAttribute('data-bpmn-sticky-lane-headers') || '[]'),
 })
 await expect.poll(async()=> (await headers()).pools.length).toBe(1)
 const initial=await headers(),pool=initial.pools[0],lane=initial.lanes.find((item:any)=>item.id==='a')
 expect(pool.label).toBe('New participant')
 expect(pool.maxX).toBeCloseTo(lane.minX,5)
 expect(pool.minY).toBeLessThanOrEqual(lane.minY)
 expect(pool.maxY).toBeGreaterThan(lane.maxY)

 await page.evaluate(()=>(window as any).spaceFixture.store.actions.updateCamera({panX:-600}))
 await expect.poll(async()=> (await headers()).pools[0]?.minX).toBeCloseTo(76,0)
 const stuck=await headers(),stuckLane=stuck.lanes.find((item:any)=>item.id==='a')
 expect(stuck.pools[0].maxX).toBeCloseTo(stuckLane.minX,5)
 await page.evaluate(()=>(window as any).spaceFixture.store.actions.updateCamera({panX:-680}))
 await expect.poll(async()=> (await headers()).pools[0]?.minX).toBeCloseTo(76,0)
 const further=await headers(),furtherLane=further.lanes.find((item:any)=>item.id==='a')
 expect(further.pools[0].maxX).toBeCloseTo(furtherLane.minX,5)

 await page.evaluate(()=>(window as any).spaceFixture.store.actions.updateCamera({panX:200}))
 await expect.poll(async()=> (await headers()).pools[0]?.minX).toBeGreaterThan(76)
 const restored=await headers(),restoredLane=restored.lanes.find((item:any)=>item.id==='a')
 expect(restored.pools[0].maxX).toBeCloseTo(restoredLane.minX,5)
})

test('touch-only canvas excludes the tool and its shortcut',async({browser})=>{
 const context=await browser.newContext({viewport:{width:1200,height:900},hasTouch:true,isMobile:true})
 const page=await context.newPage();await setup(page)
 await expect(page.getByRole('button',{name:'Create/remove space',exact:true})).toHaveCount(0)
 await page.locator('canvas').focus();await page.keyboard.press('s')
 expect(await page.evaluate(()=>(window as any).spaceFixture.store.$tool.get())).toBe('select')
 await context.close()
})
