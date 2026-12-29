/**
 * The survey definition model.
 *
 * The authoring mental model is: Survey -> Sections -> Ordered content.
 * Internally each item of content is a "block"; the word "block" is kept out
 * of the user interface deliberately.
 *
 * Interactive content is NOT modelled as a hierarchy of question classes.
 * Instead an input block owns a field with four independent concerns:
 *
 *   Content       what the respondent reads
 *   Interaction   how the respondent enters an answer (and how it looks)
 *   Response      what value the answer contract stores
 *   Behaviour     when the input applies, and what makes it valid
 *
 * A rating is therefore not a species of question. It is an interaction that
 * happens to produce a bounded integer, and its presentation (numbers, stars,
 * faces) can change without altering the stored response contract.
 */

import { isTypedUlid, slugifyKey, uid, uniqueKey } from '../utils/ids'
import type { BlockId, FieldId, OptionId, RuleId, SectionId } from '../utils/ids'

export type SurveyStatus = 'draft' | 'published'

/* ------------------------------------------------------------------ */
/* Choices                                                             */
/* ------------------------------------------------------------------ */

/**
 * A choice has an identity that is separate from its label. Answers store
 * `id`, never `label`, so renaming "Yes" to "Yes, currently" cannot silently
 * rewrite what previous respondents said.
 */
export interface ChoiceOption {
  numericKey?: number
  id: OptionId
  /** Stable, human-readable value for exports and integrations. */
  key: string
  label: string
  description?: string
}

/** Creates an option with an immutable identity and a unique readable key. */
export function createChoiceOption(
  label: string,
  existing: readonly ChoiceOption[] = [],
): ChoiceOption {
  const taken = new Set(existing.map((option) => option.key))
  return {
    id: uid('option'),
    key: uniqueKey(slugifyKey(label, 'option'), taken),
    label,
  }
}

/* ------------------------------------------------------------------ */
/* Interactions — how an answer is entered and presented               */
/* ------------------------------------------------------------------ */

export type TextPresentation = 'plain' | 'email' | 'phone' | 'url'
export type SingleChoicePresentation = 'radio' | 'pills' | 'cards' | 'dropdown'
export type MultipleChoicePresentation = 'checkbox' | 'cards' | 'pills'
export type RatingPresentation = 'numbers' | 'stars' | 'faces'

export interface TextInteraction {
  kind: 'text'
  presentation: TextPresentation
  placeholder?: string
}

export interface LongTextInteraction {
  kind: 'long_text'
  placeholder?: string
  rows: number
}

export interface NumberInteraction {
  kind: 'number'
  placeholder?: string
  /** Rendered inside the field, e.g. "cigarettes". Presentation only. */
  suffix?: string
  prefix?: string
}

export interface SingleChoiceInteraction {
  kind: 'single_choice'
  presentation: SingleChoicePresentation
  options: ChoiceOption[]
}

export interface MultipleChoiceInteraction {
  kind: 'multiple_choice'
  presentation: MultipleChoicePresentation
  options: ChoiceOption[]
}

export interface RatingInteraction {
  kind: 'rating'
  presentation: RatingPresentation
  min: number
  max: number
  minLabel?: string
  maxLabel?: string
}

export interface SliderInteraction {
  kind: 'slider'
  min: number
  max: number
  step: number
  showValue: boolean
  minLabel?: string
  maxLabel?: string
}

export interface DateInteraction {
  kind: 'date'
}

export type InteractionDefinition =
  | TextInteraction
  | LongTextInteraction
  | NumberInteraction
  | SingleChoiceInteraction
  | MultipleChoiceInteraction
  | RatingInteraction
  | SliderInteraction
  | DateInteraction

export type InteractionKind = InteractionDefinition['kind']

/* ------------------------------------------------------------------ */
/* Response contract — what the answer actually stores                 */
/* ------------------------------------------------------------------ */

export type ResponseValueType =
  | 'string'
  | 'integer'
  | 'decimal'
  | 'date'
  | 'choice'
  | 'choice_set'

export interface ValidationDefinition {
  min?: number
  max?: number
  minSelections?: number
  maxSelections?: number
  minLength?: number
  maxLength?: number
  /** A light format hint, not a production validator. */
  format?: 'email' | 'url' | 'phone'
}

/**
 * Deliberately redundant with the interaction: the contract stays explicit so
 * a future server could validate a submission without knowing anything about
 * how the question was rendered.
 */
export interface ResponseDefinition {
  type: ResponseValueType
  required: boolean
  validation?: ValidationDefinition
}

/* ------------------------------------------------------------------ */
/* Behaviour — when the input applies                                  */
/* ------------------------------------------------------------------ */

export type ConditionOperator =
  | 'equals'
  | 'not_equals'
  | 'contains'
  | 'is_answered'
  | 'is_empty'
  | 'greater_than'
  | 'less_than'

export interface VisibilityCondition {
  /** The field whose answer is being tested. */
  fieldId: FieldId
  operator: ConditionOperator
  /** A choice id for choice fields, a number for numeric, a string otherwise. */
  value?: string | number
}

