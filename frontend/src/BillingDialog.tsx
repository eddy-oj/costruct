import { useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, type BillingCycle, type CreditPack, type DeploymentType, type Organization, type PaidPlanKey, type PublicPlan } from './api'
import './BillingDialog.css'

type PaidPlan = PaidPlanKey
type BillingNotice = 'success' | 'cancelled'

const PLAN_NAMES: Record<PublicPlan['key'], string> = { free: 'Evaluation', pro: 'Individual', team: 'Team', enterprise: 'Enterprise' }
const DEPLOYMENT_NAMES: Record<DeploymentType, string> = { hosted: 'Costruct-hosted', self_hosted: 'Self-hosted licence' }

const PROCESSING_STATUSES = new Set(['checkout_pending', 'checkout_completed'])
const ENTITLED_STATUSES = new Set(['active', 'trialing', 'past_due'])

function money(value: number) {
  return new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', minimumFractionDigits: value % 1 ? 2 : 0 }).format(value)
}

function planOption(plan: PublicPlan | undefined, deployment: DeploymentType, cycle: BillingCycle) {
  return plan?.deployments?.[deployment]?.[cycle] ?? null
}

function planPrice(plan: PublicPlan | undefined, deployment: DeploymentType, cycle: BillingCycle) {
  return planOption(plan, deployment, cycle)?.amount_usd ?? 0
}

function downloadJson(filename: string, value: unknown) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], { type: 'application/json' }))
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.click()
  URL.revokeObjectURL(url)
}

function friendlyError(error: Error | null) {
  if (!error) return ''
  if (error.message === 'checkout_already_pending') return 'This checkout is already being processed. Please check its status instead of paying again.'
  if (error.message === 'subscription_already_active') return 'This workspace already has an active subscription.'
  if (error.message === 'stripe_subscription_cancellation_failed') return 'We could not schedule the cancellation. Your subscription is still active; please try again.'
  if (error.message === 'billing_reconciliation_failed') return 'We could not confirm the Stripe payment yet. Please do not pay again; use Check again below.'
  if (error.message === 'self_hosted_seats_below_minimum') return 'Self-hosted teams of up to 3 editors are free. A licence starts at 4 editors.'
  if (error.message === 'editor_seats_below_editors_in_use') return 'Choose at least as many seats as there are editors in this workspace, or change some editors to viewers first.'
  if (error.message === 'editor_seats_exceed_plan') return 'That many editors needs Team, which has no editor cap. For more than 1,000 seats, contact us.'
  if (error.message === 'stripe_seat_change_failed') return 'We could not change your seats. Nothing was charged; please try again.'
  if (error.message === 'self_hosted_checkout_unavailable') return 'Self-hosted licences are not on sale online yet. Nothing was charged. Contact us to arrange a production licence.'
  if (error.message === 'self_hosted_licence_signing_unavailable') return 'Your licence is recorded, but the licence file cannot be issued right now. Please try again shortly or contact support.'
  return error.message
}

function PlanChoice({ plan, selected, deployment, cycle, onSelect }: {
  plan: PublicPlan
  selected: boolean
  deployment: DeploymentType
  cycle: BillingCycle
  onSelect: () => void
}) {
  const editors = plan.editor_allowance === 1 ? 'One editor' : `Up to ${plan.editor_allowance} editors`
  return <label className="billing-choice">
    <input type="radio" name="billing-plan" value={plan.key} checked={selected} onChange={onSelect} />
    <span><strong>{plan.name}</strong><small>{editors} · unlimited viewers</small></span>
    <b>{money(planPrice(plan, deployment, cycle))}<small>{planOption(plan, deployment, cycle)?.pricing_unit === 'editor' ? 'per editor' : 'per workspace'} / {cycle === 'yearly' ? 'year' : 'month'}</small></b>
  </label>
}

function CreditChoice({ pack, selected, onSelect }: {
  pack: CreditPack
  selected: boolean
  onSelect: () => void
}) {
  return <label className={`billing-choice billing-choice--credit${!pack.checkout_available ? ' billing-choice--disabled' : ''}`}>
    <input type="radio" name="billing-credit" value={pack.id} checked={selected} disabled={!pack.checkout_available} onChange={onSelect} />
    <span><strong>{pack.name}</strong><small>{money(pack.credit_amount_usd)} of prepaid AI usage</small></span>
    <b>{money(pack.price_usd)}<small>one-time</small></b>
  </label>
}

