---
title: "FlowCheck violation examples"
aliases: ["FlowCheck violation examples"]
document_type: reference
status: draft
authority: working
verified_evidence_digest: null
last_edited: 2026-12-30
tags: [backend]
related_code: []
change_triggers: []
related_docs: ["Engineering ideas"]
---

# FlowCheck violation examples

> Historical design notes. Use the [FlowCheck guide](../../../tools/flowcheck/README.md) for supported rules, providers and commands.

I would create small, controlled code fixtures containing both incorrect and correct implementations. The analyser should detect the incorrect implementation without raising the same diagnostic on the correct one.

These are illustrative FlowForm scenarios, rather than actual code extracted from the repository.

## **1. Redundant validation**

**R5 — Incorrect management of guarantees**

Incorrect:

```
class Submission(BaseModel):    survey_id: UUID    answer: strasync def submit(data: Submission):    if data.survey_id is None:        raise ValueError("Missing survey ID")    if not isinstance(data.answer, str):        raise TypeError("Invalid answer")    await save(data)
```

Correct:

```
async def submit(data: Submission):    await save(data)
```

**Expected diagnostic:** Redundant validation of an already validated model, assuming normal validated construction.

## **2. Repeated permission verification**

**R5, R6 — Incorrect guarantees and redundant operations**

Incorrect:

```
async def get_survey(grant: VerifiedSurveyReadGrant):    permissions = await get_permissions(grant.user_id)    if "survey:read" not in permissions:        raise ForbiddenError()    return await fetch_survey(grant.survey_id)
```

Correct:

```
async def get_survey(grant: VerifiedSurveyReadGrant):    return await fetch_survey(grant.survey_id)
```

**Expected diagnostic:** Potentially redundant permission lookup.

**Established contract:** The guard has already verified authorization for this specific action and resource, and the grant satisfies the application's freshness requirements.

## **3. Excessive abstraction and delegation**

**R1 — Excessive abstraction**

Incorrect:

```
async def create_survey(data):    return await process_creation(data)async def process_creation(data):    return await execute_creation(data)async def execute_creation(data):    return await repository.insert(data)
```

Correct:

```
async def create_survey(data):    return await repository.insert(data)
```

**Expected diagnostic:** Unnecessary pass-through functions and excessive delegation depth.

## **4. Incorrect dependency lifecycle**

**R2 — Incorrect dependency management**

Incorrect:

```
async def submit(data, settings):    return await encrypt_answer(data, settings)async def encrypt_answer(data, settings):    service = EncryptionService(settings)    return await service.encrypt(data)
```

Correct:

```
async def submit(data, encryption: EncryptionService):    return await encryption.encrypt(data)
```

**Expected diagnostic:** Dependency construction inside a business operation and unnecessary configuration propagation.

**Established contract:** The encryption service is designed to be constructed and managed through application dependency injection.

## **5. Repeated database retrieval**

**R6 — Redundant operations**

Incorrect:

```
async def update_survey(survey_id, data):    survey = await repository.get(survey_id)    if survey is None:        raise NotFoundError()    existing = await repository.get(survey_id)    existing.title = data.title
```

Correct:

```
async def update_survey(survey_id, data):    survey = await repository.get(survey_id)    if survey is None:        raise NotFoundError()    survey.title = data.title
```

**Expected diagnostic:** Repeated retrieval of equivalent information where the existing result remains valid.

## **6. Unnecessary data transformations**

**R7 — Unnecessary data manipulation**

Incorrect:

```
def serialize(survey: Survey) -> SurveyDTO:    data = {        "id": survey.id,        "title": survey.title,    }    model = SurveySchema.model_validate(data)    return SurveyDTO(**model.model_dump())
```

Correct:

```
def serialize(survey: Survey) -> SurveyDTO:    return SurveyDTO(        id=survey.id,        title=survey.title,    )
```

**Expected diagnostic:** Potentially unnecessary intermediate data structures and model conversions, assuming the intermediate schema adds no required validation or transformation.

## **7. Hidden database operations**

**R4 — Hidden business operations**

Incorrect:

```
async def normalize_answer(answer):    survey = await repository.get(answer.survey_id)    return answer.value.strip()async def submit(answer):    value = await normalize_answer(answer)    await repository.save(value)
```

Correct:

```
async def submit(answer):    value = answer.value.strip()    await repository.save(value)
```

**Expected diagnostic:** Unexpected database operation within a normalization function, with an unused query result.

## **8. Incorrect responsibility placement**

**R3 — Incorrect responsibility placement**

Incorrect:

```
# features/surveys/service.pyasync def delete_survey(user_id, survey_id):    await verify_permissions(        user_id, survey_id, "delete"    )    await repository.delete(survey_id)
```

Correct:

```
# api/guards/permissions.pyasync def delete_guard(user_id, survey_id):    await verify_permissions(        user_id, survey_id, "delete"    )
```

```
# features/surveys/service.pyasync def delete_survey(survey_id):    await repository.delete(survey_id)
```

**Expected diagnostic:** Authorization performed outside the designated authorization boundary.

The correct fixture must also demonstrate that the guard is attached to the protected route and cannot be bypassed through another entry point.

## **9. Unnecessary exception handling**

**R8 — Unnecessary implementation**

Incorrect:

```
async def save(data):    try:        return await repository.insert(data)    except Exception:        raise
```

Correct:

```
async def save(data):    return await repository.insert(data)
```

**Expected diagnostic:** Exception handling that provides no additional behaviour.

## **10. Inefficient operation sequencing**

**R9 — Inefficient execution design**

Incorrect:

```
async def get_survey_details(survey_id):    survey = await repository.get(survey_id)    questions = await repository.get_questions(survey_id)    settings = await repository.get_settings(survey_id)    return survey, questions, settings
```

Potential improvement:

```
async def get_survey_details(survey_id):    return await repository.get_complete_survey(survey_id)
```

**Expected diagnostic:** Potential opportunity for database query consolidation.

The analyser should flag this for investigation rather than assume that a combined query is always more efficient.

## **Required test configurations**

I would require the implementing agent to test four configurations for every supported rule.

| Configuration                                | Expected result     |
| -------------------------------------------- | ------------------- |
| Deliberately incorrect implementation        | Diagnostic raised   |
| Corrected implementation                     | Diagnostic absent   |
| Similar but legitimately necessary operation | No false positive   |
| Violation introduced through a Git change    | Regression detected |

The third configuration is particularly important. **The analyser must demonstrate that it understands when complexity is justified, not merely that it can detect complexity.**