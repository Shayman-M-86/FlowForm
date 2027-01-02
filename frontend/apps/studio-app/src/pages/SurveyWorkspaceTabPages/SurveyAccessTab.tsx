import { useRef, useState } from 'react'
import { Link as RouterLink, useParams } from '@tanstack/react-router'
import {
  Badge,
  Button,
  Card,
  CardStack,
  DropdownMenu,
  Input,
  Modal,
  Select,
  Spinner,
  Toast,
  Toggle,
  Tooltip,
} from '@flowform/ui'
import {
  Ban,
  CheckCircle2,
  Globe2,
  Link,
  MailCheck,
  QrCode,
} from 'lucide-react'
import { SurveyLinkShare } from '@/components/SurveyLinkShare'
import { defaultLinkName, toUrlSafeName } from '@/lib/surveyNames'
import { useProject } from '@/api/hooks/projects'
import { useSurvey, useUpdateSurvey } from '@/api/hooks/surveys'
import { useHasProjectPermission, useHasSurveyPermission } from '@/api/hooks/permissions'
import { useSubjects, useCreateParticipant } from '@/api/hooks/subjects'
import {
  useCreatePublicLink,
  useDeletePublicLink,
  usePublicLinks,
  useSendLinkEmail,
  useUpdatePublicLink,
} from '@/api/hooks/links'
import { linkUrl, type SurveyAccessLinkOut } from '@/api/hooks/links'
import {
  LinkStateBadge,
  SurveyAccessModeSelector,
} from '@/components/SurveyAccess'
import { useRenderDebug } from '@/debug/useRenderDebug'
import {
  publicLinkStatus,
  SURVEY_ACCESS_ENTRIES,
  SURVEY_ACCESS_MODES,
  LINK_TYPES,
  type SurveyAccessMode,
} from '@/lib/surveyAccessDesign'
// ── Types ─────────────────────────────────────────────────────────────────────

type CreatableLinkType = typeof LINK_TYPES[number]

type CreateLinkFormState = {
  type: CreatableLinkType
  name: string
  assignedParticipantId: string | null
  requireAuthentication: boolean
  expiresAt: string
}

// ── Helpers ───────────────────────────────────────────────────────────────────

function createDefaultLinkForm(type: CreatableLinkType, existingLinks: SurveyAccessLinkOut[]): CreateLinkFormState {
  return { type, name: defaultLinkName(type, existingLinks), assignedParticipantId: null, requireAuthentication: false, expiresAt: '' }
}

function AccessLinkTypeSelector({
  value,
  onChange,
}: {
  value: CreatableLinkType
  onChange: (type: CreatableLinkType) => void
}) {
  return (
    <fieldset className="grid min-w-0 gap-3 border-0 p-0">
      <legend className="mb-2 text-sm font-semibold text-foreground">Who is this link for?</legend>
      <div className="grid gap-2 sm:grid-cols-2">
        {LINK_TYPES.map((type) => {
          const definition = SURVEY_ACCESS_ENTRIES[type]
          const Icon = definition.icon
          const selected = type === value

          return (
            <button
              key={type}
              type="button"
              aria-pressed={selected}
              onClick={() => onChange(type)}
              className={`flex h-full min-w-0 items-start gap-2 rounded-md border p-2.5 text-left transition-colors ${
                selected
                  ? 'border-accent bg-accent/10'
                  : 'border-border bg-card hover:bg-muted/60'
              }`}
            >
              <span className={`mt-0.5 grid size-6 shrink-0 place-items-center rounded-sm ${
                selected ? 'bg-accent/15 text-accent' : 'bg-muted text-muted-foreground'
              }`}>
                <Icon size={14} strokeWidth={2} aria-hidden="true" />
              </span>
              <span className="min-w-0 flex-1">
                <span className="flex items-start justify-between gap-1.5">
                  <span className="text-sm font-semibold leading-5 text-foreground">{definition.label}</span>
                  <CheckCircle2
                    size={15}
                    strokeWidth={2}
                    aria-hidden="true"
                    className={`mt-0.5 shrink-0 text-accent ${selected ? '' : 'invisible'}`}
                  />
                </span>
                <span className="mt-0.5 block text-xs leading-4 text-muted-foreground">
                  {definition.shortDescription}
                </span>
              </span>
            </button>
          )
        })}
      </div>
    </fieldset>
  )
}

function formatDate(iso: string) {
  return new Date(iso).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })
}

// ── Section header ────────────────────────────────────────────────────────────

