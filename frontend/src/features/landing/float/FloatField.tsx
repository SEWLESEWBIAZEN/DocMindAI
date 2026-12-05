/**
 * Floating AI sparkles and the things DocuMind works with (PDF, Word and text files,
 * search, citations, signing, privacy, teams, voice, workspaces, pricing), drifting slowly
 * in random directions. Each links to the public agent (ADR 0044); a topic opens it with its
 * question filled in, never sent.
 *
 * Decoration must never slow the page down (a hard rule):
 * - nothing is created until the page has loaded and the browser is idle;
 * - per frame only `transform` changes (no layout, no filters); one rAF loop per field;
 * - the loop stops while the field is off screen or the tab is hidden;
 * - still with reduced motion.
 *
 * Mouse-only shortcuts: every page that shows a field also has a normal, accessible link to
 * the agent, so the floaters are hidden from assistive technology and skipped by the keyboard.
 */
import { useEffect, useRef, useState, type MouseEvent } from 'react'

import { Icon } from '../../../components/ui'
import { usePrefersReducedMotion } from '../hooks'
import { askHref, FLOATING_TOPICS, type FloatingTopic } from './topics'

type Item = { kind: 'sparkle'; tone: 'solid' | 'glass' } | FloatingTopic

type Floater = {
  x: number
  y: number
  vx: number
  vy: number
  w: number
  h: number
  spin: number
  angle: number
  item: Item
}

/** How many sparkles and topics for a field of this size. */
export type FloatCounts = (width: number, height: number) => [sparkles: number, topics: number]

const rand = (min: number, max: number) => min + Math.random() * (max - min)

function shuffled<T>(items: readonly T[]): T[] {
  const out = [...items]
  for (let i = out.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1))
    ;[out[i], out[j]] = [out[j], out[i]]
  }
  return out
}

