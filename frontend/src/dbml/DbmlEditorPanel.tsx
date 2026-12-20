import { lazy, Suspense, useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import { useStore } from '@nanostores/react'
import type { CanvasNode } from '../types'
import type { CanvasStore } from '../canvas/engine/store'
import { shouldAutoFocusModalInput } from '../modalInputFocus'
import { buildDbmlCanvasGraph, dbmlTableGroupNodes, dbmlTableNodes } from './canvas'
import { appendDbmlColumn, appendDbmlTable, createDbmlTableGroup, DBML_EXPORT_DIALECTS, dbmlDiffChangeCount, dbmlVersionRows, diffDbmlSchemas, dissolveDbmlTableGroup, downloadText, exportDbml, parseDbml, removeDbmlColumn, removeDbmlTable, setDbmlTableGovernance, setDbmlTableGroup, suggestDbmlTableRenames, updateDbmlTableGroup, type DbmlExampleRow, type DbmlRenameSuggestion, type DbmlSchema, type DbmlSchemaDiff, type DbmlTable, type DbmlTableGroup, type DbmlTableGroupInput, type DbmlVersion } from './domain'
import { appendDbmlTab, deleteDbmlTab, diagnosticsByDbmlTab, moveDbmlTab, parseDbmlTabs, renameDbmlTab, serializeDbmlTabs, splitDbmlTabBySelection, updateDbmlTabContent, type DbmlSourceDiagnostic, type DbmlTab } from './tabs'
import { DbmlImportDialog } from './DbmlImportDialog'
import { DbmlInstancesView } from './DbmlInstancesView'
import { DbmlTableGroupDialog } from './DbmlTableGroupDialog'
import type { DbmlMonacoEditorHandle } from './DbmlMonacoEditor'
import { PanePinButton, PaneResizeHandle } from '../PaneResizeHandle'
import { api } from '../api'
import { atomicDbmlPatch } from './atomicPatch'
import { DbmlSchemaBrowser } from './DbmlSchemaBrowser'
import { DbmlSharedStructureDialog } from './DbmlSharedStructureDialog'
import { checkedSharedStructureRequest, contractForTable, sharedStructureNodeStatuses, type SharedStructureAudit, type SharedStructureReview } from './sharedStructure'
import { sharedStructureApi } from './sharedStructureApi'
import { DbmlMetadataView, DbmlGovernanceDialog, DbmlMetadataChanges } from './DbmlMetadataView'
import './DbmlGovernance.css'
import './DbmlExampleMapping.css'
import './DbmlSharedStructureDialog.css'

interface Props {
  store: CanvasStore
  projectId: string
  databaseId: string
  canEdit: boolean
  initialTableId?: string
  selectedCanvasNodeId?: string
  initialSourceNodeId?: string
  initialView?: 'editor' | 'schema' | 'metadata' | 'instances'
  navigationKey?: number
  pinned: boolean
  width: number
  onClose: () => void
  onPinnedChange: (pinned: boolean) => void
  onWidthChange: (width: number) => void
  onWidthCommit: (width: number) => void
  onDirtyChange?: (dirty: boolean) => void
  onRevealCanvasNode?: (nodeId: string) => void
  onActiveSourceTabChange?: (tabId: string) => void
  onRefreshBoard: () => Promise<void>
}

type PanelTab = 'editor' | 'schema' | 'metadata' | 'instances' | 'versions'
type DbmlCommitInput = { title: string; description: string; changeReason: string }

const LazyDbmlMonacoEditor = lazy(() => import('./DbmlMonacoEditor').then((module) => ({ default: module.DbmlMonacoEditor })))

const fileSafe = (value: string) => value.trim().replace(/[^A-Za-z0-9_.-]+/g, '_') || 'database'

function sourceOffsetAtPosition(text: string, lineNumber: number, column: number) {
  const lines = text.split('\n')
  let offset = 0
  for (let index = 0; index < Math.max(0, Math.min(lines.length - 1, lineNumber - 1)); index += 1) offset += lines[index].length + 1
  return offset + Math.max(0, Math.min((lines[lineNumber - 1] || '').length, column - 1))
}

function sourcePositionAtOffset(text: string, offset: number) {
  const before = text.slice(0, Math.max(0, offset))
  const lines = before.split('\n')
  return { lineNumber: lines.length, column: (lines[lines.length - 1]?.length || 0) + 1 }
}

export function DbmlEditorPanel({ store, projectId, databaseId, canEdit, initialTableId, selectedCanvasNodeId, initialSourceNodeId, initialView, navigationKey = 0, pinned, width, onClose, onPinnedChange, onWidthChange, onWidthCommit, onDirtyChange, onRevealCanvasNode, onActiveSourceTabChange, onRefreshBoard }: Props) {
  useStore(store.$revision)
  const database = store.doc.board.nodes[databaseId]
  const appliedContent = String(database?.payload.dbmlAppliedContent || database?.payload.dbmlContent || '')
  const [draft, setDraft] = useState(appliedContent)
  const [tab, setTab] = useState<PanelTab>(initialView || (initialTableId && !initialSourceNodeId ? 'instances' : 'editor'))
  const [contextTableId, setContextTableId] = useState(initialTableId || '')
  const [schema, setSchema] = useState<DbmlSchema | null>(null)
  const [schemaContent, setSchemaContent] = useState('')
  const [message, setMessage] = useState<{ tone: 'success' | 'error' | 'info'; text: string } | null>(null)
  const [liveError, setLiveError] = useState('')
  const [liveDiagnostics, setLiveDiagnostics] = useState<DbmlSourceDiagnostic[]>([])
  const [sourceTabId, setSourceTabId] = useState('main')
  const [sourceTabDialog, setSourceTabDialog] = useState<{ mode: 'new' | 'split' | 'rename'; tabId?: string } | null>(null)
  const [renamingSourceTabId, setRenamingSourceTabId] = useState('')
  const [sourceTabRenameValue, setSourceTabRenameValue] = useState('')
  const [deleteSourceTabId, setDeleteSourceTabId] = useState('')
  const [groupDialog, setGroupDialog] = useState<{ group?: DbmlTableGroup; initialTableNames?: string[]; insertionOffset?: number } | null>(null)
  const [governanceTable, setGovernanceTable] = useState<DbmlTable | null>(null)
  const [pendingGroupRenames, setPendingGroupRenames] = useState<Record<string, string>>({})
  const sourceEditorRef = useRef<DbmlMonacoEditorHandle>(null)
  const [pendingSourceOffset, setPendingSourceOffset] = useState<number | null>(null)
  const revealedInitialSourceRef = useRef('')
  const openedMetadataRef = useRef('')
  const [working, setWorking] = useState(false)
  const [maximised, setMaximised] = useState(false)
  const [importOpen, setImportOpen] = useState(false)
  const [commitOpen, setCommitOpen] = useState(false)
  const [applyPreview, setApplyPreview] = useState<{ content: string; schema: DbmlSchema; diff: DbmlSchemaDiff; suggestions: DbmlRenameSuggestion[] } | null>(null)
  const [sharedAudit, setSharedAudit] = useState<SharedStructureAudit | null>(null)
  const [sharedTable, setSharedTable] = useState<{ id: string; name: string } | null>(null)
  const [sharedApply, setSharedApply] = useState<{ contractId: string; request: unknown; review: SharedStructureReview } | null>(null)
  const [selectedVersionId, setSelectedVersionId] = useState('')
  const [selectedVersionLoading, setSelectedVersionLoading] = useState(false)
  const [versions, setVersions] = useState<DbmlVersion[]>(() => dbmlVersionRows(database?.payload.dbmlVersions))
  const [versionsError, setVersionsError] = useState('')
  const [selectedVersionDiff, setSelectedVersionDiff] = useState<DbmlSchemaDiff | null>(null)
  const currentExamples = Object.fromEntries(dbmlTableNodes(store.doc.board, databaseId)
    .sort((left, right) => String(left.payload.dbmlQualifiedName).localeCompare(String(right.payload.dbmlQualifiedName)))
    .flatMap((node): Array<[string, DbmlExampleRow[]]> => {
      const rows = Array.isArray(node.payload.dbmlExampleRows) ? node.payload.dbmlExampleRows as DbmlExampleRow[] : []
      return rows.length ? [[String(node.payload.dbmlQualifiedName), rows]] : []
    }))
  const selectedVersion = versions.find((version) => version.id === selectedVersionId) || versions[0]
  const parsedSourceTabs = useMemo(() => parseDbmlTabs(draft), [draft])
  const sourceTab = parsedSourceTabs.tabs.find((candidate) => candidate.id === sourceTabId) || parsedSourceTabs.tabs[0]
  const diagnosticsByTab = useMemo(() => diagnosticsByDbmlTab(parsedSourceTabs.tabs, liveDiagnostics), [liveDiagnostics, parsedSourceTabs.tabs])
  const dirty = draft !== appliedContent
  const uncommitted = appliedContent !== (versions[0]?.content || '') || JSON.stringify(currentExamples) !== JSON.stringify(versions[0]?.examples || {})

  useEffect(() => {
    setDraft(appliedContent)
    setSourceTabId(parseDbmlTabs(appliedContent).tabs[0].id)
    setPendingGroupRenames({})
    setSchema(null)
    setSchemaContent('')
    setGovernanceTable(null)
  }, [databaseId, appliedContent])

  useEffect(() => {
    let cancelled = false
    void sharedStructureApi.audit(projectId).then((value) => { if (!cancelled) setSharedAudit(value) }).catch(() => { if (!cancelled) setSharedAudit(null) })
    return () => { cancelled = true }
  }, [projectId])

  const refreshSharedAudit = async () => {
    const value = await sharedStructureApi.audit(projectId)
    setSharedAudit(value)
    store.actions.setDbmlContractStatuses(sharedStructureNodeStatuses(value, Object.values(store.doc.board.nodes)))
    return value
  }

  const refreshVersions = async () => {
    if (!database?.model_object_id) return
    try {
      setVersions(dbmlVersionRows(await api.dbmlVersions(projectId, database.model_object_id)))
      setVersionsError('')
    } catch (reason) {
      setVersionsError((reason as Error).message)
    }
  }

  useEffect(() => {
    if (sharedAudit) store.actions.setDbmlContractStatuses(sharedStructureNodeStatuses(sharedAudit, Object.values(store.doc.board.nodes)))
  }, [databaseId, sharedAudit, store])

  useEffect(() => {
    onDirtyChange?.(dirty)
    return () => onDirtyChange?.(false)
  }, [dirty, onDirtyChange])

  useEffect(() => onActiveSourceTabChange?.(sourceTab.id), [onActiveSourceTabChange, sourceTab.id])

  useEffect(() => setMessage(null), [databaseId])

  useEffect(() => {
    if (!maximised) return
    const restoreOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !document.querySelector('[aria-modal="true"]')) setMaximised(false)
    }
    window.addEventListener('keydown', restoreOnEscape)
    return () => window.removeEventListener('keydown', restoreOnEscape)
  }, [maximised])

  useEffect(() => {
    let cancelled = false
    const cached = dbmlVersionRows(database?.payload.dbmlVersions)
    setVersions(cached)
    setVersionsError('')
    const databaseModelObjectId = database?.model_object_id
    if (!databaseModelObjectId) return () => { cancelled = true }
    void api.dbmlVersions(projectId, databaseModelObjectId).then((rows) => {
      if (!cancelled) setVersions(dbmlVersionRows(rows))
    }).catch((reason: Error) => {
      if (!cancelled) setVersionsError(reason.message)
    })
    return () => { cancelled = true }
  }, [databaseId, database?.model_object_id, projectId])

  useEffect(() => {
    let cancelled = false
    const timer = window.setTimeout(() => {
      void parseDbml(draft).then((parsed) => {
        if (cancelled) return
        setSchema(parsed)
        setSchemaContent(draft)
        setLiveError('')
        setLiveDiagnostics([])
      }).catch((reason: Error & { diags?: Array<{ message: string; location?: { start?: { line?: number; column?: number } } }> }) => {
        if (cancelled) return
        const diagnostics = (reason.diags || []).map((diagnostic) => ({
          message: diagnostic.message,
          startLineNumber: diagnostic.location?.start?.line || 1,
          startColumn: diagnostic.location?.start?.column || 1,
        }))
        setLiveError(reason.message)
        setLiveDiagnostics(diagnostics)
        const targetTab = diagnosticsByDbmlTab(parseDbmlTabs(draft).tabs, diagnostics).keys().next().value
        if (targetTab) setSourceTabId(targetTab)
      })
    }, 350)
    return () => { cancelled = true; window.clearTimeout(timer) }
  }, [draft])

  useEffect(() => {
    setContextTableId(initialTableId || '')
  }, [databaseId, initialTableId])

  useEffect(() => {
    if (!selectedCanvasNodeId) return
    const node = store.doc.board.nodes[selectedCanvasNodeId]
    if (node?.node_type === 'dbmlTable' && node.payload.dbmlDatabaseId === databaseId) setContextTableId(selectedCanvasNodeId)
  }, [databaseId, selectedCanvasNodeId, store.doc.board.nodes])

  useEffect(() => {
    setTab(initialView || (initialTableId && !initialSourceNodeId ? 'instances' : 'editor'))
  }, [databaseId, initialSourceNodeId, initialView, navigationKey])

  useEffect(() => {
    const key = initialView === 'metadata' && initialTableId ? `${databaseId}:${initialTableId}:${navigationKey}` : ''
    if (!key) { openedMetadataRef.current = ''; return }
    if (!schema || schemaContent !== draft || openedMetadataRef.current === key) return
    const name = String(store.doc.board.nodes[initialTableId!]?.payload.dbmlQualifiedName || '')
    const table = schema.tables.find((candidate) => candidate.qualifiedName === name)
    if (table) { openedMetadataRef.current = key; setTab('metadata'); setGovernanceTable(table) }
  }, [databaseId, initialTableId, initialView, navigationKey, schema, schemaContent, draft, store])

  useEffect(() => {
    const key = `${databaseId}:${initialSourceNodeId || ''}`
    if (!initialSourceNodeId || !schema || revealedInitialSourceRef.current === key) return
    const node = store.doc.board.nodes[initialSourceNodeId]
    const qualifiedName = String(node?.payload.dbmlQualifiedName || '')
    const sourceObject = node?.node_type === 'dbmlTableGroup'
      ? schema.tableGroups.find((group) => group.qualifiedName === qualifiedName)
      : schema.tables.find((table) => table.qualifiedName === qualifiedName)
    if (!sourceObject?.sourceRange) return
    revealedInitialSourceRef.current = key
    const targetTab = parsedSourceTabs.tabs.find((candidate) => sourceObject.sourceRange!.start >= candidate.sourceStart && sourceObject.sourceRange!.start <= candidate.sourceEnd)
    if (!targetTab) return
    setSourceTabId(targetTab.id)
    setPendingSourceOffset(sourceObject.sourceRange.start)
    setTab('editor')
  }, [databaseId, initialSourceNodeId, parsedSourceTabs.tabs, schema, store.doc.board.nodes])

  useEffect(() => {
    if (tab !== 'editor' || !contextTableId || !schema) return
    const node = store.doc.board.nodes[contextTableId]
    if (node?.node_type !== 'dbmlTable') return
    const qualifiedName = String(node.payload.dbmlQualifiedName || '')
    const table = schema.tables.find((candidate) => candidate.qualifiedName === qualifiedName)
    if (!table?.sourceRange) return
    const targetTab = parsedSourceTabs.tabs.find((candidate) => table.sourceRange!.start >= candidate.sourceStart && table.sourceRange!.start <= candidate.sourceEnd)
    if (!targetTab) return
    setSourceTabId(targetTab.id)
    setPendingSourceOffset(table.sourceRange.start)
  }, [contextTableId, parsedSourceTabs.tabs, schema, store.doc.board.nodes, tab])

  useEffect(() => {
    if (pendingSourceOffset == null || pendingSourceOffset < sourceTab.sourceStart || pendingSourceOffset > sourceTab.sourceEnd) return
    const position = sourcePositionAtOffset(sourceTab.content, pendingSourceOffset - sourceTab.sourceStart)
    const timer = window.setTimeout(() => {
      if (!sourceEditorRef.current) return
      sourceEditorRef.current.reveal(position.lineNumber, position.column)
      setPendingSourceOffset(null)
    }, 0)
    return () => window.clearTimeout(timer)
  }, [pendingSourceOffset, sourceTab])

  useEffect(() => {
    if (versions.length && !versions.some((version) => version.id === selectedVersionId)) setSelectedVersionId(versions[0].id)
  }, [selectedVersionId, versions])

  useEffect(() => {
    let cancelled = false
    if (!selectedVersion) { setSelectedVersionDiff(null); return () => { cancelled = true } }
    if (!selectedVersion.contentLoaded && selectedVersion.content === undefined && database?.model_object_id) {
      setSelectedVersionLoading(true)
      void api.dbmlVersion(projectId, database.model_object_id, selectedVersion.id).then((loaded) => {
        if (cancelled) return
        setVersions((current) => current.map((item) => item.id === loaded.id ? loaded : item))
        setVersionsError('')
      }).catch((reason: Error) => {
        if (!cancelled) setVersionsError(reason.message)
      }).finally(() => {
        if (!cancelled) setSelectedVersionLoading(false)
      })
      return () => { cancelled = true }
    }
    setSelectedVersionLoading(false)
    if (selectedVersion.content === undefined) { setSelectedVersionDiff(null); return () => { cancelled = true } }
    void Promise.all([
      selectedVersion.schemaSnapshot ? Promise.resolve(selectedVersion.schemaSnapshot) : parseDbml(selectedVersion.content),
      parseDbml(appliedContent),
    ]).then(([before, after]) => { if (!cancelled) setSelectedVersionDiff(diffDbmlSchemas(before, after)) })
      .catch(() => { if (!cancelled) setSelectedVersionDiff(null) })
    return () => { cancelled = true }
  }, [selectedVersion?.id, selectedVersion?.content, selectedVersion?.contentLoaded, appliedContent, database?.model_object_id, projectId])

  useEffect(() => {
    if (tab !== 'versions' || !selectedVersionDiff) {
      store.actions.setDbmlDiffStatuses({})
      return
    }
    const statusByName = new Map<string, 'added' | 'changed'>([
      ...selectedVersionDiff.addedTables.map((change) => [change.qualifiedName, 'added'] as const),
      ...selectedVersionDiff.changedTables.map((change) => [change.qualifiedName, 'changed'] as const),
    ])
    store.actions.setDbmlDiffStatuses(Object.fromEntries(dbmlTableNodes(store.doc.board, databaseId)
      .flatMap((node) => {
        const status = statusByName.get(String(node.payload.dbmlQualifiedName))
        return status ? [[node.id, status]] : []
      })))
    return () => store.actions.setDbmlDiffStatuses({})
  }, [databaseId, selectedVersionDiff, store, tab])

  if (!database || database.node_type !== 'dbmlDatabase') return null

  const writeSourceTabs = (tabs: ReturnType<typeof parseDbmlTabs>['tabs'], nextActiveId = sourceTab.id) => {
    setDraft(serializeDbmlTabs(tabs))
    setSourceTabId(nextActiveId)
    setMessage(null)
  }

  const beginSourceTabRename = (source: DbmlTab) => {
    setRenamingSourceTabId(source.id)
    setSourceTabRenameValue(source.name)
  }

  const commitSourceTabRename = () => {
    if (!renamingSourceTabId) return
    const next = renameDbmlTab(parsedSourceTabs.tabs, renamingSourceTabId, sourceTabRenameValue)
    if (!next) {
      setMessage({ tone: 'error', text: 'Use a unique, non-empty tab name.' })
      return
    }
    writeSourceTabs(next, renamingSourceTabId)
    setRenamingSourceTabId('')
  }

  const applyContent = async (content: string, notice = 'Schema applied to the canvas.', examples?: Record<string, DbmlExampleRow[]>, tableRenames: Record<string, string> = {}, exampleOverrides?: Record<string, DbmlExampleRow[]>) => {
    setWorking(true)
    setMessage(null)
    try {
      const parsed = await parseDbml(content)
      const graph = buildDbmlCanvasGraph({ board: store.doc.board, database, schema: parsed, content, tableRenames, groupRenames: pendingGroupRenames })
      if (examples) graph.nodes.filter((node) => node.node_type === 'dbmlTable').forEach((node) => { node.payload.dbmlExampleRows = examples[String(node.payload.dbmlQualifiedName)] || [] })
      if (exampleOverrides) graph.nodes.filter((node) => node.node_type === 'dbmlTable').forEach((node) => {
        const replacement = exampleOverrides[String(node.payload.dbmlQualifiedName)]
        if (replacement) node.payload.dbmlExampleRows = replacement
      })
      const prior = await parseDbml(appliedContent)
      const changes = diffDbmlSchemas(prior, parsed)
      const touchedNames = new Set([...changes.changedTables, ...changes.removedTables].map((change) => change.qualifiedName))
      const touchedSources = (sharedAudit?.contracts || []).filter((contract) => {
        if (contract.source.databaseId !== database.model_object_id) return false
        return touchedNames.has(contract.source.name || '') || Object.entries(tableRenames).some(([, previous]) => previous === contract.source.name)
      })
      if (touchedSources.length > 1) throw new Error('Apply changes to one shared structure source table at a time.')
      if (touchedSources.length === 1) {
        if (!database.model_object_id) throw new Error('This database needs a saved model identity before updating shared structure.')
        const contract = touchedSources[0]
        const patch = atomicDbmlPatch(parsed, {
          databaseNodeId: database.id, boardRevision: store.doc.board.revision,
          databaseRevision: database.revision, tableRenames, examples,
          exampleOverrides, sourceContent: content,
        })
        const request = { expected_contract_revision: contract.revision, source_patch: patch }
        const review = await sharedStructureApi.preview(projectId, contract.contractId, request)
        setSharedApply({ contractId: contract.contractId, request: checkedSharedStructureRequest(request, review), review })
        return false
      }
      const databaseBytes = new TextEncoder().encode(JSON.stringify(graph.databasePatch)).byteLength
      if (databaseBytes >= 128 * 1024) {
        if (!database.model_object_id) throw new Error('This database needs a saved model identity before an atomic schema update.')
        const groupObjectIds = Object.fromEntries(dbmlTableGroupNodes(store.doc.board, databaseId).flatMap((node) => {
          if (!node.model_object_id) return []
          const qualifiedName = String(node.payload.dbmlQualifiedName || '')
          const renamed = Object.entries(pendingGroupRenames).find(([, oldName]) => oldName === qualifiedName)?.[0]
          return [[renamed || qualifiedName, node.model_object_id]]
        }))
        await api.applyAtomicDbmlPatch(projectId, database.model_object_id, atomicDbmlPatch(parsed, {
          databaseNodeId: database.id,
          boardRevision: store.doc.board.revision,
          databaseRevision: database.revision,
          tableRenames,
          groupObjectIds,
          examples,
          exampleOverrides,
          sourceContent: content,
        }))
        await onRefreshBoard()
        // The server owns the large semantic transaction, but the browser owns
        // the richer layout modes and per-view manual anchors. Reconcile the
        // refreshed graph through the same path as a normal-sized DBML apply so
        // large schemas cannot fall back to the server's generic placement.
        const refreshedDatabase = store.doc.board.nodes[database.id]
        if (refreshedDatabase?.node_type === 'dbmlDatabase') {
          const refreshedGraph = buildDbmlCanvasGraph({
            board: store.doc.board,
            database: refreshedDatabase,
            schema: parsed,
            content,
            tableRenames,
            groupRenames: pendingGroupRenames,
          })
          store.actions.replaceDbmlGraph(refreshedDatabase.id, refreshedGraph.databasePatch, refreshedGraph.nodes, refreshedGraph.edges)
        }
        await refreshVersions()
        await refreshSharedAudit().catch(() => undefined)
        setSchema(parsed)
        setDraft(content)
        setPendingGroupRenames({})
        setMessage({ tone: 'success', text: notice })
        return true
      }
      store.actions.replaceDbmlGraph(database.id, graph.databasePatch, graph.nodes, graph.edges)
      window.setTimeout(() => { void sharedStructureApi.audit(projectId).then((value) => store.actions.setDbmlContractStatuses(sharedStructureNodeStatuses(value, Object.values(store.doc.board.nodes)))).catch(() => undefined) }, 1200)
      setSchema(parsed)
      setDraft(content)
      setPendingGroupRenames({})
      setMessage({ tone: 'success', text: notice })
      return true
    } catch (reason) {
      setMessage({ tone: 'error', text: (reason as Error).message })
      return false
    } finally { setWorking(false) }
  }

  const previewApply = async () => {
    setWorking(true)
    setMessage(null)
    try {
      const [before, after] = await Promise.all([parseDbml(appliedContent), parseDbml(draft)])
      const diff = diffDbmlSchemas(before, after)
      if (!dbmlDiffChangeCount(diff)) {
        if (draft !== appliedContent) await applyContent(draft, 'DBML source organization applied to the canvas.')
        else {
          setSchema(after)
          setMessage({ tone: 'info', text: 'No semantic schema changes to apply.' })
        }
        return
      }
      setApplyPreview({ content: draft, schema: after, diff, suggestions: suggestDbmlTableRenames(diff) })
    } catch (reason) {
      setMessage({ tone: 'error', text: (reason as Error).message })
    } finally { setWorking(false) }
  }

  const applySharedStructure = async () => {
    if (!sharedApply) return
    setWorking(true)
    setMessage(null)
    try {
      await sharedStructureApi.apply(projectId, sharedApply.contractId, sharedApply.request)
      await onRefreshBoard()
      await refreshVersions()
      await refreshSharedAudit().catch(() => undefined)
      setSharedApply(null)
      setPendingGroupRenames({})
      setMessage({ tone: 'success', text: 'Schema and linked tables applied.' })
    } catch (reason) {
      setMessage({ tone: 'error', text: (reason as Error).message })
      setSharedApply(null)
    } finally { setWorking(false) }
  }

  const validate = async () => {
    setWorking(true)
    setMessage(null)
    try {
      const parsed = await parseDbml(draft)
      setSchema(parsed)
      setMessage({ tone: 'success', text: `Valid DBML · ${parsed.tables.length} table${parsed.tables.length === 1 ? '' : 's'} · ${parsed.relationships.length} relationship${parsed.relationships.length === 1 ? '' : 's'}` })
    } catch (reason) { setMessage({ tone: 'error', text: (reason as Error).message }) }
    finally { setWorking(false) }
  }

  const exportSchema = async (dialect: string, extension: string) => {
    setWorking(true)
    setMessage(null)
    try {
      const content = await exportDbml(draft, dialect)
      downloadText(`${fileSafe(database.label.text || 'database')}.${extension}`, content)
      setMessage({ tone: 'success', text: `${dialect === 'dbml' ? 'DBML' : 'SQL'} export downloaded.` })
    } catch (reason) { setMessage({ tone: 'error', text: (reason as Error).message }) }
    finally { setWorking(false) }
  }

  const restoreVersion = async (version: DbmlVersion) => {
    if (!canEdit || version.content === undefined) return
    if (await applyContent(version.content, `Restored ${version.label} to the editable draft.`, version.examples)) setTab('editor')
  }

  const saveTableGroup = async (input: DbmlTableGroupInput) => {
    if (!schema || !groupDialog) throw new Error('Fix DBML errors before editing table groups.')
    const existing = groupDialog.group
    const next = existing
      ? updateDbmlTableGroup(draft, schema, existing.qualifiedName, input)
      : createDbmlTableGroup(draft, schema, input, groupDialog.insertionOffset ?? draft.length)
    if (existing && input.name !== existing.name) {
      setPendingGroupRenames((current) => ({ ...current, [`${existing.schemaName}.${input.name}`]: existing.qualifiedName }))
    }
    setDraft(next)
    setGroupDialog(null)
    setTab('editor')
    setMessage({ tone: 'info', text: `${existing ? 'Updated' : 'Created'} ${input.name} in the draft. Review and apply the schema.` })
  }

  const openGroupForActiveSourceTab = () => {
    if (!schema) return
    const tableNames = schema.tables.filter((table) => table.sourceRange && table.sourceRange.start >= sourceTab.sourceStart && table.sourceRange.end <= sourceTab.sourceEnd).map((table) => table.qualifiedName)
    setGroupDialog({ initialTableNames: tableNames, insertionOffset: sourceTab.sourceEnd })
  }

  const revealCanvasObjectAt = (lineNumber: number, column: number) => {
    if (!schema) return
    const globalOffset = sourceTab.sourceStart + sourceOffsetAtPosition(sourceTab.content, lineNumber, column)
    const sourceObject = [...schema.tables, ...schema.tableGroups]
      .filter((candidate) => candidate.sourceRange && globalOffset >= candidate.sourceRange.start && globalOffset <= candidate.sourceRange.end)
      .sort((left, right) => (left.sourceRange!.end - left.sourceRange!.start) - (right.sourceRange!.end - right.sourceRange!.start))[0]
    if (!sourceObject) {
      setMessage({ tone: 'info', text: 'Place the cursor inside a Table or TableGroup definition to reveal it.' })
      return
    }
    const canvasNode = [...dbmlTableNodes(store.doc.board, databaseId), ...dbmlTableGroupNodes(store.doc.board, databaseId)]
      .find((node) => node.payload.dbmlQualifiedName === sourceObject.qualifiedName)
    if (!canvasNode) {
      setMessage({ tone: 'info', text: `${sourceObject.qualifiedName} is not on the applied canvas yet.` })
      return
    }
    onRevealCanvasNode?.(canvasNode.id)
    setMessage({ tone: 'success', text: `Revealed ${sourceObject.qualifiedName} on the canvas.` })
  }

  const showSource = (object: DbmlTable | DbmlTableGroup) => {
    if (!object.sourceRange) return
    const target = parsedSourceTabs.tabs.find((candidate) => object.sourceRange!.start >= candidate.sourceStart && object.sourceRange!.start <= candidate.sourceEnd)
    if (target) { setSourceTabId(target.id); setPendingSourceOffset(object.sourceRange.start); setTab('editor') }
  }
  const tableNode = (table: DbmlTable) => dbmlTableNodes(store.doc.board, database.id).find((node) => node.payload.dbmlQualifiedName === table.qualifiedName)
  const showTableOnCanvas = (table: DbmlTable) => {
    const node = tableNode(table)
    if (node) onRevealCanvasNode?.(node.id)
    else setMessage({ tone: 'info', text: 'This table is only in your draft. Review and apply it to add it to the canvas.' })
  }
  const editSchema = (change: () => string) => {
    try { setDraft(change()); setTab('editor'); setMessage({ tone: 'info', text: 'Changes added to your draft. Review and apply them to update the canvas.' }) }
    catch (reason) { setMessage({ tone: 'error', text: (reason as Error).message }) }
  }

  return <aside className={`dbml-editor-panel ${maximised ? 'dbml-editor-panel--maximised' : ''}`} aria-label="DBML editor" data-testid="dbml-editor-panel" style={{ width }}>
    {!maximised && <PaneResizeHandle edge="left" label="DBML pane" width={width} defaultWidth={700} minWidth={420} maxWidth={2400} onResize={onWidthChange} onResizeEnd={onWidthCommit} />}
    <header className="dbml-editor-panel__header">
      <div><span>Database design</span><h2>{database.label.text || 'Database'}</h2><small>Explore your tables and the data they describe</small></div>
      <div className="pane-header-actions"><PanePinButton pinned={pinned} label="DBML pane" onChange={onPinnedChange} /><button type="button" className="dbml-editor-panel__maximise" aria-label={maximised ? 'Restore DBML editor' : 'Maximise DBML editor'} aria-pressed={maximised} data-tooltip={maximised ? 'Restore pane' : 'Maximise editor'} onClick={() => setMaximised((current) => !current)}><svg viewBox="0 0 24 24" aria-hidden="true">{maximised ? <path d="M9 4v5H4M15 20v-5h5M4 9l6-6M20 15l-6 6" /> : <path d="M9 4H4v5M15 20h5v-5M4 4l6 6M20 20l-6-6" />}</svg></button><button type="button" aria-label="Close DBML editor" onClick={onClose}>×</button></div>
    </header>
    <nav className="dbml-editor-panel__tabs" aria-label="DBML views">
      {(['editor', 'schema', 'metadata', 'instances', 'versions'] as PanelTab[]).map((value) => <button key={value} type="button" className={tab === value ? 'active' : ''} onClick={() => setTab(value)}>{value === 'versions' ? `Versions${uncommitted ? ' •' : ''}` : value === 'metadata' ? 'Table metadata' : value[0].toUpperCase() + value.slice(1)}</button>)}
    </nav>

    <label className="dbml-editor-panel__view-select">View<select aria-label="DBML view" value={tab} onChange={(event) => setTab(event.target.value as PanelTab)}><option value="editor">Editor</option><option value="schema">Schema</option><option value="metadata">Table metadata</option><option value="instances">Instances</option><option value="versions">Versions</option></select></label>

    {tab === 'editor' && <div className="dbml-editor-panel__editor">
      <div className="dbml-editor-panel__toolbar">
        <button type="button" disabled={working} onClick={() => void validate()}>Validate</button>
        <button type="button" disabled={!canEdit} onClick={() => setImportOpen(true)}>Import DDL</button>
        <label>Export<select aria-label="DBML export format" defaultValue="" disabled={working} onChange={(event) => {
          const option = DBML_EXPORT_DIALECTS.find((candidate) => candidate.value === event.target.value)
          if (option) void exportSchema(option.value, option.extension)
          event.target.value = ''
        }}><option value="" disabled>Choose…</option>{DBML_EXPORT_DIALECTS.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}</select></label>
        <span className={dirty ? 'dirty' : ''}>{dirty ? 'Unapplied edits' : 'Canvas synced'}</span>
      </div>
      <div className="dbml-source-tabs" role="tablist" aria-label="DBML source files">
        <div className="dbml-source-tabs__list">{parsedSourceTabs.tabs.map((source) => <div key={source.id} className={`dbml-source-tab ${source.id === sourceTab.id ? 'active' : ''}`} draggable={canEdit && parsedSourceTabs.tabs.length > 1} onDragStart={(event) => event.dataTransfer.setData('text/dbml-tab-id', source.id)} onDragOver={(event) => event.preventDefault()} onDrop={(event) => {
          const draggedId = event.dataTransfer.getData('text/dbml-tab-id')
          const fromIndex = parsedSourceTabs.tabs.findIndex((candidate) => candidate.id === draggedId)
          const targetIndex = parsedSourceTabs.tabs.findIndex((candidate) => candidate.id === source.id)
          if (fromIndex < 0 || targetIndex < 0 || fromIndex === targetIndex) return
          let next = parsedSourceTabs.tabs
          const direction = fromIndex < targetIndex ? 1 : -1
          for (let index = fromIndex; index !== targetIndex; index += direction) next = moveDbmlTab(next, draggedId, direction)
          writeSourceTabs(next, draggedId)
        }}>
          {renamingSourceTabId === source.id ? <input className="dbml-source-tab__rename" aria-label={`Rename ${source.name} source tab`} autoFocus value={sourceTabRenameValue} onChange={(event) => setSourceTabRenameValue(event.target.value)} onBlur={commitSourceTabRename} onKeyDown={(event) => {
            if (event.key === 'Enter') { event.preventDefault(); commitSourceTabRename() }
            if (event.key === 'Escape') { event.preventDefault(); setRenamingSourceTabId('') }
          }} /> : <button type="button" role="tab" aria-selected={source.id === sourceTab.id} onClick={() => setSourceTabId(source.id)} onDoubleClick={() => canEdit && beginSourceTabRename(source)}>{source.name}{(diagnosticsByTab.get(source.id)?.length || 0) > 0 && <i title={`${diagnosticsByTab.get(source.id)!.length} error(s)`}>{diagnosticsByTab.get(source.id)!.length}</i>}</button>}
          {canEdit && renamingSourceTabId !== source.id && <button type="button" className="dbml-source-tab__menu" aria-label={`Rename ${source.name} source tab`} onClick={() => beginSourceTabRename(source)}>✎</button>}
        </div>)}</div>
        {canEdit && <button type="button" className="dbml-source-tabs__add" aria-label="New DBML source tab" onClick={() => setSourceTabDialog({ mode: 'new' })}>＋</button>}
      </div>
      {canEdit && <div className="dbml-source-actions">
        <button type="button" onClick={() => setSourceTabDialog({ mode: 'split', tabId: sourceTab.id })}>Selection to new tab</button>
        <button type="button" aria-label={`Move ${sourceTab.name} source tab left`} disabled={parsedSourceTabs.tabs.indexOf(sourceTab) === 0} onClick={() => writeSourceTabs(moveDbmlTab(parsedSourceTabs.tabs, sourceTab.id, -1))}>Move left</button>
        <button type="button" aria-label={`Move ${sourceTab.name} source tab right`} disabled={parsedSourceTabs.tabs.indexOf(sourceTab) === parsedSourceTabs.tabs.length - 1} onClick={() => writeSourceTabs(moveDbmlTab(parsedSourceTabs.tabs, sourceTab.id, 1))}>Move right</button>
        <button type="button" disabled={!schema || Boolean(liveError)} onClick={openGroupForActiveSourceTab}>Create table group from this tab…</button>
        <button type="button" disabled={!schema} title="Ctrl/⌘+F12" onClick={() => {
          const position = sourceEditorRef.current?.position()
          if (position) revealCanvasObjectAt(position.lineNumber, position.column)
        }}>Reveal on canvas</button>
        {parsedSourceTabs.tabs.length > 1 && <button type="button" onClick={() => setDeleteSourceTabId(sourceTab.id)}>Delete tab…</button>}
      </div>}
      <div className="dbml-code-editor">
        <Suspense fallback={<textarea aria-label="DBML source" value={sourceTab.content} readOnly={!canEdit} onChange={(event) => writeSourceTabs(updateDbmlTabContent(parsedSourceTabs.tabs, sourceTab.id, event.target.value))} spellCheck={false} />}>
          <LazyDbmlMonacoEditor ref={sourceEditorRef} value={sourceTab.content} readOnly={!canEdit} diagnostics={diagnosticsByTab.get(sourceTab.id) || []} onChange={(content) => writeSourceTabs(updateDbmlTabContent(parsedSourceTabs.tabs, sourceTab.id, content))} onRevealCanvasObject={revealCanvasObjectAt} onReady={() => {
            if (pendingSourceOffset == null || pendingSourceOffset < sourceTab.sourceStart || pendingSourceOffset > sourceTab.sourceEnd) return
            const position = sourcePositionAtOffset(sourceTab.content, pendingSourceOffset - sourceTab.sourceStart)
            sourceEditorRef.current?.reveal(position.lineNumber, position.column)
            setPendingSourceOffset(null)
          }} />
        </Suspense>
      </div>
      {liveError && <pre className="dbml-message dbml-message--error" role="alert" data-testid="dbml-live-diagnostic">{liveError}</pre>}
      {message && <pre className={`dbml-message dbml-message--${message.tone}`} role={message.tone === 'error' ? 'alert' : 'status'}>{message.text}</pre>}
      <footer><small>{canEdit ? 'Review changes before updating managed schema objects on the canvas.' : 'This database is read-only for your project role.'}</small><button type="button" className="primary-button" disabled={!canEdit || !dirty || working} onClick={() => void previewApply()} data-testid="dbml-apply-changes-btn">{working ? 'Working…' : 'Review & apply'}</button></footer>
    </div>}

    {(tab === 'schema' || tab === 'metadata') && <>
      {liveError ? <div className="dbml-schema-error" role="alert"><strong>Your DBML needs attention</strong><p>Fix the source before reviewing tables or changing their labels.</p><button type="button" onClick={() => setTab('editor')}>Go to editor</button><pre>{liveError}</pre></div> : !schema || schemaContent !== draft ? <div className="dbml-scroll-view"><p role="status">Reading your database…</p></div> : tab === 'schema' ? <DbmlSchemaBrowser
        schema={schema} canEdit={canEdit}
        focusedTableName={String(store.doc.board.nodes[contextTableId]?.payload.dbmlQualifiedName || '')}
        onNewGroup={() => setGroupDialog({})}
        onEditGroup={(group) => setGroupDialog({ group })}
        onDissolveGroup={(group) => { if (window.confirm(`Dissolve ${group.name}? Its tables will remain in the schema.`)) editSchema(() => dissolveDbmlTableGroup(draft, group)) }}
        onSource={showSource}
        onMetadata={(table) => { setTab('metadata'); setGovernanceTable(table) }}
        onSharedStructure={(table) => { const node = tableNode(table); if (!node?.model_object_id) { setMessage({ tone: 'info', text: 'Apply this table before creating a shared structure contract.' }); return } void refreshSharedAudit().then(() => setSharedTable({ id: node.model_object_id!, name: table.qualifiedName })).catch((reason: Error) => setMessage({ tone: 'error', text: reason.message })) }}
        sharedStructureStatus={(table) => { const node = tableNode(table); if (!node?.model_object_id) return ''; const contract = contractForTable(sharedAudit, node.model_object_id); if (!contract) return ''; if (contract.source.tableId === node.model_object_id) return 'Structure source'; const member = contract.members.find((item) => item.tableId === node.model_object_id); return member ? `${member.mode === 'enforced' ? 'Enforced' : 'Independent'}${member.status === 'drift' ? ' · drift' : ''}` : '' }}
        onCanvas={showTableOnCanvas}
        onExamples={(table) => { const node = tableNode(table); if (node) { setContextTableId(node.id); setTab('instances') } else showTableOnCanvas(table) }}
        onAddTable={(name) => editSchema(() => appendDbmlTable(draft, name))}
        onAddColumn={(table, name, dataType) => editSchema(() => appendDbmlColumn(draft, table, name, dataType))}
        onRemoveTable={(table) => editSchema(() => removeDbmlTable(draft, table))}
        onRemoveColumn={(table, name) => { const column = table.columns.find((candidate) => candidate.name === name); if (column) editSchema(() => removeDbmlColumn(draft, table, column)) }}
        onSetGroup={(table, group) => { if (schema) editSchema(() => setDbmlTableGroup(draft, schema, table.qualifiedName, group)) }}
      /> : <DbmlMetadataView schema={schema} canEdit={canEdit} focusedTableName={String(store.doc.board.nodes[contextTableId]?.payload.dbmlQualifiedName || '')} onOpen={setGovernanceTable} onSource={showSource} onCanvas={showTableOnCanvas} />}
      {message && <p className={`dbml-message dbml-message--${message.tone}`} role={message.tone === 'error' ? 'alert' : 'status'}>{message.text}</p>}
      <footer className="dbml-draft-bar"><div><strong>{dirty ? 'Unapplied draft' : 'Matches the canvas'}</strong><span>{dirty ? 'The canvas still shows your last applied version.' : canEdit ? 'Edits are saved to a draft for you to review.' : 'You have read-only access to this database.'}</span></div>{dirty && <button type="button" className="primary-button" disabled={!canEdit || working || Boolean(liveError)} onClick={() => void previewApply()} data-testid="dbml-apply-changes-btn">{working ? 'Working…' : 'Review & apply'}</button>}</footer>
    </>}

    {tab === 'instances' && <DbmlInstancesView store={store} projectId={projectId} databaseId={database.id} databaseModelObjectId={database.model_object_id} schema={schema} canEdit={canEdit} initialTableId={contextTableId} onImportLiveDbml={(content, report) => { setDraft(content); setSourceTabId(parseDbmlTabs(content).tabs[0].id); setMessage({ tone: 'info', text: `Imported ${report.table_count} live table${report.table_count === 1 ? '' : 's'} into the draft. Review and apply from the Editor tab when ready.` }) }} />}

    {tab === 'versions' && <div className="dbml-versions-view">
      <section className={`dbml-uncommitted ${uncommitted ? 'active' : ''}`}><div><span>Working schema</span><strong>{uncommitted ? 'Uncommitted schema changes' : 'Matches latest committed version'}</strong></div><button type="button" className="primary-button" disabled={!canEdit || !uncommitted || !database.model_object_id} onClick={() => setCommitOpen(true)} title={database.model_object_id ? '' : 'Wait for this database to finish syncing before committing.'}>Commit version</button></section>
      {versionsError && <p className="dbml-message dbml-message--error" role="alert">Version history could not be loaded: {versionsError}</p>}
      {!versions.length && <div className="dbml-versions-empty"><strong>No committed DBML versions yet</strong><span>Apply schema changes, then commit the first database-scoped version.</span></div>}
      {!!versions.length && <div className="dbml-versions-layout">
        <div className="dbml-version-list">{versions.map((version) => <button type="button" key={version.id} className={selectedVersion?.id === version.id ? 'active' : ''} onClick={() => setSelectedVersionId(version.id)}><i>{version.label}</i><span><strong>{version.title || `Database version ${version.sequence}`}</strong><small>{new Date(version.createdAt).toLocaleString()} · {version.createdBy}</small></span></button>)}</div>
        {selectedVersion && <section className="dbml-version-detail"><header><div><span>{selectedVersion.label}</span><h3>{selectedVersion.title || `Database version ${selectedVersion.sequence}`}</h3></div><button type="button" disabled={!canEdit || selectedVersion.content === undefined} onClick={() => void restoreVersion(selectedVersion)}>Restore</button></header><p>{selectedVersion.changeReason}</p>{selectedVersion.description && <pre>{selectedVersion.description}</pre>}{selectedVersionLoading && <p role="status">Loading this version…</p>}<dl><div><dt>Tables</dt><dd>{selectedVersion.tableCount}</dd></div><div><dt>Examples</dt><dd>{selectedVersion.contentLoaded ? Object.values(selectedVersion.examples || {}).reduce((sum, rows) => sum + rows.length, 0) : '—'}</dd></div><div><dt>Committed by</dt><dd>{selectedVersion.createdBy}</dd></div></dl>{selectedVersionDiff && <details open><summary>Compare with working schema · {dbmlDiffChangeCount(selectedVersionDiff)} changes</summary><dl><div><dt>Added tables</dt><dd>{selectedVersionDiff.addedTables.length}</dd></div><div><dt>Changed tables</dt><dd>{selectedVersionDiff.changedTables.length}</dd></div><div><dt>Removed tables</dt><dd>{selectedVersionDiff.removedTables.length}</dd></div></dl>{selectedVersionDiff.changedTables.map((change) => <p key={change.qualifiedName}><strong>{change.qualifiedName}</strong>: {change.changedFields.join(', ')}</p>)}</details>}{selectedVersion.content !== undefined && <details><summary>View DBML</summary><pre>{selectedVersion.content}</pre></details>}</section>}
      </div>}
    </div>}

    <DbmlImportDialog open={importOpen} currentContent={draft} initialDialect={String(database.payload.dbmlDialect || 'postgres')} onClose={() => setImportOpen(false)} onImport={(content) => { setDraft(content); setTab('editor'); setMessage({ tone: 'info', text: 'DDL converted. Review and apply the DBML to update the canvas.' }) }} />
    {sourceTabDialog && <DbmlSourceTabNameDialog mode={sourceTabDialog.mode} initialName={sourceTabDialog.mode === 'rename' ? parsedSourceTabs.tabs.find((candidate) => candidate.id === sourceTabDialog.tabId)?.name || '' : ''} onClose={() => setSourceTabDialog(null)} onSubmit={(name) => {
      if (sourceTabDialog.mode === 'new') {
        const next = appendDbmlTab(parsedSourceTabs.tabs, name)
        if (!next) throw new Error('Use a unique, non-empty tab name.')
        writeSourceTabs(next, next[next.length - 1].id)
      } else if (sourceTabDialog.mode === 'rename') {
        const next = renameDbmlTab(parsedSourceTabs.tabs, sourceTabDialog.tabId || sourceTab.id, name)
        if (!next) throw new Error('Use a unique, non-empty tab name.')
        writeSourceTabs(next, sourceTabDialog.tabId)
      } else {
        const selection = sourceEditorRef.current?.selection()
        if (!selection) throw new Error('Select some DBML in the editor first.')
        const next = splitDbmlTabBySelection(parsedSourceTabs.tabs, sourceTabDialog.tabId || sourceTab.id, selection, name)
        if (!next) throw new Error('Select some DBML and use a unique tab name.')
        writeSourceTabs(next, next[Math.min(next.length - 1, next.findIndex((candidate) => candidate.id === sourceTab.id) + 1)].id)
      }
      setSourceTabDialog(null)
    }} />}
    {deleteSourceTabId && <DbmlDeleteSourceTabDialog tabs={parsedSourceTabs.tabs} tabId={deleteSourceTabId} onClose={() => setDeleteSourceTabId('')} onDelete={(mode, targetTabId) => {
      const next = deleteDbmlTab(parsedSourceTabs.tabs, deleteSourceTabId, { mode, targetTabId })
      writeSourceTabs(next, targetTabId || next[0].id)
      setDeleteSourceTabId('')
    }} />}
    {groupDialog && schema && <DbmlTableGroupDialog key={groupDialog.group?.qualifiedName || `new:${groupDialog.insertionOffset || 'end'}`} group={groupDialog.group} tables={schema.tables} initialTableNames={groupDialog.initialTableNames} unavailableTableNames={new Set(schema.tableGroups.filter((group) => group.qualifiedName !== groupDialog.group?.qualifiedName).flatMap((group) => group.tableNames))} onClose={() => setGroupDialog(null)} onSave={saveTableGroup} />}
    {governanceTable && <DbmlGovernanceDialog key={governanceTable.qualifiedName} table={governanceTable} canEdit={canEdit} onClose={() => setGovernanceTable(null)} onSave={(governance) => {
      setDraft(setDbmlTableGovernance(draft, governanceTable, governance))
      setGovernanceTable(null)
      setTab('metadata')
      setMessage({ tone: 'info', text: `Labels for ${governanceTable.qualifiedName} saved to your draft.` })
    }} />}
    {commitOpen && <DbmlCommitDialog database={database} examples={currentExamples} schema={schema} versions={versions} onClose={() => setCommitOpen(false)} onCommit={async (input) => {
      if (!database.model_object_id || !schema) throw new Error('The database must be synced and valid before it can be committed.')
      const version = await api.createDbmlVersion(projectId, database.model_object_id, {
        title: input.title, description: input.description, change_reason: input.changeReason,
        content: appliedContent, schema_snapshot: schema, examples: currentExamples, table_count: schema.tables.length,
      })
      const nextVersions = dbmlVersionRows([version, ...versions])
      setVersions(nextVersions)
      setSelectedVersionId(version.id)
      setCommitOpen(false)
    }} />}
    {applyPreview && <DbmlApplyPreviewDialog preview={applyPreview} examples={currentExamples} onClose={() => setApplyPreview(null)} onApply={(tableRenames, exampleOverrides) => {
      const pending = applyPreview
      setApplyPreview(null)
      void applyContent(pending.content, 'Schema applied to the canvas.', undefined, tableRenames, exampleOverrides)
    }} />}
    {sharedTable && sharedAudit && <DbmlSharedStructureDialog projectId={projectId} tableId={sharedTable.id} tableName={sharedTable.name} canEdit={canEdit} audit={sharedAudit} onRefresh={refreshSharedAudit} onApplied={onRefreshBoard} onClose={() => setSharedTable(null)} />}
    {sharedApply && <div className="dialog-backdrop dbml-commit-backdrop"><section className="dbml-commit-dialog dbml-apply-preview" role="dialog" aria-modal="true" aria-label="Review shared structure update"><header><div><span>Shared structure</span><h2>Review changes to linked databases</h2></div><button type="button" aria-label="Close shared structure preview" onClick={() => setSharedApply(null)}>×</button></header><p>Source board revision {sharedApply.review.source.boardRevision}, database revision {sharedApply.review.source.databaseRevision}, contract revision {sharedApply.review.contractRevision}.</p>{sharedApply.review.members.map((member) => <section key={member.tableId}><strong>{member.name}</strong><p>{member.willChange ? `${member.differences.length} structural difference${member.differences.length === 1 ? '' : 's'} will be aligned` : 'Already aligned'} · board {member.boardRevision}, database {member.databaseRevision}</p>{member.differences.length > 0 && <details><summary>Exact differences</summary>{member.differences.map((difference) => <p key={difference.path}><code>{difference.path}</code>: source {JSON.stringify(difference.source)}; target {JSON.stringify(difference.target)}</p>)}</details>}</section>)}<footer><button type="button" onClick={() => setSharedApply(null)}>Cancel</button><button type="button" className="primary-button" disabled={working} onClick={() => void applySharedStructure()}>Apply to all enforced targets</button></footer></section></div>}
  </aside>
}

