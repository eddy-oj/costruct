import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { api, type MyApproval, type MyChangeProposalApproval, type MyItemSignoffApproval, type MyVersionReviewApproval } from './api'
import { ChangeProposalCard } from './ChangeProposalCard'
import { shouldAutoFocusModalInput } from './modalInputFocus'
import { versionGovernanceApi } from './versionGovernanceApi'
import './MyApprovalsQueue.css'

interface Props {
  items: MyApproval[]
  onInspectVersion: (approval: MyVersionReviewApproval) => void
  onChanged?: () => void
}

const formatDate = (value: string) => new Intl.DateTimeFormat(undefined, {
  dateStyle: 'medium',
  timeStyle: 'short',
}).format(new Date(value))

export function MyApprovalsQueue({ items, onInspectVersion, onChanged }: Props) {
  const queryClient = useQueryClient()
  const [busyId, setBusyId] = useState('')
  const [negativeId, setNegativeId] = useState('')
  const [comments, setComments] = useState<Record<string, string>>({})
  const [errors, setErrors] = useState<Record<string, string>>({})
  const reviews = items.filter((item): item is MyVersionReviewApproval => item.kind === 'version_review')
  const itemSignoffs = items.filter((item): item is MyItemSignoffApproval => item.kind === 'item_signoff')
  const proposals = items.filter((item): item is MyChangeProposalApproval => item.kind === 'change_proposal')

  const refresh = async (item: MyApproval) => {
    const invalidations: Promise<unknown>[] = [
      queryClient.invalidateQueries({ queryKey: ['my-approvals'] }),
      queryClient.invalidateQueries({ queryKey: ['projects-portfolio'] }),
      queryClient.invalidateQueries({ queryKey: ['project-governance-readiness', item.project.id] }),
    ]
    if (item.kind === 'version_review') {
      invalidations.push(queryClient.invalidateQueries({ queryKey: ['project-version-reviews', item.project.id, item.version.id] }))
    }
    if (item.kind === 'item_signoff') invalidations.push(queryClient.invalidateQueries({ queryKey: ['signoff-matrix', item.project.id] }))
    await Promise.all(invalidations)
    onChanged?.()
  }

  const decideVersion = async (item: MyVersionReviewApproval, status: 'approved' | 'changes_requested') => {
    const comment = comments[item.id]?.trim() || ''
    if (status === 'changes_requested' && !comment) return
    setBusyId(item.id)
    setErrors((current) => ({ ...current, [item.id]: '' }))
    try {
      await api.decideProjectVersionReview(item.project.id, item.version.id, item.review.id, status, comment)
      setNegativeId('')
      await refresh(item)
    } catch (error) {
      setErrors((current) => ({ ...current, [item.id]: (error as Error).message }))
    } finally {
      setBusyId('')
    }
  }

  const decideProposal = async (item: MyChangeProposalApproval, decision: 'approve' | 'reject') => {
    const comment = comments[item.id]?.trim() || ''
    if (decision === 'reject' && !comment) return
    setBusyId(item.id)
    setErrors((current) => ({ ...current, [item.id]: '' }))
    try {
      await api.decideChangeProposal(item.project.id, item.proposal.id, decision, comment)
      setNegativeId('')
      await refresh(item)
    } catch (error) {
      setErrors((current) => ({ ...current, [item.id]: (error as Error).message }))
    } finally {
      setBusyId('')
    }
  }

  const decideItem = async (item: MyItemSignoffApproval, status: 'approved' | 'changes_requested') => {
    const comment = comments[item.id]?.trim() || ''
    if (status === 'changes_requested' && !comment) return
    setBusyId(item.id)
    try {
      await versionGovernanceApi.decide(item.project.id, item.signoff.version_subject_id, item.signoff.id, status, comment)
      setNegativeId('')
      await refresh(item)
    } catch (error) { setErrors((current) => ({ ...current, [item.id]: (error as Error).message })) }
    finally { setBusyId('') }
  }

  const negativeForm = (item: MyApproval, label: string, submit: () => void) => negativeId === item.id && <div className="my-approval-card__negative">
    <label>{label}<textarea autoFocus={shouldAutoFocusModalInput()} maxLength={4000} value={comments[item.id] || ''} onChange={(event) => setComments((current) => ({ ...current, [item.id]: event.target.value }))} /></label>
    <div><button type="button" disabled={busyId === item.id} onClick={() => setNegativeId('')}>Cancel</button><button className="danger" type="button" disabled={!comments[item.id]?.trim() || busyId === item.id} onClick={submit}>{busyId === item.id ? 'Submitting…' : label}</button></div>
  </div>

  if (!items.length) return <div className="my-approvals-empty"><strong>You’re all caught up</strong><span>No approvals currently need your decision.</span></div>

  return <div className="my-approvals-queue">
    {reviews.length > 0 && <section className="my-approvals-group" aria-labelledby="my-version-approvals-title">
      <header><div><span>Assigned decisions</span><h3 id="my-version-approvals-title">Version reviews</h3></div><b>{reviews.length}</b></header>
      <div>{reviews.map((item) => <article className="my-approval-card" key={item.id}>
        <header><div><span>{item.review.is_lead ? 'Lead approval' : 'Version review'}</span><strong>V{item.version.sequence} · {item.version.label}</strong></div><small>{item.project.name}</small></header>
        {item.review.comment && <p>{item.review.comment}</p>}
        <dl><div><dt>Requested by</dt><dd>{item.requested_by.display_name || item.requested_by.email}</dd></div><div><dt>Requested</dt><dd>{formatDate(item.created_at)}</dd></div></dl>
        <footer><button type="button" disabled={busyId === item.id} onClick={() => onInspectVersion(item)}>Inspect version</button><button type="button" disabled={busyId === item.id} onClick={() => void decideVersion(item, 'approved')}>{busyId === item.id ? 'Approving…' : 'Approve version'}</button><button type="button" disabled={busyId === item.id} onClick={() => setNegativeId(item.id)}>Request changes</button></footer>
        {negativeForm(item, 'Request changes', () => void decideVersion(item, 'changes_requested'))}
        {errors[item.id] && <p className="my-approval-card__error" role="alert">{errors[item.id]}</p>}
      </article>)}</div>
    </section>}

    {itemSignoffs.length > 0 && <section className="my-approvals-group" aria-labelledby="my-item-signoffs-title"><header><div><span>Governed items</span><h3 id="my-item-signoffs-title">Item sign-offs</h3></div><b>{itemSignoffs.length}</b></header><div>{itemSignoffs.map((item) => <article className="my-approval-card" key={item.id}><header><div><span>{item.subject.type} sign-off</span><strong>{item.subject.name} · V{item.subject.sequence}</strong></div><small>{item.project.name}</small></header>{item.signoff.comment && <p>{item.signoff.comment}</p>}<dl><div><dt>Project version</dt><dd>V{item.version.sequence} · {item.version.label}</dd></div><div><dt>Requested by</dt><dd>{item.requested_by.display_name || item.requested_by.email}</dd></div></dl><footer><button type="button" disabled={busyId === item.id} onClick={() => void decideItem(item, 'approved')}>{busyId === item.id ? 'Approving…' : 'Approve item'}</button><button type="button" disabled={busyId === item.id} onClick={() => setNegativeId(item.id)}>Request changes</button></footer>{negativeForm(item, 'Request changes', () => void decideItem(item, 'changes_requested'))}{errors[item.id] && <p className="my-approval-card__error" role="alert">{errors[item.id]}</p>}</article>)}</div></section>}

    {proposals.length > 0 && <section className="my-approvals-group" aria-labelledby="my-proposal-approvals-title">
      <header><div><span>Governed changes</span><h3 id="my-proposal-approvals-title">Governed proposals</h3></div><b>{proposals.length}</b></header>
      <div>{proposals.map((item) => <article className="my-approval-card my-approval-card--proposal" key={item.id}>
        <header><div><span>Approve and apply</span><strong>{item.project.name}</strong></div><small>{formatDate(item.created_at)}</small></header>
        <ChangeProposalCard proposal={item.proposal} ariaLabel={`Proposal awaiting approval: ${item.proposal.summary}`} detailsLabel="Proposal evidence" />
        <dl><div><dt>Requested by</dt><dd>{item.requested_by.display_name || item.requested_by.email}</dd></div></dl>
        <footer><button type="button" disabled={busyId === item.id} onClick={() => void decideProposal(item, 'approve')}>{busyId === item.id ? 'Applying…' : 'Approve and apply'}</button><button type="button" disabled={busyId === item.id} onClick={() => setNegativeId(item.id)}>Reject proposal</button></footer>
        {negativeForm(item, 'Reject proposal', () => void decideProposal(item, 'reject'))}
        {errors[item.id] && <p className="my-approval-card__error" role="alert">{errors[item.id]}</p>}
      </article>)}</div>
    </section>}
  </div>
}
