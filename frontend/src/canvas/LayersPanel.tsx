import { useEffect, useMemo, useRef, useState } from 'react'
import { useStore } from '@nanostores/react'
import { useDialogs } from '../dialogs/DialogProvider'
import type { CanvasStore } from './engine/store'
import { canvasDefaultLayerIndex, canvasEdgeLayer, canvasLayer, canvasLayerCount, DEFAULT_LAYER_COLOR, isCanvasLayerHidden, isCanvasLayerSoloed, LAYER_ACCENTS } from './layers'
import { isVisualGroup, visualGroupDisplayName, visualGroupMemberIds } from './visualGroups'

const DROP_TARGET_MOVEMENT_PX = 12

interface Props {
  store: CanvasStore
  open: boolean
  pinned: boolean
  onOpenChange: (open: boolean) => void
  onPinnedChange: (pinned: boolean) => void
}

const PanelIcon = ({ path }: { path: string }) => <svg viewBox="0 0 24 24" aria-hidden="true"><path d={path} /></svg>

export function LayersPanel({ store, open, pinned, onOpenChange, onPinnedChange }: Props) {
  const dialogs = useDialogs()
  const panelRef = useRef<HTMLElement>(null)
  const activeLayer = useStore(store.$activeLayer)
  const selection = useStore(store.$selection)
  const floorSpacing = useStore(store.$floorSpacing)
  const layerFade = useStore(store.$layerFade)
  const revision = useStore(store.$revision)
  const defaultLayer = canvasDefaultLayerIndex(store.doc.board)
  const [draggedLayer, setDraggedLayer] = useState<number | null>(null)
  const [dropLayer, setDropLayer] = useState<number | null>(null)
  const dragIntentRef = useRef<{ target: number | null; x: number; y: number } | null>(null)

  const rows = useMemo(() => {
    const counts: number[] = []
    for (const node of Object.values(store.doc.board.nodes)) counts[node.layer_index] = (counts[node.layer_index] || 0) + 1
    for (const edge of Object.values(store.doc.board.edges)) {
      const index = canvasEdgeLayer(store.doc.board, edge)
      counts[index] = (counts[index] || 0) + 1
    }
    return Array.from({ length: canvasLayerCount(store.doc.board) }, (_, index) => {
      const layer = canvasLayer(store.doc.board, index)
      return { ...layer, index, count: counts[index] || 0, hidden: isCanvasLayerHidden(store.doc.board, index) }
    }).reverse()
  }, [store, revision])
  const visualGroups = useMemo(() => Object.values(store.doc.board.nodes)
    .filter(isVisualGroup)
    .sort((left, right) => left.sort_order - right.sort_order || left.id.localeCompare(right.id))
    .map((group) => ({ group, memberCount: visualGroupMemberIds(store.doc.board, group.id).length })), [store, revision])

  useEffect(() => {
    if (!open || pinned) return
    const closeOutside = (event: PointerEvent) => {
      const target = event.target
      if (!(target instanceof Node) || panelRef.current?.contains(target)) return
      if (target instanceof Element && target.closest('[data-layers-toggle]')) return
      onOpenChange(false)
    }
    document.addEventListener('pointerdown', closeOutside, true)
    return () => document.removeEventListener('pointerdown', closeOutside, true)
  }, [open, pinned, onOpenChange])

  const rename = async (index: number, currentName: string) => {
    const name = await dialogs.prompt({ title: 'Rename layer', label: 'Layer name', value: currentName, confirmLabel: 'Rename layer' })
    if (name?.trim()) store.actions.renameLayer(index, name)
  }

  const remove = async (index: number, name: string, count: number) => {
    if (!count) {
      const confirmed = await dialogs.confirm({ title: 'Delete layer', message: `Delete “${name}”?`, confirmLabel: 'Delete layer', tone: 'danger' })
      if (confirmed) store.actions.deleteLayer(index)
      return
    }
    const result = await dialogs.form({
      title: 'Delete layer',
      message: `“${name}” contains ${count} ${count === 1 ? 'item' : 'items'}. Choose what should happen to them.`,
      confirmLabel: 'Delete layer',
      tone: 'danger',
      fields: [{
        name: 'mode', label: 'Items on this layer', type: 'select', value: 'drop', required: true,
        options: [
          { value: 'drop', label: 'Move them to the layer below' },
          { value: 'purge', label: 'Delete them with this layer' },
        ],
      }],
    })
    if (result?.mode === 'drop' || result?.mode === 'purge') store.actions.deleteLayer(index, result.mode)
  }

  const dragOffset = (index: number) => {
    if (draggedLayer == null || dropLayer == null) return 0
    const sourcePosition = rows.findIndex((row) => row.index === draggedLayer)
    const targetPosition = rows.findIndex((row) => row.index === dropLayer)
    const position = rows.findIndex((row) => row.index === index)
    if (sourcePosition < 0 || targetPosition < 0 || position < 0 || sourcePosition === targetPosition) return 0
    if (position === sourcePosition) return targetPosition - sourcePosition
    if (sourcePosition < targetPosition && position > sourcePosition && position <= targetPosition) return -1
    if (sourcePosition > targetPosition && position >= targetPosition && position < sourcePosition) return 1
    return 0
  }

  return <aside id="canvas-layers-panel" ref={panelRef} className={`layers-panel ${open ? '' : 'is-collapsed'}`.trim()} aria-label="Layers" aria-hidden={!open}>
    <header className="layers-panel__header">
      <div><span>Canvas stack</span><h2>Layers</h2></div>
      <div className="layers-panel__header-actions">
        <button type="button" aria-label="Add layer" title="Add a layer on top" onClick={() => store.actions.addLayer()}><PanelIcon path="M12 5v14M5 12h14" /></button>
        <button type="button" className={pinned ? 'is-pinned' : ''} aria-label={pinned ? 'Unpin layers panel' : 'Pin layers panel'} aria-pressed={pinned} title={pinned ? 'Unpin panel' : 'Pin panel'} onClick={() => onPinnedChange(!pinned)}><PanelIcon path="M12 17v5M5 17l3-3V8L6 5V3h12v2l-2 3v6l3 3z" /></button>
        <button type="button" aria-label="Close layers panel" title="Close layers panel" onClick={() => onOpenChange(false)}><PanelIcon path="M15 6l-6 6 6 6" /></button>
      </div>
    </header>

    <div className="layers-panel__list">
      {rows.map((row) => {
        const soloed = isCanvasLayerSoloed(store.doc.board, row.index)
        const offset = dragOffset(row.index)
        return <div
          key={row.id}
          className={`layers-panel__item ${row.hidden ? 'is-hidden' : ''} ${draggedLayer === row.index ? 'is-dragging' : ''} ${dropLayer === row.index && draggedLayer !== row.index ? 'is-drop-target' : ''}`.trim()}
          style={{ transform: offset ? `translateY(calc(${offset * 100}% ${offset > 0 ? '+' : '-'} ${Math.abs(offset) * 6}px))` : undefined }}
          role="button"
          tabIndex={open ? 0 : -1}
          aria-current={row.index === activeLayer ? 'true' : undefined}
          onClick={() => store.actions.setActiveLayer(row.index)}
          onDoubleClick={() => void rename(row.index, row.name)}
          onDragOver={(event) => {
            if (draggedLayer == null || draggedLayer === row.index) return
            event.preventDefault()
            event.dataTransfer.dropEffect = 'move'
            const x = Number(event.clientX)
            const y = Number(event.clientY)
            const current = dragIntentRef.current
            if (current?.target != null && current.target !== row.index) {
              if (!Number.isFinite(x) || !Number.isFinite(y) || Math.hypot(x - current.x, y - current.y) < DROP_TARGET_MOVEMENT_PX) return
            }
            dragIntentRef.current = { target: row.index, x: Number.isFinite(x) ? x : current?.x || 0, y: Number.isFinite(y) ? y : current?.y || 0 }
            setDropLayer(row.index)
          }}
          onDrop={(event) => {
            event.preventDefault()
            const encoded = event.dataTransfer.getData('application/x-canvas-layer')
            const source = draggedLayer ?? (encoded === '' ? null : Number(encoded))
            const target = dragIntentRef.current?.target ?? dropLayer ?? row.index
            if (source != null && Number.isFinite(source) && source !== target) store.actions.reorderLayer(source, target)
            dragIntentRef.current = null
            setDraggedLayer(null)
            setDropLayer(null)
          }}
          onKeyDown={(event) => {
            if (event.key === 'Enter' || event.key === ' ') {
              event.preventDefault()
              store.actions.setActiveLayer(row.index)
            }
          }}
        >
          <div className="layers-panel__top">
            <button
              type="button"
              className="layers-panel__drag"
              draggable
              title={`Drag to reorder ${row.name}`}
              aria-label={`Reorder ${row.name}`}
              onClick={(event) => event.stopPropagation()}
              onDragStart={(event) => {
                event.stopPropagation()
                event.dataTransfer.effectAllowed = 'move'
                event.dataTransfer.setData('application/x-canvas-layer', String(row.index))
                dragIntentRef.current = { target: null, x: Number(event.clientX) || 0, y: Number(event.clientY) || 0 }
                setDraggedLayer(row.index)
              }}
              onDragEnd={() => { dragIntentRef.current = null; setDraggedLayer(null); setDropLayer(null) }}
            ><PanelIcon path="M6.5 7h3M14.5 7h3M6.5 12h3M14.5 12h3M6.5 17h3M14.5 17h3" /></button>
            <button
              type="button"
              className="layers-panel__eye"
              title={row.hidden ? 'Show this layer' : 'Hide this layer'}
              aria-label={row.hidden ? `Show ${row.name}` : `Hide ${row.name}`}
              aria-pressed={!row.hidden}
              onClick={(event) => { event.stopPropagation(); store.actions.toggleLayerHidden(row.index) }}
            ><PanelIcon path={row.hidden ? 'M3 3l18 18M10.6 5.1A10.9 10.9 0 0112 5c6.4 0 10 7 10 7a18.4 18.4 0 01-3.2 4.2M6.5 6.6A18.2 18.2 0 002 12s3.6 7 10 7a10.8 10.8 0 004-.75M9.9 9.9a3 3 0 004.2 4.2' : 'M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12zM12 9a3 3 0 100 6 3 3 0 000-6z'} /></button>
            <button
              type="button"
              className="layers-panel__solo"
              title={soloed ? 'Show all layers' : 'Hide all other layers'}
              aria-label={soloed ? `Show all layers` : `Show only ${row.name}`}
              aria-pressed={soloed}
              disabled={rows.length < 2}
              onClick={(event) => { event.stopPropagation(); store.actions.soloLayer(row.index) }}
            ><PanelIcon path="M12 3a9 9 0 110 18 9 9 0 010-18zm0 6a3 3 0 100 6 3 3 0 000-6z" /></button>
            <label className="layers-panel__color" title={`Set ${row.name} color`} onClick={(event) => event.stopPropagation()}>
              <input
                type="color"
                aria-label={`Set ${row.name} color`}
                value={row.color || DEFAULT_LAYER_COLOR}
                list="layer-accent-colors"
                onChange={(event) => store.actions.setLayerColor(row.index, event.target.value)}
              />
            </label>
            <button
              type="button"
              className={`layers-panel__default ${row.index === defaultLayer ? 'is-default' : ''}`.trim()}
              title={row.index === defaultLayer ? `${row.name} is the default layer` : `Make ${row.name} the default layer`}
              aria-label={row.index === defaultLayer ? `${row.name} is the default layer` : `Set ${row.name} as default layer`}
              aria-pressed={row.index === defaultLayer}
              onClick={(event) => { event.stopPropagation(); store.actions.setDefaultLayer(row.index) }}
            ><PanelIcon path="M12 3.8l2.5 5.1 5.6.8-4.1 4 1 5.6-5-2.7-5 2.7 1-5.6-4.1-4 5.6-.8z" /></button>
            <strong className="layers-panel__name">{row.name}</strong>
          </div>
          <div className="layers-panel__bottom">
            <span className="layers-panel__sub">Layer {row.index} · {row.count} {row.count === 1 ? 'item' : 'items'}{row.hidden ? ' · hidden' : ''}</span>
            <div className="layers-panel__actions">
              <button type="button" title="Move selection to this layer" aria-label={`Move selection to ${row.name}`} disabled={!selection.nodes.size && !selection.edges.size} onClick={(event) => { event.stopPropagation(); store.actions.assignSelectionToLayer(row.index) }}>↳</button>
              <button type="button" title="Rename layer" aria-label={`Rename ${row.name}`} onClick={(event) => { event.stopPropagation(); void rename(row.index, row.name) }}>✎</button>
              <button type="button" className="danger" title="Delete layer" aria-label={`Delete ${row.name}`} disabled={rows.length < 2} onClick={(event) => { event.stopPropagation(); void remove(row.index, row.name, row.count) }}>×</button>
            </div>
          </div>
        </div>
      })}
    </div>

    {!!visualGroups.length && <section className="layers-panel__groups" aria-label="Visual groups">
      <header><span>Canvas only</span><h3>Visual groups</h3></header>
      <div>
        {visualGroups.map(({ group, memberCount }) => <button
          key={group.id}
          type="button"
          className={selection.nodes.has(group.id) ? 'is-selected' : ''}
          aria-pressed={selection.nodes.has(group.id)}
          onClick={() => {
            store.actions.setActiveLayer(group.layer_index)
            store.actions.setSelection([group.id])
          }}
        ><span><strong>{visualGroupDisplayName(group)}</strong><small>{memberCount} {memberCount === 1 ? 'item' : 'items'} · Layer {group.layer_index}</small></span><i aria-hidden="true">⌁</i></button>)}
      </div>
    </section>}

    <label className={`layers-panel__slider ${rows.length < 2 ? 'is-disabled' : ''}`.trim()}>
      <span><b>Layer spread</b><output>{Math.round(floorSpacing)}</output></span>
      <input type="range" min="28" max="240" step="1" value={floorSpacing} disabled={rows.length < 2} aria-label="Layer spread" onChange={(event) => store.actions.setFloorSpacing(Number(event.target.value))} />
    </label>
    <label className={`layers-panel__slider ${rows.length < 2 ? 'is-disabled' : ''}`.trim()}>
      <span><b>Distant layer fade</b><output>{Math.round(layerFade * 200)}%</output></span>
      <input type="range" min="0" max="0.5" step="0.01" value={layerFade} disabled={rows.length < 2} aria-label="Distant layer fade" onChange={(event) => store.actions.setLayerFade(Number(event.target.value))} />
    </label>
    <datalist id="layer-accent-colors">{LAYER_ACCENTS.map((color) => <option key={color} value={color} />)}</datalist>
  </aside>
}
