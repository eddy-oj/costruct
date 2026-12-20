import { useAdminDialogFocus } from './admin/useAdminDialogFocus'
import { confirmAdminLeave, useAdminDraft, useAdminViewState } from './admin/AdminShell'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useInfiniteQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { api, type AdminOrganization, type DeploymentType, type PlatformUser, type PublicPlan } from './api'
import './AdminAccounts.css'

const PAGE_SIZE = 50
const planNames: Record<PublicPlan['key'], string> = { free: 'Evaluation', pro: 'Individual', team: 'Team', enterprise: 'Enterprise' }
const deploymentNames: Record<DeploymentType, string> = { hosted: 'Costruct-hosted', self_hosted: 'Self-hosted licence' }
const money = (value: number) => `$${value.toFixed(2)}`

function FilterButton({ open, count, onClick }: { open: boolean; count: number; onClick: () => void }) {
  return <button className="admin-accounts__filter-button" type="button" aria-expanded={open} onClick={onClick}>
    Filters{count > 0 && <b aria-label={`${count} active filters`}>{count}</b>}
  </button>
}

function UserActions({ user, currentUserId }: { user: PlatformUser; currentUserId: string }) {
  const queryClient = useQueryClient()
  const [sessionOpen, setSessionOpen] = useState(false)
  const sessionDraft = useAdminDraft()
  const closeSession = () => { if (!sessionDraft.dirty || window.confirm('Discard unsaved session changes?')) { sessionDraft.markClean(); setSessionOpen(false) } }
  const sessionRef = useAdminDialogFocus<HTMLFormElement>(sessionOpen, closeSession)
  const [sessionHours, setSessionHours] = useState(String(user.refresh_session_hours_override ?? 3))
  const patch = useMutation({
    mutationFn: () => api.patchAdminUser(user.id, { is_active: !user.is_active }),
    onSuccess: async () => queryClient.invalidateQueries({ queryKey: ['admin-account-users'] }),
  })
  const roleChange = useMutation({
    mutationFn: () => api.patchAdminUser(user.id, { is_platform_admin: !user.is_platform_admin }),
    onSuccess: async () => queryClient.invalidateQueries({ queryKey: ['admin-account-users'] }),
  })
  const sessionChange = useMutation({
    mutationFn: (hours: number | null) => api.patchAdminUser(user.id, { refresh_session_hours_override: hours }),
    onSuccess: async () => { sessionDraft.markClean(); setSessionOpen(false); await queryClient.invalidateQueries({ queryKey: ['admin-account-users'] }) },
  })
  const hours = Number(sessionHours)
  const validHours = Number.isInteger(hours) && hours >= 1 && hours <= 168
  return <><details className="admin-account-actions">
    <summary aria-label={`Actions for ${user.display_name}`}>•••</summary>
    <div>
      <button type="button" disabled={(!user.is_active && !user.is_platform_admin) || (user.id === currentUserId && user.is_platform_admin) || roleChange.isPending} onClick={() => {
        if (window.confirm(`${user.is_platform_admin ? 'Remove platform admin access from' : 'Grant platform admin access to'} ${user.email}?`)) roleChange.mutate()
      }}>{user.is_platform_admin ? 'Remove platform admin' : 'Grant platform admin'}</button>
      {user.is_platform_admin && <button type="button" onClick={() => { setSessionHours(String(user.refresh_session_hours_override ?? 3)); setSessionOpen(true) }}>Session length…</button>}
      <button type="button" disabled={user.id === currentUserId || patch.isPending} onClick={() => patch.mutate()}>{user.is_active ? 'Suspend user' : 'Reactivate user'}</button>
      {(patch.isError || roleChange.isError) && <p role="alert">Account change failed. Check that the account is active and at least one platform admin remains.</p>}
    </div>
  </details>{sessionOpen && <div className="admin-action-dialog__backdrop" onMouseDown={(event) => event.target === event.currentTarget && closeSession()}>
    <form ref={sessionRef} {...sessionDraft.draftProps} className="admin-action-dialog" role="dialog" aria-modal="true" aria-label={`Session length for ${user.email}`} onSubmit={(event) => { event.preventDefault(); if (validHours) sessionChange.mutate(hours) }}>
      <header><div><small>Platform admin</small><h3>Session length</h3></div><button type="button" aria-label="Close session length" onClick={closeSession}>×</button></header>
      <p>Set how many hours this administrator can be away before signing in again. Changing this revokes their refresh sessions; they may need to sign in again.</p>
      <label>Inactivity window (hours)<input autoFocus type="number" min="1" max="168" step="1" required value={sessionHours} onChange={(event) => setSessionHours(event.target.value)} /></label>
      <p>Default for other users: 3 hours. Current setting: {user.refresh_session_hours_override ?? 3} hours.</p>
      {sessionChange.isError && <p role="alert">Session length could not be saved.</p>}
      <footer><button type="button" disabled={sessionChange.isPending || user.refresh_session_hours_override == null} onClick={() => sessionChange.mutate(null)}>Use default</button><button type="button" onClick={closeSession}>Cancel</button><button className="primary-button" type="submit" disabled={!validHours || sessionChange.isPending}>{sessionChange.isPending ? 'Saving…' : 'Save'}</button></footer>
    </form>
  </div>}</>
}

