import { CanvasEngine } from '../../../src/canvas/engine/CanvasEngine'
import { createCanvasStore } from '../../../src/canvas/engine/store'
import { createAppTheme } from '../../../src/theme/costructTheme'
import { normalizeCanvasExportSettings } from '../../../src/canvas/exportSettings'
import { canvasViewportCapturePdf, canvasCaptureSvg, canvasDocumentVsdx, canvasDocumentJson } from '../../../src/canvas/exportDocument'
import { canvasExportBoard, canvasExportFrame } from '../../../src/canvas/canvasExportCapture'
import type { BoardDocument, CanvasNode, CanvasEdge } from '../../../src/types'
import type { CanvasExportSettings } from '../../../src/canvas/exportSettings'
import '../../../src/styles.css'

const params = new URLSearchParams(location.search)
const scenario = params.get('scenario') || 'shapes'
const mode = params.get('mode') === 'light' ? 'light' : 'dark'
const theme = createAppTheme('blue',mode)
for (const [key,value] of Object.entries(theme.cssVariables)) document.documentElement.style.setProperty(key,value)
document.documentElement.dataset.themeMode=mode
const host=document.getElementById('canvas-host')!
const node=(id:string,type:CanvasNode['node_type'],x:number,y:number,width=150,height=100,extra:Partial<CanvasNode>={}):CanvasNode=>({
  id,board_id:'export-parity',node_type:type,x,y,width,height,style:{fill:'#10283e',stroke:'#64748b',textColor:'#e2e8f0'},label:{text:id,anchor:'inside',fontSize:16},
  parent_node_id:null,layer_index:0,lift:0,locked:false,hidden:false,payload:{},sort_order:0,revision:0,...extra,
})
const nodes:CanvasNode[]=[]
const edges:CanvasEdge[]=[]
const connect=(id:string,from:string,to:string,routing:CanvasEdge['routing']='smoothstep',extra:Partial<CanvasEdge>={}):CanvasEdge=>({
  id,board_id:'export-parity',source_node_id:from,target_node_id:to,source:{port:'right',offset:.5},target:{port:'left',offset:.5},waypoints:[],routing,
  style:{stroke:'#004fbd'},label:'',directed:true,rewirable:true,sort_order:0,revision:0,...extra,
})
if(scenario==='shapes'||scenario==='visibility') {
  nodes.push(node('Rounded rectangle','rect',-370,-220,170,100,{label:{text:'Centered rectangle',anchor:'center',fontSize:16},style:{fill:'#10283e',stroke:'#64748b',textColor:'#e2e8f0',cornerRadius:18}}),
    node('Circle','circle',-70,-220,110,110,{label:{text:'Circle caption',anchor:'bottom',fontSize:16}}),
    node('Catalogue item','icon',180,-220,170,110,{payload:{canvasStockItem:true,icon:'◆'},label:{text:'Catalogue item',anchor:'bottom',fontSize:14}}),
    node('Note','text',-330,60,230,100,{style:{fillOpacity:0,strokeOpacity:0,textColor:mode==='light'?'#252a32':'#e2e8f0'},label:{text:'Standalone note\nwith two lines',anchor:'inside',fontSize:19}}),
    node('Code','code',50,60,300,120,{style:{fill:'#111827',stroke:'#64748b',textColor:'#f8fafc'},label:{text:'SELECT id\nFROM customers;',anchor:'inside',fontSize:16,fontFamily:'Courier New'},payload:{code:'SELECT id\nFROM customers;'}}))
  edges.push(connect('Elbow','Rounded rectangle','Circle'),connect('Curve','Circle','Catalogue item','curved'),connect('Dashed','Rounded rectangle','Code','smoothstep',{style:{stroke:'#ab47bc',lineStyle:'dashed'},label:'Review route',waypoints:[{x:-160,y:-45},{x:20,y:-45}]}))
}
if(scenario==='long-label') nodes.push(node('Long label','circle',-75,-50,150,100,{label:{text:'A long external label must remain completely visible',anchor:'bottom',fontSize:16}}))
if(scenario==='labels') {
  for(const [index,anchor] of ['center','left','right','free','top-left','bottom'].entries()) nodes.push(node('Label '+anchor,'rect',-380+(index%3)*270,-230+Math.floor(index/3)*270,190,130,{label:{text:'Placed '+anchor,anchor:anchor as CanvasNode['label']['anchor'],fontSize:18,offsetX:55,offsetY:80},style:{fill:'#334155',stroke:'#cbd5e1',textColor:'#ffffff',...(anchor==='free'?{labelBackgroundColor:'#000000',labelBackgroundOpacity:.95}:{})}}))
}
if(scenario==='bpmn') {
  nodes.push(node('Process','bpmnContainer',-400,-170,800,400,{label:{text:'Mixed authoring process',anchor:'header',fontSize:28},style:{fill:'#09111f',stroke:'#2647ff',textColor:'#e9e3d6',headerFill:'#15130e'},payload:{bpmn_process_container_id:'Process'},lift:-3}),
  node('Start','bpmnStartEvent',-300,-40,40,40,{parent_node_id:'Process',style:{fill:'#fffFFF',stroke:'#16a34a',textColor:'#15130e'},payload:{bpmn_process_container_id:'Process'}}),
  node('Task','bpmnTask',-155,-65,160,90,{parent_node_id:'Process',label:{text:'Review and approve',anchor:'inside',fontSize:16},style:{fill:'#ffffff',stroke:'#2647ff',textColor:'#15130e'},payload:{bpmn_process_container_id:'Process',bpmn_task_type:'userTask'}}),
  node('Decision','bpmnGateway',95,-48,58,58,{parent_node_id:'Process',style:{fill:'#fffFFF',stroke:'#f59e0b',textColor:'#15130e'},payload:{bpmn_process_container_id:'Process',bpmn_gateway_type:'exclusive'}}),
  node('End','bpmnEndEvent',280,-40,40,40,{parent_node_id:'Process',style:{fill:'#fffFFF',stroke:'#2647ff',textColor:'#15130e'},payload:{bpmn_process_container_id:'Process'}}))
  edges.push(connect('Flow 1','Start','Task','smoothstep',{style:{bpmnFlow:true,bpmnFlowKind:'sequence',stroke:'#e9e3d6'}}),connect('Flow 2','Task','Decision','smoothstep',{style:{bpmnFlow:true,bpmnFlowKind:'sequence',stroke:'#e9e3d6'}}),connect('Flow 3','Decision','End','smoothstep',{style:{bpmnFlow:true,bpmnFlowKind:'sequence',stroke:'#e9e3d6'}}))
}
if(scenario==='groups') {
  nodes.push(node('Container','container',-390,-230,760,450,{label:{text:'Delivery group',anchor:'header',fontSize:24},style:{fill:'#1e293b',stroke:'#67e8f9',textColor:'#f8fafc',fillOpacity:.5},lift:-2}),
    node('Nested','container',-330,-130,320,260,{parent_node_id:'Container',label:{text:'Nested work',anchor:'header',fontSize:18},style:{fill:'#334155',stroke:'#a78bfa',textColor:'#f8fafc'},lift:-1}),
    node('Child circle','circle',-250,-40,110,110,{parent_node_id:'Nested',label:{text:'Child circle',anchor:'bottom',fontSize:16}}),
    node('Child rectangle','rect',80,-70,200,120,{parent_node_id:'Container',label:{text:'Delivery',anchor:'center',fontSize:22}}))
  edges.push(connect('Grouped route','Child circle','Child rectangle'))
}
if(scenario==='data') {
  const columns=[{name:'id',dataType:'uuid',primaryKey:true,notNull:true},{name:'display_name',dataType:'varchar(80)',notNull:true},{name:'created_at',dataType:'timestamp'}]
  nodes.push(node('Database','dbmlDatabase',-410,-240,820,470,{payload:{dbmlDialect:'postgresql',dbmlTableCount:2},label:{text:'Customer data',anchor:'header',fontSize:20},style:{fill:'#111827',stroke:'#2563eb',textColor:'#eef4fb'},lift:-3}),
    node('Table group','dbmlTableGroup',-370,-150,350,300,{parent_node_id:'Database',label:{text:'Customers',anchor:'header',fontSize:16},payload:{dbmlDatabaseId:'Database'},style:{fill:'#1e293b',stroke:'#0ea5e9',textColor:'#eef4fb'},lift:-1}),
    node('public.customers','dbmlTable',-345,-80,300,190,{parent_node_id:'Table group',label:{text:'public.customers',anchor:'header',fontSize:14},payload:{dbmlDatabaseId:'Database',dbmlQualifiedName:'public.customers',dbmlTableName:'customers',dbmlColumns:columns},style:{fill:'#191a1d',stroke:'#64748b',textColor:'#eef4fb'}}),
    node('public.orders','dbmlTable',65,-80,300,190,{parent_node_id:'Database',label:{text:'public.orders',anchor:'header',fontSize:14},payload:{dbmlDatabaseId:'Database',dbmlQualifiedName:'public.orders',dbmlTableName:'orders',dbmlColumns:columns},style:{fill:'#191a1d',stroke:'#64748b',textColor:'#eef4fb'}}))
  edges.push(connect('Customer orders','public.customers','public.orders','smoothstep',{style:{stroke:'#27abaa',dbmlRelationship:true,dbmlDatabaseId:'Database'}}))
}
if(scenario==='images') {
  const src='data:image/svg+xml,'+encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="320" height="180"><rect width="160" height="180" fill="#f59e0b"/><rect x="160" width="160" height="180" fill="#0ea5e9"/><circle cx="160" cy="90" r="55" fill="#a855f7"/></svg>')
  nodes.push(node('Cropped image','image',-320,-120,260,180,{payload:{src,crop:{x:.25,y:0,width:.5,height:1}},label:{text:'Cropped photograph',anchor:'bottom',fontSize:16},style:{fill:'#ffffff',stroke:'#64748b',textColor:mode==='light'?'#172033':'#eef4fb'}}),
    node('Status','rect',90,-80,230,160,{label:{text:'Release review',anchor:'center',fontSize:21},payload:{presentationStatus:{version:1,label:'Approved',placement:'top-right',fill:'#065f46',stroke:'#10b981',textColor:'#ffffff',fontSize:12}}}))
}
if(scenario==='dense') {
  for(let index=0;index<100;index++) nodes.push(node('Node '+index,index%2?'circle':'rect',-440+(index%10)*90,-290+Math.floor(index/10)*60,65,40,{label:{text:String(index),anchor:'inside',fontSize:12}}))
}
if(scenario==='visibility') {
  nodes.push(node('Offscreen rectangle','rect',-220,-1300,200,100,{label:{text:'Find and delete me',anchor:'center',fontSize:18}}),node('Hidden sentinel','rect',-100,-30,500,300,{hidden:true,style:{fill:'#ff00ff',textColor:'#ffffff'},label:{text:'HIDDEN SHOULD NEVER EXPORT'}}),node('Hidden layer sentinel','rect',-200,-50,400,300,{layer_index:1,style:{fill:'#00ff00',textColor:'#ffffff'}}))
}
const board:BoardDocument={id:'export-parity',name:'Export parity '+scenario,revision:1,layers:[{id:'visible',name:'Visible'},{id:'hidden',name:'Hidden',hidden:true}],nodes:Object.fromEntries(nodes.map((node,index)=>[node.id,{...node,sort_order:index}])),edges:Object.fromEntries(edges.map((edge,index)=>[edge.id,{...edge,sort_order:nodes.length+index}])),order:[...nodes.map(node=>node.id),...edges.map(edge=>edge.id)],camera:{focusX:0,focusY:0,zoom:Number(params.get('zoom'))||1,pitch:Number(params.get('pitch'))||Math.PI/2,distance:1200/(Number(params.get('zoom'))||1),panX:Number(params.get('panX'))||0,panY:Number(params.get('panY'))||0,yaw:Number(params.get('yaw'))||0}}
if(params.get('missingOrder')==='true') board.order=board.order.filter(id=>id!=='Circle')
const store=createCanvasStore(board)
const engine=new CanvasEngine({host,store,snapshot:store.data.snapshot,theme:theme.canvas})
await document.fonts.load('16px Archivo')
await engine.mount()
engine['grid'].visible=false
engine['app'].render()
const settings=(patch:unknown)=>normalizeCanvasExportSettings({theme:mode,png:{resolution:1,background:mode==='light'?'#f5f6f7':'#0e0d0c'},pdf:{resolution:1,pageSize:'full'},...patch as object})
Object.assign(window,{exportParityFixture:{
  store,engine,scenario,
  frame:()=>canvasExportFrame(store.doc.board,store.data.snapshot,'full'),
  manifest:(scope='full')=>{const doc=canvasExportBoard(store.doc.board,store.$selection.get(),scope);return {nodes:Object.keys(doc.nodes),edges:Object.keys(doc.edges),revision:doc.revision}},
  select:(ids:string[])=>store.actions.setSelection(ids),
  collapse:()=>engine.setCollapsedDbmlGroups(new Set(['Table group'])),
  remove:(id:string)=>{store.actions.setSelection([id]);store.actions.deleteSelection()},
  undo:()=>store.actions.undo(),redo:()=>store.actions.redo(),
  capture:async(patch:unknown)=>{const config=settings(patch);const image=await engine.captureExportPng({settings:config,area:{x:-420,y:-260,width:840,height:520}},theme.canvas);return await blobData(image)},
  reference:async()=>{const image=await engine.captureViewportPng(true,theme.canvas,false,1);return await blobData(image!)},
  output:async(format:string,patch:unknown)=>{const config=settings({...patch as object,format});const input={board:store.doc.board,snapshot:store.data.snapshot,camera:store.$camera.get(),viewport:{width:1000,height:720},selection:store.$selection.get(),settings:config,exportArea:{x:-420,y:-260,width:840,height:520},metadata:{projectName:'Parity',boardName:board.name,author:'Test'}};const image=['png','pdf','svg'].includes(format)?await engine.captureExportPng({settings:config,area:{x:-420,y:-260,width:840,height:520}},theme.canvas):null;return await blobData(format==='pdf'?await canvasViewportCapturePdf(image!,input):format==='svg'?await canvasCaptureSvg(image!,input):format==='vsdx'?canvasDocumentVsdx(input):format==='json'?canvasDocumentJson(input):image!)}
}})
async function blobData(blob:Blob){return {type:blob.type,data:Array.from(new Uint8Array(await blob.arrayBuffer()))}}
document.body.dataset.ready='true'
