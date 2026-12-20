import type { CanvasStore } from './store'
import { canvasLayer } from '../layers'
import { DESKTOP_SPACE_QUERY } from '../desktopSpaceTool'
import { planSpace, spaceScope, type SpaceGesture, type SpacePlan } from '../spaceToolPlan'

type Point = { x: number; y: number }
interface Adapter {
  host: HTMLElement
  canvas: HTMLCanvasElement
  store: CanvasStore
  editable: () => boolean
  protectedIds: () => Set<string>
  unproject: (point: Point, layer: number) => Point
  project: (point: Point, layer: number) => Point
}
export class SpaceToolController {
  private media = matchMedia(DESKTOP_SPACE_QUERY)
  private svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg')
  private notice = document.createElement('div')
  private disposers: Array<() => void> = []
  private pointer?: Point
  private gesture?: { baseline: SpaceGesture; screen: Point; revision: number; boardLoadRevision: number; pointerId: number; axis?: 'x' | 'y'; plan?: SpacePlan }
  constructor(private adapter: Adapter) {
    const { host, canvas, store } = adapter
    this.svg.setAttribute('aria-hidden','true')
    this.svg.style.cssText = 'position:absolute;inset:0;width:100%;height:100%;pointer-events:none;z-index:8;overflow:hidden'
    this.notice.className = 'canvas-space-notice'
    this.notice.setAttribute('role','status'); this.notice.setAttribute('aria-live','polite'); this.notice.setAttribute('aria-atomic','true')
    this.notice.style.cssText = 'position:absolute;top:12px;right:12px;max-width:calc(100% - 120px);padding:7px 11px;border:1px solid var(--border,#64748b);border-radius:7px;background:var(--panel,#1e293b);color:var(--text,#fff);font-size:12px;pointer-events:none;z-index:9'
    host.append(this.svg, this.notice)
    const listen = (type: string, handler: EventListener) => { host.addEventListener(type,handler,true); this.disposers.push(()=>host.removeEventListener(type,handler,true)) }
    listen('pointerdown', this.down as EventListener); listen('pointermove', this.move as EventListener); listen('pointerup', this.up as EventListener)
    listen('pointercancel', this.cancel as EventListener); listen('lostpointercapture', this.cancel as EventListener)
    listen('keydown', this.key as EventListener)
    this.media.addEventListener('change',this.modeChanged)
    this.disposers.push(()=>this.media.removeEventListener('change',this.modeChanged))
    this.disposers.push(store.$tool.subscribe(()=>{ if (store.$tool.get() !== 'space') this.cancel(); this.draw() }))
    this.disposers.push(store.$activeLayer.subscribe(()=>{ if (this.gesture && this.gesture.baseline.layer !== store.$activeLayer.get()) this.cancel(); this.draw() }))
    this.disposers.push(store.$revision.subscribe(()=>{ if (this.gesture && this.gesture.revision !== store.$revision.get()) this.cancel(); this.draw() }))
    this.disposers.push(store.$dataRevision.subscribe(()=>{ if (this.gesture) this.cancel() }))
    this.disposers.push(store.$boardLoadRevision.subscribe(()=>{ this.cancel(); this.draw() }))
    this.disposers.push(store.$camera.subscribe(()=>{ this.cancel(); this.draw() }))
    canvas.dataset.spaceToolAvailable = String(this.media.matches)
    this.draw()
  }
  private active = () => this.media.matches && this.adapter.editable() && this.adapter.store.$tool.get() === 'space'
  private point = (event: PointerEvent) => { const bounds=this.adapter.canvas.getBoundingClientRect(); return {x:event.clientX-bounds.left,y:event.clientY-bounds.top} }
  private modeChanged = () => {
    this.adapter.canvas.dataset.spaceToolAvailable = String(this.media.matches)
    if (!this.media.matches) { this.cancel(); if (this.adapter.store.$tool.get()==='space') this.adapter.store.actions.setTool('select') }
    this.draw()
  }
  private key = (event: KeyboardEvent) => {
    if (event.target !== this.adapter.canvas || event.altKey || event.ctrlKey || event.metaKey) return
    if (event.key.toLowerCase()==='s' && this.media.matches && this.adapter.editable()) { event.preventDefault();event.stopImmediatePropagation();this.adapter.store.actions.setTool('space') }
    else if (event.key==='Escape' && this.adapter.store.$tool.get()==='space') { event.preventDefault();event.stopImmediatePropagation();this.cancel();this.adapter.store.actions.setTool('select') }
  }
  private down = (event: PointerEvent) => {
    if (!this.active() || event.target !== this.adapter.canvas || event.button!==0 || event.pointerType==='touch') return
    event.preventDefault();event.stopImmediatePropagation()
    this.adapter.canvas.focus()
    const { store }=this.adapter, layer=store.$activeLayer.get(), point=this.point(event), origin=this.adapter.unproject(point,layer)
    const board=structuredClone(store.doc.board)
    this.gesture={baseline:{board,layer,origin,scopeId:event.shiftKey?null:spaceScope(board,origin,layer),axis:'x',reverse:event.ctrlKey||event.metaKey,protectedIds:this.adapter.protectedIds()},screen:point,revision:store.$revision.get(),boardLoadRevision:store.$boardLoadRevision.get(),pointerId:event.pointerId}
    this.pointer=point
    this.adapter.canvas.setPointerCapture(event.pointerId)
    this.draw()
  }
  private move = (event: PointerEvent) => {
    if (!this.active() || (!this.gesture && event.target!==this.adapter.canvas)) return
    event.stopImmediatePropagation()
    this.pointer=this.point(event)
    const g=this.gesture
    if (g) {
      if (event.pointerId!==g.pointerId) return
      const p=this.adapter.unproject(this.pointer,g.baseline.layer), delta={x:p.x-g.baseline.origin.x,y:p.y-g.baseline.origin.y}
      if (!g.axis && Math.hypot(this.pointer.x-g.screen.x,this.pointer.y-g.screen.y)>5) g.axis=Math.abs(delta.x)>=Math.abs(delta.y)?'x':'y'
      if (g.axis) g.plan=planSpace({...g.baseline,axis:g.axis},delta[g.axis])
    }
    this.draw()
  }
  private up = (event: PointerEvent) => {
    const g=this.gesture
    if (!g || event.pointerId!==g.pointerId) return
    this.move(event)
    event.preventDefault();event.stopImmediatePropagation()
    this.gesture=undefined
    if (this.adapter.canvas.hasPointerCapture(event.pointerId)) this.adapter.canvas.releasePointerCapture(event.pointerId)
    if (g.plan && this.active() && g.revision===this.adapter.store.$revision.get() && g.boardLoadRevision===this.adapter.store.$boardLoadRevision.get()) this.adapter.store.actions.commitSpacePlan(g.plan)
    this.draw()
  }
  private cancel = () => {
    const g=this.gesture; this.gesture=undefined
    if (g && this.adapter.canvas.hasPointerCapture(g.pointerId)) this.adapter.canvas.releasePointerCapture(g.pointerId)
    this.draw()
  }
  private draw() {
    const active=this.active(), {store}=this.adapter
    this.svg.style.display=active?'':'none';this.notice.hidden=!active
    this.adapter.canvas.style.cursor=active?'crosshair':''
    this.svg.replaceChildren()
    if (!active) return
    const layer=this.gesture?.baseline.layer ?? store.$activeLayer.get()
    const text=`Moving space · Layer ${layer+1}: ${canvasLayer(store.doc.board,layer).name}`
    if (this.notice.textContent!==text) this.notice.textContent=text
    if (!this.pointer) return
    const origin=this.gesture?.baseline.origin || this.adapter.unproject(this.pointer,layer)
    const path=(points:Point[],dash:boolean,fill='none')=>{
      const el=document.createElementNS(this.svg.namespaceURI,'path')
      const projected=points.map(p=>this.adapter.project(p,layer))
      if (projected.some(p=>!Number.isFinite(p.x)||!Number.isFinite(p.y))) return
      el.setAttribute('d',projected.map((p,i)=>`${i?'L':'M'}${p.x},${p.y}`).join(' '));el.setAttribute('stroke','#38bdf8');el.setAttribute('stroke-width','1.5');el.setAttribute('fill',fill)
      if(dash)el.setAttribute('stroke-dasharray','6 5'); this.svg.append(el)
    }
    const bounds=this.adapter.canvas.getBoundingClientRect()
    const guide=(axis:'x'|'y')=>{
      const a=this.adapter.project(origin,layer),b=this.adapter.project({...origin,[axis]:origin[axis]+1},layer)
      const length=Math.hypot(b.x-a.x,b.y-a.y),reach=Math.hypot(bounds.width,bounds.height)*2
      if(!Number.isFinite(length)||length<.0001)return
      const dx=(b.x-a.x)/length*reach,dy=(b.y-a.y)/length*reach
      const el=document.createElementNS(this.svg.namespaceURI,'path')
      el.setAttribute('d',`M${a.x-dx},${a.y-dy}L${a.x+dx},${a.y+dy}`)
      el.setAttribute('stroke','#38bdf8');el.setAttribute('stroke-width','1.5');el.setAttribute('stroke-dasharray','6 5')
      this.svg.append(el)
    }
    if (!this.gesture?.axis || this.gesture.axis==='x') guide('y')
    if (!this.gesture?.axis || this.gesture.axis==='y') guide('x')
    for(const n of Object.values(this.gesture?.plan?.nodes || {})) path([{x:n.x,y:n.y},{x:n.x+n.width,y:n.y},{x:n.x+n.width,y:n.y+n.height},{x:n.x,y:n.y+n.height},{x:n.x,y:n.y}],false,'#38bdf810')
    for(const edge of Object.values(this.gesture?.plan?.edges || {})) if (edge.waypoints?.length) path(edge.waypoints,false)
  }
  destroy() { this.disposers.forEach(fn=>fn());this.cancel();this.svg.remove();this.notice.remove() }
}
