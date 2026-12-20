import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from './api'
import { McpSetupDialog } from './McpSetupDialog'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

it('shows a new secret once while keeping client configuration credential-free', async () => {
  const rawToken = 'opmcp_super-secret-value'
  vi.spyOn(api, 'mcpTokens').mockResolvedValue([])
  vi.spyOn(api, 'changeProposals').mockResolvedValue([])
  const createToken = vi.spyOn(api, 'createMcpToken').mockResolvedValue({
    id: 'token-1', project_id: 'project-1', created_by_id: 'user-1',
    name: 'Local AI assistant', access_level: 'propose', is_active: true,
    capabilities: ['project.read', 'canvas.propose'],
    created_at: '2026-08-15T00:00:00Z', expires_at: '2026-11-13T00:00:00Z',
    last_used_at: null, raw_token: rawToken,
  })

  render(<McpSetupDialog projectId="project-1" canWrite canDirectWrite onClose={vi.fn()} />)
  await waitFor(() => expect(api.mcpTokens).toHaveBeenCalled())
  fireEvent.click(screen.getByRole('button', { name: 'Create token' }))

  expect(await screen.findByText(rawToken)).toBeVisible()
  expect(createToken).toHaveBeenCalledWith('project-1', {
    name: 'Local AI assistant', access_level: 'propose', expires_in_hours: 24,
    capabilities: [
      'project.read', 'boards.read', 'objects.read', 'documents.read', 'proposals.read', 'roadmaps.read', 'architecture.read', 'bpmn.read', 'dbml.read', 'versions.read',
      'objects.propose', 'canvas.propose', 'boards.propose', 'documents.propose', 'roadmaps.propose', 'architecture.propose', 'bpmn.propose', 'dbml.propose', 'versions.propose',
    ],
  })
  fireEvent.click(screen.getByRole('tab', { name: 'Codex' }))
  const configuration = screen.getByText(/\[mcp_servers\.project_canvas\]/).textContent || ''
  expect(configuration).toContain('bearer_token_env_var = "PROJECT_CANVAS_MCP_TOKEN"')
  expect(configuration).toContain('http_headers = { "User-Agent" = "Mozilla/5.0 (compatible; Costruct MCP Client)" }')
  expect(configuration).not.toContain(rawToken)
})

it('creates MCP tokens with an expiry in hours or days', async () => {
  vi.spyOn(api, 'mcpTokens').mockResolvedValue([])
  vi.spyOn(api, 'changeProposals').mockResolvedValue([])
  const createToken = vi.spyOn(api, 'createMcpToken').mockResolvedValue({
    id: 'token-2', project_id: 'project-1', created_by_id: 'user-1',
    name: 'Local AI assistant', access_level: 'propose', is_active: true,
    capabilities: [], created_at: '2026-08-15T00:00:00Z', expires_at: '2026-09-08T00:00:00Z',
    last_used_at: null, raw_token: 'opmcp_token',
  })

  render(<McpSetupDialog projectId="project-1" canWrite canDirectWrite onClose={vi.fn()} />)
  await waitFor(() => expect(api.mcpTokens).toHaveBeenCalled())
  fireEvent.change(screen.getByLabelText('Token expiry duration'), { target: { value: '12' } })
  fireEvent.change(screen.getByLabelText('Token expiry unit'), { target: { value: 'days' } })
  fireEvent.click(screen.getByRole('button', { name: 'Create token' }))

  await waitFor(() => expect(createToken).toHaveBeenCalledWith('project-1', expect.objectContaining({
    expires_in_days: 12,
  })))
  expect(createToken.mock.calls[0][1]).not.toHaveProperty('expires_in_hours')
})

it('does not expose or load background AI workflows in the MCP modal', async () => {
  vi.spyOn(api, 'mcpTokens').mockResolvedValue([])
  vi.spyOn(api, 'changeProposals').mockResolvedValue([])
  const agentRuns = vi.spyOn(api, 'agentRuns').mockResolvedValue([])

  render(<McpSetupDialog projectId="project-1" canWrite canDirectWrite onClose={vi.fn()} />)
  await waitFor(() => expect(api.mcpTokens).toHaveBeenCalled())

  expect(screen.queryByText(/background AI/i)).not.toBeInTheDocument()
  expect(screen.queryByLabelText('Maximum AI credits')).not.toBeInTheDocument()
  expect(agentRuns).not.toHaveBeenCalled()
})

