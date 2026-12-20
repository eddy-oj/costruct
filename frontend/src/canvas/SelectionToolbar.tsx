import './SelectionToolbarPanels.css'
import './SelectionToolbarWarnings.css'
import { bpmnDraftStates, type BpmnDraftStatus } from '../bpmnDrafts'
import { bpmnCanvasWarningsVisible, setBpmnCanvasWarningsVisible } from './bpmnWarningVisibility'
import { useEffect, useRef, useState, type FocusEvent as ReactFocusEvent, type PointerEvent as ReactPointerEvent, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { useStore } from '@nanostores/react'
import type { CanvasNode, CanvasTitleBadgeShape } from '../types'
import type { CanvasStore } from './engine/store'
import { clampNodeFontSize, CURVED_NODE_CORNER_RADIUS, defaultNodeCornerRadius, defaultNodeFillOpacity, defaultNodeStrokeOpacity, MAX_NODE_CORNER_RADIUS, MAX_NODE_FONT_SIZE, MIN_NODE_CORNER_RADIUS, MIN_NODE_FONT_SIZE, nodeSupportsCornerRadius, nodeSupportsTextAlignment, normalizeNodeCornerRadius, normalizeNodeFontFamily, resolveNodeTextHorizontalAlignment, resolveNodeTextVerticalAlignment, type NodeCornerRadius, type NodeFontFamily } from './nodeAppearance'
import { DEFAULT_BPMN_GROUP_FILL, DEFAULT_BPMN_GROUP_FILL_OPACITY, explicitColourFlag } from './nodeColourDefaults'
import { bpmnPoolForNode, bpmnProcessForNode, isBpmnFlow, isBpmnFlowNode, isBpmnNode, validateBpmnProcess, type BpmnEditTarget } from './bpmn'
import { NodeColorPicker } from './NodeColorPicker'
import { ToolbarIcon, ToolbarMenu, useToolbarPanelPosition } from './ToolbarMenu'
import { canvasEdgeLayer, canvasLayer, canvasLayerCount } from './layers'
import type { ProjectColourPreset } from './exportSettings'
import { TextAlignmentMenu } from './TextAlignmentMenu'
import { ArrangeMenu, FoldMenu, TreeActions } from './ArrangeControls'
import { DBML_LAYOUT_MENU_MODES, dbmlDatabaseForNode, dbmlDatabaseLayoutOrder, dbmlDatabaseLayoutMode, dbmlViewType, isDbmlNode, type DbmlLayoutMode } from '../dbml/canvas'
import { isVisualGroup } from './visualGroups'
import { isOrgChartReportingEdge, isOrgChartRole, orgChartContainerForNode } from './orgChart'
import { isEdgeAnimationEnabled } from './flowAnimationPreferences'
import { isHierarchyEdge, isSemanticCanvasItem } from './relationships'
import { usesStandaloneNodeNameplate } from './catalogueLabelPlacement'
import { applyPresentationStatusOption, defaultPresentationStatus, presentationStatus, presentationStatusPayload, resetPresentationStatusAppearancePayload, type PresentationStatusPlacement } from './presentationStatus'
import { contentLinks } from '../contentLinks'
import { isCanvasBadge } from './badges'
import { cleanedInkNode } from './ink'
import { DEFAULT_TITLE_BADGE_FILL, DEFAULT_TITLE_BADGE_TEXT_COLOR, MAX_TITLE_BADGE_LENGTH, TITLE_BADGE_SHAPE_LABELS, TITLE_BADGE_SHAPES, defaultTitleBadge, labelWithTitleBadge, nodeSupportsTitleBadge, nodeTitleBadge, readingOrder } from './titleBadge'
import { clampSubtitleFontSize, nodeBorderStyle, nodeFontWeight, nodeSubtitle, nodeSubtitleFontSize, nodeSupportsBorderStyle, nodeSupportsCardText, nodeSupportsSubtitle, type NodeBorderStyle } from './nodeCardFeatures'

const SELECTION_TOOLBAR_TOOLTIP_DELAY = 200

interface SelectionToolbarRootProps {
  ariaLabel: string
  children: ReactNode
}

function SelectionToolbarRoot({ ariaLabel, children }: SelectionToolbarRootProps) {
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const pendingTarget = useRef<HTMLElement | null>(null)
  const [tooltip, setTooltip] = useState<{ label: string; left: number; top: number; below: boolean } | null>(null)

  const clearTimer = () => {
    if (timer.current) clearTimeout(timer.current)
    timer.current = null
  }
  const hideTooltip = () => {
    clearTimer()
    pendingTarget.current = null
    setTooltip(null)
  }
  const tooltipTarget = (target: EventTarget | null, root: HTMLDivElement) => {
    const element = target instanceof Element ? target.closest<HTMLElement>('[data-tooltip]') : null
    return element && root.contains(element) ? element : null
  }
  const showTooltip = (target: HTMLElement) => {
    const label = target.dataset.tooltip
    if (!label || !target.isConnected) return
    const rect = target.getBoundingClientRect()
    const below = rect.top < 56
    setTooltip({
      label,
      left: Math.min(Math.max(rect.left + rect.width / 2, 112), Math.max(112, window.innerWidth - 112)),
      top: below ? rect.bottom + 8 : rect.top - 8,
      below,
    })
  }
  const scheduleTooltip = (target: HTMLElement) => {
    if (pendingTarget.current === target) return
    clearTimer()
    setTooltip(null)
    pendingTarget.current = target
    timer.current = setTimeout(() => {
      if (pendingTarget.current !== target) return
      showTooltip(target)
      timer.current = null
    }, SELECTION_TOOLBAR_TOOLTIP_DELAY)
  }
  const onPointerOver = (event: ReactPointerEvent<HTMLDivElement>) => {
    const target = tooltipTarget(event.target, event.currentTarget)
    const previous = tooltipTarget(event.relatedTarget, event.currentTarget)
    if (target && target !== previous) scheduleTooltip(target)
  }
  const onPointerOut = (event: ReactPointerEvent<HTMLDivElement>) => {
    const target = tooltipTarget(event.target, event.currentTarget)
    const next = tooltipTarget(event.relatedTarget, event.currentTarget)
    if (target && target !== next) hideTooltip()
  }
  const onFocus = (event: ReactFocusEvent<HTMLDivElement>) => {
    const target = tooltipTarget(event.target, event.currentTarget)
    if (target) {
      clearTimer()
      pendingTarget.current = target
      showTooltip(target)
    }
  }
  const onBlur = (event: ReactFocusEvent<HTMLDivElement>) => {
    const next = tooltipTarget(event.relatedTarget, event.currentTarget)
    if (!next) hideTooltip()
  }

  useEffect(() => () => clearTimer(), [])

  return <>
    <div className="selection-toolbar" role="toolbar" aria-label={ariaLabel} onPointerOver={onPointerOver} onPointerOut={onPointerOut} onPointerLeave={hideTooltip} onFocus={onFocus} onBlur={onBlur}>
      {children}
    </div>
    {tooltip && createPortal(<div className={`selection-toolbar-tooltip${tooltip.below ? ' is-below' : ''}`} role="tooltip" style={{ left: tooltip.left, top: tooltip.top }}>{tooltip.label}</div>, document.body)}
  </>
}

function LockIcon({ locked }: { locked: boolean }) {
  return <svg className="selection-toolbar__lock-icon" aria-hidden="true" viewBox="0 0 20 20">
    {locked
      ? <><rect x="4.5" y="8.5" width="11" height="8" rx="2" /><path d="M7 8.5V6a3 3 0 0 1 6 0v2.5" /></>
      : <><rect x="4.5" y="8.5" width="11" height="8" rx="2" /><path d="M13 8.5V6a3 3 0 0 0-5.8-1" /></>}
  </svg>
}

function ExportIcon() {
  return <svg className="selection-toolbar__export-icon" aria-hidden="true" viewBox="0 0 20 20">
    <path d="M10 2.5v9m0 0 3.5-3.5M10 11.5 6.5 8M4 12.5v3a2 2 0 0 0 2 2h8a2 2 0 0 0 2-2v-3" />
  </svg>
}

interface BpmnExportMenuProps {
  processId: string
  onExportBpmn?: (processId: string) => void
  onExportBpmnPdf?: (processId: string) => void
}

function BpmnExportMenu({ processId, onExportBpmn, onExportBpmnPdf }: BpmnExportMenuProps) {
  return <ToolbarMenu label="Export" iconContent={<ExportIcon />} tooltip="Export this BPMN process">
    <button type="button" role="menuitem" onClick={() => onExportBpmn?.(processId)}>BPMN</button>
    <button type="button" role="menuitem" onClick={() => onExportBpmnPdf?.(processId)}>PDF</button>
  </ToolbarMenu>
}

function useDbmlMenu() {
  const [open, setOpen] = useState(false)
  const root = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const outside = (event: PointerEvent) => { if (!root.current?.contains(event.target as Node)) setOpen(false) }
    const keyboard = (event: KeyboardEvent) => {
      const container = root.current
      if (!container) return
      if (event.key === 'Escape') {
        event.preventDefault()
        setOpen(false)
        container.querySelector<HTMLButtonElement>(':scope > button')?.focus()
        return
      }
      if (!container.contains(document.activeElement) || !['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return
      const items = [...container.querySelectorAll<HTMLButtonElement>('[role^="menuitem"]:not(:disabled)')]
      if (!items.length) return
      event.preventDefault()
      const current = items.indexOf(document.activeElement as HTMLButtonElement)
      const next = event.key === 'Home' ? 0 : event.key === 'End' ? items.length - 1
        : event.key === 'ArrowDown' ? (current + 1 + items.length) % items.length
          : (current - 1 + items.length) % items.length
      items[next]?.focus()
    }
    document.addEventListener('pointerdown', outside)
    document.addEventListener('keydown', keyboard)
    return () => { document.removeEventListener('pointerdown', outside); document.removeEventListener('keydown', keyboard) }
  }, [open])
  return { open, setOpen, root }
}

function DbmlViewMenu({ database, store }: { database: CanvasNode; store: CanvasStore }) {
  const { open, setOpen, root } = useDbmlMenu()
  const current = dbmlViewType(database.style.dbmlViewType)
  return <div className="selection-toolbar__export-menu" ref={root}>
    <button type="button" aria-haspopup="menu" aria-expanded={open} data-tooltip="Choose how database tables appear on the canvas" onClick={() => setOpen((value) => !value)}>View type ▾</button>
    {open && <div className="selection-toolbar__export-panel selection-toolbar__dbml-layout-panel" role="menu" aria-label="View type">
      {(['conceptual', 'logical'] as const).map((view) => <button key={view} type="button" role="menuitemradio" aria-checked={current === view} onClick={() => {
        setOpen(false)
        if (current === view) return
        store.actions.setDbmlViewType(database.id, view)
        store.$status.set(`Showing ${view} data model`)
      }}>{view === 'conceptual' ? 'Conceptual data model' : 'Logical data model'}</button>)}
    </div>}
  </div>
}

function DbmlLayoutMenu({ database, onLayout }: { database: CanvasNode; onLayout?: (databaseId: string, mode: DbmlLayoutMode) => void }) {
  const { open, setOpen, root } = useDbmlMenu()
  const current = dbmlDatabaseLayoutMode(database)
  return <div className="selection-toolbar__export-menu" ref={root}>
    <button type="button" aria-haspopup="menu" aria-expanded={open} data-tooltip="Choose how to arrange the database tables" onClick={() => setOpen((value) => !value)}>Auto layout schema ▾</button>
    {open && <div className="selection-toolbar__export-panel selection-toolbar__dbml-layout-panel" role="menu" aria-label="DBML layout">
      {DBML_LAYOUT_MENU_MODES.map((mode) => <button key={mode} type="button" role="menuitemradio" aria-checked={current === mode} onClick={() => { setOpen(false); onLayout?.(database.id, mode) }}>{mode === 'balanced' ? 'Balanced' : mode === 'wide' ? 'Wide · up to 5' : mode === 'dependency' ? 'Dependency flow' : 'Centrality · hubs first'}</button>)}
    </div>}
  </div>
}

function DbmlOrderMenu({ database, store }: { database: CanvasNode; store: CanvasStore }) {
  const { open, setOpen, root } = useDbmlMenu()
  const current = dbmlDatabaseLayoutOrder(database)
  return <div className="selection-toolbar__export-menu" ref={root}>
    <button type="button" aria-haspopup="menu" aria-expanded={open} disabled={database.locked} data-tooltip="Choose the group and table order for this database view" onClick={() => setOpen((value) => !value)}>Order ▾</button>
    {open && <div className="selection-toolbar__export-panel selection-toolbar__dbml-layout-panel" role="menu" aria-label="DBML order">
      {(['dbml', 'alphabetical'] as const).map((order) => <button key={order} type="button" role="menuitemradio" aria-checked={current === order} onClick={() => {
        setOpen(false)
        store.actions.setDbmlLayoutOrder(database.id, order)
      }}>{order === 'dbml' ? 'DBML order' : 'Alphabetical'}</button>)}
    </div>}
  </div>
}

function DbmlRelationshipMenu({ database, table, store, onFocus, onExplore }: { database: CanvasNode; table: CanvasNode; store: CanvasStore; onFocus?: (id: string) => void; onExplore?: (id: string) => void }) {
  const { open, setOpen, root } = useDbmlMenu()
  const hidden = !useStore(store.$dbmlRelationshipsVisible)
  const toggleAll = () => {
    store.$dbmlRelationshipsVisible.set(hidden)
    store.$status.set(`${hidden ? 'Showing' : 'Hidden'} database relationships`)
  }
  return <div className="selection-toolbar__export-menu selection-toolbar__split" ref={root}>
    <button type="button" data-tooltip="Temporarily centre this table and its directly related tables; nothing is saved" onClick={() => onFocus?.(table.id)}>Focus relationships</button>
    <button type="button" aria-label="Relationship options" aria-haspopup="menu" aria-expanded={open} data-tooltip="Choose another way to inspect database relationships" onClick={() => setOpen((value) => !value)}>▾</button>
    {open && <div className="selection-toolbar__export-panel selection-toolbar__dbml-layout-panel" role="menu" aria-label="Relationship options">
      <button type="button" role="menuitem" data-tooltip="Open linked fields and table details in a read-only explorer" onClick={() => { setOpen(false); onExplore?.(table.id) }}>Open relationship explorer…</button>
      <button type="button" role="menuitem" data-tooltip="Show or hide database relationship lines in your view; saved to your account" onClick={() => { setOpen(false); toggleAll() }}>{hidden ? 'Show all relationship lines' : 'Hide all relationship lines'}</button>
    </div>}
  </div>
}

function DbmlTableMenu({ database, table, store, onOpenDbml, onOpenSharedStructure }: { database: CanvasNode; table: CanvasNode; store: CanvasStore; onOpenDbml?: Props['onOpenDbml']; onOpenSharedStructure?: Props['onOpenSharedStructure'] }) {
  const { open, setOpen, root } = useDbmlMenu()
  const metadataShown = database.payload.dbmlShowMetadataTags !== false
  const act = (action: () => void) => { setOpen(false); action() }
  return <div className="selection-toolbar__export-menu" ref={root}>
    <button type="button" aria-haspopup="menu" aria-expanded={open} data-tooltip="Open metadata, example data and shared-structure actions" onClick={() => setOpen((value) => !value)}>Table ▾</button>
    {open && <div className="selection-toolbar__export-panel selection-toolbar__dbml-layout-panel" role="menu" aria-label="Table actions">
      <button type="button" role="menuitem" data-tooltip="Review this table’s data labels and retention category" onClick={() => act(() => onOpenDbml?.(database.id, table.id, 'metadata'))}>Table metadata…</button>
      <button type="button" role="menuitem" data-tooltip="View and edit example rows for this table" onClick={() => act(() => onOpenDbml?.(database.id, table.id, 'instances'))}>Example data…</button>
      <button type="button" role="menuitem" data-tooltip="Link or compare this table across database models" onClick={() => act(() => onOpenSharedStructure?.(table.id))}>Shared structure…</button>
      <button type="button" role="menuitem" data-tooltip="Change metadata-tag visibility for the whole database" onClick={() => act(() => store.actions.updateNode(database.id, { payload: { ...database.payload, dbmlShowMetadataTags: !metadataShown } }))}>{metadataShown ? 'Hide metadata tags' : 'Show metadata tags'}</button>
    </div>}
  </div>
}

function DbmlCombinedLayoutMenu({ database, store, onLayout }: { database: CanvasNode; store: CanvasStore; onLayout?: (databaseId: string, mode: DbmlLayoutMode) => void }) {
  const { open, setOpen, root } = useDbmlMenu()
  const currentLayout = dbmlDatabaseLayoutMode(database)
  const currentView = dbmlViewType(database.style.dbmlViewType)
  const currentOrder = dbmlDatabaseLayoutOrder(database)
  const act = (action: () => void) => { setOpen(false); action() }
  return <div className="selection-toolbar__export-menu" ref={root}>
    <button type="button" aria-haspopup="menu" aria-expanded={open} data-tooltip="Preview a schema arrangement or change the database view" onClick={() => setOpen((value) => !value)}>Layout ▾</button>
    {open && <div className="selection-toolbar__export-panel selection-toolbar__dbml-layout-panel selection-toolbar__dbml-layout-panel--wide" role="menu" aria-label="Database layout and view">
      <span className="selection-toolbar__menu-label">Arrange tables</span>
      {DBML_LAYOUT_MENU_MODES.map((mode) => <button key={mode} type="button" role="menuitemradio" aria-checked={currentLayout === mode} data-tooltip="Rearranges the whole database and can be undone" onClick={() => act(() => onLayout?.(database.id, mode))}>{mode === 'balanced' ? 'Balanced' : mode === 'wide' ? 'Wide · up to 5' : mode === 'dependency' ? 'Dependency flow' : 'Centrality · hubs first'}</button>)}
      <span className="selection-toolbar__menu-label">View</span>
      {(['conceptual', 'logical'] as const).map((view) => <button key={view} type="button" role="menuitemradio" aria-checked={currentView === view} onClick={() => act(() => store.actions.setDbmlViewType(database.id, view))}>{view === 'conceptual' ? 'Conceptual data model' : 'Logical data model'}</button>)}
      {!['dependency', 'force', 'centrality'].includes(currentLayout) && <><span className="selection-toolbar__menu-label">Order</span>{(['dbml', 'alphabetical'] as const).map((order) => <button key={order} type="button" role="menuitemradio" aria-checked={currentOrder === order} onClick={() => act(() => store.actions.setDbmlLayoutOrder(database.id, order))}>{order === 'dbml' ? 'DBML order' : 'Alphabetical'}</button>)}</>}
    </div>}
  </div>
}

function DbmlMoreMenu({ table, store, grouped, locked, onRemoveFromGroup, onViewProjectRelationships, onEditContentLinks }: {
  table: CanvasNode
  store: CanvasStore
  grouped: boolean
  locked: boolean
  onRemoveFromGroup?: (table: CanvasNode) => void
  onViewProjectRelationships?: (nodeId: string) => void
  onEditContentLinks?: (node: CanvasNode) => void
}) {
  const { open, setOpen, root } = useDbmlMenu()
  const act = (action: () => void) => { setOpen(false); action() }
  return <div className="selection-toolbar__export-menu" ref={root}>
    <button type="button" aria-haspopup="menu" aria-expanded={open} data-tooltip="Open grouping, project-link, layering and lock actions" onClick={() => setOpen((value) => !value)}>More ▾</button>
    {open && <div className="selection-toolbar__export-panel selection-toolbar__dbml-layout-panel" role="menu" aria-label="More table actions">
      {grouped && <button type="button" role="menuitem" data-tooltip="Remove this table from its visual group without deleting it" onClick={() => act(() => onRemoveFromGroup?.(table))}>Remove from group</button>}
      {onViewProjectRelationships && isSemanticCanvasItem(table) && <button type="button" role="menuitem" data-tooltip="View semantic project links; these are separate from database foreign keys" onClick={() => act(() => onViewProjectRelationships(table.id))}>View project relationships…</button>}
      {onEditContentLinks && <button type="button" role="menuitem" data-tooltip="Link this table to another board, process, or web page" onClick={() => act(() => onEditContentLinks(table))}>Project links…</button>}
      <span className="selection-toolbar__menu-label">Layering</span>
      <button type="button" role="menuitem" data-tooltip="Place this table above the other items on its layer" onClick={() => act(() => store.actions.moveSelectionOrder('front'))}>Bring to front</button>
      <button type="button" role="menuitem" data-tooltip="Place this table behind the other items on its layer" onClick={() => act(() => store.actions.moveSelectionOrder('back'))}>Send to back</button>
      <button type="button" role="menuitem" data-tooltip={locked ? 'Unlock this table so it can be moved' : 'Lock this table in place'} onClick={() => act(() => store.actions.setSelectionLocked(!locked))}>{locked ? 'Unlock table' : 'Lock table'}</button>
    </div>}
  </div>
}

function EdgeLineIcon({ dashed }: { dashed: boolean }) {
  return <svg className="selection-toolbar__edge-line-icon" aria-hidden="true" viewBox="0 0 24 18">
    <path d={dashed ? 'M2 9h5m3 0h5m3 0h4' : 'M2 9h20'} />
  </svg>
}

function BorderLineIcon({ kind }: { kind: NodeBorderStyle }) {
  return <svg className="selection-toolbar__edge-line-icon" aria-hidden="true" viewBox="0 0 24 18">
    <path d={kind === 'dashed' ? 'M2 9h5m3 0h5m3 0h4' : kind === 'dotted' ? 'M3 9h.01M8 9h.01M13 9h.01M18 9h.01M22 9h.01' : 'M2 9h20'} strokeLinecap={kind === 'dotted' ? 'round' : undefined} strokeWidth={kind === 'dotted' ? 3 : undefined} />
  </svg>
}

function CornerRadiusIcon({ kind }: { kind: 'square' | 'curved' | 'pill' }) {
  return <svg className="selection-toolbar__corner-radius-icon" aria-hidden="true" viewBox="0 0 24 18">
    <rect x="2.5" y="2.5" width="19" height="13" rx={kind === 'square' ? 0 : kind === 'curved' ? 3 : 6.5} />
  </svg>
}

function scenarioProcessStatus(node: CanvasNode) {
  const raw = node.payload.scenarioProcess
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  const process = raw as Record<string, unknown>
  const label = typeof process.mapStatusLabel === 'string' ? process.mapStatusLabel.trim() : ''
  if (!label) return null
  const value = typeof process.mapStatus === 'string' ? process.mapStatus.trim() : ''
  return { label, value }
}

function PresentationStatusMenu({ node, store, openRequest, onClose }: { node: CanvasNode; store: CanvasStore; openRequest?: boolean; onClose?: () => void }) {
  const [open, setOpen] = useState(false)
  const root = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const panel = useRef<HTMLDivElement>(null)
  const position = useToolbarPanelPosition(open, trigger, panel)
  const status = presentationStatus(node)
  const mappingStatus = scenarioProcessStatus(node)

  const close = (returnFocus = false) => {
    setOpen(false)
    onClose?.()
    if (returnFocus) window.requestAnimationFrame(() => trigger.current?.focus())
  }
  useEffect(() => {
    if (openRequest) setOpen(true)
  }, [openRequest])
  useEffect(() => {
    if (open) window.requestAnimationFrame(() => panel.current?.querySelector<HTMLElement>('select:not(:disabled), input:not(:disabled), button:not(:disabled)')?.focus())
  }, [open])
  useEffect(() => {
    if (!open) return
    const outside = (event: PointerEvent) => { if (!root.current?.contains(event.target as Node) && !panel.current?.contains(event.target as Node)) close() }
    const keyboard = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        close(true)
      }
    }
    document.addEventListener('pointerdown', outside)
    document.addEventListener('keydown', keyboard, true)
    return () => {
      document.removeEventListener('pointerdown', outside)
      document.removeEventListener('keydown', keyboard, true)
    }
  }, [open])

  const save = (next: ReturnType<typeof presentationStatus>) => store.actions.updateNode(node.id, {
    payload: presentationStatusPayload(node, next),
  }, true)
  const show = () => {
    if (!status && !mappingStatus) save(defaultPresentationStatus())
    setOpen(true)
  }
  const current = status || {
    ...defaultPresentationStatus(),
    ...(mappingStatus ? { label: mappingStatus.label, value: mappingStatus.value, source: 'derived' as const } : {}),
  }
  const derived = current.source === 'derived' || Boolean(mappingStatus)
  const hasVisibleBadge = Boolean(status)
  return <div className="selection-toolbar__presentation-status" ref={root}>
    <button ref={trigger} type="button" className="selection-toolbar__icon-button" aria-label="Status badge" aria-haspopup="dialog" aria-expanded={open} data-tooltip={status ? `Status: ${current.label}` : mappingStatus ? `Mapping status: ${current.label}` : 'Add a status badge'} onClick={() => open ? close(true) : show()}>
      <ToolbarIcon name="badge" />
    </button>
    {open && createPortal(<div ref={panel} style={position} className="selection-toolbar selection-toolbar--popover selection-toolbar__presentation-status-panel" role="dialog" aria-label={hasVisibleBadge ? 'Status badge options' : 'Mapping status details'}>
      <header><strong>{hasVisibleBadge ? 'Status badge' : 'Mapping status'}</strong><button type="button" aria-label={hasVisibleBadge ? 'Close status badge options' : 'Close mapping status details'} onClick={() => close(true)}>×</button></header>
      {derived ? <div className="selection-toolbar__presentation-status-source"><span>State</span><strong>{current.label}</strong><small>{hasVisibleBadge ? 'This state comes from the process mapping. You can change how its badge looks. Use Links to open the exact process or catalogue item, then republish this scenario to change the state. Mapping status describes draft design binding, not runtime readiness.' : 'This state comes from the process mapping. The legend and card colour identify the default state, so no duplicate badge is shown. Use Links to open the exact process or catalogue item. Mapping status describes draft design binding, not runtime readiness.'}</small></div> : current.options?.length ? <label><span>State</span><select aria-label="Status badge state" value={current.value || ''} onChange={(event) => save(applyPresentationStatusOption(current, event.target.value))}>
        {current.options.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
      </select></label> : <label><span>Text</span><input aria-label="Status badge text" maxLength={40} value={current.label} onChange={(event) => save({ ...current, label: event.target.value.slice(0, 40) })} onKeyDown={(event) => event.stopPropagation()} /></label>}
      {hasVisibleBadge && <><label><span>Position</span><select aria-label="Status badge position" value={current.placement} onChange={(event) => save({ ...current, placement: event.target.value as PresentationStatusPlacement })}>
        <option value="top-left">Top left</option><option value="top-right">Top right</option><option value="bottom-left">Bottom left</option><option value="bottom-right" disabled={contentLinks(node).length > 0}>Bottom right{contentLinks(node).length ? ' (links use this space)' : ''}</option>
      </select></label>
      <label><span>Text size</span><input aria-label="Status badge text size in pixels" type="number" min="14" max="24" value={current.fontSize} onChange={(event) => save({ ...current, fontSize: Math.max(14, Math.min(24, Number(event.target.value) || 14)) })} onKeyDown={(event) => event.stopPropagation()} /></label>
      <div className="selection-toolbar__presentation-status-colours" role="group" aria-label="Status badge colours">
        <label><span>Fill</span><input aria-label="Status badge fill color" type="color" value={current.fill} onChange={(event) => save({ ...current, fill: event.target.value })} /></label>
        <label><span>Text</span><input aria-label="Status badge text color" type="color" value={current.textColor} onChange={(event) => save({ ...current, textColor: event.target.value })} /></label>
        <label><span>Border</span><input aria-label="Status badge border color" type="color" value={current.stroke} onChange={(event) => save({ ...current, stroke: event.target.value })} /></label>
      </div></>}
      {derived && hasVisibleBadge && <button type="button" onClick={() => store.actions.updateNode(node.id, { payload: resetPresentationStatusAppearancePayload(node) }, true)}>Reset badge appearance</button>}
      {!derived && <button type="button" className="danger" onClick={() => { save(null); close(true) }}>Remove badge</button>}
    </div>, document.body)}
  </div>
}

