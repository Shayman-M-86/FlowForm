import { ArrowLeft, Braces, Menu, PanelRight } from 'lucide-react'

import { Link, useParams } from '@tanstack/react-router'
import type { Workspace } from './useWorkspace'
import {
  BuilderPreviewSwitch,
  HistoryActions,
  PreviewDeviceSwitch,
  SaveStatus,
  SurveyTitleControl,
} from '../components/topbar/BuilderTopBarElements'
import { Button, IconButton } from '../components/shared/ui'

export function BuilderTopBar({
  store, saving, canPublish, save,
  inspectorHidden, onToggleInspector,
  onFullscreen, onOpenData,
  onOpenOutline,
}: {
  store: Workspace
  saving: boolean
  canPublish: boolean
  save: (publish: boolean) => void
  inspectorHidden: boolean
  onToggleInspector: () => void
  onFullscreen: () => void
  onOpenData: () => void
  onOpenOutline: () => void
}) {
  const {
    survey,
    dispatch,
    mode,
    setMode,
    device,
    setDevice,
    undo,
    redo,
    canUndo,
    canRedo,
    savedAt,
    dirty, available,
  } = store
  const params = useParams({ from: '/_studio/projects/$slug/surveys/$surveySlug/builder' })

  return (
    <header className="flex min-h-14 shrink-0 flex-wrap items-center justify-between gap-1 ff-divider-bottom bg-card px-2 py-2 lg:gap-3 lg:px-5">
      <div className="flex min-w-0 items-center gap-1 sm:gap-2">
        {/* The outline is a docked panel from md upwards; below that it opens
            as a drawer from here. */}
        <IconButton
            label="Open document outline"
            aria-haspopup="dialog"
            className="md:hidden"
            onClick={onOpenOutline}
          >
            <Menu className="ff-icon" />
          </IconButton>

        <Link to="/projects/$slug/surveys/$surveySlug/overview" params={params}
          aria-label="Back to survey"
          className="flex shrink-0 items-center gap-1 rounded-md px-1 py-1.5 text-ui-sm font-medium text-foreground hover:bg-interaction-hover sm:px-2">
          <ArrowLeft className="ff-icon" aria-hidden="true" />
          <span>Back<span className="hidden sm:inline"> to survey</span></span>
        </Link>
      </div>

      {/*
        The title competes with the mode toggle for space. Below lg it steps
        out of the bar entirely rather than colliding — it stays editable at
        the top of the canvas, which is its natural home in a document editor.
      */}
      <div className="hidden min-w-0 flex-1 items-center gap-2 lg:flex">
        <SurveyTitleControl
          title={survey.title}
          status={survey.status}
          onTitleChange={(title) => dispatch({ type: 'survey.setTitle', title })}
        />
        <SaveStatus
          savedAt={savedAt}
          available={!dirty && !saving}
          recentLabel="Draft saved"
          idleLabel="Draft saved"
          unavailableLabel={saving ? 'Saving…' : available ? 'Unsaved changes' : 'Unsaved · tab storage unavailable'}
          className="hidden xl:flex"
        />
      </div>

      {/* Holds the controls to the right once the title steps out. */}
      <div className="hidden flex-1 md:block lg:hidden" aria-hidden="true" />

      <div className="contents md:flex md:items-center md:gap-1">
        <div className="order-last flex w-full items-center gap-1 md:order-none md:contents">
          <span className="hidden xl:inline-flex">
            <IconButton label={inspectorHidden ? 'Show properties' : 'Hide properties'} active={!inspectorHidden} onClick={onToggleInspector}>
              <PanelRight className="ff-icon" />
            </IconButton>
          </span>
          <HistoryActions
            canUndo={mode === 'builder' && canUndo}
            canRedo={mode === 'builder' && canRedo}
            onUndo={undo}
            onRedo={redo}
          />

          <span className="ml-auto text-caption text-muted-foreground md:hidden">{dirty ? 'Unsaved' : 'Saved'}</span>
          <div className="flex gap-1 md:order-last">
            <Button size="sm" disabled={saving} onClick={() => save(false)}>Save draft</Button>
            {canPublish && <Button variant="primary" size="sm" disabled={saving} onClick={() => save(true)}>Publish</Button>}
          </div>
        </div>
        <span className="mx-1 hidden h-5 w-px bg-border sm:block" aria-hidden="true" />

        <BuilderPreviewSwitch value={mode} onValueChange={setMode} />

        {mode === 'preview' && (
          <span className={inspectorHidden ? '' : 'xl:hidden'}>
            <PreviewDeviceSwitch value={device} onValueChange={setDevice} onFullscreen={onFullscreen} />
          </span>
        )}

        <span className="mx-1 hidden h-5 w-px bg-border sm:block" aria-hidden="true" />

        <Button variant="secondary" size="sm" aria-label="Data" onClick={onOpenData}>
          <Braces className="ff-icon-sm" aria-hidden="true" />
          <span className="hidden sm:inline">Data</span>
        </Button>
      </div>
    </header>
  )
}
