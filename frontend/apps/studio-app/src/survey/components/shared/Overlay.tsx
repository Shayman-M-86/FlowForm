import { useEffect, useRef, type ReactNode } from 'react'

import { cx } from './utils'

/**
 * Overlay surfaces used at narrow widths, where the builder's side panels are
 * not on screen.
 *
 * Both variants are modal dialogs: they trap focus, close on Escape and on a
 * click outside, and restore focus to whatever opened them. That behaviour is
 * shared here so the sheet and the drawer cannot drift apart.
 */

function useModalBehaviour(onClose: () => void) {
  const panelRef = useRef<HTMLDivElement>(null)
  const restoreRef = useRef<HTMLElement | null>(null)

  // Callers pass inline arrows, so keeping onClose in a ref lets the setup
  // effect run exactly once. Re-running it would re-focus the panel on every
  // render, and moving focus updates selection, which renders again.
  const closeRef = useRef(onClose)
  useEffect(() => {
    closeRef.current = onClose
  }, [onClose])

  useEffect(() => {
    restoreRef.current = document.activeElement as HTMLElement | null

    // Focus the first control inside, falling back to the panel itself.
    const panel = panelRef.current
    const focusable = panel?.querySelector<HTMLElement>(
      'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])',
    )
    ;(focusable ?? panel)?.focus()

    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        event.stopPropagation()
        closeRef.current()
        return
      }

      if (event.key !== 'Tab') return

      const nodes = panelRef.current?.querySelectorAll<HTMLElement>(
        'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      )
      if (!nodes || nodes.length === 0) return

      const list = Array.from(nodes).filter((node) => node.offsetParent !== null)
      if (list.length === 0) return

      const first = list[0]
      const last = list[list.length - 1]

      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault()
        first.focus()
      }
    }

    document.addEventListener('keydown', handleKeyDown)
    return () => {
      document.removeEventListener('keydown', handleKeyDown)
      restoreRef.current?.focus?.()
    }
    // Set up once per mount: this hook's surfaces are conditionally rendered,
    // so mounting and opening are the same event.
  }, [])

  return panelRef
}

/**
 * A bottom sheet. Used for the inspector on phones: it keeps the document
 * visible above it and sits within thumb reach, which a side panel cannot do
 * at this width.
 */
export function BottomSheet({
  label,
  onClose,
  children,
  footer,
}: {
  label: string
  onClose: () => void
  children: ReactNode
  footer?: ReactNode
}) {
  const panelRef = useModalBehaviour(onClose)

  return (
    <div className="fixed inset-0 z-50 flex flex-col justify-end xl:hidden">
      <div
        className="ff-overlay-scrim"
        onClick={onClose}
        aria-hidden="true"
      />

      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-label={label}
        tabIndex={-1}
        className={cx(
          'ff-overlay-sheet relative flex flex-col rounded-t-lg ff-divider-top bg-card shadow-lg',
        )}
      >
        {/* A grab affordance: this reads as a sheet rather than a stuck panel. */}
        <div className="flex shrink-0 justify-center pt-2 pb-1">
          <span className="h-1 w-9 rounded-full bg-input" aria-hidden="true" />
        </div>

        {children}

        {footer}
      </div>
    </div>
  )
}

/** A left slide-over, used for the document outline at narrow widths. */
export function SlideOver({
  label,
  onClose,
  children,
}: {
  label: string
  onClose: () => void
  children: ReactNode
}) {
  const panelRef = useModalBehaviour(onClose)

  return (
    <div className="fixed inset-0 z-50 flex md:hidden">
      <div
        className="ff-overlay-scrim"
        onClick={onClose}
        aria-hidden="true"
      />

      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-label={label}
        tabIndex={-1}
        className={cx(
          'ff-overlay-drawer relative flex h-full max-w-80 flex-col ff-divider-end bg-muted shadow-lg',
        )}
      >
        {children}
      </div>
    </div>
  )
}
