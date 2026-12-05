import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { AskDocuMind } from '../sections/AskDocuMind'
import { AnswerText } from './AnswerText'
import { resetAskInfo } from './availability'
import { toBlocks } from './blocks'
import { SUGGESTED_QUESTIONS } from './questions'

function mockReducedMotion() {
  vi.stubGlobal(
    'matchMedia',
    vi.fn((query: string) => ({
      matches: query.includes('prefers-reduced-motion'),
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  )
}

const INFO = { enabled: true, max_question_chars: 500, max_history_turns: 3 }
const ANSWER = {
  answer:
    'You can sign in with your company account through **OpenID Connect** [1].\n\n' +
    '- Works with your identity provider [1]\n' +
    '- Invite your team by email [2]\n\n' +
    'Good to know: SAML single sign-on is not supported [1].',
  status: 'grounded',
  citations: [
    {
      number: 1,
      label: 'DocuMind product guide · Single sign-on',
      excerpt: 'SAML single sign-on isn’t supported.',
      source_kind: 'product_guide',
    },
    { number: 2, label: 'DocuMind plan catalog', excerpt: 'Pro plan', source_kind: 'plan_catalog' },
  ],
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function mockFetch(post: () => Response, info: unknown = INFO) {
  const fetchMock = vi.fn((_url: string, init?: RequestInit) =>
    Promise.resolve(init?.method === 'POST' ? post() : json(info)),
  )
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

afterEach(() => {
  vi.unstubAllGlobals()
  resetAskInfo()
  window.history.replaceState(null, '', '/')
})

describe('AskDocuMind', () => {
  it('renders nothing when asking is switched off', async () => {
    mockReducedMotion()
    const fetchMock = mockFetch(() => json(ANSWER), { ...INFO, enabled: false })
    const { container } = render(<AskDocuMind />)
    await waitFor(() => expect(fetchMock).toHaveBeenCalled())
    expect(container).toBeEmptyDOMElement()
  })

  it('answers a suggested question with its sources and a visible limit', async () => {
    mockReducedMotion()
    const fetchMock = mockFetch(() => json(ANSWER))
    render(<AskDocuMind />)
    await userEvent.click(await screen.findByText(SUGGESTED_QUESTIONS[0]))

    const post = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST')!
    expect((post[1]!.headers as Record<string, string>)['X-CSRF-Protection']).toBe('1')
    expect(JSON.parse(post[1]!.body as string)).toEqual({ question: SUGGESTED_QUESTIONS[0], history: [] })

    expect(await screen.findByText('OpenID Connect')).toBeInTheDocument()
    expect(screen.getByText(/SAML single sign-on is not supported/).closest('p')).toHaveClass('lp-ask__note')
    const sources = screen.getByText(/From DocuMind’s product guide/).closest('div')!
    expect(within(sources).getByRole('button', { name: /Single sign-on/ })).toBeInTheDocument()
    expect(within(sources).getByRole('button', { name: /Plans & pricing/ })).toBeInTheDocument()

    // A citation marker opens the exact passage.
    await userEvent.click(screen.getAllByRole('button', { name: 'Source 1' })[0])
    expect(screen.getByText('“SAML single sign-on isn’t supported.”')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /create your workspace/i })).toHaveAttribute('href', '/register')
  })

  it('sends the earlier answered turns as history', async () => {
    mockReducedMotion()
    const fetchMock = mockFetch(() => json(ANSWER))
    render(<AskDocuMind />)
    const box = await screen.findByRole('textbox', { name: /your question/i })
    await userEvent.type(box, 'Does it support SSO?{Enter}')
    await screen.findByText('OpenID Connect')
    await userEvent.type(box, 'And the price?{Enter}')
    await waitFor(() => expect(fetchMock.mock.calls.filter(([, i]) => i?.method === 'POST')).toHaveLength(2))
    const second = fetchMock.mock.calls.filter(([, i]) => i?.method === 'POST')[1]
    expect(JSON.parse(second[1]!.body as string).history).toEqual([
      { question: 'Does it support SSO?', answer: ANSWER.answer },
    ])
  })

  it('fills in a question chosen on another page, without sending it', async () => {
    mockReducedMotion()
    const fetchMock = mockFetch(() => json(ANSWER))
    window.history.replaceState(null, '', '/?ask=How%20does%20DocuMind%20work%20with%20PDF%20files%3F#ask')
    render(<AskDocuMind />)
    const box = await screen.findByRole('textbox', { name: /your question/i })
    await waitFor(() => expect(box).toHaveValue('How does DocuMind work with PDF files?'))
    expect(box).toHaveFocus()
    expect(window.location.search).toBe('')
    expect(fetchMock.mock.calls.filter(([, init]) => init?.method === 'POST')).toHaveLength(0)
  })

  it('explains a rate limit kindly', async () => {
    mockReducedMotion()
    mockFetch(() => json({ detail: 'Too many requests.', code: 'rate_limited' }, 429))
    render(<AskDocuMind />)
    await userEvent.type(await screen.findByRole('textbox', { name: /your question/i }), 'What is DocuMind?{Enter}')
    expect(await screen.findByRole('alert')).toHaveTextContent(/asked a lot of questions/)
  })

  it('shows a declined answer without sources or a sign-up prompt', async () => {
    mockReducedMotion()
    mockFetch(() =>
      json({ answer: 'I can only answer questions about DocuMind.', status: 'insufficient_context', citations: [] }),
    )
    render(<AskDocuMind />)
    await userEvent.type(await screen.findByRole('textbox', { name: /your question/i }), 'Write me a poem{Enter}')
    expect(await screen.findByText('I can only answer questions about DocuMind.')).toBeInTheDocument()
    expect(screen.queryByText(/From DocuMind’s product guide/)).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /create your workspace/i })).not.toBeInTheDocument()
  })
})

describe('toBlocks', () => {
  it('splits paragraphs, bullet lists and good-to-know notes', () => {
    expect(toBlocks('Hello [1].\n- a\n- b\n\n**Good to know:** not yet.')).toEqual([
      { kind: 'p', text: 'Hello [1].' },
      { kind: 'list', items: ['a', 'b'] },
      { kind: 'note', text: 'not yet.' },
    ])
  })

  it('never turns text into HTML', () => {
    const text = '<img src=x onerror=alert(1)> **<b>hi</b>** [1]'
    render(<AnswerText text={text} cited={new Set([1])} active={null} onCite={() => {}} />)
    expect(document.querySelector('img, b')).toBeNull()
    expect(screen.getByText(/<img src=x/)).toBeInTheDocument()
  })
})