function PeopleList({ organizationId, organizations, currentUserId }: { organizationId?: string; organizations: AdminOrganization[]; currentUserId: string }) {
  const [query, setQuery] = useAdminViewState(`people-${organizationId || "all"}-query`, '')
  const [filtersOpen, setFiltersOpen] = useAdminViewState(`people-${organizationId || "all"}-filtersOpen`, false)
  const [selectedOrganization, setSelectedOrganization] = useAdminViewState(`people-${organizationId || "all"}-selectedOrganization`, organizationId || '')
  const [accountStatus, setAccountStatus] = useAdminViewState(`people-${organizationId || "all"}-accountStatus`, '')
  const [associationType, setAssociationType] = useAdminViewState(`people-${organizationId || "all"}-associationType`, '')
  const [role, setRole] = useAdminViewState(`people-${organizationId || "all"}-role`, '')
  const activeFilterCount = [organizationId ? '' : selectedOrganization, accountStatus, associationType, role].filter(Boolean).length
  const people = useInfiniteQuery({
    queryKey: ['admin-account-users', query, organizationId || selectedOrganization, accountStatus, associationType, role],
    initialPageParam: 0,
    queryFn: ({ pageParam }) => api.adminAccountUsers({
      query, organizationId: organizationId || selectedOrganization, accountStatus, associationType, role,
      offset: pageParam, limit: PAGE_SIZE,
    }),
    getNextPageParam: (last) => last.offset + last.items.length < last.total ? last.offset + last.items.length : undefined,
  })
  const users = people.data?.pages.flatMap((page) => page.items) || []
  const total = people.data?.pages[0]?.total || 0
  const clear = () => { setSelectedOrganization(organizationId || ''); setAccountStatus(''); setAssociationType(''); setRole('') }
  return <section className="admin-people">
    <div className="admin-accounts__toolbar">
      <input type="search" aria-label="Search users" placeholder="Search name or email" value={query} onChange={(event) => setQuery(event.target.value)} />
      <FilterButton open={filtersOpen} count={activeFilterCount} onClick={() => setFiltersOpen((value) => !value)} />
    </div>
    {filtersOpen && <div className="admin-accounts__filters" aria-label="User filters">
      {!organizationId && <label>Organisation<select value={selectedOrganization} onChange={(event) => setSelectedOrganization(event.target.value)}><option value="">All organisations</option>{organizations.map((organization) => <option key={organization.id} value={organization.id}>{organization.name}</option>)}</select></label>}
      <label>Account<select value={accountStatus} onChange={(event) => setAccountStatus(event.target.value)}><option value="">Any status</option><option value="active">Active</option><option value="suspended">Suspended</option></select></label>
      <label>Association<select value={associationType} onChange={(event) => setAssociationType(event.target.value)}><option value="">Any association</option><option value="organization">Direct member</option><option value="project">Project access</option></select></label>
      <label>Role<select value={role} onChange={(event) => setRole(event.target.value)}><option value="">Any role</option><option value="owner">Owner</option><option value="administrator">Administrator</option><option value="member">Member</option><option value="editor">Editor</option><option value="viewer">Viewer</option></select></label>
      <button type="button" disabled={!activeFilterCount} onClick={clear}>Clear filters</button>
    </div>}
    <p className="admin-accounts__result-count">{people.isLoading ? 'Loading users…' : `${total} ${total === 1 ? 'user' : 'users'}`}</p>
    {people.data?.pages[0]?.active_platform_admins === 1 && <p role="status" className="admin-people__continuity-warning">Only one active platform admin. Grant a second trusted account access for continuity.</p>}
    {people.isError && <p role="alert">Users could not be loaded. <button onClick={() => void people.refetch()}>Try again</button></p>}
    {!people.isLoading && !people.isError && !users.length && <div className="admin-accounts__empty"><strong>No users found</strong><span>Try clearing the search or filters.</span></div>}
    <div className="admin-people__list">
      {users.map((user) => <article key={user.id}>
        <span className="admin-people__identity"><strong>{user.display_name}</strong><small>{user.email}</small></span>
        <span className={`admin-people__status ${user.is_active ? 'is-active' : ''}`}>{user.is_active ? 'Active' : 'Suspended'}</span>
        <span className="admin-people__associations">{(user.associations || []).flatMap((association) => [
          ...(association.organization_role ? [<b key={`${association.organization_id}-org`}>{association.organization_role}</b>] : []),
          ...association.project_roles.map((projectRole) => <b key={`${association.organization_id}-${projectRole}`}>Project {projectRole}</b>),
        ])}{!organizationId && (user.associations || []).map((association) => <small key={`${association.organization_id}-name`}>{association.organization_name}</small>)}</span>
        {user.is_platform_admin && <span className="admin-people__admin">Platform admin · {user.refresh_session_hours_override ?? 3}h</span>}
        <UserActions user={user} currentUserId={currentUserId} />
      </article>)}
    </div>
    {people.hasNextPage && <button className="admin-accounts__load-more" type="button" disabled={people.isFetchingNextPage} onClick={() => void people.fetchNextPage()}>{people.isFetchingNextPage ? 'Loading…' : 'Load more'}</button>}
  </section>
}