function BpmnToolsMenu({ store, node, process, onValidate, onAutoLayout, onRepairSpacing }: {
  store: CanvasStore; node: CanvasNode; process: CanvasNode
  onAutoLayout?: () => void; onRepairSpacing?: () => void; onValidate?: () => void
}) {
  const showWarnings = useStore(bpmnCanvasWarningsVisible)
  const drafts = useStore(bpmnDraftStates)
  const draft = Object.values(drafts).find(item => item.board_id === store.doc.board.id && item.process_id === process.id)
  const savedDraft = Boolean(draft?.requires_validation && (node.id === process.id || draft.pending_node_ids.includes(node.id)))
  // The warning dot is opt-in, like the canvas badges; Validate is the default review path.
  const warningCount = showWarnings ? bpmnNodeWarningCount(store, node, process, draft) : 0
  return <ToolbarMenu label="BPMN tools" icon="tools" description={!showWarnings ? undefined : warningCount ? `${warningCount} warnings for this element` : savedDraft ? 'Saved draft needs validation' : undefined} indicator={showWarnings && (warningCount > 0 || savedDraft) ? <span className="selection-toolbar__warning-indicator" aria-hidden="true" /> : undefined}>
    {onAutoLayout && <button type="button" role="menuitem" onClick={onAutoLayout}>Auto layout</button>}
    <button type="button" role="menuitem" onClick={onRepairSpacing}>Repair heading spacing</button>
    <button type="button" role="menuitem" onClick={onValidate}>Validate</button>
    <button type="button" role="menuitemcheckbox" aria-checked={showWarnings} onClick={() => setBpmnCanvasWarningsVisible(!showWarnings)}>Show warnings on canvas</button>
  </ToolbarMenu>
}

