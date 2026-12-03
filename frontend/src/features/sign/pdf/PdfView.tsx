/**
 * PDF rendering with PDF.js (design §2, §6.3). PDF.js is loaded only on the pages that show a
 * PDF, its worker and run-time assets come from our own origin (/pdfjs/), and pages render to
 * canvas only, with no text or annotation layers. Overlays are positioned in percentages of the
 * displayed page, so they line up at any width.
 */
import type { PDFDocumentProxy, RenderTask } from 'pdfjs-dist'
import { useEffect, useRef, useState, type ReactNode } from 'react'

import { Skeleton } from '../../../components/ui'
import { displaySize, type PageGeometry, type Size } from './geometry'

/** One page: a canvas sized to its container, rendered when it scrolls into view. */
export function PdfPage({
  doc,
  page,
  label,
  children,
  className,
}: {
  doc: PDFDocumentProxy | null
  page: PageGeometry
  label: string
  children?: (size: Size) => ReactNode
  className?: string
}) {
  const size = displaySize(page)
  const frame = useRef<HTMLDivElement>(null)
  const canvas = useRef<HTMLCanvasElement>(null)
  const [width, setWidth] = useState(0)
  const [visible, setVisible] = useState(false)
  const [rendered, setRendered] = useState(false)

  useEffect(() => {
    const el = frame.current
    if (!el) return
    const resize = new ResizeObserver(([entry]) => setWidth(Math.round(entry.contentRect.width)))
    resize.observe(el)
    const seen = new IntersectionObserver(([entry]) => entry.isIntersecting && setVisible(true), { rootMargin: '600px 0px' })
    seen.observe(el)
    return () => {
      resize.disconnect()
      seen.disconnect()
    }
  }, [])

  useEffect(() => {
    if (!doc || !visible || !width || !canvas.current) return
    let task: RenderTask | null = null
    let cancelled = false
    void (async () => {
      const pdfPage = await doc.getPage(page.index + 1)
      if (cancelled || !canvas.current) return
      const ratio = Math.min(window.devicePixelRatio || 1, 3)
      const viewport = pdfPage.getViewport({ scale: (width / size.width) * ratio })
      const target = canvas.current
      target.width = Math.round(viewport.width)
      target.height = Math.round(viewport.height)
      task = pdfPage.render({ canvas: target, viewport })
      try {
        await task.promise
        if (!cancelled) setRendered(true)
      } catch {
        // cancelled by a newer render
      }
    })()
    return () => {
      cancelled = true
      task?.cancel()
    }
  }, [doc, visible, width, page.index, size.width])

  return (
    <div
      ref={frame}
      className={`pdf-page${className ? ` ${className}` : ''}`}
      style={{ aspectRatio: `${size.width} / ${size.height}` }}
      data-page={page.index}
    >
      <canvas ref={canvas} className="pdf-page__canvas" role="img" aria-label={label} />
      {!rendered && (
        <div className="pdf-page__placeholder" aria-hidden="true">
          <Skeleton lines={4} />
        </div>
      )}
      {children && <div className="pdf-page__overlay">{children(size)}</div>}
    </div>
  )
}
