/**
 * The way to the public "Ask DocuMind" agent from the sign-in and sign-up pages (ADR 0044),
 * shown only while the agent is on.
 */
import { useEffect, useRef, useState } from 'react'

import { Icon } from '../../components/ui'
import { useAskAvailable } from '../landing/ask/availability'
import { usePrefersReducedMotion } from '../landing/hooks'
import { askHref, FLOATING_TOPICS, type FloatingTopic } from './floatingTopics'

type Floater = {
  x: number
  y: number
  vx: number
  vy: number
  w: number
  h: number
  spin: number
  angle: number
  /** A sparkle (the agent itself) or one of the things DocuMind works with. */
  item: { kind: 'sparkle'; tone: 'solid' | 'glass' } | FloatingTopic
}

const rand = (min: number, max: number) => min + Math.random() * (max - min)

function shuffled<T>(items: readonly T[]): T[] {
  const out = [...items]
  for (let i = out.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1))
    ;[out[i], out[j]] = [out[j], out[i]]
  }
  return out
}

function makeFloaters(width: number, height: number): Floater[] {
  const [sparkles, topics] = width < 640 ? [3, 5] : width < 1100 ? [4, 8] : [5, 11]
  const items: Floater['item'][] = [
    ...Array.from({ length: sparkles }, (_, i) => ({
      kind: 'sparkle' as const,
      tone: i % 2 ? ('glass' as const) : ('solid' as const),
    })),
    ...shuffled(FLOATING_TOPICS).slice(0, topics),
  ]
  return items.map((item) => {
    const size = Math.round(item.kind === 'sparkle' ? rand(26, 44) : rand(34, 48))
    const [w, h] = item.kind === 'file' ? [Math.round(size * 0.8), size] : [size, size]
    const speed = rand(8, 20) // px per second: a slow drift
    const heading = rand(0, Math.PI * 2) // any direction
    return {
      x: rand(0, Math.max(1, width - w)),
      y: rand(0, Math.max(1, height - h)),
      vx: Math.cos(heading) * speed,
      vy: Math.sin(heading) * speed,
      w,
      h,
      // Files and feature icons sway gently so they stay readable; sparkles turn slowly.
      spin: item.kind === 'sparkle' ? rand(-10, 10) : 0,
      angle: item.kind === 'sparkle' ? rand(0, 360) : rand(-10, 10),
      item,
    }
  })
}

function FloaterFace({ item, size }: { item: Floater['item']; size: number }) {
  if (item.kind === 'sparkle') return <Icon name="sparkles" size={Math.round(size * 0.46)} />
  if (item.kind === 'icon') return <Icon name={item.icon} size={Math.round(size * 0.44)} />
  return (
    <>
      <span className="auth-float__lines" />
      <span className={`auth-float__type auth-float__type--${item.type}`}>{item.label}</span>
    </>
  )
}

/**
 * Decoration never competes with the page itself (a hard rule): nothing is created or
 * animated until the page has finished loading and the browser is idle.
 */
function useFloatersAfterLoad(): Floater[] {
  const [floaters, setFloaters] = useState<Floater[]>([])
  useEffect(() => {
    let cancel = () => {}
    const create = () => setFloaters(makeFloaters(window.innerWidth, window.innerHeight))
    const whenIdle = () => {
      // Safari has no requestIdleCallback; a short timeout after load stands in for it.
      if (typeof window.requestIdleCallback === 'function') {
        const id = window.requestIdleCallback(create, { timeout: 2000 })
        cancel = () => window.cancelIdleCallback(id)
      } else {
        const id = setTimeout(create, 300)
        cancel = () => clearTimeout(id)
      }
    }
    if (document.readyState === 'complete') whenIdle()
    else window.addEventListener('load', whenIdle, { once: true })
    return () => {
      window.removeEventListener('load', whenIdle)
      cancel()
    }
  }, [])
  return floaters
}

