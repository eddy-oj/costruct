// Test fixture mirroring GET /public/plans for the December 2026 catalogue.
import type { DeploymentType, PlanDeploymentOption, PublicPlan } from './api'

type Prices = Partial<Record<DeploymentType, [number, number]>>

const subscription = (label: string, [monthly, yearly]: [number, number], available: boolean, minimumSeats: number, freeUpTo: number | null): PlanDeploymentOption => ({
  label,
  kind: 'subscription',
  monthly: { amount_usd: monthly, currency: 'usd', pricing_unit: 'editor', minimum_seats: minimumSeats, catalog_version: '2026-12-r3', checkout_available: available },
  yearly: { amount_usd: yearly, currency: 'usd', pricing_unit: 'editor', minimum_seats: minimumSeats, catalog_version: '2026-12-r3', checkout_available: available },
  from_monthly_usd: null,
  checkout_available: available,
  free_up_to_editors: freeUpTo,
})

const free = (label: string, kind: 'trial' | 'free', freeUpTo: number | null): PlanDeploymentOption => ({
  label, kind, monthly: null, yearly: null, from_monthly_usd: null, checkout_available: false, free_up_to_editors: freeUpTo,
})

export function fixturePlan(
  key: PublicPlan['key'],
  overrides: Partial<PublicPlan> = {},
  { prices = {}, selfHostedCheckout = false }: { prices?: Prices; selfHostedCheckout?: boolean } = {},
): PublicPlan {
  const defaults: Record<PublicPlan['key'], { name: string; editors: number | null; seatLimit: number | null; viewers: number | null; projects: number | null; history: number | null; prices: Prices; features: string[] }> = {
    free: { name: 'Evaluation', editors: 1, seatLimit: 1, viewers: 5, projects: 1, history: 5, prices: {}, features: ['One editor', 'Non-production evaluation only'] },
    pro: { name: 'Individual', editors: 1, seatLimit: 1, viewers: null, projects: null, history: 100, prices: { hosted: [6, 60] }, features: ['One editor', 'Unlimited viewers'] },
    team: { name: 'Team', editors: null, seatLimit: 1000, viewers: null, projects: null, history: 200, prices: { hosted: [6, 60], self_hosted: [5, 50] }, features: ['Any number of editors', 'Unlimited viewers'] },
    enterprise: { name: 'Enterprise', editors: null, seatLimit: null, viewers: null, projects: null, history: null, prices: {}, features: ['Same per-editor pricing', 'Support and SLA agreed with you'] },
  }
  const plan = defaults[key]
  const merged = { ...plan.prices, ...prices }
  const contact = (label: string, freeUpTo: number | null): PlanDeploymentOption => ({
    label, kind: 'contact', monthly: null, yearly: null, from_monthly_usd: null, checkout_available: false, free_up_to_editors: freeUpTo,
  })
  const deployments: Record<DeploymentType, PlanDeploymentOption> = key === 'free'
    ? { hosted: free('Costruct-hosted', 'trial', null), self_hosted: free('Self-hosted', 'free', 3) }
    : key === 'enterprise'
      ? { hosted: contact('Costruct-hosted', null), self_hosted: contact('Self-hosted', 3) }
      : {
        hosted: subscription('Costruct-hosted', merged.hosted ?? [0, 0], true, 1, null),
        self_hosted: merged.self_hosted
          ? subscription('Self-hosted', merged.self_hosted, selfHostedCheckout, 4, 3)
          : free('Self-hosted', 'free', 3),
      }
  const order = { free: 0, pro: 1, team: 2, enterprise: 3 }[key]
  return {
    id: key, key, ref_name: key, mode: 'test', name: plan.name, description: `${plan.name} description.`, duration_months: key === 'enterprise' ? 12 : 1,
    price_monthly_usd: merged.hosted?.[0] ?? 0, price_yearly_usd: merged.hosted?.[1] ?? 0,
    max_users: plan.editors === 1 ? 1 : null, max_historical_model_count: plan.history, max_historical_time_period: plan.history === null ? null : key === 'free' ? 30 : 365,
    max_projects: plan.projects, max_viewers_per_project: plan.viewers, included_editor_seats: plan.seatLimit ?? 0, editor_allowance: plan.editors, seat_limit: plan.seatLimit,
    per_seat_price_monthly_usd: null, is_public: true, sort_order: order, self_service: ['pro', 'team'].includes(key), production_use: key !== 'free',
    checkout_available: deployments.hosted.checkout_available, deployments, extra_seat_checkout_available: false,
    limits: { projects: plan.projects, members_per_project: plan.viewers, editors: plan.editors, ai_credits: null }, features: plan.features,
    ...overrides,
  }
}

export const fixtureCatalogue = (options: { selfHostedCheckout?: boolean } = {}): PublicPlan[] =>
  (['free', 'team', 'enterprise'] as const).map((key) => fixturePlan(key, {}, options))
