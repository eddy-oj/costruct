import * as authorityApi from '../bpmnNormativeAuthority'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, setAccessToken } from '../api'
import type { BoardDocument, BpmnDefinition, BpmnNormativeMutationRequest, BpmnNormativeMutationResult } from '../types'
import { makeBpmnNode } from './bpmn'
import { createCanvasStore } from './engine/store'
import { createBpmnEditRecovery, bpmnAwareCanvasStatus, type PendingBpmnEdit, type BpmnEditRecovery } from './bpmnEditRecovery'
import { saveBpmnElementEdit, sendPendingBpmnElementEdit, type SaveBpmnElementOptions } from './bpmnElementEdit'
import { applyCanonicalBpmnReceipt } from './canonicalBpmnReceipt'

const sessions: BpmnEditRecovery[] = []
const token=(user:string)=>`header.${btoa(JSON.stringify({sub:user}))}.signature`
function fixture(board?: BoardDocument, key='account-A:board:bpmn') {
 const process=makeBpmnNode({id:'process',boardId:'board',kind:'bpmnContainer',label:'Process',x:0,y:0});process.model_object_id='process-model';process.payload.bpmn_semantic_key='Process'
 const task=makeBpmnNode({id:'task',boardId:'board',kind:'bpmnTask',label:'Saved title',parentId:'process',processId:'process',x:100,y:100,payload:{bpmn_semantic_key:'Task',bpmn_task_type:'task'}})
 const other={...structuredClone(task),id:'other',payload:{...task.payload,bpmn_semantic_key:'Other'}}
 const initial:BoardDocument=board||{id:'board',name:'Board',revision:4,camera:{focusX:0,focusY:0,zoom:1,pitch:Math.PI/2,distance:1200,panX:0,panY:0,yaw:0},layers:[],nodes:{process,task,other},edges:{},order:['process','task','other']}
 const store=createCanvasStore(structuredClone(initial));const baseline=structuredClone(initial)
 store.data.snapshot.bpmnDefinitions=[{id:'definition',processModelObjectId:'process-model',revision:1,normativeAuthority:{graphSha256:'a'.repeat(64),semanticSha256:'b'.repeat(64),diagramSha256:'c'.repeat(64)}} as BpmnDefinition]
 const onState=vi.fn()
 const options:SaveBpmnElementOptions={store,projectId:'project',boardId:'board',canEdit:true,getBoardRevision:()=>baseline.revision,flushCurrentBoard:vi.fn(async()=>{}),reloadCurrentBoard:vi.fn(async()=>{}),afterCanonicalSave:vi.fn(async()=>{}),applyCanonicalResult:(result,captured)=>result.board_revision<baseline.revision?true:applyCanonicalBpmnReceipt(store,baseline,captured,result)}
 const recovery=createBpmnEditRecovery({store,projectId:'project',boardId:'board',key,onState,send:(entry,before,current)=>sendPendingBpmnElementEdit(options,entry,before,current)})
 sessions.push(recovery)
 return {store,baseline,options,recovery,onState,key}
}
function receipt(request:BpmnNormativeMutationRequest,state:ReturnType<typeof fixture>,revision=5):BpmnNormativeMutationResult {
 const operation=request.operations[0] as PendingBpmnEdit['operation'];const nodeId=operation.semantic_node_key==='Other'?'other':'task';const old=state.store.doc.board.nodes[nodeId]
 return {operation:'draft_canvas_patch',definition_id:'definition',definition_revision:1,board_revision:revision,result_graph_sha256:'a'.repeat(64),semantic_sha256:'b'.repeat(64),diagram_sha256:'c'.repeat(64),changed_nodes:[{...old,node_type:operation.node_type,label:{...old.label,text:operation.name},payload:{...old.payload,bpmn_task_type:operation.subtype},revision:old.revision+1}],changed_edges:[],deleted_node_ids:[],deleted_edge_ids:[],requires_validation:true} as unknown as BpmnNormativeMutationResult
}
function edit(state:ReturnType<typeof fixture>,name:string,nodeId='task') {
 return saveBpmnElementEdit({...state.options,recovery:state.recovery},nodeId,{nodeType:'bpmnTask',name,subtype:'task'})
}
beforeEach(()=>{localStorage.clear();setAccessToken(token('A'));vi.useFakeTimers()})
afterEach(()=>{for(const session of sessions.splice(0))session.dispose();localStorage.clear();setAccessToken('');vi.useRealTimers();vi.restoreAllMocks()})

