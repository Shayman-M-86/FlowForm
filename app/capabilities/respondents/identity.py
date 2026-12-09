"""Account and browser identity as read alongside an entry (see repository.with_identity)."""

from dataclasses import dataclass

from sqlalchemy import Row

from app.models.orm import ProjectSubject


@dataclass(frozen=True, slots=True)
class Recognition:
    """A live browser token in the entry's project, and the subject it names."""

    token_hash: str
    subject: ProjectSubject
    # The subject's canonical subject when it is an alias.
    canonical: ProjectSubject | None


@dataclass(frozen=True, slots=True)
class Identity:
    """The account and browser identity with_identity adds to an entry's read."""

    account_subject: ProjectSubject | None
    recognition: Recognition | None


def identity_of(row: Row) -> Identity:
    """The identity columns of a row read through with_identity."""
    recognition = Recognition(row.token_hash, row.subject, row.canonical) if row.token_hash is not None else None
    return Identity(row.account_subject, recognition)
