import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { apiClient } from '@/api/client'
import type { components } from '@/api/generated/schema'

export type ResponseStatus = components['schemas']['SubmissionSessionSummary']['status']
export type Session = components['schemas']['SubmissionSessionSummary']
type ListOptions = { page?: number; pageSize?: number; status?: ResponseStatus; live?: boolean }

export function useSubmissions(projectId: number, surveyId: number, { page = 1, pageSize = 25, status, live }: ListOptions = {}) {
  return useQuery({
    queryKey: ['submissions', projectId, surveyId, page, pageSize, status],
    enabled: projectId > 0 && surveyId > 0,
    refetchInterval: live ? query => liveResultsPollInterval(query.state.data?.items) : false,
    queryFn: async () => {
      const { data, error } = await apiClient.GET('/api/v1/projects/{project_id}/surveys/{survey_id}/submissions', {
        params: { path: { project_id: projectId, survey_id: surveyId }, query: { page, page_size: pageSize, status } },
      })
      if (error) throw error
      return data
    },
  })
}

export function useResponse(projectId: number, surveyId: number, sessionId: string, live: boolean) {
  return useQuery({
    queryKey: ['response', projectId, surveyId, sessionId],
    gcTime: 0,
    retry: false,
    refetchInterval: query => live && !query.state.error && query.state.data?.session.status === 'in_progress'
      ? LIVE_POLL_ACTIVE_MS : false,
    queryFn: async () => {
      const { data, error } = await apiClient.GET('/api/v1/projects/{project_id}/surveys/{survey_id}/submissions/{session_id}/response', {
        params: { path: { project_id: projectId, survey_id: surveyId, session_id: sessionId } },
      })
      if (error) throw error
      return data
    },
  })
}

export function useDeleteSession(projectId: number, surveyId: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (sessionId: string) => {
      const { error } = await apiClient.DELETE(
        '/api/v1/projects/{project_id}/surveys/{survey_id}/submissions/{session_id}',
        {
          params: {
            path: { project_id: projectId, survey_id: surveyId, session_id: sessionId },
          },
        },
      )
      if (error) throw error
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['submissions', projectId, surveyId] })
    },
  })
}

type ExportParams = {
  body: components['schemas']['ExportResultsRequest']
  filename: string
}

export function useExportResults(projectId: number, surveyId: number) {
  return useMutation({
    mutationFn: async ({ body, filename }: ExportParams) => {
      const { data, error } = await apiClient.POST(
        '/api/v1/projects/{project_id}/surveys/{survey_id}/submissions/export',
        {
          params: { path: { project_id: projectId, survey_id: surveyId } },
          body,
          parseAs: 'blob',
        },
      )
      if (error) throw error

      const url = URL.createObjectURL(data as Blob)
      const a = document.createElement('a')
      a.href = url
      a.download = filename
      a.click()
      URL.revokeObjectURL(url)

      return { format: body.format }
    },
  })
}

export const LIVE_POLL_ACTIVE_MS = 3000
export const LIVE_POLL_IDLE_MS = 10000
export function liveResultsPollInterval(items?: Pick<components['schemas']['SubmissionSessionSummary'], 'status'>[]) {
  return items?.some(item => item.status === 'in_progress') ? LIVE_POLL_ACTIVE_MS : LIVE_POLL_IDLE_MS
}
