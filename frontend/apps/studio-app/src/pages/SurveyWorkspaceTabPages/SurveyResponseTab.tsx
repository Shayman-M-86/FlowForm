import { useState } from 'react'
import { useNavigate, useParams, useSearch } from '@tanstack/react-router'
import { CheckCircle2, ChevronRight, CircleDashed, Download, Inbox, Radio, RefreshCw, Trash2 } from 'lucide-react'
import { Button, Modal, Spinner } from '@flowform/ui'
import { useProject } from '@/api/hooks/projects'
import { useDeleteSession, useExportResults, useSubmissions, type ResponseStatus, type Session } from '@/api/hooks/results'
import { ResponseDetail, StatusBadge } from './ResponseDetail'
import { dateTime, labels } from './responseDisplay'

const route = '/_studio/projects/$slug/surveys/$surveySlug/responses'
const filters = [
  { status: undefined, icon: Inbox, label: 'All responses' },
  { status: 'completed', icon: CheckCircle2, label: labels.completed },
  { status: 'in_progress', icon: Radio, label: labels.in_progress },
  { status: 'abandoned', icon: CircleDashed, label: labels.abandoned },
] as const

export function SurveyResponseTab() {
  const { slug, surveySlug } = useParams({ from: route })
  const { status } = useSearch({ from: route })
  const { data: project } = useProject(slug)
  return project ? <Responses key={[project.id, surveySlug, status].join('/')} projectId={project.id} surveyId={Number(surveySlug)} status={status} /> : <Spinner />
}

