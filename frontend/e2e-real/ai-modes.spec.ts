import { mkdirSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { expect, test, type Page, type TestInfo } from '@playwright/test'

const projectUrl = process.env.REAL_AI_PROJECT_URL || ''
const ordinaryCreditCap = Number(process.env.REAL_AI_MAX_ORDINARY_CREDITS || 8)
const goalCreditCap = Number(process.env.REAL_AI_GOAL_CREDIT_CAP || 10)
const suiteCreditCap = Number(process.env.REAL_AI_MAX_SUITE_CREDITS || 96)
const providerCallCap = Number(process.env.REAL_AI_MAX_PROVIDER_CALLS || 24)
const providerTokenCountCallCap = Number(process.env.REAL_AI_MAX_PROVIDER_TOKEN_COUNT_CALLS || 24)
const actualCostCap = Number(process.env.REAL_AI_MAX_ACTUAL_COST_USD || 0.25)
const expectedModel = process.env.REAL_AI_EXPECTED_MODEL || 'gpt-5.6-luna'
const expectedDepth = process.env.REAL_AI_EXPECTED_DEPTH || 'low'
const expectedPlatformModel = process.env.REAL_AI_EXPECTED_PLATFORM_MODEL || 'gpt-5.6-terra'
const expectedPlatformDepth = process.env.REAL_AI_EXPECTED_PLATFORM_DEPTH || 'medium'
const expectedSpecialistOrchestration = process.env.REAL_AI_EXPECT_SPECIALIST_ORCHESTRATION !== 'false'
const expectedCanonicalBpmn = process.env.REAL_AI_EXPECT_CANONICAL_BPMN !== 'false'
const artifactDirectory = process.env.REAL_AI_ARTIFACT_DIR || ''
const sourceCommitSha = process.env.REAL_AI_SOURCE_COMMIT_SHA || ''
const sourceDirty = process.env.REAL_AI_SOURCE_DIRTY === 'true'
const sourceDirtyEntryCount = Number(process.env.REAL_AI_SOURCE_DIRTY_ENTRY_COUNT || 0)

type JsonObject = Record<string, any>

type SpecialistGold = {
  key: string
  domain: 'bpmn' | 'org_chart' | 'dbml' | 'timeline' | 'docs' | 'generic_canvas'
  prompt: string
  expectedTerms: RegExp[]
  minimumPrimary: number
  minimumRelationships: number
}

const SPECIALIST_GOLD_MATRIX: SpecialistGold[] = [
  {
    key: 'bpmn-refund', domain: 'bpmn', minimumPrimary: 6, minimumRelationships: 5,
    prompt: 'Create a BPMN process for a shop customer refund. Include receiving the request, checking eligibility, an eligible/not-eligible decision, refund and rejection outcomes. Make sensible assumptions and ask no questions.',
    expectedTerms: [/refund/i, /eligib/i, /reject|declin|not eligible/i],
  },
  {
    key: 'bpmn-order', domain: 'bpmn', minimumPrimary: 8, minimumRelationships: 7,
    prompt: 'Create a BPMN process for an online order from payment authorisation through inventory allocation and dispatch. Include payment failure and out-of-stock outcomes. Make a best guess and ask no questions.',
    expectedTerms: [/payment/i, /inventory|stock/i, /dispatch/i],
  },
  {
    key: 'org-retail', domain: 'org_chart', minimumPrimary: 5, minimumRelationships: 4,
    prompt: 'Create an organisation structure for a small pizza shop with an owner, store manager, kitchen team, customer service team and delivery team. Show clear reporting lines. Ask no questions.',
    expectedTerms: [/owner/i, /store manager/i, /kitchen/i, /delivery/i],
  },
  {
    key: 'org-saas', domain: 'org_chart', minimumPrimary: 6, minimumRelationships: 5,
    prompt: 'Create an organisational structure for a growing SaaS company with a CEO, product, engineering, sales, customer success and finance leadership. Include sensible teams under each leader. Ask no questions.',
    expectedTerms: [/ceo|chief executive officer/i, /engineering/i, /sales/i, /customer success/i],
  },
  {
    key: 'dbml-retail', domain: 'dbml', minimumPrimary: 5, minimumRelationships: 4,
    prompt: 'Create a DBML data model for customers, products, orders, order items and payments. Include primary keys, useful fields and valid relationships. Make sensible assumptions and ask no questions.',
    expectedTerms: [/customers?/i, /products?/i, /order.?items?/i, /payments?/i],
  },
  {
    key: 'dbml-projects', domain: 'dbml', minimumPrimary: 6, minimumRelationships: 5,
    prompt: 'Create a DBML data model for workspaces, users, projects, tasks, comments and project membership. Include primary keys and valid foreign keys. Ask no questions.',
    expectedTerms: [/workspaces?/i, /projects?/i, /tasks?/i, /comments?/i, /members?/i],
  },
  {
    key: 'timeline-retail', domain: 'timeline', minimumPrimary: 5, minimumRelationships: 3,
    prompt: 'Create a two-week timeline for opening a small retail shop. Include planning, supplier setup, staff training, launch preparation and opening day, with sensible dependencies. Ask no questions.',
    expectedTerms: [/plan(?:ning)?/i, /supplier/i, /train(?:ing)?/i, /opening/i],
  },
  {
    key: 'timeline-migration', domain: 'timeline', minimumPrimary: 6, minimumRelationships: 4,
    prompt: 'Create a six-week software migration timeline covering discovery, data migration, integration testing, user acceptance, cutover and post-migration support. Include dependencies and milestones.',
    expectedTerms: [/discover/i, /migrat/i, /test|accept/i, /cutover/i],
  },
  {
    key: 'docs-runbook', domain: 'docs', minimumPrimary: 6, minimumRelationships: 0,
    prompt: 'Create a concise incident-response runbook with severity classification, initial triage, communication, containment, recovery and retrospective sections. Ask no questions.',
    expectedTerms: [/sever/i, /triage/i, /contain/i, /recover/i, /retrospect|post.incident/i],
  },
  {
    key: 'docs-onboarding', domain: 'docs', minimumPrimary: 5, minimumRelationships: 0,
    prompt: 'Create an employee onboarding guide covering preparation before day one, first-day access, first-week learning, role objectives and a 30-day review. Ask no questions.',
    expectedTerms: [/before.?day.?one|day.?one/i, /first.?day|access/i, /first.?week/i, /30.day/i],
  },
  {
    key: 'canvas-architecture', domain: 'generic_canvas', minimumPrimary: 5, minimumRelationships: 4,
    prompt: 'Create a system architecture diagram containing a web application, API, worker service, relational database and message queue. Connect them with sensible labelled relationships. Ask no questions.',
    expectedTerms: [/web/i, /api/i, /worker/i, /database/i, /queue/i],
  },
  {
    key: 'canvas-journey', domain: 'generic_canvas', minimumPrimary: 5, minimumRelationships: 4,
    prompt: 'Create a customer-support journey diagram from initial contact through triage, self-service, agent escalation and resolution. Include meaningful decision and outcome connections. Ask no questions.',
    expectedTerms: [/contact/i, /triage/i, /self.?service/i, /escalat/i, /resolution/i],
  },
]

async function chooseControlOption(page: Page, control: string, option: string | RegExp) {
  const trigger = page.getByRole('button', { name: control })
  await trigger.click()
  const listbox = page.getByRole('listbox', { name: `${control} options` })
  await expect(listbox).toBeVisible()
  const candidate = listbox.getByRole('option', { name: option }).first()
  await expect(candidate).toBeVisible()
  await candidate.click()
  await expect(trigger).toHaveAttribute('aria-expanded', 'false')
}

async function startNewChat(page: Page) {
  await page.getByRole('button', { name: 'Start new chat' }).click()
  await expect(page.getByLabel('Message Costruct AI')).toBeFocused()
}

async function send(page: Page, message: string) {
  const composer = page.getByLabel('Message Costruct AI')
  await composer.fill(message)
  await page.getByRole('button', { name: 'Send message' }).click()
}

async function waitForCompletedRun(page: Page, projectId: string) {
  const assistant = page.locator('.ai-chat-message--assistant').last()
  await expect(assistant).toBeVisible()
  const footer = assistant.locator('footer').last()
  await expect.poll(
    async () => footer.innerText(),
    { message: 'AI run did not reach a terminal state', timeout: 120_000 },
  ).toMatch(/Complete|Failed|Cancelled|Rejected/i)
  const creditText = await footer.innerText()
  if (/Failed|Cancelled|Rejected/i.test(creditText)) {
    const runs = await apiGet<JsonObject[]>(page, `/api/v1/projects/${projectId}/agent-runs`)
    const latest = [...runs].sort((left, right) => String(right.created_at).localeCompare(String(left.created_at)))[0]
    const detail = latest?.id
      ? await apiGet<JsonObject>(page, `/api/v1/projects/${projectId}/agent-runs/${latest.id}`)
      : latest
    const diagnostic = String(detail?.error || detail?.result?.summary || 'No server diagnostic was recorded')
    throw new Error(`AI run reached ${creditText.replace(/\s+/g, ' ').trim()}: ${diagnostic.slice(0, 1500)}`)
  }
  expect(creditText).toMatch(/Complete/i)
  const consumed = Number(creditText.match(/([0-9]+)\s*\/\s*([0-9]+)\s*credits/i)?.[1] || 0)
  expect(consumed).toBeLessThanOrEqual(ordinaryCreditCap)
  return assistant
}

async function configureCheapModel(page: Page) {
  await chooseControlOption(page, 'AI model', /Luna/i)
  await chooseControlOption(page, 'Depth', /^low$/i)
  await expect(page.getByRole('button', { name: 'AI model' })).toContainText(/Luna/i)
  await expect(page.getByRole('button', { name: 'Depth' })).toContainText(/low/i)
}

async function apiGet<T extends JsonObject | JsonObject[]>(page: Page, path: string): Promise<T> {
  return page.evaluate(async (requestPath) => {
    const token = sessionStorage.getItem('costruct-token') || ''
    const response = await fetch(requestPath, { headers: { Authorization: `Bearer ${token}` } })
    if (!response.ok) {
      const body = await response.text()
      throw new Error(`Evidence request ${requestPath} failed (${response.status}): ${body.slice(0, 500)}`)
    }
    return response.json()
  }, path)
}

async function apiWrite<T extends JsonObject>(page: Page, path: string, method: 'POST' | 'PATCH', body: JsonObject): Promise<T> {
  return page.evaluate(async ({ requestPath, requestMethod, requestBody }) => {
    const token = sessionStorage.getItem('costruct-token') || ''
    const response = await fetch(requestPath, {
      method: requestMethod,
      headers: { Authorization: `Bearer ${token}`, 'content-type': 'application/json' },
      body: JSON.stringify(requestBody),
    })
    if (!response.ok) {
      const responseBody = await response.text()
      throw new Error(`Evidence request ${requestMethod} ${requestPath} failed (${response.status}): ${responseBody.slice(0, 500)}`)
    }
    return response.json()
  }, { requestPath: path, requestMethod: method, requestBody: body })
}

async function snapshot(page: Page, boardId: string) {
  return apiGet<JsonObject>(page, `/api/v1/boards/${boardId}/snapshot`)
}

function durableSnapshotContent(value: JsonObject) {
  const keys = [
    'nodes', 'edges', 'bpmnDefinitions', 'timelines', 'timelineTasks',
    'timelineDependencies', 'tasks', 'assignments',
  ]
  return Object.fromEntries(keys.map((key) => [key, value[key] || []]))
}

async function latestCompletedDomainRun(page: Page, projectId: string, domain: string) {
  const runs = await apiGet<JsonObject[]>(page, `/api/v1/projects/${projectId}/agent-runs`)
  const details = await Promise.all(runs.map((run) => apiGet<JsonObject>(page, `/api/v1/projects/${projectId}/agent-runs/${run.id}`)))
  const matches = details
    .filter((run) => (
      run.status === 'completed'
      && run.result?.applied_version_id
      && (run.orchestration_steps || []).some((step: JsonObject) => step.domain === domain && step.status === 'completed')
    ))
    .sort((left, right) => String(right.created_at).localeCompare(String(left.created_at)))
  expect(matches.length, `No completed, applied ${domain} run was recorded`).toBeGreaterThan(0)
  return matches[0]
}

type Rect = { x: number, y: number, width: number, height: number }

const lower = (value: unknown) => String(value || '').trim().toLocaleLowerCase()

function rect(node: JsonObject): Rect {
  return {
    x: Number(node.x),
    y: Number(node.y),
    width: Number(node.width),
    height: Number(node.height),
  }
}

function validRect(value: Rect) {
  return [value.x, value.y, value.width, value.height].every(Number.isFinite)
    && value.width > 0
    && value.height > 0
}

function containsRect(parent: JsonObject, child: JsonObject, tolerance = 1) {
  const outer = rect(parent)
  const inner = rect(child)
  return validRect(outer) && validRect(inner)
    && inner.x >= outer.x - tolerance
    && inner.y >= outer.y - tolerance
    && inner.x + inner.width <= outer.x + outer.width + tolerance
    && inner.y + inner.height <= outer.y + outer.height + tolerance
}

function rectanglesOverlap(left: JsonObject, right: JsonObject, tolerance = 1) {
  const a = rect(left)
  const b = rect(right)
  if (!validRect(a) || !validRect(b)) return true
  return Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x) > tolerance
    && Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y) > tolerance
}

