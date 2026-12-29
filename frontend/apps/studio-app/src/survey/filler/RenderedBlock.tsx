import { AlertCircle, Info } from 'lucide-react'

import type { SurveyBlock, SurveyField } from '../model/survey'
import type { AnswerValue } from '../model/response'
import { AnswerControl } from './AnswerControl'
import { cx } from '../components/shared/utils'

/**
 * One piece of content as the respondent sees it.
 *
 * Questions are not wrapped in decorative cards; separation comes from
 * spacing and typography, which keeps a long survey from looking like a wall
 * of boxes.
 */
export function RenderedBlock({
  block,
  value,
  error,
  onChange,
}: {
  block: SurveyBlock
  value: AnswerValue
  error: string | null
  onChange: (value: AnswerValue) => void
}) {
  switch (block.type) {
    case 'heading': {
      const Tag = (`h${block.content.level + 1}` as 'h2' | 'h3' | 'h4')
      const size =
        block.content.level === 1
          ? 'ff-type-document-heading-1'
          : block.content.level === 2
            ? 'ff-type-document-heading-2'
            : 'ff-type-document-heading-3'
      return <Tag className={cx('text-foreground', size)}>{block.content.text}</Tag>
    }

    case 'paragraph':
      return (
        <p className="text-body-lg text-soft-foreground">{block.content.text}</p>
      )

    case 'notice': {
      const tones = {
        information: {
          box: 'border-info-border bg-info-muted',
          text: 'text-info',
          Icon: Info,
        },
        warning: {
          box: 'border-warning-border bg-warning-muted',
          text: 'text-warning',
          Icon: AlertCircle,
        },
        success: {
          box: 'border-success-border bg-success-muted',
          text: 'text-success',
          Icon: Info,
        },
      }
      const tone = tones[block.content.tone]
      const Icon = tone.Icon

      return (
        <div className={cx('flex gap-3 rounded-md ff-border-width-ui px-4 py-3.5', tone.box)}>
          <Icon className={cx('mt-0.5 ff-icon-lg shrink-0', tone.text)} aria-hidden="true" />
          <div className="min-w-0">
            {block.content.title && (
              <p className={cx('text-body font-semibold', tone.text)}>
                {block.content.title}
              </p>
            )}
            <p className="text-body text-soft-foreground">
              {block.content.text}
            </p>
          </div>
        </div>
      )
    }

    case 'divider':
      return <hr className="ff-divider-top" />

    case 'image':
      return (
        <figure>
          <div className="flex h-48 items-center justify-center rounded-md ff-border-subtle bg-muted">
            <span className="px-4 text-center text-ui text-muted-foreground">
              {block.content.alt || 'Image'}
            </span>
          </div>
          {block.content.caption && (
            <figcaption className="mt-2 text-center text-ui text-muted-foreground">
              {block.content.caption}
            </figcaption>
          )}
        </figure>
      )

    case 'input':
      return (
        <Question
          field={block.field}
          value={value}
          error={error}
          onChange={onChange}
        />
      )

    default:
      return null
  }
}

function Question({
  field,
  value,
  error,
  onChange,
}: {
  field: SurveyField
  value: AnswerValue
  error: string | null
  onChange: (value: AnswerValue) => void
}) {
  const controlId = `field-${field.id}`
  const descriptionId = field.description ? `${controlId}-description` : undefined
  const helpId = field.helpText ? `${controlId}-help` : undefined
  const errorId = error ? `${controlId}-error` : undefined

  const describedBy =
    [descriptionId, helpId, errorId].filter(Boolean).join(' ') || undefined

  // Grouped controls carry their own labelling, so a plain <label> would be
  // wrong for them.
  const isGrouped =
    field.interaction.kind === 'single_choice' ||
    field.interaction.kind === 'multiple_choice' ||
    field.interaction.kind === 'rating'

  const PromptTag = isGrouped ? 'p' : 'label'

  return (
    <div className="ff-animate-in scroll-mt-24">
      <PromptTag
        id={`${controlId}-prompt`}
        {...(isGrouped ? {} : { htmlFor: controlId })}
        className="block ff-type-question text-foreground"
      >
        {field.prompt}
        {field.response.required && (
          <span className="ml-1 text-accent" aria-hidden="true">
            *
          </span>
        )}
        {field.response.required && <span className="sr-only"> (required)</span>}
      </PromptTag>

      {field.description && (
        <p id={descriptionId} className="mt-1 text-body text-soft-foreground">
          {field.description}
        </p>
      )}

      <div className="mt-3">
        <AnswerControl
          field={field}
          value={value}
          onChange={onChange}
          invalid={Boolean(error)}
          describedBy={describedBy}
        />
      </div>

      {field.helpText && !error && (
        <p id={helpId} className="mt-2 text-ui text-muted-foreground">
          {field.helpText}
        </p>
      )}

      {error && (
        <p
          id={errorId}
          role="alert"
          className="mt-2 flex items-start gap-1.5 text-ui font-medium text-destructive"
        >
          <AlertCircle className="mt-0.5 ff-icon shrink-0" aria-hidden="true" />
          {error}
        </p>
      )}
    </div>
  )
}