function CreditDialog({ organization, onClose, onUpdated }: { organization: AdminOrganization; onClose: () => void; onUpdated: (balance: number) => void }) {
  const draft = useAdminDraft()
  const close = () => { if (!draft.dirty || window.confirm('Discard unsaved credit adjustment?')) onClose() }
  const formRef = useAdminDialogFocus<HTMLFormElement>(true, close)
  const [direction, setDirection] = useState<'add' | 'deduct'>('add')
  const [amount, setAmount] = useState('')
  const [reason, setReason] = useState('')
  const available = Math.max(0, organization.usage.credit_balance_usd - organization.usage.credit_reserved_usd)
  const numericAmount = Number(amount) || 0
  const nextBalance = organization.usage.credit_balance_usd + (direction === 'add' ? numericAmount : -numericAmount)
  const mutation = useMutation({
    mutationFn: () => api.adjustAdminOrganizationCredit(organization.id, { direction, amount_usd: amount, reason }),
    onSuccess: (result) => { draft.markClean(); onUpdated(result.balance_usd); onClose() },
  })
  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (!window.confirm(`${direction === 'add' ? 'Add' : 'Deduct'} ${money(numericAmount)} ${direction === 'add' ? 'to' : 'from'} ${organization.name}?`)) return
    mutation.mutate()
  }
  return <div className="admin-action-dialog__backdrop" onMouseDown={(event) => event.target === event.currentTarget && close()}>
    <form ref={formRef} {...draft.draftProps} className="admin-action-dialog" role="dialog" aria-modal="true" aria-labelledby="credit-adjustment-title" onSubmit={submit}>
      <header><div><small>AI credit</small><h3 id="credit-adjustment-title">Adjust balance</h3></div><button type="button" aria-label="Close credit adjustment" onClick={close}>×</button></header>
      <p>{organization.name} currently has <strong>{money(available)} available</strong>.</p>
      <div className="admin-action-dialog__row"><label>Action<select value={direction} onChange={(event) => setDirection(event.target.value as 'add' | 'deduct')}><option value="add">Add credit</option><option value="deduct">Deduct credit</option></select></label><label>Amount (USD)<input type="number" min="0.01" step="0.01" required value={amount} onChange={(event) => setAmount(event.target.value)} /></label></div>
      <label>Reason<textarea required minLength={3} maxLength={500} rows={3} value={reason} onChange={(event) => setReason(event.target.value)} placeholder="Why is this adjustment needed?" /></label>
      {numericAmount > 0 && <p className={nextBalance < organization.usage.credit_reserved_usd ? 'is-error' : ''}>Resulting total: <strong>{money(nextBalance)}</strong></p>}
      {mutation.isError && <p role="alert">The credit adjustment could not be saved.</p>}
      <footer><button type="button" onClick={close}>Cancel</button><button className="primary-button" disabled={mutation.isPending || nextBalance < organization.usage.credit_reserved_usd}>{mutation.isPending ? 'Saving…' : 'Confirm adjustment'}</button></footer>
    </form>
  </div>
}

