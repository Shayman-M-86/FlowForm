# Frontend contract fixtures

`frontend-contracts.json` contains synthetic payloads validated by tests against
the current API schemas. It is for Storybook, frontend tests and adapter work;
it contains no working credentials and is not database seed data.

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

The fixture document uses permanent field UUIDs. Preserve them while editing
or translating existing content. Survey links use invitation credentials in
URL fragments; the destination frontend must extract those fragments rather
than assume the old path-token format. Existing distributed links require a
separate cutover decision in FlowForm.
