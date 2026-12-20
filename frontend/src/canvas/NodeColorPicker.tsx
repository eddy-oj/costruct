import { createPortal } from 'react-dom'
import { useToolbarPanelPosition } from './ToolbarMenu'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { shouldAutoFocusModalInput } from '../modalInputFocus'
import { clampNodeOpacity, normalizeNodeColorInput, validNodeColor } from './nodeAppearance'
import { MAX_NODE_FONT_SIZE, MIN_NODE_FONT_SIZE, NODE_FONT_FAMILIES, type NodeFontFamily } from './nodeAppearance'
import type { ProjectColourPreset } from './exportSettings'

interface Props {
  children?: ReactNode
  label: string
  color: unknown
  colorFallback: string
  opacity?: unknown
  opacityFallback?: number
  disabled?: boolean
  tooltip?: string
  triggerVariant?: 'label' | 'fill' | 'text' | 'border' | 'line'
  onColorChange: (value: string) => void
  onOpacityChange?: (value: number) => void
  projectPresets?: ProjectColourPreset[]
  onAddProjectPreset?: (colour: string) => void
  fontSize?: number | null
  fontFamily?: NodeFontFamily | null
  onFontSizeChange?: (value: string) => void
  onFontSizeStep?: (delta: number) => void
  onFontFamilyChange?: (value: NodeFontFamily) => void
  canDecreaseFontSize?: boolean
  canIncreaseFontSize?: boolean
  labelBackgroundColor?: unknown
  labelBackgroundOpacity?: unknown
  labelBackgroundAutomatic?: boolean
  onLabelBackgroundColorChange?: (value: string) => void
  onLabelBackgroundOpacityChange?: (value: number) => void
  onLabelBackgroundReset?: () => void
}

