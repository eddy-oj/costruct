import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { LegalPage } from './LegalPage'

afterEach(() => {
  cleanup()
  localStorage.clear()
  vi.restoreAllMocks()
})

it('provides navigable privacy and storage disclosures', () => {
  const navigate = vi.fn()
  render(<LegalPage kind="privacy" onBack={vi.fn()} onNavigate={navigate} />)
  expect(screen.getByRole('heading', { name: 'Privacy notice' })).toBeVisible()
  expect(screen.getByRole('heading', { name: '12. Contact' })).toBeVisible()
  expect(screen.getByText(/Provider secrets remain in protected worker or service infrastructure/)).toBeVisible()
  fireEvent.click(screen.getByRole('link', { name: 'Cookies and browser storage' }))
  expect(navigate).toHaveBeenCalledWith('cookies')
})

it('ports the complete terms structure', () => {
  render(<LegalPage kind="terms" onBack={vi.fn()} onNavigate={vi.fn()} />)

  expect(screen.getByRole('heading', { name: '7. Payment and subscriptions' })).toBeVisible()
  expect(screen.getByRole('heading', { name: '8. Disclaimers and limitation of liability' })).toBeVisible()
  expect(screen.getByRole('heading', { name: '11. Governing law and disputes' })).toBeVisible()
  expect(screen.getByRole('heading', { name: '12. Contact' })).toBeVisible()
})

it('lets a visitor visibly reset the saved privacy choice', () => {
  localStorage.setItem('costruct-privacy-consent', 'essential')
  render(<LegalPage kind="cookies" onBack={vi.fn()} onNavigate={vi.fn()} />)

  fireEvent.click(screen.getByRole('button', { name: 'Reset privacy choice' }))

  expect(localStorage.getItem('costruct-privacy-consent')).toBeNull()
  expect(screen.getByText(/saved choice has been removed/)).toBeVisible()
})
