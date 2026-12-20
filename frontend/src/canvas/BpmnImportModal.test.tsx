import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { BpmnImportPreview, BpmnImportView } from '../api'
import type { BoardDocument, BpmnValidationReport } from '../types'
import { BpmnImportModal } from './BpmnImportModal'

afterEach(cleanup)

const board: BoardDocument = {
  id: 'current-board', name: 'Operations', revision: 7,
  camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
  layers: [], nodes: {}, edges: {}, order: [],
}
const xml = '<?xml version="1.0"?><definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL" id="Defs"><process id="P"/></definitions>'
const report = (overrides: Partial<BpmnValidationReport> = {}): BpmnValidationReport => ({
  standard: 'BPMN 2.0.2', profile: 'costruct-bpmn-profile', validation_scope: 'operational_authoring_profile',
  validator_version: '1', supported_element_matrix_version: '1', phase: 'xml_di', valid: true,
  error_count: 0, warning_count: 0, findings: [], validated_version_ref: null,
  process_modeling_conformance_ready: false, conformance_gap_codes: [], ...overrides,
})
const view: BpmnImportView = {
  process_xml_id: 'P', diagram_xml_id: 'D', plane_xml_id: 'Plane', collaboration_xml_id: null,
  primary_participant_xml_id: null, process_name: 'Invoice approval', diagram_name: 'Main',
  collaboration_name: null, primary_participant_name: null, projection_scope: 'process',
  participating_process_xml_ids: ['P'], participant_xml_ids: [], fidelity: 'exact', view_token: 'view-main',
}
const preview = (overrides: Partial<BpmnImportPreview> = {}): BpmnImportPreview => ({
  valid: true, ingestible: true, supported_for_commit: true, error_policy: 'allow_errors',
  source_error_codes: [], repairable_error_codes: [], accepted_error_codes: [], layout_repaired: false,
  validation_report: {
    source_xml: report(), semantic: null, projected_canvas: null, canonical_xml: null,
    xsd_validation: { performed: true, validator: 'offline-xsd', normative_schema_url: 'https://www.omg.org/spec/BPMN/20100501/BPMN20.xsd' },
    parse_error: null,
  },
  semantic_document: { pools: [], nodes: [], flows: [] }, diagram: {}, available_views: [view],
  selected_view: view, projection_fidelity: 'exact', process_count: 1, suggested_name: 'Invoice approval', blocker_codes: [],
  ...overrides,
})
const props = {
  board,
  boards: [{ id: 'current-board', name: 'Operations' }, { id: 'controls-board', name: 'Controls' }],
  currentBoardId: 'current-board', canCreatePage: true, onClose: vi.fn(), onOpenPage: vi.fn(),
}
function bpmFile(name = 'invoice.bpmn', contents = xml) {
  const file = new File([contents], name, { type: 'application/xml' })
  Object.defineProperty(file, 'text', { value: async () => contents })
  return file
}