/**
 * AI sparkles and the things DocuMind works with (PDFs, Word files, citations, signing,
 * privacy, teams, voice) drifting slowly behind the form, once the page has loaded. Only
 * transforms change per frame (no layout, no filters). Each links to the agent; a topic
 * opens it with its question filled in. They bounce off the window's edges and now and then
 * change course. Mouse-only shortcuts: the link card in the form is the accessible way to
 * the same place, so these are hidden from assistive technology and skipped by the
 * keyboard. Still, with reduced motion.
 */
export function AskAgentSparkles() {
  const available = useAskAvailable()
  const reduceMotion = usePrefersReducedMotion()
  const floaters = useFloatersAfterLoad()
  const refs = useRef<(HTMLAnchorElement | null)[]>([])

  useEffect(() => {
    if (!available || floaters.length === 0) return
    const place = () =>
      floaters.forEach((f, i) => {
        const el = refs.current[i]
        if (el) el.style.transform = `translate3d(${f.x}px, ${f.y}px, 0) rotate(${f.angle}deg)`
      })
    place()
    if (reduceMotion) return
    let frame = 0
    let last = performance.now()
    let clock = 0
    const tick = (now: number) => {
      const dt = Math.min(0.05, (now - last) / 1000) // seconds; no jump after a hidden tab
      last = now
      clock += dt
      const w = window.innerWidth
      const h = window.innerHeight
      floaters.forEach((f, i) => {
        if (Math.random() < dt * 0.08) {
          // Every ten seconds or so, a gentle change of course.
          const turn = rand(-0.9, 0.9)
          const { vx, vy } = f
          f.vx = vx * Math.cos(turn) - vy * Math.sin(turn)
          f.vy = vx * Math.sin(turn) + vy * Math.cos(turn)
        }
        f.x += f.vx * dt
        f.y += f.vy * dt
        f.angle =
          f.item.kind === 'sparkle' ? f.angle + f.spin * dt : Math.sin(clock * 0.6 + i) * 10
        if (f.x < 0 || f.x > w - f.w) {
          f.vx = f.x < 0 ? Math.abs(f.vx) : -Math.abs(f.vx)
          f.x = Math.min(Math.max(f.x, 0), Math.max(0, w - f.w))
        }
        if (f.y < 0 || f.y > h - f.h) {
          f.vy = f.y < 0 ? Math.abs(f.vy) : -Math.abs(f.vy)
          f.y = Math.min(Math.max(f.y, 0), Math.max(0, h - f.h))
        }
      })
      place()
      frame = requestAnimationFrame(tick)
    }
    frame = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(frame)
  }, [available, reduceMotion, floaters])

  if (!available || floaters.length === 0) return null
  return (
    <div className="auth-sparkles" aria-hidden="true">
      {floaters.map((f, i) => {
        const topic = f.item.kind === 'sparkle' ? undefined : f.item
        const variant = f.item.kind === 'sparkle' ? `sparkle auth-float--${f.item.tone}` : f.item.kind
        return (
          <a
            key={i}
            ref={(el) => {
              refs.current[i] = el
            }}
            href={askHref(topic?.question)}
            tabIndex={-1}
            title={topic ? `${topic.question} Ask DocuMind AI` : 'Ask DocuMind AI'}
            className={`auth-float auth-float--${variant}`}
            style={{ width: f.w, height: f.h }}
          >
            <FloaterFace item={f.item} size={f.h} />
          </a>
        )
      })}
    </div>
  )
}

export function AskAgentLink({ title }: { title: string }) {
  if (!useAskAvailable()) return null
  return (
    <a href={askHref()} className="auth-ask">
      <span className="auth-ask__icon" aria-hidden="true">
        <Icon name="sparkles" size={16} />
      </span>
      <span className="auth-ask__text">
        <strong>{title}</strong>
        <span>Ask DocuMind AI about features, security and pricing.</span>
      </span>
      <Icon name="arrowRight" size={16} />
    </a>
  )
}
