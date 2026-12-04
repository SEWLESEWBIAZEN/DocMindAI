/**
 * Field coordinates (design §6.3). Fields are stored in PDF points, in the page's *displayed*
 * space: the CropBox after /Rotate, origin at the top left, y pointing down. That is exactly
 * PDF.js's viewport space divided by its scale, so the browser never stores pixels.
 */

export interface PageGeometry {
  index: number
  cropbox: number[]
  rotate: number
}

export interface Size {
  width: number
  height: number
}

export interface Box {
  x: number
  y: number
  width: number
  height: number
}

/** Mirrors the backend's MIN_SIZE: smaller fields are refused. */
export const MIN_FIELD_SIZE = 8

/** The page as displayed (rotation applied), in points. Mirrors the backend's display_size. */
export function displaySize(page: PageGeometry): Size {
  const [x0, y0, x1, y1] = page.cropbox
  const w = x1 - x0
  const h = y1 - y0
  const rotate = ((page.rotate % 360) + 360) % 360
  return rotate === 90 || rotate === 270 ? { width: h, height: w } : { width: w, height: h }
}

/** Keep a box inside its page and at least the minimum size. */
export function clampBox(box: Box, page: Size): Box {
  const width = Math.min(Math.max(box.width, MIN_FIELD_SIZE), page.width)
  const height = Math.min(Math.max(box.height, MIN_FIELD_SIZE), page.height)
  return {
    x: round(Math.min(Math.max(box.x, 0), page.width - width)),
    y: round(Math.min(Math.max(box.y, 0), page.height - height)),
    width: round(width),
    height: round(height),
  }
}

/** A pixel offset on a page rendered at `scale` (pixels per point), in points. */
export function toPoints(px: number, scale: number): number {
  return px / scale
}

/** A field of `size` centred on a point, kept inside the page. */
export function placeAt(point: { x: number; y: number }, size: Size, page: Size): Box {
  return clampBox({ x: point.x - size.width / 2, y: point.y - size.height / 2, ...size }, page)
}

/** Box position as CSS percentages of the displayed page, so overlays follow any zoom. */
export function boxStyle(box: Box, page: Size): { left: string; top: string; width: string; height: string } {
  const pct = (v: number, of: number) => `${(v / of) * 100}%`
  return {
    left: pct(box.x, page.width),
    top: pct(box.y, page.height),
    width: pct(box.width, page.width),
    height: pct(box.height, page.height),
  }
}

function round(value: number): number {
  return Math.round(value * 100) / 100
}
