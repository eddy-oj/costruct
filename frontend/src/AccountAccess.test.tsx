import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { AccountAction, Login, PlatformAccessDenied } from './App'
import { api } from './api'

afterEach(() => { cleanup(); vi.restoreAllMocks() })

describe('account access', () => {
  it('shows social sign-in choices before provider availability loads', () => {
    vi.spyOn(api, 'socialProviders').mockReturnValue(new Promise(() => undefined))
    render(<Login mode="login" onLogin={vi.fn()} onBack={vi.fn()} onNavigate={vi.fn()} />)

    expect(screen.getByRole('button', { name: 'Continue with Google' })).toBeVisible()
    expect(screen.getByRole('button', { name: 'Continue with Microsoft' })).toBeVisible()
    expect(screen.getByRole('button', { name: 'Continue with GitHub' })).toBeVisible()
    expect(screen.getByText('or use email')).toBeVisible()
    expect(screen.queryByText('Not configured')).not.toBeInTheDocument()
  })

  it('shows every social provider and clearly disables unavailable ones', async () => {
    vi.spyOn(api, 'socialProviders').mockResolvedValue([
      { key: 'google', label: 'Google', enabled: true },
      { key: 'microsoft', label: 'Microsoft', enabled: false },
      { key: 'github', label: 'GitHub', enabled: false },
    ])
    render(<Login mode="login" onLogin={vi.fn()} onBack={vi.fn()} onNavigate={vi.fn()} />)
    const google = await screen.findByRole('button', { name: 'Continue with Google' })
    expect(google).toBeEnabled()
    await waitFor(() => expect(google.querySelector('svg')).toBeVisible())
    expect(screen.getByRole('button', { name: /Continue with Microsoft/ })).toBeDisabled()
    expect(screen.getByRole('button', { name: /Continue with GitHub/ })).toBeDisabled()
    expect(screen.getAllByText('Not configured')).toHaveLength(2)
  })

  it('keeps a verification-required registration signed out', async () => {
    vi.spyOn(api, 'register').mockResolvedValue({
      message: 'Check your email to verify your account before signing in.',
      verification_required: true,
    })
    const onLogin = vi.fn()
    render(<Login mode="register" onLogin={onLogin} onBack={vi.fn()} onNavigate={vi.fn()} />)
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Ada' } })
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'ada@example.com' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'strong-password' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create account' }))
    expect(await screen.findByRole('status')).toHaveTextContent('Check your email')
    expect(onLogin).not.toHaveBeenCalled()
  })

  it('does not submit mismatched replacement passwords', async () => {
    const confirm = vi.spyOn(api, 'confirmPasswordReset').mockResolvedValue({
      message: 'Password reset.', verification_required: false,
    })
    render(<AccountAction mode="reset" token="reset_valid-token-value" onBack={vi.fn()} onSignIn={vi.fn()} />)
    fireEvent.change(screen.getByLabelText('New password'), { target: { value: 'new-password-strong' } })
    fireEvent.change(screen.getByLabelText('Confirm password'), { target: { value: 'different-password' } })
    fireEvent.click(screen.getByRole('button', { name: 'Reset password' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Passwords do not match')
    expect(confirm).not.toHaveBeenCalled()
  })

  it('confirms a verification link once the route opens', async () => {
    const confirm = vi.spyOn(api, 'confirmEmailVerification').mockResolvedValue({
      message: 'Your email is verified.', verification_required: false,
    })
    render(<AccountAction mode="verify" token="verify_valid-token-value" onBack={vi.fn()} onSignIn={vi.fn()} />)
    await waitFor(() => expect(confirm).toHaveBeenCalledWith('verify_valid-token-value'))
    expect(await screen.findByRole('status')).toHaveTextContent('Your email is verified')
  })

  it('explains a denied platform administration route', () => {
    const onBack = vi.fn()
    render(<PlatformAccessDenied onBack={onBack} />)
    expect(screen.getByRole('alert')).toHaveTextContent('do not have permission')
    fireEvent.click(screen.getByRole('button', { name: 'Return to projects' }))
    expect(onBack).toHaveBeenCalledOnce()
  })
})
