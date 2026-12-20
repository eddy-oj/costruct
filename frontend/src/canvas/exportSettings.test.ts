import { describe, expect, it } from 'vitest'
import { DEFAULT_CANVAS_EXPORT_SETTINGS, normalizeCanvasExportSettings, normalizeProjectColourPresets } from './exportSettings'

describe('canvas export settings', () => {
  it('normalizes persisted project settings without losing supported output choices', () => {
    expect(normalizeCanvasExportSettings({ format: 'vsdx', scope: 'selection', theme: 'dark', includeHiddenLayers: true, png: { resolution: 10, transparent: true, background: '#ABCDEF' }, pdf: { pageSize: 'a3', orientation: 'portrait', layout: 'tiled' }, document: { filename: '{board}-{version}', includeDate: false } })).toMatchObject({
      format: 'vsdx', scope: 'selection', theme: 'dark', includeHiddenLayers: false,
      disableEdgeAnimation: true,
      png: { resolution: 10, transparent: true, background: '#abcdef' },
      pdf: { resolution: 4, pageSize: 'a3', orientation: 'portrait', layout: 'tiled' },
      document: { filename: '{board}-{version}', includeDate: false },
    })
  })

  it('falls back safely for malformed settings', () => {
    expect(normalizeCanvasExportSettings({ format: 'exe', png: { resolution: 20, background: 'red' } })).toMatchObject({
      format: DEFAULT_CANVAS_EXPORT_SETTINGS.format,
      theme: 'light',
      png: { resolution: 2, background: '#ffffff' },
      pdf: { resolution: 4 },
      disableEdgeAnimation: true,
    })
  })

  it('allows animation to remain enabled only when explicitly requested', () => {
    expect(normalizeCanvasExportSettings({ disableEdgeAnimation: false }).disableEdgeAnimation).toBe(false)
  })

  it('supports full-size PDF pages and document slot preferences', () => {
    expect(normalizeCanvasExportSettings({
      pdf: { pageSize: 'full', orientation: 'portrait', layout: 'fit' },
      document: { headerCenter: '{board}', footerRight: '{version}', dateFormat: 'YYYY-MM-DD' },
    })).toMatchObject({
      pdf: { pageSize: 'full' },
      document: { headerCenter: '{board}', footerRight: '{version}', dateFormat: 'YYYY-MM-DD' },
    })
  })

  it('deduplicates valid shared project colour presets', () => {
    expect(normalizeProjectColourPresets([{ id: 'a', name: 'Blue', colour: '#AABBCC' }, { id: 'b', colour: '#aabbcc' }, { colour: 'red' }])).toEqual([{ id: 'a', name: 'Blue', colour: '#aabbcc' }])
  })
})
