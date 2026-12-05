import { useAskAvailable } from '../ask/availability'
import { FloatField, type FloatCounts } from '../float/FloatField'
import { FLOATING_TOPICS } from '../float/topics'

/** Left: what you bring (your files, found and cited). Right: what DocuMind does with them. */
const BRING = new Set(['file', 'search', 'quote'])
const LEFT = FLOATING_TOPICS.filter((t) => BRING.has(t.kind === 'file' ? 'file' : t.icon))
const RIGHT = FLOATING_TOPICS.filter((t) => !LEFT.includes(t))

const COUNTS: FloatCounts = (_width, height) => [1, height > 520 ? 4 : 3]

/**
 * Platform icons drifting on both sides of the hero copy, only where there is room beside
 * the headline (wide screens; the zones are hidden below that, so nothing is created). Each
 * opens the agent on this page with its question filled in. See FloatField for the
 * performance rules.
 */
export function HeroFloaters() {
  if (!useAskAvailable()) return null
  return (
    <>
      <div className="lp-hero__side lp-hero__side--left">
        <FloatField area="parent" counts={COUNTS} pool={LEFT} scale={0.9} inPage />
      </div>
      <div className="lp-hero__side lp-hero__side--right">
        <FloatField area="parent" counts={COUNTS} pool={RIGHT} scale={0.9} inPage />
      </div>
    </>
  )
}