function DbmlSourceTabNameDialog({ mode, initialName, onClose, onSubmit }: {
  mode: 'new' | 'split' | 'rename'
  initialName: string
  onClose: () => void
  onSubmit: (name: string) => void
}) {
  const [name, setName] = useState(initialName)
  const [error, setError] = useState('')
  const title = mode === 'rename' ? 'Rename source tab' : mode === 'split' ? 'Move selection to a new tab' : 'New source tab'
  return <div className="dialog-backdrop dbml-commit-backdrop">
    <form className="dbml-commit-dialog dbml-source-tab-dialog" role="dialog" aria-modal="true" aria-labelledby="dbml-source-tab-dialog-title" onSubmit={(event) => {
      event.preventDefault()
      setError('')
      try { onSubmit(name) } catch (reason) { setError((reason as Error).message) }
    }}>
      <header><div><span>DBML source</span><h2 id="dbml-source-tab-dialog-title">{title}</h2></div><button type="button" aria-label="Close source tab dialog" onClick={onClose}>×</button></header>
      <label>Tab name<input autoFocus={shouldAutoFocusModalInput()} value={name} onChange={(event) => setName(event.target.value)} placeholder="e.g. Billing" maxLength={80} /></label>
      {mode === 'split' && <p>The selected text will move out of the current tab. The compiled DBML schema stays the same.</p>}
      {error && <p className="dbml-message dbml-message--error" role="alert">{error}</p>}
      <footer><button type="button" onClick={onClose}>Cancel</button><button type="submit" className="primary-button" disabled={!name.trim()}>{mode === 'rename' ? 'Rename' : 'Create tab'}</button></footer>
    </form>
  </div>
}

