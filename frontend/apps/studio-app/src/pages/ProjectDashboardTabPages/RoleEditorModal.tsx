import { Button, Input, LargeInput, Modal, Tooltip } from '@flowform/ui'
import { PERMISSION_LABEL, PERMISSION_TOOLTIP, type PermissionGroup, type PermissionKey } from './roleDefinitions'
import { useRenderDebug } from '@/debug/useRenderDebug'

export type RoleEditorState = {
  name: string
  description: string
  permissions: Set<PermissionKey>
}

interface RoleEditorModalProps {
  scope: string
  error: string
  role: RoleEditorState | null
  onClose: () => void
  onChange: (role: RoleEditorState) => void
  onSave: () => void | Promise<void>
  onDelete?: () => void
  isNew?: boolean
  permissionGroups: PermissionGroup[]
  isSaving?: boolean
  isDeleting?: boolean
}

export function RoleEditorModal({
  scope,
  error,
  role,
  onClose,
  onChange,
  onSave,
  onDelete,
  isNew = false,
  permissionGroups,
  isSaving = false,
  isDeleting = false,
}: RoleEditorModalProps) {
  useRenderDebug('RoleEditorModal', { role, onClose, onChange, onSave, onDelete, isNew, permissionGroups, isSaving, isDeleting })
  const togglePermission = (permission: PermissionKey) => {
    if (!role) return
    const permissions = new Set(role.permissions)
    if (permissions.has(permission)) permissions.delete(permission)
    else permissions.add(permission)
    onChange({ ...role, permissions })
  }

  return (
    <Modal
      open={Boolean(role)}
      onClose={onClose}
      title={`${isNew ? "New" : "Edit"} ${scope} role`}
      width={760}
      footer={(
        <>
          <Button variant="secondary" onClick={onClose} className="mr-auto">Cancel</Button>
          {!isNew && onDelete && (
            <Button variant="danger" onClick={onDelete} disabled={isDeleting || isSaving}>Delete</Button>
          )}
          <Button
            variant="primary"
            onClick={onSave}
            disabled={isSaving || isDeleting || !role?.name.trim() || (role?.permissions.size ?? 0) === 0}
          >
            Save
          </Button>
        </>
      )}
    >
      {role && (
        <div className="grid gap-5">
          {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
          <Input label="Role name" value={role.name} onChange={event => onChange({ ...role, name: event.target.value })} />
          <LargeInput label="Description" rows={3} value={role.description}
            onChange={event => onChange({ ...role, description: event.target.value })} />
          <div className={scope === 'survey' ? 'grid gap-4 sm:grid-cols-2' : 'grid gap-4 sm:grid-cols-3'}>
            {permissionGroups.map((group) => (
              <section key={group.label} className="rounded-xl border border-border p-4">
                <p className="mb-3 text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                  {group.label}
                </p>
                <div className="flex flex-col gap-2">
                  {group.permissions.map((permission) => {
                    const checked = role.permissions.has(permission)
                    return (
                      <label
                        key={permission}
                        className={`flex cursor-pointer items-center gap-2 text-xs ${checked ? 'text-foreground' : 'text-muted-foreground'}`}
                      >
                        <input
                          type="checkbox"
                          className="size-3.5 cursor-pointer rounded border-border accent-primary"
                          checked={checked}
                          onChange={() => togglePermission(permission)}
                        />
                        <Tooltip title={PERMISSION_TOOLTIP[permission]} size="sm">
                          <span>{PERMISSION_LABEL[permission]}</span>
                        </Tooltip>
                      </label>
                    )
                  })}
                </div>
              </section>
            ))}
          </div>
        </div>
      )}
    </Modal>
  )
}
