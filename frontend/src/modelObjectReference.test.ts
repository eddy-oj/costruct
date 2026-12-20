import { describe, expect, it } from 'vitest'
import { createBoardReferenceNode, createModelObjectReferenceNode, createProjectUserReferenceNode, definitionPlacementLocalCaption } from './modelObjectReference'
import type { ModelObject, ProjectUser } from './types'

const modelObject: ModelObject = {
  id: 'model-system-1', project_id: 'project-1', folder_id: null,
  object_type: 'item', name: 'System 1', metadata_values: { glyph: '▤' },
  created_at: '', updated_at: '',
}

describe('createModelObjectReferenceNode', () => {
  it('creates independent canvas instances that share one canonical model object', () => {
    const first = createModelObjectReferenceNode(modelObject, {
      id: 'instance-1', boardId: 'board-1', point: { x: 100, y: 120 }, layerIndex: 0, sortOrder: 0,
    })
    const second = createModelObjectReferenceNode(modelObject, {
      id: 'instance-2', boardId: 'board-2', point: { x: 400, y: 320 }, layerIndex: 2, sortOrder: 3,
    })

    expect(first.id).not.toBe(second.id)
    expect(first.model_object_id).toBe(modelObject.id)
    expect(second.model_object_id).toBe(modelObject.id)
    expect(first.payload.modelObjectReference).toBe(true)
    expect(second.payload.modelObjectReference).toBe(true)
    expect({ x: first.x, y: first.y }).not.toEqual({ x: second.x, y: second.y })
    expect(first.board_id).toBe('board-1')
    expect(second.board_id).toBe('board-2')
  })

  it('reuses an item\'s configured icon, shape, and colors', () => {
    const configured: ModelObject = {
      ...modelObject,
      metadata_values: {
        glyph: '★', node_shape: 'circle', node_fill_color: '#112233',
        node_border_color: '#445566', node_text_color: '#ddeeff',
      },
    }

    const node = createModelObjectReferenceNode(configured, {
      boardId: 'board-1', point: { x: 200, y: 180 }, layerIndex: 0, sortOrder: 0,
    })

    expect(node).toMatchObject({
      width: 120, height: 120,
      style: { fill: '#112233', stroke: '#445566', textColor: '#ddeeff' },
      payload: { icon: '★', nodeShape: 'circle', modelObjectReference: true },
    })
  })

  it('preserves linked-record source health on every canvas reference', () => {
    const linked: ModelObject = {
      ...modelObject,
      object_type: 'linkedRecord',
      name: 'users 42',
      metadata_values: { linked_record: {
        database_name: 'Orders', instance_name: 'Local', table_name: 'users',
        status: 'source_missing', status_message: 'Source record could not be found.',
      } },
    }
    const node = createModelObjectReferenceNode(linked, {
      boardId: 'board-1', point: { x: 200, y: 180 }, layerIndex: 0, sortOrder: 0,
    })
    expect(node.payload).toMatchObject({
      icon: '! ⇄', linkedRecord: true, linkedRecordStatus: 'source_missing',
      linkedRecordStatusMessage: 'Source record could not be found.',
      linkedRecordSource: 'Orders / Local / users',
    })
  })

  it('pins an exact projected definition and preserves its warning state', () => {
    const projected: ModelObject = {
      ...modelObject,
      id: 'role-model',
      object_type: 'role',
      name: 'Invoice Approver',
      metadata_values: { definition_projection: {
        source_id: 'source-1', identity_id: 'identity-1', definition_kind: 'business_role',
        semantic_key: 'standard-roles:invoice-approver', current_revision_id: 'revision-4',
        source_revision_id: 'source-role-4', source_release_id: 'release-2', source_version: '4',
        semantic_digest: `sha256:${'a'.repeat(64)}`, digest_contract_version: 2,
        verification_state: 'cannot_verify', source_lifecycle: 'active', tombstone: false,
        available_for_new_placement: false, successor_identity_id: null, payload: {},
      } },
    }
    const node = createModelObjectReferenceNode(projected, {
      boardId: 'board-1', point: { x: 200, y: 180 }, layerIndex: 0, sortOrder: 0,
    })

    expect(node.payload).toMatchObject({
      icon: '? ⇄',
      definitionIdentityId: 'identity-1',
      definitionRevisionId: 'revision-4',
      definitionSemanticDigest: `sha256:${'a'.repeat(64)}`,
      definitionDigestContractVersion: 2,
      definitionCanonicalNameAtPin: 'Invoice Approver',
      definitionLocalCaption: null,
      definitionVerificationState: 'cannot_verify',
    })
  })

  it('does not mistake an automatic source rename for a local caption during replacement', () => {
    const node = createModelObjectReferenceNode({
      ...modelObject,
      name: 'Invoice Approval Owner',
      metadata_values: { definition_projection: {
        source_id: 'source-1', identity_id: 'identity-1', definition_kind: 'business_role',
        semantic_key: 'standard-roles:invoice-approver', current_revision_id: 'revision-4',
        source_revision_id: 'source-role-4', source_release_id: 'release-2', source_version: '4',
        semantic_digest: `sha256:${'a'.repeat(64)}`, digest_contract_version: 2,
        verification_state: 'verified', source_lifecycle: 'active', tombstone: false,
        available_for_new_placement: true, successor_identity_id: null, payload: {},
      } },
    }, { boardId: 'board-1', point: { x: 0, y: 0 }, layerIndex: 0, sortOrder: 0 })
    node.payload.definitionCanonicalNameAtPin = 'Invoice Approver'
    node.label.text = 'Invoice Approval Owner'

    expect(definitionPlacementLocalCaption(node, 'Invoice Approval Owner')).toBeNull()
    node.payload.definitionLocalCaption = 'Approval lead'
    expect(definitionPlacementLocalCaption(node, 'Invoice Approval Owner')).toBe('Approval lead')
  })

  it('creates a durable table reference for a DBML model table', () => {
    const table: ModelObject = {
      ...modelObject,
      id: 'model-table-1',
      object_type: 'dbmlTable',
      name: 'main.agent_runs',
      metadata_values: {},
    }
    const node = createModelObjectReferenceNode(table, {
      id: 'table-reference-1', boardId: 'board-1', point: { x: 300, y: 220 }, layerIndex: 1, sortOrder: 4,
    })

    expect(node).toMatchObject({
      id: 'table-reference-1', model_object_id: 'model-table-1', node_type: 'icon',
      label: { text: 'main.agent_runs' },
      payload: { icon: '▦', modelObjectReference: true, modelObjectType: 'dbmlTable' },
    })
  })

  it('creates a canvas instance linked to a project user', () => {
    const user: ProjectUser = {
      id: 'membership-1', user_id: 'user-1', email: 'ada@example.com', display_name: 'Ada Lovelace', role: 'editor',
    }
    const node = createProjectUserReferenceNode(user, {
      id: 'user-instance-1', boardId: 'board-1', point: { x: 300, y: 200 }, layerIndex: 1, sortOrder: 4,
    })

    expect(node).toMatchObject({
      id: 'user-instance-1', board_id: 'board-1', node_type: 'icon',
      x: 225, y: 150, layer_index: 1, sort_order: 4,
      label: { text: 'Ada Lovelace' },
      payload: {
        icon: 'AL', projectUserReference: true, projectUserId: 'user-1',
        projectUserEmail: 'ada@example.com', projectUserRole: 'editor',
      },
    })
    expect(node.model_object_id).toBeUndefined()
  })

  it('visually warns when an imported project user still needs an email', () => {
    const node = createProjectUserReferenceNode({
      id: 'membership-2', user_id: 'user-2', email: '', display_name: 'Imported Person', role: 'viewer', needs_email: true,
    }, {
      id: 'user-instance-2', boardId: 'board-1', point: { x: 100, y: 100 }, layerIndex: 0, sortOrder: 0,
    })
    expect(node.payload).toMatchObject({ projectUserNeedsEmail: true, icon: '! IP' })
    expect(node.style).toMatchObject({ fill: '#3A1F2B', stroke: '#FCA5A5' })
  })

  it('creates a board reference with a durable navigation target', () => {
    const node = createBoardReferenceNode({ id: 'board-controls', name: 'Controls' }, {
      id: 'board-link', boardId: 'board-plan', point: { x: 300, y: 240 }, layerIndex: 2, sortOrder: 7,
    })

    expect(node).toMatchObject({
      id: 'board-link', board_id: 'board-plan', node_type: 'icon',
      x: 205, y: 186, width: 190, height: 108, layer_index: 2, sort_order: 7,
      label: { text: 'Controls' },
      payload: {
        icon: '▦', boardReference: true, targetBoardId: 'board-controls', targetBoardName: 'Controls',
      },
    })
    expect(node.model_object_id).toBeUndefined()
  })
})
