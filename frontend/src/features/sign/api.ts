/** DocuMind Sign: the sender's API (workspace) and the recipient's portal API (/sign). ADR 0041. */
import { apiClient } from '../../lib/api/client'
import type { Schemas } from '../../lib/api/types'

export type Agreement = Schemas['AgreementDetailResponse']
export type AgreementSummary = Schemas['AgreementSummaryResponse']
export type AgreementPage = Schemas['AgreementPageResponse']
export type AgreementEvent = Schemas['AgreementEventResponse']
export type Recipient = Schemas['RecipientResponse']
export type SignField = Schemas['FieldResponse']
export type SnapshotPage = Schemas['SnapshotPageResponse']
export type Verification = Schemas['VerificationResponse']
export type FieldInput = Schemas['FieldRequest']
export type RecipientInput = Schemas['RecipientRequest']
export type PortalAgreement = Schemas['PortalAgreementResponse']
export type PortalField = Schemas['PortalFieldResponse']
export type FieldType = FieldInput['type']
export type Routing = NonNullable<Schemas['CreateAgreementRequest']['routing']>

export const TABS = [
  { id: 'all', label: 'All' },
  { id: 'waiting_for_me', label: 'Waiting for me' },
  { id: 'waiting_for_others', label: 'Waiting for others' },
  { id: 'drafts', label: 'Drafts' },
  { id: 'completed', label: 'Completed' },
  { id: 'declined', label: 'Declined' },
  { id: 'voided', label: 'Cancelled' },
  { id: 'expired', label: 'Expired' },
] as const
export type Tab = (typeof TABS)[number]['id']

export interface AgreementFilters {
  tab: Tab
  q?: string
  sort?: 'updated' | 'created' | 'title'
  offset?: number
  limit?: number
}

export const signKeys = {
  all: (ws: string) => ['ws', ws, 'agreements'] as const,
  list: (ws: string, f: AgreementFilters) => ['ws', ws, 'agreements', 'list', f] as const,
  detail: (ws: string, id: string) => ['ws', ws, 'agreements', 'detail', id] as const,
  events: (ws: string, id: string) => ['ws', ws, 'agreements', 'events', id] as const,
  snapshot: (ws: string, id: string) => ['ws', ws, 'agreements', 'snapshot', id] as const,
  portal: ['sign', 'agreement'] as const,
  portalDocument: ['sign', 'document'] as const,
}

const base = (ws: string) => `/workspaces/${ws}/agreements`

export async function listAgreements(ws: string, f: AgreementFilters): Promise<AgreementPage> {
  const { data } = await apiClient.get<AgreementPage>(base(ws), {
    params: { tab: f.tab, q: f.q || undefined, sort: f.sort ?? 'updated', offset: f.offset ?? 0, limit: f.limit ?? 25 },
  })
  return data
}

export async function getAgreement(ws: string, id: string): Promise<Agreement> {
  return (await apiClient.get<Agreement>(`${base(ws)}/${id}`)).data
}

export async function createAgreement(ws: string, body: Schemas['CreateAgreementRequest']): Promise<Agreement> {
  return (await apiClient.post<Agreement>(base(ws), body)).data
}

export async function updateAgreement(ws: string, id: string, body: Schemas['UpdateAgreementRequest']): Promise<Agreement> {
  return (await apiClient.patch<Agreement>(`${base(ws)}/${id}`, body)).data
}

export async function deleteAgreement(ws: string, id: string): Promise<void> {
  await apiClient.delete(`${base(ws)}/${id}`)
}

export async function setRecipients(ws: string, id: string, lockVersion: number, recipients: RecipientInput[]): Promise<Agreement> {
  const { data } = await apiClient.put<Agreement>(`${base(ws)}/${id}/recipients`, { lock_version: lockVersion, recipients })
  return data
}

