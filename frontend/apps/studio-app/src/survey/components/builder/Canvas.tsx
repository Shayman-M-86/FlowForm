import { useRef, useState } from 'react'
import { ChevronRight, GripVertical, Plus, SlidersHorizontal, Trash2 } from 'lucide-react'

import type { SurveyBlock, SurveySection } from '../../model/survey'
import type { SectionId } from '../../utils/ids'
import { createBlock, type ContentTypeId } from '../../model/contentCatalogue'
import type { SurveyBuilderController } from '../../contracts/surfaces'
import { AddContentMenu } from './AddContentMenu'
import { CanvasBlock } from './CanvasBlock'
import { InsertPoint } from './InsertPoint'
import { AutoTextarea, Button, IconButton } from '../shared/ui'
import { cx } from '../shared/utils'
import { ContextualToolbar, ToolbarSeparator } from '../shared/ContextualToolbar'

/**
 * The editing canvas.
 *
 * This is a document, not a dashboard: a single warm-white surface, a readable
 * measure, generous vertical rhythm, and no card around every question.
 */
export function Canvas({
  store,
  contextLabel,
  onOpenSettings,
}: {
  store: SurveyBuilderController
  contextLabel?: string
  /** Opens the inspector as a sheet, for viewports without the docked panel. */
  onOpenSettings: () => void
}) {
  const { survey, selection, dispatch, selectBlock, selectSection, collapsedSections } =
    store

  function insert(sectionId: SectionId, index: number, type: ContentTypeId) {
    const block = createBlock(type)
    if (!block) return
    dispatch({ type: 'block.add', sectionId, index, block })
    // Newly inserted content is selected immediately so the author can type.
    selectBlock(sectionId, block.id)
  }

  return (
    <div className="ff-scroll h-full overflow-y-auto bg-background">
      <div className="mx-auto w-full max-w-document px-2 py-9 md:px-10">
        <div className="rounded-lg ff-border-subtle bg-card px-6 py-7 shadow-sm md:px-14 md:py-12">
          <SurveyTitle store={store} contextLabel={contextLabel} />

          <div className="mt-8 space-y-10">
            {survey.document.sections.map((section, sectionIndex) => (
              <SectionEditor
                key={section.id}
                section={section}
                sectionIndex={sectionIndex}
                sectionCount={survey.document.sections.length}
                collapsed={collapsedSections.has(section.id)}
                store={store}
                onInsert={insert}
                onOpenSettings={onOpenSettings}
              />
            ))}
          </div>

          <div className="mt-10 ff-divider-top pt-6">
            <Button
              variant="ghost"
              onClick={() => {
                dispatch({ type: 'section.add' })
                selectSection(
                  survey.document.sections[survey.document.sections.length - 1]?.id ?? '',
                )
              }}
              className="text-accent hover:bg-primary-muted hover:text-primary-saturated"
            >
              <Plus className="ff-icon" aria-hidden="true" />
              Add section
            </Button>
          </div>
        </div>

        <p className="mt-4 px-1 text-center text-caption text-muted-foreground">
          {selection.blockId
            ? 'Selected content can be configured in the inspector on the right.'
            : 'Select any content to configure it, or hover between items to add more.'}
        </p>
      </div>
    </div>
  )
}

/* ------------------------------------------------------------------ */

function SurveyTitle({
  store,
  contextLabel,
}: {
  store: SurveyBuilderController
  contextLabel?: string
}) {
  const { survey, dispatch, clearSelection } = store

  return (
    // The title sits above every section, so working on it means nothing
    // inside the document is selected any more.
    <div onClick={clearSelection}>
      {contextLabel && (
        <p className="mb-1 ff-type-section-label text-muted-foreground">
          {contextLabel}
        </p>
      )}
      <AutoTextarea
        value={survey.title}
        aria-label="Survey title"
        placeholder="Untitled survey"
        onChange={(event) =>
          dispatch({ type: 'survey.setTitle', title: event.target.value })
        }
        className="ff-document-title w-full bg-transparent text-display font-semibold text-foreground placeholder:text-muted-foreground focus:outline-none"
      />
    </div>
  )
}

/* ------------------------------------------------------------------ */

