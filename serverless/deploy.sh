#!/usr/bin/env bash
# One-command, non-interactive deploy, for once you have AWS credentials
# available somewhere (AWS CloudShell, or `aws configure` run locally).
# Equivalent to `sam build && sam deploy --guided`, minus the prompts.
set -euo pipefail

cd "$(dirname "$0")"

: "${REDDIT_CLIENT_ID:?Set REDDIT_CLIENT_ID first}"
: "${REDDIT_CLIENT_SECRET:?Set REDDIT_CLIENT_SECRET first}"
STACK_NAME="${STACK_NAME:-misspelling-survey}"

# Optional - only set these if you also want the reply bot deployed
# (leave REDDIT_USERNAME unset to deploy just the read-only survey).
REDDIT_USERNAME="${REDDIT_USERNAME:-}"
REDDIT_PASSWORD="${REDDIT_PASSWORD:-}"
SUBREDDIT_SCOPE="${SUBREDDIT_SCOPE:-hikingcny}"
MAX_REPLIES_PER_RUN="${MAX_REPLIES_PER_RUN:-5}"
AUTHOR_COOLDOWN_SECONDS="${AUTHOR_COOLDOWN_SECONDS:-86400}"
ALERT_EMAIL="${ALERT_EMAIL:-}"

sam build

sam deploy \
  --stack-name "$STACK_NAME" \
  --resolve-s3 \
  --capabilities CAPABILITY_IAM \
  --no-confirm-changeset \
  --no-fail-on-empty-changeset \
  --parameter-overrides \
    "RedditClientId=$REDDIT_CLIENT_ID" \
    "RedditClientSecret=$REDDIT_CLIENT_SECRET" \
    "RedditUsername=$REDDIT_USERNAME" \
    "RedditPassword=$REDDIT_PASSWORD" \
    "SubredditScope=$SUBREDDIT_SCOPE" \
    "MaxRepliesPerRun=$MAX_REPLIES_PER_RUN" \
    "AuthorCooldownSeconds=$AUTHOR_COOLDOWN_SECONDS" \
    "AlertEmail=$ALERT_EMAIL"

echo
echo "Deployed. Table/function names:"
aws cloudformation describe-stacks --stack-name "$STACK_NAME" \
  --query "Stacks[0].Outputs" --output table