export function BillingDialog({ organization, initialPlan = 'team', initialDeployment = 'hosted', initialCycle = 'monthly', initialCreditPackId = '', checkoutSessionId = '', returnTo = '', notice, onClose }: {
  organization: Organization
  initialPlan?: PaidPlan
  initialDeployment?: DeploymentType
  initialCycle?: BillingCycle
  initialCreditPackId?: string
  checkoutSessionId?: string
  returnTo?: string
  notice?: BillingNotice
  onClose: () => void
}) {
  const queryClient = useQueryClient()
  const dialogRef = useRef<HTMLElement>(null)
  const confirmationRecorded = useRef(false)
  const checkoutStarting = useRef(false)
  const [plan, setPlan] = useState<PaidPlan>(initialPlan)
  const [deployment, setDeployment] = useState<DeploymentType>(initialDeployment)
  const [cycle, setCycle] = useState<BillingCycle>(initialCycle)
  const [seatChoice, setSeatChoice] = useState<number | null>(null)
  const [seatDraft, setSeatDraft] = useState<number | null>(null)
  const [creditPackId, setCreditPackId] = useState(initialCreditPackId)
  const [confirmationDelayed, setConfirmationDelayed] = useState(false)
  const [confirmingCancellation, setConfirmingCancellation] = useState(false)
  const returningFromCheckout = notice === 'success' || notice === 'cancelled'
  const billing = useQuery({
    queryKey: ['billing', organization.id],
    queryFn: () => returningFromCheckout
      ? api.reconcileBillingCheckout(organization.id, checkoutSessionId, notice === 'cancelled')
      : api.billingStatus(organization.id),
    retry: notice === 'success' ? 2 : 1,
    refetchInterval: (query) => {
      const pendingStatus = query.state.data?.subscription?.status
      return notice === 'success' && !confirmationDelayed && (!pendingStatus || PROCESSING_STATUSES.has(pendingStatus)) ? 2_500 : false
    },
  })
  const plans = useQuery({ queryKey: ['public-plans'], queryFn: api.publicPlans })
  const packs = useQuery({ queryKey: ['public-credit-packs'], queryFn: api.publicCreditPacks })
  const subscription = billing.data?.subscription
  const status = subscription?.status || ''
  const active = ENTITLED_STATUSES.has(status)
  const processing = PROCESSING_STATUSES.has(status) || (notice === 'success' && (!billing.data || billing.isFetching))
  const confirmed = notice === 'success' && active && !billing.isFetching
  const selectedPlan = plans.data?.find((item) => item.key === plan)
  const selectedPack = packs.data?.find((item) => item.id === creditPackId)
  const selfHosted = deployment === 'self_hosted'
  // A self-hosted licence is a separate production purchase; AI credit
  // belongs to the Costruct-hosted workspace and is not bundled with it.
  const creditPackForCheckout = selfHosted && !active ? undefined : selectedPack
  const selectedOption = planOption(selectedPlan, deployment, cycle)
  const perEditor = selectedOption?.pricing_unit === 'editor'
  const editorsInUse = Math.max(1, billing.data?.editors_in_use ?? 1)
  const editorCap = selectedPlan?.seat_limit ?? selectedPlan?.editor_allowance ?? 1
  // A self-hosted licence covers every editor from the fourth; hosted plans
  // charge for at least the editors already in this workspace.
  const seatFloor = selfHosted ? (selectedOption?.minimum_seats ?? 4) : editorsInUse
  const seats = perEditor ? Math.min(Math.max(seatChoice ?? seatFloor, seatFloor), editorCap) : 1
  const seatsFit = !perEditor || seatFloor <= editorCap
  const subscriptionAmount = active ? 0 : planPrice(selectedPlan, deployment, cycle) * seats
  const creditAmount = creditPackForCheckout?.price_usd || 0
  const dueToday = subscriptionAmount + creditAmount
  const subscribedPlanKey = subscription?.plan_key
  const subscribedDeployment = subscription?.deployment_type || 'hosted'
  const currentPlanName = active && subscribedPlanKey
    ? `${PLAN_NAMES[subscribedPlanKey]}${subscribedDeployment === 'self_hosted' ? ' · self-hosted licence' : ''}`
    : billing.data?.plan_key ? PLAN_NAMES[billing.data.plan_key] : organization.plan_name
  const licence = billing.data?.self_hosted_licence
  const subscribedSelfHosted = subscribedDeployment === 'self_hosted'
  const seatChangeFloor = subscribedSelfHosted ? 4 : editorsInUse
  // AI credit belongs to the Costruct-hosted workspace.
  const showCredits = active ? subscribedDeployment === 'hosted' : !selfHosted

  const portal = useMutation({
    mutationFn: () => api.createBillingPortal(organization.id),
    onSuccess: (result) => { window.location.assign(result.url) },
  })
  const cancellation = useMutation({
    mutationFn: () => api.cancelBillingSubscription(organization.id),
    onSuccess: (result) => {
      queryClient.setQueryData(['billing', organization.id], result)
      void queryClient.invalidateQueries({ queryKey: ['organizations'] })
      void queryClient.invalidateQueries({ queryKey: ['billing-overview'] })
      setConfirmingCancellation(false)
    },
  })
  const checkout = useMutation({
    mutationFn: () => active
      ? api.createCreditCheckout(organization.id, creditPackId, returnTo)
      : api.createBillingCheckout(organization.id, {
        plan_key: plan,
        deployment_type: deployment,
        billing_cycle: cycle,
        ...(perEditor ? { editor_seats: seats } : {}),
        ...(creditPackForCheckout ? { credit_pack_id: creditPackForCheckout.id } : {}),
        ...(returnTo ? { return_to: returnTo } : {}),
      }),
    onSuccess: (result) => { window.location.assign(result.url) },
  })
  const seatChange = useMutation({
    mutationFn: (editorSeats: number) => api.updateEditorSeats(organization.id, editorSeats),
    onSuccess: (result) => {
      queryClient.setQueryData(['billing', organization.id], result)
      void queryClient.invalidateQueries({ queryKey: ['organizations'] })
      setSeatDraft(null)
    },
  })
  const licenceDownload = useMutation({
    mutationFn: () => api.selfHostedLicence(organization.id),
    onSuccess: (signed) => downloadJson(`costruct-licence-${organization.id}.json`, signed),
  })
  const error = friendlyError((checkout.error || portal.error || cancellation.error || seatChange.error || licenceDownload.error || billing.error) as Error | null)
  const busy = checkout.isPending || portal.isPending || cancellation.isPending
  const selectedOptionAvailable = Boolean(planOption(selectedPlan, deployment, cycle)?.checkout_available)
  const checkoutDisabled = busy
    || !billing.data?.billing_enabled
    || processing
    || (!active && (!selectedOptionAvailable || !seatsFit))
    || (active && (!showCredits || !selectedPack?.checkout_available))

  const paidPlans = useMemo(
    () => (plans.data || []).filter((item): item is PublicPlan & { key: PaidPlan } => item.key === 'team' && item.deployments?.[deployment]?.kind === 'subscription'),
    [deployment, plans.data],
  )

  useEffect(() => {
    // Team is the only plan sold online; it starts at one editor.
    if (!active && plan !== 'team') setPlan('team')
  }, [active, plan])

  useEffect(() => {
    dialogRef.current?.focus()
    const close = (event: KeyboardEvent) => { if (event.key === 'Escape') onClose() }
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [onClose])

  useEffect(() => {
    if (!processing || notice !== 'success' || confirmationDelayed) return
    const timer = window.setTimeout(() => setConfirmationDelayed(true), 30_000)
    return () => window.clearTimeout(timer)
  }, [confirmationDelayed, notice, processing])

  useEffect(() => {
    if (!confirmed || confirmationRecorded.current) return
    confirmationRecorded.current = true
    void queryClient.invalidateQueries({ queryKey: ['organizations'] })
    void queryClient.invalidateQueries({ queryKey: ['billing-overview'] })
  }, [confirmed, queryClient])

  const retryConfirmation = () => {
    setConfirmationDelayed(false)
    void billing.refetch()
  }

  const startCheckout = () => {
    if (checkoutStarting.current || checkoutDisabled) return
    checkoutStarting.current = true
    checkout.mutate(undefined, { onSettled: () => { checkoutStarting.current = false } })
  }

  return <div className="billing-dialog-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose() }}>
    <section ref={dialogRef} tabIndex={-1} className="billing-dialog" role="dialog" aria-modal="true" aria-labelledby="billing-title" aria-busy={billing.isLoading || busy}>
      <header className="billing-dialog__header">
        <div><span>Secure checkout</span><h2 id="billing-title">{active ? 'Billing for' : 'Upgrade'} {organization.name}</h2><p>{active ? 'Manage your subscription or make a deliberate one-time AI credit purchase.' : 'Choose your workspace plan and optional AI credit, then pay once through Stripe.'}</p></div>
        <div className="billing-dialog__header-actions"><small><i aria-hidden="true">✓</i> Stripe checkout</small><button type="button" aria-label="Close checkout" onClick={onClose}>×</button></div>
      </header>

      {notice === 'cancelled' && <div className="billing-banner billing-banner--neutral" role="status"><span aria-hidden="true">↩</span><div><strong>Checkout cancelled</strong><p>No payment was taken. Your selections are ready if you want to try again.</p></div></div>}

      {(processing || (notice === 'success' && billing.isError)) && <section className="billing-confirmation billing-confirmation--pending" role="status" aria-live="polite">
        <span className="billing-confirmation__spinner" aria-hidden="true" />
        <div>
          <small>Payment submitted</small>
          <h3>{confirmationDelayed || billing.isError ? 'Confirmation is taking longer than expected' : 'Activating your purchase…'}</h3>
          <p>{confirmationDelayed || billing.isError ? 'Please do not pay again. Your Stripe payment is safe; we just need to refresh its status.' : 'We are checking the completed Stripe session and updating your workspace. Please do not pay again while we confirm it.'}</p>
          {(confirmationDelayed || billing.isError) && <button type="button" disabled={billing.isFetching} onClick={retryConfirmation}>{billing.isFetching ? 'Checking…' : 'Check again'}</button>}
        </div>
      </section>}

      {confirmed && billing.data && <section className="billing-confirmation billing-confirmation--complete" role="status" aria-live="polite">
        <span aria-hidden="true">✓</span>
        <div><small>Payment confirmed</small><h3>{currentPlanName} is active</h3><p>Your workspace has been updated. You now have <strong>{money(billing.data.credits.available_usd)}</strong> of AI credit available.</p><div>{billing.data.return_to ? <a className="billing-confirmation__return" href={billing.data.return_to}>Return to project</a> : <button type="button" onClick={onClose}>Done</button>}{subscription?.portal_available && <button type="button" className="secondary" disabled={portal.isPending} onClick={() => portal.mutate()}>{portal.isPending ? 'Opening…' : 'Payment & invoices'}</button>}</div></div>
      </section>}

      {billing.isLoading && !processing && <div className="billing-loading" role="status"><span />Loading your billing account…</div>}
      {billing.isError && notice !== 'success' && <div className="billing-banner billing-banner--error" role="alert"><span>!</span><div><strong>Billing could not be loaded</strong><p>{error || 'Please try again.'}</p><button type="button" onClick={() => void billing.refetch()}>Retry</button></div></div>}

      {billing.data && !processing && !confirmed && <>
        <section className="billing-account" aria-label="Current billing account">
          <div><small>Workspace</small><strong>{organization.name}</strong></div>
          <div><small>Current plan</small><strong>{currentPlanName}</strong></div>
          <div><small>AI credit available</small><strong>{money(billing.data.credits.available_usd)}</strong></div>
          <span className={`billing-account__status billing-account__status--${active ? 'active' : 'inactive'}`}>{subscription?.cancel_at_period_end ? 'Cancels at period end' : active ? status.replaceAll('_', ' ') : 'Ready to upgrade'}</span>
        </section>

        {!billing.data.billing_enabled && <div className="billing-banner billing-banner--error" role="alert"><span>!</span><div><strong>Checkout unavailable</strong><p>Stripe billing is not configured in this environment.</p></div></div>}

        {billing.data.billing_enabled && <div className="billing-checkout">
          <div className="billing-checkout__options">
            {licence && <section className="billing-step billing-licence" aria-labelledby="billing-licence-title">
              <header><span>{licence.status === 'active' ? '✓' : '·'}</span><div><small>Production licence</small><h3 id="billing-licence-title">Self-hosted {PLAN_NAMES[licence.plan_key]} licence</h3></div></header>
              <p>{licence.status === 'active' ? 'Active.' : 'Ended.'} {licence.updates_covered_until ? `Releases published up to ${new Date(licence.updates_covered_until).toLocaleDateString()} are covered${licence.status === 'active' ? ' so far' : ' and remain licensed for production use'}.` : 'Coverage begins once the first payment is confirmed.'} The licence file is checked offline; your deployment never reports usage to Costruct.</p>
              <button type="button" disabled={licenceDownload.isPending} onClick={() => licenceDownload.mutate()}>{licenceDownload.isPending ? 'Preparing…' : 'Download licence file'}</button>
            </section>}
            {active ? <section className="billing-step billing-step--current">
              <header><span>✓</span><div><small>Subscription</small><h3>{currentPlanName} is active</h3></div></header>
              <div className="billing-current-plan"><div><strong>{currentPlanName}</strong><small>{subscription?.billing_cycle} billing{subscription?.current_period_end ? ` · ${subscription.cancel_at_period_end ? 'access until' : 'renews'} ${new Date(subscription.current_period_end).toLocaleDateString()}` : ''}</small></div><div className="billing-current-plan__actions">{subscription?.portal_available && <button type="button" disabled={busy} onClick={() => portal.mutate()}>{portal.isPending ? 'Opening…' : 'Payment & invoices'}</button>}{!subscription?.cancel_at_period_end && <button type="button" className="danger" disabled={busy} onClick={() => setConfirmingCancellation(true)}>Cancel subscription</button>}</div></div>
              {confirmingCancellation && <div className="billing-cancellation-confirmation" role="group" aria-label="Confirm subscription cancellation"><p>Cancel renewal? You will keep full {currentPlanName} access until the end of the current billing period{subscription?.current_period_end ? ` on ${new Date(subscription.current_period_end).toLocaleDateString()}` : ''}.</p><div><button type="button" disabled={cancellation.isPending} onClick={() => setConfirmingCancellation(false)}>Keep subscription</button><button type="button" className="danger" disabled={cancellation.isPending} onClick={() => cancellation.mutate()}>{cancellation.isPending ? 'Scheduling…' : 'Confirm cancellation'}</button></div></div>}
              {subscription?.cancel_at_period_end && <p className="billing-cancellation-scheduled" role="status">Cancellation scheduled. Full {currentPlanName} access remains available until the end of your current billing period{subscription.current_period_end ? ` on ${new Date(subscription.current_period_end).toLocaleDateString()}` : ''}.{subscribedDeployment === 'self_hosted' ? ' You can keep running, in production, every release covered while you paid. Later versions and updates need an active licence.' : ''}</p>}
              {subscription?.pricing_unit === 'editor' && subscription.editor_seats != null && <div className="billing-seats" role="group" aria-label="Editor seats">
                <p><strong>{subscription.editor_seats} editor {subscription.editor_seats === 1 ? 'seat' : 'seats'}</strong>{subscribedSelfHosted ? ' on your self-hosted licence · $5' : ` · ${editorsInUse} in use · $6`} per editor per {subscription.billing_cycle === 'yearly' ? 'month, billed yearly' : 'month'}. Viewers are free.</p>
                <label>Editor seats<input type="number" min={seatChangeFloor} max={1000} value={seatDraft ?? subscription.editor_seats} onChange={(event) => setSeatDraft(Number(event.target.value) || seatChangeFloor)} /></label>
                {seatDraft != null && seatDraft !== subscription.editor_seats && <p className="billing-seats__note">{seatDraft > subscription.editor_seats ? `Adding ${seatDraft - subscription.editor_seats} ${seatDraft - subscription.editor_seats === 1 ? 'seat' : 'seats'} is charged pro rata on your next invoice.` : 'Removing seats takes effect from your next renewal; the current period is not refunded.'}{seatDraft > 1 && subscription.plan_key === 'pro' ? ' More than one editor moves this workspace to Team at the same $6 per editor.' : ''}</p>}
                <button type="button" disabled={busy || seatChange.isPending || seatDraft == null || seatDraft === subscription.editor_seats || seatDraft < seatChangeFloor || seatDraft > 1000} onClick={() => seatDraft != null && seatChange.mutate(seatDraft)}>{seatChange.isPending ? 'Updating…' : 'Update seats'}</button>
              </div>}
            </section> : <section className="billing-step" aria-labelledby="billing-plan-title">
              <header><span>1</span><div><small>Workspace subscription</small><h3 id="billing-plan-title">Choose a plan</h3></div></header>
              <div className="billing-cycle billing-deployment" role="group" aria-label="Deployment"><button type="button" aria-pressed={deployment === 'hosted'} onClick={() => setDeployment('hosted')}>Costruct-hosted</button><button type="button" aria-pressed={deployment === 'self_hosted'} onClick={() => setDeployment('self_hosted')}>Self-hosted</button></div>
              {selfHosted && !selectedOptionAvailable && <p className="billing-deployment-note" role="status">Self-hosted production licences are not on sale online yet. Nothing will be charged here. Contact us to arrange a licence, or choose Costruct-hosted.</p>}
              <div className="billing-plan-choices">{paidPlans.map((item) => <PlanChoice key={item.key} plan={item} selected={plan === item.key} deployment={deployment} cycle={cycle} onSelect={() => setPlan(item.key)} />)}</div>
              {perEditor && (seatsFit
                ? editorCap > 1 && <label className="billing-seats billing-seats--checkout">Editor seats<input type="number" min={seatFloor} max={editorCap} value={seats} onChange={(event) => setSeatChoice(Number(event.target.value) || seatFloor)} /><small>{selfHosted ? 'Teams of up to 3 editors need no licence. A licence covers every editor in your deployment, from 4. Viewers are free.' : `${editorsInUse} ${editorsInUse === 1 ? 'editor is' : 'editors are'} already in this workspace. Team has no editor cap. Viewers are free.`}</small></label>
                : <p className="billing-deployment-note" role="status">This workspace already has {editorsInUse} editors, more than {selectedPlan?.name} allows. Choose a larger plan, or change some editors to viewers first.</p>)}
              <div className="billing-cycle" role="group" aria-label="Billing cycle"><button type="button" aria-pressed={cycle === 'monthly'} onClick={() => setCycle('monthly')}>Monthly</button><button type="button" aria-pressed={cycle === 'yearly'} onClick={() => setCycle('yearly')}>Yearly <small>2 months included</small></button></div>
            </section>}

            {showCredits && <section className="billing-step" aria-labelledby="billing-credit-title">
              <header><span>{active ? '1' : '2'}</span><div><small>One-time add-on</small><h3 id="billing-credit-title">{active ? 'Add AI credit' : 'Add AI credit (optional)'}</h3></div></header>
              <p>AI usage is prepaid and never renews automatically. Your balance stays with this workspace.</p>
              {!active && <label className="billing-choice billing-choice--none"><input type="radio" name="billing-credit" value="" checked={!creditPackId} onChange={() => setCreditPackId('')} /><span><strong>No AI credit today</strong><small>You can add a top-up later</small></span><b>{money(0)}</b></label>}
              <div className="billing-credit-choices">{packs.data?.map((pack) => <CreditChoice key={pack.id} pack={pack} selected={creditPackId === pack.id} onSelect={() => setCreditPackId(pack.id)} />)}</div>
              {packs.isLoading && <p role="status">Loading credit options…</p>}
              {packs.isError && <p role="alert">AI credit options could not be loaded.</p>}
            </section>}
          </div>

          <aside className="billing-summary" aria-labelledby="billing-summary-title">
            <header><small>Your order</small><h3 id="billing-summary-title">Order summary</h3></header>
            <div className="billing-summary__workspace"><span>Billing workspace</span><strong>{organization.name}</strong></div>
            <div className="billing-summary__lines">
              {!active && <div><span><strong>{selectedPlan?.name || PLAN_NAMES[plan]}</strong><small>{DEPLOYMENT_NAMES[deployment]} · {cycle === 'yearly' ? 'annual' : 'monthly'} · {perEditor ? `${seats} ${seats === 1 ? 'editor' : 'editors'} × ${money(planPrice(selectedPlan, deployment, cycle))}` : 'per workspace'}</small></span><b>{money(subscriptionAmount)}</b></div>}
              {creditPackForCheckout && <div><span><strong>{creditPackForCheckout.name}</strong><small>{money(creditPackForCheckout.credit_amount_usd)} AI credit · one-time</small></span><b>{money(creditPackForCheckout.price_usd)}</b></div>}
              {active && showCredits && !selectedPack && <p>Select an AI credit pack to continue.</p>}
              {active && !showCredits && <p>Your self-hosted licence is managed above. AI credit applies to Costruct-hosted workspaces.</p>}
            </div>
            <div className="billing-summary__total"><span><strong>Due today</strong><small>{!active ? `Then ${money(subscriptionAmount)} per ${cycle === 'yearly' ? 'year' : 'month'}${perEditor ? ` for ${seats} ${seats === 1 ? 'editor' : 'editors'}` : ' per workspace'}` : 'One-time payment'}</small></span><b>{money(dueToday)}</b></div>
            <button className="billing-summary__checkout" type="button" disabled={checkoutDisabled} onClick={startCheckout}>{checkout.isPending ? 'Opening Stripe…' : active && !selectedPack ? 'Select AI credit' : `Continue to secure payment · ${money(dueToday)}`}</button>
            <p className="billing-summary__security"><span aria-hidden="true">▣</span> Card details are entered securely on Stripe and never touch co:struct.</p>
            {error && <p className="billing-summary__error" role="alert">{error}</p>}
          </aside>
        </div>}
      </>}
    </section>
  </div>
}
