import { describe, expect, it } from 'vitest'
import {
  DEFAULT_TIMELINE_TASK_FONT_SIZE,
  TIMELINE_TASK_COLOUR_KEY,
  TIMELINE_TASK_FONT_SIZE_KEY,
  timelineTaskAppearance,
  withTimelineTaskAppearance,
} from './taskAppearance'

describe('timeline task appearance', () => {
  it('uses safe defaults for missing or invalid metadata', () => {
    expect(timelineTaskAppearance({})).toEqual({ colour: null, fontSize: DEFAULT_TIMELINE_TASK_FONT_SIZE })
    expect(timelineTaskAppearance({ [TIMELINE_TASK_COLOUR_KEY]: 'red', [TIMELINE_TASK_FONT_SIZE_KEY]: 99 }))
      .toEqual({ colour: null, fontSize: DEFAULT_TIMELINE_TASK_FONT_SIZE })
  })

  it('stores valid overrides without disturbing other task metadata', () => {
    const metadata = withTimelineTaskAppearance({ owner: 'Delivery' }, { colour: '#3b82f6', fontSize: 15 })
    expect(metadata).toEqual({ owner: 'Delivery', [TIMELINE_TASK_COLOUR_KEY]: '#3B82F6', [TIMELINE_TASK_FONT_SIZE_KEY]: 15 })
    expect(timelineTaskAppearance(metadata)).toEqual({ colour: '#3B82F6', fontSize: 15 })
  })

  it('removes overrides when reset to the defaults', () => {
    const metadata = withTimelineTaskAppearance({
      owner: 'Delivery', [TIMELINE_TASK_COLOUR_KEY]: '#EF4444', [TIMELINE_TASK_FONT_SIZE_KEY]: 18,
    }, { colour: null, fontSize: DEFAULT_TIMELINE_TASK_FONT_SIZE })
    expect(metadata).toEqual({ owner: 'Delivery' })
  })
})
