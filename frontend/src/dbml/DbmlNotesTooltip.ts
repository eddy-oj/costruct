import tooltipStyles from './DbmlNotesTooltip.css?inline'
import type { BoardDocument, CanvasEdge, CanvasNode } from '../types'
import { dbmlRelationshipTooltipDetails } from './neighborhood'
import type { GovernanceBadgePresentation } from './governancePresentation'
import type { Container, FederatedPointerEvent } from 'pixi.js'

const TOOLTIP_STYLE_ATTRIBUTE = 'data-dbml-notes-tooltip-styles'

function installTooltipStyles(host: HTMLElement) {
  const root = host.getRootNode()
  if (!(root instanceof Document || root instanceof ShadowRoot) || root.querySelector(`style[${TOOLTIP_STYLE_ATTRIBUTE}]`)) return
  const style = document.createElement('style')
  style.setAttribute(TOOLTIP_STYLE_ATTRIBUTE, '')
  style.textContent = tooltipStyles
  ;(root instanceof Document ? root.head : root).appendChild(style)
}

export interface DbmlNotesTooltipTarget {
  id: string
  title: string
  text: string
  x: number
  y: number
  badges?: GovernanceBadgePresentation[]
}

/** A host-local, scrollable tooltip; the exit grace period bridges the icon/popup gap. */
export class DbmlNotesTooltip {
  readonly element: HTMLDivElement
  private readonly relationshipElement: HTMLDivElement
  private focusTableId: string | null = null
  private showTimer: ReturnType<typeof setTimeout> | undefined
  private hideTimer: ReturnType<typeof setTimeout> | undefined
  private target: DbmlNotesTooltipTarget | null = null
  private readonly escape = (event: KeyboardEvent) => { if (event.key === 'Escape') this.clear() }
  private readonly manipulate = (event: Event) => {
    if (!this.element.contains(event.target as Node)) this.clear()
  }

  constructor(private readonly host: HTMLElement, private readonly render: () => void = () => undefined) {
    installTooltipStyles(host)
    this.element = document.createElement('div')
    this.element.className = 'canvas-dbml-notes-tooltip'
    this.element.setAttribute('role', 'tooltip')
    this.element.tabIndex = 0
    this.element.hidden = true
    host.appendChild(this.element)
    this.relationshipElement = document.createElement('div')
    this.relationshipElement.className = 'canvas-dbml-relationship-tooltip'
    this.relationshipElement.setAttribute('role', 'tooltip')
    this.relationshipElement.hidden = true
    host.appendChild(this.relationshipElement)
    this.element.addEventListener('pointerenter', () => this.keepOpen())
    this.element.addEventListener('pointerleave', () => this.leave())
    this.element.addEventListener('focus', () => this.keepOpen())
    this.element.addEventListener('blur', () => this.leave())
    this.element.addEventListener('wheel', (event) => event.stopPropagation())
    this.element.addEventListener('pointerdown', (event) => event.stopPropagation())
    host.addEventListener('pointerdown', this.manipulate, true)
    host.addEventListener('wheel', this.manipulate, true)
    document.addEventListener('keydown', this.escape, true)
  }

  hover(target: DbmlNotesTooltipTarget) {
    this.keepOpen()
    if (this.target?.id === target.id && this.target.title === target.title && this.target.text === target.text && JSON.stringify(this.target.badges) === JSON.stringify(target.badges)) {
      if (this.element.hidden) this.target = target
      return
    }
    this.clear()
    this.target = target
    this.showTimer = setTimeout(() => {
      this.showTimer = undefined
      if (!this.target || !this.host.isConnected) return
      const anchor = this.target
      const heading = document.createElement('strong')
      heading.className = 'canvas-dbml-notes-tooltip__heading'
      heading.textContent = anchor.title
      const badges = document.createElement('div')
      badges.className = 'canvas-dbml-notes-tooltip__badges'
      for (const badge of anchor.badges || []) {
        const item = document.createElement('span')
        item.className = 'canvas-dbml-notes-tooltip__badge'
        const icon = document.createElementNS('http://www.w3.org/2000/svg', 'svg')
        icon.classList.add('canvas-dbml-notes-tooltip__icon')
        icon.setAttribute('viewBox', '0 0 24 24')
        icon.setAttribute('aria-hidden', 'true')
        icon.style.color = badge.color
        const path = document.createElementNS('http://www.w3.org/2000/svg', 'path')
        path.setAttribute('d', badge.iconPath)
        icon.appendChild(path)
        item.append(icon, document.createTextNode(badge.label))
        badges.appendChild(item)
      }
      const body = document.createElement('span')
      body.className = 'canvas-dbml-notes-tooltip__body'
      body.textContent = anchor.text
      this.element.replaceChildren(heading, badges, body)
      this.element.dataset.targetId = anchor.id
      this.element.hidden = false
      this.element.scrollTop = 0
      const width = this.element.offsetWidth
      const height = this.element.offsetHeight
      const left = Math.max(6, Math.min(anchor.x + 10, this.host.clientWidth - width - 6))
      const top = Math.max(6, Math.min(anchor.y + 14, this.host.clientHeight - height - 6))
      this.element.style.left = `${Math.round(left)}px`
      this.element.style.top = `${Math.round(top)}px`
    }, 100)
  }

