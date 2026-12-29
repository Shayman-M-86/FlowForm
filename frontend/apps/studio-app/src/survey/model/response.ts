/**
 * The response model.
 *
 * The survey definition is document-shaped. A response is deliberately NOT:
 * it is a flat set of answer records keyed by stable field ids. Answers are
 * never stored by block position, section index, label, or prompt text, so
 * editing the document cannot silently move or rewrite collected data.
 *
 * Each answer carries its own revision counter and commit timestamp, which
 * tracks local edits. The respondent page writes complete snapshots in order.
 */

export type ResponseStatus = 'in_progress' | 'completed'

/** A choice id, a set of choice ids, a number, a string, or an ISO date. */
export type AnswerValue = string | number | string[] | null

export interface AnswerRecord {
  fieldId: string
  /** Kept as `unknown` in spirit; narrowed to the values this prototype emits. */
  value: AnswerValue
  revision: number
  committedAt: string
}

export interface SurveyResponse {
  id: string
  /** Binds collected data to the exact definition version that produced it. */
  surveyVersionId: string
  status: ResponseStatus
  startedAt: string
  updatedAt: string
  answers: AnswerRecord[]
  /** Set when a global workflow rule ended the response early. */
  outcome?: string
}

export function createResponse(surveyVersionId: string, id: string): SurveyResponse {
  const now = new Date().toISOString()
  return {
    id,
    surveyVersionId,
    status: 'in_progress',
    startedAt: now,
    updatedAt: now,
    answers: [],
  }
}

export function getAnswer(
  response: SurveyResponse,
  fieldId: string,
): AnswerRecord | undefined {
  return response.answers.find((answer) => answer.fieldId === fieldId)
}

export function getAnswerValue(
  response: SurveyResponse,
  fieldId: string,
): AnswerValue {
  return getAnswer(response, fieldId)?.value ?? null
}

/**
 * Commit a single answer.
 *
 * Only the affected record changes: its revision increments and its commit
 * timestamp moves. This is the whole point of the exercise — a respondent
 * editing one answer must not rewrite the rest of the response.
 */
export function commitAnswer(
  response: SurveyResponse,
  fieldId: string,
  value: AnswerValue,
): SurveyResponse {
  const now = new Date().toISOString()
  const existing = getAnswer(response, fieldId)

  const answers = existing
    ? response.answers.map((answer) =>
        answer.fieldId === fieldId
          ? { ...answer, value, revision: answer.revision + 1, committedAt: now }
          : answer,
      )
    : [
        ...response.answers,
        { fieldId, value, revision: 1, committedAt: now },
      ]

  return { ...response, answers, updatedAt: now }
}

export function isAnswerEmpty(value: AnswerValue): boolean {
  if (value === null || value === undefined) return true
  if (typeof value === 'string') return value.trim() === ''
  if (Array.isArray(value)) return value.length === 0
  return false
}
