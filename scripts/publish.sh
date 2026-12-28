#!/usr/bin/env bash
# Run on the release runner only. Never run package code with the deploy role.
set -euo pipefail
export AWS_PAGER=""
target=${1:-check}
case "$target" in check|frontend|backend|all) ;; *) exit 2 ;; esac
[[ "$GITHUB_EVENT_NAME" == workflow_dispatch && "$GITHUB_REF" == refs/heads/main ]]
[[ "$GITHUB_REPOSITORY" == mugishiro/summaris && "$AWS_REGION" == ap-northeast-1 ]]
identity=$(aws sts get-caller-identity --query Arn --output text)
[[ "$identity" =~ ^arn:aws:sts::([0-9]{12}):assumed-role/prod-news-github-deploy/summaris-[0-9]+$ ]]
bucket="s3://prod-news-frontend-${BASH_REMATCH[1]}"
tags=$(aws iam list-role-tags --role-name prod-news-github-deploy --output json)
distribution=$(jq -er '.Tags[] | select(.Key=="DistributionId").Value' <<< "$tags")
domain=$(jq -er '.Tags[] | select(.Key=="SiteDomain").Value' <<< "$tags")
[[ "$distribution" =~ ^[A-Z0-9]+$ && "$domain" =~ ^[a-z0-9]+\.cloudfront\.net$ ]]

# Finish validation before the first write. Keep old hashed assets available
# to readers with cached HTML, and publish index.html last.
if [[ "$target" != backend ]]; then
  test -s dist/frontend/index.html
  test -d dist/frontend/_next/static
  [[ -z "$(find dist/frontend -type l -print -quit)" ]]
  aws s3 ls "$bucket/" --page-size 100 >/dev/null
fi

declare -A hashes revisions
updates=()
if [[ "$target" != frontend ]]; then
  # Update consumers before their producers.
  for key in summarizer queue_worker content_api dispatcher monitor; do
    zip="dist/$key.zip"
    test -s "$zip" && test ! -L "$zip" || exit 1
    unzip -Z1 "$zip" | grep -Fx handler.py >/dev/null
    name="prod-news-${key//_/-}"
    config=$(aws lambda get-function-configuration --function-name "$name" \
      --query '[CodeSha256,RevisionId,State,LastUpdateStatus]' --output json)
    jq -e '.[2] == "Active" and .[3] == "Successful"' <<< "$config" >/dev/null
    hashes[$key]=$(openssl dgst -sha256 -binary "$zip" | openssl base64 -A)
    if [[ "$(jq -er '.[0]' <<< "$config")" == "${hashes[$key]}" ]]; then
      echo "$name already matches CI"
      continue
    fi
    revisions[$key]=$(jq -er '.[1]' <<< "$config")
    updates+=("$key")
    echo "Planned update: $name"
  done
fi

if [[ "$target" != check ]]; then
  for key in "${updates[@]}"; do
    name="prod-news-${key//_/-}"
    echo "Updating $name"
    aws lambda update-function-code --function-name "$name" --revision-id "${revisions[$key]}" \
      --zip-file "fileb://dist/$key.zip" --query CodeSha256 --output text >/dev/null
    aws lambda wait function-updated --function-name "$name"
    actual=$(aws lambda get-function-configuration --function-name "$name" --query CodeSha256 --output text)
    [[ "$actual" == "${hashes[$key]}" ]] || { echo "::error::$name code mismatch"; exit 1; }
  done
fi

if [[ "$target" == frontend || "$target" == all ]]; then
  revalidate="public,max-age=0,must-revalidate"
  aws s3 sync dist/frontend/_next/ "$bucket/_next/" --no-follow-symlinks \
    --cache-control "public,max-age=31536000,immutable" --only-show-errors
  aws s3 cp dist/frontend/ "$bucket/" --recursive --no-follow-symlinks \
    --exclude "_next/*" --exclude "index.html" --cache-control "$revalidate" --only-show-errors
  aws s3 cp dist/frontend/index.html "$bucket/index.html" --cache-control "$revalidate" --only-show-errors
  invalidation=$(aws cloudfront create-invalidation --distribution-id "$distribution" \
    --paths '/*' --query Invalidation.Id --output text)
  aws cloudfront wait invalidation-completed --distribution-id "$distribution" --id "$invalidation"
  curl -fsS --max-time 30 --retry 2 "https://$domain/" | cmp dist/frontend/index.html -
fi

# GET only. Never enqueue an article or spend the model budget in smoke tests.
curl -fsS --max-time 30 --retry 2 "https://$domain/api/clusters?view=compact&limit=1" \
  | jq -e '.clusters[0].id | type == "string" and length > 0' >/dev/null
echo "Verified $target for $GITHUB_SHA"
