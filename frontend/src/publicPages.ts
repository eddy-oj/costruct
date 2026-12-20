// Search-facing metadata for the public marketing pages. The build-time
// prerender writes these into each page's <head>, and the client keeps
// document.title in step after in-app navigation.

import type { PublicPagePath } from './publicPaths'

export { PRERENDER_DATA_ELEMENT_ID, type PublicPagePath } from './publicPaths'

export const PUBLIC_ORIGIN = 'https://co-struct.ai'

export interface PublicPageMeta {
  path: PublicPagePath
  title: string
  description: string
  /** Sitemap priority hint; the homepage leads. */
  priority: number
}

export const PUBLIC_PAGES: readonly PublicPageMeta[] = [
  {
    path: '/',
    title: 'co:struct — Govern AI agents, processes and data',
    description: 'co:struct (Costruct) is the open ontology OS: the ontology layer for people, systems, data and AI agents. Own the model in open standards like BPMN 2.0, rent the AI you choose, and let agents deliver through reviewed, signed-off changes, without the lock-in.',
    priority: 1,
  },
  {
    path: '/technical',
    title: 'Technical spec — co:struct',
    description: 'What you can model in co:struct, the standards it reads and writes (BPMN 2.0, DBML, draw.io, SQL DDL), how agents connect over MCP, and how every change is reviewed and versioned.',
    priority: 0.8,
  },
  {
    path: '/pricing',
    title: 'Pricing — co:struct',
    description: 'Fair, published pricing: self-hosted is free for up to 3 editors and $5 per editor beyond that; Costruct-hosted is $6 per editor. Viewers are always free, with no metered projects or MCP requests. Source-available.',
    priority: 0.8,
  },
  {
    path: '/legal/terms',
    title: 'Terms of service — co:struct',
    description: 'The terms that govern access to and use of the co:struct platform, website and related services.',
    priority: 0.2,
  },
  {
    path: '/legal/privacy',
    title: 'Privacy notice — co:struct',
    description: 'How co:struct handles personal information when you use the platform, website and related services.',
    priority: 0.2,
  },
  {
    path: '/legal/cookies',
    title: 'Cookies and storage — co:struct',
    description: 'The browser storage co:struct needs to operate securely, and how optional product analytics are controlled.',
    priority: 0.2,
  },
]

export function publicPageForPath(pathname: string): PublicPageMeta | undefined {
  return PUBLIC_PAGES.find((page) => page.path === pathname)
}
