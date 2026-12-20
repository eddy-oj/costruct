/** Opt-in live QA only. Never runs against a server during the normal test suite. */
import { afterEach, expect, it, vi } from 'vitest'
import { writeFileSync } from 'node:fs'
import { api, setAccessToken } from '../api'
import { bpmnDraftStates, readBpmnDraft, validateBpmnDraft } from '../bpmnDrafts'
import { createCanvasStore, boardFromSnapshot } from './engine/store'
import { createBpmnEditRecovery, type BpmnEditRecovery } from './bpmnEditRecovery'
import { saveBpmnElementEdit, sendPendingBpmnElementEdit, type SaveBpmnElementOptions } from './bpmnElementEdit'
import { applyCanonicalBpmnReceipt } from './canonicalBpmnReceipt'

const enabled=Boolean(process.env.BPMN_QA_BASE && process.env.BPMN_QA_TOKEN && process.env.BPMN_QA_FIXTURES)
const scopes=enabled?JSON.parse(process.env.BPMN_QA_FIXTURES!):[]
const rows:Array<Record<string,unknown>>=[]
const controllers:BpmnEditRecovery[]=[]
afterEach(()=>{for(const controller of controllers.splice(0))controller.dispose();vi.restoreAllMocks();setAccessToken('');bpmnDraftStates.set({});localStorage.clear()})
for(const count of [10,100,500])it.skipIf(!enabled)(`live offline BPMN recovery on the ${count}-task agent board`,async()=>{
 const fixture=scopes.find((value:{count:number})=>value.count===count);const base=process.env.BPMN_QA_BASE!
 const nativeFetch=globalThis.fetch.bind(globalThis)
 let offline=false,loseReply=false
 const samples:Array<Record<string,unknown>>=[]
 vi.spyOn(globalThis,'fetch').mockImplementation(async(input,init)=>{
  const url=String(input).startsWith('/api/v1')?base+String(input).slice('/api/v1'.length):String(input)
  if(offline)throw new TypeError('Simulated connection loss before sending')
  const started=performance.now();const response=await nativeFetch(url,init)
  await response.clone().arrayBuffer()
  if(url.endsWith('/drafts/operations'))samples.push({seconds:(performance.now()-started)/1000,status:response.status})
  if(loseReply && url.endsWith('/drafts/operations')){loseReply=false;throw new TypeError('Simulated lost reply after the server committed')}
  return response
 })
 setAccessToken(process.env.BPMN_QA_TOKEN!);bpmnDraftStates.set({})
 const initialStatus=await readBpmnDraft(fixture.project,fixture.definition,fixture.board,fixture.process)
 expect(initialStatus.requires_validation).toBe(false)
 const firstSnapshot=await api.snapshot(fixture.board)
 const firstBoard=boardFromSnapshot(firstSnapshot)
 const semanticKey=count===500?'Extra_0':'Task_0'
 const original=Object.values(firstBoard.nodes).find(node=>node.payload.bpmn_semantic_key===semanticKey)!
 expect(original).toBeDefined();const originalSubtype=String(original.payload.bpmn_task_type||'task')
 const key=`qa-v93:${process.env.BPMN_QA_APP}:${process.env.BPMN_QA_HUMAN}:${fixture.board}:bpmn`
 function open(snapshot:typeof firstSnapshot){
  const board=boardFromSnapshot(snapshot);const baseline=structuredClone(board);const store=createCanvasStore(board,snapshot)
  const options:SaveBpmnElementOptions={store,projectId:fixture.project,boardId:fixture.board,canEdit:true,getBoardRevision:()=>baseline.revision,
   flushCurrentBoard:async()=>{},reloadCurrentBoard:async()=>{throw new Error('An exact editing receipt should not require a second snapshot')},afterCanonicalSave:async()=>{},
   applyCanonicalResult:(result,captured)=>result.board_revision<baseline.revision?true:applyCanonicalBpmnReceipt(store,baseline,captured,result)}
  const controller=createBpmnEditRecovery({store,projectId:fixture.project,boardId:fixture.board,key,send:(entry,before,current)=>sendPendingBpmnElementEdit(options,entry,before,current)})
  controllers.push(controller);return {store,options,controller}
 }
 let restoredCleanly=false
 try {
 const first=open(firstSnapshot);offline=true
 const started=performance.now()
 const pending=saveBpmnElementEdit({...first.options,recovery:first.controller},original.id,{nodeType:'bpmnTask',name:`Offline title ${count}`,subtype:originalSubtype})
 expect(first.store.$nodeEditPreviews.get()[original.id].label?.text).toBe(`Offline title ${count}`)
 const previewStateMs=performance.now()-started
 await expect(pending).rejects.toMatchObject({queued:true,retryable:true,persisted:true})
 const firstId=first.controller.pending()[0].id;first.controller.dispose();offline=false
 const second=open(await api.snapshot(fixture.board))
 expect(second.store.$nodeEditPreviews.get()[original.id].label?.text).toBe(`Offline title ${count}`)
 await second.controller.resume();expect(second.controller.pending()).toEqual([])
 let status=await readBpmnDraft(fixture.project,fixture.definition,fixture.board,fixture.process)
 expect(status.pending_edit_count).toBe(1)
 loseReply=true
 await expect(saveBpmnElementEdit({...second.options,recovery:second.controller},original.id,{nodeType:'bpmnGateway',name:`Lost reply decision ${count}`,subtype:'parallel'})).rejects.toMatchObject({queued:true,retryable:true})
 const lostId=second.controller.pending()[0].id;expect(lostId).not.toBe(firstId)
 second.controller.dispose()
 const third=open(await api.snapshot(fixture.board));expect(third.controller.pending()[0].id).toBe(lostId)
 await third.controller.resume();expect(third.controller.pending()).toEqual([])
 status=await readBpmnDraft(fixture.project,fixture.definition,fixture.board,fixture.process)
 expect(status.pending_edit_count).toBe(2)
 expect(third.store.doc.board.nodes[original.id].node_type).toBe('bpmnGateway')
 await saveBpmnElementEdit({...third.options,recovery:third.controller},original.id,{nodeType:'bpmnTask',name:String(original.label.text||''),subtype:originalSubtype})
 const validationStarted=performance.now();const validation=await validateBpmnDraft(fixture.project,fixture.definition,fixture.board,fixture.process)
 const validationSeconds=(performance.now()-validationStarted)/1000
 expect(validation?.validated).toBe(true)
 const final=boardFromSnapshot(await api.snapshot(fixture.board));const restored=final.nodes[original.id]
 expect(restored.node_type).toBe(original.node_type);expect(restored.label.text).toBe(original.label.text)
 expect(restored.model_object_id).toBe(original.model_object_id);expect(restored.x).toBe(original.x);expect(restored.y).toBe(original.y)
 expect(Object.keys(final.nodes).sort()).toEqual(Object.keys(firstBoard.nodes).sort())
 expect(Object.keys(final.edges).sort()).toEqual(Object.keys(firstBoard.edges).sort())
 expect(localStorage.getItem(key)).toBeNull()
 rows.push({count,app:process.env.BPMN_QA_APP,board:fixture.board,method:'Real frontend outbox and public API over local HTTP, actual MCP-created board, distinct human. Simulated disconnect/reply loss. Preview measurement observes client state in jsdom and is NOT a physical Chrome paint timing.',client_preview_state_ms:previewStateMs,operations:samples,optional_validate_seconds:validationSeconds,reload_recovery_verified:true,lost_reply_exact_idempotent_replay_verified:true,only_two_edits_before_cleanup:true,original_fixture_restored:true,physical_chrome_verified:false})
 restoredCleanly=true
 writeFileSync(process.env.BPMN_QA_OUTPUT!,JSON.stringify(rows,null,2))
 } finally {
  if(!restoredCleanly){
   offline=false;loseReply=false
   for(const controller of controllers)controller.dispose()
   const fresh=await api.snapshot(fixture.board)
   const definition=fresh.bpmnDefinitions!.find(item=>item.id===fixture.definition)!
   await api.applyBpmnNormativeOperations(fixture.project,fixture.definition,{
    format:'costruct.bpmn.normative-mutation-request.v1',board_id:fixture.board,process_id:fixture.process,client_request_id:crypto.randomUUID(),
    expected_board_revision:fresh.board.revision,expected_definition_revision:definition.revision,
    expected_graph_sha256:definition.normativeAuthority!.graphSha256!,operations:[{kind:'edit_element',semantic_node_key:semanticKey,node_type:'bpmnTask',name:String(original.label.text||''),subtype:originalSubtype}],
   },{draft:true})
   const repaired=await validateBpmnDraft(fixture.project,fixture.definition,fixture.board,fixture.process)
   expect(repaired?.validated).toBe(true)
   const recovered=boardFromSnapshot(await api.snapshot(fixture.board)).nodes[original.id]
   expect(recovered.label.text).toBe(original.label.text);expect(recovered.node_type).toBe(original.node_type)
  }
 }

},120_000)
