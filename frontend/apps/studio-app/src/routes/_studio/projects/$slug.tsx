import { createFileRoute, Outlet, Link, useRouterState } from '@tanstack/react-router'
import { useEffect } from 'react'
import { setActiveProjectSlug } from '@/lib/storage'
import { useProject } from '@/api/hooks/projects'
import { Spinner, Card } from '@flowform/ui'
import { Breadcrumb } from '@/components/Breadcrumb'
import { useRenderDebug } from '@/debug/useRenderDebug'

function ProjectLayout() {
  useRenderDebug('ProjectLayout')
  const { slug } = Route.useParams()
  const { data: project, isPending, isError, error } = useProject(slug ?? null)
  const pathname = useRouterState({ select: (s) => s.location.pathname })

  useEffect(() => {
    setActiveProjectSlug(slug)
  }, [slug])

  // When inside a specific survey, the survey layout takes over — just pass through.
  const isInsideSurvey = /^\/projects\/[^/]+\/surveys\/[^/]+/.test(pathname)
  if (isInsideSurvey) return <Outlet />

  if (isPending) {
    return (
      <div className="flex min-h-[calc(100vh-56px)] items-center justify-center">
        <Spinner size={28} />
      </div>
    )
  }

  if (isError) {
    return (
      <main className="mx-auto max-w-4xl px-6 py-12">
        <Card tone="muted">
          <p className="text-sm text-destructive">{error.message}</p>
        </Card>
      </main>
    )
  }

  if (!project) {
    return <ProjectNotFound />
  }

  return (
    <main className="page-main">
      <Breadcrumb segments={[
        { label: 'Projects', to: '/projects' },
        { label: project.name, current: true },
      ]} />
      <div className="workspace-heading">
        <h2>{project.name}</h2>
      </div>

      <div className="mt-6">
        <Outlet />
      </div>
    </main>
  )
}

function ProjectNotFound() {
  useRenderDebug('ProjectNotFound')
  return (
    <main className="mx-auto max-w-4xl px-6 py-12">
      <p className="text-sm text-muted-foreground">Page not found.</p>
      <Link to="/projects" className="mt-3 block text-sm text-foreground underline">
        Back to projects
      </Link>
    </main>
  )
}

export const Route = createFileRoute('/_studio/projects/$slug')({
  component: ProjectLayout,
  notFoundComponent: ProjectNotFound,
})
