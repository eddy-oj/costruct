import { expect, test, type BrowserContext, type Page } from '@playwright/test'

type GoldenCase = {
  key: string
  domain: 'bpmn' | 'org_chart' | 'dbml' | 'timeline' | 'docs' | 'generic_canvas'
  domainLabel: string
  operation: string
  prompt: string
  labels: [string, string]
}

const GOLDEN_CASES: GoldenCase[] = [
  {
    key: 'bpmn-refund', domain: 'bpmn', domainLabel: 'BPMN process', operation: 'create_bpmn_process_v2',
    prompt: 'Create a BPMN process for a shop customer refund. Include receiving the request, checking eligibility, an eligible/not-eligible decision, refund and rejection outcomes. Make sensible assumptions and ask no questions.',
    labels: ['Refund eligibility decision', 'Refund or reject outcome'],
  },
  {
    key: 'bpmn-order', domain: 'bpmn', domainLabel: 'BPMN process', operation: 'create_bpmn_process_v2',
    prompt: 'Create a BPMN process for an online order from payment authorisation through inventory allocation and dispatch. Include payment failure and out-of-stock outcomes. Make a best guess and ask no questions.',
    labels: ['Payment authorisation', 'Dispatch or failure outcome'],
  },
  {
    key: 'org-retail', domain: 'org_chart', domainLabel: 'Organisation chart', operation: 'create_org_chart',
    prompt: 'Create an organisation structure for a small pizza shop with an owner, store manager, kitchen team, customer service team and delivery team. Show clear reporting lines. Ask no questions.',
    labels: ['Owner and Store Manager', 'Retail functional teams'],
  },
  {
    key: 'org-saas', domain: 'org_chart', domainLabel: 'Organisation chart', operation: 'create_org_chart',
    prompt: 'Create an organisational structure for a growing SaaS company with a CEO, product, engineering, sales, customer success and finance leadership. Include sensible teams under each leader. Ask no questions.',
    labels: ['CEO and functional leaders', 'SaaS delivery teams'],
  },
  {
    key: 'dbml-retail', domain: 'dbml', domainLabel: 'Database schema', operation: 'create_dbml_database',
    prompt: 'Create a DBML data model for customers, products, orders, order items and payments. Include primary keys, useful fields and valid relationships. Make sensible assumptions and ask no questions.',
    labels: ['Retail core tables', 'Orders and payments relationships'],
  },
  {
    key: 'dbml-projects', domain: 'dbml', domainLabel: 'Database schema', operation: 'create_dbml_database',
    prompt: 'Create a DBML data model for workspaces, users, projects, tasks, comments and project membership. Include primary keys and valid foreign keys. Ask no questions.',
    labels: ['Project workspace tables', 'Membership and comment relationships'],
  },
  {
    key: 'timeline-retail', domain: 'timeline', domainLabel: 'Timeline', operation: 'create_timeline',
    prompt: 'Create a two-week timeline for opening a small retail shop. Include planning, supplier setup, staff training, launch preparation and opening day, with sensible dependencies. Ask no questions.',
    labels: ['Retail launch activities', 'Opening day milestone'],
  },
  {
    key: 'timeline-migration', domain: 'timeline', domainLabel: 'Timeline', operation: 'create_timeline',
    prompt: 'Create a six-week software migration timeline covering discovery, data migration, integration testing, user acceptance, cutover and post-migration support. Include dependencies and milestones.',
    labels: ['Migration delivery phases', 'Cutover milestone'],
  },
  {
    key: 'docs-runbook', domain: 'docs', domainLabel: 'Documentation', operation: 'create_document',
    prompt: 'Create a concise incident-response runbook with severity classification, initial triage, communication, containment, recovery and retrospective sections. Ask no questions.',
    labels: ['Incident Response Runbook', 'Triage through retrospective'],
  },
  {
    key: 'docs-onboarding', domain: 'docs', domainLabel: 'Documentation', operation: 'create_document',
    prompt: 'Create an employee onboarding guide covering preparation before day one, first-day access, first-week learning, role objectives and a 30-day review. Ask no questions.',
    labels: ['Employee Onboarding Guide', 'Day one through 30-day review'],
  },
  {
    key: 'canvas-architecture', domain: 'generic_canvas', domainLabel: 'Canvas', operation: 'create_generic_canvas',
    prompt: 'Create a system architecture diagram containing a web application, API, worker service, relational database and message queue. Connect them with sensible labelled relationships. Ask no questions.',
    labels: ['Web application and API', 'Worker, database and queue'],
  },
  {
    key: 'canvas-journey', domain: 'generic_canvas', domainLabel: 'Canvas', operation: 'create_generic_canvas',
    prompt: 'Create a customer-support journey diagram from initial contact through triage, self-service, agent escalation and resolution. Include meaningful decision and outcome connections. Ask no questions.',
    labels: ['Contact, triage and self-service', 'Escalation and resolution'],
  },
]

