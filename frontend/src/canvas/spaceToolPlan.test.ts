import { describe, expect, it } from 'vitest'
import type { BoardDocument, CanvasEdge, CanvasNode } from '../types'
import { makeBpmnNode } from './bpmn'
import { planSpace, spaceScope, type SpaceGesture } from './spaceToolPlan'
import { planPoolCreation, selectedPoolLanes } from './bpmnPoolCreation'
import { createCanvasStore } from './engine/store'
const node=(id:string,x:number,y:number,type:CanvasNode['node_type']='rect',parent:string|null=null):CanvasNode=>({...makeBpmnNode({id,boardId:'board',kind:'bpmnTask',label:id,x,y,parentId:parent,processId:'p'}),node_type:type,width:60,height:40})
const board=(nodes:CanvasNode[],edges:CanvasEdge[]=[]):BoardDocument=>({id:'board',name:'Board',revision:0,layers:[],camera:{focusX:0,focusY:0,zoom:1,pitch:Math.PI/2,yaw:0,distance:1200,panX:0,panY:0},nodes:Object.fromEntries(nodes.map(n=>[n.id,n])),edges:Object.fromEntries(edges.map(e=>[e.id,e])),order:[...nodes,...edges].map(n=>n.id)})
const gesture=(b:BoardDocument,patch:Partial<SpaceGesture>={}):SpaceGesture=>({board:b,layer:0,origin:{x:100,y:100},scopeId:null,axis:'x',reverse:false,protectedIds:new Set(),...patch})
const edge=(source:string,target:string):CanvasEdge=>({id:'edge',board_id:'board',source_node_id:source,target_node_id:target,source:{port:'right'},target:{port:'left'},waypoints:[{x:90,y:20},{x:150,y:20}],routing:'smoothstep',style:{bpmnFlow:true,bpmnFlowKind:'sequence',manualRoute:true},label:'flow',directed:true,rewirable:true,sort_order:0,revision:0})
describe('create/remove space',()=>{
 it('moves the side indicated by left, right, up, and down drags without mutating the baseline',()=>{
  const b=board([node('a',0,0),node('b',150,0)]), saved=structuredClone(b)
  const right=planSpace(gesture(b),70), left=planSpace(gesture(b),-30)
  expect(right.nodes.b).toEqual({x:220,y:0,width:60,height:40});expect(right.nodes.a).toBeUndefined()
  expect(left.nodes.a.x).toBe(-30);expect(left.nodes.b).toBeUndefined()
  const vertical=board([node('above',0,0),node('below',0,150)])
  const down=planSpace(gesture(vertical,{axis:'y'}),40), up=planSpace(gesture(vertical,{axis:'y'}),-25)
  expect(down.nodes.below.y).toBe(190);expect(down.nodes.above).toBeUndefined()
  expect(up.nodes.above.y).toBe(-25);expect(up.nodes.below).toBeUndefined()
  expect(b).toEqual(saved)
 })
 it('allows the reverse modifier to move the opposite side and remove space',()=>{
  const b=board([node('a',0,0),node('b',150,0)])
  expect(planSpace(gesture(b,{reverse:true}),70).nodes.a.x).toBe(70)
  expect(planSpace(gesture(b,{reverse:true}),-30).nodes.b.x).toBe(120)
 })
 it('clamps removal before ordinary siblings overlap',()=>{
  const b=board([node('a',0,0),node('b',150,0)])
  const p=planSpace(gesture(b,{reverse:true}),-140)
  expect(p.nodes.b.x).toBeCloseTo(60,1)
 })
 it('uses a local container and leaves the other layer fixed',()=>{
  const c={...node('c',0,0,'container'),width:300,height:250},a=node('a',150,80,'rect','c'),b=node('b',400,80),other={...node('other',150,150),layer_index:1}
  const data=board([c,a,b,other])
  expect(spaceScope(data,{x:100,y:90},0)).toBe('c')
  const p=planSpace(gesture(data,{scopeId:'c'}),50)
  expect(p.nodes.a.x).toBe(200);expect(p.nodes.c.width).toBe(350);expect(p.nodes.b).toBeUndefined();expect(p.nodes.other).toBeUndefined()
 })
 it('carries attachments once and keeps a protected subtree fixed',()=>{
  const a=node('a',150,10), attached=node('attached',160,60,'text','a'), b={...node('b',300,10),locked:true}
  const p=planSpace(gesture(board([a,attached,b])),30)
  expect(p.nodes.attached.x).toBe(190);expect(p.nodes.b).toBeUndefined()
  attached.layer_index=1
  expect(planSpace(gesture(board([a,attached])),30).nodes).toEqual({})
 })
 it('resizes vertical structural rows, preserves manual routing, and creates one undo entry',()=>{
  const a=node('a',0,0),b=node('b',150,0),data=board([a,b],[edge('a','b')]),store=createCanvasStore(data)
  const plan=planSpace(gesture(data),50)
  expect(plan.edges.edge.waypoints).toEqual([{x:90,y:20},{x:200,y:20}])
  store.actions.commitSpacePlan(plan);expect(store.doc.board.nodes.b.x).toBe(200)
  store.actions.undo();expect(store.doc.board.nodes.b.x).toBe(150);expect(store.actions.canUndo()).toBe(false)
  store.actions.redo();expect(store.doc.board.nodes.b.x).toBe(200)
 })
 it('supports vertical movement and ignores protected node ancestors',()=>{
  const data=board([node('a',0,0),node('b',0,150)])
  expect(planSpace(gesture(data,{axis:'y'}),40).nodes.b.y).toBe(190)
  expect(planSpace(gesture(data,{protectedIds:new Set(['b'])}),40).nodes).toEqual({})
 })
})
describe('pool adoption',()=>{
 const fixture=()=>{
  const p={...node('p',0,0,'bpmnContainer'),width:900,height:1000}
  const old={...node('old',24,72,'bpmnPool','p'),width:852,height:400}
  const a={...node('a',48,150,'bpmnLane','old'),width:804,height:220,sort_order:9}
  const b={...node('b',24,550,'bpmnLane','p'),width:852,height:220,sort_order:0}
  const one=node('one',150,200,'bpmnTask','a'),two=node('two',180,600,'bpmnTask','b'),outside=node('outside',300,800,'bpmnTask','p')
  return board([p,old,a,b,one,two,outside],[edge('one','outside')])
 }
 it('adopts lanes from pools and outside in visual order and converts boundary flows atomically',()=>{
  const data=fixture(),store=createCanvasStore(data),before=structuredClone(data)
  const id=store.actions.createPoolFromLanes(planPoolCreation(store.doc.board,'p','New',['b','a']))
  const after=store.doc.board
  expect(after.nodes.a.parent_node_id).toBe(id);expect(after.nodes.b.parent_node_id).toBe(id)
  expect(after.nodes.a.y).toBeLessThan(after.nodes.b.y);expect(after.nodes.old).toBeDefined()
  expect(after.nodes.one.x-after.nodes.a.x).toBe(before.nodes.one.x-before.nodes.a.x)
  expect(after.nodes.one.y-after.nodes.a.y).toBe(before.nodes.one.y-before.nodes.a.y)
  expect(after.nodes.a.height).toBeGreaterThanOrEqual(before.nodes.a.height)
  expect(after.edges.edge.style.bpmnFlowKind).toBe('message')
  store.actions.undo();expect(store.doc.board.nodes.a.parent_node_id).toBe('old');expect(store.doc.board.nodes[id]).toBeUndefined();expect(store.actions.canUndo()).toBe(false)
  store.actions.redo();expect(store.doc.board.nodes.a.parent_node_id).toBe(id)
 })
 it('rejects sequence-only properties and protected descendants before mutation',()=>{
  const data=fixture(),before=structuredClone(data)
  data.edges.edge.style.conditionExpression='approved'
  expect(()=>planPoolCreation(data,'p','New',['a','b'])).toThrow(/sequence-only/)
  data.edges.edge.style=before.edges.edge.style;data.nodes.one.locked=true
  expect(()=>planPoolCreation(data,'p','New',['a','b'])).toThrow(/Locked content/)
 })
 it('offers pool creation only for a pure lane multiselection in one process',()=>{
  const data=fixture()
  expect(selectedPoolLanes(data,['a','b'],[]).map(n=>n.id)).toEqual(['a','b'])
  expect(selectedPoolLanes(data,['a','one'],[])).toEqual([])
  expect(selectedPoolLanes(data,['a','b'],['edge'])).toEqual([])
 })
})

