/**
 * Step 5 of the wizard (design §2): place and move fields on the PDF.
 *
 * Pick a recipient and a field type, then click the page to place it (or press Enter on the
 * type to drop it on the page in view). Drag a field to move it, drag its corner to resize,
 * or select it and use the arrow keys (Shift moves further). Delete removes it. Positions are
 * kept in PDF points of the displayed page, never in pixels.
 */
import type { PDFDocumentProxy } from 'pdfjs-dist'
import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type MouseEvent, type PointerEvent } from 'react'

import { Button, Field, Icon, Select, TextInput } from '../../components/ui'
import { FIELD_LABEL, FIELD_TYPES, type FieldInput, type FieldType, type Recipient } from './api'
import { boxStyle, clampBox, displaySize, placeAt, type Box, type PageGeometry, type Size } from './pdf/geometry'
import { isServerFilled, localKey } from './logic'
import { PdfPage } from './pdf/PdfView'

export interface DraftField extends FieldInput {
  key: string
}


interface Drag {
  key: string
  mode: 'move' | 'resize'
  startX: number
  startY: number
  origin: Box
  scale: number
  page: Size
}

export function FieldEditor({
  doc,
  pages,
  recipients,
  fields,
  onChange,
}: {
  doc: PDFDocumentProxy | null
  pages: PageGeometry[]
  recipients: Recipient[]
  fields: DraftField[]
  onChange: (fields: DraftField[]) => void
}) {
  const [chosenRecipient, setRecipientId] = useState(recipients[0]?.id ?? '')
  // A removed recipient falls back to the first one.
  const recipientId = recipients.some((r) => r.id === chosenRecipient) ? chosenRecipient : (recipients[0]?.id ?? '')
  const [armed, setArmed] = useState<FieldType | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const [pageInView, setPageInView] = useState(0)
  const drag = useRef<Drag | null>(null)
  const scroller = useRef<HTMLDivElement>(null)

  const number = (id: string) => recipients.findIndex((r) => r.id === id) + 1
  const current = fields.find((f) => f.key === selected) ?? null
  const update = useCallback(
    (key: string, change: Partial<DraftField>) => onChange(fields.map((f) => (f.key === key ? { ...f, ...change } : f))),
    [fields, onChange],
  )

  // Which page is in view, for keyboard placement.
  useEffect(() => {
    const root = scroller.current
    if (!root) return
    const seen = new IntersectionObserver(
      (entries) => {
        const top = entries.filter((e) => e.isIntersecting).sort((a, b) => b.intersectionRatio - a.intersectionRatio)[0]
        if (top) setPageInView(Number((top.target as HTMLElement).dataset.page ?? 0))
      },
      { threshold: [0.25, 0.5, 0.75] },
    )
    root.querySelectorAll('.pdf-page').forEach((el) => seen.observe(el))
    return () => seen.disconnect()
  }, [pages.length])

  const add = (type: FieldType, pageIndex: number, point?: { x: number; y: number }) => {
    if (!recipientId) return
    const spec = FIELD_TYPES.find((t) => t.type === type)!
    const page = displaySize(pages[pageIndex])
    const box = placeAt(point ?? { x: page.width / 2, y: page.height / 3 }, spec, page)
    const field: DraftField = {
      key: localKey(),
      recipient_id: recipientId,
      type,
      page_index: pageIndex,
      ...box,
      required: type !== 'checkbox',
      label: null,
    }
    onChange([...fields, field])
    setSelected(field.key)
    setArmed(null)
  }

  const remove = (key: string) => {
    onChange(fields.filter((f) => f.key !== key))
    setSelected(null)
  }

  const onPageClick = (event: MouseEvent<HTMLDivElement>, pageIndex: number, size: Size) => {
    if (!armed) {
      setSelected(null)
      return
    }
    const rect = event.currentTarget.getBoundingClientRect()
    const scale = rect.width / size.width
    add(armed, pageIndex, { x: (event.clientX - rect.left) / scale, y: (event.clientY - rect.top) / scale })
  }

  const startDrag = (event: PointerEvent<HTMLElement>, f: DraftField, mode: Drag['mode']) => {
    event.stopPropagation()
    if (event.button !== 0) return
    const overlay = (event.currentTarget.closest('.pdf-page__overlay') as HTMLElement | null)?.getBoundingClientRect()
    if (!overlay) return
    const page = displaySize(pages[f.page_index])
    setSelected(f.key)
    drag.current = {
      key: f.key,
      mode,
      startX: event.clientX,
      startY: event.clientY,
      origin: { x: f.x, y: f.y, width: f.width, height: f.height },
      scale: overlay.width / page.width,
      page,
    }
    event.currentTarget.setPointerCapture(event.pointerId)
  }

  const moveDrag = (event: PointerEvent<HTMLElement>) => {
    const d = drag.current
    if (!d) return
    const dx = (event.clientX - d.startX) / d.scale
    const dy = (event.clientY - d.startY) / d.scale
    const next =
      d.mode === 'move'
        ? { ...d.origin, x: d.origin.x + dx, y: d.origin.y + dy }
        : { ...d.origin, width: d.origin.width + dx, height: d.origin.height + dy }
    update(d.key, clampBox(next, d.page))
  }

  const endDrag = () => {
    drag.current = null
  }

  const onFieldKey = (event: KeyboardEvent<HTMLElement>, f: DraftField) => {
    const step = event.shiftKey ? 10 : 1
    const moves: Record<string, [number, number]> = {
      ArrowLeft: [-step, 0],
      ArrowRight: [step, 0],
      ArrowUp: [0, -step],
      ArrowDown: [0, step],
    }
    if (event.key in moves) {
      event.preventDefault()
      const [dx, dy] = moves[event.key]
      update(f.key, clampBox({ x: f.x + dx, y: f.y + dy, width: f.width, height: f.height }, displaySize(pages[f.page_index])))
    } else if (event.key === 'Delete' || event.key === 'Backspace') {
      event.preventDefault()
      remove(f.key)
    } else if (event.key === 'Escape') {
      setSelected(null)
    }
  }

  return (
    <div className="field-editor" onKeyDown={(e) => e.key === 'Escape' && setArmed(null)}>
      <aside className="field-editor__palette" aria-label="Add fields">
        <Field label="Fields for">
          <Select value={recipientId} onChange={(e) => setRecipientId(e.target.value)}>
            {recipients.map((r, i) => (
              <option key={r.id} value={r.id}>
                {i + 1}. {r.name} ({r.role === 'approver' ? 'approves' : 'signs'})
              </option>
            ))}
          </Select>
        </Field>
        <p className="field__hint" id="palette-hint">
          Choose a field, then click where it goes on the page. Press Enter on a field to drop it on the page in view.
        </p>
        <div className="field-palette" role="group" aria-label="Field types" aria-describedby="palette-hint">
          {FIELD_TYPES.map((t) => (
            <button
              key={t.type}
              type="button"
              className="field-palette__item"
              aria-pressed={armed === t.type}
              onClick={(e) => (e.detail === 0 ? add(t.type, pageInView) : setArmed(armed === t.type ? null : t.type))}
            >
              <span className={`field-chip field-chip--${t.type}`} aria-hidden="true" />
              {t.label}
              {isServerFilled(t.type) && <span className="field-palette__note">filled in automatically</span>}
            </button>
          ))}
        </div>
        {armed && (
          <p className="field-editor__armed" role="status">
            Click on the page to place the {FIELD_LABEL[armed].toLowerCase()} field. Press Escape to cancel.
          </p>
        )}

        {current && (
          <section className="field-inspector" aria-label="Selected field">
            <h3>{FIELD_LABEL[current.type]}</h3>
            <Field label="Recipient">
              <Select value={current.recipient_id} onChange={(e) => update(current.key, { recipient_id: e.target.value })}>
                {recipients.map((r, i) => (
                  <option key={r.id} value={r.id}>
                    {i + 1}. {r.name}
                  </option>
                ))}
              </Select>
            </Field>
            {(current.type === 'text' || current.type === 'company' || current.type === 'checkbox') && (
              <>
                <Field label="Label" hint="Shown to the signer, e.g. “Job title”.">
                  <TextInput
                    value={current.label ?? ''}
                    maxLength={200}
                    onChange={(e) => update(current.key, { label: e.target.value || null })}
                  />
                </Field>
                <label className="checkbox">
                  <input
                    type="checkbox"
                    checked={current.required ?? true}
                    onChange={(e) => update(current.key, { required: e.target.checked })}
                  />
                  Required
                </label>
              </>
            )}
            <p className="field__hint">
              Page {current.page_index + 1} · {Math.round(current.width)} × {Math.round(current.height)} pt
            </p>
            <Button variant="danger" size="sm" icon="trash" onClick={() => remove(current.key)}>
              Remove field
            </Button>
          </section>
        )}
      </aside>

      <div className="field-editor__pages" ref={scroller}>
        {pages.map((page) => (
          <PdfPage
            key={page.index}
            doc={doc}
            page={page}
            label={`Page ${page.index + 1} of ${pages.length}`}
            className={armed ? 'pdf-page--placing' : undefined}
          >
            {(size) => (
              <div className="field-layer" onClick={(e) => onPageClick(e, page.index, size)}>
                {fields
                  .filter((f) => f.page_index === page.index)
                  .map((f) => {
                    const owner = recipients.find((r) => r.id === f.recipient_id)
                    return (
                      <div
                        key={f.key}
                        role="button"
                        tabIndex={0}
                        className={`field-box field-box--${f.type}${f.key === selected ? ' field-box--selected' : ''}${
                          f.recipient_id === recipientId ? ' field-box--mine' : ''
                        }`}
                        style={boxStyle(f, size)}
                        aria-label={`${FIELD_LABEL[f.type]} for ${owner?.name ?? 'a removed recipient'}, page ${page.index + 1}`}
                        aria-pressed={f.key === selected}
                        onClick={(e) => {
                          e.stopPropagation()
                          setSelected(f.key)
                        }}
                        onKeyDown={(e) => onFieldKey(e, f)}
                        onPointerDown={(e) => startDrag(e, f, 'move')}
                        onPointerMove={moveDrag}
                        onPointerUp={endDrag}
                        onPointerCancel={endDrag}
                      >
                        <span className="field-box__label">
                          <span className="field-box__who">{number(f.recipient_id) || '?'}</span>
                          {f.type === 'checkbox' ? <Icon name="check" size={12} /> : FIELD_LABEL[f.type]}
                        </span>
                        {f.key === selected && f.type !== 'checkbox' && (
                          <span
                            className="field-box__resize"
                            aria-hidden="true"
                            onPointerDown={(e) => startDrag(e, f, 'resize')}
                            onPointerMove={moveDrag}
                            onPointerUp={endDrag}
                            onPointerCancel={endDrag}
                          />
                        )}
                      </div>
                    )
                  })}
              </div>
            )}
          </PdfPage>
        ))}
      </div>
    </div>
  )
}