it('keeps cross-surface publishing direct-write capabilities explicit for administrators', async () => {
  vi.spyOn(api, 'mcpTokens').mockResolvedValue([])
  vi.spyOn(api, 'changeProposals').mockResolvedValue([])

  render(<McpSetupDialog projectId="project-1" canWrite canDirectWrite onClose={vi.fn()} />)
  await waitFor(() => expect(api.mcpTokens).toHaveBeenCalled())
  fireEvent.change(screen.getByLabelText('Token access'), { target: { value: 'write' } })

  expect(screen.getByRole('checkbox', { name: 'Propose document publishing' })).toBeChecked()
  expect(screen.getByRole('checkbox', { name: 'Propose roadmap sync' })).toBeChecked()
  expect(screen.getByRole('checkbox', { name: 'Propose architecture board sync' })).toBeChecked()
  expect(screen.getByRole('checkbox', { name: 'Propose canonical BPMN imports' })).toBeChecked()
  expect(screen.getByRole('checkbox', { name: 'Propose canonical DBML changes' })).toBeChecked()
  expect(screen.getByRole('checkbox', { name: 'Propose version candidates' })).toBeChecked()
  expect(screen.getByRole('checkbox', { name: 'Publish documents directly' })).not.toBeChecked()
  expect(screen.getByRole('checkbox', { name: 'Sync roadmaps directly' })).not.toBeChecked()
  expect(screen.getByRole('checkbox', { name: 'Sync architecture boards directly' })).not.toBeChecked()
  expect(screen.getByRole('checkbox', { name: 'Import canonical BPMN directly' })).not.toBeChecked()
  expect(screen.getByRole('checkbox', { name: 'Create and update canonical DBML directly' })).not.toBeChecked()
  expect(screen.getByRole('checkbox', { name: 'Create version candidates directly' })).not.toBeChecked()
  expect(screen.getByRole('checkbox', { name: 'Edit board name and layout' })).not.toBeChecked()
  expect(screen.getByRole('checkbox', { name: 'Write canvas changes' })).toBeChecked()
})

it('lets an administrator approve a governed MCP proposal', async () => {
  vi.spyOn(api, 'mcpTokens').mockResolvedValue([])
  vi.spyOn(api, 'changeProposals')
    .mockResolvedValueOnce([{
      id: 'proposal-1', project_id: 'project-1', created_by: { id: 'agent-user', display_name: 'Agent user' },
      operation: 'create_canvas_node', summary: 'Create architecture note', payload: { board_id: 'board-1', label: 'Architecture note' }, status: 'pending',
      decision_comment: '', result: {}, created_at: '2026-08-19T20:00:00Z', updated_at: '2026-08-19T20:00:00Z',
    }])
    .mockResolvedValue([])
  const decide = vi.spyOn(api, 'decideChangeProposal').mockResolvedValue({
    id: 'proposal-1', project_id: 'project-1', created_by: { id: 'agent-user' },
    operation: 'create_canvas_node', summary: 'Create architecture note', payload: {}, status: 'applied',
    decision_comment: '', result: {}, created_at: '2026-08-19T20:00:00Z', updated_at: '2026-08-19T20:01:00Z',
  })

  render(<McpSetupDialog projectId="project-1" activeBoardId="board-1" activeBoardName="Architecture board" canWrite canDirectWrite onClose={vi.fn()} />)
  const card = await screen.findByRole('region', { name: 'Review Create architecture note' })
  expect(card).toHaveTextContent('Ready to review')
  expect(card).toHaveTextContent('Canvas · 1 change')
  expect(card).not.toHaveTextContent('Architecture board')
  expect(card).not.toHaveTextContent('board-1')
  fireEvent.click(within(card).getByRole('button', { name: 'Details' }))
  expect(screen.getByRole('dialog', { name: 'Reviewable change details' })).toHaveTextContent('Architecture board')
  fireEvent.click(screen.getByRole('button', { name: 'Done' }))
  expect(screen.getByRole('button', { name: 'Reject' })).toHaveClass('mcp-proposal__reject')
  const approveButton = screen.getByRole('button', { name: 'Approve and apply' })
  expect(approveButton).toHaveClass('mcp-proposal__approve')
  fireEvent.click(approveButton)
  await waitFor(() => expect(decide).toHaveBeenCalledWith('project-1', 'proposal-1', 'approve'))
})
