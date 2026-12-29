import { useEffect, useRef, useState } from 'react'
import {
  ChevronDown,
  Copy,
  Eye,
  GripVertical,
  MoreHorizontal,
  MoveDown,
  MoveUp,
  SlidersHorizontal,
  Star,
  Trash2,
} from 'lucide-react'

import type {
  ChoiceOption,
  InputBlock,
  MultipleChoiceInteraction,
  SingleChoiceInteraction,
  SurveyBlock,
  SurveyDefinition,
} from '../../model/survey'
import { createChoiceOption } from '../../model/survey'
import { describeBlock } from '../../model/contentCatalogue'
import { describeCondition } from '../../model/conditions'
import { AutoTextarea, IconButton } from '../shared/ui'
import { useDismissable } from '../shared/hooks'
import { cx } from '../shared/utils'
import { ContextualToolbar, ToolbarSeparator } from '../shared/ContextualToolbar'

/**
 * A single content item as it appears on the editing canvas.
 *
 * The document reads as a document: unselected content has no border, no card
 * and no chrome. Selection adds a soft outline, a small type label and the
 * contextual actions — nothing is permanently boxed.
 */
export function CanvasBlock({
  block,
  survey,
  selected,
  onSelect,
  onChange,
  onDuplicate,
  onDelete,
  onMove,
  onOpenSettings,
}: {
  block: SurveyBlock
  survey: SurveyDefinition
  selected: boolean
  onSelect: () => void
  onChange: (block: SurveyBlock) => void
  onDuplicate: () => void
  onDelete: () => void
  onMove: (direction: -1 | 1) => void
  onOpenSettings: () => void
}) {
  const descriptor = describeBlock(block)
  const rootRef = useRef<HTMLDivElement>(null)

  // When selection comes from the outline, bring the content into view. The
  // guard keeps a click inside the canvas from scrolling under the pointer.
  useEffect(() => {
    if (!selected) return
    const node = rootRef.current
    if (!node || node.contains(document.activeElement)) return

    const box = node.getBoundingClientRect()
    const offscreen = box.top < 80 || box.bottom > window.innerHeight - 40
    if (offscreen) node.scrollIntoView({ behavior: 'smooth', block: 'center' })
  }, [selected])

  return (
    <div
      ref={rootRef}
      onClick={onSelect}
      onFocusCapture={onSelect}
      className={cx(
        'group relative rounded-md px-3 py-2 transition-shadow duration-150',
        selected
          ? 'bg-primary-muted/25 shadow-selected'
          : 'hover:bg-interaction-hover-subtle',
      )}
    >
      {/* The toolbar shares this strip. On narrow screens it needs the whole
          width, so the type label steps aside rather than sitting under it. */}
      {selected && (
        <div className="ff-animate-in absolute -top-2.5 left-3 z-10 hidden items-center gap-1 sm:flex">
          <span className="rounded-xs ff-border-width-ui border-primary-border bg-card px-1.5 py-px ff-type-micro-label text-accent">
            {descriptor.label}
          </span>
        </div>
      )}

      {/* Fixed to the right gutter, but centred on the block's own height so it
          stays beside the content rather than drifting up on tall items. */}
      <div
        className={cx(
          'absolute top-1/2 -right-9 flex -translate-y-1/2 flex-col items-center gap-0.5 transition-opacity',
          selected ? 'opacity-100' : 'pointer-events-none opacity-0 group-hover:opacity-60',
        )}
      >
        <span
          aria-hidden="true"
          className="flex h-6 w-6 cursor-grab items-center justify-center text-muted-foreground"
        >
          <GripVertical className="ff-icon" />
        </span>
      </div>

      {selected && (
        <ContextualToolbar label="Content actions" className="-top-6 right-2">
          {/* Below xl the inspector is not docked, so settings are reached
              from here instead. */}
          <IconButton
            label="Settings"
            aria-haspopup="dialog"
            className="xl:hidden"
            onClick={onOpenSettings}
          >
            <SlidersHorizontal className="ff-icon-sm" />
          </IconButton>
          <ToolbarSeparator className="xl:hidden" />

          <IconButton label="Move up" onClick={() => onMove(-1)}>
            <MoveUp className="ff-icon-sm" />
          </IconButton>
          <IconButton label="Move down" onClick={() => onMove(1)}>
            <MoveDown className="ff-icon-sm" />
          </IconButton>
          <IconButton label="Duplicate" onClick={onDuplicate}>
            <Copy className="ff-icon-sm" />
          </IconButton>
          <IconButton
            label="Delete"
            className="ff-destructive-action"
            onClick={onDelete}
          >
            <Trash2 className="ff-icon-sm" />
          </IconButton>
        </ContextualToolbar>
      )}

      <BlockBody block={block} survey={survey} onChange={onChange} />
    </div>
  )
}

