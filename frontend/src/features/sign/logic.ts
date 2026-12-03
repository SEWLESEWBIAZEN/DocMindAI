/** Small pure helpers for Sign, kept out of component modules (and unit-tested). */
import type { PortalField } from './api'

let counter = 0
/** A key for a row that has no server id yet. */
export const localKey = () => `k${++counter}`

const SERVER_FILLED = new Set(['full_name', 'date_signed'])
const SIGNATURE = new Set(['signature', 'initials'])

export const isServerFilled = (type: string) => SERVER_FILLED.has(type)
export const isSignatureType = (type: string) => SIGNATURE.has(type)

/** Whether a recipient's field needs nothing more from them. */
export function fieldDone(f: Pick<PortalField, 'type' | 'required' | 'value' | 'has_signature'>): boolean {
  if (SERVER_FILLED.has(f.type)) return true
  if (SIGNATURE.has(f.type)) return f.has_signature
  if (f.type === 'checkbox') return !f.required || f.value === 'true'
  return !f.required || Boolean(f.value?.trim())
}

/** Fields in reading order: page, then top to bottom, then left to right. */
export function readingOrder<T extends { page_index: number; x: number; y: number }>(fields: T[]): T[] {
  return [...fields].sort((a, b) => a.page_index - b.page_index || Math.round(a.y - b.y) || a.x - b.x)
}

export function initialsOf(name: string): string {
  return name
    .split(/\s+/)
    .filter(Boolean)
    .map((part) => part[0]!.toUpperCase())
    .slice(0, 3)
    .join('')
}

/** The link token from a /sign URL fragment, or null. */
export function tokenFromHash(hash: string): string | null {
  return /^#(dms_[A-Za-z0-9_-]{16,})$/.exec(hash)?.[1] ?? null
}
