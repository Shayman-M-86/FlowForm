---
title: Respondent access and continuity
aliases: ["Respondent access and continuity"]
document_type: domain
status: draft
authority: canonical
verified_evidence_digest: null
last_edited: 2026-12-30
tags: [backend, security]
related_code:
  - "../../../backend/app/features/respondent/services/resolution.py"
  - "../../../backend/app/features/respondent/services/identity.py"
  - "../../../backend/app/features/surveys/services/surveys.py"
  - "../../../backend/app/features/surveys/services/links.py"
  - "../../../backend/app/models/orm/project_subject.py"
  - "../../../backend/app/models/orm/survey_link.py"
  - "../../../backend/tests/test_respondents_postgres.py"
  - "../../../frontend/apps/studio-app/src/lib/surveyAccessDesign.ts"
  - "../../../frontend/apps/studio-app/src/pages/RespondPage.tsx"
  - "../../../frontend/apps/studio-app/src/pages/SurveyWorkspaceTabPages/SurveyAccessTab.tsx"
change_triggers:
  - "../../../backend/app/features/respondent/services/"
related_docs:
  - "Product knowledge"
  - "Links and subjects"
  - "Submissions"
  - "Identity and authentication"
---

# Respondent access and continuity

General surveys resolve by slug. Invitation links resolve using the invitation in the URL fragment. A link can require sign-in independently of its assignment to a project subject. Association is an explicit user action. Public or anonymous entry ignores incidental account login. Each start is independent. An assigned link becomes consumed on successful completion, and the count on a link measures completions.

The filler keeps its submission and completion credentials in memory. Each save sends the visible answer snapshot, with choice values translated to the published version's numeric keys. The server acknowledges a decimal revision. Submit waits for that revision before completing. A reload starts a fresh attempt. Hidden fields do not block required-field checks.

## Related documents

- [Implementation details](../backend/implementation/survey-access-and-identity.md)

- [[product-index|Product knowledge]]
- [[links-and-subjects|Links and subjects]]
- [[submissions|Submissions]]
- [[identity-and-authentication|Identity and authentication]]