/* ------------------------------------------------------------------ */

function BlockBody({
  block,
  survey,
  onChange,
}: {
  block: SurveyBlock
  survey: SurveyDefinition
  onChange: (block: SurveyBlock) => void
}) {
  switch (block.type) {
    case 'heading': {
      const size =
        block.content.level === 1
          ? 'ff-type-document-heading-1'
          : block.content.level === 2
            ? 'ff-type-document-heading-2'
            : 'ff-type-document-heading-3'

      return (
        <AutoTextarea
          value={block.content.text}
          aria-label="Heading text"
          placeholder="Heading"
          onChange={(event) =>
            onChange({
              ...block,
              content: { ...block.content, text: event.target.value },
            })
          }
          className={cx(
            'w-full bg-transparent text-foreground focus:outline-none',
            'placeholder:text-muted-foreground',
            size,
          )}
        />
      )
    }

    case 'paragraph':
      return (
        <AutoTextarea
          value={block.content.text}
          aria-label="Paragraph text"
          placeholder="Write something for the respondent to read…"
          onChange={(event) =>
            onChange({ ...block, content: { text: event.target.value } })
          }
          className="w-full bg-transparent text-body text-soft-foreground placeholder:text-muted-foreground focus:outline-none"
        />
      )

    case 'notice': {
      const tones = {
        information: 'border-info-border bg-info-muted',
        warning: 'border-warning-border bg-warning-muted',
        success: 'border-success-border bg-success-muted',
      }
      const textTones = {
        information: 'text-info',
        warning: 'text-warning',
        success: 'text-success',
      }

      return (
        <div className={cx('rounded-md ff-border-width-ui px-3.5 py-3', tones[block.content.tone])}>
          <AutoTextarea
            value={block.content.title ?? ''}
            aria-label="Notice title"
            placeholder="Notice title"
            onChange={(event) =>
              onChange({
                ...block,
                content: { ...block.content, title: event.target.value },
              })
            }
            className={cx(
              'w-full bg-transparent text-ui font-semibold focus:outline-none',
              textTones[block.content.tone],
            )}
          />
          <AutoTextarea
            value={block.content.text}
            aria-label="Notice text"
            placeholder="Notice text"
            onChange={(event) =>
              onChange({
                ...block,
                content: { ...block.content, text: event.target.value },
              })
            }
            className="mt-0.5 w-full bg-transparent text-ui text-soft-foreground focus:outline-none"
          />
        </div>
      )
    }

    case 'divider':
      return (
        <div className="py-2">
          <hr className="ff-divider-top" />
        </div>
      )

    case 'image':
      return (
        <figure className="space-y-2">
          <div className="flex h-44 items-center justify-center rounded-md ff-border-width-ui border-dashed border-input bg-muted">
            <span className="text-ui-sm text-muted-foreground">
              Image placeholder — uploading is not part of this prototype
            </span>
          </div>
          <AutoTextarea
            value={block.content.caption ?? ''}
            aria-label="Image caption"
            placeholder="Add a caption"
            onChange={(event) =>
              onChange({
                ...block,
                content: { ...block.content, caption: event.target.value },
              })
            }
            className="w-full bg-transparent text-center text-ui-sm text-muted-foreground focus:outline-none"
          />
        </figure>
      )

    case 'input':
      return <InputBlockBody block={block} survey={survey} onChange={onChange} />

    default:
      return null
  }
}

/* ------------------------------------------------------------------ */

