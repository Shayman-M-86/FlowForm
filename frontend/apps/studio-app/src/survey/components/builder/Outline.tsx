import { ChevronDown, ChevronUp, ChevronRight, Eye, Plus } from 'lucide-react'

import type { SurveyBlock } from '../../model/survey'
import { describeBlock } from '../../model/contentCatalogue'
import type { SurveyBuilderController } from '../../contracts/surfaces'
import { IconButton } from '../shared/ui'
import { cx } from '../shared/utils'

/**
 * The document outline.
 *
 * Kept visually light on purpose — it is a way to navigate a document, not a
 * database tree. Reordering is exposed as explicit up/down buttons so it stays
 * fully keyboard operable.
 */
export function Outline({
  store,
  onNavigate,
}: {
  store: SurveyBuilderController
  /** Called after a selection, so the mobile drawer can dismiss itself. */
  onNavigate?: () => void
}) {
  const {
    survey,
    selection,
    dispatch,
    selectBlock,
    selectSection,
    collapsedSections,
    toggleSectionCollapsed,
  } = store

  const sections = survey.document.sections

  return (
    <nav aria-label="Document outline" className="flex h-full flex-col bg-sidebar">
      <div className="flex items-center justify-between ff-divider-bottom px-3 py-2.5">
        <h2 className="ff-type-overline text-muted-foreground">
          Sections
        </h2>
        <IconButton
          label="Add section"
          onClick={() => dispatch({ type: 'section.add' })}
        >
          <Plus className="ff-icon" />
        </IconButton>
      </div>

      <div className="ff-scroll flex-1 overflow-y-auto px-2 py-2">
        <p className="truncate px-2 py-1 text-ui-sm font-semibold text-foreground" title={survey.title}>
          {survey.title || 'Untitled survey'}
        </p>

        <ul className="mt-1 space-y-0.5">
          {sections.map((section, sectionIndex) => {
            const collapsed = collapsedSections.has(section.id)
            const sectionSelected =
              selection.sectionId === section.id && !selection.blockId

            return (
              <li key={section.id}>
                <div
                  className={cx(
                    'group flex items-center gap-0.5 rounded-sm pr-0.5',
                    sectionSelected ? 'bg-primary-muted' : 'hover:bg-interaction-hover-subtle',
                  )}
                >
                  <IconButton
                    label={collapsed ? `Expand ${section.title}` : `Collapse ${section.title}`}
                    aria-expanded={!collapsed}
                    size="sm"
                    onClick={() => toggleSectionCollapsed(section.id)}
                  >
                    <ChevronRight
                      className={cx(
                        'ff-icon-sm transition-transform duration-150',
                        !collapsed && 'rotate-90',
                      )}
                    />
                  </IconButton>

                  <button
                    type="button"
                    onClick={() => {
                      selectSection(section.id)
                      onNavigate?.()
                    }}
                    className={cx(
                      'min-w-0 flex-1 truncate py-1 text-left text-ui-sm font-medium',
                      sectionSelected ? 'text-accent' : 'text-foreground',
                    )}
                  >
                    {section.title || 'Untitled section'}
                  </button>

                  <span className="flex opacity-0 transition-opacity group-hover:opacity-100 focus-within:opacity-100">
                    <IconButton
                      label={`Move section ${section.title} up`}
                      size="sm"
                      disabled={sectionIndex === 0}
                      onClick={() =>
                        dispatch({
                          type: 'section.move',
                          sectionId: section.id,
                          direction: -1,
                        })
                      }
                    >
                      <ChevronUp className="ff-icon-sm" />
                    </IconButton>
                    <IconButton
                      label={`Move section ${section.title} down`}
                      size="sm"
                      disabled={sectionIndex === sections.length - 1}
                      onClick={() =>
                        dispatch({
                          type: 'section.move',
                          sectionId: section.id,
                          direction: 1,
                        })
                      }
                    >
                      <ChevronDown className="ff-icon-sm" />
                    </IconButton>
                  </span>
                </div>

                {!collapsed && section.blocks.length > 0 && (
                  <ul className="mt-0.5 mb-1 ml-3 space-y-px ff-divider-start pl-1.5">
                    {section.blocks.map((block, blockIndex) => (
                      <OutlineItem
                        key={block.id}
                        block={block}
                        selected={selection.blockId === block.id}
                        isFirst={blockIndex === 0}
                        isLast={blockIndex === section.blocks.length - 1}
                        onSelect={() => {
                          selectBlock(section.id, block.id)
                          onNavigate?.()
                        }}
                        onMove={(direction) =>
                          dispatch({ type: 'block.move', blockId: block.id, direction })
                        }
                      />
                    ))}
                  </ul>
                )}
              </li>
            )
          })}
        </ul>
      </div>
    </nav>
  )
}

function OutlineItem({
  block,
  selected,
  isFirst,
  isLast,
  onSelect,
  onMove,
}: {
  block: SurveyBlock
  selected: boolean
  isFirst: boolean
  isLast: boolean
  onSelect: () => void
  onMove: (direction: -1 | 1) => void
}) {
  const descriptor = describeBlock(block)
  const Icon = descriptor.icon

  const label =
    block.type === 'input'
      ? block.field.prompt || 'Untitled question'
      : block.type === 'heading'
        ? block.content.text || 'Heading'
        : block.type === 'paragraph'
          ? block.content.text || 'Paragraph'
          : block.type === 'notice'
            ? block.content.title || block.content.text || 'Notice'
            : block.type === 'image'
              ? block.content.caption || 'Image'
              : 'Divider'

  const conditional =
    block.type === 'input' && block.field.behaviour.visibility.mode === 'conditional'

  return (
    <li
      className={cx(
        'group flex items-center gap-1 rounded-sm pr-0.5',
        selected ? 'bg-primary-muted' : 'hover:bg-interaction-hover-subtle',
      )}
    >
      <button
        type="button"
        onClick={onSelect}
        className="flex min-w-0 flex-1 items-center gap-1.5 py-1 pl-1 text-left"
      >
        <Icon
          className={cx('ff-icon-sm shrink-0', selected ? 'text-accent' : 'text-muted-foreground')}
          aria-hidden="true"
        />
        <span
          className={cx(
            'min-w-0 flex-1 truncate text-ui-sm',
            selected ? 'text-accent' : 'text-soft-foreground',
          )}
          title={label}
        >
          {label}
        </span>
        {conditional && (
          <Eye
            className="ff-icon-xs shrink-0 text-muted-foreground"
            aria-label="Shown conditionally"
          />
        )}
      </button>

      <span className="flex opacity-0 transition-opacity group-hover:opacity-100 focus-within:opacity-100">
        <IconButton
          label={`Move ${label} up`}
          size="xs"
          disabled={isFirst}
          onClick={() => onMove(-1)}
        >
          <ChevronUp className="ff-icon-xs" />
        </IconButton>
        <IconButton
          label={`Move ${label} down`}
          size="xs"
          disabled={isLast}
          onClick={() => onMove(1)}
        >
          <ChevronDown className="ff-icon-xs" />
        </IconButton>
      </span>
    </li>
  )
}