function Responses({ projectId, surveyId, status }: { projectId: number; surveyId: number; status?: ResponseStatus }) {
  const navigate = useNavigate({ from: '/projects/$slug/surveys/$surveySlug/responses' })
  const [page, setPage] = useState(1)
  const [live, setLive] = useState(status === 'in_progress')
  const [selected, setSelected] = useState<Session>()
  const [deleting, setDeleting] = useState<Session>()
  const [exporting, setExporting] = useState(false)
  const sessions = useSubmissions(projectId, surveyId, { page, status, live })
  const remove = useDeleteSession(projectId, surveyId)
  const download = useExportResults(projectId, surveyId)
  const data = sessions.data
  const total = data && Object.values(data.counts).reduce((a, b) => a + b, 0)
  const pages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1
  if (data && page > pages) setPage(pages)

  return <div className="space-y-5">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h2 className="text-lg font-semibold">Responses</h2>
        <p className="text-sm text-muted-foreground" aria-live="off">
          {sessions.stream === 'retrying' ? 'Reconnecting…' : sessions.stream === 'connecting' ? 'Connecting…' : sessions.stream === 'unavailable' ? 'Live updates unavailable' : sessions.isError ? 'Update failed' : sessions.dataUpdatedAt ? 'Updated ' + new Date(sessions.dataUpdatedAt).toLocaleTimeString() : 'Loading responses…'}
        </p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant={live ? 'primary' : 'secondary'} aria-pressed={live} onClick={() => setLive(!live)}>
          <Radio size={16} />{live ? 'Pause live updates' : 'Watch live'}
        </Button>
        <Button size="sm" variant="secondary" aria-label="Refresh responses" disabled={sessions.isFetching} onClick={() => void sessions.refetch()}><RefreshCw size={15} /></Button>
        <Button size="sm" variant="secondary" disabled={!total} onClick={() => { download.reset(); setExporting(true) }}><Download size={15} />Export</Button>
      </div>
    </div>
    <div className="grid grid-cols-2 gap-3 md:grid-cols-4" role="group" aria-label="Filter responses">
      {filters.map(({ status: filter, label, icon: Icon }) => <button key={label} type="button" aria-pressed={status === filter}
        className="cursor-pointer rounded-xl border border-border bg-card px-4 py-3 text-left transition-colors hover:bg-muted aria-pressed:border-primary aria-pressed:bg-primary/5"
        onClick={() => void navigate({ search: { status: filter } })}>
        <span className="flex items-center gap-2 text-sm font-medium"><Icon size={16} className={status === filter ? 'text-primary' : 'text-muted-foreground'} />{label}</span>
        <span className="mt-1 block text-2xl font-semibold tabular-nums">{(filter ? data?.counts[filter] : total)?.toLocaleString() ?? '—'}</span>
      </button>)}
    </div>
    {sessions.isError && <p role="alert">Could not refresh responses. Try refreshing again.</p>}
    {sessions.isLoading && <Spinner />}
    {data && <div className="overflow-hidden rounded-xl border border-border bg-card">
      {!data.items.length ? <div className="flex flex-col items-center gap-2 px-4 py-12 text-center">
        <Inbox className="text-muted-foreground" />
        <h3 className="font-semibold">{total ? 'No matching responses' : 'No responses yet'}</h3>
        <p className="text-sm text-muted-foreground">{live ? 'New matching responses will appear here automatically.' : 'Turn on live updates to see new responses as they arrive.'}</p>
      </div> : <>
        <div aria-hidden="true" className="hidden grid-cols-[1fr_1fr_1.4fr_1.4fr_1fr_24px] items-center gap-3 bg-muted/40 py-3 pl-5 pr-16 text-xs font-semibold uppercase tracking-wide text-muted-foreground lg:grid">
          <span>Session</span><span>Status</span><span>Started</span><span>Completed</span><span>Source</span>
        </div>
        {data.items.map(session => <div key={session.id} className="flex items-center border-t border-border pr-2 first:border-0 hover:bg-muted/40">
          <button type="button" className="grid min-w-0 flex-1 cursor-pointer grid-cols-2 items-center gap-2 py-4 pl-5 pr-3 text-left text-sm lg:grid-cols-[1fr_1fr_1.4fr_1.4fr_1fr_24px] lg:gap-3"
            aria-label={'View answers for ' + session.id.slice(0, 8)} onClick={() => setSelected(session)}>
            <span><span className="block font-mono font-medium">{session.id.slice(0, 8)}</span><span className="text-xs text-muted-foreground">Version {session.version_number}</span></span>
            <span><StatusBadge status={session.status} /></span>
            <span className="col-span-2 text-muted-foreground lg:col-span-1"><span className="lg:hidden">Started </span>{dateTime(session.started_at)}</span>
            <span className="hidden text-muted-foreground lg:block">{session.completed_at ? dateTime(session.completed_at) : '—'}</span>
            <span className="hidden lg:block">{session.link_id ? 'Access link' : 'Public URL'}</span>
            <ChevronRight size={16} className="hidden text-muted-foreground lg:block" />
          </button>
          <Button size="sm" variant="ghost" aria-label={'Delete response ' + session.id.slice(0, 8)} onClick={() => { remove.reset(); setDeleting(session) }}><Trash2 size={15} /></Button>
        </div>)}
      </>}
      {pages > 1 && <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border px-4 py-3 text-sm">
        <span>Page {page} of {pages}</span>
        <div className="flex gap-2">
          <Button size="sm" variant="secondary" disabled={page === 1} onClick={() => setPage(page - 1)}>Previous</Button>
          <Button size="sm" variant="secondary" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</Button>
        </div>
      </div>}
    </div>}
    {selected && <ResponseDetail projectId={projectId} surveyId={surveyId} session={selected} live={live} toggleLive={() => setLive(!live)} close={() => setSelected(undefined)} />}
    <Modal title="Delete response?" open={!!deleting} onClose={() => setDeleting(undefined)} footer={<>
      <Button variant="secondary" onClick={() => setDeleting(undefined)}>Cancel</Button>
      <Button variant="danger" disabled={remove.isPending} onClick={() => deleting && remove.mutate(deleting.id, { onSuccess: () => setDeleting(undefined) })}>Delete response</Button>
    </>}>
      This permanently deletes session {deleting?.id.slice(0, 8)} and its saved answers.
      {remove.isError && <p role="alert">Could not delete this response.</p>}
    </Modal>
    <Modal title="Export all responses" open={exporting} onClose={() => setExporting(false)}>
      <p className="mb-4">This download includes decrypted answers from every status. Store it securely.</p>
      <div className="flex gap-2">{(['csv', 'json'] as const).map(format =>
        <Button key={format} disabled={download.isPending} onClick={() => download.mutate({ body: { format, include_decrypted_answer_values: true }, filename: 'responses-' + surveyId + '.' + format }, { onSuccess: () => setExporting(false) })}>
          <Download size={15} />{format.toUpperCase()}
        </Button>)}</div>
      {download.isError && <p role="alert">Could not export responses.</p>}
    </Modal>
  </div>
}
