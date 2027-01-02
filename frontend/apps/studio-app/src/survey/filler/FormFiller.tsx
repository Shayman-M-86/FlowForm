import {
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from 'react'
import { ArrowLeft, ArrowRight, Check, CheckCircle2, RotateCcw } from 'lucide-react'

import type { SurveySection } from '../model/survey'
import { isInputBlock } from '../model/survey'
import type { AnswerValue } from '../model/response'
import { getAnswerValue, isAnswerEmpty } from '../model/response'
import { visibleSections as getVisibleSections } from '../model/visibleSections'
import { validateAnswer } from '../utils/validation'
import type { FormFillerController } from '../contracts/surfaces'
import { RenderedBlock } from './RenderedBlock'
import { Button } from '../components/shared/ui'
import { useRecentlySaved } from '../components/shared/hooks'
import { cx } from '../components/shared/utils'

export type FormFillerLayout = 'responsive' | 'desktop' | 'mobile'
export type MobileFrame = 'none' | 'device'

export interface FormFillerProps {
  controller: FormFillerController
  workspace?: { step: number; onStep: (index: number) => void }
  layout?: FormFillerLayout
  mobileFrame?: MobileFrame
  className?: string
  /** Optional host-owned content shown beneath the completion message. */
  completionDetails?: ReactNode
}

/**
 * The respondent experience.
 *
 * Desktop renders the whole document continuously; mobile renders one section
 * at a time with its own progress and navigation. Both read the same survey
 * definition and write through the same incremental commit function — the
 * difference is sequencing, not a second implementation.
 */
export function FormFiller({
  controller,
  workspace,
  layout = 'responsive',
  mobileFrame = 'none',
  className,
  completionDetails,
}: FormFillerProps) {
  const isNarrowViewport = useSyncExternalStore(
    subscribeToNarrowViewport,
    isNarrowViewportSnapshot,
    () => false,
  )
  const resolvedLayout =
    layout === 'responsive' ? (isNarrowViewport ? 'mobile' : 'desktop') : layout

  return (
    <div className={cx('ff-surface ff-form-filler h-full min-h-0', className)}>
      {resolvedLayout === 'mobile' ? (
        <MobileSurvey
          store={controller}
          workspace={workspace}
          framed={mobileFrame === 'device'}
          completionDetails={completionDetails}
        />
      ) : (
        <DesktopSurvey inWorkspace={!!workspace} store={controller} completionDetails={completionDetails} />
      )}
    </div>
  )
}

const NARROW_VIEWPORT_QUERY = '(max-width: 47.999rem)'

function isNarrowViewportSnapshot(): boolean {
  return typeof window !== 'undefined' && window.matchMedia(NARROW_VIEWPORT_QUERY).matches
}

function subscribeToNarrowViewport(onStoreChange: () => void): () => void {
  if (typeof window === 'undefined') return () => undefined
  const media = window.matchMedia(NARROW_VIEWPORT_QUERY)
  media.addEventListener('change', onStoreChange)
  return () => media.removeEventListener('change', onStoreChange)
}

/* ------------------------------------------------------------------ */
/* Shared logic                                                        */
/* ------------------------------------------------------------------ */

function useSurveyRun(store: FormFillerController) {
  const { survey, response, saveAnswer } = store
  const [showErrors, setShowErrors] = useState(false)
  const [touched, setTouched] = useState<Set<string>>(new Set())

  /** Sections with their currently visible blocks, recomputed on every answer. */
  const visibleSections = useMemo(() => getVisibleSections(survey, response), [survey, response])

  const visibleFields = useMemo(
    () =>
      visibleSections
        .flatMap((entry) => entry.blocks)
        .filter(isInputBlock)
        .map((block) => block.field),
    [visibleSections],
  )

  const answeredCount = visibleFields.filter(
    (field) => !isAnswerEmpty(getAnswerValue(response, field.id)),
  ).length

  const progress =
    visibleFields.length === 0
      ? 0
      : Math.round((answeredCount / visibleFields.length) * 100)

  /** Errors for currently visible fields only — hidden fields never block. */
  const errors = useMemo(() => {
    const map = new Map<string, string>()
    for (const field of visibleFields) {
      const error = validateAnswer(field, getAnswerValue(response, field.id))
      if (error) map.set(field.id, error)
    }
    return map
  }, [visibleFields, response])

  function errorFor(fieldId: string): string | null {
    if (!showErrors && !touched.has(fieldId)) return null
    return errors.get(fieldId) ?? null
  }

  function change(fieldId: string, value: AnswerValue) {
    saveAnswer(fieldId, value)
    setTouched((current) => new Set(current).add(fieldId))
  }

  return {
    visibleSections,
    visibleFields,
    errors,
    errorFor,
    change,
    progress,
    answeredCount,
    showErrors,
    setShowErrors,
  }
}

/** Moves focus to the first invalid field and scrolls it into view. */
function focusFirstError(fieldIds: string[]) {
  for (const fieldId of fieldIds) {
    const node = document.getElementById(`field-${fieldId}`)
    if (node) {
      node.scrollIntoView({ behavior: 'smooth', block: 'center' })
      if (node instanceof HTMLElement) node.focus({ preventScroll: true })
      return
    }
    const prompt = document.getElementById(`field-${fieldId}-prompt`)
    prompt?.scrollIntoView({ behavior: 'smooth', block: 'center' })
    return
  }
}

/* ------------------------------------------------------------------ */
/* Desktop                                                             */
/* ------------------------------------------------------------------ */

function DesktopSurvey({
  inWorkspace,
  store,
  completionDetails,
}: {
  inWorkspace: boolean
  store: FormFillerController
  completionDetails?: ReactNode
}) {
  const { survey, response, completeResponse, restartResponse, answerSavedAt } = store
  const run = useSurveyRun(store)
  const justSaved = useRecentlySaved(answerSavedAt)

  if (response.status === 'completed') {
    return <Completion store={store} details={completionDetails} />
  }

  function submit() {
    run.setShowErrors(true)
    if (run.errors.size > 0) {
      focusFirstError(Array.from(run.errors.keys()))
      return
    }
    completeResponse()
  }

  return (
    <div data-preview-scroll className="ff-form-filler ff-scroll h-full overflow-y-auto bg-background">
      <div className={inWorkspace ? 'pt-6' : 'sticky top-0 z-10 ff-divider-bottom bg-background/90 py-3 backdrop-blur'}>
        <div className="ff-document-width">
          <div className={cx('flex items-center gap-3', inWorkspace && 'h-4')}>
            {inWorkspace ? <span className="flex-1 ff-type-section-label text-muted-foreground">Preview</span>
              : <p className="min-w-0 flex-1 truncate text-ui-sm font-medium text-foreground">{survey.title}</p>}
            <SavedIndicator visible={justSaved} />
            <p className="shrink-0 text-caption text-muted-foreground tabular-nums">
              {run.answeredCount} of {run.visibleFields.length} answered
            </p>
          </div>
          {inWorkspace && <h1 className="mt-1 min-h-[calc(var(--ff-leading-display)+1px)] text-display font-semibold break-words">{survey.title}</h1>}
          <div role="progressbar" aria-valuenow={run.progress} aria-valuemin={0} aria-valuemax={100}
            aria-label="Survey progress" className="mt-1.5 h-1 overflow-hidden rounded-full bg-border">
            <div className="ff-progress-fill h-full rounded-full bg-primary" style={{ width: `${run.progress}%` }} />
          </div>
        </div>
      </div>
      <div className={cx('ff-document-width pb-6', inWorkspace ? 'pt-2.5' : 'pt-6')}>
        <div className="space-y-7">
          {run.visibleSections.map(({ section, blocks }, index) => (
              <section key={section.id} data-preview-section={section.id} aria-labelledby={`section-${section.id}`}
                className="rounded-xl border bg-card shadow-sm">
                <SectionHeading section={section} number={index + 1} />
                <div className="space-y-8 px-5 py-6 sm:px-9 sm:py-8">
                  {blocks.map((block) => (
                    <RenderedBlock
                      key={block.id}
                      block={block}
                      value={
                        isInputBlock(block)
                          ? getAnswerValue(response, block.field.id)
                          : null
                      }
                      error={isInputBlock(block) ? run.errorFor(block.field.id) : null}
                      onChange={(value) =>
                        isInputBlock(block) && run.change(block.field.id, value)
                      }
                    />
                  ))}
                </div>
              </section>
            ),
          )}
        </div>

        <div className="mt-12 ff-divider-top pt-6">
          {run.showErrors && run.errors.size > 0 && (
            <p role="alert" className="mb-3 text-ui font-medium text-destructive">
              Please check {run.errors.size}{' '}
              {run.errors.size === 1 ? 'question' : 'questions'} above before
              submitting.
            </p>
          )}
          <div className="flex flex-wrap items-center gap-3">
            <Button variant="primary" size="lg" onClick={submit}>
              Submit response
            </Button>
            {restartResponse && (
              <Button variant="ghost" size="lg" onClick={restartResponse} className="px-3">
                <RotateCcw className="ff-icon" aria-hidden="true" />
                Start again
              </Button>
            )}
          </div>
          <p className="mt-3 text-ui-sm text-muted-foreground">
            Your answers are saved automatically as you go.
          </p>
        </div>
      </div>
    </div>
  )
}

function SectionHeading({ section, number }: { section: SurveySection; number: number }) {
  return (
    <div className="ff-divider-bottom px-5 py-5 sm:px-9">
      <p className="ff-type-overline text-muted-foreground">Section {number}</p>
      <h2
        id={`section-${section.id}`}
        className="ff-type-section-title text-foreground"
      >
        {section.title || 'Untitled section'}
      </h2>
      {section.description && (
        <p className="mt-1.5 text-body-lg text-soft-foreground">
          {section.description}
        </p>
      )}
    </div>
  )
}

/* ------------------------------------------------------------------ */
/* Mobile                                                              */
/* ------------------------------------------------------------------ */

function MobileSurvey({
  workspace,
  store,
  framed,
  completionDetails,
}: {
  store: FormFillerController
  workspace?: FormFillerProps['workspace']
  framed: boolean
  completionDetails?: ReactNode
}) {
  const { response, completeResponse, answerSavedAt } = store
  const run = useSurveyRun(store)
  const justSaved = useRecentlySaved(answerSavedAt)
  const [localStep, setLocalStep] = useState(0)
  const stepIndex = workspace?.step ?? localStep
  const setStepIndex = workspace?.onStep ?? setLocalStep
  const scrollRef = useRef<HTMLDivElement>(null)

  // A section with no visible content would be an empty step, so skip them.
  const steps = run.visibleSections
  const safeIndex = Math.min(stepIndex, Math.max(0, steps.length - 1))
  const step = steps[safeIndex]

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: 0 })
  }, [safeIndex])

  if (response.status === 'completed') {
    return (
      <MobileViewport framed={framed}>
        <Completion store={store} compact details={completionDetails} />
      </MobileViewport>
    )
  }

  if (!step) {
    return (
      <MobileViewport framed={framed}>
        <div className="flex h-full items-center justify-center px-6 text-center">
          <p className="text-body text-muted-foreground">
            This survey has no visible content yet.
          </p>
        </div>
      </MobileViewport>
    )
  }

  const stepFieldIds = step.blocks.filter(isInputBlock).map((block) => block.field.id)
  const stepErrors = stepFieldIds.filter((fieldId) => run.errors.has(fieldId))
  const isLast = safeIndex === steps.length - 1

  function advance() {
    if (stepErrors.length > 0) {
      run.setShowErrors(true)
      focusFirstError(stepErrors)
      return
    }
    run.setShowErrors(false)
    if (isLast) {
      completeResponse()
    } else {
      setStepIndex(safeIndex + 1)
    }
  }

  return (
    <MobileViewport framed={framed}>
      <div className="flex h-full flex-col bg-card">
        <header className="ff-safe-top shrink-0 ff-divider-bottom px-5 pb-3">
          <div className="flex items-center justify-between gap-2">
            <p className="ff-type-section-label text-muted-foreground">
              Step {safeIndex + 1} of {steps.length}
            </p>
            <SavedIndicator visible={justSaved} />
          </div>

          <div
            role="progressbar"
            aria-valuenow={safeIndex + 1}
            aria-valuemin={1}
            aria-valuemax={steps.length}
            aria-label={`Section ${safeIndex + 1} of ${steps.length}`}
            className="mt-2 flex gap-1"
          >
            {steps.map((entry, index) => (
              <span
                key={entry.section.id}
                className={cx(
                  'h-1 flex-1 rounded-full transition-colors duration-300',
                  index <= safeIndex ? 'bg-primary' : 'bg-border',
                )}
              />
            ))}
          </div>

          <h2 className="mt-3 text-heading font-semibold text-foreground">
            {step.section.title}
          </h2>
          {step.section.description && (
            <p className="mt-1 text-ui text-soft-foreground">
              {step.section.description}
            </p>
          )}
        </header>

        <div ref={scrollRef} className="ff-scroll flex-1 overflow-y-auto px-5 py-6">
          <div key={step.section.id} className="ff-animate-in space-y-7">
            {step.blocks.map((block) => (
              <RenderedBlock
                key={block.id}
                block={block}
                value={
                  isInputBlock(block) ? getAnswerValue(response, block.field.id) : null
                }
                error={isInputBlock(block) ? run.errorFor(block.field.id) : null}
                onChange={(value) =>
                  isInputBlock(block) && run.change(block.field.id, value)
                }
              />
            ))}
          </div>
        </div>

        <footer className="ff-safe-bottom shrink-0 ff-divider-top bg-card px-5 pt-3.5">
          <div className="flex items-center gap-3">
            <Button
              variant="secondary"
              size="xl"
              disabled={safeIndex === 0}
              onClick={() => setStepIndex(safeIndex - 1)}
              className="flex-none"
            >
              <ArrowLeft className="ff-icon" aria-hidden="true" />
              Back
            </Button>
            <Button
              variant="primary"
              size="xl"
              onClick={advance}
              className="flex-1"
            >
              {isLast ? 'Submit' : 'Continue'}
              {!isLast && <ArrowRight className="ff-icon" aria-hidden="true" />}
            </Button>
          </div>
        </footer>
      </div>
    </MobileViewport>
  )
}

