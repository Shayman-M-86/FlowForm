import { expect, it } from 'vitest'
import { publicLinkStatus, SURVEY_ACCESS_MODES, SURVEY_ACCESS_MODE_IDS } from '@/lib/surveyAccessDesign'
import { defaultLinkName } from '@/lib/surveyNames'

it('offers both link types in both modes and a discoverable URL only for public surveys', () => {
  expect(SURVEY_ACCESS_MODE_IDS).toEqual(['link_only', 'public'])
  expect(SURVEY_ACCESS_MODES.link_only.allowedEntries).toEqual(['general_link', 'assigned_link'])
  expect(SURVEY_ACCESS_MODES.public.allowedEntries).toEqual(['general_link', 'assigned_link', 'public_slug'])
})

it('names links by assignment independently of sign-in', () => {
  expect(defaultLinkName('general_link', [])).toBe('General Link')
  expect(defaultLinkName('assigned_link', [{ name: 'Assigned Link' }])).toBe('Assigned Link 1')
})

it('consumes an assigned link only after completion and keeps general links reusable', () => {
  const link = { is_active: true, expires_at: null, completion_count: 0, link_type: 'assigned' } as const
  expect(publicLinkStatus(link)).toBe('active')
  expect(publicLinkStatus({ ...link, completion_count: 1 })).toBe('completed')
  expect(publicLinkStatus({ ...link, link_type: 'general', completion_count: 3 })).toBe('active')
})
