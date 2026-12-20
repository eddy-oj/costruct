import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { PublicHome } from './PublicHome'

afterEach(() => {
  cleanup()
  localStorage.clear()
  vi.restoreAllMocks()
})

it('renders the public landing page and links to the dedicated pricing route', () => {
  const onRegister = vi.fn()
  const onNavigate = vi.fn()
  render(<PublicHome onSignIn={vi.fn()} onRegister={onRegister} onNavigate={onNavigate} />)

  expect(screen.getByRole('heading', { name: /Let agents move/ })).toBeVisible()
  expect(screen.getByRole('link', { name: 'Demo' })).toHaveAttribute('href', '#demo')
  // Mobile shows the same hero as laptop: both actions and the BPMN plate, no mobile-only substitutes.
  expect(screen.getByRole('link', { name: /Watch the 60-second demo/ })).toHaveAttribute('href', '#demo')
  expect(document.querySelector('.editorial-hero__actions')?.textContent).toContain('Start your model')
  expect(document.querySelector('.editorial-hero__plate')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /See how we solve it/ })).not.toBeInTheDocument()
  expect(document.getElementById('mobile-model-plate')).not.toBeInTheDocument()
  expect(document.getElementById('rework-risk')?.compareDocumentPosition(document.getElementById('manifesto')!)).toBe(Node.DOCUMENT_POSITION_FOLLOWING)
  expect(screen.queryByText('Without a governed model')).not.toBeInTheDocument()
  expect(document.getElementById('demo')?.compareDocumentPosition(document.getElementById('model')!)).toBe(Node.DOCUMENT_POSITION_FOLLOWING)
  expect(screen.getByText('III — The Model')).toBeVisible()
  expect(screen.queryByText('IV — The Proof')).not.toBeInTheDocument()
  expect(screen.queryByText('Measure before you automate.')).not.toBeInTheDocument()
  expect(screen.getByText('IV — Rework risk')).toBeVisible()
  expect(screen.getByRole('heading', { name: 'The cost of skipping the spec.' })).toBeVisible()
  expect(screen.queryByText('The Briefing')).not.toBeInTheDocument()
  expect(document.getElementById('manifesto')?.compareDocumentPosition(screen.getByRole('region', { name: 'Get started' }))).toBe(Node.DOCUMENT_POSITION_FOLLOWING)
  fireEvent.click(screen.getByRole('button', { name: /Log in and start/ }))
  expect(onRegister).toHaveBeenCalled()
  fireEvent.click(screen.getByRole('link', { name: /Technical spec list/ }))
  expect(onNavigate).toHaveBeenCalledWith('/technical')
  fireEvent.click(screen.getAllByRole('button', { name: 'Start your model' })[0])
  expect(onRegister).toHaveBeenCalled()
  fireEvent.click(screen.getByRole('link', { name: 'Privacy' }))
  expect(onNavigate).toHaveBeenCalledWith('/legal/privacy')
  fireEvent.click(screen.getAllByRole('link', { name: 'Pricing' })[0])
  expect(onNavigate).toHaveBeenCalledWith('/pricing')
  expect(screen.queryByRole('complementary', { name: 'Privacy choices' })).not.toBeInTheDocument()
})

it('sells the open, no lock-in model in the hero and before the demo', async () => {
  render(<PublicHome onSignIn={vi.fn()} onRegister={vi.fn()} onNavigate={vi.fn()} />)

  expect(screen.getByText('Open Ontology OS')).toBeVisible()
  expect(screen.getByText('The ontology layer for people, systems, data & AI agents.')).toBeVisible()
  const ownership = screen.getByRole('list', { name: /Own the model, rent the AI, without the lock-in/ })
  expect(ownership.closest('#hero')).not.toBeNull()
  expect(Array.from(ownership.querySelectorAll('strong'), (node) => node.textContent)).toEqual(['Own the model.', 'Rent the AI.', 'Without the lock-in.'])

  const open = await screen.findByRole('region', { name: /earn your renewal than trap it/ })
  expect(open.id).toBe('open')
  expect(open.compareDocumentPosition(document.getElementById('demo')!)).toBe(Node.DOCUMENT_POSITION_FOLLOWING)
  expect(screen.getByRole('figure', { name: /Exit receipt/ })).toHaveTextContent('BPMN 2.0 XML')
  expect(screen.getByRole('figure', { name: /Exit receipt/ })).toHaveTextContent('$0.00')
  expect(screen.getByRole('link', { name: 'No lock-in' })).toHaveAttribute('href', '#open')
})

it('makes the spec job obvious: hero line, nav link and what you can spec', async () => {
  render(<PublicHome onSignIn={vi.fn()} onRegister={vi.fn()} onNavigate={vi.fn()} />)

  expect(screen.getByText(/The living spec your AI agents build from/)).toBeVisible()
  expect(screen.getByRole('link', { name: 'Specs' })).toHaveAttribute('href', '#specs')
  const specs = await screen.findByRole('region', { name: 'Spec everything an agent touches.' })
  expect(specs.id).toBe('specs')
  expect(Array.from(specs.querySelectorAll('h3'), (node) => node.textContent)).toEqual(['Processes', 'Data', 'Owners', 'APIs & systems', 'Delivery plans', 'Approval rules'])
  expect(specs).toHaveTextContent('Changes don’t ship until a named person signs them off.')
  // The spec section leads into the no lock-in section, both ahead of the demo.
  const open = await screen.findByRole('region', { name: /earn your renewal/ })
  expect(specs.compareDocumentPosition(open)).toBe(Node.DOCUMENT_POSITION_FOLLOWING)
  expect(open.compareDocumentPosition(document.getElementById('demo')!)).toBe(Node.DOCUMENT_POSITION_FOLLOWING)
})
