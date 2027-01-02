import type {
  SurveyBlock,
  SurveyDefinition,
  SurveySection,
} from './model/survey'
import { collectFields, isInputBlock } from './model/survey'
import type { SurveyAction } from './contracts/survey-actions'
import { assignKeys } from './document'
import { uniqueKey, uid } from './utils/ids'

/**
 * Every change to the survey definition goes through this reducer. Respondent
 * answers deliberately live elsewhere: editing the document and answering the
 * survey are different systems, and mixing them is exactly the confusion this
 * prototype is trying to avoid.
 */

function moveWithin<T>(items: T[], from: number, to: number): T[] {
  if (from === to || to < 0 || to >= items.length) return items
  const next = items.slice()
  const [moved] = next.splice(from, 1)
  next.splice(to, 0, moved)
  return next
}

function mapSections(
  definition: SurveyDefinition,
  map: (section: SurveySection) => SurveySection,
): SurveyDefinition {
  return {
    ...definition,
    document: { ...definition.document, sections: definition.document.sections.map(map) },
  }
}

/** Deep-copies a block, giving it — and its field and choices — fresh identities. */
function cloneBlockWithNewIds(block: SurveyBlock, taken: Set<string>): SurveyBlock {
  if (!isInputBlock(block)) {
    return { ...block, id: uid('block') } as SurveyBlock
  }

  const interaction = block.field.interaction
  const clonedInteraction =
    interaction.kind === 'single_choice' || interaction.kind === 'multiple_choice'
      ? {
          ...interaction,
          options: interaction.options.map((option) => ({
            ...option,
            id: uid('option'),
          })),
        }
      : { ...interaction }

  return {
    ...block,
    id: uid('block'),
    field: {
      ...block.field,
      id: uid('field'),
      numericKey: undefined,
      key: uniqueKey(`${block.field.key}_copy`, taken),
      interaction: clonedInteraction,
    },
  }
}

/**
 * Removes conditions that point at a field which no longer exists, so a
 * deleted question cannot leave a question permanently invisible.
 */
function pruneDanglingConditions(definition: SurveyDefinition): SurveyDefinition {
  const liveFieldIds = new Set<string>()
  for (const section of definition.document.sections) {
    for (const block of section.blocks) {
      if (isInputBlock(block)) liveFieldIds.add(block.field.id)
    }
  }

  return mapSections(definition, (section) => ({
    ...section,
    blocks: section.blocks.map((block) => {
      if (!isInputBlock(block)) return block
      const { visibility } = block.field.behaviour
      if (visibility.mode !== 'conditional') return block
      if (liveFieldIds.has(visibility.condition.fieldId)) return block

      return {
        ...block,
        field: { ...block.field, behaviour: { visibility: { mode: 'always' } } },
      }
    }),
  }))
}

export function surveyReducer(
  state: SurveyDefinition,
  action: SurveyAction,
): SurveyDefinition {
  const updated = reduceSurvey(state, action)
  if (action.type === 'block.add' || action.type === 'block.duplicate' || action.type === 'block.updateField' || action.type === 'block.update') {
    return assignKeys(updated)
  }
  return updated
}

