import type { CanvasNode, ModelObject } from '../types'
import type { CreateItemValue } from './CreateItemDialog'
import { createModelObjectReferenceNode } from '../modelObjectReference'
import { canvasNodeLabelColor } from './canvasAppearance'
import type { CanvasThemeColors } from '../theme/costructTheme'
import { clampNodeOpacity, defaultNodeCornerRadius, defaultNodeFillOpacity, defaultNodeStrokeOpacity, normalizeNodeCornerRadius, normalizeNodeFontFamily, resolveNodeFontSize, resolveNodeTextHorizontalAlignment, resolveNodeTextVerticalAlignment, validNodeColor, type NodeFontFamily, type NodeCornerRadius } from './nodeAppearance'

export interface ItemAppearance extends CreateItemValue {
  font_family: NodeFontFamily
  font_size: number
  fill_opacity: number
  border_opacity: number
  text_opacity: number
  text_align: 'left' | 'center' | 'right'
  vertical_align: 'top' | 'middle' | 'bottom'
  corner_radius: NodeCornerRadius
}
export type ItemPatch = Partial<ItemAppearance> & { appearance_propagation?: 'preserve_custom' | 'all' }
export type ItemEdit = { scope: 'instance'; patch: Partial<ItemAppearance>; canvasLabel?: string } | { scope: 'project'; patch: ItemPatch }

export const appearanceBindings = {
  icon: ['payload', 'icon', 'glyph'], node_shape: ['payload', 'nodeShape', 'node_shape'],
  fill_color: ['style', 'fill', 'node_fill_color'], border_color: ['style', 'stroke', 'node_border_color'], text_color: ['style', 'textColor', 'node_text_color'],
  fill_opacity: ['style', 'fillOpacity', 'node_fill_opacity'], border_opacity: ['style', 'strokeOpacity', 'node_border_opacity'], text_opacity: ['style', 'textOpacity', 'node_text_opacity'],
  font_family: ['label', 'fontFamily', 'node_font_family'], font_size: ['label', 'fontSize', 'node_font_size'],
  text_align: ['label', 'textAlign', 'node_text_align'], vertical_align: ['label', 'verticalAlign', 'node_vertical_align'], corner_radius: ['style', 'cornerRadius', 'node_corner_radius'],
} as const

export function nodeItemAppearance(item: ModelObject, node: CanvasNode, theme?: CanvasThemeColors): ItemAppearance {
  const catalogueLabel = node.node_type === 'icon' && Boolean(node.payload.canvasStockItem || node.payload.modelObjectReference || node.payload.projectUserReference || node.payload.boardReference)
  return {
    name: item.name, icon: String(node.payload.icon || '◆'),
    node_shape: (['rounded_rectangle', 'rectangle', 'circle', 'pill', 'diamond'].includes(String(node.payload.nodeShape)) ? node.payload.nodeShape : 'rounded_rectangle') as ItemAppearance['node_shape'],
    fill_color: validNodeColor(node.style.fill, '#ffffff'), border_color: validNodeColor(node.style.stroke, '#64748b'),
    text_color: theme ? `#${canvasNodeLabelColor(node, theme, parseInt(validNodeColor(node.style.fill, '#ffffff').slice(1), 16)).toString(16).padStart(6, '0')}` : validNodeColor(node.style.textColor, '#e2e8f0'),
    font_family: normalizeNodeFontFamily(node.label.fontFamily, node.node_type === 'code' ? 'Courier New' : 'Archivo'), font_size: resolveNodeFontSize(node.label.fontSize, catalogueLabel ? 14 : 16),
    fill_opacity: clampNodeOpacity(node.style.fillOpacity, defaultNodeFillOpacity(node)), border_opacity: clampNodeOpacity(node.style.strokeOpacity, defaultNodeStrokeOpacity(node)), text_opacity: clampNodeOpacity(node.style.textOpacity),
    text_align: resolveNodeTextHorizontalAlignment(node.label.textAlign, node.node_type === 'code' ? 'left' : 'center'), vertical_align: resolveNodeTextVerticalAlignment(node.label.verticalAlign, node.node_type === 'code' ? 'top' : 'middle'),
    corner_radius: normalizeNodeCornerRadius(node.style.cornerRadius, defaultNodeCornerRadius(node)),
  }
}
export function projectItemAppearance(item: ModelObject): ItemAppearance {
  return nodeItemAppearance(item, createModelObjectReferenceNode(item, { boardId: '', point: { x: 0, y: 0 }, layerIndex: 0, sortOrder: 0, id: 'preview', accent: '#67e8f9' }))
}
export function changedItemFields(before: ItemAppearance, after: ItemAppearance): Partial<ItemAppearance> {
  return Object.fromEntries(Object.entries(after).filter(([key, value]) => value !== before[key as keyof ItemAppearance]))
}
export function instanceItemPatch(node: CanvasNode, patch: Partial<ItemAppearance>, canvasLabel: string | undefined, itemName: string): Partial<CanvasNode> {
  const result: Partial<CanvasNode> = {}
  for (const [field, [section, key]] of Object.entries(appearanceBindings)) {
    const value = patch[field as keyof ItemAppearance]
    if (value === undefined) continue
    // Merge against the live node, not the modal's opening snapshot.
    const target = result[section] ||= { ...node[section] }
    Object.assign(target, { [key]: value })
  }
  if (patch.text_color !== undefined) result.style = { ...node.style, ...result.style, textColorExplicit: true }
  if (canvasLabel !== undefined) {
    const localCaption = canvasLabel.trim()
    result.label = { ...node.label, ...result.label, text: localCaption || itemName }
    if (node.payload.definitionIdentityId) {
      result.payload = { ...node.payload, ...result.payload, definitionLocalCaption: localCaption || null }
    }
  }
  return result
}
