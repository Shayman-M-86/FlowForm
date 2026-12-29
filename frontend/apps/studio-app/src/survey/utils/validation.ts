import type { SurveyField } from '../model/survey'
import type { AnswerValue } from '../model/response'
import { isAnswerEmpty } from '../model/response'

/**
 * Deliberately light validation. It exists to demonstrate that the response
 * contract — not the renderer — decides what a valid answer is. It is not a
 * production validator.
 */

const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/
const URL_PATTERN = /^https?:\/\/[^\s.]+\.[^\s]+$/i
const PHONE_PATTERN = /^[+()\-\s\d]{6,}$/

export function validateAnswer(field: SurveyField, value: AnswerValue): string | null {
  const { required, validation } = field.response

  if (isAnswerEmpty(value)) {
    return required ? 'This question needs an answer.' : null
  }

  if (!validation) return null

  if (typeof value === 'string' && !Array.isArray(value)) {
    if (validation.minLength !== undefined && value.length < validation.minLength) {
      return `Please use at least ${validation.minLength} characters.`
    }
    if (validation.maxLength !== undefined && value.length > validation.maxLength) {
      return `Please use no more than ${validation.maxLength} characters.`
    }
    if (validation.format === 'email' && !EMAIL_PATTERN.test(value)) {
      return 'Please enter a valid email address.'
    }
    if (validation.format === 'url' && !URL_PATTERN.test(value)) {
      return 'Please enter a valid web address, starting with http:// or https://'
    }
    if (validation.format === 'phone' && !PHONE_PATTERN.test(value)) {
      return 'Please enter a valid phone number.'
    }
  }

  if (typeof value === 'number') {
    if (validation.min !== undefined && value < validation.min) {
      return `Please enter ${validation.min} or more.`
    }
    if (validation.max !== undefined && value > validation.max) {
      return `Please enter ${validation.max} or less.`
    }
    if (field.response.type === 'integer' && !Number.isInteger(value)) {
      return 'Please enter a whole number.'
    }
  }

  if (Array.isArray(value)) {
    if (validation.minSelections !== undefined && value.length < validation.minSelections) {
      return `Please choose at least ${validation.minSelections}.`
    }
    if (validation.maxSelections !== undefined && value.length > validation.maxSelections) {
      return `Please choose no more than ${validation.maxSelections}.`
    }
  }

  return null
}
