/** Exercise the canvas plan through the real public API/draft/receipt path. */
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, setAccessToken } from './api'
import { bpmnDraftStates, rememberBpmnDraft } from './bpmnDrafts'
import type { BoardDocument, BoardSnapshot, BpmnDefinition, CanvasNode, BpmnNormativeMutationResult } from './types'
import { diffBoards } from './canvas/engine/diff'
import { createCanvasStore } from './canvas/engine/store'
import { applyCanonicalBpmnReceipt } from './canvas/canonicalBpmnReceipt'
import { partitionGovernedBpmnOperations, buildBpmnRouteMutationRequest } from './canvas/bpmnRouteSync'

const makeNode=(id:string,kind:CanvasNode['node_type'],parent:string|null,key:string):CanvasNode=>({id,board_id:'board',model_object_id:id+'-model',node_type:kind,x:0,y:0,width:160,height:80,style:{},label:{text:''},layer_index:0,lift:0,parent_node_id:parent,locked:false,hidden:false,payload:{bpmn_semantic_key:key,bpmn_process_container_id:'process'},sort_order:0,revision:1})
const definition:BpmnDefinition={id:'definition',processModelObjectId:'process-model',standardVersion:'2.0.2',conformanceClass:'process_modeling',revision:2,semanticDocument:{},canonicalXml:'<definitions/>',validationReport:{},validatedVersionId:'version',updatedAt:'2026-11-05',normativeAuthority:{format:'costruct.bpmn.normative-document.v1',occurrenceCount:12,graphSha256:'a'.repeat(64),semanticSha256:'b'.repeat(64),diagramSha256:'c'.repeat(64)}}
function fixture(){
 const process=makeNode('process','bpmnContainer',null,'Process'),lane=makeNode('lane','bpmnLane','process','Lane'),task=makeNode('task','bpmnTask','lane','Task')
 const board:BoardDocument={id:'board',name:'Draft board',revision:3,camera:{focusX:0,focusY:0,zoom:1,pitch:0,distance:1000,panX:0,panY:0,yaw:0},layers:[],nodes:{process,lane,task},edges:{},order:['process','lane','task']}
 for(let i=0;i<500;i++){const n=makeNode('extra-'+i,'bpmnTask','lane','Extra_'+i);board.nodes[n.id]=n;board.order.push(n.id)}
 const snapshot={board:{id:'board',project_id:'project',name:board.name,revision:3,camera:board.camera,layers:[]},nodes:Object.values(board.nodes),edges:[],relationships:[],bpmnDefinitions:[definition]} as unknown as BoardSnapshot
 return {board,snapshot}
}
beforeEach(()=>{setAccessToken('canvas-test-token');bpmnDraftStates.set({})})
afterEach(()=>{vi.restoreAllMocks();bpmnDraftStates.set({})})

