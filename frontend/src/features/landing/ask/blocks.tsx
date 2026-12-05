/**
 * Parsing for a visitor answer: paragraphs, bullet lists, **bold** and [n] citation
 * markers. Everything becomes React text nodes; no HTML is ever parsed.
 */
import { Fragment, type ReactNode } from 'react'

export type Block = { kind: 'p' | 'note'; text: string } | { kind: 'list'; items: string[] }

const BULLET = /^\s*(?:[-*•]|\d+[.)])\s+/
const NOTE = /^\s*(?:\*\*)?good to know:?(?:\*\*)?:?\s*/i

export function toBlocks(text: string): Block[] {
  const blocks: Block[] = []
  for (const raw of text.replace(/\r\n?/g, '\n').split('\n')) {
    const line = raw.trim()
    if (!line) {
      blocks.push({ kind: 'p', text: '' })
      continue
    }
    if (BULLET.test(line)) {
      const item = line.replace(BULLET, '')
      const last = blocks[blocks.length - 1]
      if (last?.kind === 'list') last.items.push(item)
      else blocks.push({ kind: 'list', items: [item] })
    } else if (NOTE.test(line)) {
      blocks.push({ kind: 'note', text: line.replace(NOTE, '') })
    } else {
      const last = blocks[blocks.length - 1]
      if (last?.kind === 'p' && last.text) last.text += ` ${line}`
      else blocks.push({ kind: 'p', text: line })
    }
  }
  return blocks.filter((b) => b.kind !== 'p' || b.text)
}

/** **bold** and [n] markers; a marker without a matching source stays plain text. */
export function inline(
  text: string,
  cited: ReadonlySet<number>,
  active: number | null,
  onCite: (n: number) => void,
): ReactNode[] {
  const out: ReactNode[] = []
  const pattern = /\*\*(.+?)\*\*|\[(\d{1,2})\]/g
  let at = 0
  let key = 0
  for (const m of text.matchAll(pattern)) {
    if (m.index > at) out.push(text.slice(at, m.index))
    if (m[1] !== undefined) {
      out.push(<strong key={key++}>{m[1]}</strong>)
    } else {
      const n = Number(m[2])
      out.push(
        cited.has(n) ? (
          <button
            key={key++}
            type="button"
            className="lp-cite"
            aria-label={`Source ${n}`}
            aria-pressed={active === n}
            data-active={active === n || undefined}
            onClick={() => onCite(n)}
          >
            {n}
          </button>
        ) : (
          <Fragment key={key++}>{m[0]}</Fragment>
        ),
      )
    }
    at = m.index + m[0].length
  }
  if (at < text.length) out.push(text.slice(at))
  return out
}
