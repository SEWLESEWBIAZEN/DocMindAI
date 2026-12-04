/**
 * DocuMind Sign, the sender's side (design §2): the Signatures list, the new-agreement form, the
 * draft wizard (details → recipients → fields → review and send) and the agreement page.
 */
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'

import {
  Alert,
  Badge,
  Button,
  Dialog,
  EmptyState,
  ErrorState,
  Field,
  Icon,
  Loading,
  PageHeader,
  Pagination,
  Select,
  TextArea,
  TextInput,
  useConfirm,
  useToast,
} from '../../components/ui'
import { errorMessage, toApiError } from '../../lib/api/errors'
import { useWorkspace } from '../../lib/workspace/WorkspaceContext'
import { useUser } from '../auth/AuthProvider'
import { listDocuments } from '../documents/api'
import { formatDate, formatDateTime, formatRelative } from '../documents/format'
import { StepUpDialog } from '../documents/StepUpDialog'
import {
  AGREEMENT_STATUS,
  EVENT_LABEL,
  FIELD_LABEL,
  RECIPIENT_STATUS,
  TABS,
  createAgreement,
  deleteAgreement,
  fileUrl,
  getAgreement,
  getSnapshot,
  idempotencyKey,
  listAgreements,
  listEvents,
  resendInvitation,
  retryFinalize,
  sendAgreement,
  setFields,
  setRecipients,
  signKeys,
  startInAppSigning,
  updateAgreement,
  verifyAgreement,
  voidAgreement,
  type Agreement,
  type AgreementFilters,
  type AgreementSummary,
  type FieldType,
  type Recipient,
  type RecipientInput,
  type Routing,
  type SignField,
  type Tab,
  type Verification,
} from './api'
import { FieldEditor, type DraftField } from './FieldEditor'
import { localKey } from './logic'
import { boxStyle } from './pdf/geometry'
import { PdfPage } from './pdf/PdfView'
import { usePdfDocument } from './pdf/usePdfDocument'

const SIGNABLE = new Set(['sent', 'partially_signed'])
const MY_TURN = new Set(['invited', 'viewed', 'consented'])

const ROUTING: { id: Routing; label: string; hint: string }[] = [
  { id: 'sequential', label: 'One after another', hint: 'Each recipient gets the document when the one before has finished.' },
  { id: 'parallel', label: 'All at once', hint: 'Everyone gets the document at the same time.' },
  { id: 'groups', label: 'In groups', hint: 'Recipients in the same group sign at the same time; groups go in order.' },
]

function StatusBadge({ status }: { status: string }) {
  const s = AGREEMENT_STATUS[status] ?? { label: status, tone: 'neutral' as const }
  return <Badge tone={s.tone}>{s.label}</Badge>
}

function RecipientBadge({ status }: { status: string }) {
  const s = RECIPIENT_STATUS[status] ?? { label: status, tone: 'neutral' as const }
  return <Badge tone={s.tone}>{s.label}</Badge>
}

function progressLabel(a: Pick<AgreementSummary, 'progress' | 'status'>): string {
  if (a.status === 'draft') return 'Not sent yet'
  return `${a.progress.done} of ${a.progress.total} finished`
}

/** Open a short-lived download link (the server sends it as an attachment). */
function openDownload(url: string) {
  window.location.assign(url)
}

// --------------------------------------------------------------------------- list

