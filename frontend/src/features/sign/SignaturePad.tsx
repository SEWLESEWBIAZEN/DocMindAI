/**
 * Draw or type a signature (design §2, portal). Drawing records pointer strokes on a canvas and
 * exports a transparent PNG; typing sends the text and the server renders it. Typing is the
 * keyboard and screen-reader path, so it is always offered.
 */
import { useEffect, useRef, useState, type PointerEvent } from 'react'

// Remount (key) per field: state starts from the recipient's name each time.

import { Alert, Button, Dialog, Field, TextInput } from '../../components/ui'
import { initialsOf } from './logic'

const INK = '#101318'

type Stroke = { x: number; y: number }[]

export type SignatureInput = { method: 'drawn'; image: Blob; preview: string } | { method: 'typed'; text: string }

function DrawPad({ onChange }: { onChange: (empty: boolean) => void }) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const strokes = useRef<Stroke[]>([])
  const drawing = useRef(false)
  const [count, setCount] = useState(0)

  const paint = () => {
    const c = canvas.current
    const ctx = c?.getContext('2d')
    if (!c || !ctx) return
    ctx.clearRect(0, 0, c.width, c.height)
    ctx.lineCap = 'round'
    ctx.lineJoin = 'round'
    ctx.strokeStyle = INK
    ctx.lineWidth = 2.6 * (c.width / c.clientWidth || 1)
    for (const stroke of strokes.current) {
      ctx.beginPath()
      stroke.forEach((p, i) => (i ? ctx.lineTo(p.x * c.width, p.y * c.height) : ctx.moveTo(p.x * c.width, p.y * c.height)))
      if (stroke.length === 1) ctx.lineTo(stroke[0].x * c.width + 0.5, stroke[0].y * c.height)
      ctx.stroke()
    }
  }

  useEffect(() => {
    const c = canvas.current
    if (!c) return
    const fit = () => {
      const ratio = Math.min(window.devicePixelRatio || 1, 3)
      c.width = Math.round(c.clientWidth * ratio)
      c.height = Math.round(c.clientHeight * ratio)
      paint()
    }
    fit()
    const resize = new ResizeObserver(fit)
    resize.observe(c)
    return () => resize.disconnect()
  }, [])

  const point = (e: PointerEvent<HTMLCanvasElement>) => {
    const rect = e.currentTarget.getBoundingClientRect()
    return { x: (e.clientX - rect.left) / rect.width, y: (e.clientY - rect.top) / rect.height }
  }

  return (
    <div className="signature-pad">
      <canvas
        ref={canvas}
        className="signature-pad__canvas"
        aria-label="Signature drawing area. Draw with a mouse, finger or pen, or use the Type tab."
        role="img"
        onPointerDown={(e) => {
          e.currentTarget.setPointerCapture(e.pointerId)
          drawing.current = true
          strokes.current.push([point(e)])
          paint()
        }}
        onPointerMove={(e) => {
          if (!drawing.current) return
          strokes.current[strokes.current.length - 1].push(point(e))
          paint()
        }}
        onPointerUp={() => {
          if (!drawing.current) return
          drawing.current = false
          setCount(strokes.current.length)
          onChange(strokes.current.length === 0)
        }}
        onPointerCancel={() => {
          drawing.current = false
        }}
      />
      <span className="signature-pad__line" aria-hidden="true" />
      <div className="signature-pad__actions">
        <Button
          size="sm"
          variant="ghost"
          disabled={count === 0}
          onClick={() => {
            strokes.current.pop()
            setCount(strokes.current.length)
            onChange(strokes.current.length === 0)
            paint()
          }}
        >
          Undo
        </Button>
        <Button
          size="sm"
          variant="ghost"
          disabled={count === 0}
          onClick={() => {
            strokes.current = []
            setCount(0)
            onChange(true)
            paint()
          }}
        >
          Clear
        </Button>
      </div>
    </div>
  )
}

/** The pad's drawing as a PNG, or null when nothing is drawn. */
async function exportPad(root: HTMLElement | null): Promise<Blob | null> {
  const canvas = root?.querySelector<HTMLCanvasElement>('.signature-pad__canvas')
  if (!canvas) return null
  return new Promise((resolve) => canvas.toBlob((blob) => resolve(blob), 'image/png'))
}

export function SignatureDialog({
  open,
  kind,
  name,
  onClose,
  onSave,
}: {
  open: boolean
  kind: 'signature' | 'initials'
  name: string
  onClose: () => void
  onSave: (input: SignatureInput) => Promise<void>
}) {
  const [mode, setMode] = useState<'draw' | 'type'>('draw')
  const [empty, setEmpty] = useState(true)
  const [text, setText] = useState(() => (kind === 'initials' ? initialsOf(name) : name))
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const body = useRef<HTMLDivElement>(null)
  const label = kind === 'initials' ? 'initials' : 'signature'

  const save = async () => {
    setBusy(true)
    setError(null)
    try {
      if (mode === 'draw') {
        const image = await exportPad(body.current)
        if (!image || empty) throw new Error(`Draw your ${label} first.`)
        await onSave({ method: 'drawn', image, preview: URL.createObjectURL(image) })
      } else {
        if (!text.trim()) throw new Error(`Type your ${label} first.`)
        await onSave({ method: 'typed', text: text.trim() })
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog
      open={open}
      title={kind === 'initials' ? 'Add your initials' : 'Add your signature'}
      description={`Draw it with a mouse, finger or pen, or type it. It is used only in this field, and you can redo it until you finish.`}
      onClose={onClose}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" loading={busy} onClick={() => void save()}>
            Use this {label}
          </Button>
        </>
      }
    >
      <div ref={body} className="stack">
        <div className="segmented" role="group" aria-label="How to add it">
          <Button size="sm" variant="ghost" aria-pressed={mode === 'draw'} onClick={() => setMode('draw')}>
            Draw
          </Button>
          <Button size="sm" variant="ghost" aria-pressed={mode === 'type'} onClick={() => setMode('type')}>
            Type
          </Button>
        </div>
        {error && <Alert tone="error">{error}</Alert>}
        {mode === 'draw' ? (
          <DrawPad onChange={setEmpty} />
        ) : (
          <>
            <Field label={kind === 'initials' ? 'Your initials' : 'Your name'}>
              <TextInput value={text} maxLength={kind === 'initials' ? 10 : 120} onChange={(e) => setText(e.target.value)} autoFocus />
            </Field>
            <div className="signature-preview" aria-hidden="true">
              {text || ' '}
            </div>
          </>
        )}
      </div>
    </Dialog>
  )
}
