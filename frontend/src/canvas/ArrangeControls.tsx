import { useState } from 'react'
import { useStore } from '@nanostores/react'
import type { CanvasNode } from '../types'
import type { CanvasStore } from './engine/store'
import { ToolbarMenu } from './ToolbarMenu'
import { canGrowTree, linkedItemId, treeEdges, treeParent } from './treeLayout'
import { clickFoldsCard, isTreeNodeFolded, nodeStartsFolded } from './treeFolding'

const TREE_PREFERENCE_KEY = 'costruct.tree.stackLeaves'

function readStackLeaves() {
  try { return localStorage.getItem(TREE_PREFERENCE_KEY) !== 'false' } catch { return true }
}

function writeStackLeaves(value: boolean) {
  try { localStorage.setItem(TREE_PREFERENCE_KEY, String(value)) } catch { /* storage unavailable */ }
}

function TreeIcon({ kind }: { kind: 'child' | 'sibling' | 'tidy' | 'items' | 'item' | 'refresh' }) {
  return <svg className="selection-toolbar__tool-icon" aria-hidden="true" viewBox="0 0 24 24">
    {kind === 'child' && <><rect x="7" y="2.5" width="10" height="6" rx="1.5" /><path d="M12 8.5v5" /><rect x="7" y="13.5" width="10" height="6" rx="1.5" strokeDasharray="2.5 2" /></>}
    {kind === 'sibling' && <><rect x="2.5" y="7" width="8" height="10" rx="1.5" /><path d="M10.5 12h3" /><rect x="13.5" y="7" width="8" height="10" rx="1.5" strokeDasharray="2.5 2" /></>}
    {kind === 'items' && <><rect x="3" y="3" width="8" height="6" rx="1.2" /><path d="M7 9v9h4M7 14h4" /><rect x="11" y="11" width="10" height="5" rx="1.2" /><rect x="11" y="17" width="10" height="5" rx="1.2" strokeDasharray="2 2" /></>}
    {kind === 'item' && <><path d="M12 3 21 8v8l-9 5-9-5V8l9-5Z" /><path d="m3 8 9 5 9-5M12 13v8" /></>}
    {kind === 'refresh' && <><path d="M20 11a8 8 0 0 0-14.6-4.5M4 4v4h4M4 13a8 8 0 0 0 14.6 4.5M20 20v-4h-4" /></>}
    {kind === 'tidy' && <><rect x="8.5" y="2.5" width="7" height="5" rx="1" /><path d="M12 7.5v3M5.5 10.5h13M5.5 10.5v3M18.5 10.5v3" /><rect x="2.5" y="13.5" width="6" height="5" rx="1" /><rect x="15.5" y="13.5" width="6" height="5" rx="1" /></>}
  </svg>
}

/** Add child / Add sibling / Tidy tree for a single selected card. */
export function TreeActions({ store, node, onAddItems, onOpenLinkedItem, onRefreshLinkedItems }: {
  store: CanvasStore
  node: CanvasNode
  onAddItems?: (node: CanvasNode) => void
  onOpenLinkedItem?: (itemId: string, nodeId: string) => void
  onRefreshLinkedItems?: () => void
}) {
  if (!canGrowTree(node)) return null
  const itemId = linkedItemId(node)
  const board = store.doc.board
  const inTree = Boolean(treeParent(board, node.id)) || Object.values(board.edges).some((edge) => edge.source_node_id === node.id && edge.target_node_id && board.nodes[edge.target_node_id])
  return <>
    <button type="button" className="selection-toolbar__icon-button" aria-label="Add child" aria-keyshortcuts="Tab" data-tooltip="Add a connected card below this one (Tab)" onClick={() => store.actions.addTreeChild(node.id)}><TreeIcon kind="child" /></button>
    <button type="button" className="selection-toolbar__icon-button" aria-label="Add sibling" aria-keyshortcuts="Shift+Tab" data-tooltip="Add a card beside this one, under the same parent (Shift+Tab)" onClick={() => store.actions.addTreeSibling(node.id)}><TreeIcon kind="sibling" /></button>
    {onAddItems && <button type="button" className="selection-toolbar__icon-button" aria-label="Add items" data-tooltip="Add items from the model explorer as cards under this one" onClick={() => onAddItems(node)}><TreeIcon kind="items" /></button>}
    {itemId && onOpenLinkedItem && <button type="button" className="selection-toolbar__icon-button" aria-label="Open item" data-tooltip="Open the item this card stands for" onClick={() => onOpenLinkedItem(itemId, node.id)}><TreeIcon kind="item" /></button>}
    {itemId && onRefreshLinkedItems && <button type="button" className="selection-toolbar__icon-button" aria-label="Update names from items" data-tooltip="Bring every linked card on this board up to date with its item’s name" onClick={onRefreshLinkedItems}><TreeIcon kind="refresh" /></button>}
    {inTree && <button type="button" className="selection-toolbar__icon-button" aria-label="Tidy tree" data-tooltip="Arrange this whole tree neatly, top-down" onClick={() => store.actions.arrangeSelectionAsTree({ stackLeaves: readStackLeaves() })}><TreeIcon kind="tidy" /></button>}
  </>
}

