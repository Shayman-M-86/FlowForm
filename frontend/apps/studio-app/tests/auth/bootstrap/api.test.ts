import { describe, expect, it, beforeEach, vi } from 'vitest'
import { apiClient } from '@/api/client'
import {
  BACKEND_UNAVAILABLE_CODE,
  BackendUnavailableError,
  bootstrapCurrentUser,
} from '@/auth/bootstrap/api'

vi.mock('@/api/client', () => ({
  apiClient: {
    GET: vi.fn(),
  },
}))

const getProfile = vi.mocked(apiClient.GET<'/api/v1/account/profile', { headers: { Authorization: string } }>)

describe('bootstrapCurrentUser', () => {
  beforeEach(() => {
    getProfile.mockReset()
  })

  it('returns the bootstrap response when the backend responds successfully', async () => {
    const response = {
      id: 'eaddd750-a79c-4537-be7d-2164d8a93efe',
      email: 'user@example.com',
      display_name: 'User Example',
      email_verified: true,
    }
    getProfile.mockResolvedValue({ data: response, error: undefined, response: new Response() })

    await expect(bootstrapCurrentUser('access-token')).resolves.toBe(response)
    expect(getProfile).toHaveBeenCalledWith('/api/v1/account/profile', { headers: { Authorization: 'Bearer access-token' } })
  })

  it('throws a backend unavailable error when the backend does not respond', async () => {
    getProfile.mockRejectedValue(new TypeError('Failed to fetch'))

    await expect(bootstrapCurrentUser('access-token')).rejects.toBeInstanceOf(BackendUnavailableError)
    await expect(bootstrapCurrentUser('access-token')).rejects.toHaveProperty('code', BACKEND_UNAVAILABLE_CODE)
    await expect(bootstrapCurrentUser('access-token')).rejects.toHaveProperty(
      'message',
      'FlowForm Studio could not reach the backend services. Please try again later.',
    )
  })

  it('preserves backend setup errors when the backend returns an error response', async () => {
    const setupError = { status: 500, title: 'Server error', detail: 'Setup failed' }
    getProfile.mockResolvedValue({ data: undefined, error: setupError, response: new Response(null, { status: 500 }) })

    await expect(bootstrapCurrentUser('access-token')).rejects.toBe(setupError)
  })

  it('uses a named error class for no-response failures', async () => {
    const networkError = new TypeError('Load failed')
    getProfile.mockRejectedValue(networkError)

    try {
      await bootstrapCurrentUser('access-token')
      throw new Error('Expected bootstrapCurrentUser to reject')
    } catch (err) {
      expect(err).toBeInstanceOf(BackendUnavailableError)
      expect((err as Error).cause).toBe(networkError)
    }
  })
})
