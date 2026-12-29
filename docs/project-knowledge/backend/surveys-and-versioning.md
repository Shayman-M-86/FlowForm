---
title: Surveys and versioning
aliases: ["Surveys and versioning"]
document_type: domain
status: draft
authority: canonical
verified_evidence_digest: null
last_edited: 2026-12-29
tags: [backend]
related_code:
  - "../../../backend/app/features/surveys/services/surveys.py"
  - "../../../backend/app/features/surveys/services/versions.py"
  - "../../../backend/app/models/orm/survey.py"
  - "../../../backend/app/features/surveys/repositories/surveys.py"
  - "../../../backend/app/models/schema/types.py"
  - "../../../backend/tests/test_survey_routes.py"
related_docs:
  - "Backend knowledge"
  - "Projects and access"
  - "Builder and rules"
  - "Submissions"
---

# Surveys and versioning

Each survey belongs to one project and has a catalogue title and visibility. Create a draft from scratch or pass `copy_from` with a version number. The document contains sections, blocks and fields. Save the entire content with `expected_revision` to detect competing edits. Reload the draft on revision conflict. Publishing compiles the answer contract, prepares the survey keys and archives the previous publication. Respondents use the content of the exact version they resolved. Existing submissions retain their original version.

## Related documents

- [[backend-index|Backend knowledge]]
- [[projects-and-access|Projects and access]]
- [[submissions|Submissions]]
- [[builder-and-rules|Builder and rules]]
