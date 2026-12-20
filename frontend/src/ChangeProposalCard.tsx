import { useEffect, useRef, useState, type ReactNode } from 'react'
import type { ChangeProposal, ChangeProposalOperation } from './types'

const DOMAIN_LABELS: Record<string, string> = {
  bpmn: 'BPMN process',
  org_chart: 'Organisation chart',
  dbml: 'Database schema',
  timeline: 'Timeline',
  docs: 'Documentation',
  generic_canvas: 'Canvas',
}

const OPERATION_LABELS: Record<string, string> = {
  change_set: 'Project change set',
  create_board: 'Create a board',
  create_model_object: 'Add a project item',
  place_model_object: 'Place an item on the board',
  create_canvas_node: 'Add a board element',
  connect_nodes: 'Connect board elements',
  create_bpmn_process: 'Create a BPMN process',
  create_bpmn_process_v2: 'Create a BPMN process',
  patch_bpmn_process: 'Update a BPMN process',
  create_org_chart: 'Create an organisation chart',
  patch_org_chart: 'Update an organisation chart',
  create_dbml_database: 'Create a database model',
  apply_dbml_schema_patch: 'Update a database schema',
  delete_dbml_database: 'Delete a database model',
  create_timeline: 'Create a timeline',
  patch_timeline: 'Update a timeline',
  delete_timeline: 'Delete a timeline',
  create_document: 'Create project documentation',
  patch_document: 'Update project documentation',
  delete_document: 'Delete project documentation',
  create_generic_canvas: 'Create a canvas',
  patch_generic_canvas: 'Update the canvas',
  apply_timeline_patch: 'Update a timeline',
  apply_document_patch: 'Update project documentation',
  apply_generic_canvas_patch: 'Update the canvas',
}

const NODE_TYPE_LABELS: Record<string, string> = {
  bpmnPool: 'Pool', bpmnLane: 'Lane', bpmnStartEvent: 'Start event', bpmnTask: 'Task',
  bpmnIntermediateEvent: 'Intermediate event', bpmnEndEvent: 'End event', bpmnGateway: 'Gateway',
  bpmnDataObject: 'Data object', bpmnDataInput: 'Data input', bpmnDataOutput: 'Data output',
  bpmnAnnotation: 'Annotation', rect: 'Rectangle', circle: 'Circle',
  icon: 'Icon', text: 'Text', dbmlTable: 'Table', dbmlTableGroup: 'Table group', dbmlDatabase: 'Database',
}

type ChangeProposalCardProps = {
  proposal: ChangeProposal
  activeBoardId?: string
  activeBoardName?: string
  automatic?: boolean
  undone?: boolean
  ariaLabel?: string
  detailsLabel?: string
  explanation?: ReactNode
  runDetails?: {
    status: string
    elapsed: string
    usage: string
    error?: string
  }
  actions?: ReactNode
}

function humanize(value: string) {
  return value.replaceAll('_', ' ').replace(/\b\w/g, (letter) => letter.toUpperCase())
}

function operationLabel(operation: string) {
  return OPERATION_LABELS[operation] || humanize(operation)
}

function domainLabel(domain: string) {
  return DOMAIN_LABELS[domain] || humanize(domain || 'project')
}

function recordArray(value: unknown): Record<string, unknown>[] {
  return Array.isArray(value)
    ? value.filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === 'object' && !Array.isArray(item))
    : []
}

function stringValue(value: unknown) {
  return typeof value === 'string' && value.trim() ? value.trim() : ''
}

function inferDomain(operation: string) {
  if (operation.includes('bpmn')) return 'bpmn'
  if (operation.includes('org_chart')) return 'org_chart'
  if (operation.includes('dbml')) return 'dbml'
  if (operation.includes('timeline')) return 'timeline'
  if (operation.includes('document')) return 'docs'
  return 'generic_canvas'
}