export async function setFields(ws: string, id: string, lockVersion: number, fields: FieldInput[]): Promise<Agreement> {
  const { data } = await apiClient.put<Agreement>(`${base(ws)}/${id}/fields`, { lock_version: lockVersion, fields })
  return data
}

export async function getSnapshot(ws: string, id: string): Promise<ArrayBuffer> {
  const { data } = await apiClient.get<ArrayBuffer>(`${base(ws)}/${id}/snapshot`, { responseType: 'arraybuffer', timeout: 120_000 })
  return data
}

export async function sendAgreement(ws: string, id: string, idempotencyKey: string): Promise<Agreement> {
  const { data } = await apiClient.post<Agreement>(`${base(ws)}/${id}/send`, null, { headers: { 'Idempotency-Key': idempotencyKey } })
  return data
}

export async function voidAgreement(ws: string, id: string, reason: string): Promise<Agreement> {
  return (await apiClient.post<Agreement>(`${base(ws)}/${id}/void`, { reason })).data
}

export async function resendInvitation(ws: string, id: string, recipientId: string): Promise<void> {
  await apiClient.post(`${base(ws)}/${id}/recipients/${recipientId}/resend`)
}

export async function listEvents(ws: string, id: string): Promise<AgreementEvent[]> {
  return (await apiClient.get<AgreementEvent[]>(`${base(ws)}/${id}/events`)).data
}

export async function verifyAgreement(ws: string, id: string): Promise<Verification> {
  return (await apiClient.post<Verification>(`${base(ws)}/${id}/verify`)).data
}

export async function retryFinalize(ws: string, id: string): Promise<Agreement> {
  return (await apiClient.post<Agreement>(`${base(ws)}/${id}/finalize`)).data
}

export async function fileUrl(ws: string, id: string, kind: 'final' | 'certificate'): Promise<string> {
  return (await apiClient.get<{ url: string }>(`${base(ws)}/${id}/files/${kind}`)).data.url
}

/** C3: open a portal session for the signed-in recipient (sets the portal cookie). */
export async function startInAppSigning(ws: string, id: string, elevatedToken?: string): Promise<void> {
  const headers = elevatedToken ? { Authorization: `Bearer ${elevatedToken}` } : undefined
  await apiClient.post(`${base(ws)}/${id}/signing-session`, null, { headers })
}

// --------------------------------------------------------------------------- portal (public)

const portal = { skipAuth: true } as const

export async function exchangeLink(token: string): Promise<void> {
  await apiClient.post('/sign/session', { token }, portal)
}

export async function leavePortal(): Promise<void> {
  await apiClient.delete('/sign/session', portal)
}

export async function getPortalAgreement(): Promise<PortalAgreement> {
  return (await apiClient.get<PortalAgreement>('/sign/agreement', portal)).data
}

export async function getPortalDocument(): Promise<ArrayBuffer> {
  const { data } = await apiClient.get<ArrayBuffer>('/sign/agreement/document', { ...portal, responseType: 'arraybuffer', timeout: 120_000 })
  return data
}

export async function acceptConsent(): Promise<PortalAgreement> {
  return (await apiClient.post<PortalAgreement>('/sign/consent', null, portal)).data
}

export async function setFieldValue(fieldId: string, value: string | boolean | null): Promise<PortalField> {
  return (await apiClient.put<PortalField>(`/sign/fields/${fieldId}`, { value }, portal)).data
}

export async function addSignature(
  fieldId: string,
  signature: { method: 'drawn'; image: Blob } | { method: 'typed'; text: string },
): Promise<void> {
  const form = new FormData()
  form.set('field_id', fieldId)
  form.set('method', signature.method)
  if (signature.method === 'drawn') form.set('image', signature.image, 'signature.png')
  else form.set('text', signature.text)
  await apiClient.post('/sign/signature', form, portal)
}

export async function completeSigning(idempotencyKey: string): Promise<PortalAgreement> {
  const { data } = await apiClient.post<PortalAgreement>('/sign/complete', null, {
    ...portal,
    headers: { 'Idempotency-Key': idempotencyKey },
  })
  return data
}

