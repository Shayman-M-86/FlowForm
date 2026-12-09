"""How a link is read. Its respondent ``url`` is

    {site}/respond#invitation={jwt}&welcome={welcome}

Everything is in the fragment, which browsers do not send to the server; its
parts are described in app/capabilities/survey_invitations. The signed
invitation is the link's credential: respondent resolution reads the link by
the id it names.

A link is read without its url (``read_link``); the url is built only when
asked for (``link_url``)."""

from app.capabilities.survey_invitations.tokens import SurveyIntro, SurveyInvitations, welcome_page
from app.features.survey_links.schemas import LinkRead
from app.models.orm import SurveyLink


def link_url(link: SurveyLink, respond_url: str, intro: SurveyIntro, invitations: SurveyInvitations) -> str:
    welcome = welcome_page(intro)
    return f"{respond_url}#invitation={invitations.issue(link, welcome)}&welcome={welcome.encoded}"


def read_link(link: SurveyLink, assigned_subject_email: str | None) -> LinkRead:
    return LinkRead(
        id=link.id,
        name=link.name,
        is_active=link.is_active,
        link_type=link.link_type,
        assignment_source=link.assignment_source,
        assigned_subject_id=link.assigned_subject_id,
        assigned_subject_email=assigned_subject_email,
        expires_at=link.expires_at,
        used_at=link.used_at,
        emailed_at=link.emailed_at,
        created_at=link.created_at,
    )
