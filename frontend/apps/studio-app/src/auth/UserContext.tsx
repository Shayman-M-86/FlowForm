// frontend/apps/studio-app/src/auth/UserContext.tsx
import { createContext, useContext, type ReactNode } from 'react'
import type { ProfileResponse } from '@/api/generated/schema'

export interface UserContextValue {
  user: ProfileResponse
  avatarUrl: string | null
  displayName: string
  updateUser: (user: ProfileResponse) => void
}

export const UserContext = createContext<UserContextValue | null>(null)

export function useCurrentUser(): UserContextValue | null {
  return useContext(UserContext)
}

export function UserProvider({
  user,
  avatarUrl,
  updateUser = () => {},
  children,
}: {
  user: ProfileResponse
  avatarUrl: string | null
  updateUser?: (user: ProfileResponse) => void
  children: ReactNode
}) {
  const value: UserContextValue = {
    user,
    avatarUrl,
    displayName: user.display_name ?? user.email,
    updateUser,
  }

  return <UserContext.Provider value={value}>{children}</UserContext.Provider>
}
