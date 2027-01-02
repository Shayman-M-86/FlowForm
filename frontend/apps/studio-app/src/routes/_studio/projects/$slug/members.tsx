import { createFileRoute } from '@tanstack/react-router'
import { TeamTab } from '@/pages/ProjectDashboardTabPages/TeamTab'
import { useProject } from '@/api/hooks/projects'
import { ProjectPermissionGate } from '@/components/ProjectPermissionGate'

function TeamRoute() {
  const { slug } = Route.useParams()
  const { data: project } = useProject(slug)
  return (
    <ProjectPermissionGate anyOf={['project:manage_members', 'project:manage_roles']}>
      {project && <TeamTab key={project.id} projectId={project.id} />}
    </ProjectPermissionGate>
  )
}

export const Route = createFileRoute('/_studio/projects/$slug/members')({
  validateSearch: (search: Record<string, unknown>) => ({
    view: search.view === 'roles' || search.view === 'surveys' ? search.view : 'members' as const,
    selected: search.selected == null ? undefined : String(search.selected),
  }),
  component: TeamRoute,
})
