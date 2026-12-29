import { createFileRoute } from '@tanstack/react-router'
import type { ResponseStatus } from '@/api/hooks/results'
import { SurveyResponseTab } from '@/pages/SurveyWorkspaceTabPages/SurveyResponseTab'

const RESPONSE_STATUSES: readonly ResponseStatus[] = ['completed', 'in_progress', 'abandoned']

type SurveyResponseSearch = {
  status?: ResponseStatus
}

export const Route = createFileRoute('/_studio/projects/$slug/surveys/$surveySlug/responses')({
  validateSearch: (search: Record<string, unknown>): SurveyResponseSearch => {
    const status = search.status
    return RESPONSE_STATUSES.includes(status as ResponseStatus) ? { status: status as ResponseStatus } : {}
  },
  component: SurveyResponseTab,
})
