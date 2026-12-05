import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router'

import {
  Badge,
  Button,
  EmptyState,
  ErrorState,
  Field,
  Loading,
  PageHeader,
  Select,
  TextInput,
  useConfirm,
  useToast,
} from '../../components/ui'
import { errorMessage } from '../../lib/api/errors'
import { useWorkspace } from '../../lib/workspace/WorkspaceContext'
import { formatNumber, formatRelative } from '../documents/format'
import {
  AUTHORITY_LABELS,
  CATEGORY_LABELS,
  FAILURE_LABELS,
  FEEDBACK_STATUS_LABELS,
  decideRegression,
  dismissSuggestion,
  forgetMemory,
  getActivity,
  listFeedback,
  listKnowledge,
  listMemories,
  listSuggestions,
  memoryHistory,
  memoryKeys,
  proposeRegression,
  rememberSuggestion,
  reviewFeedback,
  reviewQueue,
  runRegression,
  sentForReview,
  type Authority,
  type Feedback,
  type FeedbackStatus,
  type Memory,
  type Regression,
  type Suggestion,
} from './api'
import { SuggestionCard } from './SuggestionCards'

type Tab = 'personal' | 'workspace' | 'pending' | 'activity'
const TABS: { id: Tab; label: string }[] = [
  { id: 'personal', label: 'Personal memories' },
  { id: 'workspace', label: 'Workspace knowledge' },
  { id: 'pending', label: 'Pending suggestions' },
  { id: 'activity', label: 'Learning activity' },
]

/**
 * Memory & Learning (ADR 0043): what the assistant remembers, and why. Memories are
 * kept as the assistant understood them and can't be edited here; they change only
 * when you confirm a newer statement in a conversation, and you can forget them.
 */
export function MemoryPage() {
  const [params] = useSearchParams()
  const tab = (TABS.find((t) => t.id === params.get('tab'))?.id ?? 'personal') as Tab
  useEffect(() => {
    document.title = 'Memory & Learning · DocuMind'
  }, [])
  return (
    <>
      <PageHeader
        title="Memory & Learning"
        description="What DocuMind remembers to answer you better. Your personal memories are only ever used for you; workspace knowledge is approved by an administrator."
      />
      <nav className="tabs tabs--page" aria-label="Memory and learning views">
        {TABS.map((t) => (
          <Link
            key={t.id}
            className="tabs__tab"
            to={{ search: t.id === 'personal' ? '' : `?tab=${t.id}` }}
            aria-current={tab === t.id ? 'page' : undefined}
            replace
          >
            {t.label}
          </Link>
        ))}
      </nav>
      <div style={{ marginTop: 20 }}>
        {tab === 'personal' && <PersonalTab />}
        {tab === 'workspace' && <WorkspaceTab />}
        {tab === 'pending' && <PendingTab />}
        {tab === 'activity' && <ActivityTab />}
      </div>
    </>
  )
}

// --------------------------------------------------------------------------- memories

function Search({ value, onChange, label }: { value: string; onChange: (v: string) => void; label: string }) {
  return (
    <Field label={label} hideLabel>
      <TextInput type="search" placeholder={label} value={value} onChange={(e) => onChange(e.target.value)} />
    </Field>
  )
}

function useDebounced(value: string, ms = 250): string {
  const [debounced, setDebounced] = useState(value)
  useEffect(() => {
    const t = setTimeout(() => setDebounced(value), ms)
    return () => clearTimeout(t)
  }, [value, ms])
  return debounced
}

function PersonalTab() {
  const { workspace } = useWorkspace()
  const [q, setQ] = useState('')
  const query = useDebounced(q)
  const memories = useQuery({
    queryKey: memoryKeys.memories(workspace.id, query),
    queryFn: () => listMemories(workspace.id, query),
  })
  return (
    <div className="stack" style={{ gap: 16 }}>
      <p className="muted">
        Only you can see these, and they are only used in your own conversations in this workspace. Administrators
        can&apos;t see them.
      </p>
      <Search value={q} onChange={setQ} label="Search your memories" />
      <MemoryList
        query={memories}
        empty={
          <EmptyState
            icon="sparkles"
            title={query ? 'Nothing matches' : "I don't remember anything about you yet"}
            description="When you mention a lasting preference or detail in a conversation, I'll ask before remembering it."
          />
        }
      />
    </div>
  )
}