function bpmnNodeWarningCount(store: CanvasStore, node: CanvasNode, process: CanvasNode, draft?: BpmnDraftStatus) {
  const issues = validateBpmnProcess(store.doc.board, process.id).filter(issue =>
    node.id === process.id || issue.nodeId === node.id || issue.relatedNodeIds?.includes(node.id)
    || (issue.edgeId && [store.doc.board.edges[issue.edgeId]?.source_node_id, store.doc.board.edges[issue.edgeId]?.target_node_id].includes(node.id)))
  const codes = new Set(issues.map(issue => issue.code.replace(/^bpmn_element_/, '')))
  let count = issues.length
  if (node.node_type !== 'bpmnAnnotation' && !String(node.label.text || '').trim()) { count++; codes.add('name_required') }
  if (draft?.requires_validation) {
    const semanticKey = String(node.payload.bpmn_semantic_key || node.id)
    for (const finding of draft.validation?.findings || []) {
      if (!(node.id === process.id || finding.element_refs?.some(ref => ref === semanticKey || ref === `xml:${semanticKey}`) || finding.data?.node_ids?.includes(node.id))) continue
      const code = finding.code.replace(/^bpmn_element_/, '')
      if (!codes.has(code)) { codes.add(code); count++ }
    }
  }
  return count
}

