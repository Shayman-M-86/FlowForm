import type { AnswerValue, SurveyResponse } from '../model/response'
import type { SurveyDefinition } from '../model/survey'
import type { SurveyAction } from './survey-actions'

export type BuilderView = 'builder' | 'preview'
export type PreviewDevice = 'desktop' | 'mobile'

export interface BuilderSelection {
  sectionId: string | null
  blockId: string | null
}

/**
 * Host adapter contract for the portable authoring surface.
 *
 * It intentionally describes only what the builder renders or invokes. The
 * prototype's local-storage store structurally satisfies it, while FlowForm
 * can later adapt its real commands and definition model at this boundary.
 */
export interface SurveyBuilderController {
  survey: SurveyDefinition
  selection: BuilderSelection
  collapsedSections: ReadonlySet<string>
  dispatch: (action: SurveyAction) => void
  selectBlock: (sectionId: string, blockId: string) => void
  selectSection: (sectionId: string) => void
  clearSelection: () => void
  toggleSectionCollapsed: (sectionId: string) => void
}

/**
 * Host adapter contract for the portable respondent surface.
 * Persistence, routing, project context, and theme ownership stay outside.
 */
export interface FormFillerController {
  survey: SurveyDefinition
  response: SurveyResponse
  saveAnswer: (fieldId: string, value: AnswerValue) => void
  completeResponse: (outcome?: string) => void
  /** Optional because a production respondent session may not permit restart. */
  restartResponse?: () => void
  answerSavedAt: number | null
}
