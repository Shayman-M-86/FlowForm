import { Trash2 } from 'lucide-react'

import type {
  ChoiceOption,
  InputBlock,
  InteractionDefinition,
} from '../../model/survey'
import { createChoiceOption } from '../../model/survey'
import type { SurveyBuilderController } from '../../contracts/surfaces'
import { Button, Field, IconButton, SegmentedControl } from '../shared/ui'
import { cx, inputClass } from '../shared/utils'

/**
 * The "Answer" panel: how the answer is entered and what it stores.
 *
 * Presentation controls sit right next to the response contract so the
 * separation is obvious: changing a rating from numbers to stars, or a single
 * choice from radios to cards, never changes the stored value.
 */
export function AnswerPanel({
  block,
  store,
}: {
  block: InputBlock
  store: SurveyBuilderController
}) {
  const { dispatch } = store
  const { field } = block

  function setInteraction(interaction: InteractionDefinition) {
    dispatch({ type: 'block.updateField', blockId: block.id, patch: { interaction } })
  }

  function setValidation(patch: Record<string, number | string | undefined>) {
    dispatch({
      type: 'block.updateField',
      blockId: block.id,
      patch: {
        response: {
          ...field.response,
          validation: { ...field.response.validation, ...patch },
        },
      },
    })
  }

  const interaction = field.interaction

  return (
    <div className="space-y-5">
      <ResponseContractNote type={field.response.type} kind={interaction.kind} />

      {interaction.kind === 'text' && (
        <>
          <Field
            label="Input mode"
            hint="A presentation and keyboard hint. The stored value is always a string."
          >
            <SegmentedControl
              name="text-presentation"
              label="Text input mode"
              value={interaction.presentation}
              onChange={(value) => {
                const presentation = value as typeof interaction.presentation
                setInteraction({ ...interaction, presentation })
                setValidation({
                  format:
                    presentation === 'plain'
                      ? undefined
                      : (presentation as 'email' | 'phone' | 'url'),
                })
              }}
              options={[
                { value: 'plain', label: 'Plain' },
                { value: 'email', label: 'Email' },
                { value: 'phone', label: 'Phone' },
                { value: 'url', label: 'URL' },
              ]}
            />
          </Field>
          <Field label="Placeholder" htmlFor="text-placeholder">
            <input
              id="text-placeholder"
              type="text"
              className={inputClass}
              value={interaction.placeholder ?? ''}
              onChange={(event) =>
                setInteraction({ ...interaction, placeholder: event.target.value })
              }
            />
          </Field>
          <NumberPair
            label="Length limits"
            minLabel="Minimum characters"
            maxLabel="Maximum characters"
            min={field.response.validation?.minLength}
            max={field.response.validation?.maxLength}
            onChange={(min, max) => setValidation({ minLength: min, maxLength: max })}
          />
        </>
      )}

      {interaction.kind === 'long_text' && (
        <>
          <Field label="Placeholder" htmlFor="longtext-placeholder">
            <input
              id="longtext-placeholder"
              type="text"
              className={inputClass}
              value={interaction.placeholder ?? ''}
              onChange={(event) =>
                setInteraction({ ...interaction, placeholder: event.target.value })
              }
            />
          </Field>
          <Field label="Visible rows" htmlFor="longtext-rows">
            <input
              id="longtext-rows"
              type="number"
              min={2}
              max={20}
              className={inputClass}
              value={interaction.rows}
              onChange={(event) =>
                setInteraction({
                  ...interaction,
                  rows: Number(event.target.value) || 4,
                })
              }
            />
          </Field>
          <NumberPair
            label="Length limits"
            minLabel="Minimum characters"
            maxLabel="Maximum characters"
            min={field.response.validation?.minLength}
            max={field.response.validation?.maxLength}
            onChange={(min, max) => setValidation({ minLength: min, maxLength: max })}
          />
        </>
      )}

      {interaction.kind === 'number' && (
        <>
          <Field label="Stored as">
            <SegmentedControl
              name="number-type"
              label="Numeric response type"
              value={field.response.type === 'decimal' ? 'decimal' : 'integer'}
              onChange={(value) =>
                dispatch({
                  type: 'block.updateField',
                  blockId: block.id,
                  patch: {
                    response: {
                      ...field.response,
                      type: value as 'integer' | 'decimal',
                    },
                  },
                })
              }
              options={[
                { value: 'integer', label: 'Whole number' },
                { value: 'decimal', label: 'Decimal' },
              ]}
            />
          </Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Prefix" htmlFor="number-prefix">
              <input
                id="number-prefix"
                type="text"
                className={inputClass}
                value={interaction.prefix ?? ''}
                onChange={(event) =>
                  setInteraction({ ...interaction, prefix: event.target.value })
                }
              />
            </Field>
            <Field label="Suffix" htmlFor="number-suffix">
              <input
                id="number-suffix"
                type="text"
                className={inputClass}
                value={interaction.suffix ?? ''}
                onChange={(event) =>
                  setInteraction({ ...interaction, suffix: event.target.value })
                }
              />
            </Field>
          </div>
          <NumberPair
            label="Allowed range"
            minLabel="Minimum"
            maxLabel="Maximum"
            min={field.response.validation?.min}
            max={field.response.validation?.max}
            onChange={(min, max) => setValidation({ min, max })}
          />
        </>
      )}

      {(interaction.kind === 'single_choice' ||
        interaction.kind === 'multiple_choice') && (
        <>
          <Field
            label="Presentation"
            hint={
              interaction.kind === 'single_choice'
                ? 'The stored value stays a single choice id.'
                : 'The stored value stays an array of choice ids.'
            }
          >
            <SegmentedControl
              name="choice-presentation"
              label="Choice presentation"
              value={interaction.presentation}
              onChange={(value) =>
                setInteraction({
                  ...interaction,
                  presentation: value as never,
                })
              }
              options={
                interaction.kind === 'single_choice'
                  ? [
                      { value: 'radio', label: 'Radio' },
                      { value: 'pills', label: 'Pills' },
                      { value: 'cards', label: 'Cards' },
                      { value: 'dropdown', label: 'Dropdown' },
                    ]
                  : [
                      { value: 'checkbox', label: 'Checkbox' },
                      { value: 'cards', label: 'Cards' },
                      { value: 'pills', label: 'Pills' },
                    ]
              }
            />
          </Field>

          <ChoiceEditor
            options={interaction.options}
            onChange={(options) => setInteraction({ ...interaction, options })}
          />

          {interaction.kind === 'multiple_choice' && (
            <NumberPair
              label="Selection limits"
              minLabel="Minimum choices"
              maxLabel="Maximum choices"
              min={field.response.validation?.minSelections}
              max={field.response.validation?.maxSelections}
              onChange={(min, max) =>
                setValidation({ minSelections: min, maxSelections: max })
              }
            />
          )}
        </>
      )}

      {interaction.kind === 'rating' && (
        <>
          <Field
            label="Presentation"
            hint="All three styles store the same integer."
          >
            <SegmentedControl
              name="rating-presentation"
              label="Rating presentation"
              value={interaction.presentation}
              onChange={(value) =>
                setInteraction({
                  ...interaction,
                  presentation: value as typeof interaction.presentation,
                })
              }
              options={[
                { value: 'numbers', label: 'Numbers' },
                { value: 'stars', label: 'Stars' },
                { value: 'faces', label: 'Faces' },
              ]}
            />
          </Field>
          <NumberPair
            label="Scale"
            minLabel="Lowest value"
            maxLabel="Highest value"
            min={interaction.min}
            max={interaction.max}
            onChange={(min, max) => {
              const nextMin = min ?? 1
              const nextMax = Math.max(nextMin, max ?? 5)
              setInteraction({ ...interaction, min: nextMin, max: nextMax })
              setValidation({ min: nextMin, max: nextMax })
            }}
          />
          <LabelPair
            minLabel={interaction.minLabel}
            maxLabel={interaction.maxLabel}
            onChange={(minLabel, maxLabel) =>
              setInteraction({ ...interaction, minLabel, maxLabel })
            }
          />
        </>
      )}

      {interaction.kind === 'slider' && (
        <>
          <NumberPair
            label="Range"
            minLabel="Minimum"
            maxLabel="Maximum"
            min={interaction.min}
            max={interaction.max}
            onChange={(min, max) => {
              const nextMin = min ?? 0
              const nextMax = Math.max(nextMin + 1, max ?? 10)
              setInteraction({ ...interaction, min: nextMin, max: nextMax })
              setValidation({ min: nextMin, max: nextMax })
            }}
          />
          <Field label="Step" htmlFor="slider-step">
            <input
              id="slider-step"
              type="number"
              min={0.01}
              step="any"
              className={inputClass}
              value={interaction.step}
              onChange={(event) =>
                setInteraction({
                  ...interaction,
                  step: Number(event.target.value) || 1,
                })
              }
            />
          </Field>
          <LabelPair
            minLabel={interaction.minLabel}
            maxLabel={interaction.maxLabel}
            onChange={(minLabel, maxLabel) =>
              setInteraction({ ...interaction, minLabel, maxLabel })
            }
          />
          <label className="flex cursor-pointer items-center gap-2.5">
            <input
              type="checkbox"
              className="h-4 w-4 accent-primary"
              checked={interaction.showValue}
              onChange={(event) =>
                setInteraction({ ...interaction, showValue: event.target.checked })
              }
            />
            <span className="text-ui text-foreground">Show the current value</span>
          </label>
        </>
      )}

      {interaction.kind === 'date' && (
        <p className="text-ui-sm text-muted-foreground">
          The respondent picks a calendar date. The stored value is an ISO date
          string such as <span className="font-mono text-caption">2026-07-31</span>.
        </p>
      )}
    </div>
  )
}

