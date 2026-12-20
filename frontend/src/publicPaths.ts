// Kept apart from publicPages.ts so the main bundle carries only these paths,
// not the search metadata the build-time prerender needs.

export const PUBLIC_PAGE_PATHS = ['/', '/pricing', '/technical', '/legal/terms', '/legal/privacy', '/legal/cookies'] as const
export type PublicPagePath = typeof PUBLIC_PAGE_PATHS[number]

export const PRERENDER_DATA_ELEMENT_ID = 'costruct-prerender-data'

export function isPublicPagePath(pathname: string): pathname is PublicPagePath {
  return (PUBLIC_PAGE_PATHS as readonly string[]).includes(pathname)
}
