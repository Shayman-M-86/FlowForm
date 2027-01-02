import { createFileRoute, redirect } from '@tanstack/react-router'

export const Route = createFileRoute('/_studio/projects/$slug/surveys/$surveySlug/roles')({
  beforeLoad: ({ params }) => {
    throw redirect({
      to: '/projects/$slug/members',
      params: { slug: params.slug },
      search: { view: 'surveys', selected: params.surveySlug },
      replace: true,
    })
  },
})
