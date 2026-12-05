/**
 * The way to the public "Ask DocuMind" agent from the sign-in and sign-up pages (ADR 0044),
 * shown only while the agent is on.
 */
import { Icon } from '../../components/ui'
import { useAskAvailable } from '../landing/ask/availability'
import { FloatField, type FloatCounts } from '../landing/float/FloatField'
import { askHref } from '../landing/float/topics'

const AUTH_COUNTS: FloatCounts = (width) => (width < 640 ? [3, 5] : width < 1100 ? [4, 8] : [5, 11])

/** AI sparkles and platform icons drifting behind the form (see FloatField). */
export function AskAgentSparkles() {
  if (!useAskAvailable()) return null
  return <FloatField area="viewport" counts={AUTH_COUNTS} />
}

export function AskAgentLink({ title }: { title: string }) {
  if (!useAskAvailable()) return null
  return (
    <a href={askHref()} className="auth-ask">
      <span className="auth-ask__icon" aria-hidden="true">
        <Icon name="sparkles" size={16} />
      </span>
      <span className="auth-ask__text">
        <strong>{title}</strong>
        <span>Ask DocuMind AI about features, security and pricing.</span>
      </span>
      <Icon name="arrowRight" size={16} />
    </a>
  )
}
