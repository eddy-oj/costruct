import { act, fireEvent, render, screen, within, cleanup } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { BoardDocument, BoardSnapshot, CanvasNode, CanvasEdge } from '../types'
import { bpmnDraftStates, rememberBpmnDraft } from '../bpmnDrafts'
import { createCanvasStore } from './engine/store'
import { bpmnContainerStates } from './bpmnContainerState'
import { BpmnContainerIndicators } from './BpmnContainerIndicators'
import { bpmnCanvasWarningsVisible, setBpmnCanvasWarningsVisible } from './bpmnWarningVisibility'
import { createCameraProjector } from './cameraTransform'
import { projectedNodeEnvelope, envelopeIntersectsViewport } from './engine/sceneBudget'

const node=(id:string,kind:CanvasNode['node_type'],x:number,y:number,w:number,h:number,parent:string|null):CanvasNode=>({id,model_object_id:null,board_id:'board',node_type:kind,x,y,width:w,height:h,style:{},label:{text:id},layer_index:0,lift:0,parent_node_id:parent,locked:false,hidden:false,payload:{bpmn_semantic_key:id,bpmn_process_container_id:'process'},sort_order:0,revision:1})
const edge=(id:string,source:string,target:string):CanvasEdge=>({id,model_object_id:null,board_id:'board',source_node_id:source,target_node_id:target,source:{port:'right',offset:.5},target:{port:'left',offset:.5},waypoints:[],routing:'smoothstep',style:{bpmnFlow:true,bpmnFlowKind:'sequence',bpmn_semantic_key:id},label:'',directed:true,rewirable:true,sort_order:0,revision:1})
function fixture(){
 const process=node('process','bpmnContainer',0,0,1000,400,null);process.label={text:'Order handling'};process.payload.bpmn_participant_name='Operations'
 const start=node('start','bpmnStartEvent',180,162,36,36,'process'),task=node('task','bpmnTask',350,140,120,80,'process'),end=node('end','bpmnEndEvent',600,162,36,36,'process')
 const first=edge('first','start','task'),second=edge('second','task','end')
 const board:BoardDocument={id:'board',name:'Board',revision:1,camera:{focusX:500,focusY:200,zoom:1,pitch:Math.PI/2,distance:1200,panX:0,panY:0,yaw:0},layers:[{id:'ground',name:'Ground'}],nodes:{process,start,task,end},edges:{first,second},order:['process','start','task','end','first','second']}
 const snapshot={board:{id:'board',project_id:'project',name:'Board',camera:board.camera,layers:board.layers,revision:1},nodes:structuredClone(Object.values(board.nodes)),edges:structuredClone(Object.values(board.edges)),relationships:[],timelinePlacements:[],timelines:[],lanes:[],timelineTasks:[],timelineDependencies:[],tasks:[],assignments:[]} as BoardSnapshot
 return {board,snapshot}
}
const pending=(overrides:Record<string,unknown>={})=>({storage_available:true,prepared:true,base_id:'base',project_id:'project',definition_id:'definition',board_id:'board',process_id:'process',definition_revision:1,board_revision:1,graph_sha256:'a'.repeat(64),requires_validation:true,pending_edit_count:1,pending_node_ids:['task'],pending_edge_ids:[],...overrides})
beforeEach(()=>{bpmnDraftStates.set({});bpmnCanvasWarningsVisible.set(true)})
afterEach(()=>{cleanup();bpmnDraftStates.set({});bpmnCanvasWarningsVisible.set(false);localStorage.clear();vi.restoreAllMocks()})

it('keeps container badges off the canvas until the user turns warnings on',()=>{
 bpmnCanvasWarningsVisible.set(false)
 const {board,snapshot}=fixture();const store=createCanvasStore(board,snapshot);store.actions.updateNode('task',{label:{text:''}})
 render(<BpmnContainerIndicators store={store} camera={board.camera} viewport={{width:1000,height:600}}/>)
 expect(screen.queryByRole('button',{name:'Review BPMN status for Order handling'})).not.toBeInTheDocument()
 act(()=>setBpmnCanvasWarningsVisible(true))
 expect(screen.getByRole('button',{name:'Review BPMN status for Order handling'})).toHaveTextContent('1 issue')
 expect(localStorage.getItem('costruct-show-bpmn-warnings')).toBe('true')
})

it('shows a persistent saved-draft badge without selecting the container and opens optional validation',()=>{
 const {board,snapshot}=fixture();const store=createCanvasStore(board,snapshot);rememberBpmnDraft(pending())
 const validate=vi.fn();render(<BpmnContainerIndicators store={store} camera={board.camera} viewport={{width:1000,height:600}} onValidate={validate}/>)
 expect(store.$selection.get().nodes.size).toBe(0)
 const badge=screen.getByRole('button',{name:'Review BPMN status for Order handling'});expect(badge.textContent).toBe('Saved · not validated')
 fireEvent.click(badge);expect(screen.getByRole('dialog')).toHaveTextContent('Your changes are saved as a draft')
 fireEvent.click(screen.getByRole('button',{name:'Validate process'}));expect(validate).toHaveBeenCalledWith('process')
})

