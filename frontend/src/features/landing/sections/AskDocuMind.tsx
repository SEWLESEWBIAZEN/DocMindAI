/**
 * Ask DocuMind before signing up (ADR 0044). Answers come only from DocuMind's own
 * product guide and plan catalog, with their sources; limits are shown, not hidden.
 * The visit's last few turns live only in this component; nothing is stored.
 */
import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react'

import { AnswerText } from '../ask/AnswerText'
import { SUGGESTED_QUESTIONS } from '../ask/questions'
import { AskError, askDocuMind, type AskAnswer, type AskTurn } from '../ask/api'
import { useAskInfo } from '../ask/availability'
import { Icon } from '../components/Icon'
import { Reveal } from '../components/Reveal'
import { SectionHeading } from '../components/SectionHeading'
import { usePrefersReducedMotion } from '../hooks'

const TRUST_POINTS = [
  { icon: 'quote', title: 'Every answer shows its source', body: 'Tap a number to read the exact passage of the product guide behind it.' },
  { icon: 'eye', title: 'Limits stay visible', body: 'If something is planned, not supported or not fully verified, the answer says so.' },
  { icon: 'lock', title: 'Nothing to sign up for', body: 'Your questions aren’t saved, and no customer data is ever searched.' },
] as const

type Exchange = { question: string; answer?: AskAnswer; error?: string }

const MESSAGES: Record<string, string> = {
  rate_limited: 'You’ve asked a lot of questions in a short time. Take a short break and try again, or create a workspace to keep going.',
  unavailable: 'Asking about DocuMind isn’t available right now.',
  invalid: 'Please ask a shorter question about DocuMind.',
  error: 'DocuMind couldn’t answer just now. Please try again in a moment.',
}

/** Reveals the answer word by word, like it is being written (instant with reduced motion). */
function useTypewriter(text: string, enabled: boolean): { shown: string; done: boolean } {
  const [count, setCount] = useState(0)
  const words = useMemo(() => text.split(/(\s+)/), [text])
  useEffect(() => {
    if (!enabled) return
    const id = window.setInterval(() => {
      setCount((c) => {
        if (c >= words.length) {
          window.clearInterval(id)
          return c
        }
        return c + 2
      })
    }, 28)
    return () => window.clearInterval(id)
  }, [words, enabled])
  if (!enabled) return { shown: text, done: true }
  return { shown: words.slice(0, count).join(''), done: count >= words.length }
}

function Answer({ answer, animate }: { answer: AskAnswer; animate: boolean }) {
  const [active, setActive] = useState<number | null>(null)
  const { shown, done } = useTypewriter(answer.answer, animate)
  const cited = useMemo(() => new Set(answer.citations.map((c) => c.number)), [answer.citations])
  const open = answer.citations.find((c) => c.number === active)
  const grounded = answer.status === 'grounded'

  return (
    <div className="lp-msg lp-msg--ai">
      <span className="lp-msg__avatar" aria-hidden="true">
        <Icon name="sparkles" size={15} />
      </span>
      <div className="lp-msg__text lp-ask__reply">
        <AnswerText text={shown} cited={cited} active={active} onCite={(n) => setActive((a) => (a === n ? null : n))} />
        {!done && <span className="lp-caret" aria-hidden="true" />}
        {done && grounded && answer.citations.length > 0 && (
          <div className="lp-ask__sources">
            <p className="lp-ask__sources-title">
              <Icon name="shield" size={13} />
              From DocuMind’s product guide
            </p>
            <ul>
              {answer.citations.map((c) => (
                <li key={c.number}>
                  <button
                    type="button"
                    className="lp-ask__source"
                    aria-expanded={active === c.number}
                    data-active={active === c.number || undefined}
                    onClick={() => setActive((a) => (a === c.number ? null : c.number))}
                  >
                    <span className="lp-cite lp-cite--static" aria-hidden="true">
                      {c.number}
                    </span>
                    {c.source_kind === 'plan_catalog' ? 'Plans & pricing' : c.label.replace(/^DocuMind product guide · /, '')}
                  </button>
                </li>
              ))}
            </ul>
            {open && (
              <blockquote className="lp-ask__excerpt" key={open.number}>
                <span className="lp-muted">{open.label}</span>
                <p>“{open.excerpt}”</p>
              </blockquote>
            )}
          </div>
        )}
      </div>
    </div>
  )
}