function PlanAndCredits({ organization, onUpdated }: { organization: AdminOrganization; onUpdated: (organization: AdminOrganization) => void }) {
  const queryClient = useQueryClient()
  const draft = useAdminDraft()
  const [plan, setPlan] = useState<PublicPlan['key']>(organization.entitlement_override?.plan_key || organization.plan_key)
  const [deployment, setDeployment] = useState<DeploymentType>(organization.entitlement_override?.deployment_type || 'hosted')
  const [expiry, setExpiry] = useState('')
  const [reason, setReason] = useState('')
  const [creditOpen, setCreditOpen] = useState(false)
  const refresh = async () => queryClient.invalidateQueries({ queryKey: ['admin-account-organizations'] })
  const save = useMutation({
    mutationFn: () => api.putAdminEntitlementOverride(organization.id, { plan_key: plan, deployment_type: deployment, reason, expires_at: expiry ? new Date(expiry).toISOString() : null }),
    onSuccess: async (updated) => { draft.markClean(); onUpdated({ ...organization, ...updated, owner: organization.owner, billing: organization.billing, associated_users: organization.associated_users }); setReason(''); await refresh() },
  })
  const clear = useMutation({
    mutationFn: () => api.clearAdminEntitlementOverride(organization.id, reason),
    onSuccess: async (updated) => { draft.markClean(); onUpdated({ ...organization, ...updated, owner: organization.owner, billing: organization.billing, associated_users: organization.associated_users }); setReason(''); await refresh() },
  })
  const submit = (event: FormEvent) => {
    event.preventDefault()
    const until = expiry ? ` until ${new Date(expiry).toLocaleString()}` : ' with no expiry'
    const grant = deployment === 'self_hosted'
      ? `Grant a ${planNames[plan]} self-hosted production licence to ${organization.name}${until}? Their Costruct-hosted plan will not change.`
      : `Apply the ${planNames[plan]} entitlement to ${organization.name}${until}?`
    if (window.confirm(`${grant} Stripe billing will not change.`)) save.mutate()
  }
  const activeOverride = organization.entitlement_override?.is_active
  const balance = organization.usage.credit_balance_usd
  const reserved = organization.usage.credit_reserved_usd
  return <div className="admin-commercial">
    <section><header><div><small>Billing record</small><h3>Subscription</h3></div><span>{organization.billing?.status.replaceAll('_', ' ') || 'No Stripe subscription'}</span></header>
      <dl><div><dt>Underlying plan</dt><dd>{planNames[organization.underlying_plan_key || organization.plan_key]}</dd></div><div><dt>Source</dt><dd>{organization.underlying_plan_source || organization.plan_source}</dd></div><div><dt>Deployment</dt><dd>{organization.billing?.deployment_type ? deploymentNames[organization.billing.deployment_type] : '—'}</dd></div><div><dt>Billing cycle</dt><dd>{organization.billing?.billing_cycle || '—'}</dd></div></dl>
      <p>Read-only Stripe state. Entitlement overrides never charge or alter the customer subscription.</p>
    </section>
    <section><header><div><small>Costruct access</small><h3>Entitlement override</h3></div>{activeOverride && <span className="is-override">Active</span>}</header>
      {organization.entitlement_override && <div className="admin-commercial__override"><strong>{planNames[organization.entitlement_override.plan_key]} · {deploymentNames[organization.entitlement_override.deployment_type || 'hosted']}</strong><span>{organization.entitlement_override.is_active ? organization.entitlement_override.expires_at ? `Expires ${new Date(organization.entitlement_override.expires_at).toLocaleString()}` : 'No expiry' : 'Expired'}</span><small>{organization.entitlement_override.reason}</small>{organization.entitlement_override.actor && <small>Set by {organization.entitlement_override.actor.display_name}</small>}</div>}
      <details className="admin-editor"><summary>Edit entitlement override</summary><form {...draft.draftProps} onSubmit={submit}><div className="admin-commercial__form-row"><label>Plan<select value={plan} onChange={(event) => setPlan(event.target.value as PublicPlan['key'])}>{Object.entries(planNames).filter(([key]) => deployment === 'hosted' || key !== 'free').map(([key, name]) => <option key={key} value={key}>{name}</option>)}</select></label><label>Deployment<select value={deployment} onChange={(event) => { const next = event.target.value as DeploymentType; setDeployment(next); if (next === 'self_hosted' && plan === 'free') setPlan('pro') }}>{Object.entries(deploymentNames).map(([key, name]) => <option key={key} value={key}>{name}</option>)}</select></label><label>Optional expiry<input type="datetime-local" value={expiry} onChange={(event) => setExpiry(event.target.value)} /></label></div>{deployment === 'self_hosted' && <p>A self-hosted override issues a production licence for the customer’s own deployment. It does not change this workspace’s Costruct-hosted capacity. The expiry, if set, is the last date the licence covers new releases.</p>}<label>Action reason<textarea required minLength={3} maxLength={500} rows={2} value={reason} onChange={(event) => setReason(event.target.value)} /></label><div className="admin-commercial__actions"><button className="primary-button" disabled={save.isPending}>Save override</button>{organization.entitlement_override && <button type="button" disabled={clear.isPending || reason.trim().length < 3} onClick={() => window.confirm(`Clear the entitlement override for ${organization.name}?`) && clear.mutate()}>Clear override</button>}</div>{(save.isError || clear.isError) && <p role="alert">The entitlement override could not be updated.</p>}</form></details>
    </section>
    <section><header><div><small>Prepaid usage</small><h3>AI credit</h3></div><strong>{money(Math.max(0, balance - reserved))} available</strong></header><dl><div><dt>Total</dt><dd>{money(balance)}</dd></div><div><dt>Reserved</dt><dd>{money(reserved)}</dd></div><div><dt>Available</dt><dd>{money(Math.max(0, balance - reserved))}</dd></div></dl><button type="button" onClick={() => setCreditOpen(true)}>Adjust AI credit</button></section>
    {creditOpen && <CreditDialog organization={organization} onClose={() => setCreditOpen(false)} onUpdated={(nextBalance) => { onUpdated({ ...organization, usage: { ...organization.usage, credit_balance_usd: nextBalance } }); void refresh() }} />}
  </div>
}

