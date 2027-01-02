import {
  AlignLeft,
  Calendar,
  CheckSquare,
  CircleDot,
  FileSignature,
  Grid3x3,
  Hash,
  Heading,
  Image,
  Info,
  ListOrdered,
  Minus,
  Paperclip,
  Repeat,
  SlidersHorizontal,
  Star,
  Type,
  type LucideIcon,
} from 'lucide-react'

import { createChoiceOption, type SurveyBlock } from './survey'
import { uid } from '../utils/ids'

/**
 * A single catalogue drives the Add Content menu, the outline icons and block
 * creation, so a new content type cannot be half-registered.
 *
 * Authors pick a concrete interaction ("Rating") directly. They never choose
 * "Question" and then a question family — the family hierarchy does not exist.
 */

export type ContentTypeId =
  // Information
  | 'heading'
  | 'paragraph'
  | 'notice'
  | 'divider'
  | 'image'
  // Questions
  | 'text'
  | 'long_text'
  | 'number'
  | 'single_choice'
  | 'multiple_choice'
  | 'rating'
  | 'slider'
  | 'date'
  // Advanced
  | 'file_upload'
  | 'matrix'
  | 'ranking'
  | 'repeating_group'
  | 'signature'

export type ContentGroup = 'Information' | 'Questions' | 'Advanced'

export interface ContentTypeDescriptor {
  id: ContentTypeId
  label: string
  description: string
  group: ContentGroup
  icon: LucideIcon
  keywords: string[]
  /**
   * Advanced types are listed but not implemented. They are shown as clearly
   * disabled rather than as controls that appear to work and silently do
   * nothing.
   */
  available: boolean
}

export const CONTENT_TYPES: ContentTypeDescriptor[] = [
  {
    id: 'heading',
    label: 'Heading',
    description: 'A section or topic title',
    group: 'Information',
    icon: Heading,
    keywords: ['title', 'header'],
    available: true,
  },
  {
    id: 'paragraph',
    label: 'Paragraph',
    description: 'Explanatory text for the respondent',
    group: 'Information',
    icon: AlignLeft,
    keywords: ['text', 'body', 'description'],
    available: true,
  },
  {
    id: 'notice',
    label: 'Notice',
    description: 'Highlighted information, warning or confirmation',
    group: 'Information',
    icon: Info,
    keywords: ['callout', 'warning', 'alert', 'privacy'],
    available: true,
  },
  {
    id: 'divider',
    label: 'Divider',
    description: 'A visual break between content',
    group: 'Information',
    icon: Minus,
    keywords: ['separator', 'rule', 'line'],
    available: true,
  },
  {
    id: 'image',
    label: 'Image',
    description: 'Preview only · remove before saving',
    group: 'Information',
    icon: Image,
    keywords: ['picture', 'photo', 'figure'],
    available: true,
  },
  {
    id: 'text',
    label: 'Text input',
    description: 'A short written answer',
    group: 'Questions',
    icon: Type,
    keywords: ['short', 'string', 'name', 'email'],
    available: true,
  },
  {
    id: 'long_text',
    label: 'Long text',
    description: 'A longer written answer',
    group: 'Questions',
    icon: AlignLeft,
    keywords: ['paragraph', 'comment', 'feedback', 'textarea'],
    available: true,
  },
  {
    id: 'number',
    label: 'Number',
    description: 'A numeric answer with optional limits',
    group: 'Questions',
    icon: Hash,
    keywords: ['numeric', 'count', 'integer', 'quantity'],
    available: true,
  },
  {
    id: 'single_choice',
    label: 'Single choice',
    description: 'Choose one option',
    group: 'Questions',
    icon: CircleDot,
    keywords: ['radio', 'one', 'select', 'dropdown', 'pills', 'cards'],
    available: true,
  },
  {
    id: 'multiple_choice',
    label: 'Multiple choice',
    description: 'Choose any number of options',
    group: 'Questions',
    icon: CheckSquare,
    keywords: ['checkbox', 'many', 'multi', 'select'],
    available: true,
  },
  {
    id: 'rating',
    label: 'Rating',
    description: 'A bounded score shown as numbers, stars or faces',
    group: 'Questions',
    icon: Star,
    keywords: ['score', 'stars', 'nps', 'scale', 'satisfaction'],
    available: true,
  },
  {
    id: 'slider',
    label: 'Slider',
    description: 'A value chosen along a range',
    group: 'Questions',
    icon: SlidersHorizontal,
    keywords: ['range', 'scale', 'pain', 'severity'],
    available: true,
  },
  {
    id: 'date',
    label: 'Date',
    description: 'A calendar date',
    group: 'Questions',
    icon: Calendar,
    keywords: ['calendar', 'day', 'birthday', 'when'],
    available: true,
  },
  {
    id: 'file_upload',
    label: 'File upload',
    description: 'Attach a document or image',
    group: 'Advanced',
    icon: Paperclip,
    keywords: ['attachment', 'document'],
    available: false,
  },
  {
    id: 'matrix',
    label: 'Matrix',
    description: 'A grid of related questions',
    group: 'Advanced',
    icon: Grid3x3,
    keywords: ['grid', 'table', 'likert'],
    available: false,
  },
  {
    id: 'ranking',
    label: 'Ranking',
    description: 'Put options in order of preference',
    group: 'Advanced',
    icon: ListOrdered,
    keywords: ['order', 'rank', 'priority'],
    available: false,
  },
  {
    id: 'repeating_group',
    label: 'Repeating group',
    description: 'Repeat a set of questions for each item',
    group: 'Advanced',
    icon: Repeat,
    keywords: ['loop', 'roster', 'multiple'],
    available: false,
  },
  {
    id: 'signature',
    label: 'Signature',
    description: 'Capture a drawn signature',
    group: 'Advanced',
    icon: FileSignature,
    keywords: ['sign', 'consent'],
    available: false,
  },
]

