#!/usr/bin/env bash
# Make sure the local stack has an AWS session that can assume the app role.
set -Eeuo pipefail

die() { printf '\nerror: %s\n' "$*" >&2; exit 1; }

profile="${AWS_PROFILE:-flowform-dev}"
# A role profile borrows its session from source_profile; that is the one to log in.
login_profile="$(aws configure get source_profile --profile "$profile" 2>/dev/null || true)"
login_profile="${login_profile:-$profile}"

# The backend container runs as root and refreshes the mounted login cache,
# which can leave files the host user cannot read.
cache="$HOME/.aws/login/cache"
if [[ -d "$cache" && -n "$(find "$cache" -type f ! -user "$(id -u)" -print -quit)" ]]; then
  docker run --rm --user 0 --entrypoint chown -v "$cache:/cache" postgres:17 -R "$(id -u):$(id -g)" /cache
fi

identity() { aws sts get-caller-identity --profile "$login_profile" --query Arn --output text 2>/dev/null; }

arn="$(identity)" || { aws login --profile "$login_profile"; arn="$(identity)"; } \
  || die "no AWS session for profile $login_profile"

# Cached role credentials can hide this until KMS fails at publish time.
[[ "$login_profile" == "$profile" || "$arn" != *:root ]] \
  || die "profile $login_profile is signed in as the AWS root user, which cannot assume the app role.
Run 'aws login --profile $login_profile' and sign in as an IAM user."

printf 'AWS session: %s\n' "$arn"