function normalizedOperations(proposal: ChangeProposal): ChangeProposalOperation[] {
  const embedded = recordArray(proposal.payload.operations).map((item, index) => ({
    sequence: index,
    domain: stringValue(item.domain) || inferDomain(stringValue(item.operation)),
    operation: stringValue(item.operation) || 'project_change',
    summary: stringValue(item.summary),
    payload: item.payload && typeof item.payload === 'object' && !Array.isArray(item.payload) ? item.payload as Record<string, unknown> : {},
  }))
  if (proposal.operations?.length) return proposal.operations.map((operation, index) => {
    const embeddedOperation = embedded.find((item) => item.sequence === operation.sequence) || embedded[index]
    const runtimePayload = operation.payload && typeof operation.payload === 'object' && !Array.isArray(operation.payload) ? operation.payload : undefined
    return {
      ...operation,
      domain: operation.domain || embeddedOperation?.domain || inferDomain(operation.operation),
      summary: operation.summary || embeddedOperation?.summary || operationLabel(operation.operation),
      payload: runtimePayload || embeddedOperation?.payload || {},
    }
  })
  if (embedded.length) return embedded
  return [{
    sequence: 0,
    domain: proposal.domains?.[0] || inferDomain(proposal.operation),
    operation: proposal.operation,
    summary: proposal.summary,
    payload: proposal.payload,
  }]
}

function boardName(payload: Record<string, unknown>, activeBoardId = '', activeBoardName = '') {
  const suppliedName = stringValue(payload.board_name) || stringValue(payload.page_name)
  if (suppliedName) return suppliedName
  if (stringValue(payload.board_id) && stringValue(payload.board_id) === activeBoardId && activeBoardName) return activeBoardName
  return stringValue(payload.board_id) ? 'Project board' : ''
}

function operationFacts(operation: ChangeProposalOperation, activeBoardId = '', activeBoardName = '') {
  const payload = operation.payload || {}
  const facts: Array<{ label: string; value: string }> = []
  const targetBoard = boardName(payload, activeBoardId, activeBoardName)
  if (targetBoard) facts.push({ label: 'Board', value: targetBoard })
  const title = stringValue(payload.name) || stringValue(payload.title) || stringValue(payload.process_name)
  if (title) facts.push({ label: operation.domain === 'bpmn' ? 'Process' : 'Name', value: title })
  const label = stringValue(payload.label)
  if (!title && label) facts.push({ label: 'Label', value: label })
  const nodes = recordArray(payload.nodes)
  const edges = recordArray(payload.edges)
  const pools = recordArray(payload.pools)
  const lanes = recordArray(payload.lanes)
  const roles = recordArray(payload.roles)
  const tables = recordArray(payload.tables)
  const milestones = recordArray(payload.milestones)
  const tasks = recordArray(payload.tasks)
  if (pools.length) facts.push({ label: 'Pools', value: `${pools.length} — ${pools.slice(0, 4).map((item) => stringValue(item.name) || stringValue(item.label) || 'Participant').join(', ')}` })
  if (lanes.length) facts.push({ label: 'Lanes', value: `${lanes.length} — ${lanes.slice(0, 5).map((item) => stringValue(item.name) || stringValue(item.label) || 'Role').join(', ')}` })
  if (roles.length) facts.push({ label: 'Roles', value: `${roles.length} — ${roles.slice(0, 5).map((item) => stringValue(item.name) || stringValue(item.label) || 'Role').join(', ')}` })
  if (nodes.length) {
    const labels = nodes.slice(0, 5).map((node) => stringValue(node.label) || stringValue(node.name) || NODE_TYPE_LABELS[stringValue(node.node_type)] || 'Element')
    facts.push({ label: 'Elements', value: `${nodes.length} — ${labels.join(', ')}${nodes.length > labels.length ? ` +${nodes.length - labels.length} more` : ''}` })
  }
  if (edges.length) facts.push({ label: 'Connections', value: `${edges.length} directed ${operation.domain === 'bpmn' ? 'sequence flow' : 'connection'}${edges.length === 1 ? '' : 's'}` })
  if (tables.length) facts.push({ label: 'Tables', value: `${tables.length} — ${tables.slice(0, 5).map((item) => stringValue(item.name) || 'Table').join(', ')}` })
  if (milestones.length) facts.push({ label: 'Milestones', value: String(milestones.length) })
  if (tasks.length) facts.push({ label: 'Tasks', value: String(tasks.length) })
  const content = stringValue(payload.content) || stringValue(payload.markdown)
  if (content) facts.push({ label: 'Document', value: `${content.split(/\s+/).filter(Boolean).length} words` })
  return facts
}

