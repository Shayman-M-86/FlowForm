import type { SurveyContent, SurveyField as ApiField, SurveySection as ApiSection, WorkflowRule } from '@/api/generated/schema'
import type { SurveyDefinition, SurveyField, SurveyBlock, VisibilityCondition, ChoiceOption, InteractionDefinition } from './model/survey'
import { collectFields, hasOptions } from './model/survey'
import type { SurveyResponse } from './model/response'
import { isAnswerEmpty } from './model/response'
import { isFieldVisible } from './model/conditions'
import { isTypedUlid, uid, uniqueKey } from './utils/ids'

type ApiBlock = ApiSection['blocks'][number]
type Field = SurveyField & { numericKey?: number }
type Option = ChoiceOption & { numericKey?: number }
type Condition = WorkflowRule['when']

// Keep the published document's integer keys on reorder and on subsequent draft saves.
// New keys are scoped to the version (options are scoped to their own field).
function keys(items: (Field | Option)[], first: number) {
  const used = new Set(items.map(item => item.numericKey))
  let next = first
  return new Map<string, number>(items.map(item => {
    while (used.has(next)) next++
    const key = item.numericKey ?? next++
    used.add(key)
    return [item.id, key]
  }))
}

function options(field: SurveyField) {
  return hasOptions(field.interaction) ? field.interaction.options : []
}

// Older tab drafts reused the catalogue default for every question.
export function repairDefaultKeys(survey: SurveyDefinition) {
  const fields = collectFields(survey)
  const defaults = fields.filter(field => field.key === 'new_question')
  const taken = new Set(fields.map(field => field.key.trim()))
  for (const field of defaults.slice(1)) {
    field.key = uniqueKey(field.key, taken)
    taken.add(field.key)
  }
}

// Allocate keys when a question or choice enters the draft so a later move
// cannot change the meaning of previously saved answers and conditions.
export function assignKeys(survey: SurveyDefinition): SurveyDefinition {
  const fieldKeys = keys(collectFields(survey), 1)
  const sections = survey.document.sections.map(section => ({
    ...section,
    blocks: section.blocks.map(block => {
      if (block.type !== 'input') return block
      const field = block.field
      const interaction = field.interaction
      const numericKey = fieldKeys.get(field.id)!
      if (!hasOptions(interaction)) return { ...block, field: { ...field, numericKey } }
      const optionKeys = keys(interaction.options, 0)
      const options = interaction.options.map(option => ({ ...option, numericKey: optionKeys.get(option.id)! }))
      return { ...block, field: { ...field, numericKey, interaction: { ...interaction, options } } }
    }),
  }))
  return { ...survey, document: { ...survey.document, sections } }
}