function DbmlDeleteSourceTabDialog({ tabs, tabId, onClose, onDelete }: {
  tabs: DbmlTab[]
  tabId: string
  onClose: () => void
  onDelete: (mode: 'merge' | 'delete', targetTabId?: string) => void
}) {
  const remaining = tabs.filter((tab) => tab.id !== tabId)
  const [mode, setMode] = useState<'merge' | 'delete'>('merge')
  const [targetTabId, setTargetTabId] = useState(remaining[0]?.id || '')
  const deleted = tabs.find((tab) => tab.id === tabId)
  return <div className="dialog-backdrop dbml-commit-backdrop">
    <section className="dbml-commit-dialog dbml-source-tab-dialog" role="dialog" aria-modal="true" aria-labelledby="dbml-delete-source-tab-title">
      <header><div><span>DBML source</span><h2 id="dbml-delete-source-tab-title">Delete {deleted?.name || 'tab'}?</h2></div><button type="button" aria-label="Close delete source tab dialog" onClick={onClose}>×</button></header>
      <label className="dbml-radio-row"><input type="radio" name="delete-tab-mode" checked={mode === 'merge'} onChange={() => setMode('merge')} /><span><strong>Move its DBML to another tab</strong><small>Safest: no schema source is removed.</small></span></label>
      {mode === 'merge' && <label>Move to<select value={targetTabId} onChange={(event) => setTargetTabId(event.target.value)}>{remaining.map((tab) => <option key={tab.id} value={tab.id}>{tab.name}</option>)}</select></label>}
      <label className="dbml-radio-row"><input type="radio" name="delete-tab-mode" checked={mode === 'delete'} onChange={() => setMode('delete')} /><span><strong>Delete its DBML too</strong><small>This may remove tables and relationships when you apply.</small></span></label>
      <footer><button type="button" onClick={onClose}>Cancel</button><button type="button" className={mode === 'delete' ? 'danger' : 'primary-button'} onClick={() => onDelete(mode, mode === 'merge' ? targetTabId : undefined)}>Delete tab</button></footer>
    </section>
  </div>
}