export function AskDocuMind() {
  const reduceMotion = usePrefersReducedMotion()
  const info = useAskInfo()
  const [exchanges, setExchanges] = useState<Exchange[]>([])
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const controller = useRef<AbortController | null>(null)
  const thread = useRef<HTMLDivElement>(null)
  const input = useRef<HTMLTextAreaElement>(null)

  useEffect(() => () => controller.current?.abort(), [])

  // Arriving from a link to the agent (hero, header, sign-in forms): bring the box into
  // view and put the cursor in it. The section renders only once it is known to be on.
  const ready = Boolean(info?.enabled)
  const maxChars = info?.max_question_chars ?? 500
  useEffect(() => {
    if (!ready) return
    const focus = () => {
      if (window.location.hash !== '#ask') return
      // A question chosen elsewhere (an icon on the sign-in page): fill it in, never send it.
      const url = new URL(window.location.href)
      const asked = url.searchParams.get('ask')
      if (asked) {
        setDraft(asked.slice(0, maxChars))
        url.searchParams.delete('ask')
        window.history.replaceState(window.history.state, '', url)
      }
      document.getElementById('ask')?.scrollIntoView?.({ block: 'start' })
      input.current?.focus({ preventScroll: true })
    }
    focus()
    window.addEventListener('hashchange', focus)
    return () => window.removeEventListener('hashchange', focus)
  }, [ready, maxChars])

  useEffect(() => {
    const el = thread.current
    if (el) el.scrollTop = el.scrollHeight
  }, [exchanges])

  if (!info?.enabled) return null
  const max = info.max_question_chars

  async function ask(question: string) {
    const text = question.trim()
    if (!text || busy || text.length > max) return
    const history: AskTurn[] = exchanges
      .filter((e) => e.answer?.status === 'grounded')
      .slice(-info!.max_history_turns)
      .map((e) => ({ question: e.question, answer: e.answer!.answer }))
    setExchanges((xs) => [...xs, { question: text }])
    setDraft('')
    setBusy(true)
    controller.current = new AbortController()
    try {
      const answer = await askDocuMind(text, history, controller.current.signal)
      setExchanges((xs) => xs.map((x, i) => (i === xs.length - 1 ? { ...x, answer } : x)))
    } catch (err) {
      if (controller.current?.signal.aborted) return
      const kind = err instanceof AskError ? err.kind : 'error'
      setExchanges((xs) => xs.map((x, i) => (i === xs.length - 1 ? { ...x, error: MESSAGES[kind] } : x)))
    } finally {
      setBusy(false)
      input.current?.focus()
    }
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault()
    void ask(draft)
  }

  const answered = exchanges.some((e) => e.answer?.status === 'grounded')

  return (
    <section className="lp-section lp-section--tint" id="ask" aria-labelledby="ask-title">
      <div className="lp-container lp-ask">
        <div className="lp-ask__intro">
          <SectionHeading
            id="ask-title"
            align="start"
            eyebrow="Ask DocuMind"
            title="Curious? Ask DocuMind about itself"
            lead="Get a straight answer about features, security and pricing before you sign up, with the source behind every claim."
          />
          <ul className="lp-ask__trust">
            {TRUST_POINTS.map((point, i) => (
              <li key={point.title}>
                <Reveal delay={i * 60} className="lp-ask__trust-item">
                  <Icon name={point.icon} size={18} />
                  <div>
                    <h3>{point.title}</h3>
                    <p>{point.body}</p>
                  </div>
                </Reveal>
              </li>
            ))}
          </ul>
        </div>

        <Reveal className="lp-ask__card" delay={80}>
          <div className="lp-ask__head">
            <span className="lp-msg__avatar" aria-hidden="true">
              <Icon name="sparkles" size={15} />
            </span>
            <div>
              <strong>DocuMind</strong>
              <span className="lp-muted">Answers from its own product guide</span>
            </div>
            <span className="lp-ask__live" aria-hidden="true">
              <i />
              Live
            </span>
          </div>

          <div className="lp-ask__thread" ref={thread} aria-live="polite" aria-busy={busy}>
            {exchanges.length === 0 ? (
              <div className="lp-ask__empty">
                <p>
                  Hi! I can tell you what DocuMind does, how it keeps your documents safe, and what it costs. What
                  would you like to know?
                </p>
                <div className="lp-ask__chips" role="list" aria-label="Suggested questions">
                  {SUGGESTED_QUESTIONS.map((q) => (
                    <button key={q} type="button" role="listitem" className="lp-ask__chip" onClick={() => void ask(q)}>
                      {q}
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              exchanges.map((x, i) => (
                <div key={i} className="lp-ask__exchange">
                  <div className="lp-msg lp-msg--user">{x.question}</div>
                  {x.answer && <Answer answer={x.answer} animate={!reduceMotion && i === exchanges.length - 1} />}
                  {x.error && (
                    <div className="lp-msg lp-ask__error" role="alert">
                      <Icon name="alert" size={15} />
                      {x.error}
                    </div>
                  )}
                  {!x.answer && !x.error && (
                    <div className="lp-demo__searching">
                      <span className="lp-pulse" aria-hidden="true">
                        <i />
                        <i />
                        <i />
                      </span>
                      Checking DocuMind’s product guide…
                    </div>
                  )}
                </div>
              ))
            )}
          </div>

          {answered && !busy && (
            <div className="lp-ask__next">
              <span>Ready to ask your own documents?</span>
              <a href="/register" className="lp-btn lp-btn--primary lp-btn--sm">
                Create your workspace
                <Icon name="arrowRight" size={14} />
              </a>
            </div>
          )}

          <form className="lp-ask__form" onSubmit={onSubmit}>
            <label htmlFor="ask-question" className="sr-only">
              Your question about DocuMind
            </label>
            <textarea
              id="ask-question"
              ref={input}
              rows={1}
              value={draft}
              maxLength={max}
              placeholder="Ask anything about DocuMind…"
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault()
                  void ask(draft)
                }
              }}
            />
            {draft.length > max * 0.8 && (
              <span className="lp-ask__count lp-muted">
                {draft.length}/{max}
              </span>
            )}
            <button type="submit" className="lp-ask__send" disabled={busy || !draft.trim()} aria-label="Ask">
              <Icon name="send" size={16} />
            </button>
          </form>
          <p className="lp-ask__fineprint lp-muted">
            Answers come only from DocuMind’s product guide and plan catalog, and can make mistakes; check the
            source. Your questions aren’t saved.
          </p>
        </Reveal>
      </div>
    </section>
  )
}
