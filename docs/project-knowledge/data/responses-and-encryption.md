---
title: Responses and encryption
aliases: ["Responses and encryption"]
document_type: domain
status: draft
authority: canonical
verified_evidence_digest: null
last_edited: 2026-12-29
tags: [security]
related_code:
  - "../../../backend/app/integrations/key_cache.py"
  - "../../../backend/app/models/orm/encrypted_response.py"
  - "../../../backend/app/models/orm/submission_session.py"
  - "../../../backend/app/features/respondent/services/resolution.py"
  - "../../../backend/app/database/config.py"
  - "../../../infra/database/init/schema/flowform_response_db_schema_v4.sql"
change_triggers:
  - "../../../backend/app/capabilities/encryption/"
  - "../../../backend/app/features/"
related_docs:
  - "Data knowledge"
  - "Respondent access and continuity"
  - "Submissions"
  - "Security model"
  - "Trust boundaries"
---

# Responses and encryption

The core database records survey versions, submission sessions and response-store references. A separate response database stores encrypted answer snapshots by locator and revision. Publishing wraps two independent survey private keys using the configured encryption and linkage KMS keys. A session uses the published version's keys. The submission service validates a complete snapshot and persists a monotonic revision. The completion credential authorises the acknowledged revision. Authorised result requests recover answers from that stored snapshot.

## Related documents

- [[data-index|Data knowledge]]
- [[respondent-access-and-continuity|Respondent access and continuity]]
- [[submissions|Submissions]]
- [[security-model|Security model]]
- [[trust-boundaries|Trust boundaries]]