export function SignaturesPage() {
  const { workspace, base, can } = useWorkspace()
  const [params, setParams] = useSearchParams()
  const tab = (TABS.find((t) => t.id === params.get('tab'))?.id ?? 'all') as Tab
  const filters: AgreementFilters = {
    tab,
    q: params.get('q') ?? undefined,
    offset: Number(params.get('offset') ?? 0) || 0,
    limit: 25,
  }
  const [search, setSearch] = useState(filters.q ?? '')
  const query = useQuery({
    queryKey: signKeys.list(workspace.id, filters),
    queryFn: () => listAgreements(workspace.id, filters),
    placeholderData: keepPreviousData,
  })

  const update = (change: Record<string, string>) => {
    const next = new URLSearchParams(params)
    for (const [key, value] of Object.entries(change)) {
      if (value) next.set(key, value)
      else next.delete(key)
    }
    if (!('offset' in change)) next.delete('offset')
    setParams(next, { replace: true })
  }

  const newButton = can('agreements.create') && (
    <Link className="btn btn--primary btn--md" to={`${base}/signatures/new`}>
      <Icon name="plus" size={17} /> New agreement
    </Link>
  )

  return (
    <>
      <PageHeader
        title="Agreements"
        description="Send PDFs for signature and keep track of who has signed."
        actions={newButton}
      />
      <nav className="tabs tabs--page" aria-label="Agreement views">
        {TABS.map((t) => (
          <Link
            key={t.id}
            className="tabs__tab"
            aria-current={t.id === tab ? 'page' : undefined}
            to={{ search: t.id === 'all' ? '' : `?tab=${t.id}` }}
            replace
          >
            {t.label}
          </Link>
        ))}
      </nav>
      <div className="library-bar">
        <form
          className="library-bar__search"
          role="search"
          aria-label="Filter agreements"
          onSubmit={(e) => {
            e.preventDefault()
            update({ q: search.trim() })
          }}
        >
          <Icon name="search" size={16} />
          <label htmlFor="agreement-search" className="sr-only">
            Search agreements by title or recipient
          </label>
          <input
            id="agreement-search"
            type="search"
            value={search}
            placeholder="Search by title or recipient"
            onChange={(e) => setSearch(e.target.value)}
          />
        </form>
      </div>

      {query.isLoading ? (
        <Loading lines={6} />
      ) : query.error ? (
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      ) : query.data && query.data.items.length === 0 ? (
        <EmptyState
          icon="signature"
          title={filters.q || tab !== 'all' ? 'No agreements here' : 'No agreements yet'}
          description={
            filters.q || tab !== 'all'
              ? 'Try another view or search.'
              : 'Choose a PDF, add the people who need to sign, place the fields and send it.'
          }
          action={filters.q || tab !== 'all' ? undefined : newButton || undefined}
        />
      ) : (
        query.data && (
          <>
            <div className="table-wrap">
              <table className="table">
                <caption className="sr-only">Agreements, {query.data.total} in total</caption>
                <thead>
                  <tr>
                    <th scope="col">Agreement</th>
                    <th scope="col">Recipients</th>
                    <th scope="col">Progress</th>
                    <th scope="col">Updated</th>
                    <th scope="col">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {query.data.items.map((a) => (
                    <tr key={a.id}>
                      <td>
                        <div className="table__primary">
                          <span className="sign-tile" aria-hidden="true">
                            <Icon name="signature" size={18} />
                          </span>
                          <div className="stack stack--sm" style={{ gap: 2, minWidth: 0 }}>
                            <Link to={`${base}/signatures/${a.id}`} className="truncate">
                              {a.title}
                            </Link>
                            {a.me && MY_TURN.has(a.me.status) && SIGNABLE.has(a.status) && (
                              <span className="table__sub sign-turn">Waiting for you</span>
                            )}
                          </div>
                        </div>
                      </td>
                      <td className="table__sub">
                        <span className="truncate sign-names">{a.recipients.map((r) => r.name).join(', ') || '—'}</span>
                      </td>
                      <td className="table__sub">{progressLabel(a)}</td>
                      <td title={formatDateTime(a.updated_at)}>{formatRelative(a.updated_at)}</td>
                      <td>
                        <StatusBadge status={a.status} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination
              offset={filters.offset ?? 0}
              limit={filters.limit ?? 25}
              total={query.data.total}
              onChange={(offset) => update({ offset: String(offset) })}
              label="agreements"
            />
          </>
        )
      )}
    </>
  )
}

// --------------------------------------------------------------------------- new

function toDateInput(iso: string | null | undefined): string {
  return iso ? iso.slice(0, 10) : ''
}

/** End of the chosen day, local time, as an ISO timestamp. */
function fromDateInput(value: string): string | null {
  if (!value) return null
  const [y, m, d] = value.split('-').map(Number)
  return new Date(y, m - 1, d, 23, 59, 0).toISOString()
}

const tomorrow = () => new Date(Date.now() + 86_400_000).toISOString().slice(0, 10)

export function NewAgreementPage() {
  const { workspace, base, can } = useWorkspace()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [params] = useSearchParams()
  const [documentId, setDocumentId] = useState(params.get('document') ?? '')
  const [title, setTitle] = useState('')
  const [message, setMessage] = useState('')
  const [routing, setRouting] = useState<Routing>('sequential')
  const [expires, setExpires] = useState('')
  const [signedWarning, setSignedWarning] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const documents = useQuery({
    queryKey: ['ws', workspace.id, 'documents', 'list', { format: 'pdf', status: 'ready', limit: 100 }],
    queryFn: () => listDocuments(workspace.id, { format: 'pdf', status: 'ready', limit: 100 }),
  })
  const chosen = documents.data?.items.find((d) => d.id === documentId)


  const create = useMutation({
    mutationFn: (confirm: boolean) =>
      createAgreement(workspace.id, {
        document_id: documentId,
        title: title.trim() || chosen?.title || '',
        message: message.trim() || null,
        routing,
        expires_at: fromDateInput(expires),
        confirm_invalidates_signatures: confirm,
      }),
    onSuccess: (agreement) => {
      queryClient.setQueryData(signKeys.detail(workspace.id, agreement.id), agreement)
      void queryClient.invalidateQueries({ queryKey: signKeys.all(workspace.id) })
      navigate(`${base}/signatures/${agreement.id}?step=recipients`)
    },
    onError: (err) => {
      const e = toApiError(err)
      if (e.code === 'pdf_has_signatures') setSignedWarning(e.message)
      else setError(e.message)
    },
  })

  if (!can('agreements.create')) {
    return (
      <ErrorState
        title="You can't send agreements here"
        error={new Error('Your role in this workspace can view agreements but not create them.')}
      />
    )
  }

  const submit = (event: FormEvent) => {
    event.preventDefault()
    setError(null)
    create.mutate(false)
  }

  return (
    <>
      <PageHeader
        back={
          <Link to={`${base}/signatures`} className="back-link">
            <Icon name="arrowLeft" size={16} /> Agreements
          </Link>
        }
        title="New agreement"
        description="Choose a PDF and say how it should be signed. You add recipients and fields next."
      />
      <form className="panel sign-form" onSubmit={submit} noValidate>
        <div className="panel__body stack">
          {error && <Alert tone="error">{error}</Alert>}
          <Field
            label="Document"
            hint={
              documents.data && documents.data.items.length === 0
                ? 'There are no ready PDFs in this workspace yet. Upload one first.'
                : 'Only PDFs that have finished processing can be sent. The document is copied when you create the agreement, so later edits do not change it.'
            }
          >
            <Select
              value={documentId}
              onChange={(e) => {
                setDocumentId(e.target.value)
                const picked = documents.data?.items.find((d) => d.id === e.target.value)
                if (picked && !title.trim()) setTitle(picked.title)
              }}
              required disabled={documents.isLoading}>
              <option value="">{documents.isLoading ? 'Loading documents…' : 'Choose a PDF'}</option>
              {documents.data?.items.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.title}
                  {d.page_count ? ` (${d.page_count} pages)` : ''}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Title" hint="Recipients see this in the email and on the signing page.">
            <TextInput
              value={title}
              placeholder={chosen?.title}
              maxLength={300}
              required
              onChange={(e) => setTitle(e.target.value)}
            />
          </Field>
          <Field label="Message (optional)" hint="Included in the invitation email.">
            <TextArea value={message} maxLength={5000} rows={3} onChange={(e) => setMessage(e.target.value)} />
          </Field>
          <fieldset className="choice-group">
            <legend>Signing order</legend>
            {ROUTING.map((r) => (
              <label key={r.id} className="choice">
                <input type="radio" name="routing" value={r.id} checked={routing === r.id} onChange={() => setRouting(r.id)} />
                <span>
                  <strong>{r.label}</strong>
                  <span className="choice__hint">{r.hint}</span>
                </span>
              </label>
            ))}
          </fieldset>
          <Field label="Expires on (optional)" hint="If nobody sets a date, the agreement expires 30 days after it is sent.">
            <TextInput type="date" min={tomorrow()} value={expires} onChange={(e) => setExpires(e.target.value)} />
          </Field>
        </div>
        <div className="sign-form__footer">
          <Link to={`${base}/signatures`} className="btn btn--ghost btn--md">
            Cancel
          </Link>
          <Button type="submit" variant="primary" loading={create.isPending} disabled={!documentId || !(title.trim() || chosen?.title)}>
            Create and add recipients
          </Button>
        </div>
      </form>
      <Dialog
        open={signedWarning !== null}
        title="This PDF is already signed"
        description={signedWarning ?? ''}
        onClose={() => setSignedWarning(null)}
        footer={
          <>
            <Button variant="ghost" onClick={() => setSignedWarning(null)}>
              Choose another PDF
            </Button>
            <Button
              variant="primary"
              loading={create.isPending}
              onClick={() => {
                setSignedWarning(null)
                create.mutate(true)
              }}
            >
              Use it anyway
            </Button>
          </>
        }
      >
        <p>Sending it again for signature will make its existing digital signatures show as invalid in PDF readers.</p>
      </Dialog>
    </>
  )
}

// --------------------------------------------------------------------------- agreement page

function useAgreement(id: string) {
  const { workspace } = useWorkspace()
  return useQuery({
    queryKey: signKeys.detail(workspace.id, id),
    queryFn: () => getAgreement(workspace.id, id),
    refetchInterval: (q) => (q.state.data?.status === 'finalizing' ? 3000 : false),
  })
}

function useSnapshot(agreement: Agreement | undefined) {
  const { workspace } = useWorkspace()
  const bytes = useQuery({
    queryKey: signKeys.snapshot(workspace.id, agreement?.id ?? ''),
    queryFn: () => getSnapshot(workspace.id, agreement!.id),
    enabled: Boolean(agreement && agreement.pages.length),
    staleTime: Infinity,
  })
  const pdf = usePdfDocument(bytes.data)
  return { doc: pdf.doc, error: bytes.error ?? pdf.error, loading: bytes.isLoading }
}

export function AgreementPage() {
  const { agreementId = '' } = useParams()
  const { base } = useWorkspace()
  const query = useAgreement(agreementId)
  const back = (
    <Link to={`${base}/signatures`} className="back-link">
      <Icon name="arrowLeft" size={16} /> Agreements
    </Link>
  )
  if (query.isLoading)
    return (
      <>
        <PageHeader back={back} title="Agreement" />
        <Loading lines={6} />
      </>
    )
  if (query.error || !query.data)
    return (
      <>
        <PageHeader back={back} title="Agreement" />
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      </>
    )
  const agreement = query.data
  if (agreement.status === 'draft' && agreement.can_edit) return <DraftWizard agreement={agreement} back={back} />
  return <AgreementDetail agreement={agreement} back={back} />
}

// --------------------------------------------------------------------------- draft wizard

const STEPS = [
  { id: 'details', label: 'Details' },
  { id: 'recipients', label: 'Recipients' },
  { id: 'fields', label: 'Fields' },
  { id: 'review', label: 'Review and send' },
] as const
type Step = (typeof STEPS)[number]['id']

function DraftWizard({ agreement, back }: { agreement: Agreement; back: ReactNode }) {
  const { workspace, base } = useWorkspace()
  const [params, setParams] = useSearchParams()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const confirm = useConfirm()
  const toast = useToast()
  const step = (STEPS.find((s) => s.id === params.get('step'))?.id ?? 'details') as Step
  const go = (next: Step) => setParams({ step: next }, { replace: false })
  const store = (a: Agreement) => {
    queryClient.setQueryData(signKeys.detail(workspace.id, a.id), a)
    void queryClient.invalidateQueries({ queryKey: [...signKeys.all(workspace.id), 'list'] })
  }

  const remove = useMutation({
    mutationFn: () => deleteAgreement(workspace.id, agreement.id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: signKeys.all(workspace.id) })
      toast.success('Draft deleted')
      navigate(`${base}/signatures`)
    },
    onError: (err) => toast.error('Could not delete the draft: ' + errorMessage(err)),
  })

  const index = STEPS.findIndex((s) => s.id === step)
  const blocked = (id: Step) =>
    (id === 'fields' || id === 'review') && agreement.recipients.length === 0 ? 'Add recipients first.' : null

  return (
    <>
      <PageHeader
        back={back}
        title={agreement.title}
        description={
          <span className="row">
            <StatusBadge status={agreement.status} />
            <span>Created {formatRelative(agreement.created_at)}</span>
          </span>
        }
        actions={
          <Button
            variant="ghost"
            icon="trash"
            loading={remove.isPending}
            onClick={async () => {
              const ok = await confirm({
                title: 'Delete this draft?',
                description: 'The draft, its recipients and fields are deleted. The source document is not affected.',
                confirmLabel: 'Delete draft',
                danger: true,
              })
              if (ok) remove.mutate()
            }}
          >
            Delete draft
          </Button>
        }
      />
      <ol className="wizard-steps" aria-label="Steps">
        {STEPS.map((s, i) => {
          const why = blocked(s.id)
          return (
            <li key={s.id} className={i < index ? 'wizard-steps__done' : undefined}>
              <button
                type="button"
                className="wizard-steps__step"
                aria-current={s.id === step ? 'step' : undefined}
                disabled={Boolean(why)}
                title={why ?? undefined}
                onClick={() => go(s.id)}
              >
                <span className="wizard-steps__number" aria-hidden="true">
                  {i < index ? <Icon name="check" size={13} /> : i + 1}
                </span>
                {s.label}
              </button>
            </li>
          )
        })}
      </ol>
      {step === 'details' && <DetailsStep agreement={agreement} onSaved={store} onNext={() => go('recipients')} />}
      {step === 'recipients' && (
        <RecipientsStep agreement={agreement} onSaved={store} onBack={() => go('details')} onNext={() => go('fields')} />
      )}
      {step === 'fields' &&
        (agreement.recipients.length ? (
          <FieldsStep agreement={agreement} onSaved={store} onBack={() => go('recipients')} onNext={() => go('review')} />
        ) : (
          <Alert tone="info">Add recipients first.</Alert>
        ))}
      {step === 'review' && <ReviewStep agreement={agreement} onSaved={store} onEdit={go} />}
    </>
  )
}

function StepFooter({ children }: { children: ReactNode }) {
  return <div className="sign-form__footer">{children}</div>
}

function DetailsStep({
  agreement,
  onSaved,
  onNext,
}: {
  agreement: Agreement
  onSaved: (a: Agreement) => void
  onNext: () => void
}) {
  const { workspace } = useWorkspace()
  const [title, setTitle] = useState(agreement.title)
  const [message, setMessage] = useState(agreement.message ?? '')
  const [routing, setRouting] = useState<Routing>(agreement.routing as Routing)
  const [expires, setExpires] = useState(toDateInput(agreement.expires_at))
  const save = useMutation({
    mutationFn: () =>
      updateAgreement(workspace.id, agreement.id, {
        lock_version: agreement.lock_version,
        title: title.trim(),
        message: message.trim() || null,
        routing,
        expires_at: fromDateInput(expires),
      }),
    onSuccess: (a) => {
      onSaved(a)
      onNext()
    },
  })
  return (
    <form
      className="panel sign-form"
      onSubmit={(e) => {
        e.preventDefault()
        save.mutate()
      }}
    >
      <div className="panel__body stack">
        {save.error && <Alert tone="error">{errorMessage(save.error)}</Alert>}
        <p className="field__hint">
          Document: <strong>{agreement.source_title ?? 'Deleted document'}</strong> · {agreement.pages.length} pages
        </p>
        <Field label="Title">
          <TextInput value={title} maxLength={300} required onChange={(e) => setTitle(e.target.value)} />
        </Field>
        <Field label="Message (optional)" hint="Included in the invitation email.">
          <TextArea value={message} maxLength={5000} rows={3} onChange={(e) => setMessage(e.target.value)} />
        </Field>
        <fieldset className="choice-group">
          <legend>Signing order</legend>
          {ROUTING.map((r) => (
            <label key={r.id} className="choice">
              <input type="radio" name="routing" value={r.id} checked={routing === r.id} onChange={() => setRouting(r.id)} />
              <span>
                <strong>{r.label}</strong>
                <span className="choice__hint">{r.hint}</span>
              </span>
            </label>
          ))}
        </fieldset>
        <Field label="Expires on (optional)" hint="If no date is set, the agreement expires 30 days after it is sent.">
          <TextInput type="date" min={tomorrow()} value={expires} onChange={(e) => setExpires(e.target.value)} />
        </Field>
      </div>
      <StepFooter>
        <Button type="submit" variant="primary" loading={save.isPending} disabled={!title.trim()}>
          Save and continue
        </Button>
      </StepFooter>
    </form>
  )
}

interface RecipientRow extends RecipientInput {
  key: string
}

function RecipientsStep({
  agreement,
  onSaved,
  onBack,
  onNext,
}: {
  agreement: Agreement
  onSaved: (a: Agreement) => void
  onBack: () => void
  onNext: () => void
}) {
  const { workspace } = useWorkspace()
  const user = useUser()
  const routing = agreement.routing as Routing
  const [rows, setRows] = useState<RecipientRow[]>(() =>
    agreement.recipients.length
      ? [...agreement.recipients]
          .sort((a, b) => a.order - b.order)
          .map((r) => ({ key: r.id, name: r.name, email: r.email, role: r.role as 'signer' | 'approver', order: r.order }))
      : [{ key: localKey(), name: '', email: '', role: 'signer', order: 1 }],
  )
  const set = (key: string, change: Partial<RecipientRow>) => setRows(rows.map((r) => (r.key === key ? { ...r, ...change } : r)))
  const move = (i: number, by: number) => {
    const next = [...rows]
    const [row] = next.splice(i, 1)
    next.splice(i + by, 0, row)
    setRows(next)
  }
  const removed = agreement.recipients.filter((r) => !rows.some((row) => row.email.trim().toLowerCase() === r.email))
  const lostFields = agreement.fields.filter((f) => removed.some((r) => r.id === f.recipient_id)).length
  const hasMe = rows.some((r) => r.email.trim().toLowerCase() === user.email.toLowerCase())

  const save = useMutation({
    mutationFn: () =>
      setRecipients(
        workspace.id,
        agreement.id,
        agreement.lock_version,
        rows.map((r, i) => ({
          name: r.name.trim(),
          email: r.email.trim(),
          role: r.role,
          order: routing === 'groups' ? Math.max(1, Number(r.order) || 1) : i + 1,
        })),
      ),
    onSuccess: (a) => {
      onSaved(a)
      onNext()
    },
  })
  const valid = rows.length > 0 && rows.every((r) => r.name.trim() && /^\S+@\S+\.\S+$/.test(r.email.trim()))

  return (
    <form
      className="panel sign-form sign-form--wide"
      onSubmit={(e) => {
        e.preventDefault()
        save.mutate()
      }}
    >
      <div className="panel__body stack">
        {save.error && <Alert tone="error">{errorMessage(save.error)}</Alert>}
        <p className="field__hint">
          {ROUTING.find((r) => r.id === routing)?.hint} Signers sign; approvers confirm without signing.
        </p>
        <ol className="recipient-rows">
          {rows.map((r, i) => (
            <li key={r.key} className="recipient-row">
              <span className="recipient-row__number" aria-hidden="true">
                {i + 1}
              </span>
              <Field label="Name">
                <TextInput value={r.name} maxLength={200} autoComplete="off" onChange={(e) => set(r.key, { name: e.target.value })} />
              </Field>
              <Field label="Email">
                <TextInput type="email" value={r.email} maxLength={320} autoComplete="off" onChange={(e) => set(r.key, { email: e.target.value })} />
              </Field>
              <Field label="Role">
                <Select value={r.role} onChange={(e) => set(r.key, { role: e.target.value as 'signer' | 'approver' })}>
                  <option value="signer">Signs</option>
                  <option value="approver">Approves</option>
                </Select>
              </Field>
              {routing === 'groups' && (
                <Field label="Group">
                  <TextInput
                    type="number"
                    min={1}
                    max={50}
                    value={String(r.order ?? 1)}
                    onChange={(e) => set(r.key, { order: Number(e.target.value) })}
                  />
                </Field>
              )}
              <div className="recipient-row__actions">
                {routing === 'sequential' && (
                  <>
                    <Button size="sm" variant="ghost" icon="arrowUp" label={`Move ${r.name || 'recipient'} up`} disabled={i === 0} onClick={() => move(i, -1)} />
                    <Button
                      size="sm"
                      variant="ghost"
                      icon="arrowDown"
                      label={`Move ${r.name || 'recipient'} down`}
                      disabled={i === rows.length - 1}
                      onClick={() => move(i, 1)}
                    />
                  </>
                )}
                <Button
                  size="sm"
                  variant="ghost"
                  icon="trash"
                  label={`Remove ${r.name || 'recipient'}`}
                  disabled={rows.length === 1}
                  onClick={() => setRows(rows.filter((x) => x.key !== r.key))}
                />
              </div>
            </li>
          ))}
        </ol>
        <div className="row">
          <Button
            icon="plus"
            size="sm"
            onClick={() => setRows([...rows, { key: localKey(), name: '', email: '', role: 'signer', order: rows.length + 1 }])}
          >
            Add recipient
          </Button>
          {!hasMe && (
            <Button
              size="sm"
              variant="ghost"
              onClick={() =>
                setRows([...rows.filter((r) => r.name || r.email), { key: localKey(), name: user.display_name || user.email, email: user.email, role: 'signer', order: rows.length + 1 }])
              }
            >
              Add me
            </Button>
          )}
        </div>
        {lostFields > 0 && (
          <Alert tone="warning">
            Removing {removed.map((r) => r.name).join(', ')} also removes {lostFields} {lostFields === 1 ? 'field' : 'fields'} placed for them.
          </Alert>
        )}
      </div>
      <StepFooter>
        <Button variant="ghost" onClick={onBack}>
          Back
        </Button>
        <Button type="submit" variant="primary" loading={save.isPending} disabled={!valid}>
          Save and place fields
        </Button>
      </StepFooter>
    </form>
  )
}

function toDraft(fields: SignField[]): DraftField[] {
  return fields.map((f) => ({
    key: f.id,
    recipient_id: f.recipient_id,
    type: f.type as FieldType,
    page_index: f.page_index,
    x: f.x,
    y: f.y,
    width: f.width,
    height: f.height,
    required: f.required,
    label: f.label,
  }))
}

function FieldsStep({
  agreement,
  onSaved,
  onBack,
  onNext,
}: {
  agreement: Agreement
  onSaved: (a: Agreement) => void
  onBack: () => void
  onNext: () => void
}) {
  const { workspace } = useWorkspace()
  const { doc, error, loading } = useSnapshot(agreement)
  const [fields, setFieldsState] = useState<DraftField[]>(() => toDraft(agreement.fields))
  const [dirty, setDirty] = useState(false)
  const change = (next: DraftField[]) => {
    setFieldsState(next)
    setDirty(true)
  }
  const save = useMutation({
    mutationFn: () =>
      setFields(
        workspace.id,
        agreement.id,
        agreement.lock_version,
        // eslint-disable-next-line @typescript-eslint/no-unused-vars
        fields.map(({ key, ...f }) => f),
      ),
    onSuccess: (a) => {
      setDirty(false)
      onSaved(a)
    },
  })
  const recipients = useMemo(() => [...agreement.recipients].sort((a, b) => a.order - b.order), [agreement.recipients])

  // Leaving with unsaved fields: the browser asks first.
  useEffect(() => {
    if (!dirty) return
    const warn = (e: BeforeUnloadEvent) => e.preventDefault()
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])

  if (error) return <ErrorState title="The document could not be shown" error={error} />
  return (
    <div className="stack">
      {save.error && <Alert tone="error">{errorMessage(save.error)}</Alert>}
      {loading ? <Loading lines={8} /> : <FieldEditor doc={doc} pages={agreement.pages} recipients={recipients} fields={fields} onChange={change} />}
      <StepFooter>
        <span className="field__hint sign-form__status" role="status">
          {dirty ? 'Unsaved changes' : `${fields.length} ${fields.length === 1 ? 'field' : 'fields'} saved`}
        </span>
        <Button variant="ghost" onClick={onBack}>
          Back
        </Button>
        <Button loading={save.isPending && dirty} disabled={!dirty} onClick={() => save.mutate()}>
          Save
        </Button>
        <Button
          variant="primary"
          loading={save.isPending}
          onClick={async () => {
            try {
              if (dirty) await save.mutateAsync()
              onNext()
            } catch {
              // the error is shown above
            }
          }}
        >
          Save and review
        </Button>
      </StepFooter>
    </div>
  )
}

function ReviewStep({
  agreement,
  onSaved,
  onEdit,
}: {
  agreement: Agreement
  onSaved: (a: Agreement) => void
  onEdit: (step: Step) => void
}) {
  const { workspace } = useWorkspace()
  const toast = useToast()
  const key = useRef(idempotencyKey())
  const recipients = [...agreement.recipients].sort((a, b) => a.order - b.order)
  const counts = (r: Recipient) => {
    const mine = agreement.fields.filter((f) => f.recipient_id === r.id)
    const byType = new Map<string, number>()
    for (const f of mine) byType.set(f.type, (byType.get(f.type) ?? 0) + 1)
    return [...byType].map(([type, n]) => `${n} × ${FIELD_LABEL[type] ?? type}`).join(', ')
  }
  const problems = recipients
    .filter((r) => r.role === 'signer' && !agreement.fields.some((f) => f.recipient_id === r.id && f.type === 'signature'))
    .map((r) => `${r.name} has no signature field.`)
  if (!recipients.some((r) => r.role === 'signer')) problems.push('Add at least one signer.')

  const send = useMutation({
    mutationFn: () => sendAgreement(workspace.id, agreement.id, key.current),
    onSuccess: (a) => {
      onSaved(a)
      toast.success('Sent for signature. Recipients are emailed when it is their turn.')
    },
  })
  const routing = ROUTING.find((r) => r.id === agreement.routing)

  return (
    <div className="panel sign-form sign-form--wide">
      <div className="panel__body stack">
        {send.error && <Alert tone="error">{errorMessage(send.error)}</Alert>}
        {problems.length > 0 && (
          <Alert tone="warning">
            <strong>Before you send:</strong> {problems.join(' ')}
          </Alert>
        )}
        <dl className="sign-summary">
          <div>
            <dt>Document</dt>
            <dd>
              {agreement.source_title ?? 'Deleted document'} · {agreement.pages.length} pages
            </dd>
          </div>
          <div>
            <dt>Signing order</dt>
            <dd>{routing?.label}</dd>
          </div>
          <div>
            <dt>Expires</dt>
            <dd>{agreement.expires_at ? formatDate(agreement.expires_at) : '30 days after sending'}</dd>
          </div>
          {agreement.message && (
            <div>
              <dt>Message</dt>
              <dd className="sign-summary__message">{agreement.message}</dd>
            </div>
          )}
        </dl>
        <h2 className="section-title">Recipients</h2>
        <ol className="sign-people">
          {recipients.map((r, i) => (
            <li key={r.id}>
              <span className="recipient-row__number" aria-hidden="true">
                {agreement.routing === 'groups' ? r.order : agreement.routing === 'parallel' ? '·' : i + 1}
              </span>
              <span className="sign-people__main">
                <strong>{r.name}</strong> <span className="table__sub">{r.email}</span>
                <span className="table__sub">
                  {r.role === 'approver' ? 'Approves' : 'Signs'} · {counts(r) || 'no fields'}
                </span>
              </span>
            </li>
          ))}
        </ol>
        <p className="field__hint">
          When you send, each recipient gets an email with a private link to the signing page. Emails are sent by
          your mail server; the history shows when each was handed over.
        </p>
      </div>
      <StepFooter>
        <Button variant="ghost" onClick={() => onEdit('recipients')}>
          Edit recipients
        </Button>
        <Button variant="ghost" onClick={() => onEdit('fields')}>
          Edit fields
        </Button>
        <Button variant="primary" icon="send" loading={send.isPending} disabled={problems.length > 0} onClick={() => send.mutate()}>
          Send for signature
        </Button>
      </StepFooter>
    </div>
  )
}

// --------------------------------------------------------------------------- detail

function AgreementDetail({ agreement, back }: { agreement: Agreement; back: ReactNode }) {
  const { workspace, base, can } = useWorkspace()
  const user = useUser()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const toast = useToast()
  const { doc, error: pdfError } = useSnapshot(agreement)
  const [voidOpen, setVoidOpen] = useState(false)
  const [reason, setReason] = useState('')
  const [stepUp, setStepUp] = useState(false)
  const [enrol, setEnrol] = useState(false)

  const store = (a: Agreement) => {
    queryClient.setQueryData(signKeys.detail(workspace.id, a.id), a)
    void queryClient.invalidateQueries({ queryKey: [...signKeys.all(workspace.id), 'list'] })
    void queryClient.invalidateQueries({ queryKey: signKeys.events(workspace.id, a.id) })
  }

  const recipients = [...agreement.recipients].sort((a, b) => a.order - b.order)
  const number = (id: string) => recipients.findIndex((r) => r.id === id) + 1
  const myTurn = Boolean(agreement.me && MY_TURN.has(agreement.me.status) && SIGNABLE.has(agreement.status))
  const canRetry =
    agreement.status === 'finalization_failed' && (can('agreements.void_any') || agreement.created_by_user_id === user.id)

  const cancel = useMutation({
    mutationFn: () => voidAgreement(workspace.id, agreement.id, reason.trim()),
    onSuccess: (a) => {
      store(a)
      setVoidOpen(false)
      setReason('')
      toast.success('Agreement cancelled. Recipients who were invited are told by email.')
    },
  })
  const retry = useMutation({
    mutationFn: () => retryFinalize(workspace.id, agreement.id),
    onSuccess: store,
    onError: (err) => toast.error('Could not retry: ' + errorMessage(err)),
  })
  const resend = useMutation({
    mutationFn: (recipientId: string) => resendInvitation(workspace.id, agreement.id, recipientId),
    onSuccess: () => {
      toast.success('Invitation sent again')
      void queryClient.invalidateQueries({ queryKey: signKeys.events(workspace.id, agreement.id) })
    },
    onError: (err) => toast.error('Could not resend: ' + errorMessage(err)),
  })
  const download = useMutation({
    mutationFn: (kind: 'final' | 'certificate') => fileUrl(workspace.id, agreement.id, kind),
    onSuccess: openDownload,
    onError: (err) => toast.error('Download failed: ' + errorMessage(err)),
  })
  const sign = useMutation({
    mutationFn: (token?: string) => startInAppSigning(workspace.id, agreement.id, token),
    onSuccess: () => navigate('/sign'),
    onError: (err) => {
      const code = toApiError(err).code
      if (code === 'mfa_step_up_required') setStepUp(true)
      else if (code === 'mfa_enrollment_required') setEnrol(true)
      else toast.error('Could not open the signing page: ' + errorMessage(err))
    },
  })

  const value = (f: SignField) => {
    if (!f.completed) return null
    if (f.type === 'signature' || f.type === 'initials') return 'Signed'
    if (f.type === 'checkbox') return f.value === 'true' ? '✓' : ''
    return f.value
  }

  return (
    <>
      <PageHeader
        back={back}
        title={agreement.title}
        description={
          <span className="row">
            <StatusBadge status={agreement.status} />
            <span>{progressLabel(agreement)}</span>
          </span>
        }
        actions={
          <>
            {myTurn && (
              <Button variant="primary" icon="signature" loading={sign.isPending} onClick={() => sign.mutate(undefined)}>
                {agreement.me?.role === 'approver' ? 'Review and approve' : 'Sign now'}
              </Button>
            )}
            {agreement.status === 'completed' && (
              <>
                <Button icon="download" loading={download.isPending && download.variables === 'final'} onClick={() => download.mutate('final')}>
                  Signed PDF
                </Button>
                <Button
                  variant="ghost"
                  icon="download"
                  loading={download.isPending && download.variables === 'certificate'}
                  onClick={() => download.mutate('certificate')}
                >
                  Certificate
                </Button>
              </>
            )}
            {canRetry && (
              <Button icon="refresh" loading={retry.isPending} onClick={() => retry.mutate()}>
                Retry completing
              </Button>
            )}
            {agreement.can_void && (
              <Button variant="ghost" icon="x" onClick={() => setVoidOpen(true)}>
                Cancel agreement
              </Button>
            )}
          </>
        }
      />
      {agreement.status === 'finalization_failed' && (
        <Alert tone="error">
          Everyone has finished, but the signed PDF could not be created. {canRetry ? 'Retry completing, or contact support if it fails again.' : 'The sender can retry.'}
        </Alert>
      )}
      {agreement.status === 'finalizing' && <Alert tone="info">Everyone has finished. The signed PDF and certificate are being created.</Alert>}
      {agreement.status === 'voided' && agreement.void_reason && (
        <Alert tone="warning">
          Cancelled {formatRelative(agreement.voided_at ?? agreement.updated_at)}: {agreement.void_reason}
        </Alert>
      )}

      <div className="sign-detail">
        <section className="sign-detail__document" aria-label="Document">
          {pdfError ? (
            <ErrorState title="The document could not be shown" error={pdfError} />
          ) : (
            <div className="sign-pages">
              {agreement.pages.map((page) => (
                <PdfPage key={page.index} doc={doc} page={page} label={`Page ${page.index + 1} of ${agreement.pages.length}`}>
                  {(size) =>
                    agreement.fields
                      .filter((f) => f.page_index === page.index)
                      .map((f) => {
                        const shown = value(f)
                        return (
                          <div
                            key={f.id}
                            className={`field-box field-box--static field-box--${f.type}${f.completed ? ' field-box--done' : ''}`}
                            style={boxStyle(f, size)}
                            title={`${FIELD_LABEL[f.type] ?? f.type} · ${recipients.find((r) => r.id === f.recipient_id)?.name ?? ''}`}
                          >
                            <span className="field-box__label">
                              <span className="field-box__who">{number(f.recipient_id) || '?'}</span>
                              {shown ?? FIELD_LABEL[f.type]}
                            </span>
                          </div>
                        )
                      })
                  }
                </PdfPage>
              ))}
            </div>
          )}
        </section>

        <aside className="sign-detail__side">
          <section className="panel">
            <header className="panel__header">
              <h2>Recipients</h2>
              <span className="table__sub">{ROUTING.find((r) => r.id === agreement.routing)?.label}</span>
            </header>
            <ol className="sign-people sign-people--panel">
              {recipients.map((r, i) => (
                <li key={r.id}>
                  <span className="recipient-row__number" aria-hidden="true">
                    {i + 1}
                  </span>
                  <span className="sign-people__main">
                    <strong>{r.name}</strong>
                    <span className="table__sub truncate">{r.email}</span>
                    <span className="row">
                      <RecipientBadge status={r.status} />
                      <span className="table__sub">{r.role === 'approver' ? 'Approves' : 'Signs'}</span>
                    </span>
                    {r.completed_at && <span className="table__sub">Finished {formatDateTime(r.completed_at)}</span>}
                    {r.decline_reason && <span className="table__sub">“{r.decline_reason}”</span>}
                  </span>
                  {agreement.can_void && (r.status === 'invited' || r.status === 'viewed') && (
                    <Button
                      size="sm"
                      variant="ghost"
                      icon="send"
                      label={`Send the invitation to ${r.name} again`}
                      loading={resend.isPending && resend.variables === r.id}
                      onClick={() => resend.mutate(r.id)}
                    />
                  )}
                </li>
              ))}
            </ol>
          </section>

          <section className="panel">
            <header className="panel__header">
              <h2>Details</h2>
            </header>
            <dl className="sign-summary panel__body">
              <div>
                <dt>Document</dt>
                <dd>
                  {agreement.source_document_id && agreement.source_title ? (
                    <Link to={`${base}/documents/${agreement.source_document_id}`}>{agreement.source_title}</Link>
                  ) : (
                    agreement.source_title ?? 'Deleted document'
                  )}
                </dd>
              </div>
              {agreement.signed_document_id && (
                <div>
                  <dt>Signed copy</dt>
                  <dd>
                    <Link to={`${base}/documents/${agreement.signed_document_id}`}>Open in Documents</Link>
                  </dd>
                </div>
              )}
              <div>
                <dt>Sent</dt>
                <dd>{formatDateTime(agreement.sent_at)}</dd>
              </div>
              {agreement.completed_at ? (
                <div>
                  <dt>Completed</dt>
                  <dd>{formatDateTime(agreement.completed_at)}</dd>
                </div>
              ) : (
                <div>
                  <dt>Expires</dt>
                  <dd>{formatDate(agreement.expires_at)}</dd>
                </div>
              )}
              {agreement.message && (
                <div>
                  <dt>Message</dt>
                  <dd className="sign-summary__message">{agreement.message}</dd>
                </div>
              )}
            </dl>
          </section>

          {agreement.can_view_events && <HistoryPanel agreement={agreement} />}
        </aside>
      </div>

      <Dialog
        open={voidOpen}
        title="Cancel this agreement?"
        description="Nobody can sign it after this. Recipients who were invited are told by email, with your reason."
        onClose={() => setVoidOpen(false)}
        footer={
          <>
            <Button variant="ghost" onClick={() => setVoidOpen(false)}>
              Keep it
            </Button>
            <Button variant="danger" loading={cancel.isPending} disabled={!reason.trim()} onClick={() => cancel.mutate()}>
              Cancel agreement
            </Button>
          </>
        }
      >
        {cancel.error && <Alert tone="error">{errorMessage(cancel.error)}</Alert>}
        <Field label="Reason" hint="Shown to recipients.">
          <TextArea value={reason} maxLength={2000} rows={3} onChange={(e) => setReason(e.target.value)} />
        </Field>
      </Dialog>

      <StepUpDialog
        open={stepUp}
        title="Confirm it's you"
        description="Signing needs a fresh two-step verification."
        actionLabel="Continue to sign"
        onClose={() => setStepUp(false)}
        onVerified={async (token) => {
          await sign.mutateAsync(token)
          setStepUp(false)
        }}
      />
      <Dialog
        open={enrol}
        title="Set up two-step verification first"
        description="Your workspace requires two-step verification before you sign in the app."
        onClose={() => setEnrol(false)}
        footer={
          <>
            <Button variant="ghost" onClick={() => setEnrol(false)}>
              Not now
            </Button>
            <Link className="btn btn--primary btn--md" to={`${base}/profile#security`}>
              Set it up
            </Link>
          </>
        }
      >
        <p>You can also sign from the link in your invitation email.</p>
      </Dialog>
    </>
  )
}

function HistoryPanel({ agreement }: { agreement: Agreement }) {
  const { workspace } = useWorkspace()
  const [result, setResult] = useState<Verification | null>(null)
  const events = useQuery({
    queryKey: signKeys.events(workspace.id, agreement.id),
    queryFn: () => listEvents(workspace.id, agreement.id),
  })
  const verify = useMutation({
    mutationFn: () => verifyAgreement(workspace.id, agreement.id),
    onSuccess: setResult,
  })
  const name = (id: string | null) => agreement.recipients.find((r) => r.id === id)?.name
  return (
    <section className="panel">
      <header className="panel__header">
        <h2>History</h2>
        <Button size="sm" variant="ghost" icon="shield" loading={verify.isPending} onClick={() => verify.mutate()}>
          Check integrity
        </Button>
      </header>
      <div className="panel__body stack">
        {verify.error && <Alert tone="error">{errorMessage(verify.error)}</Alert>}
        {result && (
          <Alert tone={result.ok ? 'success' : 'error'}>
            {result.ok
              ? `The history (${result.chain.events} events) and ${result.files.length} stored ${result.files.length === 1 ? 'file are' : 'files are'} unchanged.`
              : result.chain.ok
                ? 'A stored file does not match its recorded fingerprint.'
                : `The history does not match from event ${result.chain.broken_at_seq}.`}
          </Alert>
        )}
        {events.isLoading ? (
          <Loading lines={4} />
        ) : events.error ? (
          <ErrorState error={events.error} onRetry={() => void events.refetch()} />
        ) : (
          <ol className="sign-timeline">
            {events.data?.map((e) => (
              <li key={e.seq}>
                <span className="sign-timeline__what">
                  {EVENT_LABEL[e.type] ?? e.type}
                  {name(e.recipient_id) && <span className="table__sub"> · {name(e.recipient_id)}</span>}
                </span>
                <time className="table__sub" dateTime={e.occurred_at}>
                  {formatDateTime(e.occurred_at)}
                </time>
              </li>
            ))}
          </ol>
        )}
      </div>
    </section>
  )
}
