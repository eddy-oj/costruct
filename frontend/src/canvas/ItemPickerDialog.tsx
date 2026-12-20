import { FormEvent, useEffect, useMemo, useState } from 'react'
import { api } from '../api'
import type { ModelObjectFolder, ModelObjectSummary } from '../types'

export interface PickedItem { id: string; name: string; objectType: string }

interface FolderNode { folder: ModelObjectFolder; children: FolderNode[] }

function folderTree(folders: ModelObjectFolder[]): FolderNode[] {
  const byParent = new Map<string | null, ModelObjectFolder[]>()
  for (const folder of folders) byParent.set(folder.parent_folder_id, [...(byParent.get(folder.parent_folder_id) || []), folder])
  const build = (parent: string | null): FolderNode[] => (byParent.get(parent) || [])
    .sort((left, right) => left.sort_order - right.sort_order || left.name.localeCompare(right.name))
    .map((folder) => ({ folder, children: build(folder.id) }))
  return build(null)
}

function descendantIds(node: FolderNode): string[] {
  return [node.folder.id, ...node.children.flatMap(descendantIds)]
}

async function allSummaries(projectId: string, options: { folderId?: string; query?: string }) {
  const items: ModelObjectSummary[] = []
  let cursor: string | undefined
  do {
    const page = await api.modelObjectSummaries(projectId, { ...options, cursor, limit: 100 })
    items.push(...page.items)
    cursor = page.next_cursor || undefined
  } while (cursor && items.length < 2000)
  return items
}

