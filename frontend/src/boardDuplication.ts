import { api, type BoardDuplicateMode, type BoardDuplicateOptions } from './api'
import type { DialogApi } from './dialogs/DialogProvider'

export async function chooseBoardDuplicateMode(
  dialogs: DialogApi,
  boardName: string,
  options: BoardDuplicateOptions,
): Promise<BoardDuplicateMode | null> {
  if (!options.has_bpmn) return 'independent'
  const processCount = options.processes.length
  const choice = await dialogs.choose({
    title: `Duplicate “${boardName}”?`,
    message: `This board contains ${processCount} BPMN ${processCount === 1 ? 'process' : 'processes'}. Choose how the duplicate should handle them.`,
    choices: [
      { value: 'independent', label: 'Independent editable copy', description: 'Creates new BPMN processes. Changes will not affect the originals.' },
      { value: 'linked', label: 'Link to original processes', description: 'Replaces each diagram with a link to its original live process.' },
      { value: 'exclude', label: 'Exclude BPMN processes', description: 'Copies the rest of the board without its BPMN diagrams.' },
    ],
    cancelLabel: 'Cancel',
  })
  return choice as BoardDuplicateMode | null
}

export async function duplicateBoardWithChoices(
  dialogs: DialogApi,
  board: { id: string; name: string },
) {
  const options = await api.boardDuplicateOptions(board.id)
  const mode = await chooseBoardDuplicateMode(dialogs, board.name, options)
  return mode ? api.duplicateBoard(board.id, mode) : null
}