it('persists an instant title/type proposal before the board flush or request, then restores it on reload',async()=>{
 const state=fixture();let finish!:()=>void
 state.options.flushCurrentBoard=()=>new Promise(resolve=>{finish=resolve})
 const send=vi.spyOn(api,'applyBpmnNormativeOperations').mockRejectedValue(new TypeError('offline'))
 const waiting=saveBpmnElementEdit({...state.options,recovery:state.recovery},'task',{nodeType:'bpmnGateway',name:'Local decision',subtype:'parallel'}).catch(error=>error)
 expect(state.store.$nodeEditPreviews.get().task).toMatchObject({node_type:'bpmnGateway',label:{text:'Local decision'}})
 expect(JSON.parse(localStorage.getItem(state.key)!).entries[0].operation).toMatchObject({node_type:'bpmnGateway',name:'Local decision'})
 expect(send).not.toHaveBeenCalled();finish();expect(await waiting).toMatchObject({queued:true,retryable:true})
 state.recovery.dispose()
 const remote=structuredClone(state.baseline);remote.nodes.task.x=700;remote.nodes.task.label.fontSize=31;remote.nodes.task.payload.bpmn_agent_activity_binding={remote:'preserve'}
 const reopened=fixture(remote)
 expect(reopened.store.$nodeEditPreviews.get().task).toMatchObject({node_type:'bpmnGateway',label:{text:'Local decision',fontSize:31},payload:{bpmn_gateway_type:'parallel',bpmn_agent_activity_binding:{remote:'preserve'}}})
 expect(reopened.store.doc.board.nodes.task.x).toBe(700)
 send.mockImplementation(async(_p,_d,request)=>receipt(request,reopened,8))
 await reopened.recovery.resume();expect(reopened.recovery.pending()).toEqual([]);expect(localStorage.getItem(state.key)).toBeNull()
 expect(reopened.store.doc.board.nodes.task.label.text).toBe('Local decision')
})

it('retries the exact request after a lost acknowledgement and preserves a newer collaborator value',async()=>{
 const first=fixture();let original!:BpmnNormativeMutationRequest
 const send=vi.spyOn(api,'applyBpmnNormativeOperations').mockImplementation(async(_p,_d,request)=>{original=structuredClone(request);throw new TypeError('reply lost after commit')})
 await expect(edit(first,'Accepted once')).rejects.toMatchObject({queued:true})
 first.recovery.dispose()
 const server=structuredClone(first.baseline);server.revision=9;server.nodes.task.label.text='Colleague edited afterward'
 const reopened=fixture(server)
 send.mockImplementation(async(_p,_d,request)=>{expect(request).toEqual(original);return receipt(request,reopened,5)})
 await reopened.recovery.resume()
 expect(send).toHaveBeenCalledTimes(2);expect(reopened.store.doc.board.nodes.task.label.text).toBe('Colleague edited afterward')
 expect(reopened.store.$nodeEditPreviews.get().task).toBeUndefined();expect(reopened.recovery.pending()).toEqual([])
})

it('keeps an active request and coalesces only edits that have never been sent',async()=>{
 const state=fixture();let firstDone!:()=>void
 const requests:BpmnNormativeMutationRequest[]=[]
 vi.spyOn(api,'applyBpmnNormativeOperations').mockImplementation(async(_p,_d,request)=>{requests.push(structuredClone(request));if(requests.length===1)await new Promise<void>(resolve=>{firstDone=resolve});return receipt(request,state,4+requests.length)})
 const first=edit(state,'First');await vi.waitFor(()=>expect(requests).toHaveLength(1))
 const second=edit(state,'Second');const third=edit(state,'Newest')
 expect(state.recovery.pending().map(entry=>entry.operation.name)).toEqual(['First','Newest'])
 expect(state.store.$nodeEditPreviews.get().task.label?.text).toBe('Newest')
 firstDone();await Promise.all([first,second,third])
 expect(requests.map(request=>(request.operations[0] as PendingBpmnEdit['operation']).name)).toEqual(['First','Newest'])
 expect(state.store.doc.board.nodes.task.label.text).toBe('Newest')
})

