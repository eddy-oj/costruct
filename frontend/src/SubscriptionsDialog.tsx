import { useEffect, useRef } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api, type BillingOverviewItem, type Organization, type PublicPlan } from './api'
import './SubscriptionsDialog.css'

const PLAN_NAMES: Record<PublicPlan['key'], string> = { free: 'Evaluation', pro: 'Individual', team: 'Team', enterprise: 'Enterprise' }

function titleCase(value: string) {
  return value.replaceAll('_', ' ').replace(/\b\w/g, (letter) => letter.toUpperCase())
}

function money(value: number) {
  return new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' }).format(value)
}

function statusCopy(item: BillingOverviewItem) {
  if (item.cancel_at_period_end) return 'Cancels at period end'
  if (item.status === 'free') return 'Evaluation'
  if (item.status === 'managed') return 'Managed plan'
  return titleCase(item.status)
}

function periodCopy(item: BillingOverviewItem) {
  if (!item.current_period_end) return item.billing_cycle ? `${titleCase(item.billing_cycle)} billing` : 'No renewal date'
  const date = new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'short', year: 'numeric' }).format(new Date(item.current_period_end))
  return `${item.cancel_at_period_end ? 'Access until' : 'Renews'} ${date}`
}

export function SubscriptionsDialog({ organizations, onManage, onClose }: {
  organizations: Organization[]
  onManage: (organization: Organization) => void
  onClose: () => void
}) {
  const dialogRef = useRef<HTMLElement>(null)
  const onCloseRef = useRef(onClose)
  onCloseRef.current = onClose
  const overview = useQuery({ queryKey: ['billing-overview'], queryFn: api.billingOverview })

  useEffect(() => {
    const dialog = dialogRef.current
    const previouslyFocused = document.activeElement instanceof HTMLElement ? document.activeElement : null
    dialog?.focus()
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        onCloseRef.current()
        return
      }
      if (event.key !== 'Tab' || !dialog) return
      const focusable = Array.from(dialog.querySelectorAll<HTMLElement>('button:not(:disabled), [href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])'))
        .filter((element) => !element.hidden && element.getAttribute('aria-hidden') !== 'true')
      const first = focusable[0]
      const last = focusable.at(-1)
      if (!first || !last) {
        event.preventDefault()
        dialog.focus()
      } else if (event.shiftKey && (document.activeElement === first || document.activeElement === dialog)) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault()
        first.focus()
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => {
      window.removeEventListener('keydown', handleKeyDown)
      previouslyFocused?.focus()
    }
  }, [])

  return <div className="subscriptions-dialog-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose() }}>
    <section ref={dialogRef} className="subscriptions-dialog" role="dialog" aria-modal="true" aria-labelledby="subscriptions-dialog-title" tabIndex={-1}>
      <header className="subscriptions-dialog__header">
        <div><small>ACCOUNT BILLING</small><h2 id="subscriptions-dialog-title">Subscriptions</h2><p>Plans and prepaid AI credit across all your organisations.</p></div>
        <button type="button" aria-label="Close subscriptions" onClick={onClose}>×</button>
      </header>
      <div className="subscriptions-dialog__body">
        {overview.isLoading && <div className="subscriptions-dialog__state" aria-live="polite"><span className="subscriptions-dialog__spinner" />Loading your subscriptions…</div>}
        {overview.isError && <div className="subscriptions-dialog__state" role="alert"><strong>Subscriptions could not be loaded</strong><span>{(overview.error as Error).message}</span><button type="button" onClick={() => void overview.refetch()}>Try again</button></div>}
        {overview.data?.length === 0 && <div className="subscriptions-dialog__state"><strong>No organisations yet</strong><span>Your subscriptions will appear here when you join an organisation.</span></div>}
        {overview.data?.map((item) => {
          const organization = organizations.find((candidate) => candidate.id === item.organization_id)
          const externallyManaged = item.plan_source === 'manual' && item.plan_key === 'enterprise'
          const canManage = item.can_manage && Boolean(organization) && !externallyManaged
          const paid = item.plan_key !== 'free'
          return <article className="subscription-card" key={item.organization_id}>
            <div className="subscription-card__identity">
              <span>{item.organization_name.slice(0, 1).toUpperCase()}</span>
              <div><small>{titleCase(item.role)}</small><h3>{item.organization_name}</h3></div>
              <b className={`is-${item.status}`}>{statusCopy(item)}</b>
            </div>
            <dl>
              <div><dt>Plan</dt><dd>{item.deployment_type === 'self_hosted' ? 'Self-hosted licence' : PLAN_NAMES[item.plan_key] ?? titleCase(item.plan_key)}</dd></div>
              <div><dt>Subscription</dt><dd>{periodCopy(item)}</dd></div>
              <div><dt>Available AI credit</dt><dd>{money(item.credits.available_usd)}</dd></div>
            </dl>
            <footer>
              {canManage
                ? <><p>{paid ? 'Change plan, payment method or cancellation in billing.' : 'Upgrade this organisation or add prepaid AI credit.'}</p><button type="button" onClick={() => onManage(organization!)}>{paid && item.portal_available ? 'Manage subscription' : 'Upgrade or add credit'} <span>→</span></button></>
                : <p>{externallyManaged ? 'This enterprise plan is managed by the platform team.' : 'Managed by an organisation owner or administrator.'}</p>}
            </footer>
          </article>
        })}
      </div>
      <footer className="subscriptions-dialog__footer"><span>Plan access belongs to each organisation, not the individual account.</span><button type="button" onClick={onClose}>Done</button></footer>
    </section>
  </div>
}
