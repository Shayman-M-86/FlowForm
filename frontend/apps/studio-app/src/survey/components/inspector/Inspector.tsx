import { useState } from 'react'
import { Info, X } from 'lucide-react'

import type {
  InputBlock,
  SurveyBlock,
  SurveyField,
  SurveySection,
} from '../../model/survey'
import { describeBlock } from '../../model/contentCatalogue'
import type { SurveyBuilderController } from '../../contracts/surfaces'
import { Badge, Field, IconButton } from '../shared/ui'
import { cx, inputClass } from '../shared/utils'
import { ContentPanel } from './ContentPanel'
import { AnswerPanel } from './AnswerPanel'
import { BehaviourPanel } from './BehaviourPanel'

type InspectorTab = 'content' | 'answer' | 'behaviour'

/**
 * The inspector configures whatever is currently selected.
 *
 * Interactive content is split into Content / Answer / Behaviour, mirroring
 * the model's separation of what is read, what is stored, and when it applies.
 * Informational content shows only the settings that mean anything for it.
 */
export function Inspector({ store }: { store: SurveyBuilderController }) {
  return (
    <aside
      aria-label="Inspector"
      className="flex h-full flex-col ff-divider-start bg-card"
    >
      <InspectorBody store={store} />
    </aside>
  )
}

/**
 * The inspector's contents, without any surrounding chrome.
 *
 * The desktop sidebar and the mobile bottom sheet render exactly this, so the
 * two presentations cannot drift apart as settings are added.
 */
export function InspectorBody({
  store,
  onClose,
}: {
  store: SurveyBuilderController
  /** Supplied by the mobile sheet; the docked sidebar has nothing to close. */
  onClose?: () => void
}) {
  const { survey, selection } = store
  const [tab, setTab] = useState<InspectorTab>('content')

  const section = survey.document.sections.find(
    (candidate) => candidate.id === selection.sectionId,
  )
  const block = selection.blockId
    ? survey.document.sections
        .flatMap((item) => item.blocks)
        .find((candidate) => candidate.id === selection.blockId)
    : undefined

  if (block) {
    return (
      <BlockInspector
        block={block}
        store={store}
        tab={tab}
        onTabChange={setTab}
        onClose={onClose}
      />
    )
  }
  if (section) {
    return <SectionInspector section={section} store={store} onClose={onClose} />
  }
  return <EmptyInspector />
}

function EmptyInspector() {
  return (
    <div className="flex flex-1 flex-col items-center justify-center px-8 text-center">
      <Info className="mb-3 h-6 w-6 text-muted-foreground" aria-hidden="true" />
      <p className="text-ui font-medium text-foreground">Nothing selected</p>
      <p className="mt-1 text-ui-sm text-muted-foreground">
        Select a section or a piece of content to see its settings here.
      </p>
    </div>
  )
}

/* ------------------------------------------------------------------ */

function SectionInspector({
  section,
  store,
  onClose,
}: {
  section: SurveySection
  store: SurveyBuilderController
  onClose?: () => void
}) {
  const { dispatch } = store

  return (
    <>
      <InspectorHeader
        title="Section"
        subtitle={section.title || 'Untitled section'}
        onClose={onClose}
      />
      <div className="ff-scroll flex-1 space-y-4 overflow-y-auto px-4 py-4">
        <Field label="Title" htmlFor="section-title">
          <input
            id="section-title"
            type="text"
            className={inputClass}
            value={section.title}
            onChange={(event) =>
              dispatch({
                type: 'section.update',
                sectionId: section.id,
                patch: { title: event.target.value },
              })
            }
          />
        </Field>

        <Field
          label="Description"
          htmlFor="section-description"
          hint="Shown beneath the section title in the respondent survey."
        >
          <textarea
            id="section-description"
            rows={3}
            className={cx(inputClass, 'resize-y')}
            value={section.description ?? ''}
            onChange={(event) =>
              dispatch({
                type: 'section.update',
                sectionId: section.id,
                patch: { description: event.target.value },
              })
            }
          />
        </Field>

        <div className="ff-panel-inset">
          <p className="text-caption text-muted-foreground">
            Sections are organisational groups, not pages. On a desktop the survey
            shows every section as one continuous document; on a phone it shows one
            section at a time.
          </p>
        </div>

        <div className="ff-divider-top pt-3">
          <p className="text-caption text-muted-foreground">
            {section.blocks.length} {section.blocks.length === 1 ? 'item' : 'items'} in
            this section
          </p>
        </div>
      </div>
    </>
  )
}