/* ------------------------------------------------------------------ */

function ResponseContractNote({
  type,
  kind,
}: {
  type: string
  kind: string
}) {
  return (
    <div className="ff-panel-inset">
      <p className="text-caption text-muted-foreground">
        The <span className="font-medium text-soft-foreground">{kind.replace('_', ' ')}</span>{' '}
        interaction produces a response of type{' '}
        <span className="font-mono text-caption text-accent">{type}</span>. Changing how
        it looks does not change what is stored.
      </p>
    </div>
  )
}

function ChoiceEditor({
  options,
  onChange,
}: {
  options: ChoiceOption[]
  onChange: (options: ChoiceOption[]) => void
}) {
  return (
    <Field
      label="Choices"
      hint="Each choice keeps a stable id. Renaming a label never changes answers already collected."
    >
      <div className="space-y-2">
        {options.map((option) => (
          <div key={option.id} className="rounded-md ff-border-subtle p-2">
            <div className="flex items-center gap-1.5">
              <input
                type="text"
                aria-label={`Label for choice ${option.label}`}
                className={cx(inputClass, 'flex-1')}
                value={option.label}
                onChange={(event) =>
                  onChange(
                    options.map((item) =>
                      item.id === option.id
                        ? { ...item, label: event.target.value }
                        : item,
                    ),
                  )
                }
              />
              <IconButton
                label={`Remove choice ${option.label}`}
                disabled={options.length <= 1}
                className="ff-destructive-action"
                onClick={() => onChange(options.filter((item) => item.id !== option.id))}
              >
                <Trash2 className="ff-icon-sm" />
              </IconButton>
            </div>
            <label
              className="mt-2 block text-ui-xs font-medium text-muted-foreground"
              htmlFor={`choice-key-${option.id}`}
            >
              Export key
            </label>
            <input
              id={`choice-key-${option.id}`}
              type="text"
              aria-label={`Export key for choice ${option.label}`}
              className={cx(inputClass, 'mt-1 font-mono text-ui-sm')}
              value={option.key}
              onChange={(event) =>
                onChange(
                  options.map((item) =>
                    item.id === option.id ? { ...item, key: event.target.value } : item,
                  ),
                )
              }
            />
            <p className="mt-1 truncate pl-0.5 font-mono text-ui-xs text-muted-foreground">
              {option.id}
            </p>
          </div>
        ))}

        <Button
          size="sm"
          variant="ghost"
          className="text-accent hover:bg-primary-muted"
          onClick={() => {
            const label = `Option ${options.length + 1}`
            onChange([...options, createChoiceOption(label, options)])
          }}
        >
          Add choice
        </Button>
      </div>
    </Field>
  )
}