export function serialize(survey: SurveyDefinition): SurveyContent {
  const fields = collectFields(survey)
  const taken = new Set<string>()
  for (const field of fields) {
    const key = field.key.trim()
    if (!key) throw Error(`Enter an export key for “${field.prompt}”.`)
    if (taken.has(key)) throw Error(`Export key “${key}” is already used. Choose a unique key for “${field.prompt}”.`)
    taken.add(key)
  }
  const fieldKeys = keys(fields, 1)
  function condition(c: VisibilityCondition): Condition {
    const field = fields.find(f => f.id === c.fieldId)
    if (!field) throw Error('A condition references a missing question.')
    const fieldKey = fieldKeys.get(field.id)!
    if (c.operator === 'is_empty') return { not: { operator: 'is_answered', fieldKey } }
    if (c.operator === 'is_answered') return { operator: c.operator, fieldKey }
    if (c.value == null) throw Error('Set a comparison value before saving.')
    const value = keys(options(field), 0).get(String(c.value)) ?? c.value
    return { fieldKey, operator: c.operator, value }
  }

  function input(field: SurveyField): ApiField {
    const i = field.interaction
    const spec = field.response
    const v = spec.validation
    const min = v?.minLength ?? v?.minSelections ?? v?.min
    const max = v?.maxLength ?? v?.maxSelections ?? v?.max
    const visibility = field.behaviour.visibility
    const result = {
      id: field.key.trim(), key: fieldKeys.get(field.id)!, prompt: field.prompt,
      description: field.description || field.helpText || undefined,
      behaviour: { visibility: visibility.mode === 'always' ? visibility : { mode: 'conditional' as const, condition: condition(visibility.condition) } },
    }
    const required = spec.required
    if (hasOptions(i)) {
      const optionKeys = keys(i.options, 0)
      const choices = i.options.map(o => ({ id: o.key, label: o.label, key: optionKeys.get(o.id)! }))
      if (i.kind === 'single_choice') return { ...result, interaction: { kind: i.kind, options: choices, presentation: i.presentation === 'pills' ? 'buttons' : i.presentation }, answerSpec: { type: 'choice', required } }
      return { ...result, interaction: { kind: i.kind, options: choices, presentation: i.presentation === 'checkbox' ? 'checkboxes' : i.presentation === 'pills' ? 'buttons' : 'cards' }, answerSpec: { type: 'choice_set', required, min, max } }
    }
    if (i.kind === 'text' || i.kind === 'long_text') return { ...result, interaction: { kind: i.kind === 'text' ? 'short_text' : 'long_text', placeholder: i.placeholder }, answerSpec: { type: 'string', required, min, max } }
    if (i.kind === 'date') return { ...result, interaction: { kind: 'date' }, answerSpec: { type: 'date', required } }
    const interaction: ApiField['interaction'] = i.kind === 'number'
      ? { kind: 'number', prefix: i.prefix, suffix: i.suffix }
      : { kind: 'rating', presentation: i.kind === 'slider' ? 'slider' : i.presentation === 'stars' ? 'stars' : 'scale', prefix: i.minLabel, suffix: i.maxLabel }
    return { ...result, interaction, answerSpec: { type: spec.type === 'decimal' ? 'number' : 'integer', required,
      min: i.kind === 'number' ? min : i.min, max: i.kind === 'number' ? max : i.max } }
  }
  function block(b: SurveyBlock): ApiBlock {
    if (b.type === 'input') return { ...b, field: input(b.field) }
    if (b.type === 'image') throw Error('Remove preview-only image placeholders before saving or publishing.')
    if (b.type === 'notice') return { ...b, content: { ...b.content, title: b.content.title || 'Notice', tone: b.content.tone === 'information' ? 'info' : b.content.tone } }
    return b
  }
  return {
    title: survey.title,
    sections: survey.document.sections.map(s => ({ ...s, blocks: s.blocks.map(block) })),
    workflow: survey.workflow && { rules: survey.workflow.rules.map(rule => ({ ...rule, when: condition(rule.when) })) },
  }
}

