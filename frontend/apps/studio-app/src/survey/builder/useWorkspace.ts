import { useEffect, useState } from 'react'
import type { BuilderSelection, BuilderView, PreviewDevice } from '../contracts/surfaces'
import type { SurveyAction } from '../contracts/survey-actions'
import { commitAnswer, createResponse, type AnswerValue, type SurveyResponse } from '../model/response'
import type { SurveyDefinition } from '../model/survey'
import { repairDefaultKeys } from '../document'
import { surveyReducer } from '../surveyReducer'
import { uid } from '../utils/ids'

interface Session {
  revision: number
  survey: SurveyDefinition
  dirty: boolean
  response: SurveyResponse
  mode: BuilderView
  device: PreviewDevice
  selection: BuilderSelection
  collapsed: string[]
}

// Preview answers refer to editor field IDs, so restore them with the same
// document, only in this tab and only against the same server revision.
function restore(key: string, revision: number): Session | null {
  try {
    const stored = JSON.parse(sessionStorage.getItem(key) ?? 'null')
    if (stored?.revision !== revision || !stored.survey?.document?.sections || !stored.response?.answers) return null
    if (stored.dirty) repairDefaultKeys(stored.survey)
    return stored
  } catch { return null }
}

const empty = { sectionId: null, blockId: null }

export function useWorkspace(key: string, revision: number, initial: SurveyDefinition) {
  const [session] = useState(() => restore(key, revision))
  const [savedRevision, setRevision] = useState(revision)
  const [savedSurvey, setSaved] = useState(session && !session.dirty ? session.survey : initial)
  const [history, setHistory] = useState({ entries: [session?.survey ?? initial], index: 0 })
  const { entries, index } = history
  const survey = entries[index]
  const dirty = savedSurvey !== survey
  const [mode, setMode] = useState<BuilderView>(session?.mode ?? 'builder')
  const [device, setDevice] = useState<PreviewDevice>(session?.device ?? 'desktop')
  const [selected, select] = useState<BuilderSelection>(session?.selection ?? empty)
  const [collapsedSections, collapse] = useState(() => new Set(session?.collapsed))
  const [response, update] = useState(() => session?.response ?? createResponse(initial.versionId, uid('response')))
  const [answerSavedAt, setAnswerSavedAt] = useState<number | null>(null)
  const [savedAt, setSavedAt] = useState<number | null>(null)
  const [available, setAvailable] = useState(true)
  const section = survey.document.sections.find(item => item.id === selected.sectionId)
  const selection = !section ? empty : selected.blockId && !section.blocks.some(b => b.id === selected.blockId)
    ? { sectionId: section.id, blockId: null } : selected

  useEffect(() => {
    try {
      sessionStorage.setItem(key, JSON.stringify({
        revision: savedRevision, survey, dirty, response, mode, device, selection: selected,
        collapsed: [...collapsedSections],
      } satisfies Session))
    } catch {
      try { sessionStorage.removeItem(key) } catch { /* Storage is disabled. */ }
      queueMicrotask(() => setAvailable(false))
    }
  }, [key, savedRevision, survey, dirty, response, mode, device, selected, collapsedSections])

  function dispatch(action: SurveyAction) {
    setHistory(current => {
      const next = surveyReducer(current.entries[current.index], action)
      if (next === current.entries[current.index]) return current
      const entries = [...current.entries.slice(0, current.index + 1).slice(-50), next]
      return { entries, index: entries.length - 1 }
    })
  }

  function toggleSectionCollapsed(id: string) {
    collapse(current => {
      const next = new Set(current)
      if (!next.delete(id)) next.add(id)
      return next
    })
  }

  function restartResponse() {
    update(createResponse(survey.versionId, uid('response')))
    setAnswerSavedAt(null)
  }

  return {
    survey, dispatch, mode, setMode, device, setDevice, selection, collapsedSections, toggleSectionCollapsed,
    selectSection: (sectionId: string) => select({ sectionId, blockId: null }),
    selectBlock(sectionId: string, blockId: string) {
      select(current => current.sectionId === sectionId && current.blockId === blockId ? current : { sectionId, blockId })
      if (collapsedSections.has(sectionId)) toggleSectionCollapsed(sectionId)
    },
    clearSelection: () => select(empty),
    canUndo: index > 0, canRedo: index < entries.length - 1,
    undo: () => setHistory({ entries, index: Math.max(0, index - 1) }),
    redo: () => setHistory({ entries, index: Math.min(entries.length - 1, index + 1) }),
    savedRevision, dirty, available, savedAt,
    markSaved(nextRevision: number) {
      setSaved(survey)
      setRevision(nextRevision)
      setSavedAt(Date.now())
    },
    response, answerSavedAt, restartResponse, clearResponse: restartResponse,
    saveAnswer(id: string, value: AnswerValue) {
      update(current => commitAnswer(current, id, value))
      setAnswerSavedAt(Date.now())
    },
    completeResponse(outcome?: string) {
      update(current => ({ ...current, status: 'completed', outcome, updatedAt: new Date().toISOString() }))
    },
    resetEverything() {
      if (!window.confirm('Discard unsaved edits and preview answers, and return to the last saved draft?')) return
      setHistory({ entries: [savedSurvey], index: 0 })
      select(empty)
      collapse(new Set())
      setMode('builder')
      setDevice('desktop')
      restartResponse()
    },
  }
}

export type Workspace = ReturnType<typeof useWorkspace>