/** Two numeric bounds side by side; empty means "no limit". */
function NumberPair({
  label,
  minLabel,
  maxLabel,
  min,
  max,
  onChange,
}: {
  label: string
  minLabel: string
  maxLabel: string
  min?: number
  max?: number
  onChange: (min: number | undefined, max: number | undefined) => void
}) {
  const minId = `${label.replace(/\s+/g, '-').toLowerCase()}-min`
  const maxId = `${label.replace(/\s+/g, '-').toLowerCase()}-max`

  function parse(value: string): number | undefined {
    if (value.trim() === '') return undefined
    const parsed = Number(value)
    return Number.isNaN(parsed) ? undefined : parsed
  }

  return (
    <Field label={label}>
      <div className="grid grid-cols-2 gap-3">
        <div className="space-y-1">
          <label htmlFor={minId} className="block text-caption text-muted-foreground">
            {minLabel}
          </label>
          <input
            id={minId}
            type="number"
            className={inputClass}
            value={min ?? ''}
            onChange={(event) => onChange(parse(event.target.value), max)}
          />
        </div>
        <div className="space-y-1">
          <label htmlFor={maxId} className="block text-caption text-muted-foreground">
            {maxLabel}
          </label>
          <input
            id={maxId}
            type="number"
            className={inputClass}
            value={max ?? ''}
            onChange={(event) => onChange(min, parse(event.target.value))}
          />
        </div>
      </div>
    </Field>
  )
}

function LabelPair({
  minLabel,
  maxLabel,
  onChange,
}: {
  minLabel?: string
  maxLabel?: string
  onChange: (minLabel: string, maxLabel: string) => void
}) {
  return (
    <Field label="Scale labels">
      <div className="grid grid-cols-2 gap-3">
        <div className="space-y-1">
          <label htmlFor="scale-min-label" className="block text-caption text-muted-foreground">
            Low end
          </label>
          <input
            id="scale-min-label"
            type="text"
            className={inputClass}
            value={minLabel ?? ''}
            onChange={(event) => onChange(event.target.value, maxLabel ?? '')}
          />
        </div>
        <div className="space-y-1">
          <label htmlFor="scale-max-label" className="block text-caption text-muted-foreground">
            High end
          </label>
          <input
            id="scale-max-label"
            type="text"
            className={inputClass}
            value={maxLabel ?? ''}
            onChange={(event) => onChange(minLabel ?? '', event.target.value)}
          />
        </div>
      </div>
    </Field>
  )
}
