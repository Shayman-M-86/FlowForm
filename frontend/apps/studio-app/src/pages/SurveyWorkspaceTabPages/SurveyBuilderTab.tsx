import { useReducer, useState } from 'react'
import { useParams } from '@tanstack/react-router'
import { useQueryClient } from '@tanstack/react-query'
import { Button } from '@flowform/ui'
import { apiClient } from '@/api/client'
import { useProject } from '@/api/hooks/projects'
import { useSurvey } from '@/api/hooks/surveys'
import { useSurveyVersions, useVersionContent, useCreateSurveyVersion, useCopyVersionToDraft, usePublishSurveyVersion } from '@/api/hooks/versions'
import { useHasSurveyPermission } from '@/api/hooks/permissions'
import { SurveyBuilder } from '@/survey/builder'
import { FormFiller } from '@/survey/filler'
import { surveyReducer } from '@/survey/surveyReducer'
import { serialize, deserialize } from '@/survey/document'
import { createResponse, commitAnswer } from '@/survey/model/response'
import { uid } from '@/survey/utils/ids'
import type { BuilderSelection, SurveyBuilderController } from '@/survey/contracts/surfaces'
import type { SurveyDefinition } from '@/survey/model/survey'
import type { SurveyContent } from '@/api/generated/schema'

export function SurveyBuilderTab() {
  const { slug, surveySlug } = useParams({ from: '/_studio/projects/$slug/surveys/$surveySlug/builder' })
  const { data: project } = useProject(slug)
  const { data: survey } = useSurvey(slug, surveySlug)
  const projectId = project?.id ?? 0, surveyId = Number(surveySlug)
  const versions = useSurveyVersions(projectId, surveyId)
  const create = useCreateSurveyVersion(projectId, surveyId)
  const copy = useCopyVersionToDraft(projectId, surveyId)
  const draft = versions.data?.find(v => v.status === 'draft')
  const latest = versions.data?.find(v => v.status === 'published')
  const detail = useVersionContent(projectId, surveyId, draft?.version_number ?? null)
  if (versions.isError || detail.isError) return <p role="alert">Unable to load the survey draft.</p>
  if (!project || !survey || versions.isPending) return <p>Loading survey…</p>
  if (!draft) return <div className="p-6">
    <Button disabled={create.isPending || copy.isPending} onClick={() => latest ? copy.mutate(latest.version_number) : create.mutate()}>
      {latest ? 'Edit a copy of the published version' : 'Create draft'}
    </Button>
    {(create.isError || copy.isError) && <p role="alert">Could not create a draft. Refresh the survey and try again.</p>}
  </div>
  if (!detail.data) return <p>Loading draft…</p>
  return <Editor key={detail.data.id} projectId={projectId} surveyId={surveyId} version={draft.version_number}
    revision={detail.data.revision} projectName={project.name} title={survey.title} content={detail.data.content} />
}

function Editor({ projectId, surveyId, version, revision, projectName, title, content }: {
  projectId: number; surveyId: number; version: number; revision: number; projectName: string; title: string; content: SurveyContent | null
}) {
  const client = useQueryClient()
  const publish = usePublishSurveyVersion(projectId, surveyId)
  const canPublish = useHasSurveyPermission(projectId, surveyId, 'survey:publish')
  const [survey, dispatch] = useReducer(surveyReducer, null, () => deserialize(content ?? {
    title, sections: [{ id: uid('section'), title: 'Section 1', blocks: [] }],
  }, String(version), projectName))
  const [selection, select] = useState<BuilderSelection>({ sectionId: null, blockId: null })
  const [collapsedSections, collapse] = useState(new Set<string>())
  const [preview, setPreview] = useState(false)
  const [outline, setOutline] = useState(false)
  const [savedRevision, setRevision] = useState(revision)
  const [saving, setSaving] = useState(false)
  const [message, setMessage] = useState('')
  const controller: SurveyBuilderController = {
    survey, dispatch, selection, collapsedSections,
    selectBlock(sectionId, blockId) {
      select({ sectionId, blockId })
      if (collapsedSections.has(sectionId)) controller.toggleSectionCollapsed(sectionId)
    },
    selectSection: sectionId => select({ sectionId, blockId: null }),
    clearSelection: () => select({ sectionId: null, blockId: null }),
    toggleSectionCollapsed(sectionId) {
      const next = new Set(collapsedSections)
      if (!next.delete(sectionId)) next.add(sectionId)
      collapse(next)
    },
  }
  async function save(publishing: boolean) {
    setSaving(true)
    setMessage('')
    try {
      const { data, error } = await apiClient.PUT('/api/v1/projects/{project_id}/surveys/{survey_id}/versions/{version_number}/content', {
        params: { path: { project_id: projectId, survey_id: surveyId, version_number: version } },
        body: { content: serialize(survey), expected_revision: savedRevision },
      })
      if (error) throw Error(error.detail)
      setRevision(data.revision)
      if (publishing) await publish.mutateAsync(version)
      await client.invalidateQueries({ queryKey: ['versions', 'project', projectId, 'survey', surveyId] })
      await client.invalidateQueries({ queryKey: ['surveys', 'project', projectId] })
      setMessage(publishing ? 'Published' : 'Draft saved')
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Unable to save or publish. Check the draft and try again.')
    } finally { setSaving(false) }
  }
  return <div className="flex h-[calc(100dvh-12rem)] min-h-[32rem] flex-col">
    <div className="flex flex-wrap items-center gap-2 border-b p-2">
      <Button variant="ghost" className="md:hidden" onClick={() => setOutline(true)}>Outline</Button>
      <input aria-label="Survey heading" className="min-w-0 flex-1" value={survey.title}
        onChange={event => dispatch({ type: 'survey.setTitle', title: event.target.value })} />
      <span role="status">{message}</span>
      <Button variant="secondary" onClick={() => setPreview(!preview)}>{preview ? 'Edit' : 'Preview'}</Button>
      <Button disabled={saving} onClick={() => void save(false)}>Save draft</Button>
      {canPublish && <Button disabled={saving} onClick={() => void save(true)}>Publish</Button>}
    </div>
    <div className="min-h-0 flex-1" inert={saving}>
      {preview ? <Preview survey={survey} /> : <SurveyBuilder controller={controller} outlineOpen={outline} onOutlineOpenChange={setOutline} />}
    </div>
  </div>
}

function Preview({ survey }: { survey: SurveyDefinition }) {
  const [response, update] = useState(() => createResponse(survey.versionId, crypto.randomUUID()))
  return <FormFiller controller={{ survey, response, answerSavedAt: null,
    saveAnswer: (id, value) => update(current => commitAnswer(current, id, value)),
    completeResponse: outcome => update(current => ({ ...current, status: 'completed', outcome })),
    restartResponse: () => update(createResponse(survey.versionId, crypto.randomUUID())),
  }} />
}
