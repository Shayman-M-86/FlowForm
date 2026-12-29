import { it, expect } from 'vitest'
import { assignKeys, serialize, deserialize, snapshot } from '@/survey/document'
import { createResponse, commitAnswer } from '@/survey/model/response'
import { collectFields } from '@/survey/model/survey'
import type { SurveyContent } from '@/api/generated/schema'

const content: SurveyContent = {
  title: 'Your experience',
  sections: [{ id: 'main', title: 'Details', blocks: [
    { id: 'first', type: 'input', field: { id: 'contact', key: 52, prompt: 'Contact me?',
      interaction: { kind: 'single_choice', options: [{ id: 'yes', key: 12, label: 'Yes' }, { id: 'no', key: 3, label: 'No' }] },
      answerSpec: { type: 'choice', required: true } } },
    { id: 'second', type: 'input', field: { id: 'email', key: 31, prompt: 'Email',
      interaction: { kind: 'short_text' }, answerSpec: { type: 'string', required: false },
      behaviour: { visibility: { mode: 'conditional', condition: { fieldKey: 52, operator: 'equals', value: 12 } } } } },
  ] }],
}

it('preserves numeric keys, branch conditions and typed values through the editor and filler', () => {
  const definition = deserialize(content, 'draft')
  const [choice, text] = collectFields(definition)
  if (choice.interaction.kind !== 'single_choice') throw Error('missing choice')
  const [yes, no] = choice.interaction.options
  choice.interaction.options.reverse()
  const saved = serialize(definition)
  expect(saved.sections[0].blocks[1]).toMatchObject({ field: { key: 31, behaviour: { visibility: { condition: { fieldKey: 52, value: 12 } } } } })
  const answer = commitAnswer(createResponse('draft', 'local'), choice.id, yes.id)
  const filled = commitAnswer(answer, text.id, 'test@example.com')
  expect(snapshot(definition, filled)).toEqual([
    { type: 'choice', state: 'answered', field_key: 52, answer_value: 12 },
    { type: 'string', state: 'answered', field_key: 31, answer_value: 'test@example.com' },
  ])
  expect(snapshot(definition, commitAnswer(filled, choice.id, no.id))).toEqual([
    { type: 'choice', state: 'answered', field_key: 52, answer_value: 3 },
  ])
  expect(snapshot(definition, commitAnswer(answer, choice.id, null))).toEqual([
    { type: 'cleared', state: 'cleared', field_key: 52 },
  ])
})

it('round trips an unanswered condition with the API negation alias', () => {
  const draft = deserialize(content, 'draft')
  const [choice, email] = collectFields(draft)
  email.behaviour.visibility = { mode: 'conditional', condition: { fieldId: choice.id, operator: 'is_empty' } }
  const saved = serialize(draft)
  expect(saved.sections[0].blocks[1]).toMatchObject({
    field: { behaviour: { visibility: { condition: { not: { fieldKey: 52, operator: 'is_answered' } } } } },
  })
  expect(serialize(deserialize(saved, 'draft'))).toEqual(saved)
})

it('keeps keys assigned to new fields and choices across moves', () => {
  const draft = deserialize(content, 'draft')
  const [choice, email] = collectFields(draft)
  choice.numericKey = undefined
  email.numericKey = undefined
  if (choice.interaction.kind !== 'single_choice') throw Error('missing choice')
  for (const option of choice.interaction.options) option.numericKey = undefined
  const keyed = assignKeys(draft)
  const interaction = collectFields(keyed)[0].interaction
  if (interaction.kind !== 'single_choice') throw Error('missing choice')
  interaction.options.reverse()
  keyed.document.sections[0].blocks.reverse()
  expect(serialize(keyed).sections[0].blocks).toMatchObject([
    { field: { key: 2 } },
    { field: { key: 1, interaction: { options: [{ key: 1 }, { key: 0 }] } } },
  ])
})