export function deserialize(content: SurveyContent, versionId: string, projectName = ''): SurveyDefinition {
  const fields = content.sections.flatMap(s => s.blocks.flatMap(b => b.type === 'input' ? [b.field] : []))
  const ids = new Map(fields.map(f => [f.key, uid('field')]))
  const optionIds = new Map(fields.map(f => [f.key, new Map('options' in f.interaction ? f.interaction.options.map(o => [o.key, uid('option')] as const) : [])]))
  function condition(c: Condition): VisibilityCondition {
    const empty = 'not' in c
    const test = 'not' in c ? c.not : c
    if (!('fieldKey' in test) || (empty && test.operator !== 'is_answered')) throw Error('This editor cannot represent a compound condition.')
    const fieldId = ids.get(test.fieldKey)
    if (!fieldId) throw Error('Unknown condition field')
    const value = 'value' in test ? test.value : undefined
    return { fieldId, operator: empty ? 'is_empty' : test.operator, value: typeof value === 'number' ? optionIds.get(test.fieldKey)?.get(value) ?? value : value === undefined ? undefined : String(value) }
  }
  function input(f: ApiField): Field {
    const i = f.interaction, spec = f.answerSpec
    const min = 'min' in spec && typeof spec.min === 'number' ? spec.min : undefined
    const max = 'max' in spec && typeof spec.max === 'number' ? spec.max : undefined
    const visibility = f.behaviour?.visibility
    let interaction: InteractionDefinition
    switch (i.kind) {
      case 'short_text': interaction = { kind: 'text', presentation: 'plain', placeholder: i.placeholder ?? undefined }; break
      case 'long_text': interaction = { kind: 'long_text', rows: 4, placeholder: i.placeholder ?? undefined }; break
      case 'single_choice':
      case 'multiple_choice': {
        const choices = i.options.map(o => ({ id: optionIds.get(f.key)!.get(o.key)!, key: o.id, numericKey: o.key, label: o.label }))
        interaction = i.kind === 'single_choice'
          ? { kind: i.kind, presentation: i.presentation === 'buttons' ? 'pills' : i.presentation ?? 'radio', options: choices }
          : { kind: i.kind, presentation: i.presentation === 'buttons' ? 'pills' : i.presentation === 'cards' ? 'cards' : 'checkbox', options: choices }
        break
      }
      case 'number': interaction = { kind: i.kind, prefix: i.prefix ?? undefined, suffix: i.suffix ?? undefined }; break
      case 'date': interaction = { kind: 'date' }; break
      case 'rating': {
        const bounds = { min: min ?? 1, max: max ?? 5, minLabel: i.prefix ?? undefined, maxLabel: i.suffix ?? undefined }
        interaction = i.presentation === 'slider' ? { ...bounds, kind: 'slider', step: 1, showValue: true } : { ...bounds, kind: 'rating', presentation: i.presentation === 'stars' ? 'stars' : 'numbers' }
        break
      }
      default: throw Error('This interaction is unavailable in the editor.')
    }
    if (spec.type === 'boolean' || spec.type === 'matching') throw Error('Unsupported answer type')
    return {
      id: ids.get(f.key)!, key: f.id, numericKey: f.key, prompt: f.prompt, description: f.description ?? undefined, interaction,
      response: { type: spec.type === 'number' ? 'decimal' : spec.type, required: spec.required, validation: spec.type === 'string' ? { minLength: min, maxLength: max } : spec.type === 'choice_set' ? { minSelections: min, maxSelections: max } : { min, max } },
      behaviour: { visibility: visibility?.mode === 'conditional' ? { mode: 'conditional', condition: condition(visibility.condition) } : { mode: 'always' } },
    }
  }
  function block(b: ApiBlock): SurveyBlock {
    const id = isTypedUlid(b.id, 'block') ? b.id : uid('block')
    if (b.type === 'input') return { id, type: 'input', field: input(b.field) }
    if (b.type === 'heading') return { id, type: 'heading', content: { text: b.content.text, level: b.content.level as 1 | 2 | 3 } }
    if (b.type === 'notice') return { id, type: 'notice', content: { ...b.content, tone: b.content.tone === 'info' || b.content.tone === 'error' ? 'information' : b.content.tone } }
    return { ...b, id }
  }
  return { id: versionId, versionId, projectName, title: content.title, status: 'draft',
    document: { sections: content.sections.map(s => ({ id: isTypedUlid(s.id, 'section') ? s.id : uid('section'), title: s.title, description: s.description ?? undefined, blocks: s.blocks.map(block) })) },
    workflow: content.workflow ? { rules: content.workflow.rules.map(r => ({ ...r, id: isTypedUlid(r.id, 'rule') ? r.id : uid('rule'), when: condition(r.when) })) } : undefined,
  }
}

export function snapshot(survey: SurveyDefinition, response: SurveyResponse) {
  const fields = collectFields(survey)
  return response.answers.flatMap((record): object[] => {
    const field = fields.find(f => f.id === record.fieldId) as Field | undefined
    if (!field || !isFieldVisible(field, response)) return []
    const field_key = field.numericKey
    if (field_key == null) throw Error('The published field has no key.')
    if (isAnswerEmpty(record.value)) return [{ field_key, state: 'cleared', type: 'cleared' }]
    function optionKey(id: string) {
      const item = options(field!).find(o => o.id === id) as Option | undefined
      if (item?.numericKey == null) throw Error('Invalid choice')
      return item.numericKey
    }
    const type = field.response.type === 'decimal' ? 'number' : field.response.type
    const answer_value = type === 'choice' ? optionKey(String(record.value))
      : Array.isArray(record.value) ? record.value.map(optionKey) : record.value
    return [{ field_key, state: 'answered', type, answer_value }]
  })
}
