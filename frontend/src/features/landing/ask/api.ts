/**
 * Ask DocuMind from the website, before signing up (ADR 0044): POST /api/v1/ask-documind.
 * The landing bundle stays free of the app's data layer: a plain fetch.
 */
import type { Schemas } from '../../../lib/api/types'

export type AskInfo = Schemas['PublicAskInfo']
export type AskAnswer = Schemas['PublicAskResponse']
export type AskCitation = Schemas['PublicCitation']
export type AskTurn = { question: string; answer: string }

export type AskFailure = 'rate_limited' | 'unavailable' | 'invalid' | 'error'

export class AskError extends Error {
  readonly kind: AskFailure

  constructor(kind: AskFailure, message: string) {
    super(message)
    this.kind = kind
  }
}

export async function fetchAskInfo(signal?: AbortSignal): Promise<AskInfo> {
  const response = await fetch('/api/v1/ask-documind', { signal, headers: { Accept: 'application/json' } })
  if (!response.ok) throw new AskError('unavailable', `ask-documind: ${response.status}`)
  return (await response.json()) as AskInfo
}

export async function askDocuMind(question: string, history: AskTurn[], signal?: AbortSignal): Promise<AskAnswer> {
  let response: Response
  try {
    response = await fetch('/api/v1/ask-documind', {
      method: 'POST',
      signal,
      headers: { 'Content-Type': 'application/json', Accept: 'application/json', 'X-CSRF-Protection': '1' },
      body: JSON.stringify({ question, history }),
    })
  } catch (err) {
    if (signal?.aborted) throw err
    throw new AskError('error', 'network')
  }
  if (response.ok) return (await response.json()) as AskAnswer
  let detail = ''
  try {
    detail = ((await response.json()) as { detail?: string }).detail ?? ''
  } catch {
    // not JSON; keep the generic message
  }
  if (response.status === 429) throw new AskError('rate_limited', detail)
  if (response.status === 404) throw new AskError('unavailable', detail)
  if (response.status === 422) throw new AskError('invalid', detail)
  throw new AskError('error', detail)
}
