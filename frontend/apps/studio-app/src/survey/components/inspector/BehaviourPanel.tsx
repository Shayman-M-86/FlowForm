import type {
  ConditionOperator,
  InputBlock,
  SurveyField,
  VisibilityCondition,
} from '../../model/survey'
import { hasOptions } from '../../model/survey'
import {
  CONDITION_OPERATOR_LABELS,
  fieldsAvailableAsConditionSource,
  operatorTakesValue,
  operatorsForField,
} from '../../model/conditions'
import type { SurveyBuilderController } from '../../contracts/surfaces'
import { Field, SegmentedControl, Toggle } from '../shared/ui'
import { cx, inputClass } from '../shared/utils'

/**
 * The "Behaviour" panel: when the input applies.
 *
 * Conditions read as a sentence rather than an expression language. Only
 * fields that appear earlier in the document can be referenced, which keeps
 * conditions acyclic without asking the author to think about it.
 */
export function BehaviourPanel({
  block,
  store,
}: {
  block: InputBlock
  store: SurveyBuilderController
}) {
  const { survey, dispatch } = store
  const { field } = block
  const { visibility } = field.behaviour

  const available = fieldsAvailableAsConditionSource(survey, field.id)

  function setRequired(required: boolean) {
    dispatch({
      type: 'block.updateField',
      blockId: block.id,
      patch: { response: { ...field.response, required } },
    })
  }

  function setVisibility(next: typeof visibility) {
    dispatch({
      type: 'block.updateField',
      blockId: block.id,
      patch: { behaviour: { visibility: next } },
    })
  }

  function setCondition(patch: Partial<VisibilityCondition>) {
    if (visibility.mode !== 'conditional') return
    setVisibility({
      mode: 'conditional',
      condition: { ...visibility.condition, ...patch },
    })
  }

  const sourceField: SurveyField | undefined =
    visibility.mode === 'conditional'
      ? available.find((item) => item.id === visibility.condition.fieldId)
      : undefined

  return (
    <div className="space-y-5">
      <Field label="Required">
        <Toggle
          checked={field.response.required}
          onChange={setRequired}
          label="An answer is required"
          description={
            visibility.mode === 'conditional'
              ? 'Only enforced while this question is visible.'
              : 'The respondent cannot submit without answering.'
          }
        />
      </Field>

      <div className="ff-divider-top pt-4">
        <Field
          label="Visibility"
          hint={
            available.length === 0
              ? 'Add a question earlier in the document to make this conditional.'
              : undefined
          }
        >
          <SegmentedControl
            name="visibility-mode"
            label="Visibility mode"
            value={visibility.mode}
            onChange={(value) => {
              if (value === 'always') {
                setVisibility({ mode: 'always' })
                return
              }
              const first = available[0]
              if (!first) return
              setVisibility({
                mode: 'conditional',
                condition: {
                  fieldId: first.id,
                  operator: operatorsForField(first)[0],
                  value: hasOptions(first.interaction)
                    ? first.interaction.options[0]?.id
                    : '',
                },
              })
            }}
            options={[
              { value: 'always', label: 'Always shown' },
              { value: 'conditional', label: 'Conditional' },
            ]}
          />
        </Field>

        {visibility.mode === 'conditional' && (
          <div className="ff-animate-in mt-3 space-y-2 rounded-md ff-border-subtle bg-muted p-3">
            <p className="text-caption font-medium text-soft-foreground">
              Show this question when
            </p>

            <select
              aria-label="Question to test"
              className={inputClass}
              value={visibility.condition.fieldId}
              onChange={(event) => {
                const next = available.find((item) => item.id === event.target.value)
                if (!next) return
                setCondition({
                  fieldId: next.id,
                  operator: operatorsForField(next)[0],
                  value: hasOptions(next.interaction)
                    ? next.interaction.options[0]?.id
                    : '',
                })
              }}
            >
              {available.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.prompt || 'Untitled question'}
                </option>
              ))}
            </select>

            <select
              aria-label="Comparison"
              className={inputClass}
              value={visibility.condition.operator}
              onChange={(event) =>
                setCondition({ operator: event.target.value as ConditionOperator })
              }
            >
              {operatorsForField(sourceField).map((operator) => (
                <option key={operator} value={operator}>
                  {CONDITION_OPERATOR_LABELS[operator]}
                </option>
              ))}
            </select>

            {operatorTakesValue(visibility.condition.operator) && (
              <ConditionValueInput
                sourceField={sourceField}
                value={visibility.condition.value}
                onChange={(value) => setCondition({ value })}
              />
            )}
          </div>
        )}
      </div>

      <div className="ff-divider-top pt-4">
        <p className="text-caption text-muted-foreground">
          Validation limits for this answer are set on the{' '}
          <span className="font-medium text-soft-foreground">Answer</span> tab, alongside the
          interaction they constrain.
        </p>
      </div>
    </div>
  )
}

/** The right-hand side of a condition, shaped by the field being tested. */
function ConditionValueInput({
  sourceField,
  value,
  onChange,
}: {
  sourceField: SurveyField | undefined
  value: string | number | undefined
  onChange: (value: string | number) => void
}) {
  if (sourceField && hasOptions(sourceField.interaction)) {
    return (
      <select
        aria-label="Expected answer"
        className={inputClass}
        value={String(value ?? '')}
        onChange={(event) => onChange(event.target.value)}
      >
        {sourceField.interaction.options.map((option) => (
          <option key={option.id} value={option.id}>
            {option.label}
          </option>
        ))}
      </select>
    )
  }

  const numeric =
    sourceField &&
    (sourceField.interaction.kind === 'number' ||
      sourceField.interaction.kind === 'rating' ||
      sourceField.interaction.kind === 'slider')

  return (
    <input
      type={numeric ? 'number' : 'text'}
      aria-label="Expected answer"
      className={cx(inputClass)}
      value={String(value ?? '')}
      onChange={(event) =>
        onChange(numeric ? Number(event.target.value) : event.target.value)
      }
    />
  )
}
