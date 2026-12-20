import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent as ReactKeyboardEvent } from 'react'
import { modelObjectFolderDescendantIds } from './explorerItems'
import type { ModelObjectFolder } from './types'
import './ModelObjectFolderEditDialog.css'

export interface ModelObjectFolderEditValue {
  name: string
  parentFolderId: string | null
}

interface Props {
  folder: ModelObjectFolder
  folders: ModelObjectFolder[]
  includeBpmnRoot?: boolean
  onClose: () => void
  onSave: (value: ModelObjectFolderEditValue) => Promise<void>
}

const folderPath = (folder: ModelObjectFolder, foldersById: Map<string, ModelObjectFolder>) => {
  const path = [folder.name]
  const visited = new Set([folder.id])
  let parentId = folder.parent_folder_id
  while (parentId && !visited.has(parentId)) {
    const parent = foldersById.get(parentId)
    if (!parent) break
    path.unshift(parent.name)
    visited.add(parent.id)
    parentId = parent.parent_folder_id
  }
  const root = foldersById.get([...visited].at(-1)!)
  if (root?.root_group === 'bpmn') path.unshift('BPMN Processes')
  return path.join(' / ')
}

export const availableModelObjectFolderParents = (folder: ModelObjectFolder, folders: ModelObjectFolder[]) => {
  const excludedIds = new Set([folder.id, ...modelObjectFolderDescendantIds(folders, folder.id)])
  const foldersById = new Map(folders.map((candidate) => [candidate.id, candidate]))
  return folders
    .filter((candidate) => !excludedIds.has(candidate.id))
    .map((candidate) => ({ folder: candidate, label: folderPath(candidate, foldersById) }))
    .sort((left, right) => left.label.localeCompare(right.label))
}

const folderEditError = (error: unknown) => {
  const message = error instanceof Error ? error.message : 'The folder could not be updated.'
  if (message === 'folder_name_exists') return 'A folder with that name already exists.'
  if (message === 'folder_cycle') return 'A folder cannot be placed inside itself or one of its subfolders.'
  if (message === 'invalid_parent_folder') return 'That parent folder is no longer available.'
  return message
}

export function ModelObjectFolderEditDialog({ folder, folders, onClose, onSave, includeBpmnRoot = true }: Props) {
  const dialogRef = useRef<HTMLElement>(null)
  const [name, setName] = useState(folder.name)
  const [parentFolderId, setParentFolderId] = useState(folder.parent_folder_id || (includeBpmnRoot && folder.root_group === 'bpmn' ? 'bpmn-processes' : ''))
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const parentOptions = availableModelObjectFolderParents(folder, folders)
  const trimmedName = name.trim()
  const changed = trimmedName !== folder.name || (parentFolderId || null) !== (folder.parent_folder_id || (includeBpmnRoot && folder.root_group === 'bpmn' ? 'bpmn-processes' : null))

  useEffect(() => {
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !saving) onClose()
    }
    window.addEventListener('keydown', closeOnEscape)
    window.requestAnimationFrame(() => dialogRef.current?.querySelector<HTMLInputElement>('[data-autofocus]')?.focus())
    return () => window.removeEventListener('keydown', closeOnEscape)
  }, [onClose, saving])

  const trapFocus = (event: ReactKeyboardEvent<HTMLElement>) => {
    if (event.key !== 'Tab') return
    const controls = [...(dialogRef.current?.querySelectorAll<HTMLElement>('button:not(:disabled),select:not(:disabled),input:not(:disabled)') || [])]
    if (!controls.length) return
    const first = controls[0]
    const last = controls.at(-1)!
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus() }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus() }
  }

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (!trimmedName || !changed || saving) return
    setSaving(true)
    setError('')
    try {
      await onSave({ name: trimmedName, parentFolderId: parentFolderId || null })
      onClose()
    } catch (caught) {
      setError(folderEditError(caught))
    } finally {
      setSaving(false)
    }
  }

  return <div className="model-folder-edit-backdrop" role="presentation" onMouseDown={(event) => {
    if (event.target === event.currentTarget && !saving) onClose()
  }}>
    <section ref={dialogRef} className="model-folder-edit-dialog" role="dialog" aria-modal="true" aria-labelledby="model-folder-edit-title" onKeyDown={trapFocus}>
      <header>
        <div><span>Explorer</span><h2 id="model-folder-edit-title">Edit folder</h2><p>Rename this folder or move it beneath a different folder.</p></div>
        <button type="button" aria-label="Close folder editor" disabled={saving} onClick={onClose}>×</button>
      </header>
      <form onSubmit={(event) => void submit(event)}>
        <div className="model-folder-edit-dialog__fields">
          <label>Folder name<input data-autofocus required value={name} disabled={saving} onChange={(event) => setName(event.target.value)} /></label>
          <label>Parent folder<select aria-describedby="model-folder-parent-help" value={parentFolderId} disabled={saving} onChange={(event) => setParentFolderId(event.target.value)}>
            <option value="">Section root (no parent)</option>
            {includeBpmnRoot && <option value="bpmn-processes">BPMN Processes</option>}
            {parentOptions.map(({ folder: candidate, label }) => <option key={candidate.id} value={candidate.id}>{label}</option>)}
          </select></label>
          <small id="model-folder-parent-help">Choose the root option to remove the current parent folder.</small>
          {error && <p className="model-folder-edit-dialog__error" role="alert">{error}</p>}
        </div>
        <footer><button type="button" disabled={saving} onClick={onClose}>Cancel</button><button type="submit" className="primary" disabled={!trimmedName || !changed || saving}>{saving ? 'Saving…' : 'Save changes'}</button></footer>
      </form>
    </section>
  </div>
}
