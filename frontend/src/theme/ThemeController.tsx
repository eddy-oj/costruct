import { useState } from 'react'
import { COSTRUCT_PALETTES, THEME_PRIMARY_OPTIONS } from './costructTheme'
import { useTheme } from './ThemeProvider'
import {
  DEFAULT_FLOW_ANIMATION_PREFERENCES,
  FLOW_ANIMATION_SPEEDS,
  FLOW_ANIMATION_STYLES,
  MAX_FLOW_DOT_SPACING,
  MIN_FLOW_DOT_SPACING,
  type FlowAnimationPreferences,
} from '../canvas/flowAnimationPreferences'
import {
  DEFAULT_CONNECTOR_SNAPPING_PREFERENCES,
  type ConnectorSnappingPreferences,
} from '../canvas/connectorSnapping'
import { DEFAULT_TIMELINE_APPEARANCE_PREFERENCES, type TimelineAppearancePreferences } from '../timeline/appearancePreferences'

const AppearanceIcon = () => <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3.5a8.5 8.5 0 1 0 0 17h1.2a1.8 1.8 0 0 0 .2-3.6h-.7a1.5 1.5 0 0 1 0-3h2.8a5 5 0 0 0 5-5c0-3-3.8-5.4-8.5-5.4ZM7.5 10h.01M9.5 6.8h.01M14 6.5h.01M17.4 9h.01" /></svg>

interface Props {
  flowAnimation?: FlowAnimationPreferences
  onFlowAnimationChange?: (preferences: FlowAnimationPreferences) => void
  connectorSnapping?: ConnectorSnappingPreferences
  onConnectorSnappingChange?: (preferences: ConnectorSnappingPreferences) => void
  timelineAppearance?: TimelineAppearancePreferences
  onTimelineAppearanceChange?: (preferences: TimelineAppearancePreferences) => void
  placement?: 'default' | 'header-menu' | 'settings'
  /** Opens the shared project colour defaults; hidden when not given. */
  onOpenProjectColourDefaults?: () => void
}

