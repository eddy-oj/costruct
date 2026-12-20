import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api, setAccessToken } from './api'

const response = (status: number, body: unknown) => ({
  status,
  ok: status >= 200 && status < 300,
  json: vi.fn().mockResolvedValue(body),
}) as unknown as Response

const sessionToken = (nonce: string) => `header.${btoa(JSON.stringify({ sub: 'u1', nonce })).replace(/=+$/, '')}.signature`

describe('API authentication recovery', () => {
  beforeEach(() => {
    setAccessToken(sessionToken('stale'))
    vi.restoreAllMocks()
  })

  it('rotates an expired access token and retries the original request once', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(response(401, { detail: 'expired' }))
      .mockResolvedValueOnce(response(200, { access_token: sessionToken('fresh'), user: { id: 'u1', email: 'demo@example.com', display_name: 'Demo' } }))
      .mockResolvedValueOnce(response(200, [{ id: 'p1', name: 'Plan', description: '' }]))

    await expect(api.projects()).resolves.toHaveLength(1)
    expect(fetchMock).toHaveBeenCalledTimes(3)
    expect(fetchMock.mock.calls[1][0]).toBe('/api/v1/auth/refresh')
    expect(fetchMock.mock.calls[2][1]).toMatchObject({ headers: expect.objectContaining({ Authorization: `Bearer ${sessionToken('fresh')}` }) })
  })

  it('shares one refresh-token rotation across concurrent session bootstraps', async () => {
    const authResult = { access_token: sessionToken('fresh'), user: { id: 'u1', email: 'demo@example.com', display_name: 'Demo' } }
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(response(200, authResult))

    const first = api.refresh()
    const second = api.refresh()

    await expect(Promise.all([first, second])).resolves.toEqual([authResult, authResult])
    expect(fetchMock).toHaveBeenCalledOnce()
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/auth/refresh', expect.objectContaining({ credentials: 'include', method: 'POST' }))
  })

  it('surfaces FastAPI validation details instead of a generic status error', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(response(422, {
      detail: [{ type: 'int_from_float', loc: ['body', 'credit_budget'], msg: 'Credit budget must be a whole number.', input: 9.99972 }],
    }))

    await expect(api.projects()).rejects.toThrow('Credit budget must be a whole number.')
  })

  it('persists the authenticated user canvas view mode', async () => {
    const user = { id: 'u1', email: 'demo@example.com', display_name: 'Demo', canvas_view_mode: '2d' }
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(response(200, user))

    await expect(api.updateUserPreferences({ canvas_view_mode: '2d' })).resolves.toBe(user)
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/auth/preferences', expect.objectContaining({
      method: 'PATCH',
      body: JSON.stringify({ canvas_view_mode: '2d' }),
    }))
  })
})

