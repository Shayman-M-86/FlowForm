import { useState } from 'react'
import { useNavigate, useSearch } from '@tanstack/react-router'
import { Badge, Button, Input, Select, Spinner } from '@flowform/ui'
import { ChevronRight, ClipboardList, Shield, Users } from 'lucide-react'
import { useProjectMembers, type ProjectMemberOut } from '@/api/hooks/members'
import { useHasProjectPermission } from '@/api/hooks/permissions'
import { useProjectRoles, type ProjectRoleOut } from '@/api/hooks/roles'
import { useSurveys, type SurveyOut } from '@/api/hooks/surveys'
import { useSurveyRoles, type SurveyRoleOut } from '@/api/hooks/survey-roles'
import { useSetSurveyAssignment, useSurveyAssignments } from '@/api/hooks/survey-members'
import { MemberActions, Invitations } from './MembersTab'
import { RoleDetails, RoleEditor } from './RolesTab'
import { assignmentIndex, roleKey, surveyAccess, type OpenView, type Role, type View } from './teamAccess'
import { PERMISSION_LABEL } from './roleDefinitions'

const route = '/_studio/projects/$slug/members'
const titles = { members: 'Members', surveys: 'Surveys', roles: 'Roles' }
const icons = { members: Users, surveys: ClipboardList, roles: Shield }
const memberName = (m: ProjectMemberOut) => m.display_name || m.email

