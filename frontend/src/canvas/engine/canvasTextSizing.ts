const CANVAS_TEXT_RASTER_FONT_SIZE = 32

export interface CanvasTextSizing {
  fontSize: number
  displayScale: number
  wordWrapWidth?: number
  padding?: number
  lineHeight?: number
}

interface CanvasTextSizingOptions {
  wordWrapWidth?: number
  padding?: number
  lineHeight?: number
}

/**
 * Pixi's experimental Canvas renderer can reuse a stale text raster when only
 * the font size changes. Keep that backend's raster size stable and express
 * the requested size through the display transform. GPU renderers use their
 * native font size so large text is rasterized at the required resolution.
 */
export function canvasTextSizing(
  rendererBackend: unknown,
  requestedFontSize: number,
  options: CanvasTextSizingOptions = {},
): CanvasTextSizing {
  const canvasBackend = String(rendererBackend || '').toLowerCase().includes('canvas')
  if (!canvasBackend) {
    return {
      fontSize: requestedFontSize,
      displayScale: 1,
      wordWrapWidth: options.wordWrapWidth,
      padding: options.padding,
      lineHeight: options.lineHeight,
    }
  }
  const displayScale = requestedFontSize / CANVAS_TEXT_RASTER_FONT_SIZE
  return {
    fontSize: CANVAS_TEXT_RASTER_FONT_SIZE,
    displayScale,
    wordWrapWidth: options.wordWrapWidth === undefined ? undefined : options.wordWrapWidth / displayScale,
    padding: options.padding === undefined ? undefined : options.padding / displayScale,
    lineHeight: options.lineHeight === undefined ? undefined : options.lineHeight / displayScale,
  }
}