function InputBlockBody({
  block,
  survey,
  onChange,
}: {
  block: InputBlock
  survey: SurveyDefinition
  onChange: (block: SurveyBlock) => void
}) {
  const { field } = block
  const conditional = field.behaviour.visibility.mode === 'conditional'

  function updateField(patch: Partial<typeof field>) {
    onChange({ ...block, field: { ...field, ...patch } })
  }

  function updateOptions(options: ChoiceOption[]) {
    const interaction = field.interaction
    if (interaction.kind !== 'single_choice' && interaction.kind !== 'multiple_choice') {
      return
    }
    updateField({ interaction: { ...interaction, options } })
  }

  return (
    <div className="space-y-2">
      {conditional && field.behaviour.visibility.mode === 'conditional' && (
        <p className="flex items-center gap-1.5 text-caption text-muted-foreground">
          <Eye className="ff-icon-sm shrink-0" aria-hidden="true" />
          <span>
            Shown when{' '}
            <span className="font-medium text-soft-foreground">
              {describeCondition(field.behaviour.visibility.condition, survey)}
            </span>
          </span>
        </p>
      )}

      <div>
        <div className="flex items-start gap-1">
          <AutoTextarea
            value={field.prompt}
            aria-label="Question prompt"
            placeholder="Ask a question…"
            onChange={(event) => updateField({ prompt: event.target.value })}
            className="w-full bg-transparent ff-type-question text-foreground placeholder:text-muted-foreground focus:outline-none"
          />
          {field.response.required && (
            <span
              className="mt-1 text-body text-accent"
              title="This question is required"
              aria-label="Required"
            >
              *
            </span>
          )}
        </div>

        <AutoTextarea
          value={field.description ?? ''}
          aria-label="Question description"
          placeholder="Add a description (optional)"
          onChange={(event) => updateField({ description: event.target.value })}
          className="w-full bg-transparent text-ui text-soft-foreground placeholder:text-muted-foreground/70 focus:outline-none"
        />
      </div>

      <InteractionPreview
        field={field}
        onOptionsChange={updateOptions}
      />

      {field.helpText && (
        <p className="text-ui-sm text-muted-foreground">{field.helpText}</p>
      )}
    </div>
  )
}

/**
 * A non-interactive rendering of the answer control, shown at authoring time.
 *
 * Choice labels are editable directly here because that is the single most
 * common authoring edit; everything else is configured in the inspector.
 */
function InteractionPreview({
  field,
  onOptionsChange,
}: {
  field: InputBlock['field']
  onOptionsChange: (options: ChoiceOption[]) => void
}) {
  const interaction = field.interaction

  const ghostInput =
    'pointer-events-none w-full rounded-md ff-border-control bg-muted px-3 py-2 text-ui text-muted-foreground select-none'

  switch (interaction.kind) {
    case 'text':
      return (
        <div className={ghostInput}>
          {interaction.placeholder ?? 'Short answer'}
        </div>
      )

    case 'long_text':
      return (
        <div className={cx(ghostInput, 'min-h-20')}>
          {interaction.placeholder ?? 'Long answer'}
        </div>
      )

    case 'number':
      return (
        <div className="flex max-w-56 items-center gap-2">
          <div className={ghostInput}>{interaction.placeholder ?? '0'}</div>
          {interaction.suffix && (
            <span className="shrink-0 text-ui text-muted-foreground">
              {interaction.suffix}
            </span>
          )}
        </div>
      )

    case 'date':
      return <div className={cx(ghostInput, 'max-w-56')}>dd / mm / yyyy</div>

    case 'single_choice':
    case 'multiple_choice':
      return (
        <EditableChoices
          interaction={interaction}
          onOptionsChange={onOptionsChange}
        />
      )

    case 'rating': {
      const values = Array.from(
        { length: Math.max(0, interaction.max - interaction.min + 1) },
        (_, index) => interaction.min + index,
      )
      return (
        <div className="space-y-1.5 select-none">
          <div className="flex flex-wrap gap-1.5">
            {values.map((value) => (
              <span
                key={value}
                className="flex h-10 min-w-10 items-center justify-center rounded-md ff-border-control bg-card px-2 text-ui text-soft-foreground"
              >
                {interaction.presentation === 'stars' ? (
                  <Star className="ff-icon text-muted-foreground" aria-hidden="true" />
                ) : interaction.presentation === 'faces' ? (
                  FACE_LABELS[Math.min(value - interaction.min, FACE_LABELS.length - 1)]
                ) : (
                  value
                )}
              </span>
            ))}
          </div>
          {(interaction.minLabel || interaction.maxLabel) && (
            <div className="flex justify-between text-caption text-muted-foreground">
              <span>{interaction.minLabel}</span>
              <span>{interaction.maxLabel}</span>
            </div>
          )}
        </div>
      )
    }

    case 'slider':
      return (
        <div className="space-y-1.5 select-none">
          <div className="relative h-1.5 rounded-full bg-border">
            <div className="absolute top-1/2 left-1/2 h-4 w-4 -translate-x-1/2 -translate-y-1/2 rounded-full ff-border-primary-emphasis bg-card" />
          </div>
          <div className="flex justify-between text-caption text-muted-foreground">
            <span>{interaction.minLabel ?? interaction.min}</span>
            <span>{interaction.maxLabel ?? interaction.max}</span>
          </div>
        </div>
      )

    default:
      return null
  }
}

