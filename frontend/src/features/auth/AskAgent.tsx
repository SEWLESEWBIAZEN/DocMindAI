/**
 * The way to the public "Ask DocuMind" agent from the sign-in and sign-up pages (ADR 0044),
 * shown only while the agent is on.
 */
import { useEffect, useRef, useState } from 'react'

import { Icon } from '../../components/ui'
import { useAskAvailable } from '../landing/ask/availability'
import { usePrefersReducedMotion } from '../landing/hooks'

type Sparkle = {
  x: number
  y: number
  vx: number
  vy: number
  size: number
  spin: number
  angle: number
  tone: 'solid' | 'glass'
}

const rand = (min: number, max: number) => min + Math.random() * (max - min)

function makeSparkles(width: number, height: number): Sparkle[] {
  const count = width < 640 ? 5 : width < 1100 ? 7 : 9
  return Array.from({ length: count }, (_, i) => {
    const size = Math.round(rand(26, 46))
    const speed = rand(9, 22) // px per second: a slow drift
    const heading = rand(0, Math.PI * 2) // any direction
    return {
      x: rand(0, Math.max(1, width - size)),
      y: rand(0, Math.max(1, height - size)),
      vx: Math.cos(heading) * speed,
      vy: Math.sin(heading) * speed,
      size,
      spin: rand(-12, 12),
      angle: rand(0, 360),
      tone: i % 3 === 0 ? 'glass' : 'solid',
    }
  })
}

/**
 * AI sparkles drifting slowly behind the form, each a link to the agent. They bounce off
 * the window's edges and now and then change course. Mouse-only shortcuts: the link card
 * in the form is the accessible way to the same place, so these are hidden from assistive
 * technology and skipped by the keyboard. Still, with reduced motion.
 */
export function AskAgentSparkles() {
  const available = useAskAvailable()
  const reduceMotion = usePrefersReducedMotion()
  const [sparkles] = useState(() =>
    typeof window === 'undefined' ? [] : makeSparkles(window.innerWidth, window.innerHeight),
  )
  const refs = useRef<(HTMLAnchorElement | null)[]>([])

  useEffect(() => {
    if (!available) return
    const place = () =>
      sparkles.forEach((s, i) => {
        const el = refs.current[i]
        if (el) el.style.transform = `translate3d(${s.x}px, ${s.y}px, 0) rotate(${s.angle}deg)`
      })
    place()
    if (reduceMotion) return
    let frame = 0
    let last = performance.now()
    const tick = (now: number) => {
      const dt = Math.min(0.05, (now - last) / 1000) // seconds; no jump after a hidden tab
      last = now
      const w = window.innerWidth
      const h = window.innerHeight
      for (const s of sparkles) {
        if (Math.random() < dt * 0.08) {
          // Every ten seconds or so, a gentle change of course.
          const turn = rand(-0.9, 0.9)
          const { vx, vy } = s
          s.vx = vx * Math.cos(turn) - vy * Math.sin(turn)
          s.vy = vx * Math.sin(turn) + vy * Math.cos(turn)
        }
        s.x += s.vx * dt
        s.y += s.vy * dt
        s.angle += s.spin * dt
        if (s.x < 0 || s.x > w - s.size) {
          s.vx = s.x < 0 ? Math.abs(s.vx) : -Math.abs(s.vx)
          s.x = Math.min(Math.max(s.x, 0), Math.max(0, w - s.size))
        }
        if (s.y < 0 || s.y > h - s.size) {
          s.vy = s.y < 0 ? Math.abs(s.vy) : -Math.abs(s.vy)
          s.y = Math.min(Math.max(s.y, 0), Math.max(0, h - s.size))
        }
      }
      place()
      frame = requestAnimationFrame(tick)
    }
    frame = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(frame)
  }, [available, reduceMotion, sparkles])

  if (!available) return null
  return (
    <div className="auth-sparkles" aria-hidden="true">
      {sparkles.map((s, i) => (
        <a
          key={i}
          ref={(el) => {
            refs.current[i] = el
          }}
          href="/#ask"
          tabIndex={-1}
          title="Ask DocuMind AI"
          className={`auth-sparkle auth-sparkle--${s.tone}`}
          style={{ width: s.size, height: s.size }}
        >
          <Icon name="sparkles" size={Math.round(s.size * 0.46)} />
        </a>
      ))}
    </div>
  )
}

export function AskAgentLink({ title }: { title: string }) {
  if (!useAskAvailable()) return null
  return (
    <a href="/#ask" className="auth-ask">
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