describe('board API', () => {
  beforeEach(() => {
    setAccessToken('board-access-token')
    vi.restoreAllMocks()
  })

  it('duplicates a board through the atomic board-copy endpoint', async () => {
    const duplicate = { id: 'board-copy', project_id: 'project-1', name: 'Plan (1)', revision: 0 }
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(response(201, duplicate))

    await expect(api.duplicateBoard('board-source')).resolves.toBe(duplicate)
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/boards/board-source/duplicate', expect.objectContaining({
      method: 'POST',
      body: JSON.stringify({ bpmn_mode: 'independent' }),
      headers: expect.objectContaining({ Authorization: 'Bearer board-access-token' }),
    }))
  })

  it('loads the BPMN choices before duplicating a board', async () => {
    const options = { has_bpmn: true, processes: [{ id: 'process-1', name: 'Approval', governed: true }], modes: ['independent', 'linked', 'exclude'] }
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(response(200, options))

    await expect(api.boardDuplicateOptions('board-source')).resolves.toBe(options)
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/boards/board-source/duplicate-options', expect.objectContaining({
      headers: expect.objectContaining({ Authorization: 'Bearer board-access-token' }),
    }))
  })

  it('loads one model object without requesting the full catalogue', async () => {
    const item = { id: 'item-1', project_id: 'project-1', object_type: 'item', name: 'Fast item' }
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(response(200, item))

    await expect(api.modelObject('project-1', 'item-1')).resolves.toBe(item)
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/projects/project-1/model-objects/item-1', expect.objectContaining({
      headers: expect.objectContaining({ Authorization: 'Bearer board-access-token' }),
    }))
  })

  it('sends bulk hydration to the isolated background endpoint with cancellation', async () => {
    const details = { boardRevision: 7, hydration: 'complete', nodes: [], bpmnDefinitions: [] }
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(response(200, details))
    const controller = new AbortController()

    await expect(api.backgroundSnapshotDetails('board-1', 7, ['node-1'], controller.signal)).resolves.toBe(details)
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/boards/board-1/snapshot/background-details', expect.objectContaining({
      method: 'POST',
      signal: controller.signal,
      body: JSON.stringify({ board_revision: 7, node_ids: ['node-1'], include_ancestors: false, detail_level: 'complete' }),
    }))
  })

  it('restores selected ancestors through the isolated background endpoint', async () => {
    const details = { boardRevision: 7, hydration: 'complete', nodes: [], bpmnDefinitions: [] }
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(response(200, details))

    await expect(api.backgroundSelectedSnapshotDetails('board-1', 7, ['node-1'])).resolves.toBe(details)
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/boards/board-1/snapshot/background-details', expect.objectContaining({
      method: 'POST',
      body: JSON.stringify({ board_revision: 7, node_ids: ['node-1'], include_ancestors: true, detail_level: 'complete' }),
    }))
  })

  it('sends the guarded compatibility snapshot to the isolated background endpoint', async () => {
    const snapshot = { board: { id: 'board-1' }, nodes: [] }
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(response(200, snapshot))
    const controller = new AbortController()

    await expect(api.backgroundSnapshot('board-1', controller.signal)).resolves.toBe(snapshot)
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/boards/board-1/snapshot/background-full', expect.objectContaining({
      signal: controller.signal,
    }))
  })

  it('loads and decodes the current paint revision on the background route', async () => {
    const snapshot = { board: { id: 'board-1', revision: 8 }, nodes: [], edges: [] }
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(response(200, snapshot))
    const controller = new AbortController()

    await expect(api.backgroundPaintSnapshot('board-1', controller.signal)).resolves.toBe(snapshot)
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/boards/board-1/snapshot/background-paint', expect.objectContaining({
      signal: controller.signal,
    }))
  })

  it('decodes the compact first-paint wire format into normal canvas objects', async () => {
    const packed = {
      paintFormat: 'tuple-v1', projection: 'paint', projectSequence: 8,
      board: { id: 'board-1', project_id: 'project-1', name: 'Large board', camera: {}, layers: [], revision: 7 },
      nodeTypes: ['rect'], nodeStyles: [{ fill: '#fff' }], edgeStyles: [{ stroke: '#000' }],
      nodes: [
        ['node-1', 'object-1', 0, 10, 20, 100, 50, 0, ['First', 'inside'], 2, null, { firstPaint: true }, 4, 7, 1],
        ['node-2', null, 0, 200, 20, 100, 50, 0, ['Second'], 0, 0, {}, 5, 3, 0, [3, true, true, 'source-object']],
      ],
      edges: [['edge-1', null, 0, 1, 'connects', 0, 6, 2]],
      detailsDeferred: [0],
      contentLinksDeferred: [0],
      access: { board: 'edit', modelObjects: [['object-1', 2]] },
      timelinePlacements: [], timelines: [], lanes: [], timelineTasks: [], timelineDependencies: [],
      combinedTimelineViews: [], combinedTimelineSources: [], combinedTimelineActivityLinks: [],
      tasks: [], assignments: [], taskDeliverables: [], bpmnDefinitions: [],
    }
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(response(200, packed))

    const snapshot = await api.paintSnapshot('board-1')

    expect(snapshot.nodes[0]).toMatchObject({
      id: 'node-1', board_id: 'board-1', node_type: 'rect', style: { fill: '#fff' },
      label: { text: 'First', anchor: 'inside' }, payload: { firstPaint: true },
      node_semantics: 'model_object_placement',
    })
    expect(snapshot.nodes[1]).toMatchObject({
      parent_node_id: 'node-1', layer_index: 3, locked: true, hidden: true,
      source_model_object_id: 'source-object',
    })
    expect(snapshot.edges[0]).toMatchObject({
      source_node_id: 'node-1', target_node_id: 'node-2', source: { port: 'right' },
      target: { port: 'left' }, routing: 'smoothstep', directed: true, rewirable: true,
    })
    expect(snapshot.detailsDeferred).toEqual(['node-1'])
    expect(snapshot.contentLinksDeferred).toEqual(['node-1'])
    expect(snapshot.access?.modelObjects).toEqual({ 'object-1': 'edit' })
  })
})

