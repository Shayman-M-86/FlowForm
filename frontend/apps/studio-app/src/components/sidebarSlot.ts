import { createContext } from 'react'

// The active workspace can supply navigation without remounting Studio's shell.
export const SidebarSlot = createContext<HTMLDivElement | null>(null)