  keepOpen() {
    clearTimeout(this.hideTimer)
    this.hideTimer = undefined
  }

  leave() {
    clearTimeout(this.showTimer)
    this.showTimer = undefined
    if (this.element.hidden) { this.target = null; return }
    if (!this.hideTimer) this.hideTimer = setTimeout(() => this.clear(), 150)
  }

  clear() {
    clearTimeout(this.showTimer)
    clearTimeout(this.hideTimer)
    this.showTimer = this.hideTimer = undefined
    this.target = null
    this.element.hidden = true
    this.element.textContent = ''
    delete this.element.dataset.targetId
  }

  showRelationship(board: BoardDocument, edge: CanvasEdge, point: { x: number; y: number }) {
    const details = dbmlRelationshipTooltipDetails(board, edge)
    if (!details) return
    const row = (label: string, table: string, key: string) => {
      const item = document.createElement('div')
      const caption = document.createElement('span')
      const tableName = document.createElement('strong')
      const keyName = document.createElement('code')
      caption.textContent = label
      tableName.textContent = table
      keyName.textContent = `Key · ${key}`
      item.append(caption, tableName, keyName)
      return item
    }
    const title = document.createElement('b')
    title.textContent = edge.label.trim() || 'Table relationship'
    this.relationshipElement.replaceChildren(title, row('Foreign-key table', details.sourceTable, details.sourceKey), row('Referenced table', details.targetTable, details.targetKey))
    this.relationshipElement.hidden = false
    this.relationshipElement.dataset.edgeId = edge.id
    const gap = 14
    const width = this.relationshipElement.offsetWidth
    const height = this.relationshipElement.offsetHeight
    let left = point.x + gap
    if (left + width > this.host.clientWidth - 6) left = point.x - width - gap
    let top = point.y - height - gap
    if (top < 6) top = point.y + gap
    this.relationshipElement.style.left = `${Math.round(Math.max(6, Math.min(this.host.clientWidth - width - 6, left)))}px`
    this.relationshipElement.style.top = `${Math.round(Math.max(6, Math.min(this.host.clientHeight - height - 6, top)))}px`
  }

  bindRelationship(target: Container, board: BoardDocument, edge: CanvasEdge) {
    if (edge.style.dbmlRelationship !== true) return
    target.on('pointerover', (event: FederatedPointerEvent) => this.showRelationship(board, edge, event.global))
      .on('pointerout', () => this.leaveRelationship())
  }

  leaveRelationship() {
    this.relationshipElement.hidden = true
    this.relationshipElement.replaceChildren()
    delete this.relationshipElement.dataset.edgeId
  }

  focusRelationships(table: CanvasNode, database: CanvasNode) {
    if (table.node_type !== 'dbmlTable' || String(table.payload.dbmlDatabaseId || '') !== database.id) return
    this.focusTableId = table.id
    this.render()
  }

  focusedTableId() { return this.focusTableId }

  clearRelationshipFocus() { this.focusTableId = null }

  hasRelationshipFocus(board: BoardDocument, databaseId: string) {
    const table = this.focusTableId ? board.nodes[this.focusTableId] : undefined
    return table?.node_type === 'dbmlTable' && String(table.payload.dbmlDatabaseId || '') === databaseId
  }

  hidesRelationship(board: BoardDocument, edge: CanvasEdge, databaseId: string) {
    if (!this.hasRelationshipFocus(board, databaseId)) return false
    return edge.source_node_id !== this.focusTableId && edge.target_node_id !== this.focusTableId
  }

  destroy() {
    this.clear()
    this.host.removeEventListener('pointerdown', this.manipulate, true)
    this.host.removeEventListener('wheel', this.manipulate, true)
    document.removeEventListener('keydown', this.escape, true)
    this.element.remove()
    this.relationshipElement.remove()
  }
}
