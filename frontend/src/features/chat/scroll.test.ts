import { describe, expect, it } from 'vitest'

import { isNearBottom, NEAR_BOTTOM_PX } from './scroll'

describe('isNearBottom', () => {
  it('treats the end of the scrollport as near', () => {
    expect(isNearBottom({ scrollHeight: 1000, scrollTop: 900, clientHeight: 100 })).toBe(true)
  })

  it('respects the threshold when the user scrolls up', () => {
    expect(
      isNearBottom({ scrollHeight: 1000, scrollTop: 700, clientHeight: 100 }, NEAR_BOTTOM_PX),
    ).toBe(false)
  })

  it('is true when content fits without overflow', () => {
    expect(isNearBottom({ scrollHeight: 400, scrollTop: 0, clientHeight: 400 })).toBe(true)
  })
})
