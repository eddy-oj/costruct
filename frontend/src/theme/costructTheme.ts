import { DEFAULT_BPMN_GROUP_FILL } from '../canvas/nodeColourDefaults'

/**
 * Costruct product tokens. Components consume semantic theme values so canvas,
 * public pages and application chrome remain visually consistent.
 */
export const COSTRUCT_STATUS = {
  blue: '#2647FF',
  blueSoft: '#6B7DFF',
  cyan: '#37D6FF',
  magenta: '#F43F88',
  green: '#28C76F',
  warning: '#F59E0B',
  danger: '#FF6B7A',
} as const

export const COSTRUCT_PALETTES = {
  blue: ['#AEB9FF', '#7E90FF', '#5C72FF', '#2647FF', '#1734D8', '#1027A8', '#09175F'],
  cyan: ['#B4F1FF', '#79E5FF', '#37D6FF', '#0CB9E8', '#078EBA', '#086C8D', '#073E51'],
  magenta: ['#FFB2D0', '#FF7FAC', '#F43F88', '#D92570', '#A91655', '#7A123F', '#470A26'],
  violet: ['#C9BCFF', '#A48EFF', '#8167F7', '#6547DC', '#4B31B6', '#352387', '#1E164E'],
  green: ['#A4EFC4', '#69E39B', '#28C76F', '#1AA95B', '#168849', '#116637', '#0B3E22'],
  amber: ['#FFE0A3', '#FFC85C', '#F59E0B', '#D57D00', '#A75E00', '#754100', '#472700'],
  red: ['#FFC0C7', '#FF8D9A', '#FF6B7A', '#E34558', '#B62B3C', '#861F2D', '#4E111A'],
} as const

export const COSTRUCT_NEUTRALS = {
  canvas: '#0C0B0A',
  panel: '#100F0D',
  panelRaised: '#171512',
  border: '#332F28',
  borderStrong: '#514A3E',
  gridMinor: '#1D1B18',
  gridMajor: '#342F29',
  timelineBackground: '#0E0D0B',
  timelineHeader: '#191713',
  timelineCalendar: '#14120F',
  timelineLane: '#11100E',
  timelineLaneAlt: '#171512',
  timelineGrid: '#302C26',
} as const

export const COSTRUCT_LIGHT_NEUTRALS = {
  canvas: '#EDEAE4',
  panel: '#F7F5F0',
  panelRaised: '#FFFFFF',
  border: '#D8D2C7',
  borderStrong: '#B9B0A2',
  gridMinor: '#DED8CE',
  gridMajor: '#C5BDB0',
  timelineBackground: '#F7F5EF',
  timelineHeader: '#E9E4DB',
  timelineCalendar: '#F1EEE8',
  timelineLane: '#FBFAF7',
  timelineLaneAlt: '#F2EFE9',
  timelineGrid: '#D2CCC2',
} as const

export type ThemePrimary = keyof typeof COSTRUCT_PALETTES
export type ThemeMode = 'dark' | 'light'
export type CostructPalette = readonly [string, string, string, string, string, string, string]

export interface BoardAppearance {
  background: string
  glow: boolean
  glowColor: string
  edgeHighlightColor: string
}

/**
 * BPMN Group (stage box) frame and label pill. No single colour reads well on
 * both the light and the dark lane surfaces, so each mode has its own pair.
 */
export const BPMN_GROUP_THEME_COLORS: Record<ThemeMode, { stroke: string; labelSurface: string; fill: string }> = {
  light: { stroke: '#3730A3', labelSurface: '#FFFFFF', fill: DEFAULT_BPMN_GROUP_FILL },
  dark: { stroke: '#C7D2FE', labelSurface: '#1E1B4B', fill: DEFAULT_BPMN_GROUP_FILL },
}

export const DEFAULT_BOARD_APPEARANCE: Record<ThemeMode, BoardAppearance> = {
  dark: { background: COSTRUCT_NEUTRALS.canvas, glow: true, glowColor: COSTRUCT_STATUS.blue, edgeHighlightColor: '#FFF2A8' },
  light: { background: COSTRUCT_LIGHT_NEUTRALS.timelineBackground, glow: false, glowColor: COSTRUCT_STATUS.blueSoft, edgeHighlightColor: '#FFF2A8' },
}

export const THEME_PRIMARY_OPTIONS: ReadonlyArray<{ key: ThemePrimary; label: string }> = [
  { key: 'blue', label: 'Costruct blue' },
  { key: 'cyan', label: 'Cyan' },
  { key: 'magenta', label: 'Magenta' },
  { key: 'violet', label: 'Violet' },
  { key: 'green', label: 'Green' },
  { key: 'amber', label: 'Amber' },
  { key: 'red', label: 'Red' },
]

