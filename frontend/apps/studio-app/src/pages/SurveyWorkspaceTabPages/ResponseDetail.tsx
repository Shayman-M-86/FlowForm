import { Radio, RefreshCw } from 'lucide-react'
import { Badge, Button, Modal, Spinner } from '@flowform/ui'
import { useResponse, type ResponseStatus, type Session } from '@/api/hooks/results'
import { useVersionContent } from '@/api/hooks/versions'
import { labels, dateTime, present, type Answer } from './responseDisplay'

const variants = { completed: 'success', in_progress: 'warning', abandoned: 'muted' } as const
export function StatusBadge({ status }: { status: ResponseStatus }) {
  return <Badge variant={variants[status]}>{labels[status]}</Badge>
}

type Props = {
  projectId: number
  surveyId: number
  session: Session
  live: boolean
  toggleLive: () => void
  close: () => void
}

export function ResponseDetail({ projectId, surveyId, session, live, toggleLive, close }: Props) {
  const response = useResponse(projectId, surveyId, session.id, live)
  const definition = useVersionContent(projectId, surveyId, session.version_number)
  const current = response.data?.session ?? session
  const answers = response.data?.snapshot?.answers.filter(
    (a): a is Answer => !!a && typeof a === 'object' && 'field_key' in a && 'state' in a,
  ) ?? []
  const byKey = new Map(answers.map(answer => [answer.field_key, answer]))
  const sections = definition.data?.content?.sections.map(section => ({
    title: section.title,
    fields: section.blocks.flatMap(block => block.type === 'input' ? [block.field] : []),
  })).filter(section => section.fields.length)
  const answered = answers.filter(a => a.state === 'answered').length

  return <Modal open width={680} title={'Response · ' + session.id.slice(0, 8)} onClose={close}
    footer={<>
      <span className="text-xs text-muted-foreground">{response.dataUpdatedAt ? 'Updated ' + new Date(response.dataUpdatedAt).toLocaleTimeString() : ''}</span>
      <div className="flex flex-wrap gap-2">
        {current.status === 'in_progress' && <Button variant="secondary" size="sm" aria-pressed={live} onClick={toggleLive}><Radio size={15} />{live ? 'Pause live updates' : 'Watch live'}</Button>}
        <Button size="sm" variant="secondary" aria-label="Refresh answers" disabled={response.isFetching} onClick={() => void response.refetch()}><RefreshCw size={15} /></Button>
        <Button size="sm" onClick={close}>Done</Button>
      </div>
    </>}>
    <div className="flex flex-wrap items-center gap-3 text-sm">
      <StatusBadge status={current.status} />
      <span>Version {current.version_number}</span>
      {response.data && <span>{answered} answered</span>}
    </div>
    <p className="mt-2 text-sm text-muted-foreground">Started {dateTime(current.started_at)}{current.completed_at && ' · Completed ' + dateTime(current.completed_at)}</p>
    {response.stream === 'unavailable' && <p role="alert">This response is no longer available.</p>}
    {response.stream === 'retrying' && <p role="status">Reconnecting to live answers…</p>}
    {(response.stream === 'connecting' || response.isLoading || definition.isLoading) && <Spinner />}
    {response.isError && <p role="alert">Could not refresh answers. Try refreshing again.</p>}
    {response.data && !definition.isLoading && <>
      {definition.isError && <p role="alert">Question labels are unavailable for this version.</p>}
      {!answers.length && <p className="mt-5 rounded-lg bg-muted p-4 text-sm">No answers saved yet.</p>}
      {sections?.length ? sections.map((section, index) => <section key={index} className="mt-5">
        <h3 className="rounded-lg bg-muted px-3 py-2 text-sm font-semibold">{section.title || 'Section ' + (index + 1)}</h3>
        <dl className="divide-y divide-border">{section.fields.map(field => {
          const answer = byKey.get(field.key)
          return <div key={field.key} className="break-words px-3 py-3">
            <dt className="text-sm text-muted-foreground">{field.prompt}</dt>
            <dd className="mt-1 whitespace-pre-wrap">{!answer ? 'No saved answer' : answer.state === 'cleared' ? 'Cleared' : present(answer.answer_value, field.interaction)}</dd>
          </div>
        })}</dl>
      </section>) : <dl>{answers.map(a => <div className="mt-4 break-words" key={a.field_key}><dt>Question {a.field_key}</dt><dd>{a.state === 'cleared' ? 'Cleared' : present(a.answer_value)}</dd></div>)}</dl>}
    </>}
  </Modal>
}
