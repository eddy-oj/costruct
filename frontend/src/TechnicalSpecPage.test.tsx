import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { TechnicalSpecPage, specRows } from './TechnicalSpecPage'

describe('TechnicalSpecPage', () => {
  it('lists every capability and filters by area', () => {
    const onNavigate = vi.fn()
    const onRegister = vi.fn()
    render(<TechnicalSpecPage onNavigate={onNavigate} onSignIn={vi.fn()} onRegister={onRegister} />)

    expect(screen.getByRole('heading', { name: /What’s under/ })).toBeVisible()
    const table = screen.getByRole('table')
    expect(within(table).getAllByRole('row')).toHaveLength(specRows.length + 1)
    expect(within(table).getByRole('rowheader', { name: 'Organisational design' })).toBeInTheDocument()
    expect(within(table).getByRole('rowheader', { name: 'API and integration documentation' })).toBeInTheDocument()
    expect(within(table).getByText('BPMN 2.0')).toBeInTheDocument()
    expect(within(table).getByText('DBML')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Agents' }))
    expect(screen.getByRole('button', { name: 'Agents' })).toHaveAttribute('aria-pressed', 'true')
    const agentRows = specRows.filter((row) => row.area === 'Agents')
    expect(within(table).getAllByRole('row')).toHaveLength(agentRows.length + 1)
    expect(within(table).getByRole('rowheader', { name: 'MCP server' })).toBeInTheDocument()
    expect(within(table).queryByRole('rowheader', { name: 'Organisational design' })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /Log in and start/ }))
    expect(onRegister).toHaveBeenCalled()
    fireEvent.click(screen.getAllByRole('link', { name: 'Pricing' })[0])
    expect(onNavigate).toHaveBeenCalledWith('/pricing')
  })
})
