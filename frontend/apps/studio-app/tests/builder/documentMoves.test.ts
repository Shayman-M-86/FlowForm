import { expect, it } from 'vitest'
import { destinationIndex } from '../../src/survey/builder/useDocumentDrag'
import { deserialize, repairDefaultKeys, serialize } from '../../src/survey/document'
import { collectFields } from '../../src/survey/model/survey'
import { surveyReducer } from '../../src/survey/surveyReducer'
import { createBlock } from '../../src/survey/model/contentCatalogue'

it.each([
  [3, 0, 2],
  [0, 2, 0],
  [2, 1, 1],
  [2, -1, 2],
])('maps gap %i and source %i to insertion index %i', (gap, source, expected) => {
  expect(destinationIndex(gap, source)).toBe(expected)
})

it('moves an existing question between sections without changing its identity or the previous draft', () => {
  const draft = deserialize({ title: 'Test', sections: [
    { id: 'a', title: 'A', blocks: [] },
    { id: 'b', title: 'B', blocks: [] },
  ] }, '1')
  const [a, b] = draft.document.sections
  const added = surveyReducer(draft, { type: 'block.add', sectionId: a.id, index: 0, block: createBlock('text')! })
  const question = added.document.sections[0].blocks[0]
  const moved = surveyReducer(added, { type: 'block.moveToSection', blockId: question.id, targetSectionId: b.id, index: 0 })
  expect(added.document.sections[0].blocks).toEqual([question])
  expect(moved.document.sections[0].blocks).toEqual([])
  expect(moved.document.sections[1].blocks[0]).toBe(question)
  const reordered = surveyReducer(moved, { type: 'section.moveTo', sectionId: b.id, index: 0 })
  expect(reordered.document.sections.map(section => section.id)).toEqual([b.id, a.id])
  expect(reordered.document.sections[0].blocks[0]).toBe(question)
})

it('keeps export keys unique across sections and repairs old tab drafts without replacing custom keys', () => {
  let draft = deserialize({ title: 'Test', sections: [
    { id: 'a', title: 'A', blocks: [] },
    { id: 'b', title: 'B', blocks: [] },
  ] }, '1')
  for (const i of [0, 1, 1]) {
    draft = surveyReducer(draft, { type: 'block.add', sectionId: draft.document.sections[i].id, index: 0, block: createBlock('text')! })
  }
  const fields = collectFields(draft)
  expect(fields.map(f => f.key)).toEqual(['new_question', 'new_question_3', 'new_question_2'])
  fields[1].key = 'new_question'
  repairDefaultKeys(draft)
  expect(serialize(draft)).toEqual(serialize(deserialize(serialize(draft), '1')))
  expect(fields.map(f => f.key)).toEqual(['new_question', 'new_question_3', 'new_question_2'])
  fields[0].key = 'custom'
  fields[1].key = ' custom '
  expect(() => serialize(draft)).toThrow('Export key “custom” is already used')
})
