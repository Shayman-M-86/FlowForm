import { useRef, useState } from 'react'
import { ChevronRight, GripVertical, Plus, SlidersHorizontal, Trash2 } from 'lucide-react'

import type { SurveyBlock, SurveySection } from '../../model/survey'
import type { SectionId } from '../../utils/ids'
import { insertContent } from '../../builder/insertContent'
import { type ContentTypeId } from '../../model/contentCatalogue'
import type { SurveyBuilderController } from '../../contracts/surfaces'
import { AddContentMenu } from './AddContentMenu'
import { CanvasBlock } from './CanvasBlock'
import { InsertPoint } from './InsertPoint'
import { AutoTextarea, Button, IconButton } from '../shared/ui'
import { cx } from '../shared/utils'
import { ContextualToolbar, ToolbarSeparator } from '../shared/ContextualToolbar'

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
  const { survey, dispatch, collapsedSections } = store

  return (
    <div data-canvas className="ff-scroll h-full overflow-y-auto bg-background">
      <div className="ff-document-width py-6">
        <div className="pb-8">
          <SurveyTitle store={store} contextLabel={contextLabel} />

          <div className="mt-5 space-y-7">
            {survey.document.sections.map((section, sectionIndex) => (
              <SectionEditor
                key={section.id}
                section={section}
                sectionIndex={sectionIndex}
                sectionCount={survey.document.sections.length}
                collapsed={collapsedSections.has(section.id)}
                store={store}
                onInsert={(id, index, type) => insertContent(store, id, index, type)}
                onOpenSettings={onOpenSettings}
              />
            ))}
          </div>

          <div className="mt-5">
            <Button
              variant="ghost"
              onClick={() => dispatch({ type: 'section.add' })}
              className="w-full border border-dashed border-border text-primary-saturated hover:bg-primary-muted"
            >
              <Plus className="ff-icon" aria-hidden="true" />
              Add section
            </Button>
          </div>
        </div>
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
        <p className="mb-1 h-4 ff-type-section-label text-muted-foreground">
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
        className="ff-document-title block w-full bg-transparent text-display font-semibold text-foreground placeholder:text-muted-foreground focus:outline-none"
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
  return (
    <section data-section={section.id}
      className={cx(
        'rounded-xl border bg-card shadow-sm transition-shadow duration-150',
        sectionSelected && 'border-primary',
        sectionSemiSelected && 'border-primary-border',
      )}
    >
      <header
        className="group/section relative rounded-t-xl px-3 py-4 pr-10 sm:pl-5"
        onClick={() => selectSection(section.id)}
      >
        <div
          className={cx(
            'absolute top-1/2 right-2 flex -translate-y-1/2 flex-col items-center gap-0.5 transition-opacity',
            sectionSelected
              ? 'opacity-100'
              : 'opacity-50 group-hover/section:opacity-100',
          )}
        >
          <span
            draggable data-move-section={section.id} title="Drag section"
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

          <span className="mt-0.5 shrink-0 rounded-full bg-muted px-2 py-1 text-caption text-muted-foreground">
            {section.blocks.length} {section.blocks.length === 1 ? 'item' : 'items'}
          </span>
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
        <div className="ff-divider-top px-2 sm:px-5">
          <InsertPoint
            label={`Add content at the start of ${section.title}`}
            onInsert={(type) => onInsert(section.id, 0, type)}
            onDeselect={clearSelection}
          />

          {section.blocks.map((block: SurveyBlock, index) => (
            <div key={block.id} data-block={block.id}>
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
              className="text-primary-saturated hover:bg-primary-muted"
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