it('reports local invalid names immediately without changing or reverting the canvas, and highlights/edits their node',()=>{
 const {board,snapshot}=fixture();const store=createCanvasStore(board,snapshot);store.actions.updateNode('task',{label:{text:''}})
 const edit=vi.fn();render(<BpmnContainerIndicators store={store} camera={board.camera} viewport={{width:1000,height:600}} onEdit={edit}/>)
 const badge=screen.getByRole('button',{name:'Review BPMN status for Order handling'});expect(badge.textContent).toContain('1 issue');expect(badge.textContent).toContain('unsaved')
 fireEvent.click(badge);const dialog=screen.getByRole('dialog');expect(dialog).toHaveTextContent('not been saved yet')
 fireEvent.click(within(dialog).getByRole('button',{name:'Highlight'}));expect([...store.$selection.get().nodes]).toEqual(['task'])
 expect(store.doc.board.nodes.task.label.text).toBe('')
 fireEvent.click(within(dialog).getByRole('button',{name:'Edit element'}));expect(edit).toHaveBeenCalledWith('task','element');expect(screen.queryByRole('dialog')).toBeNull()
})

it('updates the warning list when an invalid title is repaired while retaining unvalidated draft status',()=>{
 const {board,snapshot}=fixture();board.nodes.task.label={text:''};snapshot.nodes=structuredClone(Object.values(board.nodes));const store=createCanvasStore(board,snapshot);rememberBpmnDraft(pending())
 render(<BpmnContainerIndicators store={store} camera={board.camera} viewport={{width:1000,height:600}}/>)
 fireEvent.click(screen.getByRole('button',{name:'Review BPMN status for Order handling'}));expect(screen.getByRole('dialog')).toHaveTextContent('Enter a name')
 act(()=>store.actions.updateNode('task',{label:{text:'Repaired title'}}))
 expect(screen.getByRole('button',{name:'Review BPMN status for Order handling'}).textContent).toBe('Unsaved · not validated')
 expect(screen.getByRole('dialog')).toHaveTextContent('No issues found by the quick checks')
 expect(store.doc.board.nodes.task.label.text).toBe('Repaired title')
})

it('keeps server-only findings on their scoped process and offers highlight for connector findings',()=>{
 const {board,snapshot}=fixture();const states={a:pending({validation:{valid:false,findings:[{code:'server_flow_issue',severity:'error',message:'Check this connector',element_refs:['xml:first']},{code:'foreign',severity:'error',message:'Other process private issue',data:{node_ids:['foreign-node']}}]}})}
 const result=bpmnContainerStates(board,snapshot,states);expect(result[0].issues.map(issue=>issue.message)).toEqual(['Check this connector']);expect(result[0].issues[0].edgeIds).toEqual(['first'])
})

it('keeps status indicators BPMN-only and ignores changes to other diagram types',()=>{
 const {board,snapshot}=fixture();const other=node('other','rect',0,0,10,10,null);other.payload={};board.nodes.other=other;snapshot.nodes.push(structuredClone(other));other.label={text:'Other diagram edit'}
 expect(bpmnContainerStates(board,snapshot,{})).toEqual([])
 const plain={...board,nodes:{other},edges:{},order:['other']};expect(bpmnContainerStates(plain,{...snapshot,nodes:[structuredClone(other)],edges:[]},{})).toEqual([])
})

it('allows a viewer to inspect issues and highlight items without editing or validating',()=>{
 const {board,snapshot}=fixture();board.nodes.task.label={text:''};snapshot.nodes=structuredClone(Object.values(board.nodes));const store=createCanvasStore(board,snapshot);const edit=vi.fn(),validate=vi.fn()
 render(<BpmnContainerIndicators store={store} camera={board.camera} viewport={{width:1000,height:600}} readOnly onEdit={edit} onValidate={validate}/>)
 fireEvent.click(screen.getByRole('button',{name:'Review BPMN status for Order handling'}));expect(screen.queryByRole('button',{name:'Edit element'})).toBeNull();expect(screen.queryByRole('button',{name:'Validate process'})).toBeNull();expect(screen.getByRole('button',{name:'Highlight'})).toBeEnabled()
})

