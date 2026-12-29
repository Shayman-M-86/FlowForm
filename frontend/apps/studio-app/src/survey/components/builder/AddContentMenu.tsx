import { useMemo, useState, type RefObject } from 'react'
import { Search } from 'lucide-react'

import {
  CONTENT_GROUPS,
  CONTENT_TYPES,
  type ContentTypeDescriptor,
  type ContentTypeId,
} from '../../model/contentCatalogue'
import { useDismissable } from '../shared/hooks'
import { cx } from '../shared/utils'

/**
 * The Add Content menu.
 *
 * Authors choose a concrete thing — "Rating", "Multiple choice" — rather than
 * first choosing "Question" and then a family. Unavailable advanced types are
 * shown but plainly disabled, never as controls that quietly do nothing.
 */
export function AddContentMenu({
  onSelect,
  onClose,
  triggerRef,
  align = 'center',
}: {
  onSelect: (type: ContentTypeId) => void
  onClose: () => void
  triggerRef?: RefObject<HTMLElement | null>
  align?: 'center' | 'left'
}) {
  const [query, setQuery] = useState('')
  const [activeIndex, setActiveIndex] = useState(0)
  const containerRef = useDismissable(true, onClose, triggerRef)

  const matches = useMemo(() => {
    const needle = query.trim().toLowerCase()
    if (!needle) return CONTENT_TYPES

    return CONTENT_TYPES.filter((type) => {
      const haystack = [type.label, type.description, type.group, ...type.keywords]
        .join(' ')
        .toLowerCase()
      return haystack.includes(needle)
    })
  }, [query])

  // Only selectable rows participate in keyboard navigation.
  const selectable = useMemo(() => matches.filter((type) => type.available), [matches])

  function choose(type: ContentTypeDescriptor) {
    if (!type.available) return
    onSelect(type.id)
  }

  function handleKeyDown(event: React.KeyboardEvent) {
    if (event.key === 'ArrowDown') {
      event.preventDefault()
      setActiveIndex((index) => Math.min(index + 1, selectable.length - 1))
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      setActiveIndex((index) => Math.max(index - 1, 0))
    } else if (event.key === 'Enter') {
      event.preventDefault()
      const type = selectable[activeIndex]
      if (type) choose(type)
    }
  }

  const activeId = selectable[activeIndex]?.id

  const groups = CONTENT_GROUPS.map((group) => ({
    group,
    items: matches.filter((type) => type.group === group),
  })).filter((entry) => entry.items.length > 0)

  return (
    <div
      ref={containerRef}
      className={cx(
        'ff-animate-pop absolute top-full z-30 mt-1.5 w-80 origin-top overflow-hidden rounded-lg ff-border-subtle bg-card shadow-lg',
        align === 'center' ? 'left-1/2 -translate-x-1/2' : 'left-0',
      )}
    >
      <div className="flex items-center gap-2 ff-divider-bottom px-3 py-2">
        <Search className="ff-icon shrink-0 text-muted-foreground" aria-hidden="true" />
        <input
          autoFocus
          type="text"
          value={query}
          placeholder="Search content"
          aria-label="Search content types"
          onChange={(event) => {
            setQuery(event.target.value)
            setActiveIndex(0)
          }}
          onKeyDown={handleKeyDown}
          className="w-full bg-transparent text-ui text-foreground placeholder:text-muted-foreground focus:outline-none"
        />
      </div>

      <div className="ff-scroll max-h-80 overflow-y-auto py-1.5">
        {groups.length === 0 && (
          <p className="px-3 py-6 text-center text-ui text-muted-foreground">
            No content matches “{query}”.
          </p>
        )}

        {groups.map(({ group, items }) => (
          <div key={group} className="mb-1 last:mb-0">
            <p className="px-3 py-1 ff-type-overline text-muted-foreground">
              {group}
            </p>
            {items.map((type) => {
              const Icon = type.icon
              const isActive = type.id === activeId
              return (
                <button
                  key={type.id}
                  type="button"
                  disabled={!type.available}
                  onClick={() => choose(type)}
                  onMouseEnter={() => {
                    const index = selectable.findIndex((item) => item.id === type.id)
                    if (index >= 0) setActiveIndex(index)
                  }}
                  className={cx(
                    'flex w-full items-start gap-2.5 px-3 py-1.5 text-left transition-colors',
                    type.available
                      ? isActive
                        ? 'bg-primary-muted'
                        : 'hover:bg-muted'
                      : 'cursor-not-allowed opacity-55',
                  )}
                >
                  <Icon
                    className={cx(
                      'mt-0.5 ff-icon shrink-0',
                      isActive && type.available ? 'text-accent' : 'text-muted-foreground',
                    )}
                    aria-hidden="true"
                  />
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-1.5">
                      <span className="text-ui font-medium text-foreground">{type.label}</span>
                      {!type.available && (
                        <span className="rounded-xs ff-border-subtle bg-muted px-1 text-ui-micro font-medium text-muted-foreground">
                          Coming soon
                        </span>
                      )}
                    </span>
                    <span className="block text-caption text-muted-foreground">
                      {type.description}
                    </span>
                  </span>
                </button>
              )
            })}
          </div>
        ))}
      </div>
    </div>
  )
}
