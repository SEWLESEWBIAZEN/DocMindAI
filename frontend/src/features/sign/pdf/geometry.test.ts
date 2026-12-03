import { describe, expect, it } from 'vitest'

import { boxStyle, clampBox, displaySize, MIN_FIELD_SIZE, placeAt, toPoints } from './geometry'

const letter = { index: 0, cropbox: [0, 0, 612, 792], rotate: 0 }

describe('displaySize', () => {
  it('uses the CropBox, not the MediaBox origin', () => {
    expect(displaySize({ index: 0, cropbox: [36, 36, 576, 756], rotate: 0 })).toEqual({ width: 540, height: 720 })
  })

  it.each([
    [0, { width: 612, height: 792 }],
    [90, { width: 792, height: 612 }],
    [180, { width: 612, height: 792 }],
    [270, { width: 792, height: 612 }],
    [-90, { width: 792, height: 612 }],
  ])('swaps width and height for rotation %i', (rotate, size) => {
    expect(displaySize({ ...letter, rotate })).toEqual(size)
  })
})

describe('clampBox', () => {
  const page = displaySize(letter)

  it('keeps a box inside the page', () => {
    expect(clampBox({ x: 600, y: -10, width: 100, height: 40 }, page)).toEqual({ x: 512, y: 0, width: 100, height: 40 })
  })

  it('enforces the minimum size the server accepts', () => {
    const box = clampBox({ x: 10, y: 10, width: 2, height: 1 }, page)
    expect(box.width).toBe(MIN_FIELD_SIZE)
    expect(box.height).toBe(MIN_FIELD_SIZE)
  })

  it('never makes a box larger than the page', () => {
    expect(clampBox({ x: 0, y: 0, width: 9999, height: 9999 }, page)).toEqual({ x: 0, y: 0, width: 612, height: 792 })
  })
})

describe('placing and drawing', () => {
  it('converts pixels at a zoom level to points', () => {
    expect(toPoints(300, 1.5)).toBe(200)
  })

  it('centres a new field on the drop point', () => {
    expect(placeAt({ x: 100, y: 100 }, { width: 40, height: 20 }, displaySize(letter))).toEqual({ x: 80, y: 90, width: 40, height: 20 })
  })

  it('positions overlays in percentages so they follow the zoom', () => {
    expect(boxStyle({ x: 61.2, y: 0, width: 306, height: 79.2 }, { width: 612, height: 792 })).toEqual({
      left: '10%',
      top: '0%',
      width: '50%',
      height: '10%',
    })
  })
})
