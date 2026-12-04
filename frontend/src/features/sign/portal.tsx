/**
 * The signing portal at /sign (ADR 0041, design §2): where a recipient reads, consents, fills
 * their fields and signs. It sits outside the app shell and needs no DocuMind account: the
 * email link's token travels in the URL fragment, is exchanged once for an HttpOnly cookie
 * scoped to /api/v1/sign, and is then removed from the address bar.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'

import { Alert, Badge, Button, Dialog, Field, Icon, Loading, TextArea } from '../../components/ui'
import { errorMessage, toApiError } from '../../lib/api/errors'
import { formatDateTime } from '../documents/format'
import {
  FIELD_LABEL,
  acceptConsent,
  addSignature,
  completeSigning,
  declineSigning,
  exchangeLink,
  getPortalAgreement,
  getPortalDocument,
  idempotencyKey,
  leavePortal,
  portalDownloadUrl,
  setFieldValue,
  signKeys,
  type PortalAgreement,
  type PortalField,
} from './api'
import { boxStyle } from './pdf/geometry'
import { PdfPage } from './pdf/PdfView'
import { usePdfDocument } from './pdf/usePdfDocument'
import { fieldDone, isServerFilled, isSignatureType, readingOrder, tokenFromHash } from './logic'
import { SignatureDialog, type SignatureInput } from './SignaturePad'

/** Exchange the link token once (StrictMode runs effects twice), then forget it. */
function useLinkExchange(): { ready: boolean; error: unknown } {
  const [token] = useState(() => tokenFromHash(window.location.hash))
  const [state, setState] = useState<{ ready: boolean; error: unknown }>({ ready: token === null, error: null })
  const started = useRef(false)
  useEffect(() => {
    if (!token || started.current) return
    started.current = true
    // Out of the address bar and history before anything else can read or share it.
    window.history.replaceState(null, '', window.location.pathname + window.location.search)
    exchangeLink(token)
      .then(() => setState({ ready: true, error: null }))
      .catch((error) => setState({ ready: true, error }))
  }, [token])
  return state
}

function PortalFrame({ children, title }: { children: ReactNode; title?: string }) {
  useEffect(() => {
    document.title = title ? `${title} · DocuMind Sign` : 'DocuMind Sign'
  }, [title])
  return (
    <div className="portal">
      <header className="portal__bar">
        <span className="portal__brand">
          <Icon name="signature" size={18} /> DocuMind Sign
        </span>
      </header>
      <main className="portal__main" id="main">
        {children}
      </main>
    </div>
  )
}

function Message({ icon, title, children }: { icon: 'lock' | 'check' | 'clock' | 'x' | 'alert'; title: string; children?: ReactNode }) {
  return (
    <section className="portal-card portal-card--message">
      <span className={`portal-card__icon portal-card__icon--${icon}`} aria-hidden="true">
        <Icon name={icon} size={22} />
      </span>
      <h1>{title}</h1>
      {children}
    </section>
  )
}

function InvalidLink() {
  return (
    <Message icon="lock" title="This link can't be used">
      <p>
        It may have expired, been replaced by a newer email, or the agreement may have been cancelled. Ask the sender to
        send you a new link.
      </p>
    </Message>
  )
}

export function SigningPortalPage() {
  const link = useLinkExchange()
  const query = useQuery({
    queryKey: signKeys.portal,
    queryFn: getPortalAgreement,
    enabled: link.ready && !link.error,
    retry: false,
    refetchOnWindowFocus: false,
    // The signed copy is being made: check until it can be downloaded.
    refetchInterval: (q) => (q.state.data?.status === 'finalizing' ? 3000 : false),
  })

  if (link.error || query.error) {
    const status = toApiError(link.error ?? query.error).status
    return (
      <PortalFrame>
        {status === 401 || status === 403 || status === 404 || status === 410 ? (
          <InvalidLink />
        ) : (
          <Message icon="alert" title="Something went wrong">
            <p>{errorMessage(link.error ?? query.error)}</p>
            <Button onClick={() => window.location.reload()}>Try again</Button>
          </Message>
        )}
      </PortalFrame>
    )
  }
  if (!query.data)
    return (
      <PortalFrame>
        <section className="portal-card">
          <Loading lines={5} />
        </section>
      </PortalFrame>
    )
  return (
    <PortalFrame title={query.data.title}>
      <Portal agreement={query.data} />
    </PortalFrame>
  )
}

