import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { mergeResponse, useLiveResults } from './liveResults'
import { apiClient } from '@/api/client'
import type { components } from '@/api/generated/schema'

export type ResponseStatus = components['schemas']['SubmissionSessionSummary']['status']
export type Session = components['schemas']['SubmissionSessionSummary']
type ListOptions = { page?: number; pageSize?: number; status?: ResponseStatus; live?: boolean }

export function useSubmissions(projectId: number, surveyId: number, { page = 1, pageSize = 25, status, live }: ListOptions = {}) {
  const stream = useLiveResults(projectId, surveyId, !!live)
  const query = useQuery({
    queryKey: ['submissions', projectId, surveyId, page, pageSize, status],
    enabled: projectId > 0 && surveyId > 0,
    staleTime: 0,
    queryFn: async () => {
      const { data, error } = await apiClient.GET('/api/v1/projects/{project_id}/surveys/{survey_id}/submissions', {
        params: { path: { project_id: projectId, survey_id: surveyId }, query: { page, page_size: pageSize, status } },
      })
      if (error) throw error
      return data
    },
  })
  return { ...query, stream }
}

export function useResponse(projectId: number, surveyId: number, sessionId: string, live: boolean) {
  const stream = useLiveResults(projectId, surveyId, live, sessionId)
  const query = useQuery({
    queryKey: ['response', projectId, surveyId, sessionId],
    gcTime: 0,
    retry: false,
    enabled: !live || stream === 'retrying' || stream === 'connected',
    staleTime: Infinity,
    structuralSharing: (old, next) => mergeResponse(old as components['schemas']['SubmissionResponse'] | undefined, next as components['schemas']['SubmissionResponse']),
    queryFn: async () => {
      const { data, error } = await apiClient.GET('/api/v1/projects/{project_id}/surveys/{survey_id}/submissions/{session_id}/response', {
        params: { path: { project_id: projectId, survey_id: surveyId, session_id: sessionId } },
      })
      if (error) throw error
      return data
    },
  })
  return { ...query, stream }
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
