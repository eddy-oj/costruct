import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { BoardDocument, BoardSnapshot, CanvasEdge, CanvasNode } from '../types'
import { bpmnDraftStates, rememberBpmnDraft } from '../bpmnDrafts'
import { createCanvasStore } from './engine/store'
import { BpmnValidationModal, type BpmnValidationRun } from './BpmnValidationModal'

const node=(id:string,kind:CanvasNode['node_type'],x:number,y:number,w:number,h:number,parent:string|null):CanvasNode=>({id,model_object_id:null,board_id:'board',node_type:kind,x,y,width:w,height:h,style:{},label:{text:id},layer_index:0,lift:0,parent_node_id:parent,locked:false,hidden:false,payload:{bpmn_semantic_key:id,bpmn_process_container_id:'process'},sort_order:0,revision:1})
const edge=(id:string,source:string,target:string):CanvasEdge=>({id,model_object_id:null,board_id:'board',source_node_id:source,target_node_id:target,source:{port:'right',offset:.5},target:{port:'left',offset:.5},waypoints:[],routing:'smoothstep',style:{bpmnFlow:true,bpmnFlowKind:'sequence',bpmn_semantic_key:id},label:'',directed:true,rewirable:true,sort_order:0,revision:1})
function fixture(){
 const process=node('process','bpmnContainer',0,0,1000,400,null);process.label={text:'Order handling'};process.payload.bpmn_participant_name='Operations'
 const start=node('start','bpmnStartEvent',180,162,36,36,'process'),task=node('task','bpmnTask',350,140,120,80,'process'),end=node('end','bpmnEndEvent',600,162,36,36,'process')
 const first=edge('first','start','task'),second=edge('second','task','end')
 const board:BoardDocument={id:'board',name:'Board',revision:1,camera:{focusX:500,focusY:200,zoom:1,pitch:Math.PI/2,distance:1200,panX:0,panY:0,yaw:0},layers:[{id:'ground',name:'Ground'}],nodes:{process,start,task,end},edges:{first,second},order:['process','start','task','end','first','second']}
 const snapshot={board:{id:'board',project_id:'project',name:'Board',camera:board.camera,layers:board.layers,revision:1},nodes:structuredClone(Object.values(board.nodes)),edges:structuredClone(Object.values(board.edges)),relationships:[],timelinePlacements:[],timelines:[],lanes:[],timelineTasks:[],timelineDependencies:[],tasks:[],assignments:[]} as BoardSnapshot
 return createCanvasStore(board,snapshot)
}
const draft=(findings:Array<Record<string,unknown>>)=>rememberBpmnDraft({storage_available:true,prepared:true,base_id:'base',project_id:'project',definition_id:'definition',board_id:'board',process_id:'process',definition_revision:1,board_revision:1,graph_sha256:'a'.repeat(64),requires_validation:true,pending_edit_count:1,pending_node_ids:['task'],pending_edge_ids:[],validation:{valid:false,findings:findings as never}})
const done=(savedProcess:'validated'|'needs_attention'|'not_checked'='not_checked'):BpmnValidationRun=>({processId:'process',runId:1,phase:'done',savedProcess})
const open=(store:ReturnType<typeof fixture>,run:BpmnValidationRun,extra:Partial<Parameters<typeof BpmnValidationModal>[0]>={})=>{
 const props={onValidateAgain:vi.fn(),onEdit:vi.fn(),onRepairLayout:vi.fn(),onClose:vi.fn(),...extra}
 render(<BpmnValidationModal store={store} run={run} {...props}/>)
 return {...props,dialog:screen.getByRole('dialog')}
}
beforeEach(()=>bpmnDraftStates.set({}))
afterEach(()=>{cleanup();bpmnDraftStates.set({})})

it('shows progress while the check runs and blocks a second run',()=>{
 const {dialog}=open(fixture(),{processId:'process',runId:1,phase:'checking'})
 expect(dialog).toHaveAttribute('aria-busy','true')
 expect(dialog).toHaveTextContent('Checking process')
 expect(within(dialog).getByRole('button',{name:'Checking…'})).toBeDisabled()
})

it('reports a clean saved process as passed',()=>{
 const {dialog,onValidateAgain}=open(fixture(),done('validated'))
 expect(dialog).toHaveTextContent('Process passed validation')
 expect(dialog).toHaveTextContent('The saved process passed validation.')
 fireEvent.click(within(dialog).getByRole('button',{name:'Validate again'}));expect(onValidateAgain).toHaveBeenCalled()
})

