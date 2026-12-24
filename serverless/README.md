# Serverless tools (AWS)

Two tools, same underlying trick: a scheduled Lambda that pages back
through Reddit's site-wide "new comments" listing each run until it
reaches the last comment it saw last time (tracked in DynamoDB) - so it
covers what an always-on `stream.comments()` connection would, without
needing a server to keep alive. Both run on Lambda + DynamoDB's free
tiers, so they cost effectively $0/month at hobby volume.

- **`survey/`** - read-only. Logs sightings of the "Binghampton"
  misspelling across r/all for measurement. Never posts anything.
- **`reply/`** - optional, and off by default. Actually replies to the
  misspelling, like the original bot, but watching whatever subreddit
  scope you configure instead of just r/hikingcny.

## The survey (`survey/`)

Authenticates read-only (`client_id` + `client_secret` only, no account
login needed), since it never posts. Under a sudden traffic spike it
could fall behind within a single run - there's a safety cap of ~1000
comments (~10 API calls) per invocation - but it should keep up under
normal load.

## The reply bot (`reply/`)

Posting is riskier than logging - a bot that replies can get banned
per-subreddit, rate-limited, or flagged as spam, none of which matters
for something that only reads. So this one carries guardrails the survey
doesn't need, all backed by its own DynamoDB table:

- **Subreddit blocklist** - if Reddit returns "forbidden" on a reply
  (i.e. the bot's banned from that subreddit), it's added to the
  blocklist automatically and never retried there again.
- **Per-author cooldown** (`AuthorCooldownSeconds`, default 24h) - won't
  reply to the same person again within the cooldown window, so it can't
  look like it's piling on one person.
- **Hard cap per run** (`MaxRepliesPerRun`, default 5) - a safety valve
  against a sudden burst. Deliberate trade-off: if a run hits the cap,
  the overflow matches are skipped and *not* revisited later (the poll
  cursor still advances), so a few matches during a freak spike go
  unanswered rather than queuing up a backlog that replies in a
  delayed, bursty-looking way later.
- Skips locked/archived threads, deleted-author comments, and its own
  comments (defense in depth - the reply text doesn't actually contain
  the misspelling, so this shouldn't come up in practice).

**Start narrow.** `SubredditScope` defaults to `hikingcny` (same single
subreddit the original bot watched) rather than `all`. The reputational
blast radius of a reply bot misbehaving at r/all scale is a lot bigger
than a quiet logger's - widen it gradually (`hikingcny+nyc+newjersey`,
then maybe `all`) once you've seen it behave well. Use `survey/` first
to see where the misspelling actually concentrates before deciding where
to widen to.

**Deploying the reply bot requires a real Reddit account** (username +
password, not just an app's client ID/secret), since replying needs
write scope. Use a dedicated bot account, not your personal one.

### Alerting (optional)

Set `AlertEmail` (or the `ALERT_EMAIL` env var for `deploy.sh`) to get a
CloudWatch Alarm -> SNS email when the reply bot has sustained errors
(3+ Lambda errors in a 15-minute window) - e.g. its Reddit credentials
got revoked, or something else broke. SNS will send a subscription
confirmation email first; you have to click that link once before
alerts will actually arrive. This is the "no babysitting" piece - you
find out passively when something's actually wrong instead of needing
to check logs.

## Cost

- **Lambda**: 1M requests + 400,000 GB-seconds/month always free - even
  two functions on a 1-minute schedule is ~86,400 invocations/month,
  far under that.
- **DynamoDB**: each table is provisioned at 2 RCU / 2 WCU, well inside
  the 25 RCU / 25 WCU / 25GB storage that's *always* free (not just a
  12-month intro offer) - as long as these are the only tables using
  that allowance on the account.
- **EventBridge**: scheduled rules aren't billed separately; you only
  pay for the Lambda invocations they trigger, which are covered above.
- **SNS**: email notifications are free; this would only cost anything
  under heavy alarm volume, which a working bot shouldn't produce.

"Effectively free" assumes a personal AWS account with headroom in those
free tiers - it's not a contractual guarantee from AWS.

## Deploy

This creates real resources in your AWS account, so it needs an identity
that can create them - there's no way around entering AWS credentials
*somewhere* outside this repo. Two ways to do that:

### Option A: AWS CloudShell (least setup)

CloudShell is a browser terminal built into the AWS Console, already
signed in as you - no local install, no `aws configure` step.

1. Log into the AWS Console, click the CloudShell icon in the top nav.
2. Install SAM CLI (CloudShell has the AWS CLI already):
   ```
   pip install --user aws-sam-cli
   ```
3. Get the code and deploy:
   ```
   git clone https://github.com/metisjjj/bingham-ton-bot.git
   cd bingham-ton-bot/serverless
   REDDIT_CLIENT_ID=... REDDIT_CLIENT_SECRET=... ./deploy.sh
   ```
   (`deploy.sh` runs `sam build` + a non-interactive `sam deploy` for
   you. This deploys only the survey - see below to also deploy the
   reply bot.)

### Option B: your own machine

Requires the [AWS CLI](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html)
and [SAM CLI](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html)
installed, and `aws configure` run with an IAM user's access key.

1. Create a Reddit app at https://www.reddit.com/prefs/apps (type
   "script" works fine) to get a client ID and secret.
2. From this directory, either:
   ```
   REDDIT_CLIENT_ID=... REDDIT_CLIENT_SECRET=... ./deploy.sh
   ```
   or the interactive wizard if you'd rather review each prompt:
   ```
   sam build
   sam deploy --guided
   ```
3. Note the outputs from the deploy (or run
   `aws cloudformation describe-stacks --stack-name misspelling-survey --query "Stacks[0].Outputs"`).

### Also deploying the reply bot

Either option above deploys the survey only, unless `RedditUsername` is
set - that's what turns the reply bot's resources on
(`DeployReplyBot` condition in `template.yaml`). With `deploy.sh`:

```
REDDIT_CLIENT_ID=... REDDIT_CLIENT_SECRET=... \
REDDIT_USERNAME=... REDDIT_PASSWORD=... \
SUBREDDIT_SCOPE=hikingcny \
ALERT_EMAIL=you@example.com \
./deploy.sh
```

## Checking results

```
python report.py --table <TableName>
```
(this reads the survey's sighting counts; the reply bot's own table
holds its dedupe/blocklist/cooldown state, not reporting data - use
CloudWatch Logs for its activity.)

## Tearing down

```
sam delete
```
removes everything created - Lambda functions, DynamoDB tables (and
their data), EventBridge schedules, and the SNS topic if alerting was
enabled.
