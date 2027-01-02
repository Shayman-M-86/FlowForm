import { createPortal } from 'react-dom'
import { SidebarSlot } from '@/components/sidebarSlot'
import { useContext, useState } from 'react'

import type { SurveyBuilderController } from '../contracts/surfaces'
import { Canvas } from '../components/builder/Canvas'
import { Library } from '../components/builder/Library'
import { useDocumentDrag } from './useDocumentDrag'
import { Inspector, InspectorBody } from '../components/inspector/Inspector'
import { BottomSheet, SlideOver } from '../components/shared/Overlay'
import { cx } from '../components/shared/utils'

export interface SurveyBuilderProps {
  controller: SurveyBuilderController
  outlineInert?: boolean
  inspectorHidden?: boolean
  className?: string
  /** Optional host/project context shown above the survey title. */
  contextLabel?: string
  /** Controlled by whichever host-top-bar element opens the mobile outline. */
  outlineOpen?: boolean
  onOutlineOpenChange?: (open: boolean) => void
  /** May be controlled by a host; otherwise the canvas owns this sheet state. */
  settingsOpen?: boolean
  onSettingsOpenChange?: (open: boolean) => void
}

/**
 * Portable survey authoring surface.
 *
 * This owns the responsive outline/canvas/inspector composition, but not the
 * application top bar, routing, project context, persistence, or theme.
 */
export function SurveyBuilder({
  controller,
  outlineInert,
  inspectorHidden,
  className,
  contextLabel,
  outlineOpen = false,
  onOutlineOpenChange,
  settingsOpen,
  onSettingsOpenChange,
}: SurveyBuilderProps) {
  const startDrag = useDocumentDrag(controller)
  const sidebar = useContext(SidebarSlot)
  const [internalSettingsOpen, setInternalSettingsOpen] = useState(false)
  const resolvedSettingsOpen = settingsOpen ?? internalSettingsOpen

  function setSettingsOpen(open: boolean) {
    if (settingsOpen === undefined) setInternalSettingsOpen(open)
    onSettingsOpenChange?.(open)
  }

  return (
    <div onDragStart={startDrag} className={cx('ff-surface ff-survey-builder h-full min-h-0', className)}>
      {sidebar && createPortal(
        <div inert={outlineInert} className="ff-surface hidden h-full md:block">
          <Library store={controller} />
        </div>,
        sidebar,
      )}
      <div className="ff-builder-grid h-full" data-wide={inspectorHidden}>
        <div className="min-h-0">
          <Canvas
            store={controller}
            contextLabel={contextLabel}
            onOpenSettings={() => setSettingsOpen(true)}
          />
        </div>

        <div className={cx("hidden min-h-0", !inspectorHidden && "xl:block")}>
          <Inspector store={controller} />
        </div>
      </div>

      {outlineOpen && (
        <SlideOver label="Document outline" onClose={() => onOutlineOpenChange?.(false)}>
          <Library
            store={controller}
            onNavigate={() => onOutlineOpenChange?.(false)}
          />
        </SlideOver>
      )}

      {resolvedSettingsOpen && (
        <BottomSheet label="Content settings" onClose={() => setSettingsOpen(false)}>
          <div className="flex min-h-0 flex-1 flex-col">
            <InspectorBody
              store={controller}
              onClose={() => setSettingsOpen(false)}
            />
          </div>
        </BottomSheet>
      )}
    </div>
  )
}
