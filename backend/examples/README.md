# Frontend contract fixtures

`frontend-contracts.json` contains synthetic payloads validated by tests against
the current API schemas. It is for Storybook, frontend tests and adapter work;
it contains no working credentials and is not database seed data.

These are the production contract examples for integration with FlowForm on
`codex/reconcile-branches`. Test-suite supplies the intended frontend surfaces;
its temporary model is adapted to these contracts rather than copied into the
API. Definition revisions, snapshot revisions and prototype per-answer counters
have different meanings.

Save the survey document with `save_content`; retain the returned revision and
send it as `expected_revision` on the next save. Handle HTTP 409 by refreshing
the version rather than overwriting another editor's changes.

Resolve a public slug or invitation first, retaining the returned document and
access token. Session start takes that access token and returns independent
submission and completion credentials. Save a full `snapshot` with the submission
token and a strictly increasing decimal-string revision. An omitted answer is
unanswered, not an unchanged prior value; an explicit clear uses type and state
`cleared`. Each answer names its field by the field's `key` (1-65535, unique
within the survey version) and carries its answer spec's `type`.
Completion takes the completion token and the acknowledged revision. Token
fields are deliberately absent from these fixtures: acquire real credentials
through the API. Session resume is not provided by this contract.

The profile has a UUID ID. Browser initialization reads `/account/profile` and
projects after Auth0 provisioning; it does not call the old bootstrap endpoint.
That old bootstrap also created a default project, so the frontend must support
an account with no projects or explicitly request project creation.

Errors use `status`, `title`, and `detail`; input failures additionally carry
`extra`. HTTP 400 denotes input validation and HTTP 422 a business rejection.
Old string error codes are absent. Some old UI distinctions need an explicit
replacement rather than branching on translated English messages.

The fixture document uses numeric field and option keys, not field UUIDs.
Field keys are unique within a version; option keys are unique within a field.
Preserve them when renaming or reordering content. Readable field IDs support
comparison across versions. Test-suite currently uses typed ULIDs and readable
export keys, so its host adapter needs an explicit identity mapping. A readable
export key or label is not a substitute for a numeric answer key.

Survey links use invitation credentials in URL fragments; the destination
frontend must extract those fragments. Assigned authenticated access can require
explicit account association through `/respondent/links/associate`, followed by
resolution again. Incidental login on unauthenticated access does not bind the
subject to the account. See
[survey access and identity](../docs/architecture/survey-access-and-identity.md).
There is no browser recognition, automatic subject merging or session resume.
Each start is independent. Old link compatibility is outside this fresh-start
backend's integration scope.

The prototype retains hidden answers locally. Decide explicitly which answers
belong in the complete submitted snapshot; omitting hidden answers is a data
decision, not an incremental-save optimization. Keep host-side pending/error
state and save ordering, and complete only after acknowledgement of the final
snapshot revision.