export const DEFAULT_THEME_PRIMARY: ThemePrimary = 'blue'

export interface CanvasThemeColors {
  background: number
  foreground: number
  foregroundMuted: number
  labelSurface: number
  labelBorder: number
  bpmnLane: number
  bpmnLaneAlt: number
  bpmnGroupStroke: number
  bpmnGroupLabelSurface: number
  bpmnGroupFill: number
  gridMinor: number
  gridMajor: number
  timelineBackground: number
  timelineHeader: number
  timelineCalendar: number
  timelineLane: number
  timelineLaneAlt: number
  timelineGrid: number
  primary: number
  accent: number
  selection: number
  edgeHighlight: number
  success: number
  successStrong: number
  info: number
  warning: number
  danger: number
}

export interface AppTheme {
  key: ThemePrimary
  mode: ThemeMode
  label: string
  palette: CostructPalette
  canvas: CanvasThemeColors
  cssVariables: Record<string, string>
}

const hexRgb = (hex: string): [number, number, number] => {
  const value = Number.parseInt(hex.slice(1), 16)
  return [(value >> 16) & 255, (value >> 8) & 255, value & 255]
}

const rgbChannels = (hex: string) => hexRgb(hex).join(' ')
const colorNumber = (hex: string) => Number.parseInt(hex.slice(1), 16)
const relativeLuminance = (hex: string) => hexRgb(hex)
  .map((value) => value / 255)
  .map((value) => value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4)
  .reduce((total, value, index) => total + value * [0.2126, 0.7152, 0.0722][index], 0)
const mix = (background: string, foreground: string, amount: number) => {
  const base = hexRgb(background)
  const overlay = hexRgb(foreground)
  const channels = base.map((value, index) => Math.round(value + (overlay[index] - value) * amount))
  return `#${channels.map((value) => value.toString(16).padStart(2, '0')).join('')}`.toUpperCase()
}

