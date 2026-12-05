import { apiClient } from '../../lib/api/client'
import type { Schemas } from '../../lib/api/types'

/** What the assistant remembers (ADR 0043). Memories are never edited: they are kept
 * as offered, updated only from a newer confirmed statement, and can be forgotten. */
export type Suggestion = Schemas['SuggestionResponse']
export type Memory = Schemas['MemoryResponse']
export type Revision = Schemas['RevisionResponse']
export type Feedback = Schemas['FeedbackResponse']
export type FeedbackPage = Schemas['FeedbackPageResponse']
export type Regression = Schemas['RegressionResponse']
export type Activity = Schemas['ActivityResponse']
export type FeedbackStatus = Schemas['ReviewFeedbackRequest']['status']
export type Authority = NonNullable<Schemas['RememberRequest']['authority_level']>

export const memoryKeys = {
  all: (ws: string) => ['ws', ws, 'memory'] as const,
  suggestions: (ws: string, conversationId?: string) =>
    ['ws', ws, 'memory', 'suggestions', conversationId ?? 'all'] as const,
  memories: (ws: string, q: string) => ['ws', ws, 'memory', 'personal', q] as const,
  knowledge: (ws: string, q: string) => ['ws', ws, 'memory', 'knowledge', q] as const,
  history: (ws: string, id: string) => ['ws', ws, 'memory', 'history', id] as const,
  reviewQueue: (ws: string) => ['ws', ws, 'memory', 'review-queue'] as const,
  sentForReview: (ws: string) => ['ws', ws, 'memory', 'sent-for-review'] as const,
  activity: (ws: string) => ['ws', ws, 'memory', 'activity'] as const,
  feedback: (ws: string, status: string) => ['ws', ws, 'memory', 'feedback', status] as const,
}

const w = (ws: string) => `/workspaces/${ws}`

export async function listSuggestions(ws: string, conversationId?: string): Promise<Suggestion[]> {
  const { data } = await apiClient.get<Suggestion[]>(`${w(ws)}/memory/suggestions`, {
    params: { conversation_id: conversationId },
  })
  return data
}

export async function rememberSuggestion(
  ws: string,
  id: string,
  body: { authority_level?: Authority; visibility?: 'workspace' | 'admins' } = {},
): Promise<Memory> {
  return (await apiClient.post<Memory>(`${w(ws)}/memory/suggestions/${id}/remember`, body)).data
}

export async function dismissSuggestion(ws: string, id: string, keepExisting = false): Promise<Suggestion> {
  return (
    await apiClient.post<Suggestion>(`${w(ws)}/memory/suggestions/${id}/dismiss`, { keep_existing: keepExisting })
  ).data
}

export async function requestReview(ws: string, id: string): Promise<Suggestion> {
  return (await apiClient.post<Suggestion>(`${w(ws)}/memory/suggestions/${id}/request-review`)).data
}

export async function sendCorrection(ws: string, id: string): Promise<Feedback> {
  return (await apiClient.post<Feedback>(`${w(ws)}/memory/suggestions/${id}/send-correction`)).data
}

export async function reviewQueue(ws: string): Promise<Suggestion[]> {
  return (await apiClient.get<Suggestion[]>(`${w(ws)}/memory/review-queue`)).data
}

export async function sentForReview(ws: string): Promise<Suggestion[]> {
  return (await apiClient.get<Suggestion[]>(`${w(ws)}/memory/sent-for-review`)).data
}

export async function listMemories(ws: string, q = ''): Promise<Memory[]> {
  return (await apiClient.get<Memory[]>(`${w(ws)}/memories`, { params: { q: q || undefined } })).data
}

export async function listKnowledge(ws: string, q = ''): Promise<Memory[]> {
  return (await apiClient.get<Memory[]>(`${w(ws)}/knowledge`, { params: { q: q || undefined } })).data
}

export async function memoryHistory(ws: string, id: string): Promise<Revision[]> {
  return (await apiClient.get<Revision[]>(`${w(ws)}/memories/${id}/history`)).data
}

export async function forgetMemory(ws: string, id: string): Promise<void> {
  await apiClient.delete(`${w(ws)}/memories/${id}`)
}

export async function getActivity(ws: string): Promise<Activity> {
  return (await apiClient.get<Activity>(`${w(ws)}/memory/activity`)).data
}

export async function listFeedback(ws: string, status?: FeedbackStatus): Promise<FeedbackPage> {
  return (
    await apiClient.get<FeedbackPage>(`${w(ws)}/learning/feedback`, { params: { status, limit: 100 } })
  ).data
}

export async function reviewFeedback(
  ws: string,
  id: string,
  body: { status: FeedbackStatus; note?: string },
): Promise<Feedback> {
  return (await apiClient.post<Feedback>(`${w(ws)}/learning/feedback/${id}/review`, body)).data
}

export async function proposeRegression(ws: string, id: string): Promise<Regression> {
  return (await apiClient.post<Regression>(`${w(ws)}/learning/feedback/${id}/regressions`)).data
}

export async function decideRegression(ws: string, id: string, approve: boolean): Promise<Regression> {
  const action = approve ? 'approve' : 'reject'
  return (await apiClient.post<Regression>(`${w(ws)}/learning/regressions/${id}/${action}`)).data
}

export async function runRegression(ws: string, id: string): Promise<Regression> {
  return (await apiClient.post<Regression>(`${w(ws)}/learning/regressions/${id}/run`)).data
}

/** Plain-language names for what kind of thing is remembered. */
export const CATEGORY_LABELS: Record<string, string> = {
  user_profile: 'About you',
  user_preference: 'Preference',
  communication_preference: 'How you like answers',
  career_goal: 'Career goal',
  technical_context: 'Your tools and technologies',
  active_project_context: 'Current project',
  professional_context: 'Your role',
  workflow_preference: 'How you work',
  business_rule: 'Business rule',
  organization_policy: 'Policy',
  process_definition: 'Process',
  approved_decision: 'Decision',
  terminology: 'Terminology',
  operational_preference: 'How the workspace works',
}

export const AUTHORITY_LABELS: Record<Authority, string> = {
  observed_practice: 'Common practice',
  approved_rule: 'Approved rule',
  official_policy: 'Official policy',
  approved_decision: 'Approved decision',
}

export const FAILURE_LABELS: Record<string, string> = {
  retrieval_failure: 'Missed information in the documents',
  citation_failure: 'Wrong or missing source',
  entity_extraction_failure: 'Missed a name, amount or date',
  summarization_failure: 'Summary was wrong or incomplete',
  comparison_failure: 'Comparison was wrong',
  document_classification_failure: 'Misread the kind of document',
  routing_failure: 'Answered a different question',
  context_assembly_failure: 'Used the wrong parts of the documents',
  personalization_failure: "Didn't follow your preferences",
  security_failure: "Showed something it shouldn't have",
  other: 'Something else',
}

export const FEEDBACK_STATUS_LABELS: Record<FeedbackStatus, string> = {
  new: 'New',
  triaged: 'Looked at',
  regression_proposed: 'Check proposed',
  resolved: 'Resolved',
  rejected: 'Not a problem',
  duplicate: 'Duplicate',
}
