import { describe, expect, it } from 'vitest'
import { imageCropRenderTransform, moveImageCrop, normalizeImageCrop, resizeImageCrop } from './imageCrop'

describe('image crop', () => {
  it('normalizes invalid and out-of-range crop geometry', () => {
    expect(normalizeImageCrop(null)).toEqual({ x: 0, y: 0, width: 1, height: 1 })
    expect(normalizeImageCrop({ x: .8, y: -.2, width: .6, height: .01 })).toEqual({ x: .8, y: 0, width: .2, height: .04 })
  })

  it('moves a crop without allowing it to leave the image', () => {
    expect(moveImageCrop({ x: .2, y: .2, width: .5, height: .5 }, .8, -.5)).toEqual({ x: .5, y: 0, width: .5, height: .5 })
  })

  it('resizes every edge represented by a corner handle', () => {
    expect(resizeImageCrop({ x: .2, y: .2, width: .5, height: .5 }, 'nw', .1, .1)).toEqual({ x: .3, y: .3, width: .4, height: .4 })
    expect(resizeImageCrop({ x: .2, y: .2, width: .5, height: .5 }, 'se', .2, .3)).toEqual({ x: .2, y: .2, width: .7, height: .8 })
  })

  it('maps a normalized source crop into the node content mask', () => {
    expect(imageCropRenderTransform({ x: .25, y: .1, width: .5, height: .5 }, 208, 108, 4)).toEqual({
      x: -96, y: -16, width: 400, height: 200, mask: { x: 4, y: 4, width: 200, height: 100 },
    })
  })
})
