// frontend/apps/studio-app/src/auth/bootstrap/session.ts
import type { ProfileResponse } from '@/api/generated/schema'

const BOOTSTRAP_KEY = 'flowform.api.bootstrapped'
const USER_KEY = 'flowform.api.user'
const AVATAR_KEY = 'flowform.avatar'

export function getBootstrappedUserId(): string | null {
  try {
    return window.sessionStorage.getItem(BOOTSTRAP_KEY)
  } catch {
    return null
  }
}

export function markBootstrapped(userId: string): void {
  try {
    window.sessionStorage.setItem(BOOTSTRAP_KEY, userId)
  } catch {
    // Session storage can be unavailable in private or restricted contexts.
  }
}

export function clearBootstrapped(): void {
  try {
    window.sessionStorage.removeItem(BOOTSTRAP_KEY)
    window.sessionStorage.removeItem(USER_KEY)
    window.sessionStorage.removeItem(AVATAR_KEY)
  } catch {
    // Session storage can be unavailable in private or restricted contexts.
  }
}

export function saveUserToSession(user: ProfileResponse, avatarUrl: string | null): void {
  try {
    window.sessionStorage.setItem(USER_KEY, JSON.stringify(user))
    if (avatarUrl) {
      window.sessionStorage.setItem(AVATAR_KEY, avatarUrl)
    } else {
      window.sessionStorage.removeItem(AVATAR_KEY)
    }
  } catch {
    // Session storage can be unavailable in private or restricted contexts.
  }
}

export function getUserFromSession(): ProfileResponse | null {
  try {
    const raw = window.sessionStorage.getItem(USER_KEY)
    return raw ? (JSON.parse(raw) as ProfileResponse) : null
  } catch {
    return null
  }
}

export function getAvatarFromSession(): string | null {
  try {
    return window.sessionStorage.getItem(AVATAR_KEY)
  } catch {
    return null
  }
}