/* ------------------------------------------------------------------ */

function BlockInspector({
  block,
  store,
  tab,
  onTabChange,
  onClose,
}: {
  block: SurveyBlock
  store: SurveyBuilderController
  tab: InspectorTab
  onTabChange: (tab: InspectorTab) => void
  onClose?: () => void
}) {
  const descriptor = describeBlock(block)
  const isInput = block.type === 'input'

  const title = isInput
    ? (block as InputBlock).field.prompt || 'Untitled question'
    : descriptor.label

  return (
    <>
      <InspectorHeader title={descriptor.label} subtitle={title} onClose={onClose} />

      {isInput ? (
        <>
          <div
            role="tablist"
            aria-label="Content settings"
            className="flex ff-divider-bottom px-2"
          >
            {(['content', 'answer', 'behaviour'] as InspectorTab[]).map((value) => (
              <button
                key={value}
                type="button"
                role="tab"
                id={`inspector-tab-${value}`}
                aria-selected={tab === value}
                aria-controls={`inspector-panel-${value}`}
                onClick={() => onTabChange(value)}
                className={cx(
                  'relative px-3 py-2 text-ui-sm font-medium capitalize transition-colors',
                  tab === value
                    ? 'text-accent after:absolute after:inset-x-2 after:-bottom-px after:h-0.5 after:bg-primary'
                    : 'text-muted-foreground hover:text-foreground',
                )}
              >
                {value}
              </button>
            ))}
          </div>

          <div
            role="tabpanel"
            id={`inspector-panel-${tab}`}
            aria-labelledby={`inspector-tab-${tab}`}
            className="ff-inspector-scroll"
          >
            {tab === 'content' && (
              <ContentPanel block={block as InputBlock} store={store} />
            )}
            {tab === 'answer' && (
              <AnswerPanel block={block as InputBlock} store={store} />
            )}
            {tab === 'behaviour' && (
              <BehaviourPanel block={block as InputBlock} store={store} />
            )}
          </div>

          <FieldContractFooter field={(block as InputBlock).field} />
        </>
      ) : (
        <div className="ff-inspector-scroll">
          <ContentPanel block={block} store={store} />
        </div>
      )}
    </>
  )
}

function InspectorHeader({
  title,
  subtitle,
  onClose,
}: {
  title: string
  subtitle: string
  onClose?: () => void
}) {
  return (
    <div className="flex items-start gap-2 ff-divider-bottom px-4 py-3">
      <div className="min-w-0 flex-1">
        <p className="ff-type-overline text-muted-foreground">
          {title}
        </p>
        <p className="mt-0.5 line-clamp-2 text-ui-sm text-foreground">{subtitle}</p>
      </div>
      {onClose && (
        <IconButton label="Close settings" className="-mt-0.5" onClick={onClose}>
          <X className="ff-icon" />
        </IconButton>
      )}
    </div>
  )
}

/**
 * A small reminder of the stored contract. This is the one place in the
 * builder where implementation language is allowed to surface, because seeing
 * "stores: choice" next to a question is exactly the point being demonstrated.
 */
function FieldContractFooter({ field }: { field: SurveyField }) {
  return (
    <div className="ff-divider-top bg-muted px-4 py-2.5">
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge tone="neutral">stores {field.response.type}</Badge>
        {field.response.required && <Badge tone="accent">required</Badge>}
        <Badge tone="neutral">key {field.key}</Badge>
      </div>
    </div>
  )
}
