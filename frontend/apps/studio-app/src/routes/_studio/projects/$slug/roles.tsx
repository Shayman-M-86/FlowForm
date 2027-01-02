import { createFileRoute, redirect } from '@tanstack/react-router'

export const Route = createFileRoute('/_studio/projects/$slug/roles')({
  beforeLoad: ({ params }) => {
    throw redirect({ to: '/projects/$slug/members', params, search: { view: 'roles', selected: undefined }, replace: true })
  },
})
