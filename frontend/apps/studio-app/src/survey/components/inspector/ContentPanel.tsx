import type { SurveyBlock } from '../../model/survey'
import type { SurveyBuilderController } from '../../contracts/surfaces'
import { Field, SegmentedControl } from '../shared/ui'
import { cx, inputClass } from '../shared/utils'

/**
 * The "Content" panel: what the respondent reads.
 *
 * Nothing here changes what the answer stores — that is the Answer panel's job.
 */
export function ContentPanel({
  block,
  store,
}: {
  block: SurveyBlock
  store: SurveyBuilderController
}) {
  const { dispatch } = store

  function update(next: SurveyBlock) {
    dispatch({ type: 'block.update', blockId: block.id, block: next })
  }

  switch (block.type) {
    case 'heading':
      return (
        <div className="space-y-4">
          <Field label="Text" htmlFor="heading-text">
            <textarea
              id="heading-text"
              rows={2}
              className={cx(inputClass, 'resize-y')}
              value={block.content.text}
              onChange={(event) =>
                update({
                  ...block,
                  content: { ...block.content, text: event.target.value },
                })
              }
            />
          </Field>
          <Field label="Level" hint="Level 1 is the largest.">
            <SegmentedControl
              name="heading-level"
              label="Heading level"
              value={String(block.content.level)}
              onChange={(value) =>
                update({
                  ...block,
                  content: { ...block.content, level: Number(value) as 1 | 2 | 3 },
                })
              }
              options={[
                { value: '1', label: 'Level 1' },
                { value: '2', label: 'Level 2' },
                { value: '3', label: 'Level 3' },
              ]}
            />
          </Field>
        </div>
      )

    case 'paragraph':
      return (
        <Field label="Text" htmlFor="paragraph-text">
          <textarea
            id="paragraph-text"
            rows={6}
            className={cx(inputClass, 'resize-y')}
            value={block.content.text}
            onChange={(event) => update({ ...block, content: { text: event.target.value } })}
          />
        </Field>
      )

    case 'notice':
      return (
        <div className="space-y-4">
          <Field label="Tone" hint="Tone is also conveyed by the notice title, not colour alone.">
            <SegmentedControl
              name="notice-tone"
              label="Notice tone"
              value={block.content.tone}
              onChange={(value) =>
                update({
                  ...block,
                  content: {
                    ...block.content,
                    tone: value as 'information' | 'warning' | 'success',
                  },
                })
              }
              options={[
                { value: 'information', label: 'Info' },
                { value: 'warning', label: 'Warning' },
                { value: 'success', label: 'Success' },
              ]}
            />
          </Field>
          <Field label="Title" htmlFor="notice-title">
            <input
              id="notice-title"
              type="text"
              className={inputClass}
              value={block.content.title ?? ''}
              onChange={(event) =>
                update({
                  ...block,
                  content: { ...block.content, title: event.target.value },
                })
              }
            />
          </Field>
          <Field label="Text" htmlFor="notice-text">
            <textarea
              id="notice-text"
              rows={4}
              className={cx(inputClass, 'resize-y')}
              value={block.content.text}
              onChange={(event) =>
                update({
                  ...block,
                  content: { ...block.content, text: event.target.value },
                })
              }
            />
          </Field>
        </div>
      )

    case 'divider':
      return (
        <p className="text-ui-sm text-muted-foreground">
          A divider has no settings. It draws a horizontal rule between content.
        </p>
      )

    case 'image':
      return (
        <div className="space-y-4">
          <div className="ff-panel-inset">
            <p className="text-caption text-muted-foreground">
              Image uploading is outside the scope of this prototype. The canvas
              shows a placeholder.
            </p>
          </div>
          <Field
            label="Alternative text"
            htmlFor="image-alt"
            hint="Describes the image for people using a screen reader."
          >
            <input
              id="image-alt"
              type="text"
              className={inputClass}
              value={block.content.alt}
              onChange={(event) =>
                update({
                  ...block,
                  content: { ...block.content, alt: event.target.value },
                })
              }
            />
          </Field>
          <Field label="Caption" htmlFor="image-caption">
            <input
              id="image-caption"
              type="text"
              className={inputClass}
              value={block.content.caption ?? ''}
              onChange={(event) =>
                update({
                  ...block,
                  content: { ...block.content, caption: event.target.value },
                })
              }
            />
          </Field>
        </div>
      )

    case 'input': {
      const { field } = block
      return (
        <div className="space-y-4">
          <Field label="Prompt" htmlFor="field-prompt">
            <textarea
              id="field-prompt"
              rows={2}
              className={cx(inputClass, 'resize-y')}
              value={field.prompt}
              onChange={(event) =>
                dispatch({
                  type: 'block.updateField',
                  blockId: block.id,
                  patch: { prompt: event.target.value },
                })
              }
            />
          </Field>

          <Field
            label="Description"
            htmlFor="field-description"
            hint="Shown under the prompt, before the answer control."
          >
            <textarea
              id="field-description"
              rows={2}
              className={cx(inputClass, 'resize-y')}
              value={field.description ?? ''}
              onChange={(event) =>
                dispatch({
                  type: 'block.updateField',
                  blockId: block.id,
                  patch: { description: event.target.value },
                })
              }
            />
          </Field>

          <Field
            label="Help text"
            htmlFor="field-help"
            hint="Smaller supporting text shown after the answer control."
          >
            <input
              id="field-help"
              type="text"
              className={inputClass}
              value={field.helpText ?? ''}
              onChange={(event) =>
                dispatch({
                  type: 'block.updateField',
                  blockId: block.id,
                  patch: { helpText: event.target.value },
                })
              }
            />
          </Field>

          <Field
            label="Export key"
            htmlFor="field-key"
            hint="A readable name for this field in exported data. The stored answer identity is the field id, not this key."
          >
            <input
              id="field-key"
              type="text"
              className={cx(inputClass, 'font-mono text-ui-sm')}
              value={field.key}
              onChange={(event) =>
                dispatch({
                  type: 'block.updateField',
                  blockId: block.id,
                  patch: { key: event.target.value },
                })
              }
            />
          </Field>
        </div>
      )
    }

    default:
      return null
  }
}
