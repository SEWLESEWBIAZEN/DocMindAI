import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { AuthLayout } from '../../auth/pages'
import { AskDocuMind } from '../sections/AskDocuMind'
import { HeroAsk } from '../sections/HeroAsk'
import { HeroFloaters } from '../sections/HeroFloaters'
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
  window.history.replaceState(null, '', '/')
  vi.restoreAllMocks()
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
    // jsdom lays nothing out; give the field the size of a desktop window.
    vi.spyOn(Element.prototype, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 1360, 860))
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
    await waitFor(() => expect(container.querySelector('a.dm-float')).not.toBeNull())
    const field = container.querySelector('.dm-float-field')!
    expect(field).toHaveAttribute('aria-hidden', 'true')
    const floaters = [...field.querySelectorAll('a.dm-float')]
    expect(floaters.length).toBeGreaterThanOrEqual(8)
    for (const floater of floaters) {
      expect(floater.getAttribute('href')).toMatch(/^\/(\?ask=[^#]+)?#ask$/)
      expect(floater).toHaveAttribute('tabindex', '-1') // the link card is the keyboard path
    }
    // Sparkles open the agent; platform topics (PDF, signing, privacy…) open it with a question.
    expect(floaters.filter((f) => f.classList.contains('dm-float--sparkle')).length).toBeGreaterThan(0)
    const topics = floaters.filter((f) => !f.classList.contains('dm-float--sparkle'))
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
    expect(container.querySelector('a.dm-float')).toBeNull()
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
    expect(container.querySelector('.dm-float-field')).toBeNull()
  })

  it('hero icons fill in their question in the agent on the same page, without sending it', async () => {
    const fetchMock = mockAsk(true)
    vi.spyOn(Element.prototype, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 260, 600))
    const { container } = render(
      <>
        <HeroFloaters />
        <AskDocuMind />
      </>,
    )
    // Left: your documents (files, search, citations). Right: what DocuMind does.
    await waitFor(() => expect(container.querySelectorAll('a.dm-float').length).toBeGreaterThanOrEqual(8))
    const [left, right] = container.querySelectorAll('.lp-hero__side')
    const questions = (side: Element) =>
      [...side.querySelectorAll('a.dm-float:not(.dm-float--sparkle)')].map(
        (a) => new URL(a.getAttribute('href')!, 'https://x').searchParams.get('ask')!,
      )
    expect(questions(left).some((q) => /PDF|Word|file|text|answer/i.test(q))).toBe(true)
    expect(questions(left).filter((q) => questions(right).includes(q))).toEqual([])

    const topic = left.querySelector('a.dm-float:not(.dm-float--sparkle)')!
    const question = questions(left)[0]
    const box = await screen.findByRole('textbox', { name: /your question/i })
    fireEvent.click(topic)
    await waitFor(() => expect(box).toHaveValue(question))
    expect(window.location.pathname).toBe('/')
    expect(window.location.search).toBe('')
    const posts = (fetchMock.mock.calls as unknown as [string, RequestInit?][]).filter(([, init]) => init?.method === 'POST')
    expect(posts).toHaveLength(0)
  })
})
