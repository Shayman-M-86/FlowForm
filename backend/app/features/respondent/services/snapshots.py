"""A verifier, local validation/encryption and one conditional response write."""

import asyncio

from app.api.services import FeatureService
from app.capabilities.encryption.snapshots import encrypt_snapshot
from app.capabilities.encryption.tokens import SubmissionVerifier
from app.database.native import NativeDatabase
from app.features.respondent.errors import InvalidSnapshotError, StaleSnapshotError
from app.features.respondent.schemas import SavedSnapshotResponse, SaveSnapshotRequest
from app.helpers import require
from app.integrations.live import LiveUpdates, answer_topic
from app.models.schema.shared_models import SubmissionSnapshot
from app.models.schema.survey_document.answers import (
    Answer,
    BooleanAnswer,
    ChoiceAnswer,
    ChoiceSetAnswer,
    ClearedAnswer,
    DateAnswer,
    IntegerAnswer,
    MatchingAnswer,
    NumberAnswer,
    StringAnswer,
)
from app.models.schema.survey_document.definitions import (
    AnswerDefinition,
    BooleanDefinition,
    ChoiceDefinition,
    ChoiceSetDefinition,
    DateDefinition,
    IntegerDefinition,
    MatchingDefinition,
    NumberDefinition,
    StringDefinition,
)
from app.models.schema.types import SnapshotRevision
from app.repositories import responses


# flowcheck: ignore[FF-C-004] one case per answer type pairs each answer with its definition, so the value reaches validate() with its own type
def validate_answer(answer: Answer, definition: AnswerDefinition) -> None:
    match answer, definition:
        case ClearedAnswer(), _:
            pass
        case StringAnswer(), StringDefinition():
            definition.validate(answer.answer_value)
        case IntegerAnswer(), IntegerDefinition():
            definition.validate(answer.answer_value)
        case NumberAnswer(), NumberDefinition():
            definition.validate(answer.answer_value)
        case BooleanAnswer(), BooleanDefinition():
            definition.validate(answer.answer_value)
        case DateAnswer(), DateDefinition():
            definition.validate(answer.answer_value)
        case ChoiceAnswer(), ChoiceDefinition():
            definition.validate(answer.answer_value)
        case ChoiceSetAnswer(), ChoiceSetDefinition():
            definition.validate(answer.answer_value)
        case MatchingAnswer(), MatchingDefinition():
            definition.validate(answer.answer_value)
        case _:
            raise ValueError("Answer type does not match definition")


def validate_snapshot(snapshot: SubmissionSnapshot, definitions: tuple[AnswerDefinition, ...]) -> None:
    """Validate a replacement snapshot against trusted definitions, whose field
    keys publishing already made unique."""
    by_key = {definition.field_key: definition for definition in definitions}
    for answer in snapshot.answers:
        if (definition := by_key.pop(answer.field_key, None)) is None:
            if any(rule.field_key == answer.field_key for rule in definitions):
                raise ValueError("Duplicate answer field keys")
            raise ValueError("Unknown field key")
        validate_answer(answer, definition)


class SnapshotService(FeatureService):
    dependency_key = "snapshot_service"

    def __init__(self, verifier: SubmissionVerifier, database: NativeDatabase, live: LiveUpdates | None = None) -> None:
        self.live = live
        self.database = database
        self.verifier = verifier

    async def save(self, data: SaveSnapshotRequest) -> SavedSnapshotResponse:
        async with asyncio.timeout(30):
            protocol, namespace, public_key, locator, definitions = self.verifier.verify(data.submission_token)
            revision = SnapshotRevision(int(data.revision))
            try:
                validate_snapshot(data, definitions)
                payload = encrypt_snapshot(data, public_key, protocol, namespace, locator, revision)
            except ValueError as error:
                raise InvalidSnapshotError from error
            # PostgreSQL commits this single conditional upsert atomically.
            async with self.database.acquire(stateless=True) as conn:
                accepted = await responses.save_snapshot(conn, locator, protocol, revision, payload)
            require(accepted, StaleSnapshotError)
            if self.live:
                self.live.publish(answer_topic(locator), type="snapshot", revision=data.revision, answers=data.answers)
            return SavedSnapshotResponse(revision=data.revision)
