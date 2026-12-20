// Plain-English explanations for canvas saves the server turned down. People
// should learn what to do next, never see a bare server code.

type CanvasSaveError = Error & { status?: number; body?: { detail?: unknown } }

const CANVAS_SAVE_ERROR_MESSAGES: Record<string, string> = {
  duplicate_entity: 'An item you restored or added already exists on this canvas, so it could not be added again.',
  missing_entity: 'An item you changed has already been removed from this canvas, possibly by someone else.',
  board_revision_conflict: 'Someone else changed this canvas at the same time.',
  content_access_read_only: 'You can view this content but not change it.',
  normative_graph_patch_required: 'This BPMN process is governed, so this change has to be made with the BPMN editing tools.',
  bpmn_definition_projection_ambiguous: 'This BPMN process is already placed elsewhere and cannot be placed again here.',
  bpmn_authorized_editor_required: 'Only an authorised editor can change this controlled BPMN process.',
  invalid_bpmn_authorized_editor: 'One of the chosen BPMN editors cannot be given access to this process.',
  bpmn_control_access_manage_denied: 'Only a project owner or administrator can change BPMN control access.',
  bpmn_flow_label_invalid: 'This connector label would make the BPMN process invalid.',
  canvas_parent_cycle: 'An item cannot be placed inside itself.',
  invalid_canvas_parent: 'An item was placed inside something that cannot contain it.',
  visual_attachment_parent_required: 'This attachment needs to stay inside the item it belongs to.',
  timeline_already_placed: 'This timeline is already on the canvas.',
  invalid_model_object_reference: 'A linked item no longer exists in this project.',
  invalid_model_object: 'A linked item no longer exists in this project.',
  incompatible_model_object_reference_replacement: 'A linked item cannot be swapped for a different kind of item.',
  invalid_model_object_reference_replacement: 'A linked item cannot be swapped this way.',
  model_object_id_required: 'A linked item is missing its link.',
  invalid_node_semantics: 'An item has a combination of settings the canvas cannot save.',
  invalid_date_range: 'A start date is after its end date.',
  org_chart_reporting_marker_required: 'A reporting line in the org chart is missing its reporting marker.',
}

const BARE_CODE = /^[a-z][a-z0-9_]*$/

function errorDetail(error: unknown): { code?: string; message?: string } {
  const detail = (error as CanvasSaveError | null)?.body?.detail
  if (detail && typeof detail === 'object' && !Array.isArray(detail)) {
    const { code, message } = detail as { code?: unknown; message?: unknown }
    return {
      code: typeof code === 'string' ? code : undefined,
      message: typeof message === 'string' ? message : undefined,
    }
  }
  return {}
}

export function describeCanvasSaveError(error: unknown): string {
  const detail = errorDetail(error)
  const raw = error instanceof Error ? error.message.trim() : ''
  const code = detail.code || (BARE_CODE.test(raw) ? raw : undefined)
  const known = code ? CANVAS_SAVE_ERROR_MESSAGES[code] : undefined
  if (known) return known
  const message = detail.message || raw
  if (message && !BARE_CODE.test(message)) return message
  return 'This change needs attention before it can be saved.'
}

export function unsavedCanvasVersionMessage(reason?: string | null): string {
  const why = reason?.trim() || 'They are still waiting to save.'
  return `The version was saved, but your most recent canvas edits are not in it yet. ${why} Your edits are kept, and they will be included in the next version once they save.`
}