export const createAppTheme = (
  key: ThemePrimary,
  mode: ThemeMode = 'dark',
  boardAppearance: Omit<BoardAppearance, 'edgeHighlightColor'> & Partial<Pick<BoardAppearance, 'edgeHighlightColor'>> = DEFAULT_BOARD_APPEARANCE[mode],
): AppTheme => {
  const palette = COSTRUCT_PALETTES[key] as CostructPalette
  const option = THEME_PRIMARY_OPTIONS.find((candidate) => candidate.key === key)!
  const neutrals = mode === 'light' ? COSTRUCT_LIGHT_NEUTRALS : COSTRUCT_NEUTRALS
  const boardBackground = /^#[0-9a-f]{6}$/i.test(boardAppearance.background) ? boardAppearance.background.toUpperCase() : DEFAULT_BOARD_APPEARANCE[mode].background
  const glowColor = /^#[0-9a-f]{6}$/i.test(boardAppearance.glowColor) ? boardAppearance.glowColor.toUpperCase() : DEFAULT_BOARD_APPEARANCE[mode].glowColor
  const edgeHighlightColor = boardAppearance.edgeHighlightColor && /^#[0-9a-f]{6}$/i.test(boardAppearance.edgeHighlightColor) ? boardAppearance.edgeHighlightColor : DEFAULT_BOARD_APPEARANCE[mode].edgeHighlightColor
  const foreground = mode === 'light' ? '#252A32' : '#E9E3D6'
  const foregroundMuted = mode === 'light' ? '#626B78' : '#A79F90'
  const gridTarget = relativeLuminance(boardBackground) > 0.4 ? '#151515' : '#FFFFFF'
  const gridMinor = mix(boardBackground, gridTarget, mode === 'light' ? 0.1 : 0.08)
  const gridMajor = mix(boardBackground, gridTarget, mode === 'light' ? 0.2 : 0.16)
  const accentText = mode === 'light' ? palette[4] : palette[0]
  const action = mode === 'light' ? palette[3] : palette[1]
  const actionHover = mode === 'light' ? palette[4] : palette[0]
  const surface = mix(neutrals.panel, palette[3], mode === 'light' ? 0.1 : 0.2)
  const surfaceHover = mix(neutrals.panel, palette[3], mode === 'light' ? 0.17 : 0.32)

  return {
    key,
    mode,
    label: option.label,
    palette,
    canvas: {
      background: colorNumber(boardBackground),
      foreground: colorNumber(foreground),
      foregroundMuted: colorNumber(foregroundMuted),
      labelSurface: colorNumber(neutrals.panelRaised),
      labelBorder: colorNumber(neutrals.borderStrong),
      bpmnLane: colorNumber(mix(boardBackground, palette[3], mode === 'light' ? 0.06 : 0.08)),
      bpmnLaneAlt: colorNumber(mix(boardBackground, palette[3], mode === 'light' ? 0.1 : 0.12)),
      bpmnGroupStroke: colorNumber(BPMN_GROUP_THEME_COLORS[mode].stroke),
      bpmnGroupLabelSurface: colorNumber(BPMN_GROUP_THEME_COLORS[mode].labelSurface),
      bpmnGroupFill: colorNumber(BPMN_GROUP_THEME_COLORS[mode].fill),
      gridMinor: colorNumber(gridMinor),
      gridMajor: colorNumber(gridMajor),
      timelineBackground: colorNumber(boardBackground),
      timelineHeader: colorNumber(neutrals.timelineHeader),
      timelineCalendar: colorNumber(neutrals.timelineCalendar),
      timelineLane: colorNumber(neutrals.timelineLane),
      timelineLaneAlt: colorNumber(neutrals.timelineLaneAlt),
      timelineGrid: colorNumber(neutrals.timelineGrid),
      primary: colorNumber(palette[3]),
      accent: colorNumber(palette[1]),
      selection: colorNumber(COSTRUCT_STATUS.cyan),
      edgeHighlight: colorNumber(edgeHighlightColor),
      success: colorNumber(COSTRUCT_STATUS.green),
      successStrong: colorNumber(COSTRUCT_PALETTES.green[5]),
      info: colorNumber(COSTRUCT_STATUS.blueSoft),
      warning: colorNumber(COSTRUCT_STATUS.warning),
      danger: colorNumber(COSTRUCT_STATUS.danger),
    },
    cssVariables: {
      '--theme-primary': palette[3],
      '--theme-primary-rgb': rgbChannels(palette[3]),
      '--theme-primary-strong': palette[4],
      '--theme-primary-strong-rgb': rgbChannels(palette[4]),
      '--theme-primary-deep': palette[6],
      '--theme-canvas': neutrals.canvas,
      '--theme-canvas-rgb': rgbChannels(neutrals.canvas),
      '--theme-board-background': boardBackground,
      '--theme-board-background-rgb': rgbChannels(boardBackground),
      '--theme-board-glow': glowColor,
      '--theme-board-glow-rgb': rgbChannels(glowColor),
      '--theme-board-glow-opacity': mode === 'dark' && boardAppearance.glow ? '.2' : '0',
      '--theme-canvas-text': foreground,
      '--theme-canvas-text-muted': foregroundMuted,
      '--theme-canvas-label': neutrals.panelRaised,
      '--theme-canvas-label-border': neutrals.borderStrong,
      '--theme-bpmn-lane': mix(boardBackground, palette[3], mode === 'light' ? 0.06 : 0.08),
      '--theme-bpmn-lane-alt': mix(boardBackground, palette[3], mode === 'light' ? 0.1 : 0.12),
      '--theme-panel': neutrals.panel,
      '--theme-panel-raised': neutrals.panelRaised,
      '--theme-panel-strong': neutrals.panelRaised,
      '--theme-border': neutrals.border,
      '--theme-border-strong': neutrals.borderStrong,
      '--theme-primary-surface': surface,
      '--theme-primary-surface-hover': surfaceHover,
      '--theme-accent': palette[1],
      '--theme-accent-rgb': rgbChannels(palette[1]),
      '--theme-accent-bright': mode === 'light' ? palette[3] : palette[0],
      '--theme-accent-bright-rgb': rgbChannels(mode === 'light' ? palette[3] : palette[0]),
      '--theme-accent-text': accentText,
      '--theme-action': action,
      '--theme-action-hover': actionHover,
      '--theme-on-action': mode === 'light' ? '#FFFFFF' : relativeLuminance(action) >= 0.18 ? '#0C0B0A' : '#F1ECE0',
      '--text': mode === 'light' ? '#252A32' : '#EEF4FB',
      '--text-secondary': mode === 'light' ? '#4C5563' : '#B8C7D9',
      '--muted': mode === 'light' ? '#6B7280' : '#7F91A8',
      '--panel-hover': mode === 'light' ? '#ECE8E0' : '#202226',
      '--danger': mode === 'light' ? '#B42336' : '#FDA4AF',
    },
  }
}

export const DEFAULT_APP_THEME = createAppTheme(DEFAULT_THEME_PRIMARY)
