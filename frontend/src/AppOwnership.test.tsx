import { StrictMode } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { App } from './App'
import { api, AUTH_EXPIRED_EVENT, getAccessToken, setAccessToken, type CurrentUser } from './api'
import { DialogProvider } from './dialogs/DialogProvider'

vi.mock('./PublicHome', () => ({ PublicHome: () => <main>Public home</main> }))
vi.mock('./ProjectsHome', () => ({ ProjectsHome: ({ user }: { user: CurrentUser }) => <main>Private projects for {user.id}</main> }))
const token = (id: string) => `header.${btoa(JSON.stringify({ sub: id }))}.signature`
const userA = { id: 'A', email: 'a@example.com', display_name: 'A', is_platform_admin: false,
  email_verified: true, first_run_welcome_status: 'dismissed', canvas_tour_status: 'dismissed' } as CurrentUser
function deferred<T>() {
  let resolve!: (value: T) => void, reject!: (reason: Error) => void
  const promise = new Promise<T>((done, fail) => { resolve = done; reject = fail })
  return { promise, resolve, reject }
}
function openApp(strict = false) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const app = <QueryClientProvider client={client}><DialogProvider><App /></DialogProvider></QueryClientProvider>
  render(strict ? <StrictMode>{app}</StrictMode> : app)
  return client
}
beforeEach(() => { window.history.replaceState({}, '', '/projects'); setAccessToken(token('A')) })
afterEach(() => { cleanup(); setAccessToken(''); localStorage.clear(); sessionStorage.clear(); vi.restoreAllMocks(); window.history.replaceState({}, '', '/') })

describe('account-owned application restoration', () => {
  it('does not restore the old user after another account signs in', async () => {
    const pending = deferred<CurrentUser>()
    vi.spyOn(api, 'me').mockReturnValue(pending.promise)
    const refresh = vi.spyOn(api, 'refresh').mockRejectedValue(new Error('Unexpected recovery'))
    openApp()
    setAccessToken(token('B'))
    await act(async () => { pending.resolve(userA) })
    expect(getAccessToken()).toBe(token('B'))
    expect(refresh).not.toHaveBeenCalled()
    expect(screen.queryByText('Private projects for A')).not.toBeInTheDocument()
  })
  it('does not let the old user’s network failure clear a new sign-in', async () => {
    const pending = deferred<CurrentUser>()
    vi.spyOn(api, 'me').mockReturnValue(pending.promise)
    const refresh = vi.spyOn(api, 'refresh').mockRejectedValue(new Error('Unexpected recovery'))
    openApp()
    setAccessToken(token('B'))
    await act(async () => { pending.reject(new TypeError('Old connection failed')) })
    expect(getAccessToken()).toBe(token('B'))
    expect(refresh).not.toHaveBeenCalled()
  })
  it('does not apply an old refresh result after a newer account signs in', async () => {
    setAccessToken('')
    const pending = deferred<Awaited<ReturnType<typeof api.refresh>>>()
    vi.spyOn(api, 'refresh').mockReturnValue(pending.promise)
    openApp()
    setAccessToken(token('B'))
    await act(async () => { pending.resolve({ access_token: token('A'), user: userA }) })
    expect(getAccessToken()).toBe(token('B'))
    expect(screen.queryByText('Private projects for A')).not.toBeInTheDocument()
  })
  it('lets only the active Strict Mode restore apply shared credentials', async () => {
    setAccessToken('')
    const pending = deferred<Awaited<ReturnType<typeof api.refresh>>>()
    vi.spyOn(api, 'refresh').mockReturnValue(pending.promise)
    openApp(true)
    await act(async () => { pending.resolve({ access_token: token('A'), user: userA }) })
    expect(getAccessToken()).toBe(token('A'))
    expect(await screen.findByText('Private projects for A')).toBeInTheDocument()
  })

  it('preserves the board destination when expiry notices arrive on the login page', async () => {
    const destination = '/projects/project/boards/board?panel=details#selection'
    const login = `/login?next=${encodeURIComponent(destination)}`
    window.history.replaceState({}, '', login)
    setAccessToken('')
    vi.spyOn(api, 'refresh').mockRejectedValue(new Error('Session expired'))
    vi.spyOn(api, 'socialProviders').mockResolvedValue([])
    await act(async () => { openApp() })
    for (let notice = 0; notice < 3; notice += 1) {
      await act(async () => { window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT)) })
      expect(`${window.location.pathname}${window.location.search}`).toBe(login)
    }
    expect(screen.queryByText('Private projects for A')).not.toBeInTheDocument()
  })
  it('clears private content and keeps the first return route on repeated expiry', async () => {
    const destination = '/projects?filter=shared#board'
    window.history.replaceState({}, '', destination)
    vi.spyOn(api, 'me').mockResolvedValue(userA)
    vi.spyOn(api, 'socialProviders').mockResolvedValue([])
    await act(async () => { openApp() })
    expect(await screen.findByText('Private projects for A')).toBeInTheDocument()
    setAccessToken('')
    for (let notice = 0; notice < 3; notice += 1) {
      await act(async () => { window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT)) })
      expect(`${window.location.pathname}${window.location.search}`).toBe(`/login?next=${encodeURIComponent(destination)}`)
    }
    expect(screen.queryByText('Private projects for A')).not.toBeInTheDocument()
  })
})
