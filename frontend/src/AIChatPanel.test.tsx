import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from './api'
import { AI_CHAT_MOBILE_HISTORY_KEY, AIChatPanel, GOAL_WARNING_STORAGE_KEY } from './AIChatPanel'
import type { AgentRun, AIConversation, AIGoal } from './types'

const conversation: AIConversation = {
  id: 'conversation-1', project_id: 'project-1', created_by_id: 'user-1', active_board_id: 'board-1',
  title: 'New conversation', mode: 'advisor', provider: 'openai', model_name: 'gpt-5.6-luna', reasoning_effort: 'low', context: {}, selected_skill_ids: [], message_count: 0,
  last_message_preview: '', has_active_run: false, messages: [], uploads: [],
  created_at: '2026-08-21T09:00:00Z', updated_at: '2026-08-21T09:00:00Z',
}

const makeGoal = (patch: Partial<AIGoal> = {}): AIGoal => ({
  id: 'goal-12345678', project_id: 'project-1', conversation_id: 'conversation-1', creator_id: 'user-1',
  status: 'paused', objective: 'Add one accountable security control', provider: 'openai', model_name: 'gpt-5.6-luna', reasoning_effort: 'low',
  user_credit_cap: 5, effective_credit_cap: 10, credits_consumed: 3, pre_goal_version_id: 'version-before', final_version_id: null,
  last_run_id: 'run-1', review_id: null, step_count: 1, latest_evidence: [{ claim: 'The control now exists.', project_state_ref: 'version:version-final' }], pause_reason: 'Paused by user.',
  can_pause: false, can_resume: true, can_cancel: true, can_undo: true, undo_requires_confirmation: true,
  completed_at: null, cancelled_at: null, undone_at: null, created_at: conversation.created_at, updated_at: conversation.updated_at,
  ...patch,
})

const makeAgentRun = (patch: Partial<AgentRun> = {}): AgentRun => ({
  id: 'run-1', project_id: 'project-1', created_by_id: 'user-1', conversation_id: 'conversation-1',
  base_version_id: 'version-before-agent', title: 'Implement accepted plan', instructions: 'Implement the accepted plan.',
  status: 'completed', provider: 'openai', model_name: 'gpt-5.6-luna', reasoning_effort: 'low', worker_id: 'worker-1',
  attempt: 1, max_attempts: 3, credit_budget: 25, credits_consumed: 3, credits_reserved: 0,
  input_tokens: 20, output_tokens: 10, cached_input_tokens: 0, progress: 100, checkpoint: {}, result: {}, error: '',
  proposal_id: null, proposal: null, lease_expires_at: null, started_at: conversation.created_at, finished_at: conversation.updated_at,
  created_at: conversation.created_at, updated_at: conversation.updated_at,
  ...patch,
})

function chooseControlOption(controlLabel: string, optionLabel: string) {
  fireEvent.click(screen.getByLabelText(controlLabel))
  const options = screen.getByRole('listbox', { name: `${controlLabel} options` })
  fireEvent.click(within(options).getByRole('option', { name: optionLabel }))
}

function mockBillingPanelLoad(planKey: 'free' | 'pro' | 'team' = 'pro') {
  vi.spyOn(api, 'aiConversations').mockResolvedValue([conversation])
  vi.spyOn(api, 'aiConversation').mockResolvedValue(conversation)
  vi.spyOn(api, 'aiSkills').mockResolvedValue([])
  vi.spyOn(api, 'documents').mockResolvedValue([])
  vi.spyOn(api, 'aiModels').mockResolvedValue({
    available_models: [{ selection_id: 'openai:gpt-5.6-luna', source: 'platform', provider: 'openai', provider_name: 'OpenAI', model_name: 'gpt-5.6-luna', name: 'gpt-5.6-luna', short_name: 'GPT-5.6-luna', is_default: true, supported_reasoning_efforts: ['none', 'low', 'medium'], default_reasoning_effort: 'low', capability_source: 'openai-registry' }],
    default_model: { source: 'platform', provider: 'openai', model_name: 'gpt-5.6-luna', reasoning_effort: 'low' },
    restriction: { restricted_to_platform_models: true },
  })
  vi.spyOn(api, 'projectAIConfiguration').mockResolvedValue({
    id: 'config-1', project_id: 'project-1', is_enabled: true, project_enabled: true, platform_enabled: true,
    default_mode: 'advisor', allowed_modes: ['advisor', 'plan', 'agent', 'goal'], max_credit_budget: 25,
    project_max_credit_budget: 25, system_instructions: '', provider: 'openai', model_name: 'gpt-5.6-luna', allow_file_uploads: true,
    billing: { organization_id: 'organization-1', plan_key: planKey, credit_limit: null, credits_consumed: 0, credits_reserved: 0, credits_remaining: planKey === 'free' ? 0 : 10, can_manage_billing: true },
    updated_at: conversation.updated_at,
  })
}

