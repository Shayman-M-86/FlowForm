"""Core-database queries for respondent links, account binding and recognition."""

from sqlalchemy import Row, case, func, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models.orm import Project, ProjectSubject, ProjectSubjectToken, Survey, SurveyLink, SurveyVersion
from app.models.schema.types import ProjectId, SubjectId, SurveyLinkToken, Timestamp, UserId


async def get_resolution(session: AsyncSession, token: SurveyLinkToken) -> Row | None:
    canonical = aliased(ProjectSubject)
    statement = (
        select(SurveyLink, Survey, SurveyVersion, func.coalesce(canonical.user_id, ProjectSubject.user_id).label("assigned_user_id"))
        .join(Survey, (Survey.project_id == SurveyLink.project_id) & (Survey.id == SurveyLink.survey_id))
        .outerjoin(SurveyVersion, (SurveyVersion.survey_id == Survey.id) & (SurveyVersion.id == Survey.published_version_id))
        .outerjoin(ProjectSubject, (ProjectSubject.project_id == SurveyLink.project_id) & (ProjectSubject.id == SurveyLink.assigned_subject_id))
        .outerjoin(canonical, (canonical.project_id == ProjectSubject.project_id) & (canonical.id == ProjectSubject.canonical_subject_id))
        .where(SurveyLink.token == token)
    )
    return (await session.execute(statement)).one_or_none()


async def lock_link(session: AsyncSession, token: SurveyLinkToken) -> SurveyLink | None:
    """Keep the link stable and serialize account/recognition merges in its project."""
    return await session.scalar(
        select(SurveyLink)
        .join(Project, Project.id == SurveyLink.project_id)
        .where(SurveyLink.token == token)
        .with_for_update(of=(Project, SurveyLink))
    )


async def get_assigned_subjects(
    session: AsyncSession, project_id: ProjectId, subject_id: SubjectId | None
) -> tuple[ProjectSubject, ProjectSubject] | None:
    """Lock the assignment and its canonical subject in one read.

    An unmerged assignment joins itself. Both sides stay project-scoped; the
    inner join also makes both rows lockable on PostgreSQL.
    """
    assigned = aliased(ProjectSubject, name="assigned")
    canonical = aliased(ProjectSubject, name="canonical")
    row = (
        await session.execute(
            select(assigned, canonical)
            .join(
                canonical, (canonical.project_id == assigned.project_id) & (canonical.id == func.coalesce(assigned.canonical_subject_id, assigned.id))
            )
            .where(assigned.project_id == project_id, assigned.id == subject_id)
            .with_for_update(of=(assigned, canonical))
        )
    ).one_or_none()
    return (row.assigned, row.canonical) if row is not None else None


async def get_user_subject(session: AsyncSession, user_id: UserId, project_id: ProjectId) -> ProjectSubject | None:
    return await session.scalar(
        select(ProjectSubject).where(ProjectSubject.project_id == project_id, ProjectSubject.user_id == user_id).with_for_update()
    )


async def attach_account(session: AsyncSession, user_id: UserId, subject_id: SubjectId) -> None:
    await session.execute(update(ProjectSubject).where(ProjectSubject.id == subject_id).values(user_id=user_id))


async def merge_subject(session: AsyncSession, project_id: ProjectId, source_id: SubjectId, target_id: SubjectId) -> None:
    """Preserve histories through aliases, flattening existing aliases to one hop.
    Release the source's account before it is attached to the winning subject."""
    await session.execute(
        update(ProjectSubject)
        .where(ProjectSubject.project_id == project_id, or_(ProjectSubject.id == source_id, ProjectSubject.canonical_subject_id == source_id))
        .values(canonical_subject_id=target_id, user_id=case((ProjectSubject.id == source_id, None), else_=ProjectSubject.user_id))
    )


async def get_recognition(session: AsyncSession, project_id: ProjectId, token_hash: str) -> Row | None:
    subject = aliased(ProjectSubject, name="subject")
    canonical = aliased(ProjectSubject, name="canonical")
    statement = (
        select(ProjectSubjectToken, subject, canonical)
        .join(subject, subject.id == ProjectSubjectToken.project_subject_id)
        .outerjoin(canonical, (canonical.project_id == subject.project_id) & (canonical.id == subject.canonical_subject_id))
        .where(
            subject.project_id == project_id,
            ProjectSubjectToken.token_hash == token_hash,
            ProjectSubjectToken.revoked_at.is_(None),
            ProjectSubjectToken.expires_at > func.now(),
        )
        .with_for_update(of=(ProjectSubjectToken, subject))
    )
    return (await session.execute(statement)).one_or_none()


async def revoke_recognition(session: AsyncSession, token_hash: str) -> None:
    await session.execute(update(ProjectSubjectToken).where(ProjectSubjectToken.token_hash == token_hash).values(revoked_at=func.now()))


async def insert_recognition(session: AsyncSession, subject_id: SubjectId, token_hash: str, expires_at: Timestamp) -> None:
    await session.execute(insert(ProjectSubjectToken).values(project_subject_id=subject_id, token_hash=token_hash, expires_at=expires_at))
