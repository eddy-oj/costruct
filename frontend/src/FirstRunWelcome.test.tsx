import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { FirstRunWelcome } from './FirstRunWelcome'

beforeEach(() => {
  vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => {
    callback(0)
    return 1
  })
  vi.stubGlobal('cancelAnimationFrame', vi.fn())
})

afterEach(() => {
  cleanup()
  document.body.innerHTML = ''
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('FirstRunWelcome', () => {
  it('greets the user, focuses the create-project action, and restores the page on unmount', () => {
    const projectsHome = document.createElement('main')
    projectsHome.className = 'projects-home'
    const previousAction = document.createElement('button')
    previousAction.textContent = 'Projects'
    projectsHome.append(previousAction)
    document.body.append(projectsHome)
    previousAction.focus()

    const onStart = vi.fn()
    const view = render(
      <FirstRunWelcome
        displayName="  Ada Lovelace  "
        createFirstProject
        onStart={onStart}
        onDismiss={vi.fn()}
      />,
    )

    expect(screen.getByRole('dialog', { name: 'Welcome to co:struct, Ada.' })).toBeVisible()
    expect(screen.getByText(/short five-step tour/)).toBeVisible()
    const primary = screen.getByRole('button', { name: /Create my first project/ })
    expect(primary).toHaveFocus()
    expect(projectsHome).toHaveAttribute('inert')

    fireEvent.click(primary)
    expect(onStart).toHaveBeenCalledOnce()

    view.unmount()
    expect(projectsHome).not.toHaveAttribute('inert')
    expect(previousAction).toHaveFocus()
  })

  it('offers the returning-user primary action and allows the welcome to be skipped', () => {
    const onStart = vi.fn()
    const onDismiss = vi.fn()
    render(
      <FirstRunWelcome
        displayName="Grace Hopper"
        createFirstProject={false}
        onStart={onStart}
        onDismiss={onDismiss}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: /Show me my projects/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Skip welcome' }))

    expect(onStart).toHaveBeenCalledOnce()
    expect(onDismiss).toHaveBeenCalledOnce()
  })

  it('dismisses from Escape when it is not busy', () => {
    const onDismiss = vi.fn()
    render(
      <FirstRunWelcome
        displayName="Lin"
        createFirstProject
        onStart={vi.fn()}
        onDismiss={onDismiss}
      />,
    )

    fireEvent.keyDown(window, { key: 'Escape' })

    expect(onDismiss).toHaveBeenCalledOnce()
  })
})