function DbmlApplyPreviewDialog({ preview, examples, onClose, onApply }: {
  preview: { content: string; schema: DbmlSchema; diff: DbmlSchemaDiff; suggestions: DbmlRenameSuggestion[] }
  examples: Record<string, DbmlExampleRow[]>
  onClose: () => void
  onApply: (tableRenames: Record<string, string>, exampleOverrides: Record<string, DbmlExampleRow[]>) => void
}) {
  const suggestedByFrom = new Map(preview.suggestions.map((suggestion) => [suggestion.fromTable, suggestion.toTable]))
  const [renameTargets, setRenameTargets] = useState<Record<string, string>>(() => Object.fromEntries(preview.diff.removedTables.map((change) => [change.qualifiedName, suggestedByFrom.get(change.qualifiedName) || ''])))
  const [fieldSources, setFieldSources] = useState<Record<string, string>>({})
  const selectedTargets = Object.values(renameTargets).filter(Boolean)
  const examplePlans = Object.entries(renameTargets).flatMap(([from, to]) => {
    const rows = examples[from] || []
    const target = preview.schema.tables.find((table) => table.qualifiedName === to)
    return rows.length && target ? [{ from, to, rows, target, sourceNames: Object.keys(rows[0].values) }] : []
  })
  const sourceFor = (from: string, target: string, sourceNames: string[]) => fieldSources[`${from}:${target}`] ?? (sourceNames.includes(target) ? target : '')
  const missingRequired = examplePlans.flatMap(({ from, target, sourceNames }) => target.columns
    .filter((column) => (column.primaryKey || column.notNull) && !sourceFor(from, column.name, sourceNames))
    .map((column) => `${target.qualifiedName}.${column.name}`))
  const apply = () => {
    const tableRenames = Object.fromEntries(Object.entries(renameTargets).filter(([, to]) => Boolean(to)).map(([from, to]) => [to, from]))
    const exampleOverrides = Object.fromEntries(examplePlans.map(({ from, to, rows, target, sourceNames }) => [to, rows.map((row) => ({
      id: row.id,
      values: Object.fromEntries(target.columns.flatMap((column) => {
        const source = sourceFor(from, column.name, sourceNames)
        return source ? [[column.name, row.values[source] || '']] : []
      })),
    }))]))
    onApply(tableRenames, exampleOverrides)
  }
  return <div className="dialog-backdrop dbml-commit-backdrop">
    <section className="dbml-commit-dialog dbml-apply-preview" role="dialog" aria-modal="true" aria-labelledby="dbml-apply-preview-title" data-testid="dbml-apply-preview-dialog">
      <header><div><span>Schema update</span><h2 id="dbml-apply-preview-title">Review DBML changes</h2></div><button type="button" aria-label="Close schema preview" onClick={onClose}>×</button></header>
      <p className="dbml-message dbml-message--info">{dbmlDiffChangeCount(preview.diff)} change{dbmlDiffChangeCount(preview.diff) === 1 ? '' : 's'} ready to update your canvas.</p>
      <dl>
        <div><dt>Tables added</dt><dd>{preview.diff.addedTables.length}</dd></div>
        <div><dt>Tables changed</dt><dd>{preview.diff.changedTables.length}</dd></div>
        <div><dt>Tables removed</dt><dd>{preview.diff.removedTables.length}</dd></div>
        <div><dt>Relationships</dt><dd>+{preview.diff.addedRelationships.length} / −{preview.diff.removedRelationships.length}</dd></div>
      </dl>
      {!!preview.diff.changedDefinitions.length && <p>Updated definitions: {preview.diff.changedDefinitions.join(', ')}.</p>}
      {preview.diff.changedTables.map((change) => <p key={change.qualifiedName}><strong>{change.qualifiedName}</strong>: {change.changedFields.join(', ')}</p>)}
      <DbmlMetadataChanges changes={preview.diff.changedTables} />
      {preview.diff.removedTables.map((removed) => <label key={removed.qualifiedName}>Removed table: {removed.qualifiedName}
        <select aria-label={`Rename target for ${removed.qualifiedName}`} value={renameTargets[removed.qualifiedName] || ''} onChange={(event) => setRenameTargets((current) => ({ ...current, [removed.qualifiedName]: event.target.value }))}>
          <option value="">Delete this table</option>
          {preview.diff.addedTables.map((added) => <option key={added.qualifiedName} value={added.qualifiedName} disabled={selectedTargets.includes(added.qualifiedName) && renameTargets[removed.qualifiedName] !== added.qualifiedName}>Rename to {added.qualifiedName}</option>)}
        </select>
      </label>)}
      {examplePlans.map(({ from, to, rows, target, sourceNames }) => <fieldset key={from} className="dbml-example-mapping">
        <legend>Preserve {rows.length} example row{rows.length === 1 ? '' : 's'} for {to}</legend>
        <p>Choose where each value comes from. Example row IDs stay the same.</p>
        {target.columns.map((column) => <label key={column.name}>{column.name}{column.primaryKey || column.notNull ? ' · required' : ''}
          <select aria-label={`Example source for ${to}.${column.name}`} value={sourceFor(from, column.name, sourceNames)} onChange={(event) => setFieldSources((current) => ({ ...current, [`${from}:${column.name}`]: event.target.value }))}>
            <option value="">Leave empty</option>
            {sourceNames.map((name) => <option key={name} value={name}>{from}.{name}</option>)}
          </select>
        </label>)}
      </fieldset>)}
      {!!missingRequired.length && <p className="dbml-message dbml-message--error" role="alert">Choose sources for required example fields: {missingRequired.join(', ')}.</p>}
      <footer><button type="button" onClick={onClose}>Go back</button><button type="button" className="primary-button" onClick={apply} disabled={!!missingRequired.length} data-testid="dbml-confirm-apply-btn">Apply reviewed changes</button></footer>
    </section>
  </div>
}