function siblingOverlapViolations(nodes: JsonObject[], label: string) {
  const violations: string[] = []
  const byParent = new Map<string, JsonObject[]>()
  for (const node of nodes) {
    const parent = String(node.parent_node_id || '')
    const siblings = byParent.get(parent) || []
    siblings.push(node)
    byParent.set(parent, siblings)
  }
  for (const siblings of byParent.values()) {
    for (let left = 0; left < siblings.length; left += 1) {
      for (let right = left + 1; right < siblings.length; right += 1) {
        if (rectanglesOverlap(siblings[left], siblings[right])) {
          violations.push(`${label} overlap: ${siblings[left].id} / ${siblings[right].id}`)
        }
      }
    }
  }
  return violations
}

function routingViolations(edges: JsonObject[], label: string) {
  const violations: string[] = []
  for (const edge of edges) {
    const waypoints = Array.isArray(edge.waypoints) ? edge.waypoints : []
    if (!['smoothstep', 'orthogonal'].includes(String(edge.routing))) violations.push(`${label} ${edge.id} is not elbow-routed`)
    if (!String(edge.source?.port || '')) violations.push(`${label} ${edge.id} has no source port`)
    if (!String(edge.target?.port || '')) violations.push(`${label} ${edge.id} has no target port`)
    if (waypoints.some((point: JsonObject) => !Number.isFinite(Number(point?.x)) || !Number.isFinite(Number(point?.y)))) {
      violations.push(`${label} ${edge.id} has a non-numeric waypoint`)
    }
  }
  return violations
}