function Portal({ agreement }: { agreement: PortalAgreement }) {
  const status = agreement.recipient_status
  if (status === 'signed' || status === 'approved') return <Finished agreement={agreement} />
  if (status === 'declined')
    return (
      <Message icon="x" title="You declined this document">
        <p>{agreement.sender_name} has been told. Nothing more is needed from you.</p>
      </Message>
    )
  if (agreement.status === 'voided')
    return (
      <Message icon="x" title="This agreement was cancelled">
        <p>{agreement.sender_name} cancelled it, so it can't be signed. Nothing more is needed from you.</p>
      </Message>
    )
  if (agreement.status === 'expired' || status === 'expired')
    return (
      <Message icon="clock" title="This agreement has expired">
        <p>Ask {agreement.sender_name} to send it again if it still needs your signature.</p>
      </Message>
    )
  if (agreement.status === 'declined')
    return (
      <Message icon="x" title="This agreement was declined">
        <p>Another recipient declined it, so it can't be signed. Nothing more is needed from you.</p>
      </Message>
    )
  if (!agreement.your_turn)
    return (
      <Message icon="clock" title="It isn't your turn yet">
        <p>Others need to sign first. You'll get an email when it's your turn.</p>
        <SigningOrder agreement={agreement} />
      </Message>
    )
  if (agreement.consent_required) return <Consent agreement={agreement} />
  return <Signing agreement={agreement} />
}

function Intro({ agreement }: { agreement: PortalAgreement }) {
  return (
    <>
      <p className="portal-card__eyebrow">
        {agreement.sender_name} · {agreement.workspace_name}
      </p>
      <h1>{agreement.title}</h1>
      {agreement.message && <blockquote className="portal-card__message">{agreement.message}</blockquote>}
    </>
  )
}

function Consent({ agreement }: { agreement: PortalAgreement }) {
  const queryClient = useQueryClient()
  const [agreed, setAgreed] = useState(false)
  const [declining, setDeclining] = useState(false)
  const accept = useMutation({
    mutationFn: acceptConsent,
    onSuccess: (data) => queryClient.setQueryData(signKeys.portal, data),
  })
  const download = useMutation({
    mutationFn: getPortalDocument,
    onSuccess: (bytes) => saveBytes(bytes, `${agreement.title}.pdf`),
  })
  const signer = agreement.role !== 'approver'
  return (
    <section className="portal-card">
      <Intro agreement={agreement} />
      <p>
        {agreement.recipient_name}, {agreement.sender_name} has asked you to {signer ? 'sign' : 'approve'} this document
        {agreement.expires_at ? ` by ${new Date(agreement.expires_at).toLocaleDateString()}` : ''}.
      </p>
      <SigningOrder agreement={agreement} />
      <h2 className="section-title">Electronic signature disclosure</h2>
      <div className="portal-consent" id="consent-text">
        {agreement.consent_text}
      </div>
      {accept.error && <Alert tone="error">{errorMessage(accept.error)}</Alert>}
      {download.error && <Alert tone="error">{errorMessage(download.error)}</Alert>}
      <label className="checkbox portal-consent__agree">
        <input type="checkbox" checked={agreed} onChange={(e) => setAgreed(e.target.checked)} aria-describedby="consent-text" />I
        agree to use electronic records and signatures.
      </label>
      <div className="portal-card__actions">
        <Button variant="primary" disabled={!agreed} loading={accept.isPending} onClick={() => accept.mutate()}>
          Continue
        </Button>
        <Button variant="ghost" icon="download" loading={download.isPending} onClick={() => download.mutate()}>
          Download to read first
        </Button>
        <Button variant="ghost" onClick={() => setDeclining(true)}>
          Decline
        </Button>
      </div>
      <DeclineDialog open={declining} onClose={() => setDeclining(false)} />
    </section>
  )
}

