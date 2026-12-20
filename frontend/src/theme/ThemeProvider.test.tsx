import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { COSTRUCT_LIGHT_NEUTRALS, COSTRUCT_NEUTRALS, COSTRUCT_PALETTES, COSTRUCT_STATUS, createAppTheme } from './costructTheme'
import { ThemeController } from './ThemeController'
import { BOARD_APPEARANCE_STORAGE_KEY, ThemeProvider, THEME_MODE_STORAGE_KEY, THEME_STORAGE_KEY, useTheme } from './ThemeProvider'

afterEach(() => {
  cleanup()
  localStorage.clear()
  document.documentElement.removeAttribute('data-theme-primary')
  document.documentElement.removeAttribute('data-theme-mode')
  document.documentElement.removeAttribute('style')
})

describe('Costruct theme system', () => {
  it('uses Costruct product tokens and seven-shade accent palettes', () => {
    expect(COSTRUCT_STATUS).toMatchObject({ blue: '#2647FF', green: '#28C76F', cyan: '#37D6FF' })
    expect(COSTRUCT_PALETTES.blue).toEqual(['#AEB9FF', '#7E90FF', '#5C72FF', '#2647FF', '#1734D8', '#1027A8', '#09175F'])
    expect(Object.values(COSTRUCT_PALETTES).every((palette) => palette.length === 7)).toBe(true)
    expect(createAppTheme('violet').cssVariables['--theme-on-action']).toBe('#0C0B0A')
    expect(createAppTheme('blue').cssVariables).toMatchObject({ '--theme-canvas': COSTRUCT_NEUTRALS.canvas, '--theme-panel': COSTRUCT_NEUTRALS.panel })
    expect(createAppTheme('blue').cssVariables).toMatchObject({
      '--theme-canvas-text': '#E9E3D6',
      '--theme-canvas-label': COSTRUCT_NEUTRALS.panelRaised,
    })
    expect(createAppTheme('blue').canvas.bpmnLane).not.toBe(createAppTheme('blue').canvas.bpmnLaneAlt)
    expect(createAppTheme('blue').canvas.bpmnLane).not.toBe(createAppTheme('violet').canvas.bpmnLane)
    expect(createAppTheme('violet').canvas.gridMajor).toBe(createAppTheme('blue').canvas.gridMajor)
    expect(createAppTheme('violet').canvas.background).toBe(createAppTheme('blue').canvas.background)
    expect(createAppTheme('blue', 'light').cssVariables).toMatchObject({
      '--theme-canvas': COSTRUCT_LIGHT_NEUTRALS.canvas,
      '--text': '#252A32',
      '--theme-board-background': COSTRUCT_LIGHT_NEUTRALS.timelineBackground,
    })
  })

  it('applies and persists a centrally selected primary family', () => {
    render(<ThemeProvider><ThemeController /></ThemeProvider>)

    fireEvent.click(screen.getByRole('button', { name: 'Appearance' }))
    fireEvent.click(screen.getByRole('button', { name: 'Costruct blue primary theme' }))

    expect(document.documentElement.dataset.themePrimary).toBe('blue')
    expect(document.documentElement.style.getPropertyValue('--theme-primary')).toBe('#2647FF')
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe('blue')
    expect(screen.getByRole('button', { name: 'Costruct blue primary theme' })).toHaveAttribute('aria-pressed', 'true')
  })

  it('contains the global flow animation controls in Appearance', () => {
    const onFlowAnimationChange = vi.fn()
    const view = render(<ThemeProvider><ThemeController
      flowAnimation={{ speed: 'normal', style: 'dots', dotSpacing: 120 }}
      onFlowAnimationChange={onFlowAnimationChange}
    /></ThemeProvider>)

    const controller = within(view.container)
    fireEvent.click(controller.getByRole('button', { name: 'Appearance' }))
    expect(controller.getByRole('region', { name: 'Application appearance settings' })).toBeVisible()
    expect(controller.getByRole('button', { name: /^Fast$/ })).toHaveAttribute('aria-pressed', 'true')
    expect(controller.getByRole('button', { name: 'Medium' })).toBeVisible()
    expect(controller.getByRole('button', { name: 'Very fast' })).toBeVisible()
    fireEvent.click(controller.getByRole('button', { name: 'Slow' }))
    expect(controller.getByRole('slider', { name: 'Dot spacing' })).toHaveAttribute('min', '60')
    expect(controller.getByRole('slider', { name: 'Dot spacing' })).toHaveAttribute('max', '180')
    fireEvent.change(controller.getByRole('slider', { name: 'Dot spacing' }), { target: { value: '180' } })
    fireEvent.click(controller.getByRole('button', { name: 'Pulse' }))

    expect(onFlowAnimationChange).toHaveBeenNthCalledWith(1, { speed: 'very_slow', style: 'dots', dotSpacing: 120 })
    expect(onFlowAnimationChange).toHaveBeenNthCalledWith(2, { speed: 'normal', style: 'dots', dotSpacing: 180 })
    expect(onFlowAnimationChange).toHaveBeenNthCalledWith(3, { speed: 'normal', style: 'pulse', dotSpacing: 120 })
  })

  it('removes background glow in light mode and restores the dark-mode preference', () => {
    render(<ThemeProvider><ThemeController /></ThemeProvider>)

    fireEvent.click(screen.getByRole('button', { name: 'Appearance' }))
    fireEvent.change(screen.getByLabelText('Background glow colour'), { target: { value: '#ff00aa' } })

    const light = screen.getByRole('button', { name: 'Light' })
    fireEvent.click(light)

    expect(light).toHaveAttribute('aria-pressed', 'true')
    expect(document.documentElement.dataset.themeMode).toBe('light')
    expect(document.documentElement.style.colorScheme).toBe('light')
    expect(localStorage.getItem(THEME_MODE_STORAGE_KEY)).toBe('light')

    fireEvent.change(screen.getByLabelText('Board background colour'), { target: { value: '#ddeeff' } })

    expect(screen.queryByLabelText('Background glow colour')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Background glow' })).not.toBeInTheDocument()
    expect(document.documentElement.style.getPropertyValue('--theme-board-background')).toBe('#DDEEFF')
    expect(document.documentElement.style.getPropertyValue('--theme-board-glow-rgb')).toBe('255 0 170')
    expect(document.documentElement.style.getPropertyValue('--theme-board-glow-opacity')).toBe('0')
    expect(JSON.parse(localStorage.getItem(BOARD_APPEARANCE_STORAGE_KEY) || '{}')).toEqual({
      background: '#DDEEFF', glow: true, glowColor: '#FF00AA', edgeHighlightColor: '#FFF2A8',
    })

    fireEvent.click(screen.getByRole('button', { name: 'Dark' }))

    expect(screen.getByLabelText('Background glow colour')).toHaveValue('#ff00aa')
    expect(screen.getByRole('button', { name: 'Background glow' })).toHaveAttribute('aria-pressed', 'true')
    expect(document.documentElement.style.getPropertyValue('--theme-board-glow-opacity')).toBe('.2')
  })

  it('exposes the orthogonal connector snapping preference in Appearance', () => {
    const onConnectorSnappingChange = vi.fn()
    render(<ThemeProvider><ThemeController
      connectorSnapping={{ orthogonal: false }}
      onConnectorSnappingChange={onConnectorSnappingChange}
    /></ThemeProvider>)

    fireEvent.click(screen.getByRole('button', { name: 'Appearance' }))
    const toggle = screen.getByRole('button', { name: 'Orthogonal elbow snapping' })
    expect(toggle).toHaveAttribute('aria-pressed', 'false')
    fireEvent.click(toggle)

    expect(onConnectorSnappingChange).toHaveBeenCalledWith({ orthogonal: true })
  })

  it('exposes the persisted timeline outline-number preference in Appearance', () => {
    const onTimelineAppearanceChange = vi.fn()
    render(<ThemeProvider><ThemeController
      timelineAppearance={{ showOutlineNumbers: true }}
      onTimelineAppearanceChange={onTimelineAppearanceChange}
    /></ThemeProvider>)

    fireEvent.click(screen.getByRole('button', { name: 'Appearance' }))
    const toggle = screen.getByRole('button', { name: 'Show outline numbers' })
    expect(toggle).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(toggle)
    expect(onTimelineAppearanceChange).toHaveBeenCalledWith({ showOutlineNumbers: false })
  })

  it('exposes Appearance as a menu item when placed in the header actions menu', () => {
    render(<ThemeProvider><div role="menu"><ThemeController placement="header-menu" /></div></ThemeProvider>)

    const trigger = screen.getByRole('menuitem', { name: 'Appearance' })
    fireEvent.click(trigger)

    expect(trigger).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByRole('region', { name: 'Application appearance settings' })).toBeVisible()
  })
})