it('groups saved-draft errors and local warnings, and keeps the draft untouched',()=>{
 const store=fixture();store.actions.updateNode('task',{label:{text:''}});store.data.snapshot.nodes=structuredClone(Object.values(store.doc.board.nodes))
 draft([{code:'di_sibling_lane_overlap',severity:'error',message:'These lanes overlap.',data:{node_ids:['task']}}])
 const {dialog}=open(store,done('needs_attention'))
 expect(dialog).toHaveTextContent('1 error and 1 warning found.')
 expect(dialog).toHaveTextContent('Your edits are still saved. You can keep editing.')
 expect(within(screen.getByRole('region',{name:'Errors'})).getByText('These lanes overlap.')).toBeInTheDocument()
 expect(within(screen.getByRole('region',{name:'Warnings'})).getByText('Enter a name for this BPMN element.')).toBeInTheDocument()
 expect(within(dialog).queryByRole('button',{name:'Repair layout'})).not.toBeInTheDocument()
 expect(store.doc.board.nodes.task.label.text).toBe('')
})

it('shows an issue on the canvas by selecting it and closing the results',()=>{
 const store=fixture();store.actions.updateNode('task',{label:{text:''}})
 const {dialog,onClose}=open(store,done())
 fireEvent.click(within(dialog).getByRole('button',{name:'Show on canvas'}))
 expect([...store.$selection.get().nodes]).toEqual(['task']);expect(onClose).toHaveBeenCalled()
})

it('selects the connector named by a finding',()=>{
 const store=fixture();draft([{code:'flow_label_required',severity:'warning',message:'Label this connector.',data:{edge_ids:['second']}}])
 const {dialog}=open(store,done('needs_attention'))
 fireEvent.click(within(dialog).getByRole('button',{name:'Show on canvas'}))
 expect([...store.$selection.get().edges]).toEqual(['second'])
})

it('opens the pool editor for a primary participant finding',()=>{
 const store=fixture();draft([{code:'bpmn_primary_participant_name_required',severity:'warning',message:'Enter who this pool represents.',data:{node_ids:['process']}}])
 const {dialog,onEdit}=open(store,done('needs_attention'))
 fireEvent.click(within(dialog).getByRole('button',{name:'Edit element'}))
 expect(onEdit).toHaveBeenCalledWith('process','pool')
})

it('offers layout repair for unsaved layout issues and hides edit actions when read-only',()=>{
 const store=fixture();store.actions.updateNode('task',{x:180,y:162})
 const {dialog,onRepairLayout}=open(store,done())
 fireEvent.click(within(dialog).getByRole('button',{name:'Repair layout'}));expect(onRepairLayout).toHaveBeenCalled()
 cleanup()
 const readOnly=open(store,done(),{readOnly:true}).dialog
 expect(within(readOnly).queryByRole('button',{name:'Edit element'})).not.toBeInTheDocument()
 expect(within(readOnly).queryByRole('button',{name:'Validate again'})).not.toBeInTheDocument()
})

it('explains a failed check and closes on Escape',()=>{
 const {dialog,onClose}=open(fixture(),{processId:'process',runId:1,phase:'failed',message:'The server could not be reached.'})
 expect(dialog).toHaveTextContent('Validation could not finish');expect(dialog).toHaveTextContent('The server could not be reached.')
 fireEvent.keyDown(window,{key:'Escape'});expect(onClose).toHaveBeenCalled()
})

it('keeps fresh server findings after a save, then drops them once the diagram changes',()=>{
 const store=fixture();store.actions.updateNode('end',{label:{text:'Finished'}})
 draft([{code:'flow_label_required',severity:'warning',message:'Label this connector.',data:{edge_ids:['second']}}])
 const {dialog}=open(store,done('needs_attention'))
 expect(dialog).toHaveTextContent('Label this connector.')
 expect(dialog).not.toHaveTextContent('You have changed the diagram')
 act(()=>store.actions.updateNode('task',{label:{text:''}}))
 expect(dialog).toHaveTextContent('You have changed the diagram since this check.')
 expect(dialog).not.toHaveTextContent('Label this connector.')
 expect(dialog).toHaveTextContent('Enter a name for this BPMN element.')
})