function bpmnEvidence(value: JsonObject, expectedVersionId = '') {
  const canvasNodes = value.nodes as JsonObject[]
  const canvasEdges = value.edges as JsonObject[]
  const definitions = value.bpmnDefinitions as JsonObject[]
  const audits = definitions.map((definition) => {
    const violations: string[] = []
    const processModelObjectId = String(definition.processModelObjectId || '')
    const processRoot = canvasNodes.find((node) => (
      String(node.model_object_id || '') === processModelObjectId
      && node.node_type === 'bpmnContainer'
    ))
    const definitionNodeIds = new Set<string>(processRoot ? [String(processRoot.id)] : [])
    let discovered = true
    while (discovered) {
      discovered = false
      for (const node of canvasNodes) {
        const id = String(node.id)
        if (!definitionNodeIds.has(id) && definitionNodeIds.has(String(node.parent_node_id || ''))) {
          definitionNodeIds.add(id)
          discovered = true
        }
      }
    }
    const definitionCanvasNodes = canvasNodes.filter((node) => definitionNodeIds.has(String(node.id)))
    const definitionCanvasEdges = canvasEdges.filter((edge) => (
      definitionNodeIds.has(String(edge.source_node_id))
      && definitionNodeIds.has(String(edge.target_node_id))
    ))
    const document = definition.semanticDocument || {}
    const process = document.process || {}
    const pools = Array.isArray(document.pools) ? document.pools as JsonObject[] : []
    const lanes = Array.isArray(document.lanes) ? document.lanes as JsonObject[] : []
    const semanticNodes = Array.isArray(document.nodes) ? document.nodes as JsonObject[] : []
    const flows = Array.isArray(document.flows) ? document.flows as JsonObject[] : []
    const processKey = String(process.key || '')
    if (!processKey || !String(process.name || '').trim()) {
      violations.push('Primary BPMN process has no stable key or visible name')
    }

    const laneByKey = new Map(lanes.map((lane) => [String(lane.key), lane]))
    const participantKeys = new Set(pools.map((pool) => String(pool.key)))
    const nodeByKey = new Map([
      [processKey, process],
      ...pools.map((pool) => [String(pool.key), pool] as [string, JsonObject]),
      ...semanticNodes.map((node) => [String(node.key), node] as [string, JsonObject]),
    ])
    const canvasBySemanticKey = new Map(
      definitionCanvasNodes
        .filter((node) => node.payload?.bpmn_semantic_key)
        .map((node) => [String(node.payload.bpmn_semantic_key), node]),
    )
    const placedSemanticKeys = definitionCanvasNodes
      .filter((node) => node.payload?.bpmn_semantic_key)
      .map((node) => String(node.payload.bpmn_semantic_key))
    if (new Set(placedSemanticKeys).size !== placedSemanticKeys.length) {
      violations.push('Canvas contains duplicate BPMN semantic-key placements')
    }
    const participantForNode = (node: JsonObject) => {
      if (String(node.key || '') === processKey) return processKey
      if (participantKeys.has(String(node.key || ''))) return String(node.key)
      const lane = laneByKey.get(String(node.lane_key || ''))
      return String(lane?.pool_key || node.pool_key || processKey)
    }
    const flowNodeTypes = new Set([
      'bpmnStartEvent', 'bpmnIntermediateEvent', 'bpmnBoundaryEvent', 'bpmnEndEvent',
      'bpmnTask', 'bpmnSubProcess', 'bpmnCallActivity', 'bpmnGateway',
    ])
    const processFlowNodes = semanticNodes.filter((node) => (
      flowNodeTypes.has(String(node.node_type)) && participantForNode(node) === processKey
    ))
    for (const node of processFlowNodes.filter((candidate) => candidate.lane_key)) {
      const lane = laneByKey.get(String(node.lane_key))
      if (!lane || String(lane.pool_key || processKey) !== processKey) {
        violations.push(`Process flow node ${node.key} references a missing or foreign lane`)
        continue
      }
      const canvasNode = canvasBySemanticKey.get(String(node.key))
      const canvasLane = canvasBySemanticKey.get(String(lane.key))
      if (!canvasNode || !canvasLane) {
        violations.push(`Canvas placement is missing for lane-assigned node ${node.key}`)
      } else {
        if (String(canvasNode.payload?.bpmn_lane_id || '') !== String(canvasLane.id)) {
          violations.push(`Canvas node ${node.key} does not retain its canonical lane reference`)
        }
        if (!containsRect(canvasLane, canvasNode)) violations.push(`Canvas node ${node.key} is clipped outside lane ${lane.key}`)
      }
    }

    const sequenceFlows = flows.filter((flow) => flow.flow_kind === 'sequence')
    const messageFlows = flows.filter((flow) => flow.flow_kind === 'message')
    const incomingSequence = new Map<string, JsonObject[]>()
    const outgoingSequence = new Map<string, JsonObject[]>()
    for (const flow of flows) {
      const source = nodeByKey.get(String(flow.source_key))
      const target = nodeByKey.get(String(flow.target_key))
      if (!source || !target) {
        violations.push(`Flow ${flow.key} has a dangling semantic endpoint`)
        continue
      }
      const sourceParticipant = participantForNode(source)
      const targetParticipant = participantForNode(target)
      if (flow.flow_kind === 'sequence') {
        if (sourceParticipant !== targetParticipant) violations.push(`Sequence flow ${flow.key} crosses participants`)
        const outgoing = outgoingSequence.get(String(flow.source_key)) || []
        outgoing.push(flow)
        outgoingSequence.set(String(flow.source_key), outgoing)
        const incoming = incomingSequence.get(String(flow.target_key)) || []
        incoming.push(flow)
        incomingSequence.set(String(flow.target_key), incoming)
      }
      if (flow.flow_kind === 'message' && sourceParticipant === targetParticipant) {
        violations.push(`Message flow ${flow.key} does not cross participants`)
      }
    }
    if (sequenceFlows.length < 4) violations.push('BPMN process has fewer than four sequence flows')

    const starts = processFlowNodes.filter((node) => node.node_type === 'bpmnStartEvent')
    const ends = processFlowNodes.filter((node) => node.node_type === 'bpmnEndEvent')
    const gateways = processFlowNodes.filter((node) => node.node_type === 'bpmnGateway')
    if (starts.length !== 1) violations.push(`Primary process has ${starts.length} start events, expected one`)
    if (ends.length < 1) violations.push('Primary process has no end event')
    if (gateways.length < 1) violations.push('Primary process decision gateway is missing')
    for (const start of starts) {
      if ((incomingSequence.get(String(start.key)) || []).length) violations.push(`Start event ${start.key} has incoming sequence flow`)
      if (!(outgoingSequence.get(String(start.key)) || []).length) violations.push(`Start event ${start.key} has no outgoing sequence flow`)
    }
    for (const end of ends) {
      if ((outgoingSequence.get(String(end.key)) || []).length) violations.push(`End event ${end.key} has outgoing sequence flow`)
      if (!(incomingSequence.get(String(end.key)) || []).length) violations.push(`End event ${end.key} has no incoming sequence flow`)
    }
    for (const gateway of gateways) {
      const branches = outgoingSequence.get(String(gateway.key)) || []
      if (branches.length < 2) violations.push(`Gateway ${gateway.key} has fewer than two outgoing branches`)
      if (['exclusive', 'inclusive'].includes(String(gateway.gateway_type))) {
        for (const branch of branches) {
          if (!branch.name && !branch.condition && branch.is_default !== true) {
            violations.push(`Gateway branch ${branch.key} has no decision label, condition or default marker`)
          }
        }
      }
    }

    const processCanvas = canvasBySemanticKey.get(processKey)
    if (!processCanvas || processCanvas.node_type !== 'bpmnContainer') {
      violations.push('Primary process canvas container is missing')
    } else {
      if (String(processCanvas.payload?.bpmn_process_container_id || '') !== String(processCanvas.id)) {
        violations.push('Primary process canvas container lost its canonical self reference')
      }
      const immediateChildren = definitionCanvasNodes.filter((node) => String(node.parent_node_id || '') === String(processCanvas.id))
      for (const child of immediateChildren) {
        if (!containsRect(processCanvas, child)) violations.push(`Participant child ${child.id} is clipped outside the primary process`)
      }
      violations.push(...siblingOverlapViolations(immediateChildren, 'BPMN participant child'))
    }
    for (const pool of pools) {
      const canvasPool = canvasBySemanticKey.get(String(pool.key))
      if (!canvasPool || canvasPool.node_type !== 'bpmnPool') {
        violations.push(`Participant pool ${pool.key} has no canonical canvas placement`)
        continue
      }
      if (!processCanvas || String(canvasPool.parent_node_id || '') !== String(processCanvas.id) || !containsRect(processCanvas, canvasPool)) {
        violations.push(`Participant pool ${pool.key} is clipped or detached from the primary collaboration`)
      }
      if (String(canvasPool.payload?.bpmn_process_container_id || '') !== String(processCanvas?.id || '')) {
        violations.push(`Participant pool ${pool.key} lost its process-container reference`)
      }
      const poolChildren = definitionCanvasNodes.filter((node) => String(node.parent_node_id || '') === String(canvasPool.id))
      for (const child of poolChildren) {
        if (!containsRect(canvasPool, child)) violations.push(`Participant pool child ${child.id} is clipped outside ${pool.key}`)
      }
      violations.push(...siblingOverlapViolations(poolChildren, `BPMN pool ${pool.key}`))
    }
    for (const node of semanticNodes) {
      const canvasNode = canvasBySemanticKey.get(String(node.key))
      const parentKey = (
        node.node_type === 'bpmnBoundaryEvent' && node.attached_to_key
          ? node.attached_to_key
          : node.parent_subprocess_key || node.lane_key || node.pool_key || processKey
      )
      const canvasParent = canvasBySemanticKey.get(String(parentKey))
      if (!canvasNode || !canvasParent) {
        violations.push(`Canvas placement or parent is missing for BPMN node ${node.key}`)
        continue
      }
      if (String(canvasNode.parent_node_id || '') !== String(canvasParent.id)
        || (node.node_type !== 'bpmnBoundaryEvent' && !containsRect(canvasParent, canvasNode))) {
        violations.push(`BPMN node ${node.key} is detached or clipped outside its semantic parent`)
      }
      if (String(canvasNode.payload?.bpmn_process_container_id || '') !== String(processCanvas?.id || '')) {
        violations.push(`BPMN node ${node.key} lost its process-container reference`)
      }
      if (node.lane_key) {
        const canvasLane = canvasBySemanticKey.get(String(node.lane_key))
        if (!canvasLane || String(canvasNode.payload?.bpmn_lane_id || '') !== String(canvasLane.id)) {
          violations.push(`BPMN node ${node.key} lost its lane reference`)
        }
      }
    }
    for (const lane of lanes) {
      const canvasLane = canvasBySemanticKey.get(String(lane.key))
      const canvasParent = canvasBySemanticKey.get(String(lane.pool_key || processKey))
      if (!canvasLane || !canvasParent || !containsRect(canvasParent, canvasLane)) {
        violations.push(`Lane ${lane.key} is missing or clipped outside its participant`)
      } else if (String(canvasLane.parent_node_id || '') !== String(canvasParent.id)
        || String(canvasLane.payload?.bpmn_process_container_id || '') !== String(processCanvas?.id || '')) {
        violations.push(`Lane ${lane.key} lost its canonical parent/process reference`)
      }
      const laneChildren = definitionCanvasNodes.filter((node) => String(node.parent_node_id || '') === String(canvasLane?.id || ''))
      violations.push(...siblingOverlapViolations(laneChildren, `BPMN lane ${lane.key}`))
    }

    const semanticFlowKeys = new Set(flows.map((flow) => String(flow.key)))
    const relevantCanvasEdges = definitionCanvasEdges.filter((edge) => semanticFlowKeys.has(String(edge.style?.bpmn_semantic_key || '')))
    const canvasEdgeByKey = new Map(relevantCanvasEdges.map((edge) => [String(edge.style?.bpmn_semantic_key), edge]))
    for (const flow of flows) {
      const edge = canvasEdgeByKey.get(String(flow.key))
      if (!edge) {
        violations.push(`Canvas edge is missing for BPMN flow ${flow.key}`)
      } else if (String(edge.style?.bpmnFlowKind || '') !== String(flow.flow_kind)) {
        violations.push(`Canvas edge ${flow.key} lost its flow kind`)
      } else {
        const sourceCanvas = canvasBySemanticKey.get(String(flow.source_key))
        const targetCanvas = canvasBySemanticKey.get(String(flow.target_key))
        if (!sourceCanvas || !targetCanvas
          || String(edge.source_node_id) !== String(sourceCanvas.id)
          || String(edge.target_node_id) !== String(targetCanvas.id)) {
          violations.push(`Canvas edge ${flow.key} does not retain its semantic endpoints`)
        }
      }
    }
    violations.push(...routingViolations(relevantCanvasEdges, 'BPMN flow'))

    const report = definition.validationReport || {}
    const canonical = String(definition.canonicalXml || '')
    const semanticSha256 = String(report.semantic_sha256 || '')
    const xsdValidation = report.xsd_validation || {}
    const diValidation = report.di_validation || {}
    const semanticRoundTrip = report.semantic_round_trip || {}
    const validationPasses = definition.standardVersion === '2.0.2'
      && definition.conformanceClass === 'process_modeling'
      && report.pre_validation?.valid === true
      && report.post_validation?.valid === true
      && report.xml_validation?.valid === true
      && report.xml_validation?.phase === 'xml_di'
      && xsdValidation.performed === true
      && String(xsdValidation.validator || '').startsWith('omg-bpmn-2.0.2-dtc-10-05-04:')
      && /^https:\/\//.test(String(xsdValidation.normative_schema_url || ''))
      && diValidation.passed === true
      && Array.isArray(diValidation.error_codes)
      && diValidation.error_codes.length === 0
      && Number(diValidation.shape_count) >= semanticNodes.length + lanes.length + pools.length + 1
      && Number(diValidation.edge_count) >= flows.length
      && semanticRoundTrip.passed === true
      && semanticSha256.length === 64
      && semanticRoundTrip.semantic_sha256 === semanticSha256
      && semanticRoundTrip.parsed_sha256 === semanticSha256
    if (!validationPasses) violations.push('Persisted BPMN semantic/XML/DI validation is not passing')
    if (!canonical.includes('bpmn:definitions') || !canonical.includes('bpmndi:BPMNDiagram')) {
      violations.push('Canonical BPMN 2.0 XML/DI is missing')
    }
    if (expectedVersionId && String(definition.validatedVersionId || '') !== expectedVersionId) {
      violations.push('Canonical BPMN definition is not linked to the currently applied project version')
    }
    return {
      definitionId: definition.id,
      validatedVersionId: definition.validatedVersionId,
      process: process.name,
      nodeNames: semanticNodes.map((node) => String(node.name || '')).filter(Boolean),
      flowNames: flows.map((flow) => String(flow.name || flow.condition || '')).filter(Boolean),
      pools: pools.map((pool) => pool.name),
      lanes: lanes.map((lane) => ({ name: lane.name, participant: lane.pool_key || processKey })),
      starts: starts.length,
      ends: ends.length,
      gateways: gateways.length,
      sequenceFlows: sequenceFlows.length,
      messageFlows: messageFlows.length,
      validationPasses,
      xsdValidation,
      diValidation,
      semanticRoundTrip,
      violations,
    }
  })
  return {
    pools: canvasNodes.filter((node) => node.node_type === 'bpmnPool').length,
    lanes: canvasNodes.filter((node) => node.node_type === 'bpmnLane').length,
    routed: canvasEdges.filter((edge) => edge.style?.bpmnFlow === true && ['smoothstep', 'orthogonal'].includes(edge.routing) && (edge.waypoints || []).length >= 2).length,
    definitions: definitions.length,
    validDefinitions: audits.filter((audit) => audit.validationPasses && audit.violations.length === 0).length,
    audits,
  }
}

