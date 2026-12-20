import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { AdminSiteTraffic } from './AdminSiteTraffic'
import { api, type SiteVisitSummary, type SiteVisitorPage } from './api'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

const summary: SiteVisitSummary = {
  days: 7,
  totals: { page_views: 30, visits: 12, signups: 2, bot_page_views: 40, unique_ips: 9 },
  consent: { granted: 4, declined: 6, unset: 20, unrecorded: 0 },
  daily: Array.from({ length: 7 }, (_, index) => ({ date: `2026-12-0${index + 1}`, page_views: index === 6 ? 30 : 0, visits: index === 6 ? 12 : 0, signups: index === 6 ? 2 : 0 })),
  pages: [{ path: '/', page_views: 20, visits: 10 }, { path: '/pricing', page_views: 10, visits: 2 }],
  sources: [{ source: 'google.com', visits: 7 }, { source: null, visits: 5 }],
  devices: [{ device: 'desktop', page_views: 25 }, { device: 'mobile', page_views: 5 }],
}

const visitors: SiteVisitorPage = {
  total: 2,
  unique_ips: 2,
  offset: 0,
  limit: 50,
  items: [
    {
      id: 'view-1', created_at: '2026-12-07T09:15:02Z', ip_address: '81.2.69.160', consent: 'declined', path: '/projects/board',
      entrance: false, source: null, device: 'desktop', is_bot: false, user_agent: 'Mozilla/5.0',
      user: { email: 'ada@example.com', display_name: 'Ada Lovelace' },
    },
    {
      id: 'view-2', created_at: '2026-12-07T09:10:00Z', ip_address: '2001:db8::1', consent: 'unset', path: '/pricing',
      entrance: true, source: 'google.com', device: 'mobile', is_bot: false, user_agent: 'Mozilla/5.0 (iPhone)', user: null,
    },
  ],
}

it('shows visits, sign-ups, sources and a daily chart with a table view', async () => {
  const load = vi.spyOn(api, 'adminVisitSummary').mockResolvedValue(summary)
  vi.spyOn(api, 'adminRecentVisitors').mockResolvedValue(visitors)
  render(<QueryClientProvider client={new QueryClient()}><AdminSiteTraffic /></QueryClientProvider>)

  const region = await screen.findByRole('region', { name: 'Site traffic' })
  expect(await within(region).findByText('16.7% of visits')).toBeVisible()
  expect(within(region).getByText('2.5 per visit')).toBeVisible()
  expect(within(region).getByRole('rowheader', { name: 'Direct or unknown' })).toBeInTheDocument()
  expect(within(region).getByRole('rowheader', { name: 'Pricing' })).toBeInTheDocument()

  const lastDay = within(region).getByLabelText('7 Dec: 12 visits, 30 page views, 2 sign-ups')
  fireEvent.mouseEnter(lastDay)
  expect(within(region).getByText('7 Dec: 12 visits · 30 page views · 2 sign-ups')).toBeVisible()

  fireEvent.click(within(region).getByRole('button', { name: '90 days' }))
  expect(load).toHaveBeenLastCalledWith(90)
})


it('lists recent visitors with IP address, privacy choice and account, and filters them', async () => {
  vi.spyOn(api, 'adminVisitSummary').mockResolvedValue(summary)
  const load = vi.spyOn(api, 'adminRecentVisitors').mockResolvedValue(visitors)
  render(<QueryClientProvider client={new QueryClient()}><AdminSiteTraffic /></QueryClientProvider>)

  const region = await screen.findByRole('region', { name: 'Recent visitors' })
  expect(await within(region).findByText('81.2.69.160')).toBeVisible()
  expect(within(region).getByText('2 page views from 2 IP addresses · last 30 days')).toBeVisible()
  const signedIn = within(region).getByRole('row', { name: /81\.2\.69\.160/ })
  expect(signedIn).toHaveTextContent('Essential only')
  expect(signedIn).toHaveTextContent('Ada Lovelace')
  expect(signedIn).toHaveTextContent('Board (signed in)')
  const anonymous = within(region).getByRole('row', { name: /2001:db8::1/ })
  expect(anonymous).toHaveTextContent('Not chosen yet')
  expect(anonymous).toHaveTextContent('Not signed in')
  expect(anonymous).toHaveTextContent('google.com')
  expect(anonymous).toHaveTextContent('Phone')
  expect(screen.getByLabelText('Page views by privacy choice')).toHaveTextContent('Essential only6')
  expect(screen.getByText('Unique IP addresses').closest('article')).toHaveTextContent('9')

  fireEvent.change(within(region).getByLabelText('Privacy choice'), { target: { value: 'granted' } })
  fireEvent.click(within(region).getByLabelText('Include bots'))
  fireEvent.change(within(region).getByLabelText('IP address'), { target: { value: '81.2.' } })
  expect(load).toHaveBeenLastCalledWith({ days: 30, consent: 'granted', includeBots: true, ip: '81.2.', offset: 0, limit: 50 })
})
