import { describe, expect, it } from 'vitest'
import type { BoardDocument, CanvasNode, CanvasEdge } from '../types'
import { createCanvasStore } from './engine/store'
import { canvasExportBoard, canvasExportFrame } from './canvasExportCapture'
const node=(id:string,extra:Partial<CanvasNode>={}):CanvasNode=>({id,board_id:'board',node_type:'rect',x:0,y:0,width:150,height:100,style:{},label:{text:id},layer_index:0,lift:0,hidden:false,locked:false,parent_node_id:null,payload:{},sort_order:0,revision:0,...extra})
const edge=(id:string,source:string|null,target:string|null):CanvasEdge=>({id,board_id:'board',source_node_id:source,target_node_id:target,source:{x:0,y:0},target:{x:300,y:200},routing:'smoothstep',waypoints:[],style:{},label:'',directed:true,rewirable:true,sort_order:0,revision:0})
const board=(nodes:CanvasNode[],edges:CanvasEdge[]=[]):BoardDocument=>({id:'board',name:'Board',revision:7,camera:{focusX:0,focusY:0,zoom:1,pitch:Math.PI/2,distance:1200,panX:0,panY:0,yaw:0},layers:[{id:'visible',name:'Visible'},{id:'hidden',name:'Hidden',hidden:true},{id:'inactive',name:'Inactive'}],nodes:Object.fromEntries(nodes.map(n=>[n.id,n])),edges:Object.fromEntries(edges.map(e=>[e.id,e])),order:[...nodes.map(n=>n.id),...edges.map(e=>e.id)]})
const selection={nodes:new Set<string>(),edges:new Set<string>()}

describe('live canvas export inventory',()=>{
 it('includes offscreen content only for the full canvas inventory and excludes hidden content',()=>{
  const source=board([node('visible'),node('offscreen',{y:-5000}),node('hidden',{hidden:true}),node('hidden-layer',{layer_index:1}),node('inactive',{layer_index:2})])
  const result=canvasExportBoard(source,selection,'full')
  expect(Object.keys(result.nodes)).toEqual(['visible','offscreen','inactive'])
 })
 it('does not resurrect nodes from an old snapshot after a local delete',()=>{
  const store=createCanvasStore(board([node('keep'),node('deleted')],[edge('deleted-edge','keep','deleted')]))
  const oldSnapshot=structuredClone(store.doc.board)
  store.actions.setSelection(['deleted']);store.actions.deleteSelection()
  const result=canvasExportBoard(store.doc.board,selection,'full')
  expect(oldSnapshot.nodes.deleted).toBeDefined()
  expect(result.nodes.deleted).toBeUndefined();expect(result.edges['deleted-edge']).toBeUndefined()
 })
 it('keeps descendants and internal edges when their container is selected',()=>{
  const source=board([node('root',{node_type:'container'}),node('child',{parent_node_id:'root'}),node('grandchild',{parent_node_id:'child'}),node('other')],[edge('inside','child','grandchild'),edge('outside','child','other')])
  const result=canvasExportBoard(source,{nodes:new Set(['root']),edges:new Set()},'selection')
  expect(Object.keys(result.nodes)).toEqual(['root','child','grandchild']);expect(Object.keys(result.edges)).toEqual(['inside'])
 })
 it('keeps a selected free connector and calculates its bounds without adding nodes',()=>{
  const source=board([node('other')],[edge('free',null,null)])
  const result=canvasExportBoard(source,{nodes:new Set(),edges:new Set(['free'])},'selection')
  expect(Object.keys(result.nodes)).toEqual([]);expect(Object.keys(result.edges)).toEqual(['free'])
  const frame=canvasExportFrame(result,createCanvasStore(result).data.snapshot,'selection')
  expect(frame).toEqual({x:-32,y:-32,width:364,height:264})
 })
 it('includes the full width and rotation of long external nameplates',()=>{
  const source=board([node('long',{label:{text:'A long external label that extends beyond this narrow node',anchor:'bottom',fontSize:24}})])
  const frame=canvasExportFrame(source,createCanvasStore(source).data.snapshot,'full')
  expect(frame.width).toBeGreaterThan(600)
  source.nodes.long.label={...source.nodes.long.label,anchor:'free',rotation:Math.PI/2}
  const rotated=canvasExportFrame(source,createCanvasStore(source).data.snapshot,'full')
  expect(rotated.height).toBeGreaterThan(600)
 })
 it('rejects empty selections and invalid drawn areas',()=>{
  const source=board([])
  expect(()=>canvasExportBoard(source,selection,'selection')).toThrow('Select at least one')
  expect(()=>canvasExportFrame(source,createCanvasStore(source).data.snapshot,'area')).toThrow('Draw an export area')
  expect(()=>canvasExportFrame(source,createCanvasStore(source).data.snapshot,'area',{x:0,y:0,width:-10,height:10})).toThrow()
 })
 it('does not change live geometry, labels, camera, or selection while preparing an export',()=>{
  const source=board([node('one')]);const before=structuredClone(source)
  const result=canvasExportBoard(source,{nodes:new Set(['one']),edges:new Set()},'selection')
  result.nodes.one.x=999;result.nodes.one.label.text='Changed';result.camera.zoom=5
  expect(source).toEqual(before)
 })
})