it.each(['process','lane','subprocess'])('keeps a %s move on the draft path after an unfinished title and preserves a later edit through the save reply',async root=>{
 const {board:baseline,snapshot}=fixture()
 if(root==='subprocess'){
  const sub=makeNode('sub','bpmnSubProcess','lane','Sub'),deep=makeNode('deep','bpmnSubProcess','sub','Deep')
  baseline.nodes[sub.id]=sub;baseline.nodes[deep.id]=deep;baseline.order.push(sub.id,deep.id)
  for(const node of Object.values(baseline.nodes))if(node.node_type==='bpmnTask')node.parent_node_id=deep.id
  snapshot.nodes=Object.values(baseline.nodes)
 }
 const captured=structuredClone(baseline)
 Object.values(captured.nodes).filter(node=>root==='process'||(node.id!=='process'&&(root!=='subprocess'||node.id!=='lane'))).forEach(node=>{node.x+=80;node.y+=40})
 const group=partitionGovernedBpmnOperations(baseline,captured,snapshot,diffBoards(baseline,captured)).mutationGroups[0]
 expect(group.operations).toEqual([{kind:'translate_di_aggregate',semantic_root_key:root==='process'?'Process':root==='lane'?'Lane':'Sub',dx:80,dy:40}])
 rememberBpmnDraft({storage_available:true,prepared:true,base_id:'base',project_id:'project',definition_id:'definition',board_id:'board',process_id:'process',definition_revision:2,board_revision:3,graph_sha256:'a'.repeat(64),requires_validation:true,pending_edit_count:1,pending_node_ids:['task'],pending_edge_ids:[]})
 const store=createCanvasStore(structuredClone(captured));store.data.snapshot=structuredClone(snapshot)
 let finish!:(value:Response)=>void
 const fetchMock=vi.spyOn(globalThis,'fetch').mockImplementation(()=>new Promise(resolve=>{finish=resolve}))
 const save=api.applyBpmnNormativeOperations('project','definition',buildBpmnRouteMutationRequest(group,'move-after-title',{expectedBoardRevision:3}),{draft:true})
 await vi.waitFor(()=>expect(fetchMock).toHaveBeenCalledOnce())
 expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/projects/project/bpmn/definitions/definition/drafts/operations')
 expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body))).toMatchObject({base_id:'base',operations:group.operations})
 // The local canvas already shows the move while the response is deliberately held.
 expect(store.doc.board.nodes.task.x).toBe(80);expect(store.doc.board.nodes.task.label.text).toBe('')
 store.doc.board.nodes.task.label={text:'A newer title typed while saving'}
 const receipt={format:'costruct.bpmn.draft-edit-result.v1',operation:'draft_canvas_patch',board_revision:4,definition_revision:2,project_id:'project',definition_id:'definition',board_id:'board',process_id:'process',requires_validation:true,pending_edit_count:2,pending_node_ids:group.nodeIds,pending_edge_ids:[],changed_nodes:group.nodeIds.map(id=>({...captured.nodes[id],revision:2})),changed_edges:[]} as unknown as BpmnNormativeMutationResult
 finish({status:200,ok:true,json:async()=>receipt} as Response)
 const saved=await save
 expect(applyCanonicalBpmnReceipt(store,baseline,captured,saved)).toBe(true)
 expect(store.doc.board.nodes.task.x).toBe(80)
 expect(store.doc.board.nodes.task.label.text).toBe('A newer title typed while saving')
 expect(baseline.nodes.task.label.text).toBe('')
 expect(Object.values(bpmnDraftStates.get())[0]).toMatchObject({requires_validation:true,pending_edit_count:2,board_revision:4})
})


it.each([false,true])('keeps the actual standalone-event UI action on drafts beside an unfinished title, without lanes: %s',async(noLanes)=>{
 const {board:baseline,snapshot}=fixture()
 Object.assign(baseline.nodes.process,{x:0,y:0,width:95000,height:550})
 Object.assign(baseline.nodes.lane,{x:0,y:50,width:95000,height:500})
 Object.assign(baseline.nodes.task,{x:180,y:110,width:120,height:90})
 Object.values(baseline.nodes).filter(node=>node.id.startsWith('extra-')).forEach((node,index)=>{node.x=800+index*180;node.y=110})
 const event=makeNode('event','bpmnBoundaryEvent','task','Event');Object.assign(event,{x:282,y:137,width:36,height:36})
 event.label={text:'Attached warning'};event.payload={...event.payload,bpmn_kind:'boundaryEvent',bpmn_attached_to_key:'Task',bpmn_cancel_activity:true,bpmn_event_definition:'error',bpmn_lane_id:'lane'}
 baseline.nodes.event=event;baseline.order.push(event.id)
 if(noLanes){
  delete baseline.nodes.lane;baseline.order=baseline.order.filter(id=>id!=='lane')
  Object.values(baseline.nodes).forEach(node=>{if(node.parent_node_id==='lane')node.parent_node_id='process';delete node.payload.bpmn_lane_id})
 }
 snapshot.nodes=Object.values(baseline.nodes)
 const store=createCanvasStore(structuredClone(baseline));store.data.snapshot=structuredClone(snapshot)
 store.actions.setSelection(['event']);expect(store.actions.ungroupSelection()).toBe(true)
 const captured=structuredClone(store.doc.board)
 expect(captured.nodes.event.node_type).toBe('bpmnIntermediateEvent')
 expect(captured.nodes.event.parent_node_id).toBe(noLanes?'process':'lane')
 expect(captured.nodes.event.payload.bpmn_attached_to_key).toBeUndefined()
 expect(captured.nodes.task.label.text).toBe('')
 const partition=partitionGovernedBpmnOperations(baseline,captured,snapshot,diffBoards(baseline,captured))
 expect(partition.genericOperations).toEqual([])
 const group=partition.mutationGroups[0];expect(group.operations).toEqual([expect.objectContaining({kind:'detach_boundary_event',semantic_node_key:'Event',target_lane_key:noLanes?null:'Lane'})])
 rememberBpmnDraft({storage_available:true,prepared:true,base_id:'base',project_id:'project',definition_id:'definition',board_id:'board',process_id:'process',definition_revision:2,board_revision:3,graph_sha256:'a'.repeat(64),requires_validation:true,pending_edit_count:1,pending_node_ids:['task'],pending_edge_ids:[]})
 let finish!:(value:Response)=>void
 const fetchMock=vi.spyOn(globalThis,'fetch').mockImplementation(()=>new Promise(resolve=>{finish=resolve}))
 const saving=api.applyBpmnNormativeOperations('project','definition',buildBpmnRouteMutationRequest(group,'standalone-after-title',{expectedBoardRevision:3}),{draft:true})
 await vi.waitFor(()=>expect(fetchMock).toHaveBeenCalledOnce())
 expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/projects/project/bpmn/definitions/definition/drafts/operations')
 expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body)).operations).toEqual(group.operations)
 store.doc.board.nodes.event.label={text:'Newer standalone title'}
 const receipt={format:'costruct.bpmn.draft-edit-result.v1',operation:'draft_canvas_patch',board_revision:4,definition_revision:2,project_id:'project',definition_id:'definition',board_id:'board',process_id:'process',requires_validation:true,pending_edit_count:2,pending_node_ids:['task','event'],pending_edge_ids:[],changed_nodes:[{...captured.nodes.event,revision:2}],changed_edges:[]} as unknown as BpmnNormativeMutationResult
 finish({status:200,ok:true,json:async()=>receipt} as Response)
 expect(applyCanonicalBpmnReceipt(store,baseline,captured,await saving)).toBe(true)
 expect(store.doc.board.nodes.event.node_type).toBe('bpmnIntermediateEvent')
 expect(store.doc.board.nodes.event.label.text).toBe('Newer standalone title')
 expect(store.doc.board.nodes.task.label.text).toBe('')
})