function orgChartEvidence(value: JsonObject) {
  const nodes = value.nodes as JsonObject[]
  const edges = value.edges as JsonObject[]
  const charts = nodes.filter((node) => node.payload?.orgChart === true)
  const roles = nodes.filter((node) => node.payload?.orgChartRole === true)
  const reporting = edges.filter((edge) => edge.style?.orgChartReporting === true)
  const chartIds = new Set(charts.map((chart) => String(chart.id)))
  const chartByRole = new Map<string, string>()
  for (const role of roles) chartByRole.set(String(role.id), String(role.parent_node_id || role.payload?.orgChartId || ''))
  const globalViolations: string[] = []
  for (const role of roles) {
    const chartId = chartByRole.get(String(role.id)) || ''
    if (!chartIds.has(chartId)) globalViolations.push(`Role ${role.id} belongs to no live organisation chart`)
  }
  for (const edge of reporting) {
    const sourceChart = chartByRole.get(String(edge.source_node_id || '')) || ''
    const targetChart = chartByRole.get(String(edge.target_node_id || '')) || ''
    if (!sourceChart || !targetChart) globalViolations.push(`Reporting edge ${edge.id} has a non-role endpoint`)
    else if (sourceChart !== targetChart) globalViolations.push(`Reporting edge ${edge.id} crosses organisation charts`)
  }
  const audits = charts.map((chart) => {
    const violations: string[] = []
    if (chart.node_type !== 'container' || chart.payload?.semanticType !== 'organisation_chart') {
      violations.push(`Organisation chart ${chart.id} lost its canonical root semantics`)
    }
    if (String(chart.payload?.orgChartId || '') !== String(chart.id)) {
      violations.push(`Organisation chart ${chart.id} lost its self reference`)
    }
    const chartRoles = roles.filter((role) => chartByRole.get(String(role.id)) === String(chart.id))
    const roleIds = new Set(chartRoles.map((role) => String(role.id)))
    const chartEdges = reporting.filter((edge) => roleIds.has(String(edge.source_node_id)) || roleIds.has(String(edge.target_node_id)))
    const managerCount = new Map<string, number>()
    const adjacency = new Map<string, string[]>()
    for (const role of chartRoles) {
      if (!containsRect(chart, role)) violations.push(`Role ${role.id} is clipped outside chart ${chart.id}`)
      if (String(role.parent_node_id || '') !== String(chart.id) || String(role.payload?.orgChartId || '') !== String(chart.id)) {
        violations.push(`Role ${role.id} does not retain canonical chart ownership`)
      }
      if (role.node_type !== 'icon' || !String(role.payload?.roleKey || '').trim()) {
        violations.push(`Role ${role.id} lost its icon/role-key semantics`)
      }
      if (typeof role.payload?.modelObjectReference !== 'boolean' || !role.model_object_id) {
        violations.push(`Role ${role.id} is not linked to an inventory model object`)
      }
    }
    violations.push(...siblingOverlapViolations(chartRoles, `Organisation chart ${chart.id}`))
    for (const edge of chartEdges) {
      const source = String(edge.source_node_id || '')
      const target = String(edge.target_node_id || '')
      if (!roleIds.has(source) || !roleIds.has(target)) {
        violations.push(`Reporting edge ${edge.id} is dangling or crosses charts`)
        continue
      }
      if (source === target) violations.push(`Reporting edge ${edge.id} is self-referential`)
      managerCount.set(target, (managerCount.get(target) || 0) + 1)
      const reports = adjacency.get(source) || []
      reports.push(target)
      adjacency.set(source, reports)
    }
    for (const [roleId, count] of managerCount) {
      if (count > 1) violations.push(`Role ${roleId} has ${count} direct managers`)
    }
    const visiting = new Set<string>()
    const visited = new Set<string>()
    const visit = (roleId: string) => {
      if (visiting.has(roleId)) {
        violations.push(`Reporting cycle reaches role ${roleId}`)
        return
      }
      if (visited.has(roleId)) return
      visiting.add(roleId)
      for (const reportId of adjacency.get(roleId) || []) visit(reportId)
      visiting.delete(roleId)
      visited.add(roleId)
    }
    for (const roleId of roleIds) visit(roleId)
    violations.push(...routingViolations(chartEdges, 'Organisation reporting line'))
    for (const edge of chartEdges) {
      if (edge.directed !== true || edge.rewirable !== true) violations.push(`Reporting edge ${edge.id} is not directed and rewirable`)
      if (edge.source?.port !== 'bottom' || edge.target?.port !== 'top') violations.push(`Reporting edge ${edge.id} does not use bottom-to-top elbow ports`)
    }
    return {
      chartId: chart.id,
      name: chart.label?.text,
      roleNames: chartRoles.map((role) => String(role.label?.text || '')).filter(Boolean),
      roles: chartRoles.length,
      reportingLines: chartEdges.length,
      violations,
    }
  })
  return {
    charts: charts.length,
    roles: roles.length,
    reportingLines: reporting.length,
    validCharts: audits.filter((audit) => audit.violations.length === 0).length,
    globalViolations,
    audits,
  }
}

