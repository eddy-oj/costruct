import { useEffect, useMemo, useState } from 'react'
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { ProjectVersionSubject } from './api'
import type { ProjectUser } from './types'
import { versionGovernanceApi } from './versionGovernanceApi'
import './SignoffMatrix.css'

const TYPE_LABELS: Record<ProjectVersionSubject['type'], string> = {
  project: 'Project', board: 'Board', bpmn: 'BPMN', database: 'Database', timeline: 'Timeline',
  document: 'Document', activity: 'Activity', other: 'Other',
}

export function SignoffMatrix({ projectId, users, currentUserId, canManage }: { projectId: string; users: ProjectUser[]; currentUserId: string; canManage: boolean }) {
  const [type, setType] = useState('')
  const [query, setQuery] = useState('')
  const [selected, setSelected] = useState<{ type: ProjectVersionSubject['type']; id: string } | null>(null)
  const summary = useQuery({ queryKey: ['signoff-matrix', projectId, type], queryFn: () => versionGovernanceApi.matrix(projectId, type) })
  const rows = (summary.data?.items || []).filter((item) => item.name.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()))

  if (selected) return <SignoffDetail projectId={projectId} subject={selected} users={users} currentUserId={currentUserId} canManage={canManage} onBack={() => setSelected(null)} />

  return <section className="signoff-matrix" aria-labelledby="signoff-matrix-title">
    <header><div><span>Cross-version evidence</span><h3 id="signoff-matrix-title">Sign-off matrix</h3><p>Older approvals remain evidence. Only approvals on the newest version satisfy its release gate.</p></div>{summary.data?.counts.drift ? <strong className="signoff-risk">⚑ {summary.data.counts.drift} drift risk{summary.data.counts.drift === 1 ? '' : 's'}</strong> : null}</header>
    <div className="signoff-matrix__filters"><label>Type<select value={type} onChange={(event) => setType(event.target.value)}><option value="">All types</option>{Object.entries(TYPE_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label><label>Search<input type="search" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Find a governed item" /></label></div>
    {summary.isLoading && <p>Loading sign-off evidence…</p>}
    {summary.isError && <p role="alert">The sign-off matrix could not be loaded.</p>}
    {!summary.isLoading && !rows.length && <div className="signoff-matrix__empty"><strong>No governed versions match</strong><span>Assign item signers from an item’s matrix or request a whole-project review.</span></div>}
    <div className="signoff-matrix__list">{rows.map((item) => <button type="button" key={`${item.type}:${item.subject_id}`} onClick={() => setSelected({ type: item.type, id: item.subject_id })}>
      <span className="signoff-matrix__type">{TYPE_LABELS[item.type]}</span><span><strong>{item.name}</strong><small>V{item.latest_sequence} · {item.approved}/{item.required} required signers covered</small>{item.status !== 'aligned' && <small>{item.explanation.join(' · ')}</small>}</span><b className={`status-${item.status}`} title={item.explanation.join('; ')}>{item.drift ? '⚑ Drift' : item.status.replace('_', ' ')}</b><i aria-hidden="true">›</i>
    </button>)}</div>
    {summary.data?.counts.drift ? <p className="signoff-matrix__risk-note">Drift means every required person has approved something, but not the same current version. Inspect the item to see the mismatched versions.</p> : null}
  </section>
}

function SignoffDetail({ projectId, subject, users, currentUserId, canManage, onBack }: { projectId: string; subject: { type: ProjectVersionSubject['type']; id: string }; users: ProjectUser[]; currentUserId: string; canManage: boolean; onBack: () => void }) {
  const queryClient = useQueryClient()
  const detail = useInfiniteQuery({
    queryKey: ['signoff-matrix-detail', projectId, subject.type, subject.id],
    initialPageParam: '',
    queryFn: ({ pageParam }) => versionGovernanceApi.matrixDetail(projectId, subject.type, subject.id, String(pageParam || '')),
    getNextPageParam: (page) => page.next_cursor || undefined,
  })
  const pages = detail.data?.pages || []
  const first = pages[0]
  const versions = pages.flatMap((page) => page.versions)
  const cells = pages.flatMap((page) => page.cells)
  const [signerIds, setSignerIds] = useState<string[]>([])
  useEffect(() => { if (first) setSignerIds(first.signers.filter((item) => item.active).map((item) => item.id)) }, [first])
  const policy = useMutation({
    mutationFn: () => versionGovernanceApi.updatePolicy(projectId, subject.type, subject.id, signerIds, window.confirm('Apply this signer policy to every version still awaiting sign-off?') ? 'all_pending_and_future' : 'current_pending_and_future'),
    onSuccess: async () => { await Promise.all([queryClient.invalidateQueries({ queryKey: ['signoff-matrix'] }), queryClient.invalidateQueries({ queryKey: ['signoff-matrix-detail', projectId, subject.type, subject.id] }), queryClient.invalidateQueries({ queryKey: ['my-approvals'] })]) },
  })
  const decision = useMutation({
    mutationFn: ({ versionSubjectId, signoffId, status, comment }: { versionSubjectId: string; signoffId: string; status: 'approved' | 'changes_requested'; comment: string }) => versionGovernanceApi.decide(projectId, versionSubjectId, signoffId, status, comment),
    onSuccess: async () => { await Promise.all([queryClient.invalidateQueries({ queryKey: ['signoff-matrix'] }), queryClient.invalidateQueries({ queryKey: ['signoff-matrix-detail', projectId, subject.type, subject.id] }), queryClient.invalidateQueries({ queryKey: ['my-approvals'] })]) },
  })
  const decide = (versionId: string, cell: NonNullable<typeof first>['cells'][number], status: 'approved' | 'changes_requested') => {
    const comment = status === 'changes_requested' ? window.prompt('What must change before you can sign off this version?')?.trim() || '' : ''
    if (status === 'changes_requested' && !comment) return
    decision.mutate({ versionSubjectId: versionId, signoffId: cell.id!, status, comment })
  }
  const signerRows = useMemo(() => {
    const byId = new Map((first?.signers || []).map((item) => [item.id, item]))
    users.forEach((item) => { if (!byId.has(item.user_id)) byId.set(item.user_id, { id: item.user_id, display_name: item.display_name, active: false }) })
    return [...byId.values()]
  }, [first, users])

  return <section className="signoff-matrix signoff-matrix--detail">
    <button className="signoff-matrix__back" type="button" onClick={onBack}>← All sign-offs</button>
    {detail.isLoading && <p>Loading sign-off history…</p>}
    {detail.isError && <p role="alert">This sign-off history could not be loaded.</p>}
    {first && <><header><div><span>{TYPE_LABELS[first.type]}</span><h3>{first.name}</h3><p>People are rows; immutable versions are columns.</p></div></header>
      {canManage && subject.type !== 'project' && <details className="signoff-policy"><summary>Required signers</summary><fieldset disabled={policy.isPending}>{signerRows.map((signer) => <label key={signer.id}><input type="checkbox" checked={signerIds.includes(signer.id)} onChange={(event) => setSignerIds((current) => event.target.checked ? [...current, signer.id] : current.filter((id) => id !== signer.id))} />{signer.display_name}</label>)}</fieldset><button type="button" disabled={policy.isPending} onClick={() => policy.mutate()}>{policy.isPending ? 'Saving…' : 'Save signer policy'}</button></details>}
      <div className="signoff-grid" role="table" aria-label={`${first.name} sign-off history`} style={{ gridTemplateColumns: `minmax(150px,1fr) repeat(${versions.length},minmax(112px,140px))` }}>
        <div role="columnheader">Signer</div>{versions.map((version) => <div role="columnheader" key={version.id}><strong>V{version.sequence}</strong><small>{new Date(version.created_at).toLocaleDateString()}</small></div>)}
        {first.signers.map((signer) => <div className="signoff-grid__row" role="row" key={signer.id} style={{ display: 'contents' }}><div role="rowheader"><strong>{signer.display_name}</strong><small>{signer.active ? 'Required now' : 'Historical'}</small></div>{versions.map((version) => {
          const cell = cells.find((item) => item.version_id === version.id && item.signer_id === signer.id)
          return <div role="cell" className={`signoff-cell status-${cell?.status || 'not-assigned'}`} key={`${signer.id}:${version.id}`} title={cell?.comment || ''}><strong>{cell ? cell.status.replace('_', ' ') : '—'}</strong>{cell?.decided_at && <small>{new Date(cell.decided_at).toLocaleDateString()}</small>}{cell?.id && signer.id === currentUserId && cell.status !== 'approved' && <span><button type="button" disabled={decision.isPending} onClick={() => decide(version.id, cell, 'approved')}>Approve</button><button type="button" disabled={decision.isPending} onClick={() => decide(version.id, cell, 'changes_requested')}>Changes</button></span>}</div>
        })}</div>)}
      </div>
      {detail.hasNextPage && <button className="signoff-matrix__older" type="button" disabled={detail.isFetchingNextPage} onClick={() => void detail.fetchNextPage()}>{detail.isFetchingNextPage ? 'Loading…' : 'Load older versions'}</button>}
    </>}
  </section>
}
