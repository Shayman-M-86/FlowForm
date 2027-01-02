import { Check, Maximize, Monitor, Redo2, Smartphone, Undo2 } from 'lucide-react'

import type { BuilderView, PreviewDevice } from '../../contracts/surfaces'
import { Badge, IconButton } from '../shared/ui'
import { useRecentlySaved } from '../shared/hooks'
import { cx } from '../shared/utils'

/** Standalone title editor suitable for an existing application top bar. */
export function SurveyTitleControl({
  title,
  onTitleChange,
  status,
  inputId = 'survey-title',
  className,
}: {
  title: string
  onTitleChange: (title: string) => void
  status?: 'draft' | 'published'
  inputId?: string
  className?: string
}) {
  return (
    <div className={cx('ff-surface flex min-w-0 flex-1 items-center gap-2', className)}>
      <label htmlFor={inputId} className="sr-only">
        Survey title
      </label>
      <input
        id={inputId}
        type="text"
        value={title}
        placeholder="Untitled survey"
        onChange={(event) => onTitleChange(event.target.value)}
        className={cx(
          'w-full min-w-28 flex-1 rounded-md ff-border-width-ui border-transparent bg-transparent px-2 py-1',
          'text-ui font-medium text-foreground hover:border-border focus:border-primary focus:bg-card',
          'focus:ring-2 focus:ring-ring/20 focus:outline-none',
        )}
      />

      {status && (
        <span className="hidden sm:inline">
          <Badge tone="neutral">{status === 'draft' ? 'Draft' : 'Published'}</Badge>
        </span>
      )}
    </div>
  )
}

/** Generic authoring save state; the host supplies its own labels and signal. */
export function SaveStatus({
  savedAt,
  available = true,
  recentLabel = 'Saved',
  idleLabel = 'Saved',
  unavailableLabel = 'Saving unavailable',
  className,
}: {
  savedAt: number | null
  available?: boolean
  recentLabel?: string
  idleLabel?: string
  unavailableLabel?: string
  className?: string
}) {
  const justSaved = useRecentlySaved(savedAt)

  return (
    <span
      aria-live="polite"
      className={cx(
        'ff-surface shrink-0 items-center gap-1 text-caption transition-colors',
        justSaved ? 'text-success' : 'text-muted-foreground',
        className,
      )}
    >
      {available ? (
        <>
          <Check
            className={cx('ff-icon-sm', !justSaved && 'opacity-0')}
            aria-hidden="true"
          />
          {justSaved ? recentLabel : idleLabel}
        </>
      ) : (
        unavailableLabel
      )}
    </span>
  )
}

/** Undo/redo controls with no dependency on the prototype store. */
export function HistoryActions({
  canUndo,
  canRedo,
  onUndo,
  onRedo,
  className,
}: {
  canUndo: boolean
  canRedo: boolean
  onUndo: () => void
  onRedo: () => void
  className?: string
}) {
  return (
    <span className={cx('ff-surface inline-flex items-center gap-1', className)}>
      <IconButton label="Undo" disabled={!canUndo} onClick={onUndo}>
        <Undo2 className="ff-icon" />
      </IconButton>
      <IconButton label="Redo" disabled={!canRedo} onClick={onRedo}>
        <Redo2 className="ff-icon" />
      </IconButton>
    </span>
  )
}

/** Builder/preview mode switch that can be placed in any host toolbar. */
export function BuilderPreviewSwitch({
  value,
  onValueChange,
  className,
}: {
  value: BuilderView
  onValueChange: (value: BuilderView) => void
  className?: string
}) {
  return (
    <div
      role="group"
      aria-label="Mode"
      className={cx('ff-surface flex rounded-md ff-border-control p-0.5', className)}
    >
      {(['builder', 'preview'] as const).map((option) => (
        <button
          key={option}
          type="button"
          aria-pressed={value === option}
          onClick={() => onValueChange(option)}
          className={cx(
            'rounded-sm px-2.5 py-1 text-ui-sm font-medium capitalize transition-colors',
            value === option
              ? 'bg-primary-muted text-accent'
              : 'text-muted-foreground hover:text-foreground',
          )}
        >
          {option}
        </button>
      ))}
    </div>
  )
}

/** Preview viewport switch, independent of how the host stores that choice. */
export function PreviewDeviceSwitch({
  onFullscreen,
  value,
  onValueChange,
  className,
}: {
  onFullscreen: () => void
  value: PreviewDevice
  onValueChange: (value: PreviewDevice) => void
  className?: string
}) {
  return (
    <div
      role="group"
      aria-label="Preview device"
      className={cx(
        'ff-surface ff-animate-in flex rounded-md ff-border-control p-0.5',
        className,
      )}
    >
      {value === 'desktop' && (
        <IconButton label="Fullscreen preview" onClick={onFullscreen}>
          <Maximize className="ff-icon" />
        </IconButton>
      )}
      <IconButton
        label="Desktop preview"
        active={value === 'desktop'}
        onClick={() => onValueChange('desktop')}
      >
        <Monitor className="ff-icon" />
      </IconButton>
      <IconButton
        label="Mobile preview"
        active={value === 'mobile'}
        onClick={() => onValueChange('mobile')}
      >
        <Smartphone className="ff-icon" />
      </IconButton>
    </div>
  )
}
