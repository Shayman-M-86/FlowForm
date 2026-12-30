---
title: Engineering migrations
aliases: ["Engineering migrations"]
document_type: planning-index
status: draft
authority: working
verified_evidence_digest: null
last_edited: 2026-12-30
tags: [meta]
related_code: []
related_docs: ["Development workspace"]
---

# Engineering migrations

Engineering migrations document bounded movement from one known state or
contract to another. They hold migration design, execution notes, validation,
rollback considerations, and completion evidence while that change is active.

## Boundary

A migration is not the permanent owner of the resulting architecture or
operational workflow. It may describe temporary compatibility, sequencing, and
cutover conditions, but must not present those transitional measures as durable
Project Knowledge. General future work belongs in planning; a durable choice is
recorded in decisions.

## Lifecycle

Maintain the starting state, target state, completion criteria, and any open
risks as the work progresses. On completion, update the appropriate maintained
documentation from implementation evidence, then archive the migration record
when it no longer governs active work.

```text
known start --> transition steps --> compatibility window --> target state
     |                |                     |                    |
 evidence       validation gates       rollback boundary     completion evidence
                                                               |
                                              update maintained documentation
                                                               |
                                                        archive record
```

## Current integration direction

- [[survey-document-reconciliation-plan|Survey document reconciliation plan]]
  records the reconciliation branch as the host, FlowForm-New-API as the target
  backend, and Test-suite as the intended portable frontend. Work from
  `feature` is not being imported; branch cleanup is deferred.

## Earlier Flask V2 data definitions

These describe the earlier Flask redesign. Replacement API contracts are owned
by FlowForm-New-API; use the integration plan above for the current direction.

- [[flowform-v2-survey-document-definition|FlowForm V2 survey document definition]]
- [[flowform-v2-answer-data-definition|FlowForm V2 answer data definition]]

## Active migrations

- [[declarative-data-and-typing|Declarative data and typing migration]]

- [[staging-hybrid-cutover|Staging cutover to the Proxmox hybrid stack]]
- [[survey-document-visual-guide|Survey document visual guide]]
- [[survey-document-data-structure|Survey document data structure comparison]]
- [[survey-document-model-reference|Survey document model reference]]

## Completed backend import

- [Preparing the API for the FlowForm repository](migration-adapters.md)

## Related documents

- [[development-workspace-index|Development workspace]]
- [[planning-index|Engineering planning]]
- [[decisions-index|Engineering decisions]]
- [[archive-index|Engineering archive]]
