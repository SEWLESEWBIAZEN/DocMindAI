import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router'

import { Button, Icon, useToast } from '../../components/ui'
import { errorMessage } from '../../lib/api/errors'
import { useWorkspace } from '../../lib/workspace/WorkspaceContext'
import {
  dismissSuggestion,
  listSuggestions,
  memoryKeys,
  rememberSuggestion,
  requestReview,
  sendCorrection,
  type Suggestion,
} from './api'

/** At most this many offers under an answer: the conversation stays the point. */
const MAX_CARDS = 2

export const THANKS_FOR_CORRECTING =
  "Thanks for correcting me. I'll use this feedback to improve how I handle similar requests."

/**
 * What the assistant offers to remember from this conversation (ADR 0043), shown
 * under the latest answer. Nothing is kept unless the member chooses to; every
 * confirmation appears only after the server has saved it.
 */
export function SuggestionCards({ conversationId }: { conversationId: string }) {
  const { workspace, base, can } = useWorkspace()
  const queryClient = useQueryClient()
  const [done, setDone] = useState<Record<string, string>>({})
  const query = useQuery({
    queryKey: memoryKeys.suggestions(workspace.id, conversationId),
    queryFn: () => listSuggestions(workspace.id, conversationId),
    enabled: can('conversations.use'),
    // Mounted again each time an answer finishes: always ask, or an offer noticed in
    // the message just sent stays hidden behind the list cached before it.
    refetchOnMount: 'always',
  })
  const settled = (id: string, message: string) => {
    setDone((current) => ({ ...current, [id]: message }))
    void queryClient.invalidateQueries({ queryKey: memoryKeys.all(workspace.id) })
  }
  const open = (query.data ?? []).filter((s) => !done[s.id]).slice(0, MAX_CARDS)
  const finished = Object.entries(done)
  if (!open.length && !finished.length) return null
  return (
    <div className="memory-offers" aria-label="Things to remember">
      {finished.map(([id, message]) => (
        <p key={id} className="memory-offer memory-offer--done" role="status">
          <Icon name="check" size={16} />
          <span>
            {message}
            {message !== THANKS_FOR_CORRECTING && (
              <>
                {' '}
                <Link to={`${base}/memory`}>See what I remember</Link>
              </>
            )}
          </span>
        </p>
      ))}
      {open.map((s) => (
        <SuggestionCard key={s.id} suggestion={s} onSettled={(message) => settled(s.id, message)} />
      ))}
    </div>
  )
}

export function SuggestionCard({ suggestion: s, onSettled }: { suggestion: Suggestion; onSettled: (message: string) => void }) {
  const { workspace } = useWorkspace()
  const toast = useToast()
  const [busy, setBusy] = useState<string | null>(null)
  const act = async (name: string, work: () => Promise<unknown>, message: string) => {
    setBusy(name)
    try {
      await work()
      onSettled(message)
    } catch (error) {
      toast.error(errorMessage(error))
    } finally {
      setBusy(null)
    }
  }
  const ws = workspace.id
  const notNow = (
    <Button
      size="sm"
      variant="ghost"
      loading={busy === 'dismiss'}
      disabled={busy !== null}
      onClick={() => void act('dismiss', () => dismissSuggestion(ws, s.id), "Okay, I won't remember that.")}
    >
      Not now
    </Button>
  )

  if (s.scope === 'feedback') {
    return (
      <section className="memory-offer" aria-label="Correction">
        <h3 className="memory-offer__title">It sounds like my answer missed something</h3>
        <p className="memory-offer__text">{correctionSummary(s)}</p>
        <p className="memory-offer__hint">Sending it helps improve how similar questions are answered. Your conversation stays private.</p>
        <div className="memory-offer__actions">
          <Button
            size="sm"
            loading={busy === 'send'}
            disabled={busy !== null}
            onClick={() => void act('send', () => sendCorrection(ws, s.id), THANKS_FOR_CORRECTING)}
          >
            Send correction
          </Button>
          {notNow}
        </div>
      </section>
    )
  }

  if (s.updates_memory_id) {
    return (
      <section className="memory-offer" aria-label="Update what I remember">
        <h3 className="memory-offer__title">Something changed?</h3>
        <p className="memory-offer__text">
          You previously told me: <q>{s.updates_display_text}</q>
          <br />
          Now: <q>{s.display_text}</q>
        </p>
        <p className="memory-offer__text">Would you like me to update what I remember?</p>
        <div className="memory-offer__actions">
          {s.scope === 'workspace' && !s.can_approve ? (
            <ReviewButton suggestion={s} busy={busy} act={act} />
          ) : (
            <Button
              size="sm"
              loading={busy === 'remember'}
              disabled={busy !== null}
              onClick={() => void act('remember', () => rememberSuggestion(ws, s.id), "Updated. I'll use this from now on.")}
            >
              Update what you remember
            </Button>
          )}
          <Button
            size="sm"
            variant="secondary"
            loading={busy === 'keep'}
            disabled={busy !== null}
            onClick={() => void act('keep', () => dismissSuggestion(ws, s.id, true), "Okay, I'll keep what I remembered before.")}
          >
            Keep the existing memory
          </Button>
          {notNow}
        </div>
      </section>
    )
  }

  if (s.scope === 'workspace') {
    return (
      <section className="memory-offer" aria-label="Something useful for this workspace">
        <h3 className="memory-offer__title">Something useful for this workspace</h3>
        <p className="memory-offer__text">{s.display_text}</p>
        {!s.can_approve && (
          <p className="memory-offer__hint">This can be saved as a suggestion for your workspace administrator.</p>
        )}
        <div className="memory-offer__actions">
          {s.can_approve ? (
            <Button
              size="sm"
              loading={busy === 'remember'}
              disabled={busy !== null}
              onClick={() =>
                void act(
                  'remember',
                  () => rememberSuggestion(ws, s.id),
                  "Saved for this workspace. I'll use it when it's relevant to anyone's question.",
                )
              }
            >
              Remember for this workspace
            </Button>
          ) : (
            <ReviewButton suggestion={s} busy={busy} act={act} />
          )}
          {notNow}
        </div>
      </section>
    )
  }

  return (
    <section className="memory-offer" aria-label="Something worth remembering">
      <h3 className="memory-offer__title">Something worth remembering</h3>
      <p className="memory-offer__text">{s.display_text}</p>
      <div className="memory-offer__actions">
        <Button
          size="sm"
          loading={busy === 'remember'}
          disabled={busy !== null}
          onClick={() => void act('remember', () => rememberSuggestion(ws, s.id), "Got it. I'll remember that.")}
        >
          Remember this
        </Button>
        {notNow}
      </div>
    </section>
  )
}

function ReviewButton({
  suggestion: s,
  busy,
  act,
}: {
  suggestion: Suggestion
  busy: string | null
  act: (name: string, work: () => Promise<unknown>, message: string) => Promise<void>
}) {
  const { workspace } = useWorkspace()
  return (
    <Button
      size="sm"
      loading={busy === 'review'}
      disabled={busy !== null}
      onClick={() =>
        void act(
          'review',
          () => requestReview(workspace.id, s.id),
          'Sent to your workspace administrator. It will be used once they approve it.',
        )
      }
    >
      Suggest to an administrator
    </Button>
  )
}

function correctionSummary(s: Suggestion): string {
  const facts = Array.isArray(s.details.expected_facts) ? (s.details.expected_facts as string[]) : []
  if (facts.length) return `The answer should have included ${facts.map((f) => `“${f}”`).join(', ')}.`
  return 'You said the answer was wrong.'
}
