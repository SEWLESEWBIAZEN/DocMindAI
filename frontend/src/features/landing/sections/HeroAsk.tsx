import { useEffect, useState } from 'react'

import { useAskAvailable } from '../ask/availability'
import { SUGGESTED_QUESTIONS } from '../ask/questions'
import { Icon } from '../components/Icon'
import { usePrefersReducedMotion } from '../hooks'

/** The hero's door to the agent: an ask bar that cycles through example questions. */
export function HeroAsk() {
  const available = useAskAvailable()
  const reduceMotion = usePrefersReducedMotion()
  const [index, setIndex] = useState(0)

  useEffect(() => {
    if (reduceMotion || !available) return
    const id = window.setInterval(() => setIndex((i) => (i + 1) % SUGGESTED_QUESTIONS.length), 3200)
    return () => window.clearInterval(id)
  }, [reduceMotion, available])

  if (!available) return null
  return (
    <a href="#ask" className="lp-hero-ask lp-enter" style={{ animationDelay: '250ms' }}>
      <span className="lp-hero-ask__orb" aria-hidden="true">
        <Icon name="sparkles" size={16} />
      </span>
      <span className="lp-hero-ask__text">
        <span className="lp-hero-ask__label">Ask DocuMind AI before you sign up</span>
        <span className="lp-hero-ask__q" key={index} aria-hidden="true">
          “{SUGGESTED_QUESTIONS[index]}”
        </span>
      </span>
      <Icon name="arrowRight" size={16} />
    </a>
  )
}
