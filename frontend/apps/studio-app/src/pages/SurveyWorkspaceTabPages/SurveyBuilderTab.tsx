import { useState } from 'react'
import { ArrowLeft } from 'lucide-react'
import { Link, useBlocker, useParams } from '@tanstack/react-router'
import { useQueryClient } from '@tanstack/react-query'
import { Button } from '@flowform/ui'
import { apiClient } from '@/api/client'
import { useProject } from '@/api/hooks/projects'
import { useSurvey } from '@/api/hooks/surveys'
import { useSurveyVersions, useVersionContent, useCreateSurveyVersion, useCopyVersionToDraft, usePublishSurveyVersion } from '@/api/hooks/versions'
import { useHasSurveyPermission } from '@/api/hooks/permissions'
import { SurveyBuilder } from '@/survey/builder'
import { FormFiller } from '@/survey/filler'
import { useCurrentUser } from '@/auth/UserContext'
import { BuilderTopBar } from '@/survey/builder/BuilderTopBar'
import { DataInspector } from '@/survey/builder/DataInspector'
import { useWorkspace } from '@/survey/builder/useWorkspace'
import { serialize, deserialize } from '@/survey/document'
import { uid } from '@/survey/utils/ids'
import type { SurveyContent } from '@/api/generated/schema'

function BackToSurvey() {
  const params = useParams({ from: '/_studio/projects/$slug/surveys/$surveySlug/builder' })
  return <Link to="/projects/$slug/surveys/$surveySlug/overview" params={params}
    className="inline-flex shrink-0 items-center gap-2 rounded-md p-2 text-sm font-medium text-muted-foreground hover:bg-muted hover:text-foreground"
    aria-label="Back to survey">
    <ArrowLeft size={17} />Back to survey
  </Link>
}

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
  if (versions.isError || detail.isError) return <div className="p-6"><BackToSurvey /><p role="alert">Unable to load the survey draft.</p></div>
  if (!project || !survey || versions.isPending) return <p>Loading survey…</p>
  if (!draft) return <div className="p-6">
    <BackToSurvey />
    <div className="mx-auto mt-16 max-w-lg space-y-5 rounded-xl border bg-card p-8">
    <h2>{survey.title}</h2>
    <Button disabled={create.isPending || copy.isPending} onClick={() => latest ? copy.mutate(latest.version_number) : create.mutate()}>
      {latest ? 'Edit a copy of the published version' : 'Create draft'}
    </Button>
    {(create.isError || copy.isError) && <p role="alert">Could not create a draft. Refresh the survey and try again.</p>}
    </div>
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
  const userId = useCurrentUser()?.user.id
  const [initial] = useState(() => deserialize(content ?? {
    title, sections: [{ id: uid('section'), title: 'Section 1', blocks: [] }],
  }, String(version), projectName))
  const key = `flowform:builder:v1:${userId}:${projectId}:${surveyId}:${version}`
  const store = useWorkspace(key, revision, initial)
  const { survey, dirty, savedRevision } = store
  const [outline, setOutline] = useState(false)
  const [dataOpen, setDataOpen] = useState(false)
  const [saving, setSaving] = useState(false)
  const [message, setMessage] = useState('')
  useBlocker({
    shouldBlockFn: () => dirty && !window.confirm('Leave without saving this draft to the server?'),
    enableBeforeUnload: dirty,
  })
  async function save(publishing: boolean) {
    setSaving(true)
    setMessage('')
    try {
      const { data, error } = await apiClient.PUT('/api/v1/projects/{project_id}/surveys/{survey_id}/versions/{version_number}/content', {
        params: { path: { project_id: projectId, survey_id: surveyId, version_number: version } },
        body: { content: serialize(survey), expected_revision: savedRevision },
      })
      if (error) throw Error(error.detail)
      store.markSaved(data.revision)
      if (publishing) await publish.mutateAsync(version)
      await client.invalidateQueries({ queryKey: ['versions', 'project', projectId, 'survey', surveyId] })
      await client.invalidateQueries({ queryKey: ['surveys', 'project', projectId] })
      if (publishing) setMessage('Published')
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Unable to save or publish. Check the draft and try again.')
    } finally { setSaving(false) }
  }
  return (
    <div className="ff-surface flex h-full flex-col overflow-hidden bg-background">
      <div inert={saving || dataOpen} className="flex min-h-0 flex-1 flex-col">
        <BuilderTopBar store={store} saving={saving} canPublish={canPublish}
          save={publishing => void save(publishing)}
          onOpenOutline={() => setOutline(true)} onOpenData={() => setDataOpen(true)} />
        {message && <p role="status" className="border-b bg-muted px-5 py-2 text-sm">{message}</p>}
        <div className="min-h-0 flex-1">
          {store.mode === 'builder' ? (
            <SurveyBuilder controller={store} outlineInert={saving || dataOpen} contextLabel={survey.projectName}
              outlineOpen={outline} onOutlineOpenChange={setOutline} />
          ) : (
            <FormFiller controller={store} layout={store.device}
              mobileFrame={store.device === 'mobile' ? 'device' : 'none'}
              completionDetails={<p className="text-ui-sm text-muted-foreground">
                {store.response.answers.length} {store.response.answers.length === 1 ? 'answer' : 'answers'} in this preview. Open Data to inspect the response.
              </p>} />
          )}
        </div>
      </div>
      {dataOpen && <DataInspector store={store} onClose={() => setDataOpen(false)} />}
    </div>
  )
}
