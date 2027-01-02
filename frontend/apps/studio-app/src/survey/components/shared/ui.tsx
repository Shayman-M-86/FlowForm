import {
  useLayoutEffect,
  useRef,
  type ReactNode,
  type TextareaHTMLAttributes,
} from 'react'

import { cx } from './utils'

/* ------------------------------------------------------------------ */
/* Buttons                                                             */
/* ------------------------------------------------------------------ */

type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'destructive'
type ControlSize = 'sm' | 'md' | 'lg' | 'xl'

const BUTTON_VARIANTS: Record<ButtonVariant, string> = {
  primary:
    'bg-primary text-primary-foreground ff-border-width-ui border-primary hover:bg-primary-saturated disabled:hover:bg-primary',
  secondary:
    'bg-muted text-foreground ff-border-control hover:bg-primary-muted disabled:hover:bg-muted',
  ghost:
    'bg-transparent text-soft-foreground ff-border-width-ui border-transparent hover:bg-interaction-hover hover:text-foreground disabled:hover:bg-transparent',
  destructive:
    'bg-card text-destructive ff-border-width-ui border-destructive-border hover:bg-destructive-muted disabled:hover:bg-card',
}

const BUTTON_SIZES: Record<ControlSize, string> = {
  sm: 'ff-control-sm px-2 text-ui-sm',
  md: 'ff-control-md px-3 text-ui',
  lg: 'ff-control-lg px-5 text-ui',
  xl: 'ff-control-xl px-4 text-body',
}

export function Button({
  variant = 'secondary',
  size = 'md',
  className,
  ref,
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: ButtonVariant
  size?: ControlSize
  ref?: React.Ref<HTMLButtonElement>
}) {
  return (
    <button
      type="button"
      ref={ref}
      {...props}
      className={cx(
        'inline-flex items-center justify-center gap-1.5 rounded-md font-medium transition-colors',
        'disabled:cursor-not-allowed disabled:opacity-45',
        BUTTON_SIZES[size],
        BUTTON_VARIANTS[variant],
        className,
      )}
    />
  )
}

/** An icon-only button. `label` is required so it always has an accessible name. */
export function IconButton({
  label,
  className,
  active,
  size = 'md',
  ...props
}: Omit<React.ButtonHTMLAttributes<HTMLButtonElement>, 'aria-label'> & {
  label: string
  active?: boolean
  size?: 'xs' | 'sm' | 'md'
}) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      {...props}
      className={cx(
        'inline-flex shrink-0 items-center justify-center rounded-md transition-colors',
        `ff-icon-control-${size}`,
        'disabled:cursor-not-allowed disabled:opacity-40',
        active
          ? 'bg-primary-muted text-accent'
          : 'text-muted-foreground hover:bg-interaction-hover hover:text-foreground disabled:hover:bg-transparent',
        className,
      )}
    />
  )
}

/* ------------------------------------------------------------------ */
/* Form controls (builder-side)                                        */
/* ------------------------------------------------------------------ */

export function Field({
  label,
  hint,
  htmlFor,
  children,
}: {
  label: string
  hint?: string
  htmlFor?: string
  children: ReactNode
}) {
  return (
    <div className="space-y-1.5">
      <label
        htmlFor={htmlFor}
        className="block ff-type-label text-soft-foreground"
      >
        {label}
      </label>
      {children}
      {hint && <p className="text-caption text-muted-foreground">{hint}</p>}
    </div>
  )
}

export function Toggle({
  checked,
  onChange,
  label,
  description,
  disabled,
}: {
  checked: boolean
  onChange: (value: boolean) => void
  label: string
  description?: string
  disabled?: boolean
}) {
  return (
    <label
      className={cx(
        'flex items-start gap-2.5',
        disabled ? 'cursor-not-allowed opacity-60' : 'cursor-pointer',
      )}
    >
      <input
        type="checkbox"
        checked={checked}
        disabled={disabled}
        onChange={(event) => onChange(event.target.checked)}
        className="mt-0.5 h-4 w-4 shrink-0 accent-primary"
      />
      <span className="min-w-0">
        <span className="block text-ui text-foreground">{label}</span>
        {description && (
          <span className="block text-caption text-muted-foreground">
            {description}
          </span>
        )}
      </span>
    </label>
  )
}

/**
 * A segmented control. Uses real radio semantics so that arrow keys work and
 * the current choice is announced.
 */
export function SegmentedControl<T extends string>({
  value,
  onChange,
  options,
  name,
  label,
}: {
  value: T
  onChange: (value: T) => void
  options: Array<{ value: T; label: string }>
  name: string
  label: string
}) {
  return (
    <div
      role="radiogroup"
      aria-label={label}
      className="inline-flex w-full rounded-md ff-border-control bg-muted p-0.5"
    >
      {options.map((option) => {
        const id = `${name}-${option.value}`
        const selected = option.value === value
        return (
          <div key={option.value} className="min-w-0 flex-1">
            <input
              type="radio"
              id={id}
              name={name}
              className="peer sr-only"
              checked={selected}
              onChange={() => onChange(option.value)}
            />
            <label
              htmlFor={id}
              className={cx(
                'block cursor-pointer truncate rounded-sm px-2 py-1 text-center text-ui-sm transition-colors',
                'peer-focus-visible:outline-2 peer-focus-visible:outline-ring',
                selected
                  ? 'bg-card font-medium text-foreground shadow-xs'
                  : 'text-muted-foreground hover:text-foreground',
              )}
            >
              {option.label}
            </label>
          </div>
        )
      })}
    </div>
  )
}

/* ------------------------------------------------------------------ */
/* Auto-growing textarea for inline document editing                   */
/* ------------------------------------------------------------------ */

/**
 * A textarea that grows with its content, so inline editing in the canvas
 * never shows a scrollbar or a fixed box that breaks the document feel.
 */
export function AutoTextarea({
  value,
  className,
  ...props
}: TextareaHTMLAttributes<HTMLTextAreaElement> & { value: string }) {
  const ref = useRef<HTMLTextAreaElement>(null)

  useLayoutEffect(() => {
    const node = ref.current
    if (!node) return
    const fit = () => {
      node.style.height = 'auto'
      node.style.height = `${node.scrollHeight}px`
    }
    fit()
    if (typeof ResizeObserver === 'undefined') return
    let width = node.clientWidth
    const observer = new ResizeObserver(() => {
      if (width === node.clientWidth) return
      width = node.clientWidth
      fit()
    })
    observer.observe(node)
    return () => observer.disconnect()
  }, [value])

  return (
    <textarea
      ref={ref}
      rows={1}
      value={value}
      {...props}
      className={cx('resize-none overflow-hidden', className)}
    />
  )
}

/* ------------------------------------------------------------------ */
/* Misc                                                                */
/* ------------------------------------------------------------------ */

export function Badge({
  children,
  tone = 'neutral',
}: {
  children: ReactNode
  tone?: 'neutral' | 'accent' | 'info' | 'success'
}) {
  const tones = {
    neutral: 'bg-muted text-muted-foreground border-border',
    accent: 'bg-primary-muted text-accent border-primary-border',
    info: 'bg-info-muted text-info border-info-border',
    success: 'bg-success-muted text-success border-success-border',
  }
  return (
    <span
      className={cx(
        'inline-flex items-center rounded-xs ff-border-width-ui px-1.5 py-px text-ui-xs font-medium',
        tones[tone],
      )}
    >
      {children}
    </span>
  )
}
