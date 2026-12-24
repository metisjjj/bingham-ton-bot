#!/usr/bin/env bash
# One-command, non-interactive deploy, for once you have AWS credentials
# available somewhere (AWS CloudShell, or `aws configure` run locally).
# Equivalent to `sam build && sam deploy --guided`, minus the prompts.
set -euo pipefail

cd "$(dirname "$0")"

: "${REDDIT_CLIENT_ID:?Set REDDIT_CLIENT_ID first}"
: "${REDDIT_CLIENT_SECRET:?Set REDDIT_CLIENT_SECRET first}"
STACK_NAME="${STACK_NAME:-misspelling-survey}"

sam build

sam deploy \
  --stack-name "$STACK_NAME" \
  --resolve-s3 \
  --capabilities CAPABILITY_IAM \
  --no-confirm-changeset \
  --no-fail-on-empty-changeset \
  --parameter-overrides \
    "RedditClientId=$REDDIT_CLIENT_ID" \
    "RedditClientSecret=$REDDIT_CLIENT_SECRET"

echo
echo "Deployed. Table/function names:"
aws cloudformation describe-stacks --stack-name "$STACK_NAME" \
  --query "Stacks[0].Outputs" --output table
