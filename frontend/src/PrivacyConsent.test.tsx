import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { PrivacyConsent } from './PrivacyConsent'

afterEach(() => {
  cleanup()
  localStorage.clear()
  vi.restoreAllMocks()
})

it('emits a fixed anonymous event only after analytics consent', async () => {
  const request = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(null, { status: 202 }))
  render(<PrivacyConsent onPrivacy={vi.fn()} />)

  expect(request).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: 'Allow analytics' }))

  await waitFor(() => expect(request).toHaveBeenCalledTimes(1))
  expect(request).toHaveBeenCalledWith('/api/v1/analytics/events', expect.objectContaining({
    method: 'POST', credentials: 'omit', keepalive: true,
    body: JSON.stringify({ event_name: 'analytics_enabled', surface: 'home', consent_version: '2026-08-20' }),
  }))
  expect(localStorage.getItem('costruct-privacy-consent')).toBe('analytics')
})

it('emits nothing for essential-only consent', () => {
  const request = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(null, { status: 202 }))
  render(<PrivacyConsent onPrivacy={vi.fn()} />)

  fireEvent.click(screen.getByRole('button', { name: 'Essential only' }))

  expect(request).not.toHaveBeenCalled()
  expect(localStorage.getItem('costruct-privacy-consent')).toBe('essential')
})

it('opens the detailed privacy notice without recording a choice', () => {
  const onPrivacy = vi.fn()
  render(<PrivacyConsent onPrivacy={onPrivacy} />)

  fireEvent.click(screen.getByRole('button', { name: 'Privacy details' }))

  expect(onPrivacy).toHaveBeenCalledOnce()
  expect(localStorage.getItem('costruct-privacy-consent')).toBeNull()
})
