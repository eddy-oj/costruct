import { afterEach, describe, expect, it } from 'vitest'
import type { Camera } from '../types'
import { BOARD_VIEW_MAX_AGE_MS, boardViewStorageKey, readRecentBoardView, saveBoardView } from './boardViewPreference'

afterEach(() => localStorage.clear())

const camera: Camera = {
  focusX: 120, focusY: 85, zoom: .8, pitch: Math.PI / 2, yaw: 0,
  distance: 1500, panX: 28, panY: -14,
}

describe('board view preference', () => {
  it('restores a per-user, per-board view without renewing its age on refresh', () => {
    const key = boardViewStorageKey('costruct', 'user-a', 'board-a')
    saveBoardView(key, camera, 1_000, localStorage)
    expect(readRecentBoardView(key, 1_000 + BOARD_VIEW_MAX_AGE_MS - 1, localStorage)).toEqual(camera)
    expect(readRecentBoardView(key, 1_000 + BOARD_VIEW_MAX_AGE_MS, localStorage)).toBeNull()
    expect(JSON.parse(localStorage.getItem(key)!).adjustedAt).toBe(1_000)
    expect(readRecentBoardView(boardViewStorageKey('costruct', 'user-b', 'board-a'), 2_000, localStorage)).toBeNull()
    expect(readRecentBoardView(boardViewStorageKey('costruct', 'user-a', 'board-b'), 2_000, localStorage)).toBeNull()
  })

  it('starts a new 24-hour window only when the view is saved again', () => {
    const key = boardViewStorageKey('costruct', 'user', 'board')
    saveBoardView(key, camera, 1_000, localStorage)
    saveBoardView(key, { ...camera, zoom: 1.2 }, 5_000, localStorage)
    expect(readRecentBoardView(key, 5_000 + BOARD_VIEW_MAX_AGE_MS - 1, localStorage)?.zoom).toBe(1.2)
  })

  it('ignores invalid, future-dated, and inaccessible storage', () => {
    const key = boardViewStorageKey('costruct', 'user', 'board')
    localStorage.setItem(key, '{bad json')
    expect(readRecentBoardView(key, 1_000, localStorage)).toBeNull()
    saveBoardView(key, { ...camera, zoom: Number.NaN }, 1_000, localStorage)
    expect(readRecentBoardView(key, 1_000, localStorage)).toBeNull()
    saveBoardView(key, camera, 2_000, localStorage)
    expect(readRecentBoardView(key, 1_000, localStorage)).toBeNull()
    const unavailable = { getItem: () => { throw new Error('disabled') }, setItem: () => { throw new Error('disabled') } } as unknown as Storage
    expect(readRecentBoardView(key, 2_000, unavailable)).toBeNull()
    expect(() => saveBoardView(key, camera, 2_000, unavailable)).not.toThrow()
  })
})
