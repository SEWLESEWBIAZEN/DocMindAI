import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { Alert, useToast } from '../../components/ui'
import { apiClient } from '../../lib/api/client'
import { errorMessage } from '../../lib/api/errors'
import type { Schemas } from '../../lib/api/types'
import { useWorkspace } from '../../lib/workspace/WorkspaceContext'

type WebSearchSettings = Schemas['WebSearchSettingsResponse']

export const webSearchKey = (ws: string) => ['ws', ws, 'web-search'] as const

/** Workspace toggle: allow Ask to use the public web when documents lack an answer. */
export function WorkspaceWebSearchPolicy() {
  const { workspace, can } = useWorkspace()
  const queryClient = useQueryClient()
  const toast = useToast()
  const settings = useQuery({
    queryKey: webSearchKey(workspace.id),
    queryFn: async () =>
      (await apiClient.get<WebSearchSettings>(`/workspaces/${workspace.id}/web-search`)).data,
  })
  const save = useMutation({
    mutationFn: async (enabled: boolean) =>
      (await apiClient.put<WebSearchSettings>(`/workspaces/${workspace.id}/web-search`, { enabled }))
        .data,
    onSuccess: (data) => {
      queryClient.setQueryData(webSearchKey(workspace.id), data)
      toast.success(data.enabled ? 'Web search enabled for Ask.' : 'Web search disabled for Ask.')
    },
    onError: (err) => toast.error(errorMessage(err)),
  })

  if (!settings.data) return null
  const editable = can('workspace.update')
  const enabled = settings.data.enabled

  return (
    <section className="panel" aria-labelledby="web-search-heading">
      <header className="panel__header">
        <div>
          <h2 id="web-search-heading">AI web search</h2>
          <p className="panel__description">
            When Ask cannot answer from {workspace.name}&apos;s documents, allow it to search the public web
            and cite those pages.
          </p>
        </div>
      </header>
      <div className="panel__body stack">
        <label className="checkbox">
          <input
            type="checkbox"
            checked={enabled}
            disabled={!editable || save.isPending}
            onChange={(e) => save.mutate(e.target.checked)}
          />
          <span>
            <strong>Allow public web search when documents lack an answer</strong>
            <span className="field__hint" style={{ display: 'block' }}>
              Off by default. Answers from the web are labeled and cite public URLs, not workspace
              documents.
            </span>
          </span>
        </label>
        {enabled && !settings.data.provider_configured && (
          <Alert tone="info">
            Web search isn&apos;t configured on this server yet, so Ask will keep answering from
            documents only.
          </Alert>
        )}
        {!editable && <p className="field__hint">Only admins can change this.</p>}
      </div>
    </section>
  )
}