async function loginAndOpen(context: BrowserContext): Promise<Page> {
  const page = await context.newPage()
  await page.goto('/login')
  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await page.getByRole('button', { name: 'Open Projects' }).click()
  await page.locator('.projects-home__project-card:not(.is-loading)').first().click()
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
  const switchTo2D = page.getByRole('button', { name: 'Switch to 2D' })
  if (await switchTo2D.isVisible()) await switchTo2D.click()
  return page
}

async function boardSnapshot(page: Page, boardId: string, token: string) {
  const response = await page.request.get(`/api/v1/boards/${boardId}/snapshot`, {
    headers: { Authorization: `Bearer ${token}` },
  })
  expect(response.status(), await response.text()).toBe(200)
  return response.json() as Promise<{
    board: { revision: number }
    nodes: Array<{ id: string, label: { text?: string }, payload: Record<string, unknown> }>
    edges: Array<{ id: string, style: Record<string, unknown> }>
  }>
}

async function installGoldenAgentMock(
  page: Page,
  projectId: string,
  boardId: string,
  token: string,
) {
  const now = '2026-08-24T18:00:00Z'
  const conversationId = 'mock-generic-specialist-matrix'
  let messageSequence = 0
  let runSequence = 0
  const conversation: Record<string, any> = {
    id: conversationId,
    project_id: projectId,
    created_by_id: 'user-e2e',
    active_board_id: boardId,
    title: 'Generic specialist acceptance matrix',
    mode: 'agent',
    provider: 'openai',
    model_name: 'gpt-5.6-terra',
    reasoning_effort: 'medium',
    goal: null,
    context: {},
    selected_skill_ids: [],
    message_count: 0,
    last_message_preview: '',
    has_active_run: false,
    messages_has_more: false,
    messages: [],
    uploads: [],
    created_at: now,
    updated_at: now,
  }

  const addMessage = (value: Record<string, any>) => {
    messageSequence += 1
    conversation.messages.push({
      id: `gold-message-${messageSequence}`,
      clarification: null,
      plan: null,
      attachment_ids: [],
      agent_run_id: value.agent_run?.id || null,
      agent_run: null,
      created_at: now,
      status: 'complete',
      ...value,
    })
    conversation.message_count = conversation.messages.length
    conversation.last_message_preview = value.content || ''
  }

  const applyVisibleResult = async (gold: GoldenCase, sequence: number) => {
    const snapshot = await boardSnapshot(page, boardId, token)
    const column = sequence % 4
    const row = Math.floor(sequence / 4)
    const originX = 160 + column * 560
    const originY = 140 + row * 270
    const nodeIds = [crypto.randomUUID(), crypto.randomUUID()]
    const edgeId = crypto.randomUUID()
    const response = await page.request.post(`/api/v1/boards/${boardId}/operations`, {
      headers: { Authorization: `Bearer ${token}` },
      data: {
        clientRequestId: `mock-gold-${gold.key}-${crypto.randomUUID()}`,
        baseRevision: snapshot.board.revision,
        operations: [
          ...gold.labels.map((label, index) => ({
            entity: 'node', action: 'create', id: nodeIds[index], data: {
              node_type: 'rect', x: originX + index * 270, y: originY,
              width: 220, height: 110,
              style: { fill: '#142337', stroke: '#57d7ed', textColor: '#eef8ff' },
              label: { text: label, anchor: 'inside', fontSize: 14 },
              layer_index: 0, lift: 0, parent_node_id: null,
              locked: false, hidden: false,
              payload: { mockGoldenSpecialist: true, specialistDomain: gold.domain, goldenCase: gold.key },
              sort_order: snapshot.nodes.length + index,
            },
          })),
          {
            entity: 'edge', action: 'create', id: edgeId, data: {
              source_node_id: nodeIds[0], target_node_id: nodeIds[1],
              source: { port: 'right' }, target: { port: 'left' },
              routing: 'smoothstep', waypoints: [],
              style: { stroke: '#57d7ed', mockGoldenSpecialist: true, specialistDomain: gold.domain },
              label: 'persists', directed: true, rewirable: true,
              sort_order: snapshot.edges.length,
            },
          },
        ],
      },
    })
    expect(response.status(), await response.text()).toBe(200)
    return { nodeIds, edgeId }
  }

  await page.route(`**/api/v1/projects/${projectId}/ai/configuration`, (route) => route.fulfill({ json: {
    id: 'gold-config', project_id: projectId, is_enabled: true, project_enabled: true, platform_enabled: true,
    default_mode: 'agent', allowed_modes: ['advisor', 'plan', 'agent', 'goal'], max_credit_budget: 6,
    project_max_credit_budget: 6, system_instructions: '', provider: 'openai', model_name: 'gpt-5.6-terra',
    allow_file_uploads: false,
    billing: { organization_id: 'organization-e2e', plan_key: 'pro', credits_remaining: 50, credit_balance_usd: 50, can_manage_billing: true },
    updated_at: now,
  } }))
  await page.route(`**/api/v1/projects/${projectId}/ai/models`, (route) => route.fulfill({ json: {
    available_models: [{
      selection_id: 'openai:gpt-5.6-terra', source: 'platform', provider: 'openai', provider_name: 'OpenAI',
      model_name: 'gpt-5.6-terra', name: 'GPT-5.6 Terra', short_name: 'GPT-5.6 Terra', is_default: true,
      supported_reasoning_efforts: ['low', 'medium', 'high'], default_reasoning_effort: 'medium', capability_source: 'mock-browser',
    }],
    default_model: { source: 'platform', provider: 'openai', model_name: 'gpt-5.6-terra', reasoning_effort: 'medium' },
    restriction: { restricted_to_platform_models: true },
  } }))
  await page.route(`**/api/v1/projects/${projectId}/ai/skills*`, (route) => route.fulfill({ json: [] }))
  await page.route(`**/api/v1/projects/${projectId}/documents*`, (route) => route.fulfill({ json: [] }))
  await page.route(`**/api/v1/projects/${projectId}/ai/conversations?*`, (route) => route.fulfill({ json: [conversation] }))
  await page.route(`**/api/v1/projects/${projectId}/ai/conversations/${conversationId}?*`, (route) => route.fulfill({ json: conversation }))
  await page.route(`**/api/v1/projects/${projectId}/ai/conversations/${conversationId}`, async (route) => {
    Object.assign(conversation, route.request().postDataJSON(), { updated_at: now })
    await route.fulfill({ json: conversation })
  })
  await page.route(`**/api/v1/projects/${projectId}/ai/conversations/${conversationId}/messages`, async (route) => {
    const request = route.request().postDataJSON() as { content: string }
    const gold = GOLDEN_CASES.find((candidate) => candidate.prompt === request.content)
    expect(gold, `No test-only gold fixture matches prompt: ${request.content}`).toBeTruthy()
    addMessage({ role: 'user', content: request.content })
    const sequence = runSequence
    runSequence += 1
    await applyVisibleResult(gold!, sequence)
    const runId = `mock-gold-run-${gold!.key}`
    const operationPayload = {
      board_id: boardId,
      name: gold!.labels[0],
      title: gold!.labels[0],
      nodes: gold!.labels.map((label, index) => ({ key: `${gold!.key}-${index}`, node_type: 'rect', label })),
      edges: [{ source_key: `${gold!.key}-0`, target_key: `${gold!.key}-1`, label: 'persists' }],
      roles: gold!.domain === 'org_chart' ? gold!.labels.map((name, index) => ({ key: `${gold!.key}-${index}`, name })) : [],
      tables: gold!.domain === 'dbml' ? gold!.labels.map((name) => ({ name })) : [],
      tasks: gold!.domain === 'timeline' ? gold!.labels.map((title) => ({ title })) : [],
      content: gold!.domain === 'docs' ? `# ${gold!.labels[0]}\n\n${gold!.labels[1]}` : '',
    }
    const proposal = {
      id: `proposal-${runId}`, project_id: projectId,
      created_by: { id: 'user-e2e', display_name: 'Demo Planner' },
      agent_run_id: runId, goal_id: null, operation: gold!.operation, domains: [gold!.domain],
      summary: `${gold!.domainLabel} gold example applied`, status: 'applied',
      decision_comment: 'Applied automatically',
      payload: { operations: [{ domain: gold!.domain, operation: gold!.operation, summary: `Create ${gold!.labels[0]}`, payload: operationPayload }] },
      operations: [], validation_reports: [{ domain: gold!.domain, valid: true, errors: [] }],
      result: { applied_version_id: `version-${runId}` }, created_at: now, updated_at: now,
    }
    const run = {
      id: runId, project_id: projectId, created_by_id: 'user-e2e', conversation_id: conversationId,
      goal_id: null, base_version_id: `base-${runId}`, title: `Apply ${gold!.domainLabel}`,
      instructions: request.content, status: 'completed', provider: 'mock', model_name: 'mock-provider',
      reasoning_effort: 'medium', worker_id: 'mock-browser-worker', attempt: 1, max_attempts: 1,
      credit_budget: 6, credits_consumed: 1, credits_reserved: 0, input_tokens: 40, output_tokens: 80,
      cached_input_tokens: 0, progress: 100, checkpoint: { chat_mode: 'agent', specialist_domain: gold!.domain },
      result: { applied_version_id: `version-${runId}` }, error: '', proposal_id: proposal.id, proposal,
      lease_expires_at: null, started_at: now, finished_at: now, created_at: now, updated_at: now,
    }
    addMessage({
      role: 'assistant',
      content: `### Applied\n\n- ${gold!.labels[0]}\n- ${gold!.labels[1]}`,
      agent_run_id: run.id,
      agent_run: run,
    })
    await route.fulfill({ json: conversation })
  })
}