function reviewSections(payload: Record<string, unknown>) {
  return recordArray(payload.review_sections).map((section, index) => ({
    title: stringValue(section.title) || stringValue(section.label) || `Review detail ${index + 1}`,
    summary: stringValue(section.summary) || stringValue(section.description),
    items: Array.isArray(section.items) ? section.items.map((item) => typeof item === 'string' ? item : '').filter(Boolean) : [],
  }))
}

function proposalOutcome(proposal: ChangeProposal, automatic: boolean, undone: boolean) {
  if (undone) return { icon: '↶', title: 'Agent changes undone', hint: 'The earlier project version was restored' }
  if (proposal.status === 'applied') return { icon: '✓', title: 'Changes applied', hint: automatic ? 'Applied automatically' : 'Applied successfully' }
  if (proposal.status === 'applying') return { icon: '↻', title: 'Applying changes…', hint: automatic ? 'Applying automatically' : 'Applying approved changes' }
  if (proposal.status === 'failed') return { icon: '!', title: 'Couldn’t apply the change', hint: 'No project changes were made' }
  if (proposal.status === 'rejected') return { icon: '–', title: 'Change not applied', hint: 'The proposal was rejected' }
  return { icon: '◇', title: 'Ready to review', hint: 'Review the proposed change before applying it' }
}

