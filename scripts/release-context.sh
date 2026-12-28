#!/usr/bin/env bash
# Sourced by both the CI gate and publisher. workflow_run uses the default
# branch for GITHUB_SHA, so check the originating CI run independently.
[[ "$GITHUB_REPOSITORY" == "mugishiro/summaris" && "$GITHUB_REF" == refs/heads/main &&
   "$GITHUB_SHA" =~ ^[0-9a-f]{40}$ ]] || exit 1

case "$GITHUB_EVENT_NAME" in
  workflow_dispatch) ;;
  workflow_run)
    trigger_id=$(jq -er --arg sha "$GITHUB_SHA" --arg repo "$GITHUB_REPOSITORY" '
      .workflow_run | select(.event == "push" and .path == ".github/workflows/ci.yml"
        and .head_repository.full_name == $repo and .head_branch == "main"
        and .head_sha == $sha and .conclusion == "success")
      | .id | select(type == "number")
    ' "$GITHUB_EVENT_PATH")
    [[ -z "${EXPECTED_RUN:-}" || "$trigger_id" == "$EXPECTED_RUN" ]] || exit 1
    EXPECTED_RUN="$trigger_id"
    ;;
  *) exit 1 ;;
esac