export async function declineSigning(reason: string): Promise<PortalAgreement> {
  return (await apiClient.post<PortalAgreement>('/sign/decline', { reason }, portal)).data
}

export async function portalDownloadUrl(kind: 'final' | 'certificate'): Promise<string> {
  return (await apiClient.get<{ url: string }>('/sign/download', { ...portal, params: { kind } })).data.url
}

// --------------------------------------------------------------------------- labels

type Tone = 'neutral' | 'accent' | 'success' | 'warning' | 'danger'

export const AGREEMENT_STATUS: Record<string, { label: string; tone: Tone }> = {
  draft: { label: 'Draft', tone: 'neutral' },
  sent: { label: 'Out for signature', tone: 'accent' },
  partially_signed: { label: 'Partly signed', tone: 'accent' },
  finalizing: { label: 'Completing…', tone: 'accent' },
  completed: { label: 'Completed', tone: 'success' },
  declined: { label: 'Declined', tone: 'danger' },
  voided: { label: 'Cancelled', tone: 'warning' },
  expired: { label: 'Expired', tone: 'warning' },
  finalization_failed: { label: 'Needs attention', tone: 'danger' },
}

export const RECIPIENT_STATUS: Record<string, { label: string; tone: Tone }> = {
  pending: { label: 'Not yet sent', tone: 'neutral' },
  invited: { label: 'Invited', tone: 'accent' },
  viewed: { label: 'Opened', tone: 'accent' },
  consented: { label: 'Signing', tone: 'accent' },
  signed: { label: 'Signed', tone: 'success' },
  approved: { label: 'Approved', tone: 'success' },
  declined: { label: 'Declined', tone: 'danger' },
  cancelled: { label: 'Cancelled', tone: 'neutral' },
  expired: { label: 'Expired', tone: 'neutral' },
}

export const FIELD_TYPES: { type: FieldType; label: string; width: number; height: number }[] = [
  { type: 'signature', label: 'Signature', width: 180, height: 48 },
  { type: 'initials', label: 'Initials', width: 64, height: 40 },
  { type: 'full_name', label: 'Full name', width: 180, height: 22 },
  { type: 'date_signed', label: 'Date signed', width: 110, height: 22 },
  { type: 'text', label: 'Text', width: 180, height: 22 },
  { type: 'company', label: 'Company', width: 180, height: 22 },
  { type: 'checkbox', label: 'Checkbox', width: 18, height: 18 },
]

export const FIELD_LABEL: Record<string, string> = Object.fromEntries(FIELD_TYPES.map((f) => [f.type, f.label]))

export const EVENT_LABEL: Record<string, string> = {
  'agreement.created': 'Draft created',
  'snapshot.created': 'Document snapshot taken',
  'agreement.sent': 'Sent for signature',
  'recipient.invited': 'Invitation queued',
  'notification.submitted': 'Email handed to the mail server',
  'notification.failed': 'Email could not be sent',
  'invitation.resent': 'Invitation sent again',
  'recipient.viewed': 'Opened the document',
  'recipient.consented': 'Agreed to sign electronically',
  'signature.added': 'Added a signature',
  'signature.replaced': 'Replaced a signature',
  'recipient.signed': 'Signed',
  'recipient.approved': 'Approved',
  'recipient.declined': 'Declined',
  'agreement.voided': 'Cancelled',
  'agreement.expired': 'Expired',
  'agreement.all_completed': 'Everyone has finished',
  'agreement.completed': 'Completed: signed PDF and certificate created',
  'finalization.failed': 'Completing failed',
  'finalization.requeued': 'Completing retried',
  'file.downloaded': 'Downloaded a file',
  'verification.run': 'Integrity check run',
}

/** A random key so a retried send or complete is recognised by the server. */
export function idempotencyKey(): string {
  return crypto.randomUUID()
}
