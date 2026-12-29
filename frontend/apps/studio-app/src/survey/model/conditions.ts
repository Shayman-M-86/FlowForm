import type {
  ConditionOperator,
  SurveyDefinition,
  SurveyField,
  VisibilityCondition,
} from './survey'
import { collectFields, hasOptions } from './survey'
import type { AnswerValue, SurveyResponse } from './response'
import { getAnswerValue, isAnswerEmpty } from './response'

export const CONDITION_OPERATOR_LABELS: Record<ConditionOperator, string> = {
  equals: 'is',
  not_equals: 'is not',
  contains: 'includes',
  is_answered: 'is answered',
  is_empty: 'is not answered',
  greater_than: 'is greater than',
  less_than: 'is less than',
}

/** Operators that need no right-hand value. */
export function operatorTakesValue(operator: ConditionOperator): boolean {
  return operator !== 'is_answered' && operator !== 'is_empty'
}

/** The operators that make sense for the field being tested. */
export function operatorsForField(field: SurveyField | undefined): ConditionOperator[] {
  if (!field) return ['equals', 'not_equals', 'is_answered', 'is_empty']

  switch (field.interaction.kind) {
    case 'single_choice':
      return ['equals', 'not_equals', 'is_answered', 'is_empty']
    case 'multiple_choice':
      return ['contains', 'is_answered', 'is_empty']
    case 'number':
    case 'rating':
    case 'slider':
      return ['equals', 'not_equals', 'greater_than', 'less_than', 'is_answered', 'is_empty']
    default:
      return ['equals', 'not_equals', 'is_answered', 'is_empty']
  }
}

function toNumber(value: AnswerValue): number | null {
  if (typeof value === 'number') return value
  if (typeof value === 'string' && value.trim() !== '') {
    const parsed = Number(value)
    return Number.isNaN(parsed) ? null : parsed
  }
  return null
}

export function evaluateCondition(
  condition: VisibilityCondition,
  response: SurveyResponse,
): boolean {
  const actual = getAnswerValue(response, condition.fieldId)
  const expected = condition.value

  switch (condition.operator) {
    case 'is_answered':
      return !isAnswerEmpty(actual)

    case 'is_empty':
      return isAnswerEmpty(actual)

    case 'equals':
      if (Array.isArray(actual)) return actual.length === 1 && actual[0] === expected
      if (isAnswerEmpty(actual)) return false
      return String(actual) === String(expected)

    case 'not_equals':
      // An unanswered question does not satisfy "is not X": we only hide or
      // show on evidence, never on absence.
      if (isAnswerEmpty(actual)) return false
      if (Array.isArray(actual)) return !actual.includes(String(expected))
      return String(actual) !== String(expected)

    case 'contains':
      if (Array.isArray(actual)) return actual.includes(String(expected))
      if (isAnswerEmpty(actual)) return false
      return String(actual).includes(String(expected))

    case 'greater_than': {
      const left = toNumber(actual)
      const right = toNumber(expected ?? null)
      return left !== null && right !== null && left > right
    }

    case 'less_than': {
      const left = toNumber(actual)
      const right = toNumber(expected ?? null)
      return left !== null && right !== null && left < right
    }

    default:
      return true
  }
}

/**
 * Whether a field is currently visible.
 *
 * Note the deliberate simplification: a condition depending on a field that is
 * itself hidden is still evaluated against whatever that field last held. The
 * prototype keeps hidden answers rather than clearing them, and the data
 * inspector surfaces them so the behaviour is visible rather than mysterious.
 */
export function isFieldVisible(field: SurveyField, response: SurveyResponse): boolean {
  const { visibility } = field.behaviour
  if (visibility.mode === 'always') return true
  return evaluateCondition(visibility.condition, response)
}

/** A human-readable summary such as: Do you currently smoke? is Yes */
export function describeCondition(
  condition: VisibilityCondition,
  definition: SurveyDefinition,
): string {
  const field = collectFields(definition).find((item) => item.id === condition.fieldId)
  const subject = field ? field.prompt : 'a deleted question'
  const operator = CONDITION_OPERATOR_LABELS[condition.operator]

  if (!operatorTakesValue(condition.operator)) return `${subject} ${operator}`

  let displayValue = String(condition.value ?? '')
  if (field && hasOptions(field.interaction)) {
    const option = field.interaction.options.find((item) => item.id === condition.value)
    if (option) displayValue = option.label
  }

  return `${subject} ${operator} ${displayValue}`
}

/**
 * Fields that may legally be referenced by another field's condition: only
 * those appearing earlier in the document, which keeps conditions acyclic by
 * construction without needing a cycle detector.
 */
export function fieldsAvailableAsConditionSource(
  definition: SurveyDefinition,
  targetFieldId: string,
): SurveyField[] {
  const fields = collectFields(definition)
  const index = fields.findIndex((field) => field.id === targetFieldId)
  return index === -1 ? fields : fields.slice(0, index)
}
