import { beforeEach, describe, expect, it } from 'vitest'
import {
  EMPTY_EXPLORER_FOLDER_SESSION_STATE,
  explorerFolderSessionKey,
  readExplorerFolderSessionState,
  writeExplorerFolderSessionState,
} from './explorerSessionState'

describe('explorer folder session state', () => {
  beforeEach(() => sessionStorage.clear())

  it('starts without saved folder preferences', () => {
    const key = explorerFolderSessionKey('user-1', 'project-1')
    expect(readExplorerFolderSessionState(key)).toEqual(EMPTY_EXPLORER_FOLDER_SESSION_STATE)
  })

  it('restores expanded sections and nested folders within the same user session', () => {
    const key = explorerFolderSessionKey('user-1', 'project-1')
    writeExplorerFolderSessionState(key, {
      expandedSections: ['items', 'project-users'],
      expandedBoardFolders: ['board-folder-1'],
      expandedItemFolders: ['timelines', 'folder-1'],
      expandedTimelineFolders: ['timeline-1'],
      expandedBpmnFolders: ['process-1'],
    })

    expect(readExplorerFolderSessionState(key)).toEqual({
      expandedSections: ['items', 'project-users'],
      expandedBoardFolders: ['board-folder-1'],
      expandedItemFolders: ['timelines', 'folder-1'],
      expandedTimelineFolders: ['timeline-1'],
      expandedBpmnFolders: ['process-1'],
    })
    expect(readExplorerFolderSessionState(explorerFolderSessionKey('user-2', 'project-1')))
      .toEqual(EMPTY_EXPLORER_FOLDER_SESSION_STATE)
  })

  it('ignores stale or unknown section names', () => {
    const key = explorerFolderSessionKey('user-1', 'project-1')
    sessionStorage.setItem(key, JSON.stringify({ expandedSections: ['items', 'unknown', 'items'] }))

    expect(readExplorerFolderSessionState(key).expandedSections).toEqual(['items'])
  })

  it('treats legacy board-folder state as collapsed on a new implementation session', () => {
    const key = explorerFolderSessionKey('user-1', 'project-1')
    sessionStorage.setItem(key, JSON.stringify({ collapsedBoardFolders: ['legacy-collapsed-folder'] }))

    expect(readExplorerFolderSessionState(key).expandedBoardFolders).toEqual([])
  })
})
