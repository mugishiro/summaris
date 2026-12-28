#!/usr/bin/env bash
# Only artifacts from the exact main push can be released.
set -euo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/release-context.sh"
repo="repos/$GITHUB_REPOSITORY"
head=$(gh api "$repo/git/ref/heads/main" --jq '.object.sha')
if [[ "$head" != "$GITHUB_SHA" ]]; then
  echo "::error::main has changed. Review its new commit and start a fresh release."
  exit 1
fi

for file in ci.yml secret-scan.yml; do
  path="$repo/actions/workflows/$file/runs?branch=main&event=push&head_sha=$GITHUB_SHA&per_page=1"
  # Secret scanning runs independently and can finish after the build.
  for attempt in {1..30}; do
    run=$(gh api "$path" --jq '.workflow_runs[0]')
    if [[ "$file" != secret-scan.yml || "$GITHUB_EVENT_NAME" != workflow_run ]] ||
       [[ "$(jq -r '.status // empty' <<< "$run")" == completed ]]; then
      break
    fi
    if [[ "$attempt" == 30 ]]; then
      echo "::error::Timed out waiting for the secret scan."
      exit 1
    fi
    sleep 10
  done
  if ! jq -e --arg sha "$GITHUB_SHA" '
      .head_sha == $sha and .event == "push" and .head_branch == "main" and
      .status == "completed" and .conclusion == "success" and (.id | type == "number")
    ' <<< "$run" >/dev/null || [[ -z "$run" ]]; then
    echo "::error::No successful $file push run for $GITHUB_SHA. Check Actions first."
    exit 1
  fi
  if [[ "$file" == ci.yml ]]; then
    id=$(jq -r .id <<< "$run")
    [[ -z "${EXPECTED_RUN:-}" || "$id" == "$EXPECTED_RUN" ]] || exit 1
    echo "run_id=$id" >> "$GITHUB_OUTPUT"
  fi
done
echo "Verified main commit $GITHUB_SHA and CI run $id"
