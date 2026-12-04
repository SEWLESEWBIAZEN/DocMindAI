/** PDF.js is loaded only on pages that show a PDF; its worker and assets come from /pdfjs/. */
import type { PDFDocumentLoadingTask, PDFDocumentProxy } from 'pdfjs-dist'
import { useEffect, useState } from 'react'

type PdfJs = typeof import('pdfjs-dist')
let loader: Promise<PdfJs> | null = null

function pdfjs(): Promise<PdfJs> {
  loader ??= Promise.all([import('pdfjs-dist'), import('pdfjs-dist/build/pdf.worker.min.mjs?url')]).then(
    ([lib, worker]) => {
      lib.GlobalWorkerOptions.workerSrc = worker.default
      return lib
    },
  )
  return loader
}

/** Open a PDF from bytes. The bytes are copied: PDF.js hands its buffer to the worker. */
export function usePdfDocument(bytes: ArrayBuffer | undefined): { doc: PDFDocumentProxy | null; error: unknown } {
  const [state, setState] = useState<{ doc: PDFDocumentProxy | null; error: unknown }>({ doc: null, error: null })
  useEffect(() => {
    if (!bytes) return
    let cancelled = false
    let task: PDFDocumentLoadingTask | null = null
    void (async () => {
      try {
        const lib = await pdfjs()
        if (cancelled) return
        task = lib.getDocument({
          data: new Uint8Array(bytes.slice(0)),
          cMapUrl: '/pdfjs/cmaps/',
          cMapPacked: true,
          standardFontDataUrl: '/pdfjs/standard_fonts/',
          wasmUrl: '/pdfjs/wasm/',
          enableXfa: false,
        })
        const opened = await task.promise
        if (!cancelled) setState({ doc: opened, error: null })
      } catch (error) {
        if (!cancelled) setState({ doc: null, error })
      }
    })()
    return () => {
      cancelled = true
      void task?.destroy()
    }
  }, [bytes])
  return state
}
