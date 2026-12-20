export const EXPLORER_SECTION_KEYS = ['boards', 'items', 'databases', 'project-users'] as const
export type ExplorerSectionKey = typeof EXPLORER_SECTION_KEYS[number]

export interface ExplorerFolderSessionState {
  expandedSections: ExplorerSectionKey[]
  expandedBoardFolders: string[]
  expandedItemFolders: string[]
  expandedTimelineFolders: string[]
  expandedBpmnFolders: string[]
}

export const EMPTY_EXPLORER_FOLDER_SESSION_STATE: ExplorerFolderSessionState = {
  expandedSections: [],
  expandedBoardFolders: [],
  expandedItemFolders: [],
  expandedTimelineFolders: [],
  expandedBpmnFolders: [],
}

export const explorerFolderSessionKey = (userId: string, projectId: string): string => (
  `costruct-explorer-folders:${userId}:${projectId}`
)

const stringList = (value: unknown): string[] => (
  Array.isArray(value) ? [...new Set(value.filter((entry): entry is string => typeof entry === 'string'))] : []
)

const sectionList = (value: unknown): ExplorerSectionKey[] => {
  const allowed = new Set<string>(EXPLORER_SECTION_KEYS)
  return stringList(value).filter((entry): entry is ExplorerSectionKey => allowed.has(entry))
}

export function readExplorerFolderSessionState(key: string): ExplorerFolderSessionState {
  if (typeof sessionStorage === 'undefined') return { ...EMPTY_EXPLORER_FOLDER_SESSION_STATE }
  try {
    const stored = JSON.parse(sessionStorage.getItem(key) || '{}') as Partial<ExplorerFolderSessionState>
    return {
      expandedSections: sectionList(stored.expandedSections),
      expandedBoardFolders: stringList(stored.expandedBoardFolders),
      expandedItemFolders: stringList(stored.expandedItemFolders),
      expandedTimelineFolders: stringList(stored.expandedTimelineFolders),
      expandedBpmnFolders: stringList(stored.expandedBpmnFolders),
    }
  } catch {
    return { ...EMPTY_EXPLORER_FOLDER_SESSION_STATE }
  }
}

export function writeExplorerFolderSessionState(key: string, state: ExplorerFolderSessionState): void {
  if (typeof sessionStorage === 'undefined') return
  try {
    sessionStorage.setItem(key, JSON.stringify(state))
  } catch {
    // Keep the preference in React state when browser storage is unavailable.
  }
}
