/**
 * Whether visitors can ask DocuMind (GET /api/v1/ask-documind), fetched once per page load
 * and shared by every entry point: the header, the hero, the section and the sign-in forms.
 */
import { useEffect, useState } from 'react'

import { fetchAskInfo, type AskInfo } from './api'

let pending: Promise<AskInfo | null> | null = null

/** Resolves once the page has finished loading, so this check never competes with it. */
function afterLoad(): Promise<void> {
  if (typeof document === 'undefined' || document.readyState === 'complete') return Promise.resolve()
  return new Promise((resolve) => window.addEventListener('load', () => resolve(), { once: true }))
}

export function loadAskInfo(): Promise<AskInfo | null> {
  pending ??= afterLoad()
    .then(() => fetchAskInfo())
    .catch(() => null)
  return pending
}

/** For tests: forget the cached answer. */
export function resetAskInfo(): void {
  pending = null
}

/** The section's settings once known; ``undefined`` while loading, ``null`` when off. */
export function useAskInfo(): AskInfo | null | undefined {
  const [info, setInfo] = useState<AskInfo | null | undefined>(undefined)
  useEffect(() => {
    let live = true
    void loadAskInfo().then((value) => {
      if (live) setInfo(value?.enabled ? value : null)
    })
    return () => {
      live = false
    }
  }, [])
  return info
}

/**
 * Links to the agent show optimistically (it is on by default) and disappear if it turns
 * out to be off, so an enabled site has no layout shift.
 */
export function useAskAvailable(): boolean {
  return useAskInfo() !== null
}