function saveBytes(bytes: ArrayBuffer, filename: string) {
  const url = URL.createObjectURL(new Blob([bytes], { type: 'application/pdf' }))
  const a = document.createElement('a')
  a.href = url
  a.download = filename.replace(/[\\/:*?"<>|]+/g, ' ')
  document.body.append(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 30_000)
}

function DeclineDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const queryClient = useQueryClient()
  const [reason, setReason] = useState('')
  const decline = useMutation({
    mutationFn: () => declineSigning(reason.trim()),
    onSuccess: (data) => {
      onClose()
      queryClient.setQueryData(signKeys.portal, data)
    },
  })
  return (
    <Dialog
      open={open}
      title="Decline to sign?"
      description="The agreement stops for everyone and the sender is told, with your reason. This can't be undone."
      onClose={onClose}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Go back
          </Button>
          <Button variant="danger" loading={decline.isPending} disabled={!reason.trim()} onClick={() => decline.mutate()}>
            Decline
          </Button>
        </>
      }
    >
      {decline.error && <Alert tone="error">{errorMessage(decline.error)}</Alert>}
      <Field label="Reason" hint="Shared with the sender.">
        <TextArea value={reason} maxLength={2000} rows={3} onChange={(e) => setReason(e.target.value)} />
      </Field>
    </Dialog>
  )
}

