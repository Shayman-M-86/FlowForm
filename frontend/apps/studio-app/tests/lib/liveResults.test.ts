import { act, createElement } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, it, vi } from 'vitest'
import { mergeResponse, useLiveResults } from '@/api/hooks/liveResults'
import type { components } from '@/api/generated/schema'

const request = vi.hoisted(() => vi.fn<(path: string, options: RequestInit) => Promise<{ response: Response }>>())
vi.mock('@/api/client', () => ({ apiClient: { GET: request } }))

it('keeps the newest full snapshot and completion across out-of-order updates', () => {
  const initial: components['schemas']['SubmissionResponse'] = {
    revision: '9007199254740992', snapshot: null,
    session: { status: 'in_progress', id: 'one', version_number: 1, started_at: '', expires_at: '', completed_at: null, completion_revision: null, link_id: null, subject_id: null },
  }
  const latest = { ...initial, revision: '9007199254740993', snapshot: { answers: [] } }
  const result = mergeResponse(latest, { ...initial, session: { ...initial.session, status: 'completed' } })
  expect(result.revision).toBe(latest.revision)
  expect(result.snapshot).toEqual({ answers: [] })
  expect(mergeResponse(result, initial).session.status).toBe('completed')
})

it('streams Litestar frames through the authenticated client and stops on revoked access', async () => {
  const client = new QueryClient()
  const host = document.createElement('div')
  const root = createRoot(host)
  const stream = new TransformStream<Uint8Array, Uint8Array>()
  const writer = stream.writable.getWriter()
  const response = new Response(stream.readable, { headers: { 'Content-Type': 'text/event-stream' } })
  request.mockResolvedValue({ response })
  function Viewer() { return useLiveResults(1, 2, true) }

  try {
    await act(async () => root.render(createElement(QueryClientProvider, { client }, createElement(Viewer))))
    const signal = request.mock.calls[0][1]?.signal
    const bytes = new TextEncoder().encode(': heartbeat\r\n\r\ndata: {"type":"ready"}\r\n\r\n')
    await act(async () => {
      await writer.write(bytes.slice(0, -1))
      await writer.write(bytes.slice(-1))
    })
    expect(host.textContent).toBe('connected')
    await act(async () => { await writer.write(new TextEncoder().encode('data: {"type":"denied"}\r\n\r\n')) })
    expect(host.textContent).toBe('unavailable')
    expect(signal?.aborted).toBe(true)
    expect(request).toHaveBeenCalledOnce()
  } finally {
    act(() => root.unmount())
    await writer.close()
    request.mockReset()
    client.clear()
  }
})
