import { useState } from 'react'
import { useParams, useSearch } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { Button, Card } from '@flowform/ui'
import { useProject } from '@/api/hooks/projects'
import { useDeleteSession, useExportResults, useSubmissions } from '@/api/hooks/results'
import { useVersionContent } from '@/api/hooks/versions'
import { apiClient } from '@/api/client'

export function SurveyResponseTab() {
  const { slug, surveySlug } = useParams({ from: '/_studio/projects/$slug/surveys/$surveySlug/responses' })
  const { status } = useSearch({ from: '/_studio/projects/$slug/surveys/$surveySlug/responses' })
  const { data: project } = useProject(slug)
  const projectId = project?.id ?? 0, surveyId = Number(surveySlug)
  const [page, setPage] = useState(1)
  const [selected, setSelected] = useState<string | null>(null)
  const sessions = useSubmissions(projectId, surveyId, { page })
  const version = sessions.data?.items.find(session => session.id === selected)?.version_number
  const definition = useVersionContent(projectId, surveyId, version ?? null)
  const remove = useDeleteSession(projectId, surveyId)
  const download = useExportResults(projectId, surveyId)
  const response = useQuery({
    queryKey: ['submissions', projectId, surveyId, selected],
    enabled: !!selected && !!projectId,
    queryFn: async () => {
      const { data, error } = await apiClient.GET('/api/v1/projects/{project_id}/surveys/{survey_id}/submissions/{session_id}/response', {
        params: { path: { project_id: projectId, survey_id: surveyId, session_id: selected! } },
      })
      if (error) throw error
      return data
    },
  })
  const fields = definition.data?.content?.sections.flatMap(section =>
    section.blocks.flatMap(block => block.type === 'input' ? [block.field] : []),
  )
  const answers = response.data?.snapshot?.answers.filter(
    (answer): answer is { field_key: number; state: string; answer_value?: unknown } =>
      !!answer && typeof answer === 'object' && 'field_key' in answer && 'state' in answer,
  )
  function present(answer: NonNullable<typeof answers>[number]) {
    if (answer.state === 'cleared') return 'Cleared'
    const interaction = fields?.find(field => field.key === answer.field_key)?.interaction
    const value = answer.answer_value
    if (interaction && 'options' in interaction) {
      return (Array.isArray(value) ? value : [value]).map(key =>
        interaction.options.find(option => option.key === key)?.label ?? String(key),
      ).join(', ')
    }
    return typeof value === 'object' ? JSON.stringify(value) : String(value)
  }

  return <Card>
    <div className="flex items-center justify-between gap-3">
      <h2>Submissions ({sessions.data?.total ?? 0})</h2>
      <Button onClick={() => download.mutate({ body: { format: 'csv', include_decrypted_answer_values: true }, filename: 'responses.csv' })}>Export CSV</Button>
    </div>
    {(sessions.isError || remove.isError || response.isError || download.isError) && <p role="alert">Could not process this response request.</p>}
    {sessions.data?.total === 0 && <p className="py-6">No submissions yet.</p>}
    {sessions.data?.items.filter(s => !status || s.status === status).map(s =>
      <div key={s.id} className="flex flex-wrap gap-3 items-center border-b py-3">
        <span>Version {s.version_number} · {s.status} · {new Date(s.started_at).toLocaleString()}</span>
        <Button variant="secondary" onClick={() => setSelected(selected === s.id ? null : s.id)}>View answers</Button>
        <Button variant="ghost" onClick={() => { if (confirm('Delete this submission?')) remove.mutate(s.id, { onSuccess: () => setSelected(null) }) }}>Delete</Button>
        {selected === s.id && response.data && <dl className="w-full space-y-2">
          {!answers?.length && <div><dt>Answers</dt><dd>No answers saved.</dd></div>}
          {answers?.map(answer => <div key={answer.field_key}>
            <dt className="font-medium">{fields?.find(f => f.key === answer.field_key)?.prompt ?? `Question ${answer.field_key}`}</dt>
            <dd className="whitespace-pre-wrap break-words">{present(answer)}</dd>
          </div>)}
        </dl>}
      </div>)}
    <div className="flex gap-3 pt-3"><Button disabled={page === 1} onClick={() => setPage(page - 1)}>Previous</Button>
    <Button disabled={page * 25 >= (sessions.data?.total ?? 0)} onClick={() => setPage(page + 1)}>Next</Button></div>
  </Card>
}
