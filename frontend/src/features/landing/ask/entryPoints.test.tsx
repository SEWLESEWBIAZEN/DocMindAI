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

  it('sign-in and sign-up invite the visitor to ask, with drifting sparkles that link to the agent', async () => {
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
    // Created only once the page has loaded and the browser is idle.
    await waitFor(() => expect(container.querySelector('.auth-sparkles')).not.toBeNull())
    const field = container.querySelector('.auth-sparkles')!
    expect(field).toHaveAttribute('aria-hidden', 'true')
    const floaters = [...field.querySelectorAll('a.auth-float')]
    expect(floaters.length).toBeGreaterThanOrEqual(8)
    for (const floater of floaters) {
      expect(floater.getAttribute('href')).toMatch(/^\/(\?ask=[^#]+)?#ask$/)
      expect(floater).toHaveAttribute('tabindex', '-1') // the link card is the keyboard path
    }
    // Sparkles open the agent; platform topics (PDF, signing, privacy…) open it with a question.
    expect(floaters.filter((f) => f.classList.contains('auth-float--sparkle')).length).toBeGreaterThan(0)
    const topics = floaters.filter((f) => !f.classList.contains('auth-float--sparkle'))
    expect(topics.length).toBeGreaterThan(0)
    for (const topic of topics) {
      const question = new URL(topic.getAttribute('href')!, 'https://x').searchParams.get('ask')!
      expect(question).toMatch(/\?$/)
      expect(topic.getAttribute('title')).toContain(question)
    }
  })

  it('nothing floats until the page has loaded and the browser is idle', () => {
    mockAsk(true)
    const { container } = render(
      <MemoryRouter>
        <AuthLayout title="Sign in" askAgent="Have a question about DocuMind?">
          <form />
        </AuthLayout>
      </MemoryRouter>,
    )
    expect(container.querySelector('.auth-sparkles')).toBeNull()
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
    expect(container.querySelector('.auth-sparkles')).toBeNull()
  })
})