test('all twelve mocked Agent journeys expose the correct domain, persist visible content, and survive reload', async ({ browser }) => {
  test.setTimeout(120_000)
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const routeIds = page.url().match(/\/projects\/([^/]+)\/boards\/([^/?#]+)/)
  expect(routeIds).not.toBeNull()
  const projectId = routeIds![1]
  const token = await page.evaluate(() => sessionStorage.getItem('costruct-token') || '')
  expect(token).not.toBe('')
  const boardResponse = await page.request.post('/api/v1/boards', {
    headers: { Authorization: `Bearer ${token}` },
    data: { project_id: projectId, name: `Generic specialist matrix ${Date.now()}` },
  })
  expect(boardResponse.status(), await boardResponse.text()).toBe(201)
  const board = await boardResponse.json() as { id: string }
  const boardId = board.id
  await installGoldenAgentMock(page, projectId, boardId, token)
  await page.goto(`/projects/${projectId}/boards/${boardId}`)
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
  await page.getByRole('button', { name: 'Open AI assistant' }).click()
  await expect(page.getByRole('button', { name: 'AI chat mode' })).toContainText(/Agent/i)

  for (let index = 0; index < GOLDEN_CASES.length; index += 1) {
    const gold = GOLDEN_CASES[index]
    const before = await boardSnapshot(page, boardId, token)
    await page.getByLabel('Message Costruct AI').fill(gold.prompt)
    await page.getByRole('button', { name: 'Send message' }).click()
    const user = page.locator('.ai-chat-message--user').last()
    const assistant = page.locator('.ai-chat-message--assistant').last()
    await expect(user).toContainText(gold.prompt)
    await expect(assistant).toBeVisible()
    await expect(assistant.locator('footer')).toHaveCount(0)
    await expect(assistant).not.toContainText(/specialist did not complete/i)
    const change = assistant.getByRole('region', { name: 'Agent project change' })
    await expect(change).toContainText('Applied automatically')
    await expect(change).toContainText(`${gold.domainLabel} · 1 change`)
    await change.getByRole('button', { name: 'Details' }).click()
    const details = page.getByRole('dialog', { name: 'Agent change details' })
    await expect(details).toContainText(gold.labels[0])
    await expect(details).toContainText(gold.labels[1])
    await details.getByRole('button', { name: 'Done' }).click()

    const after = await boardSnapshot(page, boardId, token)
    expect(after.board.revision).toBe(before.board.revision + 1)
    expect(after.nodes.length).toBe(before.nodes.length + 2)
    expect(after.edges.length).toBe(before.edges.length + 1)
    expect(after.nodes.filter((node) => node.payload.goldenCase === gold.key).map((node) => node.label.text).sort())
      .toEqual([...gold.labels].sort())

    await page.reload()
    await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
    await page.getByRole('button', { name: 'Open AI assistant' }).click()
    const reloadedAssistant = page.locator('.ai-chat-message--assistant').last()
    await expect(reloadedAssistant.locator('footer')).toHaveCount(0)
    await reloadedAssistant.getByRole('button', { name: 'Details' }).click()
    await expect(page.getByRole('dialog', { name: 'Agent change details' })).toContainText(gold.labels[0])
    await page.getByRole('dialog', { name: 'Agent change details' }).getByRole('button', { name: 'Done' }).click()
    const reloaded = await boardSnapshot(page, boardId, token)
    expect(reloaded.nodes.some((node) => node.payload.goldenCase === gold.key)).toBe(true)
  }

  await context.close()
})
