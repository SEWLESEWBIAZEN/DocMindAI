import { render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { AuthLayout } from '../../auth/pages'
import { HeroAsk } from '../sections/HeroAsk'
import { SiteHeader } from '../sections/SiteHeader'
import { resetAskInfo } from './availability'

function mockAsk(enabled: boolean) {
  const fetchMock = vi.fn(() =>
    Promise.resolve(
      new Response(JSON.stringify({ enabled, max_question_chars: 500, max_history_turns: 3 }), {
        headers: { 'Content-Type': 'application/json' },
      }),
    ),
  )
  vi.stubGlobal('fetch', fetchMock)
  vi.stubGlobal(
    'matchMedia',
    vi.fn((query: string) => ({ matches: false, media: query, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
  )
  return fetchMock
}

afterEach(() => {
  vi.unstubAllGlobals()
  resetAskInfo()
})

describe('links to the agent', () => {
  it('the header and hero lead to the agent', async () => {
    const fetchMock = mockAsk(true)
    render(
      <>
        <SiteHeader />
        <HeroAsk />
      </>,
    )
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1)) // fetched once, shared
    expect(screen.getByRole('link', { name: 'Ask DocuMind AI' })).toHaveAttribute('href', '/#ask')
    expect(screen.getByRole('link', { name: /ask documind ai before you sign up/i })).toHaveAttribute('href', '#ask')
  })

  it('they disappear when the agent is off', async () => {
    mockAsk(false)
    render(
      <>
        <SiteHeader />
        <HeroAsk />
      </>,
    )
    await waitFor(() => expect(screen.queryByRole('link', { name: /ask documind ai/i })).not.toBeInTheDocument())
  })

  it('sign-in and sign-up forms invite the visitor to ask, with the orbiting sparkle', async () => {
    mockAsk(true)
    const { container } = render(
      <MemoryRouter>
        <AuthLayout title="Sign in" askAgent="Have a question about DocuMind?">
          <form />
        </AuthLayout>
      </MemoryRouter>,
    )
    const link = await screen.findByRole('link', { name: /have a question about documind/i })
    expect(link).toHaveAttribute('href', '/#ask')
    expect(container.querySelector('.auth-comet')).toHaveAttribute('aria-hidden', 'true')
  })

  it('other auth pages stay as they were', () => {
    mockAsk(true)
    const { container } = render(
      <MemoryRouter>
        <AuthLayout title="Two-factor authentication">
          <form />
        </AuthLayout>
      </MemoryRouter>,
    )
    expect(screen.queryByRole('link', { name: /documind ai/i })).not.toBeInTheDocument()
    expect(container.querySelector('.auth-comet')).toBeNull()
  })
})
