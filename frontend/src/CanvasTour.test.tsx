import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { buildCanvasTourSteps, CanvasTour, CanvasTourOffer } from './CanvasTour'

beforeEach(() => {
  vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => {
    callback(0)
    return 1
  })
  vi.stubGlobal('cancelAnimationFrame', vi.fn())
})

afterEach(() => {
  cleanup()
  document.body.innerHTML = ''
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('canvas tour steps', () => {
  it('keeps the same concise five-step order with device-appropriate canvas guidance', () => {
    const desktop = buildCanvasTourSteps(false)
    const mobile = buildCanvasTourSteps(true)

    expect(desktop.map((step) => step.key)).toEqual(['canvas', 'tools', 'explorer', 'pages', 'ai'])
    expect(mobile.map((step) => step.key)).toEqual(['canvas', 'tools', 'explorer', 'pages', 'ai'])
    expect(desktop.map((step) => step.title)).toEqual([
      'Move, select and edit',
      'Draw and add objects',
      'Navigate the project',
      'Switch or create a page',
      'Work with Costruct AI',
    ])

    expect(desktop[0].content).toContain('Hand tool')
    expect(desktop[0].content).toContain('two fingers on a trackpad to pan')
    expect(desktop[0].content).toContain('physical mouse wheel to zoom')
    expect(desktop[1].content).toContain('click the canvas')
    expect(mobile[0].content).toContain('one finger')
    expect(mobile[0].content).toContain('long-press')
    expect(mobile[1].content).toContain('Tap a shape or text tool')
    expect(mobile[1].content).toContain('swipe the rail sideways')
    expect(desktop[3].target).toBe('[data-tour="page-switcher"]')
    expect(mobile[3].target).toBe('[data-tour="project-explorer"]')
    expect(mobile[3].content).toContain('one tap')

    for (const steps of [desktop, mobile]) {
      expect(steps[2].content).toContain('Open Explorer')
      expect(steps[2].content).toContain('dragged from Explorer onto the canvas')
      expect(steps[4].content).toContain('Select canvas objects first')
      expect(steps[4].content).toContain('Proposed changes stay reviewable')
    }
    expect(desktop[3].content).toContain('New page')
    expect(mobile[3].content).toContain('new canvas page')
  })

  it('describes view-only capabilities without promising write actions', () => {
    const viewer = buildCanvasTourSteps(true, { canEditCanvas: false, canCreatePages: false })

    expect(viewer[0].content).toContain('inspect it')
    expect(viewer[0].content).not.toContain('move it')
    expect(viewer[1].title).toBe('Find the canvas tools')
    expect(viewer[1].content).toContain('view-only access')
    expect(viewer[2].content).not.toContain('dragged')
    expect(viewer[3].content).toContain('Project administrators')
    expect(viewer[4].content).toContain('Editing requests stay unavailable')
  })
})

describe('CanvasTourOffer', () => {
  it('offers a focused start action and a dismiss action', () => {
    const onStart = vi.fn()
    const onDismiss = vi.fn()
    render(<CanvasTourOffer compact={false} onStart={onStart} onDismiss={onDismiss} />)

    expect(screen.getByRole('dialog', { name: 'Welcome to your first project' })).toBeVisible()
    expect(screen.getByText('Five quick steps · about one minute')).toBeVisible()
    const start = screen.getByRole('button', { name: /Start canvas tour/ })
    expect(start).toHaveFocus()

    fireEvent.click(start)
    fireEvent.click(screen.getByRole('button', { name: 'Maybe later' }))

    expect(onStart).toHaveBeenCalledOnce()
    expect(onDismiss).toHaveBeenCalledOnce()
  })
})

describe('CanvasTour', () => {
  it('moves forward and back through all five steps and finishes on the AI step', () => {
    const onComplete = vi.fn()
    const onDismiss = vi.fn()
    render(<CanvasTour compact={false} onComplete={onComplete} onDismiss={onDismiss} />)

    expect(screen.getByText('Canvas tour · 1 of 5')).toBeVisible()
    expect(screen.getByRole('heading', { name: 'Move, select and edit' })).toBeVisible()
    expect(screen.getByTestId('canvas-tour')).toHaveAttribute('data-step', 'canvas')
    expect(screen.getByRole('button', { name: /Next/ })).toHaveFocus()

    fireEvent.click(screen.getByRole('button', { name: /Next/ }))
    expect(screen.getByText('Canvas tour · 2 of 5')).toBeVisible()
    expect(screen.getByRole('heading', { name: 'Draw and add objects' })).toBeVisible()
    expect(screen.getByTestId('canvas-tour')).toHaveAttribute('data-step', 'tools')

    fireEvent.click(screen.getByRole('button', { name: 'Back' }))
    expect(screen.getByRole('heading', { name: 'Move, select and edit' })).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Back' })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /Next/ }))
    fireEvent.click(screen.getByRole('button', { name: /Next/ }))
    expect(screen.getByText('Canvas tour · 3 of 5')).toBeVisible()
    expect(screen.getByRole('heading', { name: 'Navigate the project' })).toBeVisible()

    fireEvent.click(screen.getByRole('button', { name: /Next/ }))
    expect(screen.getByText('Canvas tour · 4 of 5')).toBeVisible()
    expect(screen.getByRole('heading', { name: 'Switch or create a page' })).toBeVisible()

    fireEvent.click(screen.getByRole('button', { name: /Next/ }))
    expect(screen.getByText('Canvas tour · 5 of 5')).toBeVisible()
    expect(screen.getByRole('heading', { name: 'Work with Costruct AI' })).toBeVisible()
    expect(screen.getByTestId('canvas-tour')).toHaveAttribute('data-step', 'ai')

    fireEvent.click(screen.getByRole('button', { name: /Finish/ }))
    expect(onComplete).toHaveBeenCalledOnce()
    expect(onDismiss).not.toHaveBeenCalled()
  })

  it('dismisses from Escape in compact mode', () => {
    const onDismiss = vi.fn()
    render(<CanvasTour compact onComplete={vi.fn()} onDismiss={onDismiss} />)

    expect(screen.getByTestId('canvas-tour')).toHaveClass('is-compact')
    expect(screen.getByText(/Drag blank space with one finger/)).toBeVisible()
    fireEvent.keyDown(window, { key: 'Escape' })

    expect(onDismiss).toHaveBeenCalledOnce()
  })
})
