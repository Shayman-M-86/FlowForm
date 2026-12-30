"""Current application with only the external KMS boundary substituted."""

import asyncio
import json
import logging
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import app.core.app as composition
import msgspec
from app.capabilities.encryption.recovery import ResponseRecovery
from app.capabilities.encryption.survey_keys import SurveyKeys
from app.capabilities.survey_invitations.tokens import SurveyInvitations
from app.capabilities.survey_invitations.welcome import SurveyIntro
from app.features.surveys.services.compilation import compile_claim
from app.features.surveys.services.links import link_url
from app.models.orm import (
    EncryptedResponse,
    Project,
    ResponseStore,
    SubmissionSession,
    Survey,
    SurveyKeyVersion,
    SurveyLink,
    SurveyVersion,
)
from app.models.schema.shared_models import SubmissionSnapshot
from app.models.schema.survey_document import SurveyContent
from app.models.schema.types import SurveyKeyVersionId
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from .monitoring import MeasuredDatabase, instrument
from .support import LocalKMS, settings, survey_data

FIELDS = int(os.environ["FLOWFORM_PERF_FIELDS"])
SURVEY = os.environ["FLOWFORM_PERF_SURVEY"]
RUNTIME = json.loads(Path("/results/runtime.json").read_text())
CORE = "postgresql+asyncpg://postgres:benchmark@db/new_core"
RESPONSE = "postgresql+asyncpg://postgres:benchmark@db/new_response"


def base_app():
    composition.KMS = lambda *_: LocalKMS(RUNTIME["root"])
    composition.NativeDatabase = MeasuredDatabase
    logging.getLogger("uvicorn.access").disabled = True
    return composition.create_app(settings(RUNTIME, CORE, RESPONSE, "flowform-perf"))


async def seed():
    engine = create_async_engine(CORE)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session, session.begin():
        project = Project(name="Comparison", slug="comparison")
        session.add(project)
        await session.flush()
        store = ResponseStore(project_id=project.id, name="Comparison", store_type="platform_postgres", connection_reference={"bind_key": "response"})
        session.add(store)
        await session.flush()
        survey = Survey(project_id=project.id, title="Comparison survey", visibility="link_only", default_response_store_id=store.id)
        session.add(survey)
        await session.flush()
        raw, answers = survey_data(FIELDS, SURVEY)
        content = SurveyContent.model_validate(raw)
        version = SurveyVersion(
            survey_id=survey.id,
            version_number=1,
            status="published",
            published_at=datetime.now(UTC),
            content=content,
            answer_definitions=compile_claim(content),
        )
        session.add(version)
        key = await SurveyKeys(LocalKMS(RUNTIME["root"]), "comparison", "benchmark-encryption", "benchmark-linkage").create(
            survey.id, SurveyKeyVersionId(1)
        )
        session.add(SurveyKeyVersion(**msgspec.structs.asdict(key)))
        await session.flush()
        survey.published_version_id = version.id
        link = SurveyLink(project_id=project.id, survey_id=survey.id, name="Comparison", assignment_source="manual")
        session.add(link)
        await session.flush()
        url = link_url(
            link, "https://benchmark.invalid/respond", SurveyIntro("Comparison survey", None), SurveyInvitations(SecretStr(RUNTIME["secret"]))
        )
        invitation = parse_qs(urlsplit(url).fragment)["invitation"][0]
        Path("/results/new-seed.json").write_text(json.dumps({"invitation": invitation, "answers": answers}))
    await engine.dispose()


async def verify():
    core, response = create_async_engine(CORE), create_async_engine(RESPONSE)
    recovery = ResponseRecovery(SurveyKeys(LocalKMS(RUNTIME["root"]), "comparison", "benchmark-encryption", "benchmark-linkage"), "response")
    async with async_sessionmaker(core)() as cs, async_sessionmaker(response)() as rs:
        records = (await cs.scalars(select(SubmissionSession).order_by(SubmissionSession.started_at.desc()).limit(1000))).all()
        checked = False
        for record in records:
            key = await cs.get(SurveyKeyVersion, (record.survey_id, record.key_version))
            if key is None:
                raise RuntimeError("Stored session references a missing encryption key")
            locator = await recovery.locator(record, key)
            row = await rs.scalar(select(EncryptedResponse).where(EncryptedResponse.response_locator == locator))
            if row is None:
                continue
            snapshot = await recovery.decrypt(record, key, row, locator)
            if len(snapshot.answers) != FIELDS:
                continue
            if snapshot != msgspec.convert({"answers": survey_data(FIELDS, SURVEY)[1]}, SubmissionSnapshot):
                raise RuntimeError("Decrypted answers differ from the seeded values")
            if b"A" * 64 in row.encrypted_payload:
                raise RuntimeError("Plaintext appears in stored ciphertext")
            checked = True
            break
        if not checked:
            raise RuntimeError("No complete persisted snapshot recovered")
        result = {
            "decrypted_answers_verified": FIELDS,
            "plaintext_absent_from_ciphertext": True,
            "sessions": await cs.scalar(select(func.count()).select_from(SubmissionSession)),
            "encrypted_responses": await rs.scalar(select(func.count()).select_from(EncryptedResponse)),
        }
        Path("/results/new-verification.json").write_text(json.dumps(result, indent=2))
        print(json.dumps(result))
    await core.dispose()
    await response.dispose()


def create_app():
    return instrument(base_app())


if __name__ == "__main__":
    asyncio.run(verify() if sys.argv[1:] == ["verify"] else seed())
