import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import PublicProductDemo from './PublicProductDemo'

beforeEach(() => {
  vi.useFakeTimers()
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('plays the guided story, pauses without losing the chapter, and replays from the start', () => {
  render(<PublicProductDemo onStartProject={vi.fn()} />)

  expect(screen.getByRole('status')).toHaveTextContent('01 / 07 · Most companies see no gains from agentic AI')
  expect(screen.getByRole('tab', { name: /The problem/ })).toHaveAttribute('aria-selected', 'true')

  fireEvent.click(screen.getByRole('button', { name: /Play guided demo Seven beats · 60 seconds/ }))
  expect(screen.getByRole('button', { name: 'Pause guided demo' })).toBeVisible()
  act(() => vi.advanceTimersByTime(6_000))
  expect(screen.getByRole('tab', { name: /Ask your AI/ })).toHaveAttribute('aria-selected', 'true')
  expect(screen.getByRole('status')).toHaveTextContent('02 / 07 · Ask for an onboarding process. The assistant checks your rules before it drafts anything.')

  fireEvent.click(screen.getByRole('button', { name: 'Pause guided demo' }))
  act(() => vi.advanceTimersByTime(20_000))
  expect(screen.getByRole('tab', { name: /Ask your AI/ })).toHaveAttribute('aria-selected', 'true')

  fireEvent.click(screen.getByRole('tab', { name: /Prove it/ }))
  expect(screen.getByRole('button', { name: 'Replay guided demo' })).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Replay guided demo' }))
  expect(screen.getByRole('tab', { name: /The problem/ })).toHaveAttribute('aria-selected', 'true')
})

it('supports chapter controls, roving keyboard selection, every stage caption, and the final CTA', () => {
  const onStartProject = vi.fn()
  render(<PublicProductDemo onStartProject={onStartProject} />)
  const captions = [
    'Most companies see no gains from agentic AI',
    'The assistant checks your rules before it drafts anything',
    'turns the answer into a real process',
    'Three controls land — readiness climbs from 38% to 86%',
    'Every gate gets a named, accountable owner',
    'approved by the data owner',
    'the same approach works in any sector',
  ]

  screen.getAllByRole('tab').forEach((tab, index) => {
    fireEvent.click(tab)
    expect(screen.getByRole('status')).toHaveTextContent(captions[index])
  })

  const firstTab = screen.getByRole('tab', { name: /The problem/ })
  fireEvent.click(firstTab)
  fireEvent.keyDown(firstTab, { key: 'ArrowRight' })
  expect(screen.getByRole('tab', { name: /Ask your AI/ })).toHaveAttribute('aria-selected', 'true')
  fireEvent.keyDown(screen.getByRole('tab', { name: /Ask your AI/ }), { key: 'End' })
  expect(screen.getByRole('tab', { name: /Prove it/ })).toHaveAttribute('aria-selected', 'true')

  fireEvent.click(screen.getByRole('button', { name: /Start with your own model/ }))
  expect(onStartProject).toHaveBeenCalledOnce()
})

it('tells one case end to end: banking example, controls that land on the map, data approval, and any-sector proof', () => {
  const { container } = render(<PublicProductDemo onStartProject={vi.fn()} />)

  expect(screen.getByText('Bank account onboarding')).toBeInTheDocument()
  expect(screen.getByText('Banking is the example. The same approach works in any sector.')).toBeInTheDocument()

  fireEvent.click(screen.getByRole('tab', { name: /Ask your AI/ }))
  expect(screen.getByText('Checking your rules')).toBeInTheDocument()
  expect(screen.getByText('Draft: opening a bank account')).toBeInTheDocument()
  expect(screen.getByText('Nothing changes until you approve it.')).toBeInTheDocument()
  expect(container).not.toHaveTextContent(/Codex|MCP|get_project_context|preview_canonical_bpmn_import/)

  fireEvent.click(screen.getByRole('tab', { name: /Model the process/ }))
  expect(screen.getByText(/3 controls missing/)).toBeInTheDocument()
  expect(container.querySelector('.bpmn3d--build')).toBeInTheDocument()

  fireEvent.click(screen.getByRole('tab', { name: /Govern/ }))
  expect(container.querySelector('.bpmn3d--govern')).toBeInTheDocument()
  expect(screen.getByText('Controls missing')).toBeInTheDocument()
  expect(screen.getByText('38%')).toBeInTheDocument()
  expect(screen.getByText('86%')).toBeInTheDocument()
  expect(screen.getByText('Add controls & reassess')).toBeInTheDocument()
  expect(screen.getByText('Owner: Process owner')).toBeInTheDocument()
  expect(container.querySelectorAll('.bpmn3d-pin')).toHaveLength(3)

  fireEvent.click(screen.getByRole('tab', { name: /Systems & data/ }))
  expect(screen.getByText('Waiting for Nadia Okafor')).toBeInTheDocument()
  expect(screen.getByText('Approved by Nadia Okafor')).toBeInTheDocument()
  expect(container.querySelectorAll('.db-edge')).toHaveLength(2)

  fireEvent.click(screen.getByRole('tab', { name: /Prove it/ }))
  expect(screen.getByText('Same approach · any regulated sector')).toBeInTheDocument()
  for (const sector of ['Banking', 'Insurance', 'Healthcare', 'Public sector']) expect(screen.getByText(sector)).toBeInTheDocument()
})

it('never auto-advances when reduced motion is requested but keeps manual navigation available', () => {
  vi.stubGlobal('matchMedia', vi.fn(() => ({
    matches: true,
    media: '(prefers-reduced-motion: reduce)',
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  })))
  render(<PublicProductDemo onStartProject={vi.fn()} />)

  fireEvent.click(screen.getByRole('button', { name: /Play guided demo Seven beats/ }))
  act(() => vi.advanceTimersByTime(60_000))
  expect(screen.getByRole('tab', { name: /The problem/ })).toHaveAttribute('aria-selected', 'true')
  fireEvent.click(screen.getByRole('button', { name: 'Next demo chapter' }))
  expect(screen.getByRole('tab', { name: /Ask your AI/ })).toHaveAttribute('aria-selected', 'true')
})

it('pauses when the document becomes hidden and does not resume by itself', () => {
  render(<PublicProductDemo onStartProject={vi.fn()} />)
  fireEvent.click(screen.getByRole('button', { name: /Play guided demo Seven beats/ }))
  Object.defineProperty(document, 'hidden', { configurable: true, value: true })
  fireEvent(document, new Event('visibilitychange'))
  expect(screen.getByRole('button', { name: 'Play guided demo' })).toBeVisible()
  act(() => vi.advanceTimersByTime(60_000))
  expect(screen.getByRole('tab', { name: /The problem/ })).toHaveAttribute('aria-selected', 'true')
  Object.defineProperty(document, 'hidden', { configurable: true, value: false })
})
