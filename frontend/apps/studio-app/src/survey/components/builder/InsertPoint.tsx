import { useRef, useState } from 'react'
import { Plus } from 'lucide-react'

import type { ContentTypeId } from '../../model/contentCatalogue'
import { AddContentMenu } from './AddContentMenu'
import { cx } from '../shared/utils'

/**
 * The hairline-and-plus affordance shown between content items.
 *
 * It stays in the layout at a constant height so hovering never reflows the
 * document, and it remains reachable by keyboard: the button is always in the
 * tab order and becomes visible on focus.
 *
 * An open inserter is treated as the current selection: only one thing on the
 * canvas should look selected at a time, so opening it clears any selected
 * content.
 *
 * Three visual tiers, quietest first:
 *
 *   hinted     following the selected content — a standing offer to add after
 *              it, faint enough not to compete with the selection itself
 *   available  hover or keyboard focus
 *   open       the menu is showing, and this inserter holds the selection
 */
export function InsertPoint({
  onInsert,
  onDeselect,
  label,
  hinted = false,
}: {
  onInsert: (type: ContentTypeId) => void
  /** Clears the existing selection when this inserter becomes active. */
  onDeselect: () => void
  label: string
  /** True when this inserter sits directly beneath the selected content. */
  hinted?: boolean
}) {
  const [open, setOpen] = useState(false)
  const [hovered, setHovered] = useState(false)
  const [focused, setFocused] = useState(false)
  const triggerRef = useRef<HTMLButtonElement>(null)

  const available = hovered || focused
  const visible = available || open || hinted

  function toggle() {
    // Derive the next state from `open` rather than inside the updater: React
    // may run an updater during render, and clearing selection there would be
    // a state change in another component mid-render.
    const next = !open
    setOpen(next)
    if (next) onDeselect()
  }

  return (
    <div className="relative flex h-6 items-center justify-center">
      {/*
        The whole strip is the control, not just the circle: the rail is the
        visual affordance, so the click target matches what the eye sees.
        Hover state lives on the button itself, which means pointer and
        keyboard both drive it through one element.
      */}
      <button
        ref={triggerRef}
        type="button"
        aria-label={label}
        aria-expanded={open}
        aria-haspopup="menu"
        onFocus={() => setFocused(true)}
        onBlur={() => setFocused(false)}
        onMouseEnter={() => setHovered(true)}
        onMouseLeave={() => setHovered(false)}
        onClick={toggle}
        // The focus ring is drawn on the circle instead, so keyboard focus
        // reads as a control rather than a full-width band.
        className="group/insert absolute inset-0 flex items-center justify-center focus-visible:outline-none"
      >
        <span
          aria-hidden="true"
          className={cx(
            'absolute inset-x-0 top-1/2 h-px -translate-y-1/2 transition-colors duration-150',
            open
              ? 'bg-primary-border'
              : available
                ? 'bg-border'
                : // The hinted rail stays off: a full-width line under the
                  // selected content would read as a border on it.
                  'bg-transparent',
          )}
        />

        <span
          aria-hidden="true"
          className={cx(
            'relative z-10 flex h-5 w-5 items-center justify-center rounded-full ff-border-width-ui transition-all duration-150',
            'group-focus-visible/insert:ring-2 group-focus-visible/insert:ring-ring group-focus-visible/insert:ring-offset-2',
            !visible && 'border-transparent bg-transparent text-transparent opacity-0',
            open && 'border-primary bg-primary-muted text-accent opacity-100',
            !open && available && 'border-input bg-card text-muted-foreground opacity-100',
            // Quieter than hover: same shape, softened by opacity so it reads
            // as an offer rather than a control demanding attention.
            !open &&
              !available &&
              hinted &&
              'border-border bg-card text-muted-foreground opacity-45',
          )}
        >
          <Plus className="ff-icon-sm" />
        </span>
      </button>

      {open && (
        <AddContentMenu
          triggerRef={triggerRef}
          onClose={() => {
            setOpen(false)
            triggerRef.current?.focus()
          }}
          onSelect={(type) => {
            setOpen(false)
            onInsert(type)
          }}
        />
      )}
    </div>
  )
}
