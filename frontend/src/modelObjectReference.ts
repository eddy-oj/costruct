import type { CanvasNode, ModelObject, ProjectUser } from './types'
import { DEFAULT_APP_THEME } from './theme/costructTheme'

export const usesItemEditor = (objectType: string) => objectType === 'item' || objectType === 'role'

export function definitionPlacementLocalCaption(node: CanvasNode, currentCanonicalName: string | undefined): string | null {
  const hasExplicitCaption = Object.prototype.hasOwnProperty.call(node.payload || {}, 'definitionLocalCaption')
  if (hasExplicitCaption) {
    const explicit = typeof node.payload.definitionLocalCaption === 'string'
      ? node.payload.definitionLocalCaption.trim()
      : ''
    return explicit || null
  }
  const legacy = node.label?.text?.trim() || ''
  return legacy && legacy !== currentCanonicalName ? legacy : null
}

const referenceGlyph = (item: ModelObject): string => {
  const projection = item.metadata_values.definition_projection as { verification_state?: string; source_lifecycle?: string; successor_identity_id?: string | null } | undefined
  if (projection?.verification_state === 'cannot_verify') return '? ⇄'
  if (projection?.verification_state === 'source_missing' || projection?.source_lifecycle === 'withdrawn' || projection?.successor_identity_id) return '! ⇄'
  const link = item.metadata_values.linked_record as { status?: string } | undefined
  if (link?.status === 'source_missing') return '! ⇄'
  if (link?.status === 'cannot_verify') return '? ⇄'
  const configured = item.metadata_values.glyph
  if (typeof configured === 'string' && configured.trim()) return configured
  if (item.object_type === 'timeline') return '▥'
  if (item.object_type === 'activity') return '✓'
  if (item.object_type === 'dbmlTable') return '▦'
  if (item.object_type.startsWith('bpmn')) return '◇'
  return '◆'
}

const ITEM_NODE_SHAPES = new Set(['rounded_rectangle', 'rectangle', 'circle', 'pill', 'diamond'])

const referenceShape = (item: ModelObject): string => {
  const configured = item.metadata_values.node_shape
  return typeof configured === 'string' && ITEM_NODE_SHAPES.has(configured) ? configured : 'rounded_rectangle'
}

const referenceColor = (item: ModelObject, key: string, fallback: string): string => {
  const configured = item.metadata_values[key]
  return typeof configured === 'string' && /^#[0-9a-f]{6}$/i.test(configured) ? configured : fallback
}

export function createModelObjectReferenceNode(
  item: ModelObject,
  options: {
    boardId: string
    point: { x: number; y: number }
    layerIndex: number
    sortOrder: number
    id?: string
    accent?: string
  },
): CanvasNode {
  const nodeShape = referenceShape(item)
  const linkedRecord = item.metadata_values.linked_record && typeof item.metadata_values.linked_record === 'object'
    ? item.metadata_values.linked_record as Record<string, unknown>
    : null
  const definitionProjection = item.metadata_values.definition_projection && typeof item.metadata_values.definition_projection === 'object'
    ? item.metadata_values.definition_projection as Record<string, unknown>
    : null
  const dimensions = nodeShape === 'circle' ? { width: 120, height: 120 }
    : nodeShape === 'pill' ? { width: 170, height: 84 }
      : nodeShape === 'diamond' ? { width: 130, height: 130 }
        : { width: 150, height: 100 }
  return {
    id: options.id || crypto.randomUUID(),
    model_object_id: item.id,
    board_id: options.boardId,
    node_type: 'icon',
    x: options.point.x - dimensions.width / 2,
    y: options.point.y - dimensions.height / 2,
    ...dimensions,
    style: {
      fill: referenceColor(item, 'node_fill_color', '#101c2d'),
      stroke: referenceColor(item, 'node_border_color', options.accent || DEFAULT_APP_THEME.palette[3]),
      textColor: referenceColor(item, 'node_text_color', '#e2e8f0'),
      ...(item.metadata_values.node_text_color_explicit === true ? { textColorExplicit: true } : {}),
      ...Object.fromEntries(['fillOpacity', 'strokeOpacity', 'textOpacity', 'cornerRadius'].flatMap((key, index) => {
        const value = item.metadata_values[['node_fill_opacity', 'node_border_opacity', 'node_text_opacity', 'node_corner_radius'][index]]
        return value == null ? [] : [[key, value]]
      })),
    },
    label: { text: item.name, anchor: 'center', fontSize: 14, rotation: 0,
      ...Object.fromEntries(['fontFamily', 'fontSize', 'textAlign', 'verticalAlign'].flatMap((key, index) => {
        const value = item.metadata_values[['node_font_family', 'node_font_size', 'node_text_align', 'node_vertical_align'][index]]
        return value == null ? [] : [[key, value]]
      })),
    },
    layer_index: options.layerIndex,
    lift: 0,
    parent_node_id: null,
    locked: false,
    hidden: false,
    payload: {
      icon: referenceGlyph(item),
      nodeShape,
      modelObjectReference: true,
      modelObjectType: item.object_type,
      ...(linkedRecord ? {
        linkedRecord: true,
        linkedRecordStatus: linkedRecord.status || 'linked',
        linkedRecordStatusMessage: linkedRecord.status_message || '',
        linkedRecordSource: `${linkedRecord.database_name || ''} / ${linkedRecord.instance_name || ''} / ${linkedRecord.table_name || ''}`,
      } : {}),
      ...(definitionProjection ? {
        definitionIdentityId: definitionProjection.identity_id,
        definitionRevisionId: definitionProjection.current_revision_id,
        definitionSemanticDigest: definitionProjection.semantic_digest,
        definitionDigestContractVersion: definitionProjection.digest_contract_version,
        definitionCanonicalNameAtPin: item.name,
        definitionLocalCaption: null,
        definitionVerificationState: definitionProjection.verification_state,
        definitionLifecycle: definitionProjection.source_lifecycle,
        definitionSuccessorIdentityId: definitionProjection.successor_identity_id,
        definitionStatusMessage: definitionProjection.verification_state === 'cannot_verify'
          ? 'The source cannot currently be verified. This node uses its last verified snapshot.'
          : definitionProjection.verification_state === 'source_missing'
            ? 'The item is missing from the latest verified complete source snapshot.'
            : definitionProjection.source_lifecycle === 'withdrawn'
              ? 'The source item is withdrawn. Existing diagrams remain readable, but new use is blocked.'
              : definitionProjection.successor_identity_id
                ? 'A declared replacement is available. Review the impact before replacing this node.'
                : '',
      } : {}),
    },
    sort_order: options.sortOrder,
    revision: 0,
  }
}

