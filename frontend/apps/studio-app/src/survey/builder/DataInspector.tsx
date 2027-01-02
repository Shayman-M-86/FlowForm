import { useEffect, useMemo, useRef, useState } from 'react'
import { Check, Copy, RotateCcw, Trash2, X } from 'lucide-react'

import { findField } from '../model/survey'
import { isFieldVisible } from '../model/conditions'
import { Badge, Button } from '../components/shared/ui'
import { cx } from '../components/shared/utils'
import type { FormFillerController } from '../contracts/surfaces'

type InspectorStore = Pick<FormFillerController, 'survey' | 'response'> & {
  clearResponse: () => void
  resetEverything: () => void
}

type DataTab = 'definition' | 'response' | 'answers'

/**
 * The live data inspector.
 *
 * Its whole job is to make one point legible: the document-shaped definition
 * and the field-shaped response are different objects, and editing one does
 * not rewrite the other.
 */
export function DataInspector({
  initialTab = 'definition',
  store,
  onClose,
}: {
  initialTab?: DataTab
  store: InspectorStore
  onClose: () => void
}) {
  const { survey, response, resetEverything, clearResponse } = store
  const [tab, setTab] = useState<DataTab>(initialTab)
  const panelRef = useRef<HTMLDivElement>(null)
  const closeRef = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    closeRef.current?.focus()

    function handleKey(event: KeyboardEvent) {
      if (event.key === 'Escape') onClose()
    }
    document.addEventListener('keydown', handleKey)
    return () => document.removeEventListener('keydown', handleKey)
  }, [onClose])

  const definitionJson = useMemo(() => JSON.stringify(survey, null, 2), [survey])
  const responseJson = useMemo(() => JSON.stringify(response, null, 2), [response])

  return (
    <div className="fixed inset-0 z-90 flex justify-end">
      <div
        className="absolute inset-0 bg-overlay-scrim"
        onClick={onClose}
        aria-hidden="true"
      />

      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-label="Data inspector"
        className="ff-animate-in relative flex h-full w-full max-w-dialog flex-col ff-divider-start bg-card shadow-lg"
      >
        <header className="flex items-start justify-between gap-3 ff-divider-bottom px-5 py-3.5">
          <div>
            <h2 className="text-body font-semibold text-foreground">Data inspector</h2>
            <p className="mt-0.5 text-ui-sm text-muted-foreground">
              Preview answers are separate from collected responses.
            </p>
          </div>
          <Button ref={closeRef} variant="ghost" onClick={onClose} aria-label="Close data inspector">
            <X className="ff-icon" aria-hidden="true" />
          </Button>
        </header>

        <div role="tablist" aria-label="Data views" className="flex ff-divider-bottom px-3">
          {(
            [
              ['definition', 'Survey definition'],
              ['response', 'Response data'],
              ['answers', 'Answer revisions'],
            ] as Array<[DataTab, string]>
          ).map(([value, label]) => (
            <button
              key={value}
              type="button"
              role="tab"
              aria-selected={tab === value}
              onClick={() => setTab(value)}
              className={cx(
                'relative px-3 py-2.5 text-ui-sm font-medium transition-colors',
                tab === value
                  ? 'text-accent after:absolute after:inset-x-2 after:-bottom-px after:h-0.5 after:bg-primary'
                  : 'text-muted-foreground hover:text-foreground',
              )}
            >
              {label}
            </button>
          ))}
        </div>

        <div className="ff-scroll flex-1 overflow-y-auto">
          {tab === 'definition' && (
            <JsonView
              json={definitionJson}
              caption="Document-shaped: sections containing ordered content. This is what the author edits."
            />
          )}

          {tab === 'response' && (
            <JsonView
              json={responseJson}
              caption="Field-shaped: a flat list of answers keyed by stable field ids, with per-answer revisions."
            />
          )}

          {tab === 'answers' && <AnswerTable store={store} />}
        </div>

        <footer className="flex flex-wrap items-center gap-2 ff-divider-top bg-muted px-5 py-3">
          <Button variant="secondary" size="sm" onClick={clearResponse}>
            <Trash2 className="ff-icon-sm" aria-hidden="true" />
            Clear response
          </Button>
          <Button variant="secondary" size="sm" onClick={resetEverything}>
            <RotateCcw className="ff-icon-sm" aria-hidden="true" />
            Reset to saved draft
          </Button>
          <p className="ml-auto text-caption text-muted-foreground">
            Preview answers stay in this tab
          </p>
        </footer>
      </div>
    </div>
  )
}