function AccountsDrawer({ organization, allUsers, organizations, currentUserId, onClose, onOrganizationUpdated }: { organization: AdminOrganization | null; allUsers: boolean; organizations: AdminOrganization[]; currentUserId: string; onClose: () => void; onOrganizationUpdated: (organization: AdminOrganization) => void }) {
  const [tab, setTab] = useState<'people' | 'commercial'>('people')
  const drawerRef = useRef<HTMLElement>(null)
  const onCloseRef = useRef(onClose)
  onCloseRef.current = onClose
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null
    drawerRef.current?.focus()
    const key = (event: KeyboardEvent) => {
      if (document.querySelector('.admin-action-dialog')) return
      if (event.key === 'Escape') { event.preventDefault(); onCloseRef.current() }
      if (event.key === 'Tab') {
        const controls = Array.from(drawerRef.current?.querySelectorAll<HTMLElement>('button:not(:disabled),input,select,textarea,summary') || []).filter(node => node.getClientRects().length)
        const first = controls[0], last = controls.at(-1)
        if (event.shiftKey && (document.activeElement === first || document.activeElement === drawerRef.current)) { event.preventDefault(); last?.focus() }
        else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus() }
      }
    }
    window.addEventListener('keydown', key)
    return () => { window.removeEventListener('keydown', key); opener?.focus() }
  }, [])
  return <div className="admin-accounts-drawer__backdrop" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
    <aside ref={drawerRef} tabIndex={-1} className="admin-accounts-drawer" role="dialog" aria-modal="true" aria-labelledby="accounts-drawer-title">
      <header><div><small>{allUsers ? 'Accounts' : 'Organisation'}</small><h2 id="accounts-drawer-title">{allUsers ? 'All platform users' : organization?.name}</h2>{organization?.owner && <p>{organization.owner.display_name} · {organization.owner.email}</p>}</div><button type="button" aria-label="Close accounts" onClick={onClose}>×</button></header>
      {!allUsers && <nav aria-label="Organisation details"><button className={tab === 'people' ? 'is-active' : ''} onClick={() => { if (confirmAdminLeave()) setTab('people') }}>People</button><button className={tab === 'commercial' ? 'is-active' : ''} onClick={() => setTab('commercial')}>Plan &amp; credits</button></nav>}
      <div className="admin-accounts-drawer__body">{(allUsers || tab === 'people') && <PeopleList organizationId={organization?.id} organizations={organizations} currentUserId={currentUserId} />}{organization && tab === 'commercial' && <PlanAndCredits organization={organization} onUpdated={onOrganizationUpdated} />}</div>
    </aside>
  </div>
}