export function NodeColorPicker({ children, label, color, colorFallback, opacity, opacityFallback = 1, disabled, tooltip, triggerVariant = 'label', onColorChange, onOpacityChange, projectPresets = [], onAddProjectPreset, fontSize, fontFamily, onFontSizeChange, onFontSizeStep, onFontFamilyChange, canDecreaseFontSize = true, canIncreaseFontSize = true, labelBackgroundColor, labelBackgroundOpacity, labelBackgroundAutomatic = true, onLabelBackgroundColorChange, onLabelBackgroundOpacityChange, onLabelBackgroundReset }: Props) {
  const [open, setOpen] = useState(false)
  const resolvedColor = validNodeColor(color, colorFallback)
  const resolvedOpacity = clampNodeOpacity(opacity, opacityFallback)
  const resolvedLabelBackgroundColor = validNodeColor(labelBackgroundColor, '#000000')
  const resolvedLabelBackgroundOpacity = clampNodeOpacity(labelBackgroundOpacity, 0.95)
  const [hexDraft, setHexDraft] = useState(resolvedColor)
  const [labelBackgroundHexDraft, setLabelBackgroundHexDraft] = useState(resolvedLabelBackgroundColor)
  const root = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const panel = useRef<HTMLDivElement>(null)
  const position = useToolbarPanelPosition(open, trigger, panel)

  useEffect(() => {
    if (!open) {
      setHexDraft(resolvedColor)
      setLabelBackgroundHexDraft(resolvedLabelBackgroundColor)
    }
  }, [open, resolvedColor, resolvedLabelBackgroundColor])

  useEffect(() => {
    if (!open) return
    const closeOnOutsidePress = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node) && !panel.current?.contains(event.target as Node)) setOpen(false)
    }
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && (root.current?.contains(event.target as Node) || panel.current?.contains(event.target as Node))) { setOpen(false); root.current?.querySelector<HTMLButtonElement>(':scope > button')?.focus() }
    }
    document.addEventListener('pointerdown', closeOnOutsidePress)
    document.addEventListener('keydown', closeOnEscape, true)
    return () => {
      document.removeEventListener('pointerdown', closeOnOutsidePress)
      document.removeEventListener('keydown', closeOnEscape, true)
    }
  }, [open])

  const updateHexDraft = (value: string) => {
    setHexDraft(value)
    const normalized = normalizeNodeColorInput(value)
    if (normalized) onColorChange(normalized)
  }
  const settleHexDraft = () => setHexDraft(normalizeNodeColorInput(hexDraft) || resolvedColor)
  const updateLabelBackgroundHexDraft = (value: string) => {
    setLabelBackgroundHexDraft(value)
    const normalized = normalizeNodeColorInput(value)
    if (normalized) onLabelBackgroundColorChange?.(normalized)
  }
  const settleLabelBackgroundHexDraft = () => setLabelBackgroundHexDraft(
    normalizeNodeColorInput(labelBackgroundHexDraft) || resolvedLabelBackgroundColor,
  )

  const compact = triggerVariant !== 'label'
  return <div className="node-color-picker" ref={root}>
    <button ref={trigger} className={`node-color-picker__trigger${compact ? ' node-color-picker__trigger--compact' : ''}`} type="button" data-tooltip={tooltip || `Change the ${label.toLowerCase()} color`} aria-label={triggerVariant === 'text' ? 'Text appearance' : `${label} color`} aria-haspopup="dialog" aria-expanded={open} disabled={disabled} onClick={() => setOpen((current) => !current)}>
      {triggerVariant === 'label' && <><span>{label}</span><span className="node-color-picker__preview" aria-hidden="true"><i style={{ backgroundColor: resolvedColor, opacity: resolvedOpacity }} /></span></>}
      {triggerVariant === 'fill' && <span className="node-color-picker__preview" aria-hidden="true"><i style={{ backgroundColor: resolvedColor, opacity: resolvedOpacity }} /></span>}
      {triggerVariant === 'text' && <span className="node-color-picker__text-icon" aria-hidden="true" style={{ color: resolvedColor, opacity: resolvedOpacity }}>Aa</span>}
      {triggerVariant === 'border' && <span className="node-color-picker__border-icon" aria-hidden="true" style={{ borderColor: resolvedColor, opacity: resolvedOpacity }} />}
      {triggerVariant === 'line' && <svg className="node-color-picker__line-icon" aria-hidden="true" viewBox="0 0 22 18" style={{ color: resolvedColor, opacity: resolvedOpacity }}><path d="M2 9h18" /></svg>}
    </button>
    {open && createPortal(<div ref={panel} className="selection-toolbar selection-toolbar--popover selection-toolbar--colour" style={position}><div className="node-color-picker__panel" role="dialog" aria-label={triggerVariant === 'text' ? 'Text appearance options' : `${label} color picker`}>
      <div className="node-color-picker__heading"><strong>{triggerVariant === 'text' ? 'Text appearance' : `${label} colour`}</strong><button type="button" data-tooltip={triggerVariant === 'text' ? 'Close text appearance options' : `Close the ${label.toLowerCase()} color picker`} aria-label={triggerVariant === 'text' ? 'Close text appearance options' : `Close ${label.toLowerCase()} color picker`} onClick={() => setOpen(false)}>×</button></div>
      {onFontFamilyChange && <label className="node-color-picker__font"><span>Font</span><select aria-label="Selected node font" value={fontFamily ?? ''} onChange={(event) => onFontFamilyChange(event.target.value as NodeFontFamily)}><option value="" disabled>{fontFamily == null ? 'Mixed' : 'Choose font'}</option>{NODE_FONT_FAMILIES.map((family) => <option key={family} value={family} style={{ fontFamily: family }}>{family}</option>)}</select></label>}
      {onFontSizeChange && onFontSizeStep && <div className="node-color-picker__size" role="group" aria-label="Text size"><span>Size</span><div className="selection-toolbar__stepper"><button type="button" aria-label="Decrease selected node text size" disabled={!canDecreaseFontSize} onClick={() => onFontSizeStep(-1)}>−</button><input aria-label="Selected node text size in pixels" key={fontSize ?? 'mixed'} type="number" min={MIN_NODE_FONT_SIZE} max={MAX_NODE_FONT_SIZE} step="1" defaultValue={fontSize ?? ''} placeholder={fontSize == null ? '—' : undefined} onBlur={(event) => { if (event.target.value.trim()) onFontSizeChange(event.target.value) }} onKeyDown={(event) => { event.stopPropagation(); if (event.key === 'Enter') { event.preventDefault(); event.currentTarget.blur() } }} /><span>px</span><button type="button" aria-label="Increase selected node text size" disabled={!canIncreaseFontSize} onClick={() => onFontSizeStep(1)}>+</button></div></div>}
      <label className="node-color-picker__hex">
        <span>Hex</span>
        <input data-tooltip={`Enter the ${label.toLowerCase()} color as a hex value`} aria-label={`${label} hex color`} value={hexDraft} spellCheck={false} autoFocus={shouldAutoFocusModalInput()} onChange={(event) => updateHexDraft(event.target.value)} onBlur={settleHexDraft} onKeyDown={(event) => {
          event.stopPropagation()
          if (event.key === 'Enter') { event.preventDefault(); settleHexDraft(); setOpen(false) }
        }} />
        <input data-tooltip={`Choose the ${label.toLowerCase()} color visually`} aria-label={`${label} visual color`} type="color" value={resolvedColor} onChange={(event) => { onColorChange(event.target.value); setHexDraft(event.target.value) }} />
      </label>
      {!!projectPresets.length && <div className="node-color-picker__presets" role="group" aria-label="Project colour presets"><span>Project presets</span><div>{projectPresets.map((preset) => <button key={preset.id} type="button" aria-label={`Use ${preset.name} ${preset.colour}`} title={`${preset.name} · ${preset.colour}`} style={{ backgroundColor: preset.colour }} onClick={() => { onColorChange(preset.colour); setHexDraft(preset.colour) }} />)}</div></div>}
      {onAddProjectPreset && <button className="node-color-picker__add-preset" type="button" disabled={projectPresets.some((preset) => preset.colour.toLowerCase() === resolvedColor.toLowerCase())} onClick={() => onAddProjectPreset(resolvedColor)}>＋ Add to project presets</button>}
      {onOpacityChange && <label className="node-color-picker__alpha">
        <span>Opacity</span>
        <input data-tooltip={`Change the ${label.toLowerCase()} opacity`} aria-label={`Selected node ${label.toLowerCase()} opacity`} type="range" min="0" max="100" step="1" value={Math.round(resolvedOpacity * 100)} onChange={(event) => onOpacityChange(Number(event.target.value) / 100)} />
        <output>{Math.round(resolvedOpacity * 100)}%</output>
      </label>}
      {onLabelBackgroundColorChange && <div className="node-color-picker__label-background">
        <div><strong>Label background</strong>{onLabelBackgroundReset && <button type="button" aria-label="Reset label background to automatic" disabled={labelBackgroundAutomatic} onClick={onLabelBackgroundReset}>Automatic</button>}</div>
        <small>{labelBackgroundAutomatic ? 'Automatic: transparent inside the node, black outside.' : 'Custom background overrides the automatic inside/outside colour.'}</small>
        <label className="node-color-picker__hex">
          <span>Hex</span>
          <input aria-label="Label background hex color" value={labelBackgroundHexDraft} spellCheck={false} onChange={(event) => updateLabelBackgroundHexDraft(event.target.value)} onBlur={settleLabelBackgroundHexDraft} onKeyDown={(event) => {
            event.stopPropagation()
            if (event.key === 'Enter') { event.preventDefault(); settleLabelBackgroundHexDraft() }
          }} />
          <input aria-label="Label background visual color" type="color" value={resolvedLabelBackgroundColor} onChange={(event) => { onLabelBackgroundColorChange(event.target.value); setLabelBackgroundHexDraft(event.target.value) }} />
        </label>
        {onLabelBackgroundOpacityChange && <label className="node-color-picker__alpha">
          <span>Opacity</span>
          <input aria-label="Selected node label background opacity" type="range" min="0" max="100" step="1" value={Math.round(resolvedLabelBackgroundOpacity * 100)} onChange={(event) => onLabelBackgroundOpacityChange(Number(event.target.value) / 100)} />
          <output>{Math.round(resolvedLabelBackgroundOpacity * 100)}%</output>
        </label>}
      </div>}
      {children && <div className="node-color-picker__extra">{children}</div>}
    </div></div>, document.body)}
  </div>
}