it('keeps the badge within the viewport for a very wide visible BPMN container and hides hidden layers',()=>{
 const {board,snapshot}=fixture();board.nodes.process.width=95000;snapshot.nodes=structuredClone(Object.values(board.nodes));const store=createCanvasStore(board,snapshot);rememberBpmnDraft(pending())
 const view=render(<BpmnContainerIndicators store={store} camera={{...board.camera,focusX:40000}} viewport={{width:800,height:600}}/>)
 const badge=screen.getByRole('button',{name:'Review BPMN status for Order handling'});expect(Number.parseFloat(badge.style.left)).toBeGreaterThanOrEqual(12);expect(Number.parseFloat(badge.style.left)).toBeLessThanOrEqual(568)
 store.doc.board.layers[0].hidden=true;view.rerender(<BpmnContainerIndicators store={store} camera={board.camera} viewport={{width:800,height:600}}/>);expect(screen.queryByRole('button',{name:'Review BPMN status for Order handling'})).toBeNull()
})


it('paginates a large issue list while retaining the complete issue count',()=>{
 const {board,snapshot}=fixture();const store=createCanvasStore(board,snapshot)
 rememberBpmnDraft(pending({validation:{valid:false,findings:Array.from({length:60},(_,index)=>({code:'server_'+index,severity:'warning',message:'Review issue '+index,data:{node_ids:['task']}}))}}))
 render(<BpmnContainerIndicators store={store} camera={board.camera} viewport={{width:1000,height:600}}/>)
 const badge=screen.getByRole('button',{name:'Review BPMN status for Order handling'});expect(badge.textContent).toContain('60 issues');fireEvent.click(badge)
 expect(within(screen.getByRole('dialog')).getAllByRole('listitem')).toHaveLength(50)
 fireEvent.click(screen.getByRole('button',{name:'Show 10 more issues'}));expect(within(screen.getByRole('dialog')).getAllByRole('listitem')).toHaveLength(60)
})

it('does not offer element edits through a locked ancestor',()=>{
 const {board,snapshot}=fixture();board.nodes.task.label={text:''};board.nodes.process.locked=true;snapshot.nodes=structuredClone(Object.values(board.nodes));const store=createCanvasStore(board,snapshot)
 render(<BpmnContainerIndicators store={store} camera={board.camera} viewport={{width:1000,height:600}} onEdit={vi.fn()} onValidate={vi.fn()}/>)
 fireEvent.click(screen.getByRole('button',{name:'Review BPMN status for Order handling'}));expect(screen.queryByRole('button',{name:'Edit element'})).toBeNull();expect(screen.queryByRole('button',{name:'Validate process'})).toBeNull()
})


it('shows saved status after acknowledgement and clears it after successful validation',()=>{
 const {board,snapshot}=fixture();const store=createCanvasStore(board,snapshot)
 store.actions.updateNode('task',{label:{text:'Latest task title'}})
 render(<BpmnContainerIndicators store={store} camera={board.camera} viewport={{width:1000,height:600}}/>)
 expect(screen.getByRole('button',{name:'Review BPMN status for Order handling'}).textContent).toBe('Unsaved · not validated')
 const acknowledged={...snapshot,board:{...snapshot.board,revision:2},nodes:structuredClone(Object.values(store.doc.board.nodes)),edges:structuredClone(Object.values(store.doc.board.edges))}
 act(()=>{store.actions.loadSnapshot(acknowledged);rememberBpmnDraft(pending({board_revision:2}))})
 const badge=screen.getByRole('button',{name:'Review BPMN status for Order handling'});expect(badge.textContent).toBe('Saved · not validated')
 fireEvent.click(badge);expect(screen.getByRole('dialog')).toHaveTextContent('Your changes are saved as a draft')
 act(()=>rememberBpmnDraft(pending({board_revision:3,requires_validation:false,pending_edit_count:0,pending_node_ids:[]})))
 expect(screen.queryByRole('button',{name:'Review BPMN status for Order handling'})).toBeNull();expect(screen.queryByRole('dialog')).toBeNull()
})


it('keeps the status visible when a perspective container intersects the viewport but its header is behind the camera',()=>{
 const {board,snapshot}=fixture();board.nodes.process.width=95000;snapshot.nodes=structuredClone(Object.values(board.nodes));const store=createCanvasStore(board,snapshot);rememberBpmnDraft(pending())
 const viewport={width:800,height:600}
 const camera=[Math.PI/2,-Math.PI/2].map(yaw=>({...board.camera,focusX:40000,pitch:Math.PI/3,yaw})).find(camera=>{
  const projector=createCameraProjector(camera,viewport),process=board.nodes.process
  return !projector.project(process.x+12,process.y+12,0).visible && envelopeIntersectsViewport(projectedNodeEnvelope(process,{width:process.width,height:process.height},0,projector),viewport,0)
 })
 expect(camera).toBeDefined()
 render(<BpmnContainerIndicators store={store} camera={camera!} viewport={viewport}/>)
 const badge=screen.getByRole('button',{name:'Review BPMN status for Order handling'})
 expect(Number.parseFloat(badge.style.left)).toBeGreaterThanOrEqual(12);expect(Number.parseFloat(badge.style.top)).toBeGreaterThanOrEqual(12)
})
