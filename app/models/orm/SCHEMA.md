# ORM schema map

A plain-text map of every table the ORM mappings in this folder define. It is a
reading aid: the mappings and the SQL schema are the source of truth, so update
this file when you change a model.

## How to read it

```
table_name                                  -- what it holds
  column        type        flags
  column        type        -> other_table.column        on delete …
  (col_a, col_b) -> other_table.(col_x, col_y)            on delete …
  unique (col_a, col_b)
```

- **Flags:** `pk` primary key, `null` nullable (everything else is NOT NULL),
  `unique`, `= value` server default.
- **Types** are the PostgreSQL types: `uuid`, `bigint`, `int`, `smallint`,
  `text`, `bool`, `bytea`, `jsonb`, `inet`, `timestamptz`.
- **`->`** is a foreign key. A column's own key sits on its line; a composite key
  sits on its own line after the columns.
- **On delete:** `cascade`, `set null`, `restrict`, or nothing written (the
  default, NO ACTION). `set null (col)` clears only that column (PostgreSQL 15+),
  so one composite key can both check ownership and clear a nullable link.
- A composite key with a null column is not checked (PostgreSQL's MATCH SIMPLE).
- **Composite keys named "same project/survey"** make a row point only at rows
  in its own project or survey. The `unique (…)` lines they target exist for
  that reason.

Sessions block survey and project deletes (`restrict`): delete a session's
response row, then the session, so its protected locator is never lost first.

Tables store direct relationships only (see Claude.md). Where a table also
carries a `project_id` its parent already implies, it's there to enforce a
rule: two parents that must be in the same project (sessions, links,
survey membership roles, IP observations).

There are two databases. They share no foreign keys: core finds a session's
one response row by opening its protected locator (see
[08-data-architecture.md](../../../docs/architecture/encryption-architecture-idea/08-data-architecture.md)).

---

# Core database (`CoreBase`)

## Users and projects

```
users                                       -- an Auth0-backed account
  id               uuid         pk  = gen_random_uuid()
  auth0_user_id    text         unique
  email            text
  display_name     text         null
  email_verified   bool
  created_at       timestamptz  = now()
  unique (id, email)

projects
  id                  bigint       pk
  name                text
  slug                text         unique
  created_by_user_id  uuid         null  -> users.id            on delete set null
  created_at          timestamptz  = now()

audit_logs
  id           bigint       pk
  user_id      uuid         null  -> users.id                   on delete set null
  action       text
  entity_type  text
  entity_id    bigint       null
  metadata     jsonb        null
  created_at   timestamptz  = now()
```

## Roles, permissions and membership

```
permissions
  id    int   pk
  name  text  unique

project_roles
  id              bigint       pk
  project_id      bigint       -> projects.id                   on delete cascade
  name            text
  description     text         null
  is_system_role  bool         = false
  created_at      timestamptz  = now()
  unique (project_id, id)
  unique (project_id, name)

project_role_permissions                    -- join table
  role_id        bigint  pk  -> project_roles.id                on delete cascade
  permission_id  int     pk  -> permissions.id                  on delete cascade

project_memberships
  id          bigint       pk
  user_id     uuid         -> users.id                          on delete cascade
  project_id  bigint       -> projects.id                       on delete cascade
  role_id     bigint       null
  status      text         = 'active'
  created_at  timestamptz  = now()
  (project_id, role_id) -> project_roles.(project_id, id)       on delete set null (role_id)
  unique (project_id, id)
  unique (user_id, project_id)
  check status in ('active', 'suspended')

project_invitations
  id                   bigint       pk
  project_id           bigint       -> projects.id              on delete cascade
  invited_email        text
  role_id              bigint       null
  invited_by_user_id   uuid         null  -> users.id           on delete set null
  invite_message       text         null
  status               text         = 'pending'
  expires_at           timestamptz  null
  accepted_by_user_id  uuid         null  -> users.id           on delete set null
  accepted_at          timestamptz  null
  token_hash           text
  created_at           timestamptz  = now()
  (project_id, role_id) -> project_roles.(project_id, id)       on delete set null (role_id)
  unique (project_id, lower(invited_email)) where status = 'pending'

survey_roles
  id           bigint       pk
  project_id   bigint       -> projects.id                      on delete cascade
  name         text
  description  text         null
  created_at   timestamptz  = now()
  unique (project_id, id)
  unique (project_id, name)

survey_role_permissions                     -- join table
  role_id        bigint  pk  -> survey_roles.id                 on delete cascade
  permission_id  int     pk  -> permissions.id                  on delete cascade

survey_membership_roles                     -- a member's role on one survey
  project_id     bigint
  survey_id      bigint       pk
  membership_id  bigint       pk
  role_id        bigint
  created_at     timestamptz  = now()
  (project_id, survey_id)     -> surveys.(project_id, id)              on delete cascade
  (project_id, membership_id) -> project_memberships.(project_id, id)  on delete cascade
  (project_id, role_id)       -> survey_roles.(project_id, id)         on delete cascade
```

## Surveys

```
response_stores                             -- a logical response-store namespace
  id                    bigint       pk
  project_id            bigint       -> projects.id             on delete cascade
  name                  text
  store_type            text
  connection_reference  jsonb
  is_active             bool         = true
  created_by_user_id    uuid         null  -> users.id          on delete set null
  created_at            timestamptz  = now()
  updated_at            timestamptz  = now()
  unique (project_id, id)

surveys
  id                         bigint       pk
  project_id                 bigint       -> projects.id                 on delete cascade
  title                      text
  visibility                 text
  public_slug                text         null  unique
  default_response_store_id  bigint       null
  published_version_id       bigint       null
  created_by_user_id         uuid         null  -> users.id              on delete set null
  created_at                 timestamptz  = now()
  updated_at                 timestamptz  = now()
  (id, published_version_id)              -> survey_versions.(survey_id, id)   on delete set null (published_version_id)
  (project_id, default_response_store_id) -> response_stores.(project_id, id)  on delete set null (default_response_store_id)
  unique (project_id, id)

survey_versions                             -- one immutable-once-published definition
  id                  bigint       pk
  survey_id           bigint       -> surveys.id                on delete cascade
  version_number      int
  status              text
  revision            int
  content             jsonb        null    -- the pinned definition; JWT answer definitions compile from it
  published_at        timestamptz  null
  created_by_user_id  uuid         null  -> users.id            on delete set null
  deleted_at          timestamptz  null
  created_at          timestamptz  = now()
  updated_at          timestamptz  = now()
  unique (survey_id, id)
  unique (survey_id, version_number)

survey_links
  id                       uuid         pk  = gen_random_uuid()
  project_id               bigint       -> projects.id          on delete cascade
  survey_id                bigint
  name                     text
  token                    text         unique
  is_active                bool         = true
  link_type                text         = 'general'
  assignment_source        text
  assigned_subject_id      uuid         null  -- the service assigns only a subject with an email or account
  expires_at               timestamptz  null
  used_at                  timestamptz  null
  emailed_at               timestamptz  null
  created_at               timestamptz  = now()
  (project_id, survey_id)            -> surveys.(project_id, id)           on delete cascade
  (project_id, assigned_subject_id)  -> project_subjects.(project_id, id)  on delete restrict
  check: general links are unassigned; private/authenticated links require an assignment
  unique (survey_id, id)
```

## Survey keys

```
survey_key_versions                         -- both survey key pairs, rotated together
  survey_id               bigint       pk  -> surveys.id            on delete cascade
  version                 smallint     pk
  protocol_version        smallint
  public_key              bytea               -- PK_survey, complete hybrid (X-Wing preferred)
  wrapped_private_key     bytea               -- SK_survey hybrid material, KMS-wrapped
  linkage_public_key      bytea               -- PK_link, complete hybrid; seals response locators
  wrapped_linkage_private_key bytea           -- SK_link hybrid material, KMS-wrapped
  encryption_kms_key_arn  text
  linkage_kms_key_arn     text
  created_at              timestamptz  = now()
  retired_at              timestamptz  null
  unique (survey_id) where retired_at is null   -- one active version
```

## Respondents

```
project_subjects                            -- one person within a project; a participant while enrolled_at is set
  id                    uuid         pk  = gen_random_uuid()
  project_id            bigint       -> projects.id             on delete cascade
  subject_code          text
  name                  text         null
  contact_email         text         null  -- for reaching them; not a credential, not synced with the account
  user_id               uuid         null  -> users.id          on delete set null
  enrolled_at           timestamptz  null
  canonical_subject_id  uuid         null
  is_canonical          bool         generated (canonical_subject_id is null)
  is_alias              bool         generated (canonical_subject_id is not null)
  created_at            timestamptz  = now()
  (project_id, canonical_subject_id, is_alias) -> project_subjects.(project_id, id, is_canonical)  on delete restrict
  unique (project_id, id)
  unique (project_id, id, is_canonical)   -- the alias key's target
  unique (project_id, subject_code)
  unique (project_id, user_id)
  check canonical_subject_id is null or user_id is null

project_subject_tokens
  id                  uuid         pk  = gen_random_uuid()
  project_subject_id  uuid         -> project_subjects.id       on delete cascade
  token_hash          text         unique
  expires_at          timestamptz
  last_used_at        timestamptz  null
  revoked_at          timestamptz  null
  created_at          timestamptz  = now()
```

Respondent writes take no locks. These rules make Postgres refuse the races
instead:

- **The alias key** lets an alias point only at a canonical subject, so aliases
  stay one hop deep and cannot form a cycle. A merge re-points the source and
  its aliases in one statement, and the key is checked when that statement
  ends. A merge racing another merge of the same subjects breaks the key.
- **The check** keeps an account off aliases. A merge racing a bind of an account
  to its source fails, so the account is not dropped.
- **The active-key index** lets only one start insert the first key. The others
  insert nothing and read that key.

## Sessions

```
submission_sessions                         -- one attempt at one pinned survey version, with its keys
  id                           uuid         pk  = gen_random_uuid()
  project_id                   bigint       -> projects.id               on delete restrict
  survey_id                    bigint
  survey_version_id            bigint
  response_store_id            bigint
  store_namespace              text         -- immutable historical infrastructure destination
  completion_token_hash        text         unique -- SHA-256; completion only, never answer retrieval
  link_id                      uuid         null
  project_subject_id           uuid         null
  session_status               text         = 'in_progress'
  started_at                   timestamptz  = now()
  completed_at                 timestamptz  null
  completion_revision          bigint       null -- observed revision; completion does not revoke saves
  expires_at                   timestamptz
  key_version                  smallint
  protocol_version             smallint
  session_public_key           bytea        -- PK_session, complete hybrid; also in the JWT
  protected_private_key        bytea        -- SK_session hybrid material, hybrid-HPKE-sealed to PK_survey; includes its enc
  protected_response_locator   bytea        -- random 32-byte locator, hybrid-HPKE-sealed to PK_link (enc || ciphertext)
  (project_id, survey_id)          -> surveys.(project_id, id)                 on delete restrict
  (survey_id, survey_version_id)   -> survey_versions.(survey_id, id)          on delete restrict
  (survey_id, key_version)         -> survey_key_versions.(survey_id, version) on delete restrict
  (project_id, response_store_id)  -> response_stores.(project_id, id)         on delete restrict
  (survey_id, link_id)             -> survey_links.(survey_id, id)             on delete set null (link_id)
  (project_id, project_subject_id) -> project_subjects.(project_id, id)        on delete set null (project_subject_id)
  unique (project_id, id)
  unique (id, project_subject_id)

subject_ip_observations
  id                     bigint       pk
  project_id             bigint       -> projects.id                    on delete cascade
  project_subject_id     uuid         null
  submission_session_id  uuid         null
  ip_address             inet
  observed_at            timestamptz  = now()
  (project_id, project_subject_id)            -> project_subjects.(project_id, id)                on delete cascade
  (project_id, submission_session_id)         -> submission_sessions.(project_id, id)             on delete cascade
  (submission_session_id, project_subject_id) -> submission_sessions.(id, project_subject_id)     -- same subject
```

---

# Response database (`ResponseBase`)

```
encrypted_responses                         -- one current complete snapshot per submission; no links
  response_locator   bytea     pk   -- random 32 bytes, from the verified JWT
  protocol_version   smallint
  revision           bigint         -- > 0; upsert applies only if incoming > stored
  encrypted_payload  bytea          -- hybrid HPKE enc + ciphertext, opaque to the database
```

---

# Link overview

```
users ─┬─< projects ─┬─< project_roles ─< project_role_permissions >─ permissions
       │             ├─< project_memberships ─< survey_membership_roles >─ survey_roles
       │             ├─< project_invitations
       │             ├─< response_stores
       │             ├─< project_subjects ─< project_subject_tokens
       │             └─< surveys ─┬─< survey_versions
       │                          ├─< survey_links
       │                          ├─< survey_key_versions ─< submission_sessions
       │                          └─< submission_sessions ─< subject_ip_observations
       └─< audit_logs

encrypted_responses   (response database; reached only through locators opened in core)
```

`A ─< B` means one A has many B. `>─` closes a many-to-many join table.
