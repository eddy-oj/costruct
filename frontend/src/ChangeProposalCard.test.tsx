import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'
import { ChangeProposalCard } from './ChangeProposalCard'
import type { ChangeProposal } from './types'

afterEach(cleanup)

it('groups a change set by domain and keeps internal IDs and JSON out of descriptive details', () => {
  const proposal: ChangeProposal = {
    id: 'proposal-1', project_id: 'project-1', created_by: { id: 'user-1' },
    operation: 'change_set', summary: 'Create the refund process and refund ledger',
    payload: { review_sections: [{ title: 'Outcome', summary: 'A compliant refund workflow backed by a small refund ledger.' }] },
    domains: ['bpmn', 'dbml'],
    validation_reports: [{ domain: 'bpmn', valid: true }],
    operations: [
      {
        sequence: 0, domain: 'bpmn', operation: 'create_bpmn_process_v2', summary: 'Create the refund workflow',
        payload: {
          board_id: 'board-technical-id', name: 'Pizza sales refund', pools: [{ name: 'Customer' }, { name: 'Pizza Shop' }],
          lanes: [{ name: 'Customer Service' }, { name: 'Finance' }], nodes: [{ key: 'request', node_type: 'bpmnStartEvent', label: 'Refund requested' }], edges: [],
        },
      },
      {
        sequence: 1, domain: 'dbml', operation: 'create_dbml_database', summary: 'Create the refund ledger',
        payload: { board_id: 'board-technical-id', name: 'Refund ledger', tables: [{ name: 'refunds' }, { name: 'payments' }] },
      },
    ],
    status: 'pending', decision_comment: '', result: {}, created_at: '2026-08-23T10:00:00Z', updated_at: '2026-08-23T10:00:00Z',
  }

  render(<ChangeProposalCard proposal={proposal} activeBoardId="board-technical-id" activeBoardName="Pizza operations" ariaLabel="Review refund change set" detailsLabel="Refund change details" />)

  const card = screen.getByRole('region', { name: 'Review refund change set' })
  expect(card).toHaveTextContent('Ready to review')
  expect(card).toHaveTextContent('2 project areas · 2 changes')
  expect(card).not.toHaveTextContent('Pizza operations')
  expect(card).not.toHaveTextContent('Customer Service, Finance')
  expect(card).not.toHaveTextContent('1 validation report included')
  expect(card).not.toHaveTextContent('board-technical-id')

  fireEvent.click(within(card).getByRole('button', { name: 'Details' }))
  const dialog = screen.getByRole('dialog', { name: 'Refund change details' })
  expect(dialog).toHaveTextContent('A compliant refund workflow')
  expect(dialog).toHaveTextContent('Pizza operations')
  expect(dialog).toHaveTextContent('Customer Service, Finance')
  expect(dialog).toHaveTextContent('refunds, payments')
  expect(dialog).toHaveTextContent('Refund requested')
  expect(dialog).toHaveTextContent('BPMN process — validated successfully')
  expect(dialog).not.toHaveTextContent('Show technical payload')
  expect(dialog).not.toHaveTextContent('board-technical-id')
  expect(dialog).not.toHaveTextContent('"nodes"')
})

it('joins payload-free operation metadata to the bounded review payload returned by the API', () => {
  const proposal: ChangeProposal = {
    id: 'proposal-joined', project_id: 'project-1', created_by: { id: 'user-1' }, operation: 'change_set', summary: 'Create a joined BPMN change',
    payload: { operations: [{ domain: 'bpmn', operation: 'create_bpmn_process_v2', summary: 'Create process', payload: { board_name: 'Refund board', lanes: [{ name: 'Finance' }, { name: 'Customer Service' }] } }] },
    domains: ['bpmn'],
    operations: [{ sequence: 0, domain: 'bpmn', operation: 'create_bpmn_process_v2', summary: 'Create process', status: 'pending' }],
    status: 'pending', decision_comment: '', result: {}, created_at: '2026-08-23T10:00:00Z', updated_at: '2026-08-23T10:00:00Z',
  }

  render(<ChangeProposalCard proposal={proposal} ariaLabel="Joined proposal" />)
  const card = screen.getByRole('region', { name: 'Joined proposal' })
  expect(card).toHaveTextContent('BPMN process · 1 change')
  expect(card).not.toHaveTextContent('Refund board')
  fireEvent.click(within(card).getByRole('button', { name: 'Details' }))
  const dialog = screen.getByRole('dialog', { name: 'Change details' })
  expect(dialog).toHaveTextContent('Refund board')
  expect(dialog).toHaveTextContent('Finance, Customer Service')
})

it('keeps failure diagnostics behind Details while reassuring the user in the card', () => {
  const proposal: ChangeProposal = {
    id: 'proposal-failed', project_id: 'project-1', created_by: { id: 'user-1' }, operation: 'apply_generic_canvas_patch',
    summary: 'Organize the project boards', payload: {}, status: 'failed', decision_comment: '',
    result: { error: 'The project changed after this run started.' }, created_at: '2026-08-23T10:00:00Z', updated_at: '2026-08-23T10:00:12Z',
  }

  render(<ChangeProposalCard proposal={proposal} ariaLabel="Failed project change" runDetails={{
    status: 'Failed', elapsed: '12s', usage: '2 of 5 credits', error: 'The project changed after this run started.',
  }} />)

  const card = screen.getByRole('region', { name: 'Failed project change' })
  expect(card).toHaveTextContent('Couldn’t apply the change')
  expect(card).toHaveTextContent('No project changes were made')
  expect(card).not.toHaveTextContent('2 of 5 credits')
  expect(card).not.toHaveTextContent('The project changed after this run started.')
  fireEvent.click(within(card).getByRole('button', { name: 'Details' }))
  const dialog = screen.getByRole('dialog', { name: 'Change details' })
  expect(dialog).toHaveTextContent('2 of 5 credits')
  expect(dialog).toHaveTextContent('The project changed after this run started.')
})
