import type { SurveyAccessLinkOut } from '@/api/hooks/links'
import {
  Ban,
  CheckCircle2,
  Clock,
  Globe2,
  Link,
  MailCheck,
  UserCheck,
  type LucideIcon,
} from 'lucide-react'

export type SurveyAccessConcept =
  | 'completed'
  | 'linkOnly'
  | 'public'
  | 'responseIdentity'
  | 'active'
  | 'disabled'
  | 'expired'
  | 'emailBound'

export const SURVEY_ACCESS_MODE_IDS = ['link_only', 'public'] as const
export const LINK_TYPES = ['general_link', 'assigned_link'] as const
export const SURVEY_ACCESS_ENTRY_IDS = [...LINK_TYPES, 'public_slug'] as const

export type SurveyAccessMode = typeof SURVEY_ACCESS_MODE_IDS[number]
export type SurveyAccessEntry = typeof SURVEY_ACCESS_ENTRY_IDS[number]

export type SurveyAccessConceptDefinition = {
  label: string
  description: string
  icon: LucideIcon
}

export type SurveyAccessModeDefinition = {
  label: string
  shortDescription: string
  description: string
  allowedEntries: SurveyAccessEntry[]
  blockedEntries: SurveyAccessEntry[]
  primaryAction: string | null
  sharingLabel: string
  icon: LucideIcon
}

export type SurveyAccessEntryDefinition = {
  label: string
  shortDescription: string
  details: string[]
  icon: LucideIcon
}

export const SURVEY_ACCESS_CONCEPTS: Record<SurveyAccessConcept, SurveyAccessConceptDefinition> = {
  completed: {
    label: 'Completed',
    description: 'The assigned response has been submitted.',
    icon: CheckCircle2,
  },
  linkOnly: {
    label: 'Link only',
    description: 'Only people with a valid access link can open the survey.',
    icon: Link,
  },
  public: {
    label: 'Public',
    description: 'Anyone with the public URL can open the survey.',
    icon: Globe2,
  },
  responseIdentity: {
    label: 'Response identity',
    description: 'Controls whether responses are anonymous, signed in, or tied to a participant.',
    icon: UserCheck,
  },
  active: {
    label: 'Active',
    description: 'Respondents can use this access link.',
    icon: CheckCircle2,
  },
  disabled: {
    label: 'Disabled',
    description: 'This access link has been manually turned off.',
    icon: Ban,
  },
  expired: {
    label: 'Expired',
    description: 'This access link is past its expiry date.',
    icon: Clock,
  },
  emailBound: {
    label: 'Email-bound',
    description: 'This access link is assigned to a specific participant email.',
    icon: MailCheck,
  },
}

export const SURVEY_ACCESS_ENTRIES: Record<SurveyAccessEntry, SurveyAccessEntryDefinition> = {
  general_link: {
    label: 'General link',
    shortDescription: 'Share with a group. The same link accepts multiple responses.',
    details: ['Reusable', 'Optional sign-in'],
    icon: Link,
  },
  assigned_link: {
    label: 'Assigned link',
    shortDescription: 'For one person. The link closes after one completed response.',
    details: ['One completed response', 'Optional sign-in'],
    icon: UserCheck,
  },
  public_slug: {
    label: 'Public URL',
    shortDescription: 'The public URL path for openly accessible surveys.',
    details: [
      'Anyone can open the survey URL',
      'Used for open participation and public forms',
      'Separate from participant-specific tracking links',
    ],
    icon: SURVEY_ACCESS_CONCEPTS.public.icon,
  },
}

export const SURVEY_ACCESS_MODES: Record<SurveyAccessMode, SurveyAccessModeDefinition> = {
  link_only: {
    label: 'Link only',
    shortDescription: 'People need a general or assigned link. There is no public URL.',
    description: 'Only people with a general or assigned link can open this survey.',
    allowedEntries: [...LINK_TYPES],
    blockedEntries: ['public_slug'],
    primaryAction: 'Create link',
    sharingLabel: 'Access links',
    icon: Link,
  },
  public: {
    label: 'Public',
    shortDescription: 'Anyone can open the public URL. General and assigned links still work.',
    description: 'The survey has a discoverable public URL and also accepts general and assigned links.',
    allowedEntries: [...LINK_TYPES, 'public_slug'],
    blockedEntries: [],
    primaryAction: 'Copy public URL',
    sharingLabel: 'Public URL',
    icon: Globe2,
  },
}

export function publicLinkStatus(link: Pick<SurveyAccessLinkOut, 'is_active' | 'expires_at' | 'link_type' | 'completion_count'>): 'active' | 'disabled' | 'expired' | 'completed' {
  if (link.link_type === 'assigned' && link.completion_count > 0) return 'completed'
  if (link.expires_at && Date.parse(link.expires_at) <= Date.now()) return 'expired'
  return link.is_active ? 'active' : 'disabled'
}
