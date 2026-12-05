import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactElement } from 'react'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ConfirmProvider, ToastProvider } from '../../components/ui'
import type { Role, Workspace } from '../../lib/api/types'
import { WorkspaceProvider } from '../../lib/workspace/WorkspaceContext'
import * as api from './api'
import { MemoryPage } from './MemoryPage'
import { SuggestionCards, THANKS_FOR_CORRECTING } from './SuggestionCards'

vi.mock('./api', async (original) => {
  const actual = await original<typeof import('./api')>()
  return {
    ...actual,
    listSuggestions: vi.fn(),
    rememberSuggestion: vi.fn(),
    dismissSuggestion: vi.fn(),
    requestReview: vi.fn(),
    sendCorrection: vi.fn(),
    listMemories: vi.fn(),
    listKnowledge: vi.fn(),
    forgetMemory: vi.fn(),
    memoryHistory: vi.fn(),
    reviewQueue: vi.fn(),
    sentForReview: vi.fn(),
    getActivity: vi.fn(),
    listFeedback: vi.fn(),
  }
})
const m = vi.mocked(api)

function workspace(role: Role): Workspace {
  return { id: 'ws-1', name: 'Acme', kind: 'organization', role, is_default: false } as unknown as Workspace
}

function renderAs(
  role: Role,
  ui: ReactElement,
  path = '/w/ws-1/chat/c-1',
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } }),
) {
  const ws = workspace(role)
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <ToastProvider>
          <ConfirmProvider>
            <WorkspaceProvider workspace={ws} workspaces={[ws]}>
              {ui}
            </WorkspaceProvider>
          </ConfirmProvider>
        </ToastProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

function suggestion(over: Partial<api.Suggestion> = {}): api.Suggestion {
  return {
    id: 's-1',
    scope: 'personal',
    category: 'communication_preference',
    content: 'The user prefers concise answers.',
    display_text: 'You prefer concise answers.',
    status: 'pending_confirmation',
    confidence: 0.8,
    updates_memory_id: null,
    updates_display_text: null,
    review_requested_at: null,
    can_approve: false,
    proposed_by_you: true,
    details: {},
    source: { conversation_id: 'c-1', conversation_title: 'Chat', message_id: 'm-1', unavailable: false },
    created_at: '2026-12-01T10:00:00Z',
    expires_at: '2026-12-31T10:00:00Z',
    ...over,
  }
}

function memory(over: Partial<api.Memory> = {}): api.Memory {
  return {
    id: 'mem-1',
    scope: 'personal',
    category: 'communication_preference',
    content: 'The user prefers concise answers.',
    display_text: 'You prefer concise answers.',
    status: 'active',
    visibility: 'owner',
    authority_level: null,
    version: 1,
    approved: false,
    approved_at: null,
    approved_by_you: false,
    expires_at: null,
    use_count: 3,
    last_used_at: null,
    can_forget: true,
    source: { conversation_id: 'c-1', conversation_title: 'Planning', message_id: 'm-1', unavailable: false },
    created_at: '2026-12-01T10:00:00Z',
    updated_at: '2026-12-01T10:00:00Z',
    ...over,
  }
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('SuggestionCards', () => {
  it('offers a personal memory and confirms only after it is saved', async () => {
    m.listSuggestions.mockResolvedValue([suggestion()])
    let resolve: (value: api.Memory) => void = () => {}
    m.rememberSuggestion.mockReturnValue(new Promise((r) => (resolve = r)))
    renderAs('member', <SuggestionCards conversationId="c-1" />)

    expect(await screen.findByText('Something worth remembering')).toBeInTheDocument()
    expect(screen.getByText('You prefer concise answers.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /edit/i })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Remember this' }))
    expect(m.rememberSuggestion).toHaveBeenCalledWith('ws-1', 's-1')
    expect(screen.queryByText(/I'll remember that/)).not.toBeInTheDocument()
    resolve(memory())
    expect(await screen.findByText(/Got it. I'll remember that./)).toBeInTheDocument()
  })

  it('"Not now" dismisses', async () => {
    m.listSuggestions.mockResolvedValue([suggestion()])
    m.dismissSuggestion.mockResolvedValue(suggestion({ status: 'dismissed' }))
    renderAs('member', <SuggestionCards conversationId="c-1" />)
    await userEvent.click(await screen.findByRole('button', { name: 'Not now' }))
    expect(m.dismissSuggestion).toHaveBeenCalledWith('ws-1', 's-1')
    expect(await screen.findByText(/won't remember that/)).toBeInTheDocument()
  })

  it('asks before updating what is remembered', async () => {
    m.listSuggestions.mockResolvedValue([
      suggestion({
        display_text: 'You prefer detailed answers.',
        updates_memory_id: 'mem-1',
        updates_display_text: 'You prefer concise answers.',
      }),
    ])
    m.dismissSuggestion.mockResolvedValue(suggestion({ status: 'rejected' }))
    renderAs('member', <SuggestionCards conversationId="c-1" />)
    expect(await screen.findByText('You prefer concise answers.')).toBeInTheDocument()
    expect(screen.getByText('Would you like me to update what I remember?')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Update what you remember' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Not now' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Keep the existing memory' }))
    expect(m.dismissSuggestion).toHaveBeenCalledWith('ws-1', 's-1', true)
  })

  it('members send workspace knowledge to an administrator instead of saving it', async () => {
    m.listSuggestions.mockResolvedValue([
      suggestion({ scope: 'workspace', category: 'process_definition', display_text: 'Your process needs two approvals.' }),
    ])
    m.requestReview.mockResolvedValue(suggestion({ scope: 'workspace' }))
    renderAs('member', <SuggestionCards conversationId="c-1" />)
    expect(await screen.findByText('Something useful for this workspace')).toBeInTheDocument()
    expect(screen.getByText('This can be saved as a suggestion for your workspace administrator.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Remember for this workspace' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Suggest to an administrator' }))
    expect(m.requestReview).toHaveBeenCalledWith('ws-1', 's-1')
    expect(m.rememberSuggestion).not.toHaveBeenCalled()
  })

  it('approvers can remember for the workspace', async () => {
    m.listSuggestions.mockResolvedValue([suggestion({ scope: 'workspace', can_approve: true })])
    m.rememberSuggestion.mockResolvedValue(memory({ scope: 'workspace' }))
    renderAs('admin', <SuggestionCards conversationId="c-1" />)
    await userEvent.click(await screen.findByRole('button', { name: 'Remember for this workspace' }))
    expect(m.rememberSuggestion).toHaveBeenCalledWith('ws-1', 's-1')
  })

  it('thanks for a correction only after it was recorded, and not when it failed', async () => {
    m.listSuggestions.mockResolvedValue([
      suggestion({ scope: 'feedback', category: 'entity_extraction_failure', details: { expected_facts: ['Anthropic'] } }),
    ])
    m.sendCorrection.mockRejectedValueOnce(new Error('Network down'))
    renderAs('member', <SuggestionCards conversationId="c-1" />)
    expect(await screen.findByText(/should have included “Anthropic”/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Send correction' }))
    await waitFor(() => expect(m.sendCorrection).toHaveBeenCalledTimes(1))
    expect(screen.queryByText(THANKS_FOR_CORRECTING)).not.toBeInTheDocument()

    m.sendCorrection.mockResolvedValueOnce({} as api.Feedback)
    await userEvent.click(screen.getByRole('button', { name: 'Send correction' }))
    expect(await screen.findByText(THANKS_FOR_CORRECTING)).toBeInTheDocument()
  })

  it('asks again after each answer, even when it asked a moment ago', async () => {
    // Opening the conversation found nothing; then a message is sent and answered quickly.
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    client.setQueryData(api.memoryKeys.suggestions('ws-1', 'c-1'), [])
    m.listSuggestions.mockResolvedValue([suggestion()])
    renderAs('member', <SuggestionCards conversationId="c-1" />, undefined, client)
    expect(await screen.findByRole('button', { name: 'Remember this' })).toBeInTheDocument()
  })

  it('shows nothing when there is nothing to offer', async () => {
    m.listSuggestions.mockResolvedValue([])
    renderAs('member', <SuggestionCards conversationId="c-1" />)
    await waitFor(() => expect(m.listSuggestions).toHaveBeenCalled())
    expect(screen.queryByLabelText('Things to remember')).not.toBeInTheDocument()
  })
})

describe('MemoryPage', () => {
  it('lists personal memories read-only, with history and forget', async () => {
    m.listMemories.mockResolvedValue([memory()])
    m.forgetMemory.mockResolvedValue()
    renderAs('member', <MemoryPage />, '/w/ws-1/memory')
    for (const tab of ['Personal memories', 'Workspace knowledge', 'Pending suggestions', 'Learning activity']) {
      expect(screen.getByRole('link', { name: tab })).toBeInTheDocument()
    }
    expect(await screen.findByText('You prefer concise answers.')).toBeInTheDocument()
    expect(screen.getByText(/Administrators can't see them/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /edit/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('textbox', { name: /memory text/i })).not.toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Forget' }))
    const dialog = await screen.findByRole('dialog')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Forget' }))
    await waitFor(() => expect(m.forgetMemory).toHaveBeenCalledWith('ws-1', 'mem-1'))
  })

  it('hides forget on workspace knowledge the member cannot remove', async () => {
    m.listKnowledge.mockResolvedValue([
      memory({
        scope: 'workspace',
        visibility: 'workspace',
        authority_level: 'official_policy',
        approved: true,
        approved_at: '2026-12-01T10:00:00Z',
        can_forget: false,
        display_text: 'Your process needs two approvals.',
      }),
    ])
    renderAs('member', <MemoryPage />, '/w/ws-1/memory?tab=workspace')
    expect(await screen.findByText('Your process needs two approvals.')).toBeInTheDocument()
    expect(screen.getByText('Official policy')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Forget' })).not.toBeInTheDocument()
    expect(screen.getByText(/Only administrators can add or remove them/)).toBeInTheDocument()
  })

  it('shows the review queue only to approvers', async () => {
    m.listSuggestions.mockResolvedValue([])
    m.sentForReview.mockResolvedValue([])
    m.reviewQueue.mockResolvedValue([suggestion({ scope: 'workspace', can_approve: true, display_text: 'Your process needs receipts.' })])
    const member = renderAs('member', <MemoryPage />, '/w/ws-1/memory?tab=pending')
    expect(await screen.findByText(/Nothing waiting/)).toBeInTheDocument()
    expect(screen.queryByText('Suggested for this workspace')).not.toBeInTheDocument()
    expect(m.reviewQueue).not.toHaveBeenCalled()
    member.unmount()

    renderAs('admin', <MemoryPage />, '/w/ws-1/memory?tab=pending')
    expect(await screen.findByText('Your process needs receipts.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Remember for this workspace' })).toBeInTheDocument()
  })
})
