import type { CanvasNode } from '../types'

export type PresentationStatusPlacement = 'top-left' | 'top-right' | 'bottom-left' | 'bottom-right'

export interface PresentationStatusOption {
  value: string
  label: string
  fill: string
  stroke: string
  textColor: string
}

export interface PresentationStatus {
  label: string
  fill: string
  stroke: string
  textColor: string
  fontSize: number
  placement: PresentationStatusPlacement
  value?: string
  options?: PresentationStatusOption[]
  source?: 'derived' | 'manual'
  managedAppearance?: {
    fill: string
    stroke: string
    textColor: string
    fontSize: number
    placement: PresentationStatusPlacement
  }
}

const DEFAULT_STATUS: PresentationStatus = {
  label: 'STATUS',
  fill: '#52606d',
  stroke: '#66717f',
  textColor: '#ffffff',
  fontSize: 14,
  placement: 'bottom-left',
}

const validColour = (value: unknown, fallback: string) => typeof value === 'string' && /^#[0-9a-f]{6}$/i.test(value)
  ? value.toLowerCase()
  : fallback

const validPlacement = (value: unknown): PresentationStatusPlacement => (
  ['top-left', 'top-right', 'bottom-left', 'bottom-right'].includes(String(value))
    ? value as PresentationStatusPlacement
    : 'bottom-left'
)

function validOptions(value: unknown): PresentationStatusOption[] | undefined {
  if (!Array.isArray(value)) return undefined
  const options = value.flatMap((item) => {
    if (!item || typeof item !== 'object' || Array.isArray(item)) return []
    const source = item as Record<string, unknown>
    const optionValue = String(source.value || '').trim().slice(0, 80)
    const label = String(source.label || '').trim().slice(0, 40)
    if (!optionValue || !label) return []
    return [{
      value: optionValue,
      label,
      fill: validColour(source.fill, DEFAULT_STATUS.fill),
      stroke: validColour(source.stroke, DEFAULT_STATUS.stroke),
      textColor: validColour(source.textColor, DEFAULT_STATUS.textColor),
    }]
  })
  return options.length ? options : undefined
}

export function presentationStatus(node: Pick<CanvasNode, 'payload'>): PresentationStatus | null {
  const raw = node.payload.presentationStatus
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  const values = raw as Record<string, unknown>
  const label = String(values.label || '').trim().slice(0, 40)
  if (!label) return null
  const managed = values.managedAppearance && typeof values.managedAppearance === 'object' && !Array.isArray(values.managedAppearance)
    ? values.managedAppearance as Record<string, unknown>
    : null
  return {
    label,
    fill: validColour(values.fill, DEFAULT_STATUS.fill),
    stroke: validColour(values.stroke, DEFAULT_STATUS.stroke),
    textColor: validColour(values.textColor, DEFAULT_STATUS.textColor),
    fontSize: Math.max(14, Math.min(24, Number(values.fontSize) || DEFAULT_STATUS.fontSize)),
    placement: validPlacement(values.placement),
    ...(String(values.value || '').trim() ? { value: String(values.value).trim().slice(0, 80) } : {}),
    ...(validOptions(values.options) ? { options: validOptions(values.options) } : {}),
    ...(values.source === 'derived' ? { source: 'derived' as const } : {}),
    ...(managed ? { managedAppearance: {
      fill: validColour(managed.fill, DEFAULT_STATUS.fill),
      stroke: validColour(managed.stroke, DEFAULT_STATUS.stroke),
      textColor: validColour(managed.textColor, DEFAULT_STATUS.textColor),
      fontSize: Math.max(14, Math.min(24, Number(managed.fontSize) || DEFAULT_STATUS.fontSize)),
      placement: validPlacement(managed.placement),
    } } : {}),
  }
}

export function presentationStatusPayload(node: CanvasNode, status: PresentationStatus | null) {
  const payload = { ...node.payload }
  if (!status) {
    delete payload.presentationStatus
    return payload
  }
  payload.presentationStatus = { ...status }
  if (status.source === 'derived') {
    payload.presentationStatusOverride = {
      fill: status.fill,
      stroke: status.stroke,
      textColor: status.textColor,
      fontSize: status.fontSize,
      placement: status.placement,
    }
  }
  return payload
}

export function applyPresentationStatusOption(status: PresentationStatus, value: string): PresentationStatus {
  const option = status.options?.find((candidate) => candidate.value === value)
  return option ? { ...status, ...option, value: option.value, label: option.label.toUpperCase() } : status
}

export function defaultPresentationStatus(): PresentationStatus {
  return { ...DEFAULT_STATUS }
}

export function resetPresentationStatusAppearancePayload(node: CanvasNode) {
  const current = presentationStatus(node)
  if (!current || current.source !== 'derived') return node.payload
  const managedOption = current.options?.find((option) => option.value === current.value)
  const managedAppearance = current.managedAppearance
  const payload = { ...node.payload }
  payload.presentationStatus = {
    ...current,
    ...(managedOption ? { label: managedOption.label.toUpperCase() } : {}),
    ...(managedAppearance || {
      ...(managedOption ? {
        fill: managedOption.fill,
        stroke: managedOption.stroke,
        textColor: managedOption.textColor,
      } : {}),
      fontSize: DEFAULT_STATUS.fontSize,
      placement: DEFAULT_STATUS.placement,
    }),
  }
  delete payload.presentationStatusOverride
  return payload
}