export function AdminAccounts({ currentUserId, page = 'organizations', onNavigate }: { currentUserId: string; page?: 'organizations' | 'users'; onNavigate?: (page: string) => void }) {
  const [query, setQuery] = useAdminViewState("organizations-query", '')
  const [filtersOpen, setFiltersOpen] = useAdminViewState("organizations-filtersOpen", false)
  const [planKey, setPlanKey] = useAdminViewState("organizations-planKey", '')
  const [billingStatus, setBillingStatus] = useAdminViewState("organizations-billingStatus", '')
  const [overrideState, setOverrideState] = useAdminViewState("organizations-overrideState", '')
  const [selected, setSelected] = useState<AdminOrganization | null>(null)
  const [allUsers, setAllUsers] = useState(false)
  const opener = useRef<HTMLElement | null>(null)
  const activeFilterCount = [planKey, billingStatus, overrideState].filter(Boolean).length
  const organizations = useInfiniteQuery({
    queryKey: ['admin-account-organizations', query, planKey, billingStatus, overrideState],
    initialPageParam: 0,
    queryFn: ({ pageParam }) => api.adminAccountOrganizations({ query, planKey, billingStatus, overrideState, offset: pageParam, limit: PAGE_SIZE }),
    getNextPageParam: (last) => last.offset + last.items.length < last.total ? last.offset + last.items.length : undefined,
  })
  const rows = organizations.data?.pages.flatMap((page) => page.items) || []
  const total = organizations.data?.pages[0]?.total || 0
  const close = () => { if (!confirmAdminLeave()) return; setSelected(null); setAllUsers(false); requestAnimationFrame(() => opener.current?.focus()) }
  const openOrganization = (organization: AdminOrganization, target: HTMLElement) => { opener.current = target; setSelected(organization) }
  const clear = () => { setPlanKey(''); setBillingStatus(''); setOverrideState('') }
  if (page === 'users') return <PeopleList organizations={rows} currentUserId={currentUserId} />
  return <section id="admin-access-content" className="admin-accounts" aria-labelledby="admin-accounts-title">
    <header><div><span>Accounts</span><h2 id="admin-accounts-title">Organisations</h2><p>People, entitlements and prepaid AI credit in one place.</p></div><button type="button" onClick={(event) => { if (onNavigate) onNavigate('admin-access/users'); else { opener.current = event.currentTarget; setAllUsers(true) } }}>View all platform users</button></header>
    <div className="admin-accounts__toolbar"><input type="search" aria-label="Search organisations" placeholder="Search organisations" value={query} onChange={(event) => setQuery(event.target.value)} /><FilterButton open={filtersOpen} count={activeFilterCount} onClick={() => setFiltersOpen((value) => !value)} /></div>
    {filtersOpen && <div className="admin-accounts__filters" aria-label="Organisation filters"><label>Plan<select value={planKey} onChange={(event) => setPlanKey(event.target.value)}><option value="">All plans</option>{Object.entries(planNames).map(([key, name]) => <option key={key} value={key}>{name}</option>)}</select></label><label>Billing<select value={billingStatus} onChange={(event) => setBillingStatus(event.target.value)}><option value="">Any billing status</option><option value="active">Active</option><option value="trialing">Trialing</option><option value="past_due">Past due</option><option value="none">No subscription</option></select></label><label>Override<select value={overrideState} onChange={(event) => setOverrideState(event.target.value)}><option value="">Any override state</option><option value="active">Active</option><option value="expired">Expired</option><option value="none">No override</option></select></label><button type="button" disabled={!activeFilterCount} onClick={clear}>Clear filters</button></div>}
    <p className="admin-accounts__result-count">{organizations.isLoading ? 'Loading organisations…' : `${total} ${total === 1 ? 'organisation' : 'organisations'}`}</p>
    {organizations.isError && <p role="alert">Organisations could not be loaded. <button onClick={() => void organizations.refetch()}>Try again</button></p>}
    {!organizations.isLoading && !rows.length && <div className="admin-accounts__empty"><strong>No organisations found</strong><span>Try clearing the search or filters.</span></div>}
    {!!rows.length && <div className="admin-organizations-table"><table><thead><tr><th>Organisation</th><th>Plan</th><th>Billing</th><th>AI credit</th><th>Users</th><th><span className="sr-only">Open</span></th></tr></thead><tbody>{rows.map((organization) => <tr key={organization.id}><td data-label="Organisation"><strong>{organization.name}</strong><small>{organization.owner?.email || 'No owner'}</small></td><td data-label="Plan"><span>{organization.plan_name}</span>{organization.entitlement_override?.is_active && <small>Override</small>}</td><td data-label="Billing">{organization.billing?.status.replaceAll('_', ' ') || 'None'}</td><td data-label="AI credit">{money(Math.max(0, organization.usage.credit_balance_usd - organization.usage.credit_reserved_usd))}</td><td data-label="Users">{organization.associated_users ?? organization.organization_members}</td><td><button type="button" aria-label={`Open ${organization.name}`} onClick={(event) => openOrganization(organization, event.currentTarget)}>Open</button></td></tr>)}</tbody></table></div>}
    {organizations.hasNextPage && <button className="admin-accounts__load-more" type="button" disabled={organizations.isFetchingNextPage} onClick={() => void organizations.fetchNextPage()}>{organizations.isFetchingNextPage ? 'Loading…' : 'Load more'}</button>}
    {(selected || allUsers) && <AccountsDrawer organization={selected} allUsers={allUsers} organizations={rows} currentUserId={currentUserId} onClose={close} onOrganizationUpdated={setSelected} />}
  </section>
}
