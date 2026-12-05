/**
 * The way to the public "Ask DocuMind" agent from the sign-in and sign-up forms (ADR 0044),
 * shown only while the agent is on.
 */
import { Icon } from '../../components/ui'
import { useAskAvailable } from '../landing/ask/availability'

/** A sparkle that travels around the form's edge (static with reduced motion). */
export function AskAgentComet() {
  if (!useAskAvailable()) return null
  return (
    <span className="auth-comet" aria-hidden="true">
      <Icon name="sparkles" size={14} />
    </span>
  )
}

export function AskAgentLink({ title }: { title: string }) {
  if (!useAskAvailable()) return null
  return (
    <a href="/#ask" className="auth-ask">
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
