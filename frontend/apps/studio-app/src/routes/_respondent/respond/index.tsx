import { createFileRoute, useLocation } from '@tanstack/react-router'
import { RespondPage } from '@/pages/RespondPage'

export const Route = createFileRoute('/_respondent/respond/')({
  component: Invitation,
})

function Invitation() {
  const code = useLocation({ select: location => location.hash })
  return code ? <RespondPage key={code} code={code} /> : <p role="alert">This survey invitation is incomplete.</p>
}
