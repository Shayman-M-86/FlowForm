---
title: Links and subjects
aliases: ["Links and subjects"]
document_type: domain
status: draft
authority: canonical
verified_evidence_digest: null
last_edited: 2027-01-03
tags: [backend, security]
related_code:
  - "../../../backend/app/features/surveys/services/links.py"
  - "../../../backend/app/features/subjects/service.py"
  - "../../../backend/app/models/orm/project_subject.py"
  - "../../../backend/app/models/orm/survey_link.py"
  - "../../../frontend/apps/studio-app/src/lib/surveyAccessDesign.ts"
  - "../../../frontend/apps/studio-app/src/pages/SurveyWorkspaceTabPages/SurveyAccessTab.tsx"
change_triggers:
  - "../../../backend/app/features/respondent/services/"
related_docs:
  - "Backend knowledge"
  - "Respondent access and continuity"
  - "Identity and authentication"
  - "Submissions"
  - "Security model"
---

# Links and subjects

A survey permits general access through a public slug or restricts entry to survey links. The link URL is fetched separately. Its fragment carries a 22-character code. Changing the assigned subject or sign-in requirement replaces the code and invalidates earlier URLs. Links without a configured expiry have no time limit. Assignment to a project subject and authentication are independent options. An unauthenticated link ignores incidental login. Authenticated assigned links require explicit association using the invitation and a verified account. Each start creates a separate submission. An assigned invitation is consumed by the winning completion.

## Related documents

- [[backend-index|Backend knowledge]]
- [[respondent-access-and-continuity|Respondent access and continuity]]
- [[submissions|Submissions]]
- [[identity-and-authentication|Identity and authentication]]
