# Retention worker scheduling example

These files are templates; nothing installs or enables them automatically.
Choose a retention policy and immutable backend image before installing the
service/timer under `/etc/systemd/system`. Copy and edit `cleanup.env.example`
as `/etc/flowform/cleanup.env`. The configured network must reach both databases
and KMS. Hybrid workloads also need their AWS credential-provider and proxy
configuration passed to the container. IAM database roles require `rds-db:connect`.

The worker environment needs the two `DATABASE_*` configurations,
`FLOWFORM_AWS_REGION`, `FLOWFORM_SUBMISSION_ENVIRONMENT`, and
`FLOWFORM_SUBMISSION_STORE_NAMESPACE`. Supply database passwords through the
separate read-only secrets directory when using password authentication.
The worker needs KMS decrypt permission on historical recorded key ARNs. It
does not need Auth0 credentials, the submission signing private key, the
permission signing secret, or a key-cache shared-memory mount.

The command prints its deletion count and exits nonzero on failure. A successful
run may delete zero rows. Cleanup retries must retain the same environment and
namespace used when responses were created. Same-unit timer activations do not
overlap a running oneshot. Systemd timeout/failure and container logs need to be
included in FlowForm's host monitoring; enable the timer only after reviewing
the configuration and validating database/KMS access in the destination.