it('does not drop an active intent while it waits for earlier board changes to flush',async()=>{
 const state=fixture();let finish!:()=>void;let flushes=0
 state.options.flushCurrentBoard=async()=>{if(++flushes===1)await new Promise<void>(resolve=>{finish=resolve})}
 const send=vi.spyOn(api,'applyBpmnNormativeOperations').mockImplementation(async(_p,_d,request)=>receipt(request,state,4+flushes))
 const first=edit(state,'Waiting first');const next=edit(state,'Waiting newer')
 expect(state.recovery.pending()).toHaveLength(2);expect(send).not.toHaveBeenCalled()
 finish();await Promise.all([first,next]);expect(send).toHaveBeenCalledTimes(2)
})

it('saves unrelated nodes after a permanent rejection and lets a correction replace the rejected proposal',async()=>{
 const state=fixture();let finish!:()=>void
 const send=vi.spyOn(api,'applyBpmnNormativeOperations').mockImplementation(async(_p,_d,request)=>{const op=request.operations[0] as PendingBpmnEdit['operation'];if(op.name==='Rejected'){await new Promise<void>(resolve=>{finish=resolve});throw Object.assign(new Error('Needs correction'),{status:422})}return receipt(request,state,6)})
 const rejected=edit(state,'Rejected').catch(error=>error);const other=edit(state,'Other saved','other')
 await vi.waitFor(()=>expect(send).toHaveBeenCalledOnce());finish()
 expect(await rejected).toMatchObject({retryable:false});await other
 expect(state.recovery.pending()).toHaveLength(1);expect(state.recovery.pending()[0].review).toBe(true)
 await edit(state,'Corrected');expect(state.recovery.pending()).toEqual([])
})

it('automatically retries on reconnect without crossing accounts',async()=>{
 const state=fixture();const send=vi.spyOn(api,'applyBpmnNormativeOperations').mockRejectedValue(new TypeError('offline'))
 await expect(edit(state,'A pending')).rejects.toMatchObject({queued:true})
 setAccessToken(token('B'));window.dispatchEvent(new Event('online'));await vi.advanceTimersByTimeAsync(30_000)
 expect(send).toHaveBeenCalledOnce();expect(localStorage.getItem(state.key)).not.toBeNull()
 const second=fixture(undefined,'account-B:board:bpmn');expect(second.recovery.pending()).toEqual([])
 setAccessToken(token('A'));const reopened=fixture()
 send.mockImplementation(async(_p,_d,request)=>receipt(request,reopened))
 window.dispatchEvent(new Event('online'));await vi.waitFor(()=>expect(reopened.recovery.pending()).toEqual([]))
 expect(send).toHaveBeenCalledTimes(2)
})

it('keeps a queued edit if the account changes while its flush is waiting',async()=>{
 const state=fixture();let finish!:()=>void;state.options.flushCurrentBoard=()=>new Promise(resolve=>{finish=resolve})
 const send=vi.spyOn(api,'applyBpmnNormativeOperations')
 const waiting=edit(state,'A waiting').catch(error=>error)
 setAccessToken(token('B'));finish();await waiting;await vi.runAllTicks()
 expect(send).not.toHaveBeenCalled();expect(JSON.parse(localStorage.getItem(state.key)!).entries[0].operation.name).toBe('A waiting')
})

it('rechecks permissions after reopening and stops automatic retries for read-only edits',async()=>{
 const first=fixture();vi.spyOn(api,'applyBpmnNormativeOperations').mockRejectedValue(new TypeError('offline'))
 await expect(edit(first,'Keep my edit')).rejects.toMatchObject({queued:true});first.recovery.dispose()
 const reopened=fixture();reopened.options.canEdit=false
 const send=vi.spyOn(api,'applyBpmnNormativeOperations').mockImplementation(async(_p,_d,request)=>receipt(request,reopened))
 send.mockClear();await reopened.recovery.resume();window.dispatchEvent(new Event('online'));await vi.advanceTimersByTimeAsync(30_000)
 expect(send).not.toHaveBeenCalled();expect(reopened.recovery.pending()[0].review).toBe(true)
 expect(reopened.store.$nodeEditPreviews.get().task.label?.text).toBe('Keep my edit')
})

it('never recreates a removed element while recovering its title',async()=>{
 const first=fixture();vi.spyOn(api,'applyBpmnNormativeOperations').mockRejectedValue(new TypeError('offline'))
 await expect(edit(first,'Removed later')).rejects.toMatchObject({queued:true});first.recovery.dispose()
 const remote=structuredClone(first.baseline);delete remote.nodes.task;remote.order=remote.order.filter(id=>id!=='task')
 const reopened=fixture(remote);const send=vi.spyOn(api,'applyBpmnNormativeOperations');send.mockClear()
 await reopened.recovery.resume();expect(send).not.toHaveBeenCalled();expect(reopened.recovery.pending()[0].review).toBe(true)
 expect(reopened.store.doc.board.nodes.task).toBeUndefined()
})

