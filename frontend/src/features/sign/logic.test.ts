import { describe, expect, it } from 'vitest'

import { fieldDone, initialsOf, readingOrder, tokenFromHash } from './logic'

const field = (type: string, extra: Partial<{ required: boolean; value: string | null; has_signature: boolean }> = {}) => ({
  type,
  required: true,
  value: null,
  has_signature: false,
  ...extra,
})

describe('fieldDone', () => {
  it('needs a signature on signature and initials fields', () => {
    expect(fieldDone(field('signature'))).toBe(false)
    expect(fieldDone(field('initials', { has_signature: true }))).toBe(true)
  })

  it('never waits on fields the server fills in', () => {
    expect(fieldDone(field('full_name'))).toBe(true)
    expect(fieldDone(field('date_signed'))).toBe(true)
  })

  it('needs text in a required text field, not whitespace', () => {
    expect(fieldDone(field('text', { value: '   ' }))).toBe(false)
    expect(fieldDone(field('company', { value: 'Acme' }))).toBe(true)
    expect(fieldDone(field('text', { required: false }))).toBe(true)
  })

  it('needs a required checkbox ticked', () => {
    expect(fieldDone(field('checkbox'))).toBe(false)
    expect(fieldDone(field('checkbox', { value: 'true' }))).toBe(true)
    expect(fieldDone(field('checkbox', { required: false }))).toBe(true)
  })
})

describe('readingOrder', () => {
  it('sorts by page, then top to bottom, then left to right', () => {
    const fields = [
      { id: 'c', page_index: 1, x: 10, y: 10 },
      { id: 'b', page_index: 0, x: 300, y: 100 },
      { id: 'a', page_index: 0, x: 20, y: 100.2 },
      { id: 'top', page_index: 0, x: 400, y: 20 },
    ]
    expect(readingOrder(fields).map((f) => f.id)).toEqual(['top', 'a', 'b', 'c'])
  })
})

describe('link tokens', () => {
  it('reads a token from the fragment', () => {
    expect(tokenFromHash('#dms_abcdefghijklmnop0123')).toBe('dms_abcdefghijklmnop0123')
  })

  it.each(['', '#', '#abc', '#dms_short', '#dms_abcdefghijklmnop&x=1'])('ignores %j', (hash) => {
    expect(tokenFromHash(hash)).toBeNull()
  })
})

describe('initialsOf', () => {
  it('takes up to three initials', () => {
    expect(initialsOf('ada  lovelace')).toBe('AL')
    expect(initialsOf('Jean Paul Marie Sartre')).toBe('JPM')
  })
})
