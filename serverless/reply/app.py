"""Lambda handler: finds and replies to the 'Binghampton' misspelling.

Same poll-with-cursor pattern as ../survey/app.py, but this one actually
posts a reply, so it carries guardrails the read-only survey doesn't need:
a per-subreddit blocklist (auto-added to on a ban), a per-author cooldown,
and a hard cap on replies per run. All state lives in DynamoDB - nothing
to babysit between runs.

Deliberate trade-off: if a run hits MAX_REPLIES_PER_RUN, the overflow
matches are skipped and NOT revisited later (the poll cursor still
advances to the newest comment seen this run). That bounds how "bursty"
a reply catch-up can look, at the cost of occasionally missing a match
during a sudden spike. See ../README.md.
"""
import logging
import os
import re
import time
from decimal import Decimal

import boto3
import prawcore
import praw

TABLE_NAME = os.environ["TABLE_NAME"]
REDDIT_USERNAME = os.environ["REDDIT_USERNAME"]
SUBREDDIT_SCOPE = os.environ.get("SUBREDDIT_SCOPE", "hikingcny")
MAX_ITEMS_PER_RUN = 1000  # safety cap on how far back a single run pages
MAX_REPLIES_PER_RUN = int(os.environ.get("MAX_REPLIES_PER_RUN", "5"))
AUTHOR_COOLDOWN_SECONDS = int(os.environ.get("AUTHOR_COOLDOWN_SECONDS", str(24 * 3600)))

MISSPELLING_PATTERN = re.compile(r"\bbinghampton\b", re.IGNORECASE)
REPLY_TEXT = (
    'Hi there! Binghamton, New York was [named for William Bingham]'
    '(https://en.wikipedia.org/wiki/Binghamton,_New_York#Early_settlement), '
    'a wealthy land investor. The name of the city is often misspelled to '
    'include a "p", likely because of confusion with other place names - '
    'particularly on New York\'s Long Island - that include the English '
    'place name "Hampton".  \n  \n^I ^am ^a ^bot.'
)

# Reddit sub-error codes that mean "can't reply here", not "something's wrong".
UNREPLIABLE_ERROR_TYPES = {"THREAD_LOCKED", "TOO_OLD", "DELETED_COMMENT", "ARCHIVED"}

logging.basicConfig(level=logging.INFO)
log = logging.getLogger()

table = boto3.resource("dynamodb").Table(TABLE_NAME)


def reddit_client():
    return praw.Reddit(
        client_id=os.environ["REDDIT_CLIENT_ID"],
        client_secret=os.environ["REDDIT_CLIENT_SECRET"],
        username=REDDIT_USERNAME,
        password=os.environ["REDDIT_PASSWORD"],
        user_agent=os.environ.get("REDDIT_USER_AGENT", "misspelling-reply-bot/1.0"),
    )


def get_cursor():
    item = table.get_item(Key={"pk": "state"}).get("Item")
    return item["last_seen_fullname"] if item else None


def set_cursor(fullname):
    table.put_item(Item={"pk": "state", "last_seen_fullname": fullname, "last_run": int(time.time())})


def is_blocklisted(subreddit_name):
    return table.get_item(Key={"pk": f"blocklist#{subreddit_name.lower()}"}).get("Item") is not None


def add_to_blocklist(subreddit_name, reason):
    table.put_item(
        Item={
            "pk": f"blocklist#{subreddit_name.lower()}",
            "subreddit": subreddit_name,
            "reason": reason,
            "added_at": int(time.time()),
        }
    )
    log.warning("Added r/%s to blocklist: %s", subreddit_name, reason)


def already_replied(comment_id):
    return table.get_item(Key={"pk": f"responded#{comment_id}"}).get("Item") is not None


def mark_replied(comment_id):
    table.put_item(Item={"pk": f"responded#{comment_id}", "comment_id": comment_id, "replied_at": int(time.time())})


def author_on_cooldown(author_name):
    item = table.get_item(Key={"pk": f"author#{author_name.lower()}"}).get("Item")
    if not item:
        return False
    return (time.time() - float(item["last_reply_utc"])) < AUTHOR_COOLDOWN_SECONDS


def mark_author_replied(author_name):
    table.put_item(
        Item={
            "pk": f"author#{author_name.lower()}",
            "author": author_name,
            "last_reply_utc": Decimal(str(time.time())),
        }
    )


def is_unrepliable(comment):
    try:
        return bool(comment.submission.locked or comment.submission.archived)
    except prawcore.exceptions.PrawcoreException:
        return True  # can't tell - treat as unrepliable rather than risk an error


def handler(event, context):
    reddit = reddit_client()
    last_seen = get_cursor()

    newest_fullname = None
    scanned = 0
    replies_made = 0
    skipped = {
        "self": 0,
        "no_author": 0,
        "blocklisted": 0,
        "already_replied": 0,
        "author_cooldown": 0,
        "rate_capped": 0,
        "unrepliable": 0,
        "errors": 0,
    }

    for comment in reddit.subreddit(SUBREDDIT_SCOPE).comments(limit=MAX_ITEMS_PER_RUN):
        if newest_fullname is None:
            newest_fullname = comment.fullname
        if last_seen and comment.fullname == last_seen:
            break
        scanned += 1

        if not MISSPELLING_PATTERN.search(comment.body):
            continue

        author = comment.author
        if author is None:
            skipped["no_author"] += 1
            continue
        author_name = str(author)
        if author_name.lower() == REDDIT_USERNAME.lower():
            skipped["self"] += 1
            continue

        subreddit_name = str(comment.subreddit)
        if is_blocklisted(subreddit_name):
            skipped["blocklisted"] += 1
            continue
        if already_replied(comment.id):
            skipped["already_replied"] += 1
            continue
        if author_on_cooldown(author_name):
            skipped["author_cooldown"] += 1
            continue
        if replies_made >= MAX_REPLIES_PER_RUN:
            skipped["rate_capped"] += 1
            continue
        if is_unrepliable(comment):
            skipped["unrepliable"] += 1
            continue

        try:
            comment.reply(REPLY_TEXT)
        except praw.exceptions.RedditAPIException as e:
            if any(item.error_type in UNREPLIABLE_ERROR_TYPES for item in e.items):
                skipped["unrepliable"] += 1
            else:
                log.warning("Reddit API rejected reply to %s: %s", comment.id, e)
                skipped["errors"] += 1
            continue
        except prawcore.exceptions.Forbidden:
            add_to_blocklist(subreddit_name, "403 Forbidden on reply (likely banned)")
            skipped["errors"] += 1
            continue
        except (prawcore.exceptions.RequestException, prawcore.exceptions.ServerError) as e:
            log.warning("Transient error replying to %s: %s", comment.id, e)
            skipped["errors"] += 1
            continue

        mark_replied(comment.id)
        mark_author_replied(author_name)
        replies_made += 1
        log.info("Replied to %s by u/%s in r/%s", comment.id, author_name, subreddit_name)

    if newest_fullname:
        set_cursor(newest_fullname)

    log.info("Scanned %d, replied %d, skipped %s", scanned, replies_made, skipped)
    return {"scanned": scanned, "replied": replies_made, "skipped": skipped}
