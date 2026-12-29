import { Star } from 'lucide-react'

import type { SurveyField } from '../model/survey'
import type { AnswerValue } from '../model/response'
import { cx } from '../components/shared/utils'

/**
 * The respondent-facing answer controls.
 *
 * These are shared by desktop and mobile: the difference between the two is
 * how sections are sequenced, not how a control is drawn. Touch targets are
 * generous everywhere rather than only on the phone preview.
 */
export function AnswerControl({
  field,
  value,
  onChange,
  invalid,
  describedBy,
}: {
  field: SurveyField
  value: AnswerValue
  onChange: (value: AnswerValue) => void
  invalid: boolean
  describedBy?: string
}) {
  const interaction = field.interaction
  const controlId = `field-${field.id}`

  const base =
    'w-full rounded-md ff-border-width-ui bg-card px-3.5 py-3 text-foreground transition-colors ' +
    'placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-ring/25'
  const border = invalid
    ? 'border-destructive focus:border-destructive'
    : 'border-input focus:border-primary'

  const shared = {
    id: controlId,
    'aria-describedby': describedBy,
    'aria-invalid': invalid || undefined,
    'aria-required': field.response.required || undefined,
  }

  switch (interaction.kind) {
    case 'text':
      return (
        <input
          {...shared}
          type={
            interaction.presentation === 'email'
              ? 'email'
              : interaction.presentation === 'phone'
                ? 'tel'
                : interaction.presentation === 'url'
                  ? 'url'
                  : 'text'
          }
          inputMode={
            interaction.presentation === 'phone'
              ? 'tel'
              : interaction.presentation === 'email'
                ? 'email'
                : undefined
          }
          autoComplete={
            interaction.presentation === 'email'
              ? 'email'
              : interaction.presentation === 'phone'
                ? 'tel'
                : undefined
          }
          placeholder={interaction.placeholder}
          value={typeof value === 'string' ? value : ''}
          onChange={(event) => onChange(event.target.value)}
          className={cx(base, border)}
        />
      )

    case 'long_text':
      return (
        <textarea
          {...shared}
          rows={interaction.rows}
          placeholder={interaction.placeholder}
          maxLength={field.response.validation?.maxLength}
          value={typeof value === 'string' ? value : ''}
          onChange={(event) => onChange(event.target.value)}
          className={cx(base, border, 'resize-y')}
        />
      )

    case 'number':
      return (
        <div className="flex max-w-64 items-center gap-2">
          {interaction.prefix && (
            <span className="shrink-0 text-soft-foreground">{interaction.prefix}</span>
          )}
          <input
            {...shared}
            type="number"
            inputMode={field.response.type === 'decimal' ? 'decimal' : 'numeric'}
            placeholder={interaction.placeholder}
            min={field.response.validation?.min}
            max={field.response.validation?.max}
            step={field.response.type === 'decimal' ? 'any' : 1}
            value={typeof value === 'number' ? value : ''}
            onChange={(event) => {
              const raw = event.target.value
              onChange(raw === '' ? null : Number(raw))
            }}
            className={cx(base, border)}
          />
          {interaction.suffix && (
            <span className="shrink-0 text-soft-foreground">{interaction.suffix}</span>
          )}
        </div>
      )

    case 'date':
      return (
        <input
          {...shared}
          type="date"
          value={typeof value === 'string' ? value : ''}
          onChange={(event) => onChange(event.target.value || null)}
          className={cx(base, border, 'max-w-64')}
        />
      )

    case 'single_choice': {
      const selected = typeof value === 'string' ? value : null

      if (interaction.presentation === 'dropdown') {
        return (
          <select
            {...shared}
            value={selected ?? ''}
            onChange={(event) => onChange(event.target.value || null)}
            className={cx(base, border, 'max-w-md')}
          >
            <option value="">Choose one…</option>
            {interaction.options.map((option) => (
              <option key={option.id} value={option.id}>
                {option.label}
              </option>
            ))}
          </select>
        )
      }

      const pills = interaction.presentation === 'pills'

      return (
        <div
          role="radiogroup"
          aria-labelledby={`${controlId}-prompt`}
          aria-describedby={describedBy}
          className={cx(pills ? 'flex flex-wrap gap-2' : 'space-y-2')}
        >
          {interaction.options.map((option) => {
            const id = `${controlId}-${option.id}`
            const isSelected = selected === option.id
            return (
              <div key={option.id} className={pills ? '' : 'w-full'}>
                <input
                  type="radio"
                  id={id}
                  name={controlId}
                  className="peer sr-only"
                  checked={isSelected}
                  onChange={() => onChange(option.id)}
                />
                <label
                  htmlFor={id}
                  className={cx(
                    'flex cursor-pointer items-center gap-3 ff-border-width-ui transition-colors',
                    'peer-focus-visible:ring-2 peer-focus-visible:ring-ring peer-focus-visible:ring-offset-2',
                    pills
                      ? 'rounded-full px-4 py-2.5'
                      : 'w-full rounded-md px-4 py-3.5',
                    isSelected
                      ? 'border-primary bg-primary-muted'
                      : cx(
                          'bg-card hover:border-input hover:bg-muted',
                          invalid ? 'border-destructive-border' : 'border-input',
                        ),
                  )}
                >
                  {!pills && (
                    <span
                      aria-hidden="true"
                      className={cx(
                        'flex h-5 w-5 shrink-0 items-center justify-center rounded-full ff-border-width-emphasis transition-colors',
                        isSelected ? 'border-primary' : 'border-input',
                      )}
                    >
                      {isSelected && (
                        <span className="h-2.5 w-2.5 rounded-full bg-primary" />
                      )}
                    </span>
                  )}
                  <span className="min-w-0">
                    <span
                      className={cx(
                        'block text-body-lg',
                        isSelected ? 'font-medium text-foreground' : 'text-foreground',
                      )}
                    >
                      {option.label}
                    </span>
                    {option.description && (
                      <span className="mt-0.5 block text-ui text-muted-foreground">
                        {option.description}
                      </span>
                    )}
                  </span>
                </label>
              </div>
            )
          })}
        </div>
      )
    }

    case 'multiple_choice': {
      const selected = Array.isArray(value) ? value : []
      const limit = field.response.validation?.maxSelections
      const pills = interaction.presentation === 'pills'

      const toggle = (optionId: string) => {
        const next = selected.includes(optionId)
          ? selected.filter((item) => item !== optionId)
          : [...selected, optionId]
        onChange(next)
      }

      return (
        <fieldset className="min-w-0 border-0 p-0">
          <legend className="sr-only">{field.prompt}</legend>
          <div className={cx(pills ? 'flex flex-wrap gap-2' : 'space-y-2')}>
            {interaction.options.map((option) => {
              const id = `${controlId}-${option.id}`
              const isSelected = selected.includes(option.id)
              // Block adding beyond the limit, but never block removing.
              const blocked =
                !isSelected && limit !== undefined && selected.length >= limit

              return (
                <div key={option.id} className={pills ? '' : 'w-full'}>
                  <input
                    type="checkbox"
                    id={id}
                    className="peer sr-only"
                    checked={isSelected}
                    disabled={blocked}
                    onChange={() => toggle(option.id)}
                  />
                  <label
                    htmlFor={id}
                    className={cx(
                      'flex items-center gap-3 ff-border-width-ui transition-colors',
                      'peer-focus-visible:ring-2 peer-focus-visible:ring-ring peer-focus-visible:ring-offset-2',
                      pills ? 'rounded-full px-4 py-2.5' : 'w-full rounded-md px-4 py-3.5',
                      blocked
                        ? 'cursor-not-allowed border-border bg-muted opacity-55'
                        : 'cursor-pointer',
                      isSelected
                        ? 'border-primary bg-primary-muted'
                        : !blocked &&
                            cx(
                              'bg-card hover:border-input hover:bg-muted',
                              invalid ? 'border-destructive-border' : 'border-input',
                            ),
                    )}
                  >
                    {!pills && (
                      <span
                        aria-hidden="true"
                        className={cx(
                          'flex h-5 w-5 shrink-0 items-center justify-center rounded-xs ff-border-width-emphasis transition-colors',
                          isSelected
                            ? 'border-primary bg-primary text-primary-foreground'
                            : 'border-input',
                        )}
                      >
                        {isSelected && (
                          <svg viewBox="0 0 12 12" className="ff-icon-xs" fill="none">
                            <path
                              d="M2.5 6.5l2.5 2.5 4.5-5"
                              stroke="currentColor"
                              strokeWidth="2"
                              strokeLinecap="round"
                              strokeLinejoin="round"
                            />
                          </svg>
                        )}
                      </span>
                    )}
                    <span className="text-body-lg text-foreground">
                      {option.label}
                    </span>
                  </label>
                </div>
              )
            })}
          </div>

          {limit !== undefined && (
            <p className="mt-2 text-ui-sm text-muted-foreground" aria-live="polite">
              {selected.length} of {limit} chosen
            </p>
          )}
        </fieldset>
      )
    }

    case 'rating': {
      const current = typeof value === 'number' ? value : null
      const values = Array.from(
        { length: Math.max(0, interaction.max - interaction.min + 1) },
        (_, index) => interaction.min + index,
      )

      return (
        <div className="space-y-2">
          <div
            role="radiogroup"
            aria-labelledby={`${controlId}-prompt`}
            aria-describedby={describedBy}
            className="flex flex-wrap gap-2"
          >
            {values.map((option) => {
              const id = `${controlId}-${option}`
              const isSelected = current === option
              // Stars read as a filled run up to the chosen value.
              const filled =
                interaction.presentation === 'stars' && current !== null && option <= current

              return (
                <div key={option}>
                  <input
                    type="radio"
                    id={id}
                    name={controlId}
                    className="peer sr-only"
                    checked={isSelected}
                    onChange={() => onChange(option)}
                  />
                  <label
                    htmlFor={id}
                    aria-label={ratingLabel(option, interaction)}
                    className={cx(
                      'flex h-12 min-w-12 cursor-pointer items-center justify-center rounded-md ff-border-width-ui px-3 text-body-lg transition-colors',
                      'peer-focus-visible:ring-2 peer-focus-visible:ring-ring peer-focus-visible:ring-offset-2',
                      isSelected || filled
                        ? 'border-primary bg-primary-muted font-medium text-accent'
                        : cx(
                            'bg-card text-foreground hover:border-input hover:bg-muted',
                            invalid ? 'border-destructive-border' : 'border-input',
                          ),
                    )}
                  >
                    {interaction.presentation === 'stars' ? (
                      <Star
                        className={cx('ff-icon-lg', filled && 'fill-current')}
                        aria-hidden="true"
                      />
                    ) : interaction.presentation === 'faces' ? (
                      <span aria-hidden="true">
                        {FACES[
                          Math.min(
                            Math.floor(
                              ((option - interaction.min) /
                                Math.max(1, interaction.max - interaction.min)) *
                                (FACES.length - 1),
                            ),
                            FACES.length - 1,
                          )
                        ]}
                      </span>
                    ) : (
                      option
                    )}
                  </label>
                </div>
              )
            })}
          </div>

          {(interaction.minLabel || interaction.maxLabel) && (
            <div className="flex justify-between gap-4 text-ui-sm text-muted-foreground">
              <span>{interaction.minLabel}</span>
              <span>{interaction.maxLabel}</span>
            </div>
          )}
        </div>
      )
    }

    case 'slider': {
      const current =
        typeof value === 'number'
          ? value
          : Math.round((interaction.min + interaction.max) / 2)
      const answered = typeof value === 'number'

      return (
        <div className="space-y-2 pt-1">
          {interaction.showValue && (
            <p className="text-center">
              <span
                className={cx(
                  'inline-block rounded-md px-3 py-1 text-emphasis font-semibold tabular-nums',
                  answered ? 'bg-primary-muted text-accent' : 'text-muted-foreground',
                )}
              >
                {answered ? current : '—'}
              </span>
            </p>
          )}

          <input
            {...shared}
            type="range"
            min={interaction.min}
            max={interaction.max}
            step={interaction.step}
            value={current}
            onChange={(event) => onChange(Number(event.target.value))}
            className="h-11 w-full accent-primary"
          />

          <div className="flex justify-between gap-4 text-ui-sm text-muted-foreground">
            <span>{interaction.minLabel ?? interaction.min}</span>
            <span>{interaction.maxLabel ?? interaction.max}</span>
          </div>

          {!answered && (
            <p className="text-ui-sm text-muted-foreground">
              Move the slider to record an answer.
            </p>
          )}
        </div>
      )
    }

    default:
      return null
  }
}

const FACES = ['☹️', '🙁', '😐', '🙂', '😀']

function ratingLabel(
  value: number,
  interaction: { min: number; max: number; minLabel?: string; maxLabel?: string },
): string {
  if (value === interaction.min && interaction.minLabel) {
    return `${value} — ${interaction.minLabel}`
  }
  if (value === interaction.max && interaction.maxLabel) {
    return `${value} — ${interaction.maxLabel}`
  }
  return String(value)
}