function Signing({ agreement }: { agreement: PortalAgreement }) {
  const queryClient = useQueryClient()
  const document_ = useQuery({ queryKey: signKeys.portalDocument, queryFn: getPortalDocument, staleTime: Infinity, retry: 1 })
  const { doc, error: pdfError } = usePdfDocument(document_.data)
  const [fields, setFields] = useState(agreement.fields)
  const [previews, setPreviews] = useState<Record<string, SignatureInput>>({})
  const [signing, setSigning] = useState<PortalField | null>(null)
  const [declining, setDeclining] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const key = useRef(idempotencyKey())
  const ordered = useMemo(() => readingOrder(fields), [fields])
  const todo = ordered.filter((f) => !isServerFilled(f.type))
  const remaining = todo.filter((f) => !fieldDone(f))
  const signer = agreement.role !== 'approver'

  useEffect(() => () => Object.values(previews).forEach((p) => p.method === 'drawn' && URL.revokeObjectURL(p.preview)), [previews])

  const replace = (next: PortalField) => setFields((all) => all.map((f) => (f.id === next.id ? next : f)))

  const save = useMutation({
    mutationFn: ({ field, value }: { field: PortalField; value: string | boolean | null }) => setFieldValue(field.id, value),
    onSuccess: replace,
    onError: (err) => setError(errorMessage(err)),
  })

  const complete = useMutation({
    mutationFn: () => completeSigning(key.current),
    onSuccess: (data) => queryClient.setQueryData(signKeys.portal, data),
    onError: (err) => setError(errorMessage(err)),
  })

  const goTo = (f: PortalField | undefined) => {
    if (!f) return
    const el = document.getElementById(`field-${f.id}`)
    el?.scrollIntoView({ block: 'center', behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' })
    el?.focus({ preventScroll: true })
  }
  const next = () => {
    const active = document.activeElement?.id?.replace(/^field-/, '')
    const at = ordered.findIndex((f) => f.id === active)
    goTo(remaining.find((f) => ordered.indexOf(f) > at) ?? remaining[0])
  }

  const onSignature = async (input: SignatureInput) => {
    if (!signing) return
    await addSignature(signing.id, input.method === 'drawn' ? { method: 'drawn', image: input.image } : input)
    setPreviews((all) => ({ ...all, [signing.id]: input }))
    replace({ ...signing, has_signature: true })
    setSigning(null)
  }

  return (
    <div className="portal-sign">
      <section className="portal-sign__head">
        <div>
          <p className="portal-card__eyebrow">
            From {agreement.sender_name} · {agreement.workspace_name}
          </p>
          <h1>{agreement.title}</h1>
        </div>
        <div className="portal-sign__progress" role="status">
          {todo.length === 0
            ? signer
              ? 'Nothing to fill in. Review the document, then finish.'
              : 'Review the document, then approve it.'
            : remaining.length === 0
              ? 'All fields done. Finish when you are ready.'
              : `${todo.length - remaining.length} of ${todo.length} fields done`}
        </div>
      </section>
      <SigningOrder agreement={agreement} collapsible />

      {error && (
        <Alert tone="error">
          {error}{' '}
          <button type="button" className="link-button" onClick={() => setError(null)}>
            Dismiss
          </button>
        </Alert>
      )}

      <div className="portal-sign__pages">
        {pdfError || document_.error ? (
          <Alert tone="error">The document could not be shown. Reload the page to try again.</Alert>
        ) : (
          agreement.pages.map((page) => (
            <PdfPage key={page.index} doc={doc} page={page} label={`Page ${page.index + 1} of ${agreement.pages.length}`}>
              {(size) =>
                ordered
                  .filter((f) => f.page_index === page.index)
                  .map((f) => (
                    <PortalFieldBox
                      key={f.id}
                      field={f}
                      style={boxStyle(f, size)}
                      preview={previews[f.id]}
                      name={agreement.recipient_name}
                      busy={save.isPending && save.variables?.field.id === f.id}
                      onSign={() => setSigning(f)}
                      onValue={(value) => save.mutate({ field: f, value })}
                    />
                  ))
              }
            </PdfPage>
          ))
        )}
      </div>

      <div className="portal-sign__actions">
        {remaining.length > 0 && (
          <Button variant="primary" icon="arrowDown" onClick={next}>
            {todo.length === remaining.length ? 'Start' : 'Next field'}
          </Button>
        )}
        {remaining.length === 0 && (
          <Button variant="primary" icon="check" loading={complete.isPending} onClick={() => complete.mutate()}>
            {signer ? 'Finish signing' : 'Approve'}
          </Button>
        )}
        <Button variant="ghost" onClick={() => setDeclining(true)}>
          Decline
        </Button>
      </div>

      <SignatureDialog
        key={signing?.id ?? 'closed'}
        open={signing !== null}
        kind={signing?.type === 'initials' ? 'initials' : 'signature'}
        name={agreement.recipient_name}
        onClose={() => setSigning(null)}
        onSave={onSignature}
      />
      <DeclineDialog open={declining} onClose={() => setDeclining(false)} />
    </div>
  )
}

function PortalFieldBox({
  field: f,
  style,
  preview,
  name,
  busy,
  onSign,
  onValue,
}: {
  field: PortalField
  style: ReturnType<typeof boxStyle>
  preview: SignatureInput | undefined
  name: string
  busy: boolean
  onSign: () => void
  onValue: (value: string | boolean | null) => void
}) {
  const [text, setText] = useState(f.value ?? '')
  const label = f.label || FIELD_LABEL[f.type] || f.type
  const done = fieldDone(f)
  const className = `field-box field-box--portal field-box--${f.type}${done ? ' field-box--done' : ''}${f.required ? ' field-box--required' : ''}`
  const id = `field-${f.id}`

  if (isServerFilled(f.type))
    return (
      <div className={className} style={style} title={`${label}: filled in when you finish`}>
        <span className="field-box__value field-box__value--auto">{f.type === 'full_name' ? name : 'Date'}</span>
      </div>
    )

  if (isSignatureType(f.type))
    return (
      <button
        type="button"
        id={id}
        className={className}
        style={style}
        onClick={onSign}
        aria-label={`${label}${f.has_signature ? ', added. Select to redo it' : ', required. Select to add it'}`}
      >
        {preview?.method === 'drawn' ? (
          <img className="field-box__signature" src={preview.preview} alt="" />
        ) : preview?.method === 'typed' ? (
          <span className="field-box__typed">{preview.text}</span>
        ) : f.has_signature ? (
          <span className="field-box__value">
            <Icon name="check" size={12} /> Added
          </span>
        ) : (
          <span className="field-box__cta">{f.type === 'initials' ? 'Initial' : 'Sign'}</span>
        )}
      </button>
    )

  if (f.type === 'checkbox')
    return (
      <label className={className} style={style} title={label}>
        <input
          type="checkbox"
          id={id}
          checked={f.value === 'true'}
          disabled={busy}
          aria-label={`${label}${f.required ? ' (required)' : ''}`}
          onChange={(e) => onValue(e.target.checked ? true : null)}
        />
      </label>
    )

  return (
    <div className={className} style={style}>
      <input
        id={id}
        className="field-box__input"
        value={text}
        maxLength={f.max_length ?? 500}
        placeholder={label}
        aria-label={`${label}${f.required ? ' (required)' : ''}`}
        aria-busy={busy || undefined}
        onChange={(e) => setText(e.target.value)}
        onBlur={() => {
          if (text.trim() !== (f.value ?? '')) onValue(text.trim() || null)
        }}
        onKeyDown={(e) => e.key === 'Enter' && e.currentTarget.blur()}
      />
    </div>
  )
}

const FINISHED = new Set(['signed', 'approved'])

/** Who has signed or approved so far and who is still to act, so each person can check the
 * steps before theirs. Names and progress only: other recipients' emails are never shown. */
function SigningOrder({ agreement, collapsible = false }: { agreement: PortalAgreement; collapsible?: boolean }) {
  const people = [...agreement.participants].sort((a, b) => a.order - b.order)
  const others = people.filter((p) => !p.is_you)
  if (others.length === 0) return null
  const done = others.filter((p) => FINISHED.has(p.status)).length
  const sequential = new Set(people.map((p) => p.order)).size > 1
  const summary = `${done} of ${others.length} ${others.length === 1 ? 'other recipient has' : 'other recipients have'} finished`
  const state = (p: PortalAgreement['participants'][number]): { label: string; tone: 'success' | 'danger' | 'accent' | 'neutral' } => {
    if (p.status === 'signed') return { label: 'Signed', tone: 'success' }
    if (p.status === 'approved') return { label: 'Approved', tone: 'success' }
    if (p.status === 'declined') return { label: 'Declined', tone: 'danger' }
    if (p.is_you && agreement.your_turn) return { label: 'Your turn', tone: 'accent' }
    return { label: 'Not yet', tone: 'neutral' }
  }
  const list = (
    <ol className="portal-people" aria-label={sequential ? 'Signing order' : 'Recipients'}>
      {people.map((p, i) => {
        const s = state(p)
        return (
          <li key={`${p.order}-${i}`}>
            <span className="portal-people__who">
              {sequential && (
                <span className="portal-people__step" aria-hidden="true">
                  {p.order}
                </span>
              )}
              <span>
                <strong>
                  {p.name}
                  {p.is_you && ' (you)'}
                </strong>
                <span className="table__sub">{p.role === 'approver' ? 'Approves' : 'Signs'}</span>
              </span>
            </span>
            <span className="portal-people__state">
              <Badge tone={s.tone}>{s.label}</Badge>
              {p.finished_at && <span className="table__sub">{formatDateTime(p.finished_at)}</span>}
            </span>
          </li>
        )
      })}
    </ol>
  )
  if (collapsible)
    return (
      <details className="portal-order">
        <summary>
          <Icon name="users" size={16} /> {summary}
          <Icon name="chevronDown" size={16} className="portal-order__caret" />
        </summary>
        {list}
      </details>
    )
  return (
    <section className="portal-order" aria-label="Progress">
      <h2 className="section-title">{sequential ? 'Signing order' : 'Recipients'}</h2>
      <p className="field__hint">{summary}.</p>
      {list}
    </section>
  )
}

function Finished({ agreement }: { agreement: PortalAgreement }) {
  const [left, setLeft] = useState(false)
  const download = useMutation({ mutationFn: portalDownloadUrl, onSuccess: (url) => window.location.assign(url) })
  const approver = agreement.recipient_status === 'approved'
  const waiting = agreement.participants.filter((p) => !p.is_you && !['signed', 'approved'].includes(p.status))
  return (
    <Message icon="check" title={approver ? 'You approved this document' : 'You signed this document'}>
      <p className="portal-card__eyebrow">{agreement.title}</p>
      {agreement.can_download ? (
        <>
          <p>Everyone has finished. Download the signed PDF and its certificate for your records.</p>
          {download.error && <Alert tone="error">{errorMessage(download.error)}</Alert>}
          <div className="portal-card__actions">
            <Button variant="primary" icon="download" loading={download.isPending && download.variables === 'final'} onClick={() => download.mutate('final')}>
              Signed PDF
            </Button>
            <Button icon="download" loading={download.isPending && download.variables === 'certificate'} onClick={() => download.mutate('certificate')}>
              Certificate
            </Button>
          </div>
        </>
      ) : (
        <p>
          {waiting.length
            ? `Waiting for ${waiting.map((p) => p.name).join(', ')}. You'll get an email with the signed copy when everyone has finished.`
            : "The signed copy is being prepared. You'll get an email when it's ready."}
        </p>
      )}
      <SigningOrder agreement={agreement} />
      {left ? (
        <p className="field__hint" role="status">
          You've left the signing page. You can close this tab.
        </p>
      ) : (
        <Button variant="ghost" onClick={() => void leavePortal().finally(() => setLeft(true))}>
          Leave
        </Button>
      )}
    </Message>
  )
}