function WorkspaceTab() {
  const { workspace, can } = useWorkspace()
  const [q, setQ] = useState('')
  const query = useDebounced(q)
  const knowledge = useQuery({
    queryKey: memoryKeys.knowledge(workspace.id, query),
    queryFn: () => listKnowledge(workspace.id, query),
  })
  return (
    <div className="stack" style={{ gap: 16 }}>
      <p className="muted">
        Rules, processes and decisions approved for everyone in {workspace.name}. They are used in anyone&apos;s answers
        when relevant.
        {!can('knowledge.approve') && ' Only administrators can add or remove them.'}
      </p>
      <Search value={q} onChange={setQ} label="Search workspace knowledge" />
      <MemoryList
        query={knowledge}
        empty={
          <EmptyState
            icon="building"
            title={query ? 'Nothing matches' : 'No workspace knowledge yet'}
            description="When someone describes how your organization works, I'll offer to save it here, with an administrator's approval."
          />
        }
      />
    </div>
  )
}

function MemoryList({
  query,
  empty,
}: {
  query: { data?: Memory[]; isLoading: boolean; error: unknown; refetch: () => unknown }
  empty: React.ReactNode
}) {
  if (query.isLoading) return <Loading label="Loading" lines={4} />
  if (query.error || !query.data) return <ErrorState error={query.error} onRetry={() => void query.refetch()} />
  if (!query.data.length) return <>{empty}</>
  return (
    <ul className="memory-list">
      {query.data.map((m) => (
        <MemoryItem key={m.id} memory={m} />
      ))}
    </ul>
  )
}

function MemoryItem({ memory: m }: { memory: Memory }) {
  const { workspace, base } = useWorkspace()
  const queryClient = useQueryClient()
  const confirm = useConfirm()
  const toast = useToast()
  const [showHistory, setShowHistory] = useState(false)
  const [busy, setBusy] = useState(false)
  const history = useQuery({
    queryKey: memoryKeys.history(workspace.id, m.id),
    queryFn: () => memoryHistory(workspace.id, m.id),
    enabled: showHistory,
  })
  const forget = async () => {
    const ok = await confirm({
      title: 'Forget this?',
      description:
        m.scope === 'workspace'
          ? 'It will no longer be used in anyone’s answers in this workspace.'
          : 'It will no longer be used in your answers.',
      confirmLabel: 'Forget',
      danger: true,
    })
    if (!ok) return
    setBusy(true)
    try {
      await forgetMemory(workspace.id, m.id)
      toast.success('Forgotten.')
      void queryClient.invalidateQueries({ queryKey: memoryKeys.all(workspace.id) })
    } catch (error) {
      toast.error(errorMessage(error))
    } finally {
      setBusy(false)
    }
  }
  const authority = m.authority_level as Authority | null
  return (
    <li className="memory-item">
      <p className="memory-item__text">{m.display_text}</p>
      <div className="memory-item__meta">
        <Badge>{CATEGORY_LABELS[m.category] ?? m.category}</Badge>
        {authority && <Badge tone="accent">{AUTHORITY_LABELS[authority]}</Badge>}
        {m.visibility === 'admins' && <Badge tone="warning">Administrators only</Badge>}
        <span>
          {m.scope === 'workspace' && m.approved_at
            ? `Approved ${formatRelative(m.approved_at)}${m.approved_by_you ? ' by you' : ''}`
            : `Remembered ${formatRelative(m.created_at)}`}
        </span>
        {m.version > 1 && <span>· updated {formatRelative(m.updated_at)}</span>}
        {m.use_count > 0 && <span>· used in {formatNumber(m.use_count)} answer{m.use_count === 1 ? '' : 's'}</span>}
        {m.expires_at && <span>· until {new Date(m.expires_at).toLocaleDateString()}</span>}
        <span>
          ·{' '}
          {m.source.unavailable || !m.source.conversation_id ? (
            'from a conversation that is no longer available'
          ) : (
            <Link to={`${base}/chat/${m.source.conversation_id}`}>
              from “{m.source.conversation_title ?? 'a conversation'}”
            </Link>
          )}
        </span>
      </div>
      <div className="memory-item__actions">
        <Button size="sm" variant="ghost" icon="history" onClick={() => setShowHistory((v) => !v)} aria-expanded={showHistory}>
          {showHistory ? 'Hide history' : 'History'}
        </Button>
        {m.can_forget && (
          <Button size="sm" variant="ghost" icon="trash" loading={busy} onClick={() => void forget()}>
            Forget
          </Button>
        )}
      </div>
      {showHistory &&
        (history.isLoading ? (
          <Loading label="Loading history" lines={2} />
        ) : (
          <ol className="memory-history">
            {(history.data ?? []).map((r) => (
              <li key={r.id}>
                {r.revision_type === 'created'
                  ? 'Remembered'
                  : r.revision_type === 'updated_from_conversation'
                    ? 'Updated after a newer statement'
                    : 'Expired'}{' '}
                {formatRelative(r.created_at)}
                {r.changed_by_you ? ' by you' : ''}
                {r.previous_content && (
                  <>
                    {' '}
                    — before: <q>{r.previous_content}</q>
                  </>
                )}
              </li>
            ))}
          </ol>
        ))}
    </li>
  )
}

