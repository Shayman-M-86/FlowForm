import { Suspense, lazy } from 'react'
import { createRootRoute, Outlet, redirect } from '@tanstack/react-router'

const TanStackRouterDevtools = import.meta.env.DEV && import.meta.env.VITE_ROUTER_DEVTOOLS === 'true'
  ? lazy(() =>
      import('@tanstack/router-devtools').then((m) => ({
        default: m.TanStackRouterDevtools,
      })),
    )
  : null

export const Route = createRootRoute({
  beforeLoad: ({ location }) => {
    // Auth0 returns to the origin. An invitation stays in the URL fragment.
    const invitation = sessionStorage.getItem('ff:respondent-return')
    if (invitation && location.pathname === '/') {
      sessionStorage.removeItem('ff:respondent-return')
      throw redirect({ to: '/respond', hash: invitation })
    }
    const returnPath = sessionStorage.getItem('ff:invitation-return')
    if (returnPath && location.pathname === '/') {
      sessionStorage.removeItem('ff:invitation-return')
      throw redirect({ to: returnPath })
    }
  },
  component: () => (
    <>
      <Outlet />
      {TanStackRouterDevtools && (
        <Suspense>
          <TanStackRouterDevtools />
        </Suspense>
      )}
    </>
  ),
})
