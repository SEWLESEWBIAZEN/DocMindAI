/** Distance from the bottom (px) that still counts as "following" the stream. */
export const NEAR_BOTTOM_PX = 96

/** True when the scrollport is near the bottom (or has no overflow). */
export function isNearBottom(node: { scrollHeight: number; scrollTop: number; clientHeight: number }, threshold = NEAR_BOTTOM_PX): boolean {
  return node.scrollHeight - node.scrollTop - node.clientHeight <= threshold
}