export function ChangeProposalCard({ proposal, activeBoardId = '', activeBoardName = '', automatic = false, undone = false, ariaLabel = 'Project change', detailsLabel = 'Change details', explanation, runDetails, actions }: ChangeProposalCardProps) {
  const [detailsOpen, setDetailsOpen] = useState(false)
  const openButton = useRef<HTMLButtonElement>(null)
  const operations = normalizedOperations(proposal)
  const domains = [...new Set(operations.map((operation) => operation.domain))]
  const sections = reviewSections(proposal.payload)
  const outcome = proposalOutcome(proposal, automatic, undone)
  const scopeLabel = domains.length === 1 ? domainLabel(domains[0]) : `${domains.length} project areas`
  const countLabel = `${operations.length} ${operations.length === 1 ? 'change' : 'changes'}`
  const closeDetails = () => {
    setDetailsOpen(false)
    window.setTimeout(() => openButton.current?.focus(), 0)
  }
  useEffect(() => {
    if (!detailsOpen) return
    const closeOnEscape = (event: KeyboardEvent) => { if (event.key === 'Escape') closeDetails() }
    window.addEventListener('keydown', closeOnEscape)
    return () => window.removeEventListener('keydown', closeOnEscape)
  }, [detailsOpen])

  return <>
    <section className={`ai-chat-proposal ai-chat-proposal--${proposal.status}`} aria-label={ariaLabel}>
      <span className="ai-chat-proposal__status-icon" aria-hidden="true">{outcome.icon}</span>
      <header><strong>{outcome.title}</strong><small>{outcome.hint}</small></header>
      <p>{scopeLabel}<span aria-hidden="true"> · </span>{countLabel}</p>
      <div className="ai-chat-proposal__actions">
        <button ref={openButton} type="button" className="ai-chat-proposal__details" aria-haspopup="dialog" onClick={() => setDetailsOpen(true)}>Details</button>
        {actions}
      </div>
    </section>
    {detailsOpen && <div className="ai-chat-change-modal-backdrop" onMouseDown={(event) => { if (event.currentTarget === event.target) closeDetails() }}>
      <section className="ai-chat-change-modal" role="dialog" aria-modal="true" aria-label={detailsLabel}>
        <header><div><small>{detailsLabel}</small><h3>{proposal.summary}</h3></div><button type="button" aria-label="Close change details" autoFocus onClick={closeDetails}>×</button></header>
        <div className="ai-chat-change-modal__body">
          {explanation && <section className="ai-chat-change-modal__explanation"><h4>AI summary</h4>{explanation}</section>}
          {sections.map((section) => <section key={section.title}><h4>{section.title}</h4>{section.summary && <p>{section.summary}</p>}{section.items.length > 0 && <ul className="ai-change-review-items">{section.items.map((item) => <li key={item}>{item}</li>)}</ul>}</section>)}
          {domains.map((domain) => <section key={domain}><h4>{domainLabel(domain)}</h4><div className="ai-change-operation-details">{operations.filter((operation) => operation.domain === domain).map((operation, index) => {
            const facts = operationFacts(operation, activeBoardId, activeBoardName)
            const nodes = recordArray(operation.payload?.nodes)
            const edges = recordArray(operation.payload?.edges)
            const nodesByKey = new Map(nodes.map((node) => [stringValue(node.key) || stringValue(node.id), stringValue(node.label) || stringValue(node.name) || NODE_TYPE_LABELS[stringValue(node.node_type)] || 'Element']))
            return <article key={`${operation.operation}:${operation.sequence ?? index}`}><header><strong>{operation.summary || operationLabel(operation.operation)}</strong><small>{operationLabel(operation.operation)}</small></header>{facts.length > 0 && <dl>{facts.map((fact) => <div key={fact.label}><dt>{fact.label}</dt><dd>{fact.value}</dd></div>)}</dl>}{nodes.length > 0 && <ol>{nodes.map((node, nodeIndex) => <li key={stringValue(node.key) || stringValue(node.id) || String(nodeIndex)}><strong>{stringValue(node.label) || stringValue(node.name) || 'Untitled element'}</strong><span>{NODE_TYPE_LABELS[stringValue(node.node_type)] || humanize(stringValue(node.node_type) || 'Element')}</span></li>)}</ol>}{edges.length > 0 && <ul>{edges.map((edge, edgeIndex) => <li key={`${stringValue(edge.source_key) || stringValue(edge.source)}:${stringValue(edge.target_key) || stringValue(edge.target)}:${edgeIndex}`}><strong>{nodesByKey.get(stringValue(edge.source_key) || stringValue(edge.source)) || 'Source element'}</strong><span aria-hidden="true">→</span><strong>{nodesByKey.get(stringValue(edge.target_key) || stringValue(edge.target)) || 'Target element'}</strong>{stringValue(edge.label) && <small>{stringValue(edge.label)}</small>}</li>)}</ul>}</article>
          })}</div></section>)}
          {proposal.validation_reports?.length ? <section aria-label="Validation summary"><h4>Validation</h4><ul className="ai-change-review-items">{proposal.validation_reports.map((report, index) => {
            const domain = typeof report.domain === 'string' ? report.domain : domains[index] || 'project'
            const valid = report.valid !== false
            return <li key={`${domain}:${index}`}>{valid ? '✓' : '⚠'} {domainLabel(domain)} — {valid ? 'validated successfully' : 'needs attention before it can be applied'}</li>
          })}</ul></section> : null}
          {runDetails && <section aria-label="Run details"><h4>Run details</h4><dl className="ai-chat-run-details">
            <div><dt>Status</dt><dd>{runDetails.status}</dd></div>
            <div><dt>Elapsed</dt><dd>{runDetails.elapsed}</dd></div>
            <div><dt>Usage</dt><dd>{runDetails.usage}</dd></div>
            {runDetails.error && <div><dt>Reason</dt><dd>{runDetails.error}</dd></div>}
          </dl></section>}
        </div>
        <footer><button type="button" onClick={closeDetails}>Done</button></footer>
      </section>
    </div>}
  </>
}