describe('BpmnImportModal minimal ingestion flow', () => {
  it('starts with only the chooser and compact advanced options', () => {
    render(<BpmnImportModal {...props} onPreview={vi.fn()} onCommit={vi.fn()} />)
    expect(screen.getByText('Choose or drop a BPMN 2.0 file')).toBeTruthy()
    expect(screen.getByText('Advanced import options')).toBeTruthy()
    expect(screen.queryByText('Where should this process go?')).toBeNull()
  })

  it('replaces the chooser with loading and then the minimal ready state', async () => {
    let resolvePreview!: (value: BpmnImportPreview) => void
    const pending = new Promise<BpmnImportPreview>((resolve) => { resolvePreview = resolve })
    render(<BpmnImportModal {...props} onPreview={vi.fn(() => pending)} onCommit={vi.fn()} />)
    fireEvent.change(screen.getByLabelText('BPMN file'), { target: { files: [bpmFile()] } })
    expect(await screen.findByRole('status')).toHaveTextContent('Checking the BPMN file')
    expect(screen.queryByLabelText('BPMN file')).toBeNull()
    resolvePreview(preview())
    expect(await screen.findByText('invoice.bpmn')).toBeTruthy()
    expect(screen.getByText('Where should this process go?')).toBeTruthy()
    expect(screen.getByText('This canvas')).toBeTruthy()
    expect(screen.queryByText('Close this window, then choose the exact canvas position.')).toBeNull()
    expect(screen.queryByText('Server validation')).toBeNull()
    expect(screen.queryByText('Advanced import options')).toBeNull()
    expect(screen.queryByLabelText('BPMN diagram view')).toBeNull()
  })

  it('keeps warnings collapsed in ready state', async () => {
    const warningPreview = preview({
      accepted_error_codes: ['flow_route_crossing'],
      validation_report: {
        ...preview().validation_report,
        source_xml: report({ warning_count: 1, findings: [{
          code: 'flow_route_crossing', severity: 'warning', message: 'Two routes cross.',
          element_refs: ['F1'], suggested_fix: 'Review the route.', data: {},
        }] }),
      },
    })
    render(<BpmnImportModal {...props} onPreview={vi.fn(async () => warningPreview)} onCommit={vi.fn()} />)
    fireEvent.change(screen.getByLabelText('BPMN file'), { target: { files: [bpmFile()] } })
    const summary = await screen.findByText('1 warning')
    expect(summary.closest('details')).not.toHaveAttribute('open')
  })

  it('shows a selector only when the source has multiple diagram views', async () => {
    const second = { ...view, process_xml_id: 'P2', diagram_xml_id: 'D2', diagram_name: 'Alternate', view_token: 'view-alt' }
    const selected = preview({ available_views: [view, second], selected_view: second })
    const onPreview = vi.fn(async (_xml: string, _name: string, selection?: { view_token: string }) => (
      selection ? selected : preview({ available_views: [view, second] })
    ))
    render(<BpmnImportModal {...props} onPreview={onPreview} onCommit={vi.fn()} />)
    fireEvent.change(screen.getByLabelText('BPMN file'), { target: { files: [bpmFile()] } })
    const selector = await screen.findByLabelText('BPMN diagram view')
    fireEvent.change(selector, { target: { value: 'view-alt' } })
    await waitFor(() => expect(onPreview).toHaveBeenLastCalledWith(xml, 'invoice.bpmn', { view_token: 'view-alt' }, [], 'allow_errors'))
  })

  it('Back restores file selection and removes placement controls', async () => {
    render(<BpmnImportModal {...props} onPreview={vi.fn(async () => preview())} onCommit={vi.fn()} />)
    fireEvent.change(screen.getByLabelText('BPMN file'), { target: { files: [bpmFile()] } })
    await screen.findByText('invoice.bpmn')
    fireEvent.click(screen.getByRole('button', { name: '← Back' }))
    expect(screen.getByLabelText('BPMN file')).toBeTruthy()
    expect(screen.queryByText('Where should this process go?')).toBeNull()
  })

  it('commits an existing-page destination with the untouched source', async () => {
    const onCommit = vi.fn(async (request) => ({
      kind: 'canonical' as const, boardId: request.targetBoardId || 'current-board', pageName: 'Controls', preview: request.preview,
    }))
    render(<BpmnImportModal {...props} onPreview={vi.fn(async () => preview())} onCommit={onCommit} />)
    fireEvent.change(screen.getByLabelText('BPMN file'), { target: { files: [bpmFile()] } })
    await screen.findByText('invoice.bpmn')
    fireEvent.click(screen.getByRole('radio', { name: /Existing page/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Import process' }))
    await waitFor(() => expect(onCommit).toHaveBeenCalledWith(expect.objectContaining({
      xml, destination: 'existing', targetBoardId: 'controls-board', selection: { view_token: 'view-main' },
    })))
  })

  it('uses the failure state only for rejected files and lets the user go back', async () => {
    const blocked = preview({ ingestible: false, supported_for_commit: false, blocker_codes: ['xml_parse_error'], validation_report: { ...preview().validation_report, parse_error: 'BPMN XML is not well formed.' } })
    render(<BpmnImportModal {...props} onPreview={vi.fn(async () => blocked)} onCommit={vi.fn()} />)
    fireEvent.change(screen.getByLabelText('BPMN file'), { target: { files: [bpmFile()] } })
    const summary = await screen.findByText('1 error')
    expect(summary.closest('details')).not.toHaveAttribute('open')
    expect(screen.queryByRole('button', { name: 'Click to place' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '← Back' }))
    expect(screen.getByLabelText('BPMN file')).toBeTruthy()
  })

  it('attaches dependencies from the initial advanced section', async () => {
    const dependencyPrimaryXml = '<?xml version="1.0"?><definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL" targetNamespace="urn:root"><import namespace="urn:types" location="types.xsd" importType="http://www.w3.org/2001/XMLSchema"/></definitions>'
    const dependencyXml = '<schema xmlns="http://www.w3.org/2001/XMLSchema" targetNamespace="urn:types"/>'
    const dependency = bpmFile('types.xsd', dependencyXml)
    const onPreview = vi.fn(async () => preview())
    render(<BpmnImportModal {...props} onPreview={onPreview} onCommit={vi.fn()} />)
    fireEvent.click(screen.getByText('Advanced import options'))
    fireEvent.change(screen.getByLabelText('BPMN dependency files'), { target: { files: [dependency] } })
    fireEvent.change(screen.getByLabelText('BPMN file'), { target: { files: [bpmFile('invoice.bpmn', dependencyPrimaryXml)] } })
    await waitFor(() => expect(onPreview).toHaveBeenCalledWith(
      dependencyPrimaryXml, 'invoice.bpmn', undefined,
      [{ namespace: 'urn:types', location: 'types.xsd', xml: dependencyXml }], 'allow_errors',
    ))
  })
})