describe('AIChatPanel', () => {
  afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
    vi.useRealTimers()
    window.history.replaceState({}, '', window.location.href)
    localStorage.removeItem(GOAL_WARNING_STORAGE_KEY)
    localStorage.removeItem('costruct-ai-chat-pinned')
  })

  it('slides an unpinned chat out after clicking away', async () => {
    mockBillingPanelLoad()
    render(<AIChatPanel projectId="project-1" boardId="board-1" boardName="Delivery board" selectedNodeIds={[]} openRequest={1} canWrite canDirectWrite />)
    const panel = await screen.findByRole('complementary', { name: 'AI assistant' })

    fireEvent.pointerDown(document.body)

    expect(panel).toHaveClass('ai-chat-panel--closing')
    expect(screen.queryByRole('button', { name: 'Open AI assistant' })).not.toBeInTheDocument()
    fireEvent.animationEnd(panel)
    expect(screen.getByRole('button', { name: 'Open AI assistant' })).toBeVisible()
  })

  it('keeps a pinned chat open after clicking away', async () => {
    localStorage.setItem('costruct-ai-chat-pinned', 'true')
    mockBillingPanelLoad()
    render(<AIChatPanel projectId="project-1" boardId="board-1" boardName="Delivery board" selectedNodeIds={[]} openRequest={1} canWrite canDirectWrite />)
    const panel = await screen.findByRole('complementary', { name: 'AI assistant' })

    fireEvent.pointerDown(document.body)

    expect(panel).toHaveClass('ai-chat-panel--pinned')
    expect(panel).not.toHaveClass('ai-chat-panel--closing')
  })

  it('shows only the paid-feature message for a free workspace', async () => {
    mockBillingPanelLoad('free')
    render(<AIChatPanel projectId="project-1" boardId="board-1" boardName="Delivery board" selectedNodeIds={[]} openRequest={1} canWrite canDirectWrite />)

    expect(await screen.findByRole('alert', { name: 'AI plan upgrade required' })).toBeVisible()
    expect(screen.queryByText('Ready when you are.')).not.toBeInTheDocument()
    expect(screen.queryByText(/Ask about this board/)).not.toBeInTheDocument()
  })

  it('uses browser Back to close the mobile assistant without leaving the board URL', async () => {
    vi.stubGlobal('matchMedia', vi.fn(() => ({ matches: true })))
    mockBillingPanelLoad()
    const boardUrl = window.location.href
    render(<AIChatPanel projectId="project-1" boardId="board-1" boardName="Delivery board" selectedNodeIds={[]} openRequest={1} canWrite canDirectWrite />)
    const panel = await screen.findByRole('complementary', { name: 'AI assistant' })
    await waitFor(() => expect(window.history.state).toMatchObject({ [AI_CHAT_MOBILE_HISTORY_KEY]: true }))

    window.history.replaceState({}, '', boardUrl)
    fireEvent.popState(window, { state: {} })

    expect(panel).toHaveClass('ai-chat-panel--closing')
    expect(window.location.href).toBe(boardUrl)
  })

  it('keeps the mobile close control visible and consumes its history entry', async () => {
    vi.stubGlobal('matchMedia', vi.fn(() => ({ matches: true })))
    const back = vi.spyOn(window.history, 'back').mockImplementation(() => undefined)
    mockBillingPanelLoad()
    render(<AIChatPanel projectId="project-1" boardId="board-1" boardName="Delivery board" selectedNodeIds={[]} openRequest={1} canWrite canDirectWrite />)
    const panel = await screen.findByRole('complementary', { name: 'AI assistant' })
    await waitFor(() => expect(window.history.state).toMatchObject({ [AI_CHAT_MOBILE_HISTORY_KEY]: true }))

    const close = screen.getByRole('button', { name: 'Close AI assistant' })
    expect(close).toHaveClass('ai-chat-panel__close')
    fireEvent.click(close)

    expect(panel).toHaveClass('ai-chat-panel--closing')
    expect(back).toHaveBeenCalledOnce()
  })

  it('opens from a canvas request, creates a session and sends bounded board context', async () => {
    const onSupport = vi.fn()
    vi.spyOn(api, 'aiConversations').mockResolvedValue([])
    vi.spyOn(api, 'aiSkills').mockResolvedValue([{ id: 'delivery-planning', name: 'Delivery planning', description: 'Plan delivery.' }])
    vi.spyOn(api, 'documents').mockResolvedValue([])
    vi.spyOn(api, 'aiModels').mockResolvedValue({
      available_models: [
        { selection_id: 'openai:gpt-5.6-luna', source: 'platform', provider: 'openai', provider_name: 'OpenAI', model_name: 'gpt-5.6-luna', name: 'gpt-5.6-luna', short_name: 'GPT-5.6-luna', is_default: true, supported_reasoning_efforts: ['none', 'low', 'medium'], default_reasoning_effort: 'low', capability_source: 'openai-registry' },
        { selection_id: 'openai:gpt-5.6-sol', source: 'platform', provider: 'openai', provider_name: 'OpenAI', model_name: 'gpt-5.6-sol', name: 'gpt-5.6-sol', short_name: 'GPT-5.6-sol', is_default: false, supported_reasoning_efforts: ['none', 'low', 'medium', 'high', 'xhigh', 'max'], default_reasoning_effort: 'medium', capability_source: 'openai-registry' },
        { selection_id: 'anthropic:claude-sonnet-4-5', source: 'platform', provider: 'anthropic', provider_name: 'Anthropic', model_name: 'claude-sonnet-4-5', name: 'Claude Sonnet 4.5', short_name: 'Claude Sonnet 4.5', is_default: false, supported_reasoning_efforts: ['low', 'medium', 'high'], default_reasoning_effort: 'high', capability_source: 'anthropic-models-api' },
        { selection_id: 'anthropic:claude-haiku-4-5', source: 'platform', provider: 'anthropic', provider_name: 'Anthropic', model_name: 'claude-haiku-4-5', name: 'Claude Haiku 4.5', short_name: 'Claude Haiku 4.5', is_default: false, supported_reasoning_efforts: [], default_reasoning_effort: null, capability_source: 'anthropic-models-api' },
      ],
      default_model: { source: 'platform', provider: 'openai', model_name: 'gpt-5.6-luna', reasoning_effort: 'low' },
      restriction: { restricted_to_platform_models: true },
    })
    vi.spyOn(api, 'projectAIConfiguration').mockResolvedValue({
      id: 'config-1', project_id: 'project-1', is_enabled: true, project_enabled: true, platform_enabled: true,
      default_mode: 'plan', allowed_modes: ['advisor', 'plan', 'agent', 'goal'], max_credit_budget: 25,
      project_max_credit_budget: 25, system_instructions: '', provider: 'openai', model_name: 'gpt-5.6', allow_file_uploads: true,
      billing: { organization_id: 'organization-1', plan_key: 'pro', credit_limit: null, credits_consumed: 0.00028, credits_reserved: 0, credits_remaining: 9.99972, can_manage_billing: true },
      updated_at: '2026-08-21T09:00:00Z',
    })
    const createConversation = vi.spyOn(api, 'createAIConversation').mockResolvedValue({ ...conversation, mode: 'plan' })
    vi.spyOn(api, 'patchAIConversation').mockResolvedValue({ ...conversation, mode: 'agent' })
    const send = vi.spyOn(api, 'sendAIMessage').mockResolvedValue({
      ...conversation, title: 'Review the selected work', message_count: 2, messages: [
        { id: 'message-1', role: 'user', content: 'Review the selected work', status: 'complete', attachment_ids: [], agent_run_id: null, agent_run: null, created_at: conversation.created_at },
      ],
    })

    render(<AIChatPanel
      projectId="project-1" boardId="board-1" boardName="Delivery board"
      selectedNodeIds={[]} selectedEdgeIds={[]}
      draftRequest={{ id: 1, value: 'Add to the canvas: ', canvasPosition: { x: 120, y: 240, layer_index: 2 }, canvasSelection: { nodeIds: ['node-1'], edgeIds: ['edge-1'] }, preferredMode: 'agent', confirmSend: true }}
      canWrite canDirectWrite onSupport={onSupport}
    />)
    expect(await screen.findByText(/Ask about this board/)).toBeVisible()
    expect(createConversation).toHaveBeenCalledWith('project-1', expect.objectContaining({ mode: 'plan' }))
    expect(screen.getByRole('button', { name: 'Grill me' })).toBeVisible()
    expect(screen.getByRole('button', { name: 'Project planning' })).toBeVisible()
    expect(screen.getByLabelText('Message Costruct AI')).toHaveValue('Add to the canvas: ')
    await waitFor(() => expect(screen.getByLabelText('AI chat mode')).toHaveTextContent('Agent'))
    await waitFor(() => expect(screen.getByLabelText('Message Costruct AI')).toHaveFocus())
    expect(screen.getByRole('button', { name: 'Send message' })).toHaveClass('needs-confirmation')
    expect(screen.getByText('Review the draft, then press send to confirm')).toBeVisible()
    expect(screen.getByText(/Viewing: Delivery board/)).toHaveTextContent('2 selected')
    expect(screen.queryByText(/Auto target/)).not.toBeInTheDocument()
    expect(screen.queryByText('Ready when you are.')).not.toBeInTheDocument()
    expect(send).not.toHaveBeenCalled()
    expect(screen.getByText('Ready')).toBeVisible()
    expect(screen.getByLabelText('AI model')).toHaveTextContent('OpenAI · GPT-5.6-luna')
    fireEvent.click(screen.getByRole('button', { name: 'Open support assistant' }))
    expect(onSupport).toHaveBeenCalledOnce()
    const controls = screen.getByLabelText('AI chat controls')
    const composer = screen.getByLabelText('Message Costruct AI')
    expect(controls.compareDocumentPosition(composer) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()

    fireEvent.change(screen.getByLabelText('Message Costruct AI'), { target: { value: 'Review the selected work' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send message' }))
    await waitFor(() => expect(send).toHaveBeenCalledWith('project-1', 'conversation-1', expect.objectContaining({
      content: 'Review the selected work', context: { selected_node_ids: ['node-1'], selected_edge_ids: ['edge-1'], board_id: 'board-1', board_name: 'Delivery board', canvas_position: { x: 120, y: 240, layer_index: 2 } }, credit_budget: 9,
    })))
  })

  it('keeps the submitted message visible and shows a waiting state until the server responds', async () => {
    mockBillingPanelLoad()
    let resolveSend!: (value: AIConversation) => void
    const delayedResponse = new Promise<AIConversation>((resolve) => { resolveSend = resolve })
    vi.spyOn(api, 'sendAIMessage').mockReturnValue(delayedResponse)

    render(<AIChatPanel projectId="project-1" boardId="board-1" boardName="Delivery board" selectedNodeIds={[]} openRequest={1} canWrite canDirectWrite />)
    await screen.findByText(/Ask about this board/)

    fireEvent.change(screen.getByLabelText('Message Costruct AI'), { target: { value: 'Check the delivery risks' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send message' }))

    const waiting = screen.getByRole('status', { name: 'Waiting for Costruct AI' })
    expect(screen.getByText('Check the delivery risks')).toBeVisible()
    expect(within(waiting).getByText('Waiting for the server to start the AI response…')).toBeVisible()
    expect(screen.getByText('Sending message…')).toBeVisible()
    expect(screen.getByLabelText('Message Costruct AI')).toBeDisabled()

    await act(async () => resolveSend({
      ...conversation,
      message_count: 1,
      messages: [{
        id: 'message-delayed', role: 'user', content: 'Check the delivery risks', status: 'complete', attachment_ids: [],
        agent_run_id: null, agent_run: null, created_at: conversation.created_at,
      }],
    }))

    await waitFor(() => expect(screen.queryByRole('status', { name: 'Waiting for Costruct AI' })).not.toBeInTheDocument())
    expect(screen.getByText('Check the delivery risks')).toBeVisible()
    expect(screen.getByLabelText('Message Costruct AI')).toBeEnabled()
  })

  it('captures the board visible at send time without rebinding the conversation during navigation', async () => {
    const priorConversation = { ...conversation, context: { board_name: 'Operations' } }
    mockBillingPanelLoad()
    vi.mocked(api.aiConversations).mockResolvedValue([priorConversation])
    vi.mocked(api.aiConversation).mockResolvedValue(priorConversation)
    const send = vi.spyOn(api, 'sendAIMessage').mockResolvedValue(priorConversation)
    const view = render(<AIChatPanel projectId="project-1" boardId="board-1" boardName="Operations" selectedNodeIds={[]} openRequest={1} canWrite canDirectWrite />)
    await screen.findByText(/Ask about this board/)

    view.rerender(<AIChatPanel projectId="project-1" boardId="board-2" boardName="New Board" selectedNodeIds={[]} openRequest={1} canWrite canDirectWrite />)
    expect(screen.getByText(/Viewing: New Board/)).toHaveTextContent('Switched from Operations')
    fireEvent.change(screen.getByLabelText('Message Costruct AI'), { target: { value: 'Create an organisational chart for a pizza shop' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send message' }))

    await waitFor(() => expect(send).toHaveBeenCalledWith('project-1', 'conversation-1', expect.objectContaining({
      active_board_id: 'board-2',
      content: 'Create an organisational chart for a pizza shop',
      context: expect.objectContaining({ board_id: 'board-2', board_name: 'New Board' }),
    })))
  })

  it('keeps one model-backed Depth control at the composer and persists model selection', async () => {
    const planConversation = { ...conversation, mode: 'plan' as const, context: {} }
    vi.spyOn(api, 'aiConversations').mockResolvedValue([planConversation])
    vi.spyOn(api, 'aiConversation').mockResolvedValue(planConversation)
    vi.spyOn(api, 'aiSkills').mockResolvedValue([])
    vi.spyOn(api, 'documents').mockResolvedValue([{
      id: 'document-1', project_id: 'project-1', model_object_id: null, linked_object_name: null,
      title: 'Release evidence', content_preview: 'Security gate evidence.', created_by_id: 'user-1', updated_by_id: 'user-1',
      created_at: conversation.created_at, updated_at: conversation.updated_at,
    }])
    vi.spyOn(api, 'aiModels').mockResolvedValue({
      available_models: [
        { selection_id: 'openai:gpt-5.6-luna', source: 'platform', provider: 'openai', provider_name: 'OpenAI', model_name: 'gpt-5.6-luna', name: 'gpt-5.6-luna', short_name: 'GPT-5.6-luna', is_default: true, supported_reasoning_efforts: ['none', 'low', 'medium'], default_reasoning_effort: 'low', capability_source: 'openai-registry' },
        { selection_id: 'openai:gpt-5.6-sol', source: 'platform', provider: 'openai', provider_name: 'OpenAI', model_name: 'gpt-5.6-sol', name: 'gpt-5.6-sol', short_name: 'GPT-5.6-sol', is_default: false, supported_reasoning_efforts: ['none', 'low', 'medium', 'high', 'xhigh', 'max'], default_reasoning_effort: 'medium', capability_source: 'openai-registry' },
        { selection_id: 'anthropic:claude-sonnet-4-5', source: 'platform', provider: 'anthropic', provider_name: 'Anthropic', model_name: 'claude-sonnet-4-5', name: 'Claude Sonnet 4.5', short_name: 'Claude Sonnet 4.5', is_default: false, supported_reasoning_efforts: ['low', 'medium', 'high'], default_reasoning_effort: 'high', capability_source: 'anthropic-models-api' },
        { selection_id: 'anthropic:claude-haiku-4-5', source: 'platform', provider: 'anthropic', provider_name: 'Anthropic', model_name: 'claude-haiku-4-5', name: 'Claude Haiku 4.5', short_name: 'Claude Haiku 4.5', is_default: false, supported_reasoning_efforts: [], default_reasoning_effort: null, capability_source: 'anthropic-models-api' },
        { selection_id: 'org:connection-1:model-1', source: 'organization', provider: 'custom_openai_compatible', provider_name: 'Acme AI', model_name: 'acme-reasoner', name: 'Acme Reasoner', short_name: 'Acme Reasoner', is_default: false, supported_reasoning_efforts: [], default_reasoning_effort: null, capability_source: 'connection_test' },
      ],
      default_model: { source: 'platform', provider: 'openai', model_name: 'gpt-5.6-luna', reasoning_effort: 'low' },
      restriction: { restricted_to_platform_models: true },
    })
    vi.spyOn(api, 'projectAIConfiguration').mockResolvedValue({
      id: 'config-1', project_id: 'project-1', is_enabled: true, project_enabled: true, platform_enabled: true,
      default_mode: 'advisor', allowed_modes: ['advisor', 'plan'], max_credit_budget: 25, project_max_credit_budget: 25,
      system_instructions: '', provider: 'openai', model_name: 'gpt-5.6-luna', allow_file_uploads: true, updated_at: conversation.updated_at,
    })
    let persistedConversation: AIConversation = planConversation
    const patch = vi.spyOn(api, 'patchAIConversation').mockImplementation(async (_projectId, _conversationId, payload) => {
      persistedConversation = { ...persistedConversation, ...payload, context: payload.context || persistedConversation.context }
      return persistedConversation
    })

    render(<AIChatPanel projectId="project-1" boardId="board-1" boardName="Delivery board" selectedNodeIds={[]} canWrite canDirectWrite />)
    fireEvent.click(screen.getByRole('button', { name: 'Open AI assistant' }))
    const model = await screen.findByLabelText('AI model')
    const controls = screen.getByLabelText('AI chat controls')
    expect(controls.querySelector(':scope > small')).toBeNull()
    expect(screen.getByLabelText('AI chat mode')).toHaveAccessibleDescription('Plan Ask focused questions, then shape a read-only plan.')
    expect(screen.queryByLabelText('Plan depth')).not.toBeInTheDocument()
    expect(screen.getByLabelText('Depth')).toHaveAccessibleDescription('low Use light reasoning for straightforward work with lower latency and cost.')
    expect(model).toHaveAccessibleDescription('OpenAI · GPT-5.6-luna Use gpt-5.6-luna for this conversation. Usage is charged to the organisation Costruct AI balance. This is the platform default.')
    chooseControlOption('AI model', 'OpenAI · GPT-5.6-sol')
    await waitFor(() => expect(patch).toHaveBeenCalledWith('project-1', 'conversation-1', { model_selection_id: 'openai:gpt-5.6-sol', reasoning_effort: 'medium' }))
    expect(model).toHaveAccessibleDescription('OpenAI · GPT-5.6-sol Use gpt-5.6-sol for this conversation. Usage is charged to the organisation Costruct AI balance.')
    expect(screen.getByLabelText('AI chat mode')).toBeVisible()
    chooseControlOption('AI model', 'Anthropic · Claude Sonnet 4.5')
    await waitFor(() => expect(patch).toHaveBeenCalledWith('project-1', 'conversation-1', { model_selection_id: 'anthropic:claude-sonnet-4-5', reasoning_effort: 'high' }))
    expect(screen.getByLabelText('Depth')).toHaveTextContent('high')
    fireEvent.click(screen.getByLabelText('Depth'))
    const reasoningOptions = screen.getByRole('listbox', { name: 'Depth options' })
    expect(within(reasoningOptions).getAllByRole('option').map((option) => option.getAttribute('aria-label'))).toEqual(['low', 'medium', 'high'])
    fireEvent.mouseEnter(within(reasoningOptions).getByRole('option', { name: 'low' }))
    expect(screen.getByRole('tooltip')).toHaveTextContent('lower latency and cost')
    fireEvent.click(within(reasoningOptions).getByRole('option', { name: 'low' }))
    await waitFor(() => expect(patch).toHaveBeenCalledWith('project-1', 'conversation-1', { reasoning_effort: 'low' }))
    chooseControlOption('AI model', 'Anthropic · Claude Haiku 4.5')
    await waitFor(() => expect(patch).toHaveBeenCalledWith('project-1', 'conversation-1', { model_selection_id: 'anthropic:claude-haiku-4-5', reasoning_effort: null }))
    expect(screen.getByLabelText('Depth')).toHaveTextContent('Fixed')
    expect(screen.getByLabelText('Depth')).toBeDisabled()
    expect(screen.getByLabelText('Depth')).toHaveAccessibleDescription('Fixed Claude Haiku 4.5 does not expose a configurable reasoning depth.')
    chooseControlOption('AI model', 'Acme AI · Acme Reasoner · Custom endpoint')
    await waitFor(() => expect(patch).toHaveBeenCalledWith('project-1', 'conversation-1', { model_selection_id: 'org:connection-1:model-1', reasoning_effort: null }))
    expect(screen.getByRole('button', { name: 'Chat settings' })).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: /Readiness review/ }))
    await waitFor(() => expect(patch).toHaveBeenCalledWith('project-1', 'conversation-1', {
      mode: 'advisor', context: { ai_journey: 'readiness', ai_journey_step: 0 },
    }))
    expect(await screen.findByLabelText('Readiness review steps')).toBeVisible()
    expect((screen.getByLabelText('Message Costruct AI') as HTMLTextAreaElement).value).toContain('intended outcome')
    fireEvent.change(screen.getByLabelText('Message Costruct AI'), { target: { value: '/skills' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send message' }))
    expect(screen.getByText('Chat context')).toBeVisible()
    fireEvent.click(screen.getByRole('checkbox'))
    await waitFor(() => expect(patch).toHaveBeenCalledWith('project-1', 'conversation-1', expect.objectContaining({
      context: expect.objectContaining({ selected_document_ids: ['document-1'] }),
    })))
  })

  it('does not let an in-flight poll switch back from a newly created conversation', async () => {
    mockBillingPanelLoad()
    const pollingConversation = { ...conversation, has_active_run: true }
    const freshConversation = {
      ...conversation,
      id: 'conversation-2',
      mode: 'plan' as const,
      has_active_run: false,
    }
    vi.mocked(api.aiConversations).mockResolvedValue([pollingConversation])
    let detailCalls = 0
    let resolveStalePoll!: (value: AIConversation) => void
    const stalePoll = new Promise<AIConversation>((resolve) => { resolveStalePoll = resolve })
    vi.mocked(api.aiConversation).mockImplementation(async () => {
      detailCalls += 1
      return detailCalls === 1 ? pollingConversation : stalePoll
    })
    vi.spyOn(api, 'createAIConversation').mockResolvedValue(freshConversation)
    const send = vi.spyOn(api, 'sendAIMessage').mockResolvedValue(freshConversation)

    render(<AIChatPanel projectId="project-1" boardId="board-1" boardName="Delivery board" selectedNodeIds={[]} openRequest={1} canWrite canDirectWrite />)
    await screen.findByText(/Ask about this board/)
    await waitFor(() => expect(detailCalls).toBe(2), { timeout: 3_000 })
    fireEvent.change(screen.getByLabelText('Message Costruct AI'), { target: { value: 'Unsaved draft' } })
    fireEvent.click(screen.getByRole('button', { name: 'Start new chat' }))
    await waitFor(() => expect(screen.getByLabelText('AI chat mode')).toHaveTextContent('Plan'))
    expect(screen.getByLabelText('Message Costruct AI')).toHaveValue('')
    expect(screen.getByLabelText('Message Costruct AI')).toHaveFocus()

    resolveStalePoll(pollingConversation)
    await waitFor(() => expect(screen.getByLabelText('AI chat mode')).toHaveTextContent('Plan'))
    fireEvent.change(screen.getByLabelText('Message Costruct AI'), { target: { value: 'Use the fresh conversation' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send message' }))
    await waitFor(() => expect(send).toHaveBeenCalledWith('project-1', 'conversation-2', expect.any(Object)))
  })

  it('renders assistant Markdown as full-width structured content', async () => {
    mockBillingPanelLoad()
    const markdownConversation: AIConversation = {
      ...conversation,
      message_count: 1,
      messages: [{
        id: 'message-markdown',
        role: 'assistant',
        content: '**Scope Question:** Should the diagram cover the complete workflow?\n\n- Complete customer-to-delivery\n- In-store ordering only\n\n[Review the BPMN guide](https://example.com/bpmn)',
        status: 'complete',
        attachment_ids: [],
        agent_run_id: null,
        agent_run: null,
        created_at: conversation.created_at,
      }],
    }
    vi.mocked(api.aiConversations).mockResolvedValue([markdownConversation])
    vi.mocked(api.aiConversation).mockResolvedValue(markdownConversation)

    render(<AIChatPanel projectId="project-1" boardId="board-1" boardName="Delivery board" selectedNodeIds={[]} openRequest={1} canWrite canDirectWrite />)

    const emphasis = await screen.findByText('Scope Question:')
    expect(emphasis.tagName).toBe('STRONG')
    const assistantMessage = emphasis.closest('article')
    expect(assistantMessage).toHaveClass('ai-chat-message--assistant')
    expect(within(assistantMessage!).queryByText('Costruct AI')).not.toBeInTheDocument()
    expect(assistantMessage?.querySelector('.ai-chat-markdown')).toBeInTheDocument()
    expect(within(assistantMessage!).getByRole('list')).toHaveTextContent('Complete customer-to-delivery')
    expect(within(assistantMessage!).getByRole('link', { name: 'Review the BPMN guide' })).toHaveAttribute('target', '_blank')
  })

  it('ticks the elapsed wait time while an AI response is running', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-08-21T09:00:02Z'))
    mockBillingPanelLoad()
    const runningConversation: AIConversation = {
      ...conversation,
      message_count: 1,
      has_active_run: true,
      messages: [{
        id: 'message-running', role: 'assistant', content: '', status: 'running', attachment_ids: [],
        agent_run_id: 'run-running', agent_run: makeAgentRun({
          id: 'run-running', status: 'running', progress: 20, started_at: '2026-08-21T09:00:01Z',
          finished_at: null, created_at: '2026-08-21T09:00:00Z', updated_at: '2026-08-21T09:00:01Z',
        }),
        created_at: '2026-08-21T09:00:00Z',
      }],
    }
    const polledConversation: AIConversation = {
      ...runningConversation,
      messages: runningConversation.messages?.map((message) => ({
        ...message,
        agent_run: message.agent_run ? {
          ...message.agent_run,
          // A refreshed timestamp must not recalibrate the visible clock.
          created_at: '2026-08-21T08:59:00Z',
        } : null,
      })),
    }
    vi.mocked(api.aiConversations).mockResolvedValue([runningConversation])
    vi.mocked(api.aiConversation).mockResolvedValueOnce(runningConversation).mockResolvedValue(polledConversation)

    render(<AIChatPanel projectId="project-1" boardId="board-1" boardName="Delivery board" selectedNodeIds={[]} openRequest={1} canWrite canDirectWrite />)
    await act(async () => { await Promise.resolve(); await Promise.resolve() })

    expect(screen.getByRole('timer', { name: 'AI response running for 2s' })).toBeVisible()
    act(() => vi.advanceTimersByTime(1_000))
    expect(screen.getByRole('timer', { name: 'AI response running for 3s' })).toBeVisible()
    await act(async () => { vi.advanceTimersByTime(1_000); await Promise.resolve() })
    expect(screen.getByRole('timer', { name: 'AI response running for 4s' })).toBeVisible()
    act(() => vi.advanceTimersByTime(1_000))
    expect(screen.getByRole('timer', { name: 'AI response running for 5s' })).toBeVisible()
  })

  it('preserves the final AI response time after completion', async () => {
    mockBillingPanelLoad()
    const completedConversation: AIConversation = {
      ...conversation,
      message_count: 1,
      messages: [{
        id: 'message-completed', role: 'assistant', content: 'Done.', status: 'complete', attachment_ids: [],
        agent_run_id: 'run-completed', agent_run: makeAgentRun({
          id: 'run-completed', created_at: '2026-08-21T09:00:00Z', started_at: '2026-08-21T09:00:04Z',
          finished_at: '2026-08-21T09:01:05Z', updated_at: '2026-08-21T09:01:05Z',
        }),
        created_at: '2026-08-21T09:00:00Z',
      }],
    }
    vi.mocked(api.aiConversations).mockResolvedValue([completedConversation])
    vi.mocked(api.aiConversation).mockResolvedValue(completedConversation)

    render(<AIChatPanel projectId="project-1" boardId="board-1" boardName="Delivery board" selectedNodeIds={[]} openRequest={1} canWrite canDirectWrite />)

    fireEvent.click(await screen.findByText('Run details'))
    expect(screen.getByText('1m 5s')).toBeVisible()
  })

  it('renders three clarification choices and submits the recommended response', async () => {
    mockBillingPanelLoad()
    const clarificationConversation: AIConversation = {
      ...conversation,
      message_count: 1,
      messages: [{
        id: 'message-clarification',
        role: 'assistant',
        content: 'I need one scope decision before I build the plan.',
        clarification: {
          question: 'Which pizza-sales workflow should the BPMN cover?',
          options: [
            { label: 'Customer to delivery', description: 'Cover ordering, payment, preparation, delivery, and completion.' },
            { label: 'In-store sale', description: 'Focus on counter ordering, payment, and collection.' },
            { label: 'Kitchen fulfilment', description: 'Focus on preparation, quality checks, and hand-off.' },
          ],
          recommended_option: 0,
          recommendation_reason: 'It matches the complete pizza-sales request and avoids missing hand-offs.',
        },
        status: 'complete',
        attachment_ids: [],
        agent_run_id: 'run-clarification',
        agent_run: null,
        created_at: conversation.created_at,
      }],
    }
    vi.mocked(api.aiConversations).mockResolvedValue([clarificationConversation])
    vi.mocked(api.aiConversation).mockResolvedValue(clarificationConversation)
    const send = vi.spyOn(api, 'sendAIMessage').mockResolvedValue(clarificationConversation)

    render(<AIChatPanel projectId="project-1" boardId="board-1" boardName="Delivery board" selectedNodeIds={[]} openRequest={1} canWrite canDirectWrite />)

    expect(await screen.findByText('Which pizza-sales workflow should the BPMN cover?')).toBeVisible()
    const choices = screen.getByRole('group', { name: 'Suggested responses' })
    expect(within(choices).getAllByRole('button')).toHaveLength(3)
    expect(within(choices).getByRole('button', { name: /Customer to delivery/ })).toHaveTextContent('Recommended')
    expect(screen.getByText('I need one scope decision before I build the plan.')).toBeVisible()
    expect(screen.queryByText('One decision needed')).not.toBeInTheDocument()
    expect(screen.queryByText(/Why Costruct AI recommends/)).not.toBeInTheDocument()
    expect(screen.getByLabelText('Different clarification response')).toBeVisible()

    fireEvent.click(within(choices).getByRole('button', { name: /Customer to delivery/ }))
    await waitFor(() => expect(send).toHaveBeenCalledWith('project-1', 'conversation-1', expect.objectContaining({
      content: expect.stringContaining('Selected response: Customer to delivery'),
    })))
  })

  it('shows the routing explanation and no Plan suggestion for Agent free-text clarification', async () => {
    mockBillingPanelLoad()
    const clarificationConversation: AIConversation = {
      ...conversation,
      mode: 'agent',
      message_count: 1,
      messages: [{
        id: 'message-agent-clarification',
        role: 'assistant',
        content: 'I could not resolve a supported mutation domain.',
        clarification: {
          question: 'What exact project item or area should I change, and what should happen?',
          options: [],
          recommended_option: null,
          recommendation_reason: 'Agent mode needs a concrete change and target.',
        },
        status: 'complete',
        attachment_ids: [],
        agent_run_id: 'run-agent-clarification',
        agent_run: null,
        created_at: conversation.created_at,
      }],
    }
    vi.mocked(api.aiConversations).mockResolvedValue([clarificationConversation])
    vi.mocked(api.aiConversation).mockResolvedValue(clarificationConversation)

    render(<AIChatPanel projectId="project-1" boardId="board-1" boardName="Delivery board" selectedNodeIds={[]} openRequest={1} canWrite canDirectWrite />)

    expect(await screen.findByText('I could not resolve a supported mutation domain.')).toBeVisible()
    expect(screen.getByText('What exact project item or area should I change, and what should happen?')).toBeVisible()
    expect(screen.queryByRole('group', { name: 'Suggested responses' })).not.toBeInTheDocument()
    expect(screen.queryByText('Create plan')).not.toBeInTheDocument()
    expect(screen.getByLabelText('Different clarification response')).toBeVisible()
  })

  it('does not expose a legacy technical router choice prompt', async () => {
    mockBillingPanelLoad()
    const routerFailureConversation: AIConversation = {
      ...conversation,
      mode: 'plan',
      message_count: 1,
      messages: [{
        id: 'message-router-failure',
        role: 'assistant',
        content: 'The routing response was malformed, so I did not make a project change.',
        clarification: {
          question: 'What should I do next?',
          options: [
            { label: 'Answer only', description: 'Give a read-only explanation.' },
            { label: 'Specify change', description: 'Name the exact target.' },
            { label: 'Create plan', description: 'Produce a plan.' },
          ],
          recommended_option: 0,
          recommendation_reason: 'Read-only is the safe default.',
        },
        status: 'complete',
        attachment_ids: [],
        agent_run_id: 'run-router-failure',
        agent_run: makeAgentRun({
          id: 'run-router-failure',
          result: { orchestration: { routing: { decision: { reason_code: 'MODEL_MALFORMED' } } } },
        }),
        created_at: conversation.created_at,
      }],
    }
    vi.mocked(api.aiConversations).mockResolvedValue([routerFailureConversation])
    vi.mocked(api.aiConversation).mockResolvedValue(routerFailureConversation)

    render(<AIChatPanel projectId="project-1" boardId="board-1" boardName="Delivery board" selectedNodeIds={[]} openRequest={1} canWrite canDirectWrite />)

    expect(await screen.findByText('The routing response was malformed, so I did not make a project change.')).toBeVisible()
    expect(screen.queryByText('What should I do next?')).not.toBeInTheDocument()
    expect(screen.queryByText('Answer only')).not.toBeInTheDocument()
    expect(screen.queryByText('Specify change')).not.toBeInTheDocument()
    expect(screen.queryByText('Create plan')).not.toBeInTheDocument()
  })

  it('submits a free-text alternative to a structured clarification', async () => {
    mockBillingPanelLoad()
    const clarificationConversation: AIConversation = {
      ...conversation,
      message_count: 1,
      messages: [{
        id: 'message-custom-clarification', role: 'assistant', content: 'Choose a scope.',
        clarification: {
          question: 'Which workflow?',
          options: [
            { label: 'End to end', description: 'Use the complete flow.' },
            { label: 'Front of house', description: 'Use ordering and payment.' },
            { label: 'Back of house', description: 'Use kitchen fulfilment.' },
          ],
          recommended_option: 0,
          recommendation_reason: 'It preserves the complete context.',
        },
        status: 'complete', attachment_ids: [], agent_run_id: 'run-custom', agent_run: null,
        created_at: conversation.created_at,
      }],
    }
    vi.mocked(api.aiConversations).mockResolvedValue([clarificationConversation])
    vi.mocked(api.aiConversation).mockResolvedValue(clarificationConversation)
    const send = vi.spyOn(api, 'sendAIMessage').mockResolvedValue(clarificationConversation)

    render(<AIChatPanel projectId="project-1" boardId="board-1" boardName="Delivery board" selectedNodeIds={[]} openRequest={1} canWrite canDirectWrite />)
    const alternative = await screen.findByLabelText('Different clarification response')
    expect(alternative).toHaveAttribute('rows', '1')
    expect(alternative).toHaveAttribute('placeholder', 'Something different…')
    let measuredHeight = 72
    Object.defineProperty(alternative, 'scrollHeight', { configurable: true, get: () => measuredHeight })
    fireEvent.change(alternative, { target: { value: 'Cover online ordering.' } })
    await waitFor(() => expect(alternative).toHaveStyle({ height: '72px', overflowY: 'hidden' }))
    measuredHeight = 180
    fireEvent.change(alternative, { target: { value: 'Cover online ordering through kitchen pickup only.' } })
    await waitFor(() => expect(alternative).toHaveStyle({ height: '120px', overflowY: 'auto' }))
    fireEvent.click(screen.getByRole('button', { name: 'Send different response' }))

    await waitFor(() => expect(send).toHaveBeenCalledWith('project-1', 'conversation-1', expect.objectContaining({
      content: expect.stringContaining('My response: Cover online ordering through kitchen pickup only.'),
    })))
  })

  it('submits a custom clarification with Enter and keeps Shift+Enter for a new line', async () => {
    mockBillingPanelLoad()
    const clarificationConversation: AIConversation = {
      ...conversation,
      message_count: 1,
      messages: [{
        id: 'message-keyboard-clarification', role: 'assistant', content: 'Choose a scope.',
        clarification: {
          question: 'Which workflow?',
          options: [
            { label: 'End to end', description: 'Use the complete flow.' },
            { label: 'Front of house', description: 'Use ordering and payment.' },
            { label: 'Back of house', description: 'Use kitchen fulfilment.' },
          ],
          recommended_option: 0,
          recommendation_reason: 'It preserves the complete context.',
        },
        status: 'complete', attachment_ids: [], agent_run_id: 'run-keyboard', agent_run: null,
        created_at: conversation.created_at,
      }],
    }
    vi.mocked(api.aiConversations).mockResolvedValue([clarificationConversation])
    vi.mocked(api.aiConversation).mockResolvedValue(clarificationConversation)
    const send = vi.spyOn(api, 'sendAIMessage').mockResolvedValue(clarificationConversation)

    render(<AIChatPanel projectId="project-1" boardId="board-1" boardName="Delivery board" selectedNodeIds={[]} openRequest={1} canWrite canDirectWrite />)
    const alternative = await screen.findByLabelText('Different clarification response')
    fireEvent.change(alternative, { target: { value: 'Use the checkout flow.' } })
    fireEvent.keyDown(alternative, { key: 'Enter', shiftKey: true })
    expect(send).not.toHaveBeenCalled()
    fireEvent.keyDown(alternative, { key: 'Enter' })

    await waitFor(() => expect(send).toHaveBeenCalledWith('project-1', 'conversation-1', expect.objectContaining({
      content: expect.stringContaining('My response: Use the checkout flow.'),
    })))
  })

  it('renders a Codex-style structured Plan and accepts it into Agent mode', async () => {
    mockBillingPanelLoad()
    const planRun = makeAgentRun({ id: 'plan-run-1', status: 'completed' })
    const planConversation: AIConversation = {
      ...conversation,
      mode: 'plan',
      message_count: 1,
      messages: [{
        id: 'message-plan', role: 'assistant', content: 'The implementation plan is ready.',
        plan: {
          title: 'Pizza sales BPMN',
          objective: 'Create a readable customer-to-delivery process.',
          steps: [
            { title: 'Define participants', description: 'Create customer, shop, kitchen, and delivery lanes.', acceptance_checks: ['Every activity has an accountable lane.'] },
            { title: 'Connect the flow', description: 'Add order, payment, preparation, dispatch, and completion.', acceptance_checks: ['The happy path reaches an end event.'] },
          ],
          dependencies: ['Use the active delivery board.'],
          risks: ['Exception paths may need a follow-up pass.'],
          acceptance_criteria: ['The BPMN reads clearly from order to completion.'],
        },
        status: 'complete', attachment_ids: [], agent_run_id: planRun.id, agent_run: planRun,
        created_at: conversation.created_at,
      }],
    }
    vi.mocked(api.aiConversations).mockResolvedValue([planConversation])
    vi.mocked(api.aiConversation).mockResolvedValue(planConversation)
    const acceptedConversation = { ...planConversation, mode: 'agent' as const, context: { accepted_plan_run_id: planRun.id }, has_active_run: true }
    const patch = vi.spyOn(api, 'patchAIConversation').mockResolvedValue(acceptedConversation)
    const send = vi.spyOn(api, 'sendAIMessage').mockResolvedValue(acceptedConversation)

    render(<AIChatPanel projectId="project-1" boardId="board-1" boardName="Delivery board" selectedNodeIds={[]} openRequest={1} canWrite canDirectWrite />)

    const plan = await screen.findByLabelText('Implementation plan')
    expect(plan).toHaveTextContent('Pizza sales BPMN')
    expect(within(plan).getAllByRole('list')[0]).toHaveTextContent('Define participants')
    expect(plan).toHaveTextContent('Dependencies')
    expect(plan).toHaveTextContent('Risks')
    expect(plan).toHaveTextContent('Done when')
    const dependencies = within(plan).getByRole('button', { name: 'Dependencies 1 item' })
    const risks = within(plan).getByRole('button', { name: 'Risks 1 item' })
    const doneWhen = within(plan).getByRole('button', { name: 'Done when 1 item' })
    expect(dependencies).toHaveAttribute('aria-expanded', 'false')
    expect(risks).toHaveAttribute('aria-expanded', 'false')
    expect(doneWhen).toHaveAttribute('aria-expanded', 'true')
    fireEvent.click(dependencies)
    expect(dependencies).toHaveAttribute('aria-expanded', 'true')
    expect(within(plan).getByText('Use the active delivery board.')).toBeVisible()
    expect(within(plan).getByRole('button', { name: 'Keep planning' })).toBeVisible()
    fireEvent.click(within(plan).getByRole('button', { name: /Implement plan/ }))

    await waitFor(() => expect(patch).toHaveBeenCalledWith('project-1', 'conversation-1', {
      mode: 'agent', context: { accepted_plan_run_id: 'plan-run-1' },
    }))
    await waitFor(() => expect(send).toHaveBeenCalledWith('project-1', 'conversation-1', expect.objectContaining({
      content: 'Implement the accepted plan.',
      context: expect.objectContaining({ accepted_plan_run_id: 'plan-run-1', board_id: 'board-1' }),
    })))
    expect(screen.getByLabelText('AI chat mode')).toHaveTextContent('Agent')
  })

  it('offers one guarded undo for changes made from an accepted Plan', async () => {
    mockBillingPanelLoad()
    const implementationRun = makeAgentRun({
      checkpoint: { chat_mode: 'agent', context: { accepted_plan_run_id: 'plan-run-1' } },
      result: { applied_version_id: 'version-after-agent' },
    })
    const implementationConversation: AIConversation = {
      ...conversation,
      mode: 'agent',
      context: { accepted_plan_run_id: 'plan-run-1' },
      message_count: 1,
      messages: [{
        id: 'message-agent-result', role: 'assistant', content: 'The accepted Plan change was applied.',
        status: 'complete', attachment_ids: [], agent_run_id: implementationRun.id, agent_run: implementationRun,
        created_at: conversation.created_at,
      }],
    }
    vi.mocked(api.aiConversations).mockResolvedValue([implementationConversation])
    vi.mocked(api.aiConversation).mockResolvedValue(implementationConversation)
    const undo = vi.spyOn(api, 'undoPlanAgentRun').mockResolvedValue(makeAgentRun({
      ...implementationRun,
      result: { ...implementationRun.result, undone_at: conversation.updated_at, undo_safety_version_id: 'version-safety' },
    }))

    render(<AIChatPanel projectId="project-1" boardId="board-1" boardName="Delivery board" selectedNodeIds={[]} openRequest={1} canWrite canDirectWrite />)
    fireEvent.click(await screen.findByRole('button', { name: 'Undo' }))
    const confirmation = await screen.findByRole('alertdialog', { name: 'Undo Agent changes' })
    expect(confirmation).toHaveTextContent('save a safety version')
    fireEvent.click(within(confirmation).getByRole('button', { name: 'Undo all agent changes' }))
    await waitFor(() => expect(undo).toHaveBeenCalledWith('project-1', implementationRun.id, false))
  })

  it.each([
    { planKey: 'free', limit: 0, code: 'subscription_required', alertName: 'AI plan upgrade required', heading: 'Unlock co:struct AI', action: 'View Pro', href: '/pricing?intent=ai-upgrade&return_to=%2Fprojects%2Fproject-1%2Fboards%2Fboard-1&organization_id=organization-1' },
    { planKey: 'pro', limit: 0, code: 'insufficient_credits', alertName: 'AI credits required', heading: 'This workspace is out of credit', action: 'Manage AI credits', href: '/pricing?intent=ai-credits&return_to=%2Fprojects%2Fproject-1%2Fboards%2Fboard-1&organization_id=organization-1#credits' },
  ])('shows the correct billing path when $planKey AI access is exhausted', async ({ planKey, limit, code, alertName, heading, action, href }) => {
    mockBillingPanelLoad()
    vi.spyOn(api, 'sendAIMessage').mockRejectedValue(Object.assign(new Error(`The plan allows ${limit} AI credits.`), {
      status: 403,
      body: { detail: { code, plan_key: planKey, limit, consumed: limit, reserved: 0 } },
    }))

    render(<AIChatPanel projectId="project-1" boardId="board-1" boardName="Delivery board" selectedNodeIds={[]} openRequest={1} canWrite canDirectWrite />)
    await screen.findByText(/Ask about this board/)
    fireEvent.change(screen.getByLabelText('Message Costruct AI'), { target: { value: 'Help me plan this work' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send message' }))

    const callout = await screen.findByRole('alert', { name: alertName })
    expect(callout).toHaveTextContent(heading)
    const billingLink = screen.getByRole('link', { name: new RegExp(action) })
    expect(billingLink).toHaveAttribute('href', href)
    expect(billingLink).not.toHaveAttribute('target')
    expect(screen.getByLabelText('Message Costruct AI')).toBeDisabled()
  })

  it('warns once per browser before Goal and starts it with the optional total cap', async () => {
    mockBillingPanelLoad()
    const goalConversation = { ...conversation, mode: 'goal' as const }
    const patch = vi.spyOn(api, 'patchAIConversation').mockImplementation(async (_projectId, _conversationId, payload) => ({ ...conversation, ...payload }))
    vi.mocked(api.aiConversation).mockResolvedValue(conversation)
    const createGoal = vi.spyOn(api, 'createAIGoal').mockResolvedValue(makeGoal({ status: 'active', can_pause: true, can_resume: false, can_undo: false, undo_requires_confirmation: false }))
    const sendMessage = vi.spyOn(api, 'sendAIMessage')

    render(<AIChatPanel projectId="project-1" boardId="board-1" boardName="Delivery board" selectedNodeIds={[]} openRequest={1} canWrite canDirectWrite />)
    await screen.findByText(/Ask about this board/)
    fireEvent.click(screen.getByLabelText('AI chat mode'))
    const modeOptions = screen.getByRole('listbox', { name: 'AI chat mode options' })
    expect(within(modeOptions).getAllByRole('option').map((option) => option.getAttribute('aria-label'))).toEqual(['Advisor', 'Plan', 'Agent', 'Goal'])
    const goalOption = within(modeOptions).getByRole('option', { name: 'Goal' })
    fireEvent.mouseEnter(goalOption)
    expect(screen.getByRole('tooltip')).toHaveTextContent(/autonomously.*total run limit/i)
    fireEvent.click(goalOption)

    const warning = await screen.findByRole('dialog', { name: 'Goal can use credits quickly' })
    expect(warning).toHaveTextContent(/multiple LLM requests/i)
    expect(warning).toHaveTextContent(/pause it at any time/i)
    expect(warning).toHaveTextContent(/administrator-defined total credit ceiling/i)
    fireEvent.change(screen.getByLabelText('Optional Goal credit cap'), { target: { value: '5' } })
    fireEvent.click(screen.getByRole('button', { name: 'I understand, use Goal' }))
    await waitFor(() => expect(patch).toHaveBeenCalledWith('project-1', 'conversation-1', { mode: 'goal' }))
    expect(localStorage.getItem(GOAL_WARNING_STORAGE_KEY)).toBe('2026-08-23')
    chooseControlOption('AI chat mode', 'Advisor')
    await waitFor(() => expect(screen.getByLabelText('AI chat mode')).toHaveTextContent('Advisor'))
    chooseControlOption('AI chat mode', 'Goal')
    await waitFor(() => expect(screen.getByLabelText('AI chat mode')).toHaveTextContent('Goal'))
    expect(screen.queryByRole('dialog', { name: 'Goal can use credits quickly' })).not.toBeInTheDocument()

    fireEvent.change(screen.getByLabelText('Message Costruct AI'), { target: { value: 'Add one accountable security control' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send message' }))
    await waitFor(() => expect(createGoal).toHaveBeenCalledWith('project-1', 'conversation-1', {
      objective: 'Add one accountable security control', user_credit_cap: 5, reasoning_effort: 'low', active_board_id: 'board-1',
    }))
    expect(sendMessage).not.toHaveBeenCalled()
  })

  it('requires the warning before sending from an existing Goal conversation', async () => {
    mockBillingPanelLoad()
    const goalConversation = { ...conversation, mode: 'goal' as const }
    vi.mocked(api.aiConversations).mockResolvedValue([goalConversation])
    vi.mocked(api.aiConversation).mockResolvedValue(goalConversation)
    vi.spyOn(api, 'patchAIConversation').mockResolvedValue(goalConversation)
    const createGoal = vi.spyOn(api, 'createAIGoal').mockResolvedValue(makeGoal({ status: 'active' }))

    render(<AIChatPanel projectId="project-1" boardId="board-1" boardName="Delivery board" selectedNodeIds={[]} openRequest={1} canWrite canDirectWrite />)
    await screen.findByText(/Ask about this board/)
    fireEvent.change(screen.getByLabelText('Message Costruct AI'), { target: { value: 'Create the delivery control' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send message' }))

    expect(await screen.findByRole('dialog', { name: 'Goal can use credits quickly' })).toBeVisible()
    expect(createGoal).not.toHaveBeenCalled()
    expect(screen.getByLabelText('Message Costruct AI')).toHaveValue('Create the delivery control')

    fireEvent.click(screen.getByRole('button', { name: 'I understand, use Goal' }))
    await waitFor(() => expect(localStorage.getItem(GOAL_WARNING_STORAGE_KEY)).toBe('2026-08-23'))
    fireEvent.click(screen.getByRole('button', { name: 'Send message' }))
    await waitFor(() => expect(createGoal).toHaveBeenCalledWith('project-1', 'conversation-1', {
      objective: 'Create the delivery control', reasoning_effort: 'low', active_board_id: 'board-1',
    }))
  })

  it('shows durable Goal progress, cap-aware resume, evidence provenance and guarded undo', async () => {
    mockBillingPanelLoad()
    const pausedGoal = makeGoal({ final_version_id: 'version-final-1234' })
    const goalConversation = { ...conversation, mode: 'goal' as const, goal: pausedGoal }
    vi.mocked(api.aiConversations).mockResolvedValue([goalConversation])
    vi.mocked(api.aiConversation).mockResolvedValue(goalConversation)
    const sendFeedback = vi.spyOn(api, 'sendAIMessage').mockResolvedValue(goalConversation)
    const resume = vi.spyOn(api, 'resumeAIGoal').mockResolvedValue(pausedGoal)
    const undo = vi.spyOn(api, 'undoAIGoal').mockResolvedValue(makeGoal({ status: 'undone', can_resume: false, can_cancel: false, can_undo: false, undone_at: conversation.updated_at }))

    render(<AIChatPanel projectId="project-1" boardId="board-1" boardName="Delivery board" selectedNodeIds={[]} openRequest={1} canWrite canDirectWrite />)
    const card = await screen.findByLabelText('Goal progress')
    expect(card).toHaveTextContent('Paused')
    expect(card).toHaveTextContent('3 of 10 credits used')
    expect(card).toHaveTextContent('openai · gpt-5.6-luna · low reasoning')
    expect(card).toHaveTextContent('The control now exists.')
    expect(card).toHaveTextContent('version:version-final')
    expect(screen.getByLabelText('Message Costruct AI')).toBeEnabled()
    expect(screen.getByLabelText('Message Costruct AI')).toHaveAttribute('placeholder', 'Add feedback before resuming Goal…')
    fireEvent.change(screen.getByLabelText('Message Costruct AI'), { target: { value: 'Use the security owner from the project roster.' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send message' }))
    await waitFor(() => expect(sendFeedback).toHaveBeenCalledWith('project-1', 'conversation-1', expect.objectContaining({ content: 'Use the security owner from the project roster.' })))
    fireEvent.change(screen.getByLabelText('Updated Goal credit cap'), { target: { value: '8' } })
    fireEvent.click(screen.getByRole('button', { name: 'Resume' }))
    await waitFor(() => expect(resume).toHaveBeenCalledWith('project-1', pausedGoal.id, 8))

    fireEvent.click(screen.getByRole('button', { name: 'Undo Goal' }))
    expect(screen.getByRole('alertdialog')).toHaveTextContent('Later project changes will be overwritten')
    fireEvent.click(screen.getByRole('button', { name: 'Undo and restore' }))
    await waitFor(() => expect(undo).toHaveBeenCalledWith('project-1', pausedGoal.id, true))
  })

  it('explains the governed hand-off when a Goal is awaiting review', async () => {
    mockBillingPanelLoad()
    const reviewGoal = makeGoal({ status: 'awaiting_review', can_resume: false, can_cancel: false, can_undo: false, final_version_id: 'version-final-1234', pause_reason: '' })
    const goalConversation = { ...conversation, mode: 'goal' as const, goal: reviewGoal }
    vi.mocked(api.aiConversations).mockResolvedValue([goalConversation])
    vi.mocked(api.aiConversation).mockResolvedValue(goalConversation)

    render(<AIChatPanel projectId="project-1" boardId="board-1" boardName="Delivery board" selectedNodeIds={[]} openRequest={1} canWrite canDirectWrite />)
    const card = await screen.findByLabelText('Goal progress')
    expect(card).toHaveTextContent('Awaiting lead review')
    expect(card).toHaveTextContent(/assign the lead approver/i)
    expect(card).toHaveTextContent('final version version-final-1234')
  })

  it('shows a friendly summary for an automatically applied Agent change', async () => {
    const proposalConversation: AIConversation = {
      ...conversation, mode: 'agent', message_count: 2, has_active_run: false,
      messages: [{
        id: 'message-2', role: 'assistant', content: 'I created the pizza sales process.', status: 'complete',
        attachment_ids: [], agent_run_id: 'run-1', created_at: conversation.created_at,
        agent_run: {
          id: 'run-1', project_id: 'project-1', created_by_id: 'user-1', conversation_id: 'conversation-1',
          base_version_id: 'version-1', title: 'Create a process', instructions: 'Create a process', status: 'completed',
          provider: 'openai', model_name: 'gpt-5.6-luna', worker_id: 'worker-1', attempt: 1, max_attempts: 3,
          credit_budget: 25, credits_consumed: 3, credits_reserved: 0, input_tokens: 20, output_tokens: 10,
          cached_input_tokens: 0, progress: 100, checkpoint: { chat_mode: 'agent' }, result: { applied_version_id: 'version-2' }, error: '', proposal_id: 'proposal-1',
          proposal: {
            id: 'proposal-1', project_id: 'project-1', created_by: { id: 'user-1' }, agent_run_id: 'run-1',
            operation: 'create_bpmn_process', summary: 'Create the pizza sales process',
            payload: {
              board_id: 'board-1', name: 'Pizza sales process',
              nodes: [
                { key: 'start', node_type: 'bpmnStartEvent', label: 'Order received' },
                { key: 'prepare', node_type: 'bpmnTask', label: 'Prepare pizza' },
                { key: 'end', node_type: 'bpmnEndEvent', label: 'Order complete' },
              ],
              edges: [
                { source_key: 'start', target_key: 'prepare' },
                { source_key: 'prepare', target_key: 'end' },
              ],
            },
            status: 'applied', decision_comment: 'Automatically applied by Agent mode', result: {},
            created_at: conversation.created_at, updated_at: conversation.updated_at,
          },
          lease_expires_at: null, started_at: conversation.created_at, finished_at: conversation.updated_at,
          created_at: conversation.created_at, updated_at: conversation.updated_at,
        },
      }],
    }
    vi.spyOn(api, 'aiConversations').mockResolvedValue([proposalConversation])
    vi.spyOn(api, 'aiConversation').mockResolvedValue(proposalConversation)
    vi.spyOn(api, 'aiSkills').mockResolvedValue([])
    vi.spyOn(api, 'documents').mockResolvedValue([])
    vi.spyOn(api, 'aiModels').mockResolvedValue({
      available_models: [{ selection_id: 'openai:gpt-5.6-luna', source: 'platform', provider: 'openai', provider_name: 'OpenAI', model_name: 'gpt-5.6-luna', name: 'gpt-5.6-luna', short_name: 'GPT-5.6-luna', is_default: true, supported_reasoning_efforts: ['none', 'low', 'medium'], default_reasoning_effort: 'low', capability_source: 'openai-registry' }],
      default_model: { source: 'platform', provider: 'openai', model_name: 'gpt-5.6-luna', reasoning_effort: 'low' },
      restriction: { restricted_to_platform_models: true },
    })
    vi.spyOn(api, 'projectAIConfiguration').mockResolvedValue({
      id: 'config-1', project_id: 'project-1', is_enabled: true, project_enabled: true, platform_enabled: true,
      default_mode: 'agent', allowed_modes: ['advisor', 'agent'], max_credit_budget: 25, project_max_credit_budget: 25,
      system_instructions: '', provider: 'openai', model_name: 'gpt-5.6-luna', allow_file_uploads: true,
      updated_at: conversation.updated_at,
    })
    render(<AIChatPanel projectId="project-1" boardId="board-1" boardName="Delivery board" selectedNodeIds={[]} openRequest={1} canWrite canDirectWrite />)
    const card = await screen.findByLabelText('Agent project change')
    expect(card).toHaveTextContent('Changes applied')
    expect(card).toHaveTextContent('Applied automatically')
    expect(card).toHaveTextContent('BPMN process · 1 change')
    expect(card).not.toHaveTextContent('Delivery board')
    expect(card).not.toHaveTextContent('3 — Order received, Prepare pizza, Order complete')
    expect(card).not.toHaveTextContent('2 directed sequence flows')
    expect(card).not.toHaveTextContent('3 of 25 credits')
    expect(screen.getByText('I created the pizza sales process.')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Approve and apply' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Reject' })).not.toBeInTheDocument()
    expect(card).not.toHaveTextContent('board-1')
    expect(card).not.toHaveTextContent('source_key')

    fireEvent.click(within(card).getByRole('button', { name: 'Details' }))
    const details = screen.getByRole('dialog', { name: 'Agent change details' })
    expect(details).toHaveTextContent('Delivery board')
    expect(details).toHaveTextContent('Order received')
    expect(details).toHaveTextContent('Prepare pizza')
    expect(details).toHaveTextContent('Order complete')
    expect(details).toHaveTextContent('3 of 25 credits')
    expect(details).toHaveTextContent('AI summary')
    expect(details).not.toHaveTextContent('Show technical payload')
    expect(details).not.toHaveTextContent('source_key')
    expect(details).not.toHaveTextContent('board-1')
  })

  it('refreshes the active project once when a retried run completes and applies a version', async () => {
    const failedRun = makeAgentRun({ id: 'run-retried', status: 'failed', result: {}, error: 'provider failed' })
    const completedRun = makeAgentRun({
      id: 'run-retried', status: 'completed', result: { applied_version_id: 'version-after-retry' }, error: '',
    })
    const failedConversation: AIConversation = {
      ...conversation, mode: 'agent', messages: [{
        id: 'message-retry', role: 'assistant', content: 'The specialist failed', status: 'complete', attachment_ids: [],
        agent_run_id: failedRun.id, agent_run: failedRun, created_at: conversation.created_at,
      }],
    }
    const completedConversation: AIConversation = {
      ...failedConversation, messages: [{ ...failedConversation.messages![0], content: 'Applied after retry', agent_run: completedRun }],
    }
    mockBillingPanelLoad()
    vi.mocked(api.aiConversations).mockResolvedValue([failedConversation])
    vi.mocked(api.aiConversation)
      .mockResolvedValueOnce(failedConversation)
      .mockResolvedValueOnce(completedConversation)
    vi.spyOn(api, 'retryAgentRun').mockResolvedValue(completedRun)
    const onProjectChanged = vi.fn()

    render(<AIChatPanel
      projectId="project-1" boardId="board-1" boardName="Delivery board" selectedNodeIds={[]}
      openRequest={1} canWrite canDirectWrite onProjectChanged={onProjectChanged}
    />)
    fireEvent.click(await screen.findByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(onProjectChanged).toHaveBeenCalledOnce())
    expect(await screen.findByText('Applied after retry')).toBeVisible()
  })
})
