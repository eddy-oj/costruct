export type CanvasExportFormat = 'png' | 'pdf' | 'svg' | 'vsdx' | 'json'
export type CanvasExportScope = 'full' | 'viewport' | 'selection'
export type CanvasExportTheme = 'light' | 'dark'
export type CanvasExportResolution = 1 | 2 | 3 | 4 | 8 | 10

export const CANVAS_EXPORT_THEME_BACKGROUNDS: Record<CanvasExportTheme, string> = {
  light: '#ffffff',
  dark: '#0c0b0a',
}

export interface CanvasExportSettings {
  format: CanvasExportFormat
  scope: CanvasExportScope
  theme: CanvasExportTheme
  includeHiddenLayers: boolean
  showGrid: boolean
  disableEdgeAnimation: boolean
  png: { resolution: CanvasExportResolution; transparent: boolean; background: string }
  pdf: {
    resolution: CanvasExportResolution
    pageSize: 'a4' | 'a3' | 'letter' | 'full'
    orientation: 'landscape' | 'portrait'
    layout: 'fit' | 'tiled'
  }
  document: {
    title: string
    author: string
    header: string
    footer: string
    headerCenter: string
    headerRight: string
    footerCenter: string
    footerRight: string
    dateFormat: 'DD-MMM-YYYY' | 'YYYY-MM-DD' | 'locale'
    includeDate: boolean
    includeTime: boolean
    includeVersion: boolean
    filename: string
  }
}

export interface ProjectColourPreset {
  id: string
  name: string
  colour: string
}

export const DEFAULT_CANVAS_EXPORT_SETTINGS: CanvasExportSettings = {
  format: 'png',
  scope: 'full',
  theme: 'light',
  includeHiddenLayers: false,
  showGrid: false,
  disableEdgeAnimation: true,
  png: { resolution: 2, transparent: false, background: '#ffffff' },
  pdf: { resolution: 4, pageSize: 'a4', orientation: 'landscape', layout: 'fit' },
  document: {
    title: '',
    author: '',
    header: '', headerCenter: '', headerRight: '',
    footer: '', footerCenter: '', footerRight: '',
    dateFormat: 'DD-MMM-YYYY',
    includeDate: true,
    includeTime: false,
    includeVersion: true,
    filename: '{project}-{board}-{date}',
  },
}

const hexColour = (value: unknown, fallback: string) => typeof value === 'string' && /^#[0-9a-f]{6}$/i.test(value) ? value.toLowerCase() : fallback
const text = (value: unknown, fallback = '') => typeof value === 'string' ? value.slice(0, 240) : fallback

export function normalizeCanvasExportSettings(value: unknown): CanvasExportSettings {
  const source = value && typeof value === 'object' ? value as Partial<CanvasExportSettings> : {}
  const png = source.png && typeof source.png === 'object' ? source.png : DEFAULT_CANVAS_EXPORT_SETTINGS.png
  const pdf = source.pdf && typeof source.pdf === 'object' ? source.pdf : DEFAULT_CANVAS_EXPORT_SETTINGS.pdf
  const document = source.document && typeof source.document === 'object' ? source.document : DEFAULT_CANVAS_EXPORT_SETTINGS.document
  const resolution = [1, 2, 3, 4, 8, 10].includes(Number(png.resolution)) ? Number(png.resolution) as CanvasExportResolution : 2
  const pdfResolution = [1, 2, 3, 4, 8, 10].includes(Number(pdf.resolution)) ? Number(pdf.resolution) as CanvasExportResolution : 4
  return {
    format: ['png', 'pdf', 'svg', 'vsdx', 'json'].includes(String(source.format)) ? source.format as CanvasExportFormat : 'png',
    scope: ['full', 'viewport', 'selection'].includes(String(source.scope)) ? source.scope as CanvasExportScope : 'full',
    theme: source.theme === 'dark' ? 'dark' : 'light',
    includeHiddenLayers: false,
    showGrid: source.showGrid === true,
    disableEdgeAnimation: source.disableEdgeAnimation !== false,
    png: { resolution, transparent: png.transparent === true, background: hexColour(png.background, '#ffffff') },
    pdf: {
      resolution: pdfResolution,
      pageSize: ['a4', 'a3', 'letter', 'full'].includes(String(pdf.pageSize)) ? pdf.pageSize as CanvasExportSettings['pdf']['pageSize'] : 'a4',
      orientation: pdf.orientation === 'portrait' ? 'portrait' : 'landscape',
      layout: pdf.layout === 'tiled' ? 'tiled' : 'fit',
    },
    document: {
      title: text(document.title), author: text(document.author), header: text(document.header), footer: text(document.footer),
      headerCenter: text(document.headerCenter), headerRight: text(document.headerRight),
      footerCenter: text(document.footerCenter), footerRight: text(document.footerRight),
      dateFormat: ['DD-MMM-YYYY', 'YYYY-MM-DD', 'locale'].includes(String(document.dateFormat)) ? document.dateFormat as CanvasExportSettings['document']['dateFormat'] : 'DD-MMM-YYYY',
      includeDate: document.includeDate !== false, includeTime: document.includeTime === true, includeVersion: document.includeVersion !== false,
      filename: text(document.filename, DEFAULT_CANVAS_EXPORT_SETTINGS.document.filename) || DEFAULT_CANVAS_EXPORT_SETTINGS.document.filename,
    },
  }
}

export function normalizeProjectColourPresets(value: unknown): ProjectColourPreset[] {
  if (!Array.isArray(value)) return []
  const seen = new Set<string>()
  return value.flatMap((candidate, index) => {
    if (!candidate || typeof candidate !== 'object') return []
    const item = candidate as Partial<ProjectColourPreset>
    const colour = hexColour(item.colour, '')
    if (!colour || seen.has(colour)) return []
    seen.add(colour)
    return [{ id: text(item.id, `preset-${index}`), name: text(item.name, colour), colour }]
  }).slice(0, 64)
}