function DbmlCommitDialog({ database, examples, schema, versions, onClose, onCommit }: {
  database: CanvasNode
  examples: Record<string, DbmlExampleRow[]>
  schema: DbmlSchema | null
  versions: DbmlVersion[]
  onClose: () => void
  onCommit: (input: DbmlCommitInput) => Promise<void>
}) {
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState('')
  const [reason, setReason] = useState('')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const sequence = (versions[0]?.sequence || 0) + 1
  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (!reason.trim()) return
    setSaving(true)
    setError('')
    try { await onCommit({ title: title.trim(), description: description.trim(), changeReason: reason.trim() }) }
    catch (reason) { setError((reason as Error).message) }
    finally { setSaving(false) }
  }
  return <div className="dialog-backdrop dbml-commit-backdrop">
    <form className="dbml-commit-dialog" role="dialog" aria-modal="true" aria-labelledby="dbml-commit-title" onSubmit={submit}>
      <header><div><span>Database version</span><h2 id="dbml-commit-title">Commit V{String(sequence).padStart(4, '0')}</h2></div><button type="button" aria-label="Close commit version" onClick={onClose}>×</button></header>
      <p className="dbml-message dbml-message--success">{schema?.tables.length || 0} tables, {schema?.relationships.length || 0} relationships, and {Object.values(examples).reduce((sum, rows) => sum + rows.length, 0)} example instances ready to commit.</p>
      <label>Optional name<input value={title} onChange={(event) => setTitle(event.target.value)} placeholder="Add billing tables" /></label>
      <label>Markdown description<textarea value={description} onChange={(event) => setDescription(event.target.value)} placeholder="- Added billing tables\n- Linked customers" rows={5} /></label>
      <label>Change reason<textarea value={reason} onChange={(event) => setReason(event.target.value)} placeholder="Why is this database version being committed?" rows={2} required /></label>
      {error && <p className="dbml-message dbml-message--error" role="alert">{error}</p>}
      <footer><button type="button" onClick={onClose} disabled={saving}>Cancel</button><button className="primary-button" disabled={!reason.trim() || saving}>{saving ? 'Committing…' : 'Commit version'}</button></footer>
    </form>
  </div>
}
