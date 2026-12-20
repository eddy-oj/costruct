import { onAuthSessionChange, AuthSessionChangedError } from './authSession'
import React from 'react'
import ReactDOM from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { App, preloadPublicRoute } from './App'
import { PRERENDER_DATA_ELEMENT_ID } from './publicPaths'
import './styles.css'
import { ErrorBoundary } from './ErrorBoundary'
import { DialogProvider } from './dialogs/DialogProvider'
import { ThemeProvider } from './theme/ThemeProvider'

const queryClient = new QueryClient({
  defaultOptions: { queries: { staleTime: 15_000, retry: (failures, error) => !(error instanceof AuthSessionChangedError) && failures < 1 } },
})

onAuthSessionChange(() => queryClient.clear())

// Pre-rendered pages carry the query data they were built with. Seeding it
// keeps the first render matching the static markup, and because it is dated
// to the build, React Query refetches current values straight away.
function seedPrerenderedQueries() {
  const element = document.getElementById(PRERENDER_DATA_ELEMENT_ID)
  if (!element?.textContent) return
  try {
    const { renderedAt, queries } = JSON.parse(element.textContent) as { renderedAt: number; queries: Array<{ queryKey: unknown[]; data: unknown }> }
    for (const { queryKey, data } of queries) queryClient.setQueryData(queryKey, data, { updatedAt: renderedAt })
  } catch {
    // Stale or malformed seed data only costs a loading state.
  }
}

const rootElement = document.getElementById('root')!
const mount = () => ReactDOM.createRoot(rootElement).render(
  <React.StrictMode>
    <ThemeProvider>
      <QueryClientProvider client={queryClient}>
        <ErrorBoundary><DialogProvider><App /></DialogProvider></ErrorBoundary>
      </QueryClientProvider>
    </ThemeProvider>
  </React.StrictMode>,
)

if (rootElement.hasAttribute('data-prerendered')) {
  // The static page is already readable, so load its code first and let React
  // replace it in one step instead of flashing a loading screen.
  seedPrerenderedQueries()
  void preloadPublicRoute(window.location.pathname).catch(() => undefined).then(mount)
} else {
  mount()
}
