import { useEffect, useMemo, useRef, useState } from 'react'
import { useAuth0 } from '@auth0/auth0-react'
import { Button, Card } from '@flowform/ui'
import { respondentClient, createAuthenticatedRespondentClient } from '@/api/respondentClient'
import type { ResolvedSurveyResponse, StartSessionResponse } from '@/api/generated/schema'
import { FormFiller } from '@/survey/filler'
import { deserialize, snapshot } from '@/survey/document'
import { commitAnswer, createResponse, type AnswerValue } from '@/survey/model/response'
import type { SurveyDefinition } from '@/survey/model/survey'

type Source = { token?: string; publicSlug?: string }

export function RespondPage({ token, publicSlug }: Source) {
  const { isLoading, isAuthenticated, getAccessTokenSilently, loginWithRedirect } = useAuth0()
  const [resolved, setResolved] = useState<ResolvedSurveyResponse>()
  const [session, setSession] = useState<StartSessionResponse>()
  const [error, setError] = useState('')
  const [associate, setAssociate] = useState(false)
  const [busy, setBusy] = useState(false)
  const [requireLogin, setRequireLogin] = useState(false)
  const [survey, setSurvey] = useState<SurveyDefinition>()
  const authenticated = useMemo(() => createAuthenticatedRespondentClient(() => getAccessTokenSilently({
    authorizationParams: { audience: import.meta.env.VITE_AUTH0_AUDIENCE },
  })), [getAccessTokenSilently])
  const [requiresToken, setRequiresToken] = useState(false)

  useEffect(() => {
    if (isLoading) return
    let cancelled = false
    async function resolve() {
      const result = token
        ? await respondentClient.POST('/api/v1/respondent/links/resolve', { body: { invitation: token } })
        : await respondentClient.POST('/api/v1/respondent/public-surveys/resolve', { body: { public_slug: publicSlug! } })
      if (cancelled) return
      if (token && (result.response.status === 401 || (result.response.status === 409 && result.error?.detail?.includes('Associate your account')))) {
        if (!isAuthenticated) { setRequireLogin(true); return }
        setRequiresToken(true)
        const retry = await authenticated.POST('/api/v1/respondent/links/resolve', { body: { invitation: token } })
        if (cancelled) return
        if (retry.response.status === 409 && retry.error?.detail?.includes('Associate your account')) { setAssociate(true); return }
        if (retry.error) throw Error(retry.error.detail)
        return show(retry.data)
      }
      if (result.error) throw Error(result.error.detail)
      show(result.data)
    }
    function show(data: ResolvedSurveyResponse) {
      const version = data.published_version
      const definition = deserialize(version.content, String(version.version_id))
      setSurvey({ ...definition, status: 'published' })
      setResolved(data)
    }
    void resolve().catch(e => { if (!cancelled) setError(e.message) })
    return () => { cancelled = true }
  }, [token, publicSlug, isAuthenticated, isLoading, authenticated])

  async function start() {
    if (!resolved || busy) return
    setBusy(true)
    setError('')
    try {
      const client = requiresToken ? authenticated : respondentClient
      const { data, error } = await client.POST('/api/v1/respondent/submission-sessions', { body: { access_token: resolved.access.token } })
      if (error) throw Error(error.detail)
      setSession(data)
    } catch (e) { setError(e instanceof Error ? e.message : 'Unable to start the survey.') }
    finally { setBusy(false) }
  }

  async function associateAccount() {
    if (!token || busy) return
    setBusy(true)
    try {
      const { error } = await authenticated.POST('/api/v1/respondent/links/associate', { body: { invitation: token } })
      if (error) throw Error(error.detail)
      window.location.reload()
    } catch (e) { setError(e instanceof Error ? e.message : 'Unable to associate this invitation.'); setBusy(false) }
  }
  if (survey && session) return <Run survey={survey} session={session} />
  return <main className="mx-auto max-w-xl p-8"><Card>
    <h1 className="mb-4 text-2xl font-semibold">{survey?.title ?? 'Survey'}</h1>
    {error && <p role="alert">{error}</p>}
    {requireLogin ? <Button onClick={() => {
        sessionStorage.setItem('ff:respondent-return', new URLSearchParams({ invitation: token! }).toString())
        void loginWithRedirect().catch(() => { sessionStorage.removeItem('ff:respondent-return'); setError('Unable to sign in.') })
      }}>Sign in to continue</Button>
      : associate ? <Button disabled={busy} onClick={() => void associateAccount()}>Associate this invitation with my account</Button>
      : resolved ? <Button disabled={busy} onClick={() => void start()}>Start survey</Button>
      : !error && <p>Opening survey…</p>}
  </Card></main>
}

function Run({ survey, session }: { survey: SurveyDefinition; session: StartSessionResponse }) {
  const [response, update] = useState(() => createResponse(survey.versionId, crypto.randomUUID()))
  const latest = useRef(response)
  const revision = useRef(0n)
  const queue = useRef(Promise.resolve())
  const [savedAt, setSavedAt] = useState<number | null>(null)
  const [pending, setPending] = useState(false)
  const [failure, setFailure] = useState('')
  const completing = useRef(false)

  function persist(final: boolean, outcome?: string) {
    const current = latest.current
    setSavedAt(null)
    const number = String(++revision.current)
    queue.current = queue.current.then(async () => {
      const { data, error } = await respondentClient.PUT('/api/v1/respondent/submission-sessions/current/snapshot', {
        body: { revision: number, submission_token: session.submission_token, answers: snapshot(survey, current) },
      })
      if (error) throw Error(error.detail)
      setSavedAt(Date.now())
      setFailure('')
      if (!final) return
      const result = await respondentClient.POST('/api/v1/respondent/submission-sessions/current/complete', {
        body: { completion_token: session.completion_token, revision: data.revision },
      })
      if (result.error) throw Error(result.error.detail)
      update({ ...current, status: 'completed', outcome, updatedAt: new Date().toISOString() })
    }).catch(e => {
      setFailure(e instanceof Error ? e.message : 'Response could not be saved.')
    }).finally(() => {
      if (final) { setPending(false); completing.current = false }
    })
  }

  function saveAnswer(id: string, value: AnswerValue) {
    if (completing.current) return
    latest.current = commitAnswer(latest.current, id, value)
    update(latest.current)
    persist(false)
  }
  function completeResponse(outcome?: string) {
    if (completing.current) return
    completing.current = true
    setPending(true)
    persist(true, outcome)
  }
  return <main className="flex h-dvh flex-col">
    {failure && <div role="alert" className="p-3">{failure} <Button onClick={() => persist(false)}>Retry save</Button></div>}
    {pending && <p role="status">Submitting…</p>}
    <div className="flex-1 min-h-0" inert={pending}>
      <FormFiller controller={{ survey, response, saveAnswer, completeResponse, answerSavedAt: savedAt }} />
    </div>
  </main>
}