interface Props {
  store: CanvasStore
  onDeleteTimelineTask: (timelineId: string, itemIds: string[]) => void
  onAddBpmnContent?: (containerId: string) => void
  onDeleteBpmnPool?: (poolId: string) => void
  onEditBpmnElement?: (nodeId: string, target?: BpmnEditTarget) => void
  onRepairBpmnSpacing?: (processId: string) => void
  onAutoLayoutBpmn?: (containerId: string) => void
  onOpenBpmnControls?: (processId: string, nodeId?: string) => void
  onValidateBpmn?: (processId: string) => void
  onExportBpmn?: (processId: string) => void
  onExportBpmnPdf?: (processId: string) => void
  onAddOrgChartRole?: (nodeId: string) => void
  onAutoLayoutOrgChart?: (nodeId: string) => void
  onOpenDbml?: (databaseId: string, nodeId?: string, view?: 'source' | 'metadata' | 'instances') => void
  onOpenSharedStructure?: (tableNodeId: string) => void
  onAutoLayoutDbml?: (databaseId: string, mode: DbmlLayoutMode) => void
  onFocusDbmlTable?: (tableId: string) => void
  onIsolateDbmlTable?: (tableId: string) => void
  onCreateDbmlGroup?: (tables: CanvasNode[]) => void
  onEditDbmlGroup?: (group: CanvasNode) => void
  onDissolveDbmlGroup?: (group: CanvasNode) => void
  onRemoveDbmlTableFromGroup?: (table: CanvasNode) => void
  onToggleDbmlGroup?: (group: CanvasNode) => void
  collapsedDbmlGroupIds?: ReadonlySet<string>
  onCreateCombinedTimelineView?: (nodes: CanvasNode[]) => void
  onNameVisualGroup?: (group: CanvasNode) => void
  onViewRelationships?: (nodeId: string) => void
  onEditContentLinks?: (node: CanvasNode) => void
  onCropImage?: (node: CanvasNode) => void
  projectColourPresets?: ProjectColourPreset[]
  onAddProjectColourPreset?: (colour: string) => void
  presentationStatusEditorNodeId?: string | null
  onAddItems?: (node: CanvasNode) => void
  onOpenLinkedItem?: (itemId: string, nodeId: string) => void
  onRefreshLinkedItems?: () => void
  onPresentationStatusEditorClose?: () => void
}