function MobileViewport({
  framed,
  children,
}: {
  framed: boolean
  children: ReactNode
}) {
  return framed ? <PhoneFrame>{children}</PhoneFrame> : children
}

/** A realistic phone-width viewport, so mobile layout can be judged honestly. */
function PhoneFrame({ children }: { children: ReactNode }) {
  return (
    <div className="ff-scroll flex h-full items-center justify-center overflow-y-auto bg-background p-6">
      <div className="ff-device-frame shrink-0 overflow-hidden bg-card shadow-lg">
        {children}
      </div>
    </div>
  )
}

/* ------------------------------------------------------------------ */
/* Shared pieces                                                       */
/* ------------------------------------------------------------------ */

function SavedIndicator({ visible }: { visible: boolean }) {
  return (
    <span
      aria-live="polite"
      className={cx(
        'flex shrink-0 items-center gap-1 text-caption transition-opacity duration-300',
        visible ? 'text-success opacity-100' : 'text-muted-foreground opacity-0',
      )}
    >
      <Check className="ff-icon-sm" aria-hidden="true" />
      Answer saved
    </span>
  )
}

function Completion({
  store,
  compact,
  details,
}: {
  store: FormFillerController
  compact?: boolean
  details?: ReactNode
}) {
  const { survey, response, restartResponse } = store

  return (
    <div
      className={cx(
        'ff-form-filler flex h-full items-center justify-center overflow-y-auto bg-background',
        compact ? 'px-6' : 'px-6 py-12',
      )}
    >
      <div className="ff-animate-in w-full max-w-md text-center">
        <span className="mx-auto mb-5 flex h-14 w-14 items-center justify-center rounded-full bg-success-muted">
          <CheckCircle2 className="h-7 w-7 text-success" aria-hidden="true" />
        </span>

        <h2 className="text-title-lg font-semibold text-foreground">
          Thank you
        </h2>
        <p className="mt-2 text-body-lg text-soft-foreground">
          Your response to {survey.title} has been recorded.
        </p>

        {response.outcome && (
          <p className="mt-3 inline-block rounded-md bg-warning-muted px-3 py-1 text-ui font-medium text-warning">
            Outcome: {response.outcome}
          </p>
        )}

        {details && (
          <div className="mt-6 rounded-md ff-border-subtle bg-card px-4 py-3 text-left">
            {details}
          </div>
        )}

        {restartResponse && (
          <Button variant="secondary" size="lg" onClick={restartResponse} className="mt-6">
            <RotateCcw className="ff-icon" aria-hidden="true" />
            Start a new response
          </Button>
        )}
      </div>
    </div>
  )
}
