import type { SurveyResponse } from './response'
import { isInputBlock, type SurveyDefinition } from './survey'
import { isFieldVisible } from './conditions'

export function visibleSections(survey: SurveyDefinition, response: SurveyResponse) {
  return survey.document.sections.map(section => ({
    section,
    blocks: section.blocks.filter(block => !isInputBlock(block) || isFieldVisible(block.field, response)),
  })).filter(entry => entry.blocks.length > 0)
}