function JsonView({ json, caption }: { json: string; caption: string }) {
  const [copied, setCopied] = useState(false)

  async function copy() {
    try {
      await navigator.clipboard.writeText(json)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1600)
    } catch {
      // Clipboard access can be denied; the JSON is still selectable by hand.
      setCopied(false)
    }
  }

  return (
    <div className="px-5 py-4">
      <div className="mb-3 flex items-start justify-between gap-3">
        <p className="text-ui-sm text-muted-foreground">{caption}</p>
        <Button variant="secondary" size="sm" onClick={copy} className="shrink-0">
          {copied ? (
            <Check className="ff-icon-sm text-success" aria-hidden="true" />
          ) : (
            <Copy className="ff-icon-sm" aria-hidden="true" />
          )}
          {copied ? 'Copied' : 'Copy'}
        </Button>
      </div>

      <pre className="ff-scroll overflow-x-auto rounded-md ff-border-subtle bg-muted p-3.5 font-mono text-caption text-soft-foreground">
        {json}
      </pre>
    </div>
  )
}

/**
 * The revision table, which is the clearest demonstration of incremental
 * saving: editing one answer repeatedly moves only that row's counter.
 */
function AnswerTable({ store }: { store: InspectorStore }) {
  const { survey, response } = store

  if (response.answers.length === 0) {
    return (
      <div className="px-5 py-10 text-center">
        <p className="text-ui text-muted-foreground">
          No answers recorded yet. Open the preview and answer a question to see
          revisions appear here.
        </p>
      </div>
    )
  }

  return (
    <div className="px-5 py-4">
      <p className="mb-3 text-ui-sm text-muted-foreground">
        Each answer carries its own revision and commit time. Editing one answer
        never touches the others.
      </p>

      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-left">
          <thead>
            <tr className="ff-divider-bottom">
              <th className="py-2 pr-3 text-caption font-semibold text-soft-foreground">
                Field
              </th>
              <th className="w-40 py-2 pr-3 text-caption font-semibold text-soft-foreground">
                Stored value
              </th>
              <th className="py-2 pr-3 text-caption font-semibold text-soft-foreground">Rev</th>
              <th className="py-2 text-caption font-semibold text-soft-foreground">Committed</th>
            </tr>
          </thead>
          <tbody>
            {response.answers.map((answer) => {
              const field = findField(survey, answer.fieldId)
              const visible = field ? isFieldVisible(field, response) : false

              return (
                <tr key={answer.fieldId} className="ff-divider-bottom align-top">
                  <td className="py-2.5 pr-3">
                    <p className="text-ui-sm text-foreground">
                      {field?.prompt ?? 'Deleted question'}
                    </p>
                    <p className="mt-0.5 font-mono text-ui-xs text-muted-foreground">
                      {answer.fieldId}
                    </p>
                    {field && !visible && (
                      <span className="mt-1 inline-block">
                        <Badge tone="neutral">hidden, answer kept</Badge>
                      </span>
                    )}
                  </td>
                  <td className="py-2.5 pr-3 font-mono text-caption break-all text-soft-foreground">
                    {JSON.stringify(answer.value)}
                  </td>
                  <td className="py-2.5 pr-3 font-mono text-caption text-accent tabular-nums">
                    {answer.revision}
                  </td>
                  <td className="py-2.5 font-mono text-ui-xs text-muted-foreground">
                    {new Date(answer.committedAt).toLocaleTimeString()}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>

      <p className="mt-4 text-caption text-muted-foreground">
        Answers to questions that later become hidden are kept rather than deleted,
        so a respondent who changes their mind twice does not lose earlier work.
        Hidden answers are excluded from validation and from progress.
      </p>
    </div>
  )
}
