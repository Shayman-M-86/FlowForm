"""AI-generated survey drafts: a prompt in, a validated survey document out. Nothing is stored."""

import json

from openai import APIError, AsyncOpenAI
from pydantic import ValidationError

from app.api.services import FeatureService
from app.features.surveys.errors import SurveyGenerationFailedError, SurveyGenerationUnavailableError
from app.models.schema.survey_document import SurveyContent

INSTRUCTIONS = (
    "Generate a concise, neutral FlowForm survey as a JSON object using this schema. "
    "Include at least one input block and unique readable IDs. Number field keys 1, 2, 3... in document order, "
    "and number each field's option, prompt and match keys 0, 1, 2... within that field. "
    "Match each interaction with its answerSpec. Avoid sensitive personal data unless requested.\n"
    + json.dumps(SurveyContent.model_json_schema(), separators=(",", ":"))
)


class AIImportService(FeatureService):
    dependency_key = "ai_import_service"

    def __init__(self, client: AsyncOpenAI | None, model: str) -> None:
        self.client = client
        self.model = model

    async def generate(self, prompt: str) -> SurveyContent:
        if self.client is None:
            raise SurveyGenerationUnavailableError
        try:
            response = await self.client.responses.create(
                model=self.model,
                instructions=INSTRUCTIONS,
                input=prompt,
                text={"format": {"type": "json_object"}},
                max_output_tokens=4000,
                store=False,
            )
            if response.status != "completed" or not response.output_text:
                raise SurveyGenerationFailedError
            content = SurveyContent.model_validate_json(response.output_text)
            if not content.input_fields():
                raise SurveyGenerationFailedError
            return content
        except APIError, ValidationError:
            # Provider exceptions may contain prompts and generated content.
            raise SurveyGenerationFailedError from None