export function createProjectUserReferenceNode(
  user: ProjectUser,
  options: {
    boardId: string
    point: { x: number; y: number }
    layerIndex: number
    sortOrder: number
    id?: string
    accent?: string
  },
): CanvasNode {
  const width = 150
  const height = 100
  const initials = user.display_name
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map((part) => part[0])
    .join('')
    .toUpperCase() || 'U'
  const needsEmail = user.needs_email === true || !user.email

  return {
    id: options.id || crypto.randomUUID(),
    board_id: options.boardId,
    node_type: 'icon',
    x: options.point.x - width / 2,
    y: options.point.y - height / 2,
    width,
    height,
    style: needsEmail
      ? { fill: '#3A1F2B', stroke: '#FCA5A5', textColor: '#FDE2E7' }
      : { fill: '#101c2d', stroke: options.accent || DEFAULT_APP_THEME.palette[3], textColor: '#e2e8f0' },
    label: { text: user.display_name, anchor: 'center', fontSize: 14, rotation: 0 },
    layer_index: options.layerIndex,
    lift: 0,
    parent_node_id: null,
    locked: false,
    hidden: false,
    payload: {
      icon: needsEmail ? `! ${initials}` : initials,
      projectUserReference: true,
      projectUserId: user.user_id,
      projectUserEmail: user.email,
      projectUserRole: user.role,
      projectUserNeedsEmail: needsEmail,
    },
    sort_order: options.sortOrder,
    revision: 0,
  }
}

export function createBoardReferenceNode(
  board: { id: string; name: string },
  options: {
    boardId: string
    point: { x: number; y: number }
    layerIndex: number
    sortOrder: number
    id?: string
    accent?: string
  },
): CanvasNode {
  const width = 190
  const height = 108
  return {
    id: options.id || crypto.randomUUID(),
    board_id: options.boardId,
    node_type: 'icon',
    x: options.point.x - width / 2,
    y: options.point.y - height / 2,
    width,
    height,
    style: {
      fill: '#0c1929',
      stroke: options.accent || DEFAULT_APP_THEME.palette[3],
      textColor: '#e2e8f0',
    },
    label: { text: board.name, anchor: 'center', fontSize: 14, rotation: 0 },
    layer_index: options.layerIndex,
    lift: 0,
    parent_node_id: null,
    locked: false,
    hidden: false,
    payload: {
      icon: '▦',
      nodeShape: 'rounded_rectangle',
      boardReference: true,
      targetBoardId: board.id,
      targetBoardName: board.name,
    },
    sort_order: options.sortOrder,
    revision: 0,
  }
}