export function ThemeController({
  flowAnimation = DEFAULT_FLOW_ANIMATION_PREFERENCES,
  onFlowAnimationChange,
  connectorSnapping = DEFAULT_CONNECTOR_SNAPPING_PREFERENCES,
  onConnectorSnappingChange,
  timelineAppearance = DEFAULT_TIMELINE_APPEARANCE_PREFERENCES,
  onTimelineAppearanceChange,
  placement = 'default',
  onOpenProjectColourDefaults,
}: Props) {
  const [open, setOpen] = useState(placement === 'settings')
  const { primary, setPrimary, mode, setMode, boardAppearance, setBoardAppearance, theme } = useTheme()

  return <div className={`theme-controller theme-controller--${placement}`}>
    {placement !== 'settings' && <button type="button" role={placement === 'header-menu' ? 'menuitem' : undefined} aria-haspopup="dialog" aria-expanded={open} aria-controls="theme-controller-panel" onClick={() => setOpen((value) => !value)}>
      <AppearanceIcon />
      <span>Appearance</span>
      <i style={{ background: theme.palette[3] }} aria-hidden="true" />
    </button>}
    {open && <section id="theme-controller-panel" className="theme-controller__panel" aria-label="Application appearance settings">
      <header><div><span>Costruct interface</span><strong>Appearance</strong></div><small>{mode === 'light' ? 'Light' : 'Dark'}</small></header>
      <section className="theme-controller__flow theme-controller__interface" aria-labelledby="theme-controller-interface-title">
        <header><span>Interface</span><strong id="theme-controller-interface-title">Theme</strong></header>
        <div className="theme-controller__flow-choices theme-controller__flow-choices--mode">
          <button type="button" aria-pressed={mode === 'dark'} onClick={() => setMode('dark')}>Dark</button>
          <button type="button" aria-pressed={mode === 'light'} onClick={() => setMode('light')}>Light</button>
        </div>
      </section>
      <header className="theme-controller__accent-header"><div><span>Interface accent</span><strong>Accent colour</strong></div><small>{theme.label}</small></header>
      <div className="theme-controller__choices">
        {THEME_PRIMARY_OPTIONS.map((option) => <button
          key={option.key}
          type="button"
          aria-pressed={primary === option.key}
          aria-label={`${option.label} primary theme`}
          title={option.label}
          onClick={() => setPrimary(option.key)}
        >
          <i style={{ background: COSTRUCT_PALETTES[option.key][3] }} aria-hidden="true" />
          <span>{option.label}</span>
        </button>)}
      </div>
      <div className="theme-controller__spectrum">
        <i aria-hidden="true" /><span>Product colours identify selection, status and governed actions.</span>
      </div>
      <section className="theme-controller__flow theme-controller__board" aria-labelledby="theme-controller-board-title">
        <header><span>Canvas display</span><strong id="theme-controller-board-title">Board background</strong></header>
        <div className="theme-controller__colour-row">
          <label><span>Background colour</span><input type="color" aria-label="Board background colour" value={boardAppearance.background} onChange={(event) => setBoardAppearance({ ...boardAppearance, background: event.target.value.toUpperCase() })} /></label>
          {mode === 'dark' && <label><span>Glow colour</span><input type="color" aria-label="Background glow colour" value={boardAppearance.glowColor} disabled={!boardAppearance.glow} onChange={(event) => setBoardAppearance({ ...boardAppearance, glowColor: event.target.value.toUpperCase() })} /></label>}
        </div>
        {mode === 'dark' && <div className="theme-controller__flow-choices">
          <button type="button" aria-pressed={boardAppearance.glow} onClick={() => setBoardAppearance({ ...boardAppearance, glow: !boardAppearance.glow })}>Background glow</button>
        </div>}
      </section>
      <section className="theme-controller__flow" aria-labelledby="theme-controller-edge-highlight-title">
        <header><span>Canvas display</span><strong id="theme-controller-edge-highlight-title">Connected edges</strong></header>
        <div className="theme-controller__colour-row">
          <label><span>Edge highlight colour</span><input type="color" aria-label="Edge highlight colour" value={boardAppearance.edgeHighlightColor} onChange={(event) => setBoardAppearance({ ...boardAppearance, edgeHighlightColor: event.target.value.toUpperCase() })} /></label>
        </div>
        <p>Highlights incoming and outgoing connections of selected nodes.</p>
      </section>
      {onOpenProjectColourDefaults && <section className="theme-controller__flow" aria-labelledby="theme-controller-colour-defaults-title">
        <header><span>Project</span><strong id="theme-controller-colour-defaults-title">Node colour defaults</strong></header>
        <div className="theme-controller__flow-choices">
          <button type="button" onClick={() => { if (placement !== 'settings') setOpen(false); onOpenProjectColourDefaults() }}>Project colour defaults…</button>
        </div>
        <p>Default colours for BPMN shapes and new canvas shapes, shared with everyone in this project.</p>
      </section>}
      <section className="theme-controller__flow" aria-labelledby="theme-controller-timeline-title">
        <header><span>Timeline display</span><strong id="theme-controller-timeline-title">Activity labels</strong></header>
        <fieldset>
          <legend>Labels</legend>
          <div className="theme-controller__flow-choices">
            <button
              type="button"
              aria-pressed={timelineAppearance.showOutlineNumbers}
              onClick={() => onTimelineAppearanceChange?.({ ...timelineAppearance, showOutlineNumbers: !timelineAppearance.showOutlineNumbers })}
            >Show outline numbers</button>
          </div>
        </fieldset>
      </section>
      <section className="theme-controller__flow" aria-labelledby="theme-controller-flow-title">
        <header><span>Canvas display</span><strong id="theme-controller-flow-title">Flow animation</strong></header>
        <fieldset>
          <legend>Connectors</legend>
          <div className="theme-controller__flow-choices">
            <button
              type="button"
              aria-pressed={connectorSnapping.orthogonal}
              title="Hold Alt while dragging a connector to bypass snapping"
              onClick={() => onConnectorSnappingChange?.({ ...connectorSnapping, orthogonal: !connectorSnapping.orthogonal })}
            >Orthogonal elbow snapping</button>
          </div>
        </fieldset>
        <fieldset>
          <legend>Speed</legend>
          <div className="theme-controller__flow-choices theme-controller__flow-choices--speed">
            {FLOW_ANIMATION_SPEEDS.map((option) => <button
              key={option.value}
              type="button"
              aria-pressed={flowAnimation.speed === option.value}
              onClick={() => onFlowAnimationChange?.({ ...flowAnimation, speed: option.value })}
            >{option.label}</button>)}
          </div>
        </fieldset>
        <fieldset disabled={flowAnimation.speed === 'static'}>
          <legend>Style</legend>
          <div className="theme-controller__flow-choices">
            {FLOW_ANIMATION_STYLES.map((option) => <button
              key={option.value}
              type="button"
              aria-pressed={flowAnimation.style === option.value}
              onClick={() => onFlowAnimationChange?.({ ...flowAnimation, style: option.value })}
            ><i className={`flow-animation-preview flow-animation-preview--${option.value}`} aria-hidden="true" />{option.label}</button>)}
          </div>
          {flowAnimation.style === 'dots' && <label className="theme-controller__dot-spacing">
            <span><b>Dot spacing</b><output>{flowAnimation.dotSpacing}px</output></span>
            <input
              type="range"
              aria-label="Dot spacing"
              min={MIN_FLOW_DOT_SPACING}
              max={MAX_FLOW_DOT_SPACING}
              step={2}
              value={flowAnimation.dotSpacing}
              onChange={(event) => onFlowAnimationChange?.({ ...flowAnimation, dotSpacing: Number(event.target.value) })}
            />
            <small>Move right for fewer dots along each wire.</small>
          </label>}
        </fieldset>
        <p>{flowAnimation.speed === 'static'
          ? 'Arrows stay visible without moving markers.'
          : flowAnimation.style === 'pulse'
            ? 'One beam sweeps the wire, then waits 0.5 seconds before the next.'
            : 'Sets the motion for connectors that have Animated enabled.'}</p>
      </section>
    </section>}
  </div>
}
