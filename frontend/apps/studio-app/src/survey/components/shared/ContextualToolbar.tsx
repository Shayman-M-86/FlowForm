import type { ReactNode } from 'react'

import { cx } from './utils'

/**
 * A small floating bar of actions that appears against the currently selected
 * thing — content on the canvas, a section header, and so on.
 *
 * Positioning is deliberately left to the consumer: the toolbar knows how it
 * looks, not where it belongs. Pass Tailwind positioning through `className`
 * (the component supplies `absolute` and a stacking context, so consumers only
 * need the offsets):
 *
 *   <ContextualToolbar className="-top-6 right-2">…</ContextualToolbar>
 *   <ContextualToolbar className="top-1 -right-10 flex-col">…</ContextualToolbar>
 *
 * Clicks are stopped at the container. These toolbars sit inside surfaces that
 * select on click, and without this every action would re-fire that selection.
 */
export function ContextualToolbar({
  className,
  label,
  children,
}: {
  /** Tailwind positioning, e.g. "-top-6 right-2". */
  className?: string
  /** Names the group for assistive technology. */
  label: string
  children: ReactNode
}) {
  return (
    <div
      role="toolbar"
      aria-label={label}
      onClick={(event) => event.stopPropagation()}
      className={cx(
        'ff-animate-in absolute z-10 flex items-center gap-0.5 rounded-md',
        'ff-border-subtle bg-card px-0.5 py-0.5 shadow-xs',
        className,
      )}
    >
      {children}
    </div>
  )
}

/** A hairline divider for grouping actions within a toolbar. */
export function ToolbarSeparator({ className }: { className?: string }) {
  return (
    <span
      aria-hidden="true"
      className={cx('mx-0.5 h-4 w-px shrink-0 bg-border', className)}
    />
  )
}
