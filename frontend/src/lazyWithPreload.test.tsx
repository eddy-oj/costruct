import { render, screen } from '@testing-library/react'
import { Suspense } from 'react'
import { expect, it } from 'vitest'
import { lazyWithPreload } from './lazyWithPreload'

const Greeting = ({ name }: { name: string }) => <p>Hello {name}</p>

it('renders a preloaded component without showing the Suspense fallback', async () => {
  const Preloaded = lazyWithPreload(async () => Greeting)
  await Preloaded.preload()

  render(<Suspense fallback={<p>Loading…</p>}><Preloaded name="Ada" /></Suspense>)

  expect(screen.getByText('Hello Ada')).toBeVisible()
  expect(screen.queryByText('Loading…')).not.toBeInTheDocument()
})

it('falls back to lazy loading when the component was not preloaded', async () => {
  const Lazy = lazyWithPreload(async () => Greeting)

  render(<Suspense fallback={<p>Loading…</p>}><Lazy name="Grace" /></Suspense>)

  expect(screen.getByText('Loading…')).toBeVisible()
  expect(await screen.findByText('Hello Grace')).toBeVisible()
})