it('is honest about unavailable recovery storage and keeps edits visible in the tab',async()=>{
 const state=fixture();vi.spyOn(Storage.prototype,'setItem').mockImplementation(()=>{throw new Error('quota')})
 vi.spyOn(api,'applyBpmnNormativeOperations').mockRejectedValue(new TypeError('offline'))
 await expect(edit(state,'Tab only')).rejects.toMatchObject({queued:true,persisted:false})
 expect(state.store.$nodeEditPreviews.get().task.label?.text).toBe('Tab only')
 expect(state.onState).toHaveBeenLastCalledWith(expect.objectContaining({state:'offline',persisted:false}))
})

it('can enqueue immediately after resuming an empty queue',async()=>{
 const state=fixture();const empty=state.recovery.resume()
 vi.spyOn(api,'applyBpmnNormativeOperations').mockImplementation(async(_p,_d,request)=>receipt(request,state))
 const saving=edit(state,'After idle');await Promise.all([empty,saving]);expect(state.recovery.pending()).toEqual([])
})

it.each(['scope','operation','type','json'])('ignores damaged or foreign recovered proposals: %s',async damage=>{
 const first=fixture();vi.spyOn(api,'applyBpmnNormativeOperations').mockRejectedValue(new TypeError('offline'))
 await expect(edit(first,'Stored')).rejects.toMatchObject({queued:true});first.recovery.dispose()
 const stored=JSON.parse(localStorage.getItem(first.key)!)
 if(damage==='scope')stored.entries[0].boardId='foreign-board'
 else if(damage==='operation')stored.entries[0].request.operations=[]
 else if(damage==='type')stored.entries[0].operation.node_type='bpmnImaginary'
 localStorage.setItem(first.key,damage==='json'?'{damaged':JSON.stringify(stored))
 const reopened=fixture();expect(reopened.recovery.pending()).toEqual([]);expect(reopened.store.$nodeEditPreviews.get().task).toBeUndefined()
})

it('resolves a just-created node identity after its earlier board save finishes',async()=>{
 const state=fixture();delete state.store.doc.board.nodes.task.payload.bpmn_semantic_key
 state.options.flushCurrentBoard=async()=>{state.store.doc.board.nodes.task.payload.bpmn_semantic_key='Node_new';state.store.doc.board.nodes.task.model_object_id='new-model'}
 const send=vi.spyOn(api,'applyBpmnNormativeOperations').mockImplementation(async(_p,_d,request)=>receipt(request,state))
 await edit(state,'Name after creating')
 expect(send.mock.calls[0][2].operations[0]).toMatchObject({semantic_node_key:'Node_new',name:'Name after creating'})
})

it('keeps explicit AI and view removals through reload while preserving unrelated settings',async()=>{
 const state=fixture();state.store.doc.board.nodes.task.payload.bpmn_agent_activity_binding={schema_version:3,agent_classification:'agentic'}
 vi.spyOn(api,'applyBpmnNormativeOperations').mockRejectedValue(new TypeError('offline'))
 await expect(saveBpmnElementEdit({...state.options,recovery:state.recovery},'task',{nodeType:'bpmnTask',name:'Remove AI',subtype:'task',agentBinding:null})).rejects.toMatchObject({queued:true})
 const saved=state.recovery.pending()[0];expect(saved.operation).toHaveProperty('agent_binding',null)
 state.recovery.dispose();const remote=structuredClone(state.baseline);remote.nodes.task.payload.bpmn_agent_activity_binding={old:'still on server'};remote.nodes.task.payload.other_setting='keep'
 const reopened=fixture(remote)
 expect(reopened.store.$nodeEditPreviews.get().task.payload?.bpmn_agent_activity_binding).toBeUndefined()
 expect(reopened.store.$nodeEditPreviews.get().task.payload?.other_setting).toBe('keep')
 expect(reopened.recovery.pending()[0].operation).toHaveProperty('agent_binding',null)
})