function EdgeHighlightThemeProbe() {
  const { theme } = useTheme()
  return <output aria-label="Rendered edge highlight">{theme.canvas.edgeHighlight.toString(16)}</output>
}

describe('edge highlight appearance preference', () => {
  const open = () => {
    const view = render(<ThemeProvider><ThemeController /><EdgeHighlightThemeProbe /></ThemeProvider>)
    fireEvent.click(screen.getByRole('button', { name: 'Appearance' }))
    return view
  }

  it('updates the renderer immediately, persists on reload, and keeps custom colours across themes', () => {
    const view = open()
    fireEvent.change(screen.getByLabelText('Edge highlight colour'), { target: { value: '#ea3799' } })
    expect(screen.getByLabelText('Rendered edge highlight')).toHaveTextContent('ea3799')
    expect(JSON.parse(localStorage.getItem(BOARD_APPEARANCE_STORAGE_KEY)!)).toMatchObject({ edgeHighlightColor: '#EA3799' })
    fireEvent.click(screen.getByRole('button', { name: 'Light' }))
    expect(screen.getByLabelText('Edge highlight colour')).toHaveValue('#ea3799')
    view.unmount()
    open()
    expect(screen.getByLabelText('Rendered edge highlight')).toHaveTextContent('ea3799')
    fireEvent.click(screen.getByRole('button', { name: 'Dark' }))
    expect(screen.getByLabelText('Edge highlight colour')).toHaveValue('#ea3799')
  })

  it('uses pale yellow defaults in both themes', () => {
    open()
    expect(screen.getByLabelText('Edge highlight colour')).toHaveValue('#fff2a8')
    fireEvent.click(screen.getByRole('button', { name: 'Light' }))
    expect(screen.getByLabelText('Rendered edge highlight')).toHaveTextContent('fff2a8')
    fireEvent.click(screen.getByRole('button', { name: 'Dark' }))
    expect(screen.getByLabelText('Edge highlight colour')).toHaveValue('#fff2a8')
  })

  it.each([undefined, 'bad', '#abc', 42, '#37D6FF', '#078eba'])('defaults missing, invalid or previous default colours (%s)', (edgeHighlightColor) => {
    localStorage.setItem(THEME_MODE_STORAGE_KEY, 'light')
    localStorage.setItem(BOARD_APPEARANCE_STORAGE_KEY, JSON.stringify({ background: '#abcdef', glow: false, glowColor: '#123456', edgeHighlightColor }))
    open()
    expect(screen.getByLabelText('Edge highlight colour')).toHaveValue('#fff2a8')
    expect(screen.getByLabelText('Board background colour')).toHaveValue('#abcdef')
  })

  it('also normalizes invalid direct theme overrides and older callers', () => {
    const appearance = { background: '#ffffff', glowColor: '#ffffff', glow: false }
    expect(createAppTheme('blue', 'dark', appearance).canvas.edgeHighlight).toBe(0xfff2a8)
    expect(createAppTheme('blue', 'light', { ...appearance, edgeHighlightColor: 'invalid' }).canvas.edgeHighlight).toBe(0xfff2a8)
  })
})