function makeFloaters(
  width: number,
  height: number,
  counts: FloatCounts,
  scale: number,
  pool: readonly FloatingTopic[],
): Floater[] {
  const [sparkles, topics] = counts(width, height)
  const items: Item[] = [
    ...Array.from({ length: sparkles }, (_, i) => ({
      kind: 'sparkle' as const,
      tone: i % 2 ? ('glass' as const) : ('solid' as const),
    })),
    ...shuffled(pool).slice(0, topics),
  ]
  return items.map((item) => {
    const size = Math.round((item.kind === 'sparkle' ? rand(26, 44) : rand(34, 48)) * scale)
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

function Face({ item, size }: { item: Item; size: number }) {
  if (item.kind === 'sparkle') return <Icon name="sparkles" size={Math.round(size * 0.46)} />
  if (item.kind === 'icon') return <Icon name={item.icon} size={Math.round(size * 0.44)} />
  return (
    <>
      <span className="dm-float__lines" />
      <span className={`dm-float__type dm-float__type--${item.type}`}>{item.label}</span>
    </>
  )
}

/** Calls ``create`` once the page has loaded and the browser is idle; returns a canceller. */
function afterLoadIdle(create: () => void): () => void {
  let cancel = () => {}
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
}

/** On the landing page itself: fill in the question without leaving or reloading it. */
function pickInPage(event: MouseEvent<HTMLAnchorElement>, question: string | undefined) {
  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
  event.preventDefault()
  window.history.pushState(window.history.state, '', askHref(question))
  window.dispatchEvent(new HashChangeEvent('hashchange'))
}

export function FloatField({
  area,
  counts,
  className,
  scale = 1,
  inPage = false,
  pool = FLOATING_TOPICS,
}: {
  /** ``viewport``: fixed over the whole window. ``parent``: fills its positioned parent. */
  area: 'viewport' | 'parent'
  counts: FloatCounts
  className?: string
  /** Size of the floaters relative to the default. */
  scale?: number
  /** The agent is on this page: open it in place instead of navigating. */
  inPage?: boolean
  /** The topics to pick from (default: all). */
  pool?: readonly FloatingTopic[]
}) {
  const reduceMotion = usePrefersReducedMotion()
  const box = useRef<HTMLDivElement>(null)
  const refs = useRef<(HTMLAnchorElement | null)[]>([])
  const [floaters, setFloaters] = useState<Floater[]>([])

  useEffect(
    () =>
      afterLoadIdle(() => {
        const el = box.current
        if (!el) return
        const { width, height } = el.getBoundingClientRect()
        if (width < 40 || height < 40) return // hidden (e.g. a narrow screen): nothing to animate
        setFloaters(makeFloaters(width, height, counts, scale, pool))
      }),
    [counts, scale, pool],
  )

  useEffect(() => {
    const el = box.current
    if (!el || floaters.length === 0) return
    let width = el.clientWidth
    let height = el.clientHeight
    const place = () =>
      floaters.forEach((f, i) => {
        const node = refs.current[i]
        if (node) node.style.transform = `translate3d(${f.x}px, ${f.y}px, 0) rotate(${f.angle}deg)`
      })
    place()
    if (reduceMotion) return

    let frame = 0
    let last = 0
    let clock = 0
    const tick = (now: number) => {
      const dt = last ? Math.min(0.05, (now - last) / 1000) : 0 // no jump after a pause
      last = now
      clock += dt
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
        f.angle = f.item.kind === 'sparkle' ? f.angle + f.spin * dt : Math.sin(clock * 0.6 + i) * 10
        if (f.x < 0 || f.x > width - f.w) {
          f.vx = f.x < 0 ? Math.abs(f.vx) : -Math.abs(f.vx)
          f.x = Math.min(Math.max(f.x, 0), Math.max(0, width - f.w))
        }
        if (f.y < 0 || f.y > height - f.h) {
          f.vy = f.y < 0 ? Math.abs(f.vy) : -Math.abs(f.vy)
          f.y = Math.min(Math.max(f.y, 0), Math.max(0, height - f.h))
        }
      })
      place()
      frame = requestAnimationFrame(tick)
    }
    const start = () => {
      if (!frame) {
        last = 0
        frame = requestAnimationFrame(tick)
      }
    }
    const stop = () => {
      cancelAnimationFrame(frame)
      frame = 0
    }

    // Read sizes only on resize, never per frame (no forced layout in the loop).
    const resize =
      typeof ResizeObserver === 'function'
        ? new ResizeObserver(() => {
            width = el.clientWidth
            height = el.clientHeight
          })
        : null
    resize?.observe(el)
    // Stop while scrolled out of view (where the browser can tell; otherwise just run).
    const seen =
      typeof IntersectionObserver === 'function'
        ? new IntersectionObserver(([entry]) => (entry.isIntersecting ? start() : stop()))
        : null
    if (seen) seen.observe(el)
    else start()
    return () => {
      stop()
      resize?.disconnect()
      seen?.disconnect()
    }
  }, [floaters, reduceMotion])

  return (
    <div ref={box} className={['dm-float-field', `dm-float-field--${area}`, className].filter(Boolean).join(' ')} aria-hidden="true">
      {floaters.map((f, i) => {
        const topic = f.item.kind === 'sparkle' ? undefined : f.item
        const variant = f.item.kind === 'sparkle' ? `sparkle dm-float--${f.item.tone}` : f.item.kind
        return (
          <a
            key={i}
            ref={(node) => {
              refs.current[i] = node
            }}
            href={askHref(topic?.question)}
            onClick={inPage ? (e) => pickInPage(e, topic?.question) : undefined}
            tabIndex={-1}
            title={topic ? `${topic.question} Ask DocuMind AI` : 'Ask DocuMind AI'}
            className={`dm-float dm-float--${variant}`}
            style={{ width: f.w, height: f.h }}
          >
            <Face item={f.item} size={f.h} />
          </a>
        )
      })}
    </div>
  )
}