it('keeps newer edits visible while validation holds their server requests',async()=>{
 const state=fixture();const release=await state.recovery.holdForValidation('process')
 const send=vi.spyOn(api,'applyBpmnNormativeOperations').mockImplementation(async(_p,_d,request)=>receipt(request,state))
 const pending=edit(state,'Typed during validation')
 expect(send).not.toHaveBeenCalled();expect(state.store.$nodeEditPreviews.get().task.label?.text).toBe('Typed during validation')
 expect(localStorage.getItem(state.key)).not.toBeNull()
 release();await pending;expect(send).toHaveBeenCalledOnce()
})

it('does not validate past an unsaved local proposal',async()=>{
 const state=fixture();vi.spyOn(api,'applyBpmnNormativeOperations').mockRejectedValue(new TypeError('offline'))
 await expect(edit(state,'Waiting for connection')).rejects.toMatchObject({queued:true})
 await expect(state.recovery.holdForValidation('process')).rejects.toThrow('pending BPMN edits')
 expect(state.store.$nodeEditPreviews.get().task.label?.text).toBe('Waiting for connection')
})


it('does not report the whole canvas saved while a semantic proposal is still offline',async()=>{
 const state=fixture();vi.spyOn(api,'applyBpmnNormativeOperations').mockRejectedValue(new TypeError('offline'))
 await expect(edit(state,'Still pending')).rejects.toMatchObject({queued:true})
 expect(bpmnAwareCanvasStatus('saved',state.recovery.state())).toBe('offline')
 expect(bpmnAwareCanvasStatus('conflict',state.recovery.state())).toBe('conflict')
 state.recovery.dispose()
 const other=fixture(undefined,'another-key');expect(bpmnAwareCanvasStatus('saved',other.recovery.state())).toBe('saved')
})


it('ignores a late response after leaving a board without changing accounts',async()=>{
 const state=fixture();let finish!:(value:BpmnNormativeMutationResult)=>void;let request!:BpmnNormativeMutationRequest
 vi.spyOn(api,'applyBpmnNormativeOperations').mockImplementation(async(_p,_d,value)=>{request=value;return await new Promise(resolve=>{finish=resolve})})
 const apply=vi.spyOn(state.options,'applyCanonicalResult');const pending=edit(state,'Before navigation').catch(error=>error)
 await vi.waitFor(()=>expect(request).toBeDefined());state.recovery.dispose();await pending
 finish(receipt(request,state));await vi.waitFor(()=>expect(state.recovery.state().pending).toBe(1))
 await Promise.resolve();await Promise.resolve()
 expect(apply).not.toHaveBeenCalled();expect(state.options.reloadCurrentBoard).not.toHaveBeenCalled();expect(state.options.afterCanonicalSave).not.toHaveBeenCalled()
 expect(localStorage.getItem(state.key)).not.toBeNull()
})


it.each(['unknown_conflict','bpmn_idempotency_key_reused'])('keeps %s for correction without automatic retries',async code=>{
 const state=fixture();const send=vi.spyOn(api,'applyBpmnNormativeOperations').mockRejectedValue({status:409,body:{detail:{code}}})
 await expect(edit(state,'Needs attention')).rejects.toMatchObject({queued:true,retryable:false})
 window.dispatchEvent(new Event('online'));await vi.advanceTimersByTimeAsync(30_000)
 expect(send).toHaveBeenCalledOnce();expect(state.recovery.pending()[0].review).toBe(true)
 expect(state.store.$nodeEditPreviews.get().task.label?.text).toBe('Needs attention')
})

it('automatically retries an enumerated transient race with the same request identity',async()=>{
 const state=fixture();const conflict={status:409,body:{detail:{code:'stale_board_revision'}}}
 vi.spyOn(authorityApi,'readBpmnNormativeAuthority').mockResolvedValue({board_revision:4,definition_revision:1,graph_sha256:'a'.repeat(64)})
 let calls=0;const send=vi.spyOn(api,'applyBpmnNormativeOperations').mockImplementation(async(_p,_d,request)=>{if(++calls<=3)throw conflict;return receipt(request,state)})
 await expect(edit(state,'Retry a real race')).rejects.toMatchObject({queued:true,retryable:true})
 expect(state.recovery.pending()[0].review).toBe(false)
 await vi.advanceTimersByTimeAsync(1000)
 expect(send).toHaveBeenCalledTimes(4);expect(new Set(send.mock.calls.map(call=>call[2].client_request_id)).size).toBe(1)
 expect(state.recovery.pending()).toEqual([])
})
