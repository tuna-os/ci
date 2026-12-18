#!/usr/bin/env bash
# Refuse fork/foreign jobs whatever runs-on says (image-resident hook,
# pattern from tuna-desktop runners). Bihar group repos only; image
# builds are non-PR by workflow guard, hook is defense in depth.
set -euo pipefail
deny() { echo "::error::tuna-ci-bihar refused this job: $*" >&2; exit 1; }
case "${GITHUB_REPOSITORY:-}" in
  tuna-os/tunaOS|tuna-os/ci|tuna-os/tuna-mail|tuna-os/escape-hatch|tuna-os/spindle) ;;
  *) deny "repository '${GITHUB_REPOSITORY:-}' not in bihar group" ;;
esac
case "${GITHUB_EVENT_NAME:-}" in
  push|workflow_dispatch|schedule|merge_group) ;;
  pull_request)
    head=$(jq -r '.pull_request.head.repo.full_name // empty' "$GITHUB_EVENT_PATH")
    [[ "$head" == "$GITHUB_REPOSITORY" ]] || deny "fork pull request" ;;
  *) deny "event '${GITHUB_EVENT_NAME:-}' not allowed" ;;
esac
echo "tuna-ci-bihar admitted ${GITHUB_EVENT_NAME} from ${GITHUB_REPOSITORY}"