export interface BehaviourDefinition {
  visibility:
    | { mode: 'always' }
    | { mode: 'conditional'; condition: VisibilityCondition }
}

/* ------------------------------------------------------------------ */
/* Fields and blocks                                                   */
/* ------------------------------------------------------------------ */

export interface SurveyField {
  numericKey?: number
  id: FieldId
  /** A stable, human-readable export key, e.g. "smoking_status". */
  key: string
  prompt: string
  description?: string
  helpText?: string
  interaction: InteractionDefinition
  response: ResponseDefinition
  behaviour: BehaviourDefinition
}

export interface BaseBlock {
  id: BlockId
}

export interface HeadingBlock extends BaseBlock {
  type: 'heading'
  content: { text: string; level: 1 | 2 | 3 }
}

export interface ParagraphBlock extends BaseBlock {
  type: 'paragraph'
  content: { text: string }
}

export interface NoticeBlock extends BaseBlock {
  type: 'notice'
  content: {
    tone: 'information' | 'warning' | 'success'
    title?: string
    text: string
  }
}

export interface DividerBlock extends BaseBlock {
  type: 'divider'
}

export interface ImageBlock extends BaseBlock {
  type: 'image'
  content: { src?: string; alt: string; caption?: string }
}

export interface InputBlock extends BaseBlock {
  type: 'input'
  field: SurveyField
}

export type SurveyBlock =
  | HeadingBlock
  | ParagraphBlock
  | NoticeBlock
  | DividerBlock
  | ImageBlock
  | InputBlock

export type BlockType = SurveyBlock['type']

/* ------------------------------------------------------------------ */
/* Document, workflow, survey                                          */
/* ------------------------------------------------------------------ */

export interface SurveySection {
  id: SectionId
  title: string
  description?: string
  blocks: SurveyBlock[]
}

export interface SurveyDocument {
  sections: SurveySection[]
}

/**
 * Global workflow behaviour is intentionally separate from the local
 * behaviour that belongs to an individual input. Only one rule shape is
 * modelled here — enough to show the seam without building an engine.
 */
export interface WorkflowRule {
  id: RuleId
  enabled: boolean
  when: VisibilityCondition
  /** Ends the response early with a recorded outcome. */
  outcome: string
}

export interface WorkflowDefinition {
  rules: WorkflowRule[]
}

export interface SurveyDefinition {
  id: string
  versionId: string
  title: string
  status: SurveyStatus
  projectName: string
  document: SurveyDocument
  workflow?: WorkflowDefinition
}

/* ------------------------------------------------------------------ */
/* Narrow helpers                                                      */
/* ------------------------------------------------------------------ */

export function isInputBlock(block: SurveyBlock): block is InputBlock {
  return block.type === 'input'
}

export function hasOptions(
  interaction: InteractionDefinition,
): interaction is SingleChoiceInteraction | MultipleChoiceInteraction {
  return (
    interaction.kind === 'single_choice' || interaction.kind === 'multiple_choice'
  )
}

/** Every field in the document, in document order. */
export function collectFields(definition: SurveyDefinition): SurveyField[] {
  const fields: SurveyField[] = []
  for (const section of definition.document.sections) {
    for (const block of section.blocks) {
      if (isInputBlock(block)) fields.push(block.field)
    }
  }
  return fields
}

export interface DocumentIdIssue {
  kind: 'invalid' | 'duplicate'
  type: 'section' | 'block' | 'field' | 'option' | 'rule'
  id: string
}

/** Validates typed-ID shape and document-wide uniqueness before publication. */
export function validateDocumentIds(definition: SurveyDefinition): DocumentIdIssue[] {
  const issues: DocumentIdIssue[] = []
  const seen = new Map<DocumentIdIssue['type'], Set<string>>()

  function check(type: DocumentIdIssue['type'], id: string) {
    if (!isTypedUlid(id, type)) issues.push({ kind: 'invalid', type, id })
    const ids = seen.get(type) ?? new Set<string>()
    if (ids.has(id)) issues.push({ kind: 'duplicate', type, id })
    ids.add(id)
    seen.set(type, ids)
  }

  for (const section of definition.document.sections) {
    check('section', section.id)
    for (const block of section.blocks) {
      check('block', block.id)
      if (!isInputBlock(block)) continue
      check('field', block.field.id)
      if (hasOptions(block.field.interaction)) {
        for (const option of block.field.interaction.options) check('option', option.id)
      }
    }
  }

  for (const rule of definition.workflow?.rules ?? []) check('rule', rule.id)
  return issues
}

export function findField(
  definition: SurveyDefinition,
  fieldId: string,
): SurveyField | undefined {
  return collectFields(definition).find((field) => field.id === fieldId)
}

export function findBlock(
  definition: SurveyDefinition,
  blockId: string,
): { block: SurveyBlock; sectionId: string } | undefined {
  for (const section of definition.document.sections) {
    const block = section.blocks.find((candidate) => candidate.id === blockId)
    if (block) return { block, sectionId: section.id }
  }
  return undefined
}
