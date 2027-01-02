import { useState } from 'react'
import { Button, Input, LargeInput, Modal, Select, Toast } from '@flowform/ui'
import { useProjectInvitations, useSendInvitation, useDeleteProjectMember, useRevokeInvitation, useUpdateProjectMember, type ProjectMemberOut } from '@/api/hooks/members'
import type { ProjectRoleOut } from '@/api/hooks/roles'
import { useCurrentUser } from '@/auth/UserContext'
import { PermissionBadge } from '@/components/PermissionBadge'

type Props = { projectId: number; roles: ProjectRoleOut[]; canManageRoles: boolean }

function RolePicker({ roles, value, change }: { roles: ProjectRoleOut[]; value: string; change: (id: string) => void }) {
  const role = roles.find(r => String(r.id) === value)
  return <>
    <Select label="Project role" value={value} onValueChange={change}
      options={[{ value: 'none', label: 'No project role' }, ...roles.filter(r => !r.is_system_role).map(r => ({ value: String(r.id), label: r.name }))]} />
    {role ? <div className="flex flex-wrap gap-2">{role.permissions.map(p => <PermissionBadge key={p} permission={p} />)}</div>
      : <p className="text-sm text-muted-foreground">No project permissions. Survey roles can still grant access to individual surveys.</p>}
  </>
}

export function MemberActions({ projectId, member, roles, canManageRoles }: Props & { member: ProjectMemberOut }) {
  const user = useCurrentUser()
  const update = useUpdateProjectMember(projectId)
  const remove = useDeleteProjectMember(projectId)
  const [dialog, setDialog] = useState<'edit' | 'remove' | null>(null)
  const [role, setRole] = useState('none')
  const [status, setStatus] = useState(member.status)
  if (member.is_owner || !user || member.user_id === user.user.id) return null
  const busy = update.isPending || remove.isPending
  const roleId = role === 'none' ? null : Number(role)
  function submit() {
    const onSuccess = () => setDialog(null)
    if (dialog === 'remove') remove.mutate(member.id, { onSuccess })
    else update.mutate({ membershipId: member.id, body: {
      ...(roleId !== member.role_id && canManageRoles ? { role_id: roleId } : {}),
      ...(status !== member.status ? { status } : {}),
    } }, { onSuccess })
  }
  return <>
    <Button size="sm" variant="secondary" onClick={() => {
      update.reset()
      remove.reset()
      setRole(String(member.role_id ?? 'none'))
      setStatus(member.status)
      setDialog('edit')
    }}>Edit member</Button>
    <Modal open={dialog !== null} title={dialog === 'remove' ? 'Remove member?' : 'Edit member'} onClose={() => setDialog(null)}
      footer={<>
        <Button variant="secondary" onClick={() => setDialog(null)}>Cancel</Button>
        {dialog === 'remove' ? <Button variant="destructive" disabled={busy} onClick={submit}>Remove</Button>
          : <Button variant="primary" disabled={busy || (status === member.status && roleId === member.role_id)} onClick={submit}>Save changes</Button>}
      </>}>
      <p className="break-all">{member.email}</p>
      {dialog === 'remove' ? <p>Remove this member and all their survey assignments from this project?</p> : <>
        {canManageRoles && <RolePicker roles={roles} value={role} change={setRole} />}
        <Select label="Membership" value={status} options={[{ value: 'active', label: 'Active' }, { value: 'suspended', label: 'Suspended' }]}
          onValueChange={v => setStatus(v === 'active' ? 'active' : 'suspended')} />
        <Button variant="ghost" className="self-start text-destructive" onClick={() => setDialog('remove')}>Remove from project</Button>
      </>}
      {(remove.isError || update.isError) && <p role="alert">Could not update this member. Please try again.</p>}
    </Modal>
  </>
}

export function Invitations({ projectId, roles, canManageRoles }: Props) {
  const pending = useProjectInvitations(projectId)
  const send = useSendInvitation(projectId)
  const revoke = useRevokeInvitation(projectId)
  const [dialog, setDialog] = useState<'invite' | 'pending' | null>(null)
  const [email, setEmail] = useState('')
  const [message, setMessage] = useState('')
  const [role, setRole] = useState('none')
  const [sent, setSent] = useState('')
  const [confirm, setConfirm] = useState<number | null>(null)
  function invite() {
    send.mutate({ email: email.trim(), message: message.trim() || null, role_id: role === 'none' ? null : Number(role) }, {
      onSuccess: () => {
        setSent(email.trim())
        setEmail('')
        setMessage('')
        setRole('none')
        setDialog(null)
      },
    })
  }
  return <div className="flex flex-wrap gap-2">
    {sent && <Toast variant="success" onClose={() => setSent('')}>Invitation sent to {sent}.</Toast>}
    <Button size="sm" variant="secondary" onClick={() => { setConfirm(null); setDialog('pending') }}>Pending invitations {pending.data?.length}</Button>
    <Button size="sm" variant="primary" icon="plus" onClick={() => { send.reset(); setDialog('invite') }}>Invite member</Button>
    <Modal open={dialog === 'invite'} title="Invite member" onClose={() => setDialog(null)} footer={<>
      <Button variant="secondary" onClick={() => setDialog(null)}>Cancel</Button>
      <Button variant="primary" disabled={!email.trim() || send.isPending} onClick={invite}>Send invite</Button>
    </>}>
      <Input label="Email address" type="email" value={email} onChange={e => setEmail(e.target.value)} maxLength={254} />
      {canManageRoles ? <RolePicker roles={roles} value={role} change={setRole} /> : <p>Invitations will have no project role. Role management permission is required to browse roles.</p>}
      <LargeInput label="Message (optional)" value={message} onChange={e => setMessage(e.target.value)} maxText={500} showCount autoGrow rows={3} />
      {send.isError && <p role="alert">Could not send this invitation. Check the address and try again.</p>}
    </Modal>
    <Modal open={dialog === 'pending'} title="Pending invitations" onClose={() => setDialog(null)}>
      {pending.isError && <p role="alert">Could not load invitations.</p>}
      {pending.data?.length === 0 && <p>No pending invitations.</p>}
      {pending.data?.map(item => <div key={item.id} className="flex flex-wrap items-center justify-between gap-2">
        <span className="break-all">{item.email}</span>
        {confirm === item.id ? <div className="flex gap-2">
          <Button size="sm" onClick={() => setConfirm(null)}>Cancel</Button>
          <Button size="sm" variant="destructive" disabled={revoke.isPending} onClick={() => revoke.mutate(item.id)}>Confirm revoke</Button>
        </div> : <Button size="sm" variant="secondary" onClick={() => setConfirm(item.id)}>Revoke</Button>}
      </div>)}
      {revoke.isError && <p role="alert">Could not revoke this invitation.</p>}
    </Modal>
  </div>
}
