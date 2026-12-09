"""Composition root and CLI for the submission-retention worker."""

import argparse
import asyncio
from contextlib import AsyncExitStack
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.capabilities.encryption.recovery import ResponseRecovery
from app.capabilities.encryption.survey_keys import SurveyKeys
from app.capabilities.encryption.tokens import CLOCK_SKEW
from app.core.settings import Aws, Databases, EnvironmentSettings, Submission
from app.integrations.kms import KMS
from app.workers.submission_cleanup import IN_FLIGHT_GRACE_SECONDS, cleanup_batch


class CleanupFlowForm(BaseModel):
    aws: Aws = Aws()
    submission: Submission = Submission()


class CleanupSettings(EnvironmentSettings):
    """The worker does not load signing secrets or Auth0 credentials."""

    flowform: CleanupFlowForm = CleanupFlowForm()
    database: Databases


async def run(retention_days: int, batch_size: int) -> int:
    settings = CleanupSettings()
    kms = KMS(settings.flowform.aws.region, enabled=True)
    recovery = ResponseRecovery(
        SurveyKeys(kms, settings.flowform.submission.environment, None, None),
        settings.flowform.submission.store_namespace,
    )
    cutoff = datetime.now(UTC) - timedelta(days=retention_days, seconds=CLOCK_SKEW + IN_FLIGHT_GRACE_SECONDS)
    total = 0
    async with AsyncExitStack() as resources:
        core_engine = create_async_engine(str(settings.database.core.url.get_secret_value()), hide_parameters=True)
        resources.push_async_callback(core_engine.dispose)
        response_engine = create_async_engine(str(settings.database.response.url.get_secret_value()), hide_parameters=True)
        resources.push_async_callback(response_engine.dispose)
        core_sessions = async_sessionmaker(core_engine, expire_on_commit=False)
        response_sessions = async_sessionmaker(response_engine, expire_on_commit=False)
        await resources.enter_async_context(kms.connected())
        core = await resources.enter_async_context(core_sessions())
        response = await resources.enter_async_context(response_sessions())
        count = await cleanup_batch(core, response, recovery, cutoff, batch_size)
        while count:
            total += count
            count = await cleanup_batch(core, response, recovery, cutoff, batch_size)
    return total


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retention-days", type=int, required=True)
    parser.add_argument("--batch-size", type=int, default=25)
    args = parser.parse_args()
    if args.retention_days < 0 or not 1 <= args.batch_size <= 100:
        parser.error("retention must be nonnegative and batch size must be 1..100")
    print(f"Deleted {asyncio.run(run(args.retention_days, args.batch_size))} expired submission sessions.")


if __name__ == "__main__":
    main()