it('saves a real connector reconnection as a draft beside an unfinished title and preserves an undo through a delayed reply',async()=>{
 const {board:baseline,snapshot}=fixture()
 Object.assign(baseline.nodes.process,{x:0,y:0,width:95000,height:550})
 Object.assign(baseline.nodes.lane,{x:0,y:50,width:95000,height:500})
 Object.assign(baseline.nodes.task,{x:180,y:110,width:120,height:90})
 Object.values(baseline.nodes).filter(node=>node.id.startsWith('extra-')).forEach((node,index)=>{node.x=800+index*180;node.y=110})
 baseline.edges.flow={id:'flow',board_id:'board',model_object_id:null,source_node_id:'task',target_node_id:'extra-0',source:{port:'right',offset:.5},target:{port:'left',offset:.5},waypoints:[],routing:'smoothstep',style:{bpmnFlow:true,bpmnFlowKind:'sequence',bpmn_semantic_key:'Flow'},label:'Review route',directed:true,rewirable:false,sort_order:0,revision:1}
 baseline.order.push('flow');snapshot.edges=Object.values(baseline.edges);snapshot.nodes=Object.values(baseline.nodes)
 const store=createCanvasStore(structuredClone(baseline));store.data.snapshot=structuredClone(snapshot)
 expect(store.actions.updateEdge('flow',{target_node_id:'extra-1'})).toBe(true)
 const captured=structuredClone(store.doc.board)
 const partition=partitionGovernedBpmnOperations(baseline,captured,snapshot,diffBoards(baseline,captured));expect(partition.genericOperations).toEqual([])
 const group=partition.mutationGroups[0];expect(group.operations).toEqual([expect.objectContaining({kind:'rewire_flow',semantic_edge_key:'Flow',source_node_key:'Task',target_node_key:'Extra_1'})])
 rememberBpmnDraft({storage_available:true,prepared:true,base_id:'base',project_id:'project',definition_id:'definition',board_id:'board',process_id:'process',definition_revision:2,board_revision:3,graph_sha256:'a'.repeat(64),requires_validation:true,pending_edit_count:1,pending_node_ids:['task'],pending_edge_ids:[]})
 let finish!:(value:Response)=>void
 const fetchMock=vi.spyOn(globalThis,'fetch').mockImplementation(()=>new Promise(resolve=>{finish=resolve}))
 const saving=api.applyBpmnNormativeOperations('project','definition',buildBpmnRouteMutationRequest(group,'rewire-after-title',{expectedBoardRevision:3}),{draft:true})
 await vi.waitFor(()=>expect(fetchMock).toHaveBeenCalledOnce())
 expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/projects/project/bpmn/definitions/definition/drafts/operations')
 expect(store.doc.board.edges.flow.target_node_id).toBe('extra-1')
 expect(store.actions.undo()).toEqual({kind:'board',timelineIds:[]});expect(store.doc.board.edges.flow.target_node_id).toBe('extra-0')
 const receipt={format:'costruct.bpmn.draft-edit-result.v1',operation:'draft_canvas_patch',board_revision:4,definition_revision:2,project_id:'project',definition_id:'definition',board_id:'board',process_id:'process',requires_validation:true,pending_edit_count:2,pending_node_ids:['task'],pending_edge_ids:['flow'],base_graph_sha256:'a'.repeat(64),result_graph_sha256:'a'.repeat(64),semantic_sha256:'b'.repeat(64),diagram_sha256:'c'.repeat(64),current_version_id:'version',changed_nodes:[],changed_edges:[{...captured.edges.flow,revision:2}]} as unknown as BpmnNormativeMutationResult
 finish({status:200,ok:true,json:async()=>receipt} as Response)
 expect(applyCanonicalBpmnReceipt(store,baseline,captured,await saving)).toBe(true)
 expect(store.doc.board.edges.flow.target_node_id).toBe('extra-0')
 const undo=partitionGovernedBpmnOperations(baseline,store.doc.board,store.data.snapshot,diffBoards(baseline,store.doc.board))
 expect(undo.mutationGroups.flatMap(group=>group.operations)).toContainEqual(expect.objectContaining({kind:'rewire_flow',target_node_key:'Extra_0'}))
})

