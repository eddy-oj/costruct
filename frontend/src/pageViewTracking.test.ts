import { afterEach, beforeEach, expect, it, vi } from 'vitest'

const sent = () => vi.mocked(fetch).mock.calls.map(([url, init]) => ({ url, body: JSON.parse(String((init as RequestInit).body)) }))

beforeEach(() => {
  vi.resetModules()
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 202 })))
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  window.history.replaceState({}, '', '/')
})

it('logs the first page as an arrival with its referring site, then every page, including app pages, as onward views', async () => {
  vi.spyOn(document, 'referrer', 'get').mockReturnValue('https://www.google.com/search?q=costruct')
  const { trackPageView } = await import('./api')

  trackPageView('/')
  trackPageView('/')
  trackPageView('/pricing')
  trackPageView('/projects')
  trackPageView('/projects/7b1e/boards/91aa')
  trackPageView('/auth/social/complete')

  expect(sent()).toEqual([
    { url: '/api/v1/analytics/page-views', body: { path: '/', entrance: true, source: 'www.google.com', consent: 'unset' } },
    { url: '/api/v1/analytics/page-views', body: { path: '/pricing', entrance: false, consent: 'unset' } },
    { url: '/api/v1/analytics/page-views', body: { path: '/projects', entrance: false, consent: 'unset' } },
    // Board routes are normalised so no project or board ID is sent.
    { url: '/api/v1/analytics/page-views', body: { path: '/projects/board', entrance: false, consent: 'unset' } },
  ])
  expect(vi.mocked(fetch).mock.calls[0][1]).toMatchObject({ method: 'POST', credentials: 'omit' })
})

it('prefers a campaign tag and never treats a visit that began in the app as an arrival', async () => {
  window.history.replaceState({}, '', '/?utm_source=linkedin')
  const first = await import('./api')
  first.trackPageView('/')
  expect(sent()[0].body).toEqual({ path: '/', entrance: true, source: 'linkedin', consent: 'unset' })

  vi.resetModules()
  vi.mocked(fetch).mockClear()
  const second = await import('./api')
  second.trackPageView('/projects')
  second.trackPageView('/pricing')
  // The app page is still the arrival, so the public page that follows is onward.
  expect(sent().map((call) => call.body)).toEqual([
    { path: '/projects', entrance: true, source: 'linkedin', consent: 'unset' },
    { path: '/pricing', entrance: false, consent: 'unset' },
  ])
})


it('records the privacy-banner choice and links a signed-in view to the account', async () => {
  localStorage.setItem('costruct-privacy-consent', 'essential')
  const api = await import('./api')
  api.setAccessToken('access-token-for-test')
  api.trackPageView('/pricing')
  localStorage.setItem('costruct-privacy-consent', 'analytics')
  api.trackPageView('/technical')
  localStorage.removeItem('costruct-privacy-consent')
  api.setAccessToken('')
  expect(sent().map((call) => call.body.consent)).toEqual(['declined', 'granted'])
  expect(vi.mocked(fetch).mock.calls[0][1]).toMatchObject({ headers: { Authorization: 'Bearer access-token-for-test' } })
})
