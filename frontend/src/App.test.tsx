import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { App } from './App'
import { api, getAccessToken, setAccessToken } from './api'
import { DialogProvider } from './dialogs/DialogProvider'

vi.mock('./PublicHome', () => ({ PublicHome: () => <main>Public home</main> }))
vi.mock('./PricingPage', () => ({ PricingPage: ({ user }: { user: { email: string } | null }) => <main>Standalone pricing · {user?.email ?? 'signed out'}</main> }))
vi.mock('./AdminConsole', () => ({ AdminConsole: () => <main>Platform console</main> }))

function renderApp(queryClient: QueryClient) {
  return render(
    <QueryClientProvider client={queryClient}>
      <DialogProvider><App /></DialogProvider>
    </QueryClientProvider>,
  )
}

afterEach(() => {
  cleanup()
  localStorage.clear()
  sessionStorage.clear()
  setAccessToken('')
  window.history.replaceState({}, '', '/')
  vi.restoreAllMocks()
})

it('keeps the public landing page free of a consent overlay', async () => {
  vi.spyOn(api, 'refresh').mockRejectedValue(new Error('Refresh token required'))
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })

  renderApp(queryClient)

  expect(await screen.findByText('Public home')).toBeVisible()
  expect(screen.queryByRole('complementary', { name: 'Privacy choices' })).not.toBeInTheDocument()
  expect(await screen.findByRole('button', { name: 'Open support chat' })).toBeVisible()
})

it('keeps the home page available when a session is already signed in', async () => {
  vi.spyOn(api, 'refresh').mockResolvedValue({
    access_token: 'restored-access-token',
    user: {
      id: 'user-1',
      email: 'owner@example.com',
      display_name: 'Workspace Owner',
      is_platform_admin: false,
      email_verified: true,
    },
  })
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })

  renderApp(queryClient)

  expect(await screen.findByText('Public home')).toBeVisible()
  expect(window.location.pathname).toBe('/')
})

it('routes pricing to the standalone public page', async () => {
  vi.spyOn(api, 'refresh').mockRejectedValue(new Error('Refresh token required'))
  window.history.replaceState({}, '', '/pricing')
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })

  renderApp(queryClient)

  expect(await screen.findByText('Standalone pricing · signed out')).toBeVisible()
  expect(screen.queryByText('Public home')).not.toBeInTheDocument()
})

it('restores a cookie-backed session before rendering pricing in a new tab', async () => {
  vi.spyOn(api, 'refresh').mockResolvedValue({
    access_token: 'restored-access-token',
    user: {
      id: 'user-1',
      email: 'owner@example.com',
      display_name: 'Workspace Owner',
      is_platform_admin: false,
      email_verified: true,
    },
  })
  window.history.replaceState({}, '', '/pricing?intent=ai-upgrade')
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })

  renderApp(queryClient)

  // Public pages render while the session restores (they are pre-rendered in
  // production), then pick up the signed-in account.
  expect(screen.queryByText('Starting Costruct…')).not.toBeInTheDocument()
  expect(await screen.findByText('Standalone pricing · signed out')).toBeVisible()
  expect(await screen.findByText('Standalone pricing · owner@example.com')).toBeVisible()
  expect(getAccessToken()).toBe('restored-access-token')
  expect(sessionStorage.getItem('costruct-token')).toBeNull()
})

it('completes social sign-in through the HttpOnly refresh cookie without a URL bearer token', async () => {
  const refresh = vi.spyOn(api, 'refresh').mockResolvedValue({
    access_token: 'social-access-token',
    user: {
      id: 'user-1',
      email: 'owner@example.com',
      display_name: 'Workspace Owner',
      is_platform_admin: false,
      email_verified: true,
    },
  })
  const me = vi.spyOn(api, 'me')
  window.history.replaceState({}, '', '/auth/social/complete?return_to=%2Fprojects')
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })

  renderApp(queryClient)

  await waitFor(() => expect(refresh).toHaveBeenCalledOnce())
  expect(me).not.toHaveBeenCalled()
  expect(getAccessToken()).toBe('social-access-token')
  expect(sessionStorage.getItem('costruct-token')).toBeNull()
})

it('opens platform administration without an MFA challenge when the server parks the requirement', async () => {
  vi.spyOn(api, 'refresh').mockResolvedValue({
    access_token: 'admin-access-token',
    user: {
      id: 'admin-1',
      email: 'admin@example.com',
      display_name: 'Platform Admin',
      is_platform_admin: true,
      email_verified: true,
    },
  })
  vi.spyOn(api, 'mfaStatus').mockResolvedValue({
    required: false,
    enabled: false,
    verified: false,
    verified_at: null,
  })
  window.history.replaceState({}, '', '/admin')
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })

  renderApp(queryClient)

  expect(await screen.findByText('Platform console')).toBeVisible()
  expect(screen.queryByText('Set up authenticator')).not.toBeInTheDocument()
})
