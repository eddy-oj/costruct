import { expect, it } from 'vitest'
import type { BoardDocument, CanvasNode, CanvasEdge } from '../types'
import { diffBoards } from './engine/diff'
import { classifyBoardSyncChanges, rebaseBoardChanges } from '../boardSync'
import { mergeSavedCanvasRow } from './mergeSavedCanvasRow'
const node: CanvasNode={ id:'node',board_id:'board',node_type:'rect',x:0,y:0,width:100,height:80,style:{fill:'#fff',stroke:'#000'},label:{text:'Original',fontSize:16},layer_index:0,lift:0,parent_node_id:null,locked:false,hidden:false,payload:{attributes:{owner:'Me',sequence:[{name:'A',value:1}]}},sort_order:0,revision:1 }
const edge: CanvasEdge={ id:'edge',board_id:'board',source_node_id:'node',target_node_id:'node',source:{port:'right',offset:.5,x:100,y:40},target:{port:'left',offset:.5,x:0,y:40},waypoints:[{x:150,y:40},{x:150,y:100}],routing:'smoothstep',style:{stroke:'#000',strokeWidth:2},label:'Route',directed:true,rewirable:true,sort_order:0,revision:1 }
function board(): BoardDocument { return structuredClone({id:'board',name:'Board',revision:1,camera:{focusX:0,focusY:0,zoom:1,pitch:1,distance:1000,panX:0,panY:0,yaw:0},layers:[],nodes:{node},edges:{edge},order:['node','edge']}) }
function reorder(value: unknown): unknown {
  if(Array.isArray(value))return value.map(reorder)
  if(value&&typeof value==='object')return Object.fromEntries(Object.entries(value).reverse().map(([key,item])=>[key,reorder(item)]))
  return value
}
it('finishes saving when a server snapshot contains the same canvas values in a different field order',()=>{
  const before=board(),current=reorder(before) as BoardDocument
  expect(diffBoards(before,current)).toEqual([])
  expect(classifyBoardSyncChanges(before,current)).toMatchObject({hasContentChanges:false,hasAnyChanges:false})
})
it('accepts a newer saved route when the local route only changed its point field order',()=>{
  const before=structuredClone(edge),current=reorder(before) as CanvasEdge,saved=structuredClone(before)
  saved.revision=2;saved.waypoints=[{x:180,y:40},{x:180,y:100}]
  expect(mergeSavedCanvasRow(before,current,saved).waypoints).toEqual(saved.waypoints)
})
it('keeps a real local colour edit while rebasing onto a newer remote route and business value',()=>{
  const before=board(),current=reorder(before) as BoardDocument,fresh=board()
  current.nodes.node.style.fill='#abc'
  fresh.revision=2;fresh.nodes.node.payload.attributes={owner:'Someone else',sequence:[{name:'A',value:2}]};fresh.edges.edge.waypoints=[{x:180,y:40},{x:180,y:100}]
  const merged=rebaseBoardChanges(fresh,before,current)
  expect(merged.nodes.node.style.fill).toBe('#abc')
  expect(merged.nodes.node.payload.attributes).toEqual(fresh.nodes.node.payload.attributes)
  expect(merged.edges.edge.waypoints).toEqual(fresh.edges.edge.waypoints)
})
it('still detects a real route-point order change and an explicitly removed appearance value',()=>{
  const before=board(),current=reorder(before) as BoardDocument
  current.edges.edge.waypoints.reverse();delete current.nodes.node.style.fill
  const changes=diffBoards(before,current)
  expect(changes.find(change=>change.id==='edge')?.data?.waypoints).toEqual(current.edges.edge.waypoints)
  expect(changes.find(change=>change.id==='node')?.data?.style).not.toHaveProperty('fill')
})