/** Arrange ▾ for several selected items: auto, tidy tree, or a grid. */
export function ArrangeMenu({ store }: { store: CanvasStore }) {
  const [stackLeaves, setStackLeaves] = useState(readStackLeaves)
  const [columns, setColumns] = useState(3)
  const [gap, setGap] = useState(16)
  const [equalSize, setEqualSize] = useState(false)
  return <ToolbarMenu label="Arrange" icon="layout" role="dialog" tooltip="Arrange the selected items" panelLabel="Arrange selected items">
    {(close) => <div className="selection-toolbar__arrange">
      <button type="button" onClick={() => { store.actions.autoLayoutSelection(); close() }}>Auto arrange</button>
      <div className="selection-toolbar__arrange-section">
        <button type="button" onClick={() => { store.actions.arrangeSelectionAsTree({ stackLeaves }); close() }}>Tidy tree</button>
        <label className="selection-toolbar__arrange-check"><input type="checkbox" checked={stackLeaves} onChange={(event) => { setStackLeaves(event.target.checked); writeStackLeaves(event.target.checked) }} />List end items under their parent</label>
      </div>
      <form className="selection-toolbar__arrange-section" onSubmit={(event) => { event.preventDefault(); store.actions.arrangeSelectionAsGrid({ columns, gap, equalSize }); close() }}>
        <strong>Grid</strong>
        <div className="selection-toolbar__arrange-fields">
          <label>Columns<input aria-label="Grid columns" type="number" min="1" max="24" value={columns} onKeyDown={(event) => event.stopPropagation()} onChange={(event) => setColumns(Math.max(1, Math.min(24, Number(event.target.value) || 1)))} /></label>
          <label>Gap<input aria-label="Grid gap in pixels" type="number" min="0" max="400" value={gap} onKeyDown={(event) => event.stopPropagation()} onChange={(event) => setGap(Math.max(0, Math.min(400, Number(event.target.value) || 0)))} /><span>px</span></label>
        </div>
        <label className="selection-toolbar__arrange-check"><input type="checkbox" checked={equalSize} onChange={(event) => setEqualSize(event.target.checked)} />Make sizes equal</label>
        <button type="submit" className="primary">Arrange in grid</button>
      </form>
    </div>}
  </ToolbarMenu>
}

/** Fold ▾ for a card with children: this viewer's folds, plus the board defaults editors set. */
export function FoldMenu({ store, node }: { store: CanvasStore; node: CanvasNode }) {
  useStore(store.$treeFolds)
  useStore(store.$revision)
  const children = new Set(treeEdges(store.doc.board, true).children.get(node.id) || [])
  if (!children.size) return null
  const folded = isTreeNodeFolded(node, store.treeFolds())
  const setPayload = (key: string, value: boolean | undefined) => {
    const payload = { ...node.payload }
    if (value === undefined) delete payload[key]
    else payload[key] = value
    store.actions.updateNode(node.id, { payload }, true)
  }
  return <ToolbarMenu label="Fold" role="dialog" tooltip={`${children.size} item${children.size === 1 ? '' : 's'} below this card`} panelLabel="Fold options" iconContent={<span className="selection-toolbar__fold-trigger">{children.size} {folded ? '▸' : '▾'}</span>}>
    {(close) => <div className="selection-toolbar__arrange">
      <button type="button" onClick={() => { store.actions.toggleTreeFold(node.id); close() }}>{folded ? `Show ${children.size} below` : `Hide ${children.size} below`}</button>
      <button type="button" onClick={() => { store.actions.setTreeBranchFolded(node.id, true); close() }}>Fold this whole branch</button>
      <button type="button" onClick={() => { store.actions.setTreeBranchFolded(node.id, false); close() }}>Unfold this whole branch</button>
      <button type="button" onClick={() => { store.actions.unfoldAllTrees(); close() }}>Unfold everything on this board</button>
      <div className="selection-toolbar__arrange-section">
        <strong>For everyone</strong>
        <label className="selection-toolbar__arrange-check"><input type="checkbox" checked={nodeStartsFolded(node)} disabled={node.locked} onChange={(event) => setPayload('treeStartsFolded', event.target.checked || undefined)} />Starts folded</label>
        <label className="selection-toolbar__arrange-check"><input type="checkbox" checked={clickFoldsCard(store.doc.board, node)} disabled={node.locked} onChange={(event) => setPayload('treeClickToFold', event.target.checked)} />Click card to fold</label>
        <small className="selection-toolbar__arrange-note">Opening and closing branches only changes your view. These two settings are saved with the board.</small>
      </div>
    </div>}
  </ToolbarMenu>
}