export function TeamTab({ projectId }: { projectId: number }) {
  const navigate = useNavigate({ from: '/projects/$slug/members' })
  const search = useSearch({ from: route })
  const [filter, setFilter] = useState('')
  const manageMembers = useHasProjectPermission(projectId, 'project:manage_members')
  const manageRoles = useHasProjectPermission(projectId, 'project:manage_roles')
  const viewSurveys = useHasProjectPermission(projectId, 'survey:view') && manageMembers
  const membersQuery = useProjectMembers(manageMembers ? projectId : null)
  const projectsQuery = useProjectRoles(manageRoles ? projectId : null)
  const rolesQuery = useSurveyRoles(manageRoles ? projectId : null)
  const surveysQuery = useSurveys(viewSurveys ? projectId : 0)
  const assignmentsQuery = useSurveyAssignments(viewSurveys ? projectId : null)
  const views: View[] = []
  if (manageMembers) views.push('members')
  if (viewSurveys) views.push('surveys')
  if (manageRoles) views.push('roles')
  const view = views.find(v => v === search.view) ?? views[0]
  const open: OpenView = (view, selected) => {
    setFilter('')
    void navigate({ search: { view, selected } })
  }
  const queries = [membersQuery, projectsQuery, rolesQuery, surveysQuery, assignmentsQuery]
  if (!view || queries.some(q => q.isLoading)) return <Spinner size={22} />
  if (queries.some(q => q.isError)) return <p role="alert">Could not load team access. Refresh the page to try again.</p>

  const members = membersQuery.data ?? []
  const projects = projectsQuery.data ?? []
  const roles = rolesQuery.data ?? []
  const surveys = surveysQuery.data ?? []
  const assignments = assignmentsQuery.data ?? []
  const { byMember, bySurvey } = assignmentIndex(assignments)
  const projectRoles = new Map(projects.map(r => [r.id, r]))
  const surveyRoles = new Map(roles.map(r => [r.id, r]))
  const catalogue: Role[] = [
    ...projects.map(r => ({ ...r, scope: 'project' as const })),
    ...roles.map(r => ({ ...r, scope: 'survey' as const })),
  ]
  const entries = view === 'members' ? members.map(m => {
    const count = byMember.get(m.id)?.size ?? 0
    const base = m.is_owner ? 'Owner' : m.role_id ? projectRoles.get(m.role_id)?.name ?? 'Project role' : 'No project role'
    const summary = count ? count + (count === 1 ? ' survey role' : ' survey roles') : 'No survey roles'
    return { id: String(m.id), name: memberName(m), hint: [base, viewSurveys && summary, m.status !== 'active' && 'Suspended'].filter(Boolean).join(' · '), search: m.email }
  }) : view === 'surveys' ? surveys.map(s => {
    const count = bySurvey.get(s.id) ?? 0
    return { id: String(s.id), name: s.title, hint: count + (count === 1 ? ' survey role assigned' : ' survey roles assigned'), search: '' }
  }) : catalogue.map(r => ({
    id: roleKey(r), name: r.name, hint: r.scope === 'project' ? 'Project role' : 'Survey role', search: r.scope,
  }))
  const visible = entries.filter(e => [e.name, e.search, e.hint].join(' ').toLowerCase().includes(filter.trim().toLowerCase()))
  const selected = filter || !search.selected || view !== search.view
    ? visible.find(e => e.id === search.selected) ?? visible[0]
    : visible.find(e => e.id === search.selected)
  const member = members.find(m => String(m.id) === selected?.id)
  const survey = surveys.find(s => String(s.id) === selected?.id)
  const role = catalogue.find(r => roleKey(r) === selected?.id)
  const Icon = icons[view]
  const setup = manageRoles && viewSurveys && roles.length === 0 && surveys.length > 0 && (
    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-muted/30 px-5 py-3 text-sm">
      <span>Only project permissions apply until you create a survey role.</span>
      <Button size="sm" variant="secondary" onClick={() => open('roles')}>Set up roles</Button>
    </div>
  )
  function row(m: ProjectMemberOut, s: SurveyOut) {
    const id = byMember.get(m.id)?.get(s.id)
    return <Assignment key={m.id + '-' + s.id} projectId={projectId} member={m} survey={s}
      byMember={view === 'members'} projectRole={projectRoles.get(m.role_id ?? 0)}
      roles={manageRoles ? roles : undefined} assigned={surveyRoles.get(id ?? 0)} hasAssignment={id != null} open={open} />
  }
  return <section className="grid min-w-0 gap-5">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h2 className="text-lg font-semibold">Team &amp; roles</h2>
      {view === 'members' && <Invitations projectId={projectId} roles={projects} canManageRoles={manageRoles} />}
      {view === 'roles' && <RoleEditor projectId={projectId} open={open} />}
    </div>
    <nav aria-label="Team views" className="flex flex-wrap gap-2 border-b border-border">
      {views.map(v => {
        const TabIcon = icons[v]
        return <button key={v} type="button" aria-current={view === v ? 'page' : undefined} onClick={() => open(v)}
          className={'inline-flex items-center gap-2 border-b-2 px-3 py-2 text-sm font-medium ' + (view === v ? 'border-primary text-primary' : 'border-transparent hover:bg-muted')}>
          <TabIcon size={16} aria-hidden />{titles[v]}
        </button>
      })}
    </nav>
    {!manageRoles && <p className="text-sm text-muted-foreground">Role names and permission details require Manage roles access.</p>}
    <div className="grid min-w-0 items-start gap-5 lg:grid-cols-[minmax(16rem,30%)_minmax(0,1fr)]">
      <div className="min-w-0 overflow-hidden rounded-xl border border-border bg-card">
        <div className="p-3"><Input aria-label={'Search ' + view} placeholder={'Search ' + view + '…'} value={filter} onChange={e => setFilter(e.target.value)} /></div>
        <div className="max-h-64 overflow-y-auto lg:max-h-[60dvh]">
          {visible.map(item => <button key={item.id} type="button" aria-pressed={selected === item} onClick={() => void navigate({ search: { view, selected: item.id } })}
            className={'flex w-full items-center gap-3 border-t border-border px-4 py-3 text-left ' + (selected === item ? 'bg-primary/10 shadow-[inset_3px_0_0_var(--primary)]' : 'hover:bg-muted')}>
            <span className="grid size-9 shrink-0 place-items-center rounded-full bg-muted text-sm font-semibold text-foreground">
              {view === 'members' ? item.name.split('@')[0].split(/[ ._-]+/).slice(0, 2).map(n => n[0]).join('').toUpperCase() : <Icon size={17} />}
            </span>
            <span className="min-w-0 flex-1"><span className="block truncate text-sm font-semibold">{item.name}</span>
              <span className="block text-xs text-muted-foreground">{item.hint}</span></span>
            {selected === item && <ChevronRight size={16} aria-hidden />}
          </button>)}
          {!visible.length && <p className="p-4 text-sm text-muted-foreground">{filter ? 'No matches' : 'No ' + view + ' yet'}</p>}
        </div>
      </div>
      {!selected && visible.length > 0 && <Notice>This selection is no longer available. Choose another item.</Notice>}
      {selected && <div className="min-w-0 overflow-hidden rounded-xl border border-border bg-card">
        {view === 'members' && member && <>
          <div className="flex flex-wrap items-center justify-between gap-3 p-5">
            <div className="min-w-0 break-words"><h3 className="text-lg font-semibold">{memberName(member)}</h3>
              {member.display_name && member.display_name !== member.email && <p className="text-sm text-muted-foreground">{member.email}</p>}
              <div className="mt-2 flex flex-wrap items-center gap-2">
                <Badge size="xs" variant={member.status === 'active' ? 'success' : 'warning'}>{member.status === 'active' ? 'Active' : 'Suspended'}</Badge>
                {member.role_id && manageRoles ? <button className="text-sm font-medium text-primary hover:underline" onClick={() => open('roles', 'project-' + member.role_id)}>
                  {projectRoles.get(member.role_id)?.name} · Project role →
                </button> : <span className="text-sm">{member.is_owner ? 'Owner' : member.role_id ? 'Project role assigned' : 'No project role'}</span>}
              </div>
            </div>
            <MemberActions key={member.id} projectId={projectId} member={member} roles={projects} canManageRoles={manageRoles} />
          </div>
          <Heading>Access by survey</Heading>
          {setup}
          {!viewSurveys ? <Notice>Survey view permission is required to see assignments.</Notice> : surveys.length ? surveys.map(s => row(member, s)) : <Notice>No surveys yet.</Notice>}
        </>}
        {view === 'surveys' && survey && <>
          <div className="p-5"><h3 className="break-words text-lg font-semibold">{survey.title}</h3>
            <p className="text-sm text-muted-foreground">Survey roles add permissions to each member’s project role.</p></div>
          <Heading>Members and survey roles</Heading>
          {setup}
          {members.map(m => row(m, survey))}
        </>}
        {view === 'roles' && role && <RoleDetails key={roleKey(role)} projectId={projectId} role={role} open={open}
          members={membersQuery.data} surveys={surveys} assignments={assignmentsQuery.data} />}
      </div>}
    </div>
  </section>
}