describe('canonical BPMN import and export API', () => {
  beforeEach(() => {
    setAccessToken('bpmn-access-token')
    vi.restoreAllMocks()
  })

  it('sends canonical preview XML, bounded offline imports and a graph-bound view selection without client-side normalization', async () => {
    const preview = { valid: false, supported_for_commit: false, blocker_codes: ['unresolved_import'] }
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(response(200, preview))
    const xml = '<definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL"><import namespace="urn:vendor" location="vendor.bpmn" importType="http://www.omg.org/spec/BPMN/20100524/MODEL"/></definitions>'
    const imports = [{ namespace: 'urn:vendor', location: 'vendor.bpmn', xml: '<definitions id="Vendor" />' }]
    const selection = { view_token: 'graph-sha:process-a:diagram-b' }

    await expect(api.previewBpmnImport('project-1', xml, imports, selection)).resolves.toBe(preview)
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/projects/project-1/bpmn/import/preview', expect.objectContaining({
      method: 'POST',
      body: JSON.stringify({ xml, error_policy: 'strict', imports, selection }),
    }))
  })

  it('uses the atomic destination contract for a click-position canonical commit', async () => {
    const committed = { operation: 'import', board_id: 'board-1', definition_id: 'definition-1' }
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(response(200, committed))
    const payload = {
      xml: '<definitions />',
      destination: { kind: 'current_board' as const, board_id: 'board-1', expected_board_revision: 17, anchor: { x: 412.5, y: -88, layer_index: 3 } },
      target: { kind: 'new_process' as const },
    }

    await expect(api.commitBpmnImport('project-1', payload)).resolves.toBe(committed)
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/projects/project-1/bpmn/import/commit', expect.objectContaining({
      method: 'POST', body: JSON.stringify(payload),
    }))
  })

  it('passes new-page creation through the single atomic canonical commit request', async () => {
    const committed = { operation: 'import', board_id: 'new-board', board_created: true, definition_id: 'definition-1' }
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(response(200, committed))
    const payload = {
      xml: '<definitions />',
      destination: { kind: 'new_board' as const, name: 'Imported approvals' },
      target: { kind: 'new_process' as const },
    }

    await expect(api.commitBpmnImport('project-1', payload)).resolves.toBe(committed)
    expect(fetchMock).toHaveBeenCalledOnce()
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/projects/project-1/bpmn/import/commit', expect.objectContaining({ body: JSON.stringify(payload) }))
  })

  it('returns the canonical export bytes and server filename verbatim', async () => {
    const bytes = new TextEncoder().encode('<?xml version="1.0"?><definitions data-di-hash="unchanged"/>')
    const exportResponse = {
      status: 200, ok: true,
      headers: new Headers({ 'content-type': 'application/bpmn+xml', 'content-disposition': 'attachment; filename="invoice-approval.bpmn"' }),
      arrayBuffer: vi.fn().mockResolvedValue(bytes.buffer),
      json: vi.fn(),
    } as unknown as Response
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(exportResponse)

    const exported = await api.exportBpmnDefinition('project-1', 'definition-1')

    expect(exported.fileName).toBe('invoice-approval.bpmn')
    const downloadedBytes = await new Promise<Uint8Array>((resolve, reject) => {
      const reader = new FileReader()
      reader.onerror = () => reject(reader.error)
      reader.onload = () => resolve(new Uint8Array(reader.result as ArrayBuffer))
      reader.readAsArrayBuffer(exported.blob)
    })
    expect(Array.from(downloadedBytes)).toEqual(Array.from(bytes))
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/projects/project-1/bpmn/definitions/definition-1/export', expect.objectContaining({
      headers: expect.objectContaining({ Accept: 'application/xml, application/bpmn+xml', Authorization: 'Bearer bpmn-access-token' }),
    }))
  })

  it('posts governed DI route intents through the normative operations endpoint', async () => {
    const result = {
      format: 'costruct.bpmn.normative-mutation-result.v1',
      operation: 'normative_graph_patch',
      definition_id: 'definition-1',
      board_revision: 18,
    }
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(response(200, result))
    const payload = {
      format: 'costruct.bpmn.normative-mutation-request.v1' as const,
      board_id: 'board-1',
      process_id: 'process-1',
      client_request_id: 'route-attempt-1',
      expected_board_revision: 17,
      expected_definition_revision: 6,
      expected_graph_sha256: 'a'.repeat(64),
      operations: [{
        kind: 'set_di_edge_route' as const,
        semantic_edge_key: 'Flow_Approve',
        source_side: 'right' as const,
        source_offset: 0.25 as const,
        target_side: 'left' as const,
        target_offset: 0.75 as const,
        waypoints: [{ x: 240, y: 160 }],
      }],
    }

    await expect(api.applyBpmnNormativeOperations('project-1', 'definition-1', payload)).resolves.toBe(result)
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/projects/project-1/bpmn/definitions/definition-1/normative/operations',
      expect.objectContaining({ method: 'POST', body: JSON.stringify(payload) }),
    )
  })
})