export const CONTENT_GROUPS: ContentGroup[] = ['Information', 'Questions', 'Advanced']

export function describeBlock(block: SurveyBlock): ContentTypeDescriptor {
  const id: ContentTypeId =
    block.type === 'input' ? (block.field.interaction.kind as ContentTypeId) : block.type
  return CONTENT_TYPES.find((type) => type.id === id) ?? CONTENT_TYPES[0]
}

/* ------------------------------------------------------------------ */
/* Block creation                                                      */
/* ------------------------------------------------------------------ */

function choice(label: string) {
  return createChoiceOption(label)
}

/**
 * Creates a new block of the requested type with sensible, realistic defaults.
 * The response contract is always written explicitly alongside the interaction.
 */
export function createBlock(type: ContentTypeId): SurveyBlock | null {
  const id = uid('block')
  const fieldId = uid('field')

  switch (type) {
    case 'heading':
      return { id, type: 'heading', content: { text: 'New heading', level: 2 } }

    case 'paragraph':
      return {
        id,
        type: 'paragraph',
        content: { text: 'Write an explanation for the respondent here.' },
      }

    case 'notice':
      return {
        id,
        type: 'notice',
        content: {
          tone: 'information',
          title: 'Please note',
          text: 'Use a notice to draw attention to something important.',
        },
      }

    case 'divider':
      return { id, type: 'divider' }

    case 'image':
      return {
        id,
        type: 'image',
        content: { alt: 'Descriptive text for this image', caption: 'Image caption' },
      }

    case 'text':
      return {
        id,
        type: 'input',
        field: {
          id: fieldId,
          key: 'new_question',
          prompt: 'Untitled question',
          interaction: { kind: 'text', presentation: 'plain' },
          response: { type: 'string', required: false, validation: { maxLength: 200 } },
          behaviour: { visibility: { mode: 'always' } },
        },
      }

    case 'long_text':
      return {
        id,
        type: 'input',
        field: {
          id: fieldId,
          key: 'new_question',
          prompt: 'Untitled question',
          interaction: { kind: 'long_text', rows: 4 },
          response: { type: 'string', required: false, validation: { maxLength: 1000 } },
          behaviour: { visibility: { mode: 'always' } },
        },
      }

    case 'number':
      return {
        id,
        type: 'input',
        field: {
          id: fieldId,
          key: 'new_question',
          prompt: 'Untitled question',
          interaction: { kind: 'number' },
          response: { type: 'integer', required: false, validation: { min: 0 } },
          behaviour: { visibility: { mode: 'always' } },
        },
      }

    case 'single_choice':
      return {
        id,
        type: 'input',
        field: {
          id: fieldId,
          key: 'new_question',
          prompt: 'Untitled question',
          interaction: {
            kind: 'single_choice',
            presentation: 'radio',
            options: [choice('Option one'), choice('Option two')],
          },
          response: { type: 'choice', required: false },
          behaviour: { visibility: { mode: 'always' } },
        },
      }

    case 'multiple_choice':
      return {
        id,
        type: 'input',
        field: {
          id: fieldId,
          key: 'new_question',
          prompt: 'Untitled question',
          interaction: {
            kind: 'multiple_choice',
            presentation: 'checkbox',
            options: [choice('Option one'), choice('Option two')],
          },
          response: { type: 'choice_set', required: false },
          behaviour: { visibility: { mode: 'always' } },
        },
      }

    case 'rating':
      return {
        id,
        type: 'input',
        field: {
          id: fieldId,
          key: 'new_question',
          prompt: 'Untitled question',
          interaction: {
            kind: 'rating',
            presentation: 'numbers',
            min: 1,
            max: 5,
            minLabel: 'Poor',
            maxLabel: 'Excellent',
          },
          response: { type: 'integer', required: false, validation: { min: 1, max: 5 } },
          behaviour: { visibility: { mode: 'always' } },
        },
      }

    case 'slider':
      return {
        id,
        type: 'input',
        field: {
          id: fieldId,
          key: 'new_question',
          prompt: 'Untitled question',
          interaction: {
            kind: 'slider',
            min: 0,
            max: 10,
            step: 1,
            showValue: true,
            minLabel: 'Low',
            maxLabel: 'High',
          },
          response: { type: 'integer', required: false, validation: { min: 0, max: 10 } },
          behaviour: { visibility: { mode: 'always' } },
        },
      }

    case 'date':
      return {
        id,
        type: 'input',
        field: {
          id: fieldId,
          key: 'new_question',
          prompt: 'Untitled question',
          interaction: { kind: 'date' },
          response: { type: 'date', required: false },
          behaviour: { visibility: { mode: 'always' } },
        },
      }

    default:
      // Advanced types are not implemented in this prototype.
      return null
  }
}

export function searchContent(query: string) {
  const needle = query.trim().toLowerCase()
  if (!needle) return CONTENT_TYPES

  return CONTENT_TYPES.filter((type) => {
    const haystack = [type.label, type.description, type.group, ...type.keywords]
      .join(' ')
      .toLowerCase()
    return haystack.includes(needle)
  })
}
