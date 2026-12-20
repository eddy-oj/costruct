import { afterEach, expect, it, vi } from 'vitest'
import { api } from '../api'
import { makeBpmnNode } from './bpmn'
import { createCanvasStore } from './engine/store'
import { saveBpmnPool } from './bpmnPoolSave'
import type { BpmnDefinition, BpmnNormativeMutationResult } from '../types'

afterEach(()=>vi.restoreAllMocks())
function fixture() {
 const p=makeBpmnNode({id:'p',boardId:'board',kind:'bpmnContainer',label:'Process',x:0,y:0,processId:'p'})
 p.model_object_id='model';p.payload.bpmn_semantic_key='Process'
 const lane=makeBpmnNode({id:'lane',boardId:'board',kind:'bpmnLane',label:'Lane',x:16,y:48,processId:'p',parentId:'p'})
 lane.payload.bpmn_semantic_key='Lane'
 const store=createCanvasStore({id:'board',name:'Board',revision:0,layers:[],nodes:{p,lane},edges:{},order:['p','lane'],camera:{focusX:0,focusY:0,zoom:1,pitch:Math.PI/2,yaw:0,distance:1200,panX:0,panY:0}})
 store.data.snapshot.bpmnDefinitions=[{id:'definition',processModelObjectId:'model',revision:1,normativeAuthority:{graphSha256:'a'.repeat(64)},validatedVersionId:'before'} as BpmnDefinition]
 const options={store,projectId:'project',boardId:'board',canEdit:true,getBoardRevision:()=>1,flushCurrentBoard:vi.fn(async()=>{}),reloadCurrentBoard:vi.fn(async()=>{}),afterCanonicalSave:vi.fn(async()=>{})}
 return {store,options}
}
const result={result_graph_sha256:'b'.repeat(64),current_version_id:'after'} as BpmnNormativeMutationResult
it('retries an uncertain pool response with the same request identity',async()=>{
 const {store,options}=fixture()
 const call=vi.spyOn(api,'applyBpmnNormativeOperations').mockRejectedValueOnce(new Error('Network interrupted')).mockResolvedValue(result)
 await expect(saveBpmnPool(options,'p','New',['lane'])).rejects.toThrow('Network interrupted')
 expect(store.doc.board.nodes.lane.parent_node_id).toBe('p')
 await saveBpmnPool(options,'p','New',['lane'])
 expect(call).toHaveBeenCalledTimes(2)
 expect(call.mock.calls[0][2]).toEqual(call.mock.calls[1][2])
 expect(call.mock.calls[1][2].operations[0]).toMatchObject({kind:'create_pool_from_lanes',semantic_lane_keys:['Lane'],name:'New'})
 expect(store.actions.canUndo()).toBe(true)
})
it('retries a reload failure without submitting a second pool creation',async()=>{
 const {options}=fixture()
 options.reloadCurrentBoard.mockRejectedValueOnce(new Error('Reload interrupted'))
 const call=vi.spyOn(api,'applyBpmnNormativeOperations').mockResolvedValue(result)
 await expect(saveBpmnPool(options,'p','New',['lane'])).rejects.toThrow('Reload interrupted')
 await saveBpmnPool(options,'p','New',['lane'])
 expect(call).toHaveBeenCalledOnce()
 expect(options.reloadCurrentBoard).toHaveBeenCalledTimes(2)
})