const FACE_LABELS = ['☹️', '🙁', '😐', '🙂', '😀']

/** Inline choice editing: rename, add and remove options without leaving the document. */
function EditableChoices({
  interaction,
  onOptionsChange,
}: {
  interaction: SingleChoiceInteraction | MultipleChoiceInteraction
  onOptionsChange: (options: ChoiceOption[]) => void
}) {
  const multiple = interaction.kind === 'multiple_choice'
  const presentation: string = interaction.presentation

  function rename(id: string, label: string) {
    onOptionsChange(
      interaction.options.map((option) =>
        option.id === id ? { ...option, label } : option,
      ),
    )
  }

  function remove(id: string) {
    if (interaction.options.length <= 1) return
    onOptionsChange(interaction.options.filter((option) => option.id !== id))
  }

  function add() {
    const label = `Option ${interaction.options.length + 1}`
    onOptionsChange([
      ...interaction.options,
      createChoiceOption(label, interaction.options),
    ])
  }

  if (presentation === 'dropdown') {
    return (
      <div className="pointer-events-none flex max-w-72 items-center justify-between rounded-md ff-border-control bg-muted px-3 py-2 text-ui text-muted-foreground select-none">
        <span>Choose one…</span>
        <ChevronDown className="ff-icon" aria-hidden="true" />
      </div>
    )
  }

  const isCards = presentation === 'cards'
  const isPills = presentation === 'pills'

  return (
    <div className={cx(isPills ? 'flex flex-wrap gap-2' : 'space-y-1.5')}>
      {interaction.options.map((option) => (
        <div
          key={option.id}
          className={cx(
            'group/option flex items-center gap-2.5',
            isCards && 'rounded-md ff-border-control bg-card px-3 py-2.5',
            isPills && 'rounded-full ff-border-control bg-card px-3 py-1',
            !isCards && !isPills && 'py-0.5',
          )}
        >
          {!isPills && (
            <span
              aria-hidden="true"
              className={cx(
                'h-4 w-4 shrink-0 ff-border-control bg-card',
                multiple ? 'rounded-xs' : 'rounded-full',
              )}
            />
          )}
          <input
            type="text"
            value={option.label}
            aria-label="Choice label"
            onChange={(event) => rename(option.id, event.target.value)}
            className={cx(
              'min-w-0 flex-1 bg-transparent text-ui text-foreground focus:outline-none',
              isPills && 'w-24 flex-none',
            )}
            size={isPills ? Math.max(option.label.length, 4) : undefined}
          />
          {interaction.options.length > 1 && (
            <IconButton
              label={`Remove choice ${option.label}`}
              className="opacity-0 group-hover/option:opacity-100 focus-visible:opacity-100"
              onClick={(event) => {
                event.stopPropagation()
                remove(option.id)
              }}
            >
              <Trash2 className="ff-icon-sm" />
            </IconButton>
          )}
        </div>
      ))}

      <button
        type="button"
        onClick={(event) => {
          event.stopPropagation()
          add()
        }}
        className="text-ui-sm font-medium text-accent hover:text-primary-saturated hover:underline"
      >
        + Add choice
      </button>
    </div>
  )
}

/** A small overflow menu, used where horizontal space is tight. */
export function BlockActionMenu({
  onDuplicate,
  onDelete,
}: {
  onDuplicate: () => void
  onDelete: () => void
}) {
  const [open, setOpen] = useState(false)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const containerRef = useDismissable(open, () => setOpen(false), triggerRef)

  return (
    <div className="relative">
      <IconButton
        label="More actions"
        aria-expanded={open}
        aria-haspopup="menu"
        onClick={() => setOpen((value) => !value)}
      >
        <MoreHorizontal className="ff-icon" />
      </IconButton>
      {open && (
        <div
          ref={containerRef}
          role="menu"
          className="ff-animate-pop absolute top-full right-0 z-30 mt-1 w-40 overflow-hidden rounded-md ff-border-subtle bg-card py-1 shadow-lg"
        >
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              setOpen(false)
              onDuplicate()
            }}
            className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-ui text-foreground hover:bg-muted"
          >
            <Copy className="ff-icon-sm" aria-hidden="true" />
            Duplicate
          </button>
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              setOpen(false)
              onDelete()
            }}
            className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-ui text-destructive hover:bg-destructive-muted"
          >
            <Trash2 className="ff-icon-sm" aria-hidden="true" />
            Delete
          </button>
        </div>
      )}
    </div>
  )
}
