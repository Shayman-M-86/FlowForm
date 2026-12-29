---
title: Projects and access
aliases: ["Projects and access"]
document_type: domain
status: draft
authority: canonical
verified_evidence_digest: null
last_edited: 2026-12-29
tags: [backend, security]
related_code:
  - "../../../backend/app/features/projects/services/projects.py"
  - "../../../backend/app/features/projects/services/members.py"
  - "../../../backend/app/features/projects/services/roles.py"
  - "../../../backend/app/models/orm/project.py"
  - "../../../backend/app/models/schema/permissions.py"
change_triggers:
  - "../../../backend/app/api/guards/permissions/"
related_docs:
  - "Backend knowledge"
  - "Identity and authentication"
  - "Surveys and versioning"
  - "Security model"
---

# Projects and access

The API identifies a user by the signed FlowForm UUID claim. A user can create a project without a prior membership. Creation grants the owner access and uses the permission catalogue seeded at local startup. Project membership, project roles and survey-specific role assignments determine effective permissions. Studio reads the two scoped `my-permissions` routes. The server checks each protected operation independently and can issue a short-lived `FlowForm-Permission-Token` scoped to the caller and resource. A rejected request invalidates the affected client permission queries.

## Related documents

- [[backend-index|Backend knowledge]]
- [[surveys-and-versioning|Surveys and versioning]]
- [[links-and-subjects|Links and subjects]]