it('keeps protected content fixed while resizing its container and moves lane siblings on removal',()=>{
 const p={...node('p',0,0,'bpmnContainer'),width:700,height:550}
 const a={...node('a',16,48,'bpmnLane','p'),width:668,height:200},b={...node('b',16,248,'bpmnLane','p'),width:668,height:200}
 const task=node('task',140,70,'bpmnTask','a'),locked={...node('locked',140,270,'bpmnTask','b'),locked:true}
 const data=board([p,a,b,task,locked])
 const horizontal=planSpace(gesture(data,{scopeId:'a',origin:{x:100,y:100}}),30)
 expect(horizontal.nodes.a.width).toBe(698);expect(horizontal.nodes.b.width).toBe(698)
 expect(horizontal.nodes.task.x).toBe(170);expect(horizontal.nodes.locked).toBeUndefined()
 locked.locked=false
 const vertical=planSpace(gesture(data,{scopeId:'a',axis:'y',origin:{x:100,y:180},reverse:true}),-40)
 expect(vertical.nodes.a.height).toBe(160);expect(vertical.nodes.b.y).toBe(208)
 expect(vertical.nodes.locked.y).toBe(230)
})

it('retains canonical history through reload and leaves failed undo available',async()=>{
 const store=createCanvasStore(board([node('a',0,0)]))
 let fail=true
 store.actions.recordCanonicalHistory(async()=>{if(fail)throw new Error('conflict');store.actions.loadBoard(board([node('a',20,0)]))},async()=>{store.actions.loadBoard(board([node('a',0,0)]))})
 await expect(store.actions.applyCanonicalHistory('undo')).rejects.toThrow('conflict')
 expect(store.actions.canUndo()).toBe(true);expect(store.actions.canRedo()).toBe(false)
 fail=false;await store.actions.applyCanonicalHistory('undo')
 expect(store.doc.board.nodes.a.x).toBe(20);expect(store.actions.canRedo()).toBe(true)
 await store.actions.applyCanonicalHistory('redo');expect(store.doc.board.nodes.a.x).toBe(0)
 expect(store.actions.canUndo()).toBe(true)
})

