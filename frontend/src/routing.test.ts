import { describe, expect, it } from 'vitest'
import {
  boardPath,
  boardRouteFromPath,
  costructHistoryEntryFromPath,
  costructHistoryTarget,
  readCostructHistoryEntry,
  withCostructHistoryEntry,
} from './routing'

describe('workspace routing', () => {
  it('round-trips a project and board route', () => {
    const route = { projectId: 'project-1', boardId: 'board-2' }
    expect(boardRouteFromPath(boardPath(route))).toEqual(route)
  })

  it('ignores non-board locations and malformed escapes', () => {
    expect(boardRouteFromPath('/projects')).toBeNull()
    expect(boardRouteFromPath('/projects/%E0%A4%A/boards/board')).toBeNull()
  })

  it('records a board-by-board back target without discarding unrelated history state', () => {
    const first = costructHistoryEntryFromPath('/projects/project-1/boards/board-1')
    const second = {
      ...costructHistoryEntryFromPath('/projects/project-1/boards/board-2'),
      backTarget: costructHistoryTarget(first),
    }
    const state = withCostructHistoryEntry({ modal: true }, second)

    expect(readCostructHistoryEntry(state)).toEqual({
      kind: 'board',
      route: { projectId: 'project-1', boardId: 'board-2' },
      backTarget: { kind: 'board', route: { projectId: 'project-1', boardId: 'board-1' } },
    })
    expect(state.modal).toBe(true)
  })

  it('uses the projects page as the start of a board navigation trail', () => {
    expect(costructHistoryTarget(costructHistoryEntryFromPath('/projects'))).toEqual({ kind: 'projects' })
    expect(costructHistoryTarget(costructHistoryEntryFromPath('/pricing'))).toBeUndefined()
  })
})
