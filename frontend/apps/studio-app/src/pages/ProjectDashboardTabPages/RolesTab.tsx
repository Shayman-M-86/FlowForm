import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Badge, Button, Modal } from '@flowform/ui'
import { useCreateProjectRole, useUpdateProjectRole, useDeleteProjectRole } from '@/api/hooks/roles'
import { useCreateSurveyRole, useUpdateSurveyRole, useDeleteSurveyRole } from '@/api/hooks/survey-roles'
import type { ProjectMemberOut } from '@/api/hooks/members'
import type { SurveyAssignmentResponse, SurveyRoleResponse } from '@/api/generated/schema'
import type { SurveyOut } from '@/api/hooks/surveys'
import { permissionKeys } from '@/api/hooks/permissions'
import { PermissionBadge } from '@/components/PermissionBadge'
import { RoleEditorModal, type RoleEditorState } from './RoleEditorModal'
import { PROJECT_PERMISSION_GROUPS, SURVEY_PERMISSION_GROUPS } from './roleDefinitions'
import { roleKey, type OpenView, type Role, type Scope } from './teamAccess'

type Props = { projectId: number; open: OpenView }

export function RoleDetails({ projectId, role, members, surveys, assignments, open }: Props & {
  role: Role; members?: ProjectMemberOut[]; surveys: SurveyOut[]; assignments?: SurveyAssignmentResponse[]
}) {
  const project = role.scope === 'project'
  const people = new Map(members?.map(member => [member.id, member]))
  const titles = new Map(surveys.map(survey => [survey.id, survey.title]))
  const uses = project
    ? members?.filter(m => m.role_id === role.id).map(m => ({ membership_id: m.id, survey_id: null }))
    : assignments?.filter(a => a.role_id === role.id)
  return <>
    <div className="flex flex-wrap items-center justify-between gap-3 p-5">
      <div className="min-w-0">
        <h3 className="break-words text-lg font-semibold">{role.name}</h3>
        <p className="text-sm text-muted-foreground">{project ? 'Project-wide' : 'Assigned per survey'}</p>
      </div>
      {role.is_system_role ? <Badge variant="muted">System role</Badge> : <RoleEditor projectId={projectId} role={role} open={open} />}
      {role.description && <p className="w-full break-words text-sm">{role.description}</p>}
    </div>
    <div className="grid gap-4 border-y border-border p-5">
      {(project ? PROJECT_PERMISSION_GROUPS : SURVEY_PERMISSION_GROUPS).map(group => {
        const permissions = group.permissions.filter(key => role.permissions.includes(key))
        return permissions.length > 0 && <div key={group.label}>
          <h4 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">{group.label}</h4>
          <div className="flex flex-wrap gap-2">{permissions.map(key => <PermissionBadge key={key} permission={key} />)}</div>
        </div>
      })}
      {!role.permissions.length && <p>No permissions granted.</p>}
    </div>
    <h4 className="bg-muted/50 px-5 py-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Assigned to</h4>
    {!uses ? <p className="p-5 text-sm">You don’t have access to these assignments.</p>
      : uses.length === 0 ? <p className="p-5 text-sm text-muted-foreground">No assignments yet.</p>
      : uses.map(a => {
        const person = people.get(a.membership_id)
        if (!person) return null
        const survey = a.survey_id
        return <div key={person.id + '-' + survey} className="flex flex-wrap justify-between gap-2 border-t border-border px-5 py-3 text-sm">
          <button className="break-all text-primary hover:underline" onClick={() => open('members', String(person.id))}>{person.display_name || person.email}</button>
          {survey == null ? <span>Project-wide</span> : <button className="break-words hover:underline" onClick={() => open('surveys', String(survey))}>{titles.get(survey)}</button>}
        </div>
      })}
  </>
}

export function RoleEditor({ projectId, role, open }: Props & { role?: Role }) {
  const client = useQueryClient()
  const [scope, setScope] = useState<Scope>('project')
  const [editing, setEditing] = useState<RoleEditorState | null>(null)
  const [deleting, setDeleting] = useState(false)
  const [error, setError] = useState('')
  const createProject = useCreateProjectRole(projectId)
  const changeProject = useUpdateProjectRole(projectId)
  const deleteProject = useDeleteProjectRole(projectId)
  const createSurvey = useCreateSurveyRole(projectId)
  const changeSurvey = useUpdateSurveyRole(projectId)
  const deleteSurvey = useDeleteSurveyRole(projectId)
  const saving = createProject.isPending || changeProject.isPending || createSurvey.isPending || changeSurvey.isPending
  const busy = deleteProject.isPending || deleteSurvey.isPending
  function edit(next: Scope) {
    setScope(next)
    setError('')
    setEditing({ name: role?.name ?? '', description: role?.description ?? '',
      permissions: new Set(role?.permissions) })
  }
  async function save() {
    if (!editing) return
    const common = { name: editing.name.trim(), description: editing.description.trim() || null }
    const permissions = [...editing.permissions]
    try {
      let result
      if (scope === 'project') {
        const body = { ...common, permissions }
        result = role ? await changeProject.mutateAsync({ roleId: role.id, body }) : await createProject.mutateAsync(body)
      } else {
        const body = { ...common, permissions: permissions.filter((p): p is SurveyRoleResponse['permissions'][number] => !p.startsWith('project:')) }
        result = role ? await changeSurvey.mutateAsync({ roleId: role.id, body }) : await createSurvey.mutateAsync(body)
      }
      setEditing(null)
      void client.invalidateQueries({ queryKey: permissionKeys.project(projectId) })
      open('roles', roleKey({ ...result, scope }))
    } catch {
      setError('Could not save this role. Check its name and permissions.')
    }
  }
  async function remove() {
    if (!role) return
    try {
      await (role.scope === 'project' ? deleteProject : deleteSurvey).mutateAsync(role.id)
      setDeleting(false)
      setEditing(null)
      void client.invalidateQueries({ queryKey: permissionKeys.project(projectId) })
      void client.invalidateQueries({ queryKey: ['survey-assignments', 'project', projectId] })
      void client.invalidateQueries({ queryKey: ['members', 'project', projectId] })
      open('roles')
    } catch {
      setError('Could not delete this role. Check whether it is still assigned.')
    }
  }
  return <>
    {role ? <Button size="sm" variant="secondary" onClick={() => edit(role.scope)}>Edit role</Button> : <div className="flex flex-wrap gap-2">
      <Button size="sm" icon="plus" variant="secondary" onClick={() => edit('survey')}>Survey role</Button>
      <Button size="sm" icon="plus" variant="primary" onClick={() => edit('project')}>Project role</Button>
    </div>}
    <RoleEditorModal role={deleting ? null : editing} onChange={setEditing} onClose={() => setEditing(null)}
      isNew={!role} isSaving={saving} onSave={save} onDelete={() => { setError(''); setDeleting(true) }}
      scope={scope} error={error} permissionGroups={scope === 'project' ? PROJECT_PERMISSION_GROUPS : SURVEY_PERMISSION_GROUPS} />
    <Modal open={deleting} title="Delete role?" onClose={() => setDeleting(false)} footer={<>
      <Button onClick={() => setDeleting(false)}>Cancel</Button>
      <Button variant="destructive" disabled={busy} onClick={remove}>Delete role</Button>
    </>}>
      <p>Delete {role?.name} from this project? This cannot be undone.</p>
      {error && <p role="alert">{error}</p>}
    </Modal>
  </>
}