// --------------------------------------------------------------------------- pending

function PendingTab() {
  const { workspace, can } = useWorkspace()
  const queryClient = useQueryClient()
  const mine = useQuery({
    queryKey: memoryKeys.suggestions(workspace.id),
    queryFn: () => listSuggestions(workspace.id),
  })
  const sent = useQuery({
    queryKey: memoryKeys.sentForReview(workspace.id),
    queryFn: () => sentForReview(workspace.id),
  })
  const refresh = () => void queryClient.invalidateQueries({ queryKey: memoryKeys.all(workspace.id) })
  return (
    <div className="stack" style={{ gap: 28 }}>
      {can('knowledge.approve') && <ReviewQueue />}
      <section className="stack" style={{ gap: 12 }}>
        <h2 className="section-title">Waiting for your answer</h2>
        {mine.isLoading ? (
          <Loading label="Loading suggestions" lines={3} />
        ) : mine.error ? (
          <ErrorState error={mine.error} onRetry={() => void mine.refetch()} />
        ) : mine.data?.length ? (
          <div className="memory-offers">
            {mine.data.map((s) => (
              <SuggestionCard key={s.id} suggestion={s} onSettled={refresh} />
            ))}
          </div>
        ) : (
          <p className="muted">Nothing waiting. Suggestions you don&apos;t answer stop being offered after 30 days.</p>
        )}
      </section>
      {!!sent.data?.length && (
        <section className="stack" style={{ gap: 12 }}>
          <h2 className="section-title">Sent to an administrator</h2>
          <ul className="memory-list">
            {sent.data.map((s) => (
              <li key={s.id} className="memory-item">
                <p className="memory-item__text">{s.display_text}</p>
                <div className="memory-item__meta">
                  <Badge>{CATEGORY_LABELS[s.category] ?? s.category}</Badge>
                  <span>Sent {s.review_requested_at ? formatRelative(s.review_requested_at) : ''}, waiting for approval</span>
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  )
}

function ReviewQueue() {
  const { workspace } = useWorkspace()
  const queue = useQuery({ queryKey: memoryKeys.reviewQueue(workspace.id), queryFn: () => reviewQueue(workspace.id) })
  return (
    <section className="stack" style={{ gap: 12 }}>
      <h2 className="section-title">Suggested for this workspace</h2>
      {queue.isLoading ? (
        <Loading label="Loading suggestions" lines={3} />
      ) : queue.error ? (
        <ErrorState error={queue.error} onRetry={() => void queue.refetch()} />
      ) : queue.data?.length ? (
        <ul className="memory-list">
          {queue.data.map((s) => (
            <ReviewItem key={s.id} suggestion={s} />
          ))}
        </ul>
      ) : (
        <p className="muted">No one has suggested anything for this workspace.</p>
      )}
    </section>
  )
}

function ReviewItem({ suggestion: s }: { suggestion: Suggestion }) {
  const { workspace } = useWorkspace()
  const queryClient = useQueryClient()
  const toast = useToast()
  const [authority, setAuthority] = useState<Authority>('approved_rule')
  const [visibility, setVisibility] = useState<'workspace' | 'admins'>('workspace')
  const [busy, setBusy] = useState<string | null>(null)
  const act = async (name: string, work: () => Promise<unknown>, done: string) => {
    setBusy(name)
    try {
      await work()
      toast.success(done)
      void queryClient.invalidateQueries({ queryKey: memoryKeys.all(workspace.id) })
    } catch (error) {
      toast.error(errorMessage(error))
    } finally {
      setBusy(null)
    }
  }
  return (
    <li className="memory-item">
      <p className="memory-item__text">{s.display_text}</p>
      <div className="memory-item__meta">
        <Badge>{CATEGORY_LABELS[s.category] ?? s.category}</Badge>
        <span>Suggested {s.review_requested_at ? formatRelative(s.review_requested_at) : ''} by a member</span>
        {s.updates_display_text && <span>· would replace: “{s.updates_display_text}”</span>}
      </div>
      <div className="memory-item__actions">
        <Field label="How it applies">
          <Select value={authority} onChange={(e) => setAuthority(e.target.value as Authority)}>
            {(Object.keys(AUTHORITY_LABELS) as Authority[]).map((a) => (
              <option key={a} value={a}>
                {AUTHORITY_LABELS[a]}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Who it's used for">
          <Select value={visibility} onChange={(e) => setVisibility(e.target.value as 'workspace' | 'admins')}>
            <option value="workspace">Everyone in the workspace</option>
            <option value="admins">Administrators only</option>
          </Select>
        </Field>
      </div>
      <div className="memory-item__actions">
        <Button
          size="sm"
          loading={busy === 'approve'}
          disabled={busy !== null}
          onClick={() =>
            void act(
              'approve',
              () => rememberSuggestion(workspace.id, s.id, { authority_level: authority, visibility }),
              'Saved for this workspace.',
            )
          }
        >
          Remember for this workspace
        </Button>
        <Button
          size="sm"
          variant="ghost"
          loading={busy === 'decline'}
          disabled={busy !== null}
          onClick={() => void act('decline', () => dismissSuggestion(workspace.id, s.id), 'Declined.')}
        >
          Decline
        </Button>
      </div>
    </li>
  )
}

// --------------------------------------------------------------------------- activity

function ActivityTab() {
  const { workspace, can } = useWorkspace()
  const activity = useQuery({ queryKey: memoryKeys.activity(workspace.id), queryFn: () => getActivity(workspace.id) })
  if (activity.isLoading) return <Loading label="Loading activity" lines={4} />
  if (activity.error || !activity.data)
    return <ErrorState error={activity.error} onRetry={() => void activity.refetch()} />
  const a = activity.data
  const kept = (scope: string) => a.suggestions[scope]?.approved ?? 0
  const declined = (scope: string) => (a.suggestions[scope]?.dismissed ?? 0) + (a.suggestions[scope]?.rejected ?? 0)
  const corrections = Object.values(a.feedback_by_status).reduce((n, v) => n + v, 0)
  return (
    <div className="stack" style={{ gap: 28 }}>
      <div className="stat-grid">
        <Stat label="Remembered about you" value={a.personal_memories} hint={`${kept('personal')} kept · ${declined('personal')} declined`} />
        <Stat label="Workspace knowledge" value={a.workspace_knowledge} hint={`${kept('workspace')} approved from your suggestions`} />
        <Stat
          label={can('learning.review') ? 'Corrections in this workspace' : 'Corrections you sent'}
          value={corrections}
          hint={`${a.feedback_by_status.resolved ?? 0} resolved`}
        />
        {can('learning.review') && (
          <Stat
            label="Checks from corrections"
            value={Object.values(a.regressions_by_result).reduce((n, v) => n + v, 0)}
            hint={`${a.regressions_by_result.passed ?? 0} passing · ${a.regressions_by_result.failed ?? 0} failing`}
          />
        )}
      </div>
      <FeedbackSection />
    </div>
  )
}

function Stat({ label, value, hint }: { label: string; value: number; hint: string }) {
  return (
    <div className="stat">
      <span className="stat__label">{label}</span>
      <span className="stat__value">{formatNumber(value)}</span>
      <span className="stat__hint">{hint}</span>
    </div>
  )
}

function FeedbackSection() {
  const { workspace, can } = useWorkspace()
  const reviewer = can('learning.review')
  const [status, setStatus] = useState<FeedbackStatus | ''>('')
  const feedback = useQuery({
    queryKey: memoryKeys.feedback(workspace.id, status),
    queryFn: () => listFeedback(workspace.id, status || undefined),
  })
  return (
    <section className="stack" style={{ gap: 12 }}>
      <div className="card__header" style={{ marginBottom: 0 }}>
        <h2 className="section-title">{reviewer ? 'Corrections to review' : 'Corrections you sent'}</h2>
        <Field label="Status" hideLabel>
          <Select value={status} onChange={(e) => setStatus(e.target.value as FeedbackStatus | '')} aria-label="Status">
            <option value="">All</option>
            {(Object.keys(FEEDBACK_STATUS_LABELS) as FeedbackStatus[]).map((s) => (
              <option key={s} value={s}>
                {FEEDBACK_STATUS_LABELS[s]}
              </option>
            ))}
          </Select>
        </Field>
      </div>
      {feedback.isLoading ? (
        <Loading label="Loading corrections" lines={3} />
      ) : feedback.error || !feedback.data ? (
        <ErrorState error={feedback.error} onRetry={() => void feedback.refetch()} />
      ) : feedback.data.items.length ? (
        <ul className="memory-list">
          {feedback.data.items.map((f) => (
            <FeedbackItem key={f.id} feedback={f} reviewer={reviewer} />
          ))}
        </ul>
      ) : (
        <p className="muted">No corrections yet.</p>
      )}
    </section>
  )
}

function FeedbackItem({ feedback: f, reviewer }: { feedback: Feedback; reviewer: boolean }) {
  const { workspace } = useWorkspace()
  const queryClient = useQueryClient()
  const toast = useToast()
  const [busy, setBusy] = useState<string | null>(null)
  const act = async (name: string, work: () => Promise<unknown>, done: string) => {
    setBusy(name)
    try {
      await work()
      toast.success(done)
      void queryClient.invalidateQueries({ queryKey: memoryKeys.all(workspace.id) })
    } catch (error) {
      toast.error(errorMessage(error))
    } finally {
      setBusy(null)
    }
  }
  const review = (status: FeedbackStatus, done: string) =>
    void act(status, () => reviewFeedback(workspace.id, f.id, { status }), done)
  return (
    <li className="memory-item">
      <p className="memory-item__text">
        <strong>{f.question}</strong>
      </p>
      <p className="memory-item__text">“{f.correction}”</p>
      <div className="memory-item__meta">
        <Badge>{FAILURE_LABELS[f.failure_category] ?? f.failure_category}</Badge>
        <Badge tone={f.status === 'resolved' ? 'success' : f.status === 'new' ? 'accent' : 'neutral'}>
          {FEEDBACK_STATUS_LABELS[f.status as FeedbackStatus] ?? f.status}
        </Badge>
        <span>{formatRelative(f.created_at)}</span>
        {f.expected_facts.length > 0 && <span>· should include: {f.expected_facts.join(', ')}</span>}
      </div>
      {reviewer && (
        <div className="memory-item__actions">
          {f.status === 'new' && (
            <Button size="sm" variant="secondary" disabled={busy !== null} loading={busy === 'triaged'} onClick={() => review('triaged', 'Marked as looked at.')}>
              Mark as looked at
            </Button>
          )}
          {['new', 'triaged'].includes(f.status) && f.expected_facts.length > 0 && (
            <Button
              size="sm"
              variant="secondary"
              disabled={busy !== null}
              loading={busy === 'propose'}
              onClick={() => void act('propose', () => proposeRegression(workspace.id, f.id), 'Check proposed.')}
            >
              Propose a check
            </Button>
          )}
          {['triaged', 'regression_proposed'].includes(f.status) && (
            <Button size="sm" variant="ghost" disabled={busy !== null} loading={busy === 'resolved'} onClick={() => review('resolved', 'Marked as resolved.')}>
              Resolved
            </Button>
          )}
          {['new', 'triaged'].includes(f.status) && (
            <Button size="sm" variant="ghost" disabled={busy !== null} loading={busy === 'rejected'} onClick={() => review('rejected', 'Marked as not a problem.')}>
              Not a problem
            </Button>
          )}
        </div>
      )}
      {reviewer && f.regressions.map((r) => <RegressionRow key={r.id} regression={r} act={act} busy={busy} />)}
    </li>
  )
}

function RegressionRow({
  regression: r,
  act,
  busy,
}: {
  regression: Regression
  act: (name: string, work: () => Promise<unknown>, done: string) => Promise<void>
  busy: string | null
}) {
  const { workspace } = useWorkspace()
  const result =
    r.last_result === 'passed' ? 'Passing' : r.last_result === 'failed' ? 'Failing' : r.last_result === 'error' ? "Couldn't run" : 'Not run yet'
  return (
    <div className="memory-item__meta" style={{ marginTop: 8 }}>
      <span>
        Check {r.case_key}: expects {r.expected_facts.join(', ')} —{' '}
        {r.status === 'proposed' ? 'waiting for approval' : r.status === 'rejected' ? 'rejected' : result}
        {r.last_run_at && ` (${formatRelative(r.last_run_at)})`}
      </span>
      {r.status === 'proposed' && (
        <>
          <Button size="sm" variant="secondary" disabled={busy !== null} onClick={() => void act(`approve-${r.id}`, () => decideRegression(workspace.id, r.id, true), 'Check approved.')}>
            Approve check
          </Button>
          <Button size="sm" variant="ghost" disabled={busy !== null} onClick={() => void act(`reject-${r.id}`, () => decideRegression(workspace.id, r.id, false), 'Check rejected.')}>
            Reject
          </Button>
        </>
      )}
      {r.status === 'approved' && (
        <Button
          size="sm"
          variant="secondary"
          icon="play"
          disabled={busy !== null}
          loading={busy === `run-${r.id}`}
          onClick={() => void act(`run-${r.id}`, () => runRegression(workspace.id, r.id), 'Check finished.')}
        >
          Run check
        </Button>
      )}
    </div>
  )
}
