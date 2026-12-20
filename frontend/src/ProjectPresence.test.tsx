import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'
import { ProjectPresence } from './ProjectPresence'

afterEach(cleanup)

it('shows a deduplicated live roster with boards, tabs, and separate MCP activity', () => {
  render(<ProjectPresence
    currentBoardId="board-1"
    mcpActive
    users={[{
      userId: 'user-1',
      displayName: 'Ada Lovelace',
      status: 'active',
      boards: [{ id: 'board-1', name: 'Delivery' }],
      connectionCount: 2,
    }]}
  />)

  expect(screen.getByLabelText('1 people live on this project')).toBeVisible()
  expect(screen.getByLabelText('Ada Lovelace, active')).toBeVisible()
  expect(screen.getByText('Active now · 2 tabs')).toBeInTheDocument()
  expect(screen.getByText('Delivery (this board)')).toBeInTheDocument()
  expect(screen.getByText('MCP updated')).toBeVisible()
})
