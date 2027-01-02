import { useMutation, useQueryClient } from '@tanstack/react-query'
import { apiClient } from '@/api/client'
import { usePolicyQuery } from '@/lib/query/usePolicyQuery'
import { QUERY_POLICIES } from '@/lib/query/queryPolicy'
import { permissionKeys } from './permissions'

const assignmentsKey = (projectId: number) => ['survey-assignments', 'project', projectId] as const

export function useSurveyAssignments(projectId: number | null) {
  return usePolicyQuery({
    queryKey: assignmentsKey(projectId ?? 0),
    enabled: !!projectId,
    queryFn: async () => {
      const { data, error } = await apiClient.GET('/api/v1/projects/{project_id}/survey-assignments', {
        params: { path: { project_id: projectId! } },
      })
      if (error) throw error
      return data
    },
    policy: QUERY_POLICIES.surveyMembers,
  })
}

export function useSetSurveyAssignment(projectId: number) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async ({ surveyId, memberId, roleId }: { surveyId: number; memberId: number; roleId: number | null }) => {
      const params = { path: { project_id: projectId, survey_id: surveyId, membership_id: memberId } }
      const url = '/api/v1/projects/{project_id}/surveys/{survey_id}/members/{membership_id}'
      const { error } = roleId == null
        ? await apiClient.DELETE(url, { params })
        : await apiClient.PUT(url, { params, body: { role_id: roleId } })
      if (error) throw error
    },
    onSuccess: (_, { surveyId }) => Promise.all([
      client.invalidateQueries({ queryKey: assignmentsKey(projectId) }),
      client.invalidateQueries({ queryKey: permissionKeys.survey(projectId, surveyId) }),
    ]),
  })
}