function SectionEditor({
  section,
  sectionIndex,
  sectionCount,
  collapsed,
  store,
  onInsert,
  onOpenSettings,
}: {
  section: SurveySection
  sectionIndex: number
  sectionCount: number
  collapsed: boolean
  store: SurveyBuilderController
  onInsert: (sectionId: SectionId, index: number, type: ContentTypeId) => void
  onOpenSettings: () => void
}) {
  const {
    selection,
    dispatch,
    selectBlock,
    selectSection,
    clearSelection,
    toggleSectionCollapsed,
  } = store
  const [addOpen, setAddOpen] = useState(false)
  const addRef = useRef<HTMLButtonElement>(null)
  // Two degrees of selection: the section is selected when it is the subject
  // itself, and semi-selected when it merely contains the selected content.
  const sectionSelected = selection.sectionId === section.id && !selection.blockId
  const sectionSemiSelected =
    selection.sectionId === section.id && Boolean(selection.blockId)
  // Something is selected, and it lives in a different section from this one.
  const otherSectionHasSelection =
    selection.sectionId !== null && selection.sectionId !== section.id

  return (
    <section
      className={cx(
        'rounded-md transition-shadow duration-150',
        sectionSelected && 'shadow-selected',
        sectionSemiSelected && 'shadow-semi-selected',
      )}
    >
      <header
        className="group/section relative rounded-md px-2 pt-4"
        onClick={() => selectSection(section.id)}
      >
        {/* Moves the whole section, but anchored to the header rather than the
            section's full height — a tall section's handle would otherwise
            float somewhere beside its content. Mirrors the block grabber's
            right-hand gutter placement. */}
        {/*
          Only a fully selected section keeps its handle on screen. While the
          author is inside a block, the section is merely semi-selected and the
          handle stays out of the way — still reachable on hover, so moving the
          section never requires deselecting first.
        */}
        <div
          className={cx(
            'absolute top-1/2 -right-6 flex -translate-y-1/2 flex-col items-center gap-0.5 transition-opacity',
            sectionSelected
              ? 'opacity-100'
              : 'opacity-0 group-hover/section:opacity-60',
          )}
        >
          <span
            aria-hidden="true"
            className="flex h-6 w-6 cursor-grab items-center justify-center text-muted-foreground"
          >
            <GripVertical className="ff-icon" />
          </span>
        </div>

        <div className="flex items-start gap-1.5">
          <IconButton
            label={collapsed ? `Expand ${section.title}` : `Collapse ${section.title}`}
            aria-expanded={!collapsed}
            className="mt-0.5"
            onClick={(event) => {
              event.stopPropagation()
              toggleSectionCollapsed(section.id)
            }}
          >
            <ChevronRight
              className={cx(
                'ff-icon transition-transform duration-150',
                !collapsed && 'rotate-90',
              )}
            />
          </IconButton>

          <div className="min-w-0 flex-1">
            <div className="flex items-baseline gap-2">
              <span className="ff-type-overline text-muted-foreground">
                Section {sectionIndex + 1}
              </span>
            </div>
            <AutoTextarea
              value={section.title}
              aria-label={`Section ${sectionIndex + 1} title`}
              placeholder="Section title"
              onChange={(event) =>
                dispatch({
                  type: 'section.update',
                  sectionId: section.id,
                  patch: { title: event.target.value },
                })
              }
              className="w-full bg-transparent ff-type-section-title text-foreground placeholder:text-muted-foreground focus:outline-none"
            />
            <AutoTextarea
              value={section.description ?? ''}
              aria-label={`Section ${sectionIndex + 1} description`}
              placeholder="Add a section description (optional)"
              onChange={(event) =>
                dispatch({
                  type: 'section.update',
                  sectionId: section.id,
                  patch: { description: event.target.value },
                })
              }
              className="w-full bg-transparent text-ui text-soft-foreground placeholder:text-muted-foreground/70 focus:outline-none"
            />
          </div>

          {/* The item count is a standing property of the section, shown on the
              right whether collapsed or not. It steps aside only when the
              author is working inside a different section, so the count never
              draws attention away from where the editing is happening. */}
          {!otherSectionHasSelection && (
            <span className="mt-0.5 shrink-0 text-caption whitespace-nowrap text-muted-foreground">
              {section.blocks.length} {section.blocks.length === 1 ? 'item' : 'items'}
            </span>
          )}
        </div>

        {/* Only on the selected section, matching how content behaves: the
            canvas stays quiet until something is chosen. */}
        {sectionSelected && (
          <ContextualToolbar label="Section actions" className="-top-6 right-2">
            <IconButton
              label={`Settings for section ${section.title}`}
              aria-haspopup="dialog"
              className="xl:hidden"
              onClick={onOpenSettings}
            >
              <SlidersHorizontal className="ff-icon-sm" />
            </IconButton>

            {sectionCount > 1 && (
              <>
                <ToolbarSeparator className="xl:hidden" />
                <IconButton
                  label={`Delete section ${section.title}`}
                  className="ff-destructive-action"
                  onClick={() =>
                    dispatch({ type: 'section.remove', sectionId: section.id })
                  }
                >
                  <Trash2 className="ff-icon-sm" />
                </IconButton>
              </>
            )}
          </ContextualToolbar>
        )}
      </header>

      {!collapsed && (
        <div className="mt-1 px-3">
          <InsertPoint
            label={`Add content at the start of ${section.title}`}
            onInsert={(type) => onInsert(section.id, 0, type)}
            onDeselect={clearSelection}
          />

          {section.blocks.map((block: SurveyBlock, index) => (
            <div key={block.id}>
              <CanvasBlock
                block={block}
                survey={store.survey}
                selected={selection.blockId === block.id}
                onSelect={() => selectBlock(section.id, block.id)}
                onChange={(next) =>
                  dispatch({ type: 'block.update', blockId: block.id, block: next })
                }
                onDuplicate={() => dispatch({ type: 'block.duplicate', blockId: block.id })}
                onDelete={() => dispatch({ type: 'block.remove', blockId: block.id })}
                onMove={(direction) =>
                  dispatch({ type: 'block.move', blockId: block.id, direction })
                }
                onOpenSettings={onOpenSettings}
              />
              <InsertPoint
                label={`Add content after item ${index + 1} in ${section.title}`}
                onInsert={(type) => onInsert(section.id, index + 1, type)}
                onDeselect={clearSelection}
                hinted={selection.blockId === block.id}
              />
            </div>
          ))}

          <div className="relative -mt-1 px-3 pb-3">
            <Button
              ref={addRef}
              variant="ghost"
              size="sm"
              aria-expanded={addOpen}
              aria-haspopup="menu"
              onClick={() => setAddOpen((value) => !value)}
              className="text-muted-foreground hover:text-accent"
            >
              <Plus className="ff-icon-sm" aria-hidden="true" />
              Add content
            </Button>
            {addOpen && (
              <AddContentMenu
                align="left"
                triggerRef={addRef}
                onClose={() => setAddOpen(false)}
                onSelect={(type) => {
                  setAddOpen(false)
                  onInsert(section.id, section.blocks.length, type)
                }}
              />
            )}
          </div>
        </div>
      )}
    </section>
  )
}
