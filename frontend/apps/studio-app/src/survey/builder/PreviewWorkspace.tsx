import { useContext, useLayoutEffect, useRef } from 'react'
import { createPortal } from 'react-dom'
import { Braces, CheckCircle2, Circle, RotateCcw, X } from 'lucide-react'
import { SidebarSlot } from '@/components/sidebarSlot'
import { SlideOver } from '../components/shared/Overlay'
import { Button } from '../components/shared/ui'
import { PreviewDeviceSwitch } from '../components/topbar/BuilderTopBarElements'
import { FormFiller } from '../filler'
import { isInputBlock } from '../model/survey'
import { getAnswerValue, isAnswerEmpty } from '../model/response'
import { visibleSections } from '../model/visibleSections'
import { validateAnswer } from '../utils/validation'
import type { Workspace } from './useWorkspace'

export function PreviewWorkspace({ store, hidden, inert, outlineOpen, closeOutline, openData, fullscreen, onFullscreen, onExit, current, navigate }: {
  store: Workspace
  hidden: boolean
  inert: boolean
  outlineOpen: boolean
  closeOutline: () => void
  openData: () => void
  fullscreen: boolean
  onFullscreen: () => void
  onExit: () => void
  current: string | null
  navigate: (id: string) => void
}) {
  const sidebar = useContext(SidebarSlot)
  const { survey, response, device, setDevice } = store
  const sections = visibleSections(survey, response)
  const step = Math.max(0, sections.findIndex(entry => entry.section.id === current))
  const fields = sections.flatMap(entry => entry.blocks.filter(isInputBlock).map(block => block.field))
  const hiddenCount = survey.document.sections.reduce((sum, section) => sum + section.blocks.filter(isInputBlock).length, 0) - fields.length
  const answered = fields.filter(field => !isAnswerEmpty(getAnswerValue(response, field.id))).length
  const required = fields.filter(field => field.response.required && validateAnswer(field, getAnswerValue(response, field.id))).length
  const outline = (
    <nav aria-label="Preview outline" className="ff-surface ff-scroll h-full overflow-auto bg-sidebar px-2">
      <h2 className="ff-type-overline px-2 py-3 text-muted-foreground">Sections</h2>
      {sections.map(({ section, blocks }, index) => {
        const questions = blocks.filter(isInputBlock)
        const done = questions.length > 0 && questions.every(({ field }) => {
          const value = getAnswerValue(response, field.id)
          return !isAnswerEmpty(value) && !validateAnswer(field, value)
        })
        return <button key={section.id} disabled={response.status === 'completed'}
          aria-current={index === step ? 'step' : undefined}
          className="mb-1 flex w-full items-center gap-2 rounded-md px-2 py-2 text-left text-ui-sm hover:bg-muted aria-[current=step]:bg-primary-muted aria-[current=step]:text-primary-saturated"
          onClick={() => { navigate(section.id); closeOutline() }}>
          {done ? <CheckCircle2 size={16} aria-label="Complete" className="shrink-0 text-success" />
            : <Circle size={15} aria-label={questions.length ? 'Incomplete' : 'Information'} className="shrink-0" />}
          <span className="truncate">{section.title || 'Untitled section'}</span>
        </button>
      })}
    </nav>
  )
  return (
    <div className="ff-builder-grid h-full" data-wide={hidden}>
      {sidebar && createPortal(<div inert={inert} className="hidden h-full md:block">{outline}</div>, sidebar)}
      {outlineOpen && <SlideOver label="Preview outline" onClose={closeOutline}>{outline}</SlideOver>}
      <div className="min-h-0 min-w-0">
        <FormFiller key={response.id} controller={store} layout={device}
          workspace={{ step, onStep: index => navigate(sections[index].section.id) }}
          mobileFrame={device === 'mobile' ? 'device' : 'none'} />
      </div>
      {!hidden && <aside aria-label="Preview controls" className="ff-scroll hidden min-h-0 space-y-5 overflow-auto border-l bg-card p-4 xl:block">
        <div className="flex items-center justify-between">
          <h2 className="ff-type-overline text-muted-foreground">Preview</h2>
          <PreviewDeviceSwitch value={device} onValueChange={setDevice} onFullscreen={onFullscreen} />
        </div>
        <div className="space-y-2 border-y py-4 text-ui-sm">
          <p className="font-semibold">{answered} of {fields.length} answered</p>
          <p>{required} required {required === 1 ? 'question' : 'questions'} remaining</p>
          <p className="text-muted-foreground">{hiddenCount} hidden by conditions</p>
        </div>
        <div className="flex flex-col gap-2">
          <Button onClick={openData}><Braces size={16} />Inspect response data</Button>
          <Button variant="ghost" onClick={() => { store.restartResponse(); if (sections[0]) navigate(sections[0].section.id) }}>
            <RotateCcw size={15} />Reset preview answers
          </Button>
        </div>
      </aside>}
      {fullscreen && <FullscreenPreview store={store} onExit={onExit} />}
    </div>
  )
}

function FullscreenPreview({ store, onExit }: { store: Workspace; onExit: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  useLayoutEffect(() => { dialog.current?.showModal() }, [])
  return <dialog ref={dialog} onClose={onExit} aria-label="Fullscreen preview" className="ff-surface fixed inset-0 m-0 h-dvh max-h-none w-screen max-w-none bg-background text-foreground">
    <FormFiller key={store.response.id} controller={store} />
    <Button className="absolute right-4 top-16 z-20 shadow-md" onClick={() => dialog.current?.close()}>
      <X size={16} />Exit fullscreen
    </Button>
  </dialog>
}