function reduceSurvey(state: SurveyDefinition, action: SurveyAction): SurveyDefinition {
  switch (action.type) {
    case 'survey.replace':
      return action.definition

    case 'survey.setTitle':
      return { ...state, title: action.title }

    case 'section.add': {
      const sections = state.document.sections
      const newSection: SurveySection = {
        id: uid('section'),
        title: 'New section',
        blocks: [],
      }
      const at = action.afterSectionId
        ? sections.findIndex((section) => section.id === action.afterSectionId) + 1
        : sections.length
      const next = sections.slice()
      next.splice(at, 0, newSection)
      return { ...state, document: { ...state.document, sections: next } }
    }

    case 'section.update':
      return mapSections(state, (section) =>
        section.id === action.sectionId ? { ...section, ...action.patch } : section,
      )

    case 'section.remove': {
      // The document must always retain at least one section to write into.
      if (state.document.sections.length <= 1) return state
      const sections = state.document.sections.filter(
        (section) => section.id !== action.sectionId,
      )
      return pruneDanglingConditions({
        ...state,
        document: { ...state.document, sections },
      })
    }

    case 'section.moveTo':
    case 'section.move': {
      const sections = state.document.sections
      const from = sections.findIndex((section) => section.id === action.sectionId)
      if (from === -1) return state
      const moved = moveWithin(sections, from, action.type === 'section.moveTo' ? action.index : from + action.direction)
      return moved === sections
        ? state
        : { ...state, document: { ...state.document, sections: moved } }
    }

    case 'block.add':
      return mapSections(state, (section) => {
        if (section.id !== action.sectionId) return section
        const blocks = section.blocks.slice()
        const index = Math.max(0, Math.min(action.index, blocks.length))
        const block = action.block
        if (isInputBlock(block)) {
          const taken = new Set(collectFields(state).map(field => field.key.trim()))
          const key = uniqueKey(block.field.key, taken)
          blocks.splice(index, 0, { ...block, field: { ...block.field, key } })
        } else {
          blocks.splice(index, 0, block)
        }
        return { ...section, blocks }
      })

    case 'block.update':
      return mapSections(state, (section) => ({
        ...section,
        blocks: section.blocks.map((block) =>
          block.id === action.blockId ? action.block : block,
        ),
      }))

    case 'block.updateField':
      return mapSections(state, (section) => ({
        ...section,
        blocks: section.blocks.map((block) =>
          block.id === action.blockId && isInputBlock(block)
            ? { ...block, field: { ...block.field, ...action.patch } }
            : block,
        ),
      }))

    case 'block.remove':
      return pruneDanglingConditions(
        mapSections(state, (section) => ({
          ...section,
          blocks: section.blocks.filter((block) => block.id !== action.blockId),
        })),
      )

    case 'block.duplicate':
      return mapSections(state, (section) => {
        const index = section.blocks.findIndex((block) => block.id === action.blockId)
        if (index === -1) return section
        const blocks = section.blocks.slice()
        blocks.splice(index + 1, 0, cloneBlockWithNewIds(section.blocks[index], new Set(collectFields(state).map(f => f.key))))
        return { ...section, blocks }
      })

    case 'block.move': {
      const sections = state.document.sections
      const sectionIndex = sections.findIndex((section) =>
        section.blocks.some((block) => block.id === action.blockId),
      )
      if (sectionIndex === -1) return state

      const section = sections[sectionIndex]
      const from = section.blocks.findIndex((block) => block.id === action.blockId)
      const to = from + action.direction

      // Moving past either end carries the content into the neighbouring
      // section, which makes reordering feel continuous across the document.
      if (to < 0 || to >= section.blocks.length) {
        const targetIndex = sectionIndex + action.direction
        if (targetIndex < 0 || targetIndex >= sections.length) return state

        const block = section.blocks[from]
        const nextSections = sections.slice()
        nextSections[sectionIndex] = {
          ...section,
          blocks: section.blocks.filter((item) => item.id !== action.blockId),
        }
        const target = nextSections[targetIndex]
        const targetBlocks = target.blocks.slice()
        targetBlocks.splice(action.direction === 1 ? 0 : targetBlocks.length, 0, block)
        nextSections[targetIndex] = { ...target, blocks: targetBlocks }
        return { ...state, document: { ...state.document, sections: nextSections } }
      }

      const nextSections = sections.slice()
      nextSections[sectionIndex] = {
        ...section,
        blocks: moveWithin(section.blocks, from, to),
      }
      return { ...state, document: { ...state.document, sections: nextSections } }
    }

    case 'block.moveToSection': {
      const sections = state.document.sections
      const sourceIndex = sections.findIndex((section) =>
        section.blocks.some((block) => block.id === action.blockId),
      )
      const targetIndex = sections.findIndex(
        (section) => section.id === action.targetSectionId,
      )
      if (sourceIndex === -1 || targetIndex === -1) return state

      const block = sections[sourceIndex].blocks.find(
        (item) => item.id === action.blockId,
      )
      if (!block) return state

      const nextSections = sections.slice()
      nextSections[sourceIndex] = {
        ...nextSections[sourceIndex],
        blocks: nextSections[sourceIndex].blocks.filter(
          (item) => item.id !== action.blockId,
        ),
      }
      const target = nextSections[targetIndex]
      const targetBlocks = target.blocks.slice()
      targetBlocks.splice(Math.max(0, Math.min(action.index, targetBlocks.length)), 0, block)
      nextSections[targetIndex] = { ...target, blocks: targetBlocks }
      return { ...state, document: { ...state.document, sections: nextSections } }
    }

    case 'workflow.toggleRule': {
      if (!state.workflow) return state
      return {
        ...state,
        workflow: {
          rules: state.workflow.rules.map((rule) =>
            rule.id === action.ruleId ? { ...rule, enabled: action.enabled } : rule,
          ),
        },
      }
    }

    default:
      return state
  }
}

/** Actions that should not create a new undo entry on their own. */
export function isHistoricAction(action: SurveyAction): boolean {
  return action.type !== 'survey.replace'
}