function SectionLabel({ label, title, description }: { label: string; title: string; description: string }) {
  return (
    <div className="min-w-0">
      <p className="text-sm font-semibold uppercase tracking-widest text-muted-foreground">{label}</p>
      <h3 className="mt-0.5 text-base font-semibold text-foreground">{title}</h3>
      <p className="mt-1 max-w-prose text-sm leading-6 text-muted-foreground">{description}</p>
    </div>
  )
}

// ── Divider ───────────────────────────────────────────────────────────────────

function AccessSidebarSummary({
  mode,
  publicSlug,
  surveyTitle,
  isSaving,
  canEdit,
  onModeChange,
}: {
  mode: SurveyAccessMode
  publicSlug: string | null
  surveyTitle: string
  isSaving: boolean
  canEdit: boolean
  onModeChange: (mode: SurveyAccessMode, publicSlug: string | null) => Promise<boolean>
}) {
  const [modalOpen, setModalOpen] = useState(false)
  const [draftMode, setDraftMode] = useState<SurveyAccessMode>(mode)
  const [draftPublicSlug, setDraftPublicSlug] = useState(publicSlug ?? '')
  const [slugError, setSlugError] = useState<string | null>(null)

  function openModal() {
    setDraftMode(mode)
    setDraftPublicSlug(publicSlug ?? toUrlSafeName(surveyTitle))
    setSlugError(null)
    setModalOpen(true)
  }

  async function applyModal() {
    const nextPublicSlug = toUrlSafeName(draftPublicSlug)
    if (draftMode === 'public' && (!nextPublicSlug || nextPublicSlug !== draftPublicSlug || nextPublicSlug.length > 100)) {
      setSlugError('Use up to 100 lowercase letters, numbers and single hyphens.')
      return
    }

    const updated = await onModeChange(draftMode, draftMode === 'public' ? nextPublicSlug : null)
    if (updated) setModalOpen(false)
  }

  const def = SURVEY_ACCESS_MODES[mode]
  const Icon = def.icon

  const modeColors: Record<SurveyAccessMode, string> = {
    link_only: 'text-accent bg-accent/10',
    public: 'text-success bg-success/10',
  }

  return (
    <>
      <Card size="sm">
        <div className="grid gap-3">
          <div className="flex items-center justify-between gap-2">
            <div className="flex min-w-0 items-center gap-2.5">
              <span className={`grid size-10 shrink-0 place-items-center rounded-md ${modeColors[mode]}`}>
                <Icon size={20} strokeWidth={2.5} aria-hidden="true" />
              </span>
              <div className="min-w-0">
                <p className="text-md font-semibold uppercase tracking-widest text-muted-foreground">Access mode</p>
                <p className="text-md font-semibold text-foreground">{def.label}</p>
              </div>
            </div>
            {canEdit && (
              <Button variant="secondary" size="sm" className="shrink-0" onClick={openModal}>
                Edit
              </Button>
            )}
          </div>
          <p className="text-xs leading-5 text-muted-foreground">{def.description}</p>
          <div className="grid gap-1.5 border-t border-border pt-3">
            <div>
              <p className="text-[0.68rem] font-semibold uppercase tracking-wider text-muted-foreground">Allowed</p>
              <ul className="mt-1 grid gap-1">
                {def.allowedEntries.map((entry) => {
                  const e = SURVEY_ACCESS_ENTRIES[entry]
                  const EntryIcon = e.icon
                  return (
                    <li key={entry} className="flex items-center gap-1.5 text-xs text-foreground">
                      <EntryIcon size={11} strokeWidth={2} aria-hidden="true" className="shrink-0 text-muted-foreground" />
                      {e.label}
                    </li>
                  )
                })}
              </ul>
            </div>
            {def.blockedEntries.length > 0 && (
              <div className="mt-1">
                <p className="text-[0.68rem] font-semibold uppercase tracking-wider text-muted-foreground">Blocked</p>
                <ul className="mt-1 grid gap-1">
                  {def.blockedEntries.map((entry) => (
                    <li key={entry} className="text-xs text-muted-foreground line-through">
                      {SURVEY_ACCESS_ENTRIES[entry].label}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </div>
      </Card>

      <Modal
        open={modalOpen}
        onClose={() => setModalOpen(false)}
        title="Respondent access model"
        width={560}
        footer={
          <>
            <Button variant="secondary" onClick={() => setModalOpen(false)}>Cancel</Button>
            <Button variant="primary" disabled={isSaving} onClick={applyModal}>
              {isSaving ? 'Applying...' : 'Apply'}
            </Button>
          </>
        }
      >
        <div className="grid gap-4">
          <SurveyAccessModeSelector value={draftMode} onChange={setDraftMode} />
          {draftMode === 'public' && (
            <Input
              label="Public URL slug"
              value={draftPublicSlug}
              placeholder="my-survey"
              error={slugError ?? undefined}
              hint={`${window.location.origin}/s/${draftPublicSlug || 'my-survey'}`}
              onChange={(event) => {
                setSlugError(null)
                setDraftPublicSlug(event.target.value)
              }}
            />
          )}
        </div>
      </Modal>
    </>
  )
}

// ── Links section ─────────────────────────────────────────────────────────────

function LinkCard({
  link,
  canEdit,
  projectId,
  surveyId,
  onToggle,
  onDelete,
}: {
  link: SurveyAccessLinkOut
  canEdit: boolean
  projectId: number
  surveyId: number
  onToggle: (linkId: string, isActive: boolean) => void
  onDelete: (linkId: string) => void
}) {
  const status = publicLinkStatus(link)
  const moreRef = useRef<HTMLSpanElement>(null)
  const [moreOpen, setMoreOpen] = useState(false)
  const [copied, setCopied] = useState(false)
  const [qrOpen, setQrOpen] = useState(false)
  const [emailConfirmOpen, setEmailConfirmOpen] = useState(false)
  const sendEmail = useSendLinkEmail(projectId, surveyId)
  const [emailSent, setEmailSent] = useState(false)
  const [emailError, setEmailError] = useState<string | null>(null)
  const [url, setUrl] = useState('')
  async function readUrl() {
    const address = await linkUrl(projectId, surveyId, link.id)
    setUrl(address)
    return address
  }

  async function copyLink() {
    try {
      await navigator.clipboard.writeText(await readUrl())
    } catch {
      setEmailError('Unable to copy the invitation. Check link access and clipboard permissions.')
      return
    }
    setCopied(true)
    setTimeout(() => setCopied(false), 2000)
  }

  return (
    <>
    <Card size="sm">
      <div className="grid gap-2">
        <div className="flex items-start justify-between gap-4">
          <div className="flex flex-wrap items-center gap-1.5">
            <LinkStateBadge state={status} />
            <Badge variant="muted" size="xs">{link.link_type === 'assigned' ? 'Assigned link' : 'General link'}</Badge>
            <Badge variant="muted" size="xs">{link.require_authentication ? 'Sign-in required' : 'No sign-in'}</Badge>
          </div>
          <div className="flex flex-wrap justify-end gap-x-3 gap-y-0.5 text-right text-xs text-muted-foreground">
            <span>Created {formatDate(link.created_at)}</span>
            <span>Expires {link.expires_at ? formatDate(link.expires_at) : 'Never'}</span>
          </div>
        </div>

        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0 flex-1">
            <p className="min-w-3 text-sm font-medium text-foreground">{link.name}</p>
            <div className="mt-1 flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
              {link.assigned_subject_id && (
                <div className="flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground">
                  <MailCheck size={13} strokeWidth={2} aria-hidden="true" className="shrink-0 text-muted-foreground" />
                  <span className="truncate">{link.assigned_subject_email ?? 'Linked account'}</span>
                  {link.emailed_at && (
                    <Badge variant="muted" size="xs">Emailed {formatDate(link.emailed_at)}</Badge>
                  )}
                  {canEdit && link.assigned_subject_email && !link.emailed_at && (
                    <Button
                      type="button"
                      variant="secondary"
                      size="xs"
                      onClick={() => { setEmailSent(false); setEmailError(null); setEmailConfirmOpen(true) }}
                    >
                      Email link
                    </Button>
                  )}
                </div>
              )}
              {/* inline-size containment stops the long URL from propagating its
                  width up the grid ancestors, so it truncates instead of
                  holding the page open. */}
              <p
                className="min-w-0 flex-1 basis-[16rem] truncate text-right font-mono text-xs text-muted-foreground [contain:inline-size]"
                title={url || "Copy link to see the URL"}
              >
                {url || "Copy link to see the URL"}
              </p>
            </div>
          </div>

          <div className="flex shrink-0 flex-col items-end justify-between gap-2 pl-2 self-stretch">
            <div className="flex items-center gap-1.5 mt-auto">
              <Tooltip content={copied ? 'Copied!' : 'Copy link'} size="sm">
                <Button
                  type="button"
                  variant="icon"
                  size="sm"
                  icon={copied ? 'check' : 'copy'}
                  aria-label={copied ? 'Link copied' : 'Copy link'}
                  onClick={copyLink}
                />
              </Tooltip>
              {canEdit && (
                <>
                  <span ref={moreRef} className="inline-flex">
                    <Tooltip content="More options" size="sm">
                      <Button
                        type="button"
                        variant="icon"
                        size="sm"
                        icon="ellipsis"
                        aria-label="More options"
                        aria-haspopup="menu"
                        aria-expanded={moreOpen}
                        onClick={() => setMoreOpen((o) => !o)}
                      />
                    </Tooltip>
                  </span>
                  <DropdownMenu
                    open={moreOpen}
                    onClose={() => setMoreOpen(false)}
                    trigger={moreRef}
                    align="right"
                    width="15rem"
                    fullscreenAt="never"
                    sections={[{
                      label: 'Link actions',
                      actions: [
                        {
                          key: 'qr',
                          content: (
                            <Button
                              type="button"
                              role="menuitem"
                              variant="secondary"
                              size="sm"
                              className="w-full justify-start gap-2"
                            >
                              <QrCode size={14} strokeWidth={2} aria-hidden="true" />
                              <span>Show QR code</span>
                            </Button>
                          ),
                          onSelect: () => void readUrl().then(() => setQrOpen(true)).catch(() => setEmailError('Unable to load survey URL.')),
                        },
                        {
                          key: 'toggle',
                          content: (
                            <Button
                              type="button"
                              role="menuitem"
                              variant="secondary"
                              size="sm"
                              className="w-full justify-start gap-2"
                            >
                              {link.is_active ? (
                                <>
                                  <Ban size={14} strokeWidth={2} aria-hidden="true" />
                                  <span>Disable link</span>
                                </>
                              ) : (
                                <>
                                  <CheckCircle2 size={14} strokeWidth={2} aria-hidden="true" />
                                  <span>Enable link</span>
                                </>
                              )}
                            </Button>
                          ),
                          onSelect: () => onToggle(link.id, !link.is_active),
                        },
                        ...(link.assigned_subject_id && link.emailed_at ? [{
                          key: 'resend-email',
                          content: (
                            <Button
                              type="button"
                              role="menuitem"
                              variant="secondary"
                              size="sm"
                              className="w-full justify-start gap-2"
                            >
                              <MailCheck size={14} strokeWidth={2} aria-hidden="true" />
                              <span>Resend email</span>
                            </Button>
                          ),
                          onSelect: () => { setEmailSent(false); setEmailError(null); setEmailConfirmOpen(true) },
                        }] : []),
                        {
                          key: 'delete',
                          content: (
                            <Button
                              type="button"
                              role="menuitem"
                              variant="destructive"
                              size="sm"
                              className="w-full justify-start gap-2"
                            >
                              <Ban size={14} strokeWidth={2} aria-hidden="true" />
                              <span>Delete link</span>
                            </Button>
                          ),
                          onSelect: () => onDelete(link.id),
                        },
                      ],
                    }]}
                  />
                </>
              )}
            </div>
          </div>
        </div>
      </div>
    </Card>

    {qrOpen && (
      <Modal
        open
        onClose={() => setQrOpen(false)}
        title="Survey link QR code"
        width={520}
        footer={(
          <div className="flex w-full justify-end">
            <Button type="button" variant="secondary" size="sm" onClick={() => setQrOpen(false)}>
              Done
            </Button>
          </div>
        )}
      >
        <div className="grid justify-items-center gap-5 py-2 text-center">
          <div className="grid size-16 place-items-center rounded-full bg-primary/10 text-primary">
            <QrCode size={30} strokeWidth={1.8} aria-hidden="true" />
          </div>
          <div className="min-w-0">
            <h3 className="break-words text-lg font-semibold text-foreground">{link.name}</h3>
            <p className="mt-1 text-sm text-muted-foreground">
              {status === 'active' ? 'Scan to open the survey.' : 'This link is not currently accepting responses.'}
            </p>
          </div>
          <SurveyLinkShare url={url} label="Survey link" />
        </div>
      </Modal>
    )}

    {emailConfirmOpen && (
      <Modal
        open
        onClose={() => setEmailConfirmOpen(false)}
        title={link.emailed_at ? 'Resend survey link' : 'Send survey link'}
        width={440}
        footer={
          emailSent ? (
            <Button variant="primary" onClick={() => setEmailConfirmOpen(false)}>Done</Button>
          ) : (
            <>
              <Button variant="secondary" onClick={() => setEmailConfirmOpen(false)} disabled={sendEmail.isPending}>
                Cancel
              </Button>
              <Button
                variant="primary"
                disabled={sendEmail.isPending}
                onClick={() => {
                  setEmailError(null)
                  sendEmail.mutate(link.id, {
                    onSuccess: (data) => {
                      if (data.emailed_at) {
                        setEmailSent(true)
                      } else {
                        setEmailError('Email delivery is disabled, so no email was sent.')
                      }
                    },
                    onError: (err) => {
                      const body = err as { message?: string }
                      setEmailError(body?.message ?? 'Failed to send email. Please try again.')
                    },
                  })
                }}
              >
                {sendEmail.isPending ? 'Sending…' : link.emailed_at ? 'Resend email' : 'Send email'}
              </Button>
            </>
          )
        }
      >
        {emailSent ? (
          <div className="flex items-center gap-2 text-sm text-foreground">
            <CheckCircle2 size={16} className="shrink-0 text-emerald-500" />
            <span>Email sent successfully.</span>
          </div>
        ) : (
          <div className="grid gap-2">
            <p className="text-sm text-foreground">
              {link.emailed_at
                ? <>Resend the survey link for <span className="font-semibold">{link.name}</span> to <span className="font-semibold">{link.assigned_subject_email}</span>? The previous email was sent on {formatDate(link.emailed_at)}.</>
                : <>Send the survey link for <span className="font-semibold">{link.name}</span> to <span className="font-semibold">{link.assigned_subject_email}</span>?</>}
            </p>
            {emailError && (
              <p className="text-sm text-destructive">{emailError}</p>
            )}
          </div>
        )}
      </Modal>
    )}
  </>
  )
}

function LinksSection({
  projectId,
  surveyId,
  publicSlug,
  savedAccessMode,
  canEdit,
}: {
  projectId: number
  surveyId: number
  publicSlug: string | null
  savedAccessMode: SurveyAccessMode
  canEdit: boolean
}) {
  const { data: links = [], isLoading: linksLoading } = usePublicLinks(projectId, surveyId)
  const createLink = useCreatePublicLink(projectId, surveyId)
  const updateLink = useUpdatePublicLink(projectId, surveyId)
  const deleteLink = useDeletePublicLink(projectId, surveyId)

  const [createLinkOpen, setCreateLinkOpen] = useState(false)
  const [createdTokenUrl, setCreatedTokenUrl] = useState<string | null>(null)
  const [linkError, setLinkError] = useState<string | null>(null)
  const [form, setForm] = useState<CreateLinkFormState>(() => createDefaultLinkForm('general_link', []))

  // ── Participant picker state ──────────────────────────────────────────────
  const [participantSearch, setParticipantSearch] = useState('')
  const [showNewParticipant, setShowNewParticipant] = useState(false)
  const [newParticipantEmail, setNewParticipantEmail] = useState('')
  const [newParticipantCode, setNewParticipantCode] = useState('')
  const requiresParticipant = form.type === 'assigned_link'
  const participantsQuery = useSubjects(createLinkOpen && requiresParticipant ? projectId : null, {
    search: participantSearch.trim() || undefined, page_size: 50,
  })
  const createParticipant = useCreateParticipant(projectId)
  const recipients = (participantsQuery.data?.items ?? []).filter(person =>
    person.contact_email || (form.requireAuthentication && person.user_id))
  const canCreate = form.name.trim().length > 0 && (!requiresParticipant || recipients.some(p => p.id === form.assignedParticipantId))

  function openModal() {
    setLinkError(null)
    createLink.reset()
    setForm(createDefaultLinkForm('general_link', links))
    setParticipantSearch('')
    setShowNewParticipant(false)
    setNewParticipantEmail('')
    setNewParticipantCode('')
    setCreateLinkOpen(true)
  }

  async function handleCreateLink() {
    if (!canCreate) return
    setLinkError(null)
    try {
      const result = await createLink.mutateAsync({
        name: form.name.trim(),
        require_authentication: form.requireAuthentication,
        assignment_source: 'manual',
        assigned_subject_id: requiresParticipant ? form.assignedParticipantId : null,
        expires_at: form.expiresAt ? `${form.expiresAt}T00:00:00Z` : null,
      })
      setCreateLinkOpen(false)
      try {
        setCreatedTokenUrl(await linkUrl(projectId, surveyId, result.id))
      } catch {
        setLinkError('Link created. Use Copy link in the list to retrieve its URL.')
      }
    } catch {
      setLinkError('Failed to create link. Please try again.')
    }
  }

  function handleToggle(linkId: string, isActive: boolean) {
    updateLink.mutate({ linkId, body: { is_active: isActive } })
  }

  function handleDelete(linkId: string) {
    deleteLink.mutate(linkId)
  }

  return (
    <div className="grid gap-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <SectionLabel
          label="Sharing"
          title="Access links"
          description="Share a reusable link or assign one response to a specific person."
        />
        {canEdit && (
          <Button variant="primary" size="sm" icon="plus" className="shrink-0 self-end" onClick={openModal}>
            Create link
          </Button>
        )}
      </div>

      {savedAccessMode === 'public' && publicSlug && (
        <Card tone="muted" size="sm">
          <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-center gap-3">
              <span className="grid size-8 shrink-0 place-items-center rounded-md bg-success/10 text-success">
                <Globe2 size={15} strokeWidth={2} aria-hidden="true" />
              </span>
              <div className="min-w-0">
                <p className="text-sm font-semibold text-foreground">Public URL active</p>
                <code className="mt-0.5 block truncate font-mono text-xs text-muted-foreground">
                  {window.location.origin}/s/{publicSlug}
                </code>
              </div>
            </div>
            <Button
              type="button"
              variant="secondary"
              size="xs"
              icon="copy"
              className="shrink-0"
              onClick={() => navigator.clipboard.writeText(`${window.location.origin}/s/${publicSlug}`).catch(() => {})}
            >
              Copy URL
            </Button>
          </div>
        </Card>
      )}

      {savedAccessMode === 'link_only' && (
        <Card tone="ghost" size="sm">
          <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between sm:gap-4">
            <div className="flex min-w-0 items-center gap-3">
              <span className="grid size-8 shrink-0 place-items-center rounded-md bg-accent/10 text-accent">
                <Link size={18} strokeWidth={2} aria-hidden="true" />
              </span>
              <p className="text-sm font-semibold text-foreground">Link only</p>
            </div>
            <p className="text-xs leading-5 text-muted-foreground sm:max-w-md sm:text-right">
              No public URL. Respondents need a valid link to access this survey.
            </p>
          </div>
        </Card>
      )}

      {linksLoading ? (
        <div className="flex justify-center py-6"><Spinner size={20} /></div>
      ) : links.length > 0 ? (
        <CardStack gap="sm">
          {links.map((link) => (
            <LinkCard key={link.id} link={link} canEdit={canEdit} projectId={projectId} surveyId={surveyId} onToggle={handleToggle} onDelete={handleDelete} />
          ))}
        </CardStack>
      ) : canEdit ? (
        <button
          type="button"
          onClick={openModal}
          className="ui-button-ghost flex w-full flex-col gap-2 rounded-md border border-dashed border-border bg-muted/20 p-3 text-left sm:flex-row sm:items-center sm:justify-between sm:gap-4"
        >
          <p className="text-sm font-medium text-muted-foreground">No active links</p>
          <p className="text-xs leading-5 text-muted-foreground sm:max-w-md sm:text-right">
            Create a general or assigned link to share the survey.
          </p>
        </button>
      ) : (
        <div className="flex w-full flex-col gap-2 rounded-md border border-dashed border-border bg-muted/20 p-3 text-left sm:flex-row sm:items-center sm:justify-between sm:gap-4">
          <p className="text-sm font-medium text-muted-foreground">No active links</p>
        </div>
      )}

      {!createLinkOpen && linkError && <p role="alert" className="text-sm text-destructive">{linkError}</p>}
      <Modal
        open={createLinkOpen}
        onClose={() => setCreateLinkOpen(false)}
        title="Create access link"
        className="max-h-[90dvh]"
        width={700}
        height={690}
        bodyClassName="[scrollbar-gutter:stable]"
        footer={
          <>
            <Button variant="secondary" onClick={() => setCreateLinkOpen(false)}>Cancel</Button>
            <Button
              variant="primary"
              disabled={!canCreate || createLink.isPending}
              onClick={handleCreateLink}
            >
              {createLink.isPending ? 'Creating…' : 'Create link'}
            </Button>
          </>
        }
      >
        <div className="mx-auto grid w-full max-w-2xl gap-6">
          <AccessLinkTypeSelector
            value={form.type}
            onChange={(nextType) => {
              setForm((current) => ({
                ...current,
                type: nextType,
                // Follow the type while the name is still its untouched default.
                name: current.name === defaultLinkName(current.type, links) ? defaultLinkName(nextType, links) : current.name,
                assignedParticipantId: nextType === 'general_link' ? null : current.assignedParticipantId,
              }))
            }}
          />

          <section className="grid gap-3 border-t border-border pt-5">
            <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_12rem]">
              <Input
                label="Internal link name"
                hint="Only shown to project members in Studio."
                required
                value={form.name}
                placeholder="Pilot group"
                onChange={(e) => setForm((current) => ({ ...current, name: e.target.value }))}
              />
              <Input
                label="Expires"
                hint="Optional"
                type="date"
                value={form.expiresAt}
                onChange={(e) => setForm((current) => ({ ...current, expiresAt: e.target.value }))}
              />
            </div>
          </section>

          <Toggle
            label="Require sign-in"
            checked={form.requireAuthentication}
            onChange={(checked) => setForm(current => ({
              ...current, requireAuthentication: checked,
              assignedParticipantId: checked || recipients.some(p => p.id === current.assignedParticipantId && p.contact_email)
                ? current.assignedParticipantId : null,
            }))}
            hint={requiresParticipant
              ? form.requireAuthentication
                ? 'Only the assigned account can respond. New recipients must sign in and link their account first.'
                : 'Anyone with this link can respond as the assigned person. Share it only with them.'
              : form.requireAuthentication
                ? 'Anyone with the link can sign in to respond. Responses are linked to their account.'
                : 'Anyone with the link can respond without signing in.'}
          />

          {requiresParticipant && (
            <section className="grid gap-3 border-t border-border pt-5">
              <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
                <div>
                  <h3 className="text-sm font-semibold text-foreground">Recipient</h3>
                  <p className="mt-0.5 text-xs leading-5 text-muted-foreground">
                    Select a person or add one by email. Creating the link does not send an email.
                  </p>
                </div>
                <Button variant="secondary" size="sm" icon="plus" className="shrink-0 self-start" onClick={() => setShowNewParticipant(true)}>
                  Add by email
                </Button>
              </div>

              <div className="grid gap-3 sm:grid-cols-2">
                <div>
                  <Input
                    label="Find recipient"
                    placeholder="Filter by email or code…"
                    value={participantSearch}
                    onChange={(e) => {
                      setParticipantSearch(e.target.value)
                      setForm(current => ({ ...current, assignedParticipantId: null }))
                    }}
                  />
                </div>

                <Select
                  label="Assign link to"
                  value={form.assignedParticipantId ?? ''}
                  onValueChange={(value) => setForm((current) => ({ ...current, assignedParticipantId: value || null }))}
                  options={[
                    { value: '', label: 'Select a recipient…' },
                    ...recipients.map((p) => ({
                      value: p.id,
                      label: `${p.contact_email ?? p.name ?? 'Linked account'} — ${p.subject_code}`,
                    })),
                  ]}
                />
              </div>

              <Modal
                open={showNewParticipant}
                onClose={() => setShowNewParticipant(false)}
                title="Create new participant"
                width={420}
                footer={(
                  <div className="flex w-full items-center justify-between gap-2">
                    <Button variant="ghost" size="sm" onClick={() => setShowNewParticipant(false)}>
                      Cancel
                    </Button>
                    <Button
                      variant="primary"
                      size="sm"
                      disabled={!newParticipantEmail.trim() || createParticipant.isPending}
                      onClick={() => {
                        createParticipant.mutate(
                          { email: newParticipantEmail.trim(), subject_code: newParticipantCode.trim() || null },
                          {
                            onSuccess: (data) => {
                              setParticipantSearch(data.email ?? data.subject_code)
                              setForm((current) => ({ ...current, assignedParticipantId: data.id }))
                              setNewParticipantEmail('')
                              setNewParticipantCode('')
                              setShowNewParticipant(false)
                            },
                          },
                        )
                      }}
                    >
                      {createParticipant.isPending ? 'Creating…' : 'Create & select'}
                    </Button>
                  </div>
                )}
              >
                <div className="grid gap-3">
                  <Input
                    label="Email address"
                    type="email"
                    value={newParticipantEmail}
                    onChange={(e) => setNewParticipantEmail(e.target.value)}
                    placeholder="name@example.com"
                  />
                  <Input
                    label="Subject code (optional)"
                    value={newParticipantCode}
                    onChange={(e) => setNewParticipantCode(e.target.value)}
                    placeholder="sub_xxx"
                  />
                  {createParticipant.isError && (
                    <p className="text-sm text-destructive">
                      {(createParticipant.error as { message?: string } | null)?.message ?? 'Failed to create participant.'}
                    </p>
                  )}
                </div>
              </Modal>

              {participantsQuery.isError && <p role="alert" className="text-sm text-destructive">Unable to load recipients. Check your project permissions.</p>}
              {participantsQuery.isSuccess && !recipients.length && (
                <p className="text-xs text-muted-foreground">No matching recipients. Try another search or add a person by email.</p>
              )}
            </section>
          )}

          {linkError && (
            <div role="alert" className="rounded-md border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">
              {linkError}
            </div>
          )}
        </div>
      </Modal>

      <CreatedTokenModal url={createdTokenUrl} onClose={() => setCreatedTokenUrl(null)} />
    </div>
  )
}

function CreatedTokenModal({ url, onClose }: { url: string | null; onClose: () => void }) {
  const [copied, setCopied] = useState(false)

  function handleCopy() {
    if (!url) return
    navigator.clipboard.writeText(url).catch(() => {})
    setCopied(true)
    setTimeout(() => setCopied(false), 2000)
  }

  return (
    <Modal open={url != null} onClose={onClose} title="Link created" width={560}
      footer={<Button variant="primary" onClick={onClose}>Done</Button>}
    >
      <div className="grid gap-3">
        <p className="text-sm text-muted-foreground">
          Copy this link now, or copy it later from the survey access page.
        </p>
        <div className="flex items-center gap-2 rounded-md border border-border bg-muted/30 px-3 py-2 overflow-hidden">
          <code className="min-w-0 flex-1 truncate text-sm block">{url}</code>
          <Button variant="ghost" size="sm" className="shrink-0" onClick={handleCopy}>
            {copied ? 'Copied!' : 'Copy'}
          </Button>
        </div>
      </div>
    </Modal>
  )
}

export function SurveyAccessTab() {
  useRenderDebug('SurveyAccessTab')
  const { slug, surveySlug } = useParams({ from: '/_studio/projects/$slug/surveys/$surveySlug/access' })

  const { data: project } = useProject(slug)
  const { data: survey } = useSurvey(slug, surveySlug)
  const updateSurvey = useUpdateSurvey(project?.id ?? null, surveySlug)
  const [accessToast, setAccessToast] = useState<{ message: string; variant: 'success' | 'error' } | null>(null)

  const projectId = project?.id ?? 0
  const surveyId = survey?.id ?? 0
  const savedAccessMode = survey?.visibility === 'general' ? 'public' : 'link_only'
  const canManageTeam = useHasProjectPermission(projectId, 'project:manage_members')
  const canViewSurveys = useHasProjectPermission(projectId, 'survey:view')
  const canEdit = useHasSurveyPermission(projectId, surveyId, 'survey:edit')

  function showAccessToast(message: string, variant: 'success' | 'error') {
    setAccessToast({ message, variant })
    setTimeout(() => setAccessToast(null), 4000)
  }

  async function handleModeChange(mode: SurveyAccessMode, publicSlug: string | null): Promise<boolean> {
    try {
      const updatedSurvey = await updateSurvey.mutateAsync({
        visibility: mode === 'public' ? 'general' : 'link_only',
        public_slug: mode === 'public' ? publicSlug : null,
      })
      showAccessToast(`Access mode changed to ${SURVEY_ACCESS_MODES[updatedSurvey.visibility === 'general' ? 'public' : 'link_only'].label}.`, 'success')
      return true
    } catch {
      showAccessToast('Failed to change access mode. Please check the public URL slug and try again.', 'error')
      return false
    }
  }

  return (
    <section className="mx-auto grid w-full gap-8">
      {accessToast && (
        <Toast variant={accessToast.variant} onClose={() => setAccessToast(null)}>
          {accessToast.message}
        </Toast>
      )}

      {/* Page header */}
      <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-base font-semibold text-foreground">Access</h2>
          </div>
          <p className="mt-1 max-w-2xl text-sm leading-6 text-muted-foreground">
            Manage how respondents open the survey and who can use each link.
          </p>
        </div>
      </div>

      {/* Main two-column layout */}
      <div className="grid gap-8 xl:grid-cols-[minmax(0,78rem)_23rem] xl:justify-between xl:items-start">
        {/* Left column — primary content */}
        <div className="grid gap-8">
          <LinksSection
            projectId={projectId}
            surveyId={surveyId}
            publicSlug={survey?.public_slug ?? null}
            savedAccessMode={savedAccessMode}
            canEdit={canEdit}
          />

        </div>

        {/* Right column — sticky sidebar */}
        <aside className="grid content-start gap-4 xl:sticky xl:top-4">
          <AccessSidebarSummary
            mode={savedAccessMode}
            publicSlug={survey?.public_slug ?? null}
            surveyTitle={survey?.title ?? ''}
            isSaving={updateSurvey.isPending}
            canEdit={canEdit}
            onModeChange={handleModeChange}
          />
          {canManageTeam && canViewSurveys && (
            <RouterLink className="text-sm font-medium text-primary hover:underline" to="/projects/$slug/members"
              params={{ slug }} search={{ view: 'surveys', selected: surveySlug }}>
              Manage this survey’s team access →
            </RouterLink>
          )}
        </aside>
      </div>
    </section>
  )
}