export function SelectionToolbar({ store, onDeleteTimelineTask, onAddBpmnContent, onDeleteBpmnPool, onEditBpmnElement, onRepairBpmnSpacing, onAutoLayoutBpmn, onOpenBpmnControls, onValidateBpmn, onExportBpmn, onExportBpmnPdf, onAddOrgChartRole, onAutoLayoutOrgChart, onOpenDbml, onOpenSharedStructure, onAutoLayoutDbml, onFocusDbmlTable, onIsolateDbmlTable, onCreateDbmlGroup, onEditDbmlGroup, onDissolveDbmlGroup, onRemoveDbmlTableFromGroup, onToggleDbmlGroup, collapsedDbmlGroupIds = new Set(), onCreateCombinedTimelineView, onNameVisualGroup, onViewRelationships, onEditContentLinks, onCropImage, projectColourPresets = [], onAddProjectColourPreset, presentationStatusEditorNodeId, onPresentationStatusEditorClose, onAddItems, onOpenLinkedItem, onRefreshLinkedItems }: Props) {
  const selection = useStore(store.$selection)
  const timelineTaskId = useStore(store.$timelineTaskSelection)
  const timelineTaskIds = useStore(store.$timelineTaskSelections)
  const dbmlRelationshipsVisible = useStore(store.$dbmlRelationshipsVisible)
  const showDependencies = useStore(store.$showDependencies)
  const dependencyVisibility = useStore(store.$dependencyVisibility)
  const timelineTaskSelectionNodeId = useStore(store.$timelineTaskSelectionNodeId)
  useStore(store.$revision)
  const nodes = [...selection.nodes].map((id) => store.doc.board.nodes[id]).filter(Boolean)
  const edges = [...selection.edges].map((id) => store.doc.board.edges[id]).filter(Boolean)
  const selectedTimelineTasks = [...timelineTaskIds]
    .map((id) => store.data.snapshot.timelineTasks.find((item) => item.id === id))
    .filter((item): item is NonNullable<typeof item> => Boolean(item))
  const timelineTask = timelineTaskId ? store.data.snapshot.timelineTasks.find((item) => item.id === timelineTaskId) : selectedTimelineTasks[0]
  if (timelineTask) {
    const sameTimelineTasks = selectedTimelineTasks.filter((item) => item.timeline_id === timelineTask.timeline_id)
    const selectedCount = Math.max(1, sameTimelineTasks.length)
    const task = store.data.snapshot.tasks.find((item) => item.id === timelineTask.task_id)
    const dependencyCount = (store.data.snapshot.timelineDependencies || []).filter((item) => item.predecessor_id === timelineTask.id || item.successor_id === timelineTask.id).length
    const placementNodeId = timelineTaskSelectionNodeId || Object.values(store.doc.board.nodes).find((node) => node.node_type === 'timeline' && node.payload.timelineId === timelineTask.timeline_id)?.id
    const activityDependenciesVisible = showDependencies && dependencyVisibility?.kind === 'activity'
      && dependencyVisibility.timelineNodeId === placementNodeId
      && dependencyVisibility.timelineTaskId === timelineTask.id
    return <SelectionToolbarRoot ariaLabel="Selected activity actions">
      <strong>{selectedCount > 1 ? `${selectedCount} activities` : task?.title || 'Activity'}</strong>
      <span className="selection-toolbar__divider" />
      {selectedCount === 1 && placementNodeId && <button type="button" className="selection-toolbar__icon-button" aria-label={`${activityDependenciesVisible ? 'Hide dependencies' : 'Show dependencies'}${dependencyCount ? ` (${dependencyCount})` : ''}`} data-tooltip={`${activityDependenciesVisible ? 'Hide' : 'Show'} activity dependencies`} aria-pressed={activityDependenciesVisible} onClick={() => {
        store.actions.setDependencyVisibility(activityDependenciesVisible ? null : {
          kind: 'activity', timelineNodeId: placementNodeId, timelineId: timelineTask.timeline_id, timelineTaskId: timelineTask.id,
        })
      }}><ToolbarIcon name="relationships" /></button>}
      <button className="danger" onClick={() => onDeleteTimelineTask(timelineTask.timeline_id, sameTimelineTasks.length ? sameTimelineTasks.map((item) => item.id) : [timelineTask.id])}>{selectedCount > 1 ? `Delete ${selectedCount} rows` : 'Delete'}</button>
    </SelectionToolbarRoot>
  }
  if (!nodes.length && !edges.length) return null

  if (edges.length && !nodes.length) {
    const edge = edges[0]
    const dbmlRelationship = edges.find((item) => item.style.dbmlRelationship === true)
    const dbmlDatabaseId = dbmlRelationship ? String(dbmlRelationship.style.dbmlDatabaseId || '') : ''
    if (dbmlRelationship) {
      return <SelectionToolbarRoot ariaLabel="Selected database relationship actions">
        <strong>{edges.length > 1 ? `${edges.length} database relationships` : 'Database relationship'}</strong>
        <span className="selection-toolbar__divider" />
        {dbmlDatabaseId && <button data-tooltip="Open this relationship in the DBML editor" onClick={() => onOpenDbml?.(dbmlDatabaseId)}>Open DBML</button>}
      </SelectionToolbarRoot>
    }
    const sourceProcess = edge.source_node_id ? bpmnProcessForNode(store.doc.board, store.doc.board.nodes[edge.source_node_id]) : null
    const targetProcess = edge.target_node_id ? bpmnProcessForNode(store.doc.board, store.doc.board.nodes[edge.target_node_id]) : null
    const sourcePoolId = edge.source_node_id ? bpmnPoolForNode(store.doc.board, store.doc.board.nodes[edge.source_node_id])?.id || sourceProcess?.id : null
    const targetPoolId = edge.target_node_id ? bpmnPoolForNode(store.doc.board, store.doc.board.nodes[edge.target_node_id])?.id || targetProcess?.id : null
    const hierarchyRelationship = isHierarchyEdge(edge)
    const orgChartReporting = isOrgChartReportingEdge(edge)
    const setEdgeColour = (value: string) => {
      edges.forEach((item) => store.actions.updateEdge(item.id, { style: { ...item.style, stroke: value } }, true))
    }
    const setEdgeLabelColour = (value: string) => {
      edges.forEach((item) => store.actions.updateEdge(item.id, { style: { ...item.style, labelTextColor: value, labelTextColorExplicit: true } }, true))
    }
    const setEdgeLineStyle = (lineStyle: 'solid' | 'dashed') => {
      const { lineStyle: _lineStyle, ...baseStyle } = edge.style
      void _lineStyle
      store.actions.updateEdge(edge.id, { style: lineStyle === 'dashed' ? { ...baseStyle, lineStyle } : baseStyle })
    }
    return <SelectionToolbarRoot key={[...selection.edges].join(':')} ariaLabel="Selected edge actions">
      <strong>{edges.length > 1 ? `${edges.length} edges` : orgChartReporting ? 'Reporting line' : 'Connector'}</strong>
      <span className="selection-toolbar__divider" />
      <NodeColorPicker
        label={edges.length > 1 ? 'Edges' : 'Edge'}
        triggerVariant="line"
        tooltip={edges.length > 1 ? `Change the ${edges.length} selected edges' color` : 'Change the selected edge color'}
        color={edge.style.stroke}
        colorFallback="#004fbd"
        projectPresets={projectColourPresets}
        onAddProjectPreset={onAddProjectColourPreset}
        onColorChange={setEdgeColour}
      />
      <NodeColorPicker
        label="Label"
        tooltip={edges.length > 1 ? `Change the ${edges.length} selected edge labels' color` : 'Change the selected edge label color'}
        triggerVariant="text"
        color={edge.style.labelTextColor}
        colorFallback="#e2e8f0"
        projectPresets={projectColourPresets}
        onAddProjectPreset={onAddProjectColourPreset}
        onColorChange={setEdgeLabelColour}
      />
      {edges.length === 1 && <><ToolbarMenu label="Connector settings" icon="connector" role="dialog">
        {!hierarchyRelationship && !isBpmnFlow(edge) && <div className="selection-toolbar__edge-style" role="group" aria-label="Edge line type">
          <button type="button" data-tooltip="Use a solid line for the selected edge" aria-label="Solid edge" aria-pressed={edge.style.lineStyle !== 'dashed' && edge.style.lineStyle !== 'dotted'} onClick={() => setEdgeLineStyle('solid')}><EdgeLineIcon dashed={false} /></button>
          <button type="button" data-tooltip="Use a dashed line for the selected edge" aria-label="Dashed edge" aria-pressed={edge.style.lineStyle === 'dashed'} onClick={() => setEdgeLineStyle('dashed')}><EdgeLineIcon dashed /></button>
        </div>}
        {!hierarchyRelationship && <label data-tooltip="Choose a straight, curved, or elbow route">Route<select aria-label="Edge route" value={edge.routing} onChange={(event) => store.actions.updateEdge(edge.id, { routing: event.target.value as typeof edge.routing })}><option value="straight">Straight</option><option value="curved">Curved</option><option value="smoothstep">Elbow</option></select></label>}
        {!hierarchyRelationship && !orgChartReporting && <button data-tooltip="Show or hide the arrowhead on this edge" aria-pressed={edge.directed} onClick={() => store.actions.updateEdge(edge.id, { directed: !edge.directed })}>Arrow</button>}
        {!hierarchyRelationship && <button data-tooltip="Animate movement along this edge" aria-pressed={isEdgeAnimationEnabled(edge)} onClick={() => store.actions.updateEdge(edge.id, { style: { ...edge.style, animated: !isEdgeAnimationEnabled(edge) } })}>Animated</button>}
        {!hierarchyRelationship && sourceProcess && targetProcess && sourceProcess.id === targetProcess.id && isBpmnFlowNode(store.doc.board.nodes[edge.source_node_id!]) && isBpmnFlowNode(store.doc.board.nodes[edge.target_node_id!]) && <button data-tooltip="Use BPMN sequence or message flow semantics" aria-pressed={isBpmnFlow(edge)} onClick={() => {
          const enabled = !isBpmnFlow(edge)
          const messageFlow = sourcePoolId !== targetPoolId
          const { bpmnFlow: _bpmnFlow, bpmnFlowKind: _bpmnFlowKind, lineStyle: _lineStyle, ...baseStyle } = edge.style
          void _bpmnFlow; void _bpmnFlowKind; void _lineStyle
          store.actions.updateEdge(edge.id, {
            directed: enabled || edge.directed,
            routing: enabled ? 'smoothstep' : edge.routing,
            style: enabled ? { ...baseStyle, bpmnFlow: true, bpmnFlowKind: messageFlow ? 'message' : 'sequence', stroke: '#e9e3d6', ...(messageFlow ? { lineStyle: 'dashed' } : {}) } : { ...baseStyle, stroke: '#004fbd' },
          })
        }}>BPMN flow</button>}
      </ToolbarMenu><ToolbarMenu label="Edit connector label" icon="edit" role="dialog"><label data-tooltip="Add or edit the text shown on this edge">Label<input aria-label="Edge label" placeholder="Add label" value={edge.label} onChange={(event) => store.actions.updateEdge(edge.id, { label: event.target.value }, true)} onKeyDown={(event) => event.stopPropagation()} /></label></ToolbarMenu></>}
      <button className="danger" data-tooltip={edges.length > 1 ? `Delete the ${edges.length} selected edges` : 'Delete the selected edge'} onClick={() => store.actions.deleteSelection()}>Delete</button>
    </SelectionToolbarRoot>
  }

  const node = nodes[0] as CanvasNode
  const selectedObjectCount = nodes.length + edges.length
  const multiple = selectedObjectCount > 1
  const multipleNodes = nodes.length > 1
  const visualGroup = !multiple && isVisualGroup(node) ? node : null
  const parentNode = node.parent_node_id ? store.doc.board.nodes[node.parent_node_id] : undefined
  const detachableBoundaryEvent = node.node_type === 'bpmnBoundaryEvent' && Boolean(parentNode && isBpmnNode(parentNode))
  const canUngroupSelection = !multiple && !isDbmlNode(node) && (
    isBpmnNode(node) ? detachableBoundaryEvent : isVisualGroup(node) || Boolean(node.parent_node_id)
  )
  const selectedSourceTimelines = nodes.filter((item) => item.node_type === 'timeline' && typeof item.payload.timelineId === 'string')
  const canCombineTimelines = selectedSourceTimelines.length > 1 && selectedSourceTimelines.length === nodes.length
  const locked = nodes.every((item) => item.locked)
  const timelineMode = node.node_type === 'timeline' ? String(node.payload.displayMode || 'both') : ''
  const bpmnProcess = bpmnProcessForNode(store.doc.board, node)
  const orgChart = orgChartContainerForNode(store.doc.board, node)
  const dbmlDatabase = dbmlDatabaseForNode(store.doc.board, node)
  const dbmlRelationshipsHidden = !dbmlRelationshipsVisible
  const selectedDbmlTables = nodes.filter((item) => item.node_type === 'dbmlTable')
  const canCreateDbmlGroup = selectedDbmlTables.length > 1 && selectedDbmlTables.length === nodes.length
    && selectedDbmlTables.every((item) => dbmlDatabaseForNode(store.doc.board, item)?.id === dbmlDatabase?.id)
  const protectsManagedDbmlSelection = nodes.some((item) => ['dbmlTable', 'dbmlTableGroup'].includes(item.node_type))
    && !nodes.some((item) => item.node_type === 'dbmlDatabase')
  const appearanceNodes = nodes.filter((item) => !['timeline', 'combinedTimelineView'].includes(item.node_type) && !isDbmlNode(item))
  const appearanceNode = appearanceNodes[0]
  // Show a group's effective colours: project default, then the app default.
  const colourDefaults = store.$nodeColourDefaults.get()
  const appearanceGroup = appearanceNode?.node_type === 'bpmnGroup'
  const lowerStyle = (key: string) => typeof appearanceNode?.style[key] === 'string' ? String(appearanceNode.style[key]).toLowerCase() : ''
  const groupFillAutomatic = appearanceGroup && appearanceNode.style.fillExplicit !== true && ['', '#ffffff'].includes(lowerStyle('fill'))
  const groupStrokeAutomatic = appearanceGroup && appearanceNode.style.strokeExplicit !== true && ['', '#2647ff', '#6366f1'].includes(lowerStyle('stroke'))
  const appearanceFill = groupFillAutomatic ? colourDefaults.bpmnGroup?.fill || DEFAULT_BPMN_GROUP_FILL : appearanceNode?.style.fill
  const appearanceStroke = groupStrokeAutomatic ? colourDefaults.bpmnGroup?.stroke || '#6366f1' : appearanceNode?.style.stroke
  const appearanceFillOpacity = appearanceGroup && appearanceNode.style.fillOpacity === undefined
    ? colourDefaults.bpmnGroup?.fillOpacity ?? DEFAULT_BPMN_GROUP_FILL_OPACITY
    : appearanceNode?.style.fillOpacity
  const appearanceLocked = appearanceNodes.every((item) => item.locked)
  const fontSizes = appearanceNodes.map((item) => clampNodeFontSize(item.label.fontSize))
  const uniformFontSize = fontSizes.every((value) => value === fontSizes[0]) ? fontSizes[0] : null
  const fontFamilies = appearanceNodes.map((item) => normalizeNodeFontFamily(item.label.fontFamily, item.node_type === 'code' ? 'Courier New' : 'Archivo'))
  const uniformFontFamily = fontFamilies.every((value) => value === fontFamilies[0]) ? fontFamilies[0] : null
  const alignmentNodes = appearanceNodes.filter(nodeSupportsTextAlignment)
  const usesExternalNameplate = (item: CanvasNode) => {
    const catalogueItem = item.node_type === 'icon' && Boolean(item.payload.canvasStockItem || item.payload.modelObjectReference || item.payload.projectUserReference || item.payload.boardReference)
    return usesStandaloneNodeNameplate(item.label.anchor, catalogueItem, item.node_type)
  }
  const horizontalAlignments = alignmentNodes.map((item) => usesExternalNameplate(item)
    ? 'center'
    : resolveNodeTextHorizontalAlignment(item.label.textAlign, item.node_type === 'code' || ['bpmnContainer', 'bpmnPool'].includes(item.node_type) ? 'left' : 'center'))
  const verticalAlignments = alignmentNodes.map((item) => {
    if (!usesExternalNameplate(item)) return resolveNodeTextVerticalAlignment(item.label.verticalAlign, item.node_type === 'code' ? 'top' : 'middle')
    if (['top', 'top-left', 'top-right'].includes(String(item.label.anchor))) return 'top'
    return item.label.anchor === 'bottom' ? 'bottom' : 'middle'
  })
  const uniformHorizontalAlignment = horizontalAlignments.every((value) => value === horizontalAlignments[0]) ? horizontalAlignments[0] : null
  const uniformVerticalAlignment = verticalAlignments.every((value) => value === verticalAlignments[0]) ? verticalAlignments[0] : null
  const wrapNodes = appearanceNodes.filter((item) => item.node_type === 'rect')
  const wrapValues = wrapNodes.map((item) => item.label.wrapText !== false)
  const uniformWrapText = wrapValues.every((value) => value === wrapValues[0]) ? wrapValues[0] : null
  const cornerRadiusNodes = appearanceNodes.filter(nodeSupportsCornerRadius)
  const cornerRadiusValues = cornerRadiusNodes.map((item) => normalizeNodeCornerRadius(item.style.cornerRadius, defaultNodeCornerRadius(item)))
  const uniformCornerRadius = cornerRadiusValues.every((value) => value === cornerRadiusValues[0]) ? cornerRadiusValues[0] : null
  const cornerRadiusLocked = cornerRadiusNodes.some((item) => item.locked)
  // A picked fill or border is marked explicit so it wins over automatic and
  // project defaults, even when it matches a built-in colour.
  const patchStyle = (key: string, value: unknown) => appearanceNodes.forEach((item) => store.actions.updateNode(item.id, {
    style: { ...item.style, [key]: value, ...(key === 'fill' || key === 'stroke' ? { [explicitColourFlag(key)]: true } : {}) },
  }, true))
  const inkSelection = appearanceNodes.length > 0 && appearanceNodes.every((item) => item.node_type === 'ink')
  const cleanSelectedInk = () => appearanceNodes.forEach((item) => {
    const cleaned = cleanedInkNode(item, .78)
    if (cleaned) store.actions.updateNode(item.id, { x: cleaned.x, y: cleaned.y, width: cleaned.width, height: cleaned.height, payload: cleaned.payload }, true)
  })
  const hasExplicitLabelBackground = (item: CanvasNode) => item.style.labelBackgroundColorExplicit === true
    || (typeof item.style.labelBackgroundColor === 'string' && /^#[0-9a-f]{6}$/i.test(item.style.labelBackgroundColor))
  const labelBackgroundAutomatic = appearanceNodes.every((item) => !hasExplicitLabelBackground(item))
  const patchLabelBackgroundColor = (value: string) => appearanceNodes.forEach((item) => store.actions.updateNode(item.id, {
    style: { ...item.style, labelBackgroundColor: value, labelBackgroundColorExplicit: true },
  }, true))
  const patchLabelBackgroundOpacity = (value: number) => appearanceNodes.forEach((item) => store.actions.updateNode(item.id, {
    style: {
      ...item.style,
      labelBackgroundColor: typeof item.style.labelBackgroundColor === 'string' ? item.style.labelBackgroundColor : '#000000',
      labelBackgroundColorExplicit: true,
      labelBackgroundOpacity: value,
    },
  }, true))
  const resetLabelBackground = () => appearanceNodes.forEach((item) => {
    const style = { ...item.style }
    delete style.labelBackgroundColor
    delete style.labelBackgroundColorExplicit
    delete style.labelBackgroundOpacity
    store.actions.updateNode(item.id, { style }, true)
  })
  const updateManagedTypography = (item: CanvasNode, label: CanvasNode['label'], key: 'fontSize' | 'fontFamily') => {
    const managed = item.payload.presentationLabelManaged as Record<string, unknown> | undefined
    store.actions.updateNode(item.id, {
      label,
      ...(item.payload._costruct_mcp_architecture ? { payload: {
        ...item.payload,
        presentationLabelManaged: { ...(managed || {}), [key]: managed?.[key] ?? item.label[key] },
        presentationLabelOverride: { ...(item.payload.presentationLabelOverride as Record<string, unknown> || {}), [key]: label[key] },
      } } : {}),
    }, true)
  }
  const patchFontSize = (delta: number) => appearanceNodes.forEach((item) => {
    const label = { ...item.label, fontSize: clampNodeFontSize(Number(item.label.fontSize || 16) + delta) }
    updateManagedTypography(item, label, 'fontSize')
  })
  const setFontSize = (value: unknown) => appearanceNodes.forEach((item) => {
    const label = { ...item.label, fontSize: clampNodeFontSize(value, Number(item.label.fontSize) || 16) }
    updateManagedTypography(item, label, 'fontSize')
  })
  const setFontFamily = (value: NodeFontFamily) => appearanceNodes.forEach((item) => {
    const label = { ...item.label, fontFamily: value }
    updateManagedTypography(item, label, 'fontFamily')
  })
  const resetManagedTypography = () => appearanceNodes.forEach((item) => {
    if (!item.payload.presentationLabelOverride) return
    const payload = { ...item.payload }
    const managed = payload.presentationLabelManaged && typeof payload.presentationLabelManaged === 'object'
      ? payload.presentationLabelManaged as Record<string, unknown>
      : {}
    delete payload.presentationLabelOverride
    delete payload.presentationLabelManaged
    store.actions.updateNode(item.id, { label: { ...item.label, ...managed }, payload }, true)
  })
  const weightNodes = appearanceNodes.filter(nodeSupportsCardText)
  const weightValues = weightNodes.map((item) => nodeFontWeight(item) === 'bold')
  const uniformBold = weightValues.length && weightValues.every((value) => value === weightValues[0]) ? weightValues[0] : null
  const toggleBold = () => weightNodes.forEach((item) => store.actions.updateNode(item.id, { label: { ...item.label, fontWeight: uniformBold ? 'normal' : 'bold' } }, true))
  const subtitleNodes = appearanceNodes.filter(nodeSupportsSubtitle)
  const subtitleShown = subtitleNodes.length > 0 && subtitleNodes.every((item) => Boolean(nodeSubtitle(item)))
  const subtitleSizes = subtitleNodes.map((item) => nodeSubtitleFontSize(item, clampNodeFontSize(item.label.fontSize)))
  const uniformSubtitleSize = subtitleSizes.every((value) => value === subtitleSizes[0]) ? subtitleSizes[0] : null
  const toggleSubtitle = () => subtitleNodes.forEach((item) => {
    const label = { ...item.label }
    if (subtitleShown) delete label.subtitle
    else if (!nodeSubtitle(item)) label.subtitle = 'Short description'
    store.actions.updateNode(item.id, { label }, true)
  })
  const setSubtitleText = (item: CanvasNode, value: string) => {
    const label = { ...item.label }
    if (value.trim()) label.subtitle = value
    else delete label.subtitle
    store.actions.updateNode(item.id, { label }, true)
  }
  const setSubtitleSize = (value: unknown) => subtitleNodes.forEach((item) => store.actions.updateNode(item.id, {
    label: { ...item.label, subtitleFontSize: clampSubtitleFontSize(value, clampNodeFontSize(item.label.fontSize)) },
  }, true))
  const titleBadgeNodes = appearanceNodes.filter((item) => nodeSupportsTitleBadge(item) && !isCanvasBadge(item))
  const titleBadges = titleBadgeNodes.map((item) => nodeTitleBadge(item))
  const titleBadgeShown = titleBadgeNodes.length > 0 && titleBadges.every(Boolean)
  const firstTitleBadge = titleBadges.find(Boolean) || null
  const uniformTitleBadgeShape = titleBadges.every((badge) => badge?.shape === titleBadges[0]?.shape) ? titleBadges[0]?.shape ?? null : null
  const updateTitleBadges = (patch: Parameters<typeof labelWithTitleBadge>[1]) => titleBadgeNodes.forEach((item) => {
    if (!nodeTitleBadge(item)) return
    store.actions.updateNode(item.id, { label: labelWithTitleBadge(item.label, patch) }, true)
  })
  // Adding badges to several cards numbers them in reading order: rows top to bottom, then left to right.
  const numberTitleBadges = (keepStyle: boolean) => readingOrder(titleBadgeNodes).forEach((item, index) => {
    const current = nodeTitleBadge(item)
    const badge = keepStyle && current ? { ...current, text: String(index + 1) } : defaultTitleBadge(String(index + 1), firstTitleBadge || {})
    store.actions.updateNode(item.id, { label: labelWithTitleBadge(item.label, badge) }, true)
  })
  const toggleTitleBadge = () => {
    if (titleBadgeShown) titleBadgeNodes.forEach((item) => store.actions.updateNode(item.id, { label: labelWithTitleBadge(item.label, null) }, true))
    else numberTitleBadges(true)
  }
  const borderStyleNodes = appearanceNodes.filter(nodeSupportsBorderStyle)
  const borderStyles = borderStyleNodes.map(nodeBorderStyle)
  const uniformBorderStyle = borderStyles.every((value) => value === borderStyles[0]) ? borderStyles[0] : null
  const setBorderStyle = (value: NodeBorderStyle) => borderStyleNodes.forEach((item) => {
    const style = { ...item.style }
    if (value === 'solid') delete style.borderStyle
    else style.borderStyle = value
    store.actions.updateNode(item.id, { style }, true)
  })
  const setCornerRadius = (value: NodeCornerRadius) => cornerRadiusNodes.forEach((item) => store.actions.updateNode(item.id, { style: { ...item.style, cornerRadius: value } }, true))
  const setTextAlignment = (item: CanvasNode, alignment: Partial<Pick<CanvasNode['label'], 'textAlign' | 'verticalAlign'>>) => {
    const label = { ...item.label, ...alignment }
    if (usesExternalNameplate(item)) {
      label.anchor = 'inside'
      label.offsetX = undefined
      label.offsetY = undefined
      label.rotation = undefined
    }
    store.actions.updateNode(item.id, { label }, true)
  }
  return <SelectionToolbarRoot key={[...selection.nodes, ...selection.edges].join(':')} ariaLabel="Selected node actions">
    {!multiple && node.node_type === 'timeline' && <button type="button" className="selection-toolbar__icon-button" aria-label={timelineMode === 'timeline' ? 'Show table' : 'Hide table'} data-tooltip={timelineMode === 'timeline' ? 'Show the timeline table below the chart' : 'Hide the timeline table and keep the chart'} aria-pressed={timelineMode !== 'timeline'} onClick={() => store.actions.updateNode(node.id, { payload: { ...node.payload, displayMode: timelineMode === 'timeline' ? 'both' : 'timeline' } })}><ToolbarIcon name="table" /></button>}
    {canCombineTimelines && <button className="primary" aria-label="Create combined view" data-tooltip="Create one live view from the selected timelines" onClick={() => onCreateCombinedTimelineView?.(selectedSourceTimelines)}>Combine</button>}
    {!multiple && isBpmnNode(node) && <>
      {!node.locked && !bpmnProcess?.locked && node.node_type === 'bpmnContainer' && <><button data-tooltip="Edit the BPMN process title and source" onClick={() => onEditBpmnElement?.(node.id, 'process')}>Edit process</button><button data-tooltip="Edit who the primary pool represents" onClick={() => onEditBpmnElement?.(node.id, 'pool')}>Edit primary pool</button></>}
      {!node.locked && !bpmnProcess?.locked && node.node_type !== 'bpmnContainer' && <button data-tooltip={node.node_type === 'bpmnPool' ? 'Edit who this pool represents' : "Edit this BPMN element's name and type"} onClick={() => onEditBpmnElement?.(node.id, node.node_type === 'bpmnPool' ? 'pool' : 'element')}>{node.node_type === 'bpmnPool' ? 'Edit pool' : 'Edit BPMN element'}</button>}
      {['bpmnContainer', 'bpmnPool', 'bpmnLane', 'bpmnSubProcess'].includes(node.node_type) && <button type="button" className="selection-toolbar__icon-button" aria-label="Add content" data-tooltip="Add a BPMN element inside this container" onClick={() => onAddBpmnContent?.(node.id)}><svg className="selection-toolbar__tool-icon" aria-hidden="true" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14" /></svg></button>}
      {bpmnProcess && <BpmnToolsMenu key={node.id} store={store} node={node} process={bpmnProcess} onAutoLayout={['bpmnContainer', 'bpmnPool'].includes(node.node_type) ? () => onAutoLayoutBpmn?.(node.id) : undefined} onRepairSpacing={() => onRepairBpmnSpacing?.(bpmnProcess.id)} onValidate={() => onValidateBpmn?.(bpmnProcess.id)} />}
      {bpmnProcess && <><button type="button" className="selection-toolbar__icon-button" aria-label="Governance controls" data-tooltip="Governance controls" onClick={() => onOpenBpmnControls?.(bpmnProcess.id, node.id)}><svg className="selection-toolbar__tool-icon" aria-hidden="true" viewBox="0 0 24 24"><path d="m12 3 8 3v6c0 5-8 9-8 9s-8-4-8-9V6l8-3Z" /><path d="m8.5 12 2.5 2.5 4.5-5" /></svg></button><BpmnExportMenu processId={bpmnProcess.id} onExportBpmn={onExportBpmn} onExportBpmnPdf={onExportBpmnPdf} /></>}
    </>}
    {!multiple && orgChart && <><button type="button" className="selection-toolbar__icon-button" aria-label={isOrgChartRole(node) ? 'Add direct report' : 'Add role'} data-tooltip={isOrgChartRole(node) ? 'Add a direct report' : 'Add a role'} onClick={() => onAddOrgChartRole?.(node.id)}><ToolbarIcon name="add" /></button><ToolbarMenu label="Organisation chart tools" icon="tools"><button type="button" role="menuitem" onClick={() => onAutoLayoutOrgChart?.(orgChart.id)}>Auto layout chart</button></ToolbarMenu></>}
    {dbmlDatabase && <>
      {!multiple && <button data-tooltip={node.node_type === 'dbmlTable' ? 'Open this table in the DBML editor' : 'Open this database in the DBML editor'} onClick={() => onOpenDbml?.(dbmlDatabase.id, node.node_type === 'dbmlTable' ? node.id : undefined)}>{node.node_type === 'dbmlTable' ? 'Open table' : 'Open DBML'}</button>}
      {!multiple && <button data-tooltip={dbmlRelationshipsHidden ? 'Show database relationship lines · saved to your account' : 'Hide database relationship lines · saved to your account'} aria-pressed={!dbmlRelationshipsHidden} onClick={() => {
        store.$dbmlRelationshipsVisible.set(dbmlRelationshipsHidden)
        store.$status.set(`${dbmlRelationshipsHidden ? 'Showing' : 'Hidden'} database relationships`)
      }}>{dbmlRelationshipsHidden ? 'Show relationships' : 'Hide relationships'}</button>}
      {canCreateDbmlGroup && <button className="primary" data-tooltip="Group the selected database tables" onClick={() => onCreateDbmlGroup?.(selectedDbmlTables)}>Create table group</button>}
      {!multiple && node.node_type === 'dbmlTableGroup' && <><button data-tooltip={collapsedDbmlGroupIds.has(node.id) ? 'Show the tables inside this group' : 'Hide the tables inside this group'} onClick={() => onToggleDbmlGroup?.(node)}>{collapsedDbmlGroupIds.has(node.id) ? 'Expand group' : 'Collapse group'}</button><button data-tooltip="Edit this table group" onClick={() => onEditDbmlGroup?.(node)}>Edit group</button><button data-tooltip="Remove this group but keep its tables" onClick={() => onDissolveDbmlGroup?.(node)}>Dissolve group</button></>}
      {!multiple && node.node_type === 'dbmlTable' && <>
        <DbmlRelationshipMenu database={dbmlDatabase} table={node} store={store} onFocus={onFocusDbmlTable} onExplore={onIsolateDbmlTable} />
        <DbmlTableMenu database={dbmlDatabase} table={node} store={store} onOpenDbml={onOpenDbml} onOpenSharedStructure={onOpenSharedStructure} />
        <DbmlCombinedLayoutMenu database={dbmlDatabase} store={store} onLayout={onAutoLayoutDbml} />
        <DbmlMoreMenu table={node} store={store} grouped={store.doc.board.nodes[node.parent_node_id || '']?.node_type === 'dbmlTableGroup'} locked={locked} onRemoveFromGroup={onRemoveDbmlTableFromGroup} onViewProjectRelationships={onViewRelationships} onEditContentLinks={onEditContentLinks} />
      </>}
      {!multiple && node.node_type !== 'dbmlTable' && <DbmlViewMenu database={dbmlDatabase} store={store} />}
      {node.node_type !== 'dbmlTable' && <DbmlLayoutMenu database={dbmlDatabase} onLayout={onAutoLayoutDbml} />}
      {!multiple && node.node_type !== 'dbmlTable' && !['dependency', 'force', 'centrality'].includes(dbmlDatabaseLayoutMode(dbmlDatabase)) && <DbmlOrderMenu database={dbmlDatabase} store={store} />}
    </>}
    {appearanceNode && <>
      {!multiple && appearanceNode.node_type === 'image' && !appearanceNode.locked && <button type="button" className="selection-toolbar__icon-button" aria-label="Crop" data-tooltip="Crop this image" onClick={() => onCropImage?.(appearanceNode)}><ToolbarIcon name="crop" /></button>}
      <NodeColorPicker label={inkSelection ? "Ink" : "Fill"} tooltip={inkSelection ? "Change the selected ink colour and opacity" : "Change the selected node fill color and opacity"} triggerVariant={inkSelection ? "border" : "fill"} color={inkSelection ? appearanceNode.style.stroke : appearanceFill} colorFallback={inkSelection ? "#2563eb" : "#172033"} opacity={inkSelection ? appearanceNode.style.strokeOpacity : appearanceFillOpacity} opacityFallback={inkSelection ? 1 : defaultNodeFillOpacity(appearanceNode)} disabled={appearanceLocked} projectPresets={projectColourPresets} onAddProjectPreset={onAddProjectColourPreset} onColorChange={(value) => patchStyle(inkSelection ? 'stroke' : 'fill', value)} onOpacityChange={(value) => patchStyle(inkSelection ? 'strokeOpacity' : 'fillOpacity', value)} />
      {!inkSelection && <NodeColorPicker label="Text" tooltip="Change the selected node text appearance" triggerVariant="text" color={appearanceNode.style.textColor} colorFallback="#e2e8f0" opacity={appearanceNode.style.textOpacity} opacityFallback={1} disabled={appearanceLocked} fontSize={uniformFontSize} fontFamily={uniformFontFamily} onFontSizeChange={setFontSize} onFontSizeStep={patchFontSize} onFontFamilyChange={setFontFamily} canDecreaseFontSize={fontSizes.some((value) => value > MIN_NODE_FONT_SIZE)} canIncreaseFontSize={fontSizes.some((value) => value < MAX_NODE_FONT_SIZE)} projectPresets={projectColourPresets} onAddProjectPreset={onAddProjectColourPreset} onColorChange={(value) => appearanceNodes.forEach((item) => store.actions.updateNode(item.id, { style: { ...item.style, textColor: value, textColorExplicit: true } }, true))} onOpacityChange={(value) => patchStyle('textOpacity', value)} labelBackgroundColor={appearanceNode.style.labelBackgroundColor} labelBackgroundOpacity={appearanceNode.style.labelBackgroundOpacity} labelBackgroundAutomatic={labelBackgroundAutomatic} onLabelBackgroundColorChange={patchLabelBackgroundColor} onLabelBackgroundOpacityChange={patchLabelBackgroundOpacity} onLabelBackgroundReset={resetLabelBackground}>
      {!!wrapNodes.length && <button type="button" data-tooltip={uniformWrapText === true ? 'Keep the selected rectangle label on one line' : 'Wrap the selected rectangle label within 90% of its width'} aria-pressed={uniformWrapText ?? 'mixed'} disabled={wrapNodes.every((item) => item.locked)} onClick={() => {
        const wrapText = uniformWrapText !== true
        wrapNodes.forEach((item) => store.actions.updateNode(item.id, { label: { ...item.label, wrapText } }, true))
      }}>Wrap text</button>}
      {!!weightNodes.length && <button type="button" className="selection-toolbar__bold-toggle" aria-label="Bold title" data-tooltip={uniformBold ? 'Use regular weight for the title' : 'Make the title bold'} aria-pressed={uniformBold ?? 'mixed'} disabled={appearanceLocked} onClick={toggleBold}><strong aria-hidden="true">B</strong> Bold title</button>}
      {!!subtitleNodes.length && <div className="selection-toolbar__subtitle" role="group" aria-label="Subtitle">
        <div className="selection-toolbar__subtitle-header">
          <span>Subtitle</span>
          <button type="button" aria-pressed={subtitleShown} aria-label={subtitleShown ? 'Remove subtitle' : 'Add subtitle'} data-tooltip={subtitleShown ? 'Remove the subtitle from the selected items' : 'Add a smaller description under the title'} disabled={appearanceLocked} onClick={toggleSubtitle}>{subtitleShown ? 'Remove' : 'Add'}</button>
        </div>
        {subtitleNodes.length === 1 && subtitleShown && <textarea aria-label="Subtitle text" rows={3} maxLength={400} defaultValue={subtitleNodes[0].label.subtitle || ''} key={`subtitle:${subtitleNodes[0].id}:${subtitleNodes[0].revision}`} disabled={appearanceLocked} onKeyDown={(event) => event.stopPropagation()} onBlur={(event) => { if (event.target.value !== (subtitleNodes[0].label.subtitle || '')) setSubtitleText(subtitleNodes[0], event.target.value) }} />}
        {subtitleShown && <label data-tooltip="Subtitle text size in pixels">Size<input aria-label="Subtitle text size in pixels" type="number" min="9" max="200" key={`subtitle-size:${uniformSubtitleSize ?? 'mixed'}:${store.$revision.get()}`} defaultValue={uniformSubtitleSize ?? ''} placeholder={uniformSubtitleSize == null ? '—' : undefined} disabled={appearanceLocked} onKeyDown={(event) => event.stopPropagation()} onBlur={(event) => { if (event.target.value.trim()) setSubtitleSize(event.target.value) }} /><span>px</span></label>}
      </div>}
      {!!titleBadgeNodes.length && <div className="selection-toolbar__subtitle selection-toolbar__title-badge" role="group" aria-label="Title badge">
        <div className="selection-toolbar__subtitle-header">
          <span>Title badge</span>
          <button type="button" aria-pressed={titleBadgeShown} aria-label={titleBadgeShown ? 'Remove title badge' : 'Add title badge'} data-tooltip={titleBadgeShown ? 'Remove the badge from the title line' : titleBadgeNodes.length > 1 ? 'Add a numbered badge to each selected card, in reading order' : 'Add a number or tag badge beside the title'} disabled={appearanceLocked} onClick={toggleTitleBadge}>{titleBadgeShown ? 'Remove' : 'Add'}</button>
        </div>
        {titleBadgeNodes.length === 1 && titleBadgeShown && firstTitleBadge && <label data-tooltip="Text shown in the badge, such as a number or a short tag">Text<input className="selection-toolbar__title-badge-text" aria-label="Title badge text" type="text" maxLength={MAX_TITLE_BADGE_LENGTH} key={`title-badge:${titleBadgeNodes[0].id}:${titleBadgeNodes[0].revision}`} defaultValue={firstTitleBadge.text} disabled={appearanceLocked} onKeyDown={(event) => { event.stopPropagation(); if (event.key === 'Enter') event.currentTarget.blur() }} onBlur={(event) => {
          const value = event.target.value.trim()
          if (value === firstTitleBadge.text) return
          store.actions.updateNode(titleBadgeNodes[0].id, { label: labelWithTitleBadge(titleBadgeNodes[0].label, value ? { text: value } : null) }, true)
        }} /></label>}
        {titleBadgeShown && <div className="selection-toolbar__title-badge-shapes" role="group" aria-label="Title badge type">
          {TITLE_BADGE_SHAPES.map((shape: CanvasTitleBadgeShape) => <button key={shape} type="button" aria-pressed={uniformTitleBadgeShape === shape} data-tooltip={shape === 'pill' ? 'A wide tag for short words, such as SECTION 1' : `A ${shape} badge for numbers`} disabled={appearanceLocked} onClick={() => updateTitleBadges({ shape })}>{TITLE_BADGE_SHAPE_LABELS[shape]}</button>)}
        </div>}
        {titleBadgeShown && <div className="selection-toolbar__title-badge-colours">
          <label data-tooltip="Badge background colour">Badge<input aria-label="Title badge colour" type="color" key={`title-badge-fill:${firstTitleBadge?.fill}:${store.$revision.get()}`} defaultValue={firstTitleBadge?.fill || DEFAULT_TITLE_BADGE_FILL} disabled={appearanceLocked} onChange={(event) => updateTitleBadges({ fill: event.target.value })} /></label>
          <label data-tooltip="Badge text colour">Text<input aria-label="Title badge text colour" type="color" key={`title-badge-text:${firstTitleBadge?.textColor}:${store.$revision.get()}`} defaultValue={firstTitleBadge?.textColor || DEFAULT_TITLE_BADGE_TEXT_COLOR} disabled={appearanceLocked} onChange={(event) => updateTitleBadges({ textColor: event.target.value })} /></label>
        </div>}
        {titleBadgeShown && titleBadgeNodes.length > 1 && <button type="button" data-tooltip="Number the selected cards 1, 2, 3… in reading order" disabled={appearanceLocked} onClick={() => numberTitleBadges(true)}>Renumber in reading order</button>}
      </div>}
      {appearanceNodes.some((item) => Boolean(item.payload.presentationLabelOverride)) && <button type="button" data-tooltip="Restore the managed typography" onClick={resetManagedTypography}>Reset typography</button>}
      </NodeColorPicker>}
      {!inkSelection && <NodeColorPicker label="Border" tooltip="Change the selected node border color and opacity" triggerVariant="border" color={appearanceStroke} colorFallback="#64748b" opacity={appearanceNode.style.strokeOpacity} opacityFallback={defaultNodeStrokeOpacity(appearanceNode)} disabled={appearanceLocked} projectPresets={projectColourPresets} onAddProjectPreset={onAddProjectColourPreset} onColorChange={(value) => patchStyle('stroke', value)} onOpacityChange={(value) => patchStyle('strokeOpacity', value)}>
      {!!cornerRadiusNodes.length && <div className="selection-toolbar__corner-radius" role="group" aria-label="Corner radius">
        <button type="button" data-tooltip="Use square corners" aria-label="Square corners" aria-pressed={uniformCornerRadius === 0} disabled={cornerRadiusLocked} onClick={() => setCornerRadius(0)}><CornerRadiusIcon kind="square" /></button>
        <button type="button" data-tooltip="Use gently curved corners" aria-label="Curved corners" aria-pressed={uniformCornerRadius === CURVED_NODE_CORNER_RADIUS} disabled={cornerRadiusLocked} onClick={() => setCornerRadius(CURVED_NODE_CORNER_RADIUS)}><CornerRadiusIcon kind="curved" /></button>
        <button type="button" data-tooltip="Use a pill or badge radius" aria-label="Pill corners" aria-pressed={uniformCornerRadius === 'pill'} disabled={cornerRadiusLocked} onClick={() => setCornerRadius('pill')}><CornerRadiusIcon kind="pill" /></button>
        <input data-tooltip="Set a custom corner radius in pixels" key={`radius:${uniformCornerRadius ?? 'mixed'}:${store.$revision.get()}`} aria-label="Custom corner radius in pixels" type="number" min={MIN_NODE_CORNER_RADIUS} max={MAX_NODE_CORNER_RADIUS} step="1" defaultValue={typeof uniformCornerRadius === 'number' ? uniformCornerRadius : ''} placeholder={uniformCornerRadius == null || uniformCornerRadius === 'pill' ? '—' : undefined} disabled={cornerRadiusLocked} onBlur={(event) => {
          if (!event.target.value.trim()) return
          const value = normalizeNodeCornerRadius(event.target.value, 0)
          if (typeof value === 'number') setCornerRadius(value)
        }} />
        <span>px</span>
      </div>}
      {!!borderStyleNodes.length && <div className="selection-toolbar__border-style" role="group" aria-label="Border line">
        {(['solid', 'dashed', 'dotted'] as const).map((kind) => <button key={kind} type="button" aria-label={`${kind[0].toUpperCase()}${kind.slice(1)} border`} data-tooltip={`Use a ${kind} border`} aria-pressed={uniformBorderStyle === kind} disabled={borderStyleNodes.every((item) => item.locked)} onClick={() => setBorderStyle(kind)}><BorderLineIcon kind={kind} /></button>)}
      </div>}
      </NodeColorPicker>}
      {inkSelection && <><label data-tooltip="Change the selected ink thickness">Thickness<input aria-label="Selected ink thickness" type="range" min="1" max="96" value={Number(appearanceNode.style.strokeWidth || 4)} disabled={appearanceLocked} onChange={(event) => patchStyle('strokeWidth', Number(event.target.value))} /></label><button type="button" disabled={appearanceLocked || appearanceNodes.every((item) => item.payload.ink && (item.payload.ink as { geometry?: string }).geometry !== 'freehand')} onClick={cleanSelectedInk}>Clean up</button></>}
      {!!alignmentNodes.length && <TextAlignmentMenu disabled={alignmentNodes.every((item) => item.locked)} horizontal={uniformHorizontalAlignment} vertical={uniformVerticalAlignment} onHorizontalChange={(value) => alignmentNodes.forEach((item) => setTextAlignment(item, { textAlign: value }))} onVerticalChange={(value) => alignmentNodes.forEach((item) => setTextAlignment(item, { verticalAlign: value }))} />}
      {!multiple && !appearanceNode.locked && !isCanvasBadge(appearanceNode) && <PresentationStatusMenu node={appearanceNode} store={store} openRequest={presentationStatusEditorNodeId === appearanceNode.id} onClose={onPresentationStatusEditorClose} />}
    </>}
    {multipleNodes && (isDbmlNode(node)
      ? <button type="button" aria-label="Layout" data-tooltip="Automatically arrange selected nodes" onClick={() => store.actions.autoLayoutSelection()}>Layout</button>
      : <ArrangeMenu store={store} />)}
    {!multiple && !node.locked && <TreeActions store={store} node={node} onAddItems={onAddItems} onOpenLinkedItem={onOpenLinkedItem} onRefreshLinkedItems={onRefreshLinkedItems} />}
    {!multiple && <FoldMenu store={store} node={node} />}
    {!isDbmlNode(node) && !multiple && node.node_type !== 'dbmlTable' && onViewRelationships && isSemanticCanvasItem(node) && <button type="button" className="selection-toolbar__icon-button" aria-label="View project relationships" data-tooltip="View project relationships" onClick={() => onViewRelationships(node.id)}><ToolbarIcon name="relationships" /></button>}
    {!isDbmlNode(node) && !multiple && node.node_type !== 'dbmlTable' && onEditContentLinks && <button type="button" className="selection-toolbar__icon-button" aria-label="Links" data-tooltip="Manage links to boards, processes and web pages" onClick={() => onEditContentLinks(node)}><ToolbarIcon name="link" /></button>}
    {!isDbmlNode(node) && <ToolbarMenu label="More node actions">
    {visualGroup && <button type="button" role="menuitem" data-tooltip={visualGroup.label.text?.trim() ? 'Rename this visual group' : 'Give this visual group a name'} onClick={() => onNameVisualGroup?.(visualGroup)}>{visualGroup.label.text?.trim() ? 'Rename group' : 'Name group'}</button>}
      <span className="selection-toolbar__menu-label">Layering</span>
      <button type="button" role="menuitem" onClick={() => store.actions.moveSelectionOrder('front')}>Bring to front</button>
      <button type="button" role="menuitem" onClick={() => store.actions.moveSelectionOrder('forward')}>Bring forward</button>
      <button type="button" role="menuitem" onClick={() => store.actions.moveSelectionOrder('backward')}>Send backward</button>
      <button type="button" role="menuitem" onClick={() => store.actions.moveSelectionOrder('back')}>Send to back</button>
      <span className="selection-toolbar__menu-label">Move to layer</span>
      {Array.from({ length: canvasLayerCount(store.doc.board) }, (_, index) => index).reverse().map((index) => <button key={index} type="button" role="menuitemradio" aria-checked={nodes.every((item) => item.layer_index === index) && edges.every((item) => canvasEdgeLayer(store.doc.board, item) === index)} onClick={() => store.actions.assignSelectionToLayer(index)}>{canvasLayer(store.doc.board, index).name}</button>)}
      <div role="separator" />
    {canUngroupSelection && <button type="button" role="menuitem" data-tooltip={detachableBoundaryEvent ? 'Convert this boundary event to a freely movable intermediate event' : node.parent_node_id && parentNode?.payload.visualGroup !== true ? 'Detach this node from its parent container' : 'Remove the selected node from its group'} onClick={() => store.actions.ungroupSelection()}>{detachableBoundaryEvent ? 'Detach event' : node.parent_node_id && parentNode?.payload.visualGroup !== true ? 'Detach from parent' : 'Ungroup'}</button>}
      <button type="button" role="menuitem" data-tooltip={locked ? 'Unlock the selected nodes' : 'Lock the selected nodes in place'} aria-label={locked ? 'Unlock selected nodes' : 'Lock selected nodes'} onClick={() => store.actions.setSelectionLocked(!locked)}>{locked ? 'Unlock' : 'Lock'}</button>
    {!protectsManagedDbmlSelection && (!isDbmlNode(node) || node.node_type === 'dbmlDatabase' || multiple) && <button type="button" role="menuitem" className="danger" data-tooltip={multiple ? `Delete the ${selectedObjectCount} selected objects` : node.node_type === 'bpmnPool' ? 'Delete this pool and choose what happens to its contents' : node.node_type === 'combinedTimelineView' ? 'Delete this combined timeline view' : 'Delete the selected node'} onClick={() => node.node_type === 'bpmnPool' && !multiple ? onDeleteBpmnPool?.(node.id) : store.actions.deleteSelection()}>{multiple ? `Delete ${selectedObjectCount}` : node.node_type === 'bpmnPool' ? 'Delete pool' : node.node_type === 'combinedTimelineView' ? 'Delete view' : 'Delete'}</button>}
    </ToolbarMenu>}
    {isDbmlNode(node) && <>
    {!multiple && node.node_type !== 'dbmlTable' && onViewRelationships && isSemanticCanvasItem(node) && <button data-tooltip="View semantic project links connected to this node" onClick={() => onViewRelationships(node.id)}>View project relationships…</button>}
    {!multiple && node.node_type !== 'dbmlTable' && onEditContentLinks && <button data-tooltip="Link this element to another board, process, or web page" onClick={() => onEditContentLinks(node)}>Links</button>}
    {node.node_type !== 'dbmlTable' && <button className="selection-toolbar__icon-button" data-tooltip={locked ? 'Unlock the selected nodes' : 'Lock the selected nodes in place'} aria-label={locked ? 'Unlock selected nodes' : 'Lock selected nodes'} onClick={() => store.actions.setSelectionLocked(!locked)}><LockIcon locked={locked} /></button>}
    {!protectsManagedDbmlSelection && (!isDbmlNode(node) || node.node_type === 'dbmlDatabase' || multiple) && <button className="danger" data-tooltip={multiple ? `Delete the ${selectedObjectCount} selected objects` : node.node_type === 'bpmnPool' ? 'Delete this pool and choose what happens to its contents' : node.node_type === 'combinedTimelineView' ? 'Delete this combined timeline view' : 'Delete the selected node'} onClick={() => node.node_type === 'bpmnPool' && !multiple ? onDeleteBpmnPool?.(node.id) : store.actions.deleteSelection()}>{multiple ? `Delete ${selectedObjectCount}` : node.node_type === 'bpmnPool' ? 'Delete pool' : node.node_type === 'combinedTimelineView' ? 'Delete view' : 'Delete'}</button>}
    </>}
  </SelectionToolbarRoot>
}
