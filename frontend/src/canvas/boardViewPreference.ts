import type { Camera } from '../types'

export const BOARD_VIEW_MAX_AGE_MS = 24 * 60 * 60 * 1000

interface StoredBoardView {
  version: 1
  adjustedAt: number
  camera: Camera
}

const cameraFields: Array<keyof Camera> = ['focusX', 'focusY', 'panX', 'panY', 'zoom', 'distance', 'pitch', 'yaw']

const validCamera = (value: unknown): value is Camera => {
  if (!value || typeof value !== 'object') return false
  const camera = value as Record<string, unknown>
  return cameraFields.every((field) => typeof camera[field] === 'number' && Number.isFinite(camera[field]))
    && Number(camera.zoom) > 0 && Number(camera.distance) > 0
    && Number(camera.pitch) > 0 && Number(camera.pitch) <= Math.PI / 2
}

const browserStorage = (): Storage | null => {
  try { return window.localStorage } catch { return null }
}

export const boardViewStorageKey = (app: 'costruct', userId: string, boardId: string) =>
  `${app}-board-view:v1:${userId}:${boardId}`

export function readRecentBoardView(key: string, now = Date.now(), storage = browserStorage()): Camera | null {
  if (!storage) return null
  try {
    const value = storage.getItem(key)
    if (!value) return null
    const parsed = JSON.parse(value) as Partial<StoredBoardView>
    if (parsed.version !== 1 || typeof parsed.adjustedAt !== 'number' || !validCamera(parsed.camera)) return null
    const age = now - parsed.adjustedAt
    return age >= 0 && age < BOARD_VIEW_MAX_AGE_MS ? { ...parsed.camera } : null
  } catch { return null }
}

export function saveBoardView(key: string, camera: Camera, now = Date.now(), storage = browserStorage()) {
  if (!storage || !validCamera(camera)) return
  try {
    storage.setItem(key, JSON.stringify({ version: 1, adjustedAt: now, camera } satisfies StoredBoardView))
  } catch { /* Browser storage may be unavailable or full. */ }
}