function Heading({ children }: { children: string }) {
  return <h4 className="border-y border-border bg-muted/50 px-5 py-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">{children}</h4>
}

function Notice({ children }: { children: string }) {
  return <p className="p-5 text-sm text-muted-foreground">{children}</p>
}

function Assignment({ projectId, member, survey, byMember, projectRole, roles, assigned, hasAssignment, open }: {
  projectId: number; member: ProjectMemberOut; survey: SurveyOut; byMember: boolean; projectRole?: ProjectRoleOut
  roles?: SurveyRoleOut[]; assigned?: SurveyRoleOut; hasAssignment: boolean; open: OpenView
}) {
  const save = useSetSurveyAssignment(projectId)
  const active = member.status === 'active'
  const { inherited, added } = surveyAccess(projectRole?.permissions ?? [], assigned?.permissions ?? [], active)
  const label = byMember ? survey.title : memberName(member)
  return <div className="grid gap-2 border-b border-border px-5 py-4 last:border-0">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div className="min-w-0">
        <button className="break-words text-left text-sm font-semibold hover:underline" onClick={() => byMember ? open('surveys', String(survey.id)) : open('members', String(member.id))}>{label}</button>
        <p className="text-xs text-muted-foreground">{byMember ? 'Survey role' : projectRole?.name ?? (member.role_id ? 'Project role assigned' : 'No project role')}</p>
      </div>
      {!roles ? <Badge variant="muted">{hasAssignment ? 'Survey role assigned' : 'Project role only'}</Badge>
        : roles.length ? <div className="w-full sm:w-52"><Select aria-label={'Survey role for ' + label} value={assigned ? String(assigned.id) : 'none'}
          disabled={save.isPending || !active}
          options={[{ value: 'none', label: member.role_id ? 'Project role only' : 'No survey role' }, ...roles.map(r => ({ value: String(r.id), label: r.name }))]}
          onValueChange={value => save.mutate({ surveyId: survey.id, memberId: member.id, roleId: value === 'none' ? null : Number(value) })} /></div>
        : null}
    </div>
    {!active ? <p className="text-sm text-muted-foreground">Suspended · No active access</p> : roles && (
      <div className="flex flex-wrap items-center gap-2 text-xs">
        {inherited.length > 0 && <span className="rounded-md bg-muted px-2 py-1">Project · {inherited.map(p => PERMISSION_LABEL[p]).join(', ')}</span>}
        {added.length > 0 && <span className="rounded-md bg-primary/10 px-2 py-1 text-primary">+ {added.map(p => PERMISSION_LABEL[p]).join(', ')}</span>}
        {!inherited.length && !added.length && <span>No survey access</span>}
        {assigned && !added.length && <span className="text-muted-foreground">Already granted by project role</span>}
      </div>
    )}
    {save.isError && <p role="alert" className="text-sm text-destructive">Could not update this assignment. Please try again.</p>}
  </div>
}
