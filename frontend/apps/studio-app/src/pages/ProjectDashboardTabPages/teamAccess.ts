import type { SurveyAssignmentResponse, SurveyRoleResponse } from '@/api/generated/schema'
import { SURVEY_PERMISSION_GROUPS, type PermissionKey } from './roleDefinitions'

export type View = 'members' | 'surveys' | 'roles'
export type Scope = 'project' | 'survey'
export type Role = { id: number; scope: Scope; name: string; description: string | null; permissions: PermissionKey[]; is_system_role?: boolean }
export type OpenView = (view: View, selected?: string) => void
export const roleKey = (role: Role) => role.scope + '-' + role.id

const surveyPermissions = new Set(SURVEY_PERMISSION_GROUPS.flatMap(group => group.permissions))

export function surveyAccess(project: PermissionKey[], survey: SurveyRoleResponse['permissions'], active: boolean) {
  const inherited = active ? project.filter(key => surveyPermissions.has(key)) : []
  const added = active ? survey.filter(key => surveyPermissions.has(key) && !inherited.includes(key)) : []
  return { inherited, added }
}

export function assignmentIndex(rows: SurveyAssignmentResponse[]) {
  const byMember = new Map<number, Map<number, number>>()
  const bySurvey = new Map<number, number>()
  for (const { membership_id, survey_id, role_id } of rows) {
    const roles = byMember.get(membership_id) ?? new Map<number, number>()
    roles.set(survey_id, role_id)
    byMember.set(membership_id, roles)
    bySurvey.set(survey_id, (bySurvey.get(survey_id) ?? 0) + 1)
  }
  return { byMember, bySurvey }
}
