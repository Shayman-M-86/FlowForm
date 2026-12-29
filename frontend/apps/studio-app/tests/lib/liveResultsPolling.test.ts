import { describe, expect, it } from 'vitest'
import { liveResultsPollInterval, LIVE_POLL_ACTIVE_MS, LIVE_POLL_IDLE_MS } from '@/api/hooks/results'

describe('live session results', () => {
  it('polls more frequently while a response is being filled', () => {
    expect(liveResultsPollInterval([{ status: 'completed' }, { status: 'in_progress' }])).toBe(LIVE_POLL_ACTIVE_MS)
    expect(liveResultsPollInterval([{ status: 'completed' }, { status: 'abandoned' }])).toBe(LIVE_POLL_IDLE_MS)
    expect(liveResultsPollInterval([])).toBe(LIVE_POLL_IDLE_MS)
  })
})
