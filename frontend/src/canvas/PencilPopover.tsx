import { useStore } from '@nanostores/react'
import { useEffect, useRef, useState } from 'react'
import type { CanvasStore } from './engine/store'
import { readInkSettings, writeInkSettings, type InkSettings } from './ink'

const PencilIcon = () => <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m4 20 4.2-1 10.9-10.9a2.1 2.1 0 0 0-3-3L5.2 16 4 20Zm10.6-13.4 2.8 2.8" /></svg>

export function PencilPopover({ store, readOnly = false }: { store: CanvasStore; readOnly?: boolean }) {
  const tool = useStore(store.$tool)
  useStore(store.$revision)
  const [open, setOpen] = useState(false)
  const [settings, setSettings] = useState<InkSettings>(() => readInkSettings())
  const root = useRef<HTMLDivElement>(null)
  const save = (patch: Partial<InkSettings>) => {
    const next = { ...settings, ...patch }
    setSettings(next)
    writeInkSettings(next)
    if (!readOnly) store.actions.setTool('pencil')
  }
  useEffect(() => {
    if (!open) return
    const close = (event: PointerEvent) => { if (!root.current?.contains(event.target as Node)) setOpen(false) }
    const key = (event: KeyboardEvent) => { if (event.key === 'Escape') setOpen(false) }
    document.addEventListener('pointerdown', close)
    document.addEventListener('keydown', key)
    return () => { document.removeEventListener('pointerdown', close); document.removeEventListener('keydown', key) }
  }, [open])
  const inks = Object.values(store.doc.board.nodes).filter((node) => node.node_type === 'ink')
  const locked = inks.filter((node) => node.locked).length
  const clear = () => {
    const removable = inks.filter((node) => !node.locked)
    if (!removable.length) return
    const lockedMessage = locked ? ` ${locked} locked ink object${locked === 1 ? '' : 's'} will be retained.` : ''
    if (!window.confirm(`Clear ${removable.length} ink object${removable.length === 1 ? '' : 's'} from every layer on this board?${lockedMessage}`)) return
    store.actions.deleteInk(removable.map((node) => node.id))
    setOpen(false)
  }
  return <div className="pencil-tool" ref={root}>
    <button type="button" className={tool === 'pencil' ? 'active' : ''} data-canvas-tool="pencil" data-tooltip="Pencil (P)" aria-label="Pencil" aria-keyshortcuts="P" aria-pressed={tool === 'pencil'} aria-haspopup="dialog" aria-expanded={open} disabled={readOnly} onClick={() => { if (!readOnly) store.actions.setTool('pencil'); setOpen((value) => !value) }}><PencilIcon /><kbd>P</kbd></button>
    {open && <section className="pencil-popover" role="dialog" aria-label="Pencil tools">
      <header><strong>Pencil</strong><button type="button" aria-label="Close pencil tools" onClick={() => setOpen(false)}>×</button></header>
      <div className="pencil-popover__modes" role="group" aria-label="Drawing mode">
        {(['pen', 'highlighter', 'eraser'] as const).map((mode) => <button key={mode} type="button" aria-pressed={settings.tool === mode} onClick={() => save({ tool: mode })}>{mode === 'pen' ? 'Pen' : mode === 'highlighter' ? 'Highlighter' : 'Eraser'}</button>)}
      </div>
      {settings.tool !== 'eraser' ? <>
        <label>Colour <input aria-label="Ink colour" type="color" value={settings.colour} onChange={(event) => save({ colour: event.target.value })} /></label>
        <label>Thickness <input aria-label="Ink thickness" type="range" min="1" max="32" step="1" value={settings.thickness} onChange={(event) => save({ thickness: Number(event.target.value) })} /><output>{settings.thickness}px</output></label>
      </> : <fieldset><legend>Eraser</legend><label><input type="radio" name="ink-eraser" checked={settings.eraserMode === 'stroke'} onChange={() => save({ eraserMode: 'stroke' })} />Whole stroke</label><label><input type="radio" name="ink-eraser" checked={settings.eraserMode === 'precision'} onChange={() => save({ eraserMode: 'precision' })} />Precision</label></fieldset>}
      <label>Sketch cleanup <select aria-label="Sketch cleanup" value={settings.cleanup} onChange={(event) => save({ cleanup: event.target.value as InkSettings['cleanup'] })}><option value="off">Off</option><option value="offer">Offer after stroke</option><option value="hold">Draw and hold</option><option value="automatic">Always automatic</option></select></label>
      <button type="button" className="danger" disabled={!inks.some((node) => !node.locked)} onClick={clear}>Clear all ink</button>
      {locked > 0 && <small>{locked} locked ink object{locked === 1 ? '' : 's'} will be retained.</small>}
    </section>}
  </div>
}