it('sends authored space routes with the canonical shape transaction',async()=>{
 const {diffBoards}=await import('./engine/diff')
 const {partitionGovernedBpmnOperations}=await import('./bpmnRouteSync')
 const p={...node('p',0,0,'bpmnContainer'),width:600,height:300,model_object_id:'model',payload:{bpmn_semantic_key:'Process'}}
 const a={...node('a',120,80,'bpmnTask','p'),payload:{bpmn_semantic_key:'A'}},b={...node('b',350,80,'bpmnTask','p'),payload:{bpmn_semantic_key:'B'}}
 const flow={...edge('a','b'),style:{...edge('a','b').style,bpmn_semantic_key:'Flow'}}
 const data=board([p,a,b],[flow]),current=structuredClone(data)
 const plan=planSpace(gesture(data,{scopeId:'p',origin:{x:250,y:100}}),50)
 for(const [id,patch] of Object.entries(plan.nodes))Object.assign(current.nodes[id],patch)
 for(const [id,patch] of Object.entries(plan.edges))Object.assign(current.edges[id],patch)
 const snapshot={board:{id:'board',project_id:'project',revision:0},bpmnDefinitions:[{id:'definition',processModelObjectId:'model',revision:1,normativeAuthority:{graphSha256:'a'.repeat(64)}}]} as unknown as import('../types').BoardSnapshot
 const result=partitionGovernedBpmnOperations(data,current,snapshot,diffBoards(data,current))
 expect(result.genericOperations).toEqual([])
 expect(result.mutationGroups.map(g=>g.mode)).toEqual(['shape'])
 const operation=result.mutationGroups[0].operations.find(op=>op.kind==='move_di_shape' && op.edge_routes?.length)
 expect(operation?.kind==='move_di_shape' && operation.edge_routes?.[0].semantic_edge_key).toBe('Flow')
})
