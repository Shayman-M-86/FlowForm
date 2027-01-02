import type {
  SurveyBlock,
  SurveyDefinition,
  SurveyField,
  SurveySection,
} from '../model/survey'
import type { BlockId, RuleId, SectionId } from '../utils/ids'

/** Temporary authoring command contract consumed by SurveyBuilder. */
export type SurveyAction =
  | { type: 'survey.setTitle'; title: string }
  | { type: 'survey.replace'; definition: SurveyDefinition }
  | { type: 'section.add'; afterSectionId?: SectionId }
  | {
      type: 'section.update'
      sectionId: SectionId
      patch: Partial<Omit<SurveySection, 'id' | 'blocks'>>
    }
  | { type: 'section.remove'; sectionId: SectionId }
  | { type: 'section.moveTo'; sectionId: SectionId; index: number }
  | { type: 'section.move'; sectionId: SectionId; direction: -1 | 1 }
  | { type: 'block.add'; sectionId: SectionId; index: number; block: SurveyBlock }
  | { type: 'block.update'; blockId: BlockId; block: SurveyBlock }
  | { type: 'block.updateField'; blockId: BlockId; patch: Partial<SurveyField> }
  | { type: 'block.remove'; blockId: BlockId }
  | { type: 'block.duplicate'; blockId: BlockId }
  | { type: 'block.move'; blockId: BlockId; direction: -1 | 1 }
  | {
      type: 'block.moveToSection'
      blockId: BlockId
      targetSectionId: SectionId
      index: number
    }
  | { type: 'workflow.toggleRule'; ruleId: RuleId; enabled: boolean }
