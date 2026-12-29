import { useEffect, useRef, useState } from 'react'

/**
 * Closes on outside pointer-down and on Escape, and restores focus to the
 * trigger so keyboard users are not stranded.
 */
export function useDismissable(
  open: boolean,
  onClose: () => void,
  triggerRef?: React.RefObject<HTMLElement | null>,
) {
  const containerRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!open) return

    function handlePointerDown(event: MouseEvent) {
      const target = event.target as Node
      if (containerRef.current?.contains(target)) return
      if (triggerRef?.current?.contains(target)) return
      onClose()
    }

    function handleKeyDown(event: KeyboardEvent) {
      if (event.key !== 'Escape') return
      event.stopPropagation()
      onClose()
      triggerRef?.current?.focus()
    }

    document.addEventListener('mousedown', handlePointerDown)
    document.addEventListener('keydown', handleKeyDown)
    return () => {
      document.removeEventListener('mousedown', handlePointerDown)
      document.removeEventListener('keydown', handleKeyDown)
    }
  }, [open, onClose, triggerRef])

  return containerRef
}

/** Shows a recent-state signal briefly after a timestamp changes. */
export function useRecentlySaved(savedAt: number | null, duration = 1800): boolean {
  const [expired, setExpired] = useState<number | null>(null)

  useEffect(() => {
    if (savedAt === null) return
    const timer = window.setTimeout(() => setExpired(savedAt), duration)
    return () => window.clearTimeout(timer)
  }, [savedAt, duration])

  return savedAt !== null && savedAt !== expired
}