it.each(['create','delete'])('keeps a local undo visible through a delayed %s acknowledgement on a 500-task board',async action=>{
 const {board:baseline,snapshot}=fixture()
 const id='01000000-0000-4000-8000-000000000086'
 const flow={id,board_id:'board',model_object_id:null,source_node_id:'task',target_node_id:'extra-0',source:{port:'right' as const,offset:.5 as const},target:{port:'left' as const,offset:.5 as const},waypoints:[],routing:'smoothstep' as const,style:{bpmnFlow:true,bpmnFlowKind:'sequence',...(action==='delete'?{bpmn_semantic_key:'OriginalFlow'}:{})},label:'Keep this connector',directed:true,rewirable:true,sort_order:0,revision:1}
 if(action==='delete'){baseline.edges[id]=flow;baseline.order.push(id);snapshot.edges=Object.values(baseline.edges)}
 const store=createCanvasStore(structuredClone(baseline));store.data.snapshot=structuredClone(snapshot)
 if(action==='create')store.actions.createEdge(flow)
 else {store.actions.setSelection([], [id]);store.actions.deleteSelection()}
 const captured=structuredClone(store.doc.board)
 const partition=partitionGovernedBpmnOperations(baseline,captured,snapshot,diffBoards(baseline,captured))
 expect(partition.genericOperations).toEqual([])
 const group=partition.mutationGroups[0]
 expect(group.mode).toBe(action==='create'?'create':'remove')
 expect(group.operations[0].kind).toBe(action==='create'?'create_flow':'remove_bpmn_element')
 rememberBpmnDraft({storage_available:true,prepared:true,base_id:'base',project_id:'project',definition_id:'definition',board_id:'board',process_id:'process',definition_revision:2,board_revision:3,graph_sha256:'a'.repeat(64),requires_validation:true,pending_edit_count:1,pending_node_ids:['task'],pending_edge_ids:[]})
 let finish!:(value:Response)=>void
 const fetchMock=vi.spyOn(globalThis,'fetch').mockImplementation(()=>new Promise(resolve=>{finish=resolve}))
 const saving=api.applyBpmnNormativeOperations('project','definition',buildBpmnRouteMutationRequest(group,'structural-after-title',{expectedBoardRevision:3}),{draft:true})
 await vi.waitFor(()=>expect(fetchMock).toHaveBeenCalledOnce())
 expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/projects/project/bpmn/definitions/definition/drafts/operations')
 expect(Boolean(store.doc.board.edges[id])).toBe(action==='create')
 expect(store.actions.undo()).toEqual({kind:'board',timelineIds:[]})
 expect(Boolean(store.doc.board.edges[id])).toBe(action==='delete')
 const receipt={format:'costruct.bpmn.draft-edit-result.v1',operation:'draft_canvas_patch',board_revision:4,definition_revision:2,project_id:'project',definition_id:'definition',board_id:'board',process_id:'process',requires_validation:true,pending_edit_count:2,pending_node_ids:['task'],pending_edge_ids:[id],base_graph_sha256:'a'.repeat(64),result_graph_sha256:'a'.repeat(64),semantic_sha256:'b'.repeat(64),diagram_sha256:'c'.repeat(64),current_version_id:'version',changed_nodes:[],changed_edges:action==='create'?[{...flow,style:{...flow.style,bpmn_semantic_key:'Flow_'+id.replaceAll('-','')},revision:2}]:[],deleted_node_ids:[],deleted_edge_ids:action==='delete'?[id]:[]} as unknown as BpmnNormativeMutationResult
 finish({status:200,ok:true,json:async()=>receipt} as Response)
 expect(applyCanonicalBpmnReceipt(store,baseline,captured,await saving)).toBe(true)
 expect(Boolean(store.doc.board.edges[id])).toBe(action==='delete')
 expect(store.doc.board.nodes.task.label.text).toBe('')
 expect(Boolean(baseline.edges[id])).toBe(action==='create')
 expect(store.data.snapshot.edges.some(edge=>edge.id===id)).toBe(action==='create')
 const undo=partitionGovernedBpmnOperations(baseline,store.doc.board,store.data.snapshot,diffBoards(baseline,store.doc.board))
 expect(undo.genericOperations).toEqual([])
 expect(undo.mutationGroups[0].operations[0].kind).toBe(action==='create'?'remove_bpmn_element':'create_flow')
})