function dbmlTypeFamily(value: unknown) {
  const normalized = lower(value).replaceAll(/\s+/g, ' ')
  const base = normalized.split(/[\s([]/, 1)[0]
  if (['smallint', 'int', 'integer', 'bigint', 'serial', 'bigserial', 'decimal', 'numeric', 'real', 'float', 'double'].includes(base)) return 'numeric'
  if (['char', 'character', 'varchar', 'nvarchar', 'text', 'citext', 'string'].includes(base)) return 'text'
  if (['date', 'time', 'timestamp', 'timestamptz', 'datetime'].includes(base)) return 'temporal'
  if (['bool', 'boolean'].includes(base)) return 'boolean'
  if (['uuid', 'uniqueidentifier'].includes(base)) return 'uuid'
  if (['binary', 'varbinary', 'blob', 'bytea'].includes(base)) return 'binary'
  return normalized
}

function dbmlEvidence(value: JsonObject) {
  const nodes = value.nodes as JsonObject[]
  const edges = value.edges as JsonObject[]
  const databases = nodes.filter((node) => node.payload?.dbmlDatabase === true)
  const allTables = nodes.filter((node) => node.node_type === 'dbmlTable')
  const allRelationships = edges.filter((edge) => edge.style?.dbmlRelationship === true)
  const byId = new Map(nodes.map((node) => [String(node.id), node]))
  const databaseForNode = (node: JsonObject): string => {
    let cursor: JsonObject | undefined = node
    const seen = new Set<string>()
    while (cursor && !seen.has(String(cursor.id))) {
      seen.add(String(cursor.id))
      if (cursor.payload?.dbmlDatabase === true) return String(cursor.id)
      const explicit = String(cursor.payload?.dbmlDatabaseId || '')
      if (explicit) return explicit
      cursor = byId.get(String(cursor.parent_node_id || ''))
    }
    return ''
  }
  const databaseIds = new Set(databases.map((database) => String(database.id)))
  const tableIds = new Set(allTables.map((table) => String(table.id)))
  const globalViolations: string[] = []
  for (const node of nodes.filter((candidate) => ['dbmlTable', 'dbmlTableGroup'].includes(String(candidate.node_type)))) {
    if (!databaseIds.has(databaseForNode(node))) {
      globalViolations.push(`Managed DBML node ${node.id} belongs to no live database`)
    }
  }
  for (const edge of allRelationships) {
    const source = byId.get(String(edge.source_node_id || ''))
    const target = byId.get(String(edge.target_node_id || ''))
    if (!source || !target || !tableIds.has(String(source.id)) || !tableIds.has(String(target.id))) {
      globalViolations.push(`DBML relationship ${edge.id} has a non-table endpoint`)
      continue
    }
    const sourceDatabase = databaseForNode(source)
    const targetDatabase = databaseForNode(target)
    if (!sourceDatabase || sourceDatabase !== targetDatabase || !databaseIds.has(sourceDatabase)) {
      globalViolations.push(`DBML relationship ${edge.id} crosses or escapes databases`)
    }
  }
  const audits = databases.map((database) => {
    const violations: string[] = []
    const databaseId = String(database.id)
    const tables = allTables.filter((table) => databaseForNode(table) === databaseId)
    const tableById = new Map(tables.map((table) => [String(table.id), table]))
    const managedNodes = nodes.filter((node) => (
      node.node_type === 'dbmlTableGroup' || node.node_type === 'dbmlTable'
    ) && databaseForNode(node) === databaseId)
    const relationships = allRelationships.filter((edge) => (
      String(edge.style?.dbmlDatabaseId || '') === databaseId
      || tableById.has(String(edge.source_node_id))
      || tableById.has(String(edge.target_node_id))
    ))
    if (database.node_type !== 'dbmlDatabase' || String(database.payload?.dbmlDatabaseId || '') !== databaseId) {
      violations.push(`DBML database ${databaseId} lost its canonical root/self reference`)
    }
    const qualifiedNames = tables.map((table) => lower(table.payload?.dbmlQualifiedName))
    if (qualifiedNames.some((name) => !name || !name.includes('.'))) violations.push('A table is missing a schema-qualified name')
    if (new Set(qualifiedNames).size !== qualifiedNames.length) violations.push('Schema-qualified table names are not unique')
    for (const table of tables) {
      const columns = Array.isArray(table.payload?.dbmlColumns) ? table.payload.dbmlColumns as JsonObject[] : []
      const columnNames = columns.map((column) => lower(column.name))
      if (!columns.length) violations.push(`Table ${table.payload?.dbmlQualifiedName} has no columns`)
      if (new Set(columnNames).size !== columnNames.length || columnNames.some((name) => !name)) {
        violations.push(`Table ${table.payload?.dbmlQualifiedName} has missing or duplicate columns`)
      }
      if (!columns.some((column) => column.primaryKey === true)) violations.push(`Table ${table.payload?.dbmlQualifiedName} has no primary key`)
      if (!String(table.payload?.dbmlSchemaName || '').trim() || !String(table.payload?.dbmlTableName || '').trim()) {
        violations.push(`Table ${table.payload?.dbmlQualifiedName} lost its schema/table identity`)
      }
      if (!Array.isArray(table.payload?.dbmlIndexes) || !Array.isArray(table.payload?.dbmlChecks)) {
        violations.push(`Table ${table.payload?.dbmlQualifiedName} lost its canonical indexes/checks collections`)
      }
      if (String(table.payload?.dbmlDatabaseId || '') !== databaseId) {
        violations.push(`Table ${table.payload?.dbmlQualifiedName} lost its database reference`)
      }
      const parent = byId.get(String(table.parent_node_id || ''))
      if (!parent || !containsRect(parent, table)) violations.push(`Table ${table.payload?.dbmlQualifiedName} is clipped outside its managed parent`)
    }
    for (const node of managedNodes.filter((candidate) => candidate.node_type === 'dbmlTableGroup')) {
      if (String(node.parent_node_id || '') !== databaseId || !containsRect(database, node)) {
        violations.push(`DBML group ${node.payload?.dbmlQualifiedName} is clipped or detached from its database`)
      }
    }
    violations.push(...siblingOverlapViolations(managedNodes, `DBML database ${databaseId}`))

    for (const edge of relationships) {
      const source = tableById.get(String(edge.source_node_id || ''))
      const target = tableById.get(String(edge.target_node_id || ''))
      if (!source || !target) {
        violations.push(`DBML relationship ${edge.id} has a dangling or cross-database endpoint`)
        continue
      }
      if (String(edge.style?.dbmlDatabaseId || '') !== databaseId) violations.push(`DBML relationship ${edge.id} lost its database reference`)
      if (!String(edge.style?.dbmlRelationshipKey || '').trim() || !String(edge.style?.dbmlCardinality || '').trim()) {
        violations.push(`DBML relationship ${edge.id} lost its key/cardinality semantics`)
      }
      if (!Object.prototype.hasOwnProperty.call(edge.style || {}, 'dbmlOnDelete')
        || !Object.prototype.hasOwnProperty.call(edge.style || {}, 'dbmlOnUpdate')) {
        violations.push(`DBML relationship ${edge.id} lost its update/delete semantics`)
      }
      if (edge.directed !== true || edge.rewirable !== true) {
        violations.push(`DBML relationship ${edge.id} is not directed and rewirable`)
      }
      const sourceColumns = Array.isArray(edge.style?.dbmlFromColumns) ? edge.style.dbmlFromColumns.map(String) : []
      const targetColumns = Array.isArray(edge.style?.dbmlToColumns) ? edge.style.dbmlToColumns.map(String) : []
      if (!sourceColumns.length || sourceColumns.length !== targetColumns.length) {
        violations.push(`DBML relationship ${edge.id} has mismatched endpoint columns`)
        continue
      }
      const sourceByName = new Map<string, JsonObject>((source.payload?.dbmlColumns || []).map((column: JsonObject) => [lower(column.name), column]))
      const targetByName = new Map<string, JsonObject>((target.payload?.dbmlColumns || []).map((column: JsonObject) => [lower(column.name), column]))
      for (let index = 0; index < sourceColumns.length; index += 1) {
        const sourceColumn = sourceByName.get(lower(sourceColumns[index]))
        const targetColumn = targetByName.get(lower(targetColumns[index]))
        if (!sourceColumn || !targetColumn) {
          violations.push(`DBML relationship ${edge.id} references a missing column`)
        } else if (dbmlTypeFamily(sourceColumn.dataType) !== dbmlTypeFamily(targetColumn.dataType)) {
          violations.push(`DBML relationship ${edge.id} joins incompatible column types`)
        }
      }
    }
    violations.push(...routingViolations(relationships, 'DBML relationship'))

    const canonical = String(database.payload?.dbmlContent || '')
    const applied = String(database.payload?.dbmlAppliedContent || '')
    if (!canonical || canonical !== applied) violations.push('Canonical and applied DBML content differ')
    if (Number(database.payload?.dbmlTableCount) !== tables.length
      || Number(database.payload?.dbmlRelationshipCount) !== relationships.length
      || !Array.isArray(database.payload?.dbmlEnums)
      || !Array.isArray(database.payload?.dbmlTableGroups)) {
      violations.push('DBML database summary/count collections do not match its managed graph')
    }
    for (const name of qualifiedNames) {
      if (name && !lower(canonical).includes(name)) violations.push(`Canonical DBML omits table ${name}`)
    }
    if (relationships.length && !/^Ref\b/im.test(canonical)) violations.push('Canonical DBML omits relationship declarations')
    const versions = Array.isArray(database.payload?.dbmlVersions) ? database.payload.dbmlVersions as JsonObject[] : []
    const currentVersion = versions[0]
    const versionTables = currentVersion?.schemaSnapshot?.tables
    if (!currentVersion?.id
      || currentVersion.content !== canonical
      || !Array.isArray(versionTables)
      || versionTables.length !== tables.length
      || !currentVersion.examples
      || typeof currentVersion.examples !== 'object') {
      violations.push('Current immutable DBML version does not match the canonical database')
    }
    return {
      databaseId,
      databaseModelObjectId: database.model_object_id,
      versionId: currentVersion?.id,
      versionLabel: currentVersion?.label,
      tableNames: tables.map((table) => String(table.payload?.dbmlTableName || '')).filter(Boolean),
      tables: tables.length,
      relationships: relationships.length,
      canonicalLength: canonical.length,
      violations,
    }
  })
  return {
    databases: databases.length,
    tables: allTables.length,
    relationships: allRelationships.length,
    validDatabases: audits.filter((audit) => audit.violations.length === 0).length,
    globalViolations,
    audits,
  }
}

function timelineEvidence(value: JsonObject) {
  return {
    timelines: (value.timelines as JsonObject[]).length,
    lanes: (value.lanes as JsonObject[]).length,
    activities: (value.timelineTasks as JsonObject[]).length,
    dependencies: (value.timelineDependencies as JsonObject[]).length,
  }
}

function genericCanvasEvidence(value: JsonObject) {
  const nodes = value.nodes as JsonObject[]
  const generic = nodes.filter((node) => (
    !String(node.node_type || '').startsWith('bpmn')
    && !['timeline', 'combinedTimelineView', 'dbmlDatabase', 'dbmlTable', 'dbmlTableGroup'].includes(node.node_type)
    && node.payload?.orgChart !== true
    && node.payload?.orgChartRole !== true
  ))
  return {
    nodes: generic.length,
    labelled: generic.filter((node) => String(node.label?.text || '').trim()).length,
  }
}

function stableValue(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(stableValue)
  if (!value || typeof value !== 'object') return value
  return Object.fromEntries(
    Object.entries(value as JsonObject)
      .sort(([left], [right]) => left.localeCompare(right))
      .map(([key, nested]) => [key, stableValue(nested)]),
  )
}

function canvasContentFingerprint(value: JsonObject) {
  const board = value.board || {}
  return JSON.stringify(stableValue({
    board: {
      id: board.id,
      project_id: board.project_id,
      name: board.name,
      camera: board.camera,
      layers: board.layers,
    },
    nodes: value.nodes,
    edges: value.edges,
    relationships: value.relationships,
    timelinePlacements: value.timelinePlacements,
    timelines: value.timelines,
    lanes: value.lanes,
    timelineTasks: value.timelineTasks,
    timelineDependencies: value.timelineDependencies,
    tasks: value.tasks,
    assignments: value.assignments,
    bpmnDefinitions: value.bpmnDefinitions,
  }))
}

async function capture(page: Page, testInfo: TestInfo, name: string) {
  const root = artifactDirectory || testInfo.outputPath('screenshots')
  mkdirSync(resolve(root, 'screenshots'), { recursive: true })
  await expect(page).not.toHaveURL(/\/login(?:[/?#]|$)/)
  await expect(page.getByLabel('Password')).toHaveCount(0)
  const panel = page.getByRole('complementary', { name: 'AI assistant' })
  await panel.screenshot({ path: resolve(root, 'screenshots', `${name}-focused.png`), animations: 'disabled' })
  await page.screenshot({ path: resolve(root, 'screenshots', `${name}-full.png`), fullPage: true, animations: 'disabled' })
}

async function runAgentPrompt(page: Page, projectId: string, message: string) {
  await startNewChat(page)
  await configureCheapModel(page)
  await chooseControlOption(page, 'AI chat mode', /^Agent$/i)
  await send(page, message)
  const assistant = await waitForCompletedRun(page, projectId)
  const change = assistant.getByRole('region', { name: 'Agent project change' })
  await expect(change).toBeVisible()
  await expect(change).toContainText('Applied automatically')
  await expect(assistant.getByRole('button', { name: 'Approve and apply' })).toHaveCount(0)
  await expect(assistant.getByRole('button', { name: 'Reject' })).toHaveCount(0)
  return assistant
}

async function runPlanPromptAndImplement(page: Page, projectId: string, message: string) {
  await startNewChat(page)
  await configureCheapModel(page)
  await chooseControlOption(page, 'AI chat mode', /^Plan$/i)
  await send(page, message)
  const planned = await waitForCompletedRun(page, projectId)
  const plan = planned.getByRole('region', { name: 'Implementation plan' })
  await expect(plan).toBeVisible()
  await expect(plan.getByRole('button', { name: /Implement plan/i })).toBeVisible()

  await plan.getByRole('button', { name: /Implement plan/i }).click()
  await expect(page.getByRole('button', { name: 'AI chat mode' })).toContainText(/Agent/i)
  await expect(plan).toContainText(/Plan accepted.*switched to Agent mode/i)
  const implemented = await waitForCompletedRun(page, projectId)
  await expect(implemented.getByRole('region', { name: 'Implementation plan' })).toHaveCount(0)
  await expect(implemented.getByRole('region', { name: 'Agent project change' })).toContainText('Applied automatically')
  return implemented
}

async function setGoalMode(page: Page) {
  await chooseControlOption(page, 'AI chat mode', /^Goal$/i)
  const warning = page.getByRole('dialog', { name: 'Goal can use credits quickly' })
  await expect(warning).toBeVisible()
  await warning.getByLabel('Optional Goal credit cap').fill(String(goalCreditCap))
  await warning.getByRole('button', { name: 'I understand, use Goal' }).click()
  await expect(page.getByRole('button', { name: 'AI chat mode' })).toContainText(/Goal/i)
}

function finiteCount(value: unknown) {
  const number = Number(value)
  return Number.isFinite(number) && number >= 0 ? number : 0
}

function safeCodes(value: unknown) {
  return (Array.isArray(value) ? value : [])
    .map((item) => String(item))
    .filter((item) => /^[a-z0-9_.:-]{1,120}$/i.test(item))
    .slice(0, 100)
}

function domainCounts(value: JsonObject | undefined, keys: string[]) {
  return Object.fromEntries(keys.map((key) => [key, finiteCount(value?.[key])]))
}

function validationStepSummary(report: JsonObject | undefined) {
  const errors = Array.isArray(report?.errors) ? report.errors : []
  return { error_count: errors.length, passed: errors.length === 0 }
}

function sanitizedAcceptanceEvidence(evidence: JsonObject) {
  const bpmnAudits = Array.isArray(evidence.bpmn?.after?.audits) ? evidence.bpmn.after.audits as JsonObject[] : []
  const orgAudits = Array.isArray(evidence.org_chart?.after?.audits) ? evidence.org_chart.after.audits as JsonObject[] : []
  const dbmlAudits = Array.isArray(evidence.dbml?.after?.audits) ? evidence.dbml.after.audits as JsonObject[] : []
  return {
    cases: (Array.isArray(evidence.cases) ? evidence.cases : []).map((item: JsonObject) => ({
      key: String(item.key || '').slice(0, 80),
      domain: String(item.domain || '').slice(0, 40),
      run_id: String(item.run_id || '').slice(0, 64),
      applied_version_id: String(item.applied_version_id || '').slice(0, 64),
      validation_passed: item.validation_passed === true,
      persisted_after_reload: item.persisted_after_reload === true,
      provider_request_count: finiteCount(item.provider_request_count),
      positive_cost_record_count: finiteCount(item.positive_cost_record_count),
      screenshot_prefix: String(item.screenshot_prefix || '').slice(0, 120),
    })),
    advisor: {
      completed: evidence.advisor?.completed === true,
      read_only: evidence.advisor?.read_only === true,
      content_fingerprint_unchanged: evidence.advisor?.content_fingerprint_unchanged === true,
    },
    generic_canvas: {
      before: domainCounts(evidence.generic_canvas?.before, ['nodes', 'labelled']),
      after: domainCounts(evidence.generic_canvas?.after, ['nodes', 'labelled']),
      plan_implemented: evidence.generic_canvas?.plan_implemented === true,
    },
    bpmn: {
      before: domainCounts(evidence.bpmn?.before, ['pools', 'lanes', 'routed', 'definitions', 'validDefinitions']),
      after: domainCounts(evidence.bpmn?.after, ['pools', 'lanes', 'routed', 'definitions', 'validDefinitions']),
      exact_prompt: evidence.bpmn?.exact_prompt === true,
      applied_version_id: String(evidence.bpmn?.applied_version_id || ''),
      validations: bpmnAudits.map((audit) => ({
        definition_id: String(audit.definitionId || ''),
        validated_version_id: String(audit.validatedVersionId || ''),
        starts: finiteCount(audit.starts),
        ends: finiteCount(audit.ends),
        gateways: finiteCount(audit.gateways),
        sequence_flows: finiteCount(audit.sequenceFlows),
        message_flows: finiteCount(audit.messageFlows),
        validation_passed: audit.validationPasses === true && finiteCount(audit.violations?.length) === 0,
        xsd: {
          performed: audit.xsdValidation?.performed === true,
          validator: String(audit.xsdValidation?.validator || '').slice(0, 160),
          normative_schema_url: String(audit.xsdValidation?.normative_schema_url || '').slice(0, 300),
        },
        di: {
          passed: audit.diValidation?.passed === true,
          shape_count: finiteCount(audit.diValidation?.shape_count),
          edge_count: finiteCount(audit.diValidation?.edge_count),
          error_codes: safeCodes(audit.diValidation?.error_codes),
        },
        semantic_round_trip: {
          passed: audit.semanticRoundTrip?.passed === true,
          semantic_sha256: String(audit.semanticRoundTrip?.semantic_sha256 || '').slice(0, 64),
          parsed_sha256: String(audit.semanticRoundTrip?.parsed_sha256 || '').slice(0, 64),
        },
      })),
    },
    org_chart: {
      before: domainCounts(evidence.org_chart?.before, ['charts', 'roles', 'reportingLines', 'validCharts']),
      after: domainCounts(evidence.org_chart?.after, ['charts', 'roles', 'reportingLines', 'validCharts']),
      validations: orgAudits.map((audit) => ({
        chart_id: String(audit.chartId || ''),
        roles: finiteCount(audit.roles),
        reporting_lines: finiteCount(audit.reportingLines),
        violation_count: finiteCount(audit.violations?.length),
      })),
    },
    dbml: {
      before: domainCounts(evidence.dbml?.before, ['databases', 'tables', 'relationships', 'validDatabases']),
      after: domainCounts(evidence.dbml?.after, ['databases', 'tables', 'relationships', 'validDatabases']),
      validations: dbmlAudits.map((audit) => ({
        database_id: String(audit.databaseId || ''),
        version_id: String(audit.versionId || ''),
        tables: finiteCount(audit.tables),
        relationships: finiteCount(audit.relationships),
        canonical_length: finiteCount(audit.canonicalLength),
        violation_count: finiteCount(audit.violations?.length),
      })),
    },
    timeline: {
      before: domainCounts(evidence.timeline?.before, ['timelines', 'lanes', 'activities', 'dependencies']),
      after: domainCounts(evidence.timeline?.after, ['timelines', 'lanes', 'activities', 'dependencies']),
    },
    goal: {
      goal_id: String(evidence.goal?.goal_id || ''),
      final_version_id: String(evidence.goal?.final_version_id || ''),
      lead_review_id: String(evidence.goal?.lead_review_id || ''),
      status: evidence.goal?.status === 'completed' ? 'completed' : 'invalid',
      evidence_count: finiteCount(evidence.goal?.evidence_count),
      evidence_refs: (Array.isArray(evidence.goal?.evidence_refs) ? evidence.goal.evidence_refs : [])
        .map((item: unknown) => String(item))
        .filter((item: string) => /^(?:version|document):[0-9a-f-]{36}$/i.test(item))
        .slice(0, 100),
      document_id: String(evidence.goal?.document_id || ''),
    },
  }
}

async function assertReleaseBudgets(page: Page, projectId: string, initialBalance: number, evidence: JsonObject) {
  const configuration = await apiGet<JsonObject>(page, `/api/v1/projects/${projectId}/ai/configuration`)
  expect(configuration.model_name).toBe(expectedPlatformModel)
  const runs = await apiGet<JsonObject[]>(page, `/api/v1/projects/${projectId}/agent-runs`)
  const runDetails = await Promise.all(runs.map((run) => apiGet<JsonObject>(page, `/api/v1/projects/${projectId}/agent-runs/${run.id}`)))
  const ordinaryRuns = runDetails.filter((run) => !run.goal_id)
  const goalRuns = runDetails.filter((run) => Boolean(run.goal_id))
  const providerCalls = runDetails.reduce((total, run) => total + Number(run.checkpoint?.provider_calls_started || 0), 0)
  const providerTokenCountCalls = runDetails.reduce(
    (total, run) => total + Number(run.checkpoint?.provider_token_count_calls_started || 0),
    0,
  )
  const ordinaryCredits = ordinaryRuns.reduce((total, run) => total + Number(run.credits_consumed || 0), 0)
  const goalCredits = goalRuns.reduce((total, run) => total + Number(run.credits_consumed || 0), 0)
  const allCredits = ordinaryCredits + goalCredits
  const providerRequests = runDetails.reduce((total, run) => total + Number(run.provider_request_count || 0), 0)
  const positiveCostRecords = runDetails.reduce((total, run) => total + Number(run.positive_cost_record_count || 0), 0)
  const recordedProviderCost = runDetails.reduce((total, run) => total + Number(run.recorded_provider_cost_usd || 0), 0)
  const finalBalance = Number(configuration.billing?.credit_balance_usd || 0)
  const actualBalanceDelta = initialBalance - finalBalance
  const calledSteps = runDetails.flatMap((run) => (run.orchestration_steps || []).filter((step: JsonObject) => Number(step.attempt || 0) > 0 && step.provider))
  const observedDomains = new Set(calledSteps.map((step: JsonObject) => step.domain).filter(Boolean))

  for (const run of ordinaryRuns) {
    expect(Number(run.credits_consumed || 0)).toBeLessThanOrEqual(ordinaryCreditCap)
    expect(Number(run.checkpoint?.provider_credit_envelopes_started || 0)).toBeLessThanOrEqual(ordinaryCreditCap)
  }
  for (const run of runDetails) {
    const admissions = Array.isArray(run.checkpoint?.provider_call_admissions)
      ? run.checkpoint.provider_call_admissions as JsonObject[]
      : []
    const runCalls = Number(run.checkpoint?.provider_calls_started || 0)
    expect(admissions).toHaveLength(runCalls)
    expect(admissions.reduce(
      (total, admission) => total + Number(admission.credit_envelope || 0),
      0,
    )).toBe(Number(run.checkpoint?.provider_credit_envelopes_started || 0))
    for (const admission of admissions) {
      const inputLimit = Number(admission.input_token_limit || 0)
      const outputLimit = Number(admission.output_token_limit || 0)
      const tokenEnvelope = Number(admission.token_envelope || 0)
      expect(admission.usage_recorded).toBe(true)
      expect(inputLimit).toBeGreaterThan(0)
      expect(outputLimit).toBeGreaterThan(0)
      expect(tokenEnvelope).toBe(inputLimit + outputLimit)
      expect(Number(admission.credit_envelope || 0)).toBe(Math.ceil(tokenEnvelope / 1000))
      const pricingRates = admission.pricing_rates as JsonObject
      expect(Number(pricingRates?.input_uncached || 0)).toBeGreaterThan(0)
      expect(Number(pricingRates?.output || 0)).toBeGreaterThan(0)
    }
  }
  expect(goalCredits).toBeLessThanOrEqual(goalCreditCap)
  expect(allCredits).toBeLessThanOrEqual(suiteCreditCap)
  expect(providerCalls).toBeLessThanOrEqual(providerCallCap)
  expect(providerTokenCountCalls).toBeLessThanOrEqual(providerTokenCountCallCap)
  expect(providerTokenCountCalls).toBe(providerCalls)
  expect(providerRequests).toBe(providerCalls)
  expect(positiveCostRecords).toBe(providerCalls)
  expect(recordedProviderCost).toBeGreaterThan(0)
  expect(recordedProviderCost).toBeLessThanOrEqual(actualCostCap)
  expect(actualBalanceDelta).toBeGreaterThanOrEqual(-0.000001)
  expect(actualBalanceDelta).toBeLessThanOrEqual(actualCostCap)
  expect(runs.some((run) => ['failed', 'cancelled', 'rejected'].includes(run.status))).toBe(false)
  expect(providerCalls).toBeGreaterThan(0)
  expect(providerCalls).toBeGreaterThanOrEqual(calledSteps.length)
  expect(calledSteps.length).toBeGreaterThan(0)
  for (const step of calledSteps) {
    expect(step.provider).toBe('openai')
    expect(step.model_name).toBe(expectedModel)
    expect(step.reasoning_effort).toBe(expectedDepth)
  }
  for (const domain of ['bpmn', 'org_chart', 'dbml', 'timeline', 'docs', 'generic_canvas']) {
    expect(observedDomains.has(domain), `No real provider step was recorded for ${domain}`).toBe(true)
  }
  expect(expectedSpecialistOrchestration).toBe(true)
  expect(expectedCanonicalBpmn).toBe(true)
  expect(evidence.cases).toHaveLength(SPECIALIST_GOLD_MATRIX.length)
  expect(new Set(evidence.cases.map((item: JsonObject) => item.domain))).toEqual(
    new Set(['bpmn', 'org_chart', 'dbml', 'timeline', 'docs', 'generic_canvas']),
  )
  expect(evidence.cases.every((item: JsonObject) => (
    item.validation_passed === true && item.persisted_after_reload === true
  ))).toBe(true)
  expect(providerCalls).toBeGreaterThanOrEqual(SPECIALIST_GOLD_MATRIX.length)
  expect(sourceCommitSha).toMatch(/^[0-9a-f]{40,64}$/)
  expect(sourceDirtyEntryCount).toBeGreaterThanOrEqual(0)

  const report = {
    source: {
      commit_sha: sourceCommitSha,
      dirty: sourceDirty,
      dirty_entry_count: sourceDirtyEntryCount,
    },
    model_selection: {
      platform_default_model: expectedPlatformModel,
      platform_default_depth: expectedPlatformDepth,
      acceptance_model: expectedModel,
      acceptance_depth: expectedDepth,
      selected_through_visible_controls: true,
    },
    evidence: sanitizedAcceptanceEvidence(evidence),
    feature_flags: {
      specialist_orchestration: {
        configured: expectedSpecialistOrchestration,
        proven_domains: [...observedDomains].sort(),
      },
      canonical_bpmn: {
        configured: expectedCanonicalBpmn,
        valid_definitions: evidence.bpmn?.after?.validDefinitions || 0,
      },
    },
    budgets: {
      provider_generation_calls: providerCalls,
      provider_token_count_control_calls: providerTokenCountCalls,
      ordinary_credits: ordinaryCredits,
      goal_credits: goalCredits,
      suite_credits: allCredits,
      provider_request_count: providerRequests,
      positive_cost_record_count: positiveCostRecords,
      recorded_provider_cost_usd: recordedProviderCost,
      initial_balance_usd: initialBalance,
      final_balance_usd: finalBalance,
      actual_balance_delta_usd: actualBalanceDelta,
    },
    provider_steps: calledSteps.map((step: JsonObject) => ({
      role: step.role,
      domain: step.domain,
      attempt: step.attempt,
      provider: step.provider,
      model_name: step.model_name,
      reasoning_effort: step.reasoning_effort,
      validation: validationStepSummary(step.validation_report),
    })),
  }
  if (artifactDirectory) writeFileSync(resolve(artifactDirectory, 'acceptance-evidence.json'), `${JSON.stringify(report, null, 2)}\n`, { mode: 0o600 })
}

function expectTerms(value: string, terms: RegExp[], label: string) {
  for (const term of terms) expect(value, `${label} is missing ${term}`).toMatch(term)
}

async function runSpecialistGoldMatrix(page: Page, testInfo: TestInfo) {
  const ids = projectUrl.match(/\/projects\/([^/]+)\/boards\/([^/?#]+)/)
  expect(ids, 'REAL_AI_PROJECT_URL must identify the disposable /projects/:projectId/boards/:boardId target').not.toBeNull()
  const [projectId, boardId] = [ids![1], ids![2]]
  const aiHttpErrors: string[] = []
  page.on('response', (response) => {
    if (response.status() >= 400 && /\/api\/v1\/(?:.*\/ai\/|.*agent-runs|boards\/)/.test(response.url())) {
      aiHttpErrors.push(`${response.status()} ${response.request().method()} ${new URL(response.url()).pathname}`)
    }
  })

  await page.goto('/login')
  await page.getByLabel('Email').fill(process.env.REAL_AI_EMAIL || '')
  await page.getByLabel('Password').fill(process.env.REAL_AI_PASSWORD || '')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await expect.poll(async () => page.evaluate(() => sessionStorage.getItem('costruct-token') || '')).not.toBe('')
  await page.goto(projectUrl)
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()

  const configured = await apiGet<JsonObject>(page, `/api/v1/projects/${projectId}/ai/configuration`)
  expect(configured.model_name).toBe(expectedPlatformModel)
  expect(configured.allowed_model_ids).toEqual(expect.arrayContaining([
    `openai:${expectedPlatformModel}`,
    `openai:${expectedModel}`,
  ]))
  const initialBalance = Number(configured.billing?.credit_balance_usd || 0)
  const evidence: JsonObject = { cases: [] }
  await page.getByRole('button', { name: 'Open AI assistant' }).click()
  await expect(page.getByRole('complementary', { name: 'AI assistant' })).toBeVisible()
  await configureCheapModel(page)

  let journeyFailure: unknown = null
  try {
    for (let index = 0; index < SPECIALIST_GOLD_MATRIX.length; index += 1) {
      const gold = SPECIALIST_GOLD_MATRIX[index]
      const beforeSnapshot = await snapshot(page, boardId)
      const beforeDocuments = gold.domain === 'docs'
        ? await apiGet<JsonObject[]>(page, `/api/v1/projects/${projectId}/documents`)
        : []
      // Keep the first BPMN example as the production regression for the
      // visible Plan -> Implement plan -> Agent handoff. The remaining gold
      // cases exercise direct Agent mode so the matrix stays bounded.
      const assistant = index === 0
        ? await runPlanPromptAndImplement(page, projectId, gold.prompt)
        : await runAgentPrompt(page, projectId, gold.prompt)
      await expect(assistant).not.toContainText(/specialist did not complete/i)
      await expect(assistant.getByRole('button', { name: 'Retry' })).toHaveCount(0)
      const change = assistant.getByRole('region', { name: 'Agent project change' })
      await expect(change).toContainText('Applied automatically')

      const run = await latestCompletedDomainRun(page, projectId, gold.domain)
      expect(String(run.instructions || '')).toContain(gold.prompt)
      expect(Number(run.provider_request_count || 0)).toBeGreaterThan(0)
      expect(Number(run.positive_cost_record_count || 0)).toBeGreaterThan(0)
      expect(Number(run.recorded_provider_cost_usd || 0)).toBeGreaterThan(0)
      const appliedVersionId = String(run.result?.applied_version_id || '')
      expect(appliedVersionId).toMatch(/^[0-9a-f-]{36}$/i)
      const version = await apiGet<JsonObject>(page, `/api/v1/projects/${projectId}/versions/${appliedVersionId}`)
      expect(version.id).toBe(appliedVersionId)
      expect(version.provenance).toMatchObject({ kind: 'agent', agent_run_id: run.id })

      const afterSnapshot = await snapshot(page, boardId)
      let validationPassed = false
      let createdDocumentId = ''
      if (gold.domain === 'bpmn') {
        const before = bpmnEvidence(beforeSnapshot)
        const after = bpmnEvidence(afterSnapshot, appliedVersionId)
        const prior = new Set(before.audits.map((audit) => String(audit.definitionId)))
        const created = after.audits.filter((audit) => !prior.has(String(audit.definitionId)))
        expect(created).toHaveLength(1)
        const audit = created[0]
        expect(audit.violations, `${gold.key} BPMN validation failed:\n${audit.violations.join('\n')}`).toEqual([])
        expect(audit.starts).toBe(1)
        expect(audit.ends).toBeGreaterThanOrEqual(2)
        expect(audit.gateways).toBeGreaterThanOrEqual(1)
        expect(audit.sequenceFlows).toBeGreaterThanOrEqual(gold.minimumRelationships)
        expectTerms([audit.process, ...audit.nodeNames, ...audit.flowNames].join(' '), gold.expectedTerms, gold.key)
        validationPassed = true
        evidence.bpmn = { before, after, applied_version_id: appliedVersionId }
      } else if (gold.domain === 'org_chart') {
        const before = orgChartEvidence(beforeSnapshot)
        const after = orgChartEvidence(afterSnapshot)
        const prior = new Set(before.audits.map((audit) => String(audit.chartId)))
        const created = after.audits.filter((audit) => !prior.has(String(audit.chartId)))
        expect(created).toHaveLength(1)
        const audit = created[0]
        expect(audit.violations, `${gold.key} organisation validation failed:\n${audit.violations.join('\n')}`).toEqual([])
        expect(audit.roles).toBeGreaterThanOrEqual(gold.minimumPrimary)
        expect(audit.reportingLines).toBeGreaterThanOrEqual(gold.minimumRelationships)
        expectTerms([audit.name, ...audit.roleNames].join(' '), gold.expectedTerms, gold.key)
        validationPassed = true
        evidence.org_chart = { before, after }
      } else if (gold.domain === 'dbml') {
        const before = dbmlEvidence(beforeSnapshot)
        const after = dbmlEvidence(afterSnapshot)
        const prior = new Set(before.audits.map((audit) => String(audit.databaseId)))
        const created = after.audits.filter((audit) => !prior.has(String(audit.databaseId)))
        expect(created).toHaveLength(1)
        const audit = created[0]
        expect(audit.violations, `${gold.key} DBML validation failed:\n${audit.violations.join('\n')}`).toEqual([])
        expect(audit.tables).toBeGreaterThanOrEqual(gold.minimumPrimary)
        expect(audit.relationships).toBeGreaterThanOrEqual(gold.minimumRelationships)
        expectTerms(audit.tableNames.join(' '), gold.expectedTerms, gold.key)
        const versions = await apiGet<JsonObject[]>(
          page,
          `/api/v1/projects/${projectId}/dbml-databases/${audit.databaseModelObjectId}/versions`,
        )
        expect(versions[0]?.id).toBe(audit.versionId)
        validationPassed = true
        evidence.dbml = { before, after }
      } else if (gold.domain === 'timeline') {
        const before = timelineEvidence(beforeSnapshot)
        const after = timelineEvidence(afterSnapshot)
        const prior = new Set((beforeSnapshot.timelines as JsonObject[]).map((item) => String(item.id)))
        const created = (afterSnapshot.timelines as JsonObject[]).filter((item) => !prior.has(String(item.id)))
        expect(created).toHaveLength(1)
        const timelineId = String(created[0].id)
        const schedules = (afterSnapshot.timelineTasks as JsonObject[]).filter((item) => (
          String(item.timeline_id || item.timelineId || '') === timelineId
        ))
        const taskIds = new Set(schedules.map((item) => String(item.task_id || item.taskId || '')))
        const tasks = (afterSnapshot.tasks as JsonObject[]).filter((item) => taskIds.has(String(item.id)))
        const dependencies = (afterSnapshot.timelineDependencies as JsonObject[]).filter((item) => (
          String(item.timeline_id || item.timelineId || '') === timelineId
        ))
        expect(schedules.length).toBeGreaterThanOrEqual(gold.minimumPrimary)
        expect(dependencies.length).toBeGreaterThanOrEqual(gold.minimumRelationships)
        expect(tasks.some((item) => item.is_milestone === true || item.isMilestone === true)).toBe(true)
        expectTerms([created[0].name, ...tasks.map((item) => item.title)].join(' '), gold.expectedTerms, gold.key)
        validationPassed = true
        evidence.timeline = { before, after }
      } else if (gold.domain === 'docs') {
        const prior = new Set(beforeDocuments.map((item) => String(item.id)))
        const afterDocuments = await apiGet<JsonObject[]>(page, `/api/v1/projects/${projectId}/documents`)
        const created = afterDocuments.filter((item) => !prior.has(String(item.id)))
        expect(created).toHaveLength(1)
        createdDocumentId = String(created[0].id)
        const document = await apiGet<JsonObject>(
          page,
          `/api/v1/projects/${projectId}/documents/${createdDocumentId}`,
        )
        expect(String(document.content || '').trim().length).toBeGreaterThan(100)
        expectTerms(`${document.title} ${document.content}`, gold.expectedTerms, gold.key)
        validationPassed = true
        evidence.docs = { before: { documents: beforeDocuments.length }, after: { documents: afterDocuments.length } }
      } else {
        const beforeNodeIds = new Set((beforeSnapshot.nodes as JsonObject[]).map((item) => String(item.id)))
        const createdNodes = (afterSnapshot.nodes as JsonObject[]).filter((item) => (
          !beforeNodeIds.has(String(item.id)) && item.payload?.specialistDomain === 'generic_canvas'
        ))
        const createdNodeIds = new Set(createdNodes.map((item) => String(item.id)))
        const createdEdges = (afterSnapshot.edges as JsonObject[]).filter((item) => (
          createdNodeIds.has(String(item.source_node_id)) && createdNodeIds.has(String(item.target_node_id))
        ))
        expect(createdNodes.length).toBeGreaterThanOrEqual(gold.minimumPrimary)
        expect(createdEdges.length).toBeGreaterThanOrEqual(gold.minimumRelationships)
        expectTerms(createdNodes.map((item) => String(item.label?.text || '')).join(' '), gold.expectedTerms, gold.key)
        expect(siblingOverlapViolations(createdNodes, gold.key)).toEqual([])
        validationPassed = true
        evidence.generic_canvas = {
          before: genericCanvasEvidence(beforeSnapshot),
          after: genericCanvasEvidence(afterSnapshot),
        }
      }

      await page.getByRole('button', { name: 'Fit' }).click()
      const screenshotPrefix = `${String(index + 1).padStart(2, '0')}-${gold.key}`
      await capture(page, testInfo, screenshotPrefix)
      // Fit persists camera state and legitimately advances the board revision.
      // Sample after that UI write, then prove reload itself is read-only and
      // every durable specialist artifact survives byte-for-byte.
      const settledSnapshot = await snapshot(page, boardId)
      await page.reload()
      await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
      const reloadedSnapshot = await snapshot(page, boardId)
      expect(reloadedSnapshot.board?.revision).toBe(settledSnapshot.board?.revision)
      expect(durableSnapshotContent(reloadedSnapshot)).toEqual(durableSnapshotContent(settledSnapshot))
      const reloadedRun = await apiGet<JsonObject>(page, `/api/v1/projects/${projectId}/agent-runs/${run.id}`)
      expect(reloadedRun).toMatchObject({ status: 'completed', result: { applied_version_id: appliedVersionId } })
      if (gold.domain === 'docs') {
        const document = await apiGet<JsonObject>(
          page,
          `/api/v1/projects/${projectId}/documents/${createdDocumentId}`,
        )
        expectTerms(`${document.title} ${document.content}`, gold.expectedTerms, `${gold.key} reload`)
      }
      await page.getByRole('button', { name: 'Open AI assistant' }).click()
      const reloadedAssistant = page.locator('.ai-chat-message--assistant').last()
      await expect(reloadedAssistant.locator('footer').last()).toContainText('Complete')
      await expect(reloadedAssistant.getByRole('region', { name: 'Agent project change' })).toContainText('Applied automatically')

      evidence.cases.push({
        key: gold.key,
        domain: gold.domain,
        run_id: run.id,
        applied_version_id: appliedVersionId,
        validation_passed: validationPassed,
        persisted_after_reload: true,
        provider_request_count: run.provider_request_count,
        positive_cost_record_count: run.positive_cost_record_count,
        screenshot_prefix: screenshotPrefix,
      })
    }
  } catch (error) {
    journeyFailure = error
  } finally {
    try {
      await assertReleaseBudgets(page, projectId, initialBalance, evidence)
    } catch (error) {
      journeyFailure ??= error
    }
    try {
      expect(aiHttpErrors, `AI/browser API failures observed: ${aiHttpErrors.join(', ')}`).toEqual([])
    } catch (error) {
      journeyFailure ??= error
    }
  }
  if (journeyFailure) throw journeyFailure
}

test.describe('guarded real-provider release acceptance', () => {
  test.skip(process.env.RUN_REAL_AI_E2E !== '1', 'Requires the explicitly confirmed disposable real-AI runner.')
  test.describe.configure({ mode: 'serial' })

  test('Plan handoff and two gold examples for all six specialists pass through the real frontend', async ({ page }, testInfo) => {
    await runSpecialistGoldMatrix(page, testInfo)
  })
})