/** Choose items from the project's model explorer to add under a card. */
export function ItemPickerDialog({ projectId, title, existingIds, onClose, onAdd }: {
  projectId: string
  title: string
  existingIds: ReadonlySet<string>
  onClose: () => void
  onAdd: (items: PickedItem[]) => void
}) {
  const [folders, setFolders] = useState<ModelObjectFolder[]>([])
  const [openFolders, setOpenFolders] = useState<Set<string>>(new Set())
  const [folderId, setFolderId] = useState<string | null>(null)
  const [includeSubfolders, setIncludeSubfolders] = useState(false)
  const [query, setQuery] = useState('')
  const [groups, setGroups] = useState<Array<{ label: string; items: ModelObjectSummary[] }>>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [picked, setPicked] = useState<Map<string, PickedItem>>(new Map())

  useEffect(() => {
    api.modelObjectFolders(projectId).then(setFolders).catch((reason: Error) => setError(reason.message))
  }, [projectId])
  const tree = useMemo(() => folderTree(folders), [folders])
  const nodeById = useMemo(() => {
    const map = new Map<string, FolderNode>()
    const walk = (node: FolderNode) => { map.set(node.folder.id, node); node.children.forEach(walk) }
    tree.forEach(walk)
    return map
  }, [tree])

  useEffect(() => {
    let cancelled = false
    const search = query.trim()
    if (!search && !folderId) { setGroups([]); return }
    setLoading(true)
    setError('')
    const load = async () => {
      if (search) return [{ label: `Matching “${search}”`, items: await allSummaries(projectId, { query: search }) }]
      const node = nodeById.get(folderId!)
      const ids = includeSubfolders && node ? descendantIds(node) : [folderId!]
      const loaded = await Promise.all(ids.map(async (id) => ({ label: nodeById.get(id)?.folder.name || 'Folder', items: await allSummaries(projectId, { folderId: id }) })))
      return loaded.filter((group) => group.items.length)
    }
    const timer = setTimeout(() => {
      load().then((next) => { if (!cancelled) setGroups(next) })
        .catch((reason: Error) => { if (!cancelled) setError(reason.message) })
        .finally(() => { if (!cancelled) setLoading(false) })
    }, search ? 250 : 0)
    return () => { cancelled = true; clearTimeout(timer) }
  }, [projectId, folderId, includeSubfolders, query, nodeById])

  const toggle = (item: ModelObjectSummary, on: boolean) => setPicked((current) => {
    const next = new Map(current)
    if (on) next.set(item.id, { id: item.id, name: item.name, objectType: item.object_type })
    else next.delete(item.id)
    return next
  })
  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (picked.size) onAdd([...picked.values()])
  }

  const renderFolder = (node: FolderNode, depth: number) => {
    const open = openFolders.has(node.folder.id)
    return <li key={node.folder.id}>
      <div className="item-picker__folder" style={{ paddingLeft: 6 + depth * 14 }}>
        {node.children.length
          ? <button type="button" className="item-picker__twisty" aria-label={open ? `Collapse ${node.folder.name}` : `Expand ${node.folder.name}`} aria-expanded={open} onClick={() => setOpenFolders((current) => { const next = new Set(current); if (open) next.delete(node.folder.id); else next.add(node.folder.id); return next })}>{open ? '▾' : '▸'}</button>
          : <span className="item-picker__twisty" aria-hidden="true" />}
        <button type="button" className={folderId === node.folder.id ? 'active' : ''} aria-current={folderId === node.folder.id} onClick={() => { setFolderId(node.folder.id); setQuery('') }}>{node.folder.name}</button>
      </div>
      {open && node.children.length > 0 && <ul>{node.children.map((child) => renderFolder(child, depth + 1))}</ul>}
    </li>
  }

  return <div className="dialog-backdrop" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
    <form className="insert-dialog item-picker" role="dialog" aria-modal="true" aria-labelledby="item-picker-title" onSubmit={submit}>
      <header className="bpmn-dialog__header"><div><span>Add items</span><h2 id="item-picker-title">Add items under {title}</h2></div><button type="button" aria-label="Close" onClick={onClose}>×</button></header>
      <p>Each item becomes a card under this one, linked to the item in the model explorer.</p>
      <label className="item-picker__search">Search all items<input type="search" value={query} placeholder="Search by name…" onChange={(event) => setQuery(event.target.value)} onKeyDown={(event) => event.stopPropagation()} /></label>
      <div className="item-picker__body">
        <nav aria-label="Item folders" className="item-picker__folders"><ul>{tree.map((node) => renderFolder(node, 0))}</ul></nav>
        <section aria-label="Items" className="item-picker__items">
          {!query.trim() && folderId && <label className="item-picker__subfolders"><input type="checkbox" checked={includeSubfolders} onChange={(event) => setIncludeSubfolders(event.target.checked)} />Include items in subfolders</label>}
          {error && <p role="alert" className="form-error">{error}</p>}
          {loading && <p aria-live="polite">Loading items…</p>}
          {!loading && !groups.length && <p className="item-picker__empty">{query.trim() ? 'No items match.' : folderId ? 'No items in this folder.' : 'Choose a folder or search.'}</p>}
          {!loading && groups.map((group) => {
            const choosable = group.items.filter((item) => !existingIds.has(item.id))
            const allOn = choosable.length > 0 && choosable.every((item) => picked.has(item.id))
            return <fieldset key={group.label}>
              <legend><label><input type="checkbox" checked={allOn} disabled={!choosable.length} onChange={(event) => choosable.forEach((item) => toggle(item, event.target.checked))} />{group.label} <small>({group.items.length})</small></label></legend>
              {group.items.map((item) => {
                const already = existingIds.has(item.id)
                return <label key={item.id} className="item-picker__item"><input type="checkbox" checked={already || picked.has(item.id)} disabled={already} onChange={(event) => toggle(item, event.target.checked)} />{item.name}{already && <small> · already under this card</small>}</label>
              })}
            </fieldset>
          })}
        </section>
      </div>
      <footer><span>{picked.size ? `${picked.size} selected` : 'Nothing selected yet'}</span><button type="button" onClick={onClose}>Cancel</button><button className="primary-button" disabled={!picked.size}>Add {picked.size || ''} item{picked.size === 1 ? '' : 's'}</button></footer>
    </form>
  </div>
}