it('keeps new node identity through an early Undo, saved deletion, and Redo on a 500-task board',async()=>{
 const {board:baseline,snapshot}=fixture();const store=createCanvasStore(structuredClone(baseline));store.data.snapshot=structuredClone(snapshot)
 const id='42d5939f-fd82-4db2-b370-605075b0260a';const fresh=makeNode(id,'bpmnTask','lane','');fresh.model_object_id=null;fresh.payload={bpmn_kind:'task',bpmn_task_type:'task',bpmn_process_container_id:'process',bpmn_lane_id:'lane'};fresh.label={text:'Unfinished new task',fontSize:22};fresh.style={fill:'#345678'}
 store.actions.createNode(fresh)
 const captured=structuredClone(store.doc.board);const planned=partitionGovernedBpmnOperations(baseline,captured,snapshot,diffBoards(baseline,captured));expect(planned.genericOperations).toEqual([]);expect(planned.mutationGroups).toHaveLength(1)
 const group=planned.mutationGroups[0];expect(group.operations[0]).toMatchObject({kind:'create_node',client_node_id:id,name:'Unfinished new task',style:{fill:'#345678'}})
 rememberBpmnDraft({storage_available:true,prepared:true,base_id:'base',project_id:'project',definition_id:'definition',board_id:'board',process_id:'process',definition_revision:2,board_revision:3,graph_sha256:'a'.repeat(64),requires_validation:true,pending_edit_count:1,pending_node_ids:['task'],pending_edge_ids:[]})
 let finish!:(value:Response)=>void;const fetchMock=vi.spyOn(globalThis,'fetch').mockImplementation(()=>new Promise(resolve=>{finish=resolve}))
 const pending=api.applyBpmnNormativeOperations('project','definition',buildBpmnRouteMutationRequest(group,'new-node-held',{expectedBoardRevision:3}),{draft:true});await vi.waitFor(()=>expect(fetchMock).toHaveBeenCalledOnce())
 expect(String(fetchMock.mock.calls[0][0])).toContain('/drafts/operations');store.actions.undo();expect(store.doc.board.nodes[id]).toBeUndefined()
 const saved={...captured.nodes[id],model_object_id:'allocated-model',payload:{...captured.nodes[id].payload,bpmn_semantic_key:'Node_'+id.replaceAll('-',''),bpmn_profile:'profile'},revision:1}
 const receipt={format:'costruct.bpmn.draft-edit-result.v1',operation:'draft_canvas_patch',result_graph_sha256:'a'.repeat(64),semantic_sha256:'b'.repeat(64),diagram_sha256:'c'.repeat(64),board_revision:4,definition_revision:2,project_id:'project',definition_id:'definition',board_id:'board',process_id:'process',requires_validation:true,pending_edit_count:2,changed_nodes:[saved],changed_edges:[],deleted_node_ids:[],deleted_edge_ids:[]} as unknown as BpmnNormativeMutationResult
 finish({status:200,ok:true,json:async()=>receipt} as Response);expect(applyCanonicalBpmnReceipt(store,baseline,captured,await pending)).toBe(true);expect(store.doc.board.nodes[id]).toBeUndefined()
 const removed=structuredClone(store.doc.board);const removal=partitionGovernedBpmnOperations(baseline,removed,store.data.snapshot,diffBoards(baseline,removed));expect(removal.genericOperations).toEqual([]);expect(removal.mutationGroups[0].operations).toEqual([{kind:'remove_bpmn_element',semantic_element_key:saved.payload.bpmn_semantic_key,element_kind:'node'}])
 const deleted={...receipt,board_revision:5,changed_nodes:[],deleted_node_ids:[id]};expect(applyCanonicalBpmnReceipt(store,baseline,removed,deleted)).toBe(true)
 store.actions.redo();expect(store.doc.board.nodes[id].model_object_id).toBe('allocated-model');expect(store.doc.board.nodes[id].label.fontSize).toBe(22)
 const redo=partitionGovernedBpmnOperations(baseline,store.doc.board,store.data.snapshot,diffBoards(baseline,store.doc.board));expect(redo.genericOperations).toEqual([]);expect(redo.mutationGroups[0].operations).toEqual([{kind:'restore_node',client_node_id:id}])
})

