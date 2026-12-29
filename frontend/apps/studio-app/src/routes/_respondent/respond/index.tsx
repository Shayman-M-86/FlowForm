import { createFileRoute } from '@tanstack/react-router'
import { RespondPage } from '@/pages/RespondPage'

export const Route = createFileRoute('/_respondent/respond/')({
  component: Invitation,
})

function Invitation() {
  const invitation = new URLSearchParams(window.location.hash.slice(1)).get('invitation')
  return invitation ? <RespondPage token={invitation} /> : <p role="alert">This survey invitation is incomplete.</p>
}
