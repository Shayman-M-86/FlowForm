import { EventStreamContentType, fetchEventSource } from '@microsoft/fetch-event-source'
import { useEffect, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { apiClient } from '@/api/client'
import type { components } from '@/api/generated/schema'

type Result = components['schemas']['SubmissionResponse']
type LiveEvent =
  | { type: 'ready' | 'refresh' | 'started' | 'deleted' | 'denied' }
  | { type: 'initial'; response: Result }
  | { type: 'snapshot'; revision: string; answers: components['schemas']['SubmissionSnapshot']['answers'] }
  | { type: 'completed'; revision?: string; completed_at?: string }

export function mergeResponse(current: Result | undefined, incoming: Result) {
  if (!current) return incoming
  const newer = BigInt(current.revision ?? 0) > BigInt(incoming.revision ?? 0)
  const session = current.session.status === 'completed' ? current.session : incoming.session
  return { ...(newer ? current : incoming), session }
}

export function useLiveResults(projectId: number, surveyId: number, live: boolean, sessionId?: string) {
  const client = useQueryClient()
  const [state, setState] = useState<'connecting' | 'connected' | 'retrying' | 'unavailable'>('connecting')
  useEffect(() => {
    if (!live || !projectId || !surveyId) return
    const controller = new AbortController()
    const signal = controller.signal
    const list = ['submissions', projectId, surveyId]
    const detail = ['response', projectId, surveyId, sessionId]
    let refresh: ReturnType<typeof setTimeout> | undefined
    let delay = 1000
    function refreshList() {
      if (refresh) return
      refresh = setTimeout(() => {
        refresh = undefined
        void client.invalidateQueries({ queryKey: list })
      }, 150)
    }
    function stop() {
      controller.abort()
      setState('unavailable')
      if (sessionId) void client.resetQueries({ queryKey: detail })
    }
    function accept(event: LiveEvent) {
      if (signal.aborted) return
      if (event.type === 'denied' || (sessionId && event.type === 'deleted')) return stop()
      delay = 1000
      setState('connected')
      if (!sessionId) return refreshList()
      if (event.type === 'initial') {
        client.setQueryData<Result>(detail, old => mergeResponse(old, event.response))
      } else if (event.type === 'snapshot') {
        client.setQueryData<Result>(detail, old => old && mergeResponse(old, {
          session: old.session, revision: event.revision, snapshot: { answers: event.answers },
        }))
      } else if (event.type === 'completed' && event.completed_at) {
        const old = client.getQueryData<Result>(detail)
        if (old && old.revision === event.revision) {
          client.setQueryData(detail, { ...old, session: { ...old.session, status: 'completed', completed_at: event.completed_at, completion_revision: event.revision } })
        } else void client.invalidateQueries({ queryKey: detail })
      } else if (event.type === 'refresh') void client.invalidateQueries({ queryKey: detail })
    }
    const path = '/api/v1/projects/{project_id}/surveys/{survey_id}/submissions/live'
    queueMicrotask(() => { if (!signal.aborted) setState('connecting') })
    void fetchEventSource(path, {
      signal,
      openWhenHidden: true,
      fetch: async (_, init) => (await apiClient.GET(path, {
        params: { path: { project_id: projectId, survey_id: surveyId }, query: { session_id: sessionId } },
        parseAs: 'stream', signal: init?.signal, headers: { Accept: EventStreamContentType },
      })).response,
      async onopen(response) {
        if ([401, 403, 404].includes(response.status)) return stop()
        if (!response.ok || !response.headers.get('content-type')?.startsWith(EventStreamContentType)) {
          throw new Error('Live stream unavailable')
        }
      },
      onmessage({ data }) { if (data) accept(JSON.parse(data)) },
      onclose() { throw new Error('Live stream ended') },
      onerror() {
        setState('retrying')
        const interval = delay
        delay = Math.min(delay * 2, 15000)
        return interval
      },
    })
    return () => {
      controller.abort()
      clearTimeout(refresh)
    }
  }, [client, projectId, surveyId, sessionId, live])
  return live ? state : undefined
}