it('keeps a newer Undo when a node deletion reply arrives late',()=>{
 const {board:baseline,snapshot}=fixture();const store=createCanvasStore(structuredClone(baseline));store.data.snapshot=structuredClone(snapshot)
 store.actions.setSelection(['task']);store.actions.deleteSelection();const captured=structuredClone(store.doc.board)
 const group=partitionGovernedBpmnOperations(baseline,captured,snapshot,diffBoards(baseline,captured)).mutationGroups[0];expect(group.operations).toEqual([{kind:'remove_bpmn_element',semantic_element_key:'Task',element_kind:'node'}])
 store.actions.undo();expect(store.doc.board.nodes.task).toBeDefined()
 const receipt={operation:'draft_canvas_patch',result_graph_sha256:'a'.repeat(64),semantic_sha256:'b'.repeat(64),diagram_sha256:'c'.repeat(64),requires_validation:true,board_revision:4,definition_revision:2,definition_id:'definition',changed_nodes:[],changed_edges:[],deleted_node_ids:['task'],deleted_edge_ids:[]} as unknown as BpmnNormativeMutationResult
 expect(applyCanonicalBpmnReceipt(store,baseline,captured,receipt)).toBe(true);expect(store.doc.board.nodes.task).toBeDefined();expect(baseline.nodes.task).toBeUndefined()
 const next=partitionGovernedBpmnOperations(baseline,store.doc.board,store.data.snapshot,diffBoards(baseline,store.doc.board));expect(next.genericOperations).toEqual([]);expect(next.mutationGroups[0].operations).toEqual([{kind:'restore_node',client_node_id:'task'}])
})

it('saves a newly drawn task and its connector in one ordered draft batch',()=>{
 const {board:baseline,snapshot}=fixture();const store=createCanvasStore(structuredClone(baseline));store.data.snapshot=structuredClone(snapshot)
 const id='7be5b49f-c9e7-47fc-899a-ab9910d36355';const fresh=makeNode(id,'bpmnTask','lane','');fresh.model_object_id=null;fresh.payload={bpmn_kind:'task',bpmn_task_type:'task',bpmn_process_container_id:'process',bpmn_lane_id:'lane'}
 store.actions.createNode(fresh)
 const edgeId='25baecf3-f281-4d8f-aa76-6138f04c9af1'
 store.actions.createEdge({id:edgeId,board_id:'board',model_object_id:null,source_node_id:'task',target_node_id:id,source:{port:'right',offset:.5},target:{port:'left',offset:.5},waypoints:[],routing:'smoothstep',style:{bpmnFlow:true,bpmnFlowKind:'sequence'},label:'',directed:true,rewirable:true,sort_order:0,revision:1})
 const partition=partitionGovernedBpmnOperations(baseline,store.doc.board,snapshot,diffBoards(baseline,store.doc.board))
 expect(partition.genericOperations).toEqual([]);expect(partition.mutationGroups).toHaveLength(1)
 expect(partition.mutationGroups[0].operations).toEqual([expect.objectContaining({kind:'create_node',client_node_id:id}),expect.objectContaining({kind:'create_flow',client_edge_id:edgeId,source_node_key:'Task',target_node_key:'Node_'+id.replaceAll('-','')})])
})
