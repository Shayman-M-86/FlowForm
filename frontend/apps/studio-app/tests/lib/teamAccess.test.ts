import { expect, it } from 'vitest'
import { assignmentIndex, roleKey, surveyAccess } from '@/pages/ProjectDashboardTabPages/teamAccess'

it('shows the same assignment in the member and survey views', () => {
  const { byMember, bySurvey } = assignmentIndex([
    { membership_id: 1, survey_id: 2, role_id: 4 },
    { membership_id: 1, survey_id: 3, role_id: 5 },
    { membership_id: 2, survey_id: 3, role_id: 5 },
  ])
  expect(byMember.get(1)?.get(2)).toBe(4)
  expect(byMember.get(1)?.get(3)).toBe(5)
  expect(byMember.get(2)?.has(2)).toBe(false)
  expect(bySurvey.get(3)).toBe(2)
})

it('distinguishes project and survey roles with matching IDs', () => {
  const role = { id: 1, name: 'Editor', description: null, permissions: [] }
  expect(roleKey({ ...role, scope: 'project' })).not.toBe(roleKey({ ...role, scope: 'survey' }))
})

it('only highlights extra survey grants and excludes project administration', () => {
  expect(surveyAccess(['project:edit', 'survey:view', 'survey:create'], ['survey:view', 'survey:publish'], true))
    .toEqual({ inherited: ['survey:view'], added: ['survey:publish'] })
  expect(surveyAccess(['survey:view'], [], true)).toEqual({ inherited: ['survey:view'], added: [] })
  expect(surveyAccess(['survey:view'], ['submission:view'], false)).toEqual({ inherited: [], added: [] })
})
