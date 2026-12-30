import { useState } from 'react'
import { SidebarSlot } from '@/components/sidebarSlot'
import { createFileRoute, Outlet } from '@tanstack/react-router'
import { ProtectedApp } from '@/app/ProtectedApp'
import { StudioSidebar } from '@/components/StudioSidebar'
import { useRenderDebug } from '@/debug/useRenderDebug'

function StudioLayout() {
  useRenderDebug('StudioLayout')
  const [slot, setSlot] = useState<HTMLDivElement | null>(null)
  return (
    <div className="app-shell flex min-h-screen bg-sidebar">
      <StudioSidebar slotRef={setSlot} />
      <main className="app-main">
        <SidebarSlot.Provider value={slot}><Outlet /></SidebarSlot.Provider>
      </main>
    </div>
  )
}

export const Route = createFileRoute('/_studio')({
  component: () => (
    <ProtectedApp>
      <StudioLayout />
    </ProtectedApp>
  ),
})
