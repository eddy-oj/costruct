// Build-time entry for scripts/prerender-public-pages.mjs. It renders each
// public page the way App does for a signed-out visitor, so crawlers that do
// not run JavaScript still receive the page's content.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactElement } from 'react'
import type { CreditPack, PublicPlan } from '../api'
import { LegalPage } from '../LegalPage'
import { PricingPage, PUBLIC_CREDIT_PACKS_QUERY_KEY, PUBLIC_PLANS_QUERY_KEY } from '../PricingPage'
import { PublicHome } from '../PublicHome'
import type { PublicPagePath } from '../publicPages'
import { specRows, TechnicalSpecPage } from '../TechnicalSpecPage'

export { PRERENDER_DATA_ELEMENT_ID, PUBLIC_ORIGIN, PUBLIC_PAGES } from '../publicPages'
export { specRows }

export interface PrerenderCatalogue {
  plans?: PublicPlan[]
  creditPacks?: CreditPack[]
}

export interface PrerenderedPage {
  element: ReactElement
  /** Query data the client seeds so its first render matches the markup. */
  queries: Array<{ queryKey: readonly unknown[]; data: unknown }>
  /** Source modules whose built CSS and JS the page needs up front. */
  modules: string[]
}

const noop = () => undefined

export function prerenderPublicPage(path: PublicPagePath, catalogue: PrerenderCatalogue): PrerenderedPage {
  const queries: PrerenderedPage['queries'] = []
  if (path === '/pricing') {
    if (catalogue.plans) queries.push({ queryKey: PUBLIC_PLANS_QUERY_KEY, data: catalogue.plans })
    if (catalogue.creditPacks) queries.push({ queryKey: PUBLIC_CREDIT_PACKS_QUERY_KEY, data: catalogue.creditPacks })
  }
  const queryClient = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } })
  for (const { queryKey, data } of queries) queryClient.setQueryData(queryKey, data)

  const page = (() => {
    switch (path) {
      case '/':
        return { node: <PublicHome onSignIn={noop} onRegister={noop} onNavigate={noop} />, modules: ['src/ProcessMap3d.tsx', 'src/ReworkRiskCalculator.tsx', 'src/WhatYouCanSpec.tsx', 'src/OpenByDesign.tsx'] }
      case '/pricing':
        return { node: <PricingPage user={null} onNavigate={noop} onSignIn={noop} onRegister={noop} onDashboard={noop} />, modules: ['src/PricingPage.tsx'] }
      case '/technical':
        return { node: <TechnicalSpecPage onNavigate={noop} onSignIn={noop} onRegister={noop} />, modules: ['src/TechnicalSpecPage.tsx'] }
      case '/legal/terms':
      case '/legal/privacy':
      case '/legal/cookies':
        return { node: <LegalPage kind={path.slice('/legal/'.length) as 'terms' | 'privacy' | 'cookies'} onBack={noop} onNavigate={noop} />, modules: ['src/LegalPage.tsx'] }
    }
  })()

  return { element: <QueryClientProvider client={queryClient}>{page.node}</QueryClientProvider>, queries, modules: page.modules }
}
